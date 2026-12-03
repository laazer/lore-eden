"""Every value a turn is made of, and every enum this package has.

The vocabulary two hosts have to agree on. :class:`TurnSpec` is the unit that
crosses a process — or a machine — boundary, so it is a **frozen, JSON-shaped
value**: no ``Path``, no open file, no handle on anything. A ``Path`` added
"just for ``cwd``" would leave every behavioural test green and the value
uncrossable, which is why ``cwd`` is a string the *backend* interprets rather
than a path the caller dereferences.

The enums all live here, as they do in ``capacity/records.py`` and
``supervision/records.py``: the enum-home gate computes a package's home from
the enums a diff adds, and a package that scattered them would fail it.

Nothing in this module reaches a process, a clock or a database. A record that
spawned would put the probe inside the value it describes, and one that
imported a driver would make every host that handles one install it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType

#: How much longer than the idle budget a turn may take in total.
DEFAULT_HARD_CAP_MULTIPLIER = 6.0


class TimeoutKind(str, Enum):
    """Which budget ran out. Distinct because they diagnose different faults.

    The member *values* are read by ``runner/report.py`` and the convention is
    followed by ``lore_eden/environment.py``; moving the enum's home is in
    scope for this package, changing what it says is not.
    """

    NONE = "none"
    #: Nothing was emitted for the whole idle budget — usually a wedged tool.
    IDLE = "idle"
    #: Still going past the absolute ceiling — usually a loop.
    HARD = "hard"


class ExitReason(str, Enum):
    """How a turn ended, keeping the never-ran shapes apart.

    A refusal, a binary that is not there, an unreachable backend and a turn
    nobody started are four different things to tell a host, and collapsing
    them loses the one it would act on. ``LOST`` is the conservative answer for
    an outcome the backend cannot classify — including one that reported
    success, because ``docker info`` exits **zero** while the daemon is
    unreachable, so a zero is not evidence that a turn ran.
    """

    COMPLETED = "completed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    #: A launch policy said no, so nothing ran.
    REFUSED = "refused"
    #: There was no turn: a missing binary, a create that failed, a payload
    #: that could not be staged.
    NEVER_STARTED = "never_started"
    #: It may have run. Nothing readable says how it ended.
    LOST = "lost"


class ClaimOutcome(str, Enum):
    """What taking a claim answered.

    ``ALREADY_HELD`` and ``HELD_BY_OTHER`` are deliberately separate: a resume
    takes its claim through the same call a fresh start uses, so taking one
    twice has to be ordinary — while another owner's in-flight turn must never
    read as ours to start.
    """

    CLAIMED = "claimed"
    ALREADY_HELD = "already_held"
    HELD_BY_OTHER = "held_by_other"
    EXHAUSTED = "exhausted"


def _frozen(mapping: Mapping[str, str]) -> Mapping[str, str]:
    """A read-only copy, so a value handed around cannot be edited in place."""
    return MappingProxyType(dict(mapping))


@dataclass(frozen=True)
class TurnSpec:
    """One turn, as a value a backend on another host could be handed.

    ``cwd`` and ``argv`` are strings the backend interprets. ``env`` carries
    ``None`` for "pass nothing" — for a local child that is inherit-the-parent,
    for a container it is the image's own environment — which keeps the
    distinction ``environment()`` is built on rather than freezing a snapshot
    of ``os.environ`` into a serializable value.
    """

    turn_id: str
    argv: Sequence[str]
    cwd: str = ""
    env: Mapping[str, str] | None = None
    #: Written to the turn's stdin the moment it is running, verbatim.
    stdin_text: str = ""
    idle_timeout: float = 300.0
    hard_cap_multiplier: float = DEFAULT_HARD_CAP_MULTIPLIER
    #: The caller's own half. Never read by this package.
    labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", _frozen(self.labels))
        if self.env is not None:
            object.__setattr__(self, "env", _frozen(self.env))


@dataclass(frozen=True)
class TurnPayload:
    """The bytes a turn needs that are not in its ``argv``.

    The system prompt's **contents**, not its path. A path is a promise that
    the backend shares a filesystem with whoever built the command, which is
    the assumption this package exists to stop making.
    """

    files: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "files", _frozen(self.files))


@dataclass(frozen=True)
class StagedPaths:
    """Where a backend put a payload, in the two coordinate systems involved.

    ``paths`` is what the *turn* will see and what the argv is built against.
    ``sources`` is where the stager wrote them on its own machine, which is
    meaningful only to the stager — it is how the copy into a container finds
    what to copy, and a backend that needs no copy leaves it empty.
    """

    paths: Mapping[str, str] = field(default_factory=dict)
    sources: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "paths", _frozen(self.paths))
        object.__setattr__(self, "sources", _frozen(self.sources))


@dataclass
class TurnResult:
    """What one turn produced, including the turns that never started.

    A refusal carries empty ``stdout`` and ``stderr`` — there was no turn to
    produce either. ``launch_refused`` is the field to read, not ``stderr``: a
    caller diagnosing a refusal from the streams finds nothing at all.
    """

    returncode: int | None
    stdout: str
    stderr: str
    timed_out: TimeoutKind = TimeoutKind.NONE
    cancelled: bool = False
    #: Why the launch policy refused, or empty. A missing binary also reports
    #: ``returncode=None``, which is why this is a field of its own rather
    #: than something a caller infers.
    launch_refused: str = ""
    #: Sorted names of the variables the sanitizer took out of the turn's
    #: environment. **Names, never values.** A variable the overlay reinstated
    #: is absent here, because the turn received it.
    removed_env: tuple[str, ...] = ()
    #: How it ended, for a host deciding whether to resume. ``LOST`` is the
    #: one that means "ask again"; the others are answers.
    exit_reason: ExitReason = ExitReason.COMPLETED

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and self.timed_out is TimeoutKind.NONE
            and not self.cancelled
        )

    @property
    def refused(self) -> bool:
        """The launch policy said no, so nothing ran."""
        return bool(self.launch_refused)


@dataclass(frozen=True)
class TurnClaim:
    """The durable intent that a turn is in flight.

    Two halves, the same split ``SupervisedRecord`` makes and for the same
    reason. *Which turn* — ``turn_id``, ``backend_id``, ``claimed_at`` — is
    discovery data that can outlive the process it describes, which is exactly
    why none of it proves anything. *Who is running it* — ``owner_token`` — is
    what makes "this claim names the turn I am about to resume" provable.

    There is no ``pid``: a pid in the shared claim makes recovery local-only,
    and a claim written on one host is read by another. What only one backend
    understands goes in ``labels``, which is where a container id and the
    identity token a sweeper re-proves the owner with live.
    """

    turn_id: str
    backend_id: str
    owner_token: str
    claimed_at: datetime
    #: A fresh claim is attempt **1**: the first run is an attempt, so a cap of
    #: ten means ten runs rather than eleven.
    attempts: int = 1
    #: Non-empty once something terminal happened to it — finished, or out of
    #: resume attempts. A turn carrying one is not in flight.
    terminal: str = ""
    labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", _frozen(self.labels))


__all__ = [
    "DEFAULT_HARD_CAP_MULTIPLIER",
    "ClaimOutcome",
    "ExitReason",
    "StagedPaths",
    "TimeoutKind",
    "TurnClaim",
    "TurnPayload",
    "TurnResult",
    "TurnSpec",
]
