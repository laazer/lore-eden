"""The capacity ledger's values, as plain data.

No database import, no docker import, no ``subprocess`` — enforced by
``test_capacity_packaging.py``. Every enum the package publishes lives here,
which is the house pattern (``store/records.py``, ``workflow/models.py`` and
``instances/models.py`` each hold their own).

``(str, Enum)`` rather than ``StrEnum``: the latter is 3.11+ and this package
floors at 3.10.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

HOST_POOL_ID = "host"
DOCKER_POOL_ID = "docker"

#: Built into the refusal message when the ledger cannot be read, so it must
#: contain none of 'full', 'capacity', 'cpus', 'memory'.
DEFAULT_LEDGER_NAME = "lease ledger"


class LeaseStatus(str, Enum):
    WAITING = "waiting"
    HELD = "held"
    RELEASED = "released"
    ORPHANED = "orphaned"


#: ``ORPHANED`` counts: its containers are confirmed running, so the machine
#: really is that busy and freeing it would over-book a loaded box.
OCCUPYING = (LeaseStatus.HELD, LeaseStatus.ORPHANED)


class EndReason(str, Enum):
    RELEASED = "released"
    TTL_EXPIRED = "ttl_expired"
    PID_GONE = "pid_gone"
    FORCE_RELEASED = "force_released"
    ABANDONED = "abandoned"
    RUN_COMPLETED = "run_completed"


class CeilingOrigin(str, Enum):
    PROBE = "probe"
    STALE_PROBE = "stale_probe"
    CONFIG_OVERRIDE = "config_override"
    UNKNOWN = "unknown"

    @property
    def discovered(self) -> bool:
        """Whether this number was measured off the host.

        A pair with :attr:`operator_set` rather than one boolean, because a
        consumer must be able to see *neither*: on ``UNKNOWN`` nobody measured
        the machine and nobody declared a figure either, so ``not discovered``
        there does not mean an operator chose it.
        """
        return self in (CeilingOrigin.PROBE, CeilingOrigin.STALE_PROBE)

    @property
    def operator_set(self) -> bool:
        """Whether this number was declared rather than discovered.

        True on ``CONFIG_OVERRIDE`` alone. A ``max_leases`` default nobody
        chose counts: it is certainly not read off the host, which is the
        dichotomy being drawn. False on ``UNKNOWN``, where the ``0`` is a
        fail-closed sentinel and claiming an operator asked for zero slots
        would be a lie.
        """
        return self is CeilingOrigin.CONFIG_OVERRIDE


class ProbeOutcome(str, Enum):
    OK = "ok"
    DAEMON_UNREACHABLE = "daemon_unreachable"
    BINARY_MISSING = "binary_missing"
    TIMED_OUT = "timed_out"
    MALFORMED_OUTPUT = "malformed_output"


class Footprint(str, Enum):
    NONE = "none"
    LIGHT = "light"
    SERVICE = "service"
    STACK = "stack"
    HEAVY = "heavy"
    CUSTOM = "custom"


class CapacityResource(str, Enum):
    CPUS = "cpus"
    MEMORY_MB = "memory_mb"
    SLOTS = "slots"


class ClaimOutcome(str, Enum):
    GRANTED = "granted"
    QUEUED = "queued"
    DENIED = "denied"
    UNMETERED = "unmetered"
    LEDGER_UNREACHABLE = "ledger_unreachable"


class UnusableLedgerPolicy(str, Enum):
    PROCEED_UNMETERED = "proceed_unmetered"
    REFUSE = "refuse"


class DenialReason(str, Enum):
    EXCEEDS_CAPACITY = "exceeds_capacity"
    CEILING_UNKNOWN = "ceiling_unknown"
    LEDGER_DISABLED = "ledger_disabled"


class OrderGuarantee(str, Enum):
    """What a domain promises about the order its claimants are served in.

    ``position`` is only meaningful under ``FIFO``. ``RACE`` means the order
    exists but is not the arrival order — out-of-order give-back decides it —
    and ``NONE`` means the domain never queues, so there is no order at all.
    """

    FIFO = "fifo"
    RACE = "race"
    NONE = "none"


class WaitBasis(str, Enum):
    """What a wait estimate was computed from, carried beside the number.

    A number with no basis is two different claims wearing one spelling: a
    forecast from measured holds and an upper bound read off a TTL are not the
    same promise, and an absence for want of history is not an idle line.

    ``TTL_BOUND`` degrades **stickily**. One holder anywhere in a chain
    predicted only from its ``expires_at`` makes the whole chain a bound — a
    chain is no stronger than its weakest link, and reporting it
    ``OBSERVED_LEASE_DURATIONS`` would present a ceiling as a forecast, which
    is the failure this field exists to prevent.
    """

    #: Every holder in the chain was predicted from clean-release history.
    OBSERVED_LEASE_DURATIONS = "observed_lease_durations"
    #: At least one holder had no history and was predicted from ``expires_at``.
    TTL_BOUND = "ttl_bound"
    #: No history and no TTL to bound with. ``seconds`` is ``None``.
    NO_HISTORY = "no_history"
    #: Nothing is waiting, so no history is needed. ``seconds`` is ``0.0``.
    EMPTY_LINE = "empty_line"
    #: The counter pool's policy does not promise ``FIFO``: there is no line to
    #: walk, so neither a place nor a wait is invented. ``seconds`` is ``None``.
    RACE_ORDER = "race_order"


class LimitKind(str, Enum):
    """What kind of limit a threshold is, so a RAM guard is not read as a
    vendor cap and tuned like one."""

    RAM_GUARD = "ram_guard"
    CPU_GUARD = "cpu_guard"
    VENDOR_CAP = "vendor_cap"
    LATENCY = "latency"
    POLICY = "policy"


class Settlement(str, Enum):
    """How one share of a pool's books is accounted for.

    ``EXTERNAL`` is load no lease holds and no release frees, and it is why the
    sum in an audit can close on a board with no holders at all. Without it the
    arithmetic the refusal states would be short by the measured load.
    """

    #: The refused claim's own ask. It holds nothing yet. One per audit.
    REQUESTED = "requested"
    #: Booked, not yet settled: ``settled_*`` is ``None``.
    RESERVED = "reserved"
    #: ``settled_*`` is a number, ``0.0`` included.
    SETTLED = "settled"
    #: Measured load no lease accounts for.
    EXTERNAL = "external"


@dataclass(frozen=True)
class Calibration:
    """Where a threshold's number came from, carried at its declaration.

    A stdlib frozen dataclass rather than a pydantic model so one spelling —
    ``dataclasses.field(metadata={"calibration": ...})`` — reaches both
    ``CapacitySettings`` and every grant policy.

    The three strings are refused blank at construction. "Every threshold is
    calibrated" has to mean more than "every threshold has an object beside
    it", and the cheapest way to look calibrated is an empty one.

    Where a number was never measured here, ``measurement`` says exactly that.
    An invented figure is worse than an admitted absence.
    """

    kind: LimitKind
    #: How the number was arrived at, or that it was not.
    measurement: str
    #: What it was measured on, or that nothing was sampled.
    sample: str
    #: What goes wrong without it.
    guards: str

    def __post_init__(self) -> None:
        blank = [
            name
            for name, value in (
                ("measurement", self.measurement),
                ("sample", self.sample),
                ("guards", self.guards),
            )
            if not value.strip()
        ]
        if blank:
            raise ValueError(
                f"a calibration whose {', '.join(blank)} is blank says nothing; "
                "where the number was never measured, say that"
            )


class CapacityProbe(BaseModel):
    outcome: ProbeOutcome
    ncpu: int = 0
    mem_total_bytes: int = 0
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome is ProbeOutcome.OK


class Ceiling(BaseModel):
    cpus: float
    memory_mb: int
    leases: int
    source: CeilingOrigin
    probed_at: datetime | None = None
    error: str = ""

    @property
    def known(self) -> bool:
        return self.source is not CeilingOrigin.UNKNOWN

    def origin_of(self, resource: CapacityResource) -> CeilingOrigin:
        """Where *this dimension's* number came from.

        One ``source`` field describes three numbers with two provenances;
        :func:`origin_of_resource` is the whole of the difference.
        """
        return origin_of_resource(self.source, resource)


class PoolRecord(BaseModel):
    pool_id: str
    held_cpus: float = 0.0
    held_memory_mb: int = 0
    held_count: int = 0
    ceiling_cpus: float = 0.0
    ceiling_memory_mb: int = 0
    ceiling_leases: int = 0
    ceiling_source: CeilingOrigin = CeilingOrigin.UNKNOWN
    probed_at: datetime | None = None
    probe_error: str = ""
    external_cpus: float = 0.0
    revision: int = 0
    next_position: int = 1


class LeaseRecord(BaseModel):
    lease_id: str
    status: LeaseStatus = LeaseStatus.WAITING
    pool_ids: list[str] = Field(default_factory=lambda: [HOST_POOL_ID])
    holder_label: str = ""
    holder_pid: int | None = None
    holder_pgid: int | None = None
    compose_project: str = ""
    footprint: Footprint = Footprint.CUSTOM
    cpus: float = 0.0
    memory_mb: int = 0
    covered_cpus: float = 0.0
    covered_memory_mb: int = 0
    #: The floor below which a share is no use to this claimant. ``0`` means
    #: **no floor** — any share above the resolution will do. Only a divisible
    #: domain reads these; ``FifoQueue`` and ``HardCount`` grant in full,
    #: queue, or deny, so there is nothing for a floor to bear on.
    minimum_cpus: float = 0.0
    minimum_memory_mb: int = 0
    #: What was actually granted. ``None`` means **the full request** — which
    #: is what every record written before this field existed carries, and what
    #: keeps it charging exactly what it charged then. A ``0.0`` default would
    #: charge all of them nothing.
    granted_cpus: float | None = None
    granted_memory_mb: int | None = None
    #: What the holder reported spending. ``None`` means **reserved, not yet
    #: settled**, which is a different fact from settled at nothing.
    settled_cpus: float | None = None
    settled_memory_mb: int | None = None
    takes_slot: bool = True
    position: int = 0
    ttl_seconds: int = 900
    requested_at: datetime
    granted_at: datetime | None = None
    expires_at: datetime | None = None
    last_renewed_at: datetime | None = None
    released_at: datetime | None = None
    end_reason: EndReason | None = None
    record_version: int = 1
    note: str = ""


class StatusChange(BaseModel):
    """A write to one lease record.

    ``to_status`` is optional so a renewal does not have to name ``HELD`` —
    which is what keeps ``HELD`` written in exactly one function of the board.
    """

    to_status: LeaseStatus | None = None
    granted_at: datetime | None = None
    expires_at: datetime | None = None
    last_renewed_at: datetime | None = None
    released_at: datetime | None = None
    end_reason: EndReason | None = None
    position: int | None = None
    compose_project: str | None = None


class UnreadableLease(BaseModel):
    path: str
    error: str


def origin_of_resource(
    source: CeilingOrigin, resource: CapacityResource
) -> CeilingOrigin:
    """The per-dimension origin, derived from the one stored ``source``.

    Written once and read by both :meth:`Ceiling.origin_of` and
    :meth:`~lore_eden.capacity.outcomes.PoolStatus.origin_of`, because two
    copies of a four-by-three table are two tables to disagree.

    It differs from ``source`` in exactly one cell, and that cell is the
    defect: ``derived_ceiling`` reads ``cpus`` and ``memory_mb`` off the probe
    while ``leases`` comes from ``CapacitySettings.max_leases``, so a probed
    one-cpu machine and a board capped at one slot by configuration are
    otherwise indistinguishable.

    On ``STALE_PROBE`` the slot count stays ``STALE_PROBE``: every number
    there is read back from ``previous``, and claiming ``CONFIG_OVERRIDE``
    would assert the *current* settings where the figure is an earlier
    settings read. On ``UNKNOWN`` every dimension stays ``UNKNOWN``, because
    ``leases=0`` there is a fail-closed sentinel rather than anybody's choice.
    """
    if resource is CapacityResource.SLOTS and source is CeilingOrigin.PROBE:
        return CeilingOrigin.CONFIG_OVERRIDE
    return source


def charged_cpus(record: LeaseRecord) -> float:
    """What this record is on the books for, in cpus, before its cover.

    Three readings, in order, and the order is the whole point:

    * ``settled_cpus`` when it is a number — what the holder reported spending,
      ``0.0`` included. The pool was credited the difference when it was
      settled, so this is what it still holds.
    * ``granted_cpus`` when it is a number — what admission handed out, which
      under a divisible domain is less than the ask.
    * ``cpus`` otherwise — the full request. That is what ``None`` means, and it
      is what every record written before these fields existed carries.

    Lives here, beside the record, because the board charges with it and
    ``totals_over_leases`` reconciles against it. Two copies of this ladder
    would make a pool permanently un-reconcilable the first time they drifted.
    """
    if record.settled_cpus is not None:
        return record.settled_cpus
    if record.granted_cpus is not None:
        return record.granted_cpus
    return record.cpus


def charged_memory_mb(record: LeaseRecord) -> int:
    """The memory half of :func:`charged_cpus`, read the same way."""
    if record.settled_memory_mb is not None:
        return record.settled_memory_mb
    if record.granted_memory_mb is not None:
        return record.granted_memory_mb
    return record.memory_mb
