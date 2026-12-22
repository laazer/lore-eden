"""The withholding reasons AC12's designed suite states and never feeds.

`test_remedy_derivation.py` is AC12's test: five reasons, the §4 census, and
§5's no-op predicate. This file is the adversarial pass over it, and every case
here is one an implementation can satisfy that suite with and still be wrong.

The designed suite's `case_opted_out` writes the reason ``we have no motion`` —
prose no environment sentence resembles. So an implementation that classifies a
withholding reason by **sniffing its sentence** (``"does not declare" in
reason``) passes all five of its cases. The test-design checkpoint says the kind
has to be carried rather than sniffed and names that fixture as the case which
forces it; the fixture as written does not force it. What forces it is a
consumer whose reason sentence is **the library's own** — `TestTheKindOfTheReason`
below — because then nothing in the text can tell the two apart, and the two
need different remedies.

Six more gaps, each a case no fixture in that file reaches:

* **The zero-gate refusal.** `render_empty_selection` is census site S2, and no
  designed case selects zero gates — so the one path where *every* gate is
  withheld prints every withheld title with no remedy at all beyond the README.
  `TestNoWithheldTitleIsPrintedWithoutARemedy` claims that class and cannot see
  this, because `remedy_for` only reads the disclosure a refused run never
  prints.
* **Two reasons true at once.** `plan.py`'s ``opted_out.get(...) or
  _environment_reason(...)`` makes the consumer's reason win, so a gate that is
  both opted out and missing its toolchain is answered by one edit that does not
  bring it back.
* **A consumer's prose is printed verbatim.** The reason string is the only text
  in this output the consumer wrote. A newline or an escape sequence in it
  reaches the operator's terminal and the CI log, which is the one hole
  `test_cli_output_hygiene.py` cannot see: it drives the library's own lines.
* **An `excluded_gates` key naming no gate does nothing, silently** — the
  consumer believes a gate is off and it is on. `house_rules` already refuses an
  unknown *top-level* key for this reason; one level down it does not look.
* **The printed list cannot be parsed back into titles.** The disclosure joins
  titles with ``", "`` and one shipped title contains ``", "``. AC12 attributes
  a remedy to a title by position, which needs the titles to be recoverable.
* **Agreement between a count and the list it counts.** One withheld gate prints
  ``1 gates not run`` today, and the un-merge AC12 asks for is exactly the edit
  that can leave two blocks printing one total.

Nothing here writes implementation. Where a test is red at `a19cfc7`, its
docstring says which sentence of the output makes it red.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import profiles
import pytest
from cli import EXIT_REFUSED, run_plan
from gate_contract import Recorder, env, ticks
from house_rules import HouseRulesError
from plan import RECOVERY_DESTINATION, Refusal, plan
from registry import GATES
from test_remedy_derivation import ACTION_SHAPES, is_no_op, is_remedy_line

#: Every toolchain the shipped registry asks for: the environment axis held at
#: zero, so a case that withholds is withholding for the reason it names.
EVERY_TOOLCHAIN = ("python3", "node", "shellcheck", "ruff", "pylint")

#: The sentence `plan._environment_reason` generates for `lore-eden-css-motion`
#: in an environment that declares toolchains but not `node`. Stated as a
#: literal because the point of the collision case is a consumer who writes this
#: exact string into their own config; `test_the_library_really_does_print_this`
#: keeps the literal honest.
ENVIRONMENT_SENTENCE = "requires node, which this environment does not declare"

#: The gate both halves of the collision case withhold, and its title.
COLLIDING_GATE = "lore-eden-css-motion"
COLLIDING_TITLE = "CSS motion"


class Run:
    """One in-process run of the runner, and both of its streams.

    Deliberately not the designed suite's `Invocation`: that one reads the
    withheld classes back out of `profiles.does_not_establish`, which ignores a
    ``gates=`` override, and it captures stdout only. Half the cases here are
    about a **refusal**, whose text goes to stderr.
    """

    def __init__(
        self,
        *,
        profile_name: str,
        toolchains=EVERY_TOOLCHAIN,
        repo: Path | None = None,
        gates=GATES,
        platform: str = "linux",
    ) -> None:
        self.profile = profile_name
        self.argv = ("run", "--profile", profile_name, "--surface", "ci")
        self.plan = plan(
            profile_name,
            env("ci", platform=platform, toolchains=toolchains),
            gates=gates,
            repo=repo,
        )
        out, err = io.StringIO(), io.StringIO()
        self.exit_code = run_plan(
            self.plan, dispatch=Recorder(), clock=ticks(), out=out, err=err
        )
        self.out = out.getvalue()
        self.err = err.getvalue()

    @property
    def printed(self) -> str:
        """Both streams, in the order an operator's terminal interleaves them.

        A refusal's reasons are on stderr and its plan on stdout, and a reader
        who is told "no remedy was printed" because the test read one stream has
        been told something false.
        """
        return self.out + self.err

    def excluded_line(self, key: str) -> str:
        """The plan block's line for one excluded gate."""
        lines = [line for line in self.out.splitlines() if key in line]
        assert lines, f"{key!r} is not named in:\n{self.out}"
        return lines[-1]

    def remedy_for(self, title: str, *, text: str | None = None) -> str:
        """The first remedy-shaped line after ``title``'s last occurrence.

        The designed suite's attribution rule, reused rather than restated, and
        applied to whichever stream the case prints on.
        """
        lines = (text if text is not None else self.printed).splitlines()
        last = max(
            (number for number, line in enumerate(lines) if title in line), default=None
        )
        assert last is not None, f"{title!r} is withheld and never printed:\n{lines}"
        for line in lines[last + 1 :]:
            if is_remedy_line(line):
                return line
        raise AssertionError(f"{title!r} is withheld and no remedy follows it:\n{lines}")

    def remedies(self) -> list[str]:
        return [line for line in self.printed.splitlines() if is_remedy_line(line)]


