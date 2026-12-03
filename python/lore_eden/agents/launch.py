"""What a launch is allowed to be: a host gate, and a policy read per launch.

Two things live here and nothing else.

**A preflight the host supplies and the library calls.** The library owns
*when* it runs — once per launch, after the child environment has been computed
and before the process is started — and the host owns *what* it checks. It is a
**callback, not data**: a declarative preflight (a list of paths that must
exist) would put a filesystem dependency inside the library and still could not
express a host's repair step, so this module imports nothing that touches a
filesystem, a process or a product. `Path` appears for typing `cwd`.

**A policy read per launch rather than per supervisor.** `resolve_policy` is
called inside `run()` every time, so a source that is a callable is asked again
on each launch and a revoked policy stops applying from the next one — not from
the next process.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lore_eden.environment import EnvironmentPolicy


class PreflightFailed(Exception):
    """What a host raises to refuse a launch cleanly.

    Carries no special handling: `run()` refuses on **any** exception out of a
    preflight, because a preflight that crashed has not established the
    condition it exists to check. This type exists so a host can say no without
    reaching for an unrelated error class, not so the library can tell a
    deliberate refusal from an accident.
    """


@dataclass(frozen=True)
class LaunchContext:
    """What the host is shown, and it is what the child will actually get.

    `env` is sanitized and overlaid already — the environment the process is
    about to be given, so a host preflight can assert on `PATH`. Handing over an
    environment the child never receives would make a preflight worse than
    absent: it would pass checks about a process that does not exist.

    Frozen, because this is a value the host reads rather than a handle on the
    launch. A host that reaches through `env` into the underlying dict and
    mutates it is out of contract; nothing here defends against that.
    """

    argv: Sequence[str]
    cwd: Path | None
    env: Mapping[str, str]


@dataclass
class LaunchPolicy:
    """Everything a host decides about one launch.

    Deliberately not callable: `resolve_policy` splits a policy value from a
    policy source with `callable()`, so a `__call__` added here later would make
    every policy look like a source.
    """

    #: Called once per launch. Raising refuses it. `None` permits every launch.
    preflight: Callable[[LaunchContext], None] | None = None
    #: The two-layer environment policy. A default `EnvironmentPolicy` strips
    #: the boundary variables and no credentials.
    environment_policy: EnvironmentPolicy = field(default_factory=EnvironmentPolicy)


#: A policy, or something that produces one when asked. The callable form is
#: what makes revocation possible: the supervisor asks again on every launch.
LaunchPolicySource = LaunchPolicy | Callable[[], LaunchPolicy]


def resolve_policy(source: LaunchPolicySource | None) -> LaunchPolicy:
    """The policy in force right now.

    `callable()` rather than `isinstance`, which is forbidden on these lines by
    `py_organization_check`. `None` resolves to a default policy so the launch
    path is one path rather than two.
    """
    if source is None:
        return LaunchPolicy()
    if callable(source):
        return source()
    return source
