"""Choosing a port nobody is using.

Binding port 0 and reading back what the kernel chose is the usual trick, and
it is wrong here: the port is released the moment the probe socket closes, and
the process that will actually listen on it starts seconds later. Two launches
in that window get the same port.

So a port is chosen from a range, skipping every port the registry has already
handed to a live instance, and then confirmed free with a bind. The bind
catches what the registry cannot know about: a server someone started by hand.

A registry's lock only serialises launchers that share its root, and that is
not every launcher on the host: a second project has its own root, and so does
every pytest-xdist worker. Each then picks the same lowest free port, and the
loser's child dies on EADDRINUSE before it serves a request — five idle-sweep
tests and two launch tests, red on darwin and green on a serial Linux CI
(lor-findings-triage-243). So the handout itself is recorded host-wide, under a
lock on that file, and a port handed out recently is skipped until its holder
has had time to bind it.
"""

from __future__ import annotations

import fcntl
import ipaddress
import logging
import os
import socket
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import IO

from pydantic import TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_PORT_RANGE = (8100, 8999)

#: Where the host-wide handout ledger lives. Overridable so a test can have its
#: own host, and so an operator can move it off a shared temp directory.
HANDOUT_PATH_ENV = "LORE_EDEN_PORT_HANDOUTS"

#: How long a handout keeps its port out of the next allocator's reach. It has
#: to outlast the gap between this probe and the child's own bind, after which
#: `port_is_free` sees the listener and the handout is redundant. A handout
#: whose launch never bound costs one port out of nine hundred for this long.
HANDOUT_SECONDS = 60.0


#: Bind addresses meaning "every interface". Fine to listen on, but not a
#: place anyone can connect to: browsers refuse to navigate to 0.0.0.0, and an
#: embed policy that allows only loopback rightly refuses it too.
_WILDCARD_TO_LOOPBACK = {"0.0.0.0": "127.0.0.1", "::": "::1"}


def connectable_host(host: str) -> str:
    """The address a client on this machine should connect to for ``host``.

    A wildcard bind is reached on loopback; any other host already names a
    real address and is returned unchanged.
    """
    return _WILDCARD_TO_LOOPBACK.get(host, host)


def instance_url(host: str, port: int) -> str:
    """The URL to advertise for a server bound to ``host``:``port``.

    The bind host is kept in the record as ``host``; this is what a person or
    tool should open. IPv6 literals are bracketed, as a URL requires.
    """
    target = connectable_host(host)
    try:
        if ipaddress.ip_address(target).version == 6:
            target = f"[{target}]"
    except ValueError:  # silent-ok: a hostname, not an IP literal; used as given
        pass
    return f"http://{target}:{port}"


class NoFreePortError(RuntimeError):
    """Every port in the range is claimed or bound."""


def port_is_free(host: str, port: int) -> bool:
    """Whether ``port`` can be bound on ``host`` right now.

    ``SO_REUSEADDR`` is deliberately not set: with it, a port in TIME_WAIT
    reads as free on Linux, which is correct, but on macOS it also lets the
    probe bind beside a live listener, which is not.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def handout_path() -> Path:
    """The host-wide handout ledger's file."""
    override = os.environ.get(HANDOUT_PATH_ENV, "")
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "lore-eden-port-handouts.json"


#: The ledger's shape on disk: port number to the unix time it was handed out.
#: Parsed at the boundary, because another launcher — or an older build — wrote
#: it, and JSON object keys are strings the adapter coerces back to ports.
_LEDGER = TypeAdapter(dict[int, float])


def _read_handouts(handle: IO[str], now: float) -> dict[int, float]:
    """The handouts still inside `HANDOUT_SECONDS`, read from an open ledger."""
    handle.seek(0)
    raw = handle.read()
    if not raw.strip():
        return {}
    try:
        stored = _LEDGER.validate_json(raw)
    except ValidationError:
        # A truncated write from a killed launcher, or a shape we no longer
        # write. Starting over costs at most one collision; refusing to read it
        # would deny every port for as long as the file sits there.
        logger.warning(
            "port handout ledger at %s could not be read; starting a new one", handout_path()
        )
        return {}
    return {port: at for port, at in stored.items() if now - at < HANDOUT_SECONDS}


def _write_handouts(handle: IO[str], handouts: dict[int, float]) -> None:
    handle.seek(0)
    handle.truncate()
    handle.write(_LEDGER.dump_json(handouts).decode())
    handle.flush()


def allocate_port(
    host: str,
    *,
    port_range: tuple[int, int] = DEFAULT_PORT_RANGE,
    claimed: Iterable[int] = (),
    now: float | None = None,
) -> int:
    """The lowest port in ``port_range`` (inclusive) nobody else is about to use.

    Not claimed by a live instance, not bound, and not handed to another
    launcher on this host within the last `HANDOUT_SECONDS` — the window in
    which the holder has probed the port but its child has not yet bound it.
    The chosen port is recorded as this launcher's handout before returning,
    under the same lock the skip-list was read under, so the check and the
    claim are one step between every launcher on the host, not only between
    those sharing a registry root.

    Lowest rather than random so the same instance tends to land on the same
    port across restarts, which is what a bookmarked URL wants.
    """
    low, high = port_range
    if low > high:
        raise ValueError(f"empty port range {low}-{high}")
    when = time.time() if now is None else now
    taken = set(claimed)
    path = handout_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handouts = _read_handouts(handle, when)
            taken |= set(handouts)
            for port in range(low, high + 1):
                if port in taken or not port_is_free(host, port):
                    continue
                handouts[port] = when
                _write_handouts(handle, handouts)
                return port
            _write_handouts(handle, handouts)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    raise NoFreePortError(f"no free port on {host} in {low}-{high}")
