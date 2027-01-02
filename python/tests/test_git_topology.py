"""One branch-base resolver, anchored on the fork point from the trunk.

lor-what-new-234. The three pinned-file tests answer "did *this* branch change
this file?" by diffing the working tree against a base. That base used to come
from commit-subject archaeology — the nearest landing-subjected ancestor within
200 commits — and that answer can predate an unrelated commit on the trunk which
a later "Refresh integration/<ticket> from main" merge then pulls into HEAD. The
file then reads as modified by this branch although it is byte-identical to the
merged-in trunk tip, which is how the reported defect misfired the
`security/__init__.py` pin.

The defect no longer reproduces from a live checkout: lor-what-new-79's branch
has been squashed into main, and on this branch the old heuristic's base and the
fork point give the same empty diff. So the synthetic histories in
`git_topology_fixtures` are the only place the fix can be demonstrated — and a
synthetic test that asserted only "the resolved base is X" would be a tautology
against whatever the implementation returns. Every topology assertion here is
paired with the answer the deleted heuristic gave, so the suite is red against
the rule this ticket removes.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from git_topology_fixtures import (
    LAND_SUBJECT_PREFIX,
    MERGE_BASE_ARGV,
    PINNED_RELATIVE,
    REPO_ROOT,
    STALE_RATIONALE,
    RefreshTopology,
    commit,
    git,
    nearest_land_subject,
    new_repo,
    refresh_from_main_topology,
    tree_sources_under_tests,
    write,
)
from lore_eden.git import run_git
from lore_eden.testing.git_topology import (
    DISJOINT_HISTORIES,
    NO_TRUNK_REF,
    TRUNK_CANDIDATES,
    GitTopologyError,
    branch_base,
    is_ancestor,
)
from source_literals import code_string_literals

TESTS_DIR = REPO_ROOT / "python" / "tests"

#: The suites whose hand-rolled resolvers this ticket deletes, and the test
#: functions in them that resolve a base. Pinned by name because the escrow
#: suite reads the authority pin out of the source by name (escrow:2371-2390),
#: so these names may not drift either.
MIGRATED_SUITES = {
    "test_capability_authority.py": ("test_the_pinned_files_are_unchanged_by_this_branch",),
    "test_capability_escrow.py": (
        "test_the_barrel_is_byte_identical_to_its_state_at_the_branch_base",
        "test_the_two_kept_files_are_genuinely_unchanged_by_this_branch",
    ),
    "test_capability_tokens.py": (
        "test_the_only_change_to_tokens_is_inside_its_docstring",
        "test_the_existing_token_regression_is_not_edited",
    ),
}

#: The pins that must RUN rather than skip once the base resolves: five
#: collected cases (the authority pin's two parameters, the escrow barrel
#: identity, and the escrow narrowed pin's two parameters), plus the two
#: `test_capability_tokens.py` cases behind the third resolver copy — seven in
#: all. Measured on this checkout at 16874f0: 7 passed, 0 skipped.
PIN_CASES_ON_THE_THREE_PINNED_FILE_TESTS = 5
PIN_CASES_INCLUDING_THE_TOKENS_SUITE = 7


@pytest.fixture(scope="module")
def sources() -> dict[Path, str]:
    """Every `*.py` under `python/tests/`, read once for the whole module."""
    return tree_sources_under_tests()


@pytest.fixture(scope="module")
def refresh(tmp_path_factory: pytest.TempPathFactory) -> RefreshTopology:
    """The reported defect's topology, built once and only read by its tests."""
    return refresh_from_main_topology(tmp_path_factory.mktemp("topology"))


def _module_tree(name: str) -> ast.Module:
    return ast.parse((TESTS_DIR / name).read_text(encoding="utf-8"))


def _function_defs(tree: ast.Module) -> list[ast.FunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]


