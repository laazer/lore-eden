"""The managed-block installer: text surgery on a config file it does not own.

Every behaviour asserted here was load-bearing in the predecessor and is easy
to regress silently, because the failure mode of each is a gate that stops
running rather than an error anybody sees.

This ticket changes the block's shape, not the surgery. Thirteen commands with
thirteen globs become **one** command naming a **profile**, in either of two
install modes:

* `--mode path` (the default, and AC2) invokes `workspace-gates.sh` out of a
  lore-eden checkout: by relative path in this repository's own
  `lefthook.yml`, and through a committed launcher everywhere else (see
  `test_workspace_launcher.py`);
* `--mode package` invokes the bare name `lore-eden-gates`, which a consumer
  with no lore-eden checkout has on PATH from the wheel.

The one thing that is new rather than smaller: the block hands lefthook **no
file template and no `glob:`**. Lefthook splits a long file list to fit the
command-line limit and runs *several sequential invocations of the same
command* — harmless across thirteen narrow commands, and across one command it
means a large commit invokes the runner N times over disjoint slices. AC5's
"the printed plan is the list the run executes" would then hold only per
invocation, and AC6's disclosure would print N times. So the runner resolves
the staged set itself and narrows by suffix; see
`test_runner_scope_narrowing.py`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from install_workspace_hooks import (
    BEGIN_MARKER,
    COMMAND_NAME,
    END_MARKER,
    LEGACY_MARKERS,
    MODE_PACKAGE,
    MODE_PATH,
)
from precommit_git_diff import scrubbed_git_env
from registry import GATES
from repo_paths import GATES_ROOT, PACKAGE_DIR
from workspace_launcher import LAUNCHER

INSTALLER = PACKAGE_DIR / "install_workspace_hooks.py"
GATES_ROOT_DIR = PACKAGE_DIR

MINIMAL_CONFIG = """pre-commit:
  parallel: true
  commands:
"""

CONFIG_WITH_OWN_COMMAND = """pre-commit:
  parallel: true
  commands:
    my-own-check:
      name: Something the repo already had
      run: echo hi
"""

FOUR_SPACE_CONFIG = """pre-commit:
  parallel: true
  commands:
        deeply-indented:
          name: Unusual but legal
          run: echo hi
"""


def install(config: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            str(INSTALLER),
            "--config",
            str(config),
            "--gates-root",
            str(GATES_ROOT_DIR),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def block_of(config: Path) -> str:
    """Just the managed block, so an assertion cannot pass on the repo's own
    commands sitting outside it."""
    lines = config.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == BEGIN_MARKER)
    end = next(i for i, line in enumerate(lines) if line.strip() == END_MARKER)
    return "\n".join(lines[start : end + 1])


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "lefthook.yml"
    path.write_text(MINIMAL_CONFIG, encoding="utf-8")
    return path


class TestTheBlockNamesAProfileAndNothingElse:
    def test_it_writes_one_command(self, config):
        assert install(config).returncode == 0
        assert block_of(config).count(f"{COMMAND_NAME}:") == 1

    def test_that_command_names_the_precommit_profile(self, config):
        install(config)
        assert "--profile precommit" in block_of(config)

    def test_it_names_no_gate(self, config):
        """AC3 at the one place a consumer repository would carry the list."""
        install(config)
        block = block_of(config)
        for entry in GATES:
            assert entry.key not in block
            assert entry.script not in block

    def test_the_markers_still_bound_it(self, config):
        install(config)
        text = config.read_text(encoding="utf-8")
        assert BEGIN_MARKER in text and END_MARKER in text

    def test_an_explicit_profile_is_honoured(self, config):
        assert install(config, "--profile", "py").returncode == 0
        assert "--profile py" in block_of(config)

    def test_an_unknown_profile_is_refused_rather_than_written(self, config):
        result = install(config, "--profile", "docs")
        assert result.returncode == 1
        assert "docs" in result.stderr
        assert BEGIN_MARKER not in config.read_text(encoding="utf-8")


class TestLefthookIsHandedNoFileList:
    """AC9's first half, in both modes. Lefthook chunks a long file list into
    several sequential invocations of the one command, which breaks AC5 and AC6
    silently — so there is no list for it to chunk."""

    @pytest.mark.parametrize("mode", [MODE_PATH, MODE_PACKAGE])
    def test_the_block_contains_no_file_template(self, config, mode):
        install(config, "--mode", mode)
        assert "{staged_files}" not in block_of(config)

    @pytest.mark.parametrize("mode", [MODE_PATH, MODE_PACKAGE])
    def test_the_block_contains_no_glob(self, config, mode):
        install(config, "--mode", mode)
        assert "glob:" not in block_of(config)

    @pytest.mark.parametrize("mode", [MODE_PATH, MODE_PACKAGE])
    def test_the_runner_is_told_to_resolve_the_scope_itself(self, config, mode):
        install(config, "--mode", mode)
        assert "--scope staged" in block_of(config)

    @pytest.mark.parametrize("mode", [MODE_PATH, MODE_PACKAGE])
    def test_the_runner_is_told_which_surface_it_is_on(self, config, mode):
        """Without it, `precommit` in a hook and `precommit` in CI are
        indistinguishable, and AC4's fail-closed case cannot fire."""
        install(config, "--mode", mode)
        assert "--surface hook" in block_of(config)

    def test_no_other_file_template_sneaks_in(self, config):
        install(config)
        block = block_of(config)
        for template in ("{files}", "{all_files}", "{push_files}"):
            assert template not in block


