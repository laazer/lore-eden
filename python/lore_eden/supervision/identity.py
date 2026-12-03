"""The identity token, and the verdict table it feeds.

This is the only module that mints or reads a token; to the rest of the
package a token is an opaque string. It is also the only module permitted to
spawn, because the probe for a host with no ``/proc`` has to run ``ps``.

A token is one line of ``key=value`` pairs::

    probe=proc_stat|host=droplet-1|boot=<boot_id>|pid=4242|start=884411

``probe`` names the kind that minted it, so a token from one kind compared
against another answers ``UNKNOWN``/``malformed_token`` and never ``DEAD``:
the two kinds' ``start`` values mean different things.

**On Linux** ``start`` is field 22 of ``/proc/<pid>/stat`` as **raw clock
ticks**, and ``boot`` is ``/proc/sys/kernel/random/boot_id`` — "randomly
generated early at boot and unique for every running kernel instance"
(``sd_id128_get_boot(3)``). Comparison is integer equality on both, with no
clock in the path: ``proc_stat(5)`` guarantees nothing about ``btime`` across
a clock step, an NTP slew or a suspend, and a drift's failure mode is a false
``pid_reused`` → ``DEAD`` → terminating the live owner the record really names.

**On a POSIX host with no /proc** ``start`` is epoch seconds read from
``ps -p <pid> -o lstart=``, spawned through an injected runner with an
explicitly constructed environment pinning ``LC_ALL=C`` and ``TZ=UTC`` and
inheriting nothing. Measured on darwin, the same pid at the same instant reads
``Tue Nov 24 21:51:05 2026`` ambient and ``Wed Nov 25 02:51:05 2026`` under
``TZ=UTC``, so an unpinned probe mints and re-reads different tokens for one
process and answers ``pid_reused`` on something that never changed.

``os.pidfd_open`` is deliberately not used, and must not be substituted for
the token by a later change: it resolves a pid at call time and returns an fd
to the *new* process for a recycled pid, so its reuse-immunity holds only for
an fd held continuously — which a supervisor reading a persisted record does
not have.

Which probe a host uses is a constructor argument of whatever holds it, never
a branch on the platform here. CI is ``ubuntu-latest`` on every job and
development happens on darwin with no ``/proc``, so an inline branch would
make one probe unreachable from every environment that exists.
"""

from __future__ import annotations

import os
import shutil
import socket
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    LivenessReason,
    ProbeKind,
)

#: R3.1's verdict column, keyed by the reason an observation produced. Written
#: as a lookup rather than an `if` chain: the table has eight rows and the
#: diff-scoped McCabe limit is 10, so the rows are readable as a table and the
#: ordered sequence of observations that picks one lives in `_reason` alone.
#:
#: `DEAD` appears against three reasons only, and every one of them is a proof
#: about the token: the kernel instance it named is gone, no process holds its
#: pid in a namespace that *is* this one, or the start value has changed.
#: `ALIVE` never follows from pid existence alone — a pid that exists with an
#: unreadable start value is `IDENTITY_UNPROVABLE`.
_LIVENESS: dict[LivenessReason, Liveness] = {
    LivenessReason.NO_TOKEN: Liveness.UNKNOWN,
    LivenessReason.MALFORMED_TOKEN: Liveness.UNKNOWN,
    LivenessReason.FOREIGN_HOST: Liveness.UNKNOWN,
    LivenessReason.BOOT_CHANGED: Liveness.DEAD,
    LivenessReason.OWNER_ABSENT: Liveness.DEAD,
    LivenessReason.IDENTITY_MATCHED: Liveness.ALIVE,
    LivenessReason.PID_REUSED: Liveness.DEAD,
    LivenessReason.IDENTITY_UNPROVABLE: Liveness.UNKNOWN,
}

_SEPARATOR = "|"
_ASSIGN = "="
#: Every key a token carries, in the order it is written.
_KEYS = ("probe", "host", "boot", "pid", "start")

#: What a spawned ``ps`` is given, and all it is given. ``LC_ALL`` fixes the
#: month and weekday names; ``TZ`` fixes the hour.
PINNED_ENVIRONMENT: Mapping[str, str] = {"LC_ALL": "C", "TZ": "UTC"}

