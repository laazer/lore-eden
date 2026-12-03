"""Launch policy at the process boundary: preflight, refusal, re-read, result.

Mocked, none of this would prove anything. The supervisor has no test file of
its own today and its only existing coverage patches it out entirely
(`test_agent_bridge.py:206,219`), so every claim here that a launch did or did
not happen is made against a real child process - a refused launch is proven by
a filesystem trace that is absent, and a strip is proven by asking the child
what it inherited.

Requirement ids (R1, R2, R8, R9's process half, R10) refer to the spec artifact
`aca16333-a51e-4a8c-b596-28e01e50b98c`.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from lore_eden.agents import (
    CredentialMode,
    EnvironmentPolicy,
    LaunchContext,
    LaunchPolicy,
    PermissionBridge,
    PreflightFailed,
    allow_all,
)
from lore_eden.agents import launch as launch_module
from lore_eden.agents.launch import resolve_policy
from lore_eden.agents.prompts import StaticPrompt
from lore_eden.execution import TimeoutKind, TurnResult
from lore_eden.execution.supervisor import TurnSupervisor
from lore_eden.instances.registry import ENV_INSTANCE_ID, ENV_REGISTRY_DIR
from lore_eden.runner import AgentBinding, AgentRegistry, StageRunner
from lore_eden.workflow import WorkflowCursor
from lore_eden.workflow.models import WorkflowStageDef

REPO_PYTHON = Path(__file__).resolve().parents[1]
FAKE_AGENT = REPO_PYTHON / "tests" / "fake_agent.py"
AGENTS_INIT = REPO_PYTHON / "lore_eden" / "agents" / "__init__.py"
LAUNCH_SOURCE = Path(launch_module.__file__)
PYTHON_README = REPO_PYTHON / "README.md"

#: The longest a fake-agent run in this file is allowed to take. Short, so a
#: wedged child fails the suite rather than hanging it; generous enough that a
#: loaded machine does not turn a correctness test into a timing test.
QUICK = 20.0


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #


class Preflight:
    """A host preflight that records what it was handed, and optionally raises."""

    def __init__(self, raises: BaseException | None = None) -> None:
        self.raises = raises
        self.seen: list[LaunchContext] = []

    def __call__(self, context: LaunchContext) -> None:
        self.seen.append(context)
        if self.raises is not None:
            raise self.raises

    @property
    def calls(self) -> int:
        return len(self.seen)


class CountingSource:
    """A policy source that counts how often it was asked, and can be revoked."""

    def __init__(self, policy: LaunchPolicy) -> None:
        self.policy = policy
        self.calls = 0

    def __call__(self) -> LaunchPolicy:
        self.calls += 1
        return self.policy


def tracing_argv(sentinel: Path) -> list[str]:
    """A command whose running leaves a trace on disk and nothing else.

    The trace is the evidence for R2.3: `launch_refused` being set proves the
    library took the refusal branch, and only an absent file proves no process
    was started.
    """
    code = f"import pathlib; pathlib.Path({str(sentinel)!r}).write_text('ran')"
    return [sys.executable, "-c", code]


def agent_argv(*args: str) -> list[str]:
    return [sys.executable, str(FAKE_AGENT), *args]


def supervisor(*args: str, **kwargs) -> TurnSupervisor:
    kwargs.setdefault("idle_timeout", QUICK)
    return TurnSupervisor(argv=agent_argv(*args), **kwargs)


def echoed_environment(stdout: str) -> dict[str, str]:
    """The `env` event the env-echo child printed."""
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if payload.get("type") == "env":
            return payload["env"]
    raise AssertionError(f"the child printed no env event: {stdout!r}")


@pytest.fixture
def clean_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither boundary variable set, so a strip assertion is about the test's own.

    Both are real variables this repo sets in launched children
    (`instances/manager.py:168-174`), so a suite run from inside one would
    otherwise see a removal the test did not cause.
    """
    monkeypatch.delenv(ENV_INSTANCE_ID, raising=False)
    monkeypatch.delenv(ENV_REGISTRY_DIR, raising=False)


# --------------------------------------------------------------------------- #
# R1 - the library owns when the preflight runs
# --------------------------------------------------------------------------- #


