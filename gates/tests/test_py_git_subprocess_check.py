"""The literal rule: no module re-spells git's repo-binding variable names.

`py_git_subprocess_check.py` already answers "is this git call scrubbed". This
suite pins its second question — "does this module write one of git's
repo-binding variable names as a string literal of its own" — which is the
class of defect `lor-shared-groundwork-183` fixed one instance of, four times,
in four files, each time leaving a guard that named one file.

Why these tests are shaped the way they are:

* The matching rule is exercised **in-process** (`forked_name_violations_in`,
  `_is_exempt`), because the questions AC1-AC5 ask are about one function's
  answer on one path, and a subprocess would only add a parse of its stdout
  between the assertion and the fact.
* The stdout contract, the exit code and `--all-tracked` are exercised **as a
  subprocess** through the `repo` fixture, because they are properties of a
  run: ordering, scoping, and what a reader sees. A direct `_check` call would
  pass with the wrong label, the wrong scope line and the wrong exit code.

This module is itself exempt from the rule it tests (AC5 — `'tests' in
path.parts`), which is why it may spell `"GIT_DIR"` below. That is not an
oversight the suite works around; it is the exemption, and
`TestTestModulesAreExemptAsAClass` asserts it.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

GATES_DIR = Path(__file__).resolve().parent.parent / "lore_eden_gates"
if str(GATES_DIR) not in sys.path:
    sys.path.insert(0, str(GATES_DIR))

#: This repository, for the two criteria that are about *this* repo rather than
#: about the portable gate: AC3 (its `.lore-eden-gates.json` already exempts the
#: helper) and AC7 (the whole-repository run reports zero).
REPO_ROOT = Path(__file__).resolve().parents[2]

import precommit_git_diff  # noqa: E402 - sys.path is set up just above
import py_git_subprocess_check as gate  # noqa: E402 - same
from house_rules import HouseRules, load_house_rules  # noqa: E402 - same

#: The eleven the rule reads, imported rather than re-listed. A suite that spelled
#: them out would be the twelfth copy, and would pass while the gate read an
#: empty set.
NAMES = precommit_git_diff.GIT_LOCATION_ENV_VARS
PREFIXES = precommit_git_diff.GIT_CONFIG_ENV_PREFIXES

#: One literal per name: the nine location variables as themselves, and the two
#: config prefixes in the shape a real fork writes them — `GIT_CONFIG_KEY_0`,
#: not the bare prefix — so the prefix arm is tested on a string that only
#: *starts* with what the gate knows.
PLANTED = [*NAMES, *(f"{prefix}0" for prefix in PREFIXES)]

#: The rule's name as it appears in a finding line (AC9(c):
#: `   <path>:<lineno>: "<NAME>" — <rule>`), and in its verdict line.
RULE_TEXT = "forked git variable name"

RAW_CALL = 'import subprocess\nsubprocess.run(["git", "status"])\n'
HELPER = "def run_git(argv):\n    return argv\n"
CONFIG = (
    json.dumps(
        {
            "git_subprocess_helper": "app.git.run_git",
            "git_subprocess_helper_path": "app/git.py",
        }
    )
    + "\n"
)


def one_literal(name: str) -> str:
    """A module whose only notable content is one planted literal."""
    return f'"""A module with a forked name."""\n\nNAME = {name!r}\n'


def every_literal() -> str:
    """A module planting all eleven at once, one per line."""
    body = "\n".join(f"NAME_{index} = {value!r}" for index, value in enumerate(PLANTED))
    return f'"""All eleven."""\n\n{body}\n'


def scan(repo, *args: str):
    """The gate over a repo's worktree changes — the diff-scoped default.

    `--scope worktree` rather than `staged` so a fixture can plant a file and be
    graded without staging it; an untracked path counts as touched in its
    entirety, which is the shape a newly forked list actually arrives in.
    """
    return repo.gate(
        "py_git_subprocess_check.py", "--repo", str(repo.root), "--scope", "worktree", *args
    )


def scan_all_tracked(repo, *args: str):
    """The gate over every tracked `.py`, whole-file."""
    return repo.gate("py_git_subprocess_check.py", "--repo", str(repo.root), "--all-tracked", *args)


def out(result) -> str:
    return result.stdout + result.stderr


def finding_lines(text: str) -> list[str]:
    """The literal rule's finding lines, by their trailing rule name."""
    return [line for line in text.splitlines() if line.rstrip().endswith(RULE_TEXT)]


