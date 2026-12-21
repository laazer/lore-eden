"""The engine: who gets to start, in what order, and what happens when it cannot tell.

R5, R6 and R8.

Three things are asserted structurally rather than behaviourally, because the
behavioural version is either unprovable or passes while the defect is live:

- ``HELD`` is written in exactly one function, so there is one granter;
- nothing on the reclaim path can spawn a process, which is what "an expired
  lease is reclaimable without stopping containers" actually means — the ledger
  does not own the containers and cannot promise they keep running;
- ``LedgerUnavailable`` is caught at the public entry points and nowhere else,
  so a bug inside the engine cannot be laundered into "the board is down".

Every contention case asserts a **conserved quantity** — grants equal the
ceiling, held equals the ceiling — never a timing and never a winner. A test
that asserts "thread 3 won" is wrong even when it passes.
"""

from __future__ import annotations

import ast
import threading
import typing
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from lore_eden.capacity import (
    DOCKER_POOL_ID,
    HOST_POOL_ID,
    CapacityBoard,
    CapacityProbe,
    CapacitySettings,
    Claim,
    ClaimOutcome,
    DenialReason,
    EndReason,
    InMemoryCapacityStore,
    LeaseRecord,
    LedgerUnavailable,
    PoolRecord,
    Reservation,
    UnusableLedgerPolicy,
)
from lore_eden.capacity import outcomes as outcomes_module
from lore_eden.supervision import Liveness

REPO = Path(__file__).resolve().parents[2]
BOARD_MODULE = REPO / "python" / "lore_eden" / "capacity" / "board.py"

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

#: Four one-cpu slots, so "the ceiling" and "the slot count" are one number.
FOUR_SLOTS = CapacitySettings(
    ceiling_cpus=4.0,
    ceiling_memory_mb=4096,
    max_leases=4,
    default_ttl_seconds=900,
    poll_after_seconds=7,
)


class RefusesToBeAsked:
    """A ``CeilingSource`` that fails the test if anything calls it."""

    def probe(self) -> CapacityProbe:  # pragma: no cover - the assertion is that it is not reached
        raise AssertionError("the ceiling was probed on a path that must not probe")


class LetEveryonePass:
    """A permissive ``PassRule``. The one argument that changes head-of-line."""

    def may_pass(self, *, head: LeaseRecord, claim: LeaseRecord, pool: PoolRecord) -> bool:
        return True


class StoppedClock:
    """A clock a test moves by hand, including backwards."""

    def __init__(self, at: datetime = NOON) -> None:
        self.now = at

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now = self.now + timedelta(**kwargs)


class UnreachableStore:
    """Every method raises. Nothing about the board's own logic is exercised —
    which is the point: the outcome must come from the policy on the claim."""

    LEDGER = "the host board"
    BOOM = "the ledger file is on a volume that is not mounted"

    def __getattr__(self, name: str):
        def raise_it(*args: object, **kwargs: object):
            raise LedgerUnavailable(self.BOOM, ledger_name=self.LEDGER)

        return raise_it


def claim(label: str, **kwargs) -> Claim:
    payload: dict[str, Any] = {
        "holder_label": label,
        "on_unusable_ledger": UnusableLedgerPolicy.REFUSE,
        "cpus": 1.0,
        "memory_mb": 1024,
    }
    payload.update(kwargs)
    return Claim(**payload)


@pytest.fixture
def clock() -> StoppedClock:
    return StoppedClock()


@pytest.fixture
def board(clock: StoppedClock) -> CapacityBoard:
    built = CapacityBoard(
        InMemoryCapacityStore(),
        settings=FOUR_SLOTS,
        ceiling_source=RefusesToBeAsked(),
        clock=clock,
        holder_liveness=lambda pid, pgid: Liveness.DEAD,
    )
    built.refresh_ceiling(HOST_POOL_ID)
    return built


def board_source() -> ast.Module:
    return ast.parse(BOARD_MODULE.read_text(encoding="utf-8"))


def functions(tree: ast.Module) -> Iterator[ast.FunctionDef]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


# ---- admission ----------------------------------------------------------


class TestWhatAClaimGetsBack:
    def test_a_grant_carries_its_lease_and_its_expiry(self, board, clock) -> None:
        answer = board.reserve(claim("first"))

        assert answer.outcome is ClaimOutcome.GRANTED
        assert answer.granted is True
        assert answer.lease_id
        assert answer.expires_at == clock.now + timedelta(seconds=900)

    def test_a_queued_claim_reports_its_place_and_a_non_zero_poll(self, board) -> None:
        for index in range(4):
            assert board.reserve(claim(f"holder-{index}")).granted

        queued = board.reserve(claim("fifth"))

        assert queued.outcome is ClaimOutcome.QUEUED
        assert queued.position > 0
        assert queued.poll_after_seconds == 7
        # `None` means unknown. 0 would read as "soon", which is the one answer
        # a caller cannot act on correctly.
        assert queued.estimated_wait_seconds is None

    def test_queued_and_denied_are_different_answers(self, board) -> None:
        """A claim larger than the whole ceiling can never be granted, and
        parking it in line would block the head forever."""
        too_big = board.reserve(claim("enormous", cpus=99.0, memory_mb=99_999))

        assert too_big.outcome is ClaimOutcome.DENIED
        assert too_big.denial_reason is DenialReason.EXCEEDS_CAPACITY
        assert too_big.shortfalls

    def test_an_unmeasured_ceiling_refuses_with_its_own_reason(self) -> None:
        """"Nobody has measured this machine" and "the machine is full" are
        different facts. ``UNKNOWN`` must be distinguishable from
        ``exceeds_capacity`` without parsing a message."""
        unmeasured = CapacityBoard(InMemoryCapacityStore(), settings=CapacitySettings())

        answer = unmeasured.reserve(claim("anything", cpus=0.1, memory_mb=1))

        assert answer.outcome is ClaimOutcome.DENIED
        assert answer.denial_reason is DenialReason.CEILING_UNKNOWN
        assert answer.denial_reason is not DenialReason.EXCEEDS_CAPACITY

    def test_nothing_is_granted_against_a_zero_ceiling(self) -> None:
        unmeasured = CapacityBoard(InMemoryCapacityStore(), settings=CapacitySettings())

        unmeasured.reserve(claim("anything"))

        assert unmeasured.status().held == ()