class TestPreflightIsCalled:
    """R1. Once per launch, after the environment is computed, before Popen."""

    def test_the_preflight_runs_exactly_once_for_one_run(self) -> None:
        """R1.1. Once per `run()`, not once per supervisor and not once per line."""
        preflight = Preflight()

        result = supervisor("ok", launch_policy=LaunchPolicy(preflight=preflight)).run()

        assert preflight.calls == 1
        assert result.ok

    def test_the_context_carries_the_argv_and_cwd_the_child_will_get(
        self, tmp_path: Path
    ) -> None:
        """R1.2."""
        preflight = Preflight()
        argv = agent_argv("ok")

        TurnSupervisor(
            argv=argv,
            cwd=tmp_path,
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(preflight=preflight),
        ).run()

        context = preflight.seen[0]
        assert list(context.argv) == argv
        assert context.cwd == tmp_path

    def test_the_context_env_is_already_sanitized(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R1.3, first half. Calling the preflight before the strip would be wrong.

        A host that is handed an environment the child never receives cannot
        check the child's environment, which is the only thing a preflight is
        for.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")
        preflight = Preflight()

        supervisor("ok", launch_policy=LaunchPolicy(preflight=preflight)).run()

        assert ENV_INSTANCE_ID not in preflight.seen[0].env

    def test_the_context_env_is_already_overlaid(self) -> None:
        """R1.3, second half. The overlay is applied last and the host sees it."""
        preflight = Preflight()

        supervisor(
            "ok",
            env_overlay={"X": "1"},
            launch_policy=LaunchPolicy(preflight=preflight),
        ).run()

        assert preflight.seen[0].env["X"] == "1"

    def test_a_host_preflight_can_assert_on_path(self) -> None:
        """R1.3's scenario. The sanitizer must not have taken `PATH` away.

        Written as a preflight that actually asserts, so the test fails through
        the refusal path if `PATH` is missing rather than through a bare
        membership check that says nothing about what a host can do.
        """

        def require_path(context: LaunchContext) -> None:
            if "PATH" not in context.env:
                raise PreflightFailed("no PATH")

        result = supervisor("ok", launch_policy=LaunchPolicy(preflight=require_path)).run()

        assert result.launch_refused == ""
        assert result.ok

    def test_a_preflight_that_returns_permits_the_launch(self) -> None:
        """R1.4. Returning anything at all, without raising, is consent."""

        def chatty(context: LaunchContext) -> None:
            return None

        result = supervisor("ok", launch_policy=LaunchPolicy(preflight=chatty)).run()

        assert result.returncode == 0
        assert result.refused is False

    def test_no_preflight_is_the_default_and_permits_the_launch(self) -> None:
        """R1.5. `preflight=None` is a default that lets the launch through."""
        assert LaunchPolicy().preflight is None

        result = supervisor("ok", launch_policy=LaunchPolicy()).run()

        assert result.ok

    def test_the_context_env_is_what_the_child_actually_receives(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R1.3's real claim, which the recorded-context assertions cannot make.

        R1.3 is tested above against what the preflight was handed. That proves
        the context was built correctly - not that the child gets the same
        thing. Two separate computations (one for the context, one for `Popen`)
        would satisfy every other R1 test and hand the host an environment that
        is a fiction, which is the one failure mode that makes a preflight
        actively dangerous: it would pass a check about a child that does not
        exist. Asked of a real child, through the overlay-outranks-Layer-A case
        so the comparison has something in it that the strip did not decide.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")
        preflight = Preflight()
        names = [ENV_INSTANCE_ID, "PATH", "LORE_EDEN_PROFILE"]
        monkeypatch.setenv("LORE_EDEN_PROFILE", "from-parent")

        result = TurnSupervisor(
            argv=agent_argv("env-echo", *names),
            idle_timeout=QUICK,
            env_overlay={ENV_INSTANCE_ID: "child"},
            launch_policy=LaunchPolicy(preflight=preflight),
        ).run()

        context_env = preflight.seen[0].env
        assert echoed_environment(result.stdout) == {
            name: context_env[name] for name in names if name in context_env
        }
        assert context_env[ENV_INSTANCE_ID] == "child"
        assert context_env["LORE_EDEN_PROFILE"] == "from-parent"

    def test_the_context_is_frozen(self) -> None:
        """A value the host reads, not a mutable handle on the launch.

        R1's risk note says a host that mutates the underlying dict is out of
        contract and that nothing should defend against it in code. The frozen
        dataclass is what makes that a contract rather than a hope - and it
        costs one assertion to stop `LaunchContext` becoming mutable later.
        """
        import dataclasses

        preflight = Preflight()
        supervisor("ok", launch_policy=LaunchPolicy(preflight=preflight)).run()

        with pytest.raises(dataclasses.FrozenInstanceError):
            preflight.seen[0].argv = []  # type: ignore[misc]

    def test_the_preflight_runs_again_on_a_second_run(self) -> None:
        """R1.1 from the other side: once per launch, not once per supervisor.

        `calls == 1` after one run also passes for a preflight that runs only
        the first time. A `_preflighted` flag on the supervisor is the natural
        way to write that bug, and it would make every launch after the first
        ungated - which is R8's failure wearing R1's clothes.
        """
        preflight = Preflight()
        sup = supervisor("ok", launch_policy=LaunchPolicy(preflight=preflight))

        sup.run()
        sup.run()

        assert preflight.calls == 2

    def test_the_launch_module_takes_no_filesystem_or_product_dependency(self) -> None:
        """R1.6. A callback, not data - and the imports are how that is enforced.

        A declarative preflight (a list of paths that must exist) would put a
        filesystem dependency inside the library and still could not express a
        host's repair step. `Path` is allowed, for typing `cwd` only.
        """
        imported: set[str] = set()
        for node in ast.walk(ast.parse(LAUNCH_SOURCE.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)

        assert "shutil" not in imported
        assert "os" not in imported
        assert "os.path" not in imported
        assert "subprocess" not in imported
        lore_eden_imports = {name for name in imported if name.startswith("lore_eden")}
        assert lore_eden_imports <= {"lore_eden.environment"}


# --------------------------------------------------------------------------- #
# R2 - a failing preflight refuses, fail-closed
# --------------------------------------------------------------------------- #


class TestPreflightFailureRefuses:
    """R2. Any exception refuses, `run()` does not raise, no process starts."""

    def test_the_librarys_own_exception_refuses(self, tmp_path: Path) -> None:
        """R2.1."""
        sentinel = tmp_path / "ran"
        result = TurnSupervisor(
            argv=tracing_argv(sentinel),
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(preflight=Preflight(PreflightFailed("no workspace"))),
        ).run()

        assert "no workspace" in result.launch_refused
        assert result.returncode is None
        assert result.ok is False
        assert result.refused is True

    def test_an_unexpected_exception_refuses_identically(self, tmp_path: Path) -> None:
        """R2.2. The criterion, and the reason the handler is not keyed to a type.

        A preflight that crashed has not established the condition it exists to
        check. A contract keyed to `PreflightFailed` would let an `OSError` out
        of a host's repair step escape `run()` and skip the refusal path - which
        is the `degrading to launching anyway` the ticket forbids, or worse an
        unhandled crash in a caller that has no try/except.
        """
        sentinel = tmp_path / "ran"
        result = TurnSupervisor(
            argv=tracing_argv(sentinel),
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(preflight=Preflight(OSError("disk gone"))),
        ).run()

        assert result.launch_refused
        assert result.returncode is None
        assert result.ok is False
        assert result.refused is True

    def test_the_command_never_runs(self, tmp_path: Path) -> None:
        """R2.3. Proven by observation: the trace the command leaves is absent.

        The positive control is the point. Without it, an argv that could never
        have written the sentinel would pass this test, and the assertion would
        be about nothing.
        """
        sentinel = tmp_path / "ran"
        argv = tracing_argv(sentinel)

        permitted = TurnSupervisor(argv=argv, idle_timeout=QUICK).run()
        assert permitted.returncode == 0
        assert sentinel.exists(), "the control did not run; the argv proves nothing"
        sentinel.unlink()

        refused = TurnSupervisor(
            argv=argv,
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(preflight=Preflight(PreflightFailed("nope"))),
        ).run()

        assert refused.refused is True
        assert not sentinel.exists()

    def test_an_exception_with_no_message_still_names_itself(self) -> None:
        """R2.4. An empty reason would be a refusal nobody can diagnose."""
        result = supervisor(
            "ok", launch_policy=LaunchPolicy(preflight=Preflight(OSError()))
        ).run()

        assert result.launch_refused
        assert "OSError" in result.launch_refused

    def test_keyboard_interrupt_is_not_swallowed(self) -> None:
        """R2's boundary. `Exception` is caught; `BaseException` is not.

        Catching `BaseException` would make Ctrl-C during a preflight look like
        a policy refusal.
        """
        with pytest.raises(KeyboardInterrupt):
            supervisor(
                "ok", launch_policy=LaunchPolicy(preflight=Preflight(KeyboardInterrupt()))
            ).run()

    def test_system_exit_is_not_swallowed(self) -> None:
        """R2's other `BaseException`, and the spec names it alongside Ctrl-C.

        `except Exception` gets both right; `except BaseException` gets both
        wrong. Only `KeyboardInterrupt` was pinned, so a handler narrowed to
        `(Exception, SystemExit)` - which a reviewer might ask for, reasoning
        that a host calling `sys.exit` in a preflight means to refuse - would
        pass the suite while turning a deliberate interpreter shutdown into a
        launch that merely did not happen.
        """
        with pytest.raises(SystemExit):
            supervisor(
                "ok", launch_policy=LaunchPolicy(preflight=Preflight(SystemExit(2)))
            ).run()

    def test_refused_is_false_for_a_success(self) -> None:
        """R2.5."""
        assert supervisor("ok").run().refused is False

    def test_refused_is_false_when_a_permissive_policy_ran(self) -> None:
        """R2.5 with a policy in play, which is the case the others omit.

        Every other R2.5 test runs with no `launch_policy` at all, so all of
        them pass against a `refused` derived from `launch_policy is not None`
        or set whenever a preflight was called. A non-zero exit under a policy
        that permitted the launch is a failed run, not a refused one, and a host
        that cannot tell them apart retries the one retrying cannot fix.
        """
        preflight = Preflight()

        result = supervisor("crash", launch_policy=LaunchPolicy(preflight=preflight)).run()

        assert preflight.calls == 1
        assert result.returncode == 3
        assert result.refused is False
        assert result.launch_refused == ""

    def test_refused_is_false_for_a_non_zero_exit(self) -> None:
        """R2.5."""
        result = supervisor("crash").run()

        assert result.returncode == 3
        assert result.refused is False

    def test_refused_is_false_for_a_timeout(self) -> None:
        """R2.5."""
        result = supervisor("quiet", "10", idle_timeout=0.4).run()

        assert result.timed_out is TimeoutKind.IDLE
        assert result.refused is False

    def test_refused_is_false_for_a_cancellation(self) -> None:
        """R2.5."""
        result = supervisor("quiet", "10", cancelled=lambda: True).run()

        assert result.cancelled is True
        assert result.refused is False

    def test_refused_is_false_for_a_missing_binary(self, tmp_path: Path) -> None:
        """R2.5, and the reason `launch_refused` is a field of its own.

        A missing binary and a refusal both carry `returncode=None`. If
        `refused` were derived from the return code the two would be
        indistinguishable, and a host would retry the one case retrying cannot
        fix.
        """
        result = TurnSupervisor(
            argv=[str(tmp_path / "no-such-binary")], idle_timeout=QUICK
        ).run()

        assert result.returncode is None
        assert result.refused is False
        assert result.launch_refused == ""

    def test_the_exception_type_is_importable_from_the_package(self) -> None:
        """R2.6. A host that wants a clean message needs the name."""
        from lore_eden.agents import PreflightFailed as exported

        assert exported is PreflightFailed
        assert issubclass(PreflightFailed, Exception)

    def test_a_refusal_carries_no_output(self) -> None:
        """Documented in the result's docstring: read `launch_refused`, not stderr."""
        result = supervisor(
            "ok", launch_policy=LaunchPolicy(preflight=Preflight(PreflightFailed("x")))
        ).run()

        assert result.stdout == ""
        assert result.stderr == ""


# --------------------------------------------------------------------------- #
# R8 - the policy is re-read every launch
# --------------------------------------------------------------------------- #


def refusing_policy(reason: str = "revoked") -> LaunchPolicy:
    return LaunchPolicy(preflight=Preflight(PreflightFailed(reason)))


class TestPolicyIsResolvedPerRun:
    """R8. A revoked policy stops applying from the next launch, not the next process."""

    def test_a_policy_value_resolves_to_itself(self) -> None:
        """R8.1."""
        policy = LaunchPolicy(environment_policy=EnvironmentPolicy(boundary_keys=("X",)))

        assert resolve_policy(policy) is policy

    def test_a_callable_source_is_called(self) -> None:
        """R8.2."""
        policy = LaunchPolicy()

        assert resolve_policy(lambda: policy) is policy

    def test_none_resolves_to_a_default_policy(self) -> None:
        """R8.3. One launch path, not two."""
        assert resolve_policy(None) == LaunchPolicy()

    def test_a_policy_is_not_itself_callable(self) -> None:
        """R8's trap. `resolve_policy` uses `callable()`, so `__call__` must not exist.

        `isinstance` is forbidden on touched non-test lines by
        `py_organization_check.py:236-292`, so the value/source split is made
        with `callable()`. A `LaunchPolicy.__call__` added later would make
        every policy value look like a source; this fails first.
        """
        assert not callable(LaunchPolicy())

    def test_a_revoked_policy_refuses_the_next_launch(self, tmp_path: Path) -> None:
        """R8.4. Two `run()` calls on one supervisor, which is the whole claim.

        A test that built a second supervisor would pass against an
        implementation that resolved the policy in `__init__` and cached it -
        i.e. against the defect.
        """
        sentinel = tmp_path / "ran"
        source = CountingSource(LaunchPolicy())
        sup = TurnSupervisor(
            argv=tracing_argv(sentinel), idle_timeout=QUICK, launch_policy=source
        )

        first = sup.run()
        assert first.returncode == 0
        assert sentinel.exists()
        sentinel.unlink()

        source.policy = refusing_policy("revoked")
        second = sup.run()

        assert second.refused is True
        assert "revoked" in second.launch_refused
        assert not sentinel.exists()

    def test_a_restored_policy_permits_the_next_launch(self, tmp_path: Path) -> None:
        """R8.5. The converse, because a cache could be keyed on the refusal."""
        sentinel = tmp_path / "ran"
        source = CountingSource(refusing_policy("not yet"))
        sup = TurnSupervisor(
            argv=tracing_argv(sentinel), idle_timeout=QUICK, launch_policy=source
        )

        first = sup.run()
        assert first.refused is True
        assert not sentinel.exists()

        source.policy = LaunchPolicy()
        second = sup.run()

        assert second.refused is False
        assert second.returncode == 0
        assert sentinel.exists()

    def test_a_changed_environment_policy_applies_to_the_next_launch(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R8.4 for the half of `LaunchPolicy` the revocation tests never read.

        R8.4 and R8.5 both swing the policy's `preflight`, so both pass against
        an implementation that re-reads the policy for the preflight and caches
        the computed child environment on the instance - or computes it once in
        `__post_init__`. The environment is the other half of the policy and the
        half with a real cache temptation, since building it means walking the
        whole ambient environment on every launch. Asked of a real child, twice,
        on one supervisor.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")
        stripping = LaunchPolicy()
        permissive = LaunchPolicy(environment_policy=EnvironmentPolicy(boundary_keys=()))
        source = CountingSource(stripping)
        sup = TurnSupervisor(
            argv=agent_argv("env-echo", ENV_INSTANCE_ID),
            idle_timeout=QUICK,
            launch_policy=source,
        )

        first = sup.run()
        assert echoed_environment(first.stdout) == {}
        assert first.removed_env == (ENV_INSTANCE_ID,)

        source.policy = permissive
        second = sup.run()

        assert echoed_environment(second.stdout) == {ENV_INSTANCE_ID: "parent"}
        assert second.removed_env == ()

    def test_the_source_is_asked_exactly_once_per_run(self) -> None:
        """R8.6. Zero would mean cached; several would mean resolved in a loop."""
        source = CountingSource(LaunchPolicy())
        sup = supervisor("ok", launch_policy=source)

        sup.run()
        assert source.calls == 1

        sup.run()
        assert source.calls == 2

    def test_the_supervisor_keeps_no_resolved_policy(self) -> None:
        """R8.7. Nothing on the instance may hold the resolved policy between runs."""
        source = CountingSource(LaunchPolicy())
        sup = supervisor("ok", launch_policy=source)
        before = set(sup.__dict__)

        sup.run()

        assert set(sup.__dict__) == before
        holders = [
            name for name, value in sup.__dict__.items() if isinstance(value, LaunchPolicy)
        ]
        assert holders == []

    def test_the_field_is_named_launch_policy(self) -> None:
        """R8's name collision. `bridge.py:97` already has a `policy`.

        Two fields called `policy` on one dataclass is the kind of bug nobody
        finds by reading, so the name is pinned by a test.
        """
        import dataclasses

        assert "launch_policy" in {f.name for f in dataclasses.fields(TurnSupervisor)}
        assert "launch_policy" in {f.name for f in dataclasses.fields(PermissionBridge)}


# --------------------------------------------------------------------------- #
# R9 - the result names what was removed
# --------------------------------------------------------------------------- #


class TestRemovedEnvOnTheResult:
    """R9, at the result. The sanitizer's half is in `test_agent_environment.py`."""

    def test_a_stripped_variable_is_named_on_the_result(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R9.1."""
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")

        result = supervisor("ok", launch_policy=LaunchPolicy()).run()

        assert result.removed_env == (ENV_INSTANCE_ID,)

    def test_no_removed_value_reaches_the_result_repr(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R9.3. Scoped to the values of removed variables, deliberately.

        `TurnResult` is a plain dataclass whose repr includes `stdout`, and
        the env-echo child prints surviving variables there - so an assertion
        over every value in the base would fail by design. A removed variable
        cannot be echoed by the child, which is what makes this assertion sound.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent-sentinel-9f3a")

        result = supervisor("ok", launch_policy=LaunchPolicy()).run()

        assert result.removed_env == (ENV_INSTANCE_ID,)
        assert "parent-sentinel-9f3a" not in repr(result)

    def test_an_overlaid_boundary_key_survives_and_is_not_reported_removed(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R9.4. Both halves, because either alone is passable by the wrong code.

        Reporting a variable as removed when the child received it would make
        the field actively misleading - which is worse than not having it.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")

        result = TurnSupervisor(
            argv=agent_argv("env-echo", ENV_INSTANCE_ID),
            idle_timeout=QUICK,
            env_overlay={ENV_INSTANCE_ID: "child"},
            launch_policy=LaunchPolicy(),
        ).run()

        assert echoed_environment(result.stdout) == {ENV_INSTANCE_ID: "child"}
        assert result.removed_env == ()

    def test_nothing_removed_with_no_policy_and_no_overlay(self) -> None:
        """R9.5, first half. No policy means no sanitizing, so nothing to report."""
        assert supervisor("ok").run().removed_env == ()

    def test_nothing_removed_by_a_policy_that_removes_nothing(self) -> None:
        """R9.5, second half."""
        empty = LaunchPolicy(environment_policy=EnvironmentPolicy(boundary_keys=()))

        assert supervisor("ok", launch_policy=empty).run().removed_env == ()

    def test_the_overlay_outranks_layer_b(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """R9.6. The ordering claim from Layer B's side: base, A, B, overlay last.

        Asserted as `SECRET_TOKEN` being absent from `removed_env` rather than
        as `removed_env == ()`: the base here is the real ambient environment,
        which may legitimately carry other credential-shaped names, and an
        exact-emptiness assertion over it would be a flake. The exact-empty
        case is covered at the sanitizer, where the base is the test's own.
        """
        monkeypatch.setenv("SECRET_TOKEN", "x")
        scrubbing = LaunchPolicy(
            environment_policy=EnvironmentPolicy(credential_mode=CredentialMode.SCRUB)
        )

        result = TurnSupervisor(
            argv=agent_argv("env-echo", "SECRET_TOKEN"),
            idle_timeout=QUICK,
            env_overlay={"SECRET_TOKEN": "y"},
            launch_policy=scrubbing,
        ).run()

        assert echoed_environment(result.stdout) == {"SECRET_TOKEN": "y"}
        assert "SECRET_TOKEN" not in result.removed_env

    def test_a_bridge_caller_reaches_it_through_the_result(
        self, clean_boundary: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R9.7. Through `outcome.result`, with no new field on `BridgeOutcome`.

        A second copy of the names on the outcome would be a second thing to
        keep in sync for no new information.
        """
        import dataclasses

        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")

        outcome = PermissionBridge(
            argv=agent_argv("ok"),
            policy=allow_all(),
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(),
        ).run()

        assert outcome.result.removed_env == (ENV_INSTANCE_ID,)
        from lore_eden.agents import BridgeOutcome

        assert "removed_env" not in {f.name for f in dataclasses.fields(BridgeOutcome)}

    def test_the_default_result_reports_nothing_removed(self) -> None:
        """A `TurnResult` built the old way still works, and claims nothing."""
        result = TurnResult(returncode=0, stdout="", stderr="")

        assert result.removed_env == ()
        assert result.launch_refused == ""
        assert result.refused is False


# --------------------------------------------------------------------------- #
# R10 - the inherit contract, and the strip at the process boundary
# --------------------------------------------------------------------------- #


class TestInheritContract:
    """R10. `None` still means inherit, and the strip is observable in a child."""

    def test_no_policy_and_no_overlay_still_inherits(self) -> None:
        """R10.1. `None`, not a snapshot of `os.environ`.

        Returning `{**os.environ}` would snapshot at import time and lose a
        credential the parent set afterwards. Documented twice in the repo
        (`process.py:90-99`, `invocation.py:environment_for`) and load-bearing.
        """
        assert TurnSupervisor(argv=agent_argv("ok")).environment() is None

    def test_an_overlay_alone_behaves_as_before(self) -> None:
        """R10.2. The existing behaviour, unchanged."""
        env = TurnSupervisor(argv=agent_argv("ok"), env_overlay={"X": "1"}).environment()

        assert env is not None
        assert env["X"] == "1"
        assert "PATH" in env

    def test_a_real_child_does_not_inherit_a_stripped_variable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R10.3. The strip proven at the process boundary, not at a dataclass.

        The parent has the variable; the child, asked what it has, does not.
        Nothing here can be satisfied by a mock being told the right answer.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")

        result = TurnSupervisor(
            argv=agent_argv("env-echo", ENV_INSTANCE_ID, "PATH"),
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(),
        ).run()

        echoed = echoed_environment(result.stdout)
        assert ENV_INSTANCE_ID not in echoed
        assert "PATH" in echoed, "the strip took PATH with it"

    def test_a_real_child_receives_the_overlays_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R10.4. R9.4 at the process boundary.

        A host whose overlay reinstates a boundary variable has defeated Layer A
        deliberately, which is correct - the overlay is the launcher speaking,
        and it is why `InstanceManager` is already right for these two keys.
        """
        monkeypatch.setenv(ENV_INSTANCE_ID, "parent")

        result = TurnSupervisor(
            argv=agent_argv("env-echo", ENV_INSTANCE_ID),
            idle_timeout=QUICK,
            env_overlay={ENV_INSTANCE_ID: "child-value"},
            launch_policy=LaunchPolicy(),
        ).run()

        assert echoed_environment(result.stdout) == {ENV_INSTANCE_ID: "child-value"}

    def test_the_new_names_are_exported_and_the_init_stays_under_the_cap(self) -> None:
        """R10.5. The re-export, and `py_organization_check.py:85`'s 120-line cap.

        The headroom is the stale docstring, not a waiver: it says `Four pieces`
        while listing six.
        """
        from lore_eden.agents import (  # noqa: F401
            CredentialMode,
            EnvironmentPolicy,
            LaunchContext,
            LaunchPolicy,
            PreflightFailed,
            sanitize_environment,
        )

        lines = AGENTS_INIT.read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 120, f"agents/__init__.py is {len(lines)} lines"

    def test_the_bridge_forwards_a_refusing_policy(self) -> None:
        """R10.7. Pass-through only, and a refusal survives the seam."""
        outcome = PermissionBridge(
            argv=agent_argv("ok"),
            policy=allow_all(),
            idle_timeout=QUICK,
            launch_policy=LaunchPolicy(preflight=Preflight(PreflightFailed("bridge says no"))),
        ).run()

        assert "bridge says no" in outcome.result.launch_refused
        assert outcome.result.ok is False
        assert outcome.ok is False

    def test_the_bridge_without_a_launch_policy_is_unchanged(self) -> None:
        """The control for R10.7: the new keyword is optional, not required."""
        outcome = PermissionBridge(
            argv=agent_argv("ok"), policy=allow_all(), idle_timeout=QUICK
        ).run()

        assert outcome.ok
        assert outcome.result.launch_refused == ""

    def test_the_stage_runner_forwards_the_launch_policy(self, tmp_path: Path) -> None:
        """R10. The third seam, pass-through like the bridge's - driven, not grepped.

        This was a source-text search for `launch_policy`. That assertion passes
        against a runner that mentions the word in a docstring, declares the
        field and never reads it, or forwards it under a different keyword - the
        failure mode the handoff's own learning names: a test named for a
        consequence that never calls the thing. A recording factory costs one
        fixture and actually observes the forward, including the identity of the
        policy, so a runner that forwards `LaunchPolicy()` instead of the one it
        was given fails too.
        """
        registry = AgentRegistry()
        registry.register(
            AgentBinding(
                agent_id="writer",
                prompt=StaticPrompt("Instructions."),
                policy=allow_all(),
                idle_timeout=QUICK,
            )
        )
        seen: list[dict] = []
        policy = LaunchPolicy(environment_policy=EnvironmentPolicy(boundary_keys=()))

        def recording_factory(**kwargs) -> PermissionBridge:
            seen.append(kwargs)
            return PermissionBridge(
                argv=agent_argv("ok"), policy=allow_all(), idle_timeout=QUICK
            )

        StageRunner(
            registry=registry,
            stages=[WorkflowStageDef(key="draft", name="Draft", agent_id="writer", order=1)],
            transitions=[],
            workspace_root=tmp_path,
            prompt_dir=tmp_path / "prompts",
            make_bridge=recording_factory,
            launch_policy=policy,
        ).run_stage(WorkflowCursor(item_id="doc-1"))

        assert len(seen) == 1
        assert seen[0]["launch_policy"] is policy

    def test_the_stage_runner_sends_no_launch_policy_by_default(
        self, tmp_path: Path
    ) -> None:
        """The control for the test above: pass-through, not a policy of its own.

        A runner that defaulted its own `launch_policy` to `LaunchPolicy()`
        would start stripping for every existing host that never asked for it -
        a behaviour change dressed as a forward. `None` is the default here for
        the same reason it is the default on the supervisor.
        """
        registry = AgentRegistry()
        registry.register(
            AgentBinding(
                agent_id="writer",
                prompt=StaticPrompt("Instructions."),
                policy=allow_all(),
                idle_timeout=QUICK,
            )
        )
        seen: list[dict] = []

        def recording_factory(**kwargs) -> PermissionBridge:
            seen.append(kwargs)
            return PermissionBridge(
                argv=agent_argv("ok"), policy=allow_all(), idle_timeout=QUICK
            )

        StageRunner(
            registry=registry,
            stages=[WorkflowStageDef(key="draft", name="Draft", agent_id="writer", order=1)],
            transitions=[],
            workspace_root=tmp_path,
            prompt_dir=tmp_path / "prompts",
            make_bridge=recording_factory,
        ).run_stage(WorkflowCursor(item_id="doc-1"))

        assert seen[0]["launch_policy"] is None

    def test_the_readme_documents_the_two_layers(self) -> None:
        """R10.8. Three claims a host needs and cannot infer from the signature."""
        text = PYTHON_README.read_text(encoding="utf-8")
        lowered = text.lower()

        assert "layer a" in lowered
        assert "layer b" in lowered
        assert re.search(r"cannot be disabled|can(?:no|')t be (?:disabled|turned off)", lowered)
        assert "CredentialMode.OFF" in text
        assert "CLAUDE_CODE_OAUTH_TOKEN" in text

    def test_the_fake_agent_env_echo_mode_reports_only_what_it_was_asked(self) -> None:
        """The harness's own guard: the mode cannot leak an unrequested variable.

        R9.3's assertion is only sound because a removed variable cannot reach
        stdout. If this mode ever printed the whole environment, that assertion
        would start passing for the wrong reason.
        """
        proc = subprocess.run(
            [sys.executable, str(FAKE_AGENT), "env-echo", "PATH"],
            capture_output=True,
            text=True,
            timeout=QUICK,
            check=True,
        )

        assert set(echoed_environment(proc.stdout)) == {"PATH"}
