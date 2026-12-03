"""The cases the suite admits: re-entry, invented capacity, and a ledger half-read.

Added at test-break, after the suite in the seven files beside this one was
read line by line and the reference implementation it was validated against was
rebuilt and attacked. Each class below names the criterion it serves and the
defect it catches, because several of these fail against an implementation that
passes every other case in the suite — which is the point of the stage.

Four themes:

1. **Re-entry.** Every public entry point is reachable twice, out of order, and
   on a lease that is already gone. The dangerous direction is a *second*
   refund: the pool total drops below the truth, and the ledger then hands out
   capacity nobody released. ``ReleaseResult.missing`` and
   ``RenewResult.missing`` are declared fields with no case anywhere.

2. **An invented price.** ``resolve_weights`` refuses half a price. It accepts a
   *negative* one, and a negative charge is a booking that increases free
   capacity. Measured against the reference implementation: one claim priced
   ``cpus=-10.0`` let two further claims, each the size of the whole ceiling,
   both be granted.

3. **Half a ledger.** A record that cannot be parsed is reported by
   ``scan_leases`` and raises from ``get_lease`` — both asserted already. What
   is not asserted is what the *queue read* does with one, and the drain is
   built on the queue read. A ``leases()`` that skips an unreadable record
   grants capacity that record may hold, which is the same double grant AC8
   forbids, reached by a different route.

4. **Seams that are only names.** ``covered_cpus``, ``covered_memory_mb`` and
   ``takes_slot`` are asserted to be *fields*. Nothing asserts the board does
   anything with them, so an implementation ignoring all three passes the
   suite and silently charges a child lease twice.

Contention cases here follow the same rule as the rest of the suite: assert a
conserved quantity, never a timing and never a winner.
"""

from __future__ import annotations

import typing
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from lore_eden.capacity import (
    HOST_POOL_ID,
    CapacityBoard,
    CapacityProbe,
    CapacitySettings,
    Ceiling,
    CeilingOrigin,
    Claim,
    ClaimOutcome,
    DenialReason,
    EndReason,
    FileCapacityStore,
    InMemoryCapacityStore,
    LeaseRecord,
    LeaseStatus,
    LedgerUnavailable,
    PoolCharge,
    ProbeOutcome,
    Reservation,
    UnusableLedgerPolicy,
    resolve_ceiling,
)
from lore_eden.capacity import outcomes as outcomes_module
from lore_eden.supervision import Liveness

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

#: 8 cores, 16 GiB — what a probe of a developer machine returns.
EIGHT_CORES = CapacityProbe(outcome=ProbeOutcome.OK, ncpu=8, mem_total_bytes=16 * 1024**3)

FOUR_SLOTS = CapacitySettings(
    ceiling_cpus=4.0, ceiling_memory_mb=4096, max_leases=4, default_ttl_seconds=900
)


class StoppedClock:
    def __init__(self, at: datetime = NOON) -> None:
        self.now = at

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now = self.now + timedelta(**kwargs)


class OneAnswer:
    """A ``CeilingSource`` double that always answers the same way."""

    def __init__(self, probe: CapacityProbe) -> None:
        self._probe = probe

    def probe(self) -> CapacityProbe:
        return self._probe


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
def store() -> InMemoryCapacityStore:
    return InMemoryCapacityStore()


@pytest.fixture
def board(store: InMemoryCapacityStore, clock: StoppedClock) -> CapacityBoard:
    built = CapacityBoard(
        store, settings=FOUR_SLOTS, clock=clock, holder_liveness=lambda pid, pgid: Liveness.DEAD
    )
    built.refresh_ceiling(HOST_POOL_ID)
    return built


def built_board(settings: CapacitySettings, clock: StoppedClock, **kwargs) -> CapacityBoard:
    board = CapacityBoard(
        InMemoryCapacityStore(),
        settings=settings,
        clock=clock,
        holder_liveness=lambda pid, pgid: Liveness.DEAD,
        **kwargs,
    )
    board.refresh_ceiling(HOST_POOL_ID)
    return board


# ---- 1. re-entry --------------------------------------------------------


class TestEveryEntryPointIsReachableTwice:
    """R10's conservative direction, from the other side.

    R10 says an aborted claim may over-count but never under-count. A second
    refund under-counts, which is the direction that over-books, and it is
    reachable from the public interface by a caller that retries a release it
    is not sure landed — the ordinary case, not an exotic one.
    """

    def test_releasing_twice_refunds_once(self, board) -> None:
        granted = board.reserve(claim("holder"))

        first = board.release(granted.lease_id)
        second = board.release(granted.lease_id)

        assert first.released is True
        assert second.released is False, "the second release claims to have ended it again"
        pool = board.status().pools[0]
        assert (pool.held_cpus, pool.held_count) == (0.0, 0)
        assert pool.reconciled is True

    def test_the_ceiling_still_holds_after_a_double_release(self, board) -> None:
        """The failure a double refund causes is not a wrong number on a report
        — it is a grant. Four slots, four holders, four releases issued twice,
        and the board must still refuse the fifth of the next four."""
        granted = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        for answer in granted:
            board.release(answer.lease_id)
            board.release(answer.lease_id)

        again = [board.reserve(claim(f"second-round-{index}")) for index in range(5)]

        assert len([answer for answer in again if answer.granted]) == 4
        assert board.status().pools[0].held_count == 4

    def test_releasing_a_lease_that_never_existed_says_missing(self, board) -> None:
        """``missing`` is a declared field with no case anywhere in the suite.
        A host that cannot tell "already gone" from "the board is down" retries
        forever against the first and gives up on the second."""
        result = board.release("never-existed")

        assert result.released is False
        assert result.missing is True
        assert result.unusable is False

    def test_renewing_a_lease_that_never_existed_says_missing(self, board) -> None:
        result = board.renew("never-existed")

        assert result.renewed is False
        assert result.missing is True
        assert result.unusable is False

    def test_renewing_a_released_lease_does_not_resurrect_it(self, board, clock) -> None:
        """The compare-and-set guards ``record_version``. A renewal that
        compared only the version — and not the status — would move the expiry
        of a lease whose capacity has already gone back, and the next reclaim
        would refund it a second time."""
        granted = board.reserve(claim("holder"))
        board.release(granted.lease_id)

        renewed = board.renew(granted.lease_id)

        assert renewed.renewed is False
        assert renewed.missing is False, "the record is there; it is ended, which is not the same"
        assert board.status().held == ()
        assert board.status().pools[0].held_cpus == 0.0

    def test_reclaiming_twice_refunds_once(self, board, clock) -> None:
        granted = board.reserve(claim("holder"))
        assert granted.granted
        clock.advance(seconds=901)

        first = board.reclaim_expired()
        second = board.reclaim_expired()

        assert len(first.reclaimed) == 1
        assert second.reclaimed == (), "the same lease was reclaimed twice"
        pool = board.status().pools[0]
        assert (pool.held_cpus, pool.held_count) == (0.0, 0)
        assert pool.reconciled is True

    def test_cancelling_a_queued_claim_refunds_nothing_it_never_held(self, board) -> None:
        """A waiter holds no capacity, so releasing one must not return any.
        A release path that refunds unconditionally drives the total below the
        truth by exactly the size of every cancelled waiter."""
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        queued = board.reserve(claim("waiter"))
        assert queued.outcome is ClaimOutcome.QUEUED
        before = board.status().pools[0].held_cpus

        cancelled = board.release(queued.lease_id)

        assert cancelled.released is True
        assert board.status().pools[0].held_cpus == before
        assert board.status().pools[0].reconciled is True
        assert queued.lease_id not in {lease.lease_id for lease in board.status().waiting}
        assert len(board.status().held) == len(holders)

    def test_force_releasing_a_queued_claim_takes_it_out_of_line(self, board) -> None:
        for index in range(4):
            board.reserve(claim(f"holder-{index}"))
        queued = board.reserve(claim("waiter"))

        result = board.force_release(queued.lease_id)

        assert result.released is True
        assert board.status().waiting == ()
        assert board.status().pools[0].reconciled is True

    def test_a_force_release_is_distinguishable_from_a_holder_giving_it_back(
        self, board
    ) -> None:
        """"It was taken back" and "the holder handed it over" look identical
        in a row and mean opposite things to whoever is reading the board."""
        taken = board.reserve(claim("taken"))
        handed = board.reserve(claim("handed"))

        board.force_release(taken.lease_id)
        board.release(handed.lease_id)

        reasons = {
            record.holder_label: record.end_reason
            for record in board._store.scan_leases().records
        }
        assert reasons["taken"] is EndReason.FORCE_RELEASED
        assert reasons["handed"] is EndReason.RELEASED

    def test_a_release_blocked_by_an_unreadable_record_says_so_rather_than_missing(
        self, board, store
    ) -> None:
        """"No such lease" and "I could not read the lease" must not share a
        representation on the way out either — a host told ``missing`` for an
        unreadable record stops retrying and the capacity is never returned."""
        granted = board.reserve(claim("holder"))
        store.raw_leases[granted.lease_id] = "{truncated"

        result = board.release(granted.lease_id)

        assert result.released is False
        assert result.unusable is True
        assert result.missing is False
        assert result.ledger_error


