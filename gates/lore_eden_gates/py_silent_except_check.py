#!/usr/bin/env python3
"""Refuse exception handlers that catch everything and say nothing.

A broad handler is not the problem — `except Exception` around an optional
enrichment step is often right. The problem is a broad handler whose body
*discards* the failure: `pass`, `return None`, `return False`, `value = None`.
The call then reports success it never had, and the defect surfaces later as
missing data with no trace back to the throw.

So the gate is narrow on purpose. A handler that logs, re-raises, records the
error on a result, or hands it back to the caller is left alone — the failure is
visible somewhere. Only an inert body is flagged: every statement in it is a
`pass`, a `continue`/`break`, or a return/assignment of a constant or empty
container, with the exception itself unused.

`contextlib.suppress(Exception)` is the same swallow with nicer syntax, so it is
covered too. `suppress(FileNotFoundError)` — a named, expected failure — is not.

One rule reaches narrow handlers as well, because the lie is in the *signature*
rather than in the catch: a handler whose every quiet exit returns a
success-shaped value (`None`, `False`, `0`, `""`, an empty container) out of a
function annotated to return something else. `-> list[str]` returning `[]` on a
corrupt file gives the caller no way to tell empty from broken. `-> X | None`
returning None is exempt — that contract is declared, and a type checker forces
every caller to handle it.

Escape hatch: `# py-silent: allow` on the `except` (or `with suppress(...)`)
line, for a swallow that is genuinely correct and explained by a nearby comment
(best-effort cleanup on a path already failing, a cache warm that must not break
the request).

Two invocations, because the same rule has to reach both ways code enters a
workspace:

    # pre-commit (lefthook): explicit staged files, scoped to the index
    py_silent_except_check.py server/loregarden/foo.py …

    # orchestration gate: any workspace, scoped to what an agent just did
    py_silent_except_check.py --repo /path/to/workspace --scope worktree

Both are diff-scoped: a handler only fails when its `except` line is one the
change actually added or modified. Pre-existing swallows elsewhere in a touched
file are left alone — the rule is "don't add another", not "fix the tree on
sight", and a stage that blocks on debt an agent never wrote teaches the agent
to waive by reflex. Gate mode discovers its own file list from the diff,
including untracked files, which are the least-reviewed code in a run.

Nothing here is loregarden-specific: the Python source root is detected per
repo, so every workspace the control plane drives gets the same rule.

Usage: py_silent_except_check.py [files...] [--repo PATH] [--scope SCOPE] [--base REF]
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_LEFTHOOK_SCRIPTS = Path(__file__).resolve().parent
if str(_LEFTHOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_LEFTHOOK_SCRIPTS))

from interpreter import require_python  # noqa: E402 - sys.path is set up just above

# Before the imports below, not inside main(): the version this gate needs is
# needed to *import* them, so a check that ran later would never run at all.
require_python()

from house_rules import (  # noqa: E402 - same
    HouseRulesError,
    load_house_rules,
)
from precommit_git_diff import (  # noqa: E402 - sys.path is set up just above
    DEFAULT_BASE_REF,
    STAGED,
    UnexaminableError,
    UnexaminableFileError,
    git_repo_root,
    parse_python_source,
    read_source_text,
    resolve_gate_scope,
)
from py_organization_check import python_files_in_scope  # noqa: E402 - same

# Catching these catches programmer errors too, so a silent body hides anything.
_BROAD_EXCEPTIONS: frozenset[str] = frozenset({"Exception", "BaseException"})

_ALLOW_MARKER = "# py-silent: allow"

_HELP = """
💡 Fix: make the failure visible, or narrow the catch.

    except Exception:                      # ❌ the caller sees success
        return None

    except Exception as exc:               # ✅ still recovers, leaves a trace
        logger.warning("pr status lookup failed for %s: %s", name, exc)
        return None

    except FileNotFoundError:              # ✅ an expected, named failure
        return None

Logging, re-raising, recording the error on the result, or returning something
built from `exc` all satisfy this gate — the point is that something downstream
can tell the difference between "nothing to report" and "nobody looked".

The same applies to a *named* catch whose quiet exit returns a value the
signature says cannot mean failure:

    def entries(self) -> dict[str, int]:   # ❌ corrupt and empty are one value
        ...
        except OSError:
            return {}

    def entries(self) -> dict[str, int]:   # ✅ the type says it can be absent
        ...
        except OSError as exc:
            logger.warning("entry file unreadable: %s", exc)
            return {}

