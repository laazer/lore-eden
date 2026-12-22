#!/usr/bin/env python3
"""The one declarative list of the gates this library ships.

Before this module the gate list existed in four places and had already
drifted: `install_workspace_hooks.MANAGED_GATES` held thirteen, the reusable CI
workflow's two hand-written loops named seven, and `Taskfile.gates.yml` named
five. Six gates therefore ran at pre-commit and never in CI, and nobody had
decided that — which is what an enumeration repeated per consumer always comes
to.

So: every surface reads this table, and **nothing else in the repository
enumerates gates**. Adding, removing or re-flagging a gate is an edit here and
nowhere else; `gates/tests/test_no_consumer_enumerates_gates.py` renders each
consumer file with a synthetic entry added and asserts the output is
byte-identical.

Two fields are easy to confuse and must not be:

* ``runner`` is the program that *executes* the gate — `python` or `node`.
* ``language`` is the language the gate *grades*. Four of these are Python
  programs that grade `.css`, `.sh` and `.json`, and only the graded reading is
  what a consumer means by "the py profile passed". Profile membership is
  computed from ``language``, which is what stops a profile name over-promising.

``suffixes`` replaced the lefthook ``glob`` the installer used to write. A glob
carries lefthook's gobwas semantics — `**` matches *one or more* directories, so
`**/*.py` skipped a root-level `foo.py` outright and lefthook reported "no files
for inspection", which reads exactly like a pass. Suffix matching over an
already-resolved path list has no depth semantics to get wrong.

Stdlib only, and importable on its own: this is read by a lefthook hook in a
repository that may have no virtualenv.
"""

from __future__ import annotations

from typing import NamedTuple

#: The two programs a gate is executed by. `python` means "this interpreter" —
#: in path mode `gate-python.sh` has already chosen it, in package mode it is
#: whatever `python3` resolved the installed command.
RUNNER_PYTHON = "python"
RUNNER_NODE = "node"

#: Graded language -> the file suffixes that language is written in. Declared
#: once so two gates grading the same language cannot disagree about what that
#: language's files are called.
LANGUAGE_SUFFIXES: dict[str, tuple[str, ...]] = {
    "python": (".py",),
    "typescript": (".ts", ".tsx"),
    "css": (".css",),
    "shell": (".sh",),
    "data": (".json", ".yml", ".yaml", ".toml"),
}

#: Graded language -> the narrow profile named for it. Read by the classifier,
#: which maps a change set to a profile; `profiles.py` builds the other
#: direction from the same table, so a language cannot have a profile the
#: classifier cannot reach or vice versa.
LANGUAGE_PROFILES: dict[str, str] = {
    "python": "py",
    "typescript": "ts",
    "css": "css",
    "shell": "sh",
    "data": "data",
}


class Gate(NamedTuple):
    """One gate, as every surface reads it.

    A NamedTuple rather than a dataclass: thirteen entries are read by six
    surfaces in one process, and a table a caller can edit is a table the first
    caller rewrites for everyone after it. Every sequence field is a tuple for
    the same reason — a shared list default is one `.append` away from adding a
    suffix to every gate at once.
    """

    #: What a consumer sees in a plan, beside their own tooling's output.
    key: str
    #: The phrase a narrow profile's "does NOT establish" list is built from.
    title: str
    #: `RUNNER_PYTHON` or `RUNNER_NODE`.
    runner: str
    #: Filename inside this package. Joined onto the installed package
    #: directory, so it carries no directory component and no `..`.
    script: str
    #: The language this gate GRADES — not the one it is written in.
    language: str
    #: The file suffixes it grades, from `LANGUAGE_SUFFIXES`.
    suffixes: tuple[str, ...]
    #: `sys.platform` values this gate applies to. Empty means every platform.
    #: Empty on every shipped gate: inventing a restriction would be fabricating
    #: a constraint, so the axis is exercised with a synthetic entry in the test
    #: suite and nowhere else.
    platforms: tuple[str, ...]
    #: What must be declared present for this gate to be meaningful. Declared,
    #: never probed off PATH: a runner that probed would turn "your environment
    #: says it has no ruff" into "a smaller profile passed".
    toolchains: tuple[str, ...]


def _gate(
    key: str,
    title: str,
    runner: str,
    script: str,
    language: str,
    *tools: str,
    platforms: tuple[str, ...] = (),
) -> Gate:
    """One entry, with its suffixes read from the language it declares.

    Spelling the suffixes per entry would let two gates grading `.css` disagree
    about what a stylesheet is called, which is the drift this table exists to
    remove one level up.
    """
    base = "python3" if runner == RUNNER_PYTHON else "node"
    return Gate(
        key=key,
        title=title,
        runner=runner,
        script=script,
        language=language,
        suffixes=LANGUAGE_SUFFIXES[language],
        platforms=platforms,
        toolchains=(base, *tools),
    )


