"""A refusal for want of room, balanced against the books.

AC4. Three properties, each of which a plausible implementation gets wrong:

- **the sum closes.** Every term the shortfall arithmetic charges gets a share,
  including the measured external load that no lease accounts for. Without a
  fourth ``Settlement`` value for it the invariant is unsatisfiable on the one
  board where it matters most — the one with no holders at all.
- **the audit is re-derived, never frozen.** Settling a holder below its
  granted figure must move the holder's share and the stated total. A refusal
  carrying a rendered message passes every "does it mention the holder" check
  and fails this one.
- **zero is a settled figure.** ``settle(lease, cpus=0.0)`` is the holder that
  was cut before it spent anything. An implementation guarding with
  ``if change.settled_cpus:`` rather than ``is not None`` silently refuses it
  and reads the lease back as merely reserved.

Every board here is built so **cpus is the only short dimension** — the slot
count and the memory ceiling are wide — so ``Reservation.audit`` is unambiguous
and the arithmetic in each assertion is checkable by hand.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from lore_eden.capacity import (
    HOST_POOL_ID,
    CapacityBoard,
    CapacityProbe,
    CapacityResource,
    CapacitySettings,
    Claim,
    ClaimOutcome,
    DenialReason,
    DomainSpec,
    EvenShare,
    FifoQueue,
    InMemoryCapacityStore,
    LeaseStatus,
    Settlement,
    UnusableLedgerPolicy,
)

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

#: Four cpus, and deliberately wide everywhere else: the only dimension that
#: can fall short here is the one every case is about.
FOUR_CPUS = CapacitySettings(
    ceiling_cpus=4.0,
    ceiling_memory_mb=40_960,
    max_leases=10,
    domains=(DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),),
)


class RefusesToBeAsked:
    def probe(self) -> CapacityProbe:  # pragma: no cover - asserted by not being reached
        raise AssertionError("the ceiling was probed on a path that must not probe")


def claim(label: str, *, cpus: float, memory_mb: int = 1024, **extra: Any) -> Claim:
    """Every case here prices cpus deliberately, so the price is required."""
    return Claim(
        holder_label=label,
        on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
        cpus=cpus,
        memory_mb=memory_mb,
        **extra,
    )


def measured_external_load(store: InMemoryCapacityStore, pool_id: str, cpus: float) -> None:
    """Set the load no lease accounts for, going around the protocol.

    There is no supported way to do this — external load is *measured* by a
    host and written into the pool record — and the awkwardness is correct:
    nothing in the ledger's own vocabulary can produce capacity that no release
    will ever free, which is exactly the property these cases are about.
    """
    pool = store._pools[pool_id]
    store._pools[pool_id] = pool.model_copy(update={"external_cpus": cpus})


def build() -> tuple[CapacityBoard, InMemoryCapacityStore]:
    store = InMemoryCapacityStore()
    board = CapacityBoard(
        store,
        settings=FOUR_CPUS,
        ceiling_source=RefusesToBeAsked(),
        clock=lambda: NOON,
    )
    board.refresh_ceiling(HOST_POOL_ID)
    return board, store


def share_for(audit: Any, lease_id: str) -> Any:
    found = [share for share in audit.shares if share.lease_id == lease_id]
    assert len(found) == 1, f"{lease_id} appears {len(found)} times in the audit"
    return found[0]


def assert_the_books_close(audit: Any, *, cap: float, asked: float) -> None:
    """The one invariant every refusal has to satisfy.

    ``1e-9`` on cpus, matching ``PoolStatus.reconciled``'s existing convention;
    the memory and slot dimensions are integers and are compared exactly
    wherever a case uses them.
    """
    assert sum(share.amount for share in audit.shares) == pytest.approx(
        audit.stated_total, abs=1e-9
    )
    assert audit.cap == pytest.approx(cap)
    assert audit.stated_total > audit.cap, "a refusal whose total fits the cap explains nothing"
    requested = [share for share in audit.shares if share.settlement is Settlement.REQUESTED]
    assert len(requested) == 1, "exactly one share is the refused claim's own ask"
    assert requested[0].amount == pytest.approx(asked)


# ---- AC4(a): the books close, in all three shapes -----------------------


class TestTheRefusalBalancesAgainstTheBooks:
    def test_holders_only(self) -> None:
        """A claim larger than the whole ceiling, on a board with holders.

        This is the only shape a holders-only refusal can take: where every
        charge on the pool is held by a lease, releasing all of them frees
        enough for anything that fits the ceiling, so such a claim waits rather
        than being refused. A claim that cannot fit an empty board never waits.
        """
        board, _ = build()
        holders = [board.reserve(claim(f"holder-{index}", cpus=1.0)) for index in range(2)]
        assert all(answer.granted for answer in holders)

        refused = board.reserve(claim("enormous", cpus=6.0, memory_mb=2048))

        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.denial_reason is DenialReason.EXCEEDS_CAPACITY
        assert refused.audit is not None
        assert refused.audit.pool_id == HOST_POOL_ID
        assert refused.audit.resource is CapacityResource.CPUS
        assert_the_books_close(refused.audit, cap=4.0, asked=6.0)
        for answer in holders:
            assert share_for(refused.audit, answer.lease_id).settlement is Settlement.RESERVED
            assert share_for(refused.audit, answer.lease_id).amount == pytest.approx(1.0)
        assert refused.audit.stated_total == pytest.approx(8.0)

    def test_external_load_only_on_a_board_with_no_holders(self) -> None:
        """The hardest one, and the reason ``Settlement`` needs a fourth value.

        Four cpus of measured load, zero leases, and a claim that fits the
        ceiling. Nothing holds the four and no release will ever free them, so
        the claim is refused now — and the audit cannot close unless the
        external load gets a line of its own.
        """
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 4.0)

        refused = board.reserve(claim("fits-the-ceiling", cpus=1.0))

        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.audit is not None
        assert_the_books_close(refused.audit, cap=4.0, asked=1.0)
        external = [
            share for share in refused.audit.shares if share.settlement is Settlement.EXTERNAL
        ]
        assert len(external) == 1
        assert external[0].amount == pytest.approx(4.0)
        assert refused.audit.stated_total == pytest.approx(5.0)
        assert board.status().held == (), "there was nothing holding it, and the audit says so"

    def test_holders_and_external_load_together(self) -> None:
        """Both kinds of charge in one audit. The holder cannot cover the
        shortfall on its own, which is what makes this a refusal rather than a
        wait."""
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 3.0)
        holder = board.reserve(claim("holder", cpus=0.5, memory_mb=512))
        assert holder.granted

        refused = board.reserve(claim("too-late", cpus=2.0, memory_mb=2048))

        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.audit is not None
        assert_the_books_close(refused.audit, cap=4.0, asked=2.0)
        assert share_for(refused.audit, holder.lease_id).amount == pytest.approx(0.5)
        assert share_for(refused.audit, holder.lease_id).settlement is Settlement.RESERVED
        assert refused.audit.stated_total == pytest.approx(5.5)

    def test_the_audit_names_the_cap_rather_than_only_what_is_left(self) -> None:
        """A refusal reporting only the free remainder is not auditable: the
        reader cannot check the arithmetic against anything."""
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 4.0)

        refused = board.reserve(claim("fits-the-ceiling", cpus=1.0))

        assert refused.audit is not None
        assert refused.audit.cap == pytest.approx(4.0)
        assert refused.audit.cap == pytest.approx(board.status().pools[0].ceiling_cpus)

    def test_the_rendered_string_names_every_holder_and_the_cap(self) -> None:
        """``render()`` is a formatting of the value, which is why it can be
        asserted at all: the value is the thing that was re-derived."""
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 3.0)
        board.reserve(claim("the-e2e-suite", cpus=0.5, memory_mb=512))

        refused = board.reserve(claim("too-late", cpus=2.0, memory_mb=2048))

        assert refused.audit is not None
        rendered = refused.audit.render()
        assert isinstance(rendered, str) and rendered.strip()
        assert "the-e2e-suite" in rendered, "the holder is not named"
        assert HOST_POOL_ID in rendered, "the pool whose books these are is not named"


# ---- AC4(b) and AC4(c): settlement -------------------------------------


class TestSettlingAHolderMovesTheAudit:
    """The audit is a value re-derived from the records.

    Re-derivation is exercised the way a caller would reach it: the same claim
    is offered again and the new refusal's audit is read. A frozen message
    cannot change; a re-derived value must.
    """

    @pytest.fixture
    def refused_with_a_holder(self) -> tuple[CapacityBoard, Any, Claim, Any]:
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 3.0)
        holder = board.reserve(claim("holder", cpus=1.0, memory_mb=1024))
        assert holder.granted
        asking = claim("too-late", cpus=3.0, memory_mb=3072)
        refused = board.reserve(asking)
        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.audit is not None
        assert refused.audit.stated_total == pytest.approx(7.0)
        assert share_for(refused.audit, holder.lease_id).settlement is Settlement.RESERVED
        return board, holder, asking, refused

    def test_settling_below_the_granted_figure_moves_the_share_and_the_total(
        self, refused_with_a_holder
    ) -> None:
        """AC4(b). 1.0 reserved becomes 0.25 settled, so the stated total drops
        by exactly 0.75."""
        board, holder, asking, refused = refused_with_a_holder

        board.settle(holder.lease_id, cpus=0.25, memory_mb=256)
        again = board.reserve(asking)

        assert again.outcome is ClaimOutcome.DENIED
        assert again.audit is not None
        share = share_for(again.audit, holder.lease_id)
        assert share.settlement is Settlement.SETTLED
        assert share.amount == pytest.approx(0.25)
        assert again.audit.stated_total == pytest.approx(
            refused.audit.stated_total - 0.75, abs=1e-9
        )
        assert_the_books_close(again.audit, cap=4.0, asked=3.0)

    def test_the_settled_holder_keeps_its_lease_and_hands_back_the_difference(
        self, refused_with_a_holder
    ) -> None:
        """Settling is not releasing. The lease stays ``HELD``; only the
        unspent difference goes back to the pool, and the cached total and the
        sum over the records still agree."""
        board, holder, _asking, _refused = refused_with_a_holder

        board.settle(holder.lease_id, cpus=0.25, memory_mb=256)

        held = {lease.lease_id: lease for lease in board.status().held}
        assert held[holder.lease_id].status is LeaseStatus.HELD
        assert held[holder.lease_id].settled_cpus == pytest.approx(0.25)
        pool = board.status().pools[0]
        assert pool.held_cpus == pytest.approx(0.25)
        assert pool.reconciled is True

    def test_zero_is_a_settled_figure_and_not_a_lease_that_never_settled(
        self, refused_with_a_holder
    ) -> None:
        """AC4(c). The holder cut before it spent anything.

        ``if change.settled_cpus:`` is falsey on ``0.0``, so an implementation
        guarding that way writes nothing and the share reads ``RESERVED`` at
        the granted figure — the one case where the books silently disagree
        with the machine.
        """
        board, holder, asking, _refused = refused_with_a_holder

        board.settle(holder.lease_id, cpus=0.0, memory_mb=0)
        again = board.reserve(asking)

        assert again.outcome is ClaimOutcome.DENIED
        assert again.audit is not None
        share = share_for(again.audit, holder.lease_id)
        assert share.settlement is Settlement.SETTLED
        assert share.settlement is not Settlement.RESERVED
        assert share.amount == pytest.approx(0.0)
        assert again.audit.stated_total == pytest.approx(6.0)
        assert_the_books_close(again.audit, cap=4.0, asked=3.0)

    def test_a_lease_that_was_never_settled_reads_as_reserved_rather_than_as_zero(
        self, refused_with_a_holder
    ) -> None:
        """The other branch of the case above, and the reason ``settled_*`` is
        nullable: "not settled yet" and "settled at nothing" are different
        facts about the machine."""
        _board, holder, _asking, refused = refused_with_a_holder

        share = share_for(refused.audit, holder.lease_id)

        assert share.settlement is Settlement.RESERVED
        assert share.amount == pytest.approx(1.0)


class TestWhatCarriesAnAuditAndWhatDoesNot:
    def test_every_refusal_for_want_of_room_carries_one(self) -> None:
        board, store = build()
        measured_external_load(store, HOST_POOL_ID, 4.0)

        for label in ("first", "second"):
            refused = board.reserve(claim(label, cpus=1.0))
            assert refused.outcome is ClaimOutcome.DENIED
            assert refused.audit is not None

    def test_a_grant_carries_none(self) -> None:
        board, _ = build()

        assert board.reserve(claim("fits", cpus=1.0)).audit is None

    def test_an_unmeasured_ceiling_carries_none_because_there_are_no_books_to_show(
        self,
    ) -> None:
        """"Nobody has measured this machine" is not "the machine is full".
        An audit against a ceiling of zero would read as a full machine, which
        is the one confusion this package forbids everywhere."""
        unmeasured = CapacityBoard(InMemoryCapacityStore(), settings=FOUR_CPUS)

        refused = unmeasured.reserve(claim("anything", cpus=0.1, memory_mb=1))

        assert refused.denial_reason is DenialReason.CEILING_UNKNOWN
        assert refused.audit is None


# ---- the shapes an audit that is only ever about cpus still passes ------
#
# Every board above is built so cpus is the only short dimension, which is
# what makes the arithmetic checkable by hand — and also what lets an
# implementation that hard-codes ``CapacityResource.CPUS``, reads
# ``lease.cpus``, and credits the pool twice on the way out pass the whole
# file. Four cases that part those implementations from a correct one.

#: Four gibibytes, and cpus deliberately wide: the mirror of ``FOUR_CPUS``,
#: so the one dimension that can fall short here is memory.
FOUR_GIBIBYTES = CapacitySettings(
    ceiling_cpus=64.0,
    ceiling_memory_mb=4096,
    max_leases=10,
    domains=(DomainSpec(HOST_POOL_ID, FifoQueue(counter_pool_id=HOST_POOL_ID)),),
)


class TestTheBooksCloseOnTheDimensionThatIsActuallyShort:
    def test_a_memory_refusal_is_audited_in_mebibytes_against_the_memory_ceiling(
        self,
    ) -> None:
        """``CapacityAudit`` carries the resource it is about, and nothing
        above ever reads anything but ``CPUS`` out of it. An audit reporting
        cpu figures for a refusal that was about memory is worse than no
        audit: the reader checks the arithmetic, finds it closes, and
        concludes the machine is short of something it has plenty of.

        Memory is an integer dimension, so the sum is asserted exactly rather
        than within ``1e-9``.
        """
        store = InMemoryCapacityStore()
        board = CapacityBoard(
            store,
            settings=FOUR_GIBIBYTES,
            ceiling_source=RefusesToBeAsked(),
            clock=lambda: NOON,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        holder = board.reserve(claim("holder", cpus=0.1, memory_mb=2048))
        assert holder.granted

        refused = board.reserve(claim("enormous", cpus=0.1, memory_mb=8192))

        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.audit is not None
        assert refused.audit.resource is CapacityResource.MEMORY_MB, (
            "a refusal about memory was audited against the cpu books"
        )
        assert refused.audit.cap == 4096
        assert sum(share.amount for share in refused.audit.shares) == refused.audit.stated_total
        assert refused.audit.stated_total == 2048 + 8192
        assert share_for(refused.audit, holder.lease_id).amount == 2048
        requested = [
            share for share in refused.audit.shares if share.settlement is Settlement.REQUESTED
        ]
        assert [share.amount for share in requested] == [8192]

    def test_a_holder_granted_less_than_it_asked_is_audited_for_its_grant(self) -> None:
        """A share is what the pool is charged, so a share is what the audit
        has to show. Every holder above was granted the whole of its ask, so
        ``lease.cpus`` and the charge are the same number and an audit reading
        the wrong one is invisible. Under ``EvenShare`` they differ by half.
        """
        store = InMemoryCapacityStore()
        board = CapacityBoard(
            store,
            settings=CapacitySettings(
                ceiling_cpus=4.0,
                ceiling_memory_mb=40_960,
                max_leases=10,
                domains=(DomainSpec(HOST_POOL_ID, EvenShare(participants=4)),),
            ),
            ceiling_source=RefusesToBeAsked(),
            clock=lambda: NOON,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        #: Each asks two cpus and is granted one — four of four shares.
        cohort = [board.reserve(claim(f"sharer-{index}", cpus=2.0)) for index in range(4)]
        assert all(answer.granted for answer in cohort)

        refused = board.reserve(claim("floored", cpus=2.0, minimum_cpus=2.0))

        assert refused.outcome is ClaimOutcome.DENIED
        assert refused.audit is not None
        for answer in cohort:
            share = share_for(refused.audit, answer.lease_id)
            assert share.amount == pytest.approx(1.0), (
                "the audit charged the holder its ask rather than its share"
            )
        assert refused.audit.stated_total == pytest.approx(6.0)
        assert_the_books_close(refused.audit, cap=4.0, asked=2.0)
        assert board.status().pools[0].held_cpus == pytest.approx(4.0)

    def test_each_share_names_its_holder_in_the_value_and_not_only_in_the_string(
        self,
    ) -> None:
        """``HolderShare(lease_id, holder_label, amount, settlement)`` — the
        label is a field of the value. The case above asserts it through
        ``render()``, which a share carrying an empty label and a holder named
        only in the formatting would satisfy.
        """
        board, _ = build()
        holder = board.reserve(claim("the-e2e-suite", cpus=1.0))
        assert holder.granted

        refused = board.reserve(claim("enormous", cpus=6.0))

        assert refused.audit is not None
        assert share_for(refused.audit, holder.lease_id).holder_label == "the-e2e-suite"
        for share in refused.audit.shares:
            assert share.holder_label.strip(), "a share with nobody's name on it"


class TestSettlingDoesNotCreditThePoolTwice:
    """Give-back is the one arithmetic in the package that runs in the
    opposite direction, and every case above does it exactly once.

    An implementation that credits ``granted - settled`` — the obvious
    reading, and the one a reviewer nods at — is correct on the first
    settlement of a lease and wrong on every one after it, and wrong again
    when the lease is finally released. Both leave the pool holding capacity
    that nothing is using, which the ledger then refuses to hand out.

    Two holders throughout, and the assertion is on the figure that should be
    left rather than on zero, so a store clamping a negative total cannot hide
    the double credit.
    """

    @pytest.fixture
    def two_holders(self) -> tuple[CapacityBoard, Any, Any]:
        board, _ = build()
        first = board.reserve(claim("first", cpus=1.0, memory_mb=1024))
        second = board.reserve(claim("second", cpus=1.0, memory_mb=1024))
        assert first.granted and second.granted
        assert board.status().pools[0].held_cpus == pytest.approx(2.0)
        return board, first, second

    def test_settling_twice_hands_back_each_difference_once(self, two_holders) -> None:
        """1.0 reserved, settled at 0.75, then re-settled at 0.25. The pool
        has given back 0.75 in total, not 1.0 and not 1.5."""
        board, first, _second = two_holders

        board.settle(first.lease_id, cpus=0.75, memory_mb=768)
        board.settle(first.lease_id, cpus=0.25, memory_mb=256)

        pool = board.status().pools[0]
        assert pool.held_cpus == pytest.approx(1.25), "the difference was credited twice"
        assert pool.held_memory_mb == 1280
        assert pool.reconciled is True
        held = {lease.lease_id: lease for lease in board.status().held}
        assert held[first.lease_id].settled_cpus == pytest.approx(0.25)

    def test_settling_upward_is_either_refused_or_accounted_for(
        self, two_holders
    ) -> None:
        """The other direction, and the one nothing in the criteria describes.

        A give-back clamped at zero — the correct guard against crediting a
        negative — makes a second settlement *above* the first a no-op on the
        pool while the lease record moves. The cached total and the sum over
        the records then disagree, which is the one thing
        ``PoolStatus.reconciled`` exists to catch, and the next claimant is
        refused capacity the machine is not using.

        Refusing an upward settlement outright is a perfectly good answer —
        a holder does not un-spend what it spent — so what is pinned is the
        disjunction, not the figure: the books stay reconciled either way.
        An implementation that writes the record and keeps the credit cannot
        satisfy it in either branch.
        """
        board, first, _second = two_holders
        board.settle(first.lease_id, cpus=0.25, memory_mb=256)
        held = {lease.lease_id: lease for lease in board.status().held}
        assert held[first.lease_id].settled_cpus == pytest.approx(0.25)

        try:
            accepted = board.settle(first.lease_id, cpus=0.75, memory_mb=768)
        except ValueError:
            accepted = False

        pool = board.status().pools[0]
        held = {lease.lease_id: lease for lease in board.status().held}
        settled = held[first.lease_id].settled_cpus
        if not accepted:
            assert settled == pytest.approx(0.25), (
                "the settlement was reported as refused and written anyway"
            )
        else:
            assert settled == pytest.approx(0.75)
        assert pool.reconciled is True, (
            "the cached pool total and the sum over the lease records disagree"
        )
        assert pool.held_cpus == pytest.approx(
            sum(
                lease.settled_cpus if lease.settled_cpus is not None else lease.cpus
                for lease in board.status().held
            )
        )

    def test_releasing_a_settled_lease_hands_back_only_what_it_still_held(
        self, two_holders
    ) -> None:
        """The settlement already returned 0.75 of the cpu. Releasing the
        lease returns the remaining 0.25 — not the granted 1.0 again, which
        would leave the pool reporting less than the other holder is using
        and hand the difference out twice.
        """
        board, first, _second = two_holders
        board.settle(first.lease_id, cpus=0.25, memory_mb=256)
        assert board.status().pools[0].held_cpus == pytest.approx(1.25)

        assert board.release(first.lease_id).released

        pool = board.status().pools[0]
        assert pool.held_cpus == pytest.approx(1.0), (
            "the second holder's cpu went back to the pool with the first holder's"
        )
        assert pool.held_memory_mb == 1024
        assert pool.reconciled is True
        assert [lease.holder_label for lease in board.status().held] == ["second"]
