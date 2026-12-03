"""One ``status()`` call answers "when will I go", not only "may I go".

AC1–AC9 and AC12 of lor-shared-groundwork-154. AC10's ceiling table lives in
``test_capacity_records.py``; what is asserted here is the one half of it that
is only reachable off a real board — ``PoolStatus.origin_of``.

Four things this suite is built around, each of which is a defect that passes a
careless test:

- **Two counter pools, or AC7/AC8/AC9 are vacuous.** ``FifoQueue.counter_pool_id``
  defaults to ``HOST_POOL_ID`` and ``host`` + ``docker`` register against one
  shared instance, so the default config has exactly one line. ``status()``
  sorts every ``WAITING`` record into one flat tuple by ``(position, lease_id)``
  while ``take_position`` is per counter pool, so two counters interleave two
  lines in that tuple and ``enumerate(waiting, start=1)`` over it is wrong.
  Every grouping case here registers two counters and interleaves their
  arrival tickets on purpose.
- **A place is not an arrival ticket.** ``LeaseRecord.position`` comes from a
  counter that never resets, so a line of three can be numbered 5, 7, 9. Every
  queue in this file is built on a burnt counter, never on positions 1, 2, 3 —
  a fixture that starts at 1 cannot tell a rank from a ticket.
- **An unfiltered duration history is the silent wrong answer.** With
  ``end_reason`` ignored, the no-history case still reports absent while every
  populated estimate is biased toward exactly one TTL. So the history case
  releases one lease cleanly and reaps one through the TTL path on the same
  board, and asserts on the reported estimate rather than on any internal list.
- **``queues == ()`` means two different things.** An idle board and a board
  that could not be read are both empty, and only one of them clears in zero
  seconds. The AC12 case asserts the labelled-empty answer never reports
  ``EMPTY_LINE``.

The clock is stopped and moved by hand throughout: every number asserted below
is exact, and a tolerance would hide the one defect that matters most here —
an estimate that has quietly become a function of wall-clock time.
"""

from __future__ import annotations

import dataclasses
import importlib
import math
import typing
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from lore_eden.capacity import (
    CLASS_WEIGHTS,
    DOCKER_POOL_ID,
    HOST_POOL_ID,
    BoardStatus,
    CapacityBoard,
    CapacityProbe,
    CapacityResource,
    CapacitySettings,
    Ceiling,
    CeilingOrigin,
    Claim,
    ClaimOutcome,
    DomainSpec,
    EndReason,
    EvenShare,
    FifoQueue,
    Footprint,
    InMemoryCapacityStore,
    LeaseRecord,
    LeaseScan,
    LeaseStatus,
    LedgerUnavailable,
    OrderGuarantee,
    PoolStatus,
    ProbeOutcome,
    QueuePlace,
    QueueStatus,
    StatusChange,
    UnreadableLease,
    UnusableLedgerPolicy,
    WaitBasis,
    WaitEstimate,
)

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

#: Long enough that no fixture's holder is ever reclaimed by a clock the test
#: moves for another reason.
FOREVER = 100_000

#: What one `SERVICE` hold is worth in the fixtures that carry a history:
#: three of them at 300s each, so the mean is exactly 300.
SERVICE_HOLD_SECONDS = 300


class StoppedClock:
    """A clock a test moves by hand."""

    def __init__(self, at: datetime = NOON) -> None:
        self.now = at

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now = self.now + timedelta(**kwargs)


class UnreachableStore:
    """Every method raises, so nothing about the board's own logic is reached."""

    LEDGER = "the host board"
    BOOM = "the ledger file is on a volume that is not mounted"

    def __getattr__(self, name: str):
        def raise_it(*args: object, **kwargs: object):
            raise LedgerUnavailable(self.BOOM, ledger_name=self.LEDGER)

        return raise_it


class CountingStore:
    """An in-memory store that counts the reads ``status()`` makes of it.

    A wrapper rather than a subclass so that every call is seen, including the
    ones the real store makes of itself: ``InMemoryCapacityStore.leases`` is
    implemented over its own ``scan_leases``, so counting by monkeypatching the
    methods on the instance would attribute an internal call to the board.
    """

    def __init__(self) -> None:
        self.inner = InMemoryCapacityStore()
        self.calls: dict[str, int] = {}

    def __getattr__(self, name: str):
        attribute = getattr(self.inner, name)
        if not callable(attribute):
            return attribute

        def counted(*args: object, **kwargs: object):
            self.calls[name] = self.calls.get(name, 0) + 1
            return attribute(*args, **kwargs)

        return counted


def claim(label: str, **kwargs) -> Claim:
    payload: dict[str, Any] = {
        "holder_label": label,
        "on_unusable_ledger": UnusableLedgerPolicy.REFUSE,
    }
    payload.update(kwargs)
    if "footprint" not in payload and "cpus" not in payload:
        payload.update({"cpus": 1.0, "memory_mb": 1024})
    return Claim(**payload)


def board_over(
    settings: CapacitySettings,
    clock: StoppedClock,
    *,
    store: Any = None,
    ceilings: dict[str, Ceiling] | None = None,
) -> CapacityBoard:
    """A board with no liveness prober, so a reclaim is ``TTL_EXPIRED``.

    ``PID_GONE`` is a claim that the holder is *confirmed* gone and only a
    proved-dead verdict earns it; AC6 is about the reaper's own reason, so the
    board must not be given the means to prove anything.
    """
    built = CapacityBoard(
        store if store is not None else InMemoryCapacityStore(),
        settings=settings,
        clock=clock,
    )
    for spec in settings.domains:
        if ceilings and spec.pool_id in ceilings:
            # Set directly rather than resolved: the ladder reads one
            # settings object, so two pools of different sizes on one board
            # cannot be expressed through it.
            built._store.set_ceiling(spec.pool_id, ceilings[spec.pool_id])
        else:
            built.refresh_ceiling(spec.pool_id)
    return built


def burn(board: CapacityBoard, counter: str, tickets: int) -> None:
    """Advance a counter that never resets, so a line is not numbered from one."""
    for _ in range(tickets):
        board._store.take_position(counter)


def place_of(queue: QueueStatus, lease_id: str) -> QueuePlace:
    found = [item for item in queue.places if item.lease_id == lease_id]
    assert len(found) == 1, f"{lease_id} appears {len(found)} times in {queue.counter_pool_id}"
    return found[0]


def queue_on(status: BoardStatus, counter: str) -> QueueStatus:
    found = [item for item in status.queues if item.counter_pool_id == counter]
    assert len(found) == 1, f"{counter} has {len(found)} queues: {status.queues}"
    return found[0]


# ---- settings the cases are built on ------------------------------------

#: AC1's board: a ceiling of four slots, blocked on cpus so that two holders
#: and three waiters can coexist against it.
FOUR_SLOTS_TWO_CPU_CLAIMS = CapacitySettings(
    ceiling_cpus=4.0,
    ceiling_memory_mb=8192,
    max_leases=4,
    default_ttl_seconds=FOREVER,
)

#: Two `FifoQueue` domains with **different** counters, which is the only
#: shape AC7/AC8/AC9 can fail on.
TWO_COUNTERS = CapacitySettings(
    ceiling_cpus=1.0,
    ceiling_memory_mb=1024,
    max_leases=1,
    default_ttl_seconds=FOREVER,
    domains=(
        DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),
        DomainSpec(DOCKER_POOL_ID, FifoQueue(counter_pool_id=DOCKER_POOL_ID)),
    ),
)

#: One counter, two slots, sized so two `SERVICE` holders fill it exactly.
ONE_COUNTER_TWO_SERVICE = CapacitySettings(
    ceiling_cpus=2.0,
    ceiling_memory_mb=2048,
    max_leases=2,
    default_ttl_seconds=FOREVER,
)

#: The chain AC4 turns on: a `SERVICE` holder and a `LIGHT` holder fill it
#: exactly, and the gap the `LIGHT` holder leaves behind is too small for a
#: `SERVICE` waiter — so the waiter needs both horizons, not the nearer one.
MIXED_CHAIN = CapacitySettings(
    ceiling_cpus=1.5,
    ceiling_memory_mb=1536,
    max_leases=2,
    default_ttl_seconds=FOREVER,
)

#: A divisible domain: it queues, and it promises `RACE` rather than `FIFO`.
EVEN_SHARE = CapacitySettings(
    ceiling_cpus=2.0,
    ceiling_memory_mb=2048,
    max_leases=2,
    default_ttl_seconds=FOREVER,
    domains=(DomainSpec(HOST_POOL_ID, EvenShare(participants=2)),),
)

#: Two pools on one counter, one tight and one roomy, so a lease can be
#: released or reaped without unblocking the line being measured.
HISTORY_BOARD = CapacitySettings(
    max_leases=1,
    default_ttl_seconds=FOREVER,
    domains=(
        DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),
        DomainSpec(DOCKER_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),
    ),
)

TIGHT_HOST = Ceiling(
    cpus=1.0, memory_mb=1024, leases=1, source=CeilingOrigin.CONFIG_OVERRIDE
)
ROOMY_DOCKER = Ceiling(
    cpus=20.0, memory_mb=20480, leases=20, source=CeilingOrigin.CONFIG_OVERRIDE
)


@pytest.fixture
def clock() -> StoppedClock:
    return StoppedClock()


# ---- AC1: counts, never a share of the ceiling --------------------------


