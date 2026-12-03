"""The harness: the capability split, the reclaim ordering, and the store seam.

AC2 and AC3, spec R4 and R5.1. The defect each class here is named for:

- **Read-then-check-then-act.** ``InstanceManager.stop()`` does
  ``registry.get()``, then ``is_alive()``, then ``os.killpg()`` — three steps,
  no lock, no version predicate, against a ``put()`` that is
  temp-then-``os.replace`` with last writer winning. A store that reads,
  compares in Python and then writes reproduces that while passing a naive
  test, so the proving test (R4.4) mutates the stored token *between* the
  probe and the write and asserts zero signals were sent.
- **A capability every handle exposes.** opencode admits its orphan sweep
  behind ``if (lifecycle)`` (``packages/server/src/process.ts:112``) — the
  capability is the object the caller was handed, which is the right
  instrument, but it is still a runtime ``if`` inside the callee. Here it is
  the type of the handle: a ``SupervisorView`` has no ``reclaim`` attribute.
- **Killing what you cannot identify.** ``reclaim`` on ``UNKNOWN`` signals
  nothing and writes nothing.

The fake authority counts terminations rather than asserting that a method was
called: "it signalled nothing" is the observable property, and an interaction
assertion would still pass against an implementation that signalled twice.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from lore_eden.supervision import (
    FileSupervisionStore,
    InMemorySupervisionStore,
    Liveness,
    LivenessAnswer,
    LivenessReason,
    ReapingSupervisor,
    ReclaimOutcome,
    RecordChange,
    SupervisedRecord,
    SupervisionRecordStore,
    SupervisorView,
    reaping_supervisor,
    supervisor,
)

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


def a_record(**overrides: object) -> SupervisedRecord:
    fields: dict[str, object] = {
        "record_id": "work-1",
        "backend_id": "test-backend",
        "address": "http://127.0.0.1:8101",
        "declared_at": NOW,
        "labels": {"branch": "feat-x"},
        "identity_token": "probe=test|host=h|boot=b|pid=4242|start=1000",
        "record_version": 0,
    }
    return SupervisedRecord(**{**fields, **overrides})  # type: ignore[arg-type]


def an_answer(liveness: Liveness, reason: LivenessReason | None = None) -> LivenessAnswer:
    default = {
        Liveness.ALIVE: LivenessReason.IDENTITY_MATCHED,
        Liveness.DEAD: LivenessReason.OWNER_ABSENT,
        Liveness.UNKNOWN: LivenessReason.IDENTITY_UNPROVABLE,
    }[liveness]
    return LivenessAnswer(liveness=liveness, reason=reason or default, probed_at=NOW)


# -- doubles ---------------------------------------------------------------


@dataclass
class CountingAuthority:
    """Counts what it was asked to end. ``terminations`` is the assertion."""

    terminations: list[str] = field(default_factory=list)
    answer: bool = True

    def terminate(self, record: SupervisedRecord) -> bool:
        self.terminations.append(record.record_id)
        return self.answer


class RefusingAuthority:
    """An authority that fails the test if it is ever reached."""

    def terminate(self, record: SupervisedRecord) -> bool:
        raise AssertionError(f"nothing should have been signalled, but {record.record_id} was")


@dataclass
class ScriptedBackend:
    """A backend over a real store, with the liveness answer scripted.

    ``before_write`` runs between the liveness probe and the conditional write,
    which is the window the defect lives in: the pid is recycled, or another
    launcher overwrites the record, in exactly that gap.
    """

    store: SupervisionRecordStore
    answers: list[LivenessAnswer] = field(default_factory=list)
    before_write: object = None
    probes: list[str] = field(default_factory=list)

    def records(self) -> tuple[SupervisedRecord, ...]:
        return self.store.records()

    def record(self, record_id: str) -> SupervisedRecord | None:
        return self.store.record(record_id)

    def liveness(self, record: SupervisedRecord) -> LivenessAnswer:
        self.probes.append(record.record_id)
        return self.answers.pop(0) if self.answers else an_answer(Liveness.ALIVE)

    def reclaim_if_owned(self, record: SupervisedRecord, *, change: RecordChange) -> bool:
        if callable(self.before_write):
            self.before_write()
            self.before_write = None
        return self.store.reclaim_if_owned(
            record.record_id,
            identity_token=record.identity_token,
            expected_version=record.record_version,
            change=change,
        )


@pytest.fixture
def store() -> InMemorySupervisionStore:
    built = InMemorySupervisionStore()
    built.declare(a_record())
    return built


@pytest.fixture
def backend(store: InMemorySupervisionStore) -> ScriptedBackend:
    return ScriptedBackend(store=store)


# -- R5.1.1 / R5.1.4: the capability split --------------------------------


class TestWhatEachHandleCanDo:
    def test_a_view_can_look(self, backend: ScriptedBackend) -> None:
        view = supervisor(backend)

        assert [r.record_id for r in view.records()] == ["work-1"]
        assert view.record("work-1") is not None
        assert view.liveness("work-1").liveness is Liveness.ALIVE

    def test_a_view_cannot_reclaim_because_the_attribute_does_not_exist(
        self, backend: ScriptedBackend
    ) -> None:
        """AC3. Not a refusal at runtime — a read-only or embedded consumer is
        unable to reap by the shape of what it was handed, with no flag to set
        wrong. ``AttributeError`` is the right failure: it is a programming
        error at construction, not a runtime condition."""
        view = supervisor(backend)

        assert not hasattr(view, "reclaim")
        with pytest.raises(AttributeError):
            view.reclaim("work-1")  # type: ignore[attr-defined]

    def test_a_reaping_supervisor_is_a_view_that_was_also_handed_an_authority(
        self, backend: ScriptedBackend
    ) -> None:
        """So a consumer needing both reads and a reclaim holds one object, and
        a consumer needing only reads can be given the narrower type."""
        reaper = reaping_supervisor(CountingAuthority(), backend)

        assert isinstance(reaper, SupervisorView)
        assert isinstance(reaper, ReapingSupervisor)
        assert hasattr(reaper, "reclaim")

    @pytest.mark.parametrize("arguments", [(), (None,)])
    def test_it_cannot_be_constructed_with_no_authority_or_a_missing_one(
        self, backend: ScriptedBackend, arguments: tuple[object, ...]
    ) -> None:
        """R5.1.4: no default and no ``None`` accepted. A ``None`` that was
        accepted and then checked at the call site is the runtime ``if`` AC3
        objects to, one layer along."""
        with pytest.raises((TypeError, ValueError)):
            ReapingSupervisor(*arguments, backend)  # type: ignore[arg-type]

    def test_the_narrow_handle_is_what_a_reader_gets_from_the_plain_factory(
        self, backend: ScriptedBackend
    ) -> None:
        built = supervisor(backend)

        assert type(built) is SupervisorView


# -- R5.1.5: the reclaim ordering, step by step ---------------------------


class TestReclaimOnUnknown:
    """Step 1. ``UNKNOWN`` → ``REFUSED_UNKNOWN``; nothing written, nothing
    signalled. Killing what you cannot identify is opencode's
    SIGKILL-the-stranger failure, which is the whole reason AC1 exists."""

    def test_it_refuses_and_says_so(self, store: InMemorySupervisionStore) -> None:
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.UNKNOWN)])
        reaper = reaping_supervisor(RefusingAuthority(), backend)

        outcome = reaper.reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.REFUSED_UNKNOWN

    def test_it_signals_nothing(self, store: InMemorySupervisionStore) -> None:
        authority = CountingAuthority()
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.UNKNOWN)])

        reaping_supervisor(authority, backend).reclaim("work-1")

        assert authority.terminations == []

    def test_it_writes_nothing_so_the_record_survives_for_the_operator(
        self, store: InMemorySupervisionStore
    ) -> None:
        """A refusal that deleted the record would leave a possibly-live
        process holding a port with nothing naming it."""
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.UNKNOWN)])
        before = store.record("work-1")

        reaping_supervisor(RefusingAuthority(), backend).reclaim("work-1")

        assert store.record("work-1") == before

    def test_it_refuses_whatever_the_reason_for_the_unknown_was(
        self, store: InMemorySupervisionStore
    ) -> None:
        for reason in (
            LivenessReason.NO_TOKEN,
            LivenessReason.MALFORMED_TOKEN,
            LivenessReason.FOREIGN_HOST,
            LivenessReason.IDENTITY_UNPROVABLE,
        ):
            backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.UNKNOWN, reason)])

            outcome = reaping_supervisor(RefusingAuthority(), backend).reclaim("work-1")

            assert outcome.outcome is ReclaimOutcome.REFUSED_UNKNOWN, reason


class TestReclaimOnDead:
    """Step 2. ``DEAD`` → take the record, and do **not** call the authority:
    there is nothing there to signal, and signalling a pid proved recycled is
    the defect itself."""

    def test_it_takes_the_record_and_reports_it_was_already_gone(
        self, store: InMemorySupervisionStore
    ) -> None:
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.DEAD)])

        outcome = reaping_supervisor(RefusingAuthority(), backend).reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.ALREADY_GONE
        assert store.record("work-1") is None

    def test_it_never_reaches_the_authority(self, store: InMemorySupervisionStore) -> None:
        authority = CountingAuthority()
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.DEAD)])

        reaping_supervisor(authority, backend).reclaim("work-1")

        assert authority.terminations == []

    def test_a_record_another_writer_took_first_is_not_owned(
        self, store: InMemorySupervisionStore
    ) -> None:
        backend = ScriptedBackend(
            store=store,
            answers=[an_answer(Liveness.DEAD)],
            before_write=lambda: store.declare(a_record(identity_token="someone-elses")),
        )

        outcome = reaping_supervisor(RefusingAuthority(), backend).reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.NOT_OWNED


class TestReclaimOnAlive:
    """Step 3. ``ALIVE`` → the conditional write **first**, and the authority
    only if it succeeded. The ordering is the criterion: taking the record is
    how this process establishes it owns the thing it is about to signal."""

    def test_it_takes_the_record_then_terminates(self, store: InMemorySupervisionStore) -> None:
        authority = CountingAuthority()
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.ALIVE)])

        outcome = reaping_supervisor(authority, backend).reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.RECLAIMED
        assert authority.terminations == ["work-1"]
        assert store.record("work-1") is None

    def test_a_failed_write_means_the_authority_is_never_called(
        self, store: InMemorySupervisionStore
    ) -> None:
        """**R4.4, the proving test.** The stored token changes between the
        probe and the write — a pid recycled, or a second launcher overwriting
        the record — and this is the window opencode's last-writer-wins
        registration file leaves wide open. A test asserting merely that a
        check happened does not prove the fix; this one asserts that *zero
        signals were sent* when the check failed."""
        authority = CountingAuthority()
        backend = ScriptedBackend(
            store=store,
            answers=[an_answer(Liveness.ALIVE)],
            before_write=lambda: store.declare(a_record(identity_token="a-different-process")),
        )

        outcome = reaping_supervisor(authority, backend).reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.NOT_OWNED
        assert authority.terminations == []

    def test_a_record_whose_version_moved_under_it_is_not_owned(
        self, store: InMemorySupervisionStore
    ) -> None:
        """The same window, reached the other way: the token is unchanged but
        something else has written the record since it was read."""
        authority = CountingAuthority()
        held = store.record("work-1")
        assert held is not None
        backend = ScriptedBackend(
            store=store,
            answers=[an_answer(Liveness.ALIVE)],
            before_write=lambda: store.declare(replace(held, record_version=held.record_version + 1)),
        )

        outcome = reaping_supervisor(authority, backend).reclaim("work-1")

        assert outcome.outcome is ReclaimOutcome.NOT_OWNED
        assert authority.terminations == []

    def test_the_liveness_probe_runs_before_the_write(
        self, store: InMemorySupervisionStore
    ) -> None:
        """Stated as its own test because the inverse — write, then probe —
        would pass every assertion above while taking the record of a process
        it had not yet identified."""
        order: list[str] = []
        backend = ScriptedBackend(
            store=store,
            answers=[an_answer(Liveness.ALIVE)],
            before_write=lambda: order.append("write"),
        )
        backend.probes = order  # the backend appends "work-1" when it probes

        reaping_supervisor(CountingAuthority(), backend).reclaim("work-1")

        assert order == ["work-1", "write"]


class TestReclaimOfSomethingThatIsNotThere:
    def test_an_unknown_record_id_is_not_owned_and_signals_nothing(
        self, backend: ScriptedBackend
    ) -> None:
        authority = CountingAuthority()

        outcome = reaping_supervisor(authority, backend).reclaim("never-declared")

        assert outcome.outcome is ReclaimOutcome.NOT_OWNED
        assert authority.terminations == []


# -- R4.5: one conformance suite, both stores ----------------------------


@pytest.fixture(params=["memory", "file"])
def conforming_store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[object]:
    """R4.5. The same cases against both stores, so one call cannot have two
    answers on two hosts — the reason ``capacity`` has a conformance suite."""
    if request.param == "memory":
        yield InMemorySupervisionStore()
    else:
        yield FileSupervisionStore(tmp_path / "supervision")


class TestEveryStoreAnswersTheSameWay:
    def test_a_declared_record_reads_back_whole(self, conforming_store) -> None:
        declared = a_record()
        conforming_store.declare(declared)

        read = conforming_store.record("work-1")

        assert read is not None
        assert read.record_id == declared.record_id
        assert read.address == declared.address
        assert read.identity_token == declared.identity_token
        assert dict(read.labels) == dict(declared.labels)

    def test_an_undeclared_record_is_none_rather_than_an_error(self, conforming_store) -> None:
        """``None`` means "no such record". A store that raised would make a
        listing fail on one missing file."""
        assert conforming_store.record("nothing-here") is None

    def test_records_lists_what_was_declared(self, conforming_store) -> None:
        conforming_store.declare(a_record(record_id="work-1"))
        conforming_store.declare(a_record(record_id="work-2"))

        assert sorted(r.record_id for r in conforming_store.records()) == ["work-1", "work-2"]

    def test_the_matching_token_and_version_takes_the_record(self, conforming_store) -> None:
        conforming_store.declare(a_record())

        taken = conforming_store.reclaim_if_owned(
            "work-1",
            identity_token="probe=test|host=h|boot=b|pid=4242|start=1000",
            expected_version=0,
            change=RecordChange(remove=True),
        )

        assert taken is True
        assert conforming_store.record("work-1") is None

    def test_a_mismatched_token_takes_nothing_and_writes_nothing(self, conforming_store) -> None:
        """AC2: a record with no usable token is discovery data, not ownership."""
        conforming_store.declare(a_record())
        before = conforming_store.record("work-1")

        taken = conforming_store.reclaim_if_owned(
            "work-1",
            identity_token="probe=test|host=h|boot=b|pid=9999|start=1000",
            expected_version=0,
            change=RecordChange(remove=True),
        )

        assert taken is False
        assert conforming_store.record("work-1") == before

    def test_a_mismatched_version_takes_nothing_even_with_the_right_token(
        self, conforming_store
    ) -> None:
        """Both halves of the predicate are load-bearing. The token answers
        "is this the same process"; the version answers "has the record moved
        since I read it"."""
        conforming_store.declare(a_record())

        taken = conforming_store.reclaim_if_owned(
            "work-1",
            identity_token="probe=test|host=h|boot=b|pid=4242|start=1000",
            expected_version=7,
            change=RecordChange(remove=True),
        )

        assert taken is False
        assert conforming_store.record("work-1") is not None

    def test_a_record_that_is_not_there_is_not_owned(self, conforming_store) -> None:
        taken = conforming_store.reclaim_if_owned(
            "never-declared",
            identity_token="anything",
            expected_version=0,
            change=RecordChange(remove=True),
        )

        assert taken is False

    def test_a_successful_change_that_keeps_the_record_bumps_its_version(
        self, conforming_store
    ) -> None:
        """So a second holder of the same read cannot take it afterwards —
        which is the only thing that makes the version half mean anything."""
        conforming_store.declare(a_record())
        token = "probe=test|host=h|boot=b|pid=4242|start=1000"

        first = conforming_store.reclaim_if_owned(
            "work-1", identity_token=token, expected_version=0, change=RecordChange(note="taken")
        )
        again = conforming_store.reclaim_if_owned(
            "work-1", identity_token=token, expected_version=0, change=RecordChange(note="twice")
        )

        assert (first, again) == (True, False)
        remaining = conforming_store.record("work-1")
        assert remaining is not None and remaining.record_version == 1

    def test_only_one_of_two_racing_takers_wins(self, conforming_store) -> None:
        """The whole point of the conditional statement. Sequential here rather
        than threaded: two callers holding the same read is the state the
        predicate exists for, and threading it adds flake without adding a
        case."""
        conforming_store.declare(a_record())
        token = "probe=test|host=h|boot=b|pid=4242|start=1000"
        change = RecordChange(remove=True)

        results = [
            conforming_store.reclaim_if_owned(
                "work-1", identity_token=token, expected_version=0, change=change
            )
            for _ in range(2)
        ]

        assert results == [True, False]

    def test_declaring_over_an_existing_record_replaces_it(self, conforming_store) -> None:
        conforming_store.declare(a_record(address="http://127.0.0.1:1"))
        conforming_store.declare(a_record(address="http://127.0.0.1:2"))

        read = conforming_store.record("work-1")

        assert read is not None and read.address == "http://127.0.0.1:2"