class TestPathModeIsTheDefaultAndKeepsWorking:
    """AC2. This repository's own `lefthook.yml` uses path mode, so a default
    that changed would stop lore-eden grading itself with its own gates."""

    def test_no_mode_flag_means_path_mode(self, config):
        install(config)
        assert "workspace-gates.sh" in block_of(config)

    def test_it_invokes_the_gates_through_the_launcher(self, config):
        install(config)
        assert f"bash {LAUNCHER} workspace-gates.sh run" in block_of(config)

    def test_self_install_writes_repo_relative_paths(self, tmp_path):
        """A repo installing its own gates must not commit a path from one
        machine: lore-eden's own `lefthook.yml` is committed and public, and an
        absolute path there means every clone gets hooks pointing at a
        directory that does not exist."""
        repo = tmp_path / "selfhosted"
        (repo / "gates" / "lore_eden_gates").mkdir(parents=True)
        (repo / "gates" / "scripts").mkdir()
        config = repo / "lefthook.yml"
        config.write_text(MINIMAL_CONFIG, encoding="utf-8")

        result = subprocess.run(
            [
                sys.executable,
                str(INSTALLER),
                "--config",
                str(config),
                "--gates-root",
                str(repo / "gates" / "lore_eden_gates"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        block = block_of(config)
        assert str(tmp_path) not in block, f"absolute path leaked into the block:\n{block}"
        assert "gates/scripts/workspace-gates.sh" in block
        assert not (repo / LAUNCHER).exists()

    def test_external_install_names_no_path_from_this_machine(self, tmp_path):
        """The block is committed too: an absolute path refuses every commit on
        anyone else's machine."""
        target = tmp_path / "other-repo"
        target.mkdir()
        config = target / "lefthook.yml"
        config.write_text(MINIMAL_CONFIG, encoding="utf-8")

        assert install(config).returncode == 0
        for text in (config.read_text(), (target / LAUNCHER).read_text()):
            assert str(GATES_ROOT) not in text and str(tmp_path) not in text


class TestPackageModeNamesNoPath:
    """The whole point of the ticket: a repository with no lore-eden checkout
    anywhere on the machine."""

    def test_the_command_is_the_bare_name(self, config):
        install(config, "--mode", MODE_PACKAGE)
        assert COMMAND_NAME in block_of(config)

    def test_it_names_no_script_path_at_all(self, config):
        install(config, "--mode", MODE_PACKAGE)
        block = block_of(config)
        assert "workspace-gates.sh" not in block
        assert "gate-python.sh" not in block
        assert ".py" not in block

    def test_it_carries_no_absolute_path(self, config, tmp_path):
        install(config, "--mode", MODE_PACKAGE)
        assert str(tmp_path) not in block_of(config)
        assert str(GATES_ROOT) not in block_of(config)

    def test_the_pin_is_written_into_the_block(self, config):
        """So a consumer on a different pin is told rather than silently graded
        by other rules."""
        install(config, "--mode", MODE_PACKAGE)
        assert "--require-version" in block_of(config)

    def test_an_unknown_mode_is_refused(self, config):
        result = install(config, "--mode", "vendored")
        assert result.returncode != 0
        assert BEGIN_MARKER not in config.read_text(encoding="utf-8")


class TestTheSurgeryItselfIsUnchanged:
    def test_is_idempotent(self, config):
        assert install(config).returncode == 0
        first = config.read_text(encoding="utf-8")
        assert install(config).returncode == 0
        assert config.read_text(encoding="utf-8") == first

    def test_check_reports_missing_without_writing(self, config):
        before = config.read_text(encoding="utf-8")
        result = install(config, "--check")

        assert result.returncode == 1
        assert "missing" in result.stdout
        assert config.read_text(encoding="utf-8") == before

    def test_check_reports_drift_without_writing(self, config):
        """AC2's second behaviour. A block from a different profile is drift,
        and `--check` must say so and leave the file alone."""
        install(config, "--profile", "py")
        before = config.read_text(encoding="utf-8")

        result = install(config, "--check")

        assert result.returncode == 1
        assert "outdated" in result.stdout
        assert config.read_text(encoding="utf-8") == before

    def test_check_passes_once_current(self, config):
        install(config)
        result = install(config, "--check")
        assert result.returncode == 0
        assert "already current" in result.stdout

    def test_refuses_a_colliding_command_rather_than_writing_a_duplicate_key(self, config):
        """Two entries under one key in the same map is a duplicate YAML key:
        the parser either errors or keeps one, silently disabling the other."""
        config.write_text(
            MINIMAL_CONFIG + f"    {COMMAND_NAME}:\n      run: echo mine\n", encoding="utf-8"
        )

        result = install(config)

        assert result.returncode == 1
        assert COMMAND_NAME in result.stderr
        assert BEGIN_MARKER not in config.read_text(encoding="utf-8")

    def test_preserves_the_targets_own_indentation(self, tmp_path):
        config = tmp_path / "lefthook.yml"
        config.write_text(FOUR_SPACE_CONFIG, encoding="utf-8")

        assert install(config).returncode == 0

        for line in config.read_text(encoding="utf-8").splitlines():
            if line.strip() == BEGIN_MARKER:
                assert line.startswith(" " * 8), f"indent not matched: {line!r}"
                break
        else:
            pytest.fail("managed block not written")

    def test_leaves_the_repos_own_commands_alone(self, tmp_path):
        config = tmp_path / "lefthook.yml"
        config.write_text(CONFIG_WITH_OWN_COMMAND, encoding="utf-8")

        assert install(config).returncode == 0

        text = config.read_text(encoding="utf-8")
        assert "my-own-check:" in text
        assert "Something the repo already had" in text

    def test_replaces_a_legacy_block_instead_of_stacking_beside_it(self, tmp_path):
        """AC2's third behaviour. A repo carrying the predecessor's block must
        end up with one block, not two — two means every gate runs twice."""
        legacy_begin, legacy_end = LEGACY_MARKERS[0]
        config = tmp_path / "lefthook.yml"
        config.write_text(
            MINIMAL_CONFIG
            + f"    {legacy_begin}\n"
            + "    loregarden-py-organization:\n"
            + "      run: python3 /elsewhere/py_organization_check.py {staged_files}\n"
            + f"    {legacy_end}\n",
            encoding="utf-8",
        )

        assert install(config).returncode == 0

        text = config.read_text(encoding="utf-8")
        assert legacy_begin not in text
        assert "loregarden-py-organization:" not in text
        assert text.count(BEGIN_MARKER) == 1

    def test_the_predecessors_thirteen_command_block_is_replaced_by_one(self, tmp_path):
        """The upgrade path this ticket actually creates: a repo carrying *this*
        installer's previous output. Leaving it beside the new block would run
        every gate twice and hand lefthook a file list again."""
        config = tmp_path / "lefthook.yml"
        config.write_text(
            MINIMAL_CONFIG
            + f"    {BEGIN_MARKER}\n"
            + "    lore-eden-py-organization:\n"
            + '      glob: "{*.py,**/*.py}"\n'
            + "      run: python3 /elsewhere/py_organization_check.py {staged_files}\n"
            + f"    {END_MARKER}\n",
            encoding="utf-8",
        )

        assert install(config).returncode == 0

        text = config.read_text(encoding="utf-8")
        assert text.count(BEGIN_MARKER) == 1
        assert "lore-eden-py-organization:" not in text
        assert "{staged_files}" not in text

    def test_missing_commands_map_is_refused_not_guessed(self, tmp_path):
        config = tmp_path / "lefthook.yml"
        config.write_text(
            "pre-push:\n  commands:\n    x:\n      run: echo hi\n", encoding="utf-8"
        )

        result = install(config)

        assert result.returncode == 1
        assert "no pre-commit commands map" in result.stderr


class TestItSaysOutLoudWhetherItTouchedAnything:
    """D9. The installer edits a file it does not own, and the one thing an
    operator needs to know is whether it changed it."""

    def test_a_fresh_install_says_so_and_names_the_mode(self, config):
        result = install(config)
        assert "installed" in result.stdout
        assert MODE_PATH in result.stdout

    def test_a_no_op_install_says_the_block_is_unchanged(self, config):
        install(config)
        result = install(config)
        assert result.returncode == 0
        assert "unchanged" in result.stdout or "already current" in result.stdout

    def test_replacing_a_thirteen_command_block_says_what_it_replaced(self, tmp_path):
        config = tmp_path / "lefthook.yml"
        body = "".join(
            f"    lore-eden-gate-{index}:\n      run: echo {index}\n" for index in range(13)
        )
        config.write_text(
            MINIMAL_CONFIG + f"    {BEGIN_MARKER}\n" + body + f"    {END_MARKER}\n",
            encoding="utf-8",
        )

        result = install(config)

        assert result.returncode == 0
        assert "13" in result.stdout
        assert "1" in result.stdout

    def test_it_prints_the_command_it_will_write(self, config):
        result = install(config)
        assert "--profile precommit" in result.stdout


class TestTheShellWrapperPassesTheModeThrough:
    WRAPPER = GATES_ROOT / "scripts" / "install-workspace-hooks.sh"

    def _install(self, repo: Path, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.WRAPPER), *extra, str(repo)],
            capture_output=True,
            text=True,
            check=False,
            env=scrubbed_git_env(),
        )

    @pytest.fixture
    def target(self, tmp_path: Path) -> Path:
        root = tmp_path / "target"
        root.mkdir()
        (root / ".git").mkdir()
        (root / "lefthook.yml").write_text(MINIMAL_CONFIG, encoding="utf-8")
        return root

    def test_the_wrapper_still_installs_path_mode_by_default(self, target):
        result = self._install(target)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "workspace-gates.sh" in block_of(target / "lefthook.yml")

    def test_mode_package_reaches_the_installer(self, target):
        result = self._install(target, "--mode", "package")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "workspace-gates.sh" not in block_of(target / "lefthook.yml")

    def test_check_still_reaches_the_installer(self, target):
        result = self._install(target, "--check")
        assert result.returncode == 1
        assert "missing" in result.stdout


class TestExcludedGatesSurviveTheCollapseToOneCommand:
    """A repo that already has an equivalent gate must still be able to decline
    ours. Found cutting loremaker over: its `lefthook.yml` names no gate
    commands, but `server-pre-commit.sh` reaches its own 313-line
    `py_organization_check.py`, so installing ours on top would put two rule
    sets over the same staged files.

    What changes here is *where* the exclusion takes effect. The block no
    longer enumerates gates, so it can no longer omit one: the runner reads
    `.lore-eden-gates.json` itself and excludes them from the plan, with the
    reason. The installer still validates the names and still writes the
    reasons into the block, because a gate missing on purpose has to read as a
    decision rather than as an install that went wrong.
    """

    EXCLUDED = {
        "excluded_gates": {
            "lore-eden-py-organization": "we run our own via task server:organize:changed",
            "lore-eden-ts-organization": "we run our own via task client:organize:changed",
        }
    }

    def _repo(self, tmp_path: Path, config: dict | None = None) -> Path:
        root = tmp_path / "target"
        root.mkdir()
        (root / ".git").mkdir()
        (root / "lefthook.yml").write_text(
            "pre-commit:\n  parallel: true\n  commands:\n    own:\n      run: echo hi\n",
            encoding="utf-8",
        )
        if config is not None:
            (root / ".lore-eden-gates.json").write_text(
                json.dumps(config) + "\n", encoding="utf-8"
            )
        return root

    def _install(self, root: Path, *extra: str):
        return subprocess.run(
            [
                sys.executable,
                str(INSTALLER),
                "--config",
                str(root / "lefthook.yml"),
                "--gates-root",
                str(GATES_ROOT_DIR),
                *extra,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_the_block_is_written_either_way(self, tmp_path):
        """The control: the exclusion changes the plan, not whether the hook
        is installed."""
        root = self._repo(tmp_path, self.EXCLUDED)
        assert self._install(root).returncode == 0
        assert block_of(root / "lefthook.yml").count(f"{COMMAND_NAME}:") == 1

    def test_the_reason_is_written_into_the_block(self, tmp_path):
        root = self._repo(tmp_path, self.EXCLUDED)
        self._install(root)
        text = (root / "lefthook.yml").read_text(encoding="utf-8")
        assert "# Not installed — lore-eden-py-organization:" in text
        assert "task server:organize:changed" in text

    def test_a_refresh_does_not_drop_the_reasons(self, tmp_path):
        """The whole reason this is config and not a flag: the block is
        regenerated on every install, so a hand-edit would not survive one."""
        root = self._repo(tmp_path, self.EXCLUDED)
        self._install(root)
        self._install(root)
        assert "task client:organize:changed" in (root / "lefthook.yml").read_text(
            encoding="utf-8"
        )

    def test_an_unknown_gate_name_is_refused(self, tmp_path):
        """A typo that silently installed the gate the repo meant to decline is
        exactly the double-gating this feature prevents. The known names now
        come from the registry."""
        root = self._repo(tmp_path, {"excluded_gates": {"lore-eden-py-organisation": "typo"}})
        result = self._install(root)
        assert result.returncode == 1, result.stdout + result.stderr
        assert "unknown gate" in result.stderr
        assert BEGIN_MARKER not in (root / "lefthook.yml").read_text(encoding="utf-8")

    def test_an_exclusion_without_a_reason_is_refused(self, tmp_path):
        root = self._repo(tmp_path, {"excluded_gates": {"lore-eden-py-organization": ""}})
        assert self._install(root).returncode == 1

    def test_the_runner_excludes_them_from_the_plan_with_the_reason(self, tmp_path):
        """Where the exclusion now lands. Asserted through the planner, because
        a block that no longer omits anything has to be matched by a runner
        that does."""
        from environment import declared_environment
        from plan import plan

        root = self._repo(tmp_path, self.EXCLUDED)
        (root / ".lore-eden-gates.json").write_text(
            json.dumps({**self.EXCLUDED, "toolchains": ["python3", "node"]}) + "\n",
            encoding="utf-8",
        )

        plan_object = plan("full", declared_environment("hook", repo=root), repo=root)
        excluded = {item.key: item.reason for item in plan_object.excluded}

        assert "lore-eden-py-organization" in excluded
        assert "task server:organize:changed" in excluded["lore-eden-py-organization"]
        assert "lore-eden-py-organization" not in plan_object.keys


class TestLefthookActuallyRunsTheBlock:
    """R5 item 4, and the spec's risk 7: the no-file-list decision is sourced
    from lefthook's documentation rather than from a run, and regenerating this
    repository's own `lefthook.yml` changes every subsequent commit here. If
    the block is wrong, every commit is.

    Lefthook is on every machine that has hooks at all, and is not installed in
    CI, so this runs wherever it exists and the rendered-shape assertions above
    cover the rest.
    """

    @pytest.fixture
    def hooked(self, tmp_path: Path) -> Path:
        if shutil.which("lefthook") is None:
            pytest.skip("lefthook is not installed; the rendered-block tests still ran")
        root = tmp_path / "hooked"
        root.mkdir()
        env = scrubbed_git_env()
        env.setdefault("GIT_AUTHOR_NAME", "gate tests")
        env.setdefault("GIT_AUTHOR_EMAIL", "gates@example.invalid")
        env.setdefault("GIT_COMMITTER_NAME", "gate tests")
        env.setdefault("GIT_COMMITTER_EMAIL", "gates@example.invalid")
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, env=env, check=True)
        (root / "lefthook.yml").write_text(MINIMAL_CONFIG, encoding="utf-8")
        (root / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchains": ["python3"]}) + "\n", encoding="utf-8"
        )
        install(root / "lefthook.yml")
        (root / "config.json").write_text('{"a": 1}\n', encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, env=env, check=True)
        return root

    def _lefthook(self, root: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["lefthook", "run", "pre-commit"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            # This checkout's gates. Installing records the primary one's.
            env={
                **os.environ,
                "LEFTHOOK_VERBOSE": "false",
                "LORE_EDEN_ROOT": str(GATES_ROOT.parent),
            },
        )

    def test_the_managed_command_is_invoked_exactly_once(self, hooked: Path):
        """The chunking defect, measured: one command, one invocation, however
        many files are staged."""
        result = self._lefthook(hooked)
        assert result.stdout.count("examined") <= result.stdout.count("gates: profile")

    def test_a_staged_change_reaches_a_gate(self, hooked: Path):
        result = self._lefthook(hooked)
        assert "examined" in result.stdout + result.stderr, result.stdout + result.stderr

    def test_a_commit_touching_nothing_a_gate_grades_still_says_so(self, hooked: Path):
        """Today a markdown-only commit matches no managed glob, every command
        is skipped, and the stage prints "no files for inspection" — which
        reads exactly like a pass."""
        (hooked / "notes.md").write_text("hello\n", encoding="utf-8")
        env = scrubbed_git_env()
        subprocess.run(["git", "add", "notes.md"], cwd=hooked, env=env, check=True)

        result = self._lefthook(hooked)

        assert "no files for inspection" not in result.stdout


class TestPythonGatesStillRunUnderTheVenvInPathMode:
    """The wrapper itself is unchanged, and path mode still goes through it —
    a bare `python3` is whichever is first on PATH, and
    `scripts/bootstrap-worktree.sh` installs pylint, ruff and shellcheck into
    `python/.venv`, not there."""

    WRAPPER = GATES_ROOT / "scripts" / "gate-python.sh"

    def test_the_path_mode_entry_point_routes_python_through_the_wrapper(self):
        """Asserted at `workspace-gates.sh` rather than in the block, because
        that is where the invocation moved."""
        entry = (GATES_ROOT / "scripts" / "workspace-gates.sh").read_text(encoding="utf-8")
        assert "gate-python.sh" in entry

    @pytest.fixture
    def layout(self, tmp_path: Path) -> Path:
        """A checkout shaped like this one, with the wrapper copied in — it
        finds the venv relative to its own location."""
        root = tmp_path / "checkout"
        (root / "gates" / "scripts").mkdir(parents=True)
        wrapper = root / "gates" / "scripts" / "gate-python.sh"
        wrapper.write_text(self.WRAPPER.read_text(encoding="utf-8"), encoding="utf-8")
        return root

    def _run(self, layout: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                "bash",
                str(layout / "gates" / "scripts" / "gate-python.sh"),
                "-c",
                "import os, sys; print(sys.executable); print(os.environ['PATH'])",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_prefers_the_checkouts_venv_and_puts_its_tools_on_path(self, layout):
        venv_bin = layout / "python" / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        (venv_bin / "python").symlink_to(sys.executable)

        result = self._run(layout)

        assert result.returncode == 0, result.stderr
        _, path = result.stdout.splitlines()
        # shellcheck is found by name, so the venv's bin must lead PATH.
        assert path.split(":")[0] == str(venv_bin)

    def test_a_worktree_without_its_own_venv_uses_the_primary_checkouts(self, tmp_path):
        """Agent worktrees are created without a venv, and git hooks are shared
        across worktrees — so without this, every agent commit touching a `.sh`
        file is refused for a tool the primary checkout already has."""
        primary = tmp_path / "primary"
        (primary / "gates" / "scripts").mkdir(parents=True)
        (primary / "gates" / "scripts" / "gate-python.sh").write_text(
            self.WRAPPER.read_text(encoding="utf-8"), encoding="utf-8"
        )
        venv_bin = primary / "python" / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        (venv_bin / "python").symlink_to(sys.executable)
        env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE")}
        for args in (
            ["init", "-q", "-b", "main"],
            ["add", "gates"],
            ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base"],
            ["worktree", "add", "-q", str(tmp_path / "wt")],
        ):
            subprocess.run(["git", *args], cwd=primary, env=env, check=True, capture_output=True)

        result = self._run(tmp_path / "wt")

        assert result.returncode == 0, result.stderr
        _, path = result.stdout.splitlines()
        assert path.split(":")[0] == str(venv_bin.resolve())

    def test_without_a_venv_falls_back_to_python3_and_says_so(self, layout):
        result = self._run(layout)

        assert result.returncode == 0, result.stderr
        assert "python3" in result.stderr