# ---- 2. a ledger that is only half readable -----------------------------


class TestAnUnreadableRecordOnAPathThatWouldGrant:
    """AC8's load-bearing sentence, asserted against the board.

    "An unreadable lease record yields ``LedgerUnavailable`` … never ``None`` —
    a store returning ``None`` fails the conformance suite, **because 'no such
    lease' makes the board grant the same capacity twice.**"

    The conformance suite proves the store raises. ``test_capacity_board.py``
    has a case named ``test_a_grant_against_the_same_board_still_refuses_to_
    guess`` which asserts ``store.get_lease`` raises and never calls the board
    at all — so the sentence's *consequence* is unasserted, and the route to it
    is not ``get_lease`` anyway. It is the **queue read**: the drain walks
    ``leases()``, and a ``leases()`` that quietly omits a record it could not
    parse hands out capacity that record may be holding.

    Measured against the reference implementation: with one held lease wrecked
    on a four-slot board, ``reserve`` returned ``GRANTED`` — the double grant,
    with every other case in the suite green.
    """

    def test_a_grant_refuses_rather_than_guessing(self, board, store) -> None:
        granted = board.reserve(claim("holder"))
        assert granted.granted
        store.raw_leases[granted.lease_id] = "{truncated"

        answer = board.reserve(claim("next"))

        assert answer.outcome is not ClaimOutcome.GRANTED, (
            "capacity was granted while a record on the board could not be read, "
            "so the wrecked lease's capacity may now be held twice"
        )
        assert answer.outcome is ClaimOutcome.LEDGER_UNREACHABLE
        assert answer.may_start is False

    def test_the_same_claim_configured_to_proceed_says_unmetered(self, board, store) -> None:
        """The other direction of the same declared property: a caller that
        said proceed gets to proceed, and is *told* the board was not read —
        rather than being told it holds a reservation it does not hold."""
        granted = board.reserve(claim("holder"))
        store.raw_leases[granted.lease_id] = "{truncated"

        answer = board.reserve(
            claim("next", on_unusable_ledger=UnusableLedgerPolicy.PROCEED_UNMETERED)
        )

        assert answer.outcome is ClaimOutcome.UNMETERED
        assert answer.may_start is True
        assert answer.metered is False
        assert answer.granted is False

    def test_the_refusal_names_the_ledger_and_not_the_machine(self, board, store) -> None:
        granted = board.reserve(claim("holder"))
        store.raw_leases[granted.lease_id] = "{truncated"

        answer = board.reserve(claim("next"))

        assert answer.ledger_name
        assert answer.ledger_name in answer.message
        lowered = answer.message.lower()
        for banned in ("full", "capacity", "cpus", "memory"):
            assert banned not in lowered, f"the refusal says {banned!r}: {answer.message!r}"

    def test_status_still_reports_it_rather_than_refusing(self, board, store) -> None:
        """``status()`` is the one entry point that reports instead of raising,
        and it has to keep doing so on the same board that refuses to grant —
        otherwise an operator cannot see what is wrong."""
        granted = board.reserve(claim("holder"))
        store.raw_leases[granted.lease_id] = "{truncated"

        status = board.status()

        assert [item.path for item in status.unreadable] != []

    def test_a_drain_does_not_promote_past_a_record_it_could_not_read(
        self, board, store
    ) -> None:
        """Head-of-line and an unreadable record together. If the wrecked
        record is the head of the line, serving the claim behind it is a double
        failure: out of turn, and against capacity nobody can account for.
        """
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        head = board.reserve(claim("head"))
        behind = board.reserve(claim("behind"))
        assert (head.outcome, behind.outcome) == (ClaimOutcome.QUEUED, ClaimOutcome.QUEUED)
        store.raw_leases[head.lease_id] = "{truncated"
        # A slot really is free, so promoting `behind` is reachable rather than
        # prevented by the board being full — without this the case passes
        # vacuously.
        store.return_capacity([PoolCharge(pool_id=HOST_POOL_ID, cpus=1.0, memory_mb=1024, count=1)])

        promoted = board.drain()

        assert behind.lease_id not in promoted, (
            "a claim was served past an unreadable head of the line"
        )
        assert holders