class TestTheNumbersAreCounts:
    """AC1. Slots in use beside the ceiling, and the depth of the line, as
    three integers a caller does not have to divide anything to read."""

    @pytest.fixture
    def board(self, clock: StoppedClock) -> CapacityBoard:
        built = board_over(FOUR_SLOTS_TWO_CPU_CLAIMS, clock)
        # Two holders of 2.0 cpus fill a 4.0-cpu ceiling while taking two of
        # four slots, which is what lets two held and three waiting coexist
        # against a ceiling of four.
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", cpus=2.0, memory_mb=2048)).granted
        for index in range(3):
            answer = built.reserve(claim(f"waiter-{index}", cpus=2.0, memory_mb=2048))
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_slots_in_use_the_ceiling_and_the_depth_read_as_three_integers(
        self, board: CapacityBoard
    ) -> None:
        status = board.status()
        pool = status.pools[0]
        queue = queue_on(status, HOST_POOL_ID)

        assert (pool.slots_in_use, pool.ceiling_leases, queue.depth) == (2, 4, 3)
        for number in (pool.slots_in_use, pool.ceiling_leases, queue.depth):
            assert isinstance(number, int) and not isinstance(number, bool)

    def test_slots_in_use_is_counted_over_the_records_rather_than_cached(
        self, board: CapacityBoard
    ) -> None:
        """``held_count`` is the pool's cached total and ``lease_count`` the sum
        over the records. AC1's number is the second: a cache that has leaked
        must not be what a caller is told is in use."""
        pool = board.status().pools[0]

        assert pool.slots_in_use == pool.lease_count
        assert pool.reconciled is True

        board._store.get_pools([HOST_POOL_ID])  # the cache is untouched below
        record = board.status().held[0]
        board._store.claim_lease_status(
            record.lease_id,
            expected_status=LeaseStatus.HELD,
            expected_record_version=record.record_version,
            change=StatusChange(to_status=LeaseStatus.RELEASED, released_at=NOON),
        )

        leaked = board.status().pools[0]
        assert leaked.slots_in_use == 1, "the cached total was reported as slots in use"
        assert leaked.held_count == 2, "the fixture no longer exercises a leaked cache"

    def test_no_field_on_the_five_reported_types_is_a_share_of_the_ceiling(self) -> None:
        """The field audit AC1 asks for, by name and by resolved type.

        A pre-divided number is a different interface: a consumer handed
        ``0.5`` cannot recover "two of four", cannot render either number, and
        cannot tell a half-full board of four from a half-full board of forty.
        """
        offenders = _shares_of_a_ceiling(
            (BoardStatus, PoolStatus, QueueStatus, QueuePlace, WaitEstimate)
        )

        assert offenders == [], offenders

    def test_the_field_audit_can_fail(self) -> None:
        """Without this the audit above passes on a collector that reaches
        nothing, which is the only way it ever silently breaks."""

        @dataclasses.dataclass(frozen=True)
        class AShareOfTheCeiling:
            ceiling_leases: int = 4
            slots_in_use_ratio: float = 0.5

        assert _shares_of_a_ceiling((AShareOfTheCeiling,)) != []


# ---- AC2 + AC4: the line clears when its last waiter starts --------------


def _history_of_three_service_holds(board: CapacityBoard, clock: StoppedClock) -> None:
    """Three clean ``SERVICE`` releases of 300s each, so the mean is 300.

    Built through the board's own grant and release paths rather than written
    into the store, because AC6 turns on which path wrote ``end_reason`` and a
    hand-written record would not exercise it.
    """
    for index in range(3):
        answer = board.reserve(claim(f"history-{index}", footprint=Footprint.SERVICE))
        assert answer.granted, answer.message
        clock.advance(seconds=SERVICE_HOLD_SECONDS)
        assert board.release(answer.lease_id).released is True


class TestClearTimeAndPerClaimWaitAreTwoFields:
    """AC2. ``QueueStatus.clear`` and ``QueuePlace.wait`` are different numbers
    related by a checkable identity: the line clears when its last waiter
    starts."""

    @pytest.fixture
    def three_waiters(self, clock: StoppedClock) -> CapacityBoard:
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
        _history_of_three_service_holds(built, clock)
        # A counter that never reset: this line is numbered from 4, not 1.
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        for index in range(3):
            answer = built.reserve(claim(f"waiter-{index}", footprint=Footprint.SERVICE))
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_both_fields_are_wait_estimates_on_the_one_status_answer(
        self, three_waiters: CapacityBoard
    ) -> None:
        queue = queue_on(three_waiters.status(), HOST_POOL_ID)

        assert isinstance(queue.clear, WaitEstimate)
        assert queue.places and all(
            isinstance(place.wait, WaitEstimate) for place in queue.places
        )
        assert queue.clear is not queue.places[0].wait

    def test_the_line_clears_when_its_last_waiter_starts(
        self, three_waiters: CapacityBoard
    ) -> None:
        queue = queue_on(three_waiters.status(), HOST_POOL_ID)
        waits = [place.wait.seconds for place in queue.places]

        assert all(wait is not None for wait in waits), waits
        assert queue.clear.seconds == max(float(wait or 0.0) for wait in waits)
        # Two holders both predicted at the mean free the first two waiters;
        # the third waits for the first waiter to finish in turn.
        assert waits == [
            float(SERVICE_HOLD_SECONDS),
            float(SERVICE_HOLD_SECONDS),
            float(2 * SERVICE_HOLD_SECONDS),
        ]
        assert queue.clear.basis is WaitBasis.OBSERVED_LEASE_DURATIONS

    def test_the_clear_basis_is_the_weakest_among_the_waiters(
        self, mixed_chain: CapacityBoard
    ) -> None:
        """One TTL-predicted holder anywhere in the chain is the whole chain's
        basis. Recomputing it per waiter reports a bound as a forecast, which
        is the failure the field exists to prevent."""
        queue = queue_on(mixed_chain.status(), HOST_POOL_ID)
        bases = {place.wait.basis for place in queue.places}

        assert bases == {WaitBasis.TTL_BOUND}
        assert queue.clear.basis is WaitBasis.TTL_BOUND
        assert queue.clear.basis is not WaitBasis.OBSERVED_LEASE_DURATIONS

    def test_the_board_clears_when_its_slowest_line_clears(
        self, three_waiters: CapacityBoard
    ) -> None:
        status = three_waiters.status()

        assert status.clear.seconds == max(
            float(queue.clear.seconds or 0.0) for queue in status.queues
        )
        assert status.clear.basis is WaitBasis.OBSERVED_LEASE_DURATIONS


@pytest.fixture
def mixed_chain(clock: StoppedClock) -> CapacityBoard:
    """A chain of two holders, one predicted from history and one from a TTL.

    The ``LIGHT`` holder has no clean release of its own footprint anywhere, so
    its only prediction is its ``expires_at``; the ``SERVICE`` holder has
    three. Its TTL is set *shorter* than the mean on purpose, so the walk
    reaches it first and the waiter needs both to go — which is the only
    arrangement in which a chain genuinely mixes the two bases.
    """
    built = board_over(MIXED_CHAIN, clock)
    _history_of_three_service_holds(built, clock)
    assert built.reserve(claim("service-holder", footprint=Footprint.SERVICE)).granted
    assert built.reserve(
        claim("light-holder", footprint=Footprint.LIGHT, ttl_seconds=60)
    ).granted
    answer = built.reserve(claim("waiter", footprint=Footprint.SERVICE))
    assert answer.outcome is ClaimOutcome.QUEUED, answer.message
    return built


class TestATtlPredictionIsAnUpperBoundAndItIsSticky:
    """AC4. A bound and a forecast are different claims, and a chain is only
    as strong as its weakest link."""

    def test_a_mixed_chain_reports_a_number_on_the_weaker_footing(
        self, mixed_chain: CapacityBoard
    ) -> None:
        wait = place_of(queue_on(mixed_chain.status(), HOST_POOL_ID), _only_waiter(mixed_chain)).wait

        assert wait.seconds is not None, "an answer we hold was thrown away"
        assert wait.basis is WaitBasis.TTL_BOUND
        assert wait.basis is not WaitBasis.OBSERVED_LEASE_DURATIONS

    def test_the_number_is_the_moment_the_chain_actually_frees_the_claim(
        self, mixed_chain: CapacityBoard
    ) -> None:
        """Both holders have to go before a 1.0-cpu waiter fits, so the answer
        is the later of the two horizons — the TTL at 60s does not free it."""
        wait = place_of(queue_on(mixed_chain.status(), HOST_POOL_ID), _only_waiter(mixed_chain)).wait

        assert wait.seconds == float(SERVICE_HOLD_SECONDS)

    def test_a_chain_of_only_predicted_holders_keeps_the_stronger_basis(
        self, three_waiters_basis: WaitBasis
    ) -> None:
        """The other side of the stickiness, so ``TTL_BOUND`` cannot be met by
        reporting it unconditionally."""
        assert three_waiters_basis is WaitBasis.OBSERVED_LEASE_DURATIONS


@pytest.fixture
def three_waiters_basis(clock: StoppedClock) -> WaitBasis:
    built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
    _history_of_three_service_holds(built, clock)
    for index in range(2):
        assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
    assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
        ClaimOutcome.QUEUED
    )
    return queue_on(built.status(), HOST_POOL_ID).clear.basis


def _only_waiter(board: CapacityBoard) -> str:
    waiting = board.status().waiting
    assert len(waiting) == 1, waiting
    return waiting[0].lease_id


# ---- AC3: absent is not zero, and zero is not absent --------------------