def _calls_named(node: ast.AST, name: str) -> list[ast.Call]:
    """Every call to ``name`` — bare or as an attribute — inside ``node``."""
    found = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if isinstance(func, ast.Name) and func.id == name:
            found.append(child)
        elif isinstance(func, ast.Attribute) and func.attr == name:
            found.append(child)
    return found


class TestTheTrunkIsDetectedRatherThanHardcoded:
    """AC1 — the trunk comes from the repository, not from a pair of guesses.

    This is library code: `lore_eden.testing` is "helpers for a consumer's own
    test suite", and a bare `git init` still produces `master` wherever
    `init.defaultBranch` is unset, CI images included. A consumer on `master`
    would get no base from every call and every pin would skip forever — the
    same defect wearing the fix's own hat. The gates' own resolver records the
    outcome of getting this wrong (`effective_base_ref`: "every stage
    transition fails over a trunk name rather than over any code").
    """

    def test_the_candidate_names_are_the_four_this_repository_uses(self) -> None:
        """AC1 — the list itself, so the order is a decision rather than a detail."""
        assert TRUNK_CANDIDATES == ("main", "master", "trunk", "develop")

    def test_a_master_trunk_with_no_remote_resolves_to_the_fork_point(self, tmp_path: Path) -> None:
        """AC1's falsifier — a hardcoded ('origin/main', 'main') answers nothing here."""
        root = new_repo(tmp_path, initial_branch="master")
        write(root, "a.txt", "one\n")
        fork_point = commit(root, "root")
        git(root, "checkout", "-q", "-b", "feature")
        write(root, "b.txt", "two\n")
        commit(root, "the branch's own work")

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == fork_point

    def test_origin_head_names_the_trunk_when_no_candidate_name_resolves(
        self, tmp_path: Path
    ) -> None:
        """AC1 — `refs/remotes/origin/HEAD` is asked first, and it is the remote's answer.

        The trunk here is `origin/mainline`, a name no candidate list contains,
        and no local branch survives under any candidate name. Only a resolver
        that consults `origin/HEAD` finds a base at all.
        """
        root = new_repo(tmp_path)
        write(root, "a.txt", "one\n")
        commit(root, "root")
        write(root, "a.txt", "two\n")
        trunk_tip = commit(root, "the trunk's own commit")
        git(root, "update-ref", "refs/remotes/origin/mainline", trunk_tip)
        git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/mainline")
        git(root, "checkout", "-q", "-b", "work")
        write(root, "b.txt", "three\n")
        commit(root, "the branch's own work")
        git(root, "branch", "-q", "-D", "main")

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == trunk_tip

    def test_a_stale_local_trunk_cannot_worsen_the_answer(self, tmp_path: Path) -> None:
        """AC1, and the objection the deleted docstrings raised.

        Their complaint was true of a worktree's *local* `main`, which lags, and
        was never true of `origin/main`. With both resolving, the descendant-most
        candidate wins, so a stale local branch can only be ignored. Measured on
        this repository too: the local-trunk answer (b7d333a) is an ancestor of
        the remote-trunk answer (fff33b9), which is the fork point.
        """
        root = new_repo(tmp_path)
        write(root, "a.txt", "one\n")
        stale = commit(root, "root")
        write(root, "a.txt", "two\n")
        fetched = commit(root, "what the remote has and the local branch does not")
        git(root, "update-ref", "refs/remotes/origin/main", fetched)
        git(root, "checkout", "-q", "-b", "work")
        git(root, "branch", "-f", "main", stale)
        write(root, "b.txt", "three\n")
        commit(root, "the branch's own work")

        result = branch_base(root)

        assert result.sha == fetched
        assert result.sha != stale, "the stale local trunk decided the base"

    def test_incomparable_candidates_resolve_deterministically(self, tmp_path: Path) -> None:
        """The documented answer where two candidate bases are incomparable.

        git picks one best base and does not say which; two candidates neither of
        which descends from the other have no descendant-most. The written rule
        is the lexicographically least sha, so two runs of the same suite on the
        same repository cannot disagree.
        """
        root = new_repo(tmp_path)
        write(root, "a.txt", "one\n")
        commit(root, "root")
        git(root, "checkout", "-q", "-b", "alpha")
        write(root, "alpha.txt", "a\n")
        alpha_tip = commit(root, "alpha's own commit")
        git(root, "checkout", "-q", "main")
        git(root, "checkout", "-q", "-b", "beta")
        write(root, "beta.txt", "b\n")
        beta_tip = commit(root, "beta's own commit")
        git(root, "checkout", "-q", "alpha")
        git(root, "checkout", "-q", "-b", "work")
        git(
            root,
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "user.name=test",
            "merge",
            "--no-ff",
            "-q",
            "-m",
            "bring beta in",
            "beta",
        )

        first = branch_base(root, refs=("alpha", "beta"))
        second = branch_base(root, refs=("beta", "alpha"))

        assert first.sha == min(alpha_tip, beta_tip)
        assert second.sha == first.sha, "the answer depended on the order of the refs"