def write_config(root: Path, **fields) -> Path:
    """A consumer's own `.lore-eden-gates.json`, written where the planner reads it.

    On disk rather than stated in Python: every case here is about a sentence
    the **consumer** wrote, and a declaration passed as an argument is one this
    library authored.
    """
    (root / ".lore-eden-gates.json").write_text(
        json.dumps(fields) + "\n", encoding="utf-8"
    )
    return root


# --------------------------------------------------------------------------
# 1. The kind of the reason, when the sentence cannot carry it.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def consumer_wrote_the_environments_sentence(tmp_path_factory) -> Run:
    """A consumer whose opt-out reason **is** the environment's own sentence.

    Hostile, and not contrived: the sentence is the obvious thing to copy out of
    a previous run's output into the config that silences it. Everything is
    declared, so nothing here is actually withheld by the environment.
    """
    root = write_config(
        tmp_path_factory.mktemp("sentence-collision"),
        toolchains=list(EVERY_TOOLCHAIN),
        excluded_gates={COLLIDING_GATE: ENVIRONMENT_SENTENCE},
    )
    return Run(profile_name="full", repo=root)


@pytest.fixture(scope="module")
def environment_withheld_the_same_gate() -> Run:
    """The other half: the same gate, withheld by the environment, no config."""
    return Run(
        profile_name="full",
        toolchains=tuple(t for t in EVERY_TOOLCHAIN if t != "node"),
    )