class TestQueueOrderIsPreserved:
    def test_waiters_reach_held_in_position_order(self, board) -> None:
        """Asserted deterministically, by releasing holders one at a time and
        naming who was promoted, rather than by racing and reading the order
        threads happened to return in. The conserved quantity the threaded case
        asserts is the count; the *order* is a property of the queue and is
        provable without contention.
        """
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        waiters = [board.reserve(claim(f"waiter-{index}")) for index in range(3)]
        assert [answer.outcome for answer in waiters] == [ClaimOutcome.QUEUED] * 3
        assert [answer.position for answer in waiters] == sorted(
            answer.position for answer in waiters
        )

        promoted: list[str] = []
        for holder in holders[:3]:
            promoted.extend(board.release(holder.lease_id).promoted)

        assert promoted == [answer.lease_id for answer in waiters]

    def test_the_queue_is_ordered_by_position_not_by_arrival_into_storage(self, board) -> None:
        """``UPDATE … RETURNING`` emits rows in an arbitrary order, so a queue
        that trusted row order would serve out of turn. The order comes from the
        stored ``position`` and nothing else."""
        for index in range(4):
            board.reserve(claim(f"holder-{index}"))
        for index in range(3):
            board.reserve(claim(f"waiter-{index}"))

        waiting = board.status().waiting

        assert [lease.position for lease in waiting] == sorted(lease.position for lease in waiting)

    def test_a_head_that_does_not_fit_blocks_the_small_claims_behind_it(self, board) -> None:
        """Head-of-line. Skipping is how a stream of light claims starves a
        heavy one forever, so the walk stops at the first waiter that does not
        fit rather than looking past it for something smaller."""
        holder = board.reserve(claim("holder", cpus=3.0, memory_mb=3072))
        assert holder.granted
        big_head = board.reserve(claim("big-head", cpus=2.0, memory_mb=2048))
        assert big_head.outcome is ClaimOutcome.QUEUED

        behind = [board.reserve(claim(f"small-{index}", cpus=0.5, memory_mb=256)) for index in range(3)]

        assert [answer.outcome for answer in behind] == [ClaimOutcome.QUEUED] * 3
        assert board.status().pools[0].held_cpus == 3.0

    def test_the_blocked_head_is_granted_as_soon_as_enough_is_released(self, board) -> None:
        holder = board.reserve(claim("holder", cpus=3.0, memory_mb=3072))
        big_head = board.reserve(claim("big-head", cpus=2.0, memory_mb=2048))
        for index in range(3):
            board.reserve(claim(f"small-{index}", cpus=0.5, memory_mb=256))

        released = board.release(holder.lease_id)

        assert big_head.lease_id in released.promoted
        assert big_head.lease_id in {lease.lease_id for lease in board.status().held}

    def test_a_permissive_pass_rule_is_the_only_way_past_the_head(self, clock) -> None:
        """The same test as above, one argument different. That is what proves
        the rule is the seam rather than an accident of ordering: with the
        default nobody passes, and with a permissive rule the small claims are
        granted while the head still waits."""
        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=FOUR_SLOTS,
            ceiling_source=RefusesToBeAsked(),
            pass_rule=LetEveryonePass(),
            clock=clock,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        assert board.reserve(claim("holder", cpus=3.0, memory_mb=3072)).granted
        big_head = board.reserve(claim("big-head", cpus=2.0, memory_mb=2048))
        assert big_head.outcome is ClaimOutcome.QUEUED

        passed = board.reserve(claim("small", cpus=0.5, memory_mb=256))

        assert passed.outcome is ClaimOutcome.GRANTED
        waiting = {lease.lease_id for lease in board.status().waiting}
        assert big_head.lease_id in waiting

    def test_held_is_assigned_in_exactly_one_function(self) -> None:
        """One granter. Two would be two places a double-booking could hide,
        and the drain's book-then-compare-and-set-then-refund ordering only
        holds if nothing else writes the status."""
        granters = sorted(
            node.name
            for node in functions(board_source())
            if _writes_held(node)
        )

        assert len(granters) == 1, f"more than one function writes HELD: {granters}"

    def test_the_queue_does_not_lose_a_claimant_that_arrived_mid_drain(self, board) -> None:
        """The head is re-read on every pass rather than walked from one
        snapshot. A snapshot misses a claimant that arrived during this drain —
        measured in the source project as a free slot beside a waiting lease
        with nobody left to drain, in 3 of 40 eight-way runs."""
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        late = board.reserve(claim("late"))
        assert late.outcome is ClaimOutcome.QUEUED

        board.release(holders[0].lease_id)

        assert late.lease_id in {lease.lease_id for lease in board.status().held}


