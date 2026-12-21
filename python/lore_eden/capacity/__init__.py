"""A capacity ledger for one machine, behind storage this package does not own.

Extracted from loregarden, which meters this machine's Docker daemon so
parallel agent runs stop over-subscribing it. The hard part is the seam: a
SQLModel table must not become the interface, so everything published here is
a plain value and the storage is a protocol with three implementations
(memory, files, SQL). Importing it pulls in no database driver —
``SqlCapacityStore`` lives in ``lore_eden.store.sql``.

Walkthrough: ``records`` (values and every enum), ``clock``, ``protocols``
(the seam), ``claims``, ``outcomes``, ``ceiling``, ``docker_source`` (the one
module that spawns a process), ``policies``, ``line`` (the read-side line and
its wait estimate), ``settings``, ``board``, ``memory_store``, ``file_store``.
"""

from __future__ import annotations

from lore_eden.capacity.board import CapacityBoard
from lore_eden.capacity.ceiling import (
    CLASS_WEIGHTS,
    ClaimTooVague,
    ProbeCache,
    derived_ceiling,
    resolve_ceiling,
    resolve_weights,
)
from lore_eden.capacity.claims import Claim
from lore_eden.capacity.clock import as_utc, elapsed, has_passed, utcnow
from lore_eden.capacity.docker_source import DockerInfoSource
from lore_eden.capacity.file_store import LEASE_GLOB, FileCapacityStore
from lore_eden.capacity.memory_store import InMemoryCapacityStore
from lore_eden.capacity.outcomes import (
    BoardStatus,
    CapacityAudit,
    HolderShare,
    PoolStatus,
    QueuePlace,
    QueueStatus,
    ReclaimedLease,
    ReclaimResult,
    ReleaseResult,
    RenewResult,
    Reservation,
    Shortfall,
    WaitEstimate,
    WaitWarrant,
)
from lore_eden.capacity.policies import (  # noqa: E501
    Admission,
    DomainSpec,
    EvenShare,
    FifoQueue,
    GrantPolicy,
    GrantRequest,
    HardCount,
    MixedPolicyClaim,
    PoolFacts,
    floor_to_resolution,
)
from lore_eden.capacity.protocols import (
    CapacityLedgerStore,
    CeilingSource,
    ClaimResult,
    LeaseScan,
    LedgerUnavailable,
    PassRule,
    PoolCharge,
    StrictHeadOfLine,
    names_a_pool_twice,
)
from lore_eden.capacity.records import (
    DEFAULT_LEDGER_NAME,
    DOCKER_POOL_ID,
    HOST_POOL_ID,
    OCCUPYING,
    Calibration,
    CapacityProbe,
    CapacityResource,
    Ceiling,
    CeilingOrigin,
    ClaimOutcome,
    DenialReason,
    EndReason,
    Footprint,
    LeaseRecord,
    LeaseStatus,
    LimitKind,
    OrderGuarantee,
    PoolRecord,
    ProbeOutcome,
    Settlement,
    StatusChange,
    UnreadableLease,
    UnusableLedgerPolicy,
    WaitBasis,
    charged_cpus,
    charged_memory_mb,
)
from lore_eden.capacity.settings import CapacitySettings

__all__ = [
    "CLASS_WEIGHTS", "DEFAULT_LEDGER_NAME", "DOCKER_POOL_ID", "HOST_POOL_ID", "LEASE_GLOB",
    "OCCUPYING",
    "Admission", "BoardStatus", "Calibration", "CapacityAudit", "CapacityBoard",
    "CapacityLedgerStore", "CapacityProbe", "CapacityResource", "CapacitySettings", "Ceiling",
    "CeilingOrigin", "CeilingSource", "Claim", "ClaimOutcome", "ClaimResult", "ClaimTooVague",
    "DenialReason", "DockerInfoSource", "DomainSpec", "EndReason", "EvenShare", "FifoQueue",
    "FileCapacityStore", "Footprint", "GrantPolicy", "GrantRequest", "HardCount", "HolderShare",
    "InMemoryCapacityStore", "LeaseRecord", "LeaseScan", "LeaseStatus", "LedgerUnavailable",
    "LimitKind", "MixedPolicyClaim", "OrderGuarantee", "PassRule", "PoolCharge", "PoolFacts",
    "PoolRecord", "PoolStatus", "ProbeCache", "ProbeOutcome", "QueuePlace", "QueueStatus",
    "ReclaimResult", "ReclaimedLease", "ReleaseResult", "RenewResult", "Reservation",
    "Settlement", "Shortfall", "StatusChange", "StrictHeadOfLine", "UnreadableLease",
    "UnusableLedgerPolicy", "WaitBasis", "WaitEstimate", "WaitWarrant",
    "as_utc", "charged_cpus", "charged_memory_mb", "derived_ceiling", "elapsed",
    "floor_to_resolution", "has_passed", "names_a_pool_twice", "resolve_ceiling",
    "resolve_weights", "utcnow",
]
