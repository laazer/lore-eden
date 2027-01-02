"""The branch-base cases a green `test_git_topology.py` would have survived.

Most of these were written against a **surviving mutant**. The reference
resolver the test-design stage used to validate its synthetic histories
(artifact b639e186-2f6f-4f3b-9ef1-e30bbcc7de8c) was rebuilt, driven green
against `test_git_topology.py`, and then broken fourteen ways. Twelve mutants
died. One lived — the argv guard. One died only by coin flip, in three runs of
six. Each test below names the mutant it kills, so a reviewer can re-break the
resolver and watch the right test turn red rather than taking the coverage on
trust, and the two tests that kill no mutant of their own say so in their
docstrings instead of implying one: they cover a topology no test reached.

**The shapes of gap this found, which is the part worth reading.**

*A rule pinned only where it cannot decide.* `branch_base` takes the
descendant-most of the candidate bases, and AC7 exists to make that comparison
safe. The first suite pins it twice: once where the candidates are incomparable
(so the written tie-break decides, not the comparison) and once where the
first-tried candidate already holds the right answer. A resolver that took the
lexicographically least candidate and never compared at all was killed by one
test in three of six runs, because commit shas are timestamped and so their
order is a coin flip. The comparison is load-bearing exactly where one candidate
*is* an ancestor of the other and the stale one is tried first, and that case
was missing. Built here so the adverse lexicographic order holds by
construction rather than by luck.

*A pin proven only in the direction that makes it pass.* Every assertion in the
first suite's synthetic class says "identical file, therefore empty diff". None
says the pin still *fails* on a change the branch did make, so a resolver that
answered `HEAD` — or any commit at or above the working tree's state — makes all
seven pinned-file cases vacuously green. That is the defect this ticket is about
wearing the fix's own hat, relocated from the skip into the diff.

*The checkout the pins actually run in, untested.* Every orchestrated stage runs
from a linked worktree, where `.git` is a file and the ref store is shared, and
CI checks out a detached HEAD. Neither shape appears in the first suite; nor
does a repository nested inside another, which is what a resolver that walks up
from `repo_root` instead of using it would quietly answer from.

*An argv built from a caller's string, unchecked.* `refs=` reaches `git` as
positional arguments. This repository has already paid for that once:
`gates/lore_eden_gates/precommit_git_diff.py:_validated_ref` exists because
``--base --output=/tmp/x`` "reached `git diff` as a flag, wrote a file outside
the repository, and returned a zero-file exit 0". The resolver here is the same
shape and had no such guard; removing one from the reference implementation
broke nothing. See this module's `TestTheCandidateRefsAreNotAnArgvHole` — the
one contract below that the acceptance criteria do not name.

*A guard written for one operand.* AC7's three outcomes are proven with a bad
revision in `is_ancestor`'s first position only. A resolver that validated the
ancestor and interpolated the descendant is a different mutant with the same
consequence: exit 128 read as a clean "no".
"""

from __future__ import annotations

from pathlib import Path

import pytest
from git_topology_fixtures import (
    PINNED_RELATIVE,
    RefreshTopology,
    commit,
    git,
    new_repo,
    refresh_from_main_topology,
    write,
)
from lore_eden.git import run_git
from lore_eden.testing.git_topology import (
    NO_TRUNK_REF,
    GitTopologyError,
    branch_base,
    is_ancestor,
)

#: How many times the two-trunk fixture may extend its history to get the
#: lexicographic order it needs. Each attempt is one commit and the condition is
#: a coin flip, so two attempts is the expected cost and forty is a bound that
#: cannot be reached by chance — it is here so a broken premise fails loudly
#: rather than spinning.
_ORDERING_ATTEMPTS = 40


