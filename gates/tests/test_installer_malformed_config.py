"""The installer against a `lefthook.yml` that is not shaped the way it hopes.

`test_install_workspace_hooks.py` drives the shapes the installer is designed
for: a minimal config, a config with the repo's own commands, an unusual indent,
a legacy block, the predecessor's thirteen-command block. Every one of them has
a well-formed pair of markers.

This file drives the ones it will actually meet in a consumer repository. The
installer does text surgery on a file it does not own, so each of these is a
file somebody else edited, a merge resolved badly, or an earlier run killed
halfway. The failure mode that matters is not a crash — it is the installer
deciding where the block ends by itself and taking the rest of the file with it.

Every assertion below is written so that *either* answer is allowed where the
specification does not choose one — refuse and change nothing, or handle it —
and only the destructive third answer fails. A test demanding one of two
defensible behaviours is a test that gets deleted the first time somebody picks
the other.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from install_workspace_hooks import BEGIN_MARKER, COMMAND_NAME, END_MARKER
from repo_paths import PACKAGE_DIR

INSTALLER = PACKAGE_DIR / "install_workspace_hooks.py"

BASE = """pre-commit:
  parallel: true
  commands:
    my-own-check:
      name: Something the repo already had
      run: echo hi
"""


def run_installer(config: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            str(INSTALLER),
            "--config",
            str(config),
            "--gates-root",
            str(PACKAGE_DIR),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def config_with(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "lefthook.yml"
    path.write_text(text, encoding="utf-8")
    return path


class TestAHalfWrittenBlock:
    """A `BEGIN` with no `END` is what an interrupted run, a bad merge or a
    hand-edit leaves behind. Scanning forward for an `END` that is not there
    and treating the rest of the file as the block is how the repository's own
    commands get deleted by an installer that reported success."""

    def test_a_begin_without_an_end_does_not_eat_the_rest_of_the_file(self, tmp_path):
        config = config_with(
            tmp_path,
            BASE + f"    {BEGIN_MARKER}\n    stale:\n      run: echo old\n",
        )

        run_installer(config)

        text = config.read_text(encoding="utf-8")
        assert "my-own-check:" in text, "the repo's own command was removed"
        assert "Something the repo already had" in text

    def test_it_does_not_leave_two_begin_markers_behind(self, tmp_path):
        """Whether it refuses or repairs, what it must not do is append a
        second block below the broken one — that is every gate running twice."""
        config = config_with(
            tmp_path, BASE + f"    {BEGIN_MARKER}\n    stale:\n      run: echo old\n"
        )

        run_installer(config)

        assert config.read_text(encoding="utf-8").count(BEGIN_MARKER) <= 1

    def test_an_end_without_a_begin_is_not_treated_as_a_block(self, tmp_path):
        config = config_with(tmp_path, BASE + f"    {END_MARKER}\n")
        before = config.read_text(encoding="utf-8")

        result = run_installer(config)

        text = config.read_text(encoding="utf-8")
        assert "my-own-check:" in text
        if result.returncode != 0:
            assert text == before, "a refusal must leave the file untouched"

    def test_markers_in_the_wrong_order_do_not_delete_what_is_between_them(
        self, tmp_path
    ):
        config = config_with(
            tmp_path,
            "pre-commit:\n  parallel: true\n  commands:\n"
            + f"    {END_MARKER}\n"
            + "    my-own-check:\n      run: echo hi\n"
            + f"    {BEGIN_MARKER}\n",
        )

        run_installer(config)

        assert "my-own-check:" in config.read_text(encoding="utf-8")

    def test_check_reports_a_broken_block_rather_than_passing_it(self, tmp_path):
        """`--check` is what CI runs. A half-written block reading as current
        means the drift nobody fixed is the drift nobody saw."""
        config = config_with(
            tmp_path, BASE + f"    {BEGIN_MARKER}\n    stale:\n      run: echo old\n"
        )
        before = config.read_text(encoding="utf-8")

        result = run_installer(config, "--check")

        assert result.returncode != 0
        assert config.read_text(encoding="utf-8") == before


class TestTwoBlocksAlready:
    """Somebody ran a predecessor and a successor, or pasted the block into a
    merge twice. Two managed blocks is every gate twice, and the second one is
    the one `--check` compares against."""

    @pytest.fixture
    def doubled(self, tmp_path: Path) -> Path:
        block = (
            f"    {BEGIN_MARKER}\n"
            f"    {COMMAND_NAME}:\n"
            "      run: echo stale\n"
            f"    {END_MARKER}\n"
        )
        return config_with(tmp_path, BASE + block + block)

    def test_it_does_not_end_with_two_managed_blocks(self, doubled):
        run_installer(doubled)
        assert doubled.read_text(encoding="utf-8").count(BEGIN_MARKER) <= 1

    def test_the_repos_own_command_survives_either_way(self, doubled):
        run_installer(doubled)
        assert "my-own-check:" in doubled.read_text(encoding="utf-8")

    def test_check_does_not_call_a_doubled_block_current(self, doubled):
        before = doubled.read_text(encoding="utf-8")
        result = run_installer(doubled, "--check")
        assert result.returncode != 0
        assert doubled.read_text(encoding="utf-8") == before


class TestLineEndingsAndWhitespaceSomebodyElseChose:
    def test_a_crlf_config_is_not_turned_into_a_mixed_one(self, tmp_path):
        """A `lefthook.yml` written on Windows, or normalised by an editor. A
        block appended with bare `\\n` into a CRLF file is a file every later
        diff rewrites entirely."""
        config = tmp_path / "lefthook.yml"
        config.write_bytes(BASE.replace("\n", "\r\n").encode("utf-8"))

        result = run_installer(config)

        if result.returncode == 0:
            raw = config.read_bytes()
            bare = raw.count(b"\n") - raw.count(b"\r\n")
            assert bare == 0, "the block was written with bare newlines into a CRLF file"

    def test_a_crlf_install_is_still_idempotent(self, tmp_path):
        """The shape this breaks in: the block is written, `--check` compares
        it against a freshly rendered one, the line endings differ, and every
        run reports drift forever."""
        config = tmp_path / "lefthook.yml"
        config.write_bytes(BASE.replace("\n", "\r\n").encode("utf-8"))

        if run_installer(config).returncode != 0:
            pytest.skip("the installer refuses CRLF outright, which is also an answer")
        first = config.read_bytes()
        run_installer(config)
        assert config.read_bytes() == first

    def test_a_file_with_no_trailing_newline_does_not_lose_its_last_line(self, tmp_path):
        config = config_with(tmp_path, BASE.rstrip("\n"))

        run_installer(config)

        lines = [line.strip() for line in config.read_text(encoding="utf-8").splitlines()]
        assert "run: echo hi" in lines, "the last line was merged into the block it precedes"

    def test_a_tab_indented_commands_map_is_not_given_a_space_indented_block(
        self, tmp_path
    ):
        """YAML forbids tabs for indentation, so this file is already invalid —
        but the installer must not make it *look* valid by writing a block
        beside the tabs. Refusing is the better answer and either is allowed."""
        config = config_with(
            tmp_path, "pre-commit:\n\tparallel: true\n\tcommands:\n\t\town:\n\t\t\trun: echo hi\n"
        )

        result = run_installer(config)

        if result.returncode == 0:
            block_line = next(
                line
                for line in config.read_text(encoding="utf-8").splitlines()
                if line.strip() == BEGIN_MARKER
            )
            assert block_line.startswith("\t"), f"indent not matched: {block_line!r}"


class TestConfigsWithNowhereToWrite:
    @pytest.mark.parametrize(
        "text",
        [
            pytest.param("", id="empty"),
            pytest.param("\n\n\n", id="blank-lines"),
            pytest.param("# just a comment\n", id="comment-only"),
            pytest.param("pre-commit:\n  parallel: true\n", id="no-commands-key"),
            pytest.param("pre-commit:\n", id="hook-with-nothing-under-it"),
            pytest.param("[]\n", id="not-a-mapping"),
        ],
    )
    def test_it_refuses_rather_than_inventing_a_place(self, text, tmp_path):
        """Guessing where `commands:` should have gone writes a block lefthook
        will not read, and a hook that is installed and silent is the one state
        worse than no hook."""
        config = config_with(tmp_path, text)

        result = run_installer(config)

        assert result.returncode != 0
        assert BEGIN_MARKER not in config.read_text(encoding="utf-8")

    def test_a_missing_config_file_is_refused_by_name(self, tmp_path):
        result = run_installer(tmp_path / "nothing-here.yml")
        assert result.returncode != 0
        assert "nothing-here.yml" in result.stdout + result.stderr
        assert "Traceback" not in result.stderr

    def test_a_config_it_cannot_write_is_refused_by_name(self, tmp_path):
        """A read-only checkout, or a file owned by another user. The refusal
        has to name the path; a traceback names a line number in a library the
        reader has never opened."""
        if os.geteuid() == 0:
            pytest.skip("root can write a read-only file, so the refusal cannot fire")
        config = config_with(tmp_path, BASE)
        config.chmod(0o444)
        try:
            result = run_installer(config)
            assert result.returncode != 0
            assert str(config) in result.stdout + result.stderr
            assert "Traceback" not in result.stderr
        finally:
            config.chmod(0o644)


class TestSwitchingModesReplacesRatherThanStacks:
    """Neither the designed suite nor the wrapper's tests install twice in
    different modes. A consumer moving off a lore-eden checkout does exactly
    that, and a path-mode block left beside a package-mode one runs every gate
    twice — once through a script that is no longer there."""

    def test_package_mode_over_path_mode_leaves_one_block(self, tmp_path):
        config = config_with(tmp_path, BASE)
        assert run_installer(config).returncode == 0
        assert run_installer(config, "--mode", "package").returncode == 0

        text = config.read_text(encoding="utf-8")
        assert text.count(BEGIN_MARKER) == 1
        assert text.count(f"{COMMAND_NAME}:") == 1

    def test_the_path_mode_invocation_is_gone_rather_than_commented_out(self, tmp_path):
        config = config_with(tmp_path, BASE)
        run_installer(config)
        run_installer(config, "--mode", "package")
        assert "workspace-gates.sh" not in config.read_text(encoding="utf-8")

    def test_check_reports_drift_when_the_mode_changed(self, tmp_path):
        """The installed mode is part of what `--check` compares, or a repo
        pinned to package mode in CI silently keeps a path-mode hook."""
        config = config_with(tmp_path, BASE)
        run_installer(config)

        result = run_installer(config, "--check", "--mode", "package")

        assert result.returncode == 1
        assert "outdated" in result.stdout

    def test_going_back_to_path_mode_also_leaves_one_block(self, tmp_path):
        config = config_with(tmp_path, BASE)
        run_installer(config, "--mode", "package")
        run_installer(config)

        text = config.read_text(encoding="utf-8")
        assert text.count(BEGIN_MARKER) == 1
        assert "workspace-gates.sh" in text