# ---- 3. a price the board has to refuse ---------------------------------


class TestAnInventedPriceCannotManufactureCapacity:
    """``resolve_weights`` refuses half a price and accepts a negative one.

    A negative charge is a booking that *increases* the free total, so a claim
    can hand the machine capacity it does not have. Measured against the
    reference implementation, with every other case in the suite green: a
    single claim priced ``cpus=-10.0`` against a 2.0-cpu ceiling left
    ``held_cpus`` at ``-10.0``, after which two claims each the size of the
    whole ceiling were **both granted** and the board reported ``held_cpus``
    of ``-6.0``.

    This is the ticket's own sentence failing — "so parallel agent runs stop
    over-subscribing it" — from inside the public interface, with no
    concurrency and no corrupt record involved.

    What is asserted is the **consequence**, not the mechanism: refusing in
    ``resolve_weights`` with ``ClaimTooVague``, validating on ``Claim``, or
    denying at the board are all acceptable. Granting is not.
    """

    @pytest.mark.parametrize(
        ("cpus", "memory_mb"),
        [(-1.0, 1024), (1.0, -1024), (-1.0, -1024)],
        ids=["negative-cpus", "negative-memory", "both-negative"],
    )
    def test_a_negative_price_is_never_granted(self, clock, cpus, memory_mb) -> None:
        board = built_board(FOUR_SLOTS, clock)

        try:
            answer = board.reserve(claim("cheat", cpus=cpus, memory_mb=memory_mb))
        except ValueError:
            # Refused at the pricing seam, which is the tidiest place for it.
            return

        assert answer.outcome is not ClaimOutcome.GRANTED
        assert answer.may_start is False

    def test_a_negative_price_cannot_drive_a_total_below_zero(self, clock) -> None:
        """The totals are a cache that the board reads to decide admission, so
        a negative total is free capacity invented from nothing. Clamping the
        *refund* at zero — which the conformance suite asserts — does not help:
        this arrives through the booking."""
        board = built_board(FOUR_SLOTS, clock)

        try:
            board.reserve(claim("cheat", cpus=-10.0, memory_mb=-10_000))
        except ValueError:
            return

        pool = board.status().pools[0]
        assert pool.held_cpus >= 0.0, "booking a negative price invented capacity"
        assert pool.held_memory_mb >= 0
        assert pool.held_count >= 0

    def test_the_ceiling_still_holds_after_a_negative_price(self, clock) -> None:
        """The case that makes the two above worth having. Two claims, each the
        size of the whole ceiling, must not both be granted — whatever was
        asked for before them."""
        board = built_board(
            CapacitySettings(ceiling_cpus=2.0, ceiling_memory_mb=4096, max_leases=10), clock
        )
        try:
            board.reserve(claim("cheat", cpus=-10.0, memory_mb=-10))
        except ValueError:
            return

        first = board.reserve(claim("whole-machine-1", cpus=2.0, memory_mb=1024))
        second = board.reserve(claim("whole-machine-2", cpus=2.0, memory_mb=1024))

        assert [first.granted, second.granted].count(True) == 1, (
            "the machine was booked at twice its ceiling"
        )

    def test_a_zero_price_is_refused_as_firmly_as_half_a_price(self, clock) -> None:
        """``resolve_weights`` already refuses ``(1.0, 0)``. ``(0.0, 0)`` with a
        ``CUSTOM`` footprint is the same claim with one fewer number in it, and
        a free claim is one that never has to queue."""
        board = built_board(FOUR_SLOTS, clock)

        try:
            answer = board.reserve(
                Claim(
                    holder_label="free",
                    on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                    cpus=0.0,
                    memory_mb=0,
                )
            )
        except ValueError:
            return

        assert answer.outcome is not ClaimOutcome.GRANTED


class TestALeaseIsNeverGrantedAlreadyExpired:
    """``ttl_seconds`` is ``int | None`` on the claim, and ``None`` means "use
    the host's default". ``0`` and a negative number mean something else.

    Measured against the reference implementation: ``ttl_seconds=0`` was
    silently replaced by the 900-second default — a caller asking for no time
    at all got fifteen minutes — and ``ttl_seconds=-60`` produced a lease whose
    ``expires_at`` was a minute *before* it was granted. The second is a lease
    that is reclaimable the instant it exists, which is a slot that churns
    rather than a slot that is held.
    """

    @pytest.mark.parametrize("ttl", [0, -1, -60], ids=["zero", "minus-one", "minus-a-minute"])
    def test_a_non_positive_ttl_does_not_become_a_grant_that_has_already_expired(
        self, clock, ttl
    ) -> None:
        board = built_board(FOUR_SLOTS, clock)

        try:
            answer = board.reserve(claim("odd-ttl", ttl_seconds=ttl))
        except ValueError:
            # Refused on the way in, which is the clearest answer.
            return

        if not answer.granted:
            return
        assert answer.expires_at is not None
        assert answer.expires_at > clock.now, (
            f"ttl_seconds={ttl} was granted with an expiry already in the past"
        )

    @pytest.mark.parametrize("ttl", [0, -60], ids=["zero", "minus-a-minute"])
    def test_a_non_positive_ttl_is_not_silently_replaced_by_the_default(
        self, clock, ttl
    ) -> None:
        """Either refuse it or honour it. Quietly substituting the host default
        means the one caller who thought about the number is the one whose
        number is ignored."""
        board = built_board(FOUR_SLOTS, clock)

        try:
            answer = board.reserve(claim("odd-ttl", ttl_seconds=ttl))
        except ValueError:
            return

        if not answer.granted:
            return
        assert answer.expires_at != clock.now + timedelta(
            seconds=FOUR_SLOTS.default_ttl_seconds
        ), f"ttl_seconds={ttl} was replaced by the host default without a word"

    def test_a_renewal_cannot_move_an_expiry_backwards(self, clock) -> None:
        """A renewal that shortens a lease is a lease somebody else can take
        while its holder believes it still has time."""
        board = built_board(FOUR_SLOTS, clock)
        granted = board.reserve(claim("holder"))

        renewed = board.renew(granted.lease_id, ttl_seconds=-600)

        if renewed.renewed:
            assert renewed.expires_at is not None
            assert renewed.expires_at > clock.now


# ---- 4. the ceiling's own arithmetic ------------------------------------


