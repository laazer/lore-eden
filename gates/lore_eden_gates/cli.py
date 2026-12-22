#!/usr/bin/env python3
"""`lore-eden-gates` — run a profile, print its plan, classify a change set.

The command a consumer repository installs. It names a **profile**, never a
gate: adding, removing or re-flagging a gate is an edit to `registry.py`, and no
consumer's hook, CI file or orchestration profile changes.

Four things it does, and the reason each is here rather than in the hook:

* **`run --profile <name>`** resolves the scope itself through
  `precommit_git_diff.resolve_scope` and narrows it per gate by the registry's
  declared suffixes. The installed lefthook block hands lefthook **no file
  template and no `glob:`** — lefthook splits a long file list to fit the
  command-line limit and runs *several sequential invocations of the same
  command*, which across one command means a large commit invokes the runner N
  times over disjoint slices. The printed plan would then be the executed plan
  only per invocation, and a narrow profile's disclosure would print N times.
* **`--list`** prints the same plan block `run` does, from the same
  `render_plan`, and runs nothing. It **fails closed on the same conditions
  `run` does**: a consumer scripting it to decide whether to bother running
  would read exit 0 plus no lines as "nothing to do here".
* **`classify`** is advisory: it prints the profile a change set deserves and
  why, and a caller passes that to `run`.
* **`bootstrap-node`** installs the TypeScript gates' parser, and **refuses**
  rather than running `npm ci` over a `node_modules` it did not create — npm
  deletes that directory before installing.

Exit codes, which are the only part of this surface a CI job can read:
``0`` every selected gate ran and passed · ``1`` a gate ran and found something ·
``2`` **refused to run** · ``130`` interrupted. This is the runner's exit code
only: `gate_cli.guarded` still returns 1, and no gate module is edited.

Nothing here colours, animates or rewrites a line. A line, once printed, is
final — a CI log is the primary reader, and a carriage return makes a log hold
every frame while a terminal holds the last one.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple, TextIO

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

import classify_changes  # noqa: E402 - sys.path is set up just above
from environment import declared_environment  # noqa: E402 - same
from house_rules import HouseRulesError  # noqa: E402 - same
from plan import (  # noqa: E402 - same
    RECOVERY_DESTINATION,
    Plan,
    Refusal,
    plan,
    render_disclosure,
    render_empty_selection,
    render_plan,
)
from precommit_git_diff import (  # noqa: E402 - same
    DEFAULT_BASE_REF,
    STAGED,
    ResolvedScope,
    UnexaminableError,
    resolve_scope,
    scrubbed_git_env,
)
from registry import RUNNER_PYTHON, Gate, suffix_of  # noqa: E402 - same
from version import VERSION  # noqa: E402 - same

#: Every selected gate ran and passed.
EXIT_PASS = 0
#: A gate ran and found something: this run examined the change and disliked it.
EXIT_FINDING = 1
#: Refused to run. A different fact from a finding, and the whole reason the
#: split exists — collapsing refusals into 1 makes "the gates did not run" look
#: like an ordinary failure, and collapsing them into 0 is the defect this
#: library exists to remove.
EXIT_REFUSED = 2
#: Interrupted, including mid-gate. Never a traceback.
EXIT_INTERRUPTED = 130

#: The vocabulary a gate's verdict line is recognised by, borrowed from
#: `precommit_git_diff.examined_line` rather than invented a second time. A gate
#: that printed no verdict is counted as **not run**, however it exited: exit 0
#: after examining nothing is indistinguishable from a pass.
VERDICT_MARKER = ": examined "


class GateResult(NamedTuple):
    """What one dispatch came back with."""

    key: str
    #: Whether the gate printed a verdict line. Not whether it exited 0.
    ran: bool
    exit_code: int


#: A dispatcher: hand it a gate and the files it grades, get a `GateResult`.
#: Injected rather than reached for, because AC5's whole content is that the
#: *executed* gate list equals the printed one, and there is no way to capture
#: what a dispatcher was asked to run without a dispatcher you can hand in.
Dispatch = Callable[[Gate, Iterable[str]], GateResult]


def files_for_gate(entry: Gate, paths: Iterable[str]) -> tuple[str, ...]:
    """The files in ``paths`` that ``entry`` grades, in order, each once.

    Suffix matching over an already-resolved path list, which is why suffixes
    replaced lefthook globs: a glob carries gobwas `**` semantics the runner
    would have had to reimplement, and `**/*.py` matching nested files only is
    how a root-level `foo.py` came to reach no gate at all.

    The result is a tuple because the same resolved list reaches thirteen gates
    in sequence: a gate handed a mutable sequence can shorten the next gate's
    input, and the next gate then reports a pass over the files it never got.
    """
    wanted = {suffix.lower() for suffix in entry.suffixes}
    chosen: dict[str, None] = {}
    for path in paths:
        name = str(path)
        if suffix_of(name) in wanted:
            chosen.setdefault(name, None)
    return tuple(chosen)


def resolve_run_scope(repo: Path, diff_scope: str, base_ref: str) -> ResolvedScope:
    """What this run should examine — the existing answer, not a second one.

    Delegated rather than reimplemented: `resolve_scope` already knows about
    unborn HEADs, untracked files, an orphan branch and a base that does not
    resolve, and a second resolver would be a second answer to one scope word.
    That is the defect a standing workspace learning is about.
    """
    return resolve_scope(Path(repo), diff_scope, base_ref)


def _elapsed(seconds: float) -> str:
    return f"{seconds:.1f}s"


def _rollup(
    plan_object: Plan,
    *,
    ran: list[str],
    failed: list[str],
    silent: list[str],
    unstartable: list[str],
    examined: int,
    candidates: int,
    seconds: float,
) -> str:
    """The run's last line, counting verdicts rather than exit codes."""
    problems = []
    if silent:
        problems.append(f"{', '.join(silent)} printed no verdict")
    if unstartable:
        problems.append(f"{', '.join(unstartable)} could not be started")
    prefix = f"gates: profile {plan_object.profile!r} — {len(ran)} of {len(plan_object.keys)} gates ran"
    if problems:
        return (
            f"{prefix}; {'; '.join(problems)}. Refusing to report a pass. "
            f"({_elapsed(seconds)})\n"
        )
    if not ran and examined == 0:
        # Thirteen gates selected and nothing in the change set for any of them
        # to look at: the ordinary docs-only commit. It must not read as
        # thirteen passes, so the roll-up says by name that nothing was
        # examined rather than counting gates that never looked at anything.
        return (
            f"{prefix}; no file in the change set ({candidates} file(s)) is graded by "
            f"a selected gate. Nothing was examined. ({_elapsed(seconds)})\n"
        )
    return (
        f"{prefix}, {len(ran) - len(failed)} passed, {len(failed)} failed. "
        f"({_elapsed(seconds)})\n"
    )


