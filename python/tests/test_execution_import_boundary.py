"""Nothing above the backend knows how a turn runs — measured, not asserted about
import style.

AC13-AC16. This is criterion 5, and criterion 5 is **false today**, which is why
this file is a fix's proof rather than a guard's:

    agents/process.py:164   run(on_started=Callable[[subprocess.Popen[str]], None])
    agents/bridge.py:32     from lore_eden.agents.process import close_stdin
    agents/bridge.py:155    state.proc = proc
    agents/bridge.py:168    close_stdin(state.proc)
    agents/bridge.py:188-213  proc.stdin.write(...)

The permission bridge — the layer the ticket calls transport-agnostic — depends on
the local process object in four places.

Two traps shaped this file.

**`Any` is the dodge, and it is already in the tree.** `bridge.py:153` is
`def started(proc: Any)` and `bridge.py:216` is `_RunState.proc: Any`. "No
subprocess type reaches the bridge", resolved from hints, is **green against
today's code**. So the handle field and the handle parameter are required to be
`TurnHandle | None` by name, and `Any` on either is a failure.

**An import-graph claim cannot be written as an import style rule.**
`lor-shared-groundwork-184` wrote "import the submodule, never the package" and
it bought nothing, because importing a submodule runs its package `__init__`
first. So every measurement here runs a **fresh interpreter**: `sys.modules` in
the pytest process already holds most of this package, and an in-process
assertion about what an import loads would pass however wide the graph got. The
probe carries its own control — pointed at `execution.local`, which keeps a
legitimate `subprocess` import for ever, so it is green before *and* after this
change. A control pointed at the structure being removed gets deleted with it,
taking every absence assertion along.
"""

from __future__ import annotations

import ast
import functools
import inspect
import json
import os
import subprocess
import sys
import typing
from pathlib import Path

import lore_eden
import pytest

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent
PYTHON_ROOT = PACKAGE_ROOT.parent
EXECUTION = PACKAGE_ROOT / "execution"

#: Generous: a fresh interpreter imports pydantic and httpx on some of these
#: targets, and a loaded machine is not a failing one. A hang still fails.
PROBE_TIMEOUT = 120.0

#: AC16. The modules the ticket calls transport-agnostic, each named as its own
#: case so a failure says which one grew the edge.
TRANSPORT_FREE_TARGETS = (
    "lore_eden.agents.bridge",
    "lore_eden.agents.protocol",
    "lore_eden.agents.policy",
    "lore_eden.agents.invocation",
    "lore_eden.runner.stage_runner",
    "lore_eden.runner.report",
    "lore_eden.runner.registry",
)

#: The two modules a transport-agnostic target may not pull in. Spelled in full
#: and matched exactly as well as by prefix: the module itself is the edge.
TRANSPORT_MODULES = ("lore_eden.execution.local", "lore_eden.execution.container")


#: Recorded inside the probe, before `target` is imported: the `__name__` of
#: every module that executes `import subprocess` / `from subprocess import …`.
#: Whether `subprocess` is *loaded* depends on the interpreter: on Linux under
#: Python 3.10, `uuid` imports `platform`, which imports `subprocess` at module
#: scope, so any module that needs a UUID loads it. The leak these tests guard
#: is lore-eden (or a dependency) reaching for a transport, so the probe names
#: who imported it.
_IMPORTER_HOOK = (
    "import builtins\n"
    "_subprocess_importers = set()\n"
    "_real_import = builtins.__import__\n"
    "def _recording_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
    "    if level == 0 and name == 'subprocess':\n"
    "        _subprocess_importers.add((globals or {}).get('__name__', '?'))\n"
    "    return _real_import(name, globals, locals, fromlist, level)\n"
    "builtins.__import__ = _recording_import\n"
)


