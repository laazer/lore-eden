"""The container backend: the ``docker`` CLI, reached only through two seams.

Everything in here was shaped by a measurement, and each one is a defect the
obvious implementation ships.

**The run's exit code cannot carry the turn's result.** 125, 126 and 127 are
CLI-reserved and an unreachable daemon exits **1** — the commonest ordinary
failure code an agent CLI returns — so no rc of the run is unambiguous. The
result comes from ``inspect --format`` against the container **id**.

**A container name is reusable the moment the container is removed.** So the
identity token a sweeper re-proves the owner with is ``.Id`` plus
``.State.StartedAt``, and nothing is ever addressed by name. A question asked
by name can be answered about somebody else's container, which is pid reuse
with a string in place of a pid.

**``--rm`` defeats the inspect.** It is accepted on create and then the
container is gone the moment it exits, so its exit code is unreadable and
*every* turn would read as lost. The removal is therefore explicit and
ordered after the inspect — without it each run would leak a container.

**Copying in creates no intermediate directories.** A payload staged into a
chosen ``/work/`` works on an image that happens to have it and fails on every
other, and no fake can catch that because a fake has no filesystem. So the
staging target is ``/tmp``, which every image has, as one flat component.

**Anything unrecognised is lost, a zero included.** ``docker info`` exits zero
while the daemon is unreachable, so a rc of 0 is not evidence that a turn ran.

No Docker SDK is a dependency, and this module imports no spawner: the one-shot
calls go through an injected ``invoke`` and the attached run through an
injected ``spawn``, both defaulting to module-level functions so the default is
bound at import — patching a module global would leave the backend calling the
original and a test would pass having exercised nothing. The attached run's
stream, stdin and teardown are driven by ``local.ChildStream``, so the deadline
loop runs the same code whichever backend started the turn.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import Protocol

from lore_eden.execution.claims import SweepAuthority, TurnClaimStore
from lore_eden.execution.local import (
    IDENTITY_LABEL,
    ChildStream,
    run_to_completion,
    spawn_child,
    staged_name,
)
from lore_eden.execution.protocols import StartedTurn
from lore_eden.execution.records import (
    ClaimOutcome,
    ExitReason,
    StagedPaths,
    TurnClaim,
    TurnPayload,
    TurnSpec,
)
from lore_eden.supervision.records import (
    Liveness,
    LivenessAnswer,
    LivenessReason,
    ProbeKind,
)

#: The directory a payload is copied into. One component, and one every image
#: has: copying in creates no intermediate directories, so a chosen ``/work``
#: fails on every image that does not already carry it.
STAGING_ROOT = "/tmp"

#: What the container's status has to be before its exit code means anything.
_ENDED_STATES = frozenset({"exited", "dead"})

#: The format the result is read with. One call, three fields, by id.
_RESULT_FORMAT = "{{.State.Status}} {{.State.ExitCode}} {{.State.StartedAt}}"
#: The format the identity token is minted and re-read with.
_IDENTITY_FORMAT = "{{.Id}} {{.State.Status}} {{.State.StartedAt}}"

#: What the daemon reports as a container's start time before it has one. A
#: token minted against this value names a start that never happened, so once
#: the container really starts the two disagree and a sweeper reads
#: ``PID_REUSED`` — dead — about a container that is running perfectly. That is
#: the exact failure D2 exists to prevent, inverted, and no fake can see it:
#: a fake answers the same start time whatever state it claims to be in.
_UNSTARTED = "0001-01-01T00:00:00Z"

#: How long to wait for the attached run to actually start the container before
#: giving up on minting a token. Giving up writes **no** token, which a sweeper
#: reads as "nothing was proved" and refuses on — the conservative end.
_START_ATTEMPTS = 40
_START_POLL_SECONDS = 0.05


class CliInvoke(Protocol):
    """Runs one finished command and hands back what it printed."""

    def __call__(self, argv: Sequence[str]) -> CompletedLike: ...


class CompletedLike(Protocol):
    """The part of a finished command this module reads."""

    returncode: int
    stdout: str
    stderr: str


class StreamSpawn(Protocol):
    """Starts the attached run and hands back something with piped streams.

    A second seam, because the one-shot one answers a value that exists only
    once the command is over — which is the opposite of streaming — and this
    module may not spawn for itself.
    """

    def __call__(self, argv: Sequence[str]) -> object: ...


def run_cli(argv: Sequence[str]) -> CompletedLike:
    """Run one ``docker`` command to completion.

    A module-level function here, delegating to the one module in this package
    that may hold a spawner: the backend's default has to be bound at import
    for the constructor seam to mean anything, and this module may not import
    a spawner for itself.
    """
    return run_to_completion(argv)


def spawn_attached(argv: Sequence[str]) -> object:
    """Start the attached run, with its streams piped."""
    return spawn_child(argv, None, None)


def _mint_token(container_id: str, started_at: str) -> str:
    """The token a later sweeper proves the owner with.

    The id **and** the start time. The id alone cannot tell a restarted
    container from the one the claim names — the container analogue of pid
    reuse — and the name is not in it at all, because a name is reusable the
    moment the container is removed.
    """
    return f"probe={ProbeKind.DOCKER_CONTAINER.value}|id={container_id}|start={started_at}"


def _read_token(token: str) -> tuple[str, str] | None:
    pairs = [part.split("=", 1) for part in token.split("|")]
    if any(len(pair) != 2 for pair in pairs):
        return None
    parsed = dict(pairs)
    if sorted(parsed) != ["id", "probe", "start"]:
        return None
    if parsed["probe"] != ProbeKind.DOCKER_CONTAINER.value:
        return None
    return parsed["id"], parsed["start"]


class StopContainer:
    """The means to end an orphaned container."""

    def __init__(self, invoke: CliInvoke) -> None:
        self._invoke = invoke

    def abandon(self, claim: TurnClaim) -> bool:
        """Stop and remove the container this claim names, by id."""
        read = _read_token(claim.labels.get(IDENTITY_LABEL, ""))
        if read is None:
            return False
        container_id, _started = read
        self._invoke(["docker", "stop", container_id])
        self._invoke(["docker", "rm", container_id])
        return True


class ContainerTurnHandle:
    """One turn running in a container, read over the attached run's streams."""

    def __init__(
        self,
        stream: ChildStream,
        *,
        invoke: CliInvoke,
        claims: TurnClaimStore,
        container_id: str,
        turn_id: str,
        owner_token: str,
    ) -> None:
        self._stream = stream
        self._invoke = invoke
        self._claims = claims
        self._container_id = container_id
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
        """Ask the daemon, insist on the attached run, then read the result.

        ``stop`` and ``kill`` against a container that is already **gone** both
        exit 1, while ``stop`` against an already-*exited* one exits 0. Neither
        is treated as a failure: a turn whose container was evicted would
        otherwise report the wrong cause.
        """
        if not self._settled:
            self._invoke(["docker", "stop", self._container_id])
        self._stream.stop()
        self._settle()

    @property
    def returncode(self) -> int | None:
        if self._settled:
            return self._returncode
        return None

    def _settle(self) -> None:
        """Read the exit code by id, remove the container, give the claim up.

        In that order. Removing first is ``--rm`` with extra steps, and the
        removal is owed precisely because ``--rm`` is forbidden. Deliberately
        not in a ``finally``: that runs on an exception and not on an eviction,
        which is the case recovery exists for.
        """
        if self._settled:
            return
        self._settled = True
        # Read the error stream before waiting, for the reason
        # `LocalTurnHandle._settle` gives: waiting first can hang on a turn
        # blocked writing a full error pipe.
        self._stream.drain_errors()
        self._stream.reap()
        self._returncode = self._read_result()
        self._invoke(["docker", "rm", self._container_id])
        self._claims.clear(
            self._turn_id, owner_token=self._owner_token, terminal="finished"
        )

    def _read_result(self) -> int | None:
        completed = self._invoke(
            ["docker", "inspect", "--format", _RESULT_FORMAT, self._container_id]
        )
        if completed.returncode != 0:
            return None
        fields = (completed.stdout or "").split()
        if len(fields) < 2 or fields[0] not in _ENDED_STATES:
            return None
        try:
            return int(fields[1], 10)
        except ValueError:
            return None


