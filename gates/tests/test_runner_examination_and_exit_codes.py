"""What the runner does when it was asked to run and examined nothing.

The designed suite pins the five terminal states one at a time, each reached by
its own trigger. This file is written against the states it can reach by
**combining** them, and against the one the spec describes in prose and no test
drives: a profile that selected thirteen gates over a change set that narrows
every one of them to zero files.

Spec §0.2 consequence 3 is the whole reason the block stopped handing lefthook a
file list: *"A commit matching no gate still reaches the runner, so it can say
so by name instead of lefthook printing 'no files for inspection'."* Reaching
the runner is only half of that. The other half is what the runner then says —
and the standing workspace learning is that a gate which exits 0 after examining
nothing is indistinguishable from a gate that passed. Thirteen of them in a row
is the same defect thirteen times, printed as a clean roll-up.

The exit code for that case is **not** asserted here, deliberately: a docs-only
commit must stay committable, so demanding non-zero would break every README
change in this repository, and the specification's state table does not cover
it. What is asserted is that the run cannot be *read* as thirteen passes. The
exit-code question is carried to the implement stage as an open decision rather
than guessed at in an assertion.
"""

from __future__ import annotations

import io

import pytest
from cli import GateResult, run_plan
from gate_contract import Recorder, env, ticks
from plan import plan

#: A change set no registry gate grades. `.md` is in this repo's
#: `ungated_globs` by declaration, so this is the ordinary docs commit rather
#: than an exotic input.
UNGRADED = ("notes.md", "docs/design.md", "a/b/CHANGELOG.md")

#: One Python file, so exactly one of `full`'s thirteen gates has anything to
#: look at. The interesting number is the other twelve.
ONE_PYTHON_FILE = ("thing.py",)


def drive(profile_name, *, paths=None, results=None, surface="hook", step=1.0):
    """Run a profile's plan over a recorder, returning everything to assert on."""
    out, err = io.StringIO(), io.StringIO()
    recorder = Recorder(results)
    plan_object = plan(profile_name, env(surface))
    code = run_plan(
        plan_object,
        dispatch=recorder,
        paths=paths,
        clock=ticks(step),
        out=out,
        err=err,
    )
    return plan_object, recorder, out.getvalue(), err.getvalue(), code


class TestAGateIsNeverRunOverNothing:
    """Dispatching a gate with an empty file set is how `examined 0 file(s)`
    plus a pass gets printed. The gate is not wrong to say it — it was handed
    nothing — so the runner is the only place this can be stopped."""

    def test_no_gate_is_dispatched_with_an_empty_file_set(self):
        _, recorder, _, _, _ = drive("full", paths=UNGRADED)
        handed_nothing = sorted(key for key, files in recorder.files.items() if not files)
        assert handed_nothing == []

    def test_the_twelve_gates_with_nothing_to_look_at_are_not_dispatched(self):
        """One `.py` file against `full`. Only the Python gates have input, and
        a run that dispatched the other nine would print nine passes over a
        change none of them read."""
        _, recorder, _, _, _ = drive("full", paths=ONE_PYTHON_FILE)
        for key in recorder.dispatched:
            assert recorder.files[key], key

    def test_the_gate_that_did_have_input_still_ran(self):
        """The positive control. Without it, "dispatch nothing, ever" passes
        every assertion above."""
        _, recorder, _, _, _ = drive("full", paths=ONE_PYTHON_FILE)
        assert "lore-eden-py-organization" in recorder.dispatched
        assert recorder.files["lore-eden-py-organization"] == ["thing.py"]


