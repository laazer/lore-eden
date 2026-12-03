"""The local subprocess backend: the one module in this package that spawns.

Two capabilities, two modules. This one knows how to start a child process and
read it a line at a time; ``container.py`` knows how to talk to a daemon and
imports no spawner at all. Keeping them apart is what makes "nothing above the
backend knows how a turn runs" a measurement rather than a promise.

:class:`ChildStream` is the half that is not local at all: line-at-a-time
reading off a pipe, a write that answers rather than raising, and a teardown
that asks and then insists. ``container.py`` composes one over the child its
attached run gives it, so the deadline loop drives the same code on both paths
and a timeout means the same thing wherever the turn ran.

The identity token is **not** minted here. ``lore_eden.supervision.identity``
is the only module permitted to mint or read one, and a second format would be
a second thing to get wrong — with a failure (``pid_reused`` on a process that
never changed) that the existing module's docstring is written to prevent. The
probe is a constructor argument, never a branch on the platform: CI is Linux
and development is darwin, so an inline branch makes one probe unreachable
from every environment that exists.
"""

from __future__ import annotations

import hashlib
import logging
import os
import queue
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import IO, Protocol

from lore_eden.execution.claims import SweepAuthority, TurnClaimStore
from lore_eden.execution.protocols import StartedTurn
from lore_eden.execution.records import (
    ClaimOutcome,
    ExitReason,
    StagedPaths,
    TurnClaim,
    TurnPayload,
    TurnSpec,
)
from lore_eden.supervision.identity import IdentityProbe, NoIdentityProbe
from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    LivenessReason,
)

#: Where a backend keeps the token a sweeper re-proves the owner with. In the
#: claim's ``labels`` rather than a field of its own: it is the backend's half,
#: and what proves a local pid means nothing to a backend on another host.
logger = logging.getLogger(__name__)

IDENTITY_LABEL = "identity_token"

#: How long a turn gets between the ask and the insistence. A CLI agent has
#: children of its own and deserves the chance to take them down; a refusal to
#: exit must not hang the supervisor too.
TEARDOWN_GRACE_SECONDS = 5.0


class ChildSpawner(Protocol):
    """Starts one child with its streams piped. A constructor seam."""

    def __call__(
        self,
        argv: Sequence[str],
        cwd: str | None,
        env: Mapping[str, str] | None,
    ) -> subprocess.Popen[str]: ...


