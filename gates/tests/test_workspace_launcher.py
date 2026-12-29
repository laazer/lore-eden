"""The launcher an installed block runs: where it looks, and when it may not run.

Every case drives the real installer and the real script, because what broke was
the seam between them: a committed block that only resolved on one machine.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from precommit_git_diff import scrubbed_git_env
from repo_paths import GATES_ROOT
from workspace_launcher import CONFIG_KEY, LAUNCHER

WRAPPER = GATES_ROOT / "scripts" / "install-workspace-hooks.sh"
HOOK_ARGS = ("workspace-gates.sh", "run", "--profile", "precommit", "--surface", "hook")
CONFIG = "pre-commit:\n  commands:\n    own:\n      run: echo hi\n"
OLD_BLOCK = """pre-commit:
  commands:
    # >>> lore-eden gate guardrails (managed) >>>
    lore-eden-py-silent-except:
      run: bash /Users/someone/lore-eden/gates/scripts/gate-python.sh /Users/someone/x.py
    # <<< lore-eden gate guardrails (managed) <<<
"""
EX_UNAVAILABLE = 69


def git(cwd: Path, *args: str) -> str:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    return subprocess.run(
        ["git", *identity, *args],
        cwd=cwd,
        env=scrubbed_git_env(),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def install(repo: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(WRAPPER), *flags, str(repo)],
        env=scrubbed_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def launch(
    repo: Path, *args: str, lore_eden_root: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in scrubbed_git_env().items() if k != "LORE_EDEN_ROOT"}
    if lore_eden_root is not None:
        env["LORE_EDEN_ROOT"] = lore_eden_root
    return subprocess.run(
        ["bash", str(repo / LAUNCHER), *(args or HOOK_ARGS)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def fake_lore_eden(at: Path) -> Path:
    """A checkout whose runner says which one it is, and what it was handed."""
    scripts = at / "gates" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "workspace-gates.sh").write_text(f'echo "{at.name} got: $*"; exit 3\n')
    return at


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An installed repository as a teammate clones it: committed, nothing recorded."""
    root = tmp_path / "work" / "repo"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / "lefthook.yml").write_text(CONFIG)
    result = install(root)
    assert result.returncode == 0, result.stdout + result.stderr
    git(root, "add", "-A")
    git(root, "commit", "-qm", "install", "--no-gpg-sign")
    git(root, "config", "--unset", CONFIG_KEY)
    return root


class TestWhereItLooks:
    def test_a_folder_beside_the_repository(self, repo: Path):
        fake_lore_eden(repo.parent / "lore-eden")
        result = launch(repo)
        assert "lore-eden got: run --profile precommit --surface hook" in result.stdout
        assert result.returncode == 3, "the gates' own verdict must come through"

    def test_a_linked_worktree_finds_the_primary_checkouts_neighbour(self, repo: Path):
        fake_lore_eden(repo.parent / "lore-eden")
        tree = repo.parent.parent / "elsewhere" / "tree"
        git(repo, "worktree", "add", "-q", str(tree))
        assert "lore-eden got:" in launch(tree).stdout

    def test_config_beats_the_neighbour_and_the_environment_beats_both(
        self, repo: Path, tmp_path: Path
    ):
        fake_lore_eden(repo.parent / "lore-eden")
        git(repo, "config", CONFIG_KEY, str(fake_lore_eden(tmp_path / "configured one")))
        assert "configured one got:" in launch(repo).stdout
        env_root = str(fake_lore_eden(tmp_path / "from-env"))
        assert "from-env got:" in launch(repo, lore_eden_root=env_root).stdout

    def test_root_prints_the_checkout(self, repo: Path):
        beside = fake_lore_eden(repo.parent / "lore-eden")
        assert Path(launch(repo, "root").stdout.strip()).resolve() == beside.resolve()


