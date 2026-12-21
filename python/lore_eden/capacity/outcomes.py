"""What the board hands back. Values only: no store and no clock.

``granted``, ``may_start`` and ``metered`` are three different questions, and a
caller that reads only the first gets the conservative answer. Proceeding on an
unmetered machine takes saying so twice — once on the claim, once by reading
``may_start``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from lore_eden.capacity.records import (
    Calibration,
    CapacityResource,
    CeilingOrigin,
    ClaimOutcome,
    DenialReason,
    EndReason,
    LeaseRecord,
    LimitKind,
    OrderGuarantee,
    Settlement,
    UnreadableLease,
    WaitBasis,
    origin_of_resource,
)
from lore_eden.supervision import Liveness


@dataclass(frozen=True)
class Shortfall:
    """Which dimension fell short, and by how much."""

    pool_id: str
    resource: CapacityResource
    needed: float
    free: float


@dataclass(frozen=True)
class WaitWarrant:
    """Why a wait can end: the leases whose release would cover the shortfall.

    An argument, not a reservation on those leases. It is a snapshot, re-derived
    on every pass, and it says *progress is possible* rather than *these leases
    are yours next*. Between it being built and the claimant's next poll the
    named holders may have gone and others arrived.

    Every id is a lease that was ``OCCUPYING`` when this was built. A waiting
    lease holds no capacity, so releasing it frees nothing and it can never be
    the reason anybody waits — and measured external load can never appear here
    at all, because no lease holds it and no release frees it.
    """

    lease_ids: tuple[str, ...]
    resource: CapacityResource
    #: What releasing every named lease would free, on the pool that is short.
    covers: float
    pool_id: str = ""


@dataclass(frozen=True)
class HolderShare:
    """One line of a pool's books: who is charged what, and on what footing."""

    lease_id: str
    holder_label: str
    amount: float
    settlement: Settlement


@dataclass(frozen=True)
class CapacityAudit:
    """A refusal stated as arithmetic the reader can check.

    The shares sum to ``stated_total``, which exceeds ``cap``: that is the
    refusal, in full, against the books it was decided from. Exactly one share
    is the refused claim's own ask, so the reader can see what was asked beside
    what was already committed.

    **A value re-derived from the records, never a frozen message.** ``render()``
    is a formatting of this value; the value is the thing that was derived. A
    refusal carrying a rendered string cannot report a holder's settled figure
    once it becomes known, which is the whole reason settling exists.
    """

    pool_id: str
    resource: CapacityResource
    cap: float
    shares: tuple[HolderShare, ...]
    stated_total: float

    def render(self) -> str:
        """The same arithmetic as one line of prose."""
        unit = _UNITS[self.resource]
        lines = "; ".join(
            f"{share.holder_label} {_amount(share.amount)}{unit} ({share.settlement.value})"
            for share in self.shares
        )
        return (
            f"{self.pool_id} is capped at {_amount(self.cap)}{unit} and the books "
            f"state {_amount(self.stated_total)}{unit}: {lines}"
        )


@dataclass(frozen=True)
class Reservation:
    outcome: ClaimOutcome
    lease_id: str = ""
    #: Non-zero **only** under ``OrderGuarantee.FIFO``. Under any other order
    #: the number would be a place in a line that does not decide anything.
    position: int = 0
    poll_after_seconds: int = 0
    #: ``None`` means unknown. ``0`` would read as "soon", which is the one
    #: answer a caller cannot act on correctly. A polling hint, never the
    #: reason a claim waits — that is ``warrant``.
    estimated_wait_seconds: float | None = None
    expires_at: datetime | None = None
    denial_reason: DenialReason | None = None
    shortfalls: tuple[Shortfall, ...] = ()
    #: What the domain promises about order, and why whenever it is not FIFO.
    order: OrderGuarantee = OrderGuarantee.FIFO
    order_reason: str = ""
    #: Set on every ``QUEUED`` answer and on nothing else.
    warrant: WaitWarrant | None = None
    #: Set on every refusal for want of room.
    audit: CapacityAudit | None = None
    ledger_name: str = ""
    ledger_error: str = ""
    message: str = ""

    @property
    def granted(self) -> bool:
        return self.outcome is ClaimOutcome.GRANTED

    @property
    def may_start(self) -> bool:
        return self.outcome in (ClaimOutcome.GRANTED, ClaimOutcome.UNMETERED)

    @property
    def metered(self) -> bool:
        return self.outcome is not ClaimOutcome.UNMETERED


