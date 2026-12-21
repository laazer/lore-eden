"""Grant policy as a property of the registered domain, not of the board.

AC1, AC2, AC5 and AC8's one-policy-per-claim rule.

Three policies, and the whole point of the seam is that each answers under its
own rule **on one board**: a ``HardCount`` domain denies its third claimant
while an ``EvenShare`` domain hands out an even slice of the same ledger, and
neither changes the other's answer. A board that dispatched on anything but the
domain would make one of the two wrong.

Every case here is written so that **the other branch is also asserted**. The
even-share cases would all pass against an implementation that always
even-shares, so the same eight claims are run against a ``FifoQueue`` domain
where the greedy first claimant really is granted its hedge in full and a later
claimant really does queue. Without that pair a policy seam that ignores the
policy looks correct.

The admission formula is asserted **behaviourally, through the board**, rather
than by calling ``EvenShare.admit`` directly: the criterion is about what a
claimant is told, and a test that drove the policy object would pass while the
board handed out something else entirely.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
    DomainSpec,
    EvenShare,
    FifoQueue,
    HardCount,
    InMemoryCapacityStore,
    LeaseRecord,
    MixedPolicyClaim,
    OrderGuarantee,
    UnusableLedgerPolicy,
)

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

LANES = "lanes"
SPEND = "spend"


class RefusesToBeAsked:
    """A ``CeilingSource`` that fails the test if anything calls it.

    Every board here configures its ceiling, so a probe would mean the ladder
    was walked for a number that was already known.
    """

    def probe(self) -> CapacityProbe:  # pragma: no cover - the assertion is that it is not reached
        raise AssertionError("the ceiling was probed on a path that must not probe")


class StoppedClock:
    def __init__(self, at: datetime = NOON) -> None:
        self.now = at

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: Any) -> None:
        self.now = self.now + timedelta(**kwargs)


def claim(label: str, *, pools: tuple[str, ...] = (HOST_POOL_ID,), **kwargs: Any) -> Claim:
    payload: dict[str, Any] = {
        "holder_label": label,
        "on_unusable_ledger": UnusableLedgerPolicy.REFUSE,
        "pool_ids": pools,
        "cpus": 1.0,
        "memory_mb": 1024,
    }
    payload.update(kwargs)
    return Claim(**payload)


def build(settings: CapacitySettings, *, pools: tuple[str, ...]) -> CapacityBoard:
    board = CapacityBoard(
        InMemoryCapacityStore(),
        settings=settings,
        ceiling_source=RefusesToBeAsked(),
        clock=StoppedClock(),
    )
    for pool_id in pools:
        board.refresh_ceiling(pool_id)
    return board


def charged_cpus(lease: LeaseRecord) -> float:
    """What this lease is on the books for.

    ``granted_cpus is None`` means "the full request" — the default that keeps
    every pre-migration record and every ``FifoQueue`` grant charging exactly
    what it charged before the field existed.
    """
    return lease.cpus if lease.granted_cpus is None else lease.granted_cpus


def occupying_cpus(board: CapacityBoard) -> float:
    return sum(charged_cpus(lease) for lease in board.status().held)


# ---- AC1: one ledger, two domains, each admitted under its own rule -----


class TestTwoDomainsOnOneBoard:
    """AC1. The policy is a property of the registered domain.

    Both assertions live in one test on one board on purpose: the criterion is
    not "``HardCount`` works" and "``EvenShare`` works" but that **neither
    domain's rule changed the other's answer**, which only a shared board can
    show.
    """

    @pytest.fixture
    def board(self) -> CapacityBoard:
        return build(
            CapacitySettings(
                ceiling_cpus=4.0,
                ceiling_memory_mb=4096,
                #: Ten, so the ceiling's own slot count is never the thing that
                #: refuses the third `lanes` claim — `HardCount(slots=2)` is.
                max_leases=10,
                domains=(
                    DomainSpec(LANES, HardCount(slots=2)),
                    DomainSpec(SPEND, EvenShare(participants=4)),
                ),
            ),
            pools=(LANES, SPEND),
        )

    def test_each_domain_admits_under_its_own_rule_and_neither_moves_the_other(
        self, board: CapacityBoard
    ) -> None:
        first = board.reserve(claim("lane-1", pools=(LANES,), cpus=0.1, memory_mb=64))
        second = board.reserve(claim("lane-2", pools=(LANES,), cpus=0.1, memory_mb=64))
        third = board.reserve(claim("lane-3", pools=(LANES,), cpus=0.1, memory_mb=64))

        shared = board.reserve(claim("sharer", pools=(SPEND,), cpus=2.0, memory_mb=2048))

        assert (first.outcome, second.outcome) == (ClaimOutcome.GRANTED, ClaimOutcome.GRANTED)
        # Over the count, at once: never queued, so there is nothing to wait for.
        assert third.outcome is ClaimOutcome.DENIED
        assert third.position == 0
        assert third.order is OrderGuarantee.NONE
        # The even-share domain answered its own way on the same board.
        assert shared.outcome is ClaimOutcome.GRANTED
        granted = {lease.lease_id: lease for lease in board.status().held}[shared.lease_id]
        assert granted.granted_cpus == pytest.approx(1.0), "cap 4 over 4 participants is 1"
        assert granted.granted_memory_mb == 1024

    def test_the_refused_hard_count_claim_leaves_no_queue_entry(
        self, board: CapacityBoard
    ) -> None:
        """"Never queues" is a fact about the ledger, not only about the
        answer handed back. A denial that parked a record in the line would
        block the head of a domain that has no line."""
        for index in range(3):
            board.reserve(claim(f"lane-{index}", pools=(LANES,), cpus=0.1, memory_mb=64))

        assert board.status().waiting == ()

    def test_the_even_share_grant_leaves_the_pool_reconciled(
        self, board: CapacityBoard
    ) -> None:
        """A grant for less than the request is only coherent if the cached
        pool total and the sum over the lease records agree on the smaller
        figure. Charge the request and credit the share — or the reverse — and
        the board leaks by the difference on every single claim."""
        board.reserve(claim("sharer", pools=(SPEND,), cpus=2.0, memory_mb=2048))

        spend = {pool.pool_id: pool for pool in board.status().pools}[SPEND]

        assert spend.held_cpus == pytest.approx(1.0)
        assert spend.reconciled is True


# ---- AC2: a divisible domain admits at launch, not first-come -----------

#: Eight claimants against eight cpus. The first two ask for a three-cpu hedge
#: and arrive first, which is the arrival order that defeats first-come
#: admission.
GREEDY_THEN_MODEST: tuple[tuple[float, int], ...] = (
    (3.0, 3072),
    (3.0, 3072),
    (1.0, 1024),
    (1.0, 1024),
    (1.0, 1024),
    (1.0, 1024),
    (1.0, 1024),
    (1.0, 1024),
)


def eight_cpu_settings(policy: Any) -> CapacitySettings:
    return CapacitySettings(
        ceiling_cpus=8.0,
        ceiling_memory_mb=8192,
        max_leases=8,
        domains=(DomainSpec(HOST_POOL_ID, policy),),
    )


class TestEvenShareAdmitsAtLaunch:
    def test_eight_claimants_all_start_and_the_greedy_two_get_one_cpu_each(self) -> None:
        """AC2(a). ``share = min(requested, floor_to_resolution(cap /
        participants))`` — so arriving first, and arriving slowly, buys the
        first two claimants nothing. All eight start."""
        board = build(eight_cpu_settings(EvenShare(participants=8)), pools=(HOST_POOL_ID,))

        answers = [
            board.reserve(
                claim(f"claimant-{index}", cpus=cpus, memory_mb=memory, minimum_cpus=1.0)
            )
            for index, (cpus, memory) in enumerate(GREEDY_THEN_MODEST)
        ]

        assert [answer.outcome for answer in answers] == [ClaimOutcome.GRANTED] * 8
        held = {lease.lease_id: lease for lease in board.status().held}
        assert len(held) == 8
        for answer in answers:
            assert held[answer.lease_id].granted_cpus == pytest.approx(1.0)
        # The two that asked for three are on the books for one.
        for answer in answers[:2]:
            assert held[answer.lease_id].cpus == pytest.approx(3.0), "the ask is kept"
            assert charged_cpus(held[answer.lease_id]) == pytest.approx(1.0)

    def test_a_floor_above_the_even_share_is_refused_rather_than_over_booked(self) -> None:
        """AC2(b), the over-booking guard.

        The formula the plan carried — ``min(requested, max(minimum,
        floor(cap / participants)))`` — admits eight claimants at 2.0 each
        against a ceiling of 8.0. There is no ``max(minimum, …)`` term, so a
        claimant whose floor is above its even share is told so.

        Asserted with ``<=`` rather than ``math.isclose``: a near-miss here is
        an over-book, and tolerating it would turn a defect into a flake.
        """
        board = build(eight_cpu_settings(EvenShare(participants=8)), pools=(HOST_POOL_ID,))

        answers = []
        for index in range(8):
            answers.append(
                board.reserve(
                    claim(
                        f"floored-{index}",
                        cpus=2.0,
                        memory_mb=2048,
                        minimum_cpus=2.0,
                        minimum_memory_mb=2048,
                    )
                )
            )
            assert occupying_cpus(board) <= 8.0, "the shares summed above the ceiling"

        assert [answer.outcome for answer in answers] == [ClaimOutcome.DENIED] * 8
        for answer in answers:
            assert answer.audit is not None, "a refusal for want of room carries its books"
        assert board.status().held == ()

    def test_the_same_eight_claims_against_a_fifo_domain_keep_todays_answers(self) -> None:
        """AC2(c), the other branch.

        Identical claims, one word of configuration different. The greedy first
        claimant is granted its 3.0 in full and the fifth claimant queues —
        which is exactly what this board does today, and what an
        implementation that always even-shares cannot produce.
        """
        board = build(
            eight_cpu_settings(FifoQueue(counter_pool_id=HOST_POOL_ID)), pools=(HOST_POOL_ID,)
        )

        answers = [
            board.reserve(claim(f"claimant-{index}", cpus=cpus, memory_mb=memory))
            for index, (cpus, memory) in enumerate(GREEDY_THEN_MODEST)
        ]

        assert [answer.outcome for answer in answers[:4]] == [ClaimOutcome.GRANTED] * 4
        assert [answer.outcome for answer in answers[4:]] == [ClaimOutcome.QUEUED] * 4
        held = {lease.lease_id: lease for lease in board.status().held}
        assert charged_cpus(held[answers[0].lease_id]) == pytest.approx(3.0)
        assert occupying_cpus(board) == pytest.approx(8.0)

    def test_a_resource_the_claim_does_not_price_is_neither_divided_nor_charged(self) -> None:
        """Only what the claim prices above zero is shared out. A claim that
        takes no slot must not be handed a slice of the slot count."""
        board = build(
            CapacitySettings(
                ceiling_cpus=8.0,
                ceiling_memory_mb=8192,
                max_leases=8,
                domains=(DomainSpec(HOST_POOL_ID, EvenShare(participants=8)),),
            ),
            pools=(HOST_POOL_ID,),
        )

        answer = board.reserve(claim("slotless", cpus=2.0, memory_mb=2048, takes_slot=False))

        assert answer.outcome is ClaimOutcome.GRANTED
        assert board.status().pools[0].held_count == 0

    def test_the_cpu_share_is_floored_to_a_thousandth_of_a_cpu(self) -> None:
        """Docker's own granularity, and the reason the sum in AC2(b) can be
        asserted with ``<=`` at all: an unfloored ``cap / participants`` sums
        to a hair over the ceiling across enough claimants."""
        board = build(
            CapacitySettings(
                ceiling_cpus=1.0,
                ceiling_memory_mb=3000,
                max_leases=3,
                domains=(DomainSpec(HOST_POOL_ID, EvenShare(participants=3)),),
            ),
            pools=(HOST_POOL_ID,),
        )

        answer = board.reserve(claim("third-of-a-cpu", cpus=1.0, memory_mb=1000))

        assert answer.outcome is ClaimOutcome.GRANTED
        granted = {lease.lease_id: lease for lease in board.status().held}[answer.lease_id]
        assert granted.granted_cpus == pytest.approx(0.333)
        assert granted.granted_memory_mb == 1000, "memory is floored to whole units"

    def test_a_cohort_of_no_participants_is_refused_at_construction(self) -> None:
        """``participants`` is the divisor. Zero is not a cohort, and a policy
        that accepted it would divide by it at the first claim."""
        with pytest.raises(ValueError):
            EvenShare(participants=0)
        with pytest.raises(ValueError):
            EvenShare(participants=-1)


# ---- AC5: a position only where the order is real -----------------------


class TestAPositionIsReportedOnlyWhereTheOrderIsReal:
    """AC5. The rule is about the **domain's order**, not about the outcome.

    A ``GRANTED`` reservation from a ``RACE`` domain reports ``position == 0``
    too, so an implementation that guards only the queued return and leaves the
    granted one reporting a place in line fails here.
    """

    def test_an_even_share_reservation_reports_no_position_and_says_why(self) -> None:
        board = build(eight_cpu_settings(EvenShare(participants=8)), pools=(HOST_POOL_ID,))

        answer = board.reserve(claim("racer", cpus=1.0, memory_mb=1024))

        assert answer.outcome is ClaimOutcome.GRANTED, "a granted RACE reservation, not a queued one"
        assert answer.order is OrderGuarantee.RACE
        assert answer.position == 0
        assert answer.order_reason.strip() != ""

    def test_a_hard_count_reservation_reports_no_position_and_says_why(self) -> None:
        board = build(
            CapacitySettings(
                ceiling_cpus=4.0,
                ceiling_memory_mb=4096,
                max_leases=10,
                domains=(DomainSpec(LANES, HardCount(slots=2)),),
            ),
            pools=(LANES,),
        )

        granted = board.reserve(claim("lane-1", pools=(LANES,), cpus=0.1, memory_mb=64))
        board.reserve(claim("lane-2", pools=(LANES,), cpus=0.1, memory_mb=64))
        denied = board.reserve(claim("lane-3", pools=(LANES,), cpus=0.1, memory_mb=64))

        for answer in (granted, denied):
            assert answer.order is OrderGuarantee.NONE
            assert answer.position == 0
            assert answer.order_reason.strip() != ""

    def test_the_fifo_domain_still_reports_the_place_in_line_it_reports_today(self) -> None:
        """The other branch. Eight claims against the host domain produce
        positions 1..8 — the numbers this board produces before the policy seam
        exists, which is what makes ``FifoQueue`` a refactor."""
        board = build(
            eight_cpu_settings(FifoQueue(counter_pool_id=HOST_POOL_ID)), pools=(HOST_POOL_ID,)
        )

        answers = [
            board.reserve(claim(f"claimant-{index}", cpus=cpus, memory_mb=memory))
            for index, (cpus, memory) in enumerate(GREEDY_THEN_MODEST)
        ]

        assert [answer.position for answer in answers] == [1, 2, 3, 4, 5, 6, 7, 8]
        assert {answer.order for answer in answers} == {OrderGuarantee.FIFO}


# ---- AC8: one policy per claim ------------------------------------------


class TestAClaimMayNotStraddleTwoPolicies:
    def test_a_claim_naming_two_differently_governed_pools_is_refused_by_name(self) -> None:
        """An even-share pool and a FIFO pool in one atomic booking have no
        coherent admission answer, and the store seam's one-guarded-statement-
        per-pool rule gives no way to unwind half of it.

        The refusal is asserted around **both** the claim's construction and
        the reserve that would act on it: the criterion says "at construction",
        and a ``Claim`` cannot see the domain registry, so an implementation
        may legitimately raise at either site. What is pinned is that it is
        named, that it is an error rather than an outcome, and that nothing was
        written to the ledger.
        """
        store = InMemoryCapacityStore()
        board = CapacityBoard(
            store,
            settings=CapacitySettings(
                ceiling_cpus=4.0,
                ceiling_memory_mb=4096,
                max_leases=4,
                domains=(
                    DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),
                    DomainSpec(SPEND, EvenShare(participants=4)),
                ),
            ),
            ceiling_source=RefusesToBeAsked(),
            clock=StoppedClock(),
        )
        board.refresh_ceiling(HOST_POOL_ID)
        board.refresh_ceiling(SPEND)

        with pytest.raises(MixedPolicyClaim):
            straddling = claim("straddler", pools=(HOST_POOL_ID, SPEND))
            board.reserve(straddling)

        assert store.raw_leases == {}, "a refused claim wrote a record"

    def test_two_pools_under_one_policy_are_still_one_claim(self) -> None:
        """``host`` and ``docker`` share one ``FifoQueue`` instance, which is
        what keeps exactly one line and exactly today's position numbers. The
        refusal above must not reach them."""
        line = FifoQueue(counter_pool_id=HOST_POOL_ID)
        board = build(
            CapacitySettings(
                ceiling_cpus=4.0,
                ceiling_memory_mb=4096,
                max_leases=4,
                domains=(DomainSpec(HOST_POOL_ID, line), DomainSpec(DOCKER_POOL_ID, line)),
            ),
            pools=(HOST_POOL_ID, DOCKER_POOL_ID),
        )

        answer = board.reserve(claim("both-pools", pools=(HOST_POOL_ID, DOCKER_POOL_ID)))

        assert answer.outcome is ClaimOutcome.GRANTED
        assert answer.order is OrderGuarantee.FIFO
        assert answer.position == 1


# ---- the cases a conformant-looking wrong policy still passes -----------
#
# Everything above is satisfied by a share formula that computes
# `min(requested, floor_to_resolution(cap / participants))` and grants it
# whenever the floor allows. Four things that formula still gets wrong, and
# that no case above reaches:
#
# - a share that floors to **nothing** is handed out as a grant of nothing;
# - a share derived from the **cap** is handed to a claimant arriving after
#   the cohort is already full, which is capacity that is not there;
# - a give-back that credits the **ask** rather than the share runs the pool
#   backwards on the first release;
# - two cohorts of different sizes are the same *kind* of policy, so a
#   registry comparing types sees one policy where there are two.


def even_share_settings(participants: int, **overrides: Any) -> CapacitySettings:
    payload: dict[str, Any] = {
        "ceiling_cpus": 8.0,
        "ceiling_memory_mb": 8192,
        "max_leases": 32,
        "default_ttl_seconds": 600,
        "domains": (DomainSpec(HOST_POOL_ID, EvenShare(participants=participants)),),
    }
    payload.update(overrides)
    return CapacitySettings(**payload)


class TestAShareThatRoundsAwayIsARefusalRatherThanAGrantOfNothing:
    """``share >= max(minimum, resolution)`` — and ``resolution`` is the half
    of that bound no case above can reach.

    Every even-share case above declares a ``minimum_cpus`` of 1.0 or 2.0, so
    ``minimum`` is what the bound is made of and the implementation never has
    to know that ``resolution`` is in there too. With the default floor of
    ``0.0`` — "no floor", which is what every caller that does not care writes
    — ``max(minimum, resolution)`` is ``0.001``, and a cohort larger than the
    ceiling has milli-cpus to divide rather than cpus.
    """

    def test_a_cohort_whose_share_floors_to_zero_is_refused(self) -> None:
        """Four milli-cpus between eight claimants is half a milli-cpu each,
        which floors to nothing. A grant of nothing is not a grant: the
        claimant is admitted, runs, and is on the books for zero — so the
        ledger will admit the next one, and the next, without end.
        """
        board = build(
            even_share_settings(8, ceiling_cpus=0.004),
            pools=(HOST_POOL_ID,),
        )

        answer = board.reserve(claim("too-thin-a-slice", cpus=1.0, memory_mb=1024))

        assert answer.outcome is ClaimOutcome.DENIED, (
            "a share of zero was handed out as a grant"
        )
        assert answer.audit is not None, "a refusal for want of room carries its books"
        assert board.status().held == ()

    def test_the_same_cohort_one_milli_cpu_wider_is_granted(self) -> None:
        """The other branch, so the case above fails for the stated reason and
        not because this board refuses everything. Eight milli-cpus between
        eight claimants is exactly the resolution, which is grantable.
        """
        board = build(
            even_share_settings(8, ceiling_cpus=0.008),
            pools=(HOST_POOL_ID,),
        )

        answer = board.reserve(claim("exactly-one-milli-cpu", cpus=1.0, memory_mb=1024))

        assert answer.outcome is ClaimOutcome.GRANTED
        granted = {lease.lease_id: lease for lease in board.status().held}[answer.lease_id]
        assert granted.granted_cpus == pytest.approx(0.001)

    def test_a_memory_share_is_floored_rather_than_rounded_up(self) -> None:
        """A thousand mebibytes between three claimants is 333.33, and the
        third decimal is the whole difference between three shares that fit
        and three that do not. Rounding up over-books by a mebibyte per
        claimant, which the ``<=`` guard in AC2(b) cannot see at this size.
        """
        board = build(
            even_share_settings(3, ceiling_cpus=3.0, ceiling_memory_mb=1000),
            pools=(HOST_POOL_ID,),
        )

        answers = [
            board.reserve(claim(f"third-{index}", cpus=1.0, memory_mb=1000))
            for index in range(3)
        ]

        assert [answer.outcome for answer in answers] == [ClaimOutcome.GRANTED] * 3
        held = {lease.lease_id: lease for lease in board.status().held}
        for answer in answers:
            assert held[answer.lease_id].granted_memory_mb == 333, "the share was not floored"
        pool = board.status().pools[0]
        assert pool.held_memory_mb <= 1000, "the shares summed above the ceiling"
        assert pool.reconciled is True


class TestTheCohortSizeIsADivisorAndNotAnAdmissionBound:
    """``participants`` says how to *divide* the ceiling. It does not say how
    many claimants will arrive.

    Every case above runs exactly ``participants`` claimants, so an
    implementation that admits anything whose share clears the floor — without
    ever asking whether the capacity is still there — is indistinguishable
    from a correct one. The claimant after the cohort is full is where the two
    part company, and it is the shape a consumer reaches the first time a
    retry arrives late.
    """

    def test_a_claimant_past_a_full_cohort_is_not_granted_capacity_nobody_has(
        self,
    ) -> None:
        board = build(even_share_settings(8), pools=(HOST_POOL_ID,))
        cohort = [
            board.reserve(claim(f"cohort-{index}", cpus=1.0, memory_mb=1024))
            for index in range(8)
        ]
        assert [answer.outcome for answer in cohort] == [ClaimOutcome.GRANTED] * 8
        assert occupying_cpus(board) == pytest.approx(8.0)

        latecomer = board.reserve(claim("latecomer", cpus=1.0, memory_mb=1024))

        assert latecomer.outcome is not ClaimOutcome.GRANTED, (
            "its share cleared the floor, but the capacity behind the share is gone"
        )
        assert occupying_cpus(board) <= 8.0
        # Whichever of the two answers it is, it has to be a coherent one: a
        # RACE domain reports no position, a wait carries a warrant, and a
        # refusal carries its books. AC3 and AC5 in combination, on the one
        # path that reaches both.
        assert latecomer.position == 0
        assert latecomer.order is OrderGuarantee.RACE
        if latecomer.outcome is ClaimOutcome.QUEUED:
            assert latecomer.warrant is not None
            assert latecomer.warrant.lease_ids
        else:
            assert latecomer.outcome is ClaimOutcome.DENIED
            assert latecomer.audit is not None


class TestGiveBackCreditsTheShareAndNotTheAsk:
    """"Give-back on settle/release" is in AC1's own description of
    ``EvenShare``, and nothing above exercises it.

    Every even-share case above ends with the leases still held, so an
    implementation that books the share on the way in and credits the **ask**
    on the way out passes all of them. The pool it leaves behind has handed
    out capacity that was never charged.

    Two sharers are released rather than one, and the assertion is on the
    figure that is left rather than on zero, so a store that clamps a negative
    total at zero cannot hide the double credit.
    """

    @pytest.fixture
    def two_sharers(self) -> tuple[CapacityBoard, Any, Any]:
        board = build(
            even_share_settings(4, ceiling_cpus=4.0, ceiling_memory_mb=4096),
            pools=(HOST_POOL_ID,),
        )
        first = board.reserve(claim("sharer-1", cpus=2.0, memory_mb=2048))
        second = board.reserve(claim("sharer-2", cpus=2.0, memory_mb=2048))
        assert first.granted and second.granted
        assert board.status().pools[0].held_cpus == pytest.approx(2.0)
        return board, first, second

    def test_releasing_a_partial_grant_returns_the_share(self, two_sharers) -> None:
        board, first, _second = two_sharers

        assert board.release(first.lease_id).released

        pool = board.status().pools[0]
        assert pool.held_cpus == pytest.approx(1.0), (
            "the ask was credited back rather than the share"
        )
        assert pool.held_memory_mb == 1024
        assert pool.reconciled is True

    def test_reclaiming_an_expired_partial_grant_returns_the_share(
        self, two_sharers
    ) -> None:
        """The other way a lease ends, and the one no caller drives — so if
        the arithmetic is written twice, this is the copy that is wrong."""
        board, _first, _second = two_sharers
        clock = board._clock
        assert isinstance(clock, StoppedClock)

        clock.advance(seconds=601)
        reclaimed = board.reclaim_expired()

        assert len(reclaimed.reclaimed) == 2
        pool = board.status().pools[0]
        assert pool.held_cpus == pytest.approx(0.0)
        assert pool.held_memory_mb == 0
        assert pool.reconciled is True


class TestTwoCohortsAreTwoPoliciesEvenThoughTheyAreOneKind:
    def test_a_claim_across_two_differently_sized_cohorts_is_refused(self) -> None:
        """AC8's refusal is about the **policy**, not about the class.

        The case above straddles a ``FifoQueue`` and an ``EvenShare``, which a
        registry comparing ``type(policy)`` refuses correctly and by accident.
        ``EvenShare(participants=4)`` and ``EvenShare(participants=8)`` are
        the same type and divide the same claim two different ways, and there
        is no answer that is right for both pools.
        """
        store = InMemoryCapacityStore()
        board = CapacityBoard(
            store,
            settings=CapacitySettings(
                ceiling_cpus=8.0,
                ceiling_memory_mb=8192,
                max_leases=8,
                domains=(
                    DomainSpec(HOST_POOL_ID, EvenShare(participants=4)),
                    DomainSpec(SPEND, EvenShare(participants=8)),
                ),
            ),
            ceiling_source=RefusesToBeAsked(),
            clock=StoppedClock(),
        )
        board.refresh_ceiling(HOST_POOL_ID)
        board.refresh_ceiling(SPEND)

        with pytest.raises(MixedPolicyClaim):
            board.reserve(claim("straddler", pools=(HOST_POOL_ID, SPEND)))

        assert store.raw_leases == {}, "a refused claim wrote a record"
