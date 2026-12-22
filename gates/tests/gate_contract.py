"""The seams this ticket's suite drives, named once.

Three things every file below needs and none of them should spell twice: a
synthetic registry entry (the only way to exercise the `platforms` axis and the
"a gate was added" case, since no shipped gate restricts a platform), an
`Environment` built from explicit values rather than from this machine, and a
dispatcher that records what the runner actually asked it to run.

The last one is the point of AC5. The executed gate list must be *captured*
from the dispatcher; re-deriving it by calling ``plan()`` a second time asserts
only that a pure function is pure.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from environment import Environment
from plan import Plan
from registry import Gate

#: A language no shipped gate grades, so a synthetic entry declaring it cannot
#: change any existing profile's gate set.
SYNTHETIC_LANGUAGE = "ruby"


def synthetic_gate(
    key: str = "lore-eden-synthetic",
    *,
    title: str = "Synthetic gate",
    runner: str = "python",
    script: str = "synthetic_check.py",
    language: str = SYNTHETIC_LANGUAGE,
    suffixes: tuple[str, ...] = (".rb",),
    platforms: tuple[str, ...] = (),
    toolchains: tuple[str, ...] = ("python3",),
) -> Gate:
    """A registry entry that exists only inside one test.

    Every axis defaulted, so a test names the one field it is about.
    """
    return Gate(
        key=key,
        title=title,
        runner=runner,
        script=script,
        language=language,
        suffixes=suffixes,
        platforms=platforms,
        toolchains=toolchains,
    )


def env(
    surface: str = "ci",
    *,
    platform: str = "linux",
    toolchains: Iterable[str] = ("python3", "node", "shellcheck", "ruff", "pylint"),
) -> Environment:
    """An environment stated outright, never probed off this machine.

    R3's whole distinction is declared-versus-runtime: a test that let the
    environment come from `sys.platform` and PATH would pass on the machine it
    was written on and say nothing about the axis it claims to cover.
    """
    return Environment(surface=surface, platform=platform, toolchains=frozenset(toolchains))


class Recorder:
    """A dispatcher that runs nothing and remembers everything.

    ``results`` maps a gate key to the ``(ran, exit_code)`` that gate should
    report. Anything unnamed runs and passes.
    """

    def __init__(self, results: dict[str, tuple[bool, int]] | None = None) -> None:
        self.results = results or {}
        self.dispatched: list[str] = []
        #: gate key -> the files the runner narrowed its scope down to. The
        #: other half of AC5: the printed plan and the executed plan can still
        #: diverge through the file set, and a gate handed nothing prints
        #: `examined 0 file(s)` and a pass.
        self.files: dict[str, list[str]] = {}

    def __call__(self, gate: Gate, files: Iterable[str] = ()) -> object:
        from cli import GateResult

        self.dispatched.append(gate.key)
        self.files[gate.key] = [str(path) for path in files]
        ran, exit_code = self.results.get(gate.key, (True, 0))
        return GateResult(key=gate.key, ran=ran, exit_code=exit_code)


def ticks(step: float = 1.0) -> Callable[[], float]:
    """A clock that advances by ``step`` every time it is read.

    Injected so the elapsed suffixes D2 and D3 print are deterministic. A test
    that waited on a real clock would be the flake this suite is not allowed to
    have.
    """
    state = {"now": 0.0}

    def clock() -> float:
        state["now"] += step
        return state["now"]

    return clock


def executed_keys(plan_object: Plan, recorder: Recorder) -> tuple[list[str], list[str]]:
    """(what the plan said, what the dispatcher was asked for) — for one assert."""
    return list(plan_object.keys), recorder.dispatched
