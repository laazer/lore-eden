"""Properties of the registry, not its contents.

`test_registry.py` asserts what the thirteen entries say today, which is the
right question for a table read out of `MANAGED_GATES`. This file asks the
questions that stay true after somebody adds the fourteenth: can two entries
collide, can a caller edit the table, and does passing `gates=` to one call
change the answer the next call gives?

The last one is the quiet one. Every surface in this ticket takes an optional
`gates=` override so the suite can exercise a synthetic entry, and the obvious
way to make `gates_for` and `does_not_establish` cheap is to memoise them on the
profile name. Memoising a function whose answer depends on an argument you left
out of the key means the first test to pass an override poisons every later
caller — and because the suite's own synthetic tests run in file order, the
symptom is a failure somewhere else entirely.
"""

from __future__ import annotations

import profiles
import pytest
from gate_contract import env, synthetic_gate
from plan import plan
from registry import GATES, Gate, gate
from repo_paths import PACKAGE_DIR


class TestNoTwoEntriesCanCollide:
    def test_every_key_is_unique(self):
        """Two entries under one key makes `gate(key)` answer with whichever
        happens to be first, and a plan dispatch the gate twice."""
        keys = [entry.key for entry in GATES]
        assert sorted(keys) == sorted(set(keys))

    def test_every_script_is_named_by_exactly_one_entry(self):
        """Two entries running one script is that script run twice over the
        same files, reporting every finding twice."""
        scripts = [entry.script for entry in GATES]
        assert sorted(scripts) == sorted(set(scripts))

    def test_every_title_is_unique_and_not_empty(self):
        """D4's disclosure is a list of titles. Two gates sharing one makes a
        narrow profile's "does not establish" list shorter than the set of
        gates it did not run, which under-states exactly the thing AC6 is
        about."""
        titles = [entry.title for entry in GATES]
        assert all(title.strip() for title in titles)
        assert sorted(titles) == sorted(set(titles))

    def test_every_key_carries_the_library_prefix(self):
        """A consumer sees these in a plan beside their own tooling's output."""
        assert [entry.key for entry in GATES if not entry.key.startswith("lore-eden-")] == []

    def test_no_script_reaches_outside_the_package_directory(self):
        """`script` is joined onto the installed package directory, so a `..`
        or an absolute path is a file the wheel cannot ship and the registry
        claims to run."""
        for entry in GATES:
            assert ".." not in entry.script, entry.key
            assert "/" not in entry.script, entry.key
            assert (PACKAGE_DIR / entry.script).resolve().parent == PACKAGE_DIR.resolve()


class TestTheTableCannotBeEditedByItsReaders:
    """Thirteen gates, six surfaces reading them, one process. A mutable table
    is a table the first caller can rewrite for everyone after it."""

    def test_the_registry_itself_is_a_tuple(self):
        assert not hasattr(GATES, "append")

    def test_an_entry_refuses_assignment(self):
        with pytest.raises((AttributeError, TypeError)):
            GATES[0].key = "lore-eden-something-else"  # type: ignore[misc]

    @pytest.mark.parametrize("field", ["suffixes", "platforms", "toolchains"])
    def test_every_sequence_field_is_immutable(self, field):
        """A list default shared between entries is the classic version of
        this: one caller's `.append` adds a suffix to every gate at once."""
        for entry in GATES:
            value = getattr(entry, field)
            assert not hasattr(value, "append"), f"{entry.key}.{field}"

    def test_an_entry_is_hashable_so_it_can_key_a_result_map(self):
        assert len(set(GATES)) == len(GATES)


class TestTheLookupIsExact:
    """`gate()` raising on an unknown key is asserted elsewhere. These are the
    near-misses a config file or an argv actually produces."""

    @pytest.mark.parametrize(
        "key",
        [
            "lore-eden-py-organization ",
            " lore-eden-py-organization",
            "LORE-EDEN-PY-ORGANIZATION",
            "lore_eden_py_organization",
            "py-organization",
            "",
        ],
    )
    def test_a_near_miss_raises_rather_than_resolving(self, key):
        """A silently-resolved typo is how an `excluded_gates` entry excludes
        the wrong gate, or nothing at all."""
        with pytest.raises(KeyError):
            gate(key)

    def test_the_exact_key_still_resolves(self):
        assert gate("lore-eden-py-organization").key == "lore-eden-py-organization"