#: What ``ps -o lstart=`` prints, as CPython reads it. The C format is
#: ``%a %b %e %H:%M:%S %Y``; ``%e`` is not a CPython directive and raises
#: ``ValueError: 'e' is a bad directive``, while ``%d`` accepts the
#: space-padded day ``%e`` produces — so this is the same format, spelled in
#: the dialect that parses it.
_PS_FORMAT = "%a %b %d %H:%M:%S %Y"

_PROC_ROOT = Path("/proc")
_BOOT_ID_PATH = ("sys", "kernel", "random", "boot_id")
#: ``/proc/<pid>/stat`` field 22, counted from the first field after ``comm``.
#: Field 2 is the executable name in parentheses and may itself contain
#: ``") ("``, so the parse splits on the **last** ``)`` and indexes from there;
#: ``content.split()[21]`` reads a different field for such a process.
_STARTTIME_AFTER_COMM = 22 - 3


class ProcessRunner(Protocol):
    """Runs a fixed argv with a fixed environment and returns its stdout."""

    def __call__(self, argv: Sequence[str], env: Mapping[str, str]) -> str: ...


def run_command(argv: Sequence[str], env: Mapping[str, str]) -> str:
    """Spawn ``argv`` with exactly ``env``, and hand back what it printed.

    Nothing is inherited: a runner that forgot ``env=``, or merged
    ``{**os.environ, **env}`` "to be safe", would mint a token that moves with
    the developer's ambient zone while every faked test stayed green.

    A nonzero exit is an answer, not an exception. ``ps -p <pid>`` exits 1 for
    a pid no process holds, and under ``check=True`` that is a
    ``CalledProcessError`` — neither an ``OSError`` the probe catches nor a
    value it can read, so it would raise out of the middle of a listing.

    ``subprocess`` is imported **here** rather than at module scope. This
    module is reached from the package barrel, and the barrel is reached by
    anything that reads :class:`LivenessAnswer` — which
    ``lore_eden.execution``'s backend seam does, which puts it in the import
    graph of every layer above an execution backend. Nothing up there may pull
    a spawner in, and that is measured in a fresh interpreter
    (``tests/test_execution_import_boundary.py``), so a module-scope import
    here would fail it from three files away. This is still the only place in
    the package that spawns, and the gate that says so reads the imports
    wherever they are written.
    """
    import subprocess  # noqa: PLC0415 - see the docstring

    completed = subprocess.run(  # noqa: S603 - argv is built by a probe, not by a caller
        list(argv),
        capture_output=True,
        text=True,
        env=dict(env),
        check=False,
    )
    return completed.stdout


class IdentityProbe(Protocol):
    """What a supervisor needs of a host to prove a record still owns its work.

    ``memoised()`` bounds a listing: ``scan()`` and ``claimed_ports()`` loop
    over records, so one probe per record per listing is the budget and a memo
    that outlived the listing would report a stopped process as alive for as
    long as the probe object lived.
    """

    kind: ProbeKind

    def available(self) -> bool: ...

    def mint(self, pid: int) -> str: ...

    def verdict(self, identity_token: str | None) -> LivenessAnswer: ...

    def memoised(self) -> AbstractContextManager[None]: ...


def _parse(token: str) -> dict[str, str] | None:
    """The token's pairs, or ``None`` when it is not a token at all.

    A repeated key is rejected rather than resolved: such a token has two
    readings, and which one a ``dict(pairs)`` parse takes is an accident, so
    neither verdict about a process is available from it.
    """
    pairs = [part.split(_ASSIGN, 1) for part in token.split(_SEPARATOR)]
    if any(len(pair) != 2 for pair in pairs):
        return None
    if sorted(key for key, _value in pairs) != sorted(_KEYS):
        return None
    return dict(pairs)


def _as_int(value: str) -> int | None:
    """``value`` as a decimal integer, or ``None``.

    Both sides of the comparison are integers (R2.1/R2.2). A probe comparing
    them as *strings* agrees with itself while minting and re-reading, and
    then answers ``pid_reused`` the first time a record is written by a build
    that formatted the number differently.
    """
    try:
        return int(value, 10)
    except ValueError:
        return None


