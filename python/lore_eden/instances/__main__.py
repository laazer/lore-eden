"""``python -m lore_eden.instances`` — find instances from a shell.

Discovery only: ``list``, ``url``, ``logs``, ``stop`` and ``forget``. Launching needs a
host's templates, so a host exposes that through its own API or CLI.

``forget`` clears a record without signalling anything, which is the only way
to clear a row whose identity this host cannot prove.

``url`` is the piece scripts use to connect::

    API_TARGET="$(python -m lore_eden.instances url --project shop main)"

It exits 1, printing nothing to stdout, when no live instance matches — so a
caller's fallback (``|| echo http://127.0.0.1:8000``) is taken rather than an
empty string being used as a URL.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from lore_eden.instances.manager import (
    LivenessUnknownError,
    NotManagedError,
    ReapingInstanceManager,
    reaping_instance_manager,
)
from lore_eden.instances.models import InstanceRecord, InstanceState
from lore_eden.instances.registry import FileInstanceRegistry
from lore_eden.instances.templates import TemplateCatalog


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m lore_eden.instances")
    parser.add_argument("--project", default=None, help="limit to one project")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every instance, with its state and URL")
    url = sub.add_parser("url", help="print the URL of a live instance")
    url.add_argument("ref", help="instance id, or name within --project")
    logs = sub.add_parser("logs", help="print the tail of an instance's log")
    logs.add_argument("ref")
    logs.add_argument("--tail", type=int, default=50)
    stop = sub.add_parser("stop", help="stop a launched instance, or dismiss an exited one")
    stop.add_argument("ref")
    forget = sub.add_parser(
        "forget",
        help="remove an instance's record without signalling anything — the only way "
        "to clear a row whose identity cannot be proved",
    )
    forget.add_argument("ref")
    return parser


def _list(manager: ReapingInstanceManager, args: argparse.Namespace) -> int:
    listing = manager.list(args.project)
    for view in listing.instances:
        print(f"{view.id}\t{view.project}\t{view.name}\t{view.kind.value}\t{view.state.value}\t{view.url}")
    for bad in listing.unreadable:
        print(f"unreadable record {bad.path}: {bad.error}", file=sys.stderr)
    return 1 if listing.unreadable else 0


def _url(manager: ReapingInstanceManager, record: InstanceRecord, _args: argparse.Namespace) -> int:
    """The URL of an instance a caller can actually connect to.

    Unknown is not connectable. The documented contract is that a caller's
    ``|| fallback`` is taken when nothing live matches, and printing a URL
    whose owner cannot be proved aims a script at a port someone else may hold.
    """
    view = manager.refresh(record)
    if view.state == InstanceState.UNKNOWN:
        print(view.liveness_detail, file=sys.stderr)
        return 1
    if view.state == InstanceState.EXITED:
        print(f"{view.id} is not running: {view.last_error}", file=sys.stderr)
        return 1
    print(view.url)
    return 0


def _logs(manager: ReapingInstanceManager, record: InstanceRecord, args: argparse.Namespace) -> int:
    print("\n".join(manager.logs(record.id, tail=args.tail).lines))
    return 0


def _forget(
    manager: ReapingInstanceManager, record: InstanceRecord, _args: argparse.Namespace
) -> int:
    manager.forget(record.id)
    return 0


def _stop(
    manager: ReapingInstanceManager, record: InstanceRecord, _args: argparse.Namespace
) -> int:
    try:
        manager.stop(record.id)
    except (NotManagedError, LivenessUnknownError) as exc:
        # Both already say what to do next — the unprovable one carries the
        # exact `forget` command — so printing it is the whole job.
        print(str(exc), file=sys.stderr)
        return 1
    return 0


#: The subcommands that name one instance, by the name argparse hands back.
_BY_REF: dict[str, Callable[[ReapingInstanceManager, InstanceRecord, argparse.Namespace], int]] = {
    "url": _url,
    "logs": _logs,
    "forget": _forget,
    "stop": _stop,
}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    manager = reaping_instance_manager(FileInstanceRegistry(), TemplateCatalog())
    if args.command == "list":
        return _list(manager, args)
    record = manager.registry.resolve(args.project, args.ref)
    if record is None:
        print(f"no instance matching {args.ref!r}", file=sys.stderr)
        return 1
    return _BY_REF[args.command](manager, record, args)


if __name__ == "__main__":
    sys.exit(main())