def run_plan(
    plan_object: Plan,
    *,
    dispatch: Dispatch,
    paths: Iterable[str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    out: TextIO,
    err: TextIO,
) -> int:
    """Print the plan, execute exactly it, and report what actually ran.

    ``paths`` is the resolved scope. ``None`` means the caller has not resolved
    one, so every selected gate is dispatched; a list means the runner narrows
    per gate and **does not dispatch a gate with nothing to look at** — a gate
    handed an empty file set prints `examined 0 file(s)` and a pass, and the
    gate is not wrong to say so, which makes the runner the only place it can
    be stopped.

    ``clock`` is injected because the elapsed suffixes are part of this output:
    a test reading a real clock would be the flake this suite is not allowed to
    have.
    """
    out.write(render_plan(plan_object))
    if not plan_object.keys:
        err.write(render_empty_selection(plan_object))
        return EXIT_REFUSED

    started = clock()
    ran: list[str] = []
    failed: list[str] = []
    silent: list[str] = []
    unstartable: list[str] = []
    examined = 0
    for entry in plan_object.gates:
        if paths is None:
            files: tuple[str, ...] = ()
        else:
            files = files_for_gate(entry, paths)
            if not files:
                continue
        out.write(f"→ {entry.key}\n")
        try:
            result = dispatch(entry, files)
        except KeyboardInterrupt:
            err.write(
                f"gates: interrupted during {entry.key}; {len(ran)} of "
                f"{len(plan_object.keys)} gates ran. Nothing was established.\n"
            )
            return EXIT_INTERRUPTED
        except OSError as exc:
            # The dispatcher itself failed: `node` was not where the environment
            # said it was, the script was not shipped, the interpreter died.
            # Distinct from a finding — this gate did not examine the change —
            # and reported rather than raised, because a traceback tells the
            # operator nothing they can act on.
            out.write(f"gates: {entry.key} could not be started: {exc}\n")
            unstartable.append(entry.key)
            continue
        examined += len(files)
        if result.ran:
            ran.append(entry.key)
            if result.exit_code != 0:
                failed.append(entry.key)
        else:
            silent.append(entry.key)

    out.write(
        _rollup(
            plan_object,
            ran=ran,
            failed=failed,
            silent=silent,
            unstartable=unstartable,
            examined=examined,
            candidates=len(tuple(paths)) if paths is not None else 0,
            seconds=clock() - started,
        )
    )
    out.write(render_disclosure(plan_object))

    if silent or unstartable:
        err.write(
            "gates: refusing to report a pass over a gate that did not run — "
            f"{RECOVERY_DESTINATION}\n"
        )
        return EXIT_REFUSED
    return EXIT_FINDING if failed else EXIT_PASS


def gate_command(entry: Gate) -> list[str]:
    """How to start ``entry``.

    In path mode `workspace-gates.sh` has already put this process under the
    checkout's virtualenv, so `sys.executable` is the interpreter that has the
    gates' tools and its `bin` leads PATH. In package mode there is no such
    virtualenv at all, and `sys.executable` is whichever `python3` resolved the
    installed command — which is the honest answer either way, and is why
    package mode does not shell out to `gate-python.sh`.
    """
    script = str(_GATE_SCRIPTS / entry.script)
    if entry.runner == RUNNER_PYTHON:
        return [sys.executable, script]
    return [entry.runner, script]


def subprocess_dispatch(
    repo: Path,
    diff_scope: str,
    base_ref: str,
    *,
    out: TextIO,
    err: TextIO,
) -> Dispatch:
    """Dispatch that actually runs the gates, through their existing argv.

    ``--repo``/``--scope``/``--base`` plus positional files is the contract every
    gate already has, so no gate module is edited. The scope word handed over is
    the one that was *asked for*, not the one `resolve_scope` resolved it to:
    `since` is an internal resolution and `resolve_gate_scope` refuses a scope it
    does not recognise, correctly.
    """

    def dispatch(entry: Gate, files: Iterable[str] = ()) -> GateResult:
        proc = subprocess.run(
            [
                *gate_command(entry),
                "--repo",
                str(repo),
                "--scope",
                diff_scope,
                "--base",
                base_ref,
                *files,
            ],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=False,
            env=scrubbed_git_env(),
        )
        out.write(proc.stdout)
        err.write(proc.stderr)
        return GateResult(
            key=entry.key,
            ran=VERDICT_MARKER in proc.stdout or VERDICT_MARKER in proc.stderr,
            exit_code=proc.returncode,
        )

    return dispatch


def bootstrap_node(out: TextIO, err: TextIO) -> int:
    """Install the TypeScript gates' parser, or refuse to wipe one.

    `npm ci` **deletes `node_modules` before it installs**. In package mode that
    directory is inside `site-packages`, which is not where a consumer would
    look, and it may be one they also use — so a pre-existing one is a refusal
    naming the directory, not a warning followed by the deletion.
    """
    modules = _GATE_SCRIPTS / "node_modules"
    if modules.exists():
        err.write(
            f"gates: {modules} already exists, and `npm ci` removes node_modules "
            "before installing. Refusing to delete a directory this command did "
            f"not create; remove it yourself if it is stale.\n"
            f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
        )
        return EXIT_REFUSED
    try:
        proc = subprocess.run(
            ["npm", "ci", "--prefix", str(_GATE_SCRIPTS)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        err.write(f"gates: npm could not be started: {exc}\n")
        return EXIT_REFUSED
    out.write(proc.stdout)
    err.write(proc.stderr)
    if proc.returncode != 0:
        err.write(f"gates: `npm ci` failed in {_GATE_SCRIPTS}.\n")
        return EXIT_REFUSED
    out.write(f"gates: installed the TypeScript gates' parser in {modules}\n")
    return EXIT_PASS


def _scope_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", default=".", help="The repository to grade.")
    parser.add_argument("--scope", default=STAGED, help="staged | worktree | branch.")
    parser.add_argument("--base", default=DEFAULT_BASE_REF, help="Comparison base.")


def _selection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", default="full", help="Which named gate set to run.")
    parser.add_argument("--surface", default="ci", help="hook | ci | orchestration.")
    parser.add_argument(
        "--toolchain",
        action="append",
        default=None,
        dest="toolchains",
        help="A tool this environment declares it has; repeatable. Wins over the "
        "repository's own declaration.",
    )
    parser.add_argument(
        "--require-version",
        default=None,
        help="Refuse unless this is exactly the installed version, so a consumer "
        "on a different pin is told rather than silently graded by other rules.",
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line. No `--force`, no `--allow-empty`, no `--ignore-environment`.

    A dismissible refusal is the hook-skipping flag wearing a different hat, and
    the one thing this library exists to remove is a run that reports a pass
    over nothing examined.
    """
    parser = argparse.ArgumentParser(
        prog="lore-eden-gates",
        description="Run lore-eden's shared gates by profile name.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_only",
        help="Print the gates this environment and profile would run, and exit.",
    )
    _selection_arguments(parser)
    _scope_arguments(parser)

    sub = parser.add_subparsers(dest="command")
    run_parser = sub.add_parser("run", help="Run a profile's gates.")
    _selection_arguments(run_parser)
    _scope_arguments(run_parser)
    classify_parser = sub.add_parser(
        "classify", help="Print the profile a change set deserves, and why."
    )
    _scope_arguments(classify_parser)
    sub.add_parser(
        "bootstrap-node",
        help="Install the TypeScript gates' node parser into this package.",
        description="Install the TypeScript gates' node dependencies with `npm ci`, "
        "refusing rather than deleting a node_modules this command did not create.",
    )
    return parser


def _resolved_plan(args: argparse.Namespace, repo: Path) -> Plan:
    environment = declared_environment(
        args.surface, repo=repo, toolchains=args.toolchains
    )
    return plan(args.profile, environment, repo=repo)


def main(argv: list[str] | None = None) -> int:
    """The entry point. Every refusal ends at the one recovery destination."""
    args = build_parser().parse_args(argv)
    out, err = sys.stdout, sys.stderr

    if args.command == "bootstrap-node":
        return bootstrap_node(out, err)

    repo = Path(args.repo)
    if args.command == "classify":
        chosen = classify_changes.classify_scope(
            repo, diff_scope=args.scope, base_ref=args.base
        )
        out.write(classify_changes.render(chosen))
        return EXIT_PASS

    if args.require_version is not None and args.require_version != VERSION:
        err.write(
            f"gates: this hook pins lore-eden-gates {args.require_version!r} and the "
            f"installed version is {VERSION!r} — refusing rather than grading your "
            "change by rules you did not pin.\n"
            f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
        )
        return EXIT_REFUSED

    try:
        plan_object = _resolved_plan(args, repo)
    except (Refusal, HouseRulesError) as exc:
        err.write(f"{exc}\n")
        return EXIT_REFUSED
    except ValueError as exc:
        err.write(f"gates: {exc}\n  {RECOVERY_DESTINATION}\n")
        return EXIT_REFUSED

    if args.list_only:
        out.write(render_plan(plan_object))
        if not plan_object.keys:
            err.write(render_empty_selection(plan_object))
            return EXIT_REFUSED
        return EXIT_PASS

    if not plan_object.keys:
        # Resolved before the scope is, so a refusal costs no git call and the
        # operator keeps the plan that was worked out.
        out.write(render_plan(plan_object))
        err.write(render_empty_selection(plan_object))
        return EXIT_REFUSED

    try:
        resolved = resolve_run_scope(repo, args.scope, args.base)
    except (UnexaminableError, OSError) as exc:
        err.write(
            f"gates: could not resolve what to examine: {exc}\n"
            f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
        )
        return EXIT_REFUSED

    return run_plan(
        plan_object,
        dispatch=subprocess_dispatch(
            repo.resolve(), args.scope, args.base, out=out, err=err
        ),
        paths=resolved.paths,
        out=out,
        err=err,
    )


if __name__ == "__main__":
    raise SystemExit(main())