class TestUnderRealContentionOnOneSqliteFile:
    """Eight threads, one file, and only conserved quantities asserted.

    Note what is *not* asserted: that eight calls to ``reserve`` return
    ``GRANTED`` exactly M times. A thread's own drain serves the head of the
    line, which may be a peer's waiter, so a thread can be promoted by somebody
    else's drain and read its own lease as still waiting. That is a stale read
    which its next poll corrects, not an error — and a test that demanded
    otherwise would be asserting a scheduling order.

    Nor is it asserted that the M held leases are the M *lowest* positions.
    Taking a place in line and joining the line are two statements — an atomic
    increment cannot also insert a row — so a thread that has taken position 1
    and not yet written its record is not in the queue, and cannot block anyone
    while it is not there. Head-of-line is a property of the claims actually in
    the line, and it is asserted deterministically in
    ``test_waiters_reach_held_in_position_order`` rather than raced for here.

    What must hold is timing-free: exactly M leases are held, the pool totals
    agree with the lease records, no two claimants hold the same place in line,
    and **every** answer that said ``GRANTED`` names a lease that really is
    held. That last one is the failure the source project measured in 5 of 12
    eight-way runs — telling somebody they may start containers on capacity they
    do not hold.
    """

    def test_eight_threads_against_three_slots_hold_exactly_three(self, tmp_path) -> None:
        from lore_eden.store.sql import SqlCapacityStore
        from sqlmodel import Session, SQLModel, create_engine

        slots = 3
        settings = CapacitySettings(
            ceiling_cpus=float(slots), ceiling_memory_mb=slots * 1024, max_leases=slots
        )
        engine = create_engine(f"sqlite:///{tmp_path / 'board.db'}")
        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            CapacityBoard(SqlCapacityStore(session), settings=settings).refresh_ceiling(HOST_POOL_ID)

        answers: list[Any] = []
        failures: list[BaseException] = []
        guard = threading.Lock()
        barrier = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=30)
                with Session(engine) as session:
                    board = CapacityBoard(SqlCapacityStore(session), settings=settings)
                    answer = board.reserve(claim(f"thread-{index}"))
                with guard:
                    answers.append(answer)
            except BaseException as exc:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        assert not failures, f"contention raised rather than queueing: {failures}"
        assert len(answers) == 8

        # Over-booking is asserted on the state the threads left, because it is
        # the dangerous direction and is timing-free.
        with Session(engine) as session:
            arrived = CapacityBoard(SqlCapacityStore(session), settings=settings).status()
        assert len(arrived.held) <= slots, "the ceiling was over-booked"

        # Then the board is settled before "exactly M" is asserted, and that is
        # not a softening — it is what makes the assertion true of the *board*
        # rather than of a scheduling order.
        #
        # Taking a place in line and joining the line are two statements, so a
        # thread whose `put_lease` lands after the last peer's drain has
        # finished sits in the queue with a free slot beside it and nobody left
        # to drain. Re-reading the head inside the drain — which the board does
        # — cannot close that: the race is *between* the last drain returning
        # and the last record landing, not inside one pass. The next poll
        # corrects it, which is exactly the stale read this class's own
        # docstring accepts in the other direction.
        #
        # Reproduced at test-break: green 6 runs of 6 on an idle machine, red 1
        # run in 3 beside the rest of the capacity suite, with 2 of 3 slots
        # held and a waiter behind a free one. Asserted as it was, "grant
        # exactly M" was a claim about which thread wrote last.
        with Session(engine) as session:
            board = CapacityBoard(SqlCapacityStore(session), settings=settings)
            board.drain()
            status = board.status()

        held = {lease.lease_id: lease for lease in status.held}
        assert len(held) == slots, "the ceiling was over- or under-booked"
        assert status.pools[0].held_count == slots
        assert status.pools[0].held_cpus == float(slots)
        assert status.pools[0].reconciled is True, "the totals drifted from the lease records"

        # Every lease on the board has a distinct place in line, and nothing
        # was handed the same one twice.
        places = [lease.position for lease in [*status.held, *status.waiting]]
        assert len(set(places)) == len(places) == 8

        # Nothing over-reported: every GRANTED answer names a lease that is held.
        for answer in answers:
            if answer.granted:
                assert answer.lease_id in held
        assert len([answer for answer in answers if answer.granted]) <= slots
        engine.dispose()


# ---- reclamation --------------------------------------------------------


