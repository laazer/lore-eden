"""The git chokepoint, and the drift guard on its duplicated var list."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from lore_eden.git import (
    GIT_CONFIG_ENV_PREFIXES,
    GIT_LOCATION_ENV_VARS,
    run_git,
    scrubbed_env,
)
from source_literals import code_string_literals, parse_module


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    run_git(["init", "-q", "-b", "main"], cwd=root, check=True)
    (root / "file.txt").write_text("hello\n")
    run_git(["add", "-A"], cwd=root, check=True)
    run_git(
        ["-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=root,
        check=True,
    )
    return root


class TestScrubbedEnv:
    def test_it_removes_every_binding_variable(self, monkeypatch) -> None:
        for name in GIT_LOCATION_ENV_VARS:
            monkeypatch.setenv(name, "/elsewhere")
        env = scrubbed_env()
        assert not [name for name in GIT_LOCATION_ENV_VARS if name in env]

    def test_it_removes_injected_config_pairs(self, monkeypatch) -> None:
        # One pair setting core.attributesFile can mark sources -diff, which
        # empties a diff while --name-only still lists the file.
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.attributesFile")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "/tmp/evil")
        env = scrubbed_env()
        assert not [key for key in env if key.startswith(GIT_CONFIG_ENV_PREFIXES)]

    def test_it_is_an_overlay_not_a_replacement(self, monkeypatch) -> None:
        monkeypatch.setenv("SOME_HOST_SETTING", "kept")
        env = scrubbed_env()
        assert env["SOME_HOST_SETTING"] == "kept"
        assert "PATH" in env

    def test_it_can_scrub_a_supplied_mapping(self) -> None:
        assert "GIT_DIR" not in scrubbed_env({"GIT_DIR": "/x", "KEEP": "1"})
        assert scrubbed_env({"GIT_DIR": "/x", "KEEP": "1"})["KEEP"] == "1"


class TestRunGitIgnoresAHostileEnvironment:
    """The failure the gate exists to prevent.

    `GIT_DIR` beats `cwd`, so an unscrubbed call from inside a hook operates on
    the repo the hook fired for. loregarden's pre-push suite hit exactly this:
    throwaway repos in `tmp_path` inherited a worktree's `GIT_DIR` and died on
    `git add .` with exit 128.
    """

    def test_cwd_decides_the_repository(self, repo: Path, tmp_path: Path, monkeypatch) -> None:
        decoy = tmp_path / "decoy"
        decoy.mkdir()
        run_git(["init", "-q", "-b", "main"], cwd=decoy, check=True)

        monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(decoy))

        result = run_git(["log", "--oneline", "-1"], cwd=repo)
        assert result.returncode == 0, result.stderr
        assert "init" in result.stdout, "the call read the decoy repository"

    def test_the_control_shows_an_unscrubbed_call_would_be_redirected(
        self, repo: Path, tmp_path: Path, monkeypatch
    ) -> None:
        # Without this the test above proves only that run_git works, not that
        # the scrub is what makes it work.
        decoy = tmp_path / "decoy"
        decoy.mkdir()
        run_git(["init", "-q", "-b", "main"], cwd=decoy, check=True)
        monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(decoy))

        bare = subprocess.run(  # noqa: S603 - the thing the gate forbids, on purpose
            ["git", "log", "--oneline", "-1"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        # The decoy has no commits, so a redirected call fails or says nothing —
        # either way it does not report this repository's commit.
        assert "init" not in bare.stdout

    def test_a_caller_cannot_pass_its_own_env_through(self) -> None:
        # A **kwargs passthrough would let `env=` reach subprocess.run and
        # defeat the whole function. The signature refuses it.
        with pytest.raises(TypeError):
            run_git(["status"], unexpected_kwarg=True)  # type: ignore[call-arg]


class TestRunGitBehaviour:
    def test_a_non_zero_exit_is_an_answer_by_default(self, tmp_path: Path) -> None:
        # "not a repository" and "no such ref" are answers, not failures, so
        # check defaults to False and call sites that want the raise ask.
        result = run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=tmp_path)
        assert result.returncode != 0
        assert result.stderr

    def test_check_raises_when_asked(self, tmp_path: Path) -> None:
        with pytest.raises(subprocess.CalledProcessError):
            run_git(["rev-parse", "HEAD"], cwd=tmp_path, check=True)

    def test_it_returns_text_by_default(self, repo: Path) -> None:
        assert isinstance(run_git(["status", "--short"], cwd=repo).stdout, str)  # py-org: allow-isinstance


class TestTheDuplicatedListDoesNotDrift:
    """The gate carries its own copy of these lists.

    It has to: the gates are stdlib-only and installed by filesystem path,
    this package is installed by pip, and neither can import the other. So the
    duplication is real and this is what keeps it honest — a variable added to
    one and not the other means a scrubbed child in one place and a redirected
    one in the other.
    """

    @staticmethod
    def gates_dir() -> Path:
        return Path(__file__).resolve().parents[2] / "gates" / "lore_eden_gates"

    @classmethod
    def gate_module(cls):
        sys.path.insert(0, str(cls.gates_dir()))
        import precommit_git_diff

        return precommit_git_diff

    @classmethod
    def selector_module(cls):
        """The pytest selector, imported the same way.

        It reads `git diff` to decide what to run, so it needs the same scrub:
        one injected `GIT_CONFIG_KEY_`/`VALUE_` pair setting
        `core.attributesFile` can mark sources `-diff` and empty the diff while
        `--name-only` still lists the file. A selector choosing from a diff that
        lies runs the wrong tests and reports a pass.
        """
        sys.path.insert(0, str(cls.gates_dir()))
        import select_pytest_targets

        return select_pytest_targets

    def test_the_location_lists_agree(self) -> None:
        gate = self.gate_module()
        assert tuple(gate.GIT_LOCATION_ENV_VARS) == GIT_LOCATION_ENV_VARS

    def test_the_config_prefixes_agree(self) -> None:
        gate = self.gate_module()
        assert tuple(gate.GIT_CONFIG_ENV_PREFIXES) == GIT_CONFIG_ENV_PREFIXES

    def test_the_selectors_scrub_removes_the_same_variables(self, monkeypatch) -> None:
        """The third copy, guarded by behaviour rather than by identity.

        The selector held a two-name fork of its own. Asserting on what
        `scrubbed_git_env()` *does* rather than on which tuple it reads holds
        whether it re-exports its sibling's function, imports the constants, or
        ever forks a list again.
        """
        selector = self.selector_module()
        for name in GIT_LOCATION_ENV_VARS:
            monkeypatch.setenv(name, "/elsewhere")
        monkeypatch.setenv(f"{GIT_CONFIG_ENV_PREFIXES[0]}0", "core.attributesFile")
        monkeypatch.setenv(f"{GIT_CONFIG_ENV_PREFIXES[1]}0", "/tmp/evil")

        env = selector.scrubbed_git_env()

        assert not [name for name in GIT_LOCATION_ENV_VARS if name in env]
        assert not [key for key in env if key.startswith(GIT_CONFIG_ENV_PREFIXES)]
        # An overlay, not a replacement: git itself needs PATH to be found.
        assert "PATH" in env

    def test_the_selector_hands_that_scrub_to_the_git_it_actually_runs(
        self, repo: Path, monkeypatch
    ) -> None:
        """Re-exporting the function is not the same as using it.

        `test_the_selectors_scrub_removes_the_same_variables` calls
        `scrubbed_git_env()` by name. An import that satisfies it while
        `_run_git` keeps building `env` from its own two-name tuple is green on
        every test in this file and leaves the defect exactly where it was. So
        this one goes through the public entry point and reads the answer git
        gave.

        `GIT_CONFIG_COUNT=1` with no `GIT_CONFIG_KEY_0` is the lever: it is in
        `GIT_LOCATION_ENV_VARS`, absent from the two-name fork, and makes every
        git invocation exit 128 with "missing config key" regardless of host or
        filesystem. `_run_git` swallows a non-zero exit and returns "", so an
        unscrubbed selector reports *nothing changed* — which this repo's
        selector turns into running no tests at all.
        """
        (repo / "file.txt").write_text("hello again\n")
        run_git(["add", "-A"], cwd=repo, check=True)
        run_git(
            ["-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "second"],
            cwd=repo,
            check=True,
        )
        selector = self.selector_module()
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.delenv("GIT_CONFIG_KEY_0", raising=False)

        changed = selector.changed_files(repo, "HEAD~1")

        assert changed == ["file.txt"], (
            "the selector read a diff through an unscrubbed environment; "
            "an empty list here is 'nothing changed', not an error"
        )

    def test_the_selector_writes_no_git_variable_name_of_its_own(self) -> None:
        """The tuple is deleted, not merely bypassed.

        A half-fix that passes the sibling's `scrubbed_git_env()` to
        `subprocess.run` while leaving `env_blocklist` in place above it is
        green on behaviour and still carries a fourth copy of the list for the
        next person to reach for. Checking literals rather than one variable
        name means a re-fork under any other name fails too; docstrings are
        exempt, so explaining which variables git exports stays free.

        Kept alongside the repo-wide rule in
        `gates/lore_eden_gates/py_git_subprocess_check.py`, which is the
        authority over every graded `.py`. It does not replace this one: that
        rule is a pre-commit hook, diff-scoped to touched lines and skippable
        with `--no-verify`, and its whole-repository mode is a flag someone has
        to pass. This test runs in the suite, on this file, on every change.
        """
        source = self.gates_dir() / "select_pytest_targets.py"
        literals = set(code_string_literals(parse_module(source)))

        for name in GIT_LOCATION_ENV_VARS:
            assert name not in literals, f"{name} is a literal in {source.name}"
        for prefix in GIT_CONFIG_ENV_PREFIXES:
            assert prefix not in literals, f"{prefix} is a literal in {source.name}"

    def test_the_per_file_guard_records_why_the_repo_wide_rule_does_not_replace_it(self) -> None:
        """The overlap with the gate's literal rule is deliberate — in writing.

        `gates/lore_eden_gates/py_git_subprocess_check.py` reports a forked name
        in any graded `.py`, which is the repo-wide authority. It is a
        pre-commit hook: diff-scoped, skippable with `--no-verify`, and its
        whole-repository mode is a flag someone has to pass. The guard above
        runs in pytest on every change to the selector, which is the per-file
        one. A reader finding both needs to know which is which rather than
        deleting one as redundant.
        """
        doc = self.test_the_selector_writes_no_git_variable_name_of_its_own.__doc__ or ""
        assert "py_git_subprocess_check" in doc, doc


class TestTheGateSuitesFixtureHelper:
    """`gates/tests/conftest.py` builds every fixture repo in the gates suite.

    It held the same unguarded two-name fork, in the helper the tests *of the
    gates* run through — so the suite proving the gates scrub correctly built
    its own repositories through a weaker scrub than the gates use. The 47
    tests that call it are its coverage, but they pass with the fork in place:
    nothing they do sets a variable the fork omits. These two do.
    """

    @staticmethod
    def helper_source() -> Path:
        return Path(__file__).resolve().parents[2] / "gates" / "tests" / "conftest.py"

    @classmethod
    def helper_module(cls):
        """Imported by path under its own name, not as a `conftest`.

        pytest owns the name `conftest` in its own module table; importing this
        one as `conftest` would either collide or shadow, depending on which
        suite ran first. Order-dependence in a drift guard is worse than no
        guard.
        """
        spec = importlib.util.spec_from_file_location(
            "gates_tests_fixture_helper", cls.helper_source()
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_it_scrubs_what_the_gates_scrub(self, repo: Path, monkeypatch) -> None:
        """A variable the two-name fork omits, through the real helper.

        `GIT_CONFIG_COUNT=1` without its pair makes git exit 128; the helper
        raises `AssertionError` on a non-zero exit, so an unscrubbed helper
        cannot build a single fixture repository in an environment that carries
        one. That is the failure a pre-push hook hands the gates suite.
        """
        helper = self.helper_module()
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.delenv("GIT_CONFIG_KEY_0", raising=False)

        proc = helper.run_git(["rev-parse", "HEAD"], repo)

        assert proc.stdout.strip()

    def test_it_still_names_the_commit_identity_it_layers_on(self) -> None:
        """The scrub replaces the filter, not the four `setdefault` calls.

        Those are the reason fixture repos can commit at all on a machine with
        no global git identity — CI, a container, a fresh checkout. Dropping
        them while swapping in the shared scrub is green on every test here and
        on this machine, and fails everywhere that matters. Paired with the
        boundary-literal check below so the swap is pinned in both directions.
        """
        literals = set(code_string_literals(parse_module(self.helper_source())))

        for name in (
            "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL",
        ):
            assert name in literals, f"{name} no longer set by the fixture helper"
        for name in GIT_LOCATION_ENV_VARS:
            assert name not in literals, f"{name} is still a literal in conftest.py"