def test_the_file_store_holds_the_comparison_and_the_write_in_one_lock(
    tmp_path: Path,
) -> None:
    """R4.3. A file store that reads, compares in Python and then writes
    *without holding the lock across both* reproduces the defect while passing
    every case above. Checked structurally, because the race is not reachable
    from one process: the lock must be taken before the record is read.
    """
    import ast
    import inspect

    source = inspect.getsource(FileSupervisionStore.reclaim_if_owned)
    tree = ast.parse(source.strip().replace("\n    ", "\n"))
    withs = [node for node in ast.walk(tree) if isinstance(node, ast.With)]

    assert withs, "reclaim_if_owned takes no lock at all"
    body = ast.dump(withs[0])
    assert "identity_token" in body, "the token comparison is outside the lock"


# -- what the ordering looks like on the second press ---------------------


class TestReclaimingTheSameThingTwice:
    """Order dependency, which none of the cases above reach: every one of them
    reclaims once against a freshly declared record. A second press is not
    hypothetical — the UI's in-flight set (R8.3.1) exists because it happens,
    and a stop retried after a timeout arrives at exactly this state.
    """

    def test_the_second_reclaim_is_not_owned_and_signals_nothing(
        self, store: InMemorySupervisionStore
    ) -> None:
        """The record is gone, so there is nothing left to own — and nothing
        left to signal. An implementation that probed, found the pid absent and
        went on to call the authority anyway would signal a pid it had just
        proved belongs to nobody it knows."""
        authority = CountingAuthority()
        backend = ScriptedBackend(
            store=store, answers=[an_answer(Liveness.ALIVE), an_answer(Liveness.ALIVE)]
        )
        reaper = reaping_supervisor(authority, backend)

        first = reaper.reclaim("work-1")
        second = reaper.reclaim("work-1")

        assert first.outcome is ReclaimOutcome.RECLAIMED
        assert second.outcome is ReclaimOutcome.NOT_OWNED
        assert authority.terminations == ["work-1"], "the second press signalled again"

    def test_a_refused_unknown_can_be_retried_once_the_probe_can_answer(
        self, store: InMemorySupervisionStore
    ) -> None:
        """R5.4.4 maps the refusal to ``retryable=True``, which is a promise
        about this sequence: the same call, against the same record, after a
        probe that can answer. A refusal that had written or cleared anything
        would make the retry a ``NOT_OWNED`` instead."""
        authority = CountingAuthority()
        backend = ScriptedBackend(
            store=store, answers=[an_answer(Liveness.UNKNOWN), an_answer(Liveness.ALIVE)]
        )
        reaper = reaping_supervisor(authority, backend)

        refused = reaper.reclaim("work-1")
        resolved = reaper.reclaim("work-1")

        assert refused.outcome is ReclaimOutcome.REFUSED_UNKNOWN
        assert resolved.outcome is ReclaimOutcome.RECLAIMED
        assert authority.terminations == ["work-1"]