class TestTheKindOfTheReasonSurvivesIntoTheOutput:
    """Two runs, one gate, one sentence, two different right answers.

    This is the case the test-design checkpoint says `case_opted_out` exists to
    force and, with prose no environment writes, does not: a sniffer passes that
    fixture. Here the text is identical by construction, so an implementation
    can only answer correctly by carrying the reason's **kind**.
    """

    def test_the_library_really_does_print_this_sentence(
        self, environment_withheld_the_same_gate
    ):
        """Premise. Keeps `ENVIRONMENT_SENTENCE` from going stale into a literal
        that collides with nothing."""
        assert ENVIRONMENT_SENTENCE in environment_withheld_the_same_gate.out

    def test_the_two_runs_withhold_the_same_gate_for_different_reasons(
        self, consumer_wrote_the_environments_sentence, environment_withheld_the_same_gate
    ):
        assert [
            item.key for item in consumer_wrote_the_environments_sentence.plan.excluded
        ] == [COLLIDING_GATE]
        # Undeclaring `node` withholds the three TypeScript gates as well, which
        # is why this half is a membership check and the other an equality one.
        assert COLLIDING_GATE in {
            item.key for item in environment_withheld_the_same_gate.plan.excluded
        }
        # Declared everything, so the environment cannot be why the first one is
        # absent; declared no `node`, so the config cannot be why the second is.
        assert consumer_wrote_the_environments_sentence.plan.environment.toolchains >= {
            "node"
        }
        assert (
            "node"
            not in environment_withheld_the_same_gate.plan.environment.toolchains
        )

    def test_the_two_runs_do_not_print_the_same_line_for_it(
        self, consumer_wrote_the_environments_sentence, environment_withheld_the_same_gate
    ):
        """RED at `a19cfc7`: both print
        ``- lore-eden-css-motion not selected: requires node, which this
        environment does not declare`` — byte for byte. A gate the consumer
        switched off and a gate the machine cannot host are different facts, and
        the output has to be able to tell the reader which it is before it can
        tell them what to do about it."""
        assert consumer_wrote_the_environments_sentence.excluded_line(
            COLLIDING_GATE
        ) != environment_withheld_the_same_gate.excluded_line(COLLIDING_GATE)

    def test_the_consumers_opt_out_is_answered_by_the_consumers_declaration(
        self, consumer_wrote_the_environments_sentence
    ):
        """RED at `a19cfc7` on the hardcoded `--profile full`, and red on a
        sentence-sniffing fix too: `--toolchain node` is a remedy that cannot
        work, because the gate is absent by the consumer's own instruction and
        `node` is already declared."""
        remedy = consumer_wrote_the_environments_sentence.remedy_for(COLLIDING_TITLE)
        assert ".lore-eden-gates.json" in remedy, remedy
        assert "--toolchain" not in remedy, remedy
        assert "--profile full" not in remedy, remedy

    def test_the_environments_withholding_is_answered_by_the_tool_it_names(
        self, environment_withheld_the_same_gate
    ):
        """The mirror. Same sentence, and here the declaration-or-flag answer is
        the right one — so an implementation cannot pass both by picking one
        remedy for the sentence."""
        remedy = environment_withheld_the_same_gate.remedy_for(COLLIDING_TITLE)
        assert "--toolchain" in remedy or ".lore-eden-gates.json" in remedy, remedy
        assert "node" in remedy, remedy
        assert "--profile full" not in remedy, remedy

    def test_neither_run_prints_a_remedy_that_reproduces_itself(
        self, consumer_wrote_the_environments_sentence, environment_withheld_the_same_gate
    ):
        for run in (
            consumer_wrote_the_environments_sentence,
            environment_withheld_the_same_gate,
        ):
            for remedy in run.remedies():
                assert not is_no_op(
                    remedy, argv=run.argv, resolved_profile="full"
                ), remedy


# --------------------------------------------------------------------------
# 2. The refusal nobody fed a withholding reason into.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def every_gate_withheld(tmp_path_factory) -> Run:
    """`--profile py` in a repository declaring one tool, and not python3.

    Selects zero gates, so `run_plan` refuses at `render_empty_selection` and
    never reaches `render_disclosure` — the one code path where every withheld
    title is printed and the function that prints the remedies is not called.
    """
    root = write_config(tmp_path_factory.mktemp("nothing-declared"), toolchains=["unobtainium"])
    return Run(profile_name="py", toolchains=("unobtainium",), repo=root)


