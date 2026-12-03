"""Where a turn runs, and what is recorded while it does.

Six ideas, each in its own module:

- :mod:`~lore_eden.execution.records` — every value a turn is made of, and
  every enum this package has. A turn is a frozen, JSON-shaped value, which is
  what lets a backend on another host be handed one.
- :mod:`~lore_eden.execution.protocols` — the two seams: one running turn, and
  one kind of execution.
- :mod:`~lore_eden.execution.supervisor` — the deadline loop, above the
  backend, driving a handle.
- :mod:`~lore_eden.execution.local` — a turn as a child of this process. The
  one module here that may spawn.
- :mod:`~lore_eden.execution.container` — a turn in a container, over an
  injected CLI runner. No daemon library is a dependency.
- :mod:`~lore_eden.execution.claims` and
  :mod:`~lore_eden.execution.claim_stores` — the durable intent that a turn is
  in flight, written **before** it starts and only ever cleared afterwards.

The barrel deliberately re-exports neither backend. Importing one pulls a
transport into the graph of everything that imports this package, and the
whole point of the seam is that the layer above a backend does not know which
one it has. It also imports no supervisor, because that reads the host's launch
policy out of :mod:`lore_eden.agents` and this package has to stay importable
from inside it.
"""

from lore_eden.execution.claim_stores import (
    FileTurnClaimStore,
    InMemoryTurnClaimStore,
)
from lore_eden.execution.claims import (
    MAX_RESUME_ATTEMPTS,
    RecoveringTurnRunner,
    SweepAuthority,
    TurnClaimStore,
    TurnRunner,
    recovering_turn_runner,
    turn_runner,
)
from lore_eden.execution.protocols import (
    ExecutionBackend,
    StartedTurn,
    TurnHandle,
)
from lore_eden.execution.records import (
    DEFAULT_HARD_CAP_MULTIPLIER,
    ClaimOutcome,
    ExitReason,
    StagedPaths,
    TimeoutKind,
    TurnClaim,
    TurnPayload,
    TurnResult,
    TurnSpec,
)

__all__ = [
    "DEFAULT_HARD_CAP_MULTIPLIER",
    "MAX_RESUME_ATTEMPTS",
    "ClaimOutcome",
    "ExecutionBackend",
    "ExitReason",
    "FileTurnClaimStore",
    "InMemoryTurnClaimStore",
    "RecoveringTurnRunner",
    "StagedPaths",
    "StartedTurn",
    "SweepAuthority",
    "TimeoutKind",
    "TurnClaim",
    "TurnClaimStore",
    "TurnHandle",
    "TurnPayload",
    "TurnResult",
    "TurnRunner",
    "TurnSpec",
    "recovering_turn_runner",
    "turn_runner",
]
