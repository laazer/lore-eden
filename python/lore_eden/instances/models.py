"""What a locally running instance is, as the registry records it.

An *instance* is one process serving one port: a backend a feature branch
needs, or a dev client pointed at some backend. The record is what any other
process — another project's tooling, a UI, a shell script — needs to find it
and connect to it, and nothing more.

State is derived when a record is read, never trusted from the file. A record
says a process was started; only the process table says it is still there, and
a registry that believed its own files would report a crashed server as
running for as long as nobody looked.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, model_validator


class InstanceKind(str, Enum):
    """What the process serves. A client usually targets a server instance."""

    SERVER = "server"
    CLIENT = "client"


class InstanceRole(str, Enum):
    """Why the instance exists.

    ``MAIN`` is the long-lived shared instance a project normally runs, which
    registers itself; ``BRANCH`` is one spun up to exercise a change and torn
    down after. A UI-only change runs a branch client against the main server;
    a server change runs a branch server of its own.
    """

    MAIN = "main"
    BRANCH = "branch"


class InstanceState(str, Enum):
    """Derived at read time from the process table and the readiness probe."""

    #: Alive, and has not yet answered its readiness probe.
    STARTING = "starting"
    #: Alive and answered its readiness probe at least once.
    READY = "ready"
    #: Alive, but never became ready inside its budget. Still running, so it
    #: still holds its port — it is not the same answer as exited.
    STALLED = "stalled"
    #: The process is gone. Kept until someone dismisses it, so a crash is
    #: visible with its log rather than silently vanishing from the list.
    EXITED = "exited"
    #: Nothing could be proved either way — the record was written on another
    #: host, carries no identity token, or this host cannot read a process
    #: start time. Not an outcome: the absence of one. Nothing is signalled on
    #: an instance in this state, and an operator clears it with `forget`.
    UNKNOWN = "unknown"


class RegistrationSource(str, Enum):
    """Who wrote the record — provenance, and never a permission.

    This replaced a ``managed: bool`` whose own docstring was "True when the
    launcher started it and *may therefore stop it*": a permission, in a bool,
    in a world-readable JSON file, read as a gate by three callers and mirrored
    to the browser. What a caller may do is computed by the server into
    :attr:`InstanceView.actions`; nothing reads this field to decide that.
    """

    #: A launcher started it and wrote this record for it.
    LAUNCHER = "launcher"
    #: The process advertised itself. Someone else started it.
    SELF = "self"


class InstanceAction(str, Enum):
    """What the server says this caller may do with a row.

    Reading a log is deliberately not here: ``log_path is not None`` is data,
    not permission, and a button driven by data does not belong in a list of
    things a caller is allowed to do.
    """

    #: Stop it if it is running, and remove its record either way.
    STOP = "stop"
    #: Remove the record and nothing else. Signals nothing, so it needs no
    #: reclaim capability — it is the only way to clear a row whose identity
    #: cannot be proved.
    FORGET = "forget"


class InstanceRecord(BaseModel):
    """One instance, as written to the registry."""

    id: str
    #: Namespaces instances in a registry several projects share.
    project: str
    #: Human label, unique only within intent: "main", "feat-login".
    name: str
    kind: InstanceKind
    role: InstanceRole
    #: The template it was launched from; None for a self-registered process.
    template: str | None = None
    pid: int
    #: The process group the launcher created. Stopping signals the group, so
    #: a server that forked workers does not leave them holding the port. It is
    #: also the guard against PID reuse: a recycled pid is a different group.
    pgid: int | None = None
    #: Who wrote this record. Provenance, not permission — see
    #: :class:`RegistrationSource`.
    registration: RegistrationSource = RegistrationSource.LAUNCHER
    #: Proof that ``pid`` is still the process the launcher started, minted by
    #: this host's identity probe. Optional, so a record already on disk stays
    #: readable: it probes as unknown and is refused rather than signalled.
    identity_token: str | None = None
    host: str
    port: int
    url: str
    #: Path probed for readiness, relative to ``url``. None means "listening is
    #: ready enough" — the probe then only checks the port accepts connections.
    health_path: str | None = None
    ready_timeout_seconds: float = 120.0
    cwd: str | None = None
    command: list[str] = Field(default_factory=list)
    #: The template's own environment, placeholders filled, as launched — not
    #: the inherited one. Restart needs it to run the same process again: a
    #: sandbox restarted without it would inherit its launcher's database.
    #: None on a record written before restart existed, which restart refuses.
    launch_env: dict[str, str] | None = None
    log_path: str | None = None
    #: The instance's private directory — a database snapshot, caches.
    data_dir: str | None = None
    #: For a client: the server instance it talks to.
    target_instance_id: str | None = None
    #: Free-form facts a host wants shown: branch, worktree, database mode.
    labels: dict[str, str] = Field(default_factory=dict)
    started_at: datetime
    ready_at: datetime | None = None
    exit_code: int | None = None
    #: Why the instance failed, in words an operator can act on.
    last_error: str | None = None
    #: Who launched it, in the host's own terms (loregarden writes the run id).
    #: The library never interprets it: a host's keep-alive predicate for
    #: :meth:`InstanceManager.stop_idle` reads it to spare an instance whose
    #: owner is still working.
    owner: str | None = None
    #: When the instance was last used through the manager (read, probed, its
    #: log tailed, restarted). None on a record written before this existed,
    #: and idleness then counts from ``started_at``.
    last_active_at: datetime | None = None
    #: Set when :meth:`InstanceManager.stop_idle` stopped it. The record is kept,
    #: ``exited`` with the reason in ``last_error``, until someone dismisses it,
    #: so an idle stop is visible rather than an instance silently vanishing.
    idle_stopped_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _registration_from_legacy_managed(cls, data: object) -> object:
        """Read a record written before ``managed`` became ``registration``.

        Without this, pydantic's default ``extra="ignore"`` drops ``managed``
        and takes the field default — silently promoting the self-registered
        main server to ``launcher`` and offering Stop on a process this host
        has no business stopping. An explicit ``registration`` wins, so a new
        record is never re-derived from a stale field a host left behind.
        """
        # A JSON object off disk, written by a build that predates this
        # field. There is no model to parse it into yet — parsing it is what
        # this validator does.
        if not isinstance(data, dict):  # py-org: allow-isinstance
            return data
        if data.get("registration") is not None or data.get("managed") is None:
            return data
        source = RegistrationSource.LAUNCHER if data["managed"] else RegistrationSource.SELF
        return {**data, "registration": source}


class InstanceView(InstanceRecord):
    """A record with the state derived from the live process table.

    ``actions`` is the server's answer to "what may this caller do with this
    row", computed from the record's provenance, the liveness verdict and
    whether the manager holding it can reap at all. The client renders exactly
    those and reads nothing else to decide: a permission flag a client could
    read out of a record is the defect ``managed`` was deleted for, and a
    client deciding from one reproduces it a layer up.
    """

    state: InstanceState
    #: What this caller may do with the row, decided here.
    actions: list[InstanceAction] = Field(default_factory=list)
    #: Why there is no Stop, when there is not. Shown in the action slot.
    no_stop_reason: str | None = None
    #: Why liveness could not be proved, in words an operator can act on.
    #: Set only for the unknown verdict, and never ``last_error``, which means
    #: why the instance *failed* — a probe that cannot answer is not a failure
    #: of the instance, and may well be running fine.
    liveness_detail: str | None = None
    #: Kept off every response: a host's template may put a credential in its
    #: environment, and a listing is for finding instances, not reading them.
    launch_env: dict[str, str] | None = Field(default=None, exclude=True)


class UnreadableRecord(BaseModel):
    """A registry file that could not be parsed.

    Reported rather than skipped: a listing that quietly drops a file is a
    running server nobody can find, still holding its port.
    """

    path: str
    error: str


class InstanceListing(BaseModel):
    instances: list[InstanceView]
    unreadable: list[UnreadableRecord] = Field(default_factory=list)


class InstanceHealth(BaseModel):
    ok: bool
    latency_ms: int
    #: Empty when ok; otherwise what failed.
    error: str = ""
    status_code: int | None = None


class IdleStop(BaseModel):
    """One instance an idle sweep stopped."""

    id: str
    name: str
    last_active_at: datetime
    idle_seconds: int


class IdleFailure(BaseModel):
    """One idle instance the sweep could not stop; it is left running and untouched."""

    id: str
    name: str
    error: str


class IdleSweep(BaseModel):
    """What one :meth:`InstanceManager.stop_idle` pass did."""

    stopped: list[IdleStop] = Field(default_factory=list)
    failed: list[IdleFailure] = Field(default_factory=list)
    #: Non-empty when the sweep cannot run on this host at all, and why. A host
    #: should stop sweeping and say so rather than retry it every pass.
    disabled_reason: str = ""


class InstanceLogs(BaseModel):
    path: str | None
    lines: list[str]
    #: True when the file held more lines than were returned.
    truncated: bool = False