class TestADerivedCeilingIsNeverImpossible:
    """R4 asks that ``UNKNOWN`` be distinguishable from ``exceeds_capacity``
    "without parsing a message". A ceiling the arithmetic drove *negative*
    defeats that: it is marked ``PROBE``, reads as ``known``, and refuses every
    claim with ``EXCEEDS_CAPACITY`` — so a misconfiguration is reported as a
    full machine, which is the exact confusion AC8 forbids elsewhere.

    Measured against the reference implementation: ``reserved_cpus=16.0`` on an
    eight-core probe produced ``Ceiling(cpus=-8.0, source=PROBE, known=True)``.
    """

    def test_a_reserve_larger_than_the_machine_does_not_produce_a_negative_ceiling(
        self,
    ) -> None:
        ceiling = resolve_ceiling(
            settings=CapacitySettings(headroom=1.0, reserved_cpus=16.0, reserved_memory_mb=99_999),
            now=NOON,
            source=OneAnswer(EIGHT_CORES),
        )

        assert ceiling.cpus >= 0.0, f"a negative ceiling marked {ceiling.source}"
        assert ceiling.memory_mb >= 0

    def test_a_machine_booked_down_to_nothing_is_distinguishable_from_one_that_is_full(
        self, clock
    ) -> None:
        """Nothing fits either way. The difference is what the operator should
        go and change, which is why the reason is a field and not a sentence."""
        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=CapacitySettings(headroom=1.0, reserved_cpus=16.0),
            ceiling_source=OneAnswer(EIGHT_CORES),
            clock=clock,
        )
        board.refresh_ceiling(HOST_POOL_ID)

        answer = board.reserve(claim("anything", cpus=0.1, memory_mb=1))

        assert answer.granted is False
        assert answer.denial_reason is not None
        if answer.denial_reason is DenialReason.EXCEEDS_CAPACITY:
            assert answer.shortfalls, "exceeds_capacity with nothing to point at"
            for shortfall in answer.shortfalls:
                assert shortfall.free >= 0.0, (
                    "the claim is reported as too big for a negative amount of free capacity"
                )

    def test_headroom_above_one_cannot_book_more_than_the_machine_has(self) -> None:
        """Headroom is "how much of this machine am I willing to book". Above
        1.0 it books more than there is, which is the over-subscription this
        whole ledger exists to stop — reached by a settings typo rather than by
        a race."""
        ceiling = resolve_ceiling(
            settings=CapacitySettings(headroom=2.0),
            now=NOON,
            source=OneAnswer(EIGHT_CORES),
        )

        assert ceiling.cpus <= 8.0, (
            f"headroom=2.0 derived a ceiling of {ceiling.cpus} cpus from an 8-core probe"
        )
        assert ceiling.memory_mb <= 16 * 1024

    def test_a_zero_slot_override_denies_with_its_own_reason(self, clock) -> None:
        """A regression pin rather than a defect: ``max_leases=0`` beside a real
        cpu and memory override is a *measured* board with no room, and must
        not read as an unmeasured one."""
        board = built_board(
            CapacitySettings(ceiling_cpus=4.0, ceiling_memory_mb=4096, max_leases=0), clock
        )

        answer = board.reserve(claim("anything", cpus=0.1, memory_mb=1))

        assert answer.outcome is ClaimOutcome.DENIED
        assert answer.denial_reason is DenialReason.EXCEEDS_CAPACITY
        assert answer.denial_reason is not DenialReason.CEILING_UNKNOWN
        assert board.status().held == ()


# ---- 5. the seams that are only names -----------------------------------


class TestTheThreeExtraFieldsDoSomething:
    """``covered_cpus``, ``covered_memory_mb`` and ``takes_slot`` are two of the
    three named seams this package carries for the host it was extracted from
    (``PassRule`` is the third, and it *is* tested — a permissive rule is
    asserted to change the outcome).

    ``test_capacity_records.py`` asserts the three survive a constructor. That
    is all the suite asks, so a board that reads none of them passes every
    case — and then charges a parent lease for capacity its children already
    booked, which is loregarden's ``capacity_children`` silently broken on the
    new interface.
    """

    def test_a_covered_claim_is_charged_only_what_its_children_did_not_book(
        self, clock
    ) -> None:
        """Two claims of 2.0 cpus against a 2.0-cpu ceiling cannot both fit.
        Two claims of 2.0 cpus that each declare 1.5 of it already booked cost
        0.5 each, and must."""
        board = built_board(
            CapacitySettings(ceiling_cpus=2.0, ceiling_memory_mb=8192, max_leases=8), clock
        )

        answers = [
            board.reserve(
                claim(
                    f"parent-{index}",
                    cpus=2.0,
                    memory_mb=1024,
                    covered_cpus=1.5,
                    covered_memory_mb=512,
                )
            )
            for index in range(2)
        ]

        assert [answer.granted for answer in answers] == [True, True], (
            "covered_cpus was ignored, so a child's booking was charged twice"
        )
        assert board.status().pools[0].held_cpus == pytest.approx(1.0)

    def test_a_claim_that_takes_no_slot_does_not_consume_one(self, clock) -> None:
        board = built_board(
            CapacitySettings(ceiling_cpus=8.0, ceiling_memory_mb=8192, max_leases=1), clock
        )
        holder = board.reserve(claim("holder"))
        assert holder.granted

        slotless = board.reserve(claim("slotless", takes_slot=False))

        assert slotless.granted is True, "takes_slot=False still consumed a slot"
        assert board.status().pools[0].held_count == 1

    def test_the_totals_still_reconcile_over_covered_and_slotless_leases(
        self, clock
    ) -> None:
        """The quiet half of the same defect. A board that charges the full
        price while ``recompute_pool_totals`` sums the net one — or the other
        way round — makes every pool permanently un-reconcilable, so R10's
        "a leak is visible rather than mysterious" reports a leak that is not
        there and hides one that is."""
        board = built_board(
            CapacitySettings(ceiling_cpus=8.0, ceiling_memory_mb=8192, max_leases=4), clock
        )
        board.reserve(claim("plain"))
        board.reserve(claim("covered", cpus=2.0, memory_mb=2048, covered_cpus=1.0, covered_memory_mb=1024))
        board.reserve(claim("slotless", takes_slot=False))
        assert board.status().pools[0].reconciled is True

        board.recompute_pool_totals(HOST_POOL_ID)

        pool = board.status().pools[0]
        assert pool.reconciled is True, (
            f"the board and the repair disagree by {pool.discrepancy_cpus} cpus / "
            f"{pool.discrepancy_count} slots"
        )

    def test_an_orphaned_lease_still_blocks_a_grant(self, board, store) -> None:
        """``OCCUPYING`` holds ``HELD`` and ``ORPHANED``, and
        ``test_capacity_records.py`` asserts that set membership. Nothing
        asserts the *board* honours it — and an orphaned lease's containers are
        confirmed to still be running, so a board that skipped them would
        over-book the one machine that is definitely busy."""
        holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
        orphaned = holders[0]
        record = store.get_lease(orphaned.lease_id)
        store.raw_leases[orphaned.lease_id] = record.model_copy(
            update={"status": LeaseStatus.ORPHANED}
        ).model_dump_json()

        answer = board.reserve(claim("newcomer"))

        assert answer.outcome is not ClaimOutcome.GRANTED
        assert orphaned.lease_id in {lease.lease_id for lease in board.status().held}
        assert board.status().pools[0].reconciled is True