An `-> X | None` returning None is exempt: the contract is in the type and the
type checker makes every caller handle it.

A swallow that is genuinely right (best-effort cleanup on an already-failing
path) waives with `# py-silent: allow` on the `except` line.
"""


def _is_exempt(path: Path) -> bool:
    """Tests assert on failure paths and build deliberate broken states."""
    parts = path.parts
    return "tests" in parts or path.name.startswith("test_")


def _exception_names(node: ast.expr | None) -> list[str]:
    """Names of the exception types a handler or suppress() call catches."""
    if node is None:
        return []
    items = node.elts if isinstance(node, ast.Tuple) else [node]
    names: list[str] = []
    for item in items:
        if isinstance(item, ast.Attribute):
            names.append(item.attr)
        elif isinstance(item, ast.Name):
            names.append(item.id)
    return names


def _is_broad(node: ast.expr | None) -> bool:
    """A bare `except:` or one naming Exception/BaseException."""
    if node is None:
        return True
    return any(name in _BROAD_EXCEPTIONS for name in _exception_names(node))


#: debug/info sit below the default handler level, so a failure reported there
#: is reported nowhere. warning and above is what an operator actually sees.
_OBSERVED_LOG_LEVELS: frozenset[str] = frozenset(
    {"warning", "warn", "error", "exception", "critical", "fatal", "log"}
)

#: Names that push a failure somewhere a human will find it, in any repo. A
#: repo's own reporting helpers are not guessable, so they are configuration:
#: `surfacing_calls` in `.lore-eden-gates.json` adds to this set.
_SURFACING_CALLS: frozenset[str] = frozenset({"print", "print_exc", "capture_exception"})

#: Values a handler can return that the caller cannot tell from success.
_SUCCESS_SHAPED_CONSTANTS: tuple[object, ...] = (None, False, 0, "")

_CONTROL_FLOW_STMTS = (ast.If, ast.Try, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)
_SCOPE_STMTS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute):  # py-org: allow-isinstance
        return func.attr
    if isinstance(func, ast.Name):  # py-org: allow-isinstance
        return func.id
    return None


def _statement_observes(stmt: ast.stmt, surfacing: frozenset[str]) -> bool:
    """Whether this one statement reports the failure at a level someone sees.

    Nested defs are skipped: a logger call inside a closure declared in the
    handler runs when that closure is called, which may be never.
    """
    if isinstance(stmt, _SCOPE_STMTS):  # py-org: allow-isinstance (ast node tuple by name)
        return False
    for node in ast.walk(stmt):
        if isinstance(node, _SCOPE_STMTS) and node is not stmt:  # py-org: allow-isinstance (ast node tuple by name)
            continue
        if not isinstance(node, ast.Call):  # py-org: allow-isinstance
            continue
        name = _call_name(node)
        if name in _OBSERVED_LOG_LEVELS or name in surfacing:
            return True
    return False


def _nested_blocks(stmt: ast.stmt) -> list[list[ast.stmt]]:
    """The statement lists a compound statement can run, named explicitly.

    Spelled out per node type rather than reached for with `getattr`: the shapes
    are fixed by the grammar, and a typo'd attribute name would silently return
    nothing — a path this analysis then reports as observed.
    """
    blocks: list[list[ast.stmt]] = []
    if isinstance(stmt, ast.Try):  # py-org: allow-isinstance
        blocks.extend([stmt.body, stmt.orelse, stmt.finalbody])
        blocks.extend(nested.body for nested in stmt.handlers)
    elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):  # py-org: allow-isinstance
        blocks.extend([stmt.body, stmt.orelse])
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):  # py-org: allow-isinstance
        blocks.append(stmt.body)
    return [block for block in blocks if block]


def _paths_after(
    stmt: ast.stmt, state: bool, surfacing: frozenset[str]
) -> tuple[bool, set[bool]]:
    """What one statement does to a path that has reported ``state`` so far.

    Returns (this statement ended a path quietly, the states still falling
    through it). Split out of `_paths_through` because the arm table is the
    whole of the analysis and reads as a classification rather than as a loop.
    """
    if isinstance(stmt, ast.Raise):  # py-org: allow-isinstance
        return False, set()  # this path leaves loudly and never falls through
    if isinstance(stmt, (ast.Return, ast.Break, ast.Continue)):  # py-org: allow-isinstance
        return not state, set()  # terminates the path either way
    if isinstance(stmt, ast.If):  # py-org: allow-isinstance
        quiet = False
        falling: set[bool] = set()
        for branch in (stmt.body, stmt.orelse):
            if not branch:
                falling.add(state)  # the missing else falls straight through
                continue
            found, out = _paths_through(branch, state, surfacing)
            quiet = quiet or found
            falling |= out
        return quiet, falling
    if isinstance(stmt, _CONTROL_FLOW_STMTS):  # py-org: allow-isinstance
        # Loops may not run and handlers may not fire, so the surrounding path
        # survives alongside whatever the nested bodies do.
        quiet = False
        falling = {state}
        for block in _nested_blocks(stmt):
            found, out = _paths_through(block, state, surfacing)
            quiet = quiet or found
            falling |= out
        return quiet, falling
    return False, {state or _statement_observes(stmt, surfacing)}


def _paths_through(
    body: list[ast.stmt], observed: bool, surfacing: frozenset[str]
) -> tuple[bool, set[bool]]:
    """Walk a statement list. Returns (a quiet exit was found, states falling through).

    ``observed`` is whether the failure has already been reported on this path.
    The point of tracking it per-path rather than per-handler is that a
    conditional `raise` only covers the branch that takes it: a handler that
    re-raises when the error is fatal still returns quietly for every other
    error, and that second path is the one nobody sees.
    """
    quiet = False
    states = {observed}
    for stmt in body:
        if not states:
            break  # everything before this terminated; the rest is unreachable
        nxt: set[bool] = set()
        for state in states:
            found, out = _paths_after(stmt, state, surfacing)
            quiet = quiet or found
            nxt |= out
        states = nxt
    return quiet, states


def _has_quiet_exit(handler: ast.ExceptHandler, surfacing: frozenset[str]) -> bool:
    """Some way out of this handler reports nothing at warning level or above."""
    quiet, falling = _paths_through(handler.body, False, surfacing)
    # Falling off the end of the handler is an exit too.
    return quiet or (False in falling)


def _annotation_is_optional(annotation: ast.expr | None) -> bool:
    """Whether a signature already says this call can fail to produce a value."""
    if annotation is None:
        return False
    if isinstance(annotation, ast.Constant):  # py-org: allow-isinstance
        if annotation.value is None:
            return True
        if isinstance(annotation.value, str):  # py-org: allow-isinstance (a string annotation, not a node)
            try:
                return _annotation_is_optional(ast.parse(annotation.value, mode="eval").body)
            except SyntaxError:  # py-silent: allow - mypy's finding, not this gate's
                # An unparseable annotation is the type checker's finding, not
                # this gate's, and reading it as non-Optional only widens what
                # this rule grades.
                return False
        return False
    if isinstance(annotation, ast.BinOp) and isinstance(  # py-org: allow-isinstance
        annotation.op, ast.BitOr
    ):  # py-org: allow-isinstance
        return any(
            isinstance(side, ast.Constant) and side.value is None  # py-org: allow-isinstance
            for side in (annotation.left, annotation.right)
        )
    if isinstance(annotation, ast.Subscript):  # py-org: allow-isinstance
        base = annotation.value
        if isinstance(base, ast.Attribute):  # py-org: allow-isinstance
            return base.attr == "Optional"
        if isinstance(base, ast.Name):  # py-org: allow-isinstance
            return base.id == "Optional"
        return False
    return False


def _is_success_shaped_value(value: ast.expr | None) -> bool:
    """A returned value the caller cannot tell from a real, successful answer.

    Narrower than `_is_inert_value`: `return "unavailable"` carries something,
    `return ""` does not.
    """
    if value is None:
        return True
    if isinstance(value, ast.Constant):  # py-org: allow-isinstance
        return value.value in _SUCCESS_SHAPED_CONSTANTS
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):  # py-org: allow-isinstance
        return not value.elts
    if isinstance(value, ast.Dict):  # py-org: allow-isinstance
        return not value.keys
    return False


def _handler_owners(tree: ast.AST) -> dict[int, ast.AST]:
    """Map each handler to the innermost function containing it.

    One walk, carrying the innermost def down. Walking each def's whole body
    again, nested defs once per def around them, was half of this gate's time
    over a repository of this size when it was written that way.
    """
    owners: dict[int, ast.AST] = {}
    stack: list[tuple[ast.AST, ast.AST | None]] = [(tree, None)]
    while stack:
        node, owner = stack.pop()
        for child in ast.iter_child_nodes(node):
            kind = type(child)
            if kind is ast.ExceptHandler and owner is not None:
                owners[id(child)] = owner
            inner = child if kind in (ast.FunctionDef, ast.AsyncFunctionDef) else owner
            stack.append((child, inner))
    return owners


def _returns_success_shape(
    handler: ast.ExceptHandler, owner: ast.AST | None, surfacing: frozenset[str]
) -> bool:
    """The handler hands back a value the caller cannot tell from a real answer.

    An Optional return type is exempt: `-> Action | None` returning None is the
    documented contract, and a type checker forces every caller to handle it.
    That is the difference between it and `-> list[str]` returning `[]` on a
    corrupt file, where an empty answer and a broken one are the same value.
    """
    returns = [
        n
        for n in ast.walk(handler)
        if isinstance(n, ast.Return)  # py-org: allow-isinstance
    ]
    if not returns:
        return False
    # Path-aware for the same reason the walk is: a `raise` on one branch says
    # nothing about the branch that returns instead.
    if not _has_quiet_exit(handler, surfacing):
        return False
    # Only a reference inside the *returned value* means the error reached the
    # caller. `if fatal(exc): raise` reads the exception to make a decision and
    # then returns the empty answer anyway, which is the shape this catches.
    if handler.name and any(
        node.id == handler.name
        for ret in returns
        for node in ast.walk(ret)
        if isinstance(node, ast.Name)  # py-org: allow-isinstance
    ):
        return False  # the exception itself is carried into the result
    inert = [n for n in returns if _is_success_shaped_value(n.value)]
    if len(inert) != len(returns):
        return False
    # Only claim this when the signature proves the caller cannot tell. An
    # unannotated `except FileNotFoundError: return None` is an expected, named
    # failure — the case this gate has always deliberately left alone — and an
    # annotated `-> X | None` says so in the type. What is left is the shape
    # that actually lies: `-> list[str]` returning `[]`, `-> bool` returning
    # False.
    if not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):  # py-org: allow-isinstance
        return False
    if owner.returns is None or _annotation_is_optional(owner.returns):
        return False
    return True


def _is_inert_value(value: ast.expr | None) -> bool:
    """A constant or empty container — a value carrying nothing about the error."""
    if value is None or isinstance(value, ast.Constant):
        return True
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        return not value.elts
    if isinstance(value, ast.Dict):
        return not value.keys
    return False


def _is_inert_body(body: list[ast.stmt]) -> bool:
    """True when nothing in the body records, reports, or re-raises the failure."""
    for stmt in body:
        if isinstance(stmt, (ast.Pass, ast.Continue, ast.Break)):
            continue
        if isinstance(stmt, ast.Return) and _is_inert_value(stmt.value):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue  # a docstring or bare `...`
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and _is_inert_value(stmt.value):
            continue
        return False
    return True


def _is_suppress_call(node: ast.expr) -> ast.Call | None:
    """The `contextlib.suppress(...)` call this context manager expression is."""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)  # py-org: allow-dynamic (ast node)
    return node if name == "suppress" else None


def _line_waives(lines: list[str], lineno: int) -> bool:
    if 1 <= lineno <= len(lines):
        return _ALLOW_MARKER in lines[lineno - 1]
    return False


def _handler_detail(
    node: ast.ExceptHandler, owner: ast.AST | None, surfacing: frozenset[str]
) -> str | None:
    """What is wrong with this handler, or None when nothing is.

    Two rules, one anchor. The first is the original: a broad catch whose body
    discards the failure. The second is narrower about the catch and stricter
    about the exit — any catch, named or broad, whose every quiet exit returns a
    value the signature says cannot mean failure.
    """
    names = ", ".join(_exception_names(node.type)) or "bare except"
    if _is_broad(node.type) and _is_inert_body(node.body):
        return f"`{names}` with nothing logged, raised, or recorded"
    if _returns_success_shape(node, owner, surfacing):
        return (
            f"`{names}` returns a value indistinguishable from success; return a "
            "failure-carrying result (ok=False / error=…), raise, or log at warning+"
        )
    return None


def _suppress_detail(node: ast.With | ast.AsyncWith) -> tuple[int, str | None]:
    """The `suppress(Exception)` finding for a `with`, anchored on the call."""
    for item in node.items:
        call = _is_suppress_call(item.context_expr)
        if call is None:
            continue
        broad = [
            n
            for n in _exception_names(ast.Tuple(elts=list(call.args)))
            if n in _BROAD_EXCEPTIONS
        ]
        if broad:
            caught = f"suppress({', '.join(broad)})"
            return call.lineno, f"`{caught}` with nothing logged, raised, or recorded"
    return 0, None


def violations_in(
    path: Path, *, repo: Path | None, surfacing: frozenset[str] = _SURFACING_CALLS
) -> list[tuple[int, str]]:
    """(line, what is wrong there) for every silent catch in the file.

    ``repo`` is the boundary `read_source_text` grades against, required and
    keyword-only for the same reason it is there: a default would let this read
    site drop the check while the other one kept it.

    ``surfacing`` is the repo's own reporting helpers on top of the universal
    ones — see `house_rules.HouseRules.surfacing_calls`. It defaults to the
    universal set so an in-process caller testing the rule needs no config.
    """
    source = read_source_text(path, repo=repo)
    try:
        tree = parse_python_source(source, path)
    except SyntaxError as exc:
        # "Ruff will speak up" was an assumption about a *different* run. This
        # one graded the file and found nothing, which is not the same as the
        # file being clean, so it says so instead of returning an empty list.
        raise UnexaminableFileError(
            f"{path}:{exc.lineno}: this run could not parse it, so it cannot be "
            f"reported clean ({exc.msg})"
        ) from exc

    lines = source.splitlines()
    owners = _handler_owners(tree)
    found: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            detail = _handler_detail(node, owners.get(id(node)), surfacing)
            lineno = node.lineno
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            lineno, detail = _suppress_detail(node)
        else:
            continue

        if detail is None or _line_waives(lines, lineno):
            continue
        found.append((lineno, detail))

    return sorted(found)


@dataclass(frozen=True)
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


def parse_argv(argv: list[str]) -> Invocation:
    files: list[Path] = []
    repo_arg: str | None = None
    diff_scope = STAGED
    base_ref = DEFAULT_BASE_REF
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--repo" and index + 1 < len(argv):
            repo_arg, index = argv[index + 1], index + 2
        elif arg == "--scope" and index + 1 < len(argv):
            diff_scope, index = argv[index + 1], index + 2
        elif arg == "--base" and index + 1 < len(argv):
            base_ref, index = argv[index + 1], index + 2
        else:
            if arg.endswith(".py"):
                files.append(Path(arg))
            index += 1
    repo = Path(repo_arg).resolve() if repo_arg else git_repo_root()
    label = "pre-commit" if diff_scope == STAGED and repo_arg is None else "gate"
    return Invocation(files, repo, diff_scope, base_ref, label)


def _graded_files(repo: Path | None, candidates: Sequence[Path], discovered: bool) -> list[Path]:
    """The Python files in scope that this gate has an opinion about.

    The language and source-root filtering is shared with the organization
    gate; the exemptions are this gate's own.
    """
    in_scope = python_files_in_scope(repo, candidates, discovered)
    return [path for path in in_scope if not _is_exempt(path)]


def main(argv: list[str]) -> int:
    invocation = parse_argv(argv)
    try:
        return _check(invocation)
    except UnexaminableError as exc:
        # One handler for the one invariant: a scope this run could not resolve,
        # and a file it could not read, are both things it did not examine.
        print(f"{invocation.label}: cannot determine what to examine: {exc}")
        return 1
    except HouseRulesError as exc:
        # A repo whose gate configuration cannot be read is not a repo this run
        # graded with the rules it was told to use.
        print(f"{invocation.label}: {exc}")
        return 1


def _check(invocation: Invocation) -> int:
    run = resolve_gate_scope(
        label=invocation.label,
        repo=invocation.repo,
        diff_scope=invocation.diff_scope,
        base_ref=invocation.base_ref,
        explicit_files=invocation.files,
        select=_graded_files,
    )
    candidates = run.files
    if not candidates:
        return 0

    surfacing = _SURFACING_CALLS | frozenset(load_house_rules(invocation.repo).surfacing_calls)
    failures: list[str] = []
    for path in candidates:
        touched = run.touched_lines(path)
        for lineno, detail in violations_in(path, repo=run.repo, surfacing=surfacing):
            if touched is not None and lineno not in touched:
                continue
            failures.append(f"   {path}:{lineno}: {detail}")

    if not failures:
        if invocation.label == "gate":
            # A stage transition should log that the check ran, not just that it
            # did not fail — a gate that prints nothing reads like a gate that
            # never executed.
            print("gate: silent-exception check passed.")
        return 0

    print(f"{invocation.label}: ❌ Silently caught exception:")
    print("   A handler that discards the failure reports success the code never had.")
    print()
    for failure in failures:
        print(failure)
    print(_HELP)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