def _pinned_diff(root: Path, base: str) -> str:
    """The production argv the three pins run: the base against the WORKING TREE.

    No `HEAD`, which is the whole point — authority:878, escrow:2254, :2447.
    """
    done = run_git(["diff", "--stat", base, "--", PINNED_RELATIVE], cwd=root)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class TestTheDescendantMostRuleIsPinnedWhereItDecides:
    """AC1 and AC7 — the comparison, in the one topology where it is the answer.

    Two local trunks, both ancestors of HEAD, one stale. `main` is tried before
    `master`, and `main` is the stale one, so taking the first candidate that
    resolves is wrong; the two bases are comparable, so the written tie-break
    for incomparable candidates never runs and taking the least is wrong too.
    Only the comparison gets this right.
    """

    @staticmethod
    def _two_trunks(tmp_path: Path) -> tuple[Path, str, str]:
        """`main` at an older commit, `master` at a newer one, HEAD below both.

        The history is extended until the *stale* candidate sorts first, so a
        resolver that returns the lexicographically least candidate answers
        wrongly here on every run rather than on half of them. Commit shas carry
        a timestamp, so the order cannot be arranged statically.
        """
        root = new_repo(tmp_path, name="two-trunks")
        write(root, "a.txt", "one\n")
        stale = commit(root, "the commit the stale trunk still points at")
        git(root, "checkout", "-q", "-b", "work")

        fresh = stale
        for attempt in range(_ORDERING_ATTEMPTS):
            # A new path each time, never a rewrite of one: two same-sized
            # writes to one file inside a second are the racy-index case, and
            # `git add -A` can miss the second of them.
            write(root, f"step-{attempt}.txt", "ahead\n")
            fresh = commit(root, f"what the fresher trunk has and the stale one does not ({attempt})")
            if stale < fresh:
                break
        assert stale < fresh, "could not build a history whose stale base sorts first"

        git(root, "branch", "-q", "-f", "main", stale)
        git(root, "branch", "-q", "master", fresh)
        write(root, "b.txt", "three\n")
        commit(root, "the branch's own work")
        return root, stale, fresh

    def test_a_stale_first_candidate_does_not_decide_the_base(self, tmp_path: Path) -> None:
        """Kills two mutants: "the first candidate that resolves wins", and
        "the lexicographically least candidate wins".

        The second survived the first suite in three runs of six — its only
        killer there compares against `min()` of two timestamped shas.
        """
        root, stale, fresh = self._two_trunks(tmp_path)

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == fresh
        assert result.sha != stale, "the stale trunk, tried first, decided the base"
        assert is_ancestor(root, stale, result.sha), "the answer is not the descendant-most"
        assert min(stale, fresh) == stale, "fixture premise: the stale base must sort first"

    def test_two_candidates_at_the_same_commit_are_not_a_deadlock(self, tmp_path: Path) -> None:
        """The tie the comparison has to admit: a commit is its own ancestor.

        Killed, with eight other tests, by "strict descent, and raise when no
        candidate wins" — but this is the only test in either suite that reaches
        the tie at all, which is a fresh clone where `master` and `main` name the
        same tip. A comparison that reads "every *other* candidate is a strict
        ancestor" has no answer there, and the repository it happens in is the
        most ordinary one there is.
        """
        root = new_repo(tmp_path, name="tied")
        write(root, "a.txt", "one\n")
        shared = commit(root, "the commit both trunk names point at")
        git(root, "branch", "-q", "master", shared)
        git(root, "checkout", "-q", "-b", "work")
        write(root, "b.txt", "two\n")
        commit(root, "the branch's own work")

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == shared


class TestThePinStillFailsOnAChangeTheBranchDidMake:
    """AC2 and AC3, in the direction that can fail.

    The first suite proves "byte-identical file, therefore empty diff" five
    ways and "real change, therefore non-empty diff" nowhere. A base at or above
    the working tree's state satisfies all of it and pins nothing: every one of
    the seven migrated cases would report a clean pin on a file the branch had
    rewritten.
    """

    @pytest.fixture
    def topology(self, tmp_path: Path) -> RefreshTopology:
        """The reported defect's history, function-scoped because these edit it."""
        return refresh_from_main_topology(tmp_path)

    def test_a_working_tree_edit_to_the_pinned_file_is_reported(
        self, topology: RefreshTopology
    ) -> None:
        """The pin's whole purpose, asserted once.

        Kills any resolver whose base is the working tree's own state.
        """
        base = branch_base(topology.root).sha
        assert base is not None
        assert _pinned_diff(topology.root, base) == "", "premise: the file starts unchanged"

        write(topology.root, topology.pinned_relative, "# the branch really did rewrite it\n")

        assert _pinned_diff(topology.root, base) != ""

    def test_a_commit_to_the_pinned_file_is_reported(self, topology: RefreshTopology) -> None:
        """The same change, committed — which is how a real branch would carry it.

        Kills "the base is `HEAD`", which the first suite catches only through a
        sha equality in the synthetic class and not at all on this repository,
        where `branch_base(REPO_ROOT)` returning `HEAD` passes every assertion.
        """
        write(topology.root, topology.pinned_relative, "# the branch really did rewrite it\n")
        commit(topology.root, "lor-what-new-79: rewrite the pinned file on purpose")

        base = branch_base(topology.root).sha
        assert base is not None

        assert _pinned_diff(topology.root, base) != ""
        assert base != run_git(["rev-parse", "HEAD"], cwd=topology.root).stdout.strip()


