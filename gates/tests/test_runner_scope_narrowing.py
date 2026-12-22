"""The runner resolves the scope itself, and narrows it per gate by suffix.

AC9's second half. The managed lefthook block hands lefthook no file template
and no `glob:` (see `test_install_workspace_hooks.py` for the rendered block),
which means the runner has to answer two questions lefthook used to answer:
*which files changed* and *which of them does this gate grade*.

The first is delegated, not rewritten — `precommit_git_diff.resolve_scope` is
the same set lefthook would have handed over, and it already knows about unborn
HEADs, untracked files and an unresolvable base. A second resolver would be a
second answer to one scope word, which is the defect a standing workspace
learning is about.

The second is suffix matching over an already-resolved path list, which is why
suffixes replaced globs. The trap being closed is recorded in the installer at
`install_workspace_hooks.py:63-67`: `**/*.py` matches nested files only, so
lefthook skipped a root-level `foo.py` outright and reported "no files for
inspection" — which reads exactly like a pass. Both depths are asserted below,
every time.
"""

from __future__ import annotations

import io

from cli import files_for_gate, resolve_run_scope, run_plan
from conftest import Repo
from gate_contract import Recorder, env, ticks
from plan import plan
from precommit_git_diff import resolve_scope
from registry import gate

ROOT_LEVEL = "foo.py"
NESTED = "a/b/foo.py"


def _staged(repo: Repo, *relpaths: str) -> Repo:
    for relpath in relpaths:
        repo.write(relpath, "value = 1\n")
    repo.stage(*relpaths)
    return repo


class TestBothDepthsReachTheirGate:
    """One root-level and one nested file of the same suffix, asserted
    together. Asserting only the nested one is how the original glob passed
    review."""

    def test_the_resolved_scope_holds_both(self, repo: Repo):
        _staged(repo, ROOT_LEVEL, NESTED)
        resolved = resolve_run_scope(repo.root, "staged", "main")
        assert set(resolved.paths) >= {ROOT_LEVEL, NESTED}

    def test_the_python_gate_is_handed_both(self, repo: Repo):
        _staged(repo, ROOT_LEVEL, NESTED)
        resolved = resolve_run_scope(repo.root, "staged", "main")
        selected = files_for_gate(gate("lore-eden-py-organization"), resolved.paths)
        assert set(selected) == {ROOT_LEVEL, NESTED}

    def test_the_runner_hands_the_gate_both_end_to_end(self, repo: Repo):
        """Through `run_plan`, because the narrowing that matters is the one
        the dispatcher is actually called with."""
        _staged(repo, ROOT_LEVEL, NESTED)
        resolved = resolve_run_scope(repo.root, "staged", "main")
        recorder = Recorder()

        run_plan(
            plan("py", env("hook", toolchains=("python3",))),
            dispatch=recorder,
            paths=resolved.paths,
            clock=ticks(),
            out=io.StringIO(),
            err=io.StringIO(),
        )

        assert set(recorder.files["lore-eden-py-organization"]) == {ROOT_LEVEL, NESTED}

    def test_a_nested_typescript_file_reaches_the_typescript_gate_too(self, repo: Repo):
        repo.write("src/deep/widget.tsx", "export const x = 1;\n")
        repo.write("top.ts", "export const y = 1;\n")
        repo.stage("src/deep/widget.tsx", "top.ts")
        resolved = resolve_run_scope(repo.root, "staged", "main")
        selected = files_for_gate(gate("lore-eden-ts-organization"), resolved.paths)
        assert set(selected) == {"src/deep/widget.tsx", "top.ts"}


class TestSuffixNarrowingIsPerGate:
    def test_a_gate_is_handed_only_the_suffixes_it_declares(self, repo: Repo):
        _staged(repo, ROOT_LEVEL)
        repo.write("styles.css", ":root { color: red; }\n")
        repo.write("notes.md", "hello\n")
        repo.stage("styles.css", "notes.md")
        paths = resolve_run_scope(repo.root, "staged", "main").paths

        assert files_for_gate(gate("lore-eden-py-organization"), paths) == (ROOT_LEVEL,)
        assert files_for_gate(gate("lore-eden-css-organization"), paths) == ("styles.css",)

    def test_a_file_no_gate_declares_reaches_no_gate(self, repo: Repo):
        """And the runner still gets to say so by name. Today a markdown-only
        commit matches no managed glob, every command is skipped, and the stage
        reads as a pass — the defect this ticket set out to fix."""
        repo.write("notes.md", "hello\n")
        repo.stage("notes.md")
        paths = resolve_run_scope(repo.root, "staged", "main").paths

        for entry_key in ("lore-eden-py-organization", "lore-eden-ts-organization"):
            assert files_for_gate(gate(entry_key), paths) == ()

    def test_the_data_gate_takes_each_of_its_four_suffixes(self, repo: Repo):
        names = ("a.json", "b.yml", "c.yaml", "d.toml")
        for name in names:
            repo.write(name, "{}\n" if name.endswith(".json") else "x = 1\n")
        repo.stage(*names)
        paths = resolve_run_scope(repo.root, "staged", "main").paths
        assert set(files_for_gate(gate("lore-eden-data-formats"), paths)) == set(names)

    def test_narrowing_preserves_the_resolved_order(self, repo: Repo):
        """Determinism, so a gate's own output is comparable between runs."""
        _staged(repo, NESTED, ROOT_LEVEL)
        paths = resolve_run_scope(repo.root, "staged", "main").paths
        selected = files_for_gate(gate("lore-eden-py-organization"), paths)
        assert list(selected) == [path for path in paths if path.endswith(".py")]

    def test_a_suffix_is_matched_whole_not_as_a_substring(self, repo: Repo):
        """`notpy` and `foo.pyc` must not reach the Python gate; a naive
        `endswith` over a bare suffix string is the usual way they do."""
        for name in ("foo.pyc", "notpy"):
            repo.write(name, "x\n")
        repo.stage("foo.pyc", "notpy")
        paths = resolve_run_scope(repo.root, "staged", "main").paths
        assert files_for_gate(gate("lore-eden-py-organization"), paths) == ()


class TestTheScopeIsResolvedByTheExistingResolver:
    def test_it_returns_what_resolve_scope_returns(self, repo: Repo):
        """Delegation asserted by result rather than by a mock: a second
        implementation that happened to agree on the staged case would still be
        a second answer to one scope word, and the next scope added would
        diverge."""
        _staged(repo, ROOT_LEVEL)
        assert resolve_run_scope(repo.root, "staged", "main") == resolve_scope(
            repo.root, "staged", "main"
        )

    def test_an_unborn_head_still_resolves_to_the_untracked_files(self, unborn_repo: Repo):
        """A brand-new consumer repository is in this state for exactly as long
        as it takes to write the first file and run the first gate."""
        resolved = resolve_run_scope(unborn_repo.root, "worktree", "main")
        assert "myapp/__init__.py" in resolved.paths

    def test_a_worktree_scope_covers_committed_and_uncommitted_together(self, repo: Repo):
        _staged(repo, NESTED)
        repo.commit("committed change")
        repo.write(ROOT_LEVEL, "value = 2\n")
        resolved = resolve_run_scope(repo.root, "worktree", "main")
        assert ROOT_LEVEL in resolved.paths
