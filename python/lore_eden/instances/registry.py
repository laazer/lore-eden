"""The on-disk registry of local instances.

One JSON file per instance under a directory every process on the machine can
read, so discovery needs no running control plane: a shell script, a Vite
config, or another project's tooling finds a server by reading a file. The
directory is ``$LORE_EDEN_INSTANCES_DIR``, or ``~/.lore-eden/instances``.

Writes go through a temp file and ``os.replace``, so a reader never sees half a
record. Port allocation holds an ``flock`` on the directory, so two launchers
cannot claim the same port. Both are POSIX; this module is not for Windows.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from lore_eden.env_names import ENV_INSTANCE_ID, ENV_REGISTRY_DIR
from lore_eden.instances.models import (
    InstanceKind,
    InstanceRecord,
    InstanceRole,
    InstanceState,
    InstanceView,
    RegistrationSource,
    UnreadableRecord,
)
from lore_eden.instances.ports import instance_url
from lore_eden.supervision import (
    IdentityProbe,
    Liveness,
    LivenessAnswer,
    LivenessReason,
    NoIdentityProbe,
    ProcStatIdentity,
    PsIdentity,
    run_command,
)

logger = logging.getLogger(__name__)


_ID_UNSAFE = re.compile(r"[^a-z0-9-]+")


def default_registry_dir() -> Path:
    configured = os.environ.get(ENV_REGISTRY_DIR)
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".lore-eden" / "instances"


def slugify(text: str) -> str:
    """A lowercase, dash-separated form safe for a filename and a URL segment."""
    slug = _ID_UNSAFE.sub("-", text.lower()).strip("-")
    return slug or "instance"


def default_identity_probe() -> IdentityProbe:
    """The strongest identity probe this host can actually run.

    Chosen by asking each probe whether it is available, not by branching on
    the platform: the probes take their inputs by injection precisely so that
    a suite can drive both on a host that has only one, and the one place a
    default is picked should answer the same question the probe itself does.

    A host with neither path gets :class:`NoIdentityProbe`, which can still
    prove a pid absent — so a port is released — and can never prove one
    present, so nothing is signalled on its say-so.
    """
    on_proc = ProcStatIdentity()
    if on_proc.available():
        return on_proc
    through_ps = PsIdentity(run_command)
    if through_ps.available():
        return through_ps
    return NoIdentityProbe()


#: R5.3.1's table, first match winning. ``UNKNOWN`` wins over everything else,
#: including a stamped ``ready_at``: a record that once answered its probe says
#: nothing about whether that pid is still the process that answered.
_STATE_BY_LIVENESS: dict[Liveness, InstanceState] = {
    Liveness.UNKNOWN: InstanceState.UNKNOWN,
    Liveness.DEAD: InstanceState.EXITED,
}

#: The operator-facing half of an unprovable verdict, by the reason for it.
#: A table rather than an `if` chain, and a row that says "can't tell" and
#: nothing more is a dead end the operator cannot act on.
_UNPROVABLE_CLAUSE: dict[LivenessReason, str] = {
    LivenessReason.IDENTITY_UNPROVABLE: (
        "this host cannot prove that pid is still the same process ({detail})"
    ),
    LivenessReason.FOREIGN_HOST: (
        "its record was written on another host, so this host cannot check it"
    ),
    LivenessReason.MALFORMED_TOKEN: (
        "its record carries no usable identity token, so this host cannot check it"
    ),
    LivenessReason.NO_TOKEN: (
        "its record predates identity tokens, so this host cannot check it"
    ),
}
_UNPROVABLE_FALLBACK = "this host could not check whether that pid is still the same process"

#: How ``resolve`` orders two records of one name. "Live ones win" still holds,
#: and an unprovable record is closer to live than a proved-dead one is.
_RESOLVE_RANK: dict[Liveness, int] = {Liveness.ALIVE: 0, Liveness.UNKNOWN: 1, Liveness.DEAD: 2}


def liveness_detail(record: InstanceRecord, answer: LivenessAnswer) -> str | None:
    """Why liveness could not be proved, in a sentence naming the next fact.

    ``None`` for a proved verdict: there is nothing an operator needs told
    about a row whose state already says what happened.
    """
    if answer.liveness is not Liveness.UNKNOWN:
        return None
    clause = _UNPROVABLE_CLAUSE.get(answer.reason, _UNPROVABLE_FALLBACK)
    return (
        f"Was launched as pid {record.pid}; "
        f"{clause.format(detail=answer.detail)}. Nothing has been signalled."
    )


def derive_state(
    record: InstanceRecord, *, liveness: Liveness, now: datetime
) -> InstanceState:
    """The state a record is in, given what the identity probe answered.

    Takes a three-valued verdict and not a bool, because a bool has no third
    answer and every caller that was handed one had to round the third away.
    """
    settled = _STATE_BY_LIVENESS.get(liveness)
    if settled is not None:
        return settled
    if record.ready_at is not None:
        return InstanceState.READY
    elapsed = (now - record.started_at).total_seconds()
    if elapsed > record.ready_timeout_seconds:
        return InstanceState.STALLED
    return InstanceState.STARTING


@dataclass
class RegistryScan:
    records: list[InstanceRecord] = field(default_factory=list)
    unreadable: list[UnreadableRecord] = field(default_factory=list)


class FileInstanceRegistry:
    """Instance records as JSON files under ``root``."""

    def __init__(self, root: Path | None = None, *, probe: IdentityProbe | None = None) -> None:
        #: How this registry proves a record still names the process it named.
        #: Injected, so a suite can drive a probe no host it runs on has.
        self.probe = probe if probe is not None else default_identity_probe()
        self.root = (root or default_registry_dir()).resolve()
        self.records_dir = self.root / "records"
        self.logs_dir = self.root / "logs"
        self.data_root = self.root / "data"
        for directory in (self.records_dir, self.logs_dir, self.data_root):
            directory.mkdir(parents=True, exist_ok=True)

    # -- storage ---------------------------------------------------------

    def _path(self, instance_id: str) -> Path:
        if slugify(instance_id) != instance_id:
            # An id reaches here from a URL. Refusing anything that is not
            # already a slug is what keeps `../` out of the path.
            raise KeyError(instance_id)
        return self.records_dir / f"{instance_id}.json"

    def put(self, record: InstanceRecord) -> None:
        path = self._path(record.id)
        tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
        tmp.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, instance_id: str) -> InstanceRecord | None:
        try:
            path = self._path(instance_id)
        except KeyError:
            return None
        if not path.exists():
            return None
        return InstanceRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def remove(self, instance_id: str) -> bool:
        try:
            self._path(instance_id).unlink()
        except FileNotFoundError:
            return False
        return True

    def scan(self, project: str | None = None) -> RegistryScan:
        scan = RegistryScan()
        for path in sorted(self.records_dir.glob("*.json")):
            try:
                record = InstanceRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, ValidationError) as exc:
                logger.warning("unreadable instance record %s: %s", path, exc)
                scan.unreadable.append(UnreadableRecord(path=str(path), error=str(exc)))
                continue
            if project is None or record.project == project:
                scan.records.append(record)
        return scan

    # -- derived views ---------------------------------------------------

    def mint_token(self, pid: int) -> str | None:
        """An identity token for ``pid``, or ``None`` if this host cannot mint one.

        A launch must not fail because the probe could not read a start time;
        the record is simply written without proof, and everything downstream
        then refuses to signal on it rather than guessing.
        """
        try:
            return self.probe.mint(pid)
        except OSError as exc:
            logger.warning("could not mint an identity token for pid %s: %s", pid, exc)
            return None

    def liveness(self, record: InstanceRecord) -> LivenessAnswer:
        """Whether ``record``'s pid is still the process the record names."""
        return self.probe.verdict(record.identity_token)

    def view(self, record: InstanceRecord, *, now: datetime | None = None) -> InstanceView:
        return self.view_of(record, self.liveness(record), now=now)

    def view_of(
        self, record: InstanceRecord, answer: LivenessAnswer, *, now: datetime | None = None
    ) -> InstanceView:
        """The view for a verdict already in hand, so a reader probes once.

        ``actions`` is left empty here: what a caller may do depends on the
        handle it holds, which is the manager's question and not the
        registry's.
        """
        state = derive_state(record, liveness=answer.liveness, now=now or datetime.now(timezone.utc))
        return InstanceView(
            **record.model_dump(),
            state=state,
            liveness_detail=liveness_detail(record, answer),
        )

    def claimed_ports(self) -> set[int]:
        """Ports that may still be held, in any project.

        An unprovable record keeps its port. The port may genuinely still be
        held, and handing it to a new instance is a collision; only a *proved*
        dead holder releases one.
        """
        with self.probe.memoised():
            return {
                r.port
                for r in self.scan().records
                if self.liveness(r).liveness is not Liveness.DEAD
            }

    def find_main(self, project: str, kind: InstanceKind = InstanceKind.SERVER) -> InstanceRecord | None:
        """The main instance of ``project`` whose identity this host can prove.

        Requires ``ALIVE``: a target whose identity cannot be proved is not one
        to launch against, because its port may be someone else's now.
        """
        with self.probe.memoised():
            for record in self.scan(project).records:
                if record.role != InstanceRole.MAIN or record.kind != kind:
                    continue
                if self.liveness(record).liveness is Liveness.ALIVE:
                    return record
        return None

    def resolve(self, project: str | None, ref: str) -> InstanceRecord | None:
        """An instance by id, or by name within ``project``; live ones win.

        A direct id lookup ignores liveness entirely — an operator has to be
        able to name the row they want to clear.
        """
        direct = self.get(ref) if slugify(ref) == ref else None
        if direct is not None:
            return direct
        named = [r for r in self.scan(project).records if r.name == ref]
        with self.probe.memoised():
            named.sort(key=lambda r: (_RESOLVE_RANK[self.liveness(r).liveness], -r.started_at.timestamp()))
        return named[0] if named else None

    # -- locking ---------------------------------------------------------

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Exclusive across processes, for check-then-claim of a port."""
        with open(self.root / ".lock", "a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@dataclass
class SelfRegistration:
    """Handle for a process that registered itself; release it on shutdown."""

    registry: FileInstanceRegistry
    record: InstanceRecord

    def release(self) -> None:
        """Remove the record, but only if it still describes this process.

        Compares the *identity token* and not the pid. A second main that
        started after this one overwrote the record — and the kernel may well
        have handed it the same pid, which is the same number — so the pid
        comparison this used to make was the right instinct with the wrong
        token. With no token there is no proof of ownership, and removing a
        record on no proof is how a live server disappears from the list.
        """
        token = self.record.identity_token
        if not token:
            return
        current = self.registry.get(self.record.id)
        if current is not None and current.identity_token == token:
            self.registry.remove(self.record.id)


def register_self(
    registry: FileInstanceRegistry,
    *,
    project: str,
    name: str,
    kind: InstanceKind,
    host: str,
    port: int,
    role: InstanceRole = InstanceRole.MAIN,
    health_path: str | None = "/health",
    labels: dict[str, str] | None = None,
) -> SelfRegistration | None:
    """Advertise the running process so other tools can find it.

    Returns None — registering nothing — when this process was started by a
    launcher, which has already written the authoritative record for it. The
    id is stable (``project-name``), so a restarted main replaces its own
    record rather than accumulating dead ones.
    """
    if os.environ.get(ENV_INSTANCE_ID):
        return None
    now = datetime.now(timezone.utc)
    record = InstanceRecord(
        id=slugify(f"{project}-{name}"),
        project=project,
        name=name,
        kind=kind,
        role=role,
        pid=os.getpid(),
        registration=RegistrationSource.SELF,
        identity_token=registry.mint_token(os.getpid()),
        host=host,
        port=port,
        url=instance_url(host, port),
        health_path=health_path,
        started_at=now,
        # It is serving requests by the time it can register itself.
        ready_at=now,
        labels=labels or {},
    )
    registry.put(record)
    return SelfRegistration(registry, record)