@functools.cache
def _probe(target: str) -> dict[str, list[str]]:
    """What a fresh interpreter holds after importing `target`.

    `PYTHONPATH` is dropped and `cwd` is the package's own parent, so the
    measurement is of this checkout rather than of whatever the caller's shell
    had on the path — and the origin is checked, because an import-graph
    assertion taken of a second installed copy passes while this tree stays wide.
    """
    script = (
        "import json, sys\n"
        + _IMPORTER_HOOK
        + f"__import__({target!r})\n"
        "import lore_eden\n"
        'print(json.dumps({"origin": lore_eden.__file__, '
        '"modules": sorted(sys.modules), '
        '"subprocess_importers": sorted(_subprocess_importers)}))\n'
    )
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)

    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=env,
        timeout=PROBE_TIMEOUT,
        check=False,
    )

    assert proc.returncode == 0, (
        f"a fresh interpreter could not import {target}:\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    measured = json.loads(proc.stdout.strip().splitlines()[-1])
    origin = Path(measured["origin"]).resolve()
    assert origin == PACKAGE_ROOT / "__init__.py", (
        f"the fresh interpreter resolved lore_eden to {origin}, not to this "
        "checkout; every graph measurement here would be of the wrong tree"
    )
    return measured


def loaded_modules(target: str) -> frozenset[str]:
    """Every `sys.modules` key a fresh interpreter holds after importing `target`."""
    return frozenset(_probe(target)["modules"])


def subprocess_importers(target: str) -> frozenset[str]:
    """Every module that ran `import subprocess` while `target` was imported."""
    return frozenset(_probe(target)["subprocess_importers"])


def import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


# --------------------------------------------------------------------------- #
# AC16 - the measurement, and its control
# --------------------------------------------------------------------------- #


class TestTheLayerAboveTheBackendPullsInNoTransport:
    @pytest.mark.parametrize("target", TRANSPORT_FREE_TARGETS)
    def test_it_loads_neither_the_local_nor_the_container_backend(self, target: str) -> None:
        """AC16. The bridge, the stream parser, the policy, the invocation builder
        and the runner each run a turn without knowing what runs it."""
        loaded = loaded_modules(target)

        offenders = sorted(
            key
            for key in loaded
            if key in TRANSPORT_MODULES
            or key.startswith(tuple(f"{name}." for name in TRANSPORT_MODULES))
        )

        assert offenders == [], f"importing {target} loaded {offenders}"

    @pytest.mark.parametrize("target", TRANSPORT_FREE_TARGETS)
    def test_it_loads_neither_subprocess_nor_a_docker_client(self, target: str) -> None:
        """AC13/AC16. `subprocess` is the sharper half: the bridge importing it is
        how the `Popen` leak came back the first time."""
        loaded = loaded_modules(target)
        importers = subprocess_importers(target)
        foreign = sorted(
            name for name in importers if name.split(".")[0] not in sys.stdlib_module_names
        )

        assert foreign == [], f"importing {target} had {foreign} import subprocess"
        assert importers or "subprocess" not in loaded, (
            f"importing {target} loaded subprocess by a path the probe cannot attribute"
        )
        assert not {key for key in loaded if key.startswith("docker")}

    def test_the_probe_can_see_an_import_it_is_supposed_to_catch(self) -> None:
        """The control, and the reason it points where it does.

        `capacity.docker_source` imports `subprocess` at module scope, is not
        touched by this change, and is imported by nothing above an execution
        backend — so this assertion is green on both sides of the change and
        stays green afterwards. Three kinds of target were rejected:
        `agents.process`, which goes red the moment the fix lands;
        `execution.local`, which cannot run until the implementation does; and
        `supervision.identity`, which **this change moved** — the supervision
        barrel is reached by anything reading `LivenessAnswer`, which the
        backend seam does, so its spawner had to move inside the one function
        that spawns. A control that cannot be green before the change is no
        control over the change, and one that goes red on it gets deleted,
        taking every absence assertion above with it.
        """
        loaded = loaded_modules("lore_eden.capacity.docker_source")

        assert "subprocess" in loaded
        assert "lore_eden.capacity.docker_source" in loaded
        assert "lore_eden.capacity.docker_source" in subprocess_importers(
            "lore_eden.capacity.docker_source"
        )

    def test_the_backend_modules_are_the_ones_that_may_hold_a_transport(self) -> None:
        """The post-change half of the pin, separated from the control above so a
        failure says which claim broke: the two backend modules keep their
        transports for ever, and only they do."""
        assert "subprocess" in loaded_modules("lore_eden.execution.local")

    def test_the_probe_fails_loudly_when_the_import_does_not_work(self) -> None:
        """The other half of the control: an error is not an empty set. Read as a
        measurement, "nothing loaded" would satisfy every absence assertion here
        at once."""
        with pytest.raises(AssertionError, match="could not import"):
            loaded_modules("lore_eden.no_such_module_exists_here")


# --------------------------------------------------------------------------- #
# AC13 - the source-level half, so a lazy import inside a function is caught too
# --------------------------------------------------------------------------- #


class TestNoModuleAboveTheBackendMentionsATransport:
    @pytest.mark.parametrize(
        "relative",
        [
            "agents/bridge.py",
            "agents/protocol.py",
            "agents/policy.py",
            "agents/invocation.py",
            "agents/__init__.py",
            "runner/stage_runner.py",
            "runner/report.py",
            "runner/registry.py",
        ],
    )
    def test_it_imports_neither_subprocess_nor_a_backend_module(self, relative: str) -> None:
        """AC13. The graph measurement above cannot see an import that only runs
        on a branch nothing in the test took; this reads the source, so a lazy
        `import subprocess` inside a function fails here."""
        path = PACKAGE_ROOT / relative
        source = path.read_text(encoding="utf-8")

        assert "subprocess" not in import_roots(path), relative
        assert "execution.local" not in source, relative
        assert "execution.container" not in source, relative
        # The sharper half, and the one that is red today: `bridge.py:32` imports
        # `close_stdin` from `agents.process`, so it reaches the local process
        # object without naming `subprocess` anywhere in its own file. A check
        # written only against `subprocess` is green against the code this ticket
        # exists to change.
        assert "agents.process" not in source, relative
        assert "agents import process" not in source, relative

    def test_the_protocol_and_policy_modules_were_not_edited_into_the_path(self) -> None:
        """Out of scope, and worth an assertion: `agents/protocol.py` and
        `agents/policy.py` are already transport-agnostic, so criterion 5 means
        the change leaves them that way rather than routing anything new through
        them."""
        for name in ("protocol.py", "policy.py"):
            roots = import_roots(PACKAGE_ROOT / "agents" / name)

            assert "subprocess" not in roots, name
            assert "lore_eden.execution" not in (
                PACKAGE_ROOT / "agents" / name
            ).read_text(encoding="utf-8"), name


# --------------------------------------------------------------------------- #
# AC15 - the bridge holds a handle, and it is not `Any`
# --------------------------------------------------------------------------- #


class TestTheBridgeHoldsATurnHandle:
    def test_the_run_state_declares_the_handle_as_a_turn_handle(self) -> None:
        """AC15. `TurnHandle | None`, not `Any`: today's field is
        `_RunState.proc: Any`, which is exactly the annotation that makes a
        "no transport reaches the bridge" assertion pass while a `Popen` sits in
        it."""
        from lore_eden.agents import bridge
        from lore_eden.execution.protocols import TurnHandle

        hints = typing.get_type_hints(bridge._RunState)

        assert "proc" not in hints, "the bridge still holds the process object"
        assert hints["handle"] == TurnHandle | None

    def test_the_on_started_seam_hands_up_a_handle_rather_than_a_process(self) -> None:
        """AC15. The seam is kept — a caller still needs to be told the turn is
        running — and retyped, which is the whole of the fix."""
        from lore_eden.execution.protocols import TurnHandle
        from lore_eden.execution.supervisor import TurnSupervisor

        hints = typing.get_type_hints(TurnSupervisor.run)
        annotation = hints["on_started"]
        inner = [
            part for part in typing.get_args(annotation) if part is not type(None)
        ]

        assert inner, annotation
        assert TurnHandle in typing.get_args(inner[0]), annotation

    def test_no_annotation_in_the_bridge_is_any(self) -> None:
        """AC15. The dodge, closed by name. A `handle: Any` would satisfy every
        other assertion in this file."""
        from lore_eden.agents import bridge

        for name, member in vars(bridge).items():
            if not inspect.isclass(member) or member.__module__ != bridge.__name__:
                continue
            for field_name, annotation in typing.get_type_hints(member).items():
                if field_name in ("on_message", "decisions", "pending_responses"):
                    # Genuinely a dict of decoded JSON and a list of the same —
                    # `Any` there is the payload's shape, not a dodged handle.
                    continue
                parts = (annotation, *typing.get_args(annotation))
                assert typing.Any not in parts, f"{name}.{field_name} is Any"

    def test_it_writes_through_the_handle_rather_than_a_stdin_pipe(self) -> None:
        """AC15. `close_stdin(proc)` and `proc.stdin.write(...)` are gone;
        `handle.write_line(...)` and `handle.close_stdin()` replace them. Read off
        the source, because the calls are the thing the criterion names."""
        source = (PACKAGE_ROOT / "agents" / "bridge.py").read_text(encoding="utf-8")

        assert ".stdin" not in source
        assert "close_stdin(" not in source or "handle.close_stdin()" in source
        assert "handle.write_line(" in source
        assert "handle.close_stdin()" in source

    def test_the_bridge_still_answers_a_request_through_whatever_it_was_given(self) -> None:
        """The behavioural half: the typing above is worth nothing if the write
        does not reach the agent. A handle that is not a process at all — no
        pipes, no pid — is enough to drive it, which is the claim."""
        from lore_eden.agents.bridge import PermissionBridge, _RunState

        class Recording:
            def __init__(self) -> None:
                self.written: list[str] = []
                self.closed = False

            def read_line(self, timeout: float) -> str | None:
                return None

            def write_line(self, text: str) -> bool:
                self.written.append(text)
                return True

            def close_stdin(self) -> None:
                self.closed = True

            def drain_errors(self) -> str:
                return ""

            def terminate(self) -> None:
                return None

            @property
            def returncode(self) -> int | None:
                return 0

        handle = Recording()
        state = _RunState(handle=handle)
        state.pending_responses.append({"type": "control_response"})

        PermissionBridge(argv=["true"])._flush(state)

        assert handle.written
        assert json.loads(handle.written[0])["type"] == "control_response"
