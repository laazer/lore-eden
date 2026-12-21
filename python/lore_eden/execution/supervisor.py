"""The deadline loop, above the backend and driving a handle.

The part worth carrying over intact is the timeout model, because the obvious
one is wrong. A single wall-clock deadline kills a long run that is working
perfectly — an agent editing twenty files legitimately takes longer than one
editing two, and there is no number generous enough for the second without
being useless for the first.

So there are two budgets:

**Idle** — the longest the turn may go saying *nothing*. Output is progress, so
any line resets it. This is what actually catches a hung agent, and it is what
a caller's configured timeout means.

**Hard** — an absolute ceiling, a multiple of the idle budget. A turn that
emits a line every few seconds forever would otherwise never trip the idle
deadline. This catches the loop that is busy rather than stuck.

They are reported separately, because they mean different things to whoever
reads the failure: idle is usually a wedged tool, hard is usually a loop.

The loop lives **here**, above the backend, and drives a
:class:`~lore_eden.execution.protocols.TurnHandle`. That is what makes "the
timeout kinds, stdin closing and permission bridging behave the same wherever
a turn runs" a matter of structure rather than a promise each backend makes
separately: there is one loop, and a backend only has to answer a line, a
sentinel and a result.

The launch policy and the environment sanitizer stay above the backend too —
they are the host's business, not the transport's — and the policy is resolved
inside ``run()`` on every call and never cached, because a policy cached on the
instance is a policy a host cannot revoke.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from lore_eden.environment import EnvironmentPolicy, sanitize_environment
from lore_eden.execution.protocols import (
    ExecutionBackend,
    TurnHandle,
    TurnStarted,
)
from lore_eden.execution.records import (
    DEFAULT_HARD_CAP_MULTIPLIER,
    ExitReason,
    StagedPaths,
    TimeoutKind,
    TurnPayload,
    TurnResult,
    TurnSpec,
)

if TYPE_CHECKING:  # pragma: no cover - import-cycle avoidance, see `_policy`
    from lore_eden.agents.launch import LaunchPolicy, LaunchPolicySource

#: How often the loop wakes to check its deadlines while nothing is arriving.
#: Short enough that a timeout is reported promptly, long enough not to spin.
_POLL_INTERVAL_SECONDS = 0.05


def default_backend(**kwargs: object) -> ExecutionBackend:
    """The local subprocess backend, for a caller that named none.

    Imported inside the call rather than at module scope, and that is
    load-bearing twice over. It keeps the transport out of the import graph of
    everything that reaches this module — the permission bridge, the stage
    runner — which is the measurement criterion 5 is written as. And it keeps
    this module from pulling in ``lore_eden.agents``, whose own package
    ``__init__`` imports the bridge, which imports this module: a cycle that
    fails at import time for whichever of the two is asked for first.
    """
    from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
    from lore_eden.execution.local import LocalSubprocessBackend

    return LocalSubprocessBackend(claims=InMemoryTurnClaimStore(), **kwargs)  # type: ignore[arg-type]


@dataclass
class TurnSupervisor:
    """Runs one turn, streaming its output a line at a time.

    ``on_line`` is called for every line as it arrives, which is what lets a
    caller answer a control request mid-turn rather than after it exits.
    """

    argv: list[str]
    #: Where the turn runs. ``None`` means the local subprocess backend, which
    #: is resolved per call so nothing above this module imports a transport.
    backend: ExecutionBackend | None = None
    cwd: Path | None = None
    #: Overlaid on the parent environment rather than replacing it — a turn
    #: with no overlay must keep whatever the supervising process set after
    #: import.
    env_overlay: dict[str, str] = field(default_factory=dict)
    #: Seconds of silence tolerated. Output resets it.
    idle_timeout: float = 300.0
    hard_cap_multiplier: float = DEFAULT_HARD_CAP_MULTIPLIER
    #: Consulted after every read; a true answer ends the turn.
    cancelled: Callable[[], bool] = lambda: False
    #: A policy, or a callable asked for one. Resolved inside ``run()`` on
    #: every call and never cached here, so revoking a policy takes effect on
    #: the next launch. Named ``launch_policy`` rather than ``policy`` because
    #: the bridge already has a ``policy``, and it is a `PermissionPolicy`.
    launch_policy: LaunchPolicySource | None = None
    #: Where the backend already put the turn's payload, or ``None`` for a
    #: turn that needs none. Staged by the **caller**, because the argv is
    #: built against the staged paths and staging twice would leave the command
    #: naming files nothing copied.
    staged: StagedPaths | None = None

    def environment(self) -> dict[str, str] | None:
        """The turn's environment, or None to inherit unchanged.

        None rather than a copy of ``os.environ``: inheriting is not the same
        as being handed a snapshot taken at import time, and the difference
        shows up as a credential the parent set later going missing. That is
        why *no policy* is distinct from a default policy passed explicitly —
        the first inherits, the second sanitizes.
        """
        source = self.launch_policy
        policy = self._policy(source).environment_policy if source is not None else None
        return self._child_environment(policy)[0]

    def run(
        self,
        *,
        stdin_text: str | None = None,
        on_line: Callable[[str], None] | None = None,
        on_started: TurnStarted[TurnHandle] | None = None,
    ) -> TurnResult:
        backend = self.backend if self.backend is not None else default_backend()
        child_env, removed_env, refusal = self._prepare_launch()
        if refusal:
            return TurnResult(
                returncode=None,
                stdout="",
                stderr="",
                launch_refused=refusal,
                removed_env=removed_env,
                exit_reason=ExitReason.REFUSED,
            )

        spec = TurnSpec(
            turn_id=uuid.uuid4().hex,
            argv=list(self.argv),
            cwd=str(self.cwd) if self.cwd else "",
            env=child_env,
            stdin_text=stdin_text or "",
            idle_timeout=self.idle_timeout,
            hard_cap_multiplier=self.hard_cap_multiplier,
        )
        staged = self.staged if self.staged is not None else backend.stage(TurnPayload())
        started = backend.start(spec, staged)
        if started.handle is None:
            return TurnResult(
                returncode=None,
                stdout="",
                stderr=started.detail,
                removed_env=removed_env,
                exit_reason=started.exit_reason or ExitReason.NEVER_STARTED,
            )

        handle = started.handle
        if on_started is not None:
            on_started(handle)

        collected, timed_out, cancelled = self._watch(handle, on_line)
        if timed_out is not TimeoutKind.NONE or cancelled:
            handle.terminate()
        stderr = handle.drain_errors()
        returncode = handle.returncode
        return TurnResult(
            returncode=returncode,
            stdout="".join(collected),
            stderr=stderr,
            timed_out=timed_out,
            cancelled=cancelled,
            removed_env=removed_env,
            exit_reason=_ending(returncode, timed_out, cancelled),
        )

    def _watch(
        self, handle: TurnHandle, on_line: Callable[[str], None] | None
    ) -> tuple[list[str], TimeoutKind, bool]:
        """Follow one running turn until it ends, or a budget does.

        A deadline checked only when output appears cannot fire on a turn
        producing none, which makes it a timeout that works for every case
        except the one it was written for. So the read is given a short poll
        interval and the deadlines are checked whether or not a line arrived.
        """
        started = time.monotonic()
        idle_deadline = started + self.idle_timeout
        hard_deadline = started + self.idle_timeout * self.hard_cap_multiplier

        collected: list[str] = []
        while True:
            line = handle.read_line(_POLL_INTERVAL_SECONDS)
            if line is None:
                return collected, TimeoutKind.NONE, False
            if line:
                collected.append(line)
                if on_line is not None:
                    on_line(line)
                # Output is progress. The idle budget resets; the hard cap
                # never moves, which is the whole reason there are two.
                idle_deadline = time.monotonic() + self.idle_timeout

            now = time.monotonic()
            if self.cancelled():
                return collected, TimeoutKind.NONE, True
            if now >= hard_deadline:
                return collected, TimeoutKind.HARD, False
            if now >= idle_deadline:
                return collected, TimeoutKind.IDLE, False

    # -- the host's half, which stays above the backend --------------------

    def _child_environment(
        self, policy: EnvironmentPolicy | None
    ) -> tuple[dict[str, str] | None, tuple[str, ...]]:
        """The environment to hand the turn, and the names taken out of it.

        The order is load-bearing: ambient base, Layer A, Layer B, then
        ``env_overlay`` **last**. The overlay is the launcher speaking, so it
        outranks both layers — and a variable it reinstated is left out of the
        removed names, because reporting one the turn received would make the
        field actively misleading.
        """
        if policy is None:
            if not self.env_overlay:
                return None, ()
            return {**os.environ, **self.env_overlay}, ()
        sanitized = sanitize_environment(os.environ, policy)
        removed = tuple(
            name for name in sanitized.removed if name not in self.env_overlay
        )
        return {**sanitized.env, **self.env_overlay}, removed

    def _prepare_launch(self) -> tuple[dict[str, str] | None, tuple[str, ...], str]:
        """The turn's environment, what was taken out of it, and any refusal.

        The policy is resolved here, once per call, and thrown away with the
        call. *No source at all* is distinct from a default policy passed
        explicitly — the first inherits the environment unchanged, the second
        sanitizes it — which is what keeps `environment()` returning `None` for
        a supervisor nobody gave a policy to.
        """
        if self.launch_policy is None:
            child_env, removed_env = self._child_environment(None)
            return child_env, removed_env, ""
        policy = self._policy(self.launch_policy)
        child_env, removed_env = self._child_environment(policy.environment_policy)
        return child_env, removed_env, self._refusal(policy, child_env)

    def _refusal(self, policy: LaunchPolicy, child_env: dict[str, str] | None) -> str:
        """Run the host's preflight; return why it refused, or empty to proceed.

        `except Exception` is the contract, not a shortcut, and narrowing it to
        `PreflightFailed` would reintroduce the defect it exists to prevent: a
        preflight that crashed has not established the condition it exists to
        check, so an `OSError` out of a host's repair step must refuse rather
        than escape `run()` into a caller with no try/except. `BaseException`
        is not caught — Ctrl-C during a preflight is not a policy decision.
        """
        if policy.preflight is None:
            return ""
        from lore_eden.agents.launch import LaunchContext

        context = LaunchContext(
            argv=self.argv,
            cwd=self.cwd,
            env=child_env if child_env is not None else dict(os.environ),
        )
        try:
            policy.preflight(context)
        except Exception as exc:  # noqa: BLE001 - see the docstring
            return str(exc) or type(exc).__name__
        return ""

    @staticmethod
    def _policy(source: LaunchPolicySource) -> LaunchPolicy:
        """The policy in force right now.

        Imported inside the call for the cycle `default_backend` names: the
        launch policy lives in ``lore_eden.agents``, whose package
        ``__init__`` imports the bridge, which imports this module.
        """
        from lore_eden.agents.launch import resolve_policy

        return resolve_policy(source)


def _ending(
    returncode: int | None, timed_out: TimeoutKind, cancelled: bool
) -> ExitReason:
    """Which of the endings this was.

    ``LOST`` is the conservative reading of "the turn ran and nothing readable
    says how it ended" — which is the shape a backend gives when the thing it
    would ask has gone. A host acts on ``LOST`` by asking again, so the other
    endings must never be reported as one: resuming a turn that genuinely
    failed is the crash-loop the attempt cap exists to stop.
    """
    if cancelled:
        return ExitReason.CANCELLED
    if timed_out is not TimeoutKind.NONE:
        return ExitReason.TIMED_OUT
    if returncode is None:
        return ExitReason.LOST
    return ExitReason.COMPLETED


__all__ = ["TurnSupervisor", "default_backend"]