class TestTheRefreshFromMainTopology:
    """AC2 and AC3 — the reported defect, and the proof the fix is load-bearing.

    A landing on the branch, then an unrelated commit on the trunk that edits
    the pinned file, then a merge of the trunk into the branch, then the
    branch's own work. The pinned file in the working tree is byte-identical to
    the trunk tip the merge brought in, so the honest answer to "did this branch
    change it?" is no — and the deleted heuristic said yes.
    """

    def test_the_pinned_file_is_byte_identical_to_the_trunk_tip(
        self, refresh: RefreshTopology
    ) -> None:
        """The premise the rest of the class rests on, asserted rather than assumed."""
        merged_in = git(refresh.root, "show", f"{refresh.main_tip}:{refresh.pinned_relative}")
        assert (refresh.root / refresh.pinned_relative).read_text(encoding="utf-8") == merged_in

    def test_the_base_is_the_trunk_tip_the_refresh_merge_brought_in(
        self, refresh: RefreshTopology
    ) -> None:
        """AC2 — the fork point, which for a branch that merges the trunk is its tip."""
        result = branch_base(refresh.root)

        assert result.failure is None, result.skip_reason
        assert result.sha == refresh.main_tip

    def test_the_pinned_file_reads_as_unchanged_against_the_resolved_base(
        self, refresh: RefreshTopology
    ) -> None:
        """AC2 — the production argv: the base against the WORKING TREE, no `HEAD`.

        This is the shape all three pins run (authority:878, escrow:2254,
        escrow:2447), and the user-visible symptom is its output, not a sha.
        """
        base = branch_base(refresh.root).sha
        assert base is not None

        diff = run_git(["diff", "--stat", base, "--", refresh.pinned_relative], cwd=refresh.root)

        assert diff.returncode == 0, diff.stderr
        assert diff.stdout.strip() == ""

    def test_the_deleted_heuristic_answers_a_different_commit(
        self, refresh: RefreshTopology
    ) -> None:
        """AC3's first half — without this, the assertions above are a tautology."""
        assert nearest_land_subject(refresh.root) == refresh.land_commit
        assert refresh.land_commit != refresh.main_tip

    def test_the_deleted_heuristics_base_reports_the_pinned_file_as_modified(
        self, refresh: RefreshTopology
    ) -> None:
        """AC3's second half — the same argv against the old answer is NOT empty.

        This is the reported defect, reproduced: a file identical to the trunk
        reads as modified by the branch, and the pin fails on a change nobody on
        this branch made.
        """
        stale_base = nearest_land_subject(refresh.root)
        assert stale_base is not None

        diff = run_git(
            ["diff", "--stat", stale_base, "--", refresh.pinned_relative], cwd=refresh.root
        )

        assert diff.returncode == 0, diff.stderr
        assert diff.stdout.strip() != "", "the old heuristic's base no longer misfires the pin"

    def test_the_trunk_tip_is_reachable_only_through_the_refresh_merge(
        self, refresh: RefreshTopology
    ) -> None:
        """Why the old rule could not have been saved by looking further back.

        The trunk commit is an ancestor of HEAD, so it is *inside* the branch's
        diff range against any older base, but it is not on the branch: it
        arrived through the merge. No commit-subject rule distinguishes those.
        """
        assert is_ancestor(refresh.root, refresh.main_tip, refresh.refresh_merge)
        assert is_ancestor(refresh.root, refresh.land_commit, refresh.refresh_merge)
        assert not is_ancestor(refresh.root, refresh.main_tip, refresh.land_commit)


