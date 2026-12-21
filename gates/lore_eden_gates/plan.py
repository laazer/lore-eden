#!/usr/bin/env python3
"""Registry + profile + environment -> one ordered plan, and one rendering of it.

One `plan()` object and one `render_plan()`, read by both `--list` and `run`.
Two formatters is two lists, and the list that drifts is always the one nobody
prints — so `--list` prints `render_plan(p)` and exits, and `run` prints
`render_plan(p)` as its header and then executes exactly `p`, in that order.

A gate the environment cannot host is **in** the plan, as an exclusion with its
reason. Printing a shorter list silently is how a missing tool reads as a
smaller job.

Every refusal raised here ends at the same destination, `RECOVERY_DESTINATION`,
with no placeholder in it. A destination the operator has to finish is a
destination asked for at the worst moment.

**A reason carries a KIND, not only a sentence.** Four different things make a
gate absent — the profile does not select it, the consumer declined it, the
environment declares none of its tools, the gate declares another platform —
and each needs a different remedy. The kind cannot be recovered from the
sentence afterwards, because one of the four sentences is the **consumer's own
prose**: `excluded_gates` reasons are written by the repository, and copying a
previous run's "requires node, which this environment does not declare" into the
config that silences that gate is the obvious thing to do. An implementation
that classified by reading the text would then answer that consumer with
`--toolchain node` for a tool they have already declared. So `Excluded` carries
`kinds`, and more than one of them can be true at once: a gate that is both
declined and missing its toolchain is answered by **both**, because deleting
only the entry the remedy names leaves the gate exactly as absent.

The remedies themselves are `_REMEDY_BY_KIND`, a module-level table keyed on the
kind. Data rather than a branch, because "the remedy is derived from why the
gate is absent" is exactly a lookup, and because the two functions that print it
— `render_disclosure` and `render_empty_selection` — are then the only places
operator-facing text is emitted from, which is what the remedy-site census in
`gates/tests/test_remedy_derivation.py` walks.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

import profiles  # noqa: E402 - sys.path is set up just above
from environment import Environment  # noqa: E402 - same
from house_rules import CONFIG_FILENAME, load_house_rules  # noqa: E402 - same
from registry import GATES, Gate  # noqa: E402 - same

#: The last clause of every refusal this library prints. One fixed path, no
#: placeholder: that section lists every profile, the environments each
#: declares, the gates each selects, and a runnable command. It ships inside the
#: package in both install modes, so it resolves in a consumer repository with
#: no lore-eden checkout.
#:
#: A terminal cannot open a document — printing the path is the most a command
#: line can do. That is an accepted limit, not an oversight.
RECOVERY_DESTINATION = "gates/README.md#profiles-and-environments"

# ---------------------------------------------------------------------------
# Why a gate is absent, as a kind rather than as a sentence. See the module
# docstring for why the sentence cannot be classified back into one.
# ---------------------------------------------------------------------------

#: The profile does not select it. D4's case, and the one `--profile full` answers.
WITHHELD_BY_PROFILE = "profile"
#: The consumer declined it in their own `excluded_gates`.
WITHHELD_BY_CONSUMER = "opted-out"
#: The environment declares none of the tools it needs.
WITHHELD_BY_TOOLCHAIN = "toolchain"
#: The gate declares a platform this run is not on.
WITHHELD_BY_PLATFORM = "platform"

#: The order the kinds are read and printed in. Fixed so a gate absent for two
#: reasons names them the same way round in every run, and so grouping cannot
#: pick up a set's iteration order.
KIND_ORDER = (
    WITHHELD_BY_PROFILE,
    WITHHELD_BY_CONSUMER,
    WITHHELD_BY_TOOLCHAIN,
    WITHHELD_BY_PLATFORM,
)

#: Reason kind -> the remedy for it. `{config}` and `{flags}` are interpolated
#: rather than spelled out, so the one filename and the one flag this library
#: asks a consumer for each have a single spelling.
#:
#: Every one of these names something **outside** the invocation that printed it
#: — a declaration to edit, a flag the run did not carry, a machine to grade on —
#: except the profile line, which is the one remedy that names a re-run of this
#: same command and is therefore the one that can be a no-op. It is printed only
#: for a gate the profile withheld, where the re-run is a different run.
_REMEDY_BY_KIND = {
    WITHHELD_BY_PROFILE: (
        "this profile does not select {pronoun} — lore-eden-gates run --profile full"
    ),
    WITHHELD_BY_CONSUMER: (
        "this repository declined {pronoun} in its own gate configuration — delete "
        'that "excluded_gates" entry in {config}'
    ),
    WITHHELD_BY_TOOLCHAIN: (
        'this environment declares no {tools} — add {tools} under "toolchains" in '
        "{config}, or pass {flags}"
    ),
    WITHHELD_BY_PLATFORM: (
        "{platforms} is the platform {pronoun} declares and not the one this run is "
        'on — grade {pronoun} there, or record the decision under "excluded_gates" '
        "in {config}"
    ),
}

#: One repetition of the flag that overrides the declaration. Repeatable, so a
#: run missing two tools is told about both rather than about the first.
_TOOLCHAIN_FLAG = "--toolchain {tool}"

#: The sentence for each environment reason, printed on the plan's own line for
#: that gate. The toolchain wording is read back verbatim by the suite: it is the
#: string a consumer copies into their config, which is the collision the kinds
#: exist for.
_CLAUSE_TOOLCHAIN = "requires {tools}, which this environment does not declare"
_CLAUSE_PLATFORM = "declares platform(s) {platforms}, and this environment is {platform}"
_CLAUSE_CONSUMER = "declined by this repository's own gate configuration: \"{reason}\""

#: An ANSI control sequence, and then anything else a terminal or a log would
#: read as structure rather than as text.
_ESCAPE_SEQUENCE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

#: This library's own command name and flags. A consumer's reason is quoted
#: data; a line of quoted data that reprints this library's instructions is
#: indistinguishable from an instruction this library gave, and the reason
#: string is the one operator-facing text in this surface the consumer wrote.
_COMMAND_NAME = "lore-eden-gates"
_FLAG = re.compile(r"--[a-z][a-z0-9-]*")
_REDACTED = "[…]"


class Refusal(RuntimeError):
    """This run will not grade anything, and says why rather than passing.

    Every subclass maps onto exit 2 — "refused to run" — which is a different
    fact from exit 1, "ran and found something". Collapsing the two makes "the
    gates did not run" look like an ordinary failure.
    """


class UnknownProfile(Refusal):
    """A profile name nothing declares."""


class WrongEnvironment(Refusal):
    """A profile asked for outside the environments it declares."""


class UnknownGate(Refusal):
    """An `excluded_gates` key that names no gate in the registry.

    Refused rather than ignored for the reason `house_rules` refuses an unknown
    top-level key, one level further down: the consumer has recorded a decision
    to decline a gate, nothing matches the name they wrote, and the gate runs.
    A config that silently does nothing is indistinguishable from a gate that
    found nothing.
    """


def quoted_reason(text: str) -> str:
    """A consumer-authored sentence, rendered as one line of quoted data.

    Three things are taken out of it, each because a log cannot recover from
    them: escape sequences (colour is never load-bearing here, and a captured
    log shows `ESC[31m` in the middle of a sentence), every other control
    character including the newline and the carriage return (attribution in the
    disclosure is positional, so a reason that can add a line can move another
    gate's remedy), and this library's own command name and flags (see
    `_COMMAND_NAME`).
    """
    plain = _CONTROL.sub(" ", _ESCAPE_SEQUENCE.sub("", text))
    collapsed = " ".join(plain.split())
    return _FLAG.sub(_REDACTED, collapsed.replace(_COMMAND_NAME, _REDACTED))


class EnvironmentGap(NamedTuple):
    """Why the declared environment cannot host one gate."""

    kind: str
    sentence: str
    missing_tools: tuple[str, ...] = ()
    platforms: tuple[str, ...] = ()


class Excluded(NamedTuple):
    """A gate this run will not run, and every reason it will not.

    Also the shape a gate withheld by the **profile** takes, so the disclosure
    reads one list: the only difference between the two is the kind, which is
    the whole of what the remedy is derived from.
    """

    key: str
    title: str
    #: Every reason this gate is absent, in `KIND_ORDER`. More than one can hold.
    kinds: tuple[str, ...]
    #: The consumer's own prose, verbatim. Printed only through `quoted_reason`.
    consumer_reason: str = ""
    #: This library's sentence for the environment reason, if there is one.
    environment_reason: str = ""
    #: The declared tools this environment has not got, in registry order.
    missing_tools: tuple[str, ...] = ()
    #: The platforms the gate declares, when that is why it is absent.
    platforms: tuple[str, ...] = ()

    @property
    def reason(self) -> str:
        """The sentence, consumer's prose first where both hold.

        Kept because the reason a reader asks for is the one somebody wrote; the
        kinds are what the remedy is derived from, and the two are not the same
        question.
        """
        return self.consumer_reason or self.environment_reason


class Plan(NamedTuple):
    """What this run will do, before it does any of it."""

    profile: str
    environment: Environment
    #: The gate entries to dispatch, in registry order.
    gates: tuple[Gate, ...]
    #: Their keys, which is what AC5 compares against the dispatcher's record.
    keys: tuple[str, ...]
    #: Resolved and not running, each with its reason.
    excluded: tuple[Excluded, ...]
    #: Everything this run does not establish, profile-withheld first and then
    #: the resolved exclusions, each carrying the kind its remedy comes from.
    withheld: tuple[Excluded, ...]
    #: Every title this run does not establish, in the order they are printed.
    not_established: tuple[str, ...]


def _environment_gap(entry: Gate, environment: Environment) -> EnvironmentGap | None:
    """Why ``environment`` cannot host ``entry``, or None when it can.

    Reads the declaration only. A probe here would turn "your environment says
    it has no ruff" into "a smaller profile passed".
    """
    if entry.platforms and environment.platform not in entry.platforms:
        declared = ", ".join(entry.platforms)
        return EnvironmentGap(
            kind=WITHHELD_BY_PLATFORM,
            sentence=_CLAUSE_PLATFORM.format(
                platforms=declared, platform=environment.platform
            ),
            platforms=entry.platforms,
        )
    if not environment.declares_toolchains:
        return None
    absent = tuple(
        tool for tool in entry.toolchains if tool not in environment.toolchains
    )
    if absent:
        return EnvironmentGap(
            kind=WITHHELD_BY_TOOLCHAIN,
            sentence=_CLAUSE_TOOLCHAIN.format(tools=", ".join(absent)),
            missing_tools=absent,
        )
    return None


def _withholding(
    entry: Gate, environment: Environment, opted_out: dict[str, str]
) -> Excluded | None:
    """Every reason ``entry`` is absent from this run, or None when it is not.

    Both halves are read; neither short-circuits the other. A gate that is
    declined **and** missing its toolchain used to be answered by the opt-out
    alone, which is a remedy the reader can perform in full and still not get
    the gate.
    """
    declined = opted_out.get(entry.key, "")
    gap = _environment_gap(entry, environment)
    if not declined and gap is None:
        return None
    holds = {WITHHELD_BY_CONSUMER} if declined else set()
    if gap is not None:
        holds.add(gap.kind)
    return Excluded(
        key=entry.key,
        title=entry.title,
        kinds=tuple(kind for kind in KIND_ORDER if kind in holds),
        consumer_reason=declined,
        environment_reason=gap.sentence if gap is not None else "",
        missing_tools=gap.missing_tools if gap is not None else (),
        platforms=gap.platforms if gap is not None else (),
    )


def _unknown_exclusions(
    opted_out: dict[str, str], gates: tuple[Gate, ...]
) -> tuple[str, ...]:
    """The `excluded_gates` keys that name no gate, and the keys that exist.

    Checked against the registry rather than against the profile being run: a
    repository declines a gate, not a gate-within-a-profile, so a Python gate
    declined while `css` runs is a real key and not a typo.
    """
    known = {entry.key for entry in (*GATES, *gates)}
    return tuple(sorted(set(opted_out) - known))


def plan(
    profile_name: str,
    environment: Environment,
    *,
    gates: tuple[Gate, ...] = GATES,
    repo: Path | None = None,
) -> Plan:
    """The ordered plan for ``profile_name`` in ``environment``.

    ``repo`` is read for `excluded_gates`: once the installed block stopped
    enumerating gates it could no longer omit one, so a repository that declines
    a gate has to be honoured here instead. Leaving the exclusion only in the
    installer would silently restore every excluded gate, which is the
    double-gating the feature exists to prevent.

    Raises rather than returning a degraded answer for the three conditions a
    caller cannot act on — an unknown profile, a wrong environment and an
    exclusion naming no gate. A zero-gate selection is **returned**, because the
    resolved plan is worth printing before the refusal; `cli.run_plan` refuses
    over it.
    """
    try:
        declared = profiles.profile(profile_name)
    except KeyError:
        known = ", ".join(profiles.PROFILE_NAMES)
        raise UnknownProfile(
            f"gates: unknown profile {profile_name!r}. Known profiles: {known}"
            f" — {RECOVERY_DESTINATION}"
        ) from None

    if environment.surface not in declared.surfaces:
        declares = ", ".join(declared.surfaces)
        raise WrongEnvironment(
            f"gates: profile {profile_name!r} declares environment {declares} and this "
            f"run is environment {environment.surface} — refusing rather than running "
            f"a {declares} profile in {environment.surface}.\n"
            f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}"
        )

    opted_out = load_house_rules(repo).excluded_gates
    unknown = _unknown_exclusions(opted_out, gates)
    if unknown:
        existing = ", ".join(sorted({entry.key for entry in (*GATES, *gates)}))
        raise UnknownGate(
            f"gates: {CONFIG_FILENAME}: `excluded_gates` names "
            f"{', '.join(unknown)}, which is no gate this library ships — so nothing "
            f"is declined and the gate runs. The gate keys that exist: {existing}.\n"
            f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}"
        )

    selected: list[Gate] = []
    excluded: list[Excluded] = []
    for entry in profiles.gates_for(profile_name, gates=gates):
        withheld_here = _withholding(entry, environment, opted_out)
        if withheld_here is None:
            selected.append(entry)
        else:
            excluded.append(withheld_here)

    withheld = (
        *(
            Excluded(entry.key, entry.title, (WITHHELD_BY_PROFILE,))
            for entry in profiles.gates_not_established(profile_name, gates=gates)
        ),
        *excluded,
    )
    return Plan(
        profile=profile_name,
        environment=environment,
        gates=tuple(selected),
        keys=tuple(entry.key for entry in selected),
        excluded=tuple(excluded),
        withheld=withheld,
        not_established=tuple(item.title for item in withheld),
    )


def describe_environment(environment: Environment) -> str:
    """``ci (linux, toolchains: node, python3)`` — the header's second clause.

    Toolchains are sorted rather than printed in declaration order, because the
    declaration is a set and a consumer diffing `--list` between two runs must
    not see a reordering.
    """
    if environment.declares_toolchains:
        declared = ", ".join(sorted(environment.toolchains))
        return f"{environment.surface} ({environment.platform}, toolchains: {declared})"
    return f"{environment.surface} ({environment.platform})"


def plan_header(plan_object: Plan) -> str:
    """The one line that names the profile, the environment and the count."""
    count = len(plan_object.keys)
    return (
        f"gates: profile {plan_object.profile!r} · environment "
        f"{describe_environment(plan_object.environment)} · "
        f"{count} gate{'' if count == 1 else 's'}"
    )


def exclusion_clauses(item: Excluded) -> str:
    """One absent gate's reasons as one line, in `KIND_ORDER`.

    Both are printed where both hold. The consumer's half goes through
    `quoted_reason`, and says that the repository is where it came from: a gate
    the consumer switched off and a gate this machine cannot host are different
    facts, and they can be written in the same words.
    """
    found: list[str] = []
    if WITHHELD_BY_CONSUMER in item.kinds:
        found.append(
            _CLAUSE_CONSUMER.format(reason=quoted_reason(item.consumer_reason))
        )
    if item.environment_reason:
        found.append(item.environment_reason)
    return "; ".join(found)


def render_plan(plan_object: Plan) -> str:
    """The plan block, printed identically by ``--list`` and by ``run``.

    Never wrapped to the terminal width: a plan that wrapped would make the same
    run print differently in two logs, and the AC5 test diffs these bytes.
    """
    width = max((len(key) for key in plan_object.keys), default=0)
    lines = [plan_header(plan_object)]
    for number, entry in enumerate(plan_object.gates, start=1):
        lines.append(f"{number:>3} {entry.key.ljust(width)}  {entry.title}")
    for item in plan_object.excluded:
        lines.append(f"  - {item.key} not selected: {exclusion_clauses(item)}")
    return "\n".join(lines) + "\n"


def _remedy(group: list[Excluded]) -> str:
    """The remedy for one group of gates, derived from the kinds they share.

    A lookup in `_REMEDY_BY_KIND`, joined where more than one kind holds, so a
    gate absent for two reasons names the fix for both.
    """
    first = group[0]
    fields = {
        "pronoun": "them" if len(group) > 1 else "it",
        "config": CONFIG_FILENAME,
        "tools": ", ".join(first.missing_tools),
        "flags": " ".join(
            _TOOLCHAIN_FLAG.format(tool=tool) for tool in first.missing_tools
        ),
        "platforms": ", ".join(first.platforms),
    }
    return "; and ".join(
        _REMEDY_BY_KIND[kind].format(**fields) for kind in first.kinds
    )


def _withheld_blocks(plan_object: Plan) -> str:
    """Every withheld title, grouped by reason, each group with its own remedy.

    One title per line, because the reader — and the positional attribution the
    AC12 suite reads this with — has to be able to see where one title ends and
    the next begins, and one shipped title contains the `", "` the list used to
    be joined on.

    Grouped by insertion order over `withheld`, which is registry order, so
    nothing here picks up the iteration order of the toolchain frozenset or of
    the consumer's declaration.
    """
    groups: dict[tuple[tuple[str, ...], ...], list[Excluded]] = {}
    for item in plan_object.withheld:
        groups.setdefault(
            (item.kinds, item.missing_tools, item.platforms), []
        ).append(item)
    lines: list[str] = []
    for group in groups.values():
        lines.extend(f"    {item.title}\n" for item in group)
        lines.append(f"  For those: {_remedy(group)}\n")
    return "".join(lines)


def render_disclosure(plan_object: Plan) -> str:
    """What this run does NOT establish, and what to do about each reason.

    Printed on pass **and** on fail: a pass is exactly when a consumer stops
    reading, so it is the one place this cannot be omitted. Empty for a run that
    withholds nothing, because an empty sentence reads like a withheld one.
    """
    titles = plan_object.not_established
    if not titles:
        return ""
    counted = f"{len(titles)} gate{'' if len(titles) == 1 else 's'} not run"
    return (
        f"gates: profile {plan_object.profile!r} does NOT establish the following "
        f"({counted}):\n"
        f"{_withheld_blocks(plan_object)}"
        f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
    )


def render_empty_selection(plan_object: Plan) -> str:
    """The refusal for a plan that selected no gate at all.

    Carries the same per-reason remedies the disclosure does. This is the one
    path where every gate is withheld and `render_disclosure` is never reached —
    and a refusal is the worst place to print a title with nothing after it,
    because exit 2 is the state a consumer most needs a way out of.
    """
    if plan_object.excluded:
        detail = "; ".join(
            f"{item.key}: {exclusion_clauses(item)}" for item in plan_object.excluded
        )
        excluded = (
            f" — {len(plan_object.excluded)} gate(s) excluded by environment "
            f"({detail})."
        )
    else:
        excluded = " — no gate in the registry grades a language this profile selects."
    return (
        f"gates: profile {plan_object.profile!r} selects 0 gates in environment "
        f"{describe_environment(plan_object.environment)}{excluded}\n"
        "  Refusing to report a pass over nothing examined.\n"
        f"{_withheld_blocks(plan_object)}"
        f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
    )
