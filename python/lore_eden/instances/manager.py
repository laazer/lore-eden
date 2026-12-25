"""Launching, observing and stopping instances.

Launch returns as soon as the process is started. Readiness is not awaited in
the request: a branch server may spend minutes syncing dependencies first, and
a request held open that long times out while the server comes up fine behind
it. Instead the record is written in ``starting`` and every read advances it —
:meth:`InstanceManager.refresh` probes an instance that is still starting and
stamps ``ready_at`` the first time it answers. A UI polling the list is what
drives it, and so is :meth:`wait_ready` for a caller that does want to block.

Nothing depends on the launching process surviving. The watcher thread a
launcher might have used dies with a reloading server and leaves its instance
``starting`` forever; a probe on read has no such owner to lose.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import time
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from lore_eden.instances.models import (
    IdleFailure,
    IdleStop,
    IdleSweep,
    InstanceAction,
    InstanceHealth,
    InstanceListing,
    InstanceLogs,
    InstanceRecord,
    InstanceRole,
    InstanceState,
    InstanceView,
    RegistrationSource,
)
from lore_eden.instances.ports import allocate_port, connectable_host, instance_url
from lore_eden.instances.registry import (
    ENV_INSTANCE_ID,
    ENV_REGISTRY_DIR,
    FileInstanceRegistry,
    slugify,
)
from lore_eden.instances.templates import (
    LaunchContext,
    LaunchRequest,
    LaunchSpec,
    TemplateSource,
)
from lore_eden.supervision import (
    Liveness,
    LivenessAnswer,
    ReclaimOutcome,
    RecordChange,
    SupervisedRecord,
    SupervisorView,
    reaping_supervisor,
    supervisor,
)

logger = logging.getLogger(__name__)

#: Probe budget while listing. Short: it runs once per starting instance on
#: every poll, and a server still booting refuses the connection immediately.
LIST_PROBE_TIMEOUT_SECONDS = 0.5
#: Budget for an explicit health check, which an operator asked for.
HEALTH_TIMEOUT_SECONDS = 5.0
#: How long a stop waits after SIGTERM before SIGKILL.
STOP_GRACE_SECONDS = 10.0

_POLL_SECONDS = 0.25
#: How long a signal answered with EPERM waits for our own child to finish
#: exiting. Milliseconds normally; seconds only on a badly overloaded host.
_EXIT_SETTLE_SECONDS = 2.0
#: A use within this long of the recorded one is not written again. `wait_ready`
#: reads every 0.25s, and each read rewriting the record buys nothing an idle
#: window measured in minutes can see.
TOUCH_RESOLUTION_SECONDS = 30.0

#: Environment variables a Python virtualenv activation sets on the launching
#: process. They must not reach a launched instance: `poetry run`, `uv run` and
#: a bare `python` all honour an already-activated environment, so a template
#: that asks for its own project's interpreter would silently get the
#: launcher's instead. loremaker's Django API was started under loregarden's
#: Python 3.11 venv this way and died on ModuleNotFoundError before serving a
#: request (lmkr-deployment-primitives-159, 2026-12-24).
_ACTIVATION_VARS = ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT", "PYTHONHOME", "CONDA_PREFIX")


def launch_environment(
    base: Mapping[str, str], launch_env: Mapping[str, str]
) -> dict[str, str]:
    """The environment a launched instance runs in, free of our own virtualenv.

    `base` is the launching process's environment. Any virtualenv it has
    activated is removed — both the marker variables and the `bin` directory
    activation prepended to PATH — so the template's own command resolves its
    own project's interpreter. A template that sets one of these itself wins:
    `launch_env` is applied last, and an explicit value is a decision.
    """
    env = dict(base)
    active = env.get("VIRTUAL_ENV", "") or env.get("CONDA_PREFIX", "")
    for name in _ACTIVATION_VARS:
        env.pop(name, None)
    if active:
        bin_dir = str(Path(active) / "bin")
        path = [part for part in env.get("PATH", "").split(os.pathsep) if part and part != bin_dir]
        env["PATH"] = os.pathsep.join(path)
    env.update(launch_env)
    return env


class InstanceNotFoundError(KeyError):
    pass


class NotManagedError(RuntimeError):
    """The instance registered itself; whoever started it must stop it."""


class LivenessUnknownError(RuntimeError):
    """Its identity could not be proved, so nothing was signalled.

    Deliberately not :class:`NotManagedError`. "Stop it where it was started"
    never becomes true by retrying, and this may: a later probe can answer,
    and a caller that cannot tell the two apart retries the wrong one.
    """


class InstanceLaunchError(RuntimeError):
    """The process could not be started at all."""


def _fill(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace(f"{{{key}}}", value)
    return text


def probe(record: InstanceRecord, *, timeout: float) -> InstanceHealth:
    """GET the health path, or — with none — check the port accepts a connection."""
    started = time.monotonic()

    def elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    if record.health_path is None:
        try:
            with socket.create_connection((connectable_host(record.host), record.port), timeout=timeout):
                return InstanceHealth(ok=True, latency_ms=elapsed())
        except OSError as exc:
            return InstanceHealth(ok=False, latency_ms=elapsed(), error=str(exc))
    url = record.url.rstrip("/") + record.health_path
    try:
        response = httpx.get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        return InstanceHealth(ok=False, latency_ms=elapsed(), error=f"{type(exc).__name__}: {exc}")
    ok = response.is_success
    return InstanceHealth(
        ok=ok,
        latency_ms=elapsed(),
        status_code=response.status_code,
        error="" if ok else f"GET {record.health_path} returned {response.status_code}",
    )


#: R5.2.4. What a caller may do with a row, by its provenance and the verdict.
#: A table rather than a chain of conditions, and the server's answer rather
#: than the client's: a permission flag a client reads out of a world-readable
#: record is the defect ``InstanceRecord.managed`` was deleted for, and a
#: client deciding from one reproduces it a layer up.
#:
#: A proved-dead row keeps ``stop`` whoever wrote it — that is the Dismiss
#: button, and a dead self-registration is only a stale file. An unprovable row
#: never offers it, whoever wrote it: terminating on an unproven identity is
#: the whole thing this change exists to prevent.
CANNOT_TELL = "Can't tell whether it is still the same process"
STOP_IT_WHERE_IT_STARTED = "It registered itself; stop it where it was started"
NO_REAPING_HANDLE = "This view cannot stop instances."

_PERMISSIONS: dict[
    tuple[RegistrationSource, Liveness], tuple[tuple[InstanceAction, ...], str | None]
] = {
    (RegistrationSource.LAUNCHER, Liveness.ALIVE): ((InstanceAction.STOP,), None),
    (RegistrationSource.LAUNCHER, Liveness.DEAD): ((InstanceAction.STOP,), None),
    (RegistrationSource.LAUNCHER, Liveness.UNKNOWN): ((InstanceAction.FORGET,), CANNOT_TELL),
    (RegistrationSource.SELF, Liveness.ALIVE): ((), STOP_IT_WHERE_IT_STARTED),
    (RegistrationSource.SELF, Liveness.DEAD): ((InstanceAction.STOP,), None),
    (RegistrationSource.SELF, Liveness.UNKNOWN): ((InstanceAction.FORGET,), CANNOT_TELL),
}


def _supervised(record: InstanceRecord) -> SupervisedRecord:
    """An instance record as the shared harness sees it.

    The pid is not in it. ``pgid`` travels in ``labels``, which is the half of
    the record a backend owns — a pid as a field of the shared record is what
    would make the harness local-only.
    """
    return SupervisedRecord(
        record_id=record.id,
        backend_id="instances",
        address=record.url,
        declared_at=record.started_at,
        labels={"pgid": str(record.pgid or 0)},
        identity_token=record.identity_token or "",
    )


class _RegistryBackend:
    """The instance registry as a supervision backend.

    ``reclaim_if_owned`` is the whole reason this exists: it compares the
    identity token and removes the record **inside** the registry's own
    ``flock``, so "is this still our process" and "take the record" are one
    statement. The three-step ``get()`` / ``is_alive()`` / ``killpg()`` it
    replaced had no lock and no predicate, against a ``put()`` that is
    temp-then-``os.replace`` with last writer winning.
    """

    def __init__(self, registry: FileInstanceRegistry) -> None:
        self._registry = registry

    def records(self) -> tuple[SupervisedRecord, ...]:
        return tuple(_supervised(record) for record in self._registry.scan().records)

    def record(self, record_id: str) -> SupervisedRecord | None:
        held = self._registry.get(record_id)
        return None if held is None else _supervised(held)

    def liveness(self, record: SupervisedRecord) -> LivenessAnswer:
        return self._registry.probe.verdict(record.identity_token)

    def reclaim_if_owned(self, record: SupervisedRecord, *, change: RecordChange) -> bool:
        with self._registry.lock():
            held = self._registry.get(record.record_id)
            if held is None or (held.identity_token or "") != record.identity_token:
                return False
            if change.remove:
                return self._registry.remove(record.record_id)
            return True


class _GroupReclaim:
    """Ends an instance's process group, escalating only on a proved identity."""

    def __init__(self, manager: InstanceManager) -> None:
        self._manager = manager

    def terminate(self, record: SupervisedRecord) -> bool:
        """Signal the group of the record the manager is stopping right now.

        The registry record is already gone by the time this runs — taking it
        is what established the right to signal — so the instance record comes
        from the manager rather than from another read.
        """
        subject = self._manager.pending_stop(record.record_id)
        if subject is None or subject.pgid is None:
            return False
        self._manager._terminate(subject, record.record_id)
        return True