# ---- 9. determinism -----------------------------------------------------


class TestTheDeterministicCasesAreActuallyDeterministic:
    def test_the_promotion_order_is_the_same_every_run(self) -> None:
        """Run ten times from a fresh board. A queue whose order came from a
        dict's iteration, a set, or the order records happened to be written
        would pass once and be a flake in CI rather than a bug anybody looks
        for."""
        orders = []
        for _ in range(10):
            clock = StoppedClock()
            board = built_board(FOUR_SLOTS, clock)
            holders = [board.reserve(claim(f"holder-{index}")) for index in range(4)]
            waiters = [board.reserve(claim(f"waiter-{index}")) for index in range(3)]
            labels = {answer.lease_id: f"waiter-{index}" for index, answer in enumerate(waiters)}
            promoted: list[str] = []
            for holder in holders[:3]:
                promoted.extend(board.release(holder.lease_id).promoted)
            orders.append([labels[item] for item in promoted])

        assert orders == [["waiter-0", "waiter-1", "waiter-2"]] * 10


# ---- 6. what the conformance suite does not ask every backend -----------


from test_capacity_store_conformance import (  # noqa: E402 - a fixture-builder import
    POSTGRES_DSN_ENV,
    REQUIRE_POSTGRES_ENV,
    _fake_backend,
    _file_backend,
    _memory_backend,
    _sql_backend,
)

ROOMY = Ceiling(
    cpus=10_000.0, memory_mb=10_000_000, leases=20, source=CeilingOrigin.CONFIG_OVERRIDE
)


@pytest.fixture(params=["memory", "file", "sqlite", "fake_sqlite", "postgres"])
def backend(request, tmp_path):
    """The same five parameters the conformance suite runs, built the same way.

    Reused rather than re-declared: a second copy of the builders is a second
    place for "the sqlite parameter uses a bare engine" to stop being true.
    """
    import os

    if request.param == "memory":
        built = _memory_backend()
    elif request.param == "file":
        built = _file_backend(tmp_path / "ledger")
    elif request.param == "sqlite":
        built = _sql_backend(f"sqlite:///{tmp_path / 'capacity.db'}", "sqlite")
    elif request.param == "fake_sqlite":
        built = _fake_backend(tmp_path / "fake.db")
    else:
        dsn = os.environ.get(POSTGRES_DSN_ENV, "")
        if not dsn:
            if os.environ.get(REQUIRE_POSTGRES_ENV) == "1":
                pytest.fail(
                    f"{REQUIRE_POSTGRES_ENV}=1 but {POSTGRES_DSN_ENV} is unset — the "
                    "Postgres pass would have skipped silently"
                )
            pytest.skip(f"set {POSTGRES_DSN_ENV} to run the Postgres pass")
        built = _sql_backend(dsn, "postgres")
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def backend_store(backend):
    built = backend.new_store()
    built.set_ceiling(HOST_POOL_ID, ROOMY)
    return built


def a_record(lease_id: str, *, pools=(HOST_POOL_ID,), **kwargs) -> LeaseRecord:
    return LeaseRecord(
        lease_id=lease_id,
        pool_ids=list(pools),
        holder_label=lease_id,
        requested_at=NOON,
        **kwargs,
    )


class TestEveryWayARecordCanBeUnreadable:
    """AC8 again, at the store seam, on every backend.

    The conformance suite plants exactly one shape of damage per backend —
    truncated JSON for memory and the file store, an out-of-range ``status``
    for the SQL ones. Truncated JSON is caught by a ``json.JSONDecodeError``
    handler, which is the first thing anybody writes; the shapes below are not,
    and each of them reaching the caller as a raw ``ValidationError`` or as
    ``None`` is the double grant the criterion names.
    """

    def test_a_record_that_is_valid_json_but_not_a_lease_is_unreadable(
        self, backend_store, backend
    ) -> None:
        """Well-formed JSON missing a required field. A handler catching only
        the decode error lets this through as whatever the validator raises,
        which no caller is told to expect."""
        if backend.name not in ("memory", "file"):
            pytest.skip("reached by writing the stored text directly")
        backend_store.put_lease(a_record("l-schema"))
        _overwrite(backend_store, backend, "l-schema", '{"lease_id": "l-schema"}')

        with pytest.raises(LedgerUnavailable) as caught:
            backend_store.get_lease("l-schema")

        assert caught.value.unreadable is not None
        assert caught.value.unreadable.error

    def test_an_empty_record_is_unreadable_rather_than_missing(
        self, backend_store, backend
    ) -> None:
        """The most dangerous shape in the set: zero bytes is the state a
        truncating writer leaves, and ``None`` here reads as "no such lease",
        so the board hands the same capacity out a second time."""
        if backend.name not in ("memory", "file"):
            pytest.skip("reached by writing the stored text directly")
        backend_store.put_lease(a_record("l-empty"))
        _overwrite(backend_store, backend, "l-empty", "")

        with pytest.raises(LedgerUnavailable):
            backend_store.get_lease("l-empty")

    def test_a_record_holding_the_wrong_json_shape_is_unreadable(
        self, backend_store, backend
    ) -> None:
        if backend.name not in ("memory", "file"):
            pytest.skip("reached by writing the stored text directly")
        backend_store.put_lease(a_record("l-array"))
        _overwrite(backend_store, backend, "l-array", "[]")

        with pytest.raises(LedgerUnavailable):
            backend_store.get_lease("l-array")

    def test_a_queue_read_over_a_damaged_ledger_does_not_quietly_serve_past_it(
        self, backend_store, backend
    ) -> None:
        """``leases()`` is what the drain walks, and the suite has no case for
        it over a ledger holding a record it cannot parse. Omitting one is how
        the board grants capacity that record may hold; the two safe answers
        are to raise, or to report it the way ``scan_leases`` does.

        Asserted as "the two must agree", which is backend-agnostic and does
        not pick the mechanism.
        """
        backend_store.put_lease(a_record("l-good", position=1))
        backend_store.put_lease(a_record("l-bad", position=2))
        backend.plant_unreadable("l-bad")

        scan = backend_store.scan_leases()
        assert len(scan.unreadable) == 1, "the plant did not take"
        try:
            queued = backend_store.leases(statuses=(LeaseStatus.WAITING,))
        except LedgerUnavailable:
            return

        assert len(queued) == len(scan.records), (
            "the queue read dropped a record scan_leases reports as unreadable, so "
            "the drain walks a line it cannot see all of"
        )


