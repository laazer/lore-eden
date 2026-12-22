"""The one declarative gate list, and the profiles computed out of it.

R1 and R2 of the specification. Two separate claims live here and both fail in
ways nobody would otherwise see:

* the registry describes the gates this library actually ships — a `script`
  field naming a file that does not exist is a gate the runner cannot start,
  and the wheel test derives its manifest from exactly this table;
* a profile's gate set is **computed** from the language each gate grades, so a
  profile name cannot over-promise. This is the mechanised half of the
  ui-design stage's hold: a test can assert the subset relation, and deriving
  membership from the name's own language is what makes the honesty mechanical
  rather than a reading.
"""

from __future__ import annotations

import profiles
import pytest
from gate_contract import SYNTHETIC_LANGUAGE, synthetic_gate
from registry import GATES, RUNNER_NODE, RUNNER_PYTHON, Gate, gate
from repo_paths import PACKAGE_DIR

#: Read out of `MANAGED_GATES` at 0ca9586, before it moved into the registry —
#: thirteen, not the plan's fourteen, because a count written from the plan
#: would have been wrong on arrival. Fifteen since lor-what-new-110 added the
#: layering and primitive-census gates, which grade `.ts`/`.tsx` and therefore
#: belong to the `ts` profile.
EXPECTED_KEYS = (
    "lore-eden-py-organization",
    "lore-eden-py-silent-except",
    "lore-eden-py-git-subprocess",
    "lore-eden-py-defensive-normalization",
    "lore-eden-ts-organization",
    "lore-eden-ts-silent-failures",
    "lore-eden-ts-ux-states",
    "lore-eden-ts-layering",
    "lore-eden-ts-primitive-census",
    "lore-eden-css-organization",
    "lore-eden-css-motion",
    "lore-eden-sh-shellcheck",
    "lore-eden-data-formats",
    "lore-eden-py-complexity",
    "lore-eden-py-statements",
)

#: gate key -> the language it GRADES. Not the language it is written in: four
#: of these are Python programs that grade `.css`, `.sh` and `.json`, and only
#: the graded reading is what a consumer means by "the py profile passed".
EXPECTED_LANGUAGES = {
    "lore-eden-py-organization": "python",
    "lore-eden-py-silent-except": "python",
    "lore-eden-py-git-subprocess": "python",
    "lore-eden-py-defensive-normalization": "python",
    "lore-eden-py-complexity": "python",
    "lore-eden-py-statements": "python",
    "lore-eden-ts-organization": "typescript",
    "lore-eden-ts-silent-failures": "typescript",
    "lore-eden-ts-ux-states": "typescript",
    "lore-eden-ts-layering": "typescript",
    "lore-eden-ts-primitive-census": "typescript",
    "lore-eden-css-organization": "css",
    "lore-eden-css-motion": "css",
    "lore-eden-sh-shellcheck": "shell",
    "lore-eden-data-formats": "data",
}

EXPECTED_SUFFIXES = {
    "python": (".py",),
    "typescript": (".ts", ".tsx"),
    "css": (".css",),
    "shell": (".sh",),
    "data": (".json", ".yml", ".yaml", ".toml"),
}

#: The seven shipped profiles, and the gate count each must select. `docs` is
#: deliberately absent: no shipped gate grades `.md`, and `.md` is in this
#: repo's `ungated_globs` by declaration, so a `docs` profile could only ever
#: select zero gates — which D5/D6 make a refusal. A profile that can only
#: refuse is not a profile.
EXPECTED_PROFILE_SIZES = {
    "full": 15,
    "precommit": 15,
    "py": 6,
    "ts": 5,
    "css": 2,
    "sh": 1,
    "data": 1,
}


class TestTheRegistryDescribesTheGatesThatShip:
    def test_it_holds_every_shipped_gate_in_order(self):
        assert tuple(entry.key for entry in GATES) == EXPECTED_KEYS

    def test_every_script_names_a_file_the_package_actually_contains(self):
        """A `script` naming nothing is a gate the runner cannot start, and the
        wheel manifest is derived from this field."""
        missing = [entry.key for entry in GATES if not (PACKAGE_DIR / entry.script).is_file()]
        assert missing == []

    def test_gate_coverage_is_not_a_registry_entry(self):
        """It asks a whole-repository question — is anything looking at each
        tracked file at all — so it has no suffixes to narrow by and no profile
        to belong to. It was not in MANAGED_GATES and this ticket does not add
        it; the design artifact's sample listing shows it as illustrative shape.
        """
        assert "lore-eden-gate-coverage" not in {entry.key for entry in GATES}

    def test_every_runner_is_one_of_the_two_this_library_has(self):
        assert {entry.runner for entry in GATES} == {RUNNER_PYTHON, RUNNER_NODE}

    def test_no_shipped_gate_restricts_a_platform(self):
        """Inventing one would be fabricating a constraint. The field exists so
        a gate *can* decline a platform; it is exercised with a synthetic entry
        in `test_environment_selection.py` and nowhere else."""
        assert [entry.key for entry in GATES if entry.platforms] == []

    def test_a_gate_declares_the_language_it_grades_not_the_one_it_is_written_in(self):
        assert {entry.key: entry.language for entry in GATES} == EXPECTED_LANGUAGES

    def test_the_four_python_programs_that_grade_something_else_say_so(self):
        """The ambiguity that sank the plan's `py` profile, pinned by name:
        these are Python programs, and a consumer asking for `py` must not get
        their CSS, shell and config files graded."""
        for key in (
            "lore-eden-css-organization",
            "lore-eden-sh-shellcheck",
            "lore-eden-data-formats",
        ):
            assert gate(key).runner == RUNNER_PYTHON
            assert gate(key).language != "python"

    def test_suffixes_follow_from_the_graded_language(self):
        for entry in GATES:
            assert entry.suffixes == EXPECTED_SUFFIXES[entry.language], entry.key

    def test_the_registry_carries_no_lefthook_glob(self):
        """Suffixes replaced globs outright. A glob is lefthook's vocabulary
        with lefthook's `**` semantics, and nothing installed in a consumer
        carries one any more."""
        assert not hasattr(Gate, "glob")
        assert "glob" not in Gate._fields

    def test_a_gate_that_needs_a_tool_declares_it(self):
        assert "shellcheck" in gate("lore-eden-sh-shellcheck").toolchains
        assert "ruff" in gate("lore-eden-py-complexity").toolchains
        assert "pylint" in gate("lore-eden-py-statements").toolchains
        assert gate("lore-eden-ts-organization").toolchains == ("node",)

    def test_an_unknown_key_is_refused_rather_than_returning_nothing(self):
        with pytest.raises(KeyError):
            gate("lore-eden-py-organisation")


