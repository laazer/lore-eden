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
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

import profiles  # noqa: E402 - sys.path is set up just above
from environment import Environment  # noqa: E402 - same
from house_rules import load_house_rules  # noqa: E402 - same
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


class Excluded(NamedTuple):
    """A gate the plan resolved and will not run, and why."""

    key: str
    title: str
    reason: str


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
    #: Every title this run does not establish: the profile's generated
    #: disclosure plus anything the environment or the config excluded.
    not_established: tuple[str, ...]


def _environment_reason(entry: Gate, environment: Environment) -> str | None:
    """Why ``environment`` cannot host ``entry``, or None when it can.

    Reads the declaration only. A probe here would turn "your environment says
    it has no ruff" into "a smaller profile passed".
    """
    if entry.platforms and environment.platform not in entry.platforms:
        declared = ", ".join(entry.platforms)
        return (
            f"declares platform(s) {declared}, and this environment is "
            f"{environment.platform}"
        )
    if not environment.declares_toolchains:
        return None
    absent = [tool for tool in entry.toolchains if tool not in environment.toolchains]
    if absent:
        return (
            f"requires {', '.join(absent)}, which this environment does not declare"
        )
    return None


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

    Raises rather than returning a degraded answer for the two conditions a
    caller cannot act on — an unknown profile and a wrong environment. A zero-gate
    selection is **returned**, because the resolved plan is worth printing
    before the refusal; `cli.run_plan` refuses over it.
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
    selected: list[Gate] = []
    excluded: list[Excluded] = []
    for entry in profiles.gates_for(profile_name, gates=gates):
        reason = opted_out.get(entry.key) or _environment_reason(entry, environment)
        if reason:
            excluded.append(Excluded(entry.key, entry.title, reason))
        else:
            selected.append(entry)

    withheld = profiles.does_not_establish(profile_name, gates=gates)
    return Plan(
        profile=profile_name,
        environment=environment,
        gates=tuple(selected),
        keys=tuple(entry.key for entry in selected),
        excluded=tuple(excluded),
        not_established=(*withheld, *(item.title for item in excluded)),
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
        lines.append(f"  - {item.key} not selected: {item.reason}")
    return "\n".join(lines) + "\n"


def render_disclosure(plan_object: Plan) -> str:
    """What a narrow profile does NOT establish, generated from the registry.

    Printed on pass **and** on fail: a pass is exactly when a consumer stops
    reading, so it is the one place this cannot be omitted. Empty for a profile
    that withholds nothing, because an empty sentence reads like a withheld one.
    """
    titles = plan_object.not_established
    if not titles:
        return ""
    return (
        f"gates: profile {plan_object.profile!r} does NOT establish: "
        f"{', '.join(titles)} ({len(titles)} gates not run).\n"
        "  For those: lore-eden-gates run --profile full\n"
    )


def render_empty_selection(plan_object: Plan) -> str:
    """The refusal for a plan that selected no gate at all."""
    if plan_object.excluded:
        detail = "; ".join(f"{item.key}: {item.reason}" for item in plan_object.excluded)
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
        f"  Profiles and the environments each declares: {RECOVERY_DESTINATION}\n"
    )
