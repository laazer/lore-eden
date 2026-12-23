"""Every remedy the runner prints is derived from WHY the gate is absent.

AC12, and specification addendum `b5878503` §§4–5 (version 2), which this file
is the test for. AC11 (`test_printed_remedies.py`) covers the four messages
*this change falsifies*; a census of that shape cannot see the messages the
change itself **writes**, and `plan.render_disclosure` is one of them.

The defect, confirmed at `acbd478`: `plan.py:162` merges titles withheld by the
PROFILE with titles withheld by the ENVIRONMENT into one `not_established`
tuple, and `render_disclosure` ends that one tuple with one hardcoded
`For those: lore-eden-gates run --profile full`. So `--profile full` in a repo
declaring only `python3` prints a remedy that re-runs exactly what just ran.

Two things this file holds, and they are different:

1. **The census is the input, not the assertion.** `TestTheCensusOfPrintingSites`
   derives the remedy-printing functions from the source of `plan.py` and
   `cli.py` and compares them against §4's list of six. A tenth site added in a
   new function fails here for being uncovered — which is the weakness R8 §3
   names for an assertion over literal strings.
2. **The predicate is decidable.** §5's N1/N2/N3, computed from captured stdout
   plus the argv the fixture stands for. No reading required, and nothing in it
   needs the implementation's cooperation.

**The one layout constraint.** A remedy is attributed to a title by position:
the remedy for a title is the first remedy-shaped line after that title's LAST
occurrence in the disclosure. That is deliberately weaker than "one block per
class" — a header enumerating every withheld title followed by per-reason
blocks satisfies it, and so does per-reason blocks alone. What it refuses is a
title whose nearest following remedy is the remedy for the other reason, which
is exactly today's merged list.
"""

from __future__ import annotations

import ast
import io
import json
import re
from pathlib import Path

import profiles
import pytest
from cli import build_parser, run_plan
from environment import declared_environment
from gate_contract import Recorder, env, synthetic_gate, ticks
from house_rules import _LIST_FIELDS
from plan import RECOVERY_DESTINATION, plan
from registry import GATES
from repo_paths import PACKAGE_DIR

# --------------------------------------------------------------------------
# What a printed line has to contain before it counts as a remedy at all.
# --------------------------------------------------------------------------

#: Shapes that name an action. A line carrying one of these is telling the
#: reader to do something; a line carrying none of them is prose or the
#: recovery destination, which D11 and AC8 govern and this criterion does not
#: restate.
ACTION_SHAPES = ("lore-eden-gates", "--toolchain", ".lore-eden-gates.json")

#: What a remedy may name and still be performable in **both** install modes:
#: the consumer's own declaration file, the repeatable flag that overrides it,
#: or a subcommand of the installed package. A bare path into a lore-eden
#: checkout is none of these — that is AC11's invariant, inherited here.
PERFORMABLE = ACTION_SHAPES

#: `--profile X`, for N1.
PROFILE_FLAG = re.compile(r"--profile[= ]+'?\"?([A-Za-z0-9_-]+)'?\"?")

#: Any long flag named in a printed line, for N2.
ANY_FLAG = re.compile(r"(--[a-z][a-z0-9-]*)")


def is_remedy_line(line: str) -> bool:
    """Whether ``line`` tells the reader to do something.

    The recovery destination alone is not a remedy for this purpose: it is a
    document to read, which N3 puts outside the invocation by construction.
    """
    stripped = line.strip()
    if not stripped:
        return False
    if any(shape in stripped for shape in ACTION_SHAPES):
        return True
    return False


