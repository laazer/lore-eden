"""The classifier is fail-closed by declaration, not by luck.

AC7 and R6. It maps a change set to a profile and selects `full`, with a
printed reason, on each of: a mixed change set, a path it does not recognise, a
missing comparison base, and an empty change set.

It is advisory. It prints the profile it chose and why, and a caller passes
that to `run`; nothing in this ticket makes CI self-select — the workflow takes
`profile` as an input, and wiring the classifier into it would widen the blast
radius of a change that is already repo-wide.

It does not write a second missing-comparison-base predicate.
`precommit_git_diff` already answers that question with `GitScopeError` and
`ResolvedScope.degraded`, and two answers to one question is how `worktree`
came to mean two different things.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from classify_changes import classify, classify_scope
from conftest import Repo, run_git
from precommit_git_diff import scrubbed_git_env
from repo_paths import GATES_ROOT, PACKAGE_DIR

CLI = PACKAGE_DIR / "cli.py"


class TestTheThreeFailClosedCasesACSevenNames:
    def test_a_mixed_change_set_selects_full(self):
        """Two narrow profiles both apply, so neither is the honest answer: a
        `py` pass over a change that also touched `.ts` would be read as the
        whole change having been graded."""
        chosen = classify(["app/thing.py", "client/widget.tsx"])
        assert chosen.profile == "full"

    def test_a_path_it_does_not_recognise_selects_full(self):
        """`.md` is in this repo's `ungated_globs` by declaration, but a
        classifier that treated "no gate grades this" as "nothing to run" would
        pick a cheap profile over a change nobody can account for."""
        chosen = classify(["docs/design.md"])
        assert chosen.profile == "full"

    def test_a_missing_comparison_base_selects_full(self, repo: Repo):
        chosen = classify_scope(repo.root, diff_scope="branch", base_ref="no-such-ref")
        assert chosen.profile == "full"

    def test_an_empty_change_set_selects_full(self):
        """The fourth case. A run with nothing to compare is not a run with
        nothing wrong."""
        assert classify([]).profile == "full"

    @pytest.mark.parametrize(
        "paths",
        [
            pytest.param(["app/thing.py", "client/widget.tsx"], id="mixed"),
            pytest.param(["docs/design.md"], id="unrecognised"),
            pytest.param([], id="empty"),
        ],
    )
    def test_each_one_states_its_reason(self, paths):
        """Fail-closed silently is still fail-closed, but a consumer reading
        "full" with no reason cannot tell a deliberate widening from a
        classifier that only ever says full."""
        chosen = classify(paths)
        assert chosen.reason.strip()
        assert chosen.fail_closed is True

    def test_the_missing_base_reason_names_the_ref(self, repo: Repo):
        chosen = classify_scope(repo.root, diff_scope="branch", base_ref="no-such-ref")
        assert "no-such-ref" in chosen.reason


class TestWhenItCanAnswerNarrowly:
    """The positive control. Without it, "full every time" would pass every
    test above, and a classifier that can only say full is not a classifier."""

    @pytest.mark.parametrize(
        ("paths", "expected"),
        [
            (["app/thing.py", "lib/other.py"], "py"),
            (["client/widget.tsx", "client/hook.ts"], "ts"),
            (["ui/theme.css"], "css"),
            (["scripts/deploy.sh"], "sh"),
            (["config/settings.json", "ci/pipeline.yml"], "data"),
        ],
    )
    def test_a_single_language_change_set_selects_that_language(self, paths, expected):
        chosen = classify(paths)
        assert chosen.profile == expected
        assert chosen.fail_closed is False

    def test_root_level_and_nested_files_classify_the_same(self):
        """The depth trap again, here rather than in the runner: a classifier
        matching on a path pattern instead of a suffix answers differently for
        `foo.py` and `a/b/foo.py`."""
        assert classify(["foo.py"]).profile == classify(["a/b/foo.py"]).profile == "py"


class TestItConsumesTheExistingScopeResolver:
    def test_a_resolvable_scope_classifies_from_the_resolved_paths(self, repo: Repo):
        repo.write("thing.py", "value = 1\n")
        repo.stage("thing.py")
        assert classify_scope(repo.root, diff_scope="staged").profile == "py"

    def test_a_degraded_scope_is_treated_as_a_missing_base(self, tmp_path):
        """`ResolvedScope.degraded` already means "the branch's commits went
        unread". A classifier that read only the paths it got back would pick a
        narrow profile over a change it never saw."""
        root = tmp_path / "orphan"
        root.mkdir()
        run_git(["init", "-q", "-b", "feature"], root)
        (root / "thing.py").write_text("value = 1\n", encoding="utf-8")
        run_git(["add", "-A"], root)
        run_git(["commit", "-m", "only"], root)

        chosen = classify_scope(root, diff_scope="worktree", base_ref="no-such-ref")
        assert chosen.profile == "full"


class TestItIsReachableFromTheCommandLine:
    def _classify(self, repo: Repo, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), "classify", "--repo", str(repo.root), *args],
            capture_output=True,
            text=True,
            check=False,
            cwd=GATES_ROOT,
            env=scrubbed_git_env(),
        )

    def test_it_prints_the_profile_it_chose(self, repo: Repo):
        repo.write("thing.py", "value = 1\n")
        repo.stage("thing.py")
        result = self._classify(repo, "--scope", "staged")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "py" in result.stdout

    def test_it_prints_why(self, repo: Repo):
        repo.write("notes.md", "hello\n")
        repo.stage("notes.md")
        result = self._classify(repo, "--scope", "staged")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "full" in result.stdout
        assert result.stdout.strip().count("\n") >= 1 or "—" in result.stdout

    def test_it_runs_no_gate(self, repo: Repo):
        """Advisory: it answers a question, it does not grade anything."""
        repo.write("thing.py", "value = 1\n")
        repo.stage("thing.py")
        assert "examined" not in self._classify(repo, "--scope", "staged").stdout
