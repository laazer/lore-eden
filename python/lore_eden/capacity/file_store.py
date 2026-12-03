"""A ledger as files on disk, for a host with no database service at all.

## What the write pattern covers, and what it does not

Each record is written to a temp file and moved into place with
``os.replace``, which is the POSIX rename guarantee: a reader sees either the
whole prior record or the whole new one, never a blend. That covers
**process death**: the writer being killed at any instant.

It does **not** cover **power loss**. That would need an fsync of the file and
of its directory, and there is none here; the prior art this copies
(``instances/registry.py``) does not fsync either. The criterion asks for a
process killed mid-write, and that is what is covered. Anybody strengthening
this should change the docstring in the same edit.

## The temp file's name is load-bearing

It is ``<lease_id>.json.<pid>.tmp``, which the ``*.json`` scan glob does not
match. A store naming its temp file ``*.tmp.json``, or globbing ``*``, reads a
half-written file as a lease — a double grant, not a tidiness issue. The pid is
in the name so two processes writing one record cannot land on one temp file
and splice their payloads together.

Pool totals and lease records are two different files, so a claim cannot be
atomic across both. That is the point of the invariant this package is built
on: pool totals are a reconcilable cache and the lease records are the truth,
so a crash inside a multi-pool claim leaks capacity (conservative) rather than
double-booking it, and ``recompute_pool_totals`` repairs it.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from fnmatch import fnmatch
from pathlib import Path

from lore_eden.capacity.memory_store import totals_over_leases
from lore_eden.capacity.protocols import (
    ClaimResult,
    LeaseScan,
    LedgerUnavailable,
    PoolCharge,
    names_a_pool_twice,
)
from lore_eden.capacity.records import (
    Ceiling,
    LeaseRecord,
    LeaseStatus,
    PoolRecord,
    StatusChange,
    UnreadableLease,
)

#: What the scan picks up, matched with `fnmatch` over `os.scandir` rather
#: than `Path.glob`. Paired with :meth:`FileCapacityStore.temp_path`, which
#: must not match it.
LEASE_GLOB = "*.json"


class FileCapacityStore:
    """``CapacityLedgerStore`` over a directory.

    Records are written whole through a temp file and ``os.replace``, so a
    writer killed mid-write leaves the prior record readable. That is **process
    death**; **power loss** is not covered and would need an fsync of the file
    and its directory, which this does not do.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.leases_dir = self.root / "leases"
        self.leases_dir.mkdir(parents=True, exist_ok=True)
        self.pools_path = self.root / "pools.json"
        self.lock_path = self.root / "ledger.lock"
        #: How deep this instance is inside its own lock. Declared here rather
        #: than discovered with a default on first read, which is the spelling
        #: `gates/lore_eden_gates/py_organization_check.py` refuses.
        self._depth = 0

    # -- paths -----------------------------------------------------------

    def lease_path(self, lease_id: str) -> Path:
        return self.leases_dir / f"{_safe(lease_id)}.json"

    def temp_path(self, lease_id: str) -> Path:
        """The name a half-written record carries. Not matched by :data:`LEASE_GLOB`."""
        return self.leases_dir / f"{_safe(lease_id)}.json.{os.getpid()}.tmp"

    # -- reads -----------------------------------------------------------

    def get_pools(self, pool_ids: Sequence[str]) -> Mapping[str, PoolRecord]:
        with self._locked():
            pools = self._read_pools()
            changed = False
            for pool_id in pool_ids:
                if pool_id not in pools:
                    pools[pool_id] = PoolRecord(pool_id=pool_id)
                    changed = True
            if changed:
                self._write_pools(pools)
            return {pool_id: pools[pool_id] for pool_id in pool_ids}

    def get_lease(self, lease_id: str) -> LeaseRecord | None:
        path = self.lease_path(lease_id)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise LedgerUnavailable(
                f"lease record {lease_id} could not be read",
                unreadable=UnreadableLease(path=str(path), error=str(exc)),
            ) from exc
        return _parse(path, raw)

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
        """Every record, and the ones that could not be read.

        A directory that cannot be *listed* — an unmounted volume, a mode that
        took the read bit away — raises rather than returning nothing. `glob`
        answers an unreadable directory with an empty iterator, and an empty
        scan is what an idle machine looks like: the board would report a host
        with nothing running on it and grant capacity a second time. That is
        the defect this package exists to refuse, so it is an unusable ledger
        and the board labels it as one.

        A single record that cannot be read is the other case and stays the
        other case: the directory was read, so it is a repairable fact about a
        board that answered, reported in ``unreadable``.
        """
        try:
            # `os.scandir`, not `Path.glob`: pathlib catches `PermissionError`
            # inside its own walk and yields nothing, which is the silence
            # this method exists to refuse. `fnmatch` against LEASE_GLOB keeps
            # the match identical, so the temp-file name shape is still
            # excluded.
            with os.scandir(self.leases_dir) as listing:
                names = [item.name for item in listing]
            paths = sorted(
                self.leases_dir / name for name in names if fnmatch(name, LEASE_GLOB)
            )
        except OSError as exc:
            raise LedgerUnavailable(
                "the lease directory could not be listed",
                unreadable=UnreadableLease(path=str(self.leases_dir), error=str(exc)),
            ) from exc
        records: list[LeaseRecord] = []
        unreadable: list[UnreadableLease] = []
        for path in paths:
            try:
                raw = path.read_text(encoding="utf-8")
            except FileNotFoundError:  # pragma: no cover - replaced underneath us
                continue
            except OSError as exc:
                unreadable.append(UnreadableLease(path=str(path), error=str(exc)))
                continue
            try:
                records.append(_parse(path, raw))
            except LedgerUnavailable as exc:
                item = exc.unreadable or UnreadableLease(path=str(path), error=exc.message)
                unreadable.append(item)
        return LeaseScan(records=tuple(records), unreadable=tuple(unreadable))

    # -- mutations -------------------------------------------------------

    def claim_capacity(
        self, charges: Sequence[PoolCharge], *, expected_revisions: Mapping[str, int]
    ) -> ClaimResult:
        if names_a_pool_twice(charges):
            return ClaimResult(booked=False)
        with self._locked():
            pools = self._read_pools()
            for charge in charges:
                pool = pools.setdefault(charge.pool_id, PoolRecord(pool_id=charge.pool_id))
                if pool.revision != expected_revisions[charge.pool_id]:
                    return ClaimResult(booked=False)
                if not _fits(pool, charge):
                    return ClaimResult(booked=False)
            for charge in charges:
                pool = pools[charge.pool_id]
                pools[charge.pool_id] = pool.model_copy(
                    update={
                        "held_cpus": pool.held_cpus + charge.cpus,
                        "held_memory_mb": pool.held_memory_mb + charge.memory_mb,
                        "held_count": pool.held_count + charge.count,
                        "revision": pool.revision + 1,
                    }
                )
            self._write_pools(pools)
            return ClaimResult(booked=True)

    def return_capacity(self, charges: Sequence[PoolCharge]) -> None:
        with self._locked():
            pools = self._read_pools()
            for charge in charges:
                pool = pools.setdefault(charge.pool_id, PoolRecord(pool_id=charge.pool_id))
                pools[charge.pool_id] = pool.model_copy(
                    update={
                        "held_cpus": max(pool.held_cpus - charge.cpus, 0.0),
                        "held_memory_mb": max(pool.held_memory_mb - charge.memory_mb, 0),
                        "held_count": max(pool.held_count - charge.count, 0),
                        "revision": pool.revision + 1,
                    }
                )
            self._write_pools(pools)

    def take_position(self, pool_id: str) -> int:
        with self._locked():
            pools = self._read_pools()
            pool = pools.setdefault(pool_id, PoolRecord(pool_id=pool_id))
            place = pool.next_position
            pools[pool_id] = pool.model_copy(update={"next_position": place + 1})
            self._write_pools(pools)
            return place

    def claim_lease_status(
        self,
        lease_id: str,
        *,
        expected_status: LeaseStatus,
        expected_record_version: int,
        change: StatusChange,
    ) -> bool:
        with self._locked():
            record = self.get_lease(lease_id)
            if record is None:
                return False
            if record.status is not expected_status:
                return False
            if record.record_version != expected_record_version:
                return False
            self._write_lease(_applied(record, change))
            return True

    def put_lease(self, lease: LeaseRecord) -> LeaseRecord:
        with self._locked():
            version = 1
            path = self.lease_path(lease.lease_id)
            try:
                raw = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raw = ""
            except OSError as exc:
                raise LedgerUnavailable(
                    f"lease record {lease.lease_id} could not be read",
                    unreadable=UnreadableLease(path=str(path), error=str(exc)),
                ) from exc
            if raw:
                try:
                    version = _parse(path, raw).record_version + 1
                except LedgerUnavailable:
                    # A record that is *corrupt* is overwritten rather than
                    # left as a wedge nothing can repair. A ledger that could
                    # not be reached at all is the other case, raised above.
                    version = lease.record_version + 1
            stored = lease.model_copy(update={"record_version": version})
            self._write_lease(stored)
            return stored

    def set_ceiling(self, pool_id: str, ceiling: Ceiling) -> None:
        with self._locked():
            pools = self._read_pools()
            pool = pools.setdefault(pool_id, PoolRecord(pool_id=pool_id))
            pools[pool_id] = pool.model_copy(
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
            self._write_pools(pools)

    def recompute_pool_totals(self, pool_id: str) -> None:
        with self._locked():
            pools = self._read_pools()
            pool = pools.setdefault(pool_id, PoolRecord(pool_id=pool_id))
            totals = totals_over_leases(self.scan_leases().records, pool_id)
            pools[pool_id] = pool.model_copy(
                update={
                    "held_cpus": totals[0],
                    "held_memory_mb": totals[1],
                    "held_count": totals[2],
                    "revision": pool.revision + 1,
                }
            )
            self._write_pools(pools)

    # -- internals -------------------------------------------------------

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """One advisory lock over the whole ledger directory.

        This backend has no statement engine to make the booking conditional,
        so the lock is what stands in for the guarded UPDATE. It is re-entrant
        per store instance, because a mutation reads through its own readers.
        """
        if self._depth:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        try:
            handle = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as exc:
            # The lock stands in for the guarded UPDATE, so a ledger that
            # cannot be locked cannot be written conditionally either.
            raise LedgerUnavailable(
                "the ledger lock could not be taken",
                unreadable=UnreadableLease(path=str(self.lock_path), error=str(exc)),
            ) from exc
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self._depth = 1
            yield
        finally:
            self._depth = 0
            fcntl.flock(handle, fcntl.LOCK_UN)
            os.close(handle)

    def _read_pools(self) -> dict[str, PoolRecord]:
        try:
            raw = self.pools_path.read_text(encoding="utf-8")
        except FileNotFoundError:  # py-silent: allow - an unwritten ledger has no pools yet
            return {}
        except OSError as exc:
            raise LedgerUnavailable(
                "the pool totals file could not be read",
                unreadable=UnreadableLease(path=str(self.pools_path), error=str(exc)),
            ) from exc
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise LedgerUnavailable(
                "the pool totals file could not be read",
                unreadable=UnreadableLease(path=str(self.pools_path), error=str(exc)),
            ) from exc
        return {
            pool_id: PoolRecord.model_validate(item) for pool_id, item in payload.items()
        }

    def _write_pools(self, pools: Mapping[str, PoolRecord]) -> None:
        payload = {
            pool_id: json.loads(record.model_dump_json()) for pool_id, record in pools.items()
        }
        temp = self.root / f"pools.json.{os.getpid()}.tmp"
        _written(temp, json.dumps(payload), self.pools_path)

    def _write_lease(self, record: LeaseRecord) -> None:
        temp = self.temp_path(record.lease_id)
        _written(temp, record.model_dump_json(), self.lease_path(record.lease_id))


def _written(temp: Path, payload: str, destination: Path) -> None:
    """Whole-file write through a temp file and ``os.replace``.

    The one place an OS write error becomes :class:`LedgerUnavailable`, so a
    ledger on a volume that went away refuses the claim through the claim's
    own declared policy rather than escaping as an ``OSError`` the board does
    not catch.
    """
    try:
        temp.write_text(payload, encoding="utf-8")
        os.replace(temp, destination)
    except OSError as exc:
        raise LedgerUnavailable(
            f"{destination.name} could not be written",
            unreadable=UnreadableLease(path=str(destination), error=str(exc)),
        ) from exc


def _safe(lease_id: str) -> str:
    """A lease id as one path segment.

    Ids arrive over the protocol from a peer host, not only from this board's
    own generator, so a separator or a ``..`` in one must not be able to name a
    file outside the ledger.
    """
    cleaned = lease_id.replace("/", "_").replace("\\", "_").replace(os.sep, "_")
    if cleaned in ("", ".", ".."):
        return "_"
    return cleaned


def _parse(path: Path, raw: str) -> LeaseRecord:
    try:
        return LeaseRecord.model_validate_json(raw)
    except ValueError as exc:
        # Never `None`: that reads as "no such lease", and the board then
        # grants the same capacity twice.
        raise LedgerUnavailable(
            f"lease record at {path.name} could not be read",
            unreadable=UnreadableLease(path=str(path), error=str(exc)),
        ) from exc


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
