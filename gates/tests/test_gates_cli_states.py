"""The five terminal states of `lore-eden-gates`, over captured output.

AC8, design decisions D5, D6, D7, D11, and the exit-code matrix in the
specification's §3. Every assertion here reads the command's real stdout,
stderr and exit code, because the exit code is the only part of this surface a
CI job and the orchestrator can read, and the words are the only part a person
can.

The split being held: `0` every selected gate ran and passed · `1` a gate ran
and found something · `2` **refused to run** · `130` interrupted. Collapsing
refusals into `1` makes "the gates did not run" look like an ordinary failure;
collapsing them into `0` is the defect this library exists to remove.

This is the runner's exit code only. `gate_cli.guarded` still returns 1, and no
gate module is edited — the runner maps an empty selection, a wrong
environment, an unknown profile, an unresolvable base and a missing verdict
line onto 2 out of its own bookkeeping.
"""

from __future__ import annotations

import io
import subprocess
import sys

import pytest
from cli import run_plan
from conftest import Repo
from gate_contract import env, ticks
from plan import RECOVERY_DESTINATION, plan
from precommit_git_diff import scrubbed_git_env
from repo_paths import GATES_ROOT, PACKAGE_DIR, REPO_ROOT

CLI = PACKAGE_DIR / "cli.py"

#: Only the Python toolchain, so the one gate this file drives for real is the
#: data-format gate: it needs nothing but `python3`, and a file either parses or
#: it does not, which makes pass and finding both deterministic. The two diff
#: filters are deliberately out of reach — this worktree's `python/.venv` is
#: uv-made and shipped without ruff and pylint, so they refuse here.
PYTHON_ONLY = ("--toolchain", "python3")


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=GATES_ROOT,
        env=scrubbed_git_env(),
    )


def run_over(repo: Repo, *args: str) -> subprocess.CompletedProcess:
    return cli(
        "run",
        "--profile",
        "data",
        "--surface",
        "ci",
        "--repo",
        str(repo.root),
        "--scope",
        "staged",
        *PYTHON_ONLY,
        *args,
    )


@pytest.fixture
def clean_data(repo: Repo) -> Repo:
    repo.write("config.json", '{"a": 1}\n')
    repo.stage("config.json")
    return repo


@pytest.fixture
def broken_data(repo: Repo) -> Repo:
    repo.write("config.json", '{"a": 1,,}\n')
    repo.stage("config.json")
    return repo


class TestPass:
    def test_a_gate_that_ran_and_passed_exits_zero(self, clean_data: Repo):
        result = run_over(clean_data)
        assert result.returncode == 0, result.stdout + result.stderr

    def test_the_plan_is_on_screen_before_the_verdict(self, clean_data: Repo):
        result = run_over(clean_data)
        assert result.stdout.index("lore-eden-data-formats") < result.stdout.index("examined")

    def test_the_gates_own_verdict_line_is_passed_through(self, clean_data: Repo):
        result = run_over(clean_data)
        assert "examined 1 file(s)" in result.stdout

    def test_a_pass_says_nothing_on_stderr(self, clean_data: Repo):
        assert run_over(clean_data).stderr == ""


class TestFinding:
    def test_a_gate_that_found_something_exits_one(self, broken_data: Repo):
        result = run_over(broken_data)
        assert result.returncode == 1, result.stdout + result.stderr

    def test_the_rollup_counts_the_failure_rather_than_hiding_it(self, broken_data: Repo):
        assert "1 failed" in run_over(broken_data).stdout

    def test_a_finding_is_not_a_refusal(self, broken_data: Repo):
        """The distinction D5 exists for: this run examined the change and
        disliked it, which is a different fact from not having run."""
        assert run_over(broken_data).returncode != 2


