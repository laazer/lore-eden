"""``python -m lore_eden.security --store <path> config`` — settings from a shell.

The operator's surface. It runs at ``Surface.OPERATOR`` because it is the CLI: a
host that runs this as a service has given that service operator authority by
running it, and there is no credential here to say otherwise.

Four subcommands — ``set``, ``unset``, ``report``, ``register``. ``report``
prints to stdout; everything else prints **nothing** to stdout, so a caller's
``$(...)`` captures a value or captures nothing, never an error message. The
ignored-value lines a permitted ``set`` or ``unset`` produces go to stderr for
the same reason: the operator learns, and stdout stays machine-readable.

Exit 1 for every failure, with exit 2 left to argparse's own usage error —
``lore_eden/instances/__main__.py``'s contract, and nothing here needs a script
to tell a refusal from an unreadable file.

It never prompts, reads nothing from stdin, emits no colour or cursor control
and runs no pager, so its behaviour in a pipe, in CI and under a screen reader
is a terminal's.

**argv is text and the direction gate needs a number.** For a capability whose
rule carries a restriction, the value is parsed — as an ``int`` if it parses as
one, else as a ``float`` — and a value that will not parse is exit 1, not
argparse's 2, because argparse cannot know the rule. For every other capability
the text is stored **verbatim**: not stripped, not case-folded, not coerced.
Normalising a value changes it.

**With no host entry point there is no catalogue.** ``main`` without a
``settings`` argument builds a store over ``--store`` with an *empty* policy, so
every name is unclassified and every write is refused — while ``report`` still
tells an operator what this host is ignoring. A host that wants writes declares
its catalogue and calls ``main(argv, settings=...)``.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from lore_eden.dot_line import Dot
from lore_eden.security.authority import AuthorityPolicy, Surface
from lore_eden.security.guarded_settings import (
    GuardedSettings,
    GuardedSettingsRefused,
    GuardedSettingsUnreadable,
)

_SET_NAME_HELP = (
    "the capability to set. Which surfaces may set what is per capability: an "
    "environment-only capability is refused here and on a tool call, an "
    "operator-only capability is refused to a tool call, and an ordinary "
    "parameter is accepted from both. Run report to see what this host ignores."
)

_REPORT_HELP = (
    "which stored values this host is ignoring, and what removes each. The "
    "answer is per holder: this surface reports as the operator, and a tool "
    "call reports as the token, so a value that is stale for a token and "
    "working for an operator appears on one and not the other."
)


class _NotANumber(Exception):
    """A direction-gated capability was handed argv text that is not a number."""


def _as_number(name: str, text: str) -> int | float:
    """``int`` when it parses as one, else ``float``, else a failure.

    A rule does not declare which of the two it takes, because the two compare
    across types; what matters is that the direction gate is handed a number
    rather than a string that sorts the wrong way.
    """
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError as exc:
        raise _NotANumber(
            str(Dot(name) / "a direction-gated capability takes a number" / f"got {text!r}")
        ) from exc


def _parser(policy: AuthorityPolicy) -> argparse.ArgumentParser:
    """The parser, built from the policy.

    The catalogue is host-declared, so the only way ``set --help`` can name what
    this host actually classified is to build the help out of the policy in hand.
    """
    parser = argparse.ArgumentParser(prog="python -m lore_eden.security")
    parser.add_argument("--store", required=True, help="path to the guarded settings store")
    groups = parser.add_subparsers(dest="group", required=True)
    config = groups.add_parser("config", help="read and write guarded settings")
    sub = config.add_subparsers(dest="command", required=True)

    declared = ", ".join(
        f"{name} ({rule.authority.value})"
        for name, rule in ((one, policy.rule_for(one)) for one in policy.names())
        if rule is not None
    )
    setter = sub.add_parser("set", help="set one guarded setting")
    setter.add_argument(
        "name",
        help=_SET_NAME_HELP + (f" This host classifies: {declared}." if declared else ""),
    )
    setter.add_argument("value", help="the value, stored verbatim unless the rule is gated")

    unsetter = sub.add_parser("unset", help="clear one stored setting")
    unsetter.add_argument("name", help="the capability to clear; permitted for every name")

    sub.add_parser("report", help=_REPORT_HELP, description=_REPORT_HELP)

    register = sub.add_parser("register", help="run a host-supplied gated registration")
    register.add_argument("name", help="the capability the registration is gated on")
    return parser


def _reported(settings: GuardedSettings) -> int:
    """A permitted write: the ignored-value lines on stderr, nothing on stdout."""
    print(settings.report(via=Surface.OPERATOR), file=sys.stderr)
    return 0


def _set(settings: GuardedSettings, args: argparse.Namespace) -> int:
    rule = settings.policy.rule_for(args.name)
    value: object = args.value
    if rule is not None and rule.restriction is not None:
        value = _as_number(args.name, args.value)
    settings.apply({args.name: value}, via=Surface.OPERATOR)
    return _reported(settings)


def _unset(settings: GuardedSettings, args: argparse.Namespace) -> int:
    settings.remove([args.name], via=Surface.OPERATOR)
    return _reported(settings)


def _report(settings: GuardedSettings, _args: argparse.Namespace) -> int:
    print(settings.report(via=Surface.OPERATOR))
    return 0


def _register(settings: GuardedSettings, args: argparse.Namespace) -> int:
    settings.perform(args.name, via=Surface.OPERATOR)
    return _reported(settings)


_COMMANDS: dict[str, Callable[[GuardedSettings, argparse.Namespace], int]] = {
    "set": _set,
    "unset": _unset,
    "report": _report,
    "register": _register,
}


def main(
    argv: list[str] | None = None,
    *,
    settings: GuardedSettings | None = None,
    environment: Mapping[str, str] | None = None,
) -> int:
    """Run one subcommand. A host passes its own ``settings``; an operator does not."""
    policy = settings.policy if settings is not None else AuthorityPolicy(())
    args = _parser(policy).parse_args(argv)
    store = (
        settings
        if settings is not None
        else GuardedSettings(
            Path(args.store), policy, environment if environment is not None else {}
        )
    )
    try:
        return _COMMANDS[args.command](store, args)
    except (GuardedSettingsRefused, GuardedSettingsUnreadable, _NotANumber) as failure:
        # Every failure is exit 1 and every failure names the thing that failed.
        # stdout stays empty, which is what a caller's `$(...)` depends on.
        print(str(failure), file=sys.stderr)
        return 1


if __name__ == "__main__":
    # The one place the ambient environment is read: a host-facing entry point,
    # never inside a function, so everything above stays value-in value-out.
    sys.exit(main(environment=os.environ))
