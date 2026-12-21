"""Deciding what environment a child process is allowed to be given.

Two layers, and the split is the whole design.

**Layer A — the boundary strip.** Unconditional. It removes the variables that
bind a process to *this* control plane's identity and target, because a child
that inherits them acts as its parent rather than as itself: a process that
finds ``LORE_EDEN_INSTANCE_ID`` already set declines to register itself
(:mod:`lore_eden.instances.registry`), so the parent's record silently stands in
for the child's. That is a correctness problem, not a secrecy one, which is why
no mode and no allowlist can switch Layer A off — :class:`EnvironmentPolicy` has
no field that could. A launcher that *wants* the child to have one sets it in
``env_overlay``, which is applied after both layers.

**Layer B — the credential policy.** The half a host chooses per environment,
via :class:`CredentialMode`. ``OFF`` is the default, and that is a decision
about this library rather than a preference: ``claude_oauth_env`` exists to
*inject* ``CLAUDE_CODE_OAUTH_TOKEN``, and a credential-stripping default would
remove the variable the documented happy path depends on — whose failure mode is
the silent exit-0 that ``BridgeOutcome.ok``'s ``saw_result`` requirement exists
to catch.

``SCRUB`` is a **heuristic** and is documented as one. It matches credential
keywords at segment boundaries of a variable *name* and never looks at a value;
it will therefore miss a credential named without a keyword
(``MY_COMPANY_CREDS``) and could reach a name that only reads like one. A host
that needs certainty rather than a heuristic uses ``STRICT`` with an explicit
``credential_allowlist``.

Deliberate omissions from :data:`CREDENTIAL_KEYWORDS`, recorded because a
blocklist that does not say what it left out is not reviewable: ``GH_TOKEN``,
``GITHUB_TOKEN`` and ``NPM_TOKEN`` are not names this library decided about on a
host's behalf — subprocesses in this repo have legitimate uses for them, so the
library pins no entry for any of the three. (They do carry a ``TOKEN`` segment,
so ``SCRUB`` reaches them by the general rule; a host that wants them kept uses
``STRICT`` and names them.)

Everything here is value-in, value-out over a :class:`~collections.abc.Mapping`.
Nothing reads the ambient environment and nothing mentions ``subprocess``, so a
backend that *constructs* a child environment rather than *filtering* one calls
exactly this code.

Names, never values: :data:`SanitizedEnvironment.removed` carries the names of
what was taken out and nothing else — the same convention already stated in
:mod:`lore_eden.mcp.servers.models`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from lore_eden.env_names import ENV_INSTANCE_ID, ENV_REGISTRY_DIR
from lore_eden.git import GIT_CONFIG_ENV_PREFIXES, GIT_LOCATION_ENV_VARS

#: Layer A's default: this control plane's own identity and target, imported
#: from `lore_eden.env_names` rather than restated here. A literal would be a
#: fork, and a fork drifts — `lore_eden/workflow/gates.py` is this repo's own
#: worked example of what that costs. The names live in a leaf of their own, and
#: not in the registry that reads them, so that importing the sanitizer does not
#: drag in `lore_eden.instances` and everything its `__init__` loads.
DEFAULT_BOUNDARY_KEYS: tuple[str, ...] = (ENV_INSTANCE_ID, ENV_REGISTRY_DIR)

#: Git's location variables, for a host to **add** to its own policy. Not in the
#: default: these are git's bindings, not the control plane's identity. But
#: `GIT_DIR` overrides `cwd`, so an agent CLI that shells out to git from an
#: inherited one works in the wrong repository — a host that launches from
#: inside a hook adds this constant and gets the strip.
GIT_BOUNDARY_KEYS: tuple[str, ...] = GIT_LOCATION_ENV_VARS

#: The numbered config pairs that travel with them, as prefixes.
GIT_BOUNDARY_PREFIXES: tuple[str, ...] = GIT_CONFIG_ENV_PREFIXES

#: What Layer B never considers. Not "added back at the end": a floor written as
#: a reinstate pass would also undo Layer A, which is the one thing Layer A
#: exists to be unable to do. A floor, not an exhaustive answer — a host needing
#: more (`SSH_AUTH_SOCK`, `XDG_*`) uses STRICT with an allowlist.
PROTECTED_SYSTEM_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "SHELL",
    "TMPDIR",
    "TERM",
    "LANG",
    "TZ",
    "PWD",
)

#: Locale as a rule rather than an enumeration, so a name nobody listed survives.
PROTECTED_SYSTEM_PREFIXES: tuple[str, ...] = ("LC_",)

#: SCRUB's vocabulary. Named rather than inline so a host can read it, assert on
#: it, and see what it does not contain.
CREDENTIAL_KEYWORDS: tuple[str, ...] = (
    "TOKEN",
    "SECRET",
    "KEY",
    "KEYS",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "CREDENTIALS",
    "APIKEY",
)

#: The signals `credential_mode_from_environment` reads. Truthiness on the raw
#: value, with no normalization, is deliberate: a CI runner sets these to "1" or
#: "true" and an empty one means unset.
CI_SIGNAL_KEYS: tuple[str, ...] = ("CI", "GITHUB_ACTIONS")

#: A keyword at a segment boundary, where segments are delimited by `_` and by
#: the ends of the name. A bare `keyword in name` would eat `MONKEY`,
#: `TOKENIZER_PARALLELISM` and `KEYBOARD_LAYOUT` — names whose only crime is
#: containing three letters, and which no mode would give back.
_CREDENTIAL_PATTERN = re.compile(
    r"(?:^|_)(?:" + "|".join(CREDENTIAL_KEYWORDS) + r")(?:_|$)"
)


class CredentialMode(str, Enum):
    """How much of a credential-shaped environment Layer B removes.

    `str, Enum` rather than the string enum class added in 3.11: the floor is
    Python 3.10. Follows `lore_eden.execution.records.TimeoutKind`.
    """

    #: The default. No credential stripping at all. Layer A still applies.
    OFF = "off"
    #: Remove names matching `CREDENTIAL_KEYWORDS`. A heuristic — see the module
    #: docstring.
    SCRUB = "scrub"
    #: Remove everything the allowlist does not name. Certainty, at the cost of
    #: the host having to say what a child needs.
    STRICT = "strict"


@dataclass(frozen=True)
class EnvironmentPolicy:
    """What a host says about one child's environment.

    There is deliberately **no field here that could disable Layer A**. Not a
    flag, not a mode value, not an "except these" list: the strip a host cannot
    turn off is the only kind that is worth anything as a boundary, and the
    absence of the field is how that is enforced — a reviewer confirms it by
    reading this class.
    """

    #: Layer A, by exact name.
    boundary_keys: tuple[str, ...] = DEFAULT_BOUNDARY_KEYS
    #: Layer A, by name prefix. Empty by default: a prefix strip is a host's
    #: choice and never the library's.
    boundary_prefixes: tuple[str, ...] = ()
    #: Layer B's mode.
    credential_mode: CredentialMode = CredentialMode.OFF
    #: What `STRICT` keeps. Narrows Layer B; never an escape from Layer A.
    credential_allowlist: tuple[str, ...] = ()


@dataclass(frozen=True)
class SanitizedEnvironment:
    """The environment a child may be given, and the names taken out of it.

    `removed` holds **names only**. A value never appears, here or on
    `TurnResult.removed_env`: a diagnostic that leaks the credential it is
    reporting on is worse than no diagnostic.
    """

    env: dict[str, str]
    removed: tuple[str, ...]


def credential_mode_from_environment(env: Mapping[str, str]) -> CredentialMode:
    """`SCRUB` under CI, `OFF` otherwise — offered, not imposed.

    A helper a host calls, so the choice stays visible in host code rather than
    happening to it. The library's own default is `OFF` whatever CI is doing.
    """
    for name in CI_SIGNAL_KEYS:
        if env.get(name):
            return CredentialMode.SCRUB
    return CredentialMode.OFF


def sanitize_environment(
    base: Mapping[str, str], policy: EnvironmentPolicy
) -> SanitizedEnvironment:
    """`base` minus what `policy` refuses, plus the names that went.

    Layer A first and unconditionally, then Layer B on what is left. Pure over
    `base`: the mapping it was handed is not mutated and may be immutable.
    """
    kept: dict[str, str] = {}
    removed: list[str] = []
    for name, value in base.items():
        if _is_boundary_name(name, policy) or _is_stripped_by_layer_b(name, policy):
            removed.append(name)
            continue
        kept[name] = value
    return SanitizedEnvironment(env=kept, removed=tuple(sorted(set(removed))))


def _is_boundary_name(name: str, policy: EnvironmentPolicy) -> bool:
    """Layer A. Presence, not truthiness: an inherited empty value is inherited.

    `startswith` rather than `prefix in name`, for the same reason the
    credential match is segment-bounded — and more sharply here, because Layer A
    is the layer with no mode that gives a variable back.
    """
    if name in policy.boundary_keys:
        return True
    return any(name.startswith(prefix) for prefix in policy.boundary_prefixes)


def _is_stripped_by_layer_b(name: str, policy: EnvironmentPolicy) -> bool:
    """Layer B, with the protected floor expressed as *not considered*."""
    if _is_protected_system_name(name):
        return False
    if policy.credential_mode is CredentialMode.SCRUB:
        return _is_credential_name(name)
    if policy.credential_mode is CredentialMode.STRICT:
        return name not in policy.credential_allowlist
    return False


def _is_protected_system_name(name: str) -> bool:
    """A variable a child needs in order to run at all."""
    if name in PROTECTED_SYSTEM_KEYS:
        return True
    return any(name.startswith(prefix) for prefix in PROTECTED_SYSTEM_PREFIXES)


def _is_credential_name(name: str) -> bool:
    """A keyword at a segment boundary of the name. The value is never read."""
    return _CREDENTIAL_PATTERN.search(name.upper()) is not None