class ContainerBackend:
    """Runs a turn in a container, assuming no filesystem in common with it."""

    def __init__(
        self,
        *,
        claims: TurnClaimStore,
        image: str,
        invoke: CliInvoke = run_cli,
        spawn: StreamSpawn = spawn_attached,
        backend_id: str = "container",
        staging_root: str = STAGING_ROOT,
    ) -> None:
        self._claims = claims
        self._image = image
        self._invoke = invoke
        self._spawn = spawn
        self._staging_root = staging_root
        self.backend_id = backend_id

    # -- staging -----------------------------------------------------------

    def stage(self, payload: TurnPayload) -> StagedPaths:
        """Write the payload here, and say where it will be over there.

        One flat component under the staging root, because copying in creates
        no intermediate directories. An empty payload stages nothing at all: an
        unconditional copy of an empty directory exits 1, and every turn with
        no payload would then read as never started.
        """
        if not payload.files:
            return StagedPaths()
        local_root = tempfile.mkdtemp(prefix="lore-eden-stage-")
        batch = uuid.uuid4().hex[:8]
        paths: dict[str, str] = {}
        sources: dict[str, str] = {}
        for name, text in payload.files.items():
            flat = f"{staged_name(name)}-{batch}"
            source = os.path.join(local_root, flat)
            with open(source, "w", encoding="utf-8") as handle:
                handle.write(text)
            sources[name] = source
            paths[name] = f"{self._staging_root}/{flat}"
        return StagedPaths(paths=paths, sources=sources)

    # -- starting ----------------------------------------------------------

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

        created = self._invoke(self._create_argv(spec))
        if created.returncode != 0:
            return self._never_started(spec, owner_token, created.stderr or created.stdout)
        container_id = (created.stdout or "").strip().splitlines()[-1].strip()
        if not container_id:
            return self._never_started(spec, owner_token, "nothing named the container")

        refused = self._copy_in(container_id, staged)
        if refused:
            self._invoke(["docker", "rm", container_id])
            return self._never_started(spec, owner_token, refused)

        child = self._spawn(["docker", "start", "--attach", "--interactive", container_id])
        stream = ChildStream(child)  # type: ignore[arg-type]
        # Minted **after** the start, not before it: a container that has not
        # started yet has no start time, and a token naming the one it does not
        # have disagrees with the real one the moment it does.
        self._claims.claim(
            TurnClaim(
                turn_id=spec.turn_id,
                backend_id=self.backend_id,
                owner_token=owner_token,
                claimed_at=claim.claimed_at,
                labels={IDENTITY_LABEL: self._mint(container_id)},
            )
        )
        if spec.stdin_text:
            stream.write_line(spec.stdin_text)
        return StartedTurn(
            handle=ContainerTurnHandle(
                stream,
                invoke=self._invoke,
                claims=self._claims,
                container_id=container_id,
                turn_id=spec.turn_id,
                owner_token=owner_token,
            )
        )

    def _create_argv(self, spec: TurnSpec) -> list[str]:
        """The create command. Nothing mounted, and nothing named.

        No bind mount in any spelling: a backend that shares a filesystem with
        its caller is the thing this package must not assume, so the tested
        default assumes nothing. No ``--rm`` either, because the result is read
        after the container exits.
        """
        argv = ["docker", "create", "--interactive"]
        if spec.cwd:
            argv.extend(["--workdir", spec.cwd])
        for key, value in sorted((spec.env or {}).items()):
            argv.extend(["--env", f"{key}={value}"])
        argv.append(self._image)
        argv.extend(spec.argv)
        return argv

    def _copy_in(self, container_id: str, staged: StagedPaths) -> str:
        """Copy every staged file in. Answers why it could not, or empty.

        Reported rather than proceeded past: a turn started with nothing staged
        points its system-prompt flag at a path that is not there, and the
        agent's own error names the flag rather than the staging.
        """
        for name, source in sorted(staged.sources.items()):
            target = staged.paths.get(name, "")
            if not target:
                continue
            copied = self._invoke(["docker", "cp", source, f"{container_id}:{target}"])
            if copied.returncode != 0:
                return copied.stderr or copied.stdout or f"could not stage {name!r}"
        return ""

    def _never_started(self, spec: TurnSpec, owner_token: str, detail: str) -> StartedTurn:
        self._claims.clear(
            spec.turn_id, owner_token=owner_token, terminal="never started"
        )
        return StartedTurn(
            handle=None,
            exit_reason=ExitReason.NEVER_STARTED,
            detail=detail.strip() or "the container could not be created",
        )

    # -- sweeping ----------------------------------------------------------

    def owner_liveness(self, claim: TurnClaim) -> LivenessAnswer:
        """Whether the container this claim names is still that container.

        ``inspect`` exits 1 for **both** "no such object" and "failed to
        connect to the API"; only its error text separates them, and a new
        version's new wording must not become a reason to end a turn. So
        anything unclassifiable is ``UNKNOWN``/``identity_unprovable``, which
        refuses. An unreachable daemon read as "no such container" is every
        in-flight turn on the host declared dead at once.
        """
        read = _read_token(claim.labels.get(IDENTITY_LABEL, ""))
        if read is None:
            return self._unreadable_token()
        container_id, started_at = read
        completed = self._invoke(
            ["docker", "inspect", "--format", _IDENTITY_FORMAT, container_id]
        )
        if completed.returncode != 0:
            return self._answer(
                Liveness.UNKNOWN,
                LivenessReason.IDENTITY_UNPROVABLE,
                (completed.stderr or "").strip(),
            )
        fields = (completed.stdout or "").split()
        if len(fields) < 3 or fields[0] != container_id:
            return self._answer(
                Liveness.UNKNOWN,
                LivenessReason.MALFORMED_TOKEN,
                "the daemon answered about a different container",
            )
        if fields[2] != started_at:
            return self._answer(
                Liveness.DEAD,
                LivenessReason.PID_REUSED,
                "the container came back under the same id with a new start time",
            )
        if fields[1] == "running":
            return self._answer(Liveness.ALIVE, LivenessReason.IDENTITY_MATCHED, "")
        return self._answer(
            Liveness.DEAD, LivenessReason.OWNER_ABSENT, f"it is {fields[1]}"
        )

    def _unreadable_token(self) -> LivenessAnswer:
        """No token, or one this backend did not write.

        "There is no token" is only a fact if the daemon could have been asked;
        with an unreachable one, nothing was proved about anything and the
        answer has to refuse rather than report an absence. So reachability is
        probed — against the image, which is addressed the same way an id is
        and is the one object this backend always knows the name of.
        """
        probed = self._invoke(
            ["docker", "inspect", "--format", "{{.Id}}", self._image]
        )
        if probed.returncode != 0:
            return self._answer(
                Liveness.UNKNOWN,
                LivenessReason.IDENTITY_UNPROVABLE,
                (probed.stderr or "").strip(),
            )
        return self._answer(
            Liveness.UNKNOWN,
            LivenessReason.NO_TOKEN,
            "the claim carries no container token",
        )

    def sweep_admission(self) -> AbstractContextManager[bool]:
        return self._claims.admit_sweeper(
            sweeper_token=f"{self.backend_id}:{os.getpid()}"
        )

    def sweep_authority(self) -> SweepAuthority:
        return StopContainer(self._invoke)

    def _mint(self, container_id: str) -> str:
        """The token for this container, or empty when it cannot be minted.

        The attached run starts the container asynchronously, so the first
        inspect after it may still answer ``created`` with no start time. Polled
        briefly rather than read once: a token carrying :data:`_UNSTARTED` is
        worse than no token at all, because it makes a live container read as
        dead, while an absent one makes a sweeper refuse.
        """
        for _attempt in range(_START_ATTEMPTS):
            completed = self._invoke(
                ["docker", "inspect", "--format", _IDENTITY_FORMAT, container_id]
            )
            fields = (completed.stdout or "").split()
            if completed.returncode != 0 or len(fields) < 3:
                return ""
            if fields[1] != "created" and fields[2] != _UNSTARTED:
                return _mint_token(fields[0], fields[2])
            time.sleep(_START_POLL_SECONDS)
        return ""

    @staticmethod
    def _answer(
        liveness: Liveness, reason: LivenessReason, detail: str
    ) -> LivenessAnswer:
        return LivenessAnswer(
            liveness=liveness,
            reason=reason,
            probed_at=datetime.now(timezone.utc),
            detail=detail,
        )


__all__ = [
    "STAGING_ROOT",
    "CliInvoke",
    "CompletedLike",
    "ContainerBackend",
    "ContainerTurnHandle",
    "StopContainer",
    "StreamSpawn",
    "run_cli",
    "spawn_attached",
]
