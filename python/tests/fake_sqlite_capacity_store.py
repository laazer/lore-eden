"""A second host's capacity store: raw ``sqlite3``, no SQLModel, no SQLAlchemy.

This stands in for a Django-ORM host. The point of the ticket is that
loregarden's SQLModel tables must not become lore-eden's interface, and the only
way to prove that is to implement the interface twice over one database and run
both at one board. A genuine Django-models store would be a stronger proof and
needs an app registry plus settings in the test tree; that is a follow-up, and
this is the default.

## The claim is the same single guarded UPDATE, and it has to be

This connection has sqlite's **legacy** transaction control
(``isolation_level=""``), which is exactly the configuration where a ``SELECT``
of the current total followed by an ``UPDATE`` of it loses the write: measured
in this repository at **70 of 80** increments lost, with no exception and no
retry. A read-then-write version of :meth:`FakeSqliteCapacityStore.claim_capacity`
would therefore pass ``test_capacity_two_hosts.py`` **only on the runs where the
race failed to fire** — it would read as a flaky test rather than as a
double-booked machine. So the booking is one statement whose WHERE clause holds
every dimension at once, and the database decides.

## The schema is a contract, not an implementation detail

Two stores sharing one file share its columns. The DDL below must match
``CapacityPoolRow``/``CapacityLeaseRow`` in ``lore_eden/store/sql.py`` column
for column, and ``test_capacity_two_hosts.py`` asserts that it does by building
a database each way and comparing ``PRAGMA table_info``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

from lore_eden.capacity import (
    OCCUPYING,
    Ceiling,
    ClaimResult,
    LeaseRecord,
    LeaseScan,
    LeaseStatus,
    LedgerUnavailable,
    PoolCharge,
    PoolRecord,
    StatusChange,
    UnreadableLease,
)

POOL_TABLE = "lore_eden_capacity_pools"
LEASE_TABLE = "lore_eden_capacity_leases"
POOL_TAG = "|"

POOL_COLUMNS = (
    "pool_id",
    "held_cpus",
    "held_memory_mb",
    "held_count",
    "ceiling_cpus",
    "ceiling_memory_mb",
    "ceiling_leases",
    "ceiling_source",
    "probed_at",
    "probe_error",
    "external_cpus",
    "revision",
    "next_position",
)

LEASE_COLUMNS = (
    "lease_id",
    "status",
    "pool_ids_csv",
    "holder_label",
    "holder_pid",
    "holder_pgid",
    "compose_project",
    "footprint",
    "cpus",
    "memory_mb",
    "covered_cpus",
    "covered_memory_mb",
    "minimum_cpus",
    "minimum_memory_mb",
    "granted_cpus",
    "granted_memory_mb",
    "settled_cpus",
    "settled_memory_mb",
    "takes_slot",
    "queue_position",
    "ttl_seconds",
    "requested_at",
    "granted_at",
    "expires_at",
    "last_renewed_at",
    "released_at",
    "end_reason",
    "record_version",
    "note",
)

_POOL_DDL = f"""
CREATE TABLE IF NOT EXISTS {POOL_TABLE} (
    pool_id TEXT NOT NULL PRIMARY KEY,
    held_cpus FLOAT NOT NULL DEFAULT 0,
    held_memory_mb INTEGER NOT NULL DEFAULT 0,
    held_count INTEGER NOT NULL DEFAULT 0,
    ceiling_cpus FLOAT NOT NULL DEFAULT 0,
    ceiling_memory_mb INTEGER NOT NULL DEFAULT 0,
    ceiling_leases INTEGER NOT NULL DEFAULT 0,
    ceiling_source TEXT NOT NULL DEFAULT 'unknown',
    probed_at DATETIME,
    probe_error TEXT NOT NULL DEFAULT '',
    external_cpus FLOAT NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    next_position INTEGER NOT NULL DEFAULT 1
)
"""

_LEASE_DDL = f"""
CREATE TABLE IF NOT EXISTS {LEASE_TABLE} (
    lease_id TEXT NOT NULL PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'waiting',
    pool_ids_csv TEXT NOT NULL DEFAULT '',
    holder_label TEXT NOT NULL DEFAULT '',
    holder_pid INTEGER,
    holder_pgid INTEGER,
    compose_project TEXT NOT NULL DEFAULT '',
    footprint TEXT NOT NULL DEFAULT 'custom',
    cpus FLOAT NOT NULL DEFAULT 0,
    memory_mb INTEGER NOT NULL DEFAULT 0,
    covered_cpus FLOAT NOT NULL DEFAULT 0,
    covered_memory_mb INTEGER NOT NULL DEFAULT 0,
    minimum_cpus FLOAT NOT NULL DEFAULT 0,
    minimum_memory_mb INTEGER NOT NULL DEFAULT 0,
    -- Nullable, and deliberately NOT `FLOAT NOT NULL DEFAULT 0` like every
    -- other amount above. `None` on a granted figure means *the full request*
    -- and `None` on a settled figure means *reserved, not yet settled*; a
    -- `DEFAULT 0` here turns both into "nothing" on the round trip and kills
    -- the distinction in the one store the conformance suite trusts least.
    granted_cpus FLOAT,
    granted_memory_mb INTEGER,
    settled_cpus REAL,
    settled_memory_mb INTEGER,
    takes_slot BOOLEAN NOT NULL DEFAULT 1,
    queue_position INTEGER NOT NULL DEFAULT 0,
    ttl_seconds INTEGER NOT NULL DEFAULT 900,
    requested_at DATETIME NOT NULL,
    granted_at DATETIME,
    expires_at DATETIME,
    last_renewed_at DATETIME,
    released_at DATETIME,
    end_reason TEXT,
    record_version INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT ''
)
"""


def create_schema(path: Path) -> None:
    """Build both tables with raw DDL, so the fake needs no SQLModel at all."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(_POOL_DDL)
        connection.execute(_LEASE_DDL)
        connection.commit()
    finally:
        connection.close()