def _overwrite(store: Any, backend, lease_id: str, text: str) -> None:
    """Replace a record's stored text, going around the protocol."""
    if backend.name == "memory":
        store.raw_leases[lease_id] = text
    else:
        store.lease_path(lease_id).write_text(text, encoding="utf-8")


class TestTheClaimStatementUnderMalformedInput:
    def test_two_charges_naming_one_pool_never_book_past_the_ceiling(
        self, backend_store
    ) -> None:
        """One call, one pool named twice. Booking both against one read of the
        total is a double-book in a single statement, with no concurrency
        involved at all.

        Measured against the reference implementation: the in-memory store
        booked 2.0 cpus against a ceiling of 1.0 and reported ``booked=True``,
        while the two SQLite stores refused it — so the same call has two
        answers depending on which host makes it, and one of the two
        over-books.
        """
        backend_store.set_ceiling(
            HOST_POOL_ID,
            Ceiling(cpus=1.0, memory_mb=1024, leases=1, source=CeilingOrigin.CONFIG_OVERRIDE),
        )
        revision = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision
        twice = [
            PoolCharge(pool_id=HOST_POOL_ID, cpus=1.0, memory_mb=512, count=1),
            PoolCharge(pool_id=HOST_POOL_ID, cpus=1.0, memory_mb=512, count=1),
        ]

        try:
            backend_store.claim_capacity(twice, expected_revisions={HOST_POOL_ID: revision})
        except (ValueError, KeyError):
            return

        pool = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID]
        assert pool.held_cpus <= pool.ceiling_cpus, (
            f"held {pool.held_cpus} against a ceiling of {pool.ceiling_cpus}"
        )
        assert pool.held_count <= pool.ceiling_leases

    def test_a_charge_with_no_expected_revision_books_nothing(self, backend_store) -> None:
        """The protocol says ``expected_revisions`` is a mapping and says
        nothing about a charge missing from it. Raising is fine and refusing is
        fine; booking on a revision nobody supplied is not, and a store reading
        a missing key as ``0`` would book every claim against a fresh pool."""
        before = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].held_cpus

        try:
            booked = backend_store.claim_capacity(
                [PoolCharge(pool_id=HOST_POOL_ID, cpus=1.0, memory_mb=1)],
                expected_revisions={},
            )
        except (KeyError, ValueError):
            booked = None

        after = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].held_cpus
        if booked is None or not bool(booked):
            assert after == before
        else:
            assert after == before, "a claim was booked against a revision nobody named"

    def test_an_empty_claim_changes_nothing(self, backend_store) -> None:
        before = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID]

        backend_store.claim_capacity([], expected_revisions={})

        after = backend_store.get_pools([HOST_POOL_ID])[HOST_POOL_ID]
        assert (after.held_cpus, after.held_memory_mb, after.held_count) == (
            before.held_cpus,
            before.held_memory_mb,
            before.held_count,
        )


class TestTheQueueReadsTheSuiteNeverAsksFor:
    def test_the_pool_filter_is_honoured(self, backend_store) -> None:
        """``leases(pool_id=…)`` is a declared protocol parameter with no case
        anywhere. A store ignoring it answers "every lease on the machine" to
        "every lease charging this pool", and a multi-pool board then reconciles
        each pool against the whole board."""
        backend_store.put_lease(a_record("on-host", pools=("host",), position=1))
        backend_store.put_lease(a_record("on-docker", pools=("docker",), position=2))
        backend_store.put_lease(a_record("on-both", pools=("host", "docker"), position=3))

        assert [record.lease_id for record in backend_store.leases(pool_id="host")] == [
            "on-host",
            "on-both",
        ]
        assert [record.lease_id for record in backend_store.leases(pool_id="docker")] == [
            "on-docker",
            "on-both",
        ]

    def test_a_pool_id_that_is_a_prefix_of_another_is_not_matched(
        self, backend_store
    ) -> None:
        """The two SQLite stores answer this filter with ``LIKE`` over a
        delimited list. Without the delimiters on both sides, pool ``host``
        matches ``host-2`` and every lease is charged to both."""
        backend_store.put_lease(a_record("short", pools=("host",), position=1))
        backend_store.put_lease(a_record("long", pools=("host-2",), position=2))

        assert [record.lease_id for record in backend_store.leases(pool_id="host")] == [
            "short"
        ]
        assert [record.lease_id for record in backend_store.leases(pool_id="host-2")] == [
            "long"
        ]

    def test_the_status_filter_and_the_pool_filter_hold_together(
        self, backend_store
    ) -> None:
        backend_store.put_lease(
            a_record("held-host", pools=("host",), status=LeaseStatus.HELD, position=1)
        )
        backend_store.put_lease(a_record("waiting-host", pools=("host",), position=2))
        backend_store.put_lease(
            a_record("held-docker", pools=("docker",), status=LeaseStatus.HELD, position=3)
        )

        found = backend_store.leases(statuses=(LeaseStatus.HELD,), pool_id="host")

        assert [record.lease_id for record in found] == ["held-host"]

    def test_a_place_in_line_is_never_handed_out_again(self, backend_store) -> None:
        """``next_position`` is a counter, not a free list. If releasing every
        lease reset it, a waiter that outlived the reset would sit behind
        somebody who arrived after it — the queue silently reordered."""
        first = [backend_store.take_position(HOST_POOL_ID) for _ in range(3)]
        backend_store.return_capacity(
            [PoolCharge(pool_id=HOST_POOL_ID, cpus=0.0, memory_mb=0, count=0)]
        )
        backend_store.recompute_pool_totals(HOST_POOL_ID)

        second = [backend_store.take_position(HOST_POOL_ID) for _ in range(3)]

        assert not set(first) & set(second)
        assert min(second) > max(first)


