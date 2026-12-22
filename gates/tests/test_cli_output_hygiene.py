"""Nothing in this command's output moves, blinks, or needs a terminal.

Design decisions D7, D8 and D10, which the designed suite reads for stream
assignment and never for what the bytes contain. Three readers have to get the
same text out of this command: a person at a terminal, a person scrolling a
GitHub Actions log weeks later, and a script diffing `--list` against what ran.
The last two see captured output, where an escape sequence is not colour — it is
`ESC[32m` printed in the middle of a gate's name.

What is asserted:

* no ANSI escape, in any state, when output is captured (D8 — colour only when
  `stdout.isatty()`, and a pipe never is);
* no carriage return and no cursor movement, ever (D10 — no spinner, no
  in-place rewriting, because a log file keeps every frame of one);
* `NO_COLOR`, `TERM` and `CLICOLOR_FORCE` change nothing a consumer diffs;
* stdout and stderr each carry only their own half, including on a refusal.

`--list` is the surface most of this is asked of: it prints the same plan block
`run` does, and prints no elapsed timings, so it is byte-comparable between
invocations without a clock to inject.
"""

from __future__ import annotations

import re
import subprocess
import sys

import pytest
from conftest import Repo
from precommit_git_diff import scrubbed_git_env
from repo_paths import GATES_ROOT, PACKAGE_DIR

CLI = PACKAGE_DIR / "cli.py"

#: Any escape sequence at all, not just the colour ones. A reset, a cursor
#: move and a hyperlink are the same problem for a log file.
ESCAPE = re.compile(r"\x1b|\x9b|\x07")

#: In-place rewriting. A carriage return makes a log file hold the frames and a
#: terminal hold the last one, so the two readers see different text.
REWRITING = re.compile(r"[\r\x08]")

LIST_FULL = ("--list", "--profile", "full", "--surface", "ci")
REFUSAL = ("--list", "--profile", "precommit", "--surface", "ci")


def cli(*args: str, overlay: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """The command as a subprocess, which is never a tty — the point of D8."""
    environ = scrubbed_git_env()
    environ.update(overlay or {})
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=GATES_ROOT,
        env=environ,
    )


@pytest.fixture(scope="module")
def listed() -> subprocess.CompletedProcess:
    return cli(*LIST_FULL)


@pytest.fixture(scope="module")
def refused() -> subprocess.CompletedProcess:
    return cli(*REFUSAL)


@pytest.fixture
def graded(repo: Repo) -> subprocess.CompletedProcess:
    """A real pass, over the one gate that needs nothing but `python3`."""
    repo.write("config.json", '{"a": 1}\n')
    repo.stage("config.json")
    return cli(
        "run", "--profile", "data", "--surface", "ci",
        "--repo", str(repo.root), "--scope", "staged", "--toolchain", "python3",
    )


class TestNothingIsColouredWhenNobodyIsLooking:
    def test_a_printed_plan_carries_no_escape_sequence(self, listed):
        assert not ESCAPE.search(listed.stdout + listed.stderr)

    def test_a_refusal_carries_no_escape_sequence(self, refused):
        """The state most likely to be coloured on purpose, and the one whose
        text gets pasted into a chat message."""
        assert not ESCAPE.search(refused.stdout + refused.stderr)

    def test_a_real_run_carries_no_escape_sequence(self, graded):
        assert not ESCAPE.search(graded.stdout + graded.stderr)

    def test_forcing_colour_does_not_override_the_pipe(self):
        """`CLICOLOR_FORCE` is the environment variable whose whole purpose is
        to defeat the isatty check. D8 says colour is conditional on isatty, so
        honouring it here would break the consumer diffing `--list`."""
        forced = cli(*LIST_FULL, overlay={"CLICOLOR_FORCE": "1", "TERM": "xterm-256color"})
        assert not ESCAPE.search(forced.stdout + forced.stderr)


