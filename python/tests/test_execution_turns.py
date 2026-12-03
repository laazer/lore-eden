"""The deadline loop, stdin closing and permission bridging — the same assertions
against both backends.

AC17-AC19, AC22 and AC26. Criterion 4 asks that the timeout kinds, stdin closing
and permission bridging behave the same wherever a turn runs. The structure is
what delivers it: the loop lives in `execution/supervisor.py`, **above** the
backend, and drives a `TurnHandle`. So this file parameterises one set of
assertions over `LocalSubprocessBackend` and `ContainerBackend` rather than
asking each backend to promise separately.

Both parameters are a **real process boundary**. The container case's `docker`
CLI is faked (`execution_fakes.FakeDocker`), but the attached run launches the
command `docker create` was given as a real child with real pipes, so the
line-at-a-time read, the idle reset, the stdin write and the teardown all run
through `ContainerTurnHandle` against something that can actually block. A
container parameter whose stream was a canned string would make every timeout
assertion here a test of the fake.

The timing numbers are small on purpose and are the ones `test_agent_bridge.py`
already uses: a 0.3s idle budget against a fake agent that emits every 0.02s,
which is a 15-gap margin before the wrong deadline fires.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import pytest
from execution_fakes import FakeDocker, agent_argv, container_backend, local_backend
from lore_eden.agents import PermissionDecision
from lore_eden.agents.bridge import PermissionBridge
from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
from lore_eden.execution.records import TimeoutKind
from lore_eden.execution.supervisor import TurnSupervisor

#: Raised from 0.3s by the implement stage, with no expected value moved. The
#: fake agent is a fresh CPython interpreter, and its worst measured
#: first-line latency on a loaded machine is **2.4s** — so a 0.3s budget is
#: spent on interpreter startup before the agent says anything, and every
#: "it finished cleanly" case in this file can trip the idle deadline instead.
#: That is the failure `test_agent_bridge.py::TestTimeouts` already documents
#: twice and already fixed the same way: widen the budget, which is the only
#: quantity that helps, because a single scheduler stall longer than it trips
#: it however often the agent emits. The `chatty` runs below went from 5s to
#: 30s in step, so the hard ceiling still lands before the agent finishes on
#: its own — which is what those tests are measuring.
IDLE = 1.5


@dataclass
class Harness:
    """One backend, plus whatever has to be cleaned up after it."""

    name: str
    backend: object
    claims: InMemoryTurnClaimStore
    docker: FakeDocker | None = None

    def supervisor(self, *args: str, **kwargs) -> TurnSupervisor:
        kwargs.setdefault("idle_timeout", IDLE)
        return TurnSupervisor(backend=self.backend, argv=agent_argv(*args), **kwargs)

    def bridge(self, *args: str, **kwargs) -> PermissionBridge:
        return PermissionBridge(
            argv=agent_argv(*args), backend=self.backend, idle_timeout=IDLE, **kwargs
        )

    def close(self) -> None:
        if self.docker is not None:
            self.docker.close()


@pytest.fixture(params=["local", "container"])
def harness(request) -> Harness:
    claims = InMemoryTurnClaimStore()
    if request.param == "local":
        built = Harness("local", local_backend(claims), claims)
    else:
        docker = FakeDocker()
        built = Harness("container", container_backend(claims, docker), claims, docker)
    yield built
    built.close()


class RecordingPolicy:
    """Answers a fixed way, and remembers what it was asked."""

    def __init__(self, approved: bool = True, message: str = "") -> None:
        self.approved = approved
        self.message = message
        self.seen: list[str] = []

    def decide(self, request, *, cancelled):
        self.seen.append(request.tool_name)
        return PermissionDecision(approved=self.approved, message=self.message)


# --------------------------------------------------------------------------- #
# AC18 - the two budgets, and which one fired
# --------------------------------------------------------------------------- #


class TestTheTwoBudgets:
    def test_a_turn_that_says_nothing_trips_the_idle_budget(self, harness: Harness) -> None:
        """AC18. The idle budget is what catches a wedged tool, and it has to fire
        on a process producing no output at all — a deadline checked only when a
        line arrives works for every case except the one it exists for."""
        result = harness.supervisor("quiet", "5").run()

        assert result.timed_out is TimeoutKind.IDLE

    def test_a_turn_that_keeps_talking_trips_the_hard_cap_instead(
        self, harness: Harness
    ) -> None:
        """AC18. A process emitting a line every few seconds for ever never trips
        the idle budget; the hard cap is what catches a loop that is busy rather
        than stuck, and the two are reported separately because they diagnose
        different faults."""
        supervisor = harness.supervisor("chatty", "30", hard_cap_multiplier=2.0)

        result = supervisor.run()

        assert result.timed_out is TimeoutKind.HARD

    def test_output_resets_the_idle_budget_but_never_moves_the_hard_deadline(
        self, harness: Harness
    ) -> None:
        """AC18, the pairing — and the reason there are two budgets rather than
        one. The turn runs for longer than a single idle budget *because* it keeps
        talking, and is stopped by the ceiling rather than by the silence timer."""
        started = time.monotonic()
        result = harness.supervisor("chatty", "30", hard_cap_multiplier=3.0).run()
        elapsed = time.monotonic() - started

        assert result.timed_out is TimeoutKind.HARD
        assert elapsed > IDLE, "it was stopped inside one idle budget, so nothing reset"
        assert elapsed < IDLE * 3 + 2.0, elapsed

    def test_a_turn_that_finishes_reports_neither_budget(self, harness: Harness) -> None:
        result = harness.supervisor("ok").run()

        assert result.timed_out is TimeoutKind.NONE
        assert result.returncode == 0

    def test_the_hard_cap_multiplier_the_caller_set_is_the_one_used(
        self, harness: Harness
    ) -> None:
        """AC17. The bridge had the knob and did not forward it, so a host that
        tuned the idle budget got a ceiling six times whatever it picked and no way
        to say otherwise. A 1.0 multiplier makes the two deadlines coincide, and
        the hard one is checked first."""
        result = harness.supervisor("quiet", "5", hard_cap_multiplier=1.0).run()

        assert result.timed_out is TimeoutKind.HARD


# --------------------------------------------------------------------------- #
# AC18 - cancellation is consulted after every read
# --------------------------------------------------------------------------- #


class TestCancellation:
    def test_a_cancelled_turn_stops_without_either_budget_firing(
        self, harness: Harness
    ) -> None:
        result = harness.supervisor("chatty", "5", cancelled=lambda: True).run()

        assert result.cancelled is True
        assert result.timed_out is TimeoutKind.NONE

    def test_it_is_consulted_after_a_line_as_well_as_after_a_timeout(
        self, harness: Harness
    ) -> None:
        """AC18. A cancellation checked only on the silent path cannot stop a
        chatty agent, and a cancellation checked only after a line cannot stop a
        silent one. Both paths are driven: the flag turns true on the first line
        here, and on a timeout in the case above."""
        seen: list[str] = []

        def cancelled() -> bool:
            return bool(seen)

        result = harness.supervisor("chatty", "30", cancelled=cancelled).run(
            on_line=seen.append
        )

        assert result.cancelled is True
        assert seen, "nothing arrived, so the after-a-line path was never taken"

    def test_a_cancelled_turn_is_not_reported_as_ok(self, harness: Harness) -> None:
        result = harness.supervisor("chatty", "5", cancelled=lambda: True).run()

        assert result.ok is False


# --------------------------------------------------------------------------- #
# AC19 - teardown, and the stdin half of criterion 4
# --------------------------------------------------------------------------- #


class TestTeardown:
    def test_a_turn_that_ignores_the_ask_is_insisted_upon(self, harness: Harness) -> None:
        """AC19. Ask, then insist: a CLI agent has children of its own, so
        terminate gives it the chance to take them down — and a refusal to exit
        must not hang the supervisor too. The run returns rather than wedging,
        which is the observable form of "insisted"."""
        started = time.monotonic()

        result = harness.supervisor("quiet", "30").run()

        assert result.timed_out is TimeoutKind.IDLE
        assert time.monotonic() - started < 20.0, "teardown did not insist"

    def test_the_turn_is_gone_once_the_run_returns(self, harness: Harness) -> None:
        """AC19. A supervisor that returned while the child was still running
        would leave a stream nobody reads and a claim nobody clears. Read off the
        handle the run was given, so this is the turn's own state rather than the
        result's summary of it."""
        handles: list[object] = []

        result = harness.supervisor("quiet", "30").run(on_started=handles.append)

        assert result.timed_out is TimeoutKind.IDLE
        assert handles, "the turn never started, so nothing was torn down"
        assert handles[0].returncode is not None, "the turn outlived the run"

    def test_stdin_is_closed_at_the_end_of_a_bridged_turn(self, harness: Harness) -> None:
        """AC19/AC26. The stdin half, over both backends. An agent left with an
        open stdin it is waiting on hangs rather than exits, and closing a pipe
        that is already gone must not fail the run — `close_stdin`'s docstring
        records both halves."""
        outcome = harness.bridge("ask", "Bash", policy=RecordingPolicy()).run()

        assert outcome.result.returncode == 0
        assert outcome.saw_result

    def test_closing_stdin_on_a_turn_that_already_exited_is_not_a_failure(
        self, harness: Harness
    ) -> None:
        """AC19. The agent is gone before the close; there is nothing to signal
        and nothing to fix, and failing the run would report the wrong problem."""
        outcome = harness.bridge("expired").run()

        assert outcome.result.returncode == 0
        assert outcome.ended_silently is True