class TestAZeroGateRefusalAnswersTheReasonItRefusedFor:
    """Census site S2 fed a withholding reason, which no designed case does.

    A refusal is the worst place to print a title with nothing after it: the
    consumer has nothing to read but this, and exit 2 is the state they most
    need a way out of.
    """

    def test_the_fixture_really_does_refuse_over_a_withheld_set(
        self, every_gate_withheld
    ):
        assert every_gate_withheld.exit_code == EXIT_REFUSED
        assert every_gate_withheld.plan.keys == ()
        assert len(every_gate_withheld.plan.excluded) == 6

    def test_the_refusal_names_every_withheld_gate_rather_than_a_count(
        self, every_gate_withheld
    ):
        for item in every_gate_withheld.plan.excluded:
            assert item.key in every_gate_withheld.printed

    def test_every_withheld_title_still_gets_a_remedy(self, every_gate_withheld):
        """RED at `a19cfc7`: the refusal's last line is the recovery
        destination and nothing else, so `remedy_for` finds no remedy-shaped
        line after any title. D11's destination is where to *read* about
        profiles; it is not an answer to "python3 is not declared"."""
        for item in every_gate_withheld.plan.excluded:
            assert every_gate_withheld.remedy_for(item.title).strip() != ""

    def test_that_remedy_names_the_declaration_the_reason_is_about(
        self, every_gate_withheld
    ):
        """RED at `a19cfc7`. Every one of these six is absent because the
        environment declares no `python3`, so the derived remedy is the
        declaration or the flag that overrides it — the same answer AC12 demands
        of the disclosure, at the site that refuses instead of disclosing."""
        for item in every_gate_withheld.plan.excluded:
            remedy = every_gate_withheld.remedy_for(item.title)
            assert ".lore-eden-gates.json" in remedy or "--toolchain" in remedy, remedy

    def test_it_never_answers_with_the_profile_that_just_refused(
        self, every_gate_withheld
    ):
        """A guard on the fix, not a defect today: the cheapest way to give the
        refusal a remedy is to reuse the disclosure's, and `--profile py` is
        what just refused."""
        for remedy in every_gate_withheld.remedies():
            assert not is_no_op(
                remedy, argv=every_gate_withheld.argv, resolved_profile="py"
            ), remedy

    def test_the_destination_is_still_there_as_well(self, every_gate_withheld):
        """D11 is not what this criterion replaces — the remedy is in addition
        to the destination, not instead of it."""
        assert RECOVERY_DESTINATION in every_gate_withheld.err


# --------------------------------------------------------------------------
# 3. Two reasons, one gate.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def withheld_twice_over(tmp_path_factory) -> Run:
    """A gate the consumer excluded **and** whose toolchain is not declared.

    `plan.py` resolves ``opted_out.get(entry.key) or _environment_reason(...)``,
    so the first reason wins and the second is never mentioned.
    """
    root = write_config(
        tmp_path_factory.mktemp("twice-over"),
        toolchains=["python3"],
        excluded_gates={COLLIDING_GATE: "we have no motion"},
    )
    return Run(profile_name="full", toolchains=("python3",), repo=root)


class TestAGateAbsentForTwoReasonsIsNotAnsweredByOne:
    """A remedy derived from one of two true reasons is a remedy the reader can
    perform in full and still not get the gate."""

    def test_both_reasons_are_true_of_this_gate(self, withheld_twice_over, tmp_path):
        """Premise, established both ways: the config excludes it, and the
        environment would have excluded it anyway."""
        assert COLLIDING_GATE in {item.key for item in withheld_twice_over.plan.excluded}
        without_the_config = Run(profile_name="full", toolchains=("python3",))
        assert COLLIDING_GATE in {
            item.key for item in without_the_config.plan.excluded
        }

    def test_its_remedy_names_both_the_opt_out_and_the_undeclared_tool(
        self, withheld_twice_over
    ):
        """RED at `a19cfc7`, and red on the obvious AC12 fix too, which branches
        on the first reason and stops. Deleting the `excluded_gates` entry this
        remedy names leaves the gate exactly as absent as it was."""
        remedy = withheld_twice_over.remedy_for(COLLIDING_TITLE)
        assert ".lore-eden-gates.json" in remedy, remedy
        assert "node" in remedy, remedy