class TestNothingRewritesItself:
    @pytest.mark.parametrize("stream", ["stdout", "stderr"])
    def test_a_run_writes_no_carriage_return_or_backspace(self, graded, stream):
        """D10. Thirteen gates and a ten-to-fifteen-second wait is exactly
        where somebody reaches for a spinner."""
        assert not REWRITING.search(getattr(graded, stream))

    def test_the_plan_block_writes_no_carriage_return(self, listed):
        assert not REWRITING.search(listed.stdout + listed.stderr)

    def test_every_line_ends_cleanly(self, listed):
        """A final line with no newline runs into whatever lefthook prints
        next, which is how a gate's verdict ends up inside another command's
        banner."""
        assert listed.stdout.endswith("\n")


class TestTheEnvironmentDoesNotChangeWhatAConsumerDiffs:
    @pytest.mark.parametrize(
        "overlay",
        [
            pytest.param({"NO_COLOR": "1"}, id="no-color"),
            pytest.param({"NO_COLOR": ""}, id="no-color-empty"),
            pytest.param({"TERM": "dumb"}, id="term-dumb"),
            pytest.param({"TERM": "xterm-256color"}, id="term-colour"),
            pytest.param({"COLUMNS": "40"}, id="narrow-terminal"),
        ],
    )
    def test_the_printed_plan_is_byte_identical(self, listed, overlay):
        """Including `COLUMNS`: a plan that wrapped to the terminal width would
        make the same run print differently in two logs."""
        assert cli(*LIST_FULL, overlay=overlay).stdout == listed.stdout

    def test_the_refusal_is_byte_identical(self, refused):
        assert cli(*REFUSAL, overlay={"NO_COLOR": "1"}).stderr == refused.stderr

    def test_repeating_the_same_invocation_gives_the_same_bytes(self, listed):
        """Determinism over a real process, where a dict iteration order or a
        set would show up and the in-process tests would not see it."""
        again = cli(*LIST_FULL)
        assert (again.stdout, again.stderr, again.returncode) == (
            listed.stdout,
            listed.stderr,
            listed.returncode,
        )


class TestEachStreamCarriesOnlyItsOwnHalf:
    """D7. A hook discards stdout and keeps stderr; a consumer diffing `--list`
    keeps stdout and discards stderr. Either one dropping half a sentence is
    worse than printing twice."""

    def test_a_refusal_puts_nothing_structural_on_stdout(self, refused):
        assert refused.returncode == 2
        assert "precommit" not in refused.stdout

    def test_a_refusal_is_complete_on_stderr_alone(self, refused):
        """Readable with stdout thrown away, which is what a hook does."""
        assert "precommit" in refused.stderr
        assert "hook" in refused.stderr
        assert "ci" in refused.stderr

    def test_a_printed_plan_puts_nothing_on_stderr(self, listed):
        assert listed.returncode == 0
        assert listed.stderr == ""

    def test_a_pass_puts_nothing_on_stderr(self, graded):
        assert graded.returncode == 0, graded.stdout + graded.stderr
        assert graded.stderr == ""


class TestTheOutputIsReadableAsPlainText:
    def test_it_carries_no_unresolved_format_placeholder(self, listed, refused):
        """An `{}` or a `%s` that reached the screen is a line somebody wrote
        and nobody ran."""
        for text in (listed.stdout, refused.stderr):
            assert "{}" not in text
            assert "%s" not in text
            assert "{0}" not in text

    def test_a_refusal_names_no_angle_bracketed_placeholder(self, refused):
        """D11's whole argument: a destination the operator has to finish is a
        destination asked for at the worst moment."""
        assert not re.search(r"<[a-z_-]+>", refused.stderr)

    def test_it_prints_no_absolute_path_from_the_machine_that_built_it(self, listed):
        """A plan naming this checkout would be a plan a consumer cannot read."""
        assert str(GATES_ROOT) not in listed.stdout