#: Every gate whose rules hold in any repository, in the order a plan runs them.
GATES: tuple[Gate, ...] = (
    _gate(
        "lore-eden-py-organization",
        "Python organization guardrails",
        RUNNER_PYTHON,
        "py_organization_check.py",
        "python",
    ),
    _gate(
        "lore-eden-py-silent-except",
        "Python silently-caught exceptions",
        RUNNER_PYTHON,
        "py_silent_except_check.py",
        "python",
    ),
    _gate(
        "lore-eden-py-git-subprocess",
        "Python git subprocess routing",
        RUNNER_PYTHON,
        "py_git_subprocess_check.py",
        "python",
    ),
    _gate(
        "lore-eden-py-defensive-normalization",
        "Python defensive normalization",
        RUNNER_PYTHON,
        "py_defensive_normalization_check.py",
        "python",
    ),
    _gate(
        "lore-eden-ts-organization",
        "TypeScript organization guardrails",
        RUNNER_NODE,
        "ts_organization_check.cjs",
        "typescript",
    ),
    # py_silent_except_check's counterpart. A `catch {}` in a `.tsx` file passed
    # every gate this library installed, including in lore-eden's own `ts/` kit.
    _gate(
        "lore-eden-ts-silent-failures",
        "TypeScript silently-caught failures",
        RUNNER_NODE,
        "ts_no_silent_failures_check.cjs",
        "typescript",
    ),
    # The mechanical half of policy/ux-definition-of-done.md: an unnamed icon
    # button, an onClick a keyboard cannot reach, a backdrop only a mouse can
    # dismiss, a fetched list with no empty state.
    _gate(
        "lore-eden-ts-ux-states",
        "TypeScript UX states",
        RUNNER_NODE,
        "ts_ux_states_check.cjs",
        "typescript",
    ),
    # A primitive never imports an adapter, proven on source rather than on the
    # built output `ts/tests/distOutput.test.ts:333` walks — a build is not
    # something a pre-commit hook can afford. The tiers are read from the graded
    # repo's own `src/surface.ts`, so this gate enumerates no directories.
    _gate(
        "lore-eden-ts-layering",
        "TypeScript layering (primitive never imports an adapter)",
        RUNNER_NODE,
        "ts_layering_check.cjs",
        "typescript",
    ),
    # A component the kit publishes and nothing consumes. `empty.tsx` and
    # `item.tsx` shipped with zero importers; the reference surveyed for the same
    # primitives has 18 files importing its shared dialog. The dated allowlist
    # may only shrink, and nothing is deleted to satisfy it.
    _gate(
        "lore-eden-ts-primitive-census",
        "TypeScript primitive census (importers, allowlist, font-size burn-down)",
        RUNNER_NODE,
        "ts_primitive_census_check.cjs",
        "typescript",
    ),
    # Stylesheets. A Python program that grades `.css`, which is exactly why
    # membership is computed from `language`: a consumer asking for `py` must
    # not have their stylesheets graded under that name.
    _gate(
        "lore-eden-css-organization",
        "CSS organization guardrails",
        RUNNER_PYTHON,
        "css_organization_check.py",
        "css",
    ),
    _gate(
        "lore-eden-css-motion",
        "CSS motion",
        RUNNER_NODE,
        "css_motion_check.cjs",
        "css",
    ),
    # Shell scripts, including the ones git itself executes on every commit and
    # push. shellcheck arrives as a pip wheel, so this needs no system package.
    _gate(
        "lore-eden-sh-shellcheck",
        "Shell script analysis (shellcheck)",
        RUNNER_PYTHON,
        "sh_shellcheck_check.py",
        "shell",
        "shellcheck",
    ),
    # Configuration and lockfiles. "Some other tool would notice eventually" is
    # not a check: a malformed workflow is not read until a push.
    _gate(
        "lore-eden-data-formats",
        "Configuration and lockfiles parse",
        RUNNER_PYTHON,
        "data_format_check.py",
        "data",
    ),
    # The two diff filters. Each needs its tool on the machine; absent, they
    # refuse rather than reporting no growth — which is what they did before, on
    # every commit, indefinitely.
    _gate(
        "lore-eden-py-complexity",
        "Python complexity growth (Ruff C901, diff-scoped)",
        RUNNER_PYTHON,
        "ruff_complexity_diff_filter.py",
        "python",
        "ruff",
    ),
    _gate(
        "lore-eden-py-statements",
        "Python statement growth (Pylint, diff-scoped)",
        RUNNER_PYTHON,
        "pylint_diff_filter.py",
        "python",
        "pylint",
    ),
)

_BY_KEY = {entry.key: entry for entry in GATES}


def gate(key: str) -> Gate:
    """The entry under ``key``, or ``KeyError``.

    Exact, deliberately: a silently-resolved typo is how an `excluded_gates`
    entry comes to exclude the wrong gate, or nothing at all.
    """
    return _BY_KEY[key]


def languages() -> tuple[str, ...]:
    """Every language the registry grades, in registry order."""
    seen: dict[str, None] = {}
    for entry in GATES:
        seen.setdefault(entry.language, None)
    return tuple(seen)


def suffix_of(path: str) -> str:
    """The last suffix of ``path``'s filename, lowercased, or ``""``.

    One implementation, read by the runner's per-gate narrowing **and** by the
    classifier. Two would be two answers to "is this a Python file", and the one
    case where the obvious spellings disagree — `.py` as a whole filename, where
    `Path(".py").suffix` is empty and `"...".endswith(".py")` is true — is
    exactly the kind of disagreement that grades one surface and silently skips
    the other.

    Lowercased because `FOO.PY` is the same file as `foo.py` to git on a
    case-insensitive checkout and a different one to `str.endswith`. Grading one
    and skipping the other is a pass over unexamined code.

    A leading dot is not a suffix (`.gitignore` is a dotfile, not a `gitignore`
    file), and a trailing dot is not an empty suffix.
    """
    name = str(path).rsplit("/", 1)[-1]
    dot = name.rfind(".")
    if dot <= 0:
        return ""
    return name[dot:].lower()