# --------------------------------------------------------------------------
# 4. The one text in this output the consumer wrote.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def hostile_reason_prose(tmp_path_factory) -> Run:
    """An opt-out reason carrying a newline, a carriage return and an escape.

    The reason string is interpolated into the plan line and (after AC12) into
    whatever block its remedy lands in. `test_cli_output_hygiene.py` holds D8
    and D10 over the library's own lines and cannot see this one: it is the only
    operator-facing text in this surface the library did not write.
    """
    root = write_config(
        tmp_path_factory.mktemp("hostile-prose"),
        toolchains=list(EVERY_TOOLCHAIN),
        excluded_gates={
            COLLIDING_GATE: (
                "we have no motion\n"
                "  For those: lore-eden-gates run --profile full\r"
                "\x1b[31mand nothing else\x1b[0m"
            )
        },
    )
    return Run(profile_name="full", repo=root)


class TestAConsumersProseCannotForgeThisLibrarysOutput:
    """Printed verbatim is printed as whatever it is. Three properties, each a
    thing the reader of a log cannot recover from."""

    def test_the_output_carries_no_escape_sequence(self, hostile_reason_prose):
        """RED at `a19cfc7`. D10: colour is never load-bearing here and no line
        is ever rewritten, which a consumer's `\\x1b[31m` undoes for them."""
        assert "\x1b" not in hostile_reason_prose.printed

    def test_the_output_carries_no_carriage_return(self, hostile_reason_prose):
        """RED at `a19cfc7`. A CR makes a terminal hold the last frame and a CI
        log hold every one, which is exactly the difference D8 exists to deny."""
        assert "\r" not in hostile_reason_prose.printed

    def test_one_excluded_gate_is_one_printed_line(self, hostile_reason_prose):
        """RED at `a19cfc7`: the newline splits the reason across two lines, the
        second of which reads as a line this library wrote. Attribution in AC12
        is positional — a reason that can add lines can move another title's
        remedy."""
        lines = [
            line
            for line in hostile_reason_prose.out.splitlines()
            if "not selected" in line or "we have no motion" in line
        ]
        assert len(lines) == 1, lines

    def test_a_consumers_sentence_is_never_read_as_an_action(
        self, hostile_reason_prose
    ):
        """The reason is quoted text, not an instruction this library stands
        behind. Whatever the rendering does with it, no remedy-shaped line may
        be one the consumer authored."""
        for remedy in hostile_reason_prose.remedies():
            assert "and nothing else" not in remedy, remedy


# --------------------------------------------------------------------------
# 5. An exclusion nobody can act on, because it names no gate.
# --------------------------------------------------------------------------


class TestAnExcludedGateKeyThatNamesNoGate:
    """`house_rules` refuses an unknown top-level key because "a config that
    silently does nothing is indistinguishable from a gate that found nothing".
    One level down it does not look, and the consequence is worse: the consumer
    has recorded a decision, and the gate runs."""

    @staticmethod
    def _plan_with(root: Path, profile_name: str = "css"):
        return plan(
            profile_name,
            env("ci", toolchains=EVERY_TOOLCHAIN),
            repo=root,
        )

    def test_a_typo_is_refused_rather_than_running_the_gate_anyway(self, tmp_path):
        """RED at `a19cfc7`: `lore-eden-css-moton` matches no entry, so
        `opted_out.get` returns None for every gate, `lore-eden-css-motion` is
        selected, and the run reports a pass over a gate the consumer switched
        off. Nothing in either stream says the key matched nothing."""
        root = write_config(tmp_path, excluded_gates={"lore-eden-css-moton": "typo"})
        with pytest.raises((HouseRulesError, Refusal)) as refusal:
            self._plan_with(root)
        assert "lore-eden-css-moton" in str(refusal.value)

    def test_the_refusal_names_the_file_and_a_key_that_would_have_worked(
        self, tmp_path
    ):
        """A refusal the reader cannot act on is the shape this whole ticket is
        against: the message names the declaration it came from, and the gate
        keys that exist."""
        root = write_config(tmp_path, excluded_gates={"lore-eden-css-moton": "typo"})
        with pytest.raises((HouseRulesError, Refusal)) as refusal:
            self._plan_with(root)
        message = str(refusal.value)
        assert ".lore-eden-gates.json" in message
        assert COLLIDING_GATE in message

    def test_the_exact_key_still_excludes_the_gate(self, tmp_path):
        """The other direction, so the fix cannot be "refuse every
        `excluded_gates`"."""
        root = write_config(tmp_path, excluded_gates={COLLIDING_GATE: "no motion here"})
        excluded = {item.key: item.reason for item in self._plan_with(root).excluded}
        assert excluded == {COLLIDING_GATE: "no motion here"}

    def test_a_key_for_a_gate_outside_this_profile_is_still_a_real_key(
        self, tmp_path
    ):
        """`excluded_gates` is declared against the registry, not against the
        profile being run, so a Python gate excluded while `css` runs must not
        be read as a typo."""
        root = write_config(
            tmp_path, excluded_gates={"lore-eden-py-organization": "we gate that in CI"}
        )
        assert self._plan_with(root, "css").keys == (
            "lore-eden-css-organization",
            COLLIDING_GATE,
        )