class TestWhatTheOutcomeCarriesBack:
    """``ReclaimedRecord`` is the only thing the caller is handed, and
    ``instances`` has to build a 409 and an operator-facing sentence out of it
    (R5.4.3, R5.2.4). Every test above reads ``.outcome`` alone, so the other
    two fields are unasserted — and a verdict hard-coded to one value, or a
    record id dropped, is invisible to all of them.
    """

    @pytest.mark.parametrize(
        ("scripted", "outcome", "liveness"),
        [
            pytest.param(Liveness.UNKNOWN, ReclaimOutcome.REFUSED_UNKNOWN, Liveness.UNKNOWN,
                         id="refused"),
            pytest.param(Liveness.DEAD, ReclaimOutcome.ALREADY_GONE, Liveness.DEAD,
                         id="already-gone"),
            pytest.param(Liveness.ALIVE, ReclaimOutcome.RECLAIMED, Liveness.ALIVE, id="reclaimed"),
        ],
    )
    def test_it_names_the_record_and_the_verdict_that_decided_it(
        self,
        store: InMemorySupervisionStore,
        scripted: Liveness,
        outcome: ReclaimOutcome,
        liveness: Liveness,
    ) -> None:
        backend = ScriptedBackend(store=store, answers=[an_answer(scripted)])

        reclaimed = reaping_supervisor(CountingAuthority(), backend).reclaim("work-1")

        assert reclaimed.record_id == "work-1"
        assert reclaimed.outcome is outcome
        assert reclaimed.liveness is liveness

    def test_an_authority_that_could_not_signal_does_not_put_the_record_back(
        self, store: InMemorySupervisionStore
    ) -> None:
        """``terminate`` answers a ``bool`` (R5.1.3) and ``EPERM`` on a group
        we no longer own is a real ``False``. The record has already been
        taken by then, and re-declaring it — or raising — would leave the
        operator a row whose process may be gone and whose Stop just failed.
        The answer is reported, not policed, which is what the authority's
        return type is for.
        """
        authority = CountingAuthority(answer=False)
        backend = ScriptedBackend(store=store, answers=[an_answer(Liveness.ALIVE)])

        reclaimed = reaping_supervisor(authority, backend).reclaim("work-1")

        assert authority.terminations == ["work-1"]
        assert reclaimed.outcome is ReclaimOutcome.RECLAIMED
        assert store.record("work-1") is None


