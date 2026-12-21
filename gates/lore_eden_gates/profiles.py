#!/usr/bin/env python3
"""Named gate sets, computed from the language each gate grades.

A profile is a **name**, a **language selection**, and the **environments it is
for**. Its gate set is never hand-listed: it is every registry entry whose
`language` is in the selection. That is what makes a profile name honest
mechanically rather than by review — `ts` cannot quietly hold the two CSS gates,
because `css_organization_check.py` declares that it grades `css` and `ts`
declares that it selects `typescript`.

Two properties follow and both are load-bearing:

* **Narrowness is computed**, `set(profile) ⊊ set(full)`, never declared. A
  profile cannot claim full coverage by forgetting to say otherwise.
* **The "does NOT establish" disclosure is generated** from
  `set(full) - set(profile)` over each entry's `title`. Hand-written prose is
  correct on the day it is written and silently wrong afterwards, which is the
  exact drift the single registry exists to kill. `Profile` therefore has no
  field anybody could fill in with it.

There is deliberately no `docs` profile. No shipped gate grades `.md`, and `.md`
is in this repository's `ungated_globs` by declaration with a written reason, so
a `docs` profile could only ever select zero gates — which the runner makes a
refusal. A profile that can only refuse is not a profile.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from registry import GATES, LANGUAGE_PROFILES, Gate, languages  # noqa: E402 - sys.path set above

#: Every surface a profile can be asked for on. `hook` is a pre-commit hook,
#: `ci` a CI job, `orchestration` an agent-run stage transition.
SURFACES = ("hook", "ci", "orchestration")

#: The sentinel a profile uses to say "every language the registry grades",
#: rather than a second hand-kept list of them. It is what lets `full` take a
#: gate in a language nobody had thought of when `full` was written.
EVERY_LANGUAGE = None


class Profile(NamedTuple):
    """One named gate set.

    Three fields, and no fourth: a `does_not_establish` / `disclosure` / `prose`
    field is the hand-written drift this module exists to make impossible, so
    there is nowhere to write one.
    """

    name: str
    #: The languages this profile grades, or `EVERY_LANGUAGE`.
    languages: frozenset[str] | None
    #: The surfaces it declares. A profile asked for outside them refuses.
    surfaces: tuple[str, ...]


def _narrow(name: str) -> Profile:
    """A profile named for exactly one graded language, valid on any surface."""
    language = {profile: lang for lang, profile in LANGUAGE_PROFILES.items()}[name]
    return Profile(name=name, languages=frozenset({language}), surfaces=SURFACES)


PROFILES: dict[str, Profile] = {
    "full": Profile("full", EVERY_LANGUAGE, SURFACES),
    # Not narrow: its gate set equals `full`'s, so its generated disclosure is
    # empty, which is correct — it establishes everything `full` does. Its only
    # distinction is the surface, which is what makes a hook profile asked for
    # in CI a refusal rather than a differently-named pass.
    #
    # Its languages are the ones the *shipped registry* grades, read from the
    # registry rather than listed, so a real gate in a new language reaches it in
    # the same edit that adds it. `full` is the stronger claim — "every language,
    # whatever the table holds" — and that is the one difference between them: a
    # gate handed in through a `gates=` override is `full`'s business, and a hook
    # profile that silently widened to a language this library ships no gate for
    # would be claiming something nobody shipped.
    "precommit": Profile("precommit", frozenset(languages()), ("hook",)),
    "py": _narrow("py"),
    "ts": _narrow("ts"),
    "css": _narrow("css"),
    "sh": _narrow("sh"),
    "data": _narrow("data"),
}

#: In the order a refusal lists them.
PROFILE_NAMES: tuple[str, ...] = tuple(PROFILES)


class UnknownProfile(KeyError):
    """A profile name nothing declares. Listed by name so argv can be fixed."""


def profile(name: str) -> Profile:
    """The profile under ``name``, or `UnknownProfile`."""
    try:
        return PROFILES[name]
    except KeyError:
        raise UnknownProfile(name) from None


def languages_for(name: str, *, gates: tuple[Gate, ...] = GATES) -> frozenset[str]:
    """The languages ``name`` grades, with `EVERY_LANGUAGE` resolved.

    ``gates`` is resolved per call and never cached: a memoised answer keyed on
    the profile name alone would let the first caller passing an override poison
    every caller after it, and the symptom would surface somewhere else.
    """
    declared = profile(name).languages
    if declared is EVERY_LANGUAGE:
        return frozenset(entry.language for entry in gates)
    return declared


def gates_for(name: str, *, gates: tuple[Gate, ...] = GATES) -> tuple[Gate, ...]:
    """``name``'s gate set, in registry order, one entry per key.

    Deduplicated on the key rather than on the whole entry: a duplicate reaching
    the table — two entries added in one merge, a `gates=` override built by
    concatenation — must not become two dispatches, because twice over the same
    files is twice the findings and the operator reads the second copy as a
    second problem.
    """
    selected = languages_for(name, gates=gates)
    seen: dict[str, Gate] = {}
    for entry in gates:
        if entry.language in selected:
            seen.setdefault(entry.key, entry)
    return tuple(seen.values())


def is_narrow(name: str, *, gates: tuple[Gate, ...] = GATES) -> bool:
    """Whether ``name``'s gate set is a strict subset of ``full``'s."""
    mine = {entry.key for entry in gates_for(name, gates=gates)}
    every = {entry.key for entry in gates_for("full", gates=gates)}
    return mine < every


def gates_not_established(
    name: str, *, gates: tuple[Gate, ...] = GATES
) -> tuple[Gate, ...]:
    """The registry entries ``name`` does not run, in registry order.

    The entries rather than their titles, because the planner needs the keys as
    well: a gate withheld by the profile is one of the reasons a remedy is
    derived from, and a reason keyed on a title is keyed on prose.
    """
    mine = {entry.key for entry in gates_for(name, gates=gates)}
    return tuple(entry for entry in gates_for("full", gates=gates) if entry.key not in mine)


def does_not_establish(name: str, *, gates: tuple[Gate, ...] = GATES) -> tuple[str, ...]:
    """The titles of the gates ``name`` does not run, in registry order.

    Empty for a profile that withholds nothing — an empty sentence reads like a
    withheld one, so the runner prints nothing at all rather than a disclosure
    with no items in it.
    """
    return tuple(entry.title for entry in gates_not_established(name, gates=gates))
