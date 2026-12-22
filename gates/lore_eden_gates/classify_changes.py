#!/usr/bin/env python3
"""Which profile a change set deserves, chosen fail-closed by declaration.

Advisory, deliberately. It prints the profile it chose and why, and a caller
passes that to `run`; nothing here makes CI self-select. The reusable workflow
takes `profile` as an input, and wiring the classifier into it would widen the
blast radius of a change that is already repo-wide.

**Fail-closed by declaration, not by luck.** It selects `full`, with a printed
reason, on each of:

* a **mixed** change set — paths mapping to more than one narrow profile, where
  neither narrow name is the honest answer: a `py` pass over a change that also
  touched `.ts` reads as the whole change having been graded;
* a path the table **does not recognise** — "no gate grades this" is not
  "nothing to run"; it is a change nobody can account for;
* a **missing comparison base**, and a scope that resolved only in degraded form;
* an **empty** change set — a run with nothing to compare is not a run with
  nothing wrong.

It does **not** write a second missing-comparison-base predicate.
`precommit_git_diff` already answers that with `GitScopeError` and
`ResolvedScope.degraded`, and two answers to one question is how `worktree` came
to mean two different things.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from precommit_git_diff import (  # noqa: E402 - sys.path is set up just above
    STAGED,
    UnexaminableError,
    resolve_scope,
)
from registry import LANGUAGE_PROFILES, LANGUAGE_SUFFIXES, suffix_of  # noqa: E402 - same

#: File suffix -> the narrow profile that grades it. Derived from the registry
#: rather than listed, so a gate added in a new language reaches the classifier
#: in the same edit that adds it.
SUFFIX_PROFILES: dict[str, str] = {
    suffix: LANGUAGE_PROFILES[language]
    for language, suffixes in LANGUAGE_SUFFIXES.items()
    for suffix in suffixes
}

#: What the classifier falls back to, and the only answer it is allowed to give
#: when it cannot account for every path.
FAIL_CLOSED_PROFILE = "full"


class Classification(NamedTuple):
    """The profile chosen, and why — never the profile alone.

    A consumer reading `full` with no reason cannot tell a deliberate widening
    from a classifier that only ever says full, so the reason and the
    fail-closed flag travel with the answer.
    """

    profile: str
    reason: str
    fail_closed: bool


def classify(paths: Iterable[str]) -> Classification:
    """The profile for an already-resolved change set."""
    unique = list(dict.fromkeys(str(path) for path in paths))
    if not unique:
        return Classification(
            FAIL_CLOSED_PROFILE,
            "the change set is empty, and a run with nothing to compare is not a "
            "run with nothing wrong",
            True,
        )

    chosen: dict[str, None] = {}
    unrecognised: list[str] = []
    for path in unique:
        profile_name = SUFFIX_PROFILES.get(suffix_of(path))
        if profile_name is None:
            unrecognised.append(path)
        else:
            chosen.setdefault(profile_name, None)

    if unrecognised:
        named = ", ".join(sorted(unrecognised)[:3])
        return Classification(
            FAIL_CLOSED_PROFILE,
            f"{len(unrecognised)} path(s) no profile accounts for ({named}); a cheap "
            "profile over a change nobody can account for is a pass over unread code",
            True,
        )
    if len(chosen) > 1:
        named = ", ".join(sorted(chosen))
        return Classification(
            FAIL_CLOSED_PROFILE,
            f"the change set spans {named}, so no narrow profile's name covers it",
            True,
        )

    only = next(iter(chosen))
    return Classification(
        only,
        f"every path in the change set is graded by the {only} profile",
        False,
    )


def classify_scope(
    repo: Path,
    *,
    diff_scope: str = STAGED,
    base_ref: str = "main",
) -> Classification:
    """The profile for the change set ``diff_scope`` resolves to in ``repo``.

    The scope comes from `precommit_git_diff.resolve_scope`, which already knows
    about unborn HEADs, untracked files and a base that does not resolve. A
    degraded resolution is treated as a missing base: `degraded` means the
    branch's commits went unread, so a classifier reading only the paths it got
    back would pick a narrow profile over a change it never saw.
    """
    try:
        resolved = resolve_scope(repo, diff_scope, base_ref)
    except (UnexaminableError, OSError) as exc:
        return Classification(
            FAIL_CLOSED_PROFILE,
            f"the comparison base {base_ref!r} did not resolve, so nothing could be "
            f"compared: {exc}",
            True,
        )
    if resolved.degraded:
        return Classification(
            FAIL_CLOSED_PROFILE,
            f"the comparison base {base_ref!r} did not resolve, so this branch's "
            "commits went unread and the change set is not the whole change",
            True,
        )
    return classify(resolved.paths)


def render(chosen: Classification) -> str:
    """Two lines: the profile, and why it was chosen."""
    verdict = "fail-closed" if chosen.fail_closed else "selected"
    return (
        f"gates: classify — profile {chosen.profile!r} ({verdict})\n"
        f"  {chosen.reason}\n"
    )


def main(argv: list[str] | None = None) -> int:
    """`classify` as a standalone entry point, for a Taskfile or a CI step."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--scope", default=STAGED)
    parser.add_argument("--base", default="main")
    args = parser.parse_args(argv)
    chosen = classify_scope(Path(args.repo), diff_scope=args.scope, base_ref=args.base)
    sys.stdout.write(render(chosen))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