class TestAbsentForWantOfHistoryIsNotZero:
    """AC3. Two boards, asserted against each other: ``None`` means unknown and
    ``0.0`` means the line is empty, and collapsing them tells a caller polling
    an unpredictable board that its turn has come."""

    @pytest.fixture
    def unpredictable(self, clock: StoppedClock) -> CapacityBoard:
        """Waiting claims, no released lease anywhere, and holders with no TTL.

        The holders are written into the store rather than granted, because the
        grant path always stamps ``expires_at`` — and a held record carrying
        none is a state the store can hold, that ``reclaim_expired`` leaves
        alone, and that ``status()`` has to answer for. Without it there is
        nothing left to bound the wait with, which is the case AC3 names.
        """
        store = InMemoryCapacityStore()
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock, store=store)
        for index in range(2):
            store.put_lease(
                LeaseRecord(
                    lease_id=f"timeless-{index}",
                    status=LeaseStatus.HELD,
                    pool_ids=[HOST_POOL_ID],
                    holder_label=f"timeless-{index}",
                    footprint=Footprint.SERVICE,
                    cpus=1.0,
                    memory_mb=1024,
                    position=0,
                    requested_at=clock.now,
                    granted_at=clock.now,
                    expires_at=None,
                )
            )
        built.recompute_pool_totals(HOST_POOL_ID)
        answer = built.reserve(claim("waiter", footprint=Footprint.SERVICE))
        assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_a_waiting_claim_with_nothing_to_predict_from_reports_absent(
        self, unpredictable: CapacityBoard
    ) -> None:
        status = unpredictable.status()
        queue = queue_on(status, HOST_POOL_ID)

        assert [record.end_reason for record in status.held] == [None, None]
        assert queue.depth == 1
        assert queue.places[0].wait.seconds is None
        assert queue.places[0].wait.seconds != 0.0
        assert queue.places[0].wait.basis is WaitBasis.NO_HISTORY
        assert queue.clear.seconds is None
        assert queue.clear.basis is WaitBasis.NO_HISTORY

    def test_a_board_with_nothing_waiting_reports_zero_on_an_empty_line(
        self, clock: StoppedClock
    ) -> None:
        idle = board_over(ONE_COUNTER_TWO_SERVICE, clock)
        assert idle.reserve(claim("lone-holder", footprint=Footprint.SERVICE)).granted

        status = idle.status()

        assert status.queues == (), "a zero-depth queue was emitted for an empty line"
        assert status.clear.seconds == 0.0
        assert status.clear.basis is WaitBasis.EMPTY_LINE

    def test_the_two_boards_are_distinguishable_on_the_same_two_fields(
        self, unpredictable: CapacityBoard, clock: StoppedClock
    ) -> None:
        """The contrast named, in one assertion, so neither case can be met by
        a constant."""
        idle = board_over(ONE_COUNTER_TWO_SERVICE, StoppedClock())

        absent = unpredictable.status().clear
        empty = idle.status().clear

        assert (absent.seconds, absent.basis) == (None, WaitBasis.NO_HISTORY)
        assert (empty.seconds, empty.basis) == (0.0, WaitBasis.EMPTY_LINE)


# ---- AC5: a line that decides nothing invents no place and no wait -------


class TestARaceDomainInventsNothing:
    """AC5. ``EvenShare`` queues while promising ``OrderGuarantee.RACE``, so
    walking its waiters as a line would produce a number with no meaning."""

    @pytest.fixture
    def racing(self, clock: StoppedClock) -> CapacityBoard:
        built = board_over(EVEN_SHARE, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}")).granted
        for index in range(2):
            answer = built.reserve(claim(f"racer-{index}"))
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_no_place_and_no_wait_is_invented(self, racing: CapacityBoard) -> None:
        queue = queue_on(racing.status(), HOST_POOL_ID)

        assert [place.place for place in queue.places] == [0, 0]
        for place in queue.places:
            assert place.wait.seconds is None
            assert place.wait.basis is WaitBasis.RACE_ORDER
        assert queue.clear.basis is WaitBasis.RACE_ORDER
        assert queue.clear.seconds is None

    def test_the_depth_is_still_the_real_count_and_the_order_says_why(
        self, racing: CapacityBoard
    ) -> None:
        """The depth is a fact about the board, not a consequence of the order
        guarantee: a `RACE` domain still knows how many are waiting."""
        status = racing.status()
        queue = queue_on(status, HOST_POOL_ID)

        assert queue.depth == 2 == len(status.waiting)
        assert queue.order is OrderGuarantee.RACE
        assert queue.order_reason.strip() != ""

    def test_a_fifo_queue_on_the_same_shape_of_board_does_rank_its_waiters(
        self, clock: StoppedClock
    ) -> None:
        """So ``place == 0`` cannot be met by never ranking anything."""
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        for index in range(2):
            assert built.reserve(claim(f"waiter-{index}", footprint=Footprint.SERVICE)).outcome is (
                ClaimOutcome.QUEUED
            )

        queue = queue_on(built.status(), HOST_POOL_ID)

        assert [place.place for place in queue.places] == [1, 2]
        assert queue.order is OrderGuarantee.FIFO


# ---- AC6: only clean releases feed the history --------------------------


class TestOnlyACleanReleaseTeachesTheEstimate:
    """AC6. A lease the reaper ended records the moment it noticed, not the
    moment the work finished, so folding it in teaches the estimator that every
    claim lasts exactly one TTL.

    Asserted on the reported estimate rather than on an internal history list:
    a test that reads the list pins the implementation and would pass over a
    derivation that filtered the list and then ignored it.
    """

    @pytest.fixture
    def measured(self, clock: StoppedClock) -> tuple[CapacityBoard, dict[str, str]]:
        built = board_over(
            HISTORY_BOARD,
            clock,
            ceilings={HOST_POOL_ID: TIGHT_HOST, DOCKER_POOL_ID: ROOMY_DOCKER},
        )
        for index in range(3):
            answer = built.reserve(
                claim(
                    f"history-{index}",
                    footprint=Footprint.SERVICE,
                    pool_ids=(DOCKER_POOL_ID,),
                )
            )
            assert answer.granted, answer.message
            clock.advance(seconds=SERVICE_HOLD_SECONDS)
            assert built.release(answer.lease_id).released is True
        # Two more `SERVICE` holds on the roomy pool, granted before anything
        # queues on the tight one: one will be released cleanly and one reaped,
        # and neither can unblock the line being measured.
        clean = built.reserve(
            claim("to-be-released", footprint=Footprint.SERVICE, pool_ids=(DOCKER_POOL_ID,))
        )
        reaped = built.reserve(
            claim(
                "to-be-reaped",
                footprint=Footprint.SERVICE,
                pool_ids=(DOCKER_POOL_ID,),
                ttl_seconds=600,
            )
        )
        assert clean.granted and reaped.granted
        assert built.reserve(
            claim("holder", footprint=Footprint.SERVICE, pool_ids=(HOST_POOL_ID,))
        ).granted
        waiter = built.reserve(
            claim("waiter", footprint=Footprint.SERVICE, pool_ids=(HOST_POOL_ID,))
        )
        assert waiter.outcome is ClaimOutcome.QUEUED, waiter.message
        return (built, {"clean": clean.lease_id, "reaped": reaped.lease_id})

    @staticmethod
    def _estimate(board: CapacityBoard) -> WaitEstimate:
        return queue_on(board.status(), HOST_POOL_ID).places[0].wait

    def test_the_estimate_moves_with_a_clean_release_and_not_with_a_reaped_one(
        self, measured: tuple[CapacityBoard, dict[str, str]], clock: StoppedClock
    ) -> None:
        board, leases = measured

        before = self._estimate(board)
        assert before == WaitEstimate(float(SERVICE_HOLD_SECONDS), WaitBasis.OBSERVED_LEASE_DURATIONS)

        clock.advance(seconds=60)
        assert board.release(leases["clean"]).released is True
        after_clean = self._estimate(board)

        # Four clean holds now: 300, 300, 300, 60.
        assert after_clean.seconds == pytest.approx((300 + 300 + 300 + 60) / 4)
        assert after_clean.seconds != before.seconds, "a clean release taught nothing"
        assert after_clean.basis is WaitBasis.OBSERVED_LEASE_DURATIONS

        clock.advance(seconds=3000)
        reclaimed = board.reclaim_expired()
        assert [item.end_reason for item in reclaimed.reclaimed] == [EndReason.TTL_EXPIRED]
        assert [item.lease_id for item in reclaimed.reclaimed] == [leases["reaped"]]
        after_reap = self._estimate(board)

        assert after_reap.seconds == after_clean.seconds, (
            "a lease the reaper ended moved the estimate, which biases every "
            "answer toward exactly one TTL"
        )

    @pytest.mark.parametrize(
        "unclean",
        [EndReason.TTL_EXPIRED, EndReason.PID_GONE, EndReason.FORCE_RELEASED, EndReason.ABANDONED],
    )
    def test_no_end_reason_a_third_party_wrote_feeds_the_history(
        self, measured: tuple[CapacityBoard, dict[str, str]], clock: StoppedClock, unclean: EndReason
    ) -> None:
        """Every reason that is somebody else noticing rather than the work
        finishing. Parametrised rather than asserted on a named constant, so a
        filter that happens to exclude only ``TTL_EXPIRED`` fails."""
        board, leases = measured
        before = self._estimate(board)

        clock.advance(seconds=5000)
        assert board.release(leases["clean"], reason=unclean).released is True

        assert self._estimate(board).seconds == before.seconds

    @pytest.mark.parametrize("clean", [EndReason.RELEASED, EndReason.RUN_COMPLETED])
    def test_both_clean_reasons_do_feed_it(
        self, measured: tuple[CapacityBoard, dict[str, str]], clock: StoppedClock, clean: EndReason
    ) -> None:
        """The other branch, so the exclusion above is not met by a history
        nothing ever reaches."""
        board, leases = measured
        before = self._estimate(board)

        clock.advance(seconds=60)
        assert board.release(leases["clean"], reason=clean).released is True

        assert self._estimate(board).seconds != before.seconds


# ---- AC7, AC8, AC9: grouped before ranked, 1-based, stable --------------


@pytest.fixture
def interleaved(clock: StoppedClock) -> CapacityBoard:
    """Two counters whose arrival tickets interleave: 5 and 7 on ``host``,
    3 and 9 on ``docker``.

    Sorted into one flat tuple those four are 3, 5, 7, 9 — two lines woven
    together. A ranking taken over that tuple numbers the ``host`` pair 2 and
    3, which is the defect AC7 exists for.
    """
    built = board_over(TWO_COUNTERS, clock)
    assert built.reserve(claim("host-holder", pool_ids=(HOST_POOL_ID,))).granted
    assert built.reserve(claim("docker-holder", pool_ids=(DOCKER_POOL_ID,))).granted

    burn(built, DOCKER_POOL_ID, 1)
    docker_first = built.reserve(claim("docker-at-3", pool_ids=(DOCKER_POOL_ID,)))
    burn(built, HOST_POOL_ID, 3)
    host_first = built.reserve(claim("host-at-5", pool_ids=(HOST_POOL_ID,)))
    burn(built, HOST_POOL_ID, 1)
    host_second = built.reserve(claim("host-at-7", pool_ids=(HOST_POOL_ID,)))
    burn(built, DOCKER_POOL_ID, 5)
    docker_second = built.reserve(claim("docker-at-9", pool_ids=(DOCKER_POOL_ID,)))

    for answer in (docker_first, host_first, host_second, docker_second):
        assert answer.outcome is ClaimOutcome.QUEUED, answer.message
    stored = {record.holder_label: record.position for record in built.status().waiting}
    assert stored == {"docker-at-3": 3, "host-at-5": 5, "host-at-7": 7, "docker-at-9": 9}, stored
    return built