class TestARunThatExaminedNothingCannotBeReadAsAPass:
    def test_it_does_not_report_every_planned_gate_as_having_run(self):
        """`13 of 13 gates ran` over a change set no gate grades is the
        sentence this whole ticket exists to make impossible."""
        _, _, out, err, _ = drive("full", paths=UNGRADED)
        assert "13 of 13 gates ran" not in out + err

    def test_it_says_that_nothing_was_examined(self):
        """By name, which is what lefthook's own "no files for inspection"
        could not do: the operator needs to know which profile looked and found
        nothing to look at."""
        _, _, out, err, _ = drive("full", paths=UNGRADED)
        text = out + err
        assert "0" in text
        assert "examined" in text.lower() or "nothing" in text.lower()

    def test_the_change_set_it_could_not_grade_is_identifiable(self):
        """A roll-up naming no file leaves the reader unable to tell a docs
        commit from a runner that broke."""
        _, _, out, err, _ = drive("full", paths=UNGRADED)
        assert any(name in out + err for name in ("notes.md", "3 file", "md"))

    def test_a_partial_examination_says_how_partial(self):
        """One `.py` file against `full`: six gates have input and seven do not.
        A roll-up reading `6 of 6` would be true of the gates that ran and
        false of the profile the consumer asked for."""
        _, recorder, out, err, _ = drive("full", paths=ONE_PYTHON_FILE)
        assert "13 of 13 gates ran" not in out + err
        assert len(recorder.dispatched) < 13


class TestTheExitCodeWhenMoreThanOneStateIsTrueAtOnce:
    """The designed suite reaches each terminal state through its own trigger.
    A real run reaches several: a gate finds something *and* another prints no
    verdict, and the runner must report the one that means less was
    established, not the one that sounds worse.
    """

    FINDING_AND_SILENCE = {
        "lore-eden-css-organization": (True, 1),
        "lore-eden-css-motion": (False, 0),
    }

    def test_a_finding_beside_a_silent_gate_refuses_rather_than_reporting_a_finding(self):
        """Exit 1 says "we examined your change and disliked it". That is a
        claim about the whole change set, and it is false when a gate did not
        run — so the refusal wins. Reporting 1 here hides the gate that said
        nothing behind a failure the reader will attribute to the finding."""
        _, _, _, _, code = drive("css", results=self.FINDING_AND_SILENCE)
        assert code == 2

    def test_both_facts_are_still_printed(self):
        """Whichever code wins, neither fact may be dropped: the finding is
        actionable and the silence is the reason the run established nothing."""
        _, _, out, err, _ = drive("css", results=self.FINDING_AND_SILENCE)
        text = out + err
        assert "lore-eden-css-organization" in text
        assert "lore-eden-css-motion" in text
        assert "no verdict" in text

    def test_an_interrupt_after_a_finding_is_still_an_interrupt(self):
        """130 outranks both: the run stopped, so even the finding it did print
        is a partial answer."""

        def dispatch(gate, files=()):
            if gate.key == "lore-eden-css-motion":
                raise KeyboardInterrupt
            return GateResult(key=gate.key, ran=True, exit_code=1)

        out, err = io.StringIO(), io.StringIO()
        code = run_plan(
            plan("css", env("ci")), dispatch=dispatch, clock=ticks(), out=out, err=err
        )
        assert code == 130
        assert "Nothing was established" in err.getvalue()


class TestWhereAnInterruptLands:
    """Mid-gate is covered by the designed suite. The first and last gate are
    the off-by-one ends of the same counter, and the count is the only thing
    telling the operator how much of the run to distrust."""

    def _interrupt_on(self, key: str):
        def dispatch(gate, files=()):
            if gate.key == key:
                raise KeyboardInterrupt
            return GateResult(key=gate.key, ran=True, exit_code=0)

        out, err = io.StringIO(), io.StringIO()
        code = run_plan(
            plan("css", env("ci")), dispatch=dispatch, clock=ticks(), out=out, err=err
        )
        return err.getvalue(), code

    def test_an_interrupt_before_the_first_gate_finished_reports_none_ran(self):
        err, code = self._interrupt_on("lore-eden-css-organization")
        assert code == 130
        assert "0 of 2 gates ran" in err

    def test_an_interrupt_in_the_last_gate_reports_the_ones_that_did(self):
        err, code = self._interrupt_on("lore-eden-css-motion")
        assert code == 130
        assert "1 of 2 gates ran" in err

    @pytest.mark.parametrize(
        "key", ["lore-eden-css-organization", "lore-eden-css-motion"]
    )
    def test_an_interrupt_never_reports_a_pass_wherever_it_lands(self, key):
        err, code = self._interrupt_on(key)
        assert code == 130
        assert "2 of 2 gates ran" not in err