class InstanceManager:
    """Everything a host needs to run instances from its templates."""

    def __init__(
        self,
        registry: FileInstanceRegistry,
        templates: TemplateSource,
        supervision: SupervisorView,
    ) -> None:
        self.registry = registry
        self.templates = templates
        self._supervision = supervision
        #: The record a stop is holding, for the authority it hands off to.
        self._pending: dict[str, InstanceRecord] = {}
        #: Children this process started. Polling them is what reaps a child
        #: that exited: an unreaped zombie still answers `kill(pid, 0)`, so
        #: without it a crashed instance reads as alive to its own launcher.
        self._children: dict[str, subprocess.Popen[bytes]] = {}

    # -- what this handle may do -----------------------------------------

    def _allowed(
        self, actions: tuple[InstanceAction, ...], reason: str | None
    ) -> dict[str, object]:
        """``actions`` and ``no_stop_reason`` for this handle, not just this row.

        Read off the handle's own shape rather than a flag, so it cannot
        disagree with the fact that ``stop`` exists only on the reaping class:
        a manager that was handed a looking supervisor offers Stop on no row
        at all and says so, which is the capability split reaching the
        operator instead of a button that will fail.
        """
        if hasattr(self, "stop"):
            return {"actions": list(actions), "no_stop_reason": reason}
        without_stop = [action for action in actions if action is not InstanceAction.STOP]
        return {
            "actions": without_stop,
            "no_stop_reason": reason if without_stop else NO_REAPING_HANDLE,
        }

    def view(self, record: InstanceRecord, *, now: datetime | None = None) -> InstanceView:
        """The record's view: its state, why it is unprovable, and what may be done.

        One probe, whatever the row turns out to be — the verdict decides both
        the state and the allowed actions, so asking twice would double the
        cost of every listing on a host where a verdict spawns a process.
        """
        answer = self.registry.liveness(record)
        actions, reason = _PERMISSIONS[(record.registration, answer.liveness)]
        return self.registry.view_of(record, answer, now=now).model_copy(
            update=self._allowed(actions, reason)
        )

    def forget(self, instance_id: str) -> None:
        """Remove the registry record, and nothing else.

        Signals nothing, removes no ``data_dir`` and unlinks no log — so it
        needs no reclaim capability and is available on a looking handle. It is
        the only way to clear a row whose identity cannot be proved, and
        without it that row could never be cleared by any means.
        """
        if not self.registry.remove(instance_id):
            raise InstanceNotFoundError(instance_id)
        self._children.pop(instance_id, None)

    def pending_stop(self, instance_id: str) -> InstanceRecord | None:
        """The record a stop currently holds, for the authority it hands off to."""
        return self._pending.get(instance_id)

    # -- launch ----------------------------------------------------------

    def launch(self, request: LaunchRequest) -> InstanceView:
        template = self.templates.get(request.template)
        info = template.describe()
        label = request.name or info.name
        instance_id = slugify(f"{label}-{secrets.token_hex(3)}")
        instance_dir = self.registry.data_root / instance_id
        try:
            instance_dir.mkdir(parents=True)
        except OSError as exc:
            raise InstanceLaunchError(f"could not create {instance_dir} for {label}: {exc}") from exc
        try:
            spec = template.build(request, LaunchContext(instance_id, instance_dir, self.registry))
            return self._start(instance_id, instance_dir, request.template, spec, request.owner)
        except OSError as exc:
            shutil.rmtree(instance_dir, ignore_errors=True)
            # Taking the registry lock, opening the log, building the spec: any
            # of them can fail with the host out of descriptors or processes.
            # Unwrapped, that OSError escaped every caller's EXPECTED_FAILURES
            # and reached an MCP client as bare "[Errno 35] ..." text, with no
            # error_kind to act on.
            raise InstanceLaunchError(f"could not launch {label}: {exc}") from exc
        except BaseException:
            # Nothing was registered, so nothing will ever show this directory
            # to anyone; it is ours to remove.
            shutil.rmtree(instance_dir, ignore_errors=True)
            raise

    def _start(
        self,
        instance_id: str,
        instance_dir: Path,
        template: str,
        spec: LaunchSpec,
        owner: str | None,
    ) -> InstanceView:
        log_path = self.registry.logs_dir / f"{instance_id}.log"
        with self.registry.lock():
            port = spec.port or allocate_port(
                spec.host, port_range=spec.port_range, claimed=self.registry.claimed_ports()
            )
            url = instance_url(spec.host, port)
            values = {
                "host": spec.host,
                "port": str(port),
                "url": url,
                "instance_id": instance_id,
                "instance_dir": str(instance_dir),
            }
            command = [_fill(part, values) for part in spec.command]
            cwd = Path(_fill(str(spec.cwd), values))
            launch_env = {key: _fill(value, values) for key, value in spec.env.items()}
            child = self._spawn(instance_id, command, cwd, launch_env, port, log_path)
            started_at = datetime.now(timezone.utc)
            record = InstanceRecord(
                id=instance_id,
                project=spec.project,
                name=spec.name,
                kind=spec.kind,
                role=spec.role,
                template=template,
                pid=child.pid,
                pgid=child.pid,
                host=spec.host,
                port=port,
                url=url,
                health_path=spec.health_path,
                ready_timeout_seconds=spec.ready_timeout_seconds,
                cwd=str(cwd),
                command=command,
                launch_env=launch_env,
                log_path=str(log_path),
                data_dir=str(instance_dir),
                target_instance_id=spec.target_instance_id,
                labels=spec.labels,
                started_at=started_at,
                owner=owner,
                last_active_at=started_at,
                # Minted now, from the process that was just started: this is
                # the only moment at which the pid is known to be this process
                # and nothing else. A host that cannot mint one writes no
                # token, and everything downstream then refuses to signal on
                # the record rather than guessing.
                identity_token=self.registry.mint_token(child.pid),
            )
            self.registry.put(record)
        self._children[instance_id] = child
        logger.info("launched %s (%s) pid=%s on %s", instance_id, template, child.pid, url)
        return self.view(record)

    def _spawn(
        self,
        instance_id: str,
        command: list[str],
        cwd: Path,
        launch_env: dict[str, str],
        port: int,
        log_path: Path,
    ) -> subprocess.Popen[bytes]:
        env = launch_environment(
            os.environ,
            {
                **launch_env,
                "PORT": str(port),
                ENV_INSTANCE_ID: instance_id,
                ENV_REGISTRY_DIR: str(self.registry.root),
            },
        )
        with open(log_path, "ab") as log:
            try:
                return subprocess.Popen(
                    command,
                    cwd=cwd,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    # Its own group, so stop reaches the workers it forks.
                    start_new_session=True,
                )
            except OSError as exc:
                raise InstanceLaunchError(f"could not start {command[0]!r} in {cwd}: {exc}") from exc

    # -- observe ---------------------------------------------------------

    def _reap(self, record: InstanceRecord) -> InstanceRecord:
        child = self._children.get(record.id)
        if child is None or child.poll() is None:
            return record
        del self._children[record.id]
        if record.exit_code is not None:
            return record
        updated = record.model_copy(
            update={
                "exit_code": child.returncode,
                "last_error": record.last_error or f"exited with code {child.returncode}",
            }
        )
        self.registry.put(updated)
        return updated

    def refresh(self, record: InstanceRecord) -> InstanceView:
        """The record's current view, advancing ``starting`` to ``ready`` if it now answers."""
        record = self._reap(record)
        view = self.view(record)
        if view.state == InstanceState.EXITED and record.last_error is None:
            # Exited without this process seeing it — no exit code to report,
            # but "it is gone" still has to be said, not left for the reader
            # to infer from a state name. Only for a *proved* exit: an
            # unprovable row has failed at nothing, and may be serving.
            record = record.model_copy(update={"last_error": "process is no longer running"})
            self.registry.put(record)
            return self.view(record)
        if view.state not in (InstanceState.STARTING, InstanceState.STALLED):
            return view
        health = probe(record, timeout=LIST_PROBE_TIMEOUT_SECONDS)
        if not health.ok:
            return view
        ready = record.model_copy(update={"ready_at": datetime.now(timezone.utc), "last_error": None})
        self.registry.put(ready)
        return self.view(ready)

    def list(self, project: str | None = None) -> InstanceListing:
        scan = self.registry.scan(project)
        # One memoised window over the whole listing: on a host with no /proc
        # every verdict spawns a `ps`, so a listing that probed per read rather
        # than per record would turn one poll into dozens of processes.
        with self.registry.probe.memoised():
            views = [self.refresh(record) for record in scan.records]
        views.sort(key=lambda v: (v.project, v.role != InstanceRole.MAIN, v.started_at))
        return InstanceListing(instances=views, unreadable=scan.unreadable)

    def get(self, instance_id: str) -> InstanceView:
        """One instance's current view. Reading it counts as using it (see :meth:`touch`)."""
        return self.refresh(self.touch(instance_id))

    def touch(self, instance_id: str, *, now: datetime | None = None) -> InstanceRecord:
        """Record that the instance was just used, and return its record.

        Every read of one instance through the manager calls this — ``get``,
        and so ``health`` and ``wait_ready``, and ``logs`` — because someone
        reading an instance is using it. ``list`` does not: a UI polling the
        list would otherwise keep every instance alive forever.
        """
        stamp = now or datetime.now(timezone.utc)
        record = self.registry.get(instance_id)
        if record is None:
            raise InstanceNotFoundError(instance_id)
        last = record.last_active_at
        if last is not None and (stamp - last).total_seconds() < TOUCH_RESOLUTION_SECONDS:
            return record
        with self.registry.lock():
            current = self.registry.get(instance_id)
            if current is None:
                raise InstanceNotFoundError(instance_id)
            touched = current.model_copy(update={"last_active_at": stamp})
            self.registry.put(touched)
        return touched

    def health(self, instance_id: str) -> InstanceHealth:
        view = self.get(instance_id)
        if view.state == InstanceState.EXITED:
            return InstanceHealth(ok=False, latency_ms=0, error=view.last_error or "not running")
        return probe(view, timeout=HEALTH_TIMEOUT_SECONDS)

    def wait_ready(self, instance_id: str, *, timeout: float | None = None) -> InstanceView:
        """Block until ready, exited, or out of budget; return whichever it was."""
        view = self.get(instance_id)
        deadline = time.monotonic() + (timeout if timeout is not None else view.ready_timeout_seconds)
        while view.state == InstanceState.STARTING and time.monotonic() < deadline:
            time.sleep(_POLL_SECONDS)
            view = self.get(instance_id)
        return view

    def logs(self, instance_id: str, *, tail: int = 200) -> InstanceLogs:
        record = self.touch(instance_id)
        if record.log_path is None:
            return InstanceLogs(path=None, lines=[])
        path = Path(record.log_path)
        if not path.exists():
            return InstanceLogs(path=str(path), lines=[])
        kept: deque[str] = deque(maxlen=max(tail, 1))
        total = 0
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                kept.append(line.rstrip("\n"))
                total += 1
        return InstanceLogs(path=str(path), lines=list(kept), truncated=total > len(kept))

    # -- stop ------------------------------------------------------------

    def _discard_files(self, record: InstanceRecord, *, keep_data: bool) -> None:
        """What stop removes besides the record: the instance's own disk."""
        if record.data_dir and not keep_data:
            try:
                shutil.rmtree(record.data_dir)
            except FileNotFoundError:  # silent-ok: already gone is the outcome stop wants
                pass
            except OSError:
                # The instance is stopped and forgotten either way; what is
                # left is disk, and the operator needs the path to reclaim it.
                logger.exception("stopped %s but could not remove %s", record.id, record.data_dir)
        if record.log_path:
            Path(record.log_path).unlink(missing_ok=True)

    def _terminate(self, record: InstanceRecord, instance_id: str) -> None:
        """SIGTERM the group, then SIGKILL — but only on a re-proved identity.

        The "has it gone?" poll may keep answering from bare group existence:
        a wrong "it has gone" there ends the loop having signalled *nothing*.
        The ``SIGKILL`` step may not. A pid recycled inside the ten-second
        grace window is a stranger, and signalling it on the strength of the
        group still existing is the failure this change exists to prevent.
        """
        pgid = record.pgid
        if pgid is None:
            return
        child = self._children.get(instance_id)
        if not _signal_group(pgid, signal.SIGTERM, child):
            return
        if self._waited_out(pgid, child):
            return
        self._escalate(record, instance_id, pgid, child)

    def _waited_out(self, pgid: int, child: subprocess.Popen[bytes] | None) -> bool:
        """True when the group went away inside its grace period."""
        deadline = time.monotonic() + STOP_GRACE_SECONDS
        while time.monotonic() < deadline:
            if child is not None:
                child.poll()
            if not _signal_group(pgid, 0, child):
                return True
            time.sleep(_POLL_SECONDS)
        return False

    def _escalate(
        self,
        record: InstanceRecord,
        instance_id: str,
        pgid: int,
        child: subprocess.Popen[bytes] | None,
    ) -> None:
        answer = self.registry.liveness(record)
        if answer.liveness is Liveness.DEAD:
            return
        if answer.liveness is Liveness.UNKNOWN:
            # The record is left in place deliberately: a process left running
            # with nothing naming it is a port held by nobody, and this
            # warning is the only trace there is.
            logger.warning(
                "instance %s ignored SIGTERM for %ss and its identity could not be "
                "re-proved (%s); it was left running and its record left in place",
                instance_id,
                STOP_GRACE_SECONDS,
                answer.reason.value,
            )
            return
        logger.warning("instance %s ignored SIGTERM for %ss; killing", instance_id, STOP_GRACE_SECONDS)
        if not _signal_group(pgid, signal.SIGKILL, child):
            return
        if child is not None:
            child.wait(timeout=STOP_GRACE_SECONDS)