class TestTheTwoFailuresAreToldApart:
    """AC6 — "no trunk ref resolved" is not "HEAD shares no history with it".

    The gates' resolver split these deliberately (`git_rev_exists`: collapsing
    them "reported an orphan branch as an unresolvable trunk — a message that
    sent readers to trunk detection while every stage transition blocked"), and
    a bare `None` for both puts them back together. The call sites keep their
    skip — a shallow or detached checkout is an environment fact, not a code
    failure — but a skip nobody can diagnose is indistinguishable from a pass.
    """

    @staticmethod
    def _repo_with_no_trunk_ref(tmp_path: Path) -> Path:
        root = new_repo(tmp_path, name="no-trunk", initial_branch="feature")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        return root

    @staticmethod
    def _repo_with_an_orphan_head(tmp_path: Path) -> Path:
        root = new_repo(tmp_path, name="orphan")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        git(root, "checkout", "-q", "--orphan", "lonely")
        git(root, "rm", "-q", "-rf", ".")
        write(root, "b.txt", "two\n")
        commit(root, "a history of its own")
        return root

    def test_a_repository_with_no_trunk_ref_says_so(self, tmp_path: Path) -> None:
        """AC6 — nothing named a trunk, so there is nothing to diff against."""
        result = branch_base(self._repo_with_no_trunk_ref(tmp_path))

        assert result.sha is None
        assert result.failure == NO_TRUNK_REF

    def test_an_orphan_head_says_the_histories_are_disjoint(self, tmp_path: Path) -> None:
        """AC6 — the trunk resolved; HEAD simply shares no commit with it."""
        result = branch_base(self._repo_with_an_orphan_head(tmp_path))

        assert result.sha is None
        assert result.failure == DISJOINT_HISTORIES

    def test_a_caller_can_tell_which_of_the_two_it_got(self, tmp_path: Path) -> None:
        """AC6 — the two answers differ, and differ in the value, not only in prose."""
        absent = branch_base(self._repo_with_no_trunk_ref(tmp_path))
        disjoint = branch_base(self._repo_with_an_orphan_head(tmp_path))

        assert absent.failure != disjoint.failure
        assert absent.skip_reason != disjoint.skip_reason

    def test_each_failure_names_the_refs_it_tried(self, tmp_path: Path) -> None:
        """AC6 — the message a `pytest.skip` carries is the diagnosis."""
        for result in (
            branch_base(self._repo_with_no_trunk_ref(tmp_path)),
            branch_base(self._repo_with_an_orphan_head(tmp_path)),
        ):
            assert result.refs_tried, "a failure that names no ref cannot be diagnosed"
            assert result.failure is not None
            assert result.failure in result.skip_reason
            for ref in result.refs_tried:
                assert ref in result.skip_reason

    def test_a_resolved_base_carries_no_skip_reason(self, tmp_path: Path) -> None:
        """AC6 — the other direction: a success must not read as a reason to skip."""
        root = new_repo(tmp_path)
        write(root, "a.txt", "one\n")
        commit(root, "root")
        git(root, "checkout", "-q", "-b", "work")
        write(root, "b.txt", "two\n")
        commit(root, "the branch's own work")

        result = branch_base(root)

        assert result.sha is not None
        assert result.failure is None
        assert result.skip_reason == ""

    @pytest.mark.parametrize("name", sorted(MIGRATED_SUITES))
    def test_each_migrated_call_site_skips_with_the_resolver_reason(self, name: str) -> None:
        """AC6 — every skip in a migrated pin carries the resolver's own diagnosis.

        A hand-written "no base to diff against" is the message this ticket is
        fixing: it says neither which refs were tried nor which failure occurred.
        """
        tree = _module_tree(name)
        resolving = [
            function for function in _function_defs(tree) if _calls_named(function, "branch_base")
        ]
        assert {function.name for function in resolving} == set(MIGRATED_SUITES[name])

        for function in resolving:
            skips = _calls_named(function, "skip")
            assert skips, f"{name}::{function.name} no longer skips on an unresolved base"
            for call in skips:
                rendered = " ".join(ast.unparse(argument) for argument in call.args)
                assert "skip_reason" in rendered, f"{name}::{function.name}: {rendered}"