class TestTheWholeLifecycleOnEveryBackend:
    """``test_capacity_board.py`` runs reclamation against the in-memory store
    only, and the conformance suite's one board pass does grant / queue /
    release and stops there.

    So ``reclaim_expired`` — which compares an ``expires_at`` the *store* round
    tripped against the board's clock — is never exercised on the SQL stores or
    on the file store. A backend that hands back a naive instant where the clock
    is aware either raises comparing them or silently mis-judges every expiry,
    and nothing in the suite would see it.
    """

    def test_a_lease_is_granted_renewed_reclaimed_and_the_next_is_promoted(
        self, backend_store
    ) -> None:
        clock = StoppedClock()
        settings = CapacitySettings(
            ceiling_cpus=1.0, ceiling_memory_mb=1024, max_leases=1, default_ttl_seconds=600
        )
        board = CapacityBoard(
            backend_store,
            settings=settings,
            clock=clock,
            holder_liveness=lambda pid, pgid: Liveness.DEAD,
        )
        board.refresh_ceiling(HOST_POOL_ID)

        holder = board.reserve(claim("holder", holder_pid=4242))
        waiter = board.reserve(claim("waiter"))
        assert holder.granted is True
        assert waiter.outcome is ClaimOutcome.QUEUED

        clock.advance(seconds=300)
        renewed = board.renew(holder.lease_id, compose_project="a-stack")
        assert renewed.renewed is True
        assert renewed.expires_at == clock.now + timedelta(seconds=600)

        clock.advance(seconds=599)
        assert board.reclaim_expired().reclaimed == (), "the renewal did not take"

        clock.advance(seconds=2)
        result = board.reclaim_expired()

        assert [item.holder_label for item in result.reclaimed] == ["holder"]
        assert result.reclaimed[0].end_reason is EndReason.PID_GONE
        assert result.reclaimed[0].compose_project == "a-stack"
        assert waiter.lease_id in result.promoted
        status = board.status()
        assert [lease.lease_id for lease in status.held] == [waiter.lease_id]
        assert status.pools[0].reconciled is True

    def test_an_expiry_survives_a_round_trip_through_this_store(
        self, backend_store
    ) -> None:
        """The narrow version of the case above, so a failure says *which*
        half broke. An instant written by the board must read back as the same
        instant, offset included."""
        written = a_record(
            "l-instants",
            status=LeaseStatus.HELD,
            granted_at=NOON,
            expires_at=NOON + timedelta(minutes=10),
            last_renewed_at=NOON,
        )
        backend_store.put_lease(written)

        read_back = backend_store.get_lease("l-instants")

        assert read_back.expires_at == written.expires_at
        assert read_back.granted_at == written.granted_at
        assert read_back.expires_at.utcoffset() == written.expires_at.utcoffset(), (
            "the stored instant came back without its UTC offset, so every "
            "comparison against an aware clock is wrong or raises"
        )


# ---- 7. the file store's filename surface -------------------------------


class TestALeaseIdIsNotTrustedAsAFilename:
    """Lease ids arrive over the protocol from a peer host, not only from this
    board's own generator — R7 is a second implementation writing into the same
    ledger. ``leases_dir / f"{lease_id}.json"`` is the obvious spelling and it
    lets an id name a file anywhere the process can write.
    """

    @pytest.fixture
    def store(self, tmp_path) -> FileCapacityStore:
        return FileCapacityStore(tmp_path / "ledger")

    @pytest.mark.parametrize(
        "lease_id",
        ["../escaped", "a/b", "../../escaped", "."],
        ids=["parent", "subdir", "two-up", "dot"],
    )
    def test_a_record_is_never_written_outside_the_leases_directory(
        self, store, lease_id
    ) -> None:
        store.put_lease(a_record(lease_id))

        written = store.lease_path(lease_id).resolve()
        assert store.leases_dir.resolve() in written.parents, (
            f"id {lease_id!r} wrote to {written}"
        )
        for path in store.leases_dir.rglob("*"):
            assert path.is_file()

    def test_the_temp_path_is_inside_the_same_directory(self, store) -> None:
        """Otherwise ``os.replace`` crosses a filesystem boundary, which is not
        atomic and raises ``OSError`` — the one failure mode the whole write
        pattern exists to avoid."""
        temp = store.temp_path("../escaped").resolve()

        assert temp.parent == store.leases_dir.resolve()

    def test_two_different_ids_do_not_collide_on_one_record(self, store) -> None:
        """If the sanitiser maps two ids onto one filename, one lease silently
        overwrites the other and its capacity is held by a record nobody can
        find."""
        store.put_lease(a_record("a-b"))
        store.put_lease(a_record("a/b"))

        records = {record.lease_id for record in store.scan_leases().records}
        assert len(records) == 2 or store.lease_path("a-b") != store.lease_path("a/b"), (
            f"two ids share one record: {records}"
        )


# ---- 8. the ledger that could not be reached, at every answer -----------


class _Dead:
    """A store that raises ``LedgerUnavailable`` from every method.

    Separate from ``test_capacity_board.UnreachableStore`` on purpose: this one
    is parametrised over *which* methods fail, which the board-file version
    cannot express.
    """

    LEDGER = "the host board"
    BOOM = "the ledger file is on a volume that is not mounted"

    def __init__(self, *, named: bool = True, only: tuple[str, ...] | None = None) -> None:
        self._named = named
        self._only = only
        self._live = InMemoryCapacityStore()

    def __getattr__(self, name: str):
        if self._only is not None and name not in self._only:
            return getattr(self._live, name)

        def raise_it(*args: object, **kwargs: object):
            raise LedgerUnavailable(
                self.BOOM, ledger_name=self.LEDGER if self._named else ""
            )

        return raise_it


#: How to call each public entry point with nothing on the board. Asserted
#: *complete* below, so a new entry point has to be answered here rather than
#: silently escaping the rule.
ENTRY_POINTS: dict[str, Any] = {
    "reserve": lambda board: board.reserve(
        Claim(
            holder_label="x",
            on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
            cpus=1.0,
            memory_mb=512,
        )
    ),
    "renew": lambda board: board.renew("nobody"),
    "release": lambda board: board.release("nobody"),
    "force_release": lambda board: board.force_release("nobody"),
    "reclaim_expired": lambda board: board.reclaim_expired(),
    "status": lambda board: board.status(),
}


def _answering_entry_points() -> dict[str, type]:
    """Public board methods whose return type is one of the answer values.

    Derived from the board's own annotations rather than a hand list: the
    defect R8a names was one answer type out of four, and a hand list only
    ever covers the ones somebody thought of.
    """
    found: dict[str, type] = {}
    for name in dir(CapacityBoard):
        if name.startswith("_"):
            continue
        attribute = getattr(CapacityBoard, name)
        if not callable(attribute):
            continue
        returned = typing.get_type_hints(attribute).get("return")
        if getattr(returned, "__module__", None) == outcomes_module.__name__:
            found[name] = returned
    return found