def _label_places(board: CapacityBoard, counter: str) -> list[tuple[str, int]]:
    labels = {record.lease_id: record.holder_label for record in board.status().waiting}
    queue = queue_on(board.status(), counter)
    return [(labels[place.lease_id], place.place) for place in queue.places]


class TestWaitingClaimsAreGroupedBeforeTheyAreRanked:
    """AC7. A queue is per counter pool, and the flat ``waiting`` tuple is not
    its input."""

    def test_each_counter_gets_its_own_queue_of_its_own_claims(
        self, interleaved: CapacityBoard
    ) -> None:
        status = interleaved.status()

        assert len(status.queues) == 2
        assert sorted(queue.counter_pool_id for queue in status.queues) == [
            DOCKER_POOL_ID,
            HOST_POOL_ID,
        ]
        assert [queue.depth for queue in status.queues] == [2, 2]
        assert _label_places(interleaved, HOST_POOL_ID) == [("host-at-5", 1), ("host-at-7", 2)]
        assert _label_places(interleaved, DOCKER_POOL_ID) == [
            ("docker-at-3", 1),
            ("docker-at-9", 2),
        ]

    def test_no_queue_holds_a_claim_from_the_other_counter(
        self, interleaved: CapacityBoard
    ) -> None:
        labels = {
            record.lease_id: record.holder_label for record in interleaved.status().waiting
        }

        for queue in interleaved.status().queues:
            for place in queue.places:
                assert labels[place.lease_id].startswith(queue.counter_pool_id), (
                    f"{labels[place.lease_id]} was ranked in the {queue.counter_pool_id} line"
                )

    def test_the_flat_waiting_tuple_still_reports_every_record(
        self, interleaved: CapacityBoard
    ) -> None:
        """``waiting`` is the record set and ``queues`` is the view over it.
        Removing either loses something no criterion asks to lose."""
        status = interleaved.status()

        assert len(status.waiting) == 4
        assert sum(queue.depth for queue in status.queues) == 4

    def test_waiting_is_read_as_a_set_rather_than_filtered_from_the_held_list(
        self, interleaved: CapacityBoard
    ) -> None:
        """No claim appears in both, and the queues name only waiting claims."""
        held = {record.lease_id for record in interleaved.status().held}
        queued = {
            place.lease_id
            for queue in interleaved.status().queues
            for place in queue.places
        }

        assert held & queued == set()
        assert queued == {record.lease_id for record in interleaved.status().waiting}


class TestAPlaceIsARankNotAnArrivalTicket:
    """AC8. ``LeaseRecord.position`` comes from a counter that never resets."""

    def test_three_claims_stored_at_five_seven_and_nine_read_as_one_two_three(
        self, clock: StoppedClock
    ) -> None:
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        burn(built, HOST_POOL_ID, 2)
        first = built.reserve(claim("at-5", footprint=Footprint.SERVICE))
        burn(built, HOST_POOL_ID, 1)
        second = built.reserve(claim("at-7", footprint=Footprint.SERVICE))
        burn(built, HOST_POOL_ID, 1)
        third = built.reserve(claim("at-9", footprint=Footprint.SERVICE))
        for answer in (first, second, third):
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message

        queue = queue_on(built.status(), HOST_POOL_ID)
        stored = {record.lease_id: record.position for record in built.status().waiting}

        assert sorted(stored.values()) == [5, 7, 9], stored
        assert [place.place for place in queue.places] == [1, 2, 3]
        assert [place.lease_id for place in queue.places] == [
            first.lease_id,
            second.lease_id,
            third.lease_id,
        ]
        assert [place.place for place in queue.places] != sorted(stored.values()), (
            "the place in line is the arrival ticket"
        )

    def test_a_place_is_never_zero_in_a_line_that_decides_the_order(
        self, interleaved: CapacityBoard
    ) -> None:
        """``position == 0`` is a real stored value meaning "no line here", so
        a ranking that passes it through would report a first place of zero."""
        for queue in interleaved.status().queues:
            assert all(place.place >= 1 for place in queue.places)
            assert [place.place for place in queue.places] == list(
                range(1, queue.depth + 1)
            )


class TestAPlaceIsStableAcrossReadsThatChangeNothing:
    """AC9. ``status()`` performs no mutation, and a derivation that reached a
    counter rather than a rank would drift read over read."""

    def test_three_reads_with_no_intervening_mutation_pair_the_same_way(
        self, interleaved: CapacityBoard
    ) -> None:
        reads = [
            tuple(
                (queue.counter_pool_id, tuple((p.lease_id, p.place) for p in queue.places))
                for queue in sorted(
                    board.queues, key=lambda queue: queue.counter_pool_id
                )
            )
            for board in (interleaved.status(), interleaved.status(), interleaved.status())
        ]

        assert reads[0] == reads[1] == reads[2]
        # Asserted on the full pairing, not on the depths: two queues of two
        # whose members swapped places would match on depth alone.
        assert len(reads[0]) == 2
        assert all(len(places) == 2 for _, places in reads[0])

    def test_the_same_reads_on_the_one_counter_board_are_stable_too(
        self, three_waiters: CapacityBoard
    ) -> None:
        pairings = {
            tuple((place.lease_id, place.place) for place in queue_on(
                three_waiters.status(), HOST_POOL_ID
            ).places)
            for _ in range(3)
        }

        assert len(pairings) == 1

    @pytest.fixture
    def three_waiters(self, clock: StoppedClock) -> CapacityBoard:
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
        _history_of_three_service_holds(built, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        for index in range(3):
            assert built.reserve(claim(f"waiter-{index}", footprint=Footprint.SERVICE)).outcome is (
                ClaimOutcome.QUEUED
            )
        return built


# ---- AC10, off a real board ---------------------------------------------


class TestTheReportedCeilingSaysWhereEachNumberCameFrom:
    """AC10's one half that only a board can show: a probed machine and a
    configured cap are told apart through ``PoolStatus.origin_of``."""

    def test_a_probed_one_cpu_machine_and_a_one_slot_cap_are_told_apart(
        self, clock: StoppedClock
    ) -> None:
        probed = CapacityBoard(
            InMemoryCapacityStore(),
            settings=CapacitySettings(max_leases=1, headroom=1.0),
            ceiling_source=_ProbeOf(ncpu=1, mem_total_bytes=1024 * 1024 * 1024),
            clock=clock,
        )
        probed.refresh_ceiling(HOST_POOL_ID)

        pool = probed.status().pools[0]

        assert pool.origin_of(CapacityResource.CPUS) is CeilingOrigin.PROBE
        assert pool.origin_of(CapacityResource.MEMORY_MB) is CeilingOrigin.PROBE
        assert pool.origin_of(CapacityResource.SLOTS) is CeilingOrigin.CONFIG_OVERRIDE
        assert pool.ceiling_leases == 1
        assert pool.origin_of(CapacityResource.CPUS).discovered is True
        assert pool.origin_of(CapacityResource.SLOTS).operator_set is True


class _ProbeOf:
    def __init__(self, *, ncpu: int, mem_total_bytes: int) -> None:
        self._probe = CapacityProbe(
            outcome=ProbeOutcome.OK, ncpu=ncpu, mem_total_bytes=mem_total_bytes
        )

    def probe(self) -> CapacityProbe:
        return self._probe


# ---- AC11: the new numbers say where they came from ---------------------


class TestEveryNewNumberSaysWhereItCameFrom:
    """AC11. The collection rule in ``test_capacity_calibration.py`` already
    reaches the new module's constants; what it does not reach is the numeric
    fields of the new reported types, so those are collected here with the same
    collector and held to the same bar.

    The house spelling for a field is ``field(metadata={"calibration": ...})``,
    which is what ``HardCount.slots`` and every ``CapacitySettings`` field use
    and what the collector reads; the module-level constants carry theirs in
    their own module's ``CALIBRATIONS`` table.
    """

    def test_the_new_modules_constants_are_reached_and_calibrated(self) -> None:
        from test_capacity_calibration import module_thresholds, uncalibrated

        line = importlib.import_module("lore_eden.capacity.line")
        reached = module_thresholds(line)

        assert reached, "the new module declares no number the rule can reach"
        assert uncalibrated(reached) == []

    def test_no_borrowed_figure_is_claimed_as_a_measurement_taken_here(self) -> None:
        """This package has no production ledger to replay, so every figure in
        the projection came from somewhere else and has to say so."""
        from test_capacity_calibration import module_thresholds

        line = importlib.import_module("lore_eden.capacity.line")
        offenders = []
        for name, calibration in module_thresholds(line).items():
            prose = f"{calibration.measurement} {calibration.sample}".lower()
            if "never measured here" not in prose and "not measured" not in prose:
                offenders.append(f"{name}: claims a measurement taken here")
            if "loregarden" not in prose and "never measured here" in prose:
                offenders.append(f"{name}: does not say whose figure it is")

        assert offenders == [], offenders

    @pytest.mark.parametrize(
        ("reported", "field_name"),
        [(QueueStatus, "depth"), (QueuePlace, "place"), (PoolStatus, "slots_in_use")],
    )
    def test_every_numeric_field_this_change_adds_carries_its_calibration(
        self, reported: type, field_name: str
    ) -> None:
        """Scoped to the fields this change introduces. ``PoolStatus`` already
        carried nine numbers before it and none of them is this ticket's to
        explain, so a whole-type sweep would fail for somebody else's reason."""
        from test_capacity_calibration import dataclass_thresholds, uncalibrated

        qualified = f"{reported.__module__}.{reported.__name__}.{field_name}"
        reached = dataclass_thresholds(reported)

        assert qualified in reached, f"{field_name} is not a number the rule reaches"
        assert uncalibrated({qualified: reached[qualified]}) == []

    def test_the_exclusion_list_did_not_grow_to_cover_the_new_module(self) -> None:
        from test_capacity_calibration import EXCLUDED

        assert list(EXCLUDED) == ["lore_eden.capacity.ceiling.MIB"]


# ---- AC12: one scan, and an unreadable board is not an idle one ---------


class TestTheHistoryCostsNoExtraStoreCall:
    """AC12. ``status()`` already scans every record, ``RELEASED`` ones
    included, so a derivation that reads that scan adds nothing — and one that
    calls ``leases(statuses=(RELEASED,))`` adds a full extra read on every
    poll, which is the one every waiter makes."""

    def test_one_status_call_makes_exactly_one_scan_and_no_filtered_read(
        self, clock: StoppedClock
    ) -> None:
        store = CountingStore()
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock, store=store)
        _history_of_three_service_holds(built, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
            ClaimOutcome.QUEUED
        )
        store.calls.clear()

        status = built.status()

        assert status.queues, "the fixture stopped exercising the queue derivation"
        assert store.calls.get("scan_leases") == 1, store.calls
        assert store.calls.get("leases", 0) == 0, store.calls

    def test_an_unreachable_board_is_not_reported_as_a_line_that_clears_at_once(
        self,
    ) -> None:
        """``queues == ()`` is what an idle board reports and what a board
        nobody could read reports. Only the first of them clears in zero
        seconds; the second is empty for want of an answer."""
        down = CapacityBoard(UnreachableStore(), settings=ONE_COUNTER_TWO_SERVICE).status()

        assert down.unusable is True
        assert down.queues == ()
        assert down.clear.seconds is None, "a board nobody read was reported as idle"
        assert down.clear.basis is not WaitBasis.EMPTY_LINE
        assert down.clear.basis is WaitBasis.NO_HISTORY
        assert down.ledger_name == UnreachableStore.LEDGER
        assert UnreachableStore.BOOM in down.ledger_error

    def test_a_healthy_idle_board_still_reports_the_empty_line(
        self, clock: StoppedClock
    ) -> None:
        """The other side of the same pair, so ``None`` cannot be returned
        unconditionally."""
        idle = board_over(ONE_COUNTER_TWO_SERVICE, clock).status()

        assert (idle.unusable, idle.queues) == (False, ())
        assert (idle.clear.seconds, idle.clear.basis) == (0.0, WaitBasis.EMPTY_LINE)