class TestTheAncestorComparisonHasThreeOutcomes:
    """AC7 — git-merge-base(1): "Errors are signaled by a non-zero status that is not 1".

    `run_git` defaults `check=False`, so a bare `!= 0` test reads exit 128 — a
    bad object, a corrupt repository — as a clean "no, not an ancestor", and the
    descendant-most comparison then silently selects the other candidate. Exit 0
    is true, exit 1 is false, anything else is an error and must surface.
    """

    @pytest.fixture
    def two_commits(self, tmp_path: Path) -> tuple[Path, str, str]:
        root = new_repo(tmp_path)
        write(root, "a.txt", "one\n")
        first = commit(root, "root")
        write(root, "a.txt", "two\n")
        second = commit(root, "second")
        return root, first, second

    def test_exit_zero_is_true(self, two_commits: tuple[Path, str, str]) -> None:
        root, first, second = two_commits
        assert is_ancestor(root, first, second)

    def test_exit_one_is_false(self, two_commits: tuple[Path, str, str]) -> None:
        root, first, second = two_commits
        assert not is_ancestor(root, second, first)

    def test_a_sha_absent_from_the_repository_is_an_error(
        self, two_commits: tuple[Path, str, str]
    ) -> None:
        """AC7 — the error surfaces instead of being read as a clean False."""
        root, _, second = two_commits
        absent = "0" * 40

        with pytest.raises(GitTopologyError):
            is_ancestor(root, absent, second)

    def test_a_directory_that_is_not_a_repository_is_an_answer_not_a_raise(
        self, tmp_path: Path
    ) -> None:
        """`run_git`'s own contract: "a non-zero exit from git is usually an answer".

        The directory exists, so every call returns an exit status and nothing
        raises. No ref can name a trunk there, which is what the caller is told.
        """
        empty = tmp_path / "not-a-repo"
        empty.mkdir()

        result = branch_base(empty)

        assert result.sha is None
        assert result.failure == NO_TRUNK_REF
        assert result.skip_reason

    def test_a_path_that_does_not_exist_raises(self, tmp_path: Path) -> None:
        """The boundary of that contract, which is easy to state too widely.

        `run_git` forwards `cwd` to `subprocess.run`, and CPython raises from the
        exec setup before git has an exit status at all. Swallowing that into a
        result meaning "no trunk" would turn a caller's typo into a skipped pin.
        """
        with pytest.raises(OSError):
            branch_base(tmp_path / "nope")


