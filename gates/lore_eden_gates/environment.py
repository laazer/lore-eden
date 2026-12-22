#!/usr/bin/env python3
"""The environment a run declares it is in, stated rather than probed.

Three behaviours look alike from a distance and must never be blurred into each
other:

1. a gate the **declared** environment cannot host — the wrong platform, or a
   toolchain the consumer has declared it has not got — is selected out, named
   in the printed plan with its reason, and counted in the profile's
   disclosure. Never silently dropped.
2. a gate whose toolchain is declared present but **missing at run time**
   refuses and exits non-zero. That is what the two diff filters and the shell
   gate already do, and this ticket does not change it.
3. a profile asked for **outside its declared environments** refuses. It does
   not run a reduced set and it does not pass.

The collapse to watch for is a runner that probes PATH to decide *selection*.
That turns (1) into (2) and makes a missing tool look like a smaller profile —
"nothing examined reads like nothing found" in a new hat. **The declaration is
the input; the probe is the gate's own business at run time.** So nothing in
this module calls `shutil.which`.

One consequence, stated rather than left implicit: an **empty** toolchain
declaration constrains nothing. A repository that has said nothing about its
toolchains has not declared that it lacks them, and reading silence as "this
machine has no python3" would select zero gates for every profile and refuse on
the first commit in every repository that installed the gates without writing a
config — which is the opposite of what this library is for. Fail-closed lives
one layer down, in behaviour (2): the gate itself refuses when its tool is not
there.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from house_rules import HouseRulesError, load_house_rules  # noqa: E402 - sys.path set above
from profiles import SURFACES  # noqa: E402 - same


@dataclass(frozen=True)
class Environment:
    """What this run declares about where it is.

    A value, not a lookup: a test and a CI job can both *state* one rather than
    arranging for a machine to be one. Frozen because one environment is read by
    the planner, the renderer and thirteen dispatches — a mutable one is
    thirteen chances for it to differ.
    """

    #: One of `SURFACES`, passed by the caller. The axis that actually differs.
    surface: str
    #: A `sys.platform` value.
    platform: str
    #: The tool names this environment declares it has. A frozenset so the
    #: order they were declared in cannot change an answer.
    toolchains: frozenset[str]

    @property
    def declares_toolchains(self) -> bool:
        """Whether anything was declared at all — see the module docstring."""
        return bool(self.toolchains)


def validated_surface(surface: str) -> str:
    """``surface``, or `ValueError` naming the three that exist.

    Refused where it is read rather than carried into a comparison that happens
    to be permissive: a typo'd surface matching *every* profile's declared
    environments reads as a pass, and the difference between that and a refusal
    is one `in` against one `==`.
    """
    if surface not in SURFACES:
        known = ", ".join(SURFACES)
        raise ValueError(f"unknown surface {surface!r}; known surfaces are {known}")
    return surface


def declared_environment(
    surface: str,
    *,
    repo: Path | None = None,
    toolchains: Iterable[str] | None = None,
    platform: str | None = None,
) -> Environment:
    """Read the environment this run declares.

    ``toolchains`` wins over the repository's `.lore-eden-gates.json`, so a CI
    job that installs a tool can say so without editing the consumer's config
    file. Absent both, nothing is declared — which is not the same as declaring
    nothing is there; see the module docstring.

    A config file that exists but cannot be parsed raises rather than returning
    an empty declaration: "no toolchains" and "the file is broken" are different
    facts, and reading the second as the first is how a config that silently
    does nothing becomes a gate that found nothing.
    """
    declared = toolchains if toolchains is not None else load_house_rules(repo).toolchains
    names = frozenset(name.strip() for name in declared if name.strip())
    return Environment(
        surface=validated_surface(surface),
        platform=platform if platform is not None else sys.platform,
        toolchains=names,
    )


__all__ = [
    "Environment",
    "HouseRulesError",
    "declared_environment",
    "validated_surface",
]
