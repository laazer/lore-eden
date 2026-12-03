"""Every value the supervision harness passes around, and every enum it has.

The package's enums all live here, as they do in ``capacity/records.py`` and
``instances/models.py``: the enum-home gate computes a package's home from the
enums a diff adds, and a package that scattered them would fail it.

Nothing in this module reaches a process, a clock or a database. A record that
spawned would put the probe inside the value it describes, and one that
imported a driver would make every host that handles one install it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType


class Liveness(str, Enum):
    """Whether supervised work is still the work the record names.

    Three answers, not two. A local probe may be unable to prove either way —
    an unreadable ``/proc`` entry, a missing ``ps``, a record written on
    another host — and a supervisor that rounded that to "dead" would signal a
    process it had not identified. A remote backend has no pid at all, so the
    answer cannot be pid-shaped in the first place.
    """

    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


class LivenessReason(str, Enum):
    """Why the verdict was what it was.

    ``DEAD`` comes only from ``BOOT_CHANGED``, ``OWNER_ABSENT`` and
    ``PID_REUSED``, each of which is a proof about the token rather than a bare
    existence check. Everything else that cannot be proved is ``UNKNOWN``.
    """

    IDENTITY_MATCHED = "identity_matched"
    OWNER_ABSENT = "owner_absent"
    PID_REUSED = "pid_reused"
    BOOT_CHANGED = "boot_changed"
    IDENTITY_UNPROVABLE = "identity_unprovable"
    FOREIGN_HOST = "foreign_host"
    MALFORMED_TOKEN = "malformed_token"
    NO_TOKEN = "no_token"


class ProbeKind(str, Enum):
    """Which probe minted a token.

    Carried in the token itself, so a token from one kind is never read by
    another: the two local kinds' ``start`` values mean different things — raw
    clock ticks and epoch seconds — and comparing them as numbers would answer
    ``PID_REUSED`` on a process that never changed.
    """

    PROC_STAT = "proc_stat"
    PS_LSTART = "ps_lstart"
    #: A container, identified by its id **and** its start time. Minted by
    #: ``lore_eden.execution.container``, which is the one place that can read
    #: it, and a member here rather than there so the cross-kind check keeps
    #: working: a token from one kind read by another answers
    #: ``MALFORMED_TOKEN`` and never ``DEAD``.
    DOCKER_CONTAINER = "docker_container"
    NONE = "none"


class ReclaimOutcome(str, Enum):
    """What a reclaim did, in the words a caller has to act on."""

    RECLAIMED = "reclaimed"
    NOT_OWNED = "not_owned"
    REFUSED_UNKNOWN = "refused_unknown"
    ALREADY_GONE = "already_gone"


@dataclass(frozen=True)
class LivenessAnswer:
    """One probe's answer, with the reason and the moment it was taken.

    There is no ``pid`` field: a backend supervising a container, a pod or a
    queue lease returns this same value. ``detail`` carries only the
    probe-side half of an explanation — "no /proc, and ps is unavailable" —
    never a pid, because the pid belongs to the caller's own record and the
    sentence an operator reads is composed where that record lives.
    """

    liveness: Liveness
    reason: LivenessReason
    probed_at: datetime
    detail: str = ""


@dataclass(frozen=True)
class SupervisedRecord:
    """One piece of supervised work, as the store holds it.

    Two halves, deliberately distinct fields with distinct meanings:

    *Where to reach it* — ``backend_id``, ``address``, ``labels``,
    ``declared_at``. Discovery data. Every one of these values can outlive the
    process it describes, which is exactly why none of them proves anything.

    *Who owns it* — ``identity_token`` and ``record_version``. The token is
    what makes "this record names the work I am about to end" a provable
    claim; the version is what makes "the record has not moved since I read
    it" one. A record carrying neither is discovery data, not ownership.
    """

    record_id: str
    backend_id: str
    address: str
    declared_at: datetime
    labels: Mapping[str, str] = field(default_factory=dict)
    identity_token: str = ""
    record_version: int = 0

    def __post_init__(self) -> None:
        # Copied, then made read-only: a store that kept the mapping it was
        # handed would let a caller edit a declared record with no write and
        # no lock, and the two stores would disagree about whether it could.
        object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))


@dataclass(frozen=True)
class RecordChange:
    """What a successful conditional write does to the record it took.

    ``remove`` deletes it; otherwise it is kept with its version bumped, which
    is what makes a second holder of the same read unable to take it too.
    """

    remove: bool = False
    note: str = ""
    reclaimed_at: datetime | None = None


@dataclass(frozen=True)
class ReclaimedRecord:
    """What a reclaim did, and the verdict it decided on.

    The verdict travels with the outcome because the caller has to build an
    operator-facing sentence out of it: "it was already gone" and "I could not
    tell" are different things to say, and only one of them is a refusal.
    """

    record_id: str
    outcome: ReclaimOutcome
    liveness: Liveness