# -- R4.5 again: two conformance holes the suite leaves open --------------


class TestNoStoreHandsOutAHandleToItsOwnState:
    """R4.2's closing clause is "no method that returns a mutable handle to a
    record". ``SupervisedRecord`` being frozen covers the record; it does not
    cover the *mapping inside it* or the collection ``records()`` returns, and
    those are where the two stores diverge: the file store round-trips through
    JSON and cannot alias, while an in-memory store that keeps the object it
    was handed aliases by default. A conformance suite exists so one call
    cannot have two answers on two hosts.
    """

    def test_mutating_the_labels_that_were_declared_does_not_reach_the_store(
        self, conforming_store
    ) -> None:
        labels = {"branch": "feat-x"}
        conforming_store.declare(a_record(labels=labels))

        labels["branch"] = "main"
        labels["injected"] = "yes"

        read = conforming_store.record("work-1")
        assert read is not None
        assert dict(read.labels) == {"branch": "feat-x"}

    def test_the_labels_a_reader_is_handed_cannot_be_written_through(
        self, conforming_store
    ) -> None:
        conforming_store.declare(a_record())
        read = conforming_store.record("work-1")
        assert read is not None

        with pytest.raises((TypeError, AttributeError)):
            read.labels["branch"] = "main"  # type: ignore[index]

    def test_records_hands_back_a_sequence_a_caller_cannot_edit(
        self, conforming_store
    ) -> None:
        """R4.2 annotates it ``tuple[SupervisedRecord, ...]``. A store
        returning its own ``list`` lets a caller delete a record from the
        registry with no write and no lock."""
        conforming_store.declare(a_record())

        listed = conforming_store.records()

        assert isinstance(listed, tuple)
        assert len(conforming_store.records()) == 1