class TestNoLoreEdenHere:
    def test_a_hook_lets_the_commit_through_and_says_it_was_not_graded(self, repo: Path):
        result = launch(repo)
        assert result.returncode == 0
        assert "SKIPPED its gates" in result.stderr
        assert CONFIG_KEY in result.stderr

    @pytest.mark.parametrize(
        "args", [("root",), ("workspace-gates.sh", "run", "--profile", "full", "--surface", "ci")]
    )
    def test_anything_but_a_hook_is_refused(self, repo: Path, args: tuple[str, ...]):
        assert launch(repo, *args).returncode == EX_UNAVAILABLE


class TestAWrongLocationIsNotAMissingOne:
    def test_a_configured_path_that_is_gone(self, repo: Path, tmp_path: Path):
        git(repo, "config", CONFIG_KEY, str(tmp_path / "moved"))
        result = launch(repo)
        assert result.returncode == EX_UNAVAILABLE
        assert "git config lore-eden.root" in result.stderr

    def test_a_neighbour_without_the_runner(self, repo: Path):
        (repo.parent / "lore-eden").mkdir()
        result = launch(repo)
        assert result.returncode == EX_UNAVAILABLE
        assert "pull main" in result.stderr

    def test_a_relative_path(self, repo: Path):
        assert launch(repo, lore_eden_root="../lore-eden").returncode == EX_UNAVAILABLE

    def test_a_config_git_cannot_read(self, repo: Path):
        with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
            handle.write("[broken\n")
        assert launch(repo).returncode == EX_UNAVAILABLE


class TestInstalling:
    def test_it_migrates_an_old_block_once_and_is_then_current(self, repo: Path):
        (repo / "lefthook.yml").write_text(OLD_BLOCK)
        assert install(repo).returncode == 0
        migrated = (repo / "lefthook.yml").read_text()
        assert "/Users/" not in migrated
        assert migrated.count(LAUNCHER) == 1
        assert install(repo).returncode == 0
        assert (repo / "lefthook.yml").read_text() == migrated
        assert install(repo, "--check").returncode == 0

    def test_the_launcher_is_executable(self, repo: Path):
        assert os.access(repo / LAUNCHER, os.X_OK)

    def test_it_records_the_primary_checkout(self, repo: Path):
        """A linked worktree of lore-eden is deleted once its branch lands."""
        install(repo)
        common = git(GATES_ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir")
        assert Path(git(repo, "config", CONFIG_KEY)) == Path(common).parent

    def test_check_reports_an_edited_launcher_and_writes_nothing(self, repo: Path):
        install(repo)
        edited = (repo / LAUNCHER).read_text() + "# edited\n"
        (repo / LAUNCHER).write_text(edited)
        result = install(repo, "--check")
        assert result.returncode == 1
        assert f"outdated: {repo} {LAUNCHER}" in result.stdout
        assert (repo / LAUNCHER).read_text() == edited

    def test_someone_elses_script_is_not_overwritten(self, repo: Path):
        (repo / LAUNCHER).write_text("echo mine\n")
        (repo / "lefthook.yml").write_text(CONFIG)
        assert install(repo).returncode == 1
        assert (repo / LAUNCHER).read_text() == "echo mine\n"
        assert (repo / "lefthook.yml").read_text() == CONFIG

    def test_an_ignored_launcher_is_refused(self, repo: Path):
        git(repo, "rm", "-q", "--cached", LAUNCHER)
        (repo / LAUNCHER).unlink()
        (repo / ".gitignore").write_text(".lefthook/\n")
        result = install(repo)
        assert result.returncode == 1
        assert "un-ignore" in result.stderr

    def test_package_mode_writes_no_launcher(self, tmp_path: Path):
        git(tmp_path, "init", "-q")
        (tmp_path / "lefthook.yml").write_text(CONFIG)
        assert install(tmp_path, "--mode", "package").returncode == 0
        assert not (tmp_path / LAUNCHER).exists()