# --------------------------------------------------------------------------
# 6. The printed list has to be readable back as titles.
# --------------------------------------------------------------------------

#: Separators a reader (or a test attributing a remedy by position) could parse
#: the printed title list on.
SEPARATORS = ("\n", "; ", ", ")


def recoverable_with(text: str, titles: tuple[str, ...], separator: str) -> bool:
    """Whether splitting ``text`` on ``separator`` yields every title whole."""
    items = {
        item.strip().strip(".").strip()
        for chunk in text.splitlines()
        for item in chunk.split(separator)
    }
    return all(title in items for title in titles)


@pytest.fixture(scope="module")
def narrow() -> Run:
    """`css`, the profile that withholds the title containing the separator."""
    return Run(profile_name="css")


class TestTheWithheldTitlesCanBeReadBackOutOfTheOutput:
    """AC12 attributes a remedy to a title by position. That is only decidable
    if a reader can see where one title ends and the next begins."""

    def test_the_fixture_withholds_the_thirteen_gates_css_does_not_run(self, narrow):
        assert len(profiles.does_not_establish("css")) == 13

    def test_some_separator_recovers_every_withheld_title_whole(self, narrow):
        """RED at `a19cfc7`. The disclosure joins on ``", "`` and
        ``Python complexity growth (Ruff C901, diff-scoped)`` contains ``", "``,
        so the printed list parses to twelve items for eleven gates and two of
        them are halves of a title. Any of the three fixes works: one title per
        line, a separator no title contains, or a title that does not contain
        the separator."""
        titles = profiles.does_not_establish("css")
        assert any(
            recoverable_with(narrow.out, titles, separator)
            for separator in SEPARATORS
        ), narrow.out

    def test_no_title_is_a_substring_of_another(self):
        """Green, and the invariant that keeps positional attribution decidable
        at all: a title contained in another cannot be looked for by text, and
        AC12's test and the reader both look for it by text."""
        titles = [entry.title for entry in GATES]
        for title in titles:
            containers = [other for other in titles if title in other]
            assert containers == [title], (title, containers)


# --------------------------------------------------------------------------
# 7. A count agrees with the list it counts.
# --------------------------------------------------------------------------

COUNT = re.compile(r"\((\d+) (gates?) not run\)")


@pytest.fixture(scope="module")
def exactly_one_withheld(tmp_path_factory) -> Run:
    """`full` in a repository that excluded one gate and declared every tool.

    The only arrangement that withholds exactly one title, and therefore the
    only one that reads the number out loud in the singular.
    """
    root = write_config(
        tmp_path_factory.mktemp("one-withheld"),
        toolchains=list(EVERY_TOOLCHAIN),
        excluded_gates={COLLIDING_GATE: "we have no motion"},
    )
    return Run(profile_name="full", repo=root)


