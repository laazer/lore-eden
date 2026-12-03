"""Records in a dict, for a host with nothing to persist and for the tests.

The conditional write is the same statement it is on disk — taken under this
store's own lock — so one call cannot have two answers on two hosts. That is
what the conformance suite parameterised over both stores is for.
"""

from __future__ import annotations

import threading
from dataclasses import replace

from lore_eden.supervision.records import RecordChange, SupervisedRecord


class InMemorySupervisionStore:
    """A :class:`~lore_eden.supervision.protocols.SupervisionRecordStore` in memory."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, SupervisedRecord] = {}

    def record(self, record_id: str) -> SupervisedRecord | None:
        """The record, or ``None``. Not an error: a listing must not fail on one
        missing entry."""
        return self._records.get(record_id)

    def records(self) -> tuple[SupervisedRecord, ...]:
        """Every record, as a tuple a caller cannot delete from."""
        return tuple(self._records[key] for key in sorted(self._records))

    def declare(self, record: SupervisedRecord) -> None:
        with self._lock:
            self._records[record.record_id] = record

    def reclaim_if_owned(
        self,
        record_id: str,
        *,
        identity_token: str,
        expected_version: int,
        change: RecordChange,
    ) -> bool:
        """Take the record only if it is still the one the caller read.

        Both halves of the predicate are load-bearing: the token answers "is
        this the same process", the version answers "has the record moved
        since I read it". The comparison and the write are one step under the
        lock, so a second holder of the same read cannot also be told yes.
        """
        with self._lock:
            held = self._records.get(record_id)
            if held is None or held.identity_token != identity_token:
                return False
            if held.record_version != expected_version:
                return False
            if change.remove:
                del self._records[record_id]
                return True
            self._records[record_id] = replace(held, record_version=held.record_version + 1)
            return True