# ---- the field audit AC1 asks for --------------------------------------

#: Names that express a share of a ceiling rather than a count of something.
#: A consumer handed one of these cannot recover the two numbers behind it.
_SHARE_WORDS = (
    "ratio",
    "fraction",
    "percent",
    "pct",
    "proportion",
    "utilisation",
    "utilization",
    "saturation",
    "load_factor",
    "share_of",
)


def _shares_of_a_ceiling(types: tuple[type, ...]) -> list[str]:
    """Every name on these types that reads as a pre-divided number.

    Fields, properties and plain methods alike: the audit is about what a
    consumer can read off the answer, and a property is indistinguishable from
    a field at the point of reading.
    """
    offenders = []
    for cls in types:
        names = set()
        if dataclasses.is_dataclass(cls):
            names.update(field.name for field in dataclasses.fields(cls))
        names.update(
            name for name in vars(cls) if not name.startswith("_")
        )
        for name in sorted(names):
            if any(word in name.lower() for word in _SHARE_WORDS):
                offenders.append(f"{cls.__name__}.{name}")
        if not dataclasses.is_dataclass(cls):
            continue
        hints = typing.get_type_hints(cls)
        for field in dataclasses.fields(cls):
            if field.name in ("depth", "place", "slots_in_use"):
                assert hints[field.name] is int, (
                    f"{cls.__name__}.{field.name} is {hints[field.name]}, not a count"
                )
    return offenders


# ---- the answer is derived from the records, not from the row order -----


class ReorderedStore:
    """An in-memory store that hands its records back in a different order.

    ``InMemoryCapacityStore`` keeps insertion order, and in every fixture here
    the claims are made in the order their positions run — so scan order and
    rank order coincide and a derivation that ranks by *row* order passes
    every case above. A store is free to return its records in any order:
    ``scan_leases`` makes no promise about it, and only ``leases()`` is
    documented as ordered by position. Two re-orderings, both fixed rather
    than shuffled, so a failure reproduces.
    """

    def __init__(self, reorder) -> None:
        self.inner = InMemoryCapacityStore()
        self.reorder = reorder

    def scan_leases(self):
        scan = self.inner.scan_leases()
        return LeaseScan(records=tuple(self.reorder(scan.records)), unreadable=scan.unreadable)

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


#: Four fixed re-orderings. Keyed on ``holder_label`` rather than on
#: ``lease_id`` where the answer has to be compared between two boards: a lease
#: id is a fresh uuid per run, and ``InMemoryCapacityStore.scan_leases`` already
#: sorts its rows by it — so "the order the store scanned in" is *itself*
#: different on every run, and a case built against it catches a row-order
#: ranking only some of the time. These four are the same on every run.
REORDERINGS = {
    "reversed": lambda records: tuple(reversed(records)),
    "rotated": lambda records: tuple(records[1:]) + tuple(records[:1]),
    "by_lease_id": lambda records: tuple(
        sorted(records, key=lambda record: record.lease_id, reverse=True)
    ),
    # The two that decide which counter pool is *seen* first, which is a
    # different property from which claim within one line is seen first.
    "host_first": lambda records: tuple(
        sorted(records, key=lambda record: record.holder_label, reverse=True)
    ),
    "docker_first": lambda records: tuple(
        sorted(records, key=lambda record: record.holder_label)
    ),
}

#: What the interleaved board's two lines read as, whatever order its rows
#: arrive in: 5 before 7 on ``host``, 3 before 9 on ``docker``, each numbered
#: from one.
INTERLEAVED_LINES = {
    HOST_POOL_ID: (("host-at-5", 1), ("host-at-7", 2)),
    DOCKER_POOL_ID: (("docker-at-3", 1), ("docker-at-9", 2)),
}


def _interleave(board: CapacityBoard) -> dict[str, str]:
    """Four waiters over two counters, arriving 3, 5, 7, 9 — label by lease id."""
    assert board.reserve(claim("host-holder", pool_ids=(HOST_POOL_ID,))).granted
    assert board.reserve(claim("docker-holder", pool_ids=(DOCKER_POOL_ID,))).granted
    answers = {}
    for label, counter, tickets in (
        ("docker-at-3", DOCKER_POOL_ID, 1),
        ("host-at-5", HOST_POOL_ID, 3),
        ("host-at-7", HOST_POOL_ID, 1),
        ("docker-at-9", DOCKER_POOL_ID, 5),
    ):
        burn(board, counter, tickets)
        answer = board.reserve(claim(label, pool_ids=(counter,)))
        assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        answers[answer.lease_id] = label
    return answers


def _pairs(status: BoardStatus) -> tuple[tuple[str, tuple[tuple[str, int], ...]], ...]:
    """The whole queue view as one comparable value, in the order it was reported."""
    return tuple(
        (queue.counter_pool_id, tuple((place.lease_id, place.place) for place in queue.places))
        for queue in status.queues
    )


class TestTheQueueViewDoesNotDependOnTheRowOrder:
    """AC8 and AC9, against the trap neither can currently fail on.

    Every queue in this file is built by claiming in position order over a
    store that preserves insertion order, so ``enumerate(scan.records)`` —
    no grouping, no sort, rank straight off the row order — produces the right
    answer for all of them. It is the same class of defect as ranking over the
    flat ``waiting`` tuple, one layer lower down, and a store is entitled to
    return its rows in any order at all.
    """

    @pytest.mark.parametrize("name", sorted(REORDERINGS))
    def test_the_pairing_is_the_same_whatever_order_the_store_scans_in(
        self, name: str
    ) -> None:
        reordered = board_over(
            TWO_COUNTERS, StoppedClock(), store=ReorderedStore(REORDERINGS[name])
        )
        labels = _interleave(reordered)

        lines = {
            counter: tuple((labels[lease_id], place) for lease_id, place in places)
            for counter, places in _pairs(reordered.status())
        }

        assert lines == INTERLEAVED_LINES, "the rank was read off the row order"

    @pytest.mark.parametrize("name", sorted(REORDERINGS))
    def test_the_queues_are_reported_in_an_order_of_the_board_not_of_the_rows(
        self, name: str
    ) -> None:
        """AC9 asserts the pairing per queue *after sorting the queues by
        counter*, which is the one thing a caller handed a tuple cannot do for
        itself — it has to be told what the order means. Two boards carrying
        the same two lines must therefore report them the same way round,
        whatever order their stores hand the rows back in.

        Which order is not pinned: by counter, by depth, by the order the
        domains were registered are all answers. Iterating a grouping keyed in
        row order is not one — it makes ``queues[0]`` mean whichever line the
        store happened to mention first."""
        mirrored = board_over(
            TWO_COUNTERS, StoppedClock(), store=ReorderedStore(REORDERINGS["docker_first"])
        )
        _interleave(mirrored)
        reordered = board_over(
            TWO_COUNTERS, StoppedClock(), store=ReorderedStore(REORDERINGS[name])
        )
        _interleave(reordered)

        reads = [
            tuple(queue.counter_pool_id for queue in reordered.status().queues)
            for _ in range(3)
        ]

        assert reads[0] == reads[1] == reads[2], "two reads of one board disagreed"
        assert reads[0] == tuple(
            queue.counter_pool_id for queue in mirrored.status().queues
        ), "the reported order followed the row order"

    def test_two_reads_of_an_unchanged_board_are_the_same_whole_answer(
        self, interleaved: CapacityBoard, mixed_chain: CapacityBoard
    ) -> None:
        """Wider than AC9's pairing: the whole ``BoardStatus`` compares equal,
        so nothing anywhere in the queue view drifts between two reads of a
        board nothing touched."""
        for board in (interleaved, mixed_chain):
            assert board.status() == board.status()


# ---- reading the board writes nothing to it -----------------------------


#: Every method on the store protocol that changes something.
WRITES = (
    "take_position",
    "put_lease",
    "claim_lease_status",
    "set_ceiling",
    "recompute_pool_totals",
    "claim_capacity",
    "return_capacity",
)