class TestAnOverrideDoesNotOutliveItsCall:
    """The memoisation trap. Each of these calls the override *first* and the
    plain form *second*, which is the order that fails if the override's result
    was cached under the profile name alone."""

    EXTRA = synthetic_gate()

    def test_profile_membership_is_unchanged_after_an_override(self):
        extended = (*GATES, self.EXTRA)
        with_extra = {entry.key for entry in profiles.gates_for("full", gates=extended)}
        without = {entry.key for entry in profiles.gates_for("full")}

        assert "lore-eden-synthetic" in with_extra
        assert "lore-eden-synthetic" not in without

    def test_the_disclosure_is_unchanged_after_an_override(self):
        before = profiles.does_not_establish("py")
        profiles.gates_for("full", gates=(*GATES, self.EXTRA))
        assert profiles.does_not_establish("py") == before

    def test_planning_with_an_override_does_not_edit_the_registry(self):
        length = len(GATES)
        plan("full", env("ci"), gates=(*GATES, self.EXTRA))
        assert len(GATES) == length
        assert "lore-eden-synthetic" not in {entry.key for entry in GATES}

    def test_the_next_plan_is_the_ordinary_one(self):
        plan("full", env("ci"), gates=(*GATES, self.EXTRA))
        assert len(plan("full", env("ci")).keys) == 13

    def test_the_answer_does_not_depend_on_which_was_asked_for_first(self):
        """Order-dependency stated as a property: each call's answer is its
        own, whichever came before it."""
        extended = (*GATES, self.EXTRA)
        override_first = len(profiles.gates_for("full", gates=extended))
        plain_after = len(profiles.gates_for("full"))
        plain_first = len(profiles.gates_for("full"))
        override_after = len(profiles.gates_for("full", gates=extended))

        assert plain_first == plain_after == 13
        assert override_first == override_after == 14


class TestAPlanNeverRunsOneGateTwice:
    """A duplicate reaching the registry — two entries added in one merge, or a
    `gates=` override built by concatenation — must not become two dispatches.
    Twice over the same files is twice the findings, and the operator reads the
    second copy as a second problem."""

    def test_a_duplicated_entry_does_not_produce_a_duplicated_plan_key(self):
        duplicated = (*GATES, gate("lore-eden-py-organization"))
        keys = plan("py", env("ci"), gates=duplicated).keys
        assert len(keys) == len(set(keys))

    def test_a_genuine_second_gate_in_the_same_language_is_not_swallowed(self):
        """The control: deduplication is on the *key*. Without it, "dedupe
        everything" would pass the assertion above by dropping real gates."""
        twin = synthetic_gate(key="lore-eden-synthetic-two", language="python")
        keys = plan("py", env("ci"), gates=(*GATES, twin)).keys
        assert "lore-eden-synthetic-two" in keys


class TestTheGateTypeDeclaresExactlyTheFieldsEverySurfaceReads:
    """A field added without a reader is dead weight; a reader with no field is
    an `AttributeError` at the one moment nobody is watching — inside a consumer
    repository's pre-commit hook."""

    EXPECTED = {"key", "title", "runner", "script", "language", "suffixes", "platforms", "toolchains"}

    def test_the_fields_are_exactly_these(self):
        assert set(Gate._fields) == self.EXPECTED

    def test_the_replaced_glob_field_is_gone_rather_than_deprecated(self):
        """A `glob` left in place beside `suffixes` is two answers to one
        question, and lefthook's semantics are the answer nobody wanted."""
        assert "glob" not in Gate._fields
        assert "globs" not in Gate._fields
