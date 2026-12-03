#!/usr/bin/env python3
"""Keep git subprocess calls routed through the shared env-scrubbing helper.

GIT_DIR overrides `cwd`. A `subprocess.run(["git", ...], cwd=repo)` that passes
the ambient environment through therefore operates on whatever repository the
parent was bound to — not `repo`. That is not hypothetical: it was the root
cause of the pre-push worktree failures, and seven services carried the defect.

A repo designates one wrapper that scrubs the repo-binding variables and is the
one place allowed to build a raw git argv. This gate keeps it that way, because
the invariant is otherwise invisible — the broken call looks exactly like the
correct one at the call site.

`gh` is covered too: it resolves the repo by shelling out to git, so it inherits
the same binding.

**Second rule, same hazard one level up.** The scrub is only as good as the list
of names it scrubs, and that list gets *copied* — nine names and two prefixes
are short enough to retype and long enough to retype wrong. So a graded module
that writes one of those names as a non-docstring string literal is reported
too: the names are read from this gate's sibling `precommit_git_diff`, never
spelled here, so this gate cannot become the next copy of the list it polices.
Docstrings are exempt (a module that *documents* what it strips is doing the
right thing), and so are comments, for free — `ast` discards them.

Which check is authoritative, written down once: **this gate's literal rule is
the repo-wide authority** — it is the only one that sees a name forked into a
file nobody has guarded. It does not subsume the two per-file guards
`lor-shared-groundwork-183` left behind, and they stay:
`python/tests/test_workflow_gates.py::test_no_git_boundary_variable_name_is_written_as_a_literal_in_the_module`
and
`python/tests/test_git.py::TestTheDuplicatedListDoesNotDrift::test_the_selector_writes_no_git_variable_name_of_its_own`.
Those two run in pytest on every change to their files; this runs as a
pre-commit hook, diff-scoped to touched lines, skippable with `--no-verify`, and
its whole-repository mode is a flag someone has to pass. Repo-wide but
bypassable, against per-file but always run: both, not either.

Escape hatch: a call that passes an explicit `env=` is deliberate about the
child environment and is left alone. That is how a scrubbed `gh` call passes
(`env=scrubbed_git_env()`), and it keeps the gate from blocking a genuinely
custom environment.

**Off unless the repo names its wrapper** in `.lore-eden-gates.json` (see
`house_rules`). Flagging every git call in a repo that has no designated helper
would be an unactionable finding on every one of them.

Usage:
    py_git_subprocess_check.py [staged files...]
    py_git_subprocess_check.py --repo PATH --scope worktree|staged|branch
    py_git_subprocess_check.py [--repo PATH] --all-tracked
"""

# Deferred annotations, so the PEP 604 spellings below (`X | None`) are never
# evaluated at definition time. On 3.9 an evaluated one raises TypeError, and
# these files run under whatever `python3` a consuming workspace hands them.
#
# Not load-bearing *today*, and that was checked rather than assumed: removing
# this import and running under 3.9.7 still reports the version cleanly, because
# `require_python()` exits above these definitions before any of them is reached.
# It is here so that remaining true does not depend on the guard staying above
# them — a later import moved one line up would otherwise turn a clear message
# back into the AttributeError this whole guard replaced.
from __future__ import annotations

import ast
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from interpreter import require_python  # noqa: E402 - sys.path is set up just above

# Before the imports below, not inside main(): the version this gate needs is
# needed to *import* them, so a check that ran later would never run at all.
require_python()

import precommit_git_diff  # noqa: E402 - sys.path is set up above; for its own filename
from gate_cli import guarded  # noqa: E402 - same
from gate_coverage_check import tracked_paths  # noqa: E402 - same
from house_rules import (  # noqa: E402 - same
    HouseRules,
    load_house_rules,
)
from precommit_git_diff import (  # noqa: E402 - same
    DEFAULT_BASE_REF,
    GIT_CONFIG_ENV_PREFIXES,
    GIT_LOCATION_ENV_VARS,
    STAGED,
    GateRun,
    GitScopeError,
    UnexaminableFileError,
    git_repo_root,
    read_source_text,
    resolve_gate_scope,
)
from py_organization_check import python_files_in_scope  # noqa: E402 - same