def spawn_child(
    argv: Sequence[str], cwd: str | None, env: Mapping[str, str] | None
) -> subprocess.Popen[str]:
    """Start one child with its streams piped, line buffered.

    A module-level function so the backend's default is bound at import and a
    test that wants a different spawner passes one in — patching a module
    global would leave the backend calling the original and the test would
    pass having exercised nothing.
    """
    return subprocess.Popen(  # noqa: S603 - argv is operator-configured
        list(argv),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def run_to_completion(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one command to completion and hand back what it printed.

    Here rather than beside its caller because exactly one module in this
    package may hold a spawner, and ``container.py`` is the one that may build
    a daemon's argv. A nonzero exit is an answer, not an exception: the CLI
    this feeds exits 1 for several different things and the caller reads which.
    """
    return subprocess.run(  # noqa: S603 - argv is built by a backend, not a caller
        list(argv), capture_output=True, text=True, check=False
    )


def _pump(stream: IO[str] | None, lines: queue.Queue[str | None]) -> None:
    """Move one stream onto the queue, then signal the end with ``None``.

    Read on a thread, decide on another. Iterating a pipe blocks until a line
    arrives, so nothing else runs while the turn is silent — and silence is
    exactly what the idle budget exists to catch.
    """
    try:
        if stream is not None:
            for line in stream:
                lines.put(line)
    except (OSError, ValueError):
        # The pipe was closed under us — by cancellation, or by the turn being
        # killed. That is an ending, not an error to report twice.
        pass
    finally:
        lines.put(None)


class ChildStream:
    """Reading, writing and ending one child process, whatever started it."""

    def __init__(self, process: subprocess.Popen[str]) -> None:
        self._process = process
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._ended = False
        self._errors: str | None = None
        self._reader = threading.Thread(
            target=_pump, args=(process.stdout, self._lines), daemon=True
        )
        self._reader.start()

    @property
    def process(self) -> subprocess.Popen[str]:
        return self._process

    def read_line(self, timeout: float) -> str | None:
        """One line, ``""`` for nothing within the timeout, ``None`` for the end.

        Once it has answered ``None`` it keeps answering ``None``: the deadline
        loop asks once per iteration, and a handle that went back to ``""``
        would spin until the hard cap on a turn that finished instantly.
        """
        if self._ended:
            return None
        try:
            line = self._lines.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return ""
        if line is None:
            self._ended = True
            return None
        return line

    def write_line(self, text: str) -> bool:
        stdin = self._process.stdin
        if stdin is None or self._process.poll() is not None:
            return False
        try:
            stdin.write(text if text.endswith("\n") else text + "\n")
            stdin.flush()
        except (OSError, ValueError):  # py-silent: allow - a gone turn is the answer, not a fault
            # Raising here would report a broken pipe as the cause of a run that
            # had already failed.
            return False
        return True

    def close_stdin(self) -> None:
        stdin = self._process.stdin
        if stdin is None:
            return
        try:
            stdin.close()
        except OSError:
            # Already gone; there is nothing to signal and nothing to fix.
            return

    def drain_errors(self) -> str:
        if self._errors is not None:
            return self._errors
        stream = self._process.stderr
        if stream is None:
            self._errors = ""
            return self._errors
        try:
            self._errors = stream.read()
        except (OSError, ValueError) as exc:
            # An empty error stream and an unreadable one look identical to
            # whoever is diagnosing the run, so say which this was.
            self._errors = f"<stderr unavailable: {exc}>"
        return self._errors

    def stop(self) -> None:
        """Ask, then insist."""
        if self._process.poll() is not None:
            self._process.wait()
            return
        self._process.terminate()
        try:
            self._process.wait(timeout=TEARDOWN_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def reap(self) -> int | None:
        try:
            return self._process.wait(timeout=TEARDOWN_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            return None

    @property
    def returncode(self) -> int | None:
        return self._process.poll()


class LocalTurnHandle:
    """One turn running as a child of this process."""

    def __init__(
        self,
        stream: ChildStream,
        *,
        claims: TurnClaimStore,
        turn_id: str,
        owner_token: str,
    ) -> None:
        self._stream = stream
        self._claims = claims
        self._turn_id = turn_id
        self._owner_token = owner_token
        self._settled = False
        self._returncode: int | None = None

    def read_line(self, timeout: float) -> str | None:
        line = self._stream.read_line(timeout)
        if line is None:
            self._settle()
        return line

    def write_line(self, text: str) -> bool:
        return self._stream.write_line(text)

    def close_stdin(self) -> None:
        self._stream.close_stdin()

    def drain_errors(self) -> str:
        return self._stream.drain_errors()

    def terminate(self) -> None:
        self._stream.stop()
        self._settle()

    @property
    def returncode(self) -> int | None:
        if self._settled:
            return self._returncode
        return self._stream.returncode

    def _settle(self) -> None:
        """Read the result once, and give the claim up.

        Teardown only clears the claim — it never writes one — which is what
        makes an eviction, a dead host and a killed process leave the same
        recoverable signature. Deliberately not in a ``finally``: a ``finally``
        runs on an exception and not on a ``SIGKILL``, so clearing there gives
        up exactly the claims that did not need giving up.
        """
        if self._settled:
            return
        self._settled = True
        # The error stream is read **before** the wait, and that order is
        # load-bearing: a turn that closed its output but is still blocked
        # writing a full error pipe would never exit, so waiting first can hang
        # on exactly the run that had the most to say about why it failed.
        self._stream.drain_errors()
        self._returncode = self._stream.reap()
        self._claims.clear(
            self._turn_id, owner_token=self._owner_token, terminal="finished"
        )


class SignalChildStop:
    """The means to end a local orphan: the signal its own teardown would send."""

    def abandon(self, claim: TurnClaim) -> bool:
        """There is no live child of *this* process to signal.

        A local orphan belongs to a dead parent, so the kernel has already
        reparented and reaped it; what is left is the claim, which the caller
        gives up. Answered ``True`` rather than reaching for the pid in the
        claim, because there deliberately is no pid in a claim.
        """
        return bool(claim.turn_id)


class LocalSubprocessBackend:
    """Runs a turn as a child process of this one."""

    def __init__(
        self,
        *,
        claims: TurnClaimStore,
        probe: IdentityProbe | None = None,
        backend_id: str = "local",
        spawn: ChildSpawner = spawn_child,
    ) -> None:
        self._claims = claims
        # Explicit rather than a platform branch, and `NoIdentityProbe` rather
        # than a guess: it can disprove an owner and never claim to prove one,
        # which is the honest default for a host that said nothing.
        self._probe = probe if probe is not None else NoIdentityProbe()
        self._spawn = spawn
        self.backend_id = backend_id

    def stage(self, payload: TurnPayload) -> StagedPaths:
        """Nothing to move: the turn shares this process's filesystem.

        The payload is written to a private directory anyway rather than
        handed back as the caller's own paths, so the staged path means the
        same thing on both backends — a path the *turn* reads.
        """
        if not payload.files:
            return StagedPaths()
        root = tempfile.mkdtemp(prefix="lore-eden-turn-")
        paths = {}
        for name, text in payload.files.items():
            target = os.path.join(root, staged_name(name))
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(text)
            paths[name] = target
        return StagedPaths(paths=paths, sources=dict(paths))

    def start(self, spec: TurnSpec, staged: StagedPaths) -> StartedTurn:
        owner_token = uuid.uuid4().hex
        claim = TurnClaim(
            turn_id=spec.turn_id,
            backend_id=self.backend_id,
            owner_token=owner_token,
            claimed_at=datetime.now(timezone.utc),
        )
        outcome = self._claims.claim(claim)
        if outcome not in (ClaimOutcome.CLAIMED, ClaimOutcome.ALREADY_HELD):
            return StartedTurn(
                handle=None,
                exit_reason=ExitReason.REFUSED,
                detail=f"the claim on {spec.turn_id!r} answered {outcome.value}",
            )
        try:
            process = self._spawn(list(spec.argv), spec.cwd or None, spec.env)
        except OSError as exc:
            # Not on PATH, not executable: the turn never ran, which is not the
            # same as a run that failed — and not a refusal either, so nothing
            # declined it and a host can tell the two apart.
            self._claims.clear(
                spec.turn_id, owner_token=owner_token, terminal="never started"
            )
            return StartedTurn(
                handle=None, exit_reason=ExitReason.NEVER_STARTED, detail=str(exc)
            )

        token = self._mint(process.pid)
        if token:
            self._claims.claim(
                TurnClaim(
                    turn_id=spec.turn_id,
                    backend_id=self.backend_id,
                    owner_token=owner_token,
                    claimed_at=claim.claimed_at,
                    labels={IDENTITY_LABEL: token},
                )
            )
        stream = ChildStream(process)
        if spec.stdin_text:
            stream.write_line(spec.stdin_text)
        return StartedTurn(
            handle=LocalTurnHandle(
                stream,
                claims=self._claims,
                turn_id=spec.turn_id,
                owner_token=owner_token,
            )
        )

    def owner_liveness(self, claim: TurnClaim) -> LivenessAnswer:
        """Whether the child this claim names is still that child.

        A claim with no token proves nothing about its owner, so the answer is
        ``UNKNOWN``, which refuses. The reachable case is ``_mint``'s deliberate
        ``""`` on ``OSError``: a host that cannot read its own process table
        still starts turns, and ``start()`` then writes no label at all. Reading
        that as dead is how this host's own next sweep abandons the turn it is
        itself still running — and every local turn's claim is tokenless for the
        spawn-plus-mint window besides. Answered inline rather than by handing
        ``""`` to the probe, because ``probe`` is a caller's argument: the
        refusal is this backend's contract, not one probe's mapping of a falsy
        token. Everything else is the supervision package's own verdict table,
        unchanged — ``ALIVE`` never follows from a pid existing, and a start
        value it cannot read is ``UNKNOWN`` rather than dead.
        """
        token = claim.labels.get(IDENTITY_LABEL, "")
        if not token:
            return LivenessAnswer(
                liveness=Liveness.UNKNOWN,
                reason=LivenessReason.NO_TOKEN,
                probed_at=datetime.now(timezone.utc),
                detail="the claim carries no identity token to prove an owner by",
            )
        return self._probe.verdict(token)

    def sweep_admission(self) -> AbstractContextManager[bool]:
        return self._claims.admit_sweeper(sweeper_token=f"{self.backend_id}:{os.getpid()}")

    def sweep_authority(self) -> SweepAuthority:
        return SignalChildStop()

    def _mint(self, child_pid: int) -> str:
        try:
            return self._probe.mint(child_pid)
        except OSError as exc:
            # A host that cannot read its own process table still runs turns;
            # what it loses is the ability to prove an owner later, and saying
            # so with an absent token is better than refusing the launch.
            logger.warning("no identity token could be minted for pid %s: %s", child_pid, exc)
            return ""


def staged_name(name: str) -> str:
    """A flat, single-component file name for a logical payload key.

    The keys are a caller's strings, and a key spelled like a path would
    otherwise write wherever it pointed. Hashed rather than escaped so the
    result is one component with no dots in it at all.
    """
    return "lore-eden-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


__all__ = [
    "IDENTITY_LABEL",
    "TEARDOWN_GRACE_SECONDS",
    "ChildSpawner",
    "ChildStream",
    "LocalSubprocessBackend",
    "LocalTurnHandle",
    "SignalChildStop",
    "run_to_completion",
    "spawn_child",
    "staged_name",
]
