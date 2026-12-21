"""What a caller asks for, and what it says to do when the board is unreadable.

``on_unusable_ledger`` has **no default**. That is the mechanism for the
ticket's own wording — "the caller's response to it is a declared property of
the claim rather than a default" — and ``kw_only`` is what turns the omission
into a ``TypeError`` at construction rather than a validation error later.

The three extra fields (``covered_cpus``, ``covered_memory_mb``,
``takes_slot``) and ``PassRule`` are the only seams this package carries for
the host it was extracted from. A fourth one found later is a finding against
the spec, not something to invent during implementation.
"""

from __future__ import annotations

from dataclasses import dataclass

from lore_eden.capacity.records import HOST_POOL_ID, Footprint, UnusableLedgerPolicy


@dataclass(frozen=True, kw_only=True)
class Claim:
    holder_label: str
    on_unusable_ledger: UnusableLedgerPolicy
    pool_ids: tuple[str, ...] = (HOST_POOL_ID,)
    footprint: Footprint = Footprint.CUSTOM
    cpus: float = 0.0
    memory_mb: int = 0
    #: The floor below which a share is no use to this claimant. ``0`` means
    #: **no floor**: any share above the resolution will do. Read only by a
    #: divisible domain — ``FifoQueue`` and ``HardCount`` grant the whole
    #: request, queue, or deny, so there is nothing for a floor to bear on.
    minimum_cpus: float = 0.0
    minimum_memory_mb: int = 0
    #: What this claim's own children already booked, and so must not be
    #: charged for twice.
    covered_cpus: float = 0.0
    covered_memory_mb: int = 0
    #: Whether it occupies one of the ceiling's lease slots at all.
    takes_slot: bool = True
    ttl_seconds: int | None = None
    holder_pid: int | None = None
    holder_pgid: int | None = None
    compose_project: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        """Refuse a claim whose own numbers cannot be honoured.

        Three of them, each measured against an earlier version of this
        package which accepted all three:

        * a **negative price** books capacity the machine does not have, and
          the two claims after it, each the size of the whole ceiling, were
          both granted;
        * a **negative amount already covered** is the same thing by another
          route, since the charge is the price less the cover;
        * a **non-positive TTL** either grants a lease whose ``expires_at`` is
          already in the past — reclaimable the instant it exists, so a slot
          that churns rather than one that is held — or gets quietly replaced
          by the host default, which means the one caller who thought about
          the number is the one whose number is ignored. ``None`` is how a
          caller asks for the host default, and it stays the only way.

        Refused here rather than at the board because it is a property of the
        claim, not of the machine: no board state makes any of the three
        answerable, so there is nothing to queue and nothing to deny.
        """
        if self.cpus < 0 or self.memory_mb < 0:
            raise ValueError(
                f"a claim priced {self.cpus} cpus and {self.memory_mb} MB names a "
                "negative price, which would book capacity the machine does not have"
            )
        if self.minimum_cpus < 0 or self.minimum_memory_mb < 0:
            raise ValueError(
                f"a claim declaring a floor of {self.minimum_cpus} cpus and "
                f"{self.minimum_memory_mb} MB names a negative floor; 0 is how a "
                "claim says it has none"
            )
        if self.covered_cpus < 0 or self.covered_memory_mb < 0:
            raise ValueError(
                f"a claim declaring {self.covered_cpus} cpus and "
                f"{self.covered_memory_mb} MB already covered names a negative cover"
            )
        if self.ttl_seconds is not None and self.ttl_seconds <= 0:
            raise ValueError(
                f"ttl_seconds={self.ttl_seconds} is not a span of time a lease can "
                "be held for; pass None to take the host default"
            )
