"""The storage seam: every mutation is one conditional statement.

loregarden's correctness does not come from its logic — it comes from one
statement. There is no SQLite statement that both sums a ledger and inserts
conditionally on that sum, so ``SELECT SUM`` then ``INSERT`` double-books with
two processes on one file: measured in this repository at **70 of 80**
increments lost, with no exception and no retry, while the same work as a
single guarded ``UPDATE`` got 80 of 80.

So this protocol publishes the conditional update itself. It offers no
``load_pool``/``save_pool`` pair and no ``atomic()``: a store method never
returns a value the caller writes back.

``atomic()`` was removed rather than specified more tightly. Its contract could
not be expressed in types, its SQL implementation would have under-delivered
isolation silently, and the rollback-shaped conformance case proposed for it
passes while the defect is live. What replaces it is a single multi-pool
:meth:`CapacityLedgerStore.claim_capacity` call plus one invariant: **pool
totals are a reconcilable cache and lease records are the truth.**
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lore_eden.capacity.records import (
    CapacityProbe,
    Ceiling,
    LeaseRecord,
    LeaseStatus,
    PoolRecord,
    StatusChange,
    UnreadableLease,
)


class LedgerUnavailable(Exception):
    """The backing store could not be reached, or a record could not be read.

    The one exception every store raises for that, and it lives here in the
    store seam rather than in the engine. An unreadable record carries
    :class:`~lore_eden.capacity.records.UnreadableLease` — never ``None``,
    because ``None`` reads as "no such lease" and the board then grants the
    same capacity twice.
    """

    def __init__(
        self,
        message: str,
        *,
        ledger_name: str = "",
        unreadable: UnreadableLease | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.ledger_name = ledger_name
        self.unreadable = unreadable


@dataclass(frozen=True)
class PoolCharge:
    """What one claim costs one pool."""

    pool_id: str
    cpus: float = 0.0
    memory_mb: int = 0
    count: int = 1
    #: Whether the pool's measured external load counts against the ceiling
    #: for this charge.
    load_gate: bool = False


@dataclass(frozen=True)
class ClaimResult:
    """The whole answer to a booking attempt.

    ``False`` means *either* "lost the race" *or* "does not fit", as far as the
    store can tell. The board resolves which by re-reading the numbers, never
    by inspecting the revision counter — that counter moves for reasons which
    have nothing to do with whether this claim fits.
    """

    booked: bool

    def __bool__(self) -> bool:
        return self.booked


@dataclass(frozen=True)
class LeaseScan:
    """Every record, with the ones that could not be parsed reported beside them."""

    records: tuple[LeaseRecord, ...] = ()
    unreadable: tuple[UnreadableLease, ...] = ()


def names_a_pool_twice(charges: Sequence[PoolCharge]) -> bool:
    """Whether one call charges a single pool more than once.

    Refused, and refused by every implementation, because the SQL stores cannot
    do it: each pool is booked by one ``UPDATE`` guarded on the revision the
    previous one moved, so a second charge against the same pool can never be
    satisfied. Checking the charges against one read of the total and then
    applying all of them is the version that *looks* like it works — it booked
    2.0 cpus against a ceiling of 1.0 and reported success, a double-book
    inside one call with no concurrency anywhere near it.

    So the two answers to "can one call charge one pool twice" are "no" and
    "silently over-book", and a conformance suite exists to stop the same call
    having two answers on two hosts.
    """
    seen = set()
    for charge in charges:
        if charge.pool_id in seen:
            return True
        seen.add(charge.pool_id)
    return False


@runtime_checkable
class CapacityLedgerStore(Protocol):
    """Storage for one board. Implemented three times here, and once per host."""

    def get_pools(self, pool_ids: Sequence[str]) -> Mapping[str, PoolRecord]:
        """Every named pool, created at zero if never seen. One call, so a
        store can answer from one statement."""

    def get_lease(self, lease_id: str) -> LeaseRecord | None:
        """``None`` means no such lease. One that cannot be parsed raises
        :class:`LedgerUnavailable` and must never be ``None``."""

    def leases(
        self, *, statuses: Sequence[LeaseStatus] = (), pool_id: str = ""
    ) -> Sequence[LeaseRecord]:
        """Ordered by the stored ``position``, never by row order."""

    def scan_leases(self) -> LeaseScan: ...

    def claim_capacity(
        self, charges: Sequence[PoolCharge], *, expected_revisions: Mapping[str, int]
    ) -> ClaimResult:
        """Book every charge or none of them, in one conditional statement."""

    def return_capacity(self, charges: Sequence[PoolCharge]) -> None:
        """Hand capacity back, clamped at zero."""

    def take_position(self, pool_id: str) -> int:
        """Take the next place in line: an atomic increment, not a
        compare-and-set on a value read first. The compare-and-set version was
        correct but not live — it exhausted its retries at eight-way arrival and
        raised, turning contention into a crashed reservation."""

    def claim_lease_status(
        self,
        lease_id: str,
        *,
        expected_status: LeaseStatus,
        expected_record_version: int,
        change: StatusChange,
    ) -> bool:
        """Apply ``change`` only if the record still reads as expected."""

    def put_lease(self, lease: LeaseRecord) -> LeaseRecord:
        """Write the record whole, bumping ``record_version``."""

    def set_ceiling(self, pool_id: str, ceiling: Ceiling) -> None: ...

    def recompute_pool_totals(self, pool_id: str) -> None:
        """Repair the cache from the truth: the sum over the lease records."""


@runtime_checkable
class CeilingSource(Protocol):
    """How big this machine is. The only thing allowed to spawn a process."""

    def probe(self) -> CapacityProbe: ...


@runtime_checkable
class PassRule(Protocol):
    """Whether a claim may be served ahead of the head of the line."""

    def may_pass(self, *, head: LeaseRecord, claim: LeaseRecord, pool: PoolRecord) -> bool: ...


class StrictHeadOfLine:
    """The default: nobody passes.

    General backfill past a blocked head is a separate feature the source
    project recorded and explicitly did not build.
    """

    def may_pass(self, *, head: LeaseRecord, claim: LeaseRecord, pool: PoolRecord) -> bool:
        return False
