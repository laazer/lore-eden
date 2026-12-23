"""A gate that cannot run here is SELECTED OUT by name, not silently dropped.

AC4 and R3. Three behaviours that look alike from a distance and must never be
blurred into each other:

1. a gate the **declared** environment cannot host is selected out, named in
   the plan with its reason, and counted in the profile's disclosure;
2. a gate whose toolchain is declared present but **missing at run time**
   refuses and exits non-zero — the behaviour the two diff filters already
   have, which this ticket does not change;
3. a profile asked for **outside its declared environments** refuses with
   exit 2. It does not run a reduced set and it does not pass.

The collapse to watch for is a runner that probes PATH to decide *selection*.
That turns (1) into (2) and makes a missing tool look like a smaller profile —
which is the "nothing examined reads like nothing found" defect in a new hat.
The declaration is the input; the probe is the gate's own business at run time.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from environment import Environment, declared_environment
from gate_contract import env, synthetic_gate
from house_rules import HouseRulesError, load_house_rules
from plan import RECOVERY_DESTINATION, WrongEnvironment, plan
from registry import GATES


def _excluded(plan_object) -> dict[str, str]:
    return {item.key: item.reason for item in plan_object.excluded}


class TestAMissingToolchainSelectsOutRatherThanDisappearing:
    """The live case: a consumer that declares neither ruff nor pylint."""

    def test_the_two_diff_filters_are_excluded_with_the_toolchain_named(self):
        plan_object = plan("py", env(toolchains=("python3",)))
        excluded = _excluded(plan_object)

        assert set(excluded) == {"lore-eden-py-complexity", "lore-eden-py-statements"}
        assert "ruff" in excluded["lore-eden-py-complexity"]
        assert "pylint" in excluded["lore-eden-py-statements"]

    def test_the_other_four_python_gates_still_run(self):
        plan_object = plan("py", env(toolchains=("python3",)))
        assert plan_object.keys == (
            "lore-eden-py-organization",
            "lore-eden-py-silent-except",
            "lore-eden-py-git-subprocess",
            "lore-eden-py-defensive-normalization",
        )

    def test_an_excluded_gate_is_still_counted_as_not_established(self):
        """Selected out is not the same as irrelevant: the consumer asked for
        `py` and got four of six, and must be told which two."""
        plan_object = plan("py", env(toolchains=("python3",)))
        assert "Python complexity growth (Ruff C901, diff-scoped)" in plan_object.not_established

    def test_a_node_free_consumer_loses_exactly_the_node_gates(self):
        plan_object = plan("full", env(toolchains=("python3",)))
        assert set(_excluded(plan_object)) == {
            "lore-eden-ts-organization",
            "lore-eden-ts-silent-failures",
            "lore-eden-ts-ux-states",
            "lore-eden-ts-layering",
            "lore-eden-ts-primitive-census",
            "lore-eden-css-motion",
            "lore-eden-sh-shellcheck",
            "lore-eden-py-complexity",
            "lore-eden-py-statements",
        }

    def test_selection_reads_the_declaration_and_never_this_machines_path(self):
        """The whole of AC4. `shellcheck` is declared present here and absent
        there, and the plan differs — on a machine where PATH says the same
        thing both times."""
        present = plan("sh", env(toolchains=("python3", "shellcheck")))
        absent = plan("sh", env(toolchains=("python3",)))

        assert present.keys == ("lore-eden-sh-shellcheck",)
        assert absent.keys == ()
        assert "shellcheck" in _excluded(absent)["lore-eden-sh-shellcheck"]


class TestThePlatformAxis:
    """Exercised with a synthetic entry only, and said out loud rather than
    claimed otherwise: no shipped gate restricts a platform, `reusable-gates.yml`
    is `runs-on: ubuntu-latest`, and development here is darwin, so neither live
    environment reaches this code."""

    WINDOWS_ONLY = ("win32",)

    @pytest.mark.parametrize("platform", ["darwin", "linux"])
    def test_a_platform_restricted_gate_is_selected_out_elsewhere_with_a_reason(self, platform):
        extended = (*GATES, synthetic_gate(platforms=self.WINDOWS_ONLY))
        plan_object = plan("full", env(platform=platform), gates=extended)

        assert "lore-eden-synthetic" not in plan_object.keys
        assert platform in _excluded(plan_object)["lore-eden-synthetic"]

    def test_it_is_selected_in_on_the_platform_it_declares(self):
        extended = (*GATES, synthetic_gate(platforms=self.WINDOWS_ONLY))
        plan_object = plan("full", env(platform="win32"), gates=extended)
        assert "lore-eden-synthetic" in plan_object.keys

    def test_an_empty_platform_tuple_means_every_platform(self):
        extended = (*GATES, synthetic_gate(platforms=()))
        for platform in ("darwin", "linux", "win32"):
            plan_object = plan("full", env(platform=platform), gates=extended)
            assert "lore-eden-synthetic" in plan_object.keys, platform


class TestAProfileOutsideItsEnvironmentFailsClosed:
    """`precommit` declares the hook surface. Asked for in CI it refuses — it
    does not quietly run the same gates under a different name, because then
    "precommit passed" in a CI log would mean something it was never asked."""

    def test_precommit_in_ci_refuses(self):
        with pytest.raises(WrongEnvironment):
            plan("precommit", env("ci"))

    def test_the_refusal_names_both_sides_of_the_mismatch(self):
        with pytest.raises(WrongEnvironment) as caught:
            plan("precommit", env("ci"))
        message = str(caught.value)
        assert "precommit" in message
        assert "hook" in message
        assert "ci" in message

    def test_the_refusal_ends_at_the_one_recovery_destination(self):
        with pytest.raises(WrongEnvironment) as caught:
            plan("precommit", env("ci"))
        assert str(caught.value).rstrip().endswith(RECOVERY_DESTINATION)

    def test_it_does_not_fall_back_to_a_reduced_set(self):
        """The failure mode worth naming: an implementation that caught the
        mismatch and ran `full` instead would pass, and the consumer would read
        a hook profile's name over a CI run's gates."""
        with pytest.raises(WrongEnvironment):
            plan("precommit", env("orchestration"))

    def test_precommit_in_the_hook_surface_is_fine(self):
        assert len(plan("precommit", env("hook")).keys) == 15

    @pytest.mark.parametrize("surface", ["hook", "ci", "orchestration"])
    def test_full_declares_every_surface(self, surface):
        assert plan("full", env(surface)).keys

    @pytest.mark.parametrize("surface", ["hook", "ci", "orchestration"])
    def test_a_narrow_profile_declares_no_surface_restriction(self, surface):
        assert plan("py", env(surface)).keys


class TestTheDeclaredEnvironmentComesFromConfigNotFromProbing:
    def test_toolchains_are_read_from_the_repos_own_config(self, tmp_path: Path):
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchains": ["python3", "node"]}) + "\n", encoding="utf-8"
        )
        resolved = declared_environment("ci", repo=tmp_path)
        assert resolved.toolchains == frozenset({"python3", "node"})

    def test_an_explicit_toolchain_argument_wins_over_the_config(self, tmp_path: Path):
        """`--toolchain` exists so a CI job that installs a tool can say so
        without editing the consumer's config file."""
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchains": ["python3"]}) + "\n", encoding="utf-8"
        )
        resolved = declared_environment("ci", repo=tmp_path, toolchains=["python3", "ruff"])
        assert resolved.toolchains == frozenset({"python3", "ruff"})

    def test_the_platform_defaults_to_this_interpreters(self, tmp_path: Path):
        assert declared_environment("ci", repo=tmp_path).platform == sys.platform

    def test_a_repo_declaring_nothing_declares_nothing(self, tmp_path: Path):
        """Not "everything". A consumer that has said nothing about its
        toolchains has not promised ruff is there, and guessing on its behalf is
        how a missing tool became a pass in the first place."""
        assert declared_environment("ci", repo=tmp_path).toolchains == frozenset()

    def test_the_new_config_key_is_known_to_house_rules(self, tmp_path: Path):
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchains": ["python3"]}) + "\n", encoding="utf-8"
        )
        assert load_house_rules(tmp_path).toolchains == ["python3"]

    def test_a_typod_key_is_still_refused(self, tmp_path: Path):
        """The existing refusal must not be loosened while a key is added to
        the known set: a typo that silently disables a gate is what it is for."""
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchain": ["python3"]}) + "\n", encoding="utf-8"
        )
        with pytest.raises(HouseRulesError):
            load_house_rules(tmp_path)

    def test_toolchains_must_be_a_list_of_names(self, tmp_path: Path):
        (tmp_path / ".lore-eden-gates.json").write_text(
            json.dumps({"toolchains": "python3"}) + "\n", encoding="utf-8"
        )
        with pytest.raises(HouseRulesError):
            load_house_rules(tmp_path)

    def test_an_environment_is_a_value_not_a_lookup(self):
        """Constructed from three explicit fields, so a test and a CI job can
        state one rather than arranging for a machine to be one."""
        assert Environment(surface="ci", platform="linux", toolchains=frozenset({"node"}))