class TestProfileMembershipIsComputedFromTheLanguage:
    """The ui-design hold, mechanised.

    Each assertion below fails if a gate is absent from the profile its
    language names, *and* if an extra one is present. Hand-listing a profile's
    gates is what let `ts` quietly hold the two CSS gates in the plan's table.
    """

    def test_the_seven_shipped_profiles_are_exactly_these(self):
        assert tuple(profiles.PROFILE_NAMES) == ("full", "precommit", "py", "ts", "css", "sh", "data")

    def test_docs_is_not_a_profile(self):
        assert "docs" not in profiles.PROFILES

    @pytest.mark.parametrize(("name", "size"), sorted(EXPECTED_PROFILE_SIZES.items()))
    def test_each_profile_selects_the_expected_number_of_gates(self, name, size):
        assert len(profiles.gates_for(name)) == size

    @pytest.mark.parametrize("name", sorted(EXPECTED_PROFILE_SIZES))
    def test_a_profiles_gate_set_equals_the_registry_gates_of_its_languages(self, name):
        """`languages_for` resolves "every language" against the registry rather
        than against a second hand-kept list, which is what lets `full` take a
        gate in a language nobody had thought of when `full` was written."""
        languages = profiles.languages_for(name)
        expected = {entry.key for entry in GATES if entry.language in languages}
        assert {entry.key for entry in profiles.gates_for(name)} == expected

    def test_full_and_precommit_declare_every_language_the_registry_has(self):
        every = {entry.language for entry in GATES}
        assert profiles.languages_for("full") == every
        assert profiles.languages_for("precommit") == every

    def test_ts_does_not_quietly_contain_a_css_gate(self):
        """The hold's own example wearing the other hat: a consumer reading
        "`ts` passed" must not have been handed CSS grading it did not ask for,
        and a `.css`-only change must have a profile whose name fits."""
        assert {entry.key for entry in profiles.gates_for("ts")} == {
            "lore-eden-ts-organization",
            "lore-eden-ts-silent-failures",
            "lore-eden-ts-ux-states",
            "lore-eden-ts-layering",
            "lore-eden-ts-primitive-census",
        }
        assert {entry.key for entry in profiles.gates_for("css")} == {
            "lore-eden-css-organization",
            "lore-eden-css-motion",
        }

    def test_py_does_not_quietly_contain_a_gate_that_grades_something_else(self):
        assert {entry.language for entry in profiles.gates_for("py")} == {"python"}

    def test_full_is_the_union_of_every_other_profile_and_the_whole_registry(self):
        union: set[str] = set()
        for name in profiles.PROFILE_NAMES:
            union |= {entry.key for entry in profiles.gates_for(name)}
        assert union == {entry.key for entry in GATES}
        assert {entry.key for entry in profiles.gates_for("full")} == union

    def test_every_gate_belongs_to_some_narrow_profile(self):
        """`sh` exists because the shell gate belonged to no narrow profile in
        the plan's table — a gate reachable only through `full` is a gate no
        cheap profile can ever report on."""
        narrow = [name for name in profiles.PROFILE_NAMES if profiles.is_narrow(name)]
        covered: set[str] = set()
        for name in narrow:
            covered |= {entry.key for entry in profiles.gates_for(name)}
        assert covered == {entry.key for entry in GATES}

    def test_precommit_is_not_narrow_because_its_gate_set_equals_full(self):
        assert not profiles.is_narrow("precommit")
        assert not profiles.is_narrow("full")

    def test_every_other_profile_is_narrow_by_subset_not_by_declaration(self):
        full = {entry.key for entry in profiles.gates_for("full")}
        for name in ("py", "ts", "css", "sh", "data"):
            assert {entry.key for entry in profiles.gates_for(name)} < full
            assert profiles.is_narrow(name)


class TestAddingAGateIsOneEditToTheRegistry:
    def test_a_synthetic_entry_leaves_every_existing_profiles_gate_set_unchanged(self):
        """Its language belongs to no profile, so nothing selects it — which is
        the honest answer, not a silent widening of `full`."""
        extended = (*GATES, synthetic_gate())
        for name in ("py", "ts", "css", "sh", "data", "precommit"):
            before = {entry.key for entry in profiles.gates_for(name)}
            after = {entry.key for entry in profiles.gates_for(name, gates=extended)}
            assert after == before, name

    def test_full_takes_it_because_full_declares_every_language(self):
        extended = (*GATES, synthetic_gate())
        selected = {entry.key for entry in profiles.gates_for("full", gates=extended)}
        assert "lore-eden-synthetic" in selected
        assert SYNTHETIC_LANGUAGE not in {entry.language for entry in GATES}