def _pid_exists(pid: int) -> bool:
    """Whether some process holds ``pid`` on this host.

    ``EPERM`` means a process exists under another user, which is existence —
    and nothing more: the caller still has to read the start value before it
    may say ``ALIVE``. ``OverflowError`` from a pid above the kernel's
    ceiling is not an ``OSError``, so it is caught here rather than escaping
    into the middle of a listing; no process can hold such a pid.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:  # py-silent: allow - no such process is the answer
        return False
    except OverflowError:  # py-silent: allow - no pid that high can be held
        return False
    except PermissionError:
        return True
    return True


class _TokenIdentity:
    """Shared half of every local probe: the token form and the table.

    A subclass supplies two observations — the boot value it mints, and the
    start value it can read for a pid — and inherits the ordered sequence in
    :meth:`_reason`, so both backends agree on the table and differ only in
    what they can see.
    """

    kind: ProbeKind = ProbeKind.NONE
    #: The probe-side half of an ``IDENTITY_UNPROVABLE`` explanation. It names
    #: no pid: the pid belongs to the caller's record, and the sentence an
    #: operator reads is composed where that record lives.
    unprovable_detail = "this host has no way to read a process start time"

    def available(self) -> bool:
        return True

    def mint(self, pid: int) -> str:
        """The token that proves ``pid`` is the process it is now.

        Raises ``OSError`` when the host cannot be read. A probe that quietly
        degraded to "I cannot tell" here would hide a misconfigured ``/proc``
        root behind a row an operator must clear by hand.
        """
        return _SEPARATOR.join(
            f"{key}{_ASSIGN}{value}"
            for key, value in (
                ("probe", self.kind.value),
                ("host", socket.gethostname()),
                ("boot", self._boot()),
                ("pid", str(pid)),
                ("start", str(self._mint_start(pid))),
            )
        )

    def verdict(self, identity_token: str | None) -> LivenessAnswer:
        memo = self._memo
        if memo is None or not identity_token:
            return self._answer(self._reason(identity_token))
        if identity_token not in memo:
            memo[identity_token] = self._answer(self._reason(identity_token))
        return memo[identity_token]

    @contextmanager
    def memoised(self) -> Iterator[None]:
        """One probe per token for the duration of one listing.

        ``try``/``finally``, because any record in a listing can raise — an
        unreadable registry file, a ``KeyboardInterrupt`` at the console — and
        a memo that survived the abandoned scan would serve its answers for as
        long as this object lived, which in a server is the whole process.
        """
        self._memo = {}
        try:
            yield
        finally:
            self._memo = None

    # -- the observations, in the order the table takes them -------------

    def _reason(self, identity_token: str | None) -> LivenessReason:
        if not identity_token:
            return LivenessReason.NO_TOKEN
        parsed = _parse(identity_token)
        if parsed is None:
            return LivenessReason.MALFORMED_TOKEN
        fault = self._token_fault(parsed)
        if fault is not None:
            return fault
        return self._observe(parsed)

    def _token_fault(self, parsed: dict[str, str]) -> LivenessReason | None:
        """Rows 2 and 3: everything decidable without looking at this host.

        The kind check comes before the host check so the reason names the
        real defect — "a host with a different probe wrote this" is a
        different thing to tell an operator from "another machine wrote this".
        """
        pid = _as_int(parsed["pid"])
        if parsed["probe"] != self.kind.value:
            return LivenessReason.MALFORMED_TOKEN
        if pid is None or pid <= 0 or _as_int(parsed["start"]) is None:
            return LivenessReason.MALFORMED_TOKEN
        if parsed["host"] != socket.gethostname():
            return LivenessReason.FOREIGN_HOST
        return None

    def _observe(self, parsed: dict[str, str]) -> LivenessReason:
        """Rows 4 to 8: what this host's process table says about the token."""
        if self._boot_changed(parsed["boot"]):
            return LivenessReason.BOOT_CHANGED
        pid = int(parsed["pid"], 10)
        if not _pid_exists(pid):
            return LivenessReason.OWNER_ABSENT
        start = self._read_start(pid)
        if start is None:
            return LivenessReason.IDENTITY_UNPROVABLE
        if start == int(parsed["start"], 10):
            return LivenessReason.IDENTITY_MATCHED
        return LivenessReason.PID_REUSED

    # -- what a subclass supplies ----------------------------------------

    def _boot(self) -> str:
        """This kernel instance's identifier, or "" for a probe with none."""
        return ""

    def _boot_changed(self, recorded: str) -> bool:
        return False

    def _mint_start(self, pid: int) -> int:
        start = self._read_start(pid)
        if start is None:
            raise OSError(f"cannot read the start time of pid {pid} on this host")
        return start

    def _read_start(self, pid: int) -> int | None:
        return None

    # -- plumbing --------------------------------------------------------

    def __init__(self) -> None:
        self._memo: dict[str, LivenessAnswer] | None = None

    def _answer(self, reason: LivenessReason) -> LivenessAnswer:
        liveness = _LIVENESS[reason]
        return LivenessAnswer(
            liveness=liveness,
            reason=reason,
            probed_at=datetime.now(timezone.utc),
            detail=self.unprovable_detail if reason is LivenessReason.IDENTITY_UNPROVABLE else "",
        )