@dataclass(frozen=True)
class ReleaseResult:
    released: bool
    promoted: tuple[str, ...] = ()
    missing: bool = False
    unusable: bool = False
    ledger_name: str = ""
    ledger_error: str = ""


@dataclass(frozen=True)
class RenewResult:
    renewed: bool
    expires_at: datetime | None = None
    missing: bool = False
    unusable: bool = False
    ledger_name: str = ""
    ledger_error: str = ""


@dataclass(frozen=True)
class ReclaimedLease:
    lease_id: str
    holder_label: str
    holder_pid: int | None
    #: Reported, not policed. The ledger meters; it does not stop anything.
    #: Three-valued, and ``UNKNOWN`` with no prober injected: a board that
    #: reported "confirmed gone" from a probe nobody supplied would be making
    #: a claim it cannot back.
    holder_liveness: Liveness
    compose_project: str
    end_reason: EndReason


@dataclass(frozen=True)
class ReclaimResult:
    reclaimed: tuple[ReclaimedLease, ...] = ()
    promoted: tuple[str, ...] = ()
    unusable: bool = False
    ledger_name: str = ""
    ledger_error: str = ""


@dataclass(frozen=True)
class WaitEstimate:
    """How long until something starts, and what that number is worth.

    Two fields, never one. ``seconds`` alone cannot tell a forecast from an
    upper bound, nor an absence from an idle line, and a consumer that sleeps
    on the wrong reading of either wakes at the wrong time. ``None`` is an
    admitted absence and is never spelled ``0.0``: zero is reserved to
    :attr:`~lore_eden.capacity.records.WaitBasis.EMPTY_LINE`, where there is
    genuinely nothing to wait for.

    No ratio, no percentage, no pre-divided figure anywhere on it — see
    :class:`QueueStatus`.
    """

    seconds: float | None
    basis: WaitBasis


@dataclass(frozen=True)
class QueuePlace:
    """One waiting claim's place in its line, and when it is expected to start.

    ``place`` is a **1-based rank within this queue**, not
    :attr:`~lore_eden.capacity.records.LeaseRecord.position`, which is an
    arrival ticket from a counter that never resets: a line of three can be
    stored at 5, 7 and 9 and still read as 1, 2 and 3. ``0`` means this line
    decides nothing — the same house rule ``Reservation.position`` already
    follows — and then ``wait`` is absent with basis ``RACE_ORDER``.
    """

    lease_id: str
    place: int = field(
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    "not a threshold and not measured: it is a rank counted off "
                    "the line this claim is standing in, 1 for its head. Ported "
                    "from loregarden, never measured here — there is nothing to "
                    "measure, and 0 is the declared sentinel for a line whose "
                    "order decides nothing"
                ),
                sample="none taken; derived per status call from the stored line",
                guards=(
                    "a caller handed the arrival ticket instead and told it is "
                    "fifth in a line of two, because the counter behind the "
                    "ticket never resets"
                ),
            )
        }
    )
    wait: WaitEstimate = WaitEstimate(None, WaitBasis.NO_HISTORY)


@dataclass(frozen=True)
class QueueStatus:
    """One line, keyed by the counter pool that hands out its places.

    Keyed by **counter pool**, not by pool: a claim naming ``host`` and
    ``docker`` takes one place from one counter, and two domains may share a
    counter or hold their own. Grouping has to happen before ranking, or two
    counters' independent arrival tickets interleave into one false line.

    ``depth`` is a count. Nothing on this type, on :class:`QueuePlace` or on
    :class:`WaitEstimate` is a share of a ceiling: a consumer handed ``0.5``
    cannot recover "two of four", cannot render either number, and cannot tell
    a half-full board of four from a half-full board of forty.

    ``clear`` and :attr:`QueuePlace.wait` are different numbers, related by a
    checkable identity rather than by a comment — **the line clears when its
    last waiter starts** — so ``clear.seconds`` is the maximum of the
    per-claim waits and ``clear.basis`` the weakest among them. A line holding
    one member it cannot predict reports no clear time at all, because the
    maximum over the numbers that happen to be there is the moment its
    *second to last* member starts.
    """

    counter_pool_id: str
    depth: int = field(
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    "not a threshold and not measured: it is a count of the "
                    "claims waiting on this counter right now. Ported from "
                    "loregarden, never measured here — a count of observed "
                    "state has nothing to calibrate against"
                ),
                sample="none taken; counted per status call over the lease records",
                guards=(
                    "a pre-divided figure in its place — a queue reported as a "
                    "fraction of a ceiling, from which neither of the two "
                    "numbers behind it can be recovered"
                ),
            )
        }
    )
    order: OrderGuarantee = OrderGuarantee.FIFO
    order_reason: str = ""
    clear: WaitEstimate = WaitEstimate(None, WaitBasis.NO_HISTORY)
    places: tuple[QueuePlace, ...] = ()