def _refusal(record: InstanceRecord) -> str:
    """The refusal an operator reads, with the command that clears the row."""
    return (
        f"cannot prove {record.name} (pid {record.pid}) is still the same process; "
        f"nothing was signalled.\n"
        f"Clear the record with: python -m lore_eden.instances forget {record.id}"
    )


class ReapingInstanceManager(InstanceManager):
    """A manager that was also handed the authority to end what it finds.

    ``stop`` exists only here. A caller holding the looking class fails at the
    call rather than at a flag the callee consults, which is the point: the
    ability to reap is the type of the handle.
    """

    def __init__(self, registry: FileInstanceRegistry, templates: TemplateSource) -> None:
        reaping = reaping_supervisor(_GroupReclaim(self), _RegistryBackend(registry))
        super().__init__(registry, templates, reaping)
        self._reaping = reaping

    def stop(self, instance_id: str, *, keep_data: bool = False) -> None:
        """Stop the process group if it is running, then forget the instance.

        Also the way to dismiss an instance that already exited: its record
        stays in the list, with its log, until someone does this.

        Refuses outright when liveness is unknown — nothing is signalled, no
        record is deleted, no ``data_dir`` is removed and no log is unlinked —
        and says which command clears the row instead. Termination is reached
        only through the shared harness, so the identity token is compared
        inside the same write that takes the record.
        """
        record = self.registry.get(instance_id)
        if record is None:
            raise InstanceNotFoundError(instance_id)
        answer = self.registry.liveness(record)
        if answer.liveness is Liveness.UNKNOWN:
            raise LivenessUnknownError(_refusal(record))
        if record.registration is RegistrationSource.SELF and answer.liveness is Liveness.ALIVE:
            raise NotManagedError(
                f"{record.name} registered itself (pid {record.pid}); stop it where it was started"
            )
        self._pending[instance_id] = record
        try:
            reclaimed = self._reaping.reclaim(instance_id)
        finally:
            self._pending.pop(instance_id, None)
        if reclaimed.outcome is ReclaimOutcome.REFUSED_UNKNOWN:
            raise LivenessUnknownError(_refusal(record))
        if reclaimed.outcome is ReclaimOutcome.NOT_OWNED:
            # Another writer wrote over the record between the probe and the
            # write. Nothing was signalled, and the id no longer names what
            # the caller asked about.
            raise InstanceNotFoundError(instance_id)
        self._children.pop(instance_id, None)
        self._discard_files(record, keep_data=keep_data)


    # -- restart ---------------------------------------------------------

    def restart(self, instance_id: str) -> InstanceView:
        """Stop the process group and run the same command again, as the same instance.

        Same id, port, URL, data directory and log, so a client pointed at a
        restarted server keeps working without being told. It is how a
        server picks up a code change — a launched server runs no reloader —
        and how an exited instance is retried with its history intact.

        It runs what was launched, not what the template would build now: a
        rebuild would take a fresh database snapshot and re-resolve a client's
        target, and the point of a restart is that nothing else changes.
        """
        record = self.registry.get(instance_id)
        if record is None:
            raise InstanceNotFoundError(instance_id)
        if record.registration is RegistrationSource.SELF:
            raise NotManagedError(
                f"{record.name} registered itself (pid {record.pid}); restart it where it was started"
            )
        if record.launch_env is None:
            # Restarting with no template environment would start the process
            # on whatever the launcher inherited — for a sandboxed server, the
            # main database. Refused rather than guessed.
            raise InstanceLaunchError(
                f"{record.name} was launched before restart recorded its environment; "
                "stop it and launch it again"
            )
        answer = self.registry.liveness(record)
        if answer.liveness is Liveness.UNKNOWN:
            # Same refusal as stop: signalling a pid whose identity cannot be
            # proved may be signalling a stranger that inherited it.
            raise LivenessUnknownError(_refusal(record))
        if answer.liveness is Liveness.ALIVE and record.pgid is not None:
            self._terminate(record, instance_id)
        self._children.pop(instance_id, None)
        log_path = Path(record.log_path) if record.log_path else self.registry.logs_dir / f"{instance_id}.log"
        stamp = datetime.now(timezone.utc)
        try:
            with self.registry.lock():
                current = self.registry.get(instance_id)
                if current is None or current.identity_token != record.identity_token:
                    # Stopped, or restarted, by someone else while this one was
                    # terminating it: the id no longer names what was asked about.
                    raise InstanceNotFoundError(instance_id)
                with open(log_path, "a", encoding="utf-8") as log:
                    log.write(f"--- restarted {stamp.isoformat()} ---\n")
                child = self._spawn(
                    instance_id, current.command, Path(current.cwd or "."), record.launch_env,
                    current.port, log_path,
                )
                restarted = current.model_copy(
                    update={
                        "pid": child.pid,
                        "pgid": child.pid,
                        # Minted from the process just started, as launch does;
                        # the old token names a process that is gone.
                        "identity_token": self.registry.mint_token(child.pid),
                        "started_at": stamp,
                        "ready_at": None,
                        "exit_code": None,
                        "last_error": None,
                        "log_path": str(log_path),
                        "last_active_at": stamp,
                        "idle_stopped_at": None,
                    }
                )
                self.registry.put(restarted)
        except OSError as exc:
            # Same reasoning as launch: an unwrapped OSError reaches an MCP
            # client as bare errno text with no error_kind.
            raise InstanceLaunchError(f"could not restart {record.name}: {exc}") from exc
        self._children[instance_id] = child
        logger.info("restarted %s pid=%s on %s", instance_id, child.pid, restarted.url)
        return self.view(restarted)

    # -- idle ------------------------------------------------------------

    def stop_idle(
        self,
        *,
        idle: timedelta,
        keep: Callable[[InstanceRecord], bool],
        now: datetime | None = None,
        project: str | None = None,
    ) -> IdleSweep:
        """Stop every launched branch instance unused for at least ``idle``.

        Only what this library launched and may stop is considered: launcher-
        registered branch instances. A main instance, and anything that registered itself,
        is someone else's to stop. Idleness runs from ``last_active_at`` (or
        ``started_at`` on an older record). ``keep`` is the host's veto, asked
        only of an instance already past the window — loregarden spares one
        whose launching run is still in flight. An exception from it
        propagates: an instance nobody could judge is not stopped on a guess.

        A stopped instance is not forgotten the way :meth:`stop` forgets one.
        Its record stays, ``exited``, with ``idle_stopped_at`` and the reason in
        ``last_error``, and its log and data stay with it, until someone
        dismisses it with :meth:`stop`. An instance that cannot be stopped is
        left running, untouched, and reported in ``failed`` — including one
        idle past the window whose identity cannot be proved, which is never
        signalled on a guess.
        """
        if idle <= timedelta(0):
            raise ValueError(f"idle window must be positive, got {idle}")
        if not hasattr(os, "killpg"):
            return IdleSweep(
                disabled_reason=(
                    "this platform cannot signal a process group, so an idle "
                    "instance cannot be stopped cleanly"
                )
            )
        stamp = now or datetime.now(timezone.utc)
        sweep = IdleSweep()
        for record in self.registry.scan(project).records:
            last = _idle_since(record, idle=idle, now=stamp)
            if last is None:
                continue
            answer = self.registry.liveness(record)
            if answer.liveness is Liveness.DEAD:
                continue
            if answer.liveness is Liveness.UNKNOWN:
                error = f"identity could not be proved ({answer.reason.value}); left running"
                logger.warning("idle sweep did not stop %s: %s", record.id, error)
                sweep.failed.append(IdleFailure(id=record.id, name=record.name, error=error))
                continue
            if not keep(record):
                self._stop_idle_one(record, last=last, now=stamp, sweep=sweep)
        return sweep

    def _stop_idle_one(
        self, record: InstanceRecord, *, last: datetime, now: datetime, sweep: IdleSweep
    ) -> None:
        # Read again: it may have been used, restarted or dismissed since the
        # scan, and stopping an instance someone just touched is the one
        # mistake this sweep must not make.
        current = self.registry.get(record.id)
        if (
            current is None
            or current.pid != record.pid
            or current.pgid is None
            or current.identity_token != record.identity_token
        ):
            return
        if (current.last_active_at or current.started_at) > last:
            return
        try:
            self._terminate(current, current.id)
        except OSError as exc:
            logger.warning("idle sweep could not stop %s: %s", current.id, exc)
            sweep.failed.append(IdleFailure(id=current.id, name=current.name, error=str(exc)))
            return
        after = self.registry.liveness(current)
        if after.liveness is not Liveness.DEAD:
            error = (
                f"process group {current.pgid} is still running after SIGKILL"
                if after.liveness is Liveness.ALIVE
                else f"process group {current.pgid} could not be shown to have exited "
                f"({after.reason.value})"
            )
            logger.warning("idle sweep could not stop %s: %s", current.id, error)
            sweep.failed.append(IdleFailure(id=current.id, name=current.name, error=error))
            return
        self._children.pop(current.id, None)
        idle_seconds = int((now - last).total_seconds())
        with self.registry.lock():
            latest = self.registry.get(current.id)
            if latest is None:
                return
            self.registry.put(
                latest.model_copy(
                    update={
                        "idle_stopped_at": now,
                        "last_error": (
                            f"stopped after {_minutes(idle_seconds)} with no activity "
                            f"(last used {last.isoformat(timespec='seconds')})"
                        ),
                    }
                )
            )
        logger.info("idle sweep stopped %s after %ss unused", current.id, idle_seconds)
        sweep.stopped.append(
            IdleStop(id=current.id, name=current.name, last_active_at=last, idle_seconds=idle_seconds)
        )

