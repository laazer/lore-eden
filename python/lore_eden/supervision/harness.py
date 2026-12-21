"""Two handles over one backend: one that can look, one that can also reap.

The capability is the **type of the handle**. opencode admits its orphan sweep
behind ``if (lifecycle)`` — the capability is the object the caller was handed,
which is the right instrument — but it is still a runtime ``if`` inside the
callee, and its CLI supplies that object in exactly one of three server modes,
so the other two share a database and reach no reclaim path. Here a
:class:`SupervisorView` has no ``reclaim`` attribute at all: a read-only or
embedded consumer is unable to reap by the shape of what it was given, with no
flag to set wrong.

This module imports neither ``signal`` nor ``subprocess`` — nor ``os`` — so
there is no path from a view to an effect even by accident. The only way this
package reaches a supervised process is a :class:`ReclaimAuthority` someone
handed in, and there is exactly one operation: ``reclaim``. No restart,
re-run, relaunch or respawn path is built, and no second operation is left
ungated. A later ticket that wants one needs a criterion first.
"""

from __future__ import annotations

from datetime import datetime, timezone

from lore_eden.supervision.protocols import (
    ReclaimAuthority,
    SupervisorBackend,
)
from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    LivenessReason,
    ReclaimedRecord,
    ReclaimOutcome,
    RecordChange,
    SupervisedRecord,
)


class SupervisorView:
    """Everything a consumer that may not end anything can ask."""

    def __init__(self, backend: SupervisorBackend) -> None:
        self._backend = backend

    def records(self) -> tuple[SupervisedRecord, ...]:
        return self._backend.records()

    def record(self, record_id: str) -> SupervisedRecord | None:
        return self._backend.record(record_id)

    def liveness(self, record_id: str) -> LivenessAnswer:
        """Whether the work this record names is still that work.

        A record that is not there is ``UNKNOWN``/``no_token`` rather than
        ``DEAD``: nothing was proved about anything.
        """
        held = self._backend.record(record_id)
        if held is None:
            return LivenessAnswer(
                liveness=Liveness.UNKNOWN,
                reason=LivenessReason.NO_TOKEN,
                probed_at=datetime.now(timezone.utc),
            )
        return self._backend.liveness(held)


class ReapingSupervisor(SupervisorView):
    """A view that was also handed the authority to end what it finds."""

    def __init__(self, authority: ReclaimAuthority, backend: SupervisorBackend) -> None:
        if authority is None:
            # A `None` accepted here and checked at the call site would be the
            # runtime `if` the capability split exists to remove, one layer on.
            raise ValueError("a reaping supervisor needs a reclaim authority")
        super().__init__(backend)
        self._authority = authority

    def reclaim(self, record_id: str) -> ReclaimedRecord:
        """Take the record, then end the work — in that order, and only then.

        1. Probe first. ``UNKNOWN`` refuses: nothing is written and nothing is
           signalled, because killing what you cannot identify is the whole
           failure this interface is shaped against. The refusal leaves the
           record exactly as it was, so the same call retried after a probe
           that *can* answer still works.
        2. ``DEAD`` takes the record and never calls the authority. There is
           nothing there to signal, and signalling a pid proved recycled is
           the defect itself.
        3. ``ALIVE`` takes the record **first**. Taking it is how this process
           establishes that it owns the thing it is about to signal, so a
           record another writer moved in between signals nothing at all.
        """
        held = self._backend.record(record_id)
        if held is None:
            return ReclaimedRecord(record_id, ReclaimOutcome.NOT_OWNED, Liveness.UNKNOWN)
        answer = self._backend.liveness(held)
        if answer.liveness is Liveness.UNKNOWN:
            return ReclaimedRecord(record_id, ReclaimOutcome.REFUSED_UNKNOWN, Liveness.UNKNOWN)
        change = RecordChange(remove=True, reclaimed_at=datetime.now(timezone.utc))
        if not self._backend.reclaim_if_owned(held, change=change):
            return ReclaimedRecord(record_id, ReclaimOutcome.NOT_OWNED, answer.liveness)
        if answer.liveness is Liveness.DEAD:
            return ReclaimedRecord(record_id, ReclaimOutcome.ALREADY_GONE, Liveness.DEAD)
        # Reported, not policed: `terminate` answering False — EPERM on a group
        # we no longer own — is a real answer, and re-declaring the record we
        # have already taken would leave the operator a row whose Stop failed.
        self._authority.terminate(held)
        return ReclaimedRecord(record_id, ReclaimOutcome.RECLAIMED, Liveness.ALIVE)


def supervisor(backend: SupervisorBackend) -> SupervisorView:
    """A handle that can look and nothing more."""
    return SupervisorView(backend)


def reaping_supervisor(
    authority: ReclaimAuthority, backend: SupervisorBackend
) -> ReapingSupervisor:
    """A handle that can also end what it finds, because it was handed the means.

    ``authority`` comes first so a single positional argument cannot
    accidentally be the backend.
    """
    return ReapingSupervisor(authority, backend)