class TestEveryAnswerOverADeadLedgerSaysSo:
    """R8a, generalised one step past the criterion's own wording.

    The criterion names ``status()`` because that is where the hole was found.
    The *defect* is that an answer type can be added without the
    ``unusable``/``ledger_name``/``ledger_error`` triple ever being filled in,
    and ``test_every_board_answer_can_say_the_ledger_was_unusable`` in
    ``test_capacity_board.py`` only asserts the fields *exist*. A type can
    carry all three and the board can never set them — which is R8a again,
    one layer down: ``BoardStatus()`` would have satisfied a fields-only check
    the moment someone added the defaults.

    So these cases call every entry point over a store that cannot be reached
    and assert the triple is actually populated.
    """

    def test_the_call_map_covers_every_answering_entry_point(self) -> None:
        """The guard on the guard. A new public method returning an answer
        value is unanswerable here until somebody says how to call it."""
        assert set(_answering_entry_points()) == set(ENTRY_POINTS), (
            "entry points with no call in ENTRY_POINTS: "
            f"{set(_answering_entry_points()) - set(ENTRY_POINTS)}"
        )

    @pytest.mark.parametrize("entry_point", sorted(ENTRY_POINTS))
    def test_it_says_the_ledger_was_unusable_and_names_it(self, entry_point) -> None:
        board = CapacityBoard(_Dead(), settings=FOUR_SLOTS)

        answer = ENTRY_POINTS[entry_point](board)

        if isinstance(answer, Reservation):
            # A claim declares in advance what an unusable ledger means to it,
            # so its answer is an outcome rather than a flag. Same rule.
            assert answer.outcome is ClaimOutcome.LEDGER_UNREACHABLE
            assert answer.ledger_name == _Dead.LEDGER
            return
        assert answer.unusable is True, f"{entry_point}() hid an unreachable ledger"
        assert answer.ledger_name == _Dead.LEDGER
        assert _Dead.BOOM in answer.ledger_error

    @pytest.mark.parametrize("entry_point", sorted(ENTRY_POINTS))
    def test_a_healthy_board_never_claims_the_ledger_was_unusable(self, entry_point) -> None:
        """The other side, so the triple cannot be met by setting it always.
        Every one of these calls fails to find its lease — and *not finding a
        lease* is a fact about the board, which is exactly the thing an
        unreachable ledger must not be confused with."""
        board = CapacityBoard(InMemoryCapacityStore(), settings=FOUR_SLOTS)

        answer = ENTRY_POINTS[entry_point](board)

        if isinstance(answer, Reservation):
            assert answer.outcome is not ClaimOutcome.LEDGER_UNREACHABLE
            return
        assert answer.unusable is False, f"{entry_point}() invented an unreachable ledger"
        assert (answer.ledger_name, answer.ledger_error) == ("", "")


class TestStatusDoesNotDependOnWhichStoreCallFailed:
    """``status()`` reads the store three ways — ``scan_leases``, ``get_pools``
    and the pool lookup behind it. The R8a cases use a store where *everything*
    raises, so an implementation that labels the answer only when
    ``scan_leases`` fails passes them.

    That is not a hypothetical shape: ``scan_leases`` is the first call and the
    obvious place to wrap. A board whose records read and whose *pools* do not
    would then report an idle machine again — the defect R8a exists for,
    reached by the second call instead of the first.
    """

    @pytest.mark.parametrize("fails", ["scan_leases", "get_pools"])
    def test_either_failing_call_is_reported_as_an_unusable_ledger(self, fails) -> None:
        board = CapacityBoard(_Dead(only=(fails,)), settings=FOUR_SLOTS)

        answer = board.status()

        assert answer.unusable is True, f"status() hid a failing {fails}()"
        assert answer.ledger_name == _Dead.LEDGER

    @pytest.mark.parametrize("fails", ["scan_leases", "get_pools"])
    def test_it_still_does_not_raise(self, fails) -> None:
        """The property ``status()`` is allowed to swallow the exception for.
        Asserted separately so a regression says which half broke."""
        board = CapacityBoard(_Dead(only=(fails,)), settings=FOUR_SLOTS)

        assert board.status() is not None


class TestAnUnusableLedgerIsAlwaysNamed:
    """``LedgerUnavailable`` carries an *optional* ``ledger_name``, and the
    stores in this repo all set it. A third-party store — the whole point of
    the protocol — need not.

    AC8's rule is that the refusal **names the ledger**. An answer with
    ``unusable=True`` and ``ledger_name=''`` names nothing, and the reader is
    back to guessing whether the machine is full. The board already has a
    fallback (``_named``); nothing asserts it is reached from ``status()``.
    """

    @pytest.mark.parametrize("entry_point", sorted(ENTRY_POINTS))
    def test_an_unnamed_failure_falls_back_to_the_boards_own_name(self, entry_point) -> None:
        board = CapacityBoard(_Dead(named=False), settings=FOUR_SLOTS, ledger_name="host ledger")

        answer = ENTRY_POINTS[entry_point](board)

        assert answer.ledger_name == "host ledger", (
            f"{entry_point}() reported an unusable ledger that names nothing"
        )

    def test_the_status_error_never_reads_as_a_full_machine(self) -> None:
        """AC8's negative list, at ``status()``. The same four words, because
        R8a is 'the rule in AC8 holds at status() too' and that rule has a
        negative half that no R8a case carries.

        The store's own message is neutral, so any banned word in the answer
        was added by the board."""
        board = CapacityBoard(_Dead(), settings=FOUR_SLOTS)

        lowered = board.status().ledger_error.lower()

        assert _Dead.BOOM in lowered
        for banned in ("full", "capacity", "cpus", "memory"):
            assert banned not in lowered, f"status() says {banned!r}: {lowered!r}"

    def test_the_empty_answer_carries_no_invented_facts(self) -> None:
        """A labelled-but-populated answer is worse than an unlabelled empty
        one: an operator reading ``pools`` would see ceilings that were never
        read off anything."""
        board = CapacityBoard(_Dead(), settings=FOUR_SLOTS)

        answer = board.status()

        assert (answer.pools, answer.held, answer.waiting, answer.unreadable) == ((), (), (), ())

    def test_asking_twice_gives_the_same_answer(self) -> None:
        """Determinism, and a guard on the obvious wrong fix: a board that
        caches 'unusable' on itself after one failure reports a recovered
        ledger as still down."""
        board = CapacityBoard(_Dead(), settings=FOUR_SLOTS)

        assert board.status() == board.status()

    def test_a_board_that_comes_back_is_not_still_unusable(self) -> None:
        """The same guard, from the other direction. Nothing in R8a says the
        flag is derived per call rather than latched, and a latched flag is
        indistinguishable until the mount returns."""
        store = _Dead(only=("scan_leases",))
        board = CapacityBoard(store, settings=FOUR_SLOTS)

        assert board.status().unusable is True
        store._only = ()
        assert board.status().unusable is False, "the unusable flag was latched"
