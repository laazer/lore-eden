"""Where a branch forks from its trunk, resolved once for every test suite.

A pinned-file test asks "did *this* branch change this file?" and answers it by
diffing a base against the working tree. The base is the only hard part, and
lor-what-new-234 is what happens when it is guessed from commit subjects: the
orchestrator lands each ticket as a commit whose subject begins with a landing
prefix, and three suites each walked `git log -200 HEAD` for the nearest one.

That walk can stop *before* an unrelated commit on the trunk which a later
"Refresh integration/<ticket> from main" merge then pulls into HEAD. The trunk
commit is an ancestor of HEAD but was never on this branch, so its edits land
inside the diff range and a file byte-identical to the trunk reads as modified
here. No commit-subject rule can tell those apart, and the first alternative
proposed — the nearest landing commit that is itself an ancestor of the trunk —
resolves to nothing in this workspace, because landings reach the trunk as
squashed `<ticket>: … (#N)` commits. Every pin would then skip forever, which is
the same defect wearing the fix's own hat.

## The rule

The base is `git merge-base HEAD <trunk>`, and nothing else. For a branch that
merges the trunk in, the merge base *is* the trunk tip that merge brought in,
which is exactly the commit the diff should start from.

The trunk is detected rather than assumed: `refs/remotes/origin/HEAD` first,
because that is the remote's own answer, then `origin/<name>` and bare `<name>`
over :data:`TRUNK_CANDIDATES`. A bare `git init` still produces `master`
wherever `init.defaultBranch` is unset, CI images included, and this is library
code — a consumer on `master` with a hardcoded pair would get no base from any
call and watch every pin skip.

The old docstrings rejected a merge base because "a worktree's local trunk is
routinely far behind, so every file the feature builds on reads as added". That
was true of the *local* branch and never of `origin/<name>`, which is asked
first — and where both resolve, the descendant-most of the two candidate bases
wins, so a stale local ref can only be ignored, never believed.

## Two caveats, written down rather than guarded

* `git merge-base` without `--all` picks one best base and git-merge-base(1)
  leaves the choice unspecified when two are incomparable. On this repository
  `--all` returns exactly one commit and the trunk never merges a ticket branch
  back, so the case is latent. Where two *candidate* bases are incomparable this
  module still answers deterministically: the lexicographically least sha.
* A branch that shares only the root commit with its trunk resolves to that root
  commit. Correct by definition, and still a meaningful base, but surprising if
  you expected a failure.

`--fork-point` is deliberately not used: it consults the ref's reflog, which a
freshly created worktree and an `actions/checkout` CI checkout do not have.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lore_eden.git import run_git

#: Trunk names to try, in order, after `refs/remotes/origin/HEAD`. Each is tried
#: as `origin/<name>` and as a bare local branch. Duplicated from
#: `gates/lore_eden_gates/precommit_git_diff.py` — the gates are stdlib-only and
#: installed by filesystem path while this package is installed by pip, so
#: neither can import the other. A drift guard holds the two lists together, the
#: same answer `lore_eden.git` gives for its environment-variable lists.
TRUNK_CANDIDATES = ("main", "master", "trunk", "develop")

#: No ref named a trunk at all, so there is nothing to diff against. A caller
#: reading this should look at its checkout's refs, not at its history.
NO_TRUNK_REF = "no-trunk-ref"

#: A trunk resolved, and `HEAD` shares no commit with it — an orphan branch, an
#: unborn `HEAD`, a clone shallow enough to have cut the common ancestor away.
#: Told apart from :data:`NO_TRUNK_REF` because they send a reader to opposite
#: places; collapsing them is what `precommit_git_diff.git_rev_exists` exists to
#: undo.
DISJOINT_HISTORIES = "disjoint-histories"


class GitTopologyError(RuntimeError):
    """git answered neither yes nor no: a bad revision, or a broken repository."""


@dataclass(frozen=True)
class BranchBaseResult:
    """The base, or which of the two failures happened and what was tried.

    Exactly one of ``sha`` and ``failure`` is set, and ``skip_reason`` is
    non-empty precisely when ``failure`` is: a success must not read as a reason
    to skip, and a failure a caller cannot describe is indistinguishable from a
    pass once it reaches `pytest.skip`.
    """

    #: The fork point, or None when it could not be resolved.
    sha: str | None
    #: :data:`NO_TRUNK_REF`, :data:`DISJOINT_HISTORIES`, or None on success.
    failure: str | None
    #: Every ref asked about, resolved or not — the diagnosis, in order.
    refs_tried: tuple[str, ...]
    #: A ready-made `pytest.skip` message naming the failure and the refs.
    skip_reason: str


def _validated_ref(ref: str) -> str:
    """Refuse a ref git would read as an option.

    `precommit_git_diff._validated_ref` exists because ``--base
    --output=/tmp/x`` "reached `git diff` as a flag, wrote a file outside the
    repository, and returned a zero-file exit 0". ``refs=`` here reaches a git
    argv the same way, so it gets the same answer.
    """
    if not ref or ref.startswith("-"):
        raise GitTopologyError(f"ref {ref!r} looks like an option, not a revision")
    return ref


def is_ancestor(repo_root: Path, ancestor: str, descendant: str) -> bool:
    """True when ``ancestor`` is an ancestor of ``descendant`` (a commit is its own).

    Three outcomes, not two. git-merge-base(1): "Errors are signaled by a
    non-zero status that is not 1". :func:`lore_eden.git.run_git` defaults
    ``check=False``, so a bare ``!= 0`` test would read exit 128 — a bad object,
    a corrupt repository — as a clean "no", and the comparison below would then
    select the other candidate with nobody the wiser.
    """
    done = run_git(
        ["merge-base", "--is-ancestor", _validated_ref(ancestor), _validated_ref(descendant)],
        cwd=repo_root,
    )
    if done.returncode == 0:
        return True
    if done.returncode == 1:
        return False
    raise GitTopologyError(
        f"git merge-base --is-ancestor {ancestor} {descendant} in {repo_root} "
        f"exited {done.returncode}: {done.stderr.strip()}"
    )


def _origin_head(repo_root: Path) -> str | None:
    """The trunk `refs/remotes/origin/HEAD` names, e.g. ``origin/master``, or None."""
    done = run_git(
        ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], cwd=repo_root
    )
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def _candidate_refs(repo_root: Path, refs: tuple[str, ...]) -> tuple[str, ...]:
    """Every ref to ask about, in order, deduplicated: origin/HEAD, then the names."""
    ordered = [_origin_head(repo_root)]
    for name in refs:
        ordered.extend((f"origin/{_validated_ref(name)}", name))
    seen: dict[str, None] = {}
    for ref in ordered:
        if ref:
            seen.setdefault(ref, None)
    return tuple(seen)


def _ref_exists(repo_root: Path, ref: str) -> bool:
    """True when ``ref`` names a commit here — the half of the failure that is not history."""
    done = run_git(["rev-parse", "--verify", "--quiet", f"{_validated_ref(ref)}^{{commit}}"],
                   cwd=repo_root)
    return done.returncode == 0


def _merge_base_with(repo_root: Path, ref: str) -> str | None:
    """`git merge-base HEAD <ref>`, or None when the two share no history."""
    done = run_git(["merge-base", "HEAD", _validated_ref(ref)], cwd=repo_root)
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def _descendant_most(repo_root: Path, bases: tuple[str, ...]) -> str:
    """The candidate every other candidate is an ancestor of; else the least sha.

    A commit is its own ancestor, so two candidate refs at the same tip are a
    tie rather than a deadlock — and that is the most ordinary repository there
    is, a fresh clone where `main` and `master` name one commit.
    """
    unique = sorted(set(bases))
    descendants = [
        candidate
        for candidate in unique
        if all(is_ancestor(repo_root, other, candidate) for other in unique)
    ]
    # Incomparable candidates have no descendant-most. git does not say which
    # base it would pick either, so the rule here is written down instead of
    # discovered: the least sha, so two runs cannot disagree.
    return descendants[0] if descendants else unique[0]


def branch_base(
    repo_root: Path, *, refs: tuple[str, ...] = TRUNK_CANDIDATES
) -> BranchBaseResult:
    """The commit the branch checked out in ``repo_root`` forked from its trunk.

    ``repo_root`` is an argument rather than a module constant because the three
    resolvers this replaced all closed over one, which is what made them
    untestable against a synthetic history — and because git walks up from its
    working directory, so a repository nested inside another would otherwise be
    answered from the wrong one.

    ``refs`` are trunk *names*; each is tried as ``origin/<name>`` and bare. The
    result always answers: a directory that is not a repository reports
    :data:`NO_TRUNK_REF`, since every git call there is an exit status rather
    than an exception. A ``repo_root`` that does not exist still raises, from
    the exec setup, because a caller's typo must not read as a skipped pin.
    """
    root = Path(repo_root)
    candidates = _candidate_refs(root, tuple(refs))
    resolved = [ref for ref in candidates if _ref_exists(root, ref)]
    if not resolved:
        return _failed(NO_TRUNK_REF, candidates, root)

    bases = tuple(base for base in (_merge_base_with(root, ref) for ref in resolved) if base)
    if not bases:
        return _failed(DISJOINT_HISTORIES, candidates, root)

    return BranchBaseResult(
        sha=_descendant_most(root, bases), failure=None, refs_tried=candidates, skip_reason=""
    )


def _failed(failure: str, refs_tried: tuple[str, ...], repo_root: Path) -> BranchBaseResult:
    """The failure, spelled as something a `pytest.skip` can carry on its own."""
    explanation = (
        "no ref named a trunk"
        if failure == NO_TRUNK_REF
        else "a trunk resolved but HEAD shares no history with it"
    )
    tried = ", ".join(refs_tried) or "no candidate refs"
    return BranchBaseResult(
        sha=None,
        failure=failure,
        refs_tried=refs_tried,
        skip_reason=f"{failure}: {explanation} in {repo_root}; tried {tried}",
    )
