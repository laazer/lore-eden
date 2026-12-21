"""Running an agent and answering what it asks for.

This is the loop: spawn, read the stream, and when a tool asks permission, put
the question to the host's policy and write the answer back down the agent's
stdin. Everything specific — who approves, what they are allowed to approve,
what gets recorded — belongs to the policy.

The reason it is worth having at all, rather than each host writing it: the
handshake is unforgiving in ways that are invisible until they bite. A response
must carry the request's own id. An approval with an empty ``updatedInput``
silently strips the agent's arguments. A denial still has to be *sent*, because
an agent waiting on an answer that never comes hangs rather than exits. And the
answer has to go out while the turn is still running, which means writing into
it from inside the read loop.

Nothing here knows how the turn runs. What it holds is a
:class:`~lore_eden.execution.protocols.TurnHandle` — not the process object it
used to hold, and not an ``Any`` standing in for one, which is how that object
rode up this seam while every structural check stayed green. A handle with no
pipes and no pid is enough to drive this loop, which is the claim.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lore_eden.agents.launch import LaunchPolicySource
from lore_eden.agents.policy import PermissionDecision, PermissionPolicy, deny_all
from lore_eden.agents.protocol import (
    ToolPermissionRequest,
    build_control_response,
    build_user_message,
    extract_permission_request,
    parse_stream_line,
    result_payload_status,
    session_id_from,
)
from lore_eden.execution.protocols import ExecutionBackend, TurnHandle
from lore_eden.execution.records import (
    DEFAULT_HARD_CAP_MULTIPLIER,
    StagedPaths,
    TimeoutKind,
    TurnResult,
)
from lore_eden.execution.supervisor import TurnSupervisor


@dataclass
class BridgeOutcome:
    """What happened, in terms a caller can act on."""

    result: TurnResult
    #: Session the agent announced, for a later resume. Empty when it did not.
    session_id: str = ""
    #: True when the agent emitted a result event saying it failed.
    reported_failure: bool = False
    #: True when the agent emitted a result event at all.
    #:
    #: An agent that never reports a result did not finish, whatever its exit
    #: code says. This is the shape an expired `claude` OAuth session takes: it
    #: prints a login message and **exits 0**, having produced no stream. Judged
    #: on the exit code alone that is indistinguishable from a clean run, and a
    #: stage would advance on work nobody did.
    saw_result: bool = False
    #: Every request put to the policy, with what was decided.
    decisions: list[tuple[ToolPermissionRequest, PermissionDecision]] = field(
        default_factory=list
    )

    @property
    def ok(self) -> bool:
        return self.result.ok and self.saw_result and not self.reported_failure

    @property
    def ended_silently(self) -> bool:
        """Exited cleanly having reported nothing — the expired-session shape.

        Separated from a plain failure because the remedy is different: this is
        almost always an authentication problem on the host, not something the
        agent did, and a caller that retries it will get the same silence.
        """
        return self.result.ok and not self.saw_result

    @property
    def timed_out(self) -> TimeoutKind:
        return self.result.timed_out


@dataclass
class PermissionBridge:
    """Drives one agent run, answering its permission requests.

    The policy defaults to refusing everything. An unconfigured bridge that
    approved would let an agent run tools nobody decided to allow, with nothing
    saying so — the worst of the available behaviours.
    """

    argv: list[str]
    cwd: Path | None = None
    env_overlay: dict[str, str] = field(default_factory=dict)
    policy: PermissionPolicy = field(default_factory=deny_all)
    idle_timeout: float = 300.0
    #: How many idle budgets a run may take in total before the hard cap stops
    #: it. Forwarded to the supervisor, which has always had the knob — the
    #: bridge just did not pass it on, so a host that tuned the idle budget got
    #: a ceiling six times whatever it picked and no way to say otherwise.
    hard_cap_multiplier: float = DEFAULT_HARD_CAP_MULTIPLIER
    #: Consulted between lines and while the policy blocks.
    cancelled: Callable[[], bool] = lambda: False
    #: Called for every decoded message, for a host that wants telemetry.
    on_message: Callable[[dict[str, Any]], None] | None = None
    #: What a denial says when the policy gives no message of its own.
    denial_default: str = "Denied"
    #: Forwarded to the supervisor untouched. `launch_policy`, not `policy`:
    #: that name is taken above, by a `PermissionPolicy`, which decides what a
    #: running agent may do rather than whether it may start.
    launch_policy: LaunchPolicySource | None = None
    #: Where the turn runs. ``None`` leaves the choice to the supervisor, which
    #: resolves it per call — so this module names no transport and loads none.
    backend: ExecutionBackend | None = None
    #: Where the turn's payload was staged, if it has one. Staged by whoever
    #: built the argv, because the command names the staged paths.
    staged: StagedPaths | None = None

    def run(self, *, stdin_text: str | None = None) -> BridgeOutcome:
        supervisor = TurnSupervisor(
            argv=self.argv,
            backend=self.backend,
            cwd=self.cwd,
            env_overlay=self.env_overlay,
            idle_timeout=self.idle_timeout,
            hard_cap_multiplier=self.hard_cap_multiplier,
            cancelled=self.cancelled,
            launch_policy=self.launch_policy,
            staged=self.staged,
        )

        state = _RunState()

        def consume(line: str) -> None:
            payload = parse_stream_line(line)
            if payload is None:
                return
            if self.on_message is not None:
                self.on_message(payload)

            session = session_id_from(payload)
            if session:
                state.session_id = session

            finished, failed = result_payload_status(payload)
            if finished:
                state.saw_result = True
            if finished and failed:
                state.reported_failure = True

            request = extract_permission_request(payload)
            if request is None:
                return
            decision = self.policy.decide(request, cancelled=self.cancelled)
            state.decisions.append((request, decision))
            state.pending_responses.append(
                build_control_response(
                    request_id=request.request_id,
                    approved=decision.approved,
                    message=decision.message,
                    updated_input=decision.updated_input,
                    denial_default=self.denial_default,
                )
            )
            self._flush(state)

        def started(running: TurnHandle) -> None:
            state.handle = running

        result = supervisor.run(stdin_text=stdin_text, on_line=consume, on_started=started)

        if state.handle is not None:
            # An agent left waiting on input it will never get hangs rather
            # than exits, and closing something already gone is not a failure.
            state.handle.close_stdin()

        return BridgeOutcome(
            result=result,
            session_id=state.session_id,
            reported_failure=state.reported_failure,
            saw_result=state.saw_result,
            decisions=state.decisions,
        )

    def _flush(self, state: _RunState) -> None:
        """Write queued responses into the running turn.

        Queued and flushed rather than written inline, and the handle answers
        whether it sent rather than raising: a turn that died between the
        request and the answer must not raise out of the read loop — the run
        has already failed, and a broken pipe on top of it names the wrong
        cause.
        """
        handle = state.handle
        if handle is None:
            return
        while state.pending_responses:
            message = state.pending_responses.pop(0)
            if not handle.write_line(json.dumps(message)):
                # The agent is gone. Put nothing back: there is no one to
                # answer, and retrying would spin.
                state.pending_responses.clear()
                return

    def steer(self, state: _RunState, prompt: str) -> bool:
        """Send a message into a running agent. False when it could not be sent."""
        handle = state.handle
        if handle is None:
            return False
        return handle.write_line(
            json.dumps(build_user_message(prompt, session_id=state.session_id))
        )


@dataclass
class _RunState:
    handle: TurnHandle | None = None
    session_id: str = ""
    reported_failure: bool = False
    saw_result: bool = False
    pending_responses: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[tuple[ToolPermissionRequest, PermissionDecision]] = field(
        default_factory=list
    )