# Commands that resolve a repository through git's environment.
_GUARDED_COMMANDS: frozenset[str] = frozenset({"git", "gh"})

#: What the literal rule is called, in its verdict line and on every finding.
#: One constant, so the two can never drift apart and leave a reader grepping
#: the verdict's wording across a findings block that spells it differently.
_FORKED_RULE = "forked git variable name"

#: The one module allowed to fork the list, matched by its own filename.
#:
#: `precommit_git_diff` is the justified fork — stdlib-only, installed by
#: filesystem path, while `lore_eden` is installed by pip, so neither can import
#: the other — and it is guarded against drift by
#: `python/tests/test_git.py::TestTheDuplicatedListDoesNotDrift`.
#:
#: Matched on `path.name`, deliberately, and not on
#: `Path(__file__).resolve().parent / "precommit_git_diff.py"` identity: this
#: gate is run from its real install directory against files written anywhere
#: (the gate suite's own fixtures live in `tmp_path`), so a parent-identity
#: check is unreachable from every test that would prove it, and an exemption
#: that ships untested is an exemption nobody has checked the shape of. A
#: filename also spells no git variable name and no repository-specific path,
#: which is the whole point of reading it off the module rather than typing it.
_SANCTIONED_FORK_FILENAME = Path(precommit_git_diff.__file__).name

# subprocess entry points that spawn a child process.
_SPAWN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "getoutput",
        "getstatusoutput",
    }
)


def _help_text(house_rules: HouseRules) -> str:
    """The remediation, naming the wrapper this repo actually has."""
    return f"""
💡 Fix: route it through the shared helper.

    {house_rules.git_subprocess_helper}

That wrapper is a thin subprocess.run passthrough — check/text/capture_output/timeout
all still mean what they mean — but it strips GIT_DIR, GIT_WORK_TREE and the other
repo-binding variables from the child, so `cwd` actually decides the repository.

Passing an explicit `env=` also satisfies this gate, for calls that are
deliberate about the child environment (e.g. `env=scrubbed_git_env()`).
"""


def _is_exempt(path: Path, house_rules: HouseRules) -> bool:
    """The helper defines the chokepoint; tests legitimately drive git directly.

    Tests build throwaway repos in tmp_path and assert on real git behaviour —
    including guard tests that need an *unscrubbed* call to prove GIT_DIR really
    does hijack one.

    The same predicate serves the literal rule, for a reason
    `lor-shared-groundwork-183` wrote down and this repeats rather than
    rediscovers: a test that deliberately sets GIT_DIR to prove the scrub
    removes it is an assertion about *one* variable, not a fork of the list, and
    importing the constant there would make the test restate the implementation
    instead of pinning its behaviour. A test that reads its expectations out of
    the code under test asserts only that the code agrees with itself.

    One definition for both rules, not two lists that happen to agree today.
    """
    parts = path.parts
    if "tests" in parts or path.name.startswith("test_"):
        return True
    if path.name == _SANCTIONED_FORK_FILENAME:
        return True
    helper = house_rules.git_subprocess_helper_path
    if not helper:
        return False
    helper_parts = tuple(Path(helper).parts)
    return parts[-len(helper_parts) :] == helper_parts


def _spawn_call_name(func: ast.expr) -> str | None:
    """Return the subprocess entry point this call targets, if any."""
    # subprocess.run(...) / sp.run(...)
    if isinstance(func, ast.Attribute) and func.attr in _SPAWN_FUNCTIONS:
        return func.attr
    # run(...) after `from subprocess import run`
    if isinstance(func, ast.Name) and func.id in _SPAWN_FUNCTIONS:
        return func.id
    return None