def code_literals(path: Path) -> list[str]:
    """Every non-docstring string literal in ``path``.

    Deliberately a second, independent implementation of the docstring split
    rather than a call into the gate's own: AC1's question is whether the gate
    re-spells the names, and asking the gate to answer it would make a broken
    docstring filter hide the fork it was meant to expose.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    holders = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, holders):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            docstrings.add(id(first.value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


# --------------------------------------------------------------------------- #
# AC1 — the rule exists, and reads its names from the sibling
# --------------------------------------------------------------------------- #


class TestTheRuleReadsItsNamesFromTheSibling:
    """AC1. The gate must not become the fifth copy of the list."""

    def test_the_gate_spells_no_git_variable_name_of_its_own(self):
        # The one assertion that would have prevented every instance of this
        # defect: the module enforcing the rule is held to it, by equality, over
        # its own source.
        literals = code_literals(Path(gate.__file__))
        assert [
            value for value in literals if value in set(PLANTED) | set(NAMES) | set(PREFIXES)
        ] == []

    def test_the_names_come_from_precommit_git_diff(self):
        # Not "the gate has eleven names somewhere" — the gate has *these*
        # objects, so a rename or an addition in the source of truth reaches the
        # rule without anyone editing it.
        assert gate.GIT_LOCATION_ENV_VARS is precommit_git_diff.GIT_LOCATION_ENV_VARS
        assert gate.GIT_CONFIG_ENV_PREFIXES is precommit_git_diff.GIT_CONFIG_ENV_PREFIXES

    def test_all_eleven_are_matched_one_per_file(self, repo):
        for index, value in enumerate(PLANTED):
            repo.write(f"app/forked_{index:02d}.py", one_literal(value))
        result = scan(repo)
        text = out(result)
        assert len(finding_lines(text)) == len(PLANTED), text
        assert len(PLANTED) == 11, "nine location names plus two config prefixes"

    def test_each_finding_names_the_path_the_line_and_the_name(self, repo):
        repo.write("app/service.py", one_literal("GIT_DIR"))
        text = out(scan(repo))
        [line] = finding_lines(text)
        assert "app/service.py" in line, text
        # `NAME = "GIT_DIR"` is line 3 of `one_literal`.
        assert ":3:" in line, text
        assert '"GIT_DIR"' in line, text

    def test_a_docstring_mention_is_not_a_finding(self):
        # A module that *documents* which variables it strips is doing the right
        # thing. Only a module that *defines* its set from literals is a fork.
        source = '"""This strips GIT_DIR."""\n\n\ndef f():\n    """And GIT_WORK_TREE."""\n'
        assert gate.forked_names_in_source(source) == []

    def test_a_docstring_that_is_exactly_a_name_is_still_not_a_finding(self):
        # The boundary of the exemption: a docstring whose entire text is one of
        # the names. Exempt, because the mechanism is positional (first
        # statement), not textual.
        assert gate.forked_names_in_source('"""GIT_DIR."""\n\nX = 1\n') == []
        assert gate.forked_names_in_source('"""GIT_DIR"""\n\nX = 1\n') == []

    def test_a_second_string_in_a_module_body_is_not_a_docstring(self):
        # Only the *first* statement is a docstring. A bare string further down
        # is an expression, and a fork hidden in one must not be exempt.
        source = '"""Doc."""\n\n"GIT_DIR"\n'
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR")]


# --------------------------------------------------------------------------- #
# AC2 — exact-name-or-prefix, never substring containment
# --------------------------------------------------------------------------- #


class TestTheMatchIsExactNameOrPrefix:
    """AC2. Containment would flag the gate itself on the day it shipped."""

    def test_the_gate_is_clean_under_its_own_rule_with_exemptions_disabled(self):
        # The load-bearing one. `py_git_subprocess_check.py` writes
        # "GIT_DIR overrides cwd, so this can operate on the wrong repository."
        # as a print argument and names GIT_DIR/GIT_WORK_TREE inside
        # `_help_text`'s f-string — both non-docstring literals. Under
        # containment matching the gate reports itself; under exact-or-prefix it
        # is clean. The exemptions are not consulted here on purpose: this is the
        # rule's own answer, not the run's.
        assert gate.forked_name_violations_in(Path(gate.__file__), repo=None) == []

    def test_the_gates_prose_about_these_variables_survives(self):
        # Pinning the precondition of the test above, so a future edit that
        # deletes the prose does not silently turn it into a vacuous pass.
        literals = code_literals(Path(gate.__file__))
        assert any("GIT_DIR" in value for value in literals)
        assert any("GIT_WORK_TREE" in value for value in literals)

    def test_a_longer_name_containing_one_is_not_a_finding(self):
        assert gate.forked_names_in_source('X = "GIT_DIRECTORY"\n') == []
        assert gate.forked_names_in_source('X = "MY_GIT_DIR"\n') == []

    def test_the_name_itself_is_a_finding(self):
        assert gate.forked_names_in_source('X = "GIT_DIR"\n') == [(1, "GIT_DIR")]

    def test_a_name_inside_an_english_sentence_is_not_a_finding(self):
        source = 'X = "GIT_DIR overrides cwd, so this can operate on the wrong repository."\n'
        assert gate.forked_names_in_source(source) == []

    def test_a_shell_command_string_is_not_a_finding(self):
        # The three shell copies are out of this rule's reach by decision, not by
        # accident: shell cannot import a Python tuple.
        assert gate.forked_names_in_source('X = "unset GIT_DIR GIT_WORK_TREE"\n') == []

    @pytest.mark.parametrize("prefix", PREFIXES)
    def test_a_prefixed_name_is_a_finding(self, prefix):
        assert gate.forked_names_in_source(f'X = "{prefix}0"\n') == [(1, f"{prefix}0")]

    @pytest.mark.parametrize("prefix", PREFIXES)
    def test_the_bare_prefix_is_a_finding(self, prefix):
        assert gate.forked_names_in_source(f'X = "{prefix}"\n') == [(1, prefix)]

    @pytest.mark.parametrize("prefix", PREFIXES)
    def test_a_name_merely_containing_a_prefix_is_not_a_finding(self, prefix):
        assert gate.forked_names_in_source(f'X = "MY_{prefix}0"\n') == []

    def test_an_fstring_fragment_is_not_a_finding(self):
        # An f-string's constant parts are `ast.Constant` nodes too. The fragment
        # around an interpolation is prose, and matching it exactly is the point:
        # `f"{name}"` has no literal at all, and `f"GIT_DIR={value}"` has the
        # fragment "GIT_DIR=", which is not one of the eleven.
        assert gate.forked_names_in_source('X = f"GIT_DIR={1}"\n') == []


# --------------------------------------------------------------------------- #
# AC3 — the configured helper is exempt through the path the gate already reads
# --------------------------------------------------------------------------- #


class TestTheConfiguredHelperIsExempt:
    """AC3. No lore-eden path string belongs in a portable gate."""

    def test_this_repositorys_helper_is_exempt(self):
        # Pinned, not inferred from the config file: the claim "AC3 needs no new
        # code" is only true while `_is_exempt` actually suffix-matches what
        # `.lore-eden-gates.json` sets.
        house_rules = load_house_rules(REPO_ROOT)
        assert house_rules.git_subprocess_helper_path
        assert gate._is_exempt(Path("python/lore_eden/git.py"), house_rules) is True

    def test_the_exemption_follows_the_configuration_rather_than_this_repo(self, tmp_path):
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps(
                {
                    "git_subprocess_helper": "app.git.run_git",
                    "git_subprocess_helper_path": "app/git.py",
                }
            ),
            encoding="utf-8",
        )
        house_rules = load_house_rules(tmp_path)
        assert gate._is_exempt(Path("app/git.py"), house_rules) is True
        assert gate._is_exempt(Path("python/lore_eden/git.py"), house_rules) is False

    def test_the_helper_may_fork_the_list(self, repo):
        # It is the source of truth in a repo that configures it, so the literals
        # there are the definition rather than a copy of one.
        repo.write("app/git.py", every_literal())
        repo.write(".lore-eden-gates.json", CONFIG)
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)


# --------------------------------------------------------------------------- #
# AC4 — the justified fork is exempt, matched by its own module filename
# --------------------------------------------------------------------------- #


class TestTheJustifiedForkIsExempt:
    """AC4. The one exemption that is new code."""

    def test_the_sibling_is_exempt_by_filename(self, tmp_path):
        # Matched by `path.name == Path(precommit_git_diff.__file__).name`, which
        # spells no git variable name and no repository-specific path — and,
        # unlike a resolved-parent identity check, is reachable from a gate run
        # out of the real GATES_DIR against files in tmp_path.
        planted = tmp_path / "precommit_git_diff.py"
        planted.write_text(every_literal(), encoding="utf-8")
        assert gate._is_exempt(planted, HouseRules()) is True

    def test_a_tmp_path_copy_of_the_sibling_produces_no_findings(self, repo):
        repo.write("app/precommit_git_diff.py", every_literal())
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_the_same_content_under_another_filename_produces_findings(self, repo):
        repo.write("app/git_env.py", every_literal())
        result = scan(repo)
        assert len(finding_lines(out(result))) == len(PLANTED), out(result)
        assert result.returncode == 1, out(result)

    def test_the_exemption_hides_no_unscrubbed_call(self):
        # Exempting the file gate-wide also removes it from the unscrubbed-call
        # rule, so the exemption is only free while that rule had nothing to say
        # about it. All seven spawns there pass `env=scrubbed_git_env()`; this
        # asserts it independently of the exemption.
        sibling = Path(precommit_git_diff.__file__)
        assert gate.violations_in(sibling, repo=None) == []

    def test_the_real_sibling_would_otherwise_be_a_finding(self):
        # The precondition of the exemption, pinned: `precommit_git_diff.py` does
        # define the eleven as literals, so a silently-broken exemption would
        # show up here as a vacuous pass rather than as nothing at all.
        sibling = Path(precommit_git_diff.__file__)
        assert gate.forked_name_violations_in(sibling, repo=None) != []


# --------------------------------------------------------------------------- #
# AC5 — tests are exempt as a class, through the existing predicate
# --------------------------------------------------------------------------- #


class TestTestModulesAreExemptAsAClass:
    """AC5. One exemption definition serving both rules, not a second copy."""

    def test_a_file_in_a_tests_directory_is_exempt(self, repo):
        repo.write("tests/thing.py", one_literal("GIT_DIR"))
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_a_test_prefixed_file_is_exempt(self, repo):
        repo.write("pkg/test_thing.py", one_literal("GIT_DIR"))
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_the_same_content_in_a_non_test_module_is_a_finding(self, repo):
        repo.write("pkg/thing.py", one_literal("GIT_DIR"))
        result = scan(repo)
        assert len(finding_lines(out(result))) == 1, out(result)
        assert result.returncode == 1, out(result)

    def test_both_rules_read_the_one_predicate(self, tmp_path):
        # Not two exemption lists that happen to agree today.
        assert gate._is_exempt(tmp_path / "tests" / "thing.py", HouseRules()) is True
        assert gate._is_exempt(tmp_path / "pkg" / "test_thing.py", HouseRules()) is True
        assert gate._is_exempt(tmp_path / "pkg" / "thing.py", HouseRules()) is False

    def test_the_reason_for_the_test_exemption_is_written_down(self):
        # lor-shared-groundwork-183's reason, for the literal rule specifically:
        # a test that sets GIT_DIR to prove it gets scrubbed is an assertion
        # about one variable, not a fork of the list, and importing the constant
        # there would make the test restate the implementation.
        doc = gate._is_exempt.__doc__ or ""
        assert "restate" in doc, doc
        assert "lor-shared-groundwork-183" in doc, doc


# --------------------------------------------------------------------------- #
# AC6 — --all-tracked grades every tracked .py whole-file, non-vacuously
# --------------------------------------------------------------------------- #


class TestAllTrackedGradesTheWholeRepository:
    """AC6. The flag exists because the naive form reports a vacuous zero."""

    def test_a_committed_unstaged_file_is_reported_under_the_flag(self, repo):
        repo.write("app/service.py", one_literal("GIT_DIR"))
        repo.commit("plant")
        result = scan_all_tracked(repo)
        assert len(finding_lines(out(result))) == 1, out(result)
        assert result.returncode == 1, out(result)

    def test_the_same_file_is_not_reported_without_the_flag(self, repo):
        # The control, and the reason the flag is needed at all: committed and
        # unstaged means no touched lines, so every rule filters everything out.
        repo.write("app/service.py", one_literal("GIT_DIR"))
        repo.commit("plant")
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_passing_tracked_paths_as_plain_arguments_is_the_vacuous_form(self, repo):
        # Why `--all-tracked` is a flag rather than a calling convention:
        # `GateRun.touched_lines` returns None only when `repo is None`, which
        # never happens from the CLI, so a tracked unstaged file handed over as a
        # positional argument yields the empty set and a zero that means nothing
        # was examined. If this ever starts failing, the flag has become
        # unnecessary — check that before deleting it.
        repo.write("app/service.py", one_literal("GIT_DIR"))
        repo.commit("plant")
        result = repo.gate("py_git_subprocess_check.py", "--repo", str(repo.root), "app/service.py")
        assert finding_lines(out(result)) == [], out(result)

    def test_the_flag_grades_a_file_outside_the_python_source_root(self, repo):
        # AC6(b): `discovered=False`, so `python_files_in_scope` does not confine
        # the list to the repo's detected Python source root. A tracked module
        # somewhere else is still graded.
        repo.write("pyproject.toml", "[project]\nname='x'\n")
        repo.write("tools/helper.py", one_literal("GIT_WORK_TREE"))
        repo.commit("plant")
        result = scan_all_tracked(repo)
        assert len(finding_lines(out(result))) == 1, out(result)

    def test_the_flag_reports_unscrubbed_calls_whole_file_too(self, repo):
        # AC6(c) says "for both rules". The unscrubbed-call rule must also
        # bypass touched lines under the flag, or half the run stays vacuous.
        repo.write("app/git.py", HELPER)
        repo.write(".lore-eden-gates.json", CONFIG)
        repo.write("app/service.py", RAW_CALL)
        repo.commit("plant")
        result = scan_all_tracked(repo)
        assert "unscrubbed" in out(result).lower(), out(result)
        assert result.returncode == 1, out(result)

    def test_the_flag_grades_more_than_one_file(self, repo):
        repo.write("app/a.py", one_literal("GIT_DIR"))
        repo.write("app/b.py", one_literal("GIT_INDEX_FILE"))
        repo.commit("plant")
        text = out(scan_all_tracked(repo))
        assert len(finding_lines(text)) == 2, text

    def test_a_clean_repository_passes_under_the_flag(self, repo):
        repo.write("app/service.py", "VALUE = 1\n")
        repo.commit("clean")
        result = scan_all_tracked(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)


# --------------------------------------------------------------------------- #
# AC7 — the whole-repository run over this repo reports zero and exits 0
# --------------------------------------------------------------------------- #


class TestThisRepositoryIsClean:
    """AC7. The number is zero, and the zero is the point."""

    @pytest.fixture(scope="class")
    def repo_wide(self):
        import subprocess

        from precommit_git_diff import scrubbed_git_env

        proc = subprocess.run(
            [
                sys.executable,
                str(GATES_DIR / "py_git_subprocess_check.py"),
                "--repo",
                str(REPO_ROOT),
                "--all-tracked",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            env=scrubbed_git_env(),
        )
        return proc

    def test_it_reports_no_forked_names(self, repo_wide):
        text = repo_wide.stdout + repo_wide.stderr
        assert finding_lines(text) == [], text

    def test_it_exits_zero(self, repo_wide):
        assert repo_wide.returncode == 0, repo_wide.stdout + repo_wide.stderr

    def test_it_examined_a_non_trivial_number_of_files(self, repo_wide):
        # A zero over nothing read is the shape this library exists to remove.
        # Not pinned to 126: the count moves with the tree, the zero may not.
        text = repo_wide.stdout + repo_wide.stderr
        assert "examined " in text, text
        count = int(text.split("examined ")[1].split(" file(s)")[0])
        assert count > 50, text

    def test_the_capture_shows_the_exemptions(self, repo_wide):
        # AC9(a): the run grades well over a hundred files, so an exempt line
        # gated on `not run.files` would be invisible — and the exemptions AC3
        # and AC4 establish are exactly what a reader needs to see here.
        text = repo_wide.stdout + repo_wide.stderr
        assert "exempt" in text, text

    def test_the_capture_shows_the_clean_verdict(self, repo_wide):
        text = repo_wide.stdout + repo_wide.stderr
        assert "passed" in text, text
        assert RULE_TEXT in text, text


# --------------------------------------------------------------------------- #
# AC8 — the failure message names the fix in one line
# --------------------------------------------------------------------------- #


class TestTheFailureNamesTheFix:
    """AC8. Both entry points, and the incident that is the reason."""

    @pytest.fixture
    def failing(self, repo):
        repo.write("app/service.py", one_literal("GIT_DIR"))
        return out(scan(repo))

    def test_it_names_the_pip_installed_entry_point(self, failing):
        assert "scrubbed_env" in failing, failing

    def test_it_names_the_stdlib_only_entry_point(self, failing):
        assert "scrubbed_git_env" in failing, failing

    def test_it_cites_the_incident(self, failing):
        # Why a short hand-written list is not enough: the GIT_CONFIG_COUNT pair
        # that empties a diff while `--name-only` still lists the file.
        assert "python/lore_eden/git.py:9-26" in failing, failing

    def test_the_fix_is_one_block_not_one_per_finding(self, failing):
        assert failing.count("scrubbed_git_env") == 1, failing


# --------------------------------------------------------------------------- #
# AC9 — the stdout contract
# --------------------------------------------------------------------------- #


class TestTheStdoutContract:
    """AC9. A reader can tell which rule fired, and over what."""

    def test_the_exempt_line_prints_when_other_files_were_graded(self, repo):
        # AC9(a). `if not run.files and exempted:` made this invisible on every
        # run that graded anything at all.
        # `pkg/`, not `app/`: `app` is one of the layout detector's magic root
        # names (`python_source_roots`), so a repo containing `app/` confines a
        # *discovered* scope to `<repo>/app` and `tests/thing.py` is dropped
        # before `_is_exempt` is ever asked about it — the exempt line would be
        # absent for a reason that has nothing to do with AC9(a).
        repo.write("tests/thing.py", one_literal("GIT_DIR"))
        repo.write("pkg/service.py", "VALUE = 1\n")
        text = out(scan(repo))
        assert "exempt" in text, text
        assert "examined 1 file(s)" in text, text

    def test_the_exempt_line_still_prints_when_nothing_was_graded(self, repo):
        repo.write("tests/thing.py", one_literal("GIT_DIR"))
        text = out(scan(repo))
        assert "exempt" in text, text

    def test_the_clean_line_names_what_was_checked_and_the_counts(self, repo):
        # AC9(b). `gate: git-subprocess check passed.` could not tell AC7's zero
        # from silence.
        repo.write("app/service.py", "VALUE = 1\n")
        text = out(scan(repo))
        assert "passed" in text, text
        assert "file(s) examined" in text, text
        assert "0 unscrubbed call(s)" in text, text
        assert f"0 {RULE_TEXT}(s)" in text, text

    def test_the_clean_line_prints_for_an_all_tracked_run_without_repo(self, repo):
        # AC9(b)'s second half: `parse_argv` computes label `pre-commit` whenever
        # `--repo` is absent, and the passed line used to be gated on
        # `label == 'gate'`, so the demonstration run printed nothing.
        repo.write("app/service.py", "VALUE = 1\n")
        repo.commit("clean")
        result = repo.gate("py_git_subprocess_check.py", "--all-tracked")
        text = out(result)
        assert "passed" in text, text
        assert result.returncode == 0, text

    def test_the_scope_line_does_not_call_an_all_tracked_run_staged(self, repo):
        # AC9(d). A whole-repository run announced as a staged one is the
        # misleading-pass shape this library exists to remove.
        repo.write("app/service.py", "VALUE = 1\n")
        repo.commit("clean")
        text = out(scan_all_tracked(repo))
        [examined] = [line for line in text.splitlines() if ": examined " in line]
        assert "staged" not in examined, examined
        assert "tracked" in examined, examined

    @pytest.fixture
    def both_rules(self, repo):
        """One run with both rules firing, for the ordering assertions."""
        repo.write("app/git.py", HELPER)
        repo.write(".lore-eden-gates.json", CONFIG)
        repo.write("app/caller.py", RAW_CALL)
        repo.write("app/names.py", one_literal("GIT_DIR"))
        repo.write("tests/thing.py", one_literal("GIT_WORK_TREE"))
        result = scan(repo)
        return result

    def test_both_rules_report_in_one_run(self, both_rules):
        text = out(both_rules)
        assert "caller.py" in text, text
        assert len(finding_lines(text)) == 1, text
        assert both_rules.returncode == 1, text

    def test_the_blocks_appear_in_the_specified_order(self, both_rules):
        # AC9(c): exempt line, then the unscrubbed verdict and its findings,
        # then the literal rule's verdict and its findings, then the one fix
        # line.
        text = out(both_rules)
        exempt = text.index("exempt")
        unscrubbed = text.lower().index("unscrubbed git subprocess call")
        unscrubbed_finding = text.index("caller.py")
        literal_verdict = text.index(RULE_TEXT)
        literal_finding = text.index("names.py")
        citation = text.index("python/lore_eden/git.py:9-26")
        assert exempt < unscrubbed < unscrubbed_finding, text
        assert unscrubbed_finding < literal_verdict <= literal_finding, text
        assert literal_finding < citation, text

    def test_the_two_blocks_are_not_interleaved(self, both_rules):
        text = out(both_rules)
        literal_verdict = text.index(RULE_TEXT)
        assert "caller.py" not in text[literal_verdict:], text

    def test_each_block_carries_its_own_verdict_line(self, both_rules):
        text = out(both_rules)
        verdicts = [line for line in text.splitlines() if "❌" in line]
        assert len(verdicts) == 2, text
        assert any(RULE_TEXT in line for line in verdicts), text

    def test_the_literal_finding_line_has_the_specified_shape(self, both_rules):
        text = out(both_rules)
        [line] = finding_lines(text)
        # Three leading spaces, then the path the run graded — absolute here,
        # because a discovered scope builds its file list as `repo / relpath`,
        # exactly as the unscrubbed-call block already prints it.
        assert line.startswith("   /"), repr(line)
        assert line.rstrip().endswith(f'app/names.py:3: "GIT_DIR" — {RULE_TEXT}'), repr(line)


# --------------------------------------------------------------------------- #
# AC10 — exit code, over all eight cells
# --------------------------------------------------------------------------- #


#: (helper configured, literal planted, unscrubbed call planted) -> exit code.
#: The literal rule fails the run on its own, because its fix ships in the same
#: directory as the gate. The unscrubbed-call rule keeps its existing
#: report-only behaviour when the repo has named no chokepoint.
EXIT_MATRIX = [
    (True, True, True, 1),
    (True, True, False, 1),
    (True, False, True, 1),
    (True, False, False, 0),
    (False, True, True, 1),
    (False, True, False, 1),
    (False, False, True, 0),
    (False, False, False, 0),
]


class TestTheExitCode:
    """AC10. The new rule's enforcement is independent of the old one's switch."""

    @pytest.mark.parametrize(("configured", "literal", "unscrubbed", "expected"), EXIT_MATRIX)
    def test_every_cell(self, repo, configured, literal, unscrubbed, expected):
        if configured:
            repo.write("app/git.py", HELPER)
            repo.write(".lore-eden-gates.json", CONFIG)
        repo.write(
            "app/service.py",
            (one_literal("GIT_DIR") if literal else '"""Clean."""\n\nVALUE = 1\n')
            + (RAW_CALL if unscrubbed else ""),
        )
        result = scan(repo)
        assert result.returncode == expected, out(result)

    def test_an_unenforced_unscrubbed_call_is_still_reported(self, repo):
        # The cell that would be easiest to break while making the literal rule
        # independent: `_report_without_enforcing` must still print, and must no
        # longer short-circuit `_check`.
        repo.write("app/service.py", one_literal("GIT_DIR") + RAW_CALL)
        text = out(scan(repo))
        assert "no chokepoint to route them through" in text, text
        assert len(finding_lines(text)) == 1, text

    def test_the_literal_rule_fails_an_unconfigured_repository(self, repo):
        repo.write("app/service.py", one_literal("GIT_DIR"))
        result = scan(repo)
        assert result.returncode == 1, out(result)


# --------------------------------------------------------------------------- #
# AC11 — the overlapping checks are reconciled, in writing
# --------------------------------------------------------------------------- #


class TestTheOverlapIsReconciledInWriting:
    """AC11. One written statement of which check is authoritative."""

    def test_the_gate_names_both_per_file_guards_it_does_not_subsume(self):
        # The general rule is a pre-commit hook: diff-scoped, skippable with
        # `--no-verify`, and `--all-tracked` is a flag someone has to pass. The
        # two per-file guards run in pytest on every change. Both statements of
        # that live in docstrings, and this is the gate's half.
        doc = gate.__doc__ or ""
        assert "test_no_git_boundary_variable_name_is_written_as_a_literal_in_the_module" in doc
        assert "test_the_selector_writes_no_git_variable_name_of_its_own" in doc


# =========================================================================== #
# Adversarial suite — the mutants the criteria suite above lets through.
#
# Every case here was built against a working reference implementation of the
# literal rule and then run against a deliberately wrong one. The comment on
# each names the implementation it kills. Where a case pins a boundary the
# criteria did not settle (an f-string first statement; a repository with
# nothing tracked), it says so, because that is a decision the review stage
# should see rather than discover.
#
# The criteria suite plants every literal as `NAME = "GIT_DIR"`, one per line,
# one name per file. The defect does not arrive in that shape: it arrives as a
# tuple of nine, as an `os.environ.pop("GIT_DIR")`, and as a second copy on a
# line nobody touched. Those are the gaps below.
# =========================================================================== #


def module_with(body: str) -> str:
    """A module with a real docstring and ``body`` after it."""
    return f'"""A module."""\n\n{body}'


def tracked(repo, relpath: str, content: str):
    """Write and commit, so the path is tracked and has no touched lines."""
    repo.write(relpath, content)
    repo.commit(f"add {relpath}")


# --------------------------------------------------------------------------- #
# The shape the defect actually arrives in
# --------------------------------------------------------------------------- #


class TestTheShapeTheDefectActuallyTakes:
    """`NAME = "GIT_DIR"` is the one shape the criteria suite plants.

    lor-shared-groundwork-183's four copies were none of them that shape. They
    were module-level tuples, and a membership test over one.
    """

    def test_a_tuple_of_all_nine_reports_all_nine(self):
        # Kills: a rule that walks `ast.Assign` and inspects `node.value` only
        # when it is a `Constant`. That passes every criteria-suite case —
        # `NAME = "GIT_DIR"` is exactly that node — and is blind to the literal
        # fork, which is a tuple. `ast.walk` over `ast.Constant` is the fix, and
        # this is what proves the walk is over constants rather than over
        # assignments.
        lines = ",\n    ".join(repr(name) for name in NAMES)
        source = module_with(f"GIT_VARS = (\n    {lines},\n)\n")
        found = gate.forked_names_in_source(source)
        assert [name for _, name in found] == list(NAMES), found

    def test_each_element_of_the_tuple_carries_its_own_line(self):
        # Kills: a rule that reports the enclosing statement's line for every
        # element. A nine-line tuple reported nine times at line 3 names no
        # line anybody can go to.
        lines = ",\n    ".join(repr(name) for name in NAMES)
        source = module_with(f"GIT_VARS = (\n    {lines},\n)\n")
        found = gate.forked_names_in_source(source)
        # Docstring on 1, blank on 2, `GIT_VARS = (` on 3, first name on 4.
        assert [lineno for lineno, _ in found] == list(range(4, 4 + len(NAMES))), found

    def test_a_membership_test_over_literals_is_a_finding(self):
        # The second shape 183 found: not a stored list at all, but the names
        # written inline at the point of use.
        source = module_with('def f(name):\n    return name in ("GIT_DIR", "GIT_WORK_TREE")\n')
        assert gate.forked_names_in_source(source) == [(4, "GIT_DIR"), (4, "GIT_WORK_TREE")]

    def test_a_dict_key_is_a_finding(self):
        # Kills: a rule that looks at values and not at keys.
        source = module_with('OVERRIDES = {"GIT_DIR": "/tmp"}\n')
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR")]

    def test_a_call_argument_is_a_finding(self):
        # The shape a one-variable fork takes: no list, just the name, passed.
        source = module_with('import os\n\nos.environ.pop("GIT_DIR", None)\n')
        assert gate.forked_names_in_source(source) == [(5, "GIT_DIR")]

    def test_a_keyword_argument_value_is_a_finding(self):
        source = module_with('f(name="GIT_DIR")\n')
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR")]

    def test_the_same_name_twice_is_reported_twice(self):
        # Kills: any implementation that accumulates into a set, or into a dict
        # keyed by name. Both pass every criteria-suite case, because no file
        # there plants a name twice — and both report one finding for a file
        # that forked the list in two places, so fixing the reported one leaves
        # a green gate over the other.
        source = module_with('A = "GIT_DIR"\nB = "GIT_DIR"\n')
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR"), (4, "GIT_DIR")]

    def test_two_names_on_one_line_are_both_reported(self):
        # Kills: a rule keyed by line number rather than by occurrence.
        source = module_with('PAIR = ("GIT_DIR", "GIT_WORK_TREE")\n')
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR"), (3, "GIT_WORK_TREE")]

    def test_findings_come_back_in_line_order(self):
        # Kills: an unsorted `ast.walk` order leaking into the report. `walk` is
        # breadth-first over the tree, not the file, so a name nested inside a
        # function arrives after a later module-level one. A findings block whose
        # line numbers jump around reads as two separate problems.
        source = module_with(
            'def f():\n    return "GIT_WORK_TREE"\n\n\nTOP = "GIT_DIR"\n'
        )
        found = gate.forked_names_in_source(source)
        assert [lineno for lineno, _ in found] == sorted(lineno for lineno, _ in found), found
        assert found == [(4, "GIT_WORK_TREE"), (7, "GIT_DIR")], found

    def test_implicit_concatenation_does_not_hide_the_name(self):
        # Adjacent string literals are one `Constant` after parsing, so this is
        # the name, spelled to look like it is not. Pinned so nobody "fixes" the
        # rule by matching source text instead of the parsed value.
        assert gate.forked_names_in_source('X = "GIT_" "DIR"\n') == [(1, "GIT_DIR")]


# --------------------------------------------------------------------------- #
# Non-string constants: the crash the criteria suite nearly misses
# --------------------------------------------------------------------------- #


class TestNonStringConstants:
    """`ast.Constant` holds bytes, ints, booleans and `None` too."""

    def test_a_bytes_literal_with_a_prefixed_name_does_not_crash(self):
        # The one that matters. `b"GIT_CONFIG_KEY_0".startswith(("GIT_CONFIG_KEY_",))`
        # raises TypeError — bytes cannot be tested against str prefixes — so a
        # rule that walks `ast.Constant` without an `isinstance(value, str)`
        # guard takes the whole run down on any module containing a bytes
        # literal. The criteria suite has no bytes anywhere, and the exact-name
        # arm (`value in NAMES`) is False for bytes without raising, so the
        # cheap half of the check hides the expensive half.
        assert gate.forked_names_in_source('X = b"GIT_CONFIG_KEY_0"\n') == []

    def test_a_bytes_literal_of_an_exact_name_is_not_a_finding(self):
        assert gate.forked_names_in_source('X = b"GIT_DIR"\n') == []

    @pytest.mark.parametrize(
        "literal", ["1", "0", "-1", "1.5", "None", "True", "False", "...", "1j", "2**64"]
    )
    def test_other_constant_types_are_ignored(self, literal):
        # `True.startswith` and `(1).startswith` are AttributeError, by the same
        # missing guard. `VALUE = 1` appears once in the criteria suite, through
        # a subprocess, where the traceback would surface as a bare non-zero
        # exit; here it names the type.
        assert gate.forked_names_in_source(f"X = {literal}\n") == []

    def test_a_module_of_only_non_string_constants_passes_a_real_run(self, repo):
        repo.write("pkg/values.py", module_with("A = 1\nB = True\nC = None\nD = b'x'\n"))
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)


# --------------------------------------------------------------------------- #
# The docstring exemption is positional, and covers all four holders
# --------------------------------------------------------------------------- #


class TestTheDocstringExemptionIsPositional:
    """AC1 names four holder types. The criteria suite exercises two."""

    def test_a_docstring_equal_to_a_name_does_not_exempt_the_assignment_below_it(self):
        # Kills: exempting by *value* — "this string is also some docstring, so
        # skip every occurrence of it". The criteria suite tests a docstring
        # equal to a name (clean) and an assignment of a name (a finding) in
        # separate modules, so a value-keyed exemption passes both and then
        # silences the real fork in any module that happens to document it.
        source = '"""GIT_DIR"""\n\nX = "GIT_DIR"\n'
        assert gate.forked_names_in_source(source) == [(3, "GIT_DIR")]

    def test_a_class_docstring_is_exempt(self):
        # Kills: a holder tuple missing `ast.ClassDef`. The criteria suite
        # covers `Module` and `FunctionDef` only.
        assert gate.forked_names_in_source('class C:\n    """GIT_DIR"""\n') == []

    def test_an_async_function_docstring_is_exempt(self):
        # Kills: a holder tuple missing `ast.AsyncFunctionDef`, which is the
        # easiest of the four to drop and the one the criteria suite never asks
        # about.
        assert gate.forked_names_in_source('async def f():\n    """GIT_DIR"""\n') == []

    def test_a_method_docstring_is_exempt(self):
        source = 'class C:\n    """Doc."""\n\n    def m(self):\n        """GIT_DIR"""\n'
        assert gate.forked_names_in_source(source) == []

    def test_a_nested_function_docstring_is_exempt(self):
        # Kills: collecting docstrings from the module body only, rather than
        # from every holder `ast.walk` reaches.
        source = 'def outer():\n    """Doc."""\n\n    def inner():\n        """GIT_DIR"""\n'
        assert gate.forked_names_in_source(source) == []

    def test_a_second_string_in_a_class_body_is_a_finding(self):
        source = 'class C:\n    """Doc."""\n\n    "GIT_DIR"\n'
        assert gate.forked_names_in_source(source) == [(4, "GIT_DIR")]

    def test_a_second_string_in_a_function_body_is_a_finding(self):
        source = 'def f():\n    """Doc."""\n\n    "GIT_DIR"\n'
        assert gate.forked_names_in_source(source) == [(4, "GIT_DIR")]

    @pytest.mark.parametrize(
        ("header", "lineno"),
        [
            ("if True:", 2),
            ("for _ in ():", 2),
            ("while False:", 2),
            ("with open('x'):", 2),
            ("try:", 2),
        ],
    )
    def test_a_string_first_in_a_non_holder_block_is_a_finding(self, header, lineno):
        # Kills: "exempt the first statement of any body". That is the cheap
        # spelling of the docstring rule — no holder check at all — and it
        # passes every criteria-suite case, because every exempt docstring there
        # happens to be the first statement of a holder. Python assigns no
        # meaning to a string here, so neither may the exemption: a fork wrapped
        # in `if TYPE_CHECKING:` would otherwise be invisible.
        suffix = "\nexcept Exception:\n    pass\n" if header == "try:" else "\n"
        source = f'{header}\n    "GIT_DIR"{suffix}'
        assert gate.forked_names_in_source(source) == [(lineno, "GIT_DIR")]

    def test_an_fstring_first_statement_is_not_a_docstring(self):
        # A boundary the criteria did not settle, decided here the way Python
        # decides it: `f"""..."""` as the first statement is a `JoinedStr`, not a
        # string constant, and `C.__doc__` is None. So it is not a docstring and
        # its fragments are not exempt. Recorded as a checkpoint for the review
        # stage rather than left to whichever branch the implementation happened
        # to take.
        assert gate.forked_names_in_source('f"""GIT_DIR"""\n') == [(1, "GIT_DIR")]

    def test_a_comment_is_never_a_finding(self):
        # AC1 asks for this to be stated rather than left to the reader. `ast`
        # discards comments, so there is no node to match and no code to write —
        # this is the assertion that the free exemption is real rather than
        # assumed.
        source = module_with('# GIT_DIR\n# "GIT_DIR"\nX = 1\n')
        assert gate.forked_names_in_source(source) == []


# --------------------------------------------------------------------------- #
# Exact-or-prefix: both arms, in both directions
# --------------------------------------------------------------------------- #


class TestTheMatchIsNotInverted:
    """AC2 rules out containment. It does not rule out matching backwards."""

    def test_the_empty_string_is_not_a_finding(self):
        # Kills: `prefix.startswith(value)` — the prefix arm written with its
        # arguments the wrong way round. Every criteria-suite case passes under
        # the inversion, because `"GIT_CONFIG_KEY_0"` and `"GIT_CONFIG_KEY_"`
        # both still match something. The empty string matches *every* prefix
        # under the inversion, so every module with an `""` in it — which is
        # most of them — becomes a finding.
        assert gate.forked_names_in_source('X = ""\n') == []

    @pytest.mark.parametrize("fragment", ["GIT", "GIT_", "GIT_D", "GIT_CONFIG", "GIT_CONFIG_KEY"])
    def test_a_prefix_of_a_name_is_not_a_finding(self, fragment):
        # Kills the same inversion on the exact arm (`name.startswith(value)`),
        # and kills a prefix arm that compares only the first few characters.
        assert gate.forked_names_in_source(f"X = {fragment!r}\n") == []

    @pytest.mark.parametrize("name", ["git_dir", "Git_Dir", "gIt_DiR"])
    def test_a_case_variant_is_not_a_finding(self, name):
        # Kills: a casefolded comparison. Environment variable names are
        # case-sensitive on every platform git runs hooks on, so `"git_dir"` is
        # not this variable and flagging it is a false positive in a gate whose
        # whole argument is that it has none.
        assert gate.forked_names_in_source(f"X = {name!r}\n") == []

    @pytest.mark.parametrize("value", [" GIT_DIR", "GIT_DIR ", "GIT_DIR\n", "\tGIT_DIR"])
    def test_a_padded_name_is_not_a_finding(self, value):
        # Kills: a rule that strips before comparing. A padded name is not a
        # name git reads, and stripping is how a prose fragment that ends in a
        # newline becomes a finding.
        assert gate.forked_names_in_source(f"X = {value!r}\n") == []

    def test_a_name_with_an_equals_sign_is_not_a_finding(self):
        assert gate.forked_names_in_source('X = "GIT_DIR=/tmp"\n') == []

    def test_the_rule_reads_every_one_of_the_nine(self):
        # Kills: a rule that imports the tuple and then slices, iterates
        # partially, or compares against `NAMES[0]`. One name per file, through
        # the real entry point, asserting the name that came back.
        for name in NAMES:
            assert gate.forked_names_in_source(f"X = {name!r}\n") == [(1, name)], name


# --------------------------------------------------------------------------- #
# Exemption boundaries: the near misses
# --------------------------------------------------------------------------- #


class TestTheExemptionsDoNotOverreach:
    """An exemption matched too loosely is a hole shaped like a fix."""

    def test_a_filename_merely_ending_in_the_siblings_name_is_not_exempt(self, tmp_path):
        # Kills: `path.name.endswith(...)` and `... in path.name`, both of which
        # pass AC4's two tests (`precommit_git_diff.py` exempt, `git_env.py`
        # not) and then exempt any file somebody names after it.
        assert gate._is_exempt(tmp_path / "my_precommit_git_diff.py", HouseRules()) is False
        assert gate._is_exempt(tmp_path / "precommit_git_diff_backup.py", HouseRules()) is False

    def test_the_siblings_name_in_another_case_is_not_exempt(self, tmp_path):
        # macOS is case-insensitive, so `Precommit_Git_Diff.py` and the sibling
        # are the same file to the filesystem and different strings to `==`.
        # Pinned on the string, which is what the rule compares.
        assert gate._is_exempt(tmp_path / "Precommit_Git_Diff.py", HouseRules()) is False

    def test_a_near_miss_filename_is_a_finding_in_a_real_run(self, repo):
        repo.write("pkg/my_precommit_git_diff.py", one_literal("GIT_DIR"))
        result = scan(repo)
        assert len(finding_lines(out(result))) == 1, out(result)
        assert result.returncode == 1, out(result)

    def test_the_configured_helper_matches_whole_path_components(self, tmp_path):
        # Kills: `str(path).endswith(helper)`. With the helper at `app/git.py`
        # that wrongly exempts `myapp/git.py` — a different package, one
        # character away — and it passes AC3's two tests, which only ever ask
        # about `app/git.py` and `python/lore_eden/git.py`.
        (tmp_path / ".lore-eden-gates.json").write_text(CONFIG, encoding="utf-8")
        house_rules = load_house_rules(tmp_path)
        assert gate._is_exempt(Path("app/git.py"), house_rules) is True
        assert gate._is_exempt(Path("myapp/git.py"), house_rules) is False
        assert gate._is_exempt(Path("app/git.py.bak.py"), house_rules) is False

    def test_a_deeper_path_ending_in_the_helper_is_exempt(self, tmp_path):
        # The other direction, pinned because the suffix match is deliberate:
        # the gate is handed absolute paths, so the helper configured as
        # `app/git.py` has to match `/tmp/x/app/git.py`. Without this the
        # component-wise assertion above could be "fixed" into an equality that
        # exempts nothing a real run ever sees.
        (tmp_path / ".lore-eden-gates.json").write_text(CONFIG, encoding="utf-8")
        house_rules = load_house_rules(tmp_path)
        assert gate._is_exempt(tmp_path / "app" / "git.py", house_rules) is True

    def test_a_module_named_tests_py_is_not_exempt(self, tmp_path):
        # Kills: `"tests" in str(path)`. `pkg/tests.py` is a module, not a test
        # directory, and `"tests" in path.parts` is correctly False for it.
        assert gate._is_exempt(tmp_path / "pkg" / "tests.py", HouseRules()) is False

    def test_a_directory_whose_name_starts_with_test_is_not_exempt(self, tmp_path):
        # Kills: `"test" in str(path)` and `any(p.startswith("test") for p in parts)`.
        # `testdata/` is fixtures, and `testing/` is a shipped package in this
        # very repository (`lore_eden.testing`) — exempting either would hand
        # the rule a blind spot in production code.
        assert gate._is_exempt(tmp_path / "testdata" / "thing.py", HouseRules()) is False
        assert gate._is_exempt(tmp_path / "testing" / "thing.py", HouseRules()) is False

    def test_a_module_merely_starting_with_test_without_the_underscore_is_not_exempt(
        self, tmp_path
    ):
        # The predicate is `startswith("test_")`. `tests.py` above and
        # `testbed.py` here are the two near misses either side of it.
        assert gate._is_exempt(tmp_path / "pkg" / "testbed.py", HouseRules()) is False

    def test_an_unconfigured_repo_exempts_nothing_by_path(self, tmp_path):
        # `HouseRules()` has no helper path. Kills: a `parts[-0:]` slice, which
        # is `parts` whole and compares against an empty tuple — reached if the
        # `if not helper` guard is dropped while restructuring.
        assert gate._is_exempt(tmp_path / "pkg" / "thing.py", HouseRules()) is False
        assert gate._is_exempt(Path("git.py"), HouseRules()) is False


# --------------------------------------------------------------------------- #
# Diff scoping: "don't make it worse", which the criteria suite never exercises
# --------------------------------------------------------------------------- #


class TestTheLiteralRuleIsDiffScoped:
    """The ticket's Out of scope makes this a decision, so it needs a test.

    "Making the literal rule whole-file by default — it stays diff-scoped like
    every other rule in this library." Nothing above asserts it: every planted
    literal in the criteria suite is in an untracked file, which counts as
    touched in its entirety, so the touched-line filter is never consulted for
    the new rule at all.
    """

    def test_a_pre_existing_literal_on_an_untouched_line_is_not_reported(self, repo):
        # Kills: a literal rule that ignores `run.touched_lines`. AC6's control
        # (`test_the_same_file_is_not_reported_without_the_flag`) already kills
        # the blunt form of that mutant, so this is not the first assertion of
        # the contract — it is the one that states it as the contract, on a file
        # the change *does* touch, rather than as a side effect of the flag's
        # control case. The implementation it rules out is the plausible middle:
        # consulting touched lines for the unscrubbed rule and not for the new
        # one, which is the outage the ticket's Out of scope rules out by name.
        tracked(repo, "pkg/legacy.py", one_literal("GIT_DIR"))
        repo.write("pkg/legacy.py", one_literal("GIT_DIR") + "\nOTHER = 1\n")
        result = scan(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_adding_the_literal_line_is_reported(self, repo):
        # The control for the test above: same file, same rule, the literal now
        # on a line this change added. Without this pair, "diff-scoped" and
        # "broken" are the same observation.
        tracked(repo, "pkg/legacy.py", module_with("OTHER = 1\n"))
        repo.write("pkg/legacy.py", module_with('OTHER = 1\nNAME = "GIT_DIR"\n'))
        result = scan(repo)
        assert len(finding_lines(out(result))) == 1, out(result)
        assert result.returncode == 1, out(result)

    def test_the_flag_reports_the_pre_existing_copy_the_diff_scope_let_pass(self, repo):
        # The two halves in one place: the same untouched literal that the
        # diff-scoped run correctly ignores is what `--all-tracked` exists to
        # find. A flag that reported the same set as the default run would be
        # the vacuous zero AC6 is about.
        tracked(repo, "pkg/legacy.py", one_literal("GIT_DIR"))
        assert finding_lines(out(scan(repo))) == []
        assert len(finding_lines(out(scan_all_tracked(repo)))) == 1


# --------------------------------------------------------------------------- #
# --all-tracked: what it means when the index is not what you assumed
# --------------------------------------------------------------------------- #


class TestAllTrackedEdges:
    """The flag reads the index. The index has shapes the happy path has not."""

    def test_an_untracked_file_is_not_reported_under_the_flag(self, repo):
        # The flag's meaning, pinned. Kills the subtle one: taking the candidate
        # list from `git ls-files` and handing it to `resolve_gate_scope` as
        # `explicit_files` makes `discovered = not candidates`, so a repository
        # with no tracked `.py` at all silently falls back to a *diff*-scoped
        # run — which then grades untracked files whole-file while the scope
        # line claims to have read the index. A whole-repository audit that
        # reports a file the repository does not contain is the same
        # misleading-pass shape upside down.
        repo.write("pkg/names.py", one_literal("GIT_DIR"))
        result = scan_all_tracked(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_the_flag_grades_nothing_in_a_repository_with_no_tracked_python(self, repo):
        # Same mechanism, stated as a count rather than as a verdict, so a
        # future reader can see which of the two numbers moved.
        repo.write("pkg/names.py", one_literal("GIT_DIR"))
        text = out(scan_all_tracked(repo))
        assert "examined 0 file(s)" in text, text

    def test_an_empty_index_does_not_turn_the_flag_into_a_diff_scoped_run(self, repo):
        # The mutant the test above only half kills, found by running it: the
        # candidate list goes to `resolve_gate_scope` as `explicit_files`, and
        # that function computes `discovered = not candidates and repo is not
        # None`. With nothing tracked the list is empty, `discovered` flips back
        # to True, and the run quietly becomes the diff-scoped one — grading an
        # *untracked* file whole-file, and printing "worktree and branch changes
        # since main" as its scope while the caller asked for the index. Both
        # halves are asserted, because either alone is survivable: the finding
        # count says it read the wrong set, the scope line says it told the
        # reader the wrong thing.
        (repo.root / ".gitkeep").unlink()
        repo.commit("empty the index")
        repo.write("pkg/names.py", one_literal("GIT_DIR"))
        result = repo.gate(
            "py_git_subprocess_check.py",
            "--repo",
            str(repo.root),
            "--scope",
            "worktree",
            "--all-tracked",
        )
        text = out(result)
        [examined] = [line for line in text.splitlines() if ": examined " in line]
        assert "tracked" in examined, examined
        assert finding_lines(text) == [], text
        assert result.returncode == 0, text

    def test_a_tracked_non_python_file_is_not_graded(self, repo):
        # `git ls-files` returns every path, not just `.py`. Kills a flag that
        # hands the raw list to the reader instead of through
        # `python_files_in_scope`: `notes.txt` is not parseable Python, so the
        # run would die on it rather than skip it.
        tracked(repo, "notes.txt", 'GIT_DIR = "GIT_DIR"\n')
        tracked(repo, "pkg/clean.py", module_with("VALUE = 1\n"))
        result = scan_all_tracked(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert "examined 1 file(s)" in out(result), out(result)
        assert result.returncode == 0, out(result)

    def test_a_tracked_file_the_run_cannot_parse_is_not_reported_clean(self, repo):
        # The whole-repository run reads 126 files in this repository. One of
        # them failing to parse must not be the quiet difference between "clean"
        # and "unread" — which is the one failure this library exists to remove,
        # and which no case above can see, because the criteria suite plants no
        # unparseable file anywhere.
        tracked(repo, "pkg/broken.py", "def f(:\n    pass\n")
        result = scan_all_tracked(repo)
        text = out(result)
        assert result.returncode == 1, text
        assert "broken.py" in text, text
        assert "passed" not in text, text

    def test_the_literal_rule_raises_rather_than_returning_clean_on_bad_syntax(self, tmp_path):
        # Kills: `except SyntaxError: return []` inside the new rule — the
        # shortest way to make the run above green, and a file reported clean
        # that was never parsed. The unscrubbed-call rule already raises
        # `UnexaminableFileError` here; the new rule must agree.
        broken = tmp_path / "broken.py"
        broken.write_text("def f(:\n    pass\n", encoding="utf-8")
        with pytest.raises(precommit_git_diff.UnexaminableFileError):
            gate.forked_name_violations_in(broken, repo=None)

    def test_a_tracked_file_missing_from_the_worktree_is_not_reported_clean(self, repo):
        # The index and the worktree disagree, which is the state a half-applied
        # patch or an interrupted rebase leaves behind. `git ls-files` still
        # names the file; opening it fails. Kills a flag that wraps the read in
        # a `try`/`continue` and counts the file as examined.
        tracked(repo, "pkg/gone.py", module_with("VALUE = 1\n"))
        (repo.root / "pkg" / "gone.py").unlink()
        result = scan_all_tracked(repo)
        text = out(result)
        assert result.returncode == 1, text
        assert "passed" not in text, text

    def test_an_empty_tracked_module_is_clean(self, repo):
        tracked(repo, "pkg/empty.py", "")
        result = scan_all_tracked(repo)
        assert result.returncode == 0, out(result)
        assert "examined 1 file(s)" in out(result), out(result)

    def test_a_module_that_is_only_a_docstring_is_clean(self, repo):
        tracked(repo, "pkg/doc.py", '"""GIT_DIR, GIT_WORK_TREE."""\n')
        result = scan_all_tracked(repo)
        assert finding_lines(out(result)) == [], out(result)
        assert result.returncode == 0, out(result)

    def test_the_flag_does_not_leak_into_a_run_without_it(self, repo):
        # The scope-line override AC9(d) asks for must be conditional. Kills: a
        # description that says "tracked" on every run, which would make every
        # pre-commit hook in every adopting repo misreport its own scope.
        tracked(repo, "pkg/clean.py", module_with("VALUE = 1\n"))
        repo.write("pkg/clean.py", module_with("VALUE = 2\n"))
        [examined] = [line for line in out(scan(repo)).splitlines() if ": examined " in line]
        assert "tracked" not in examined, examined

    def test_a_staged_file_list_run_is_not_announced_as_tracked(self, repo):
        # Found by mutation, not by reading: making the scope description say
        # "tracked" unconditionally survives every other case in this file. The
        # override only reaches the `else` branch of `resolve_gate_scope` — the
        # one taken when the caller passed an explicit file list — and every
        # other run here either passes `--all-tracked` or passes no files at
        # all, so the mutant is inert for all of them. The run it is *not* inert
        # for is the only one that happens in production: lefthook, handing the
        # gate its staged paths. A pre-commit hook that announces itself as a
        # whole-repository audit is AC9(d)'s defect with the two scopes swapped.
        repo.write("pkg/clean.py", module_with("VALUE = 1\n"))
        repo.stage("pkg/clean.py")
        result = repo.gate("py_git_subprocess_check.py", "pkg/clean.py")
        text = out(result)
        [examined] = [line for line in text.splitlines() if ": examined " in line]
        assert "examined 1 file(s)" in examined, examined
        assert "tracked" not in examined, examined
        assert result.returncode == 0, text

    def test_the_flag_wins_over_an_explicitly_requested_scope_in_the_scope_line(self, repo):
        # AC9(d) names `staged` because that is the default label. A run given
        # `--all-tracked --scope worktree` reads the whole index just the same,
        # and announcing it as worktree changes is the same lie one word over.
        tracked(repo, "pkg/clean.py", module_with("VALUE = 1\n"))
        result = repo.gate(
            "py_git_subprocess_check.py",
            "--repo",
            str(repo.root),
            "--scope",
            "worktree",
            "--all-tracked",
        )
        text = out(result)
        [examined] = [line for line in text.splitlines() if ": examined " in line]
        assert "tracked" in examined, examined
        assert "worktree changes" not in examined, examined

    def test_the_flag_is_not_mistaken_for_a_file_argument(self, repo):
        # `parse_argv` collects any argument ending in `.py` as a file. Kills a
        # flag spelled `--all-tracked.py`, and the inverse mutant where an
        # unrecognised `--all-tracked` falls through to the file collector and
        # the run grades nothing while exiting 0.
        tracked(repo, "pkg/names.py", one_literal("GIT_DIR"))
        invocation = gate.parse_argv(["--repo", str(repo.root), "--all-tracked"])
        assert invocation.files == []
        assert invocation.all_tracked is True

    def test_the_flag_defaults_off(self):
        assert gate.parse_argv([]).all_tracked is False

    def test_two_identical_runs_print_identical_output(self, repo):
        # Determinism, over the one surface where it is at risk: the order
        # `git ls-files` yields and the order findings are collected in. A gate
        # whose report moves between runs cannot be diffed in CI.
        tracked(repo, "pkg/a.py", one_literal("GIT_DIR"))
        tracked(repo, "pkg/b.py", one_literal("GIT_WORK_TREE"))
        first, second = scan_all_tracked(repo), scan_all_tracked(repo)
        assert out(first) == out(second)
        assert first.returncode == second.returncode == 1


# --------------------------------------------------------------------------- #
# The counts in the stdout contract have to be the counts
# --------------------------------------------------------------------------- #


class TestTheCountsAreTheCounts:
    """AC7's zero is only worth anything beside a number that is right."""

    def test_the_exempt_count_counts_each_file_once(self, repo):
        # Kills: building the exempt list inside a selector that the
        # restructured `_check` calls twice — once per rule — which doubles the
        # count. The criteria suite asserts only that the word "exempt" appears.
        tracked(repo, "tests/one.py", one_literal("GIT_DIR"))
        tracked(repo, "pkg/test_two.py", one_literal("GIT_DIR"))
        tracked(repo, "pkg/graded.py", module_with("VALUE = 1\n"))
        text = out(scan_all_tracked(repo))
        assert "2 file(s) exempt" in text, text
        assert "examined 1 file(s)" in text, text

    def test_the_clean_line_counts_the_files_it_graded(self, repo):
        # Kills: a hardcoded count, and a count taken before the exempt filter.
        tracked(repo, "tests/one.py", one_literal("GIT_DIR"))
        tracked(repo, "pkg/a.py", module_with("VALUE = 1\n"))
        tracked(repo, "pkg/b.py", module_with("VALUE = 2\n"))
        text = out(scan_all_tracked(repo))
        assert "2 file(s) examined" in text, text

    def test_the_verdict_counts_the_findings(self, repo):
        # Kills: a verdict line whose number is the file count, or 1.
        repo.write("pkg/names.py", every_literal())
        text = out(scan(repo))
        assert len(finding_lines(text)) == len(PLANTED), text
        assert f"{len(PLANTED)} {RULE_TEXT}" in text, text

    def test_the_fix_block_prints_once_however_many_findings(self, repo):
        # Kills: printing the remediation inside the findings loop. AC8 asserts
        # this for a single finding, where one and one-per-finding are the same
        # number.
        repo.write("pkg/names.py", every_literal())
        text = out(scan(repo))
        assert len(finding_lines(text)) == 11, text
        assert text.count("python/lore_eden/git.py:9-26") == 1, text
        assert text.count("scrubbed_git_env") == 1, text

    def test_nothing_is_silently_capped(self, repo):
        # Stress, and the reason for it: a report that truncates reads as a
        # complete one. 200 copies, every one named.
        body = "\n".join(f'NAME_{index} = "GIT_DIR"' for index in range(200))
        repo.write("pkg/names.py", module_with(body + "\n"))
        text = out(scan(repo))
        assert len(finding_lines(text)) == 200, text