class TestReadingTheBoardChangesNothingOnIt:
    """AC9's stability has a cause, and the cause is that ``status()`` is a
    read. AC12 counts the reads it makes; nothing counts the writes.

    A derivation reaching for ``take_position`` to learn where a line starts
    would move the counter on every poll — so the next claimant's arrival
    ticket jumps by the number of times anybody looked, and the fourth read of
    an unchanged board reports a different line from the first.
    """

    @pytest.fixture
    def counted(self, clock: StoppedClock) -> CountingStore:
        store = CountingStore()
        built = board_over(TWO_COUNTERS, clock, store=store)
        _interleave(built)
        store.calls.clear()
        assert built.status().queues, "the fixture stopped exercising the derivation"
        return store

    @pytest.mark.parametrize("method", WRITES)
    def test_no_write_is_made_while_the_board_is_read(
        self, counted: CountingStore, method: str
    ) -> None:
        assert counted.calls.get(method, 0) == 0, counted.calls

    def test_the_pools_are_read_once_rather_than_once_per_line(
        self, counted: CountingStore
    ) -> None:
        """Two counters, one read. A per-queue read is a second full round trip
        against the store on the one call every waiter makes repeatedly."""
        assert counted.calls.get("get_pools") == 1, counted.calls

    def test_the_arrival_counter_is_where_it_was_before_anybody_looked(
        self, clock: StoppedClock
    ) -> None:
        """Asserted on the counter itself rather than on a call count, so a
        derivation that moves it by any route at all is caught."""
        store = CountingStore()
        built = board_over(TWO_COUNTERS, clock, store=store)
        _interleave(built)
        before = store.inner.take_position(HOST_POOL_ID)

        for _ in range(3):
            built.status()

        assert store.inner.take_position(HOST_POOL_ID) == before + 1


# ---- what every answer has to satisfy, on every board -------------------


def _loaded(
    settings: CapacitySettings,
    clock: StoppedClock,
    *,
    holders: int,
    waiters: int,
    history: bool = False,
) -> CapacityBoard:
    """``holders`` granted and ``waiters`` queued, all of one footprint."""
    built = board_over(settings, clock)
    if history:
        _history_of_three_service_holds(built, clock)
    for index in range(holders):
        assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
    for index in range(waiters):
        answer = built.reserve(claim(f"waiter-{index}", footprint=Footprint.SERVICE))
        assert answer.outcome is ClaimOutcome.QUEUED, answer.message
    return built


def _timeless_holders(clock: StoppedClock) -> CapacityBoard:
    """Two holders with no history and no TTL, and one waiter behind them."""
    store = InMemoryCapacityStore()
    built = board_over(ONE_COUNTER_TWO_SERVICE, clock, store=store)
    for index in range(2):
        store.put_lease(_held(f"timeless-{index}", clock.now, footprint=Footprint.SERVICE))
    built.recompute_pool_totals(HOST_POOL_ID)
    assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
        ClaimOutcome.QUEUED
    )
    return built


def _held(
    lease_id: str,
    now: datetime,
    *,
    footprint: Footprint,
    expires_at: datetime | None = None,
) -> LeaseRecord:
    cpus, memory_mb = CLASS_WEIGHTS[footprint]
    return LeaseRecord(
        lease_id=lease_id,
        status=LeaseStatus.HELD,
        pool_ids=[HOST_POOL_ID],
        holder_label=lease_id,
        footprint=footprint,
        cpus=cpus,
        memory_mb=memory_mb,
        position=0,
        requested_at=now,
        granted_at=now,
        expires_at=expires_at,
    )


def _racing(clock: StoppedClock) -> CapacityBoard:
    built = board_over(EVEN_SHARE, clock)
    for index in range(2):
        assert built.reserve(claim(f"holder-{index}")).granted
    for index in range(2):
        assert built.reserve(claim(f"racer-{index}")).outcome is ClaimOutcome.QUEUED
    return built


#: Every shape of board this suite reaches, by what it is. The invariants below
#: are asserted over all of them, so a board shape nobody wrote a case for is
#: still held to them.
BOARDS = {
    "idle": lambda clock: _loaded(ONE_COUNTER_TWO_SERVICE, clock, holders=1, waiters=0),
    "two_predictable_counters": lambda clock: _two_predictable_counters(clock),
    "lapsed_ttl": lambda clock: _lapsed_ttl(clock),
    "empty": lambda clock: board_over(ONE_COUNTER_TWO_SERVICE, clock),
    "predictable": lambda clock: _loaded(
        ONE_COUNTER_TWO_SERVICE, clock, holders=2, waiters=3, history=True
    ),
    "unpredictable": _timeless_holders,
    "ttl_only": lambda clock: _loaded(ONE_COUNTER_TWO_SERVICE, clock, holders=2, waiters=2),
    "racing": _racing,
    "two_counters": lambda clock: _two_counters(clock),
}


def _two_counters(clock: StoppedClock) -> CapacityBoard:
    built = board_over(TWO_COUNTERS, clock)
    _interleave(built)
    return built


#: One slot on each of two counters, so each line is served by its own holder
#: and the two lines clear at different moments.
TWO_TIGHT_COUNTERS = {HOST_POOL_ID: TIGHT_HOST, DOCKER_POOL_ID: TIGHT_HOST}


def _two_predictable_counters(clock: StoppedClock) -> CapacityBoard:
    """A line of one on ``host`` and a line of two on ``docker``, every member
    of both predicted from the same history — so the board clears when the
    second of them does and not when the first does."""
    built = board_over(TWO_COUNTERS, clock, ceilings=TWO_TIGHT_COUNTERS)
    _history_of_three_service_holds(built, clock)
    for counter, waiters in ((HOST_POOL_ID, 1), (DOCKER_POOL_ID, 2)):
        held = built.reserve(
            claim(f"{counter}-holder", footprint=Footprint.SERVICE, pool_ids=(counter,))
        )
        assert held.granted, held.message
        for index in range(waiters):
            answer = built.reserve(
                claim(
                    f"{counter}-waiter-{index}",
                    footprint=Footprint.SERVICE,
                    pool_ids=(counter,),
                )
            )
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
    return built


def _lapsed_ttl(clock: StoppedClock) -> CapacityBoard:
    """A holder whose own ``expires_at`` has already gone by, unreaped.

    A real state: nothing collects an expired lease until somebody calls
    ``reclaim_expired``, and the one call a waiting claimant makes is
    ``status()``. The horizon it is predicted from is in the past.
    """
    built = board_over(ONE_COUNTER_TWO_SERVICE, clock)
    for index in range(2):
        assert built.reserve(
            claim(f"holder-{index}", footprint=Footprint.SERVICE, ttl_seconds=60)
        ).granted
    assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
        ClaimOutcome.QUEUED
    )
    clock.advance(seconds=120)
    return built


@pytest.fixture(params=sorted(BOARDS), ids=sorted(BOARDS))
def any_board(request, clock: StoppedClock) -> CapacityBoard:
    return BOARDS[request.param](clock)


class TestWhatEveryStatusAnswerSatisfies:
    """The rules AC1–AC5 each state for one board, asserted over all of them.

    A criterion tested on the one board it names is satisfied by a derivation
    that special-cases that board. These are the same rules read as invariants:
    whatever the shape, a depth is a count of the places reported, a line of
    ``n`` is numbered ``1..n`` or not numbered at all, and an estimate is
    either a non-negative number or an admitted absence — never zero standing
    in for either.
    """

    def test_a_queue_is_as_deep_as_the_places_it_reports(
        self, any_board: CapacityBoard
    ) -> None:
        for queue in any_board.status().queues:
            assert queue.depth == len(queue.places) >= 1, queue

    def test_a_line_is_numbered_one_to_n_or_not_numbered_at_all(
        self, any_board: CapacityBoard
    ) -> None:
        """The two honest answers. Anything between them — a line numbered
        1, 2, 2, or from zero, or by arrival ticket — is neither."""
        for queue in any_board.status().queues:
            places = [place.place for place in queue.places]
            if queue.order is OrderGuarantee.FIFO:
                assert places == list(range(1, queue.depth + 1)), queue
            else:
                assert places == [0] * queue.depth, queue

    def test_no_claim_is_ranked_in_two_lines_at_once(
        self, any_board: CapacityBoard
    ) -> None:
        status = any_board.status()
        ranked = [place.lease_id for queue in status.queues for place in queue.places]

        assert len(ranked) == len(set(ranked))
        assert set(ranked) == {record.lease_id for record in status.waiting}

    @pytest.mark.parametrize(
        ("basis", "nullable"),
        [
            (WaitBasis.NO_HISTORY, True),
            (WaitBasis.RACE_ORDER, True),
            (WaitBasis.EMPTY_LINE, False),
            (WaitBasis.OBSERVED_LEASE_DURATIONS, False),
            (WaitBasis.TTL_BOUND, False),
        ],
    )
    def test_every_basis_keeps_its_half_of_the_bargain(
        self, any_board: CapacityBoard, basis: WaitBasis, nullable: bool
    ) -> None:
        """AC3's rule — absent is ``None`` and never ``0.0`` — stated once per
        basis rather than once per board. ``0.0`` is reserved to the empty
        line, so a basis that admits it has no answer may not report a number
        and a basis that claims one may not report an absence."""
        status = any_board.status()
        found = [
            estimate
            for estimate in _every_estimate(status)
            if estimate.basis is basis
        ]

        for estimate in found:
            if nullable:
                assert estimate.seconds is None, f"{basis} reported {estimate.seconds}"
            else:
                assert estimate.seconds is not None, f"{basis} reported no number"
                assert estimate.seconds >= 0.0
                assert math.isfinite(estimate.seconds)
                assert isinstance(estimate.seconds, float)

    def test_the_board_clears_at_once_exactly_when_there_is_no_line(
        self, any_board: CapacityBoard
    ) -> None:
        status = any_board.status()

        assert status.unusable is False
        assert (status.clear.basis is WaitBasis.EMPTY_LINE) is (status.queues == ())

    def test_the_board_never_claims_to_clear_before_one_of_its_lines(
        self, any_board: CapacityBoard
    ) -> None:
        status = any_board.status()
        if not status.queues:
            return
        lines = [queue.clear for queue in status.queues]

        if any(line.seconds is None for line in lines):
            assert status.clear.seconds is None
        else:
            assert status.clear.seconds == max(float(line.seconds or 0.0) for line in lines)