class ProcStatIdentity(_TokenIdentity):
    """Linux: ``boot_id`` and raw start ticks, compared as integers."""

    kind = ProbeKind.PROC_STAT
    unprovable_detail = "its /proc entry could not be read"

    def __init__(self, *, proc_root: Path = _PROC_ROOT) -> None:
        super().__init__()
        self.proc_root = proc_root

    def available(self) -> bool:
        return self._boot_id_path().exists()

    def _boot_id_path(self) -> Path:
        return self.proc_root.joinpath(*_BOOT_ID_PATH)

    def _boot(self) -> str:
        return self._boot_id_path().read_text(encoding="utf-8").strip()

    def _boot_changed(self, recorded: str) -> bool:
        """Same host, a different kernel instance: every pid it named is gone.

        A ``boot_id`` that cannot be read is not a changed boot — answering
        ``DEAD`` on an unreadable file would terminate on the strength of a
        missing one.
        """
        try:
            return self._boot() != recorded
        except OSError:  # py-silent: allow - an unreadable boot_id is not a changed boot
            return False

    def _read_start(self, pid: int) -> int | None:
        try:
            content = (self.proc_root / str(pid) / "stat").read_text(encoding="utf-8")
        except OSError:
            return None
        _before, _bracket, after_comm = content.rpartition(")")
        fields = after_comm.split()
        if len(fields) <= _STARTTIME_AFTER_COMM:
            return None
        return _as_int(fields[_STARTTIME_AFTER_COMM])


class PsIdentity(_TokenIdentity):
    """A POSIX host with no ``/proc``: ``ps -o lstart=``, environment pinned."""

    kind = ProbeKind.PS_LSTART
    unprovable_detail = "no /proc, and ps could not report a start time"

    def __init__(self, runner: ProcessRunner) -> None:
        super().__init__()
        self._runner = runner

    def available(self) -> bool:
        return shutil.which("ps") is not None

    def _read_start(self, pid: int) -> int | None:
        try:
            printed = self._runner(["ps", "-p", str(pid), "-o", "lstart="], dict(PINNED_ENVIRONMENT))
        except OSError:
            return None
        # `-o lstart=` pads its column; the padding is not part of the time.
        text = printed.strip()
        if not text:
            return None
        try:
            stamped = datetime.strptime(text, _PS_FORMAT)
        except ValueError:
            return None
        return int(stamped.replace(tzinfo=timezone.utc).timestamp())


class NoIdentityProbe(_TokenIdentity):
    """A host with neither path: it can disprove, and it can never prove.

    Constructed explicitly, never as a silent fallback inside another probe.
    A pid no process holds is still ``DEAD``/``owner_absent`` — without that,
    no port on such a host would ever be released again — and a pid that does
    exist is ``UNKNOWN``, because nothing here can say it is the same process.
    """

    kind = ProbeKind.NONE
    unprovable_detail = "this host has neither /proc nor a usable ps"

    def _mint_start(self, pid: int) -> int:
        """There is no start value to record, and the token says so with 0.

        It still mints one: a record written on such a host has to carry a
        token naming its host and pid, or the pid-absent row is unreachable
        and a released port is never reclaimed.
        """
        return 0
