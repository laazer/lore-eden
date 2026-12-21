"""What a host configures, as one frozen value rather than module globals.

Every numeric field here carries its :class:`~lore_eden.capacity.records.
Calibration` at its declaration — what the number is, how it was arrived at (or
that it was not), and what goes wrong without it. ``test_capacity_calibration.py``
derives the rule rather than listing the fields, so a threshold added later
fails until somebody says where its number came from.

Most of these numbers were **ported from loregarden and never measured**, and
the calibrations say so. An invented figure would be worse than an admitted
absence: the next reader would tune against it.

``domains`` replaces the old ``pool_ids``/``queue_pool_id`` pair. A pool is now
registered with the policy that governs it, and the queue counter moved onto
:class:`~lore_eden.capacity.policies.FifoQueue` where the one line that uses it
lives. A pool no domain names falls under the host's own line, which is how a
host that registers nothing keeps exactly the behaviour it had before domains
existed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from lore_eden.capacity.policies import DomainSpec, FifoQueue
from lore_eden.capacity.records import HOST_POOL_ID, Calibration, LimitKind

#: One instance, shared by every pool that does not name its own policy, so
#: there is exactly one line across the ledger and exactly one counter.
DEFAULT_LINE = FifoQueue(counter_pool_id=HOST_POOL_ID)

_PORTED = "ported from loregarden, never measured here"


@dataclass(frozen=True)
class CapacitySettings:
    ceiling_cpus: float = field(
        default=0.0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.CPU_GUARD,
                measurement=(
                    "not a measurement at all: the operator's override of the "
                    "probed ceiling. Zero means 'do not override', and it and "
                    "ceiling_memory_mb are read as a pair — one number is not a "
                    "ceiling"
                ),
                sample="none taken; whatever the host declares",
                guards=(
                    "a machine whose size cannot be probed, where admission would "
                    "otherwise refuse everything as unmeasured"
                ),
            )
        },
    )
    ceiling_memory_mb: int = field(
        default=0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.RAM_GUARD,
                measurement=(
                    "the memory half of the operator's ceiling override. Zero "
                    "means 'do not override'; read as a pair with ceiling_cpus"
                ),
                sample="none taken; whatever the host declares",
                guards="the same unmeasured machine ceiling_cpus guards",
            )
        },
    )
    max_leases: int = field(
        default=4,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    f"{_PORTED}. Four concurrent holders was the source "
                    "project's default for a developer laptop, chosen as a round "
                    "number rather than read off a run"
                ),
                sample="none taken",
                guards=(
                    "a swarm of claims each small enough to fit the cpu and memory "
                    "ceilings, which together make the machine unusable through "
                    "contention no single dimension can see"
                ),
            )
        },
    )
    headroom: float = field(
        default=0.75,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    f"{_PORTED}. The fraction of a probed machine this ledger is "
                    "willing to book. 0.75 was the source project's figure; no "
                    "run in this repository establishes it"
                ),
                sample="none taken",
                guards=(
                    "booking the whole machine, leaving nothing for the shell, the "
                    "editor and the daemon itself. Clamped at 1.0, because a "
                    "settings typo above one is the over-subscription this ledger "
                    "exists to stop"
                ),
            )
        },
    )
    reserved_cpus: float = field(
        default=0.0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.CPU_GUARD,
                measurement=(
                    "not measured: cpu already spoken for by containers no lease "
                    "will ever account for, which only the host knows about. "
                    "Zero is the honest default for a machine nobody has surveyed"
                ),
                sample="none taken; declared per host",
                guards=(
                    "double-booking cpu that a long-running container outside this "
                    "ledger is already using"
                ),
            )
        },
    )
    reserved_memory_mb: int = field(
        default=0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.RAM_GUARD,
                measurement=(
                    "the memory half of the same reserve, and not measured for the "
                    "same reason. Separate from headroom on purpose: 'how much of "
                    "this machine will I book' and 'how much is already spoken "
                    "for' are different questions, and collapsing them would make "
                    "one of the two unexpressible"
                ),
                sample="none taken; declared per host",
                guards="double-booking memory an unmetered container already holds",
            )
        },
    )
    probe_ttl_seconds: float = field(
        default=60.0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.LATENCY,
                measurement=(
                    f"{_PORTED}. How long a machine-size probe is reused before "
                    "another is spawned. A minute was the source project's figure"
                ),
                sample="none taken",
                guards=(
                    "one `docker info` subprocess per claim, which on a busy board "
                    "costs more than the admission it is informing"
                ),
            )
        },
    )
    default_ttl_seconds: int = field(
        default=900,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    f"{_PORTED}. Fifteen minutes is how long a lease lives when "
                    "its claimant names no span of its own"
                ),
                sample="none taken",
                guards=(
                    "a holder that dies without releasing holding its capacity "
                    "forever, since this ledger cannot stop a container and has "
                    "only the clock to judge an abandoned lease by"
                ),
            )
        },
    )
    poll_after_seconds: int = field(
        default=5,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.LATENCY,
                measurement=(
                    f"{_PORTED}. The hint a queued claimant is given for when to "
                    "ask again. A polling hint only — since the wait warrant "
                    "arrived it is no longer the reason anybody waits"
                ),
                sample="none taken",
                guards=(
                    "a claimant spinning on the ledger, which turns waiting for "
                    "capacity into load of its own"
                ),
            )
        },
    )
    #: Seconds rather than tries, so a slow machine does not turn contention
    #: into a denial.
    claim_contention_budget_seconds: float = field(
        default=10.0,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.LATENCY,
                measurement=(
                    f"{_PORTED}. How long the booking retry keeps re-reading the "
                    "pool while it is moving under it. Expressed in seconds "
                    "rather than in tries, because a count exhausts sooner on a "
                    "slow machine and turns contention into a denial"
                ),
                sample="none taken",
                guards=(
                    "a claim refused because peers were arriving, rather than "
                    "because the machine was full"
                ),
            )
        },
    )
    #: Each pool with the policy that governs it. A pool named by no domain
    #: falls under the host's own line.
    domains: tuple[DomainSpec, ...] = (DomainSpec(HOST_POOL_ID, DEFAULT_LINE),)
    unaccounted: tuple[str, ...] = field(default_factory=tuple)
