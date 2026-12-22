"""The plan is printed before it is run, and the run executes that plan.

AC5 and design decisions D1, D2, D3, D7. One `plan()` object and one
`render_plan()`, so `--list` and `run` cannot drift: two formatters is two
lists, and the list that drifts is always the one nobody prints.

The trap this file is written against is named in the spec's risk register: a
test that re-derives the executed list by calling `plan()` a second time
asserts only that a pure function is pure. Every assertion below compares the
printed plan against what the **dispatcher was actually asked to run**.
"""

from __future__ import annotations

import io

from cli import run_plan
from gate_contract import Recorder, env, ticks
from plan import plan, render_plan


def _run(profile_name: str, *, surface: str = "ci", results=None):
    out, err = io.StringIO(), io.StringIO()
    recorder = Recorder(results)
    plan_object = plan(profile_name, env(surface))
    code = run_plan(plan_object, dispatch=recorder, clock=ticks(), out=out, err=err)
    return plan_object, recorder, out.getvalue(), err.getvalue(), code


class TestThePrintedPlanIsTheExecutedPlan:
    def test_the_dispatcher_was_asked_for_exactly_the_planned_keys_in_order(self):
        plan_object, recorder, _, _, _ = _run("full")
        assert recorder.dispatched == list(plan_object.keys)

    def test_every_planned_gate_appears_in_the_printed_header(self):
        plan_object, _, out, _, _ = _run("full")
        for key in plan_object.keys:
            assert key in out

    def test_nothing_the_plan_excluded_was_dispatched(self):
        plan_object, recorder, _, _, _ = _run("full", surface="ci")
        excluded = {item.key for item in plan_object.excluded}
        assert excluded.isdisjoint(recorder.dispatched)

    def test_a_narrow_profile_dispatches_only_its_own_gates(self):
        plan_object, recorder, _, _, _ = _run("css")
        assert recorder.dispatched == ["lore-eden-css-organization", "lore-eden-css-motion"]
        assert list(plan_object.keys) == recorder.dispatched

    def test_the_order_is_registry_order_and_therefore_deterministic(self):
        first = _run("full")[1].dispatched
        second = _run("full")[1].dispatched
        assert first == second


class TestListAndRunRenderTheSamePlan:
    def test_the_run_header_begins_with_the_list_rendering_byte_for_byte(self):
        """D1. Not "contains the same gates" — the same characters, because the
        AC5 test and consumers diff this text."""
        plan_object = plan("full", env("ci"))
        rendered = render_plan(plan_object)

        out = io.StringIO()
        run_plan(plan_object, dispatch=Recorder(), clock=ticks(), out=out, err=io.StringIO())

        assert out.getvalue().startswith(rendered)

    def test_the_plan_header_names_the_profile_the_environment_and_the_count(self):
        rendered = render_plan(plan("full", env("ci", platform="linux")))
        assert "full" in rendered
        assert "ci" in rendered
        assert "linux" in rendered
        assert "15 gates" in rendered

    def test_the_rendering_names_every_excluded_gate_and_why(self):
        """A gate selected out must be visible in the plan. Silently printing a
        shorter list is how a missing tool reads as a smaller job."""
        plan_object = plan("py", env(toolchains=("python3",)))
        rendered = render_plan(plan_object)
        assert "lore-eden-py-complexity" in rendered
        assert "ruff" in rendered

    def test_rendering_is_pure_and_repeatable(self):
        plan_object = plan("ts", env("ci"))
        assert render_plan(plan_object) == render_plan(plan_object)


class TestWhatGoesToWhichStream:
    def test_the_plan_the_verdicts_and_the_rollup_go_to_stdout(self):
        """D7: a consumer diffing `--list` reads stdout, so nothing structural
        may arrive on stderr on a clean run."""
        _, _, out, err, code = _run("ts")
        assert code == 0
        assert out.strip()
        assert err == ""

    def test_a_finding_still_leaves_the_plan_on_stdout(self):
        _, _, out, _, code = _run("ts", results={"lore-eden-ts-ux-states": (True, 1)})
        assert code == 1
        assert "lore-eden-ts-organization" in out


class TestEveryGateIsNamedBeforeItRunsAndCountedAfter:
    def test_a_start_line_precedes_each_gate(self):
        """D2. A gate that hangs has to be named on screen while it hangs, or
        the operator cannot say which one is stuck."""
        plan_object, _, out, _, _ = _run("css")
        for key in plan_object.keys:
            assert f"→ {key}" in out

    def test_the_rollup_counts_gates_that_ran_against_gates_planned(self):
        _, _, out, _, code = _run("css")
        assert code == 0
        assert "2 of 2 gates ran" in out

    def test_the_rollup_counts_a_finding_without_calling_the_run_a_pass(self):
        _, _, out, _, code = _run("css", results={"lore-eden-css-motion": (True, 1)})
        assert code == 1
        assert "1 failed" in out


class TestAGateThatPrintedNoVerdictIsNotAGateThatRan:
    """The workspace's standing learning, in this runner's terms: a dispatcher
    never reports a run passed for a gate that printed no verdict line. Exit 0
    after examining nothing is indistinguishable from a pass, so the roll-up
    refuses instead of reporting one."""

    SILENT = {"lore-eden-css-motion": (False, 0)}

    def test_the_run_refuses_rather_than_reporting_a_pass(self):
        _, _, _, _, code = _run("css", results=self.SILENT)
        assert code == 2

    def test_the_rollup_names_the_gate_that_said_nothing(self):
        _, _, out, err, _ = _run("css", results=self.SILENT)
        assert "lore-eden-css-motion" in out + err
        assert "no verdict" in out + err

    def test_a_silent_gate_that_exited_zero_is_still_not_a_pass(self):
        """The exact shape: exit 0, no output. Believing the exit code is the
        defect; the verdict line is the evidence."""
        _, _, out, _, code = _run("css", results=self.SILENT)
        assert code == 2
        assert "2 of 2 gates ran" not in out