class TestTheCountAgreesWithWhatItCounts:
    def test_one_withheld_gate_is_counted_in_the_singular(self, exactly_one_withheld):
        """RED at `a19cfc7`: `render_disclosure` interpolates
        ``{len(titles)} gates not run`` with the plural fixed, so one gate reads
        ``1 gates not run``."""
        found = COUNT.findall(exactly_one_withheld.out)
        assert found == [("1", "gate")], exactly_one_withheld.out

    def test_the_counts_printed_sum_to_the_gates_withheld(self, exactly_one_withheld):
        """A guard on the un-merge: splitting one list into per-reason blocks is
        exactly the edit that leaves both blocks printing the whole total."""
        printed = [int(number) for number, _ in COUNT.findall(exactly_one_withheld.out)]
        assert sum(printed) == len(exactly_one_withheld.plan.not_established)

    def test_a_count_is_printed_at_all(self, exactly_one_withheld):
        assert COUNT.search(exactly_one_withheld.out) is not None


# --------------------------------------------------------------------------
# 8. The output does not move when nothing about the run changed.
# --------------------------------------------------------------------------


class TestGroupingByReasonDoesNotIntroduceSetOrder:
    """Toolchains are a frozenset and the reasons are about to be grouped. A
    group built by iterating a set prints a different order per process, and a
    consumer diffing two runs of `--list` sees churn that means nothing."""

    def test_the_declaration_order_does_not_reach_the_output(self):
        forwards = Run(profile_name="css", toolchains=("python3", "node", "ruff"))
        backwards = Run(profile_name="css", toolchains=("ruff", "node", "python3"))
        assert forwards.out == backwards.out
        assert forwards.err == backwards.err

    def test_the_withheld_titles_keep_registry_order(self):
        run = Run(profile_name="css")
        positions = [
            run.out.index(title) for title in profiles.does_not_establish("css")
        ]
        assert positions == sorted(positions)

    def test_the_order_the_exclusions_were_declared_in_does_not_reach_it_either(
        self, tmp_path
    ):
        keys = ("lore-eden-py-organization", "lore-eden-py-silent-except")
        roots = []
        for name, order in (("a", keys), ("b", tuple(reversed(keys)))):
            root = tmp_path / name
            root.mkdir()
            roots.append(
                write_config(
                    root, excluded_gates=dict.fromkeys(order, "not our concern")
                )
            )
        first, second = (Run(profile_name="py", repo=root) for root in roots)
        assert first.out == second.out
        assert first.err == second.err


# --------------------------------------------------------------------------
# 9. The predicate itself, over the case §5 leaves open.
# --------------------------------------------------------------------------


class TestARemedyThatIsTheBareCommandIsStillANoOp:
    """§5's N2 asks whether a remedy names only flags the run already carried.
    A remedy that names **no** flag at all falls through it — and
    ``lore-eden-gates run`` with no flags is the run this fixture made, since
    `--profile full` and `--surface ci` are the defaults."""

    @pytest.mark.parametrize(
        "remedy",
        [
            "  For those: lore-eden-gates run",
            "  Try: lore-eden-gates run --profile full",
            "  Try: lore-eden-gates run --surface ci",
        ],
    )
    def test_none_of_these_is_printed_as_a_remedy_by_a_full_run(
        self, remedy, consumer_wrote_the_environments_sentence
    ):
        """Red or green depending on the fix, which is the point: `is_no_op`
        clears the first of these and a reader would not. Asserted over the
        output rather than over the predicate, so it holds whichever way §5 is
        tightened."""
        printed = {
            line.strip() for line in consumer_wrote_the_environments_sentence.remedies()
        }
        assert remedy.strip() not in printed, printed

    def test_every_printed_remedy_names_something_performable(
        self, consumer_wrote_the_environments_sentence
    ):
        for remedy in consumer_wrote_the_environments_sentence.remedies():
            assert any(shape in remedy for shape in ACTION_SHAPES), remedy
            assert "scripts/" not in remedy, remedy