def _every_estimate(status: BoardStatus) -> list[WaitEstimate]:
    found = [status.clear]
    for queue in status.queues:
        found.append(queue.clear)
        found.extend(place.wait for place in queue.places)
    return found


class TestTheBoardClearsWhenItsSlowestLineClears:
    """AC2's identity is asserted on a board with one line, where the maximum
    over the lines and the minimum over them are the same number.

    With two lines of different lengths they are not, and reporting the nearer
    one tells a caller the machine is free at a moment one of its lines is
    still being served.
    """

    def test_the_two_lines_really_do_clear_at_different_moments(
        self, clock: StoppedClock
    ) -> None:
        status = _two_predictable_counters(clock).status()

        assert {
            queue.counter_pool_id: queue.clear.seconds for queue in status.queues
        } == {
            HOST_POOL_ID: float(SERVICE_HOLD_SECONDS),
            DOCKER_POOL_ID: float(2 * SERVICE_HOLD_SECONDS),
        }

    def test_the_board_reports_the_later_of_the_two(self, clock: StoppedClock) -> None:
        status = _two_predictable_counters(clock).status()

        assert status.clear.seconds == float(2 * SERVICE_HOLD_SECONDS)
        assert status.clear.basis is WaitBasis.OBSERVED_LEASE_DURATIONS


class TestAHolderWhoseTtlHasAlreadyGoneBy:
    """The horizon a TTL-predicted holder is read from can be in the past: an
    expired lease is collected by ``reclaim_expired`` and by nothing else, and
    the call a waiting claimant makes is ``status()``.

    What this pins is the basis and the line, not the number. ``0.0`` against a
    populated line and ``0.0`` for an idle board are the same two characters,
    so a consumer reading ``seconds`` alone cannot tell them apart — which is
    the whole reason AC3 puts the basis beside it.
    """

    def test_the_line_is_not_reported_as_an_empty_one(self, clock: StoppedClock) -> None:
        status = _lapsed_ttl(clock).status()
        queue = queue_on(status, HOST_POOL_ID)

        assert queue.depth == 1
        assert status.clear.basis is not WaitBasis.EMPTY_LINE
        assert queue.clear.basis is not WaitBasis.EMPTY_LINE

    def test_the_lapsed_horizon_is_still_declared_a_bound(
        self, clock: StoppedClock
    ) -> None:
        wait = queue_on(_lapsed_ttl(clock).status(), HOST_POOL_ID).places[0].wait

        assert wait.basis is WaitBasis.TTL_BOUND
        assert wait.seconds is not None and wait.seconds >= 0.0


# ---- a line that cannot predict one of its own members ------------------


#: Three cpus, two slots: a `SERVICE` holder and a `STACK` holder fill it, and
#: a `STACK` waiter needs **both** gone. The `STACK` holder is written in with
#: no expiry and there is no `STACK` release anywhere, so the second horizon in
#: that chain is not a number — while the first one is.
PART_PREDICTABLE = CapacitySettings(
    ceiling_cpus=3.0,
    ceiling_memory_mb=5120,
    max_leases=2,
    default_ttl_seconds=FOREVER,
)


class TestALineDoesNotClaimToClearBeforeAMemberItCannotPredict:
    """AC2 says ``clear`` is the maximum of the per-claim waits and carries the
    weakest basis among them. Both halves are only ever asserted on a queue
    where every waiter is predictable, and on that queue the two rules cannot
    disagree.

    Where one waiter is predicted and the next is not, ``max`` over the numbers
    that happen to be there reports a line clearing at the moment its *second
    to last* member starts — a number that is not an upper bound, is not
    declared as anything but a forecast, and is wrong in the one direction a
    caller acts on.
    """

    @pytest.fixture
    def part_predictable(self, clock: StoppedClock) -> CapacityBoard:
        store = InMemoryCapacityStore()
        built = board_over(PART_PREDICTABLE, clock, store=store)
        _history_of_three_service_holds(built, clock)
        assert built.reserve(claim("predictable-holder", footprint=Footprint.SERVICE)).granted
        store.put_lease(_held("timeless-stack", clock.now, footprint=Footprint.STACK))
        built.recompute_pool_totals(HOST_POOL_ID)
        for label, footprint in (("waiter-0", Footprint.SERVICE), ("waiter-1", Footprint.STACK)):
            answer = built.reserve(claim(label, footprint=footprint))
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_the_fixture_really_does_mix_a_number_with_an_absence(
        self, part_predictable: CapacityBoard
    ) -> None:
        """Stated first, because every assertion below is vacuous on a queue
        that turned out to be uniformly predictable or uniformly not."""
        queue = queue_on(part_predictable.status(), HOST_POOL_ID)
        waits = [place.wait for place in queue.places]

        assert queue.depth == 2
        assert waits[0].seconds == float(SERVICE_HOLD_SECONDS)
        assert waits[0].basis is WaitBasis.OBSERVED_LEASE_DURATIONS
        assert waits[1].seconds is None
        assert waits[1].basis is WaitBasis.NO_HISTORY

    def test_the_line_reports_no_clear_time_at_all(
        self, part_predictable: CapacityBoard
    ) -> None:
        queue = queue_on(part_predictable.status(), HOST_POOL_ID)

        assert queue.clear.seconds is None, (
            "the line was reported as clearing when a member it cannot predict "
            "has not been accounted for"
        )
        assert queue.clear.basis is WaitBasis.NO_HISTORY
        assert queue.clear.seconds != float(SERVICE_HOLD_SECONDS)

    def test_and_neither_does_the_board(self, part_predictable: CapacityBoard) -> None:
        status = part_predictable.status()

        assert status.clear.seconds is None
        assert status.clear.basis is WaitBasis.NO_HISTORY


# ---- the history is read off records nobody promises are well formed ----


class TestACorruptHoldTeachesTheEstimateNothing:
    """AC6 names the ``end_reason`` filter. It does not name the three shapes a
    released record can arrive in that no filter on ``end_reason`` excludes,
    and ``scan_leases`` hands back every record on the board — including ones
    written by an older version of this package, by a host's own store, or by
    a clock that stepped backwards between the grant and the release.

    A negative hold is the one that matters: folded into a mean it drags every
    estimate on the board **down**, so a caller is told its turn comes sooner
    than it does, and no case above would notice.
    """

    @pytest.fixture
    def with_history(self, clock: StoppedClock) -> tuple[CapacityBoard, InMemoryCapacityStore]:
        store = InMemoryCapacityStore()
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock, store=store)
        _history_of_three_service_holds(built, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
            ClaimOutcome.QUEUED
        )
        return (built, store)

    @staticmethod
    def _wait(board: CapacityBoard) -> WaitEstimate:
        return queue_on(board.status(), HOST_POOL_ID).places[0].wait

    #: Each row is a released record carrying a clean ``end_reason`` and a
    #: pair of timestamps no hold can have had. ``requested_at`` is 1200s back
    #: in every row — far enough that reading it in place of a missing
    #: ``granted_at`` produces a plausible 1200s hold rather than a zero one
    #: the sign check would have thrown out anyway.
    MALFORMED = (
        ("released 600s before it was granted", 0, -600),
        ("released at the instant it was granted", 0, 0),
        ("never granted at all", None, 0),
        ("never released", 0, None),
    )

    @pytest.mark.parametrize(("name", "granted_shift", "released_shift"), MALFORMED)
    def test_a_malformed_clean_release_moves_nothing(
        self,
        with_history: tuple[CapacityBoard, InMemoryCapacityStore],
        clock: StoppedClock,
        name: str,
        granted_shift: int | None,
        released_shift: int | None,
    ) -> None:
        board, store = with_history
        before = self._wait(board)
        assert before == WaitEstimate(
            float(SERVICE_HOLD_SECONDS), WaitBasis.OBSERVED_LEASE_DURATIONS
        )

        store.put_lease(
            LeaseRecord(
                lease_id=f"malformed-{name.replace(' ', '-')}",
                status=LeaseStatus.RELEASED,
                pool_ids=[HOST_POOL_ID],
                holder_label=name,
                footprint=Footprint.SERVICE,
                cpus=1.0,
                memory_mb=1024,
                position=0,
                requested_at=clock.now - timedelta(seconds=1200),
                granted_at=None if granted_shift is None else clock.now,
                released_at=None
                if released_shift is None
                else clock.now + timedelta(seconds=released_shift),
                end_reason=EndReason.RELEASED,
            )
        )

        after = self._wait(board)

        assert after.seconds is not None and after.seconds > 0.0, name
        assert after == before, f"a hold {name} taught the estimate something"

    def test_a_waiting_record_is_not_a_hold_that_finished(
        self, with_history: tuple[CapacityBoard, InMemoryCapacityStore]
    ) -> None:
        """``granted_at`` is stamped on a waiting record by nothing, but a
        derivation reading ``requested_at`` instead would read the whole line
        as completed holds of exactly the age of the board."""
        board, _ = with_history
        before = self._wait(board)

        assert before.seconds == float(SERVICE_HOLD_SECONDS)
        assert board.status().waiting, "the fixture stopped carrying a waiting record"