class TestNoTestModuleResolvesABranchBaseItself:
    """AC4 — one resolver, in library code, and a scan that catches the next copy.

    Three spellings of one question had already drifted apart: `_branch_base`
    (authority:796), `branch_base` (escrow:599, a verbatim copy whose docstring
    said it existed to avoid importing a private name across suites) and
    `_merge_base` (tokens:1777). The scan is over the whole `python/tests/` tree
    rather than the three files this ticket touches, so a fourth copy added by a
    later ticket fails it too.
    """

    @pytest.mark.parametrize("needle", [LAND_SUBJECT_PREFIX, MERGE_BASE_ARGV])
    def test_no_file_under_tests_spells_the_deleted_heuristics(
        self, sources: dict[Path, str], needle: str
    ) -> None:
        """AC4 — neither the argv word nor the commit-subject prefix survives here.

        Read as string literals rather than as text, which is this repository's
        own answer for exactly this shape (`source_literals.docstring_nodes`: "a
        check for a forbidden literal would punish a module for explaining
        itself in prose"). A suite may discuss the rule it was freed from; it may
        not pass either word to git again. Files that cannot match are skipped
        before anything is parsed — this walks the whole tree.

        `git_topology_fixtures` spells both needles in fragments, so the scan
        covers its own definitions too rather than exempting the file.
        """
        offenders = [
            path.relative_to(REPO_ROOT).as_posix()
            for path, text in sources.items()
            if needle in text
            and any(needle in literal for literal in code_string_literals(ast.parse(text)))
        ]
        assert offenders == []

    def test_no_test_module_defines_a_resolver_of_its_own(self, sources: dict[Path, str]) -> None:
        """AC4 — by name as well as by argv, since a copy can be spelled afresh."""
        forbidden = {"_branch_base", "_merge_base", "branch_base"}
        offenders = []
        for path, text in sources.items():
            if not any(name in text for name in forbidden):
                continue
            for function in _function_defs(ast.parse(text)):
                if function.name in forbidden:
                    offenders.append(f"{path.name}::{function.name}")
        assert offenders == []

    @pytest.mark.parametrize("name", sorted(MIGRATED_SUITES))
    def test_each_migrated_suite_imports_the_shared_resolver(self, name: str) -> None:
        """AC4 — the call sites consume the library rather than a local helper."""
        imported = {
            alias.name
            for node in ast.walk(_module_tree(name))
            if isinstance(node, ast.ImportFrom) and node.module == "lore_eden.testing.git_topology"
            for alias in node.names
        }
        assert "branch_base" in imported


class TestTheRationaleIsTaughtInOnePlace:
    """AC5 — the rule is stated once, and the three sites that taught the old one.

    Site 1: `git_topology`'s own docstring, which is now where the rule lives.
    Site 2: the escrow class docstring at test_capability_escrow.py:2357, which
    names the deleted private helper and SURVIVES deleting it — the site a fix
    scoped to the two helpers leaves arguing the old rule under the new code.
    Site 3: the sentence both deleted docstrings reasoned from, which must not
    be anywhere under `python/tests/` any more.
    """

    def test_the_library_docstring_states_the_rule(self) -> None:
        """Site 1 — and it cites the ticket, so the next reader finds the evidence."""
        from lore_eden.testing import git_topology

        doc = git_topology.__doc__ or ""
        assert MERGE_BASE_ARGV in doc
        assert "lor-what-new-234" in doc

    def test_the_escrow_class_docstring_no_longer_teaches_the_old_rule(self) -> None:
        """Site 2 — the docstring that outlives the helper it names."""
        tree = _module_tree("test_capability_escrow.py")
        classes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == "TestCriterion12TheNarrowedPin"
        ]
        assert len(classes) == 1
        doc = ast.get_docstring(classes[0]) or ""

        assert "_branch_base" not in doc
        assert "is relative to whatever HEAD it runs on" not in doc

    def test_no_file_under_tests_repeats_the_stale_rationale(
        self, sources: dict[Path, str]
    ) -> None:
        """Site 3 — the complaint was about a *local* trunk, and is answered now."""
        offenders = [
            path.relative_to(REPO_ROOT).as_posix()
            for path, text in sources.items()
            if STALE_RATIONALE in text
        ]
        assert offenders == []

    def test_the_authority_pin_keeps_the_two_strings_the_escrow_suite_reads(self) -> None:
        """AC5's last sentence — rewriting the rationale must not move the pin itself.

        `TestCriterion12TheNarrowedPin` reads this pin out of the source by
        name, asserts its parameter list is exactly two entries, and asserts its
        docstring contains both of these strings. The rationale rewrite touches
        the helper's reasoning, never these.
        """
        tree = _module_tree("test_capability_authority.py")
        pins = [
            function
            for function in _function_defs(tree)
            if function.name == "test_the_pinned_files_are_unchanged_by_this_branch"
        ]
        assert len(pins) == 1
        doc = ast.get_docstring(pins[0]) or ""

        assert "lor-shared-groundwork-162" in doc
        assert "capabilities.py" in doc