def is_no_op(remedy: str, *, argv: tuple[str, ...], resolved_profile: str) -> bool:
    """§5's predicate: does performing ``remedy`` verbatim reproduce this run?

    N1 — the remedy names `--profile X` and X is the profile this run resolved.
    N2 — the remedy names a re-run of `lore-eden-gates` carrying only flags the
    invocation already carried, so following it changes nothing.
    N3 — anything else changes the world outside the invocation (a declaration
    file edited, a `--toolchain` the run did not pass, a directory removed), and
    therefore cannot be one.
    """
    named_profile = PROFILE_FLAG.search(remedy)
    if named_profile and named_profile.group(1) == resolved_profile:
        return True  # N1
    if "lore-eden-gates" not in remedy:
        return False  # N3: it is not a re-run of this command at all
    flags = set(ANY_FLAG.findall(remedy))
    if not flags:
        return False
    carried = {token.split("=", 1)[0] for token in argv if token.startswith("--")}
    if not flags <= carried:
        return False  # names a flag this run did not carry
    for flag in flags:
        value = re.search(rf"{re.escape(flag)}[= ]+'?\"?([A-Za-z0-9_.-]+)", remedy)
        if value is None:
            continue
        if value.group(1) not in argv:
            return False  # same flag, different value — a real change
    return True  # N2


# --------------------------------------------------------------------------
# Fixtures: the three cases AC12 names, plus the platforms axis §5 makes free.
# --------------------------------------------------------------------------

#: Every toolchain the shipped registry asks for, so the `profile` case holds
#: the environment axis at zero.
EVERY_TOOLCHAIN = ("python3", "node", "shellcheck", "ruff", "pylint")

#: The spec's named fixture: a repository that declares only `python3`.
PYTHON3_ONLY = ("python3",)


class Invocation:
    """One run of the runner, and what it printed.

    The argv is stated rather than inferred: §5's N2 is a comparison against
    "the flags `I` already carried", and an in-process call has no argv of its
    own. These are the flags the fixture stands for.
    """

    def __init__(self, *, profile_name: str, toolchains, gates=GATES, platform="linux", repo=None):
        self.profile = profile_name
        self.argv = ("run", "--profile", profile_name, "--surface", "ci")
        environment = env(
            "ci", platform=platform, toolchains=toolchains
        ) if repo is None else declared_environment("ci", repo=repo, platform=platform)
        self.plan = plan(profile_name, environment, gates=gates, repo=repo)
        out, err = io.StringIO(), io.StringIO()
        self.exit_code = run_plan(
            self.plan, dispatch=Recorder(), clock=ticks(), out=out, err=err
        )
        self.out = out.getvalue()
        self.err = err.getvalue()

    # -- the two withholding classes, read from the plan rather than the text --

    @property
    def withheld_by_profile(self) -> tuple[str, ...]:
        excluded = {item.title for item in self.plan.excluded}
        return tuple(
            title
            for title in profiles.does_not_establish(self.profile)
            if title not in excluded
        )

    @property
    def withheld_by_environment(self) -> tuple[str, ...]:
        return tuple(item.title for item in self.plan.excluded)

    # -- attribution: the remedy for one title --

    def remedy_for(self, title: str) -> str:
        """The first remedy-shaped line after ``title``'s last occurrence.

        Raises rather than returning a sentinel: a withheld title with no remedy
        after it anywhere is its own failure, and a test that read it as "no
        remedy, therefore not a no-op" would pass on silence.
        """
        lines = self.out.splitlines()
        last = max(
            (number for number, line in enumerate(lines) if title in line), default=None
        )
        assert last is not None, f"{title!r} is withheld and never printed:\n{self.out}"
        for line in lines[last + 1 :]:
            if is_remedy_line(line):
                return line
        raise AssertionError(
            f"{title!r} is withheld and no remedy follows it:\n{self.out}"
        )

    def remedies(self) -> list[str]:
        return [line for line in self.out.splitlines() if is_remedy_line(line)]


@pytest.fixture(scope="module")
def python3_only_repo(tmp_path_factory) -> Path:
    """The spec's fixture: a consumer declaring one toolchain and nothing else.

    A real `.lore-eden-gates.json` on disk, because the remedy this case must
    print names that file — a test that stated the toolchains in Python would be
    asserting about a declaration the consumer cannot see.

    Deliberately **not** a git repository, and deliberately module-scoped. The
    planner reads the declaration and nothing else here (no scope is resolved —
    `run_plan` is handed a dispatcher that executes nothing), so `git init` plus
    a commit per test would be seconds of setup buying no coverage, and this
    suite's per-test ceiling is real.
    """
    root = tmp_path_factory.mktemp("python3-only")
    (root / ".lore-eden-gates.json").write_text(
        '{"toolchains": ["python3"]}\n', encoding="utf-8"
    )
    return root


