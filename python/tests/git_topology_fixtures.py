"""Synthetic git histories for `test_git_topology.py`, and the heuristic it retires.

Three things live here rather than in the suite that uses them:

* **The histories.** `branch_base()` answers a question about topology, so the
  only honest test of it builds the topology. Building one takes a handful of
  `git` calls and a committer identity, which is noise in an assertion.
* **The museum piece.** `nearest_land_subject()` is the resolver lor-what-new-234
  deletes, kept alive *only* so the regression can show the fix is load-bearing:
  that the old rule returns a different sha whose diff over the pinned file is
  non-empty. Without it, "the resolved base is X" is a tautology against
  whatever the implementation returns.
* **The needles.** `test_git_topology.py` asserts that no file under
  `python/tests/` contains the literals the deleted heuristics were written from.
  The scan covers every file under that directory, *this one included*, so each
  needle is spelled in fragments: written whole it would be its own only hit, and
  a conformance test that can only ever fail on itself checks nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lore_eden.git import run_git

REPO_ROOT = Path(__file__).resolve().parents[2]

#: `Land `, the commit-subject prefix the deleted heuristic matched on. Two
#: fragments on purpose — see this module's docstring.
LAND_SUBJECT_PREFIX = "Land" + " "

#: The argv word no test module may spell any more: resolving a base is
#: `lore_eden.testing.git_topology`'s job, not a suite's.
MERGE_BASE_ARGV = "merge" + "-base"

#: The sentence the deleted docstrings argued the wrong rule from. It was true
#: of a worktree's *local* `main` and was never true of `origin/main`, which is
#: what the resolver asks first.
STALE_RATIONALE = " ".join(("hundreds", "of", "commits", "behind"))

#: The file the reported defect misfired on. Relative, as the pins spell it.
PINNED_RELATIVE = "python/lore_eden/security/__init__.py"

_IDENTITY = ("-c", "user.email=t@example.invalid", "-c", "user.name=test")


def git(root: Path, *args: str) -> str:
    """Run `git *args` in ``root``, insisting it worked, and return its stdout.

    Fixture setup has no interesting failure modes: a `git` call that did not
    do what it was told leaves a history nothing downstream can be read from,
    so it raises here rather than producing a quietly wrong topology.
    """
    return run_git([*args], cwd=root, check=True).stdout


def commit(root: Path, subject: str) -> str:
    """Commit everything in ``root`` under a fixed identity; return the new sha."""
    git(root, "add", "-A")
    git(root, *_IDENTITY, "commit", "-qm", subject)
    return git(root, "rev-parse", "HEAD").strip()


def write(root: Path, relative: str, text: str) -> None:
    """Write ``text`` at ``relative``, creating the directories it needs."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def new_repo(tmp_path: Path, *, name: str = "repo", initial_branch: str = "main") -> Path:
    """An empty repository at ``tmp_path / name`` on ``initial_branch``.

    ``initial_branch`` is a parameter because the trunk name is the thing under
    test: a bare `git init` still produces `master` wherever
    `init.defaultBranch` is unset, CI images included.
    """
    root = tmp_path / name
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", initial_branch)
    return root


@dataclass(frozen=True)
class RefreshTopology:
    """The history the reported defect needs, and the shas to assert against.

    Built exactly as lor-what-new-79's branch was: a landed commit on the
    branch, *then* an unrelated commit on main that legitimately edits the
    pinned file, then a merge of main into the branch, then the branch's own
    work. The pinned file in the working tree is byte-identical to
    ``main_tip``'s version, so the honest answer to "did this branch change it?"
    is no.
    """

    root: Path
    #: The nearest `Land `-subjected ancestor: what the deleted heuristic returns.
    land_commit: str
    #: The main-only commit that edited the pinned file, and the main tip the
    #: `Refresh` merge brought in: what `branch_base()` must return.
    main_tip: str
    #: The merge commit, so a test can show `main_tip` is reachable through it.
    refresh_merge: str
    pinned_relative: str


def refresh_from_main_topology(tmp_path: Path) -> RefreshTopology:
    """The history in `RefreshTopology`, in one repository under ``tmp_path``.

    No remote: the defect does not need one, and a repository whose only trunk
    is a local branch is the harder case for trunk detection.
    """
    root = new_repo(tmp_path, name="refresh")

    write(root, PINNED_RELATIVE, '"""The security barrel."""\n\n__all__ = ["Secret"]\n')
    write(root, "python/lore_eden/mcp/protocol.py", "# protocol\n")
    commit(root, "root: the state both branches fork from")

    git(root, "checkout", "-q", "-b", "loregarden/lor-what-new-79")
    write(root, "python/lore_eden/security/authority.py", "# landed elsewhere\n")
    land_commit = commit(root, f"{LAND_SUBJECT_PREFIX}lor-what-new-72: an unrelated landing")

    # The commit that makes the defect: on MAIN, after the `Land ` commit, and a
    # legitimate edit to the pinned file.
    git(root, "checkout", "-q", "main")
    write(
        root,
        PINNED_RELATIVE,
        '"""The security barrel."""\n\nfrom .capabilities import Capability\n\n'
        '__all__ = ["Capability", "Secret"]\n',
    )
    main_tip = commit(root, "lor-shared-groundwork-52: re-export capabilities from the barrel")

    git(root, "checkout", "-q", "loregarden/lor-what-new-79")
    git(
        root,
        *_IDENTITY,
        "merge",
        "--no-ff",
        "-q",
        "-m",
        "Refresh integration/lor-what-new-59 from main",
        "main",
    )
    refresh_merge = git(root, "rev-parse", "HEAD").strip()

    write(root, "python/lore_eden/security/escrow.py", "# this ticket's own work\n")
    commit(root, "lor-what-new-79: the work this branch is actually for")

    return RefreshTopology(
        root=root,
        land_commit=land_commit,
        main_tip=main_tip,
        refresh_merge=refresh_merge,
        pinned_relative=PINNED_RELATIVE,
    )


def nearest_land_subject(repo_root: Path) -> str | None:
    """The resolver lor-what-new-234 deletes, kept only to be shown wrong.

    Verbatim in rule: the nearest ancestor within 200 commits whose subject
    begins with the landing prefix. It was `_branch_base` at
    `test_capability_authority.py:796` and `branch_base` at
    `test_capability_escrow.py:599`. Nothing in the repository calls it; the
    regression calls it to prove its answer differs from the fork point and that
    the difference is what misfires the pin.
    """
    found = run_git(["log", "--format=%H%x09%s", "-200", "HEAD"], cwd=repo_root)
    if found.returncode != 0:
        return None
    for line in found.stdout.splitlines():
        sha, _, subject = line.partition("\t")
        if subject.startswith(LAND_SUBJECT_PREFIX):
            return sha
    return None


def tree_sources_under_tests() -> dict[Path, str]:
    """Every `*.py` under `python/tests/`, read once, keyed by path.

    One read of the tree for every conformance assertion in the suite: the
    scans are the only reason this is a dict rather than a generator, and a
    per-test walk of a 60-file tree is the shape that turns a conformance test
    into the slowest test in the run.
    """
    tests_dir = REPO_ROOT / "python" / "tests"
    return {
        path: path.read_text(encoding="utf-8")
        for path in sorted(tests_dir.rglob("*.py"))
        if "__pycache__" not in path.parts
    }