class TestAnExpiredLeaseIsReclaimableWithoutStoppingContainers:
    def test_the_reclaim_path_cannot_spawn_a_process(self) -> None:
        """"Without stopping containers" could be read as "and the containers
        keep running", which this ledger cannot guarantee — it does not own
        them. So it is read as *the reclaim path has no ability to stop a
        container*, and this is the proof."""
        forbidden = {"subprocess", "signal", "multiprocessing", "shutil"}
        tree = board_source()
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        assert not forbidden & imported, f"the board imports {forbidden & imported}"
        # Dotted names from the tree rather than a substring scan over the
        # file, so the module's own docstring may explain the rule without
        # tripping it.
        called = {
            f"{inner.value.id}.{inner.attr}"
            for inner in ast.walk(tree)
            if isinstance(inner, ast.Attribute) and isinstance(inner.value, ast.Name)
        }
        assert not called & {"os.system", "os.popen", "os.execv", "os.fork", "shutil.which"}

    def test_one_call_ends_it_refunds_it_and_promotes_the_next_waiter(self, board, clock) -> None:
        holders = [board.reserve(claim(f"holder-{index}", holder_pid=0)) for index in range(4)]
        waiter = board.reserve(claim("waiter"))
        assert waiter.outcome is ClaimOutcome.QUEUED
        clock.advance(seconds=901)

        result = board.reclaim_expired()

        assert len(result.reclaimed) == 4
        assert {item.end_reason for item in result.reclaimed} == {EndReason.TTL_EXPIRED}
        assert waiter.lease_id in result.promoted
        held = {lease.lease_id for lease in board.status().held}
        assert held == {waiter.lease_id}
        assert board.status().pools[0].reconciled is True
        assert all(holder.lease_id not in held for holder in holders)

    def test_expiry_is_judged_from_the_record_rather_than_from_a_probe(self, board, clock) -> None:
        """The board is built with a ``CeilingSource`` that raises if called.
        Reclamation must not need one: an expired lease is a fact about a
        record, and asking Docker about it is a *host* concern."""
        board.reserve(claim("holder"))
        clock.advance(seconds=901)

        assert len(board.reclaim_expired().reclaimed) == 1

    def test_a_lease_not_yet_expired_is_left_alone(self, board, clock) -> None:
        board.reserve(claim("holder"))
        clock.advance(seconds=899)

        assert board.reclaim_expired().reclaimed == ()

    def test_the_result_says_whether_each_holder_was_still_alive(self, clock) -> None:
        """A crashed holder and a hung one need different handling, and the
        ledger is the only thing that knows which lease belonged to which pid.
        It reports and does not police: an expired lease whose holder is alive
        is still reclaimed — the ledger meters, it does not stop anything.
        """
        alive_pids = {4242}
        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=FOUR_SLOTS,
            clock=clock,
            holder_liveness=lambda pid, pgid: (
                Liveness.ALIVE if pid in alive_pids else Liveness.DEAD
            ),
        )
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(claim("living", holder_pid=4242, compose_project="live-stack"))
        board.reserve(claim("crashed", holder_pid=9999))
        clock.advance(seconds=901)

        reclaimed = {item.holder_label: item for item in board.reclaim_expired().reclaimed}

        assert reclaimed["living"].holder_liveness is Liveness.ALIVE
        assert reclaimed["living"].compose_project == "live-stack"
        assert reclaimed["living"].end_reason is EndReason.TTL_EXPIRED
        assert reclaimed["crashed"].holder_liveness is Liveness.DEAD
        assert reclaimed["crashed"].end_reason is EndReason.PID_GONE

    @pytest.mark.parametrize(
        ("verdict", "reason"),
        [
            pytest.param(Liveness.DEAD, EndReason.PID_GONE, id="dead-is-the-only-pid-gone"),
            pytest.param(Liveness.ALIVE, EndReason.TTL_EXPIRED, id="alive-is-ttl-expired"),
            pytest.param(Liveness.UNKNOWN, EndReason.TTL_EXPIRED, id="unknown-is-ttl-expired"),
        ],
    )
    def test_pid_gone_is_written_only_on_a_confirmed_dead_holder(
        self, clock, verdict, reason
    ) -> None:
        """R7.2, AC1 reaching the ledger. ``PID_GONE`` is a claim that the
        holder is *confirmed* gone; an unprovable verdict does not support it,
        and labelling it ``PID_GONE`` is how a probe's "I cannot tell" becomes
        a reader's "it crashed".
        """
        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=FOUR_SLOTS,
            clock=clock,
            holder_liveness=lambda pid, pgid: verdict,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(claim("holder", holder_pid=4242))
        clock.advance(seconds=901)

        [reclaimed] = board.reclaim_expired().reclaimed

        assert reclaimed.holder_liveness is verdict
        assert reclaimed.end_reason is reason

    def test_with_no_prober_at_all_the_board_never_claims_a_holder_is_gone(
        self, clock
    ) -> None:
        """J8. The default is ``None``: a label of "the holder is confirmed
        gone", produced by a probe nobody supplied, is a claim the board cannot
        back. A host that wants ``PID_GONE`` injects the means to prove it.
        """
        board = CapacityBoard(InMemoryCapacityStore(), settings=FOUR_SLOTS, clock=clock)
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(claim("holder", holder_pid=4242))
        clock.advance(seconds=901)

        [reclaimed] = board.reclaim_expired().reclaimed

        assert reclaimed.end_reason is EndReason.TTL_EXPIRED
        assert reclaimed.holder_liveness is Liveness.UNKNOWN

    def test_a_lease_that_declared_no_pid_is_still_never_reported_gone(
        self, clock
    ) -> None:
        """Unchanged in meaning, and the branch the new verdicts must not
        disturb: a holder that never named a pid cannot be reported gone
        however willing the prober is."""
        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=FOUR_SLOTS,
            clock=clock,
            holder_liveness=lambda pid, pgid: Liveness.DEAD,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(claim("anonymous"))
        clock.advance(seconds=901)

        [reclaimed] = board.reclaim_expired().reclaimed

        assert reclaimed.end_reason is EndReason.TTL_EXPIRED

    def test_the_ledger_does_not_import_the_instance_registry(self) -> None:
        """R7.4. Done for the design reason, not a gate reason: the ledger is
        extracted so a second project can use it, and reaching into this
        repository's instance registry for a liveness default undoes that. No
        assertion anywhere else forces it, which is why this one exists.
        """
        import ast

        roots = set()
        for node in ast.walk(board_source()):
            if isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module)
            elif isinstance(node, ast.Import):
                roots.update(alias.name for alias in node.names)

        assert not any(root.startswith("lore_eden.instances") for root in roots), roots

    def test_a_renewal_moves_the_expiry_and_stamps_what_the_holder_started(self, board, clock) -> None:
        """A lease that names its containers can be checked against Docker
        before it is reclaimed; one that names nothing has only its clock to be
        judged by. This is where the name arrives."""
        granted = board.reserve(claim("holder"))
        clock.advance(seconds=600)

        renewed = board.renew(granted.lease_id, compose_project="my-stack")

        assert renewed.renewed is True
        assert renewed.expires_at == clock.now + timedelta(seconds=900)
        clock.advance(seconds=800)
        assert board.reclaim_expired().reclaimed == ()
        assert board.status().held[0].compose_project == "my-stack"

    def test_force_release_takes_a_lease_back_and_says_so(self, board) -> None:
        granted = board.reserve(claim("holder"))

        result = board.force_release(granted.lease_id)

        assert result.released is True
        assert board.status().pools[0].held_count == 0


# ---- an unusable ledger -------------------------------------------------