@pytest.fixture(scope="module")
def case_profile() -> Invocation:
    """Withheld by the PROFILE only. Seven titles, nothing environmental."""
    return Invocation(profile_name="py", toolchains=EVERY_TOOLCHAIN)


@pytest.fixture(scope="module")
def case_toolchain(python3_only_repo) -> Invocation:
    """Withheld by the ENVIRONMENT only: `--profile full` in a python3-only repo.

    This is `lor-what-new-233`'s live case and the one the hardcoded remedy gets
    wrong.
    """
    return Invocation(profile_name="full", toolchains=PYTHON3_ONLY, repo=python3_only_repo)


@pytest.fixture(scope="module")
def case_both(python3_only_repo) -> Invocation:
    """Both reasons at once: the python3-only repo at a narrow profile."""
    return Invocation(profile_name="py", toolchains=PYTHON3_ONLY, repo=python3_only_repo)


@pytest.fixture(scope="module")
def case_opted_out(tmp_path_factory) -> Invocation:
    """A gate the CONSUMER withheld, through its own `excluded_gates`.

    A fourth reason, not in §4's three cases, and the one that decides HOW the
    remedy is derived. Its `reason` string is the consumer's own prose — so an
    implementation that classifies by sniffing the reason text has no text to
    sniff here, and must carry the reason's *kind* instead. `--profile full`
    would re-run the same opt-out, so N1 is not what catches it; what catches it
    is that re-running changes nothing the consumer declared.
    """
    root = tmp_path_factory.mktemp("opted-out")
    (root / ".lore-eden-gates.json").write_text(
        json.dumps(
            {
                "toolchains": list(EVERY_TOOLCHAIN),
                "excluded_gates": {"lore-eden-css-motion": "we have no motion"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return Invocation(profile_name="full", toolchains=EVERY_TOOLCHAIN, repo=root)


@pytest.fixture(scope="module")
def case_platform() -> Invocation:
    """The fourth, latent case: a gate withheld by `platforms`.

    Free while the fixture is open, and the only way to exercise the axis at
    all — no shipped gate restricts a platform (out-of-scope entry 7).
    """
    gates = (*GATES, synthetic_gate(language="python", platforms=("win32",)))
    return Invocation(profile_name="full", toolchains=EVERY_TOOLCHAIN, gates=gates)


# --------------------------------------------------------------------------
# 1. The census — derived from the source, so a tenth site fails for existing.
# --------------------------------------------------------------------------


class TestTheCensusOfPrintingSites:
    """§4: nine sites in six functions across two modules, at `acbd478`.

    Derived, not listed: the test reads the two modules and asks which functions
    print a remedy or a destination. A new one that nobody added a case for
    fails here, which is the whole point of a census over a literal-string
    assertion.
    """

    #: The six functions §4's nine sites live in. S3+S4 are both in `plan.plan`;
    #: S7–S9 are all in `cli.main`.
    CENSUS = {
        "render_disclosure",  # S1 — the defective one
        "render_empty_selection",  # S2
        "plan",  # S3, S4
        "run_plan",  # S5
        "bootstrap_node",  # S6
        "main",  # S7, S8, S9
    }

    #: Exactly one site can be a no-op, because it is the only remedy that names
    #: an invocation of this same command. S3 names a different profile name and
    #: S6 a directory in the reader's own tree; neither can reproduce its run.
    CAN_BE_A_NO_OP = {"render_disclosure"}

    @staticmethod
    def _printed_fragments(node: ast.AST) -> list[str]:
        """Every operator-facing fragment ``node`` emits.

        Restricted to `out.write`/`err.write` arguments, `raise` arguments and
        `return` values. `add_argument("--toolchain", ...)` and
        `ArgumentParser(prog="lore-eden-gates")` are therefore not sites: a flag
        being *declared* is not a remedy being *printed*, and counting them
        would make the census a grep for a word.

        An interpolated `RECOVERY_DESTINATION` counts as the destination even
        though the literal text is not in the source — six of the nine sites
        print nothing else, and a scan that read only string constants would
        report them as printing no remedy at all.
        """
        found: list[str] = []
        for inner in ast.walk(node):
            writes = (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "write"
            )
            if not (writes or isinstance(inner, (ast.Raise, ast.Return))):
                continue
            for text in ast.walk(inner):
                if isinstance(text, ast.Constant) and isinstance(text.value, str):
                    found.append(text.value)
                elif isinstance(text, ast.Name) and text.id == "RECOVERY_DESTINATION":
                    found.append(RECOVERY_DESTINATION)
        return found

    @staticmethod
    def _is_operator_facing(text: str) -> bool:
        return (
            any(shape in text for shape in ACTION_SHAPES)
            or RECOVERY_DESTINATION in text
        )

    @pytest.fixture(scope="class")
    @classmethod
    def printing_functions(cls) -> dict[str, list[str]]:
        """function name -> the operator-facing fragments it prints.

        Both modules read once, in one class-scoped fixture: the suite's own
        rule, and two `ast.parse` calls rather than two per test.
        """
        found: dict[str, list[str]] = {}
        for name in ("plan.py", "cli.py"):
            tree = ast.parse((PACKAGE_DIR / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                printed = [
                    text
                    for text in cls._printed_fragments(node)
                    if cls._is_operator_facing(text)
                ]
                if printed:
                    found.setdefault(node.name, []).extend(printed)
        return found

    def test_the_scan_found_the_two_modules_the_census_was_taken_over(self):
        for name in ("plan.py", "cli.py"):
            assert (PACKAGE_DIR / name).is_file()

    def test_every_remedy_printing_function_is_one_the_census_covers(
        self, printing_functions
    ):
        """A tenth site in a seventh function fails here.

        If this fails because a site was legitimately added, the fix is a case
        in this file and an entry in the census — not a wider pattern.
        """
        assert set(printing_functions) == self.CENSUS, sorted(printing_functions)

    def test_the_only_site_that_can_be_a_no_op_is_the_disclosure(
        self, printing_functions
    ):
        """Every other site's remedy names something outside the invocation, so
        it cannot reproduce its own printing. Stated as an assertion so a future
        site that *does* name a re-run has to be reasoned about here."""
        names_a_rerun = {
            name
            for name, printed in printing_functions.items()
            if any("lore-eden-gates run" in text for text in printed)
        }
        assert names_a_rerun <= self.CAN_BE_A_NO_OP, sorted(names_a_rerun)

    @pytest.mark.parametrize("site", sorted(CENSUS))
    def test_each_census_site_still_prints_something_operator_facing(
        self, printing_functions, site
    ):
        """The other direction: a site that stopped printing is a census entry
        that has gone stale, and a stale entry makes the test above pass by
        covering nothing."""
        assert site in printing_functions, sorted(printing_functions)


# --------------------------------------------------------------------------
# 2. The predicate, over each withholding reason.
# --------------------------------------------------------------------------


class TestAProfileWithheldGateKeepsD4sLine:
    """AC12's second clause, and the thing a fix must not break.

    D4's `--profile full` line is correct for the case it was designed for.
    A fix that deletes it instead of branching on the reason fails here.
    """

    def test_the_profile_case_withholds_by_profile_and_by_nothing_else(
        self, case_profile
    ):
        assert case_profile.withheld_by_environment == ()
        assert len(case_profile.withheld_by_profile) == 9

    def test_every_profile_withheld_title_takes_d4s_line(self, case_profile):
        for title in case_profile.withheld_by_profile:
            assert "--profile full" in case_profile.remedy_for(title), title

    def test_that_remedy_is_not_a_no_op_because_the_run_was_not_full(
        self, case_profile
    ):
        for remedy in case_profile.remedies():
            assert not is_no_op(
                remedy, argv=case_profile.argv, resolved_profile="py"
            ), remedy


class TestAToolchainWithheldGateNamesTheDeclaration:
    """AC12's first clause, and `lor-what-new-233`'s live case.

    `--profile full` in a repo declaring only `python3`: the gates the reader is
    told about are absent because the environment does not declare their tools,
    and the only remedy that reaches them is the declaration.
    """

    def test_the_toolchain_case_withholds_by_environment_and_by_nothing_else(
        self, case_toolchain
    ):
        assert case_toolchain.withheld_by_profile == ()
        assert set(case_toolchain.withheld_by_environment) != set()

    def test_no_printed_remedy_is_a_no_op_for_the_invocation_that_printed_it(
        self, case_toolchain
    ):
        """The headline. At `acbd478` this fails on N1: the run resolved
        `full` and the disclosure prints `--profile full`."""
        for remedy in case_toolchain.remedies():
            assert not is_no_op(
                remedy, argv=case_toolchain.argv, resolved_profile="full"
            ), remedy

    def test_each_withheld_title_is_answered_by_the_declaration(self, case_toolchain):
        for title in case_toolchain.withheld_by_environment:
            remedy = case_toolchain.remedy_for(title)
            assert (
                ".lore-eden-gates.json" in remedy or "--toolchain" in remedy
            ), f"{title}: {remedy}"

    def test_no_withheld_title_is_answered_by_the_profile_that_just_ran(
        self, case_toolchain
    ):
        """Separate from the N1 scan above on purpose: this one is about
        *attribution*, not about whether the line exists anywhere in the
        output. A correct run may well print `--profile full` — just never as
        the answer to a title the environment withheld."""
        for title in case_toolchain.withheld_by_environment:
            assert "--profile full" not in case_toolchain.remedy_for(title), title


class TestBothReasonsAtOnce:
    """A plan withholding for more than one reason prints more than one remedy,
    each against the titles it is the remedy for."""

    def test_the_fixture_really_does_withhold_for_both_reasons(self, case_both):
        assert case_both.withheld_by_profile != ()
        assert case_both.withheld_by_environment != ()

    def test_both_remedies_are_printed(self, case_both):
        remedies = "\n".join(case_both.remedies())
        assert "--profile full" in remedies
        assert ".lore-eden-gates.json" in remedies or "--toolchain" in remedies

    def test_each_title_is_answered_by_the_remedy_for_its_own_reason(self, case_both):
        for title in case_both.withheld_by_profile:
            assert "--profile full" in case_both.remedy_for(title), title
        for title in case_both.withheld_by_environment:
            remedy = case_both.remedy_for(title)
            assert ".lore-eden-gates.json" in remedy or "--toolchain" in remedy, title
            assert "--profile full" not in remedy, title

    def test_neither_remedy_is_a_no_op(self, case_both):
        for remedy in case_both.remedies():
            assert not is_no_op(
                remedy, argv=case_both.argv, resolved_profile="py"
            ), remedy

    def test_the_disclosure_still_counts_every_withheld_gate_exactly_once(
        self, case_both
    ):
        """The merge being undone must not become a title printed twice, or
        counted twice: the consumer reads the number."""
        titles = set(case_both.withheld_by_profile) | set(
            case_both.withheld_by_environment
        )
        assert len(titles) == len(case_both.plan.not_established)
        assert f"{len(titles)} gates not run" in case_both.out


class TestThePlatformsAxisTakesTheDeclarationRemedyToo:
    """§5's fourth case. A gate the platform excludes cannot run here at all, so
    `--profile full` is the one answer that is certainly wrong."""

    def test_the_synthetic_gate_is_withheld_by_its_platform_declaration(
        self, case_platform
    ):
        reasons = {item.key: item.reason for item in case_platform.plan.excluded}
        assert "lore-eden-synthetic" in reasons
        assert "win32" in reasons["lore-eden-synthetic"]

    def test_its_remedy_is_the_declaration_and_never_the_profile_just_run(
        self, case_platform
    ):
        remedy = case_platform.remedy_for("Synthetic gate")
        assert "--profile full" not in remedy
        assert any(shape in remedy for shape in PERFORMABLE), remedy

    def test_it_is_not_a_no_op_either(self, case_platform):
        for remedy in case_platform.remedies():
            assert not is_no_op(
                remedy, argv=case_platform.argv, resolved_profile="full"
            ), remedy


class TestAConsumerOptedOutGateNamesTheConsumersOwnDeclaration:
    """The reason whose text the consumer wrote, so the kind has to be carried.

    `excluded_gates` is the one withholding reason whose `reason` string is not
    this library's prose. It is here because it is the case that forces the
    implementation to branch on a reason *kind* rather than on the sentence —
    and because `--profile full` is just as wrong an answer for it as for the
    toolchain case.
    """

    def test_the_fixture_withholds_only_through_the_consumers_opt_out(
        self, case_opted_out
    ):
        excluded = {item.key: item.reason for item in case_opted_out.plan.excluded}
        assert set(excluded) == {"lore-eden-css-motion"}
        assert excluded["lore-eden-css-motion"] == "we have no motion"

    def test_its_remedy_names_the_consumers_declaration_not_the_profile(
        self, case_opted_out
    ):
        remedy = case_opted_out.remedy_for("CSS motion")
        assert "--profile full" not in remedy, remedy
        assert ".lore-eden-gates.json" in remedy, remedy

    def test_no_printed_remedy_is_a_no_op(self, case_opted_out):
        for remedy in case_opted_out.remedies():
            assert not is_no_op(
                remedy, argv=case_opted_out.argv, resolved_profile="full"
            ), remedy


class TestNoWithheldTitleIsPrintedWithoutARemedy:
    """The silence case. Deriving the remedy from the reason must not produce a
    reason nobody wrote a remedy for — a title printed with nothing after it
    reads as "and that is that"."""

    @pytest.mark.parametrize(
        "case",
        [
            "case_profile",
            "case_toolchain",
            "case_both",
            "case_platform",
            "case_opted_out",
        ],
    )
    def test_every_withheld_title_has_a_remedy_after_it(self, case, request):
        invocation = request.getfixturevalue(case)
        titles = (
            *invocation.withheld_by_profile,
            *invocation.withheld_by_environment,
        )
        assert titles != ()
        for title in titles:
            assert invocation.remedy_for(title).strip() != ""


# --------------------------------------------------------------------------
# 3. Both remedies are performable in both install modes.
# --------------------------------------------------------------------------


class TestBothRemediesArePerformableInEitherInstallMode:
    """R8's original constraint, inherited. Neither remedy may be a bare path
    into a lore-eden checkout, and both must name something a consumer with no
    such checkout can actually do."""

    def test_the_toolchain_flag_exists_and_is_repeatable(self):
        """The remedy names `--toolchain <name>`; a flag that took one value
        would be a remedy that works for the first missing tool only."""
        actions = {
            option: action
            for action in build_parser()._subparsers._group_actions[0].choices["run"]._actions
            for option in action.option_strings
        }
        assert "--toolchain" in actions
        assert actions["--toolchain"].nargs is None
        assert isinstance(actions["--toolchain"].const, type(None))
        assert actions["--toolchain"].dest == "toolchains"

    def test_the_declaration_the_remedy_names_is_a_real_list_field(self):
        """`toolchains` has to be a key the consumer owns and can write a list
        into — a remedy naming a key the loader rejects is unfollowable."""
        assert "toolchains" in _LIST_FIELDS

    @pytest.mark.parametrize(
        "case",
        [
            "case_profile",
            "case_toolchain",
            "case_both",
            "case_platform",
            "case_opted_out",
        ],
    )
    def test_no_printed_remedy_names_a_lore_eden_checkout(self, case, request):
        """AC11's invariant, re-asserted over the lines this ticket writes: the
        remedy must not be a script or a path that only exists inside a
        lore-eden checkout."""
        for remedy in request.getfixturevalue(case).remedies():
            assert "scripts/" not in remedy, remedy
            assert "from this repo's hooks" not in remedy, remedy
            assert any(shape in remedy for shape in PERFORMABLE), remedy