class TestEmptySelection:
    """Profile plus environment select zero gates. Never a pass — a gate that
    exits 0 after examining nothing is indistinguishable from one that passed.
    """

    def test_it_refuses_with_exit_two(self):
        result = cli("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY)
        assert result.returncode == 2, result.stdout + result.stderr

    def test_the_refusal_names_the_profile_and_the_environment(self):
        result = cli("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY)
        assert "ts" in result.stderr
        assert "ci" in result.stderr

    def test_it_names_what_the_environment_excluded(self):
        """Zero gates for a reason the operator can act on, rather than a
        shorter list they are left to interpret."""
        result = cli("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY)
        assert "node" in result.stderr

    def test_it_reads_as_a_refusal_not_as_nothing_to_do(self):
        result = cli("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY)
        assert "0 gates" in result.stderr or "no gates" in result.stderr.lower()


class TestError:
    @pytest.mark.parametrize(
        "args",
        [
            pytest.param(("run", "--profile", "docs", "--surface", "ci", "--repo", "."), id="unknown-profile"),
            pytest.param(("run", "--profile", "precommit", "--surface", "ci", "--repo", "."), id="wrong-environment"),
        ],
    )
    def test_each_cause_refuses_with_exit_two(self, args):
        result = cli(*args)
        assert result.returncode == 2, result.stdout + result.stderr

    def test_an_unknown_profile_lists_the_known_ones(self):
        result = cli("run", "--profile", "docs", "--surface", "ci", "--repo", ".")
        for name in ("full", "precommit", "py", "ts", "css", "sh", "data"):
            assert name in result.stderr

    def test_a_hook_profile_asked_for_in_ci_says_which_way_round(self):
        result = cli("run", "--profile", "precommit", "--surface", "ci", "--repo", ".")
        assert "precommit" in result.stderr
        assert "hook" in result.stderr
        assert "ci" in result.stderr

    def test_an_unresolvable_comparison_base_refuses(self, repo: Repo):
        """Re-uses the existing answer rather than writing a second
        missing-base predicate."""
        result = cli(
            "run", "--profile", "data", "--surface", "ci",
            "--repo", str(repo.root), "--scope", "branch", "--base", "no-such-ref",
            *PYTHON_ONLY,
        )
        assert result.returncode == 2, result.stdout + result.stderr

    def test_a_refusal_writes_nothing_and_runs_no_gate(self):
        result = cli("run", "--profile", "docs", "--surface", "ci", "--repo", ".")
        assert "examined" not in result.stdout


class TestInterrupted:
    """`Ctrl-C`, including mid-gate. Driven in process with a dispatcher that
    raises, because a test that waited for a real signal would be the flake
    this suite is not allowed to have."""

    def _interrupt_during(self, key: str):
        def dispatch(gate, files=()):
            if gate.key == key:
                raise KeyboardInterrupt
            from cli import GateResult

            return GateResult(key=gate.key, ran=True, exit_code=0)

        out, err = io.StringIO(), io.StringIO()
        code = run_plan(
            plan("css", env("ci")), dispatch=dispatch, clock=ticks(), out=out, err=err
        )
        return out.getvalue(), err.getvalue(), code

    def test_it_exits_one_hundred_and_thirty(self):
        assert self._interrupt_during("lore-eden-css-motion")[2] == 130

    def test_it_names_the_gate_it_was_inside(self):
        _, err, _ = self._interrupt_during("lore-eden-css-motion")
        assert "lore-eden-css-motion" in err

    def test_it_says_how_many_gates_had_run(self):
        _, err, _ = self._interrupt_during("lore-eden-css-motion")
        assert "1 of 2 gates ran" in err

    def test_it_says_nothing_was_established(self):
        _, err, _ = self._interrupt_during("lore-eden-css-organization")
        assert "Nothing was established" in err

    def test_it_never_prints_a_traceback(self):
        _, err, _ = self._interrupt_during("lore-eden-css-organization")
        assert "Traceback" not in err


class TestListFailsClosedOnTheSameConditionsRunDoes:
    """D6. A consumer scripting `--list` to decide whether to bother running
    would read exit 0 plus no lines as "nothing to do here"."""

    def test_a_printable_plan_exits_zero_and_prints_it(self):
        result = cli("--list", "--profile", "full", "--surface", "ci")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "lore-eden-py-organization" in result.stdout

    def test_it_runs_nothing(self):
        result = cli("--list", "--profile", "full", "--surface", "ci")
        assert "examined" not in result.stdout

    def test_an_empty_selection_refuses_rather_than_printing_an_empty_list(self):
        result = cli("--list", "--profile", "ts", "--surface", "ci", *PYTHON_ONLY)
        assert result.returncode == 2, result.stdout + result.stderr

    def test_an_unknown_profile_refuses(self):
        assert cli("--list", "--profile", "docs", "--surface", "ci").returncode == 2

    def test_a_profile_outside_its_environment_refuses(self):
        assert cli("--list", "--profile", "precommit", "--surface", "ci").returncode == 2


class TestTheOneRecoveryDestination:
    """D11. One fixed path, printed as the last clause of every refusal. A
    destination with a placeholder in it is a destination the operator has to
    finish, and a refusal is the worst moment to ask them to."""

    REFUSALS = (
        ("run", "--profile", "docs", "--surface", "ci", "--repo", "."),
        ("run", "--profile", "precommit", "--surface", "ci", "--repo", "."),
        ("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY),
    )

    def test_the_destination_carries_no_placeholder(self):
        assert "<" not in RECOVERY_DESTINATION
        assert ">" not in RECOVERY_DESTINATION

    @pytest.mark.parametrize("args", REFUSALS, ids=["unknown", "environment", "empty"])
    def test_every_refusal_ends_at_it(self, args):
        result = cli(*args)
        assert result.returncode == 2
        assert result.stderr.rstrip().endswith(RECOVERY_DESTINATION)

    def test_it_survives_a_hook_discarding_stdout(self):
        """D7's reason for putting refusals on stderr."""
        result = cli("run", "--profile", "docs", "--surface", "ci", "--repo", ".")
        assert RECOVERY_DESTINATION in result.stderr

    def test_the_file_it_names_ships_in_the_package_root(self):
        path, _, anchor = RECOVERY_DESTINATION.partition("#")
        assert (REPO_ROOT / path).is_file()
        assert anchor

    def test_the_readme_carries_a_heading_with_exactly_that_anchor(self):
        """A test can find an anchor; whether the section *answers* the three
        refusal causes is the gatekeeper's hold, recorded as such."""
        _, _, anchor = RECOVERY_DESTINATION.partition("#")
        readme = (GATES_ROOT / "README.md").read_text(encoding="utf-8")
        headings = [
            line.lstrip("#").strip()
            for line in readme.splitlines()
            if line.startswith("#")
        ]
        anchors = {
            "".join(char for char in heading.lower().replace(" ", "-") if char.isalnum() or char == "-")
            for heading in headings
        }
        assert anchor in anchors, sorted(anchors)


class TestTheRefusalIsNotDismissible:
    """There is no `--force`, no `--allow-empty`, no `--ignore-environment`. A
    dismissible refusal is the hook-skipping flag wearing a different hat, and
    the one thing this library exists to remove is a run that reports a pass
    over nothing examined."""

    @pytest.mark.parametrize("flag", ["--force", "--allow-empty", "--ignore-environment"])
    def test_no_flag_turns_a_refusal_into_a_pass(self, flag):
        result = cli("run", "--profile", "ts", "--surface", "ci", "--repo", ".", *PYTHON_ONLY, flag)
        assert result.returncode != 0
        assert "examined" not in result.stdout


class TestHelpIsReachableWithoutRunningAnything:
    def test_help_exits_zero(self):
        result = cli("--help")
        assert result.returncode == 0
        assert "lore-eden-gates" in result.stdout or "usage" in result.stdout.lower()