class TestAnUnusableLedgerIsItsOwnOutcome:
    """R8, and the ticket's own wording: the caller's response is a declared
    property of the claim rather than a default.

    Both directions are tested here, one resource configured each way, in one
    module — which is the criterion met literally.
    """

    @pytest.fixture
    def down(self) -> CapacityBoard:
        return CapacityBoard(UnreachableStore(), settings=FOUR_SLOTS)

    def test_a_claim_that_declared_proceed_starts_unmetered(self, down) -> None:
        answer = down.reserve(claim("the suite", on_unusable_ledger=UnusableLedgerPolicy.PROCEED_UNMETERED))

        assert answer.outcome is ClaimOutcome.UNMETERED
        assert answer.may_start is True
        assert answer.metered is False
        assert answer.granted is False

    def test_a_claim_that_declared_refuse_does_not_start(self, down) -> None:
        answer = down.reserve(claim("the suite", on_unusable_ledger=UnusableLedgerPolicy.REFUSE))

        assert answer.outcome is ClaimOutcome.LEDGER_UNREACHABLE
        assert answer.may_start is False

    def test_the_refusal_names_the_ledger(self, down) -> None:
        answer = down.reserve(claim("the suite", on_unusable_ledger=UnusableLedgerPolicy.REFUSE))

        assert answer.ledger_name == UnreachableStore.LEDGER
        assert UnreachableStore.LEDGER in answer.message
        assert answer.ledger_error

    def test_the_refusal_never_reads_as_a_full_machine(self, down) -> None:
        """Asserted negatively as well as positively, and that is the whole
        criterion: "the board is down" must never be reported as "the machine is
        full". Brittle against a wording change, which is the point."""
        answer = down.reserve(claim("the suite", on_unusable_ledger=UnusableLedgerPolicy.REFUSE))

        lowered = answer.message.lower()
        for banned in ("full", "capacity", "cpus", "memory"):
            assert banned not in lowered, f"the refusal says {banned!r}: {answer.message!r}"

    def test_the_unmetered_answer_says_the_board_could_not_be_read(self, down) -> None:
        answer = down.reserve(claim("the suite", on_unusable_ledger=UnusableLedgerPolicy.PROCEED_UNMETERED))

        assert UnreachableStore.BOOM in answer.message

    def test_renewing_and_releasing_report_it_rather_than_raising(self, down) -> None:
        """Every public entry point, not only ``reserve``. A host that cannot
        release because the board is down needs to be told, not to crash."""
        renewed = down.renew("whatever")
        released = down.release("whatever")
        reclaimed = down.reclaim_expired()

        assert (renewed.unusable, released.unusable, reclaimed.unusable) == (True, True, True)
        assert renewed.ledger_error and released.ledger_error and reclaimed.ledger_error

    def test_it_is_caught_at_the_public_entry_points_and_nowhere_else(self) -> None:
        """An internal ``KeyError`` must propagate as a crash rather than as a
        soft outcome. This is deliberate and must not be "improved" into a
        broad ``except Exception``."""
        entry_points = {"reserve", "renew", "release", "reclaim_expired", "status"}
        catchers = {
            node.name for node in functions(board_source()) if _catches_ledger_unavailable(node)
        }

        assert catchers <= entry_points, f"caught outside the entry points: {catchers - entry_points}"

    def test_the_board_never_catches_a_bare_exception(self) -> None:
        offenders = []
        for node in ast.walk(board_source()):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if node.type is None:
                offenders.append("bare except")
            elif isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException"):
                offenders.append(node.type.id)

        assert offenders == []


class TestStatusReportsWhatItCannotRead:
    def test_an_unreadable_record_is_reported_rather_than_raised(self, clock) -> None:
        """The one entry point that reports instead of raising, so an operator
        can see a bad record without a grant being attempted."""
        store = InMemoryCapacityStore()
        board = CapacityBoard(store, settings=FOUR_SLOTS, clock=clock)
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(claim("good"))
        store.raw_leases["wrecked"] = '{"lease_id": "wrecked"'

        status = board.status()

        assert [item.path for item in status.unreadable] != []
        assert len(status.held) == 1

    def test_a_grant_against_the_same_board_still_refuses_to_guess(self, clock) -> None:
        """An unreadable record makes the *board* unreadable at a path that
        would grant: the prior value is genuinely gone, and treating it as "no
        such lease" would hand the same capacity out twice."""
        store = InMemoryCapacityStore()
        board = CapacityBoard(store, settings=FOUR_SLOTS, clock=clock)
        board.refresh_ceiling(HOST_POOL_ID)
        granted = board.reserve(claim("good"))
        store.raw_leases[granted.lease_id] = "{truncated"

        with pytest.raises(LedgerUnavailable):
            store.get_lease(granted.lease_id)

    def test_status_shows_the_discrepancy_between_the_totals_and_the_leases(self, board) -> None:
        """So a leak is visible rather than mysterious. A host that never
        reconciles is then making an informed choice."""
        board.reserve(claim("holder"))

        before = board.status().pools[0]
        assert before.reconciled is True
        assert (before.held_cpus, before.lease_cpus) == (1.0, 1.0)
        # AC1's number is the sum over the records, not the cached total: a
        # cache that has leaked must not be what a caller is told is in use.
        assert (before.slots_in_use, before.ceiling_leases) == (1, 4)