# -- the race the structural test said was out of reach -------------------

#: One taker, in its own interpreter. Prints exactly one line: the answer the
#: store gave it, or ``raised:<class>`` if it did not get an answer at all.
_TAKER = """
import sys, time
from pathlib import Path
from lore_eden.supervision import FileSupervisionStore, RecordChange

root, token, go, ready = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
store = FileSupervisionStore(root)
# Announce, then spin without sleeping: interpreter start-up is tens of
# milliseconds and staggered, which is long enough for an unlocked store to
# finish its whole read-compare-write before the next process has read. The
# parent waits for every announcement before it writes `go`, so what is being
# raced is the store and not the process launcher.
ready.write_text("here")
deadline = time.monotonic() + 60
while not go.exists() and time.monotonic() < deadline:
    pass
try:
    taken = store.reclaim_if_owned(
        "work-1", identity_token=token, expected_version=0, change=RecordChange(remove=True)
    )
except BaseException as exc:
    print(f"raised:{type(exc).__name__}")
else:
    print(taken)
"""

_RACERS = 6

posix_only = pytest.mark.skipif(os.name != "posix", reason="needs flock across processes")


@posix_only
def test_only_one_of_six_processes_takes_the_record(tmp_path: Path) -> None:
    """R4.3's claim, driven rather than read.

    ``test_the_file_store_holds_the_comparison_and_the_write_in_one_lock``
    asserts the shape of the source "because the race is not reachable from
    one process" — which is true, and is also why a structural test is the
    weakest of the three kinds here: it passes against a ``with`` that holds
    the wrong lock, an advisory lock on a file each process creates for itself,
    or a lock released between the comparison and the write.

    From six processes the race *is* reachable, and it is the real one: this
    machine runs several agents against one registry, and two of them pressing
    Stop on the same instance is the state the whole conditional write exists
    for. Exactly one may be told it took the record — the one that then
    signals. Two Trues is two SIGTERMs, the second at a pid already recycled.

    Every child must also come back with an *answer*: a store that reads,
    compares and then unlinks without holding a lock across all three does not
    usually produce two Trues, it produces one ``FileNotFoundError`` inside the
    loser — an exception out of a listing, which is the failure mode R3's
    unreadable-entry row exists to prevent.
    """
    store = FileSupervisionStore(tmp_path / "supervision")
    declared = a_record()
    store.declare(declared)
    go = tmp_path / "go"

    children = [
        subprocess.Popen(  # noqa: S603 - fixed argv
            [
                sys.executable,
                "-c",
                _TAKER,
                str(store.root),
                declared.identity_token,
                str(go),
                str(tmp_path / f"ready-{index}"),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index in range(_RACERS)
    ]
    deadline = time.monotonic() + 60
    while (
        sum(1 for index in range(_RACERS) if (tmp_path / f"ready-{index}").exists()) < _RACERS
        and time.monotonic() < deadline
    ):
        time.sleep(0.005)
    go.write_text("now", encoding="utf-8")
    answers = []
    for child in children:
        out, err = child.communicate(timeout=60)
        assert child.returncode == 0, f"a taker died: {err}"
        answers.append(out.strip())

    assert sorted(answers) == ["False"] * (_RACERS - 1) + ["True"], answers
    assert store.record("work-1") is None