class TestTheCheckoutShapesThePinsRunIn:
    """AC8 — the resolver answers from `repo_root`, in the checkouts it meets.

    Every orchestrated stage runs from a linked worktree under `.worktrees/`,
    and CI checks out a detached HEAD. The first suite builds neither, and
    builds nothing nested, so a resolver that walked up from `repo_root` rather
    than running git in it would pass it whole.
    """

    def test_a_linked_worktree_resolves_its_own_fork_point(self, tmp_path: Path) -> None:
        """The checkout this very stage is running in: `.git` is a file, refs are shared."""
        root = new_repo(tmp_path, name="primary")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        write(root, "a.txt", "two\n")
        trunk_tip = commit(root, "the trunk's own commit")
        linked = tmp_path / "linked"
        git(root, "worktree", "add", "-q", "-b", "ticket", str(linked), "main")
        write(linked, "b.txt", "three\n")
        commit(linked, "the ticket's work")

        assert (linked / ".git").is_file(), "premise: a linked worktree, not a second clone"

        result = branch_base(linked)

        assert result.failure is None, result.skip_reason
        assert result.sha == trunk_tip

    def test_a_detached_head_resolves(self, tmp_path: Path) -> None:
        """What `actions/checkout` leaves behind on a pull request.

        `HEAD` names a commit rather than a branch, which is all the resolver
        ever asked of it — pinned because a resolver reaching for the current
        branch's name instead would answer nothing here, and nothing is a skip.
        """
        root = new_repo(tmp_path, name="detached")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        write(root, "a.txt", "two\n")
        trunk_tip = commit(root, "the trunk's own commit")
        git(root, "checkout", "-q", "-b", "work")
        write(root, "b.txt", "three\n")
        commit(root, "the branch's own work")
        git(root, "checkout", "-q", "--detach", "HEAD")

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == trunk_tip

    def test_head_on_the_trunk_resolves_to_head(self, tmp_path: Path) -> None:
        """The degenerate branch: the trunk itself, where the base *is* `HEAD`.

        The pins then diff the working tree against its own commit, which is the
        right answer — nobody has branched, so nothing is "this branch's" change
        except what is uncommitted. Pinned because it is the one topology where
        a base equal to `HEAD` is correct, and a resolver that refused it, or
        reported no base, would skip every pin on the trunk.
        """
        root = new_repo(tmp_path, name="on-trunk")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        write(root, "a.txt", "two\n")
        trunk_tip = commit(root, "the trunk's own commit")

        result = branch_base(root)

        assert result.failure is None, result.skip_reason
        assert result.sha == trunk_tip

    def test_a_repository_nested_inside_another_answers_from_the_inner_one(
        self, tmp_path: Path
    ) -> None:
        """`repo_root` is honoured even where an enclosing repository would answer.

        No mutant of the reference resolver is killed by this test alone: every
        way of ignoring `repo_root` that was tried fails louder tests first. It
        is here because git walks up from its working directory to find a
        repository, so the failure it guards is the quiet one — a plausible,
        well-formed sha belonging to the wrong repository — and because the
        three resolvers this ticket deletes all closed over a module-level
        `REPO_ROOT`, which is the habit an argument was added to break. The
        decoy discipline `test_git.py:74-90` keeps, applied here.
        """
        outer = new_repo(tmp_path, name="outer")
        write(outer, "a.txt", "one\n")
        commit(outer, "the outer repository's root")
        inner = outer / "vendor" / "inner"
        inner.mkdir(parents=True)
        git(inner, "init", "-q", "-b", "main")
        write(inner, "i.txt", "one\n")
        inner_fork_point = commit(inner, "the inner repository's root")
        git(inner, "checkout", "-q", "-b", "work")
        write(inner, "j.txt", "two\n")
        commit(inner, "the inner branch's own work")

        result = branch_base(inner)

        assert result.sha == inner_fork_point
        assert (
            run_git(["cat-file", "-e", result.sha], cwd=outer).returncode != 0
        ), "the answer is a commit in the OUTER repository"


