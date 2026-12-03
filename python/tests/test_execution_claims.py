"""The claim: one conformance suite over both stores, the resume path, and the
attempt counter that stops a crash-loop.

AC29, AC32, AC33, AC34 and AC36. Two store implementations under **one** suite,
the way `test_capacity_store_conformance.py` and
`test_work_item_store_conformance.py` do it: a second suite is a second place for
the contract to be half-written, and the file store is the one that has to hold
across processes.

The shape is `supervision/protocols.py`'s, copied rather than redesigned — the
conditional statement **is** the protocol. There is no `load`/`save` pair, no
`atomic()` context manager and no method handing back a mutable record, because
each re-opens the window between "check the owner" and "take the record" that the
interface exists to close. `capacity/protocols.py`'s docstring records the
measurement that settled it: 70 of 80 increments lost to read-then-write, against
80 of 80 as one guarded update.

Two things here are easy to get backwards, and both are the whole point:

- **The attempt counter is incremented *before* the resume.** Incrementing after
  it means a backend evicted *inside* its resume never spends an attempt — and
  the counter that exists to stop a crash-loop becomes the thing that permits
  one. The killed-mid-resume proof is in `test_execution_durability.py`, which is
  where the real `SIGKILL` lives.
- **It is reset only by a terminal.** Reset on anything else and a turn that
  keeps nearly-finishing spends attempts for ever.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from lore_eden.execution.claim_stores import FileTurnClaimStore, InMemoryTurnClaimStore
from lore_eden.execution.claims import MAX_RESUME_ATTEMPTS
from lore_eden.execution.records import ClaimOutcome, TurnClaim

NOON = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)

#: D9. The number, asserted here so a literal at a call site cannot satisfy
#: AC36 — the constant is the thing the criterion names.
EXPECTED_CAP = 10


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path) -> Iterator[object]:
    if request.param == "memory":
        yield InMemoryTurnClaimStore()
        return
    yield FileTurnClaimStore(tmp_path / "claims")


def a_claim(turn_id: str = "turn-1", owner: str = "owner-a", **overrides) -> TurnClaim:
    fields = {
        "turn_id": turn_id,
        "backend_id": "local",
        "owner_token": owner,
        "claimed_at": NOON,
        **overrides,
    }
    return TurnClaim(**fields)


# --------------------------------------------------------------------------- #
# AC29 - what a claim is, and what taking one answers
# --------------------------------------------------------------------------- #


class TestTakingAClaim:
    def test_a_fresh_claim_is_taken_and_readable(self, store) -> None:
        outcome = store.claim(a_claim())

        assert outcome is ClaimOutcome.CLAIMED
        held = store.claim_for("turn-1")
        assert held is not None
        assert held.owner_token == "owner-a"
        assert held.turn_id == "turn-1"

    def test_a_duplicate_claim_by_the_same_owner_is_a_no_op(self, store) -> None:
        """AC33. A resume takes the claim through the same call a fresh start
        uses, so taking one twice has to be ordinary rather than an error — a
        resume that had to ask "is it mine already?" first would be the
        read-then-write this interface exists to remove."""
        store.claim(a_claim())

        outcome = store.claim(a_claim())

        assert outcome is ClaimOutcome.ALREADY_HELD
        assert store.claim_for("turn-1").owner_token == "owner-a"

    def test_a_claim_held_by_someone_else_is_refused_without_raising(self, store) -> None:
        """AC33. Refused, and **distinguishable** from a fresh claim: a caller that
        could not tell the two apart would treat another host's in-flight turn as
        its own to start."""
        store.claim(a_claim(owner="owner-a"))

        outcome = store.claim(a_claim(owner="owner-b"))

        assert outcome is ClaimOutcome.HELD_BY_OTHER
        assert outcome is not ClaimOutcome.CLAIMED
        assert store.claim_for("turn-1").owner_token == "owner-a"

    def test_the_three_outcomes_are_distinct_values(self, store) -> None:
        """The pairing: if two of them were the same value, every assertion above
        would pass while a caller could not act on the answer."""
        assert len({ClaimOutcome.CLAIMED, ClaimOutcome.ALREADY_HELD,
                    ClaimOutcome.HELD_BY_OTHER, ClaimOutcome.EXHAUSTED}) == 4

    def test_an_unclaimed_turn_reads_as_absent_rather_than_as_an_error(self, store) -> None:
        assert store.claim_for("never-claimed") is None

    def test_every_in_flight_claim_is_listed(self, store) -> None:
        """What a sweep reads. A store that could only answer about an id already
        known would make an orphan sweep impossible: an orphan is precisely the
        turn nobody remembers."""
        store.claim(a_claim("turn-1"))
        store.claim(a_claim("turn-2"))

        listed = {held.turn_id for held in store.claims()}

        assert listed == {"turn-1", "turn-2"}

    def test_clearing_is_the_owners_to_do_and_nobody_elses(self, store) -> None:
        """AC29. Teardown only clears it — and only the owner's teardown. A store
        that let anyone clear would turn a sweeper's misread into another host's
        turn being forgotten mid-run."""
        store.claim(a_claim(owner="owner-a"))

        assert store.clear("turn-1", owner_token="owner-b", terminal="done") is False
        assert store.claim_for("turn-1") is not None
        assert store.clear("turn-1", owner_token="owner-a", terminal="done") is True

    def test_clearing_a_turn_nobody_claimed_is_false_rather_than_an_error(
        self, store
    ) -> None:
        """Recovery is at-least-once (AC44), so a clear can genuinely arrive twice.
        The second one is a no-op a caller reads, not an exception it has to
        catch."""
        assert store.clear("turn-1", owner_token="owner-a", terminal="done") is False

    def test_a_claim_cannot_be_edited_in_place(self) -> None:
        """A store handing back a mutable record would let a caller change the
        owner with no write and no lock, and the two stores would disagree about
        whether it could."""
        claim = a_claim()

        with pytest.raises((dataclasses.FrozenInstanceError, AttributeError, TypeError)):
            claim.owner_token = "forged"  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# AC34, AC36 - the attempt counter
# --------------------------------------------------------------------------- #


class TestTheAttemptCounter:
    def test_a_fresh_claim_starts_at_one_attempt(self, store) -> None:
        """The first run is an attempt. Starting at zero makes the cap eleven,
        which is a different number from the one the criterion names."""
        store.claim(a_claim())

        assert store.claim_for("turn-1").attempts == 1

    def test_beginning_an_attempt_increments_before_the_resume_runs(self, store) -> None:
        """AC34. The increment is observable *before* the resumed turn starts,
        which is the whole mechanism: a backend evicted inside its resume has
        already spent the attempt, so the counter that exists to stop a crash-loop
        cannot be bypassed by dying in the middle of one."""
        store.claim(a_claim())

        outcome = store.begin_attempt("turn-1", owner_token="owner-a")

        assert outcome is ClaimOutcome.CLAIMED
        assert store.claim_for("turn-1").attempts == 2

    def test_it_climbs_once_per_resume(self, store) -> None:
        store.claim(a_claim())
        for _ in range(3):
            store.begin_attempt("turn-1", owner_token="owner-a")

        assert store.claim_for("turn-1").attempts == 4

    def test_another_owner_cannot_spend_an_attempt(self, store) -> None:
        store.claim(a_claim(owner="owner-a"))

        outcome = store.begin_attempt("turn-1", owner_token="owner-b")

        assert outcome is ClaimOutcome.HELD_BY_OTHER
        assert store.claim_for("turn-1").attempts == 1

    def test_the_cap_is_the_named_constant_rather_than_a_literal(self) -> None:
        """AC36/D9. A literal `10` at a call site does not satisfy this: the
        criterion names a constant so the number is changed in one place and found
        by whoever is asking why a turn stopped being retried."""
        import lore_eden.execution.claims as claims_module

        assert MAX_RESUME_ATTEMPTS == EXPECTED_CAP
        source = Path(claims_module.__file__).read_text(encoding="utf-8")
        assignment = re.search(r"^MAX_RESUME_ATTEMPTS\s*=\s*(\d+)", source, re.MULTILINE)

        assert assignment, "MAX_RESUME_ATTEMPTS is not a module-level constant"
        assert int(assignment.group(1)) == EXPECTED_CAP

    def test_the_cap_is_read_by_name_where_it_is_enforced(self) -> None:
        """The other half of AC36, and the failure the criterion actually names: a
        constant nothing reads is documentation, and the comparison is then
        against a literal that the assertion above cannot see."""
        import ast

        import lore_eden.execution.claims as claims_module

        parsed = ast.parse(Path(claims_module.__file__).read_text(encoding="utf-8"))
        reads = [
            node
            for node in ast.walk(parsed)
            if isinstance(node, ast.Name)
            and node.id == "MAX_RESUME_ATTEMPTS"
            and isinstance(node.ctx, ast.Load)
        ]

        assert reads, "MAX_RESUME_ATTEMPTS is defined and never read"

    def test_going_over_the_cap_is_refused_and_recorded_as_exhaustion(self, store) -> None:
        """AC36. A backend that can be evicted repeatedly must not crash-loop the
        scheduler, and the stop has to leave something behind saying why — a turn
        that silently stops being resumed is a turn nobody can diagnose."""
        store.claim(a_claim())
        for _ in range(MAX_RESUME_ATTEMPTS):
            store.begin_attempt("turn-1", owner_token="owner-a")

        outcome = store.begin_attempt("turn-1", owner_token="owner-a")

        assert outcome is ClaimOutcome.EXHAUSTED
        held = store.claim_for("turn-1")
        assert held is not None
        assert held.terminal, "nothing says why it stopped being resumed"
        assert "attempt" in held.terminal.lower() or "exhaust" in held.terminal.lower()

    def test_the_counter_is_reset_only_by_a_terminal(self, store) -> None:
        """AC34. Reset on anything else — a line of output, a successful read, a
        reconnect — and a turn that keeps nearly-finishing spends attempts for
        ever while the cap never bites."""
        store.claim(a_claim())
        store.begin_attempt("turn-1", owner_token="owner-a")
        assert store.claim_for("turn-1").attempts == 2

        store.clear("turn-1", owner_token="owner-a", terminal="finished")
        store.claim(a_claim())

        assert store.claim_for("turn-1").attempts == 1

    def test_a_resumed_turn_keeps_its_count_across_a_reopened_store(
        self, tmp_path
    ) -> None:
        """The file store's own case, and the reason there are two
        implementations: the counter is durable or it is decoration. A fresh store
        object over the same directory is what a recovering host actually has."""
        first = FileTurnClaimStore(tmp_path / "claims")
        first.claim(a_claim())
        first.begin_attempt("turn-1", owner_token="owner-a")

        second = FileTurnClaimStore(tmp_path / "claims")

        assert second.claim_for("turn-1").attempts == 2


# --------------------------------------------------------------------------- #
# AC32 - the durability limit, stated rather than implied
# --------------------------------------------------------------------------- #


class TestTheFileStoreSaysWhatItSurvives:
    def test_it_writes_through_os_replace(self, tmp_path, monkeypatch) -> None:
        """AC32. Observed on the path the store actually takes: a store can declare
        a temp path and write through a different one, and asserting the declared
        name alone passes while a reader sees half a record."""
        from lore_eden.execution import claim_stores as module

        store = FileTurnClaimStore(tmp_path / "claims")
        seen: list[tuple[Path, Path]] = []
        real = module.os.replace

        def recording(src, dst):
            seen.append((Path(src), Path(dst)))
            return real(src, dst)

        monkeypatch.setattr(module.os, "replace", recording)
        store.claim(a_claim())

        assert seen, "the claim was not written through a rename"
        source, destination = seen[-1]
        assert source != destination
        assert source.name.endswith(".tmp")

    def test_a_write_that_dies_before_the_rename_leaves_the_prior_claim(
        self, tmp_path, monkeypatch
    ) -> None:
        """Process death at the one instant that matters, reached without a signal
        so it is deterministic. Not a softening of the `SIGKILL` case — that lives
        in `test_execution_durability.py` and stays — this pins the consequence."""
        from lore_eden.execution import claim_stores as module

        store = FileTurnClaimStore(tmp_path / "claims")
        store.claim(a_claim(owner="owner-a"))
        monkeypatch.setattr(module.os, "replace", lambda src, dst: None)

        store.begin_attempt("turn-1", owner_token="owner-a")

        monkeypatch.undo()
        held = FileTurnClaimStore(tmp_path / "claims").claim_for("turn-1")
        assert held is not None
        assert held.attempts == 1
        assert held.owner_token == "owner-a"

    def test_the_docstring_says_process_death_and_not_power_loss(self) -> None:
        """AC32/D1. The limit is documented rather than implied, and in those
        words: `os.replace` is a POSIX rename covering process death; power loss
        would need an fsync of the file **and** its directory, which is not here.
        A later ticket that wants fsync changes this docstring in the same edit —
        the rule `capacity/file_store.py:14` already writes down."""
        from lore_eden.execution import claim_stores

        doc = " ".join(
            ((claim_stores.__doc__ or "") + (FileTurnClaimStore.__doc__ or "")).split()
        ).lower()

        assert "process death" in doc
        assert "power loss" in doc
        assert "fsync" in doc
        assert "os.replace" in doc
        # Distinguished, not merely both mentioned: a docstring claiming power
        # loss *is* covered would satisfy a bare membership check.
        assert re.search(r"(not|does not|without)[^.]{0,200}power loss", doc) or re.search(
            r"power loss[^.]{0,200}(not|no[t]? cover)", doc
        ), f"the docstring mentions power loss without saying it is uncovered: {doc!r}"

    def test_nothing_in_the_package_calls_fsync(self) -> None:
        """AC32. Named so that adding one is a deliberate change with a docstring
        update rather than a quiet strengthening of a documented contract — the
        convention `test_capacity_durability.py:298` already asserts for its own
        package."""
        package = Path(__file__).resolve().parents[1] / "lore_eden" / "execution"

        for path in sorted(package.rglob("*.py")):
            assert "fsync" not in path.read_text(encoding="utf-8"), path


# --------------------------------------------------------------------------- #
# The seam itself
# --------------------------------------------------------------------------- #


class TestTheStoreSeamPublishesTheGuardedWrite:
    def test_it_offers_no_load_save_pair_and_no_atomic_context(self) -> None:
        """`capacity/protocols.py`'s precedent, copied rather than redesigned: the
        conditional statement *is* the protocol. A `load`/`save` pair re-opens the
        window between checking the owner and taking the record."""
        from lore_eden.execution.claims import TurnClaimStore

        methods = sorted(
            name
            for name, member in vars(TurnClaimStore).items()
            if inspect.isfunction(member) and not name.startswith("_")
        )

        assert "load" not in methods
        assert "save" not in methods
        assert "atomic" not in methods
        assert {"claim", "claim_for", "claims", "clear", "begin_attempt"} <= set(methods)

    def test_the_owner_is_named_as_a_keyword_everywhere_it_is_checked(self) -> None:
        """Keyword-only, so a caller cannot transpose the turn and the owner and
        have the comparison still typecheck."""
        from lore_eden.execution.claims import TurnClaimStore

        for name in ("clear", "begin_attempt"):
            signature = inspect.signature(getattr(TurnClaimStore, name))
            keyword_only = [
                parameter
                for parameter, value in signature.parameters.items()
                if value.kind is inspect.Parameter.KEYWORD_ONLY
            ]
            assert "owner_token" in keyword_only, name

    def test_the_claim_separates_the_turn_from_who_is_running_it(self) -> None:
        """The same split `SupervisedRecord` makes, for the same reason: the
        discovery half can outlive the process, and only the owner token makes
        "this claim names the turn I am about to resume" provable."""
        fields = {item.name for item in dataclasses.fields(TurnClaim)}

        assert {"turn_id", "backend_id", "claimed_at"} <= fields
        assert {"owner_token", "attempts", "terminal"} <= fields
        assert "pid" not in fields, "a pid in the shared claim makes recovery local-only"


# --------------------------------------------------------------------------- #
# Two stores, one contract
# --------------------------------------------------------------------------- #


class TestBothStoresAnswerTheSameWay:
    def test_an_expired_looking_claim_is_not_silently_dropped(self, store) -> None:
        """R6's preserving default: an unexplained disappearance **keeps** the
        claim rather than dropping the work. A store that cleared on anything it
        did not recognise would turn a recoverable turn into a lost one."""
        store.claim(a_claim(claimed_at=NOON - timedelta(days=7)))

        assert store.claim_for("turn-1") is not None
        assert store.claims()

    def test_labels_are_the_backends_half_and_survive_a_round_trip(self, store) -> None:
        """Where a backend keeps what only it understands — a container id, a
        pgid — without any of it reaching the shared vocabulary."""
        store.claim(a_claim(labels={"container_id": "c0ffee"}))

        held = store.claim_for("turn-1")

        assert dict(held.labels) == {"container_id": "c0ffee"}