class TestStatusSaysWhenTheLedgerCouldNotBeReached:
    """R8a. AC8's rule — "the board is down" is never reported as a fact about
    the machine — held at the one entry point AC8's own wording did not reach.

    ``status()`` keeps its no-raise behaviour; what changes is that the empty
    answer must be labelled. An operator polling "is this machine busy?" over a
    board that could not be read was previously told it was idle.
    """

    @pytest.fixture
    def down(self) -> CapacityBoard:
        return CapacityBoard(UnreachableStore(), settings=FOUR_SLOTS)

    def test_status_still_does_not_raise(self, down) -> None:
        """The reason ``status()`` swallows ``LedgerUnavailable`` at all. Kept."""
        assert down.status() is not None

    def test_it_says_the_ledger_was_unusable_and_names_it(self, down) -> None:
        answer = down.status()

        assert answer.unusable is True
        assert answer.ledger_name == UnreachableStore.LEDGER
        assert UnreachableStore.BOOM in answer.ledger_error

    def test_an_unreachable_board_is_not_reported_as_an_idle_machine(self, down) -> None:
        """The defect this criterion exists for: the emptiness is honest only
        because it is labelled. Without ``unusable`` these four fields are
        exactly what a healthy, idle board returns."""
        answer = down.status()

        assert (answer.pools, answer.held, answer.waiting, answer.unreadable) == ((), (), (), ())
        assert answer.queues == (), "a board nobody read reported a line it never saw"
        # The queue view is empty the same way the four above are, and for the
        # same reason — which is why the clear estimate must not read as the
        # zero seconds an idle board reports. `test_capacity_queue.py` holds
        # that half; here the collection is pinned beside its neighbours.
        assert answer.clear.seconds is None
        assert answer.unusable is True, "an unreadable board reported as an empty one"

    def test_a_healthy_idle_board_is_not_labelled_unusable(self, board) -> None:
        """The other side of the same assertion, so the flag cannot be met by
        setting it unconditionally."""
        answer = board.status()

        assert answer.unusable is False
        assert (answer.ledger_name, answer.ledger_error) == ("", "")
        assert (answer.held, answer.waiting, answer.queues, answer.unreadable) == ((), (), (), ())
        assert answer.clear.seconds == 0.0

    def test_one_bad_record_and_a_board_that_is_gone_stay_distinguishable(self, clock) -> None:
        """Row 2 against row 3 of the addendum's table. Collapsing them would
        lose the distinction ``UnreadableLease`` exists to carry: one bad record
        is a repairable fact about the board, an unreachable store is not a fact
        about the machine at all."""
        store = InMemoryCapacityStore()
        readable = CapacityBoard(store, settings=FOUR_SLOTS, clock=clock)
        readable.refresh_ceiling(HOST_POOL_ID)
        readable.reserve(claim("good"))
        store.raw_leases["wrecked"] = '{"lease_id": "wrecked"'

        one_bad_record = readable.status()
        board_is_gone = CapacityBoard(UnreachableStore(), settings=FOUR_SLOTS).status()

        assert one_bad_record.unusable is False
        assert [item.path for item in one_bad_record.unreadable] != []
        assert len(one_bad_record.held) == 1

        assert board_is_gone.unusable is True
        assert board_is_gone.unreadable == ()

    def test_every_board_answer_can_say_the_ledger_was_unusable(self) -> None:
        """The guard that would have caught R8a, and that catches the next
        result type added without the triple.

        Derived from the board's own return annotations rather than a hand
        list, so a new public answer type has to be dealt with here. The one
        exemption is ``Reservation``, which says it through
        ``ClaimOutcome.LEDGER_UNREACHABLE`` and ``UNMETERED`` instead of a flag
        — a claim declares what an unusable ledger means to it, so the answer
        is an outcome, not a footnote.
        """
        answers = set()
        for name in dir(CapacityBoard):
            if name.startswith("_"):
                continue
            attribute = getattr(CapacityBoard, name)
            if not callable(attribute):
                continue
            returned = typing.get_type_hints(attribute).get("return")
            if getattr(returned, "__module__", None) == outcomes_module.__name__:
                answers.add(returned)

        assert Reservation in answers
        for answer in sorted(answers - {Reservation}, key=lambda kind: kind.__name__):
            fields = typing.get_type_hints(answer)
            missing = {"unusable", "ledger_name", "ledger_error"} - set(fields)
            assert not missing, f"{answer.__name__} cannot say the ledger was unusable: {missing}"



# ---- the wait warrant ---------------------------------------------------


def measured_external_load(store: InMemoryCapacityStore, pool_id: str, cpus: float) -> None:
    """Set the load no lease accounts for, going around the protocol.

    External load is *measured* by a host and written into the pool record;
    there is no call in the ledger's own vocabulary that produces capacity no
    release will ever free, which is the property these cases are about. The
    awkwardness is therefore correct rather than a missing helper.
    """
    pool = store._pools[pool_id]
    store._pools[pool_id] = pool.model_copy(update={"external_cpus": cpus})


def warranted_board(clock: StoppedClock, **overrides: Any) -> tuple[CapacityBoard, Any]:
    settings = CapacitySettings(
        ceiling_cpus=4.0, ceiling_memory_mb=8192, max_leases=4, default_ttl_seconds=600,
        **overrides,
    )
    store = InMemoryCapacityStore()
    built = CapacityBoard(
        store,
        settings=settings,
        ceiling_source=RefusesToBeAsked(),
        clock=clock,
        holder_liveness=lambda pid, pgid: Liveness.DEAD,
    )
    built.refresh_ceiling(HOST_POOL_ID)
    return built, store


