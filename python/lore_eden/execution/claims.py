"""The claim store's contract, the resume cap, and the two runner handles.

Three things live here.

**The store seam.** The conditional statement *is* the protocol. There is no
``load``/``save`` pair, no ``atomic()`` context manager and no method handing
back a mutable record, because each of those re-opens the window between
"check the owner" and "take the record" that this interface exists to close.
``capacity/protocols.py`` records the measurement that settled it: 70 of 80
increments lost to read-then-write, against 80 of 80 as one guarded update.

**The resume cap.** A claim is resumed by taking it through the same call a
fresh start uses, with the attempt counter spent **before** the resume runs.
Spending it afterwards means a backend evicted *inside* its resume never spends
an attempt, and the counter that exists to stop a crash-loop becomes the thing
that permits one.

**The capability split.** :func:`turn_runner` has no ``recover`` attribute at
all; :func:`recovering_turn_runner` cannot be built without a
:class:`~lore_eden.execution.protocols.SweepAuthority` somebody handed in. The
capability is the *type of the handle*, not a flag an embedded consumer can set
wrong — ``SupervisorView``/``ReapingSupervisor`` applied one layer up.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import replace
from typing import Protocol

from lore_eden.execution.protocols import ExecutionBackend, SweepAuthority
from lore_eden.execution.records import ClaimOutcome, TurnClaim
from lore_eden.supervision.records import Liveness

#: How many runs one turn gets before it stops being resumed. Named rather
#: than written at the call site so the number is changed in one place and
#: found by whoever is asking why a turn stopped being retried.
MAX_RESUME_ATTEMPTS = 10

#: What a claim says about itself once the cap has bitten. A turn that silently
#: stopped being resumed is a turn nobody can diagnose.
EXHAUSTED_TERMINAL = "out of resume attempts"

#: What a recovery pass writes when it gives up on an orphan.
RECOVERED_TERMINAL = "recovered by a sweep"


class TurnClaimStore(Protocol):
    """Durable intent, with every ownership comparison inside one write."""

    def claim(self, claim: TurnClaim) -> ClaimOutcome:
        """Take the claim, or say who already has it.

        Idempotent for the owner: a resume claims through this same call, so
        taking one twice answers ``ALREADY_HELD`` rather than failing. The
        owner's own ``labels`` are refreshed by a re-claim — they are the
        backend's half, and the backend is the owner — while the attempt
        count, the moment it was claimed and the owner itself do not move.
        """

    def claim_for(self, turn_id: str) -> TurnClaim | None:
        """The claim on that turn, or ``None``. Absence is not an error."""

    def claims(self) -> tuple[TurnClaim, ...]:
        """Every claim the store holds — what a sweep reads.

        A store that could only answer about an id already known would make an
        orphan sweep impossible: an orphan is precisely the turn nobody
        remembers.
        """

    def clear(self, turn_id: str, *, owner_token: str, terminal: str = "") -> bool:
        """Give the claim up. Only the owner may, and only by naming itself.

        ``False`` for a turn nobody claimed and for a turn somebody else
        holds. Recovery is at-least-once, so a clear can genuinely arrive
        twice; the second one is a no-op a caller reads, not an exception it
        has to catch.
        """

    def begin_attempt(self, turn_id: str, *, owner_token: str) -> ClaimOutcome:
        """Spend one resume attempt, before the resumed turn starts.

        ``EXHAUSTED`` once the cap is reached, with the claim left carrying a
        terminal that says so.
        """

    def admit_sweeper(self, *, sweeper_token: str) -> AbstractContextManager[bool]:
        """Admit exactly one sweeper against **this store**.

        A guarded record rather than a lock on the machine: ``flock`` is local
        to a kernel under options nothing here can state, so a lock file would
        deliver machine-exclusion and store-exclusion only by accident — and
        two hosts sharing a store is the case a sweep exists for.
        """


def spend_attempt(claim: TurnClaim) -> TurnClaim | None:
    """The claim with one more attempt spent, or ``None`` once it is spent out.

    Written here rather than in each store so both implementations bite at the
    same number, and so the cap is read by name where it is enforced.
    """
    if claim.attempts >= MAX_RESUME_ATTEMPTS:
        return None
    return replace(claim, attempts=claim.attempts + 1)


def exhausted(claim: TurnClaim) -> TurnClaim:
    """The claim, marked as having run out of resumes."""
    return replace(claim, terminal=EXHAUSTED_TERMINAL)


class TurnRunner:
    """What a host that only runs turns is handed.

    It has no ``recover`` attribute. An embedded consumer is therefore unable
    to sweep by the shape of what it was given, with nothing to configure
    wrong — and nothing in this package will hand it an authority.
    """

    def __init__(self, *, backend: ExecutionBackend, claims: TurnClaimStore) -> None:
        self._backend = backend
        self._claims = claims

    @property
    def backend_id(self) -> str:
        return self._backend.backend_id

    def in_flight(self) -> tuple[TurnClaim, ...]:
        """Every turn this store still believes is running."""
        return tuple(held for held in self._claims.claims() if not held.terminal)


class RecoveringTurnRunner(TurnRunner):
    """A runner that was also handed the means to end what it finds."""

    def __init__(
        self,
        authority: SweepAuthority,
        *,
        backend: ExecutionBackend,
        claims: TurnClaimStore,
    ) -> None:
        if authority is None:
            # A `None` accepted here and checked at the call site would be the
            # runtime `if` the capability split exists to remove.
            raise ValueError("a recovering turn runner needs a sweep authority")
        super().__init__(backend=backend, claims=claims)
        self._authority = authority

    def recover(self) -> tuple[TurnClaim, ...]:
        """Sweep the orphaned turns, if this process is the admitted sweeper.

        **Recovery is at-least-once.** The same orphan can be recovered twice —
        by two hosts, or by one host whose sweep died after acting and before
        recording — so a turn's external side effects must be **idempotent**.
        Nothing here can make them so; it can only promise not to pretend
        otherwise.

        Three rules, each the same one ``ReapingSupervisor.reclaim`` follows:

        1. A sweeper the store refuses returns without sweeping and without
           raising. Being refused is the normal path for every host but one.
        2. ``UNKNOWN`` refuses: nothing written, nothing ended. The refusal
           leaves the claim exactly as it was, so the same call retried after
           a probe that *can* answer still works.
        3. ``DEAD`` takes the claim and never calls the authority — there is
           nothing left to end, and ending something proved recycled is the
           defect itself.
        """
        recovered: list[TurnClaim] = []
        with self._claims.admit_sweeper(sweeper_token=self._token()) as admitted:
            if not admitted:
                return ()
            for held in self.in_flight():
                if self._abandon(held):
                    recovered.append(held)
        return tuple(recovered)

    def _token(self) -> str:
        return f"{self.backend_id}:{id(self)}"

    def _abandon(self, held: TurnClaim) -> bool:
        answer = self._backend.owner_liveness(held)
        if answer.liveness is Liveness.UNKNOWN:
            return False
        if answer.liveness is Liveness.ALIVE and not self._authority.abandon(held):
            return False
        return self._claims.clear(
            held.turn_id, owner_token=held.owner_token, terminal=RECOVERED_TERMINAL
        )


def turn_runner(*, backend: ExecutionBackend, claims: TurnClaimStore) -> TurnRunner:
    """A handle that can run turns and nothing more."""
    return TurnRunner(backend=backend, claims=claims)


def recovering_turn_runner(
    authority: SweepAuthority,
    *,
    backend: ExecutionBackend,
    claims: TurnClaimStore,
) -> RecoveringTurnRunner:
    """A handle that can also sweep, because it was handed the means.

    ``authority`` comes first and has no default, so a single positional
    argument cannot accidentally be the backend and a caller cannot reach the
    capability by omission.
    """
    return RecoveringTurnRunner(authority, backend=backend, claims=claims)


__all__ = [
    "EXHAUSTED_TERMINAL",
    "MAX_RESUME_ATTEMPTS",
    "RECOVERED_TERMINAL",
    "RecoveringTurnRunner",
    "SweepAuthority",
    "TurnClaimStore",
    "TurnRunner",
    "exhausted",
    "recovering_turn_runner",
    "spend_attempt",
    "turn_runner",
]
