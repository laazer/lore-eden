"""A ledger in one process's memory. The default for a host with no database.

Lease records are kept as the **JSON text** a durable store would hold, not as
objects, so the in-memory parameter of the conformance suite exercises the same
parse path as the others — including the unreadable-record case, which a dict
of already-built objects could not reach.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence

from lore_eden.capacity.protocols import (
    ClaimResult,
    LeaseScan,
    LedgerUnavailable,
    PoolCharge,
    names_a_pool_twice,
)
from lore_eden.capacity.records import (
    OCCUPYING,
    Ceiling,
    LeaseRecord,
    LeaseStatus,
    PoolRecord,
    StatusChange,
    UnreadableLease,
    charged_cpus,
    charged_memory_mb,
)


class InMemoryCapacityStore:
    """Every mutation under one re-entrant lock, which is this backend's
    equivalent of the guarded UPDATE the SQL stores issue."""

    def __init__(self) -> None:
        self.raw_leases: dict[str, str] = {}
        self._pools: dict[str, PoolRecord] = {}
        self._guard = threading.RLock()

    # -- reads -----------------------------------------------------------

    def get_pools(self, pool_ids: Sequence[str]) -> Mapping[str, PoolRecord]:
        with self._guard:
            return {pool_id: self._pool(pool_id).model_copy() for pool_id in pool_ids}

    def get_lease(self, lease_id: str) -> LeaseRecord | None:
        with self._guard:
            raw = self.raw_leases.get(lease_id)
        if raw is None:
            return None
        try:
            return LeaseRecord.model_validate_json(raw)
        except ValueError as exc:
            raise LedgerUnavailable(
                f"lease record {lease_id} could not be read",
                unreadable=UnreadableLease(path=f"memory:{lease_id}", error=str(exc)),
            ) from exc

    def leases(
        self, *, statuses: Sequence[LeaseStatus] = (), pool_id: str = ""
    ) -> Sequence[LeaseRecord]:
        found = [
            record
            for record in self.scan_leases().records
            if (not statuses or record.status in statuses)
            and (not pool_id or pool_id in record.pool_ids)
        ]
        return tuple(sorted(found, key=lambda record: (record.position, record.lease_id)))

    def scan_leases(self) -> LeaseScan:
        with self._guard:
            items = list(self.raw_leases.items())
        records: list[LeaseRecord] = []
        unreadable: list[UnreadableLease] = []
        for lease_id, raw in sorted(items):
            try:
                records.append(LeaseRecord.model_validate_json(raw))
            except ValueError as exc:
                unreadable.append(
                    UnreadableLease(path=f"memory:{lease_id}", error=str(exc))
                )
        return LeaseScan(records=tuple(records), unreadable=tuple(unreadable))

    # -- mutations -------------------------------------------------------

    def claim_capacity(
        self, charges: Sequence[PoolCharge], *, expected_revisions: Mapping[str, int]
    ) -> ClaimResult:
        if names_a_pool_twice(charges):
            return ClaimResult(booked=False)
        with self._guard:
            for charge in charges:
                pool = self._pool(charge.pool_id)
                if pool.revision != expected_revisions[charge.pool_id]:
                    return ClaimResult(booked=False)
                if not _fits(pool, charge):
                    return ClaimResult(booked=False)
            # Every charge or none: nothing is applied until all of them pass.
            for charge in charges:
                pool = self._pool(charge.pool_id)
                self._pools[charge.pool_id] = pool.model_copy(
                    update={
                        "held_cpus": pool.held_cpus + charge.cpus,
                        "held_memory_mb": pool.held_memory_mb + charge.memory_mb,
                        "held_count": pool.held_count + charge.count,
                        "revision": pool.revision + 1,
                    }
                )
            return ClaimResult(booked=True)

    def return_capacity(self, charges: Sequence[PoolCharge]) -> None:
        with self._guard:
            for charge in charges:
                pool = self._pool(charge.pool_id)
                # Clamped at zero: a double release must not drive the totals
                # negative and hand out capacity that does not exist.
                self._pools[charge.pool_id] = pool.model_copy(
                    update={
                        "held_cpus": max(pool.held_cpus - charge.cpus, 0.0),
                        "held_memory_mb": max(pool.held_memory_mb - charge.memory_mb, 0),
                        "held_count": max(pool.held_count - charge.count, 0),
                        "revision": pool.revision + 1,
                    }
                )

    def take_position(self, pool_id: str) -> int:
        with self._guard:
            pool = self._pool(pool_id)
            place = pool.next_position
            self._pools[pool_id] = pool.model_copy(update={"next_position": place + 1})
            return place

    def claim_lease_status(
        self,
        lease_id: str,
        *,
        expected_status: LeaseStatus,
        expected_record_version: int,
        change: StatusChange,
    ) -> bool:
        with self._guard:
            raw = self.raw_leases.get(lease_id)
            if raw is None:
                return False
            try:
                record = LeaseRecord.model_validate_json(raw)
            except ValueError as exc:
                raise LedgerUnavailable(
                    f"lease record {lease_id} could not be read",
                    unreadable=UnreadableLease(path=f"memory:{lease_id}", error=str(exc)),
                ) from exc
            if record.status is not expected_status:
                return False
            if record.record_version != expected_record_version:
                return False
            self.raw_leases[lease_id] = _applied(record, change).model_dump_json()
            return True

    def put_lease(self, lease: LeaseRecord) -> LeaseRecord:
        with self._guard:
            previous = self.raw_leases.get(lease.lease_id)
            version = 1
            if previous is not None:
                try:
                    version = LeaseRecord.model_validate_json(previous).record_version + 1
                except ValueError:
                    version = lease.record_version + 1
            stored = lease.model_copy(update={"record_version": version})
            self.raw_leases[lease.lease_id] = stored.model_dump_json()
            return stored

    def set_ceiling(self, pool_id: str, ceiling: Ceiling) -> None:
        with self._guard:
            pool = self._pool(pool_id)
            self._pools[pool_id] = pool.model_copy(
                update={
                    "ceiling_cpus": ceiling.cpus,
                    "ceiling_memory_mb": ceiling.memory_mb,
                    "ceiling_leases": ceiling.leases,
                    "ceiling_source": ceiling.source,
                    "probed_at": ceiling.probed_at,
                    "probe_error": ceiling.error,
                    "revision": pool.revision + 1,
                }
            )

    def recompute_pool_totals(self, pool_id: str) -> None:
        with self._guard:
            pool = self._pool(pool_id)
            totals = totals_over_leases(self.scan_leases().records, pool_id)
            self._pools[pool_id] = pool.model_copy(
                update={
                    "held_cpus": totals[0],
                    "held_memory_mb": totals[1],
                    "held_count": totals[2],
                    "revision": pool.revision + 1,
                }
            )

    # -- internals -------------------------------------------------------

    def _pool(self, pool_id: str) -> PoolRecord:
        if pool_id not in self._pools:
            self._pools[pool_id] = PoolRecord(pool_id=pool_id)
        return self._pools[pool_id]


def totals_over_leases(
    records: Sequence[LeaseRecord], pool_id: str
) -> tuple[float, int, int]:
    """The truth the cached pool totals are reconciled against."""
    cpus = 0.0
    memory_mb = 0
    count = 0
    for record in records:
        if record.status not in OCCUPYING or pool_id not in record.pool_ids:
            continue
        # The same clamp the board charges with, over the same ladder
        # (`charged_cpus`: settled, else granted, else the request). A board
        # charging the gross price while the repair sums the net one — or
        # either of them allowing a negative, or either reading the ask where
        # the other reads the share — makes every pool permanently
        # un-reconcilable, so a leak that is not there is reported and one that
        # is gets hidden.
        cpus += max(charged_cpus(record) - record.covered_cpus, 0.0)
        memory_mb += max(charged_memory_mb(record) - record.covered_memory_mb, 0)
        count += 1 if record.takes_slot else 0
    return (cpus, memory_mb, count)


def _fits(pool: PoolRecord, charge: PoolCharge) -> bool:
    held_cpus = pool.held_cpus + (pool.external_cpus if charge.load_gate else 0.0)
    return (
        held_cpus + charge.cpus <= pool.ceiling_cpus
        and pool.held_memory_mb + charge.memory_mb <= pool.ceiling_memory_mb
        and pool.held_count + charge.count <= pool.ceiling_leases
    )


def _applied(record: LeaseRecord, change: StatusChange) -> LeaseRecord:
    update = {
        name: value
        for name, value in change.model_dump().items()
        if value is not None and name != "to_status"
    }
    if change.to_status is not None:
        update["status"] = change.to_status
    update["record_version"] = record.record_version + 1
    return record.model_copy(update=update)