# --------------------------------------------------------------------------- #
# AC22, AC26 - the bridge reads the same NDJSON wherever the turn ran
# --------------------------------------------------------------------------- #


class TestTheBridgeOutcomeIsTheSameShapeFromBothBackends:
    def test_an_approval_reaches_the_agent_and_comes_back_in_the_stream(
        self, harness: Harness
    ) -> None:
        """AC22/AC26. The handshake is the unforgiving part: the answer has to go
        out while the turn is still running, carrying the request's own id."""
        policy = RecordingPolicy(approved=True)

        outcome = harness.bridge("ask", "Bash", policy=policy).run()

        assert policy.seen == ["Bash"]
        assert "permission was allow" in outcome.result.stdout
        assert outcome.ok

    def test_a_denial_is_sent_rather_than_withheld(self, harness: Harness) -> None:
        """AC26. An agent waiting on an answer that never comes hangs rather than
        exits, so a denial still has to be written."""
        policy = RecordingPolicy(approved=False, message="Not on this run")

        outcome = harness.bridge("ask", "Bash", policy=policy).run()

        assert "permission was deny" in outcome.result.stdout

    def test_the_session_id_and_the_result_event_are_both_read(
        self, harness: Harness
    ) -> None:
        """AC22. The same `parse_stream_line` path on both backends, so the fields
        a caller acts on are populated the same way."""
        outcome = harness.bridge("ok").run()

        assert outcome.session_id == "sess-42"
        assert outcome.saw_result is True
        assert outcome.reported_failure is False

    def test_a_reported_failure_is_distinguished_from_a_bad_exit_code(
        self, harness: Harness
    ) -> None:
        outcome = harness.bridge("fail").run()

        assert outcome.saw_result is True
        assert outcome.reported_failure is True
        assert outcome.ok is False

    def test_an_exit_with_no_result_event_is_not_ok(self, harness: Harness) -> None:
        """AC22. The expired-session shape: prints a login message and exits
        **0**, having produced no stream. Judged on the exit code alone it is
        indistinguishable from a clean run, and a stage would advance on work
        nobody did."""
        outcome = harness.bridge("expired").run()

        assert outcome.saw_result is False
        assert outcome.ok is False
        assert outcome.ended_silently is True

    def test_many_requests_are_answered_in_order(self, harness: Harness) -> None:
        policy = RecordingPolicy(approved=True)

        outcome = harness.bridge("ask-many", "3", policy=policy).run()

        assert policy.seen == ["Tool0", "Tool1", "Tool2"]
        assert "allow,allow,allow" in outcome.result.stdout

    def test_a_timeout_is_reported_through_the_outcome_too(self, harness: Harness) -> None:
        """AC26. The kind travels up unchanged — the bridge does not re-derive it,
        and a host reading `BridgeOutcome.timed_out` sees the same value on both
        backends."""
        outcome = harness.bridge("quiet", "5").run()

        assert outcome.timed_out is TimeoutKind.IDLE
        assert outcome.ok is False