def _guarded_command(node: ast.Call) -> str | None:
    """The guarded command this call spawns, if it is statically knowable.

    Handles the list form (`["git", "status"]`) and the shell-string form
    (`"git status"`). A command built from a variable is not statically
    knowable; those are skipped rather than guessed at, to keep the gate free
    of false positives.
    """
    if not node.args:
        return None

    first = node.args[0]

    if isinstance(first, ast.List) and first.elts:
        head = first.elts[0]
        if isinstance(head, ast.Constant) and isinstance(head.value, str):  # py-org: allow-isinstance (ast node)
            name = Path(head.value).name
            return name if name in _GUARDED_COMMANDS else None
        return None

    if isinstance(first, ast.Constant) and isinstance(first.value, str):  # py-org: allow-isinstance (ast node)
        tokens = first.value.split()
        if tokens:
            name = Path(tokens[0]).name
            return name if name in _GUARDED_COMMANDS else None

    return None


def _has_explicit_env(node: ast.Call) -> bool:
    """True when the call decides the child environment itself."""
    return any(kw.arg == "env" for kw in node.keywords)


def violations_in(path: Path, *, repo: Path | None) -> list[tuple[int, str, str]]:
    source = read_source_text(path, repo=repo)
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        # A file this gate could not parse is not a file it cleared.
        raise UnexaminableFileError(
            f"{path}:{exc.lineno}: this run could not parse it, so it cannot be "
            f"reported clean ({exc.msg})"
        ) from exc

    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        spawn = _spawn_call_name(node.func)
        if spawn is None:
            continue
        command = _guarded_command(node)
        if command is None or _has_explicit_env(node):
            continue
        found.append((node.lineno, command, spawn))
    return found


#: Node types Python reads a docstring off: the first statement of each, when
#: that statement is a plain string. Positional, exactly as Python decides it —
#: so an f-string first statement is *not* one (it parses to `ast.JoinedStr`,
#: and Python sets `__doc__` to None for it), and nor is a string that merely
#: opens an `if` or a `try` block, where Python assigns it no meaning either.
_DOCSTRING_HOLDERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    """The `id()` of every string constant that is a docstring in ``tree``.

    By identity, not by value: exempting by value would mean "this string is
    also somebody's docstring, so skip every occurrence of it", which silences
    the real fork in any module that happens to document the name it forked.
    """
    found: set[int] = set()
    for node in ast.walk(tree):
        # `_DOCSTRING_HOLDERS` is a tuple of `ast` classes, so this is the
        # visitor idiom the rule exempts — the waiver is only needed because
        # the names are behind a constant rather than spelled inline.
        if not isinstance(node, _DOCSTRING_HOLDERS):  # py-org: allow-isinstance (ast node)
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)  # py-org: allow-isinstance (ast node)
            and isinstance(first.value, ast.Constant)  # py-org: allow-isinstance (ast node)
            and isinstance(first.value.value, str)  # py-org: allow-isinstance (ast node)
        ):
            found.add(id(first.value))
    return found


