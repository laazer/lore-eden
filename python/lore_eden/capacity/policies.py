"""How a domain grants, as a property of the domain rather than of the board.

A pool is registered with a policy — :class:`DomainSpec` — and the board
dispatches on it. Before this, admission was ledger-wide: one line, one rule,
and no place a pool could declare how it hands capacity out. Three policies
ship:

================  ========  ========  ======  ====================
Policy            ``order`` Queues?   Waits?  Reads ``minimum_*``?
================  ========  ========  ======  ====================
``FifoQueue``     FIFO      yes       yes     no
``HardCount``     NONE      never     never   no
``EvenShare``     RACE      yes       yes     yes
================  ========  ========  ======  ====================

``FifoQueue`` is today's behaviour, named for what it already was: strict
head-of-line, one shared counter, the full request or a place in line.

## Stdlib dataclasses, not pydantic models

Deliberate, and load-bearing. Every threshold in this package carries its
provenance at its declaration through
``dataclasses.field(metadata={"calibration": ...})``, which is the same
spelling :class:`~lore_eden.capacity.settings.CapacitySettings` uses. A
``BaseModel`` would need ``Field(json_schema_extra=...)`` instead and split one
rule into two.

## What a policy is not asked to do

**It does not build the wait warrant.** The rule that a claim may only be told
to wait when some currently-occupying lease could end the wait is a statement
about the whole ledger's records, and it is written at the code that builds it
— :meth:`lore_eden.capacity.board.CapacityBoard._warrant_for`. What a policy
says here is the narrower thing it actually knows: :attr:`GrantPolicy.queues`,
whether a claimant of this domain may be parked at all. ``HardCount`` answers
no, which is its whole answer to waiting.

**It does not give capacity back.** A lease records what it was granted, so the
board's existing refund path credits the share rather than the ask by reading
the record. A second copy of that arithmetic here is a second copy to get
wrong.

Nothing in this module reaches storage, spawns a process, or imports a database
driver, which ``test_capacity_packaging.py`` asserts for the package as a whole.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from lore_eden.capacity.records import (
    HOST_POOL_ID,
    Calibration,
    CapacityResource,
    LimitKind,
    OrderGuarantee,
)

#: The granularity a cpu share is floored to. Docker's own: ``--cpus`` is
#: expressed in milli-cpus and nothing below one is expressible to the daemon
#: this ledger meters.
CPU_RESOLUTION = 0.001

#: Memory and slots are whole units. A mebibyte is the smallest figure the
#: ceiling arithmetic carries, and a slot is a count.
MEMORY_RESOLUTION = 1

CALIBRATIONS = {
    "CPU_RESOLUTION": Calibration(
        kind=LimitKind.VENDOR_CAP,
        measurement=(
            "read off Docker's own --cpus granularity: shares are expressed in "
            "milli-cpus, so a figure below 0.001 cannot be asked of the daemon "
            "this ledger meters. Not measured here — it is the vendor's unit"
        ),
        sample="none taken; a unit the daemon defines rather than a number to tune",
        guards=(
            "an unfloored cap/participants sums to a hair above the ceiling across "
            "enough claimants, and a share that rounds up over-books by a "
            "milli-cpu per claimant"
        ),
    ),
    "MEMORY_RESOLUTION": Calibration(
        kind=LimitKind.RAM_GUARD,
        measurement=(
            "the unit the ceiling arithmetic already carries — mebibytes, from "
            "derived_ceiling's MemTotal/MIB. Not measured; it is the smallest "
            "figure a ceiling can state"
        ),
        sample="none taken",
        guards=(
            "a fractional mebibyte share rounds up and over-books the pool by one "
            "mebibyte per claimant, which no ceiling comparison can see"
        ),
    ),
}


class MixedPolicyClaim(ValueError):
    """One claim naming pools that two different policies govern.

    There is no coherent admission answer. An even-share pool would hand back a
    slice and a FIFO pool the whole request, and the store seam books each pool
    in one statement guarded on the revision the previous one moved — so there
    is no way to unwind half of a booking whose two halves disagree about what
    was asked for.

    Two cohorts of the *same* kind are two policies: ``EvenShare(participants=4)``
    and ``EvenShare(participants=8)`` divide one claim two different ways, and
    neither answer is right for both pools. So this is compared by value, not by
    type.

    Today's only multi-pool claim is ``host`` + ``docker``, which share one
    ``FifoQueue`` instance, so nothing in this repository reaches it.
    """


@dataclass(frozen=True)
class PoolFacts:
    """What a policy is told about one pool: its ceiling and what it holds.

    A value rather than a ``PoolRecord``, so a policy cannot reach the cached
    totals it has no business reading — and so the board stays the only thing
    that knows how a pool is stored.
    """

    pool_id: str
    ceiling_cpus: float = 0.0
    ceiling_memory_mb: int = 0
    ceiling_leases: int = 0
    #: How many of the ceiling's slots are taken right now.
    occupying_count: int = 0


@dataclass(frozen=True)
class GrantRequest:
    """One claim, priced, against the pools it names."""

    pools: tuple[PoolFacts, ...]
    cpus: float = 0.0
    memory_mb: int = 0
    minimum_cpus: float = 0.0
    minimum_memory_mb: int = 0
    takes_slot: bool = True


@dataclass(frozen=True)
class Admission:
    """What a policy says about one claim, before anything is booked.

    ``admitted`` false is a refusal **now** — not a place in line — and it
    carries the pool and the dimension it is about so the board can derive the
    audit from the right set of books. A refusal audited against the cpu books
    for a claim that was short of memory reads as a machine short of something
    it has plenty of.
    """

    admitted: bool
    #: What to book. Under a divisible domain this is the share, which may be
    #: less than the ask; the ask stays on the record either way.
    cpus: float = 0.0
    memory_mb: int = 0
    pool_id: str = ""
    resource: CapacityResource | None = None
    reason: str = ""


@runtime_checkable
class GrantPolicy(Protocol):
    """How one domain decides what a claimant gets."""

    @property
    def order(self) -> OrderGuarantee:
        """What this domain promises about the order claimants are served in."""

    @property
    def order_reason(self) -> str:
        """Why, in words, whenever the order is not ``FIFO``.

        A reservation reporting ``position == 0`` with no explanation is the
        same silence a meaningless position number is.
        """

    @property
    def queues(self) -> bool:
        """Whether a claimant of this domain may be parked at all."""

    def counter_pool(self, pool_ids: Sequence[str]) -> str:
        """Which pool's counter hands out this claim's place in line."""

    def admit(self, request: GrantRequest) -> Admission:
        """What this claimant gets, or that it is refused now."""


@dataclass(frozen=True)
class FifoQueue:
    """Today's behaviour, named for what it already was.

    Strict head-of-line over one counter: the full request or a place in line,
    and the line is served head first. ``host`` and ``docker`` register against
    **one shared instance**, which is what keeps exactly one line and exactly
    the position numbers this board produced before the policy seam existed.

    ``minimum_*`` is inert here. The grant is the whole request, so there is
    nothing for a floor to bear on.
    """

    counter_pool_id: str = HOST_POOL_ID

    @property
    def order(self) -> OrderGuarantee:
        return OrderGuarantee.FIFO

    @property
    def order_reason(self) -> str:
        return "claimants are served in the order they arrived, head of the line first"

    @property
    def queues(self) -> bool:
        return True

    def counter_pool(self, pool_ids: Sequence[str]) -> str:
        return self.counter_pool_id

    def admit(self, request: GrantRequest) -> Admission:
        return Admission(True, cpus=request.cpus, memory_mb=request.memory_mb)


@dataclass(frozen=True)
class HardCount:
    """A fixed number of indivisible slots. Over the count is refused at once.

    Never queues and never waits, which is the whole of its answer to both: a
    claimant told to wait for a slot would be waiting on a number that does not
    move with load, and a denial it can act on now is the honest answer.

    Not to be confused with ``CapacitySettings.max_leases``, which is the
    *ceiling's* slot count for the whole pool. This is a count a domain
    declares for itself.
    """

    slots: int = field(
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    "not measured and not measurable: it is the operator's own "
                    "declaration of how many indivisible slots this domain has. "
                    "Every value is as valid as the host's reason for it"
                ),
                sample="none taken; declared per domain at registration",
                guards=(
                    "an unbounded count of concurrent holders of something that "
                    "cannot be shared — a licence seat, a device, a lane"
                ),
            )
        }
    )

    def __post_init__(self) -> None:
        if self.slots < 0:
            raise ValueError(f"slots={self.slots} is not a count of anything")

    @property
    def order(self) -> OrderGuarantee:
        return OrderGuarantee.NONE

    @property
    def order_reason(self) -> str:
        return (
            "this domain never queues, so there is no line to hold a place in: a "
            "claim over the slot count is refused at once"
        )

    @property
    def queues(self) -> bool:
        return False

    def counter_pool(self, pool_ids: Sequence[str]) -> str:
        return ""

    def admit(self, request: GrantRequest) -> Admission:
        taken = 1 if request.takes_slot else 0
        for pool in request.pools:
            if pool.occupying_count + taken > self.slots:
                return Admission(
                    False,
                    pool_id=pool.pool_id,
                    resource=CapacityResource.SLOTS,
                    reason=(
                        f"{pool.pool_id} has {pool.occupying_count} of {self.slots} "
                        "slots taken, and a slot cannot be shared"
                    ),
                )
        return Admission(True, cpus=request.cpus, memory_mb=request.memory_mb)


@dataclass(frozen=True)
class EvenShare:
    """A divisible pool, split evenly at launch rather than first-come.

    For each resource the claim prices above zero::

        even  = floor_to_resolution(cap / participants)
        share = min(requested, even)
        GRANT share   if share >= max(minimum, resolution)
        DENY  + audit otherwise

    **There is no ``max(minimum, ...)`` term inside the share.** With one, eight
    claimants whose floor is 2.0 are each admitted at 2.0 against a ceiling of
    8.0 — sixteen booked against eight — and admission falls back to arrival
    order, which is the exact defect this policy exists to remove. Without it
    the shares of ``participants`` claimants can never sum above the cap, and a
    claimant whose floor is above its even share is told so.

    ``participants`` is a **divisor**, not an admission bound: it says how to
    divide the ceiling, not how many claimants will arrive. More than that many
    is refused by the booking guard, so the number is a promise the consumer
    makes rather than one this ledger enforces.

    Under-utilisation is not a defect here. A claimant wanting less than its
    share leaves the remainder unused; reallocating it is max-min fair
    progressive filling, a refinement this policy deliberately does not attempt.

    Slots are not divided. A slot is a count, taken whole or not at all —
    ``HardCount`` is the policy for metering those.

    The order is ``RACE``: give-back happens whenever a holder settles or
    releases, in no relation to the order claimants arrived, so which waiting
    claimant runs on next is a race rather than a line.
    """

    participants: int = field(
        metadata={
            "calibration": Calibration(
                kind=LimitKind.POLICY,
                measurement=(
                    "not measured: it is the cohort size the consumer declares at "
                    "registration. The ledger cannot discover it, and dividing by "
                    "'claimants seen so far' would be first-come wearing a "
                    "different hat"
                ),
                sample="none taken; declared per domain at registration",
                guards=(
                    "a first-come admission in which whoever arrives first and "
                    "asks largest takes the pool and everybody after it waits"
                ),
            )
        }
    )

    def __post_init__(self) -> None:
        if self.participants < 1:
            raise ValueError(
                f"participants={self.participants} is not a cohort; the share is "
                "the ceiling divided by it, so it must be at least one"
            )

    @property
    def order(self) -> OrderGuarantee:
        return OrderGuarantee.RACE

    @property
    def order_reason(self) -> str:
        return (
            "shares are given back whenever a holder settles or releases, in no "
            "relation to the order claimants arrived, so which claimant runs on "
            "next is a race rather than a place in a line"
        )

    @property
    def queues(self) -> bool:
        return True

    def counter_pool(self, pool_ids: Sequence[str]) -> str:
        return pool_ids[0] if pool_ids else HOST_POOL_ID

    def admit(self, request: GrantRequest) -> Admission:
        cpus = request.cpus
        memory_mb = request.memory_mb
        if cpus > 0:
            pool_id, even = self._narrowest(
                request,
                lambda pool: floor_to_resolution(pool.ceiling_cpus / self.participants),
            )
            share = min(cpus, even)
            if share < max(request.minimum_cpus, CPU_RESOLUTION):
                return Admission(
                    False,
                    pool_id=pool_id,
                    resource=CapacityResource.CPUS,
                    reason=(
                        f"an even share of {pool_id} between {self.participants} is "
                        f"{even} cpus, below this claim's floor of "
                        f"{max(request.minimum_cpus, CPU_RESOLUTION)}"
                    ),
                )
            cpus = share
        if memory_mb > 0:
            pool_id, even_mb = self._narrowest(
                request, lambda pool: pool.ceiling_memory_mb // self.participants
            )
            share_mb = int(min(memory_mb, even_mb))
            if share_mb < max(request.minimum_memory_mb, MEMORY_RESOLUTION):
                return Admission(
                    False,
                    pool_id=pool_id,
                    resource=CapacityResource.MEMORY_MB,
                    reason=(
                        f"an even share of {pool_id} between {self.participants} is "
                        f"{even_mb} MB, below this claim's floor of "
                        f"{max(request.minimum_memory_mb, MEMORY_RESOLUTION)}"
                    ),
                )
            memory_mb = share_mb
        return Admission(True, cpus=cpus, memory_mb=memory_mb)

    def _narrowest(self, request: GrantRequest, share_of) -> tuple[str, float]:
        """The pool whose even share is smallest, since the share has to fit all of them.

        A claim naming two pools of one even-share domain is bounded by the
        tighter of the two: a share that fits only the wider pool would be
        refused at the booking and reported as contention.
        """
        if not request.pools:
            return ("", 0.0)
        pool_id, amount = min(
            ((pool.pool_id, share_of(pool)) for pool in request.pools),
            key=lambda item: item[1],
        )
        return (pool_id, amount)


@dataclass(frozen=True)
class DomainSpec:
    """One pool, and the policy that governs it."""

    pool_id: str
    policy: GrantPolicy


def floor_to_resolution(value: float, resolution: float = CPU_RESOLUTION) -> float:
    """``value`` rounded **down** to a whole number of ``resolution`` steps.

    Down, never to-nearest: rounding up over-books by one step per claimant,
    and the sum-never-exceeds-the-cap invariant is what makes an even share
    safe to hand out without re-reading the pool.

    The epsilon is against binary representation, not against arithmetic error.
    ``0.001`` is not exact, so ``1.0 / 0.001`` lands a hair above ``1000`` on
    one input and a hair below on the next; without it an even share of exactly
    one cpu floors to ``0.999``.
    """
    if value <= 0 or resolution <= 0:
        return 0.0
    steps = math.floor(value / resolution + 1e-9)
    return steps * resolution


def policy_for(domains: Sequence[DomainSpec], pool_ids: Sequence[str]) -> GrantPolicy:
    """The one policy governing every pool this claim names.

    A pool nobody registered is governed by the default line, which is how a
    host that names no domains at all keeps the behaviour it had before domains
    existed.

    Compared by **value**: two cohorts of different sizes are the same class and
    two different policies, and a registry comparing types would miss it.
    """
    registered = {spec.pool_id: spec.policy for spec in domains}
    default = _default_line(domains)
    chosen = [registered.get(pool_id, default) for pool_id in pool_ids] or [default]
    first = chosen[0]
    straddled = [policy for policy in chosen[1:] if policy != first]
    if straddled:
        raise MixedPolicyClaim(
            f"a claim naming {', '.join(pool_ids)} straddles {len(straddled) + 1} "
            "differently governed domains, which have no single admission answer"
        )
    return first


def _default_line(domains: Sequence[DomainSpec]) -> GrantPolicy:
    """The policy an unregistered pool falls under: the host's own line, shared.

    The shared instance matters. Two equal-but-separate ``FifoQueue`` values
    compare equal, so this is about the counter rather than identity — every
    unregistered pool queues on ``host``'s counter, which is the one line this
    ledger had before domains existed.
    """
    for spec in domains:
        if spec.pool_id == HOST_POOL_ID:
            return spec.policy
    return FifoQueue(counter_pool_id=HOST_POOL_ID)