class TestDegenerateRepositoriesAnswerRatherThanCrash:
    """AC6 — the empty and unborn shapes, which are a caller's skip, not a traceback.

    `run_git` defaults `check=False` because "a non-zero exit from git is
    usually an answer". These are the repositories where almost every call is
    one, and a `KeyError` or an `IndexError` out of a pytest helper is a
    collection error rather than a diagnosable skip.
    """

    def test_a_repository_with_no_commits_reports_no_trunk_ref(self, tmp_path: Path) -> None:
        """`git init` and nothing else: no ref names a commit, because none exists."""
        result = branch_base(new_repo(tmp_path, name="empty"))

        assert result.sha is None
        assert result.failure == NO_TRUNK_REF
        assert result.skip_reason

    def test_an_unborn_head_beside_a_real_trunk_is_diagnosable(self, tmp_path: Path) -> None:
        """A trunk that resolves and a `HEAD` that does not — `checkout --orphan`.

        Which of the two failures this is read as is deliberately left free:
        the trunk ref exists, so it is not "no trunk ref", and `HEAD` shares no
        commit with it, so "disjoint histories" is honest. What is pinned is
        that the caller is told something it can put in a skip message rather
        than being handed an exception from the middle of a helper.
        """
        root = new_repo(tmp_path, name="unborn")
        write(root, "a.txt", "one\n")
        commit(root, "root")
        git(root, "checkout", "-q", "--orphan", "fresh")

        result = branch_base(root)

        assert result.sha is None
        assert result.failure is not None
        assert result.failure in result.skip_reason

    def test_an_empty_candidate_tuple_reports_no_trunk_ref(self, tmp_path: Path) -> None:
        """The boundary of `refs=`: nothing to try is not nothing to return.

        A resolver that indexed its candidates, or reduced over them without an
        initial value, raises here instead of answering.
        """
        root = new_repo(tmp_path, name="no-candidates")
        write(root, "a.txt", "one\n")
        commit(root, "root")

        result = branch_base(root, refs=())

        assert result.sha is None
        assert result.failure == NO_TRUNK_REF
        assert result.skip_reason


class TestTheCandidateRefsAreNotAnArgvHole:
    """A contract the acceptance criteria do not name, with precedent in this repo.

    `refs=` is interpolated into a git argv. `precommit_git_diff._validated_ref`
    exists because the same shape, reached once before, "wrote a file outside
    the repository, and returned a zero-file exit 0 — a scope nobody resolved
    reported as a clean gate". Removing the guard from the reference resolver
    broke no test in `test_git_topology.py`, which is why this class is here.
    Refusing is the answer the gates already chose; it is one line, and the
    alternative — a ref git reads as an option — has no failure mode worth
    keeping.
    """

    @pytest.mark.parametrize("ref", ["--output=/tmp/lor-what-new-234-pwn", "--all", "-q"])
    def test_a_candidate_that_looks_like_an_option_is_refused(
        self, tmp_path: Path, ref: str
    ) -> None:
        """Kills "an option-looking candidate is passed through to git"."""
        root = new_repo(tmp_path, name="argv")
        write(root, "a.txt", "one\n")
        commit(root, "root")

        with pytest.raises(GitTopologyError):
            branch_base(root, refs=(ref,))


class TestTheAncestorComparisonGuardsBothOperands:
    """AC7, for the argument it was not proven on.

    git-merge-base(1): "Errors are signaled by a non-zero status that is not 1".
    The first suite proves that with a bad revision in the first position. The
    second position is the same hazard — a resolver that validated the ancestor
    and interpolated the descendant reads exit 128 as a clean "no, not an
    ancestor", and the descendant-most comparison then picks the other
    candidate with no one the wiser.
    """

    @pytest.fixture
    def two_commits(self, tmp_path: Path) -> tuple[Path, str, str]:
        root = new_repo(tmp_path, name="operands")
        write(root, "a.txt", "one\n")
        first = commit(root, "root")
        write(root, "a.txt", "two\n")
        second = commit(root, "second")
        return root, first, second

    def test_an_absent_descendant_is_an_error_too(
        self, two_commits: tuple[Path, str, str]
    ) -> None:
        """Kills "only the first operand is checked"."""
        root, first, _ = two_commits

        with pytest.raises(GitTopologyError):
            is_ancestor(root, first, "0" * 40)

    def test_a_commit_is_its_own_ancestor(self, two_commits: tuple[Path, str, str]) -> None:
        """git's own answer, which the tie case in the comparison depends on."""
        root, first, _ = two_commits

        assert is_ancestor(root, first, first)


class TestTheAnswerIsRecomputedForEveryRepository:
    """AC8 — two repositories, two answers, in whichever order they are asked.

    A resolver that memoised its answer — on the module, on a default argument,
    on anything not keyed by `repo_root` — serves the first caller's base to the
    second. The first suite catches that only as collateral, because most of its
    repositories disagree loudly; pinned here so the failure names the cause.
    """

    def test_two_repositories_do_not_share_an_answer(self, tmp_path: Path) -> None:
        first = new_repo(tmp_path, name="first")
        write(first, "a.txt", "one\n")
        first_base = commit(first, "the first repository's root")
        git(first, "checkout", "-q", "-b", "work")
        write(first, "b.txt", "two\n")
        commit(first, "work")

        second = new_repo(tmp_path, name="second")
        write(second, "a.txt", "different\n")
        second_base = commit(second, "the second repository's root")
        git(second, "checkout", "-q", "-b", "work")
        write(second, "b.txt", "two\n")
        commit(second, "work")

        assert branch_base(first).sha == first_base
        assert branch_base(second).sha == second_base
        assert branch_base(first).sha == first_base, "the second call changed the first answer"