class FakeSqliteCapacityStore:
    """``CapacityLedgerStore`` over ``sqlite3``, for a host with its own ORM."""

    def __init__(self, path: Path, *, wal: bool = True, busy_timeout_ms: int = 30000) -> None:
        self.path = Path(path)
        # `isolation_level=""` is sqlite3's legacy default: a deferred BEGIN
        # opened on the first DML statement. Kept deliberately — the module
        # docstring says what a read-then-write costs under it.
        self._connection = sqlite3.connect(str(self.path), isolation_level="")
        # `busy_timeout` first, so every statement after it waits rather than
        # raising.
        if busy_timeout_ms:
            self._connection.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        # The journal mode is a property of the FILE, not of this connection,
        # and switching it is the one statement `busy_timeout` does not cover:
        # it needs exclusive access and SQLite answers SQLITE_BUSY without
        # invoking the busy handler. Six claimants opening their stores at once
        # therefore raised `database is locked` out of this constructor, before
        # the barrier, with five `BrokenBarrierError`s behind it — measured 4
        # runs in 30 of the six-thread case.
        #
        # So it is only switched when it is not already WAL, which it is after
        # the first opener (or after a fixture that sets it up front). Asking
        # first is a read; it is not the switch.
        if wal and self.journal_mode() != "wal":
            self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.commit()

    def journal_mode(self) -> str:
        """The file's journal mode as SQLite reports it, lowercased."""
        return str(self._connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    def close(self) -> None:
        try:
            self._connection.close()
        except sqlite3.ProgrammingError:
            # Created in a worker thread that has since finished. sqlite3
            # refuses to touch it from here, and it dies with the process.
            pass

    # -- reads -----------------------------------------------------------

    def get_pools(self, pool_ids: Sequence[str]) -> Mapping[str, PoolRecord]:
        wanted = list(pool_ids)
        for pool_id in wanted:
            self._ensure_pool(pool_id)
        placeholders = ",".join("?" for _ in wanted)
        rows = self._connection.execute(
            f"SELECT {','.join(POOL_COLUMNS)} FROM {POOL_TABLE} WHERE pool_id IN ({placeholders})",
            wanted,
        ).fetchall()
        self._connection.commit()
        return {row[0]: PoolRecord(**dict(zip(POOL_COLUMNS, row, strict=True))) for row in rows}

    def get_lease(self, lease_id: str) -> LeaseRecord | None:
        row = self._connection.execute(
            f"SELECT {','.join(LEASE_COLUMNS)} FROM {LEASE_TABLE} WHERE lease_id = ?",
            (lease_id,),
        ).fetchone()
        self._connection.commit()
        if row is None:
            return None
        try:
            return _lease_record(row)
        except ValueError as exc:
            # Never `None`: that reads as "no such lease", and the board then
            # grants the same capacity twice.
            raise LedgerUnavailable(
                f"lease record {lease_id} could not be read",
                unreadable=UnreadableLease(path=f"{self.path}:{lease_id}", error=str(exc)),
            ) from exc

    def leases(
        self, *, statuses: Sequence[LeaseStatus] = (), pool_id: str = ""
    ) -> Sequence[LeaseRecord]:
        sql = f"SELECT {','.join(LEASE_COLUMNS)} FROM {LEASE_TABLE}"
        clauses: list[str] = []
        params: list[object] = []
        if statuses:
            clauses.append(f"status IN ({','.join('?' for _ in statuses)})")
            params.extend(status.value for status in statuses)
        if pool_id:
            clauses.append("pool_ids_csv LIKE ?")
            params.append(f"%{POOL_TAG}{pool_id}{POOL_TAG}%")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        # Ordered by the stored position, never by the order rows come back in.
        sql += " ORDER BY queue_position, lease_id"
        rows = self._connection.execute(sql, params).fetchall()
        self._connection.commit()
        return tuple(_lease_record(row) for row in rows)

    def scan_leases(self) -> LeaseScan:
        rows = self._connection.execute(
            f"SELECT {','.join(LEASE_COLUMNS)} FROM {LEASE_TABLE} ORDER BY lease_id"
        ).fetchall()
        self._connection.commit()
        records: list[LeaseRecord] = []
        unreadable: list[UnreadableLease] = []
        for row in rows:
            try:
                records.append(_lease_record(row))
            except ValueError as exc:
                unreadable.append(UnreadableLease(path=f"{self.path}:{row[0]}", error=str(exc)))
        return LeaseScan(records=tuple(records), unreadable=tuple(unreadable))

    # -- mutations -------------------------------------------------------

    def claim_capacity(
        self, charges: Sequence[PoolCharge], *, expected_revisions: Mapping[str, int]
    ) -> ClaimResult:
        # Sorted, so two callers naming the same pools in opposite orders take
        # their locks in one order and cannot deadlock each other.
        ordered = sorted(charges, key=lambda charge: charge.pool_id)
        for charge in ordered:
            self._ensure_pool(charge.pool_id)
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        for charge in ordered:
            held_cpus = "(held_cpus + external_cpus)" if charge.load_gate else "held_cpus"
            cursor.execute(
                f"UPDATE {POOL_TABLE} SET "
                "  held_cpus = held_cpus + ?,"
                "  held_memory_mb = held_memory_mb + ?,"
                "  held_count = held_count + ?,"
                "  revision = revision + 1 "
                "WHERE pool_id = ? AND revision = ? "
                f"  AND {held_cpus} + ? <= ceiling_cpus"
                "  AND held_memory_mb + ? <= ceiling_memory_mb"
                "  AND held_count + ? <= ceiling_leases",
                (
                    charge.cpus,
                    charge.memory_mb,
                    charge.count,
                    charge.pool_id,
                    expected_revisions[charge.pool_id],
                    charge.cpus,
                    charge.memory_mb,
                    charge.count,
                ),
            )
            if cursor.rowcount != 1:
                # All or none: whatever was booked in this transaction goes
                # back with the rollback, so no observer sees one pool booked
                # for a claim another pool refused.
                self._connection.rollback()
                return ClaimResult(booked=False)
        self._connection.commit()
        return ClaimResult(booked=True)

    def return_capacity(self, charges: Sequence[PoolCharge]) -> None:
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        for charge in charges:
            # Clamped at zero: a double release must not drive the totals
            # negative and hand out capacity that does not exist.
            cursor.execute(
                f"UPDATE {POOL_TABLE} SET "
                "  held_cpus = MAX(held_cpus - ?, 0),"
                "  held_memory_mb = MAX(held_memory_mb - ?, 0),"
                "  held_count = MAX(held_count - ?, 0),"
                "  revision = revision + 1 "
                "WHERE pool_id = ?",
                (charge.cpus, charge.memory_mb, charge.count, charge.pool_id),
            )
        self._connection.commit()

    def take_position(self, pool_id: str) -> int:
        self._ensure_pool(pool_id)
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        row = cursor.execute(
            f"UPDATE {POOL_TABLE} SET next_position = next_position + 1 "
            "WHERE pool_id = ? RETURNING next_position",
            (pool_id,),
        ).fetchone()
        self._connection.commit()
        return int(row[0]) - 1

    def claim_lease_status(
        self,
        lease_id: str,
        *,
        expected_status: LeaseStatus,
        expected_record_version: int,
        change: StatusChange,
    ) -> bool:
        assignments = ["record_version = record_version + 1"]
        params: list[object] = []
        for field, value in change.model_dump().items():
            if value is None:
                continue
            column = {"to_status": "status", "position": "queue_position"}.get(field, field)
            assignments.append(f"{column} = ?")
            params.append(_stored(value))
        params.extend([lease_id, expected_status.value, expected_record_version])
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(
            f"UPDATE {LEASE_TABLE} SET {', '.join(assignments)} "
            "WHERE lease_id = ? AND status = ? AND record_version = ?",
            params,
        )
        claimed = cursor.rowcount == 1
        self._connection.commit()
        return claimed

    def put_lease(self, lease: LeaseRecord) -> LeaseRecord:
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        row = cursor.execute(
            f"SELECT record_version FROM {LEASE_TABLE} WHERE lease_id = ?", (lease.lease_id,)
        ).fetchone()
        stored = lease.model_copy(
            update={"record_version": 1 if row is None else int(row[0]) + 1}
        )
        cursor.execute(
            f"INSERT OR REPLACE INTO {LEASE_TABLE} ({','.join(LEASE_COLUMNS)}) "
            f"VALUES ({','.join('?' for _ in LEASE_COLUMNS)})",
            _lease_values(stored),
        )
        self._connection.commit()
        return stored

    def set_ceiling(self, pool_id: str, ceiling: Ceiling) -> None:
        self._ensure_pool(pool_id)
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(
            f"UPDATE {POOL_TABLE} SET ceiling_cpus = ?, ceiling_memory_mb = ?, "
            "ceiling_leases = ?, ceiling_source = ?, probed_at = ?, probe_error = ?, "
            "revision = revision + 1 WHERE pool_id = ?",
            (
                ceiling.cpus,
                ceiling.memory_mb,
                ceiling.leases,
                ceiling.source.value,
                _stored(ceiling.probed_at),
                ceiling.error,
                pool_id,
            ),
        )
        self._connection.commit()

    def recompute_pool_totals(self, pool_id: str) -> None:
        occupying = [status.value for status in OCCUPYING]
        tag = f"%{POOL_TAG}{pool_id}{POOL_TAG}%"
        marks = ",".join("?" for _ in occupying)
        cursor = self._connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(
            f"UPDATE {POOL_TABLE} SET "
            # Charged off the same ladder as `records.charged_cpus`: settled,
            # else granted, else the request. A repair summing the ask where
            # the booking charged the share never reconciles again.
            f"  held_cpus = COALESCE((SELECT SUM("
            f"     COALESCE(settled_cpus, granted_cpus, cpus) - covered_cpus) "
            f"     FROM {LEASE_TABLE} "
            f"     WHERE status IN ({marks}) AND pool_ids_csv LIKE ?), 0),"
            f"  held_memory_mb = COALESCE((SELECT SUM("
            f"     COALESCE(settled_memory_mb, granted_memory_mb, memory_mb) "
            f"     - covered_memory_mb) "
            f"     FROM {LEASE_TABLE} WHERE status IN ({marks}) AND pool_ids_csv LIKE ?), 0),"
            f"  held_count = COALESCE((SELECT COUNT(*) FROM {LEASE_TABLE} "
            f"     WHERE status IN ({marks}) AND pool_ids_csv LIKE ? AND takes_slot = 1), 0),"
            "  revision = revision + 1 "
            "WHERE pool_id = ?",
            [*occupying, tag, *occupying, tag, *occupying, tag, pool_id],
        )
        self._connection.commit()

    # -- internals -------------------------------------------------------

    def _ensure_pool(self, pool_id: str) -> None:
        self._connection.execute(
            f"INSERT OR IGNORE INTO {POOL_TABLE} (pool_id) VALUES (?)", (pool_id,)
        )
        self._connection.commit()


def _stored(value: object) -> object:
    if hasattr(value, "value"):
        return value.value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _lease_values(lease: LeaseRecord) -> tuple[object, ...]:
    tag = POOL_TAG + POOL_TAG.join(lease.pool_ids) + POOL_TAG if lease.pool_ids else ""
    payload = {
        "lease_id": lease.lease_id,
        "status": lease.status.value,
        "pool_ids_csv": tag,
        "holder_label": lease.holder_label,
        "holder_pid": lease.holder_pid,
        "holder_pgid": lease.holder_pgid,
        "compose_project": lease.compose_project,
        "footprint": lease.footprint.value,
        "cpus": lease.cpus,
        "memory_mb": lease.memory_mb,
        "covered_cpus": lease.covered_cpus,
        "covered_memory_mb": lease.covered_memory_mb,
        "minimum_cpus": lease.minimum_cpus,
        "minimum_memory_mb": lease.minimum_memory_mb,
        "granted_cpus": lease.granted_cpus,
        "granted_memory_mb": lease.granted_memory_mb,
        "settled_cpus": lease.settled_cpus,
        "settled_memory_mb": lease.settled_memory_mb,
        "takes_slot": 1 if lease.takes_slot else 0,
        "queue_position": lease.position,
        "ttl_seconds": lease.ttl_seconds,
        "requested_at": _stored(lease.requested_at),
        "granted_at": _stored(lease.granted_at),
        "expires_at": _stored(lease.expires_at),
        "last_renewed_at": _stored(lease.last_renewed_at),
        "released_at": _stored(lease.released_at),
        "end_reason": _stored(lease.end_reason),
        "record_version": lease.record_version,
        "note": lease.note,
    }
    return tuple(payload[name] for name in LEASE_COLUMNS)


def _lease_record(row: Sequence[object]) -> LeaseRecord:
    values = dict(zip(LEASE_COLUMNS, row, strict=True))
    values["pool_ids"] = [part for part in str(values.pop("pool_ids_csv")).split(POOL_TAG) if part]
    values["position"] = values.pop("queue_position")
    values["takes_slot"] = bool(values["takes_slot"])
    return LeaseRecord(**values)


def table_columns(path: Path, table: str) -> tuple[str, ...]:
    """Column names in declaration order. Used to compare the two schemas."""
    connection = sqlite3.connect(str(path))
    try:
        return tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
    finally:
        connection.close()
