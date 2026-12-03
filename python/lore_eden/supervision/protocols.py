"""The seams: what a backend declares, what a store guarantees, and the one
protocol through which this package reaches a supervised process.

No signature here mentions a pid. AC1's argument for a three-valued answer is
that a container, a pod or a queue lease has no pid at all, so a single
``pid: int`` parameter in this module would make the harness local-only again
while every behavioural test still passed.

``records`` is imported at module scope and **not** under ``TYPE_CHECKING``.
The structural tests resolve ``typing.get_type_hints`` over every member here
rather than grepping source text — a needle drawn from a module's own
vocabulary is unfalsifiable — and a ``TYPE_CHECKING``-only annotation makes
that call raise ``NameError``, which turns a failed assertion into an error a
reader mistakes for a broken harness.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from lore_eden.supervision.records import (
    LivenessAnswer,
    RecordChange,
    SupervisedRecord,
)


@runtime_checkable
class ReclaimAuthority(Protocol):
    """The capability to end supervised work, as an object a caller is handed.

    One method, mirroring opencode's one-method ``Lifecycle``: there is no
    sibling to add later without a criterion, and a handle that was never
    given one of these cannot reach a process at all.

    ``terminate`` answers whether it signalled. ``False`` is a real answer —
    ``EPERM`` on a group we no longer own — reported rather than policed.
    """

    def terminate(self, record: SupervisedRecord) -> bool: ...


class SupervisionRecordStore(Protocol):
    """Where records live, with the ownership check inside the write.

    The shape is ``capacity/protocols.py``'s, copied rather than redesigned:
    the conditional statement *is* the protocol. There is no ``load``/``save``
    pair, no ``atomic()`` context manager and no method handing back a mutable
    handle to a record, because each of those re-opens the window between
    "check the token" and "take the record" that this interface exists to
    close. That module's own docstring records the measurement: 70 of 80
    increments lost to read-then-write, against 80 of 80 as one guarded update.
    """

    def record(self, record_id: str) -> SupervisedRecord | None: ...

    def records(self) -> tuple[SupervisedRecord, ...]: ...

    def declare(self, record: SupervisedRecord) -> None: ...

    def reclaim_if_owned(
        self,
        record_id: str,
        *,
        identity_token: str,
        expected_version: int,
        change: RecordChange,
    ) -> bool: ...


class SupervisorBackend(Protocol):
    """What one kind of supervised work looks like to the harness.

    A backend *describes* work and takes records; it declares no way to end
    one. If it did, every backend would carry the capability and the split
    between a looking handle and a reaping one would be decoration.
    """

    def records(self) -> tuple[SupervisedRecord, ...]: ...

    def record(self, record_id: str) -> SupervisedRecord | None: ...

    def liveness(self, record: SupervisedRecord) -> LivenessAnswer: ...

    def reclaim_if_owned(self, record: SupervisedRecord, *, change: RecordChange) -> bool: ...