class TestAGateThatCouldNotBeStartedAtAll:
    """Distinct from a gate that ran and found something, and from one that
    printed no verdict: the dispatcher itself failed — `node` was not where the
    environment said it was, the script was not shipped, the interpreter died.
    Swallowing it into a pass is the defect; so is a traceback, which tells the
    operator nothing they can act on.
    """

    def _raise_in(self, exception: Exception):
        def dispatch(gate, files=()):
            if gate.key == "lore-eden-css-motion":
                raise exception
            return GateResult(key=gate.key, ran=True, exit_code=0)

        out, err = io.StringIO(), io.StringIO()
        try:
            code = run_plan(
                plan("css", env("ci")), dispatch=dispatch, clock=ticks(), out=out, err=err
            )
        except type(exception):
            pytest.fail(
                "the dispatcher's failure propagated as a traceback; the runner "
                "has to name the gate it could not start"
            )
        return out.getvalue(), err.getvalue(), code

    def test_a_missing_executable_is_not_a_pass(self):
        _, _, code = self._raise_in(FileNotFoundError("node"))
        assert code != 0

    def test_it_names_the_gate_it_could_not_start(self):
        out, err, _ = self._raise_in(FileNotFoundError("node"))
        assert "lore-eden-css-motion" in out + err

    def test_it_reads_as_a_refusal_rather_than_as_a_finding(self):
        """The gate did not examine the change. Reporting 1 would put it in the
        same bucket as a rule the change actually broke."""
        _, _, code = self._raise_in(OSError("exec format error"))
        assert code == 2


class TestAZeroGatePlanRefusesAtTheSeamNotOnlyAtTheCommandLine:
    """`plan()` returns a plan with no keys rather than raising — the
    environment-selection suite asserts exactly that for a consumer declaring
    no shellcheck. So the refusal has to live in `run_plan`, and a caller
    reaching the seam directly must not get a pass out of it."""

    def test_running_a_plan_with_no_gates_refuses(self):
        plan_object = plan("sh", env("ci", toolchains=("python3",)))
        assert plan_object.keys == ()

        out, err = io.StringIO(), io.StringIO()
        code = run_plan(
            plan_object, dispatch=Recorder(), clock=ticks(), out=out, err=err
        )
        assert code == 2

    def test_it_dispatches_nothing(self):
        recorder = Recorder()
        run_plan(
            plan("sh", env("ci", toolchains=("python3",))),
            dispatch=recorder,
            clock=ticks(),
            out=io.StringIO(),
            err=io.StringIO(),
        )
        assert recorder.dispatched == []


class TestTheSameRunTwiceProducesTheSameBytes:
    """The clock is injected so this is answerable at all. A run whose output
    differs between identical inputs cannot be diffed, and AC5's whole claim is
    that `--list` and `run` print the same characters."""

    def test_two_identical_passes_are_byte_identical(self):
        first = drive("css")[2]
        second = drive("css")[2]
        assert first == second

    def test_two_identical_refusals_are_byte_identical(self):
        first = drive("css", results={"lore-eden-css-motion": (False, 0)})
        second = drive("css", results={"lore-eden-css-motion": (False, 0)})
        assert (first[2], first[3], first[4]) == (second[2], second[3], second[4])

    def test_a_slower_clock_changes_only_the_elapsed_numbers(self):
        """Pinning that the clock is the *only* source of variation: if
        anything else in the line moved, these would differ by more than
        digits."""
        fast = drive("css", step=1.0)[2]
        slow = drive("css", step=2.0)[2]
        strip = str.maketrans("", "", "0123456789.")
        assert fast.translate(strip) == slow.translate(strip)
