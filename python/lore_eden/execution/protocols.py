"""The two seams: what a running turn looks like, and what a backend is.

:class:`TurnHandle` is what the deadline loop and the permission bridge are
handed instead of a process object. Six members, exactly — a seventh is where
a backend-specific escape hatch arrives, and the whole point of the seam is
that the layer above cannot reach one.

:class:`ExecutionBackend` is one kind of execution. A ``Protocol`` rather than
a base class, so a host's own backend satisfies it structurally instead of
having to import this package to inherit from it.

No signature here mentions a process, a container, a host or an image, and
none is annotated ``Any`` — ``Any`` is the live dodge, not a hypothetical one:
the code this package replaced held its process as ``proc: Any``, which
satisfies every structural check while carrying a ``Popen`` across the seam.

``records`` is imported at module scope and never under ``TYPE_CHECKING``, so
``typing.get_type_hints`` resolves. Guarded, the structural tests over these
signatures would raise ``NameError`` and fail as errors rather than as
assertions — a green-to-error change a reader mistakes for a broken harness.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol, TypeVar

from lore_eden.execution.records import (
    ExitReason,
    StagedPaths,
    TurnClaim,
    TurnPayload,
    TurnSpec,
)
from lore_eden.supervision.records import LivenessAnswer


class TurnHandle(Protocol):
    """One running turn, in the only terms the layer above needs."""

    def read_line(self, timeout: float) -> str | None:
        """One line, or a sentinel saying which kind of nothing arrived.

        Three answers, and the two sentinels are the reason this is one method
        rather than a read plus an attribute to race against it:

        * a non-empty ``str`` — one line, including its trailing newline;
        * ``""`` — nothing arrived within ``timeout``, and the turn is still
          going;
        * ``None`` — the output stream has **ended** and will yield nothing
          more, now or on any later call.

        A line is never ``""``, because a pump yields lines with their
        newline. A handle that answered ``None`` for a timeout would make
        every idle budget read as an end-of-stream, and the supervisor would
        report a merely slow turn as finished.
        """

    def write_line(self, text: str) -> bool:
        """Send one line into the turn. ``False`` when it could not be sent.

        Answered rather than raised: a turn that died between a permission
        request and its answer must not raise out of the read loop, because a
        broken pipe reported on top of a failed run names the wrong cause.
        """

    def close_stdin(self) -> None:
        """Signal end-of-input, tolerating an input side that is already gone.

        A turn that has exited leaves nothing to signal and nothing to fix,
        and failing the run because it could not be closed twice would report
        the wrong problem.
        """

    def drain_errors(self) -> str:
        """Everything the turn wrote to its error stream, as a string.

        Always a string, including when there was nothing: a ``None`` from the
        quiet path becomes a ``TypeError`` in whatever concatenates it, on the
        one run that had nothing to report.
        """

    def terminate(self) -> None:
        """Ask the turn to go, then insist.

        A CLI agent has children of its own, so the ask gives it the chance to
        take them down — and a refusal to exit must not hang the supervisor
        too. Calling it twice is ordinary, not an error.
        """

    @property
    def returncode(self) -> int | None:
        """How the turn ended, or ``None`` when nothing readable says.

        A property rather than a field because a container's exit code is not
        known until the daemon is asked, and a field would have to be filled
        in by a writer this seam does not name.
        """


@dataclass(frozen=True)
class StartedTurn:
    """What ``start`` answers, including when there is no turn.

    ``start`` does not raise for a failure it can describe: it answers a
    ``handle`` of ``None`` with the ``exit_reason`` that says which kind of
    never-ran this was and a ``detail`` carrying the message. It raises only
    for a programming error.
    """

    handle: TurnHandle | None = None
    exit_reason: ExitReason | None = None
    detail: str = ""


class SweepAuthority(Protocol):
    """The means to end an orphaned turn, which a caller has to be handed.

    One operation, mirroring ``ReclaimAuthority``: there is no sibling to add
    without a criterion, and a runner that was never given one of these cannot
    reach a turn at all.
    """

    def abandon(self, claim: TurnClaim) -> bool:
        """Give up on the turn this claim names. ``False`` when it could not."""


_Started = TypeVar("_Started", contravariant=True)


class TurnStarted(Protocol[_Started]):
    """Told, once, that the turn is running — and told only the handle.

    Generic so the handle type travels with the callback rather than being
    erased into a bare ``Callable``, which is what let the process object ride
    up this seam unnoticed before.
    """

    def __call__(self, started: _Started, /) -> None: ...


class ExecutionBackend(Protocol):
    """One kind of execution: where a turn runs, and how to sweep after it."""

    backend_id: str

    def stage(self, payload: TurnPayload) -> StagedPaths:
        """Put the payload where the turn will be able to read it.

        Called before ``start``, because the argv is built against the staged
        paths. A backend that shares no filesystem with its caller copies;
        one that does may hand back paths it already had.
        """

    def start(self, spec: TurnSpec, staged: StagedPaths) -> StartedTurn:
        """Record the claim, then start the turn — in that order.

        The claim is durable **before** anything is started, so an eviction, a
        dead host and a killed process all leave the same recoverable
        signature. A claim written afterwards is absent for exactly the window
        recovery exists to cover.
        """

    def owner_liveness(self, claim: TurnClaim) -> LivenessAnswer:
        """Whether the turn this claim names is still that turn.

        Three answers, from ``lore_eden.supervision``'s own vocabulary rather
        than a second one: ``UNKNOWN`` refuses, and a probe failure this
        backend cannot classify is ``UNKNOWN`` rather than rounded to dead.
        Rounding it to dead is how a sweeper ends the live owner.
        """

    def sweep_admission(self) -> AbstractContextManager[bool]:
        """Ask the shared store to admit this process as the one sweeper.

        A context manager, so a sweeper that was admitted gives the admission
        back even when it fails. A ``bool`` rather than an exception, because
        being refused is the **normal** path for every host but one.
        """

    def sweep_authority(self) -> SweepAuthority:
        """The means to end an orphan that ran on this backend."""


__all__ = [
    "ExecutionBackend",
    "StartedTurn",
    "SweepAuthority",
    "TurnHandle",
    "TurnStarted",
]
