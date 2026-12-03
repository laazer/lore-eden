"""A supervision harness that is not limited to local subprocesses.

Three shapes, in the order they matter:

- **Liveness has three answers.** ``records`` holds :class:`Liveness` —
  ``alive``, ``dead``, ``unknown`` — with a :class:`LivenessReason` for each.
  A local backend answers ``dead`` only from a probe that proves process
  identity, never from a bare PID existence check, and a backend with no pid
  at all satisfies the same interface because no signature in ``protocols``
  mentions one.
- **A record separates where to reach it from who owns it.**
  :class:`SupervisedRecord`'s discovery half can outlive the process; its
  ``identity_token`` cannot, and the token is compared *inside* the predicate
  of a single conditional write (``reclaim_if_owned``) rather than read,
  checked and acted on in three steps.
- **Reaping is the type of the handle.** :func:`supervisor` hands back a
  :class:`SupervisorView`, which has no ``reclaim`` attribute;
  :func:`reaping_supervisor` needs a :class:`ReclaimAuthority` passed in, with
  no default and nothing in the package that supplies one.

``identity`` mints and reads the token and is the only module here allowed to
spawn; ``local`` holds the one shipped backend and is the only module allowed
to import ``signal``; ``memory_store`` and ``file_store`` are the two stores,
and one conformance suite covers them both.

Only ``reclaim`` reaches a supervised process. There is deliberately **no
restart or re-run path** — a later one needs an acceptance criterion first.

See ``python/README.md`` for the walkthrough.
"""

from lore_eden.supervision.file_store import FileSupervisionStore
from lore_eden.supervision.harness import (
    ReapingSupervisor,
    SupervisorView,
    reaping_supervisor,
    supervisor,
)
from lore_eden.supervision.identity import (
    IdentityProbe,
    NoIdentityProbe,
    ProcessRunner,
    ProcStatIdentity,
    PsIdentity,
    run_command,
)
from lore_eden.supervision.local import (
    LocalProcessBackend,
    SignalGroupReclaim,
)
from lore_eden.supervision.memory_store import InMemorySupervisionStore
from lore_eden.supervision.protocols import (
    ReclaimAuthority,
    SupervisionRecordStore,
    SupervisorBackend,
)
from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    LivenessReason,
    ProbeKind,
    ReclaimedRecord,
    ReclaimOutcome,
    RecordChange,
    SupervisedRecord,
)

__all__ = [
    "FileSupervisionStore",
    "IdentityProbe",
    "InMemorySupervisionStore",
    "Liveness",
    "LivenessAnswer",
    "LivenessReason",
    "LocalProcessBackend",
    "NoIdentityProbe",
    "ProbeKind",
    "ProcStatIdentity",
    "ProcessRunner",
    "PsIdentity",
    "ReapingSupervisor",
    "ReclaimAuthority",
    "ReclaimOutcome",
    "ReclaimedRecord",
    "RecordChange",
    "SignalGroupReclaim",
    "SupervisedRecord",
    "SupervisionRecordStore",
    "SupervisorBackend",
    "SupervisorView",
    "reaping_supervisor",
    "run_command",
    "supervisor",
]