# --------------------------------------------------------------------------- #
# The two rules, side by side, in the cells the matrix reaches past
# --------------------------------------------------------------------------- #


class TestTheTwoRulesTogether:
    """AC10's matrix asserts eight exit codes. It asserts no output."""

    @pytest.fixture
    def unenforced_both(self, repo):
        """Both rules firing in a repository that has named no chokepoint."""
        repo.write("pkg/caller.py", RAW_CALL)
        repo.write("pkg/names.py", one_literal("GIT_DIR"))
        return out(scan(repo))

    def test_the_unenforced_block_still_prints_and_still_precedes(self, unenforced_both):
        # Kills: restructuring `_check` so the literal rule runs first, or so
        # `_report_without_enforcing` is skipped once the run is going to exit 1
        # anyway. Both leave the exit-code matrix green.
        text = unenforced_both
        assert "no chokepoint to route them through" in text, text
        assert text.index("caller.py") < text.index(RULE_TEXT), text

    def test_the_unenforced_block_does_not_borrow_the_literal_rules_verdict(
        self, unenforced_both
    ):
        # One ❌ line, not two: the unscrubbed rule is reporting, not failing.
        text = unenforced_both
        verdicts = [line for line in text.splitlines() if "\u274c" in line]
        assert len(verdicts) == 1, text
        assert RULE_TEXT in verdicts[0], text

    def test_an_unscrubbed_only_run_prints_no_literal_verdict(self, repo):
        # Kills: a literal verdict line printed unconditionally, which would put
        # "0 forked git variable name(s)" under an ❌ on every unrelated failure.
        repo.write("pkg/caller.py", RAW_CALL)
        text = out(scan(repo))
        assert finding_lines(text) == [], text
        assert f"{RULE_TEXT}(s) written" not in text, text

    def test_a_literal_only_run_prints_no_unscrubbed_verdict(self, repo):
        repo.write("pkg/names.py", one_literal("GIT_DIR"))
        text = out(scan(repo))
        assert "unscrubbed" not in text.lower(), text

    def test_the_enforced_run_fails_on_the_literal_rule_alone(self, repo):
        # The configured half of AC10's independence claim, with the output
        # checked rather than only the code: a repo that *has* a chokepoint and
        # no unscrubbed calls still fails on a fork.
        repo.write("app/git.py", HELPER)
        repo.write(".lore-eden-gates.json", CONFIG)
        repo.write("app/names.py", one_literal("GIT_DIR"))
        result = scan(repo)
        text = out(result)
        assert result.returncode == 1, text
        assert "unscrubbed" not in text.lower(), text
        assert len(finding_lines(text)) == 1, text

    def test_both_rules_can_fire_on_one_line(self, repo):
        # Order dependency inside a single file: the two rules walk the same
        # tree, and a shared mutable accumulator would report one of them twice
        # or drop one.
        repo.write("app/git.py", HELPER)
        repo.write(".lore-eden-gates.json", CONFIG)
        repo.write(
            "app/both.py",
            'import subprocess\n\nsubprocess.run(["git", "config", "GIT_DIR"])\n',
        )
        text = out(scan(repo))
        assert len(finding_lines(text)) == 1, text
        assert ":3:" in text, text
        assert text.count("both.py:3") == 2, text
