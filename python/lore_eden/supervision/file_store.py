"""Records as JSON files, with the ownership comparison inside one ``flock``.

A store that read the record, compared the token in Python and *then* wrote —
without holding the lock across both — reproduces the very defect this
interface exists to close, while passing every single-process test. So the
lock is taken before the record is read, and released after the write.

Driven from six processes rather than argued about: exactly one of them may be
told it took the record, because that one is the one that then signals. Two
yeses are two SIGTERMs, the second at a pid already recycled.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from lore_eden.supervision.records import RecordChange, SupervisedRecord

_SUFFIX = ".json"
_LOCK_NAME = ".lock"


def _encode(record: SupervisedRecord) -> str:
    return json.dumps(
        {
            "record_id": record.record_id,
            "backend_id": record.backend_id,
            "address": record.address,
            "declared_at": record.declared_at.isoformat(),
            "labels": dict(record.labels),
            "identity_token": record.identity_token,
            "record_version": record.record_version,
        },
        indent=2,
    )


def _decode(text: str) -> SupervisedRecord:
    raw = json.loads(text)
    return SupervisedRecord(
        record_id=raw["record_id"],
        backend_id=raw["backend_id"],
        address=raw["address"],
        declared_at=datetime.fromisoformat(raw["declared_at"]),
        labels=raw.get("labels") or {},
        identity_token=raw.get("identity_token") or "",
        record_version=raw.get("record_version") or 0,
    )


class FileSupervisionStore:
    """A :class:`~lore_eden.supervision.protocols.SupervisionRecordStore` on disk."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, record_id: str) -> Path:
        # An id reaches here from a URL in some hosts. Anything that is not a
        # plain name is refused, which is what keeps `../` out of the path.
        if record_id != Path(record_id).name or record_id.startswith("."):
            raise KeyError(record_id)
        return self.root / f"{record_id}{_SUFFIX}"

    def record(self, record_id: str) -> SupervisedRecord | None:
        try:
            return _decode(self._path(record_id).read_text(encoding="utf-8"))
        except (KeyError, OSError, ValueError):
            return None

    def records(self) -> tuple[SupervisedRecord, ...]:
        found = []
        for path in sorted(self.root.glob(f"*{_SUFFIX}")):
            held = self.record(path.stem)
            if held is not None:
                found.append(held)
        return tuple(found)

    def declare(self, record: SupervisedRecord) -> None:
        """Write the record whole: a reader never sees half of one."""
        path = self._path(record.record_id)
        tmp = path.with_suffix(f"{_SUFFIX}.{os.getpid()}.tmp")
        tmp.write_text(_encode(record), encoding="utf-8")
        os.replace(tmp, path)

    def reclaim_if_owned(
        self,
        record_id: str,
        *,
        identity_token: str,
        expected_version: int,
        change: RecordChange,
    ) -> bool:
        """Take the record only if it is still the one the caller read."""
        with self._locked():
            held = self.record(record_id)
            if held is None or held.identity_token != identity_token:
                return False
            if held.record_version != expected_version:
                return False
            if change.remove:
                self._path(record_id).unlink(missing_ok=True)
                return True
            self.declare(replace(held, record_version=held.record_version + 1))
            return True

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Exclusive across processes, held across the comparison and the write."""
        with open(self.root / _LOCK_NAME, "a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