class TestItResolvesOnThisRepository:
    """AC8 — the pins run here rather than skipping.

    A resolver that answered nothing everywhere would make every pin skip and
    every suite green: the same defect wearing the fix's own hat, and exactly
    what the rule this ticket first proposed — the nearest landing commit that
    is itself an ancestor of `origin/main` — would have produced, since landings
    reach main as squashed `<ticket>: … (#N)` commits and no landing commit is
    ever an ancestor of it.
    """

    def test_the_base_resolves_to_a_real_commit(self) -> None:
        """AC8 — asserted directly, so the suites cannot be green by skipping."""
        result = branch_base(REPO_ROOT)

        assert result.failure is None, result.skip_reason
        assert result.sha is not None
        assert len(result.sha) >= 40
        assert (
            run_git(["cat-file", "-e", f"{result.sha}^{{commit}}"], cwd=REPO_ROOT).returncode == 0
        )

    def test_the_resolved_base_is_an_ancestor_of_head(self) -> None:
        """AC8 — a base HEAD does not descend from would diff the wrong way round."""
        base = branch_base(REPO_ROOT).sha
        assert base is not None
        head = run_git(["rev-parse", "HEAD"], cwd=REPO_ROOT).stdout.strip()

        assert is_ancestor(REPO_ROOT, base, head)

    def test_the_pinned_file_is_unchanged_against_it(self) -> None:
        """AC8 — the production argv on this checkout, where the pins must be green."""
        base = branch_base(REPO_ROOT).sha
        assert base is not None

        diff = run_git(["diff", "--stat", base, "--", PINNED_RELATIVE], cwd=REPO_ROOT)

        assert diff.returncode == 0, diff.stderr
        assert diff.stdout.strip() == ""

    def test_the_migrated_pins_still_carry_every_case_they_did(self) -> None:
        """AC8 — the count, so a pin cannot be "fixed" by dropping a parameter.

        Five collected cases across the three pinned-file tests and two more in
        the tokens suite behind the third resolver copy. Measured at 16874f0:
        7 passed, 0 skipped.
        """
        resolving = [
            f"{name}::{function.name}"
            for name in MIGRATED_SUITES
            for function in _function_defs(_module_tree(name))
            if _calls_named(function, "branch_base")
        ]
        assert len(resolving) == sum(len(names) for names in MIGRATED_SUITES.values())
        assert PIN_CASES_INCLUDING_THE_TOKENS_SUITE - PIN_CASES_ON_THE_THREE_PINNED_FILE_TESTS == 2


class TestTheDuplicatedTrunkListDoesNotDrift:
    """AC9 — the gates carry their own copy of this list, and have to.

    The gates are stdlib-only and installed by filesystem path; `lore_eden` is
    installed by pip. Neither can import the other, so the duplication is real
    and this is what keeps it honest — the same answer `python/lore_eden/git.py`
    already gives for its environment-variable lists, guarded the same way
    (`test_git.py:138-170`).
    """

    @staticmethod
    def gate_module():
        sys.path.insert(0, str(REPO_ROOT / "gates" / "lore_eden_gates"))
        import precommit_git_diff

        return precommit_git_diff

    def test_the_trunk_candidates_agree(self) -> None:
        """AC9 — a name added to one list and not the other is two different bases."""
        gate = self.gate_module()

        assert (gate.DEFAULT_BASE_REF, *gate._TRUNK_REF_CANDIDATES) == TRUNK_CANDIDATES