def instance_manager(
    registry: FileInstanceRegistry, templates: TemplateSource
) -> InstanceManager:
    """A manager that can look, launch and forget, and cannot stop anything.

    It has no ``stop`` attribute, because it was never handed an authority to
    build one out of.
    """
    return InstanceManager(registry, templates, supervisor(_RegistryBackend(registry)))


def reaping_instance_manager(
    registry: FileInstanceRegistry, templates: TemplateSource
) -> ReapingInstanceManager:
    """A manager that can also stop what it launched."""
    return ReapingInstanceManager(registry, templates)


def _idle_since(record: InstanceRecord, *, idle: timedelta, now: datetime) -> datetime | None:
    """When ``record`` was last used, if it is a stoppable instance idle past ``idle``.

    Liveness is the caller's to prove: this reads only the record.
    """
    if (
        record.registration is not RegistrationSource.LAUNCHER
        or record.role != InstanceRole.BRANCH
        or record.pgid is None
    ):
        return None
    last = record.last_active_at or record.started_at
    return last if now - last >= idle else None


def _minutes(seconds: int) -> str:
    minutes = seconds // 60
    return f"{minutes} min" if minutes else f"{seconds}s"


def _signal_group(pgid: int, sig: int, child: subprocess.Popen[bytes] | None) -> bool:
    """Send ``sig`` to the group; ``False`` when it has no live member left.

    macOS answers ``EPERM``, not ``ESRCH``, for a group whose only member is
    a leader that has exited — whether it is an unreaped zombie or still
    tearing down after SIGTERM, before ``poll()`` can see it go. A loaded
    host stretches the second window long enough for a stop's probe to land
    in it. That answer is ours to interpret only when the leader is our own
    child: wait briefly for it to finish exiting and reap it, then ask again,
    so what decides is the group's real membership. An ``EPERM`` on any
    other group, from a child that outlives the wait, or one that survives
    the reap, is a real permission failure and raises.
    """
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        if child is None or not _reap(child):
            raise
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return False
    return True


def _reap(child: subprocess.Popen[bytes]) -> bool:
    """Reap ``child``, giving one still exiting time to finish; ``False`` if it does not."""
    try:
        child.wait(timeout=_EXIT_SETTLE_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return True
