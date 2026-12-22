"""A narrow profile says what it did not establish — generated, never written.

AC6 and design decision D4. The disclosure is computed as
``set(full) - set(profile)`` over each registry entry's `title`, so adding a
gate lengthens every narrow profile's disclosure in the same edit that adds it.
Hand-written prose is the exact drift AC3 exists to kill: it is correct on the
day it is written and silently wrong afterwards.

The failure this guards against is specific. A consumer runs `py`, sees a pass,
and reads it as "the gates passed" — when nine of the fifteen never ran.
"""

from __future__ import annotations

import io

import profiles
import pytest
from cli import run_plan
from gate_contract import Recorder, env, synthetic_gate, ticks
from plan import plan
from registry import GATES

#: `set(full) - set(py)`, in registry order. Spelled out rather than computed,
#: because a test that derives the expectation the same way the code does
#: asserts nothing about the answer.
PY_DOES_NOT_ESTABLISH = (
    "TypeScript organization guardrails",
    "TypeScript silently-caught failures",
    "TypeScript UX states",
    "TypeScript layering (primitive never imports an adapter)",
    "TypeScript primitive census (importers, allowlist, font-size burn-down)",
    "CSS organization guardrails",
    "CSS motion",
    "Shell script analysis (shellcheck)",
    "Configuration and lockfiles parse",
)


def _run(profile_name: str, *, results=None, surface: str = "ci") -> tuple[str, str, int]:
    """Run a profile's plan over a dispatcher that executes nothing."""
    out, err = io.StringIO(), io.StringIO()
    code = run_plan(
        plan(profile_name, env(surface)),
        dispatch=Recorder(results),
        clock=ticks(),
        out=out,
        err=err,
    )
    return out.getvalue(), err.getvalue(), code


class TestTheListIsGeneratedFromTheRegistry:
    def test_py_does_not_establish_the_nine_gates_it_does_not_run(self):
        assert profiles.does_not_establish("py") == PY_DOES_NOT_ESTABLISH

    def test_the_list_is_titles_and_every_title_comes_from_the_registry(self):
        titles = {entry.title for entry in GATES}
        for name in ("py", "ts", "css", "sh", "data"):
            assert set(profiles.does_not_establish(name)) <= titles

    @pytest.mark.parametrize(("name", "count"), [("py", 9), ("ts", 10), ("css", 13), ("sh", 14), ("data", 14)])
    def test_each_narrow_profile_discloses_the_rest_of_the_registry(self, name, count):
        assert len(profiles.does_not_establish(name)) == count

    def test_a_wide_profile_discloses_nothing_because_it_withholds_nothing(self):
        assert profiles.does_not_establish("full") == ()
        assert profiles.does_not_establish("precommit") == ()

    def test_no_profile_carries_hand_written_prose(self):
        """If a profile could declare its own disclosure, a gate added later
        would leave that sentence true-looking and wrong. The field must not
        exist for anyone to fill in."""
        fields = set(profiles.Profile._fields)
        assert fields & {"does_not_establish", "disclosure", "prose", "caveat"} == set()

    def test_adding_a_gate_lengthens_every_narrow_profiles_disclosure_by_one(self):
        extended = (*GATES, synthetic_gate(title="Synthetic gate"))
        for name in ("py", "ts", "css", "sh", "data"):
            before = profiles.does_not_establish(name)
            after = profiles.does_not_establish(name, gates=extended)
            assert len(after) == len(before) + 1, name
            assert "Synthetic gate" in after


class TestTheDisclosureIsPrintedWhereTheConsumerReadsIt:
    def test_a_narrow_profile_discloses_on_a_pass(self):
        """The case AC6 is about. A pass is exactly when a consumer stops
        reading, so this is the one place the disclosure cannot be omitted."""
        out, _, code = _run("py")
        assert code == 0
        assert "does NOT establish" in out
        for title in PY_DOES_NOT_ESTABLISH:
            assert title in out

    def test_a_narrow_profile_discloses_on_a_finding_too(self):
        out, _, code = _run("py", results={"lore-eden-py-organization": (True, 1)})
        assert code == 1
        assert "does NOT establish" in out

    def test_the_disclosure_names_how_many_gates_did_not_run(self):
        out, _, _ = _run("py")
        assert "9 gates not run" in out

    def test_the_disclosure_points_at_the_profile_that_would_establish_them(self):
        out, _, _ = _run("py")
        assert "--profile full" in out

    def test_a_wide_profile_prints_no_disclosure_at_all(self):
        """`precommit` selects every gate, so a disclosure for it would be an
        empty sentence — and an empty sentence reads like a withheld one."""
        out, _, code = _run("precommit", surface="hook")
        assert code == 0
        assert "does NOT establish" not in out

    def test_the_printed_titles_are_the_generated_ones_in_the_generated_order(self):
        out, _, _ = _run("py")
        positions = [out.index(title) for title in PY_DOES_NOT_ESTABLISH]
        assert positions == sorted(positions)
