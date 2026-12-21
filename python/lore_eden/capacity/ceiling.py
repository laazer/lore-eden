"""Where the ceiling came from, carried with the number.

Four outcomes rather than a number and a shrug, because the remediations
differ. A probe that fails is not a machine with no capacity and it is not a
machine with infinite capacity — it is a machine nobody has measured, and
admission refuses on it.

A stale measurement keeps its **earlier** ``probed_at``. With ``now`` there, a
payload quoting it reads as a measurement just taken.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from lore_eden.capacity.clock import elapsed
from lore_eden.capacity.records import (
    Calibration,
    CapacityProbe,
    Ceiling,
    CeilingOrigin,
    Footprint,
    LimitKind,
)
from lore_eden.capacity.settings import CapacitySettings

MIB = 1024 * 1024

#: The named sizes, and the only thing a caller may name instead of a price.
CLASS_WEIGHTS: dict[Footprint, tuple[float, int]] = {
    Footprint.LIGHT: (0.5, 512),
    Footprint.SERVICE: (1.0, 1024),
    Footprint.STACK: (2.0, 4096),
    Footprint.HEAVY: (4.0, 8192),
}

CALIBRATIONS = {
    # One entry for the whole table rather than eight. Four named sizes with
    # one provenance; calibrating each number separately would say the same
    # sentence eight times and invite them to drift apart.
    "CLASS_WEIGHTS": Calibration(
        kind=LimitKind.POLICY,
        measurement=(
            "ported from loregarden, never measured here. The four sizes are "
            "round numbers a caller can name instead of pricing a claim — a "
            "light tool, a service, a compose stack, a heavy suite — and the "
            "figures were chosen to read sensibly against a developer laptop "
            "rather than read off any run"
        ),
        sample="none taken",
        guards=(
            "a caller pricing its own claim with no idea of the machine, which is "
            "how an unpriced claim arrives as a silent default and under-books "
            "exactly the claims most likely to be large"
        ),
    )
}


class ClaimTooVague(ValueError):
    """A claim the board cannot price: no size, half a size, or an impossible one.

    Half a price is as much of an error as none: a silent default under-books
    the machine on exactly the claims whose caller did not think about size —
    the ones most likely to be large.

    A *negative* price is the same error wearing the opposite sign, and it is
    the worse of the two. A negative charge is a booking that increases the
    free total, so one claim priced ``cpus=-10.0`` against a 2.0-cpu ceiling
    hands the machine eight cpus it does not have and the next two claims, each
    the size of the whole ceiling, are both granted. Clamping the *refund* at
    zero does not reach it, because it arrives through the booking.
    """


def resolve_weights(
    footprint: Footprint, *, cpus: float = 0.0, memory_mb: int = 0
) -> tuple[float, int]:
    if cpus < 0 or memory_mb < 0:
        raise ClaimTooVague(
            f"a claim priced {cpus} cpus and {memory_mb} MB names a negative price, "
            "which would book capacity the machine does not have"
        )
    if cpus and memory_mb:
        return (cpus, memory_mb)
    if cpus or memory_mb:
        raise ClaimTooVague(
            f"a claim priced {cpus} cpus and {memory_mb} MB names only half a price"
        )
    if footprint in CLASS_WEIGHTS:
        return CLASS_WEIGHTS[footprint]
    raise ClaimTooVague(f"footprint {footprint.value!r} carries no weights of its own")


def derived_ceiling(
    probe: CapacityProbe, *, settings: CapacitySettings, now: datetime
) -> Ceiling:
    """The probed machine, less the headroom fraction and the reserve.

    Headroom is "how much of this machine am I willing to book"; the reserve is
    "how much is already spoken for by containers no lease will ever account
    for". Collapsing them would make one of the two unexpressible.

    Both are clamped, and each clamp answers a misconfiguration that is
    otherwise silent:

    * **Headroom above 1.0** books more than the machine has — the
      over-subscription this whole ledger exists to stop, reached by a settings
      typo rather than by a race. A fraction above one is read as one.
    * **A reserve larger than the machine** drives the arithmetic negative, and
      a negative ceiling is marked ``PROBE``, reads as *known*, and refuses
      every claim with ``EXCEEDS_CAPACITY``. So a misconfiguration reports as a
      full machine — the one confusion this package forbids everywhere else.
      The floor is zero: a measured board with no room, which is honest.
    """
    booked_fraction = min(settings.headroom, 1.0)
    cpus = probe.ncpu * booked_fraction - settings.reserved_cpus
    memory_mb = (
        int(probe.mem_total_bytes / MIB * booked_fraction) - settings.reserved_memory_mb
    )
    return Ceiling(
        cpus=max(cpus, 0.0),
        memory_mb=max(memory_mb, 0),
        leases=settings.max_leases,
        source=CeilingOrigin.PROBE,
        probed_at=now,
    )


class ProbeCache:
    """One cached probe, held on the board instance rather than in a module global.

    A deliberate behaviour change from the source project, which caches in a
    module global: two boards in one process there share one ceiling. The cost
    is one more probe per board, bounded by the TTL.
    """

    def __init__(self, ttl_seconds: float) -> None:
        self.ttl_seconds = ttl_seconds
        self._answer: CapacityProbe | None = None
        self._taken_at: datetime | None = None

    def get(self, source, *, now: datetime) -> CapacityProbe:
        fresh = (
            self._answer is not None
            and self._taken_at is not None
            and elapsed(self._taken_at, now) <= timedelta(seconds=self.ttl_seconds)
        )
        if fresh and self._answer is not None:
            return self._answer
        self._answer = source.probe()
        self._taken_at = now
        return self._answer


def resolve_ceiling(
    *,
    settings: CapacitySettings,
    now: datetime,
    source=None,
    previous: Ceiling | None = None,
    cache: ProbeCache | None = None,
) -> Ceiling:
    """The four-rung ladder: override, probe, stale probe, unknown."""
    if settings.ceiling_cpus and settings.ceiling_memory_mb:
        # Both or neither. One number is not a ceiling, and treating it as one
        # would enforce a limit in a dimension the operator never named.
        return Ceiling(
            cpus=settings.ceiling_cpus,
            memory_mb=settings.ceiling_memory_mb,
            leases=settings.max_leases,
            source=CeilingOrigin.CONFIG_OVERRIDE,
        )
    probe = None
    if source is not None:
        probe = cache.get(source, now=now) if cache is not None else source.probe()
    if probe is not None and probe.ok:
        return derived_ceiling(probe, settings=settings, now=now)
    error = probe.error if probe is not None else "no ceiling source is configured"
    if previous is not None and previous.known:
        return Ceiling(
            cpus=previous.cpus,
            memory_mb=previous.memory_mb,
            leases=previous.leases,
            source=CeilingOrigin.STALE_PROBE,
            probed_at=previous.probed_at,
            error=error,
        )
    # Fail closed: a ledger that admits freely because it cannot see the
    # machine is worse than one that says it cannot see it.
    return Ceiling(
        cpus=0.0, memory_mb=0, leases=0, source=CeilingOrigin.UNKNOWN, error=error
    )