class TestAClaimIsToldToWaitOnlyWhenSomethingCanEndTheWait:
    """AC3. A liveness argument in place of a forecast.

    The wait path's justification today is ``poll_after_seconds`` and a
    ``None`` forecast — neither of which is a claim that progress is possible.
    What replaces it is a warrant: a non-empty set of leases, every one of them
    occupying at that moment, whose combined charge on the short pool covers
    the shortfall. No warrant means the answer cannot change, so the claim is
    resolved now instead of being parked.
    """

    def test_a_board_whose_shortfall_is_external_load_refuses_rather_than_queues(
        self, clock
    ) -> None:
        """Executed reproducer, on this worktree: a 4.0-cpu ceiling with 4.0
        cpus of measured external load and **no leases at all** answers a
        1.0-cpu claim with ``QUEUED position=1`` while ``status().held`` is
        empty. Nothing holds the four, no release frees them, and the claim
        fits the ceiling, so it is not the "larger than the whole ceiling"
        denial either. It is a wait with nothing at the other end.
        """
        board, store = warranted_board(clock)
        measured_external_load(store, HOST_POOL_ID, 4.0)

        answer = board.reserve(claim("fits-the-ceiling", cpus=1.0, memory_mb=1024))

        assert answer.outcome is not ClaimOutcome.QUEUED
        assert answer.outcome is ClaimOutcome.DENIED
        assert answer.denial_reason is DenialReason.EXCEEDS_CAPACITY
        assert answer.warrant is None
        assert answer.audit is not None, "a refusal for want of room carries its books"
        assert board.status().held == ()
        assert board.status().waiting == (), "a refused claim left a record in the line"

    def test_a_head_whose_warrant_died_is_resolved_instead_of_blocking_the_line(
        self, clock
    ) -> None:
        """Queued behind queued, in the shape this ledger can actually reach.

        A waits on live holder H and is given a warrant naming it. H is
        reclaimed and the load it was covering turns out to be external, so
        A's warrant is dead and A can never be granted. B arrives wanting what
        is genuinely free. Today A is left waiting on an empty board and B
        queues behind it — measured on this worktree: ``waiting == ['A', 'B']``
        with ``held == []``.
        """
        board, store = warranted_board(clock)
        holder = board.reserve(claim("H", cpus=4.0, memory_mb=4096))
        assert holder.granted
        waiter = board.reserve(claim("A", cpus=3.0, memory_mb=3072))
        assert waiter.outcome is ClaimOutcome.QUEUED
        assert waiter.warrant is not None
        assert tuple(waiter.warrant.lease_ids) == (holder.lease_id,)

        measured_external_load(store, HOST_POOL_ID, 2.0)
        clock.advance(seconds=601)
        assert [item.holder_label for item in board.reclaim_expired().reclaimed] == ["H"]

        later = board.reserve(claim("B", cpus=1.0, memory_mb=1024))

        assert later.outcome is ClaimOutcome.GRANTED
        line = board.status()
        assert waiter.lease_id not in {lease.lease_id for lease in line.waiting}, (
            "A is still waiting on capacity nothing holds"
        )
        assert waiter.lease_id not in {lease.lease_id for lease in line.held}
        assert [lease.holder_label for lease in line.held] == ["B"]

    def test_a_claim_short_against_a_live_holder_still_waits_and_names_it(
        self, board
    ) -> None:
        """The other branch, and the one every existing queued case is in.

        A warrant exists here, so the answer is unchanged: ``QUEUED``, with the
        holders whose release would cover the shortfall named. An
        implementation that resolved everything now would fail this, and so
        would one that handed back an empty warrant.
        """
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        assert all(answer.granted for answer in holders)

        answer = board.reserve(claim("fifth"))

        assert answer.outcome is ClaimOutcome.QUEUED
        assert answer.warrant is not None
        assert answer.warrant.lease_ids, "a warrant naming nobody is not an argument"
        assert set(answer.warrant.lease_ids) <= {holder.lease_id for holder in holders}
        occupying = {lease.lease_id for lease in board.status().held}
        assert set(answer.warrant.lease_ids) <= occupying

    def test_every_queued_reservation_carries_a_warrant(self, board) -> None:
        """``outcome is QUEUED`` implies ``warrant is not None``. Asserted over
        a whole line rather than one answer, because the head and the claims
        behind it reach the queued return by different routes."""
        for index in range(4):
            assert board.reserve(claim(f"holder-{index}")).granted
        queued = [board.reserve(claim(f"waiter-{index}")) for index in range(3)]

        assert [answer.outcome for answer in queued] == [ClaimOutcome.QUEUED] * 3
        for answer in queued:
            assert answer.warrant is not None
            assert answer.warrant.lease_ids

    def test_a_waiting_lease_never_appears_in_a_warrant(self, board) -> None:
        """A waiting lease holds no capacity, so releasing it frees nothing
        and it cannot be the reason anybody waits. The chain has to bottom out
        in something that is actually running."""
        for index in range(4):
            board.reserve(claim(f"holder-{index}"))
        first_waiter = board.reserve(claim("first-waiter"))
        second_waiter = board.reserve(claim("second-waiter"))

        assert second_waiter.warrant is not None
        waiting = {lease.lease_id for lease in board.status().waiting}
        assert first_waiter.lease_id in waiting
        assert not set(second_waiter.warrant.lease_ids) & waiting

    def test_measured_external_load_never_appears_in_a_warrant(self, clock) -> None:
        """No lease holds it and no release frees it, so it can never be the
        thing that makes a wait end. A warrant built from the shortfall
        arithmetic rather than from the lease records would include it."""
        board, store = warranted_board(clock)
        measured_external_load(store, HOST_POOL_ID, 2.0)
        holder = board.reserve(claim("holder", cpus=2.0, memory_mb=2048))
        assert holder.granted

        answer = board.reserve(claim("waiter", cpus=2.0, memory_mb=2048))

        assert answer.outcome is ClaimOutcome.QUEUED
        assert answer.warrant is not None
        assert tuple(answer.warrant.lease_ids) == (holder.lease_id,)

    def test_a_claim_blocked_behind_the_head_rather_than_by_its_own_size_still_waits(
        self, board
    ) -> None:
        """The case that is **not** about the claimant's own shortfall.

        A 0.5-cpu claim behind a 2.0-cpu head fits the free capacity perfectly
        well; what stops it is strict head-of-line, which is deliberate and
        unchanged. So "no warrant means resolve now — granted if it fits" must
        not reach it: it fits, and granting it would be the backfill past a
        blocked head that this package explicitly does not do.

        Its warrant is therefore the occupying leases whose release lets the
        head through and its own turn arrive. An implementation that builds a
        warrant only from the claimant's own shortfall finds none here, denies
        or grants it, and breaks the head-of-line cases above — which is a
        failure the queue assertions catch only once this one says why.
        """
        holder = board.reserve(claim("holder", cpus=3.0, memory_mb=3072))
        big_head = board.reserve(claim("big-head", cpus=2.0, memory_mb=2048))
        assert big_head.outcome is ClaimOutcome.QUEUED

        behind = board.reserve(claim("small", cpus=0.5, memory_mb=256))

        assert behind.outcome is ClaimOutcome.QUEUED
        assert behind.warrant is not None
        assert tuple(behind.warrant.lease_ids) == (holder.lease_id,)
        assert big_head.lease_id not in behind.warrant.lease_ids, (
            "a waiting lease holds nothing and cannot be the reason anybody waits"
        )

    def test_a_grant_carries_no_warrant(self, board) -> None:
        """There is nothing to argue about when the claim fits."""
        answer = board.reserve(claim("first"))

        assert answer.granted
        assert answer.warrant is None


# ---- what a warrant has to be, beyond being non-empty -------------------
#
# Every case above asserts that a warrant exists, that it is non-empty, and
# that it names only occupying leases. All three are satisfied by "the first
# occupying lease the store happened to return", which is not an argument that
# the wait can end — it is an argument that *something* is running. Two
# properties the criterion's own sentence carries and no case above reaches:
# the named leases' combined charge has to **cover the shortfall**, and they
# have to charge **the pool that is short**.


