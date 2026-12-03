"""The one backend that ships: work that is a local process group.

The only module in the package that imports ``signal``, and the only place a
local reclaim actually happens. Everything above it is backend-neutral — a
container, a pod or a queue lease would add a sibling here and change nothing
else — which is the point of the interface rather than a promise about it.

The record carries its process group in ``labels``, because a pid is not a
field of :class:`~lore_eden.supervision.records.SupervisedRecord`: a shared
record with a pid in it makes the harness local-only again. ``labels`` is the
half of the record the backend owns, and this is a backend fact.

The escalation re-proves identity before it kills. A pid recycled inside the
grace window is a stranger, and "only the pid we signalled can tell us whether
it has stopped" is the gap this package's identity probe exists to close.
"""

from __future__ import annotations

import logging
import os
import signal
import time

from lore_eden.supervision.identity import IdentityProbe
from lore_eden.supervision.protocols import SupervisionRecordStore
from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    RecordChange,
    SupervisedRecord,
)

logger = logging.getLogger(__name__)

#: Where a local record keeps the group to signal.
GROUP_LABEL = "pgid"
#: How long a group has to answer SIGTERM before the escalation is considered.
GRACE_SECONDS = 10.0
_POLL_SECONDS = 0.25


class SignalGroupReclaim:
    """Ends a local process group: SIGTERM, then SIGKILL on a proved identity.

    Signals the *group* rather than the pid, so a server that forked workers
    does not leave them holding the port.
    """

    def __init__(
        self,
        probe: IdentityProbe,
        *,
        grace_seconds: float = GRACE_SECONDS,
    ) -> None:
        self._probe = probe
        self._grace_seconds = grace_seconds

    def terminate(self, record: SupervisedRecord) -> bool:
        """Whether anything was signalled.

        ``False`` when the record names no group, or the group was already
        gone when the first signal was sent. A caller reports that; it does
        not police it.
        """
        pgid = _group_of(record)
        if pgid is None:
            return False
        if not _signal_group(pgid, signal.SIGTERM):
            return False
        if self._waited_out(pgid):
            return True
        self._escalate(record, pgid)
        return True

    def _waited_out(self, pgid: int) -> bool:
        """True when the group went away inside its grace period.

        This poll may answer from bare group existence: a wrong "it has gone"
        here ends the loop having signalled nothing at all.
        """
        deadline = time.monotonic() + self._grace_seconds
        while time.monotonic() < deadline:
            if not _signal_group(pgid, 0):
                return True
            time.sleep(_POLL_SECONDS)
        return False

    def _escalate(self, record: SupervisedRecord, pgid: int) -> None:
        """SIGKILL, and only on an identity this host could re-prove.

        On ``DEAD`` there is nothing left to kill. On ``UNKNOWN`` the pid may
        have been recycled inside the grace window, and whoever holds it now
        is not ours to kill — so the group is left alone and the warning is
        the only trace there is that it was.
        """
        answer = self._probe.verdict(record.identity_token)
        if answer.liveness is Liveness.DEAD:
            return
        if answer.liveness is Liveness.UNKNOWN:
            logger.warning(
                "%s ignored SIGTERM and its identity could not be re-proved (%s); "
                "it was left running",
                record.record_id,
                answer.reason.value,
            )
            return
        _signal_group(pgid, signal.SIGKILL)


class LocalProcessBackend:
    """A :class:`~lore_eden.supervision.protocols.SupervisorBackend` over a store."""

    def __init__(self, store: SupervisionRecordStore, probe: IdentityProbe) -> None:
        self._store = store
        self._probe = probe

    def records(self) -> tuple[SupervisedRecord, ...]:
        return self._store.records()

    def record(self, record_id: str) -> SupervisedRecord | None:
        return self._store.record(record_id)

    def liveness(self, record: SupervisedRecord) -> LivenessAnswer:
        return self._probe.verdict(record.identity_token)

    def reclaim_if_owned(self, record: SupervisedRecord, *, change: RecordChange) -> bool:
        return self._store.reclaim_if_owned(
            record.record_id,
            identity_token=record.identity_token,
            expected_version=record.record_version,
            change=change,
        )


def _group_of(record: SupervisedRecord) -> int | None:
    value = record.labels.get(GROUP_LABEL, "")
    try:
        pgid = int(value, 10)
    except ValueError:
        return None
    return pgid if pgid > 0 else None


def _signal_group(pgid: int, sig: int) -> bool:
    """Send ``sig`` to the group; ``False`` when it has no live member left."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:  # py-silent: allow - no live member left is the answer
        return False
    return True