@dataclass(frozen=True)
class PoolStatus:
    """The stored cache beside the sum over the records, so a leak is visible."""

    pool_id: str
    held_cpus: float
    held_memory_mb: int
    held_count: int
    lease_cpus: float
    lease_memory_mb: int
    lease_count: int
    ceiling_cpus: float
    ceiling_memory_mb: int
    ceiling_leases: int
    ceiling_source: CeilingOrigin
    #: Slots taken right now, beside ``ceiling_leases`` and never divided by
    #: it. Summed over the lease records rather than read off the cached
    #: ``held_count``: a cache that has leaked must not be what a caller is
    #: told is in use.
    slots_in_use: int = field(
        default=0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    "not a threshold and not measured: it is a count of the "
                    "slots this pool's records occupy. Ported from loregarden, "
                    "never measured here — a count of observed state has "
                    "nothing to calibrate against"
                ),
                sample="none taken; summed per status call over the lease records",
                guards=(
                    "a caller handed a utilisation fraction instead, which "
                    "cannot be rendered as either number and reads the same on "
                    "a board of four slots and a board of forty"
                ),
            )
        },
    )

    def origin_of(self, resource: CapacityResource) -> CeilingOrigin:
        """Where this dimension's ceiling number came from.

        The same rule :meth:`~lore_eden.capacity.records.Ceiling.origin_of`
        answers, read off the reported value: a probed one-cpu machine and a
        board capped at one slot by configuration are told apart here.
        """
        return origin_of_resource(self.ceiling_source, resource)

    @property
    def discrepancy_cpus(self) -> float:
        return self.held_cpus - self.lease_cpus

    @property
    def discrepancy_memory_mb(self) -> int:
        return self.held_memory_mb - self.lease_memory_mb

    @property
    def discrepancy_count(self) -> int:
        return self.held_count - self.lease_count

    @property
    def reconciled(self) -> bool:
        return (
            abs(self.discrepancy_cpus) < 1e-9
            and self.discrepancy_memory_mb == 0
            and self.discrepancy_count == 0
        )


@dataclass(frozen=True)
class BoardStatus:
    """What the board says about the machine — or that it could not say.

    ``unreadable`` and ``unusable`` are different answers and must stay so: a
    bad record is a repairable fact about a board that was read, while
    ``unusable`` means the board was not read at all, and the four collection
    fields below are then empty for want of an answer rather than because the
    machine is idle.
    """

    pools: tuple[PoolStatus, ...] = ()
    held: tuple[LeaseRecord, ...] = ()
    waiting: tuple[LeaseRecord, ...] = ()
    #: One entry per counter pool with at least one waiting claim, in an order
    #: the board decides rather than the order the store scanned in. A counter
    #: with nothing waiting gets no zero-depth placeholder: an empty line is
    #: read off ``queues == ()`` and off ``clear``.
    queues: tuple[QueueStatus, ...] = ()
    unreadable: tuple[UnreadableLease, ...] = ()
    #: When the whole machine's lines have drained: the latest of them, since
    #: a board reporting the nearest tells a caller it is free at a moment one
    #: of its lines is still being served. ``EMPTY_LINE`` with ``0.0`` exactly
    #: when there is no line at all — and **never** on an ``unusable`` board,
    #: whose default here is an admitted absence: empty for want of an answer
    #: is not the same answer as an idle machine.
    clear: WaitEstimate = WaitEstimate(None, WaitBasis.NO_HISTORY)
    #: The same triple ReleaseResult/RenewResult/ReclaimResult carry.
    unusable: bool = False
    ledger_name: str = ""
    ledger_error: str = ""


#: How each dimension reads in a rendered audit.
_UNITS = {
    CapacityResource.CPUS: " cpus",
    CapacityResource.MEMORY_MB: " MB",
    CapacityResource.SLOTS: " slots",
}


def _amount(value: float) -> str:
    """A figure a reader can check against the one beside it.

    Trailing zeroes trimmed rather than a fixed precision: a memory audit in
    mebibytes reads as ``2048``, and a milli-cpu share has to survive as
    ``0.001`` rather than rounding to ``0.00``.
    """
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"
