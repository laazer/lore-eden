#!/usr/bin/env python3
"""Insert or refresh lore-eden's managed hook block in a workspace lefthook.yml.

Splitting this out of the shell wrapper is not ceremony: the edit has to find the
`pre-commit:` section, find its `commands:` map, match that map's indentation, and
replace an existing managed block without disturbing anything around it. That is
text surgery on someone else's config file, and doing it in awk is how you corrupt
a repo you do not own.

The block that goes in is now **one command naming a profile**, in one of two
modes:

* `--mode path` (the default) invokes `scripts/workspace-gates.sh` out of a
  lore-eden checkout: by relative path in this repository's own `lefthook.yml`,
  and through the launcher `workspace_launcher.py` writes everywhere else;
* `--mode package` invokes the bare name `lore-eden-gates`, which a repository
  with no lore-eden checkout anywhere on the machine has on PATH from the wheel.

It carries **no gate name, no `glob:` and no file template.** No gate name,
because the gate list lives in `registry.py` and adding one must not be an edit
to anybody's hook. No file list, because lefthook splits a long one to fit the
command-line limit and runs *several sequential invocations of the same command*
— harmless across thirteen narrow commands, and across one command it means a
large commit invokes the runner N times over disjoint slices, so the printed plan
is the executed plan only per invocation and a narrow profile's disclosure prints
N times. The runner resolves the staged set itself instead.

Stdlib only — this runs against arbitrary workspaces, which may have no venv.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Literal, get_args

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

import profiles  # noqa: E402 - path set above
from house_rules import HouseRulesError, load_house_rules  # noqa: E402 - same
from registry import GATES, Gate  # noqa: E402 - same
from version import VERSION  # noqa: E402 - same
from workspace_launcher import LAUNCHER, LauncherRefused, sync_launcher  # noqa: E402 - same

BEGIN_MARKER = "# >>> lore-eden gate guardrails (managed) >>>"
END_MARKER = "# <<< lore-eden gate guardrails (managed) <<<"

#: Markers written by loregarden's predecessor of this installer. Recognised so
#: that installing over a repo which still carries the old block replaces it
#: rather than stacking a second copy beside it — two blocks would run every
#: gate twice, which is the exact defect this library exists to remove.
LEGACY_MARKERS = (
    (
        "# >>> loregarden organization guardrails (managed) >>>",
        "# <<< loregarden organization guardrails (managed) <<<",
    ),
)

#: The one lefthook command this block writes, and the name the wheel puts on
#: PATH. Namespaced deliberately: a workspace may already have a `gates` of its
#: own, and a second entry under the same key in the same map is a duplicate
#: YAML key — the parser either errors or silently keeps one, quietly disabling
#: the workspace's existing gate.
COMMAND_NAME = "lore-eden-gates"

#: The two install modes, as a closed vocabulary rather than a bare `str`: these
#: are compared by equality in three functions, and a fourth spelling arriving
#: from argv would fall through to path mode and write a block naming a checkout
#: the consumer has not got.
Mode = Literal["path", "package"]

#: Invoke the runner out of a lore-eden checkout, by path.
MODE_PATH: Mode = "path"
#: Invoke it by name, from the installed wheel. For a repository that has no
#: lore-eden checkout on the machine at all.
MODE_PACKAGE: Mode = "package"
#: Read off the type rather than re-listed, so `--mode`'s accepted values and the
#: annotation cannot disagree.
MODES: tuple[Mode, ...] = get_args(Mode)

#: The profile a hook installs unless told otherwise: every gate, declared for
#: the hook surface only, so the same name in a CI log would refuse rather than
#: mean something it was never asked.
DEFAULT_PROFILE = "precommit"

#: A bare YAML key — `my-command:` with nothing after it. Used only to count the
#: commands a block being replaced used to hold, for the line that says so.
_BARE_KEY = re.compile(r"^[A-Za-z0-9_.-]+:$")


def self_hosted_entry(gates_root: Path, repo_root: Path | None) -> str | None:
    """The runner's repo-relative path when the gates live inside the target repo.

    That is this repo installing its own gates: lefthook executes commands from
    the repo root, so a relative path resolves in every clone. None everywhere
    else, where the only path there is belongs to one machine.
    """
    if repo_root is None:
        return None
    entry = (gates_root.parent / "scripts" / "workspace-gates.sh").resolve()
    root = repo_root.resolve()
    return str(entry.relative_to(root)) if entry.is_relative_to(root) else None


def runner_invocation(gates_root: Path, repo_root: Path | None, mode: Mode) -> str:
    """How the block starts the runner, in ``mode``.

    Outside this repo path mode goes through the launcher, never an absolute
    path: the block is committed, and on anyone else's machine that path does not
    exist, so every commit there is refused.
    """
    if mode == MODE_PACKAGE:
        return COMMAND_NAME
    entry = self_hosted_entry(gates_root, repo_root)
    return f"bash {entry}" if entry else f"bash {LAUNCHER} workspace-gates.sh"


def run_line(gates_root: Path, repo_root: Path | None, mode: Mode, profile: str) -> str:
    """The one `run:` line, with no file template and no glob to narrow it."""
    invocation = runner_invocation(gates_root, repo_root, mode)
    pin = f" --require-version {VERSION}" if mode == MODE_PACKAGE else ""
    return f"{invocation} run --profile {profile} --surface hook --scope staged{pin}"


def render_block(
    gates_root: Path,
    indent: str,
    repo_root: Path | None = None,
    excluded: dict[str, str] | None = None,
    *,
    gates: tuple[Gate, ...] = GATES,
    mode: Mode = MODE_PATH,
    profile: str = DEFAULT_PROFILE,
) -> list[str]:
    """The managed block: one command, naming ``profile``.

    ``gates`` is accepted and deliberately unused in the rendering. That is the
    claim this function makes, and the test that matters renders the block with
    a synthetic registry entry added and asserts the output is byte-identical:
    **the installed block is not a function of the gate list at all.** Half a
    check that merely looks for today's gate names would still pass against a
    file that enumerated gates under names the registry does not use.

    ``excluded`` names gates this repo has opted out of, with the reason. The
    block can no longer omit one — it names no gate — so the reasons are written
    into it as comments and the *runner* reads the same config and excludes them
    from the plan. A gate missing on purpose has to read as a decision rather
    than as an install that went wrong.
    """
    body = [
        BEGIN_MARKER,
        "# Generated by lore-eden's install-workspace-hooks.sh — do not edit by",
        "# hand; re-run that script to refresh. The rules live in lore-eden.",
        "#",
        "# One command, naming a profile. Adding, removing or re-flagging a gate",
        "# is an edit in the library and no line here changes. No glob and no",
        "# file template either, so lefthook has no list to split into several",
        "# invocations of this one command; the runner resolves the scope itself",
        "# and narrows it per gate by the suffixes the registry declares.",
    ]
    for name, reason in sorted((excluded or {}).items()):
        body.append(f"# Not installed — {name}: {reason}")
    body.extend(
        [
            f"{COMMAND_NAME}:",
            # Quoted: an unquoted YAML scalar carrying `: ` is read as a nested
            # mapping, and lefthook refuses the whole file rather than that
            # one command — so every gate stops running at once.
            f'  name: "lore-eden gates (profile: {profile})"',
            f"  run: {run_line(gates_root, repo_root, mode, profile)}",
            END_MARKER,
        ]
    )
    return [f"{indent}{line}" if line.strip() else line for line in body]


def colliding_commands(lines: list[str]) -> list[str]:
    """The managed name already defined outside the managed block.

    Namespacing makes this near-impossible, but writing a duplicate key into
    someone else's config is bad enough to be worth refusing rather than
    discovering later as a gate that stopped running.
    """
    defined = {
        line.strip().rstrip(":")
        for line in lines
        if line.strip().endswith(":") and not line.strip().startswith("#")
    }
    return [COMMAND_NAME] if COMMAND_NAME in defined else []


def find_commands_map(lines: list[str]) -> tuple[int, str] | None:
    """Return (line index of `commands:`, the literal indent for its entries).

    The entry indent is read from the first existing entry rather than assumed,
    so this matches whatever style the target repo already uses — *literally*,
    including a tab. YAML forbids tabs for indentation, so such a file is
    already invalid; writing a space-indented block beside the tabs would make
    it *look* valid while lefthook still could not read it.
    """
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith("pre-commit:"))
    except StopIteration:
        return None
    commands = None
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line and not line[0].isspace():
            break  # next top-level section; pre-commit had no commands map
        if line.strip() == "commands:":
            commands = i
            break
    if commands is None:
        return None

    map_prefix = lines[commands][: len(lines[commands]) - len(lines[commands].lstrip())]
    entry_indent = map_prefix + ("\t" if map_prefix.endswith("\t") else "  ")
    for i in range(commands + 1, len(lines)):
        line = lines[i]
        if not line.strip():
            continue
        prefix = line[: len(line) - len(line.lstrip())]
        if len(prefix) <= len(map_prefix):
            break
        entry_indent = prefix
        break
    return commands, entry_indent


def managed_block_spans(lines: list[str]) -> tuple[list[tuple[int, int]], str]:
    """Every managed block in ``lines``, and a description of any malformation.

    Returns ``(spans, problem)``; ``problem`` is empty when the markers are
    well-formed. This is the function that stops the installer eating a file it
    does not own: a `BEGIN` with no `END` is what an interrupted run, a bad
    merge or a hand-edit leaves behind, and scanning forward for an `END` that
    is not there and treating the rest of the file as the block deletes the
    repository's own commands under a report of success.

    Legacy markers count as the managed block too, so installing over a repo
    that still carries the predecessor's block replaces it instead of leaving
    both in place.
    """
    marker_pairs = ((BEGIN_MARKER, END_MARKER), *LEGACY_MARKERS)
    begins = {begin for begin, _ in marker_pairs}
    ends = {end for _, end in marker_pairs}

    spans: list[tuple[int, int]] = []
    open_at: int | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped in begins:
            if open_at is not None:
                return spans, (
                    f"carries a managed begin marker at line {open_at + 1} that is "
                    f"never closed before the one at line {index + 1}"
                )
            open_at = index
        elif stripped in ends:
            if open_at is None:
                return spans, (
                    f"carries a managed end marker at line {index + 1} with no begin "
                    "marker before it"
                )
            spans.append((open_at, index))
            open_at = None
    if open_at is not None:
        return spans, (
            f"carries a managed begin marker at line {open_at + 1} with no end marker "
            "after it"
        )
    return spans, ""


def without_spans(lines: list[str], spans: list[tuple[int, int]]) -> list[str]:
    """``lines`` with every managed block removed."""
    inside = {index for start, end in spans for index in range(start, end + 1)}
    return [line for index, line in enumerate(lines) if index not in inside]


def commands_in(block: list[str]) -> int:
    """How many lefthook commands a block holds, for the line that says so."""
    return sum(1 for line in block if _BARE_KEY.match(line.strip()))


def end_of_commands_map(lines: list[str], commands_index: int, entry_indent: str) -> int:
    """First line after the commands map ends."""
    map_prefix = lines[commands_index][
        : len(lines[commands_index]) - len(lines[commands_index].lstrip())
    ]
    end = len(lines)
    for i in range(commands_index + 1, len(lines)):
        line = lines[i]
        if not line.strip():
            continue
        prefix = line[: len(line) - len(line.lstrip())]
        if len(prefix) <= len(map_prefix):
            end = i
            break
    # Do not swallow blank lines that separate sections.
    while end > commands_index + 1 and not lines[end - 1].strip():
        end -= 1
    return end


class Refused(RuntimeError):
    """The installer will not touch this file, and says why.

    One type for every reason, so `main` has a single place that reports and
    exits 1 rather than a branch per check — and so a check added later cannot
    forget to leave the file alone.
    """


def _refuse(message: str) -> int:
    print(f"skip: {message}", file=sys.stderr)
    return 1


def read_config(config: Path) -> tuple[list[str], str]:
    """The file's lines and its own line ending.

    `newline=""` so the ending survives the read: in universal-newline mode a
    CRLF file arrives as LF, the block is written back with bare newlines, every
    later diff rewrites the whole file, and `--check` compares the two spellings
    and reports drift forever. `Path.read_text` only took `newline` from 3.13 and
    these gates floor at 3.10, so this is spelled with `open`.
    """
    try:
        with open(config, encoding="utf-8", newline="") as handle:
            original = handle.read()
    except OSError as exc:
        raise Refused(f"cannot read {config}: {exc}") from exc
    return original.splitlines(), "\r\n" if "\r\n" in original else "\n"


def locate_target(config: Path, lines: list[str]) -> tuple[list[tuple[int, int]], list[str], int, str]:
    """(managed blocks, the file without them, the commands index, entry indent).

    Every way this can go wrong is a refusal that writes nothing, because the
    failure mode that matters is not a crash — it is the installer deciding where
    the block ends by itself and taking the rest of the file with it.
    """
    spans, problem = managed_block_spans(lines)
    if problem:
        raise Refused(
            f"{config} {problem}; refusing to guess where the block ends rather than "
            "taking the rest of the file with it. Fix the markers and re-run."
        )
    rest = without_spans(lines, spans)
    located = find_commands_map(rest)
    if located is None:
        raise Refused(f"{config} has no pre-commit commands map")
    collisions = colliding_commands(rest)
    if collisions:
        raise Refused(
            f"{config.parent} already defines {', '.join(collisions)} outside the "
            "managed block; rename or remove it first rather than have two entries "
            "under one key"
        )
    commands_index, entry_indent = located
    return spans, rest, commands_index, entry_indent


def resolved_exclusions(config: Path) -> dict[str, str]:
    """This repo's declined gates, validated against the registry.

    A typo that silently installed the gate the repo meant to decline is exactly
    the double-gating this feature prevents, so an unknown name is refused and
    nothing is written. A malformed config is likewise not "no exclusions":
    installing the full block over a repo that asked for a subset is the thing
    this is for. The known names come from the registry, which is the only
    enumeration left.
    """
    try:
        excluded = load_house_rules(config.parent).excluded_gates
    except HouseRulesError as exc:
        raise Refused(str(exc)) from exc
    unknown = sorted(set(excluded) - {entry.key for entry in GATES})
    if unknown:
        known = ", ".join(entry.key for entry in GATES)
        raise Refused(
            f"{config.parent} excludes unknown gate(s) {', '.join(unknown)}; known "
            f"names are {known}"
        )
    return excluded


def write_config(config: Path, updated: list[str], newline: str) -> None:
    """Replace the file, keeping the line ending it arrived with."""
    try:
        with open(config, "w", encoding="utf-8", newline="") as handle:
            handle.write(newline.join(updated) + newline)
    except OSError as exc:
        raise Refused(f"cannot write {config}: {exc}") from exc


def announce(config: Path, args: argparse.Namespace) -> None:
    """What this run is about to do, before it does it.

    The installer edits a file it does not own, so the one thing an operator
    needs is whether it touched anything and what it put there.
    """
    pin = f" · {COMMAND_NAME} {VERSION} (pinned)" if args.mode == MODE_PACKAGE else ""
    print(f"install-workspace-hooks: mode {args.mode} · profile {args.profile}{pin}")
    print(
        "install-workspace-hooks: 1 command — "
        f"{run_line(Path(args.gates_root), config.parent, args.mode, args.profile)}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument(
        "--gates-root",
        required=True,
        help="Directory holding the gate scripts, for path mode.",
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--mode",
        choices=MODES,
        default=MODE_PATH,
        help="path: invoke the runner out of this checkout (the default, and what "
        "lore-eden's own hooks use). package: invoke it by name, for a repository "
        "with no lore-eden checkout.",
    )
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        help="The named gate set the installed command runs.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = Path(args.config)

    if args.profile not in profiles.PROFILES:
        known = ", ".join(profiles.PROFILE_NAMES)
        return _refuse(f"unknown profile {args.profile!r}; known profiles are {known}")

    try:
        lines, newline = read_config(config)
        spans, rest, commands_index, entry_indent = locate_target(config, lines)
        block = render_block(
            Path(args.gates_root),
            entry_indent,
            repo_root=config.parent,
            excluded=resolved_exclusions(config),
            mode=args.mode,
            profile=args.profile,
        )
        announce(config, args)
        # Exactly one block is the only state that can be "already current". Two
        # is drift in its own right: every gate twice, and `--check` would
        # otherwise compare against whichever copy came last.
        existing = lines[spans[0][0] : spans[0][1] + 1] if len(spans) == 1 else []
        gates_root = Path(args.gates_root)
        launched = args.mode == MODE_PATH and not self_hosted_entry(gates_root, config.parent)
        stale = sync_launcher(config.parent, gates_root, check=args.check) if launched else []
        if args.check:
            for part in stale:
                print(f"outdated: {config.parent} {part}")
        elif LAUNCHER in stale:
            print(f"installed: {config.parent} — {LAUNCHER} written")
        if existing == block:
            if args.check and stale:
                return 1
            print(f"ok: {config.parent} managed block unchanged, already current")
            return 0
        if args.check:
            print(f"{'outdated' if spans else 'missing'}: {config.parent} managed block")
            return 1

        insert = end_of_commands_map(rest, commands_index, entry_indent)
        write_config(config, [*rest[:insert], *block, *rest[insert:]], newline)
    except (Refused, LauncherRefused) as exc:
        return _refuse(str(exc))

    if spans:
        was = sum(
            commands_in([lines[i] for i in range(start, end + 1)]) for start, end in spans
        )
        print(
            f"installed: {config.parent} — managed block replaced "
            f"(was {was} commands, now 1)"
        )
    else:
        print(f"installed: {config.parent} — managed block written (1 command)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