def wide_board(clock: StoppedClock, **overrides: Any) -> tuple[CapacityBoard, Any]:
    """Four cpus, and deliberately wide everywhere else, so cpus is the only
    dimension that can be short and the arithmetic in each assertion below is
    checkable by hand."""
    settings = CapacitySettings(
        ceiling_cpus=4.0,
        ceiling_memory_mb=40_960,
        max_leases=16,
        default_ttl_seconds=600,
        **overrides,
    )
    store = InMemoryCapacityStore()
    built = CapacityBoard(
        store,
        settings=settings,
        ceiling_source=RefusesToBeAsked(),
        clock=clock,
        holder_liveness=lambda pid, pgid: Liveness.DEAD,
    )
    built.refresh_ceiling(HOST_POOL_ID)
    return built, store


def cpus_charged(lease: LeaseRecord) -> float:
    """What this lease is on the books for: settled, else granted, else asked."""
    if lease.settled_cpus is not None:
        return lease.settled_cpus
    if lease.granted_cpus is not None:
        return lease.granted_cpus
    return lease.cpus


class TestAWarrantHasToBeAnArgumentAndNotJustAName:
    def test_the_named_leases_combined_charge_covers_the_shortfall(self, clock) -> None:
        """Three holders of 0.25, 0.25 and 3.5 against a ceiling of four, and
        a claim two cpus short. Releasing either small holder frees a quarter
        of a cpu and the claim still does not fit, so a warrant naming one of
        them is a promise the ledger cannot keep: the claim would be woken,
        re-checked, and parked again forever while the big holder runs.

        The covering sum is computed here from the board's own lease records
        rather than read off the warrant, so an implementation that reports a
        ``covers`` figure it did not derive cannot satisfy it.
        """
        board, _ = wide_board(clock)
        small = [board.reserve(claim(f"small-{index}", cpus=0.25, memory_mb=256)) for index in range(2)]
        big = board.reserve(claim("big", cpus=3.5, memory_mb=3584))
        assert all(answer.granted for answer in [*small, big])

        answer = board.reserve(claim("two-cpus", cpus=2.0, memory_mb=2048))

        assert answer.outcome is ClaimOutcome.QUEUED
        assert answer.warrant is not None
        charges = {lease.lease_id: cpus_charged(lease) for lease in board.status().held}
        named = set(answer.warrant.lease_ids)
        assert named <= set(charges), "the warrant names a lease that is not occupying"
        covered = sum(charges[lease_id] for lease_id in named)
        # Free is zero here: the three holders are on the books for the whole
        # four-cpu ceiling, so the shortfall is the whole two-cpu ask.
        assert covered >= 2.0 - 1e-9, (
            f"the warrant names {covered} cpus against a shortfall of 2.0 — releasing "
            "every lease it names would not let this claim through"
        )
        assert big.lease_id in named, "the only holder big enough to matter is not named"

    def test_a_warrant_names_only_leases_charging_the_pool_that_is_short(
        self, clock
    ) -> None:
        """Two pools, one line. A lease occupying the *other* pool frees
        nothing on this one when it ends, so naming it is the same empty
        promise as naming a lease that is too small — and it is the shape a
        warrant built from "every occupying lease" takes on a two-pool board,
        which is the configuration this ledger actually ships.
        """
        board, _ = wide_board(clock)
        board.refresh_ceiling(DOCKER_POOL_ID)
        elsewhere = board.reserve(
            claim("docker-only", pool_ids=(DOCKER_POOL_ID,), cpus=1.0, memory_mb=1024)
        )
        here = board.reserve(claim("host-only", cpus=4.0, memory_mb=4096))
        assert elsewhere.granted and here.granted

        answer = board.reserve(claim("wants-the-host", cpus=1.0, memory_mb=1024))

        assert answer.outcome is ClaimOutcome.QUEUED
        assert answer.warrant is not None
        assert elsewhere.lease_id not in answer.warrant.lease_ids, (
            "releasing a lease on another pool frees nothing here"
        )
        assert tuple(answer.warrant.lease_ids) == (here.lease_id,)

    def test_drain_itself_resolves_a_head_whose_warrant_has_died(self, clock) -> None:
        """AC3 names ``drain()`` as the re-validator, and every other case
        reaches it through a fresh ``reserve``. An implementation that checked
        the warrant only on the reserve path would pass all of them and leave
        a dead head in the line for as long as nobody new arrives — which is
        exactly the quiet machine the check exists for.
        """
        board, store = wide_board(clock)
        holder = board.reserve(claim("holder", cpus=4.0, memory_mb=4096))
        waiter = board.reserve(claim("waiter", cpus=3.0, memory_mb=3072))
        assert waiter.outcome is ClaimOutcome.QUEUED
        assert tuple(waiter.warrant.lease_ids) == (holder.lease_id,)

        measured_external_load(store, HOST_POOL_ID, 2.0)
        clock.advance(seconds=601)
        board.reclaim_expired()

        board.drain()

        line = board.status()
        assert waiter.lease_id not in {lease.lease_id for lease in line.waiting}, (
            "drain left a head waiting on capacity nothing holds"
        )
        assert waiter.lease_id not in {lease.lease_id for lease in line.held}


# ---- AST helpers --------------------------------------------------------


def _writes_held(node: ast.AST) -> bool:
    """Whether this function assigns ``LeaseStatus.HELD`` as a status.

    A keyword value, not a mere mention: the drain compares statuses too, and a
    comparison is a read.
    """
    for inner in ast.walk(node):
        if isinstance(inner, ast.keyword) and inner.arg in ("to_status", "status"):
            if _is_held(inner.value):
                return True
        if isinstance(inner, ast.Assign) and _is_held(inner.value):
            return True
    return False


def _is_held(value: ast.AST) -> bool:
    return (
        isinstance(value, ast.Attribute)
        and value.attr == "HELD"
        and isinstance(value.value, ast.Name)
        and value.value.id == "LeaseStatus"
    )


def _catches_ledger_unavailable(node: ast.AST) -> bool:
    for inner in ast.walk(node):
        if not isinstance(inner, ast.ExceptHandler) or inner.type is None:
            continue
        names = {
            part.id
            for part in ast.walk(inner.type)
            if isinstance(part, ast.Name)
        }
        if "LedgerUnavailable" in names:
            return True
    return False
