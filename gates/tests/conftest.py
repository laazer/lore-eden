"""Fixtures for driving the gates against real, disposable git repositories.

The gates read git, so the tests build git repos rather than mocking one. Each
is a real checkout in ``tmp_path`` with a real commit, because half of what
these gates do is decide *what to examine* from a diff, and a fake diff would
test the half that was never in question.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

GATES_DIR = Path(__file__).resolve().parent.parent / "lore_eden_gates"
sys.path.insert(0, str(GATES_DIR))

from precommit_git_diff import scrubbed_git_env  # noqa: E402 - sys.path is set up just above


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Git with the repo-binding variables scrubbed.

    Not optional hygiene: pytest may itself be running inside a hook or a
    worktree, where an inherited GIT_DIR beats ``cwd`` and every fixture repo
    silently becomes the outer checkout.

    The scrub is the gates' own, imported rather than re-listed: a fixture
    helper with a weaker scrub than the code it is testing builds repositories
    the gates could not have built.
    """
    env = scrubbed_git_env()
    env.setdefault("GIT_AUTHOR_NAME", "gate tests")
    env.setdefault("GIT_AUTHOR_EMAIL", "gates@example.invalid")
    env.setdefault("GIT_COMMITTER_NAME", "gate tests")
    env.setdefault("GIT_COMMITTER_EMAIL", "gates@example.invalid")
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False, env=env
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr}")
    return proc


class Repo:
    """A disposable git repository a gate can be pointed at."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, relpath: str, content: str) -> Path:
        path = self.root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def commit(self, message: str = "wip") -> None:
        run_git(["add", "-A"], self.root)
        run_git(["commit", "-m", message], self.root)

    def stage(self, *relpaths: str) -> None:
        run_git(["add", *relpaths], self.root)

    def gate(
        self, script: str, *args: str, env_overlay: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess:
        """Run a gate as a subprocess, the way lefthook and orchestration do.

        ``env_overlay`` is applied *after* the scrub, so a test can inject a
        hostile ``GIT_DIR`` on purpose — which is the one thing this harness
        otherwise makes impossible, and the thing the shared diff module exists
        to survive.
        """
        runner = ["node"] if script.endswith(".cjs") else [sys.executable]
        env = scrubbed_git_env()
        env.update(env_overlay or {})
        return subprocess.run(
            [*runner, str(GATES_DIR / script), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )


def make_repo(root: Path) -> Repo:
    root.mkdir(parents=True, exist_ok=True)
    run_git(["init", "-q", "-b", "main"], root)
    repo = Repo(root)
    repo.write(".gitkeep", "")
    repo.commit("initial")
    return repo


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """An empty repo with one commit, no particular layout."""
    return make_repo(tmp_path / "repo")


@pytest.fixture
def nested_repo(tmp_path: Path) -> Repo:
    """Python under ``server/`` — the nested layout."""
    made = make_repo(tmp_path / "nested")
    made.write("server/pyproject.toml", "[project]\nname='x'\n")
    made.write("server/myapp/__init__.py", "")
    made.commit("layout")
    return made


@pytest.fixture
def asset_repo(tmp_path: Path) -> Repo:
    """Python under ``asset_generation/`` — a layout the gates must detect, not assume."""
    made = make_repo(tmp_path / "asset")
    made.write("asset_generation/python/pyproject.toml", "[project]\nname='x'\n")
    made.write("asset_generation/python/myapp/__init__.py", "")
    made.commit("layout")
    return made


@pytest.fixture
def flat_repo(tmp_path: Path) -> Repo:
    """Python at the repo root."""
    made = make_repo(tmp_path / "flat")
    made.write("pyproject.toml", "[project]\nname='x'\n")
    made.write("myapp/__init__.py", "")
    made.commit("layout")
    return made


@pytest.fixture
def unborn_repo(tmp_path: Path) -> Repo:
    """A checkout with no commits yet — an unborn HEAD.

    Deliberately not built on `make_repo`, which commits. Every path in here is
    untracked, which is the state a brand-new workspace is in for exactly as
    long as it takes to write the first file and run the first gate.
    """
    root = tmp_path / "unborn"
    root.mkdir(parents=True, exist_ok=True)
    run_git(["init", "-q", "-b", "main"], root)
    made = Repo(root)
    made.write("pyproject.toml", "[project]\nname='x'\n")
    made.write("myapp/__init__.py", "")
    return made


# The profiler lives in `lore_eden.testing`, which this suite reaches by path
# rather than by install. `gates` is deliberately dependency-free and its CI job
# installs no part of the `lore_eden` package, so importing it has to cost
# nothing: `lore_eden/__init__.py` is a docstring and a version, and
# `pytest_profile` imports only the standard library. A copy under `gates/`
# would have been the other option, and two copies of a schema is two places
# for it to drift.
_PYTHON_SRC = Path(__file__).resolve().parents[2] / "python"


def pytest_configure(config):
    """Profile this run when `LORE_EDEN_PROFILE` asks for it; otherwise do nothing.

    A requested profile that cannot be produced raises rather than passing
    quietly. Reporting nothing where a profile was asked for is the same shape
    of failure as a gate that examined no files and called it clean.
    """
    if not os.environ.get("LORE_EDEN_PROFILE", "").strip():
        return
    if str(_PYTHON_SRC) not in sys.path:
        sys.path.insert(0, str(_PYTHON_SRC))
    from lore_eden.testing import pytest_profile

    pytest_profile.register(config, suite="gates")


def whole_tree_scope(repo_root: Path) -> list[str]:
    """Gate arguments that put this repository's whole tracked tree in scope.

    Every gate here is diff-scoped, which is correct for a hook and wrong for
    the "the gate passes on this repository" cases: they asked for
    ``--scope worktree``, whose base is ``HEAD``. On any checkout where HEAD is
    what the base names — CI checking out ``main``, and the merge queue's staged
    commit — that diff is empty, the gate reports ``examined 0 file(s)`` and the
    case fails on its own non-zero-count assertion. It passed on a developer's
    machine only because a local ``main`` happened to lag HEAD.

    Diffing against the repository's root commit puts every tracked file in the
    scope on every checkout, which is what these cases meant by "this tree".
    """
    root_commits = run_git(["rev-list", "--max-parents=0", "HEAD"], repo_root).stdout.split()
    assert root_commits, "this checkout has no root commit to diff the whole tree against"
    return ["--scope", "branch", "--base", root_commits[-1]]