def forked_names_in_source(source: str) -> list[tuple[int, str]]:
    """Every (lineno, name) where ``source`` re-spells one of git's own names.

    Exact-name-or-prefix, never substring containment. A literal is a finding
    when it *equals* one of `GIT_LOCATION_ENV_VARS` or *starts with* one of
    `GIT_CONFIG_ENV_PREFIXES`; a name embedded in a longer string is not. That
    is not conservatism for its own sake — this very module writes
    "GIT_DIR overrides cwd, so this can operate on the wrong repository." as a
    print argument and names two of the variables inside `_help_text`'s
    f-string, both non-docstring literals, so containment matching would have
    reported this gate on the day it shipped. Writing the name *is* writing the
    name; a name inside an English sentence is prose, and a name inside a shell
    command string is one of the shell copies this rule cannot reach anyway.

    Comments need no handling at all: `ast` discards them, so there is no node
    to match and nothing to exempt. Said here so the next reader does not have
    to wonder whether they were considered.

    Walked over `ast.Constant` rather than over assignments, because the shape
    the defect arrives in is a module-level tuple of nine and a membership test
    written inline — not `NAME = "GIT_DIR"`. Every occurrence is reported, not
    every distinct name: a module that forked the list in two places has two
    places to fix.
    """
    tree = ast.parse(source)
    docstrings = _docstring_constant_ids(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in docstrings:  # py-org: allow-isinstance (ast node)
            continue
        # `ast.Constant` also holds bytes, ints, booleans and None, and neither
        # `b"...".startswith(str_prefixes)` nor `(1).startswith` is a thing. An
        # unguarded walk takes the whole run down on any module with a bytes
        # literal in it.
        if not isinstance(node.value, str):  # py-org: allow-isinstance (ast node)
            continue
        value: str = node.value
        if value in GIT_LOCATION_ENV_VARS or value.startswith(GIT_CONFIG_ENV_PREFIXES):
            found.append((node.lineno, value))
    # `ast.walk` is breadth-first over the tree, not over the file, so a name
    # nested inside a function comes back after a later module-level one. A
    # findings block whose line numbers jump around reads as two problems.
    # Sorted on the line alone, so two names on one line keep source order.
    return sorted(found, key=lambda item: item[0])


def forked_name_violations_in(path: Path, *, repo: Path | None) -> list[tuple[int, str]]:
    """`forked_names_in_source` over a file, failing loudly on bad syntax.

    Not `except SyntaxError: return []` — that is a file reported clean that was
    never parsed, which is the one thing every gate here refuses. The
    unscrubbed-call rule raises `UnexaminableFileError` on the same input, and
    the two rules have to agree.
    """
    source = read_source_text(path, repo=repo)
    try:
        return forked_names_in_source(source)
    except SyntaxError as exc:
        raise UnexaminableFileError(
            f"{path}:{exc.lineno}: this run could not parse it, so it cannot be "
            f"reported clean ({exc.msg})"
        ) from exc


def _forked_help_text() -> str:
    """The remediation for a forked name: import the list, do not retype it.

    Both entry points, because which one a caller can reach is decided by how it
    was installed, and a reader who is handed only the wrong one concludes the
    rule is unactionable.
    """
    return """
💡 Fix: import the list instead of writing the names.

    scrubbed_env() from lore_eden.git — for a pip-installed caller
    scrubbed_git_env() from precommit_git_diff — for a stdlib-only gate

A short hand-written list is not enough, and the incident recorded at
python/lore_eden/git.py:9-26 is why: the GIT_CONFIG_COUNT pair is the one almost
nobody copies, and it points every diff at attributes that can mark sources
`-diff` — which empties the diff a gate reads while `--name-only` still lists
the file. The list is nine names and two prefixes, and the one left out is the
one that matters.
"""


@dataclass
class Invocation:
    """How this run was asked to scope itself.

    Two callers: lefthook passes staged file paths and nothing else; an
    orchestration gate passes ``--repo``/``--scope`` and no file list, because it
    is judging whatever an agent just did to a workspace it does not enumerate.
    """

    files: list[Path]
    repo: Path | None
    diff_scope: str
    base_ref: str
    label: str
    #: Grade every tracked `.py`, whole-file, instead of a diff. Its own boolean
    #: flag rather than a `--scope` value, because `resolve_gate_scope` raises
    #: `GitScopeError` on anything outside `DIFF_SCOPES` — correctly, since
    #: coercing an unrecognised scope to `staged` is how a typo once reported a
    #: pass over an empty index.
    all_tracked: bool = False


def parse_argv(argv: list[str]) -> Invocation:
    files: list[Path] = []
    repo_arg: str | None = None
    diff_scope = STAGED
    base_ref = DEFAULT_BASE_REF
    all_tracked = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--repo" and index + 1 < len(argv):
            repo_arg, index = argv[index + 1], index + 2
        elif arg == "--scope" and index + 1 < len(argv):
            diff_scope, index = argv[index + 1], index + 2
        elif arg == "--base" and index + 1 < len(argv):
            base_ref, index = argv[index + 1], index + 2
        elif arg == "--all-tracked":
            all_tracked, index = True, index + 1
        else:
            if arg.endswith(".py"):
                files.append(Path(arg))
            index += 1
    repo = Path(repo_arg).resolve() if repo_arg else git_repo_root()
    label = "pre-commit" if diff_scope == STAGED and repo_arg is None else "gate"
    return Invocation(files, repo, diff_scope, base_ref, label, all_tracked)


def main(argv: list[str]) -> int:
    invocation = parse_argv(argv)
    return guarded(invocation.label, lambda: _check(invocation))


def _report_without_enforcing(label: str, failures: list[str]) -> int:
    """Name the calls, do not block the commit.

    Demanding these route through a wrapper the repo has not got would fail
    every commit from the moment the gate is installed, which is an outage
    rather than a stricter gate — and the honest ask is "make a chokepoint",
    which is a change no hook should make on someone's behalf.

    Its own function because the complexity filter said so on the commit that
    added it, which is the filter doing its job.
    """
    print(
        f"{label}: {len(failures)} unscrubbed git subprocess call(s), and no "
        "chokepoint to route them through:"
    )
    for failure in failures:
        print(failure)
    print()
    print(
        "   GIT_DIR overrides cwd, so each of these can operate on the wrong "
        "repository. Add one wrapper that scrubs the repo-binding variables, "
        "then name it as `git_subprocess_helper` in .lore-eden-gates.json to "
        "have this gate enforce it."
    )
    return 0


def _candidates(invocation: Invocation) -> Sequence[Path]:
    """The files this run offers up for grading, before any gate filter.

    Normally the ones named on the command line (or, for a diff-scoped run,
    none — `resolve_gate_scope` reads the diff itself). Under `--all-tracked`
    it is the index, via `gate_coverage_check.tracked_paths`, whose docstring is
    this library's written precedent for a gate that asks a whole-repository
    question instead of a diff-scoped one.
    """
    if not invocation.all_tracked:
        return invocation.files
    if invocation.repo is None:
        # The flag's candidate list *is* the index, so a run with no repository
        # to read has nothing to grade — and must say so rather than quietly
        # degrade into the diff-scoped run it was asked not to be.
        raise GitScopeError(
            "--all-tracked reads the index, and this run has no repository: "
            "pass --repo PATH, or run it inside a git checkout"
        )
    return [invocation.repo / rel for rel in tracked_paths(invocation.repo)]


def _scan(run: GateRun, *, whole_file: bool) -> tuple[list[str], list[str]]:
    """Both rules over every graded file, as two separate findings blocks.

    ``whole_file`` bypasses the touched-line filter for *both* rules, and it has
    to be passed rather than inferred: `GateRun.touched_lines` returns None only
    when there is no repository, which never happens from the CLI, so leaving
    the filter in would hand every committed-and-unstaged file the empty set —
    a zero that means nothing was looked at rather than nothing was found.
    """
    unscrubbed: list[str] = []
    forked: list[str] = []
    for path in run.files:
        touched = None if whole_file else run.touched_lines(path)

        def on_a_graded_line(lineno: int, touched: set[int] | None = touched) -> bool:
            return touched is None or lineno in touched

        for lineno, command, spawn in violations_in(path, repo=run.repo):
            if on_a_graded_line(lineno):
                unscrubbed.append(
                    f"   {path}:{lineno}: subprocess.{spawn}([{command!r}, ...]) — no env="
                )
        for lineno, name in forked_name_violations_in(path, repo=run.repo):
            if on_a_graded_line(lineno):
                forked.append(f'   {path}:{lineno}: "{name}" — {_FORKED_RULE}')
    return unscrubbed, forked


def _check(invocation: Invocation) -> int:
    house_rules = load_house_rules(invocation.repo)
    # Unconfigured no longer means unexamined. It used to return here, before
    # reading a single file, which collapsed two opposite facts into one line:
    # a repo that never shells out to git at all, and a repo that does it in
    # twelve places with no chokepoint, both reported "skipped".
    #
    # The first is the rule holding, verifiably, and a gate that can say so
    # should. The second is worth knowing even when this cannot name the fix —
    # "you shell out to git here, and have nowhere to route it" is the finding,
    # and the helper name is only what turns it into an enforceable one.
    #
    # So the scan always runs. What configuration changes is the verdict, not
    # whether anything was read.

    #: Counted so the run can say *why* it graded nothing. "examined 0 file(s)"
    #: over a change that did touch Python is indistinguishable from a gate that
    #: failed to resolve its scope — the shape this library exists to remove —
    #: and here it is usually the honest answer: the only Python that changed was
    #: the helper itself, or a test.
    exempted: list[Path] = []

    def graded(repo: Path | None, candidates: Sequence[Path], discovered: bool) -> list[Path]:
        in_scope = python_files_in_scope(repo, candidates, discovered)
        kept = []
        for path in in_scope:
            if _is_exempt(path, house_rules):
                exempted.append(path)
            else:
                kept.append(path)
        return kept

    run = resolve_gate_scope(
        label=invocation.label,
        repo=invocation.repo,
        diff_scope=invocation.diff_scope,
        base_ref=invocation.base_ref,
        explicit_files=_candidates(invocation),
        select=graded,
        whole_tree=invocation.all_tracked,
    )
    # Before any finding, and no longer gated on having graded nothing: it used
    # to read `if not run.files and exempted`, which made the exemptions
    # invisible on every run that graded a single file — including the
    # whole-repository run, where which files were exempt and why is exactly
    # what a reader needs to trust the zero.
    if exempted:
        print(
            f"{invocation.label}: {len(exempted)} file(s) exempt from this gate "
            "— the configured helper defines the chokepoint, tests drive git "
            "directly on purpose, and the sanctioned stdlib-only fork of the "
            "variable list is the definition rather than a copy of one."
        )
    if not run.files:
        return 0

    unscrubbed, forked = _scan(run, whole_file=invocation.all_tracked)

    # Each rule reports its own block, with its own verdict line, in a fixed
    # order and never interleaved — a reader has to be able to tell which fired.
    # Each also contributes its own exit status, and the two are independent:
    # `_report_without_enforcing` used to be the function's `return`, which made
    # an unconfigured repo's report-only unscrubbed call suppress the new rule's
    # failure.
    status = 0
    if unscrubbed:
        status |= _report_unscrubbed(invocation.label, unscrubbed, house_rules)
    if forked:
        status |= _report_forked(invocation.label, forked)
    if status == 0 and not unscrubbed:
        # Names what was checked and the counts it found, so a zero reads as a
        # zero rather than as silence — and prints whatever label `parse_argv`
        # computed, because an `--all-tracked` run without `--repo` is labelled
        # `pre-commit` and would otherwise demonstrate nothing.
        print(
            f"{invocation.label}: git-subprocess check passed — "
            f"{len(run.files)} file(s) examined, 0 unscrubbed call(s), "
            f"0 {_FORKED_RULE}(s)."
        )
    return status


def _report_unscrubbed(label: str, failures: list[str], house_rules: HouseRules) -> int:
    """The unscrubbed-call rule's block. Unchanged in shape, and in its switch."""
    if not house_rules.git_subprocess_enabled:
        return _report_without_enforcing(label, failures)
    print(f"{label}: ❌ Unscrubbed git subprocess call (inherits GIT_DIR):")
    print("   GIT_DIR overrides cwd, so this can operate on the wrong repository.")
    print()
    for failure in failures:
        print(failure)
    print(_help_text(house_rules))
    return 1


def _report_forked(label: str, failures: list[str]) -> int:
    """The literal rule's block, which enforces on arrival.

    It does not hide behind `house_rules.git_subprocess_enabled`, and the
    asymmetry is deliberate. The unscrubbed-call rule is report-only until a
    repo names a chokepoint because the fix it demands may not exist yet —
    demanding one a repo has not got is an outage rather than a stricter gate.
    That argument does not transfer: this rule's fix ships in the same directory
    as this file, in every repo that installs these gates. A rule whose
    remediation travels with it can be enforced the day it arrives.
    """
    print(f"{label}: ❌ {len(failures)} {_FORKED_RULE}(s) written as a literal:")
    print()
    for failure in failures:
        print(failure)
    print(_forked_help_text())
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