class TestABoardWithAnUnreadableRecordStillAnswersForTheRest:
    """``unreadable`` and ``unusable`` are different answers, and the queue view
    has to keep them apart the way the four collections beside it already do.

    A record nobody can parse is a repairable fact about a board that *was*
    read. Dropping the whole queue view on one of them would report a machine
    with a line on it as a machine with none — which is the confusion AC12
    forbids for the other half of the pair.
    """

    class _PartlyReadable:
        """A store that goes bad after the line has formed.

        The damage is switched on last because ``reserve`` refuses outright
        while any record is unparsable — which is the board already keeping
        ``unreadable`` and ``unusable`` apart on the write side.
        """

        BAD = UnreadableLease(path="/leases/not-json.json", error="line 1: not an object")

        def __init__(self) -> None:
            self.inner = InMemoryCapacityStore()
            self.damaged = False

        def scan_leases(self):
            scan = self.inner.scan_leases()
            return LeaseScan(
                records=scan.records, unreadable=(self.BAD,) if self.damaged else ()
            )

        def __getattr__(self, name: str):
            return getattr(self.inner, name)

    def test_the_line_it_could_read_is_still_ranked(self, clock: StoppedClock) -> None:
        store = self._PartlyReadable()
        built = board_over(ONE_COUNTER_TWO_SERVICE, clock, store=store)
        _history_of_three_service_holds(built, clock)
        for index in range(2):
            assert built.reserve(claim(f"holder-{index}", footprint=Footprint.SERVICE)).granted
        assert built.reserve(claim("waiter", footprint=Footprint.SERVICE)).outcome is (
            ClaimOutcome.QUEUED
        )
        store.damaged = True

        status = built.status()

        assert status.unusable is False
        assert status.unreadable == (self._PartlyReadable.BAD,)
        assert queue_on(status, HOST_POOL_ID).depth == 1
        assert status.clear.basis is not WaitBasis.EMPTY_LINE


# ---- AC10 off a board, on all four rungs --------------------------------


RUNGS = {
    CeilingOrigin.PROBE: Ceiling(cpus=1.0, memory_mb=1024, leases=4, source=CeilingOrigin.PROBE),
    CeilingOrigin.STALE_PROBE: Ceiling(
        cpus=1.0, memory_mb=1024, leases=4, source=CeilingOrigin.STALE_PROBE
    ),
    CeilingOrigin.CONFIG_OVERRIDE: Ceiling(
        cpus=2.0, memory_mb=2048, leases=4, source=CeilingOrigin.CONFIG_OVERRIDE
    ),
    CeilingOrigin.UNKNOWN: Ceiling(cpus=0.0, memory_mb=0, leases=0, source=CeilingOrigin.UNKNOWN),
}


class TestThePoolStatusCarriesTheWholeOriginTable:
    """AC10 names ``PoolStatus.origin_of`` as the surface a consumer reads the
    table off, and only the ``PROBE`` rung is reached off a board above — the
    rung on which the reported origin happens to agree with ``ceiling_source``
    on two of its three cells. The other three rungs are reached here, so a
    ``PoolStatus`` that answered from something other than the stored source,
    or answered only the rung a probe produces, fails."""

    @pytest.mark.parametrize("source", sorted(RUNGS, key=lambda origin: origin.value))
    @pytest.mark.parametrize("resource", sorted(CapacityResource, key=lambda item: item.value))
    def test_a_pool_reports_what_its_own_ceiling_reports(
        self, clock: StoppedClock, source: CeilingOrigin, resource: CapacityResource
    ) -> None:
        built = board_over(
            ONE_COUNTER_TWO_SERVICE, clock, ceilings={HOST_POOL_ID: RUNGS[source]}
        )

        pool = built.status().pools[0]

        assert pool.ceiling_source is source
        assert pool.origin_of(resource) is RUNGS[source].origin_of(resource)

    @pytest.mark.parametrize("source", sorted(RUNGS, key=lambda origin: origin.value))
    def test_the_slot_count_is_the_only_cell_that_leaves_the_stored_source(
        self, clock: StoppedClock, source: CeilingOrigin
    ) -> None:
        """Both directions of the one difference, stated per rung: cpus and
        memory always agree with the source, and slots disagree on exactly the
        probe rung. A ``PoolStatus.origin_of`` aliased to ``ceiling_source``
        passes every cell but one, and a hard-wired ``CONFIG_OVERRIDE`` for
        slots passes that one and fails the rest."""
        built = board_over(
            ONE_COUNTER_TWO_SERVICE, clock, ceilings={HOST_POOL_ID: RUNGS[source]}
        )
        pool = built.status().pools[0]

        assert pool.origin_of(CapacityResource.CPUS) is source
        assert pool.origin_of(CapacityResource.MEMORY_MB) is source
        if source is CeilingOrigin.PROBE:
            assert pool.origin_of(CapacityResource.SLOTS) is CeilingOrigin.CONFIG_OVERRIDE
        else:
            assert pool.origin_of(CapacityResource.SLOTS) is source


# ---- the answer a caller is handed cannot be edited ---------------------


class TestTheReportedAnswerIsAValueNobodyCanEdit:
    """Every other value this package hands back is a frozen dataclass, and the
    queue view is handed to a caller that polls it. One mutable field on it is
    a caller editing the board's own answer between two reads — which is
    exactly the drift AC9 exists to forbid, arriving from the other side."""

    @pytest.mark.parametrize(
        "reported", [BoardStatus, PoolStatus, QueueStatus, QueuePlace, WaitEstimate]
    )
    def test_the_five_reported_types_are_frozen(self, reported: type) -> None:
        assert dataclasses.is_dataclass(reported)
        assert reported.__dataclass_params__.frozen is True, reported.__name__

    def test_two_estimates_of_the_same_number_on_the_same_footing_compare_equal(
        self,
    ) -> None:
        """Asserted because the suite above compares estimates by value, and a
        type that compared by identity would make those assertions pass only
        because both sides came from the same call."""
        assert WaitEstimate(1.0, WaitBasis.TTL_BOUND) == WaitEstimate(1.0, WaitBasis.TTL_BOUND)
        assert WaitEstimate(1.0, WaitBasis.TTL_BOUND) != WaitEstimate(
            1.0, WaitBasis.OBSERVED_LEASE_DURATIONS
        )
        assert WaitEstimate(None, WaitBasis.NO_HISTORY) != WaitEstimate(0.0, WaitBasis.NO_HISTORY)

    def test_a_queue_holds_its_places_as_a_tuple(self, interleaved: CapacityBoard) -> None:
        for queue in interleaved.status().queues:
            assert isinstance(queue.places, tuple)
        assert isinstance(interleaved.status().queues, tuple)


# ---- the declared types, resolved ---------------------------------------


class TestTheDeclaredTypesAreTheOnesTheCriteriaName:
    """AC1's audit reads field *names*; AC2 and AC3 name field *types*. With
    ``from __future__ import annotations`` every annotation is a string, so a
    field declared ``float`` where ``float | None`` was asked for reads
    identically in the source and differs only once resolved — and the
    difference is the whole of AC3."""

    def test_an_estimate_is_a_nullable_number_beside_its_basis(self) -> None:
        hints = typing.get_type_hints(WaitEstimate)

        assert hints["seconds"] == (float | None)
        assert hints["basis"] is WaitBasis

    @pytest.mark.parametrize(
        ("reported", "field_name"), [(QueueStatus, "clear"), (QueuePlace, "wait")]
    )
    def test_both_wait_fields_are_wait_estimates(self, reported: type, field_name: str) -> None:
        assert typing.get_type_hints(reported)[field_name] is WaitEstimate

    def test_the_board_reports_its_lines_as_a_tuple_of_queue_status(self) -> None:
        hints = typing.get_type_hints(BoardStatus)

        assert hints["queues"] == tuple[QueueStatus, ...]
        assert hints["clear"] is WaitEstimate


# ---- two promises over one counter --------------------------------------

#: A ``FifoQueue`` domain whose counter is the *other* pool's, beside an
#: ``EvenShare`` domain on that pool. Both claimants take their place from the
#: ``docker`` counter, and their domains promise different things about what
#: the place means. Reachable through the public settings, and the only shape
#: in which one line holds two promises.
SPLIT_PROMISES = CapacitySettings(
    ceiling_cpus=2.0,
    ceiling_memory_mb=2048,
    max_leases=2,
    default_ttl_seconds=FOREVER,
    domains=(
        DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=DOCKER_POOL_ID)),
        DomainSpec(DOCKER_POOL_ID, EvenShare(participants=2)),
    ),
)


class TestOneCounterServingTwoPromises:
    """AC5 turns on what a domain promises about order, and AC7 groups the line
    by **counter pool** — which is not the same key. A ``FifoQueue`` may be
    registered against another pool's counter, so one line can hold a claimant
    whose order is promised and one whose order is a race.

    What is asserted is only the honest minimum: a line is not reported as
    first-come while it holds a claimant that was never promised one. Whether
    the answer is one degraded line or two lines on one counter is not pinned —
    both are answers, and no criterion names this shape.
    """

    @pytest.fixture
    def split(self, clock: StoppedClock) -> CapacityBoard:
        built = board_over(SPLIT_PROMISES, clock)
        for pool in (DOCKER_POOL_ID, HOST_POOL_ID):
            for index in range(2):
                held = built.reserve(claim(f"{pool}-holder-{index}", pool_ids=(pool,)))
                assert held.granted, held.message
        for label, pool in (("racer", DOCKER_POOL_ID), ("waiter", HOST_POOL_ID)):
            answer = built.reserve(claim(label, pool_ids=(pool,)))
            assert answer.outcome is ClaimOutcome.QUEUED, answer.message
        return built

    def test_both_claimants_take_their_place_from_the_one_counter(
        self, split: CapacityBoard
    ) -> None:
        """Stated first: without it every assertion below passes on a board
        where the two claimants landed in two counters after all."""
        status = split.status()

        assert len(status.waiting) == 2
        assert {queue.counter_pool_id for queue in status.queues} == {DOCKER_POOL_ID}
        assert sum(queue.depth for queue in status.queues) == 2

    def test_no_line_is_called_first_come_over_a_claim_promised_a_race(
        self, split: CapacityBoard
    ) -> None:
        status = split.status()
        racing = {
            record.lease_id
            for record in status.waiting
            if DOCKER_POOL_ID in record.pool_ids
        }

        for queue in status.queues:
            if queue.order is not OrderGuarantee.FIFO:
                continue
            ranked = {place.lease_id for place in queue.places}
            assert ranked & racing == set(), (
                f"{queue.counter_pool_id} was reported first-come while holding a "
                "claim whose domain promises a race"
            )

    def test_every_queue_still_says_what_its_order_is_and_why(
        self, split: CapacityBoard
    ) -> None:
        for queue in split.status().queues:
            assert queue.order in tuple(OrderGuarantee)
            assert queue.order_reason.strip() != ""
