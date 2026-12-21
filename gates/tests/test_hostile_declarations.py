"""Inputs the classifier and the environment are handed by accident.

AC4 and AC7 are both "fail closed by declaration". The designed suite proves
each one over the inputs the specification names. This file hands them the
inputs nobody names: a typo'd surface, a declaration with the right shape and
the wrong contents, a change set that is not a list, a repository that is not a
repository.

The failure these are written against is always the same, and it is never a
crash. A typo'd surface that matches no profile's declared environments reads as
"this profile is not for here" — which is a refusal, and fine. A typo'd surface
that matches *every* one reads as a pass. The difference is one `in` against one
`==`, it is invisible in the output, and it decides whether `--surface hok` in a
consumer's hook grades anything at all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from classify_changes import classify, classify_scope
from conftest import Repo
from environment import Environment, declared_environment
from house_rules import HouseRulesError, load_house_rules

# The command runner the terminal-state suite already defines, rather than a
# second one: a helper that spawns the CLI differently is a second answer to
# "how is this command invoked", and the gates say so.
from test_gates_cli_states import cli as command

#: The three the specification declares, and nothing else. A fourth that worked
#: would be a surface no profile declared an opinion about.
KNOWN_SURFACES = ("hook", "ci", "orchestration")


def write_config(root: Path, payload: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ".lore-eden-gates.json").write_text(
        json.dumps(payload) + "\n", encoding="utf-8"
    )
    return root


class TestASurfaceThatIsNotOneOfTheThree:
    """`--surface` is in every installed block. A value the runner does not
    recognise must be refused where it is read, not carried into a comparison
    that happens to be permissive."""

    @pytest.mark.parametrize(
        "surface", ["hooks", "pre-commit", "HOOK", "Hook", " hook", "hook ", "local", ""]
    )
    def test_it_is_refused_rather_than_matching_nothing_or_everything(
        self, surface, tmp_path: Path
    ):
        """The demand is that it refuses; the exception types below are the
        natural spellings rather than a contract — a dedicated error subclassing
        `ValueError` satisfies this, and so does `HouseRulesError` if the
        surface is read as part of the declaration."""
        with pytest.raises((ValueError, HouseRulesError)):
            declared_environment(surface, repo=tmp_path)

    @pytest.mark.parametrize("surface", KNOWN_SURFACES)
    def test_each_declared_surface_is_accepted(self, surface, tmp_path: Path):
        assert declared_environment(surface, repo=tmp_path).surface == surface

    def test_the_command_line_refuses_an_unknown_surface_and_lists_the_known(self):
        result = command("--list", "--profile", "full", "--surface", "hooks")
        assert result.returncode == 2, result.stdout + result.stderr
        for surface in KNOWN_SURFACES:
            assert surface in result.stderr

    def test_an_unknown_surface_does_not_grade_anything_first(self):
        result = command("--list", "--profile", "full", "--surface", "hooks")
        assert "examined" not in result.stdout


class TestAToolchainDeclarationWithTheRightShapeAndTheWrongContents:
    def test_an_empty_list_declares_nothing_rather_than_everything(self, tmp_path: Path):
        """The same meaning as an absent key, and the opposite of the reading
        that would make every gate selectable on a machine with nothing on it."""
        root = write_config(tmp_path / "empty", {"toolchains": []})
        assert declared_environment("ci", repo=root).toolchains == frozenset()

    def test_a_repeated_name_is_declared_once(self, tmp_path: Path):
        root = write_config(tmp_path / "dupes", {"toolchains": ["node", "node", "node"]})
        assert declared_environment("ci", repo=root).toolchains == frozenset({"node"})

    def test_a_padded_name_still_declares_the_tool(self, tmp_path: Path):
        """`"  node  "` passes the existing non-empty check and then matches no
        gate's declared toolchain, so every node gate is selected out and the
        consumer is told their environment has no node — which it has."""
        root = write_config(tmp_path / "padded", {"toolchains": ["  node  "]})
        assert "node" in declared_environment("ci", repo=root).toolchains

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("node", id="bare-string"),
            pytest.param(["node", ""], id="empty-member"),
            pytest.param(["node", "   "], id="blank-member"),
            pytest.param(["node", 3], id="numeric-member"),
            pytest.param(["node", None], id="null-member"),
            pytest.param({"node": True}, id="object"),
            pytest.param(None, id="null"),
            pytest.param(True, id="boolean"),
        ],
    )
    def test_anything_that_is_not_a_list_of_names_is_refused(self, value, tmp_path: Path):
        """Never defaulted past. A config that silently does nothing is
        indistinguishable from a gate that found nothing."""
        root = write_config(tmp_path / "bad", {"toolchains": value})
        with pytest.raises(HouseRulesError):
            load_house_rules(root)

    def test_the_refusal_names_the_key_and_the_file(self, tmp_path: Path):
        root = write_config(tmp_path / "named", {"toolchains": "node"})
        with pytest.raises(HouseRulesError) as caught:
            load_house_rules(root)
        assert "toolchains" in str(caught.value)
        assert ".lore-eden-gates.json" in str(caught.value)

    def test_an_unparseable_config_refuses_rather_than_declaring_nothing(
        self, tmp_path: Path
    ):
        """"No toolchains" and "the file is broken" are different facts, and
        the first one quietly selects out every gate that needs a tool."""
        root = tmp_path / "broken"
        root.mkdir()
        (root / ".lore-eden-gates.json").write_text("{not json", encoding="utf-8")
        with pytest.raises(HouseRulesError):
            declared_environment("ci", repo=root)


class TestAnEnvironmentIsComparableAsAValue:
    def test_two_environments_with_the_same_declaration_are_equal(self):
        """So a test can state one and a CI job can state the same one, rather
        than both arranging for a machine to be one."""
        first = Environment(surface="ci", platform="linux", toolchains=frozenset({"node"}))
        second = Environment(surface="ci", platform="linux", toolchains=frozenset({"node"}))
        assert first == second

    def test_the_order_the_toolchains_were_declared_in_does_not_matter(self):
        forwards = Environment(
            surface="ci", platform="linux", toolchains=frozenset({"node", "ruff"})
        )
        backwards = Environment(
            surface="ci", platform="linux", toolchains=frozenset({"ruff", "node"})
        )
        assert forwards == backwards

    def test_it_cannot_be_edited_after_it_is_stated(self):
        """One environment is read by the planner, the renderer and thirteen
        dispatches. A mutable one is thirteen chances for it to differ."""
        stated = Environment(surface="ci", platform="linux", toolchains=frozenset())
        with pytest.raises((AttributeError, TypeError)):
            stated.surface = "hook"  # type: ignore[misc]


class TestTheClassifierOverInputsNobodyIntended:
    @pytest.mark.parametrize(
        "paths",
        [
            pytest.param(["Makefile"], id="no-suffix"),
            pytest.param([""], id="empty-string"),
            pytest.param(["src/"], id="directory"),
            pytest.param(["."], id="dot"),
            pytest.param(["foo.unknownext"], id="unknown-suffix"),
            pytest.param(["foo.py", ""], id="python-plus-empty"),
            pytest.param(["foo.py", "Makefile"], id="python-plus-unrecognised"),
        ],
    )
    def test_anything_it_cannot_account_for_selects_full(self, paths):
        """Fail-closed by declaration: a path the table does not recognise is a
        change nobody can account for, and a cheap profile over it is a pass
        over unread code."""
        chosen = classify(paths)
        assert chosen.profile == "full"
        assert chosen.fail_closed is True
        assert chosen.reason.strip()

    def test_the_order_of_the_change_set_does_not_change_the_answer(self):
        forwards = classify(["app/thing.py", "client/widget.tsx"])
        backwards = classify(["client/widget.tsx", "app/thing.py"])
        assert (forwards.profile, forwards.fail_closed) == (
            backwards.profile,
            backwards.fail_closed,
        )

    def test_a_repeated_path_does_not_make_a_change_set_mixed(self):
        assert classify(["a.py", "a.py", "b.py"]).profile == "py"

    def test_it_takes_any_iterable_of_paths(self):
        """A caller reading a file hands it a generator; `resolve_scope` hands
        it a tuple."""
        assert classify(iter(["a.py", "b.py"])).profile == "py"
        assert classify(("a.py", "b.py")).profile == "py"

    def test_a_large_single_language_change_set_still_classifies_narrowly(self):
        """Scale, because the fail-closed rule must fire on *mixedness* rather
        than on size — a thousand-file Python refactor is still Python."""
        assert classify([f"pkg/module{index}.py" for index in range(5000)]).profile == "py"

    def test_no_reason_carries_a_placeholder(self):
        for paths in ([], ["Makefile"], ["a.py", "b.ts"]):
            assert "<" not in classify(paths).reason

    def test_a_directory_that_is_not_a_repository_selects_full(self, tmp_path: Path):
        """A consumer running the classifier inside an extracted tarball. A
        traceback here is a hook that fails for a reason nobody can act on; a
        narrow profile is worse."""
        plain = tmp_path / "not-a-repo"
        plain.mkdir()
        chosen = classify_scope(plain, diff_scope="staged")
        assert chosen.profile == "full"
        assert chosen.fail_closed is True

    def test_a_repository_with_no_commits_yet_selects_full_or_reads_the_files(
        self, unborn_repo: Repo
    ):
        """An unborn HEAD is the state a brand-new consumer repository is in.
        Either answer is honest; a crash is not, and neither is a narrow
        profile over a tree nobody has compared to anything."""
        chosen = classify_scope(unborn_repo.root, diff_scope="worktree")
        assert chosen.profile in ("full", "py")
        assert chosen.reason.strip()