# --------------------------------------------------------------------------- #
# AC17 - the supervisor kept what callers already depend on
# --------------------------------------------------------------------------- #


class TestWhatTheSupervisorKept:
    def test_it_carries_the_fields_the_process_supervisor_published(self) -> None:
        """AC17. The caller-facing fields are unchanged, which is what makes
        criterion 2's existing suites a rename rather than a rewrite."""
        import dataclasses

        fields = {item.name for item in dataclasses.fields(TurnSupervisor)}

        assert {
            "argv",
            "cwd",
            "env_overlay",
            "idle_timeout",
            "hard_cap_multiplier",
            "cancelled",
            "launch_policy",
        } <= fields

    def test_environment_inherits_when_no_policy_was_given(self) -> None:
        """AC17. `None` rather than a copy of `os.environ`: inheriting is not the
        same as being handed a snapshot taken at import time, and the difference
        shows up as a credential the parent set later going missing. That is why
        *no policy* is distinct from a default policy passed explicitly."""
        claims = InMemoryTurnClaimStore()
        supervisor = TurnSupervisor(backend=local_backend(claims), argv=["/bin/true"])

        assert supervisor.environment() is None

    def test_an_overlay_without_a_policy_still_inherits_the_rest(self) -> None:
        """AC17. Overlaid on the parent environment rather than replacing it."""
        claims = InMemoryTurnClaimStore()
        supervisor = TurnSupervisor(
            backend=local_backend(claims),
            argv=["/bin/true"],
            env_overlay={"LORE_EDEN_MARKER": "1"},
        )

        environment = supervisor.environment()

        assert environment is not None
        assert environment["LORE_EDEN_MARKER"] == "1"
        assert "PATH" in environment

    def test_the_launch_policy_is_resolved_on_every_run_and_never_cached(self) -> None:
        """AC17/D7. A policy cached on the instance is a policy a host cannot
        revoke. Counted rather than argued about: the callable is asked once per
        `run()`, so a host that swaps it between runs gets the new one."""
        from lore_eden.agents.launch import LaunchPolicy

        claims = InMemoryTurnClaimStore()
        asked: list[int] = []

        def source() -> LaunchPolicy:
            asked.append(1)
            return LaunchPolicy()

        supervisor = TurnSupervisor(
            backend=local_backend(claims),
            argv=[sys.executable, "-c", "pass"],
            idle_timeout=IDLE,
            launch_policy=source,
        )

        supervisor.run()
        first = len(asked)
        supervisor.run()

        assert first >= 1
        assert len(asked) > first, "the policy was resolved once and cached"

    def test_a_refusal_carries_the_reason_rather_than_an_empty_stderr(self) -> None:
        """AC17. A caller diagnosing a refusal from the streams finds nothing at
        all, which is why `launch_refused` is a field of its own."""
        from lore_eden.agents.launch import LaunchPolicy, PreflightFailed

        def refuse(context) -> None:
            raise PreflightFailed("no agent on this host")

        claims = InMemoryTurnClaimStore()
        supervisor = TurnSupervisor(
            backend=local_backend(claims),
            argv=agent_argv("ok"),
            idle_timeout=IDLE,
            launch_policy=LaunchPolicy(preflight=refuse),
        )

        result = supervisor.run()

        assert result.refused is True
        assert "no agent on this host" in result.launch_refused
        assert result.stdout == ""
        assert result.returncode is None
