"""Two claim stores under one contract: one in memory, one on disk.

What this survives, said rather than implied. A claim is written whole through
``os.replace``, which is a POSIX rename — atomic with respect to any other
process — so a reader never sees half a record and the claim is still there
after a ``SIGKILL``, an OOM kill, a container eviction or a reboot. That is
**process death**, and it is the whole of what criterion 7 names.

It is **not power loss**, and that limit is deliberate rather than overlooked.
Surviving power loss needs an Fsync of the record *and* of the directory
holding it, since a rename reaching the disk does not imply the directory
entry did; neither is here, and adding either would be the first such call in
this repository and a divergence from the convention
``capacity/file_store.py`` states in words. A later ticket that wants it
changes this docstring in the same edit.

The guard is inside the write. A store that read the record, compared the
owner in Python and *then* wrote — without holding a lock across both —
reproduces the very defect this interface exists to close while passing every
single-process test. So ``flock`` is taken before the record is read and
released after the write, which is where ``supervision/file_store.py`` already
puts it and where it is correct. The admission of a single sweeper is a
**guarded record in the store**, not that lock: ``flock`` is local to a kernel
under options nothing here can state, and two hosts sharing a store is the
case a sweep exists for.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lore_eden.execution.claims import exhausted, spend_attempt
from lore_eden.execution.records import ClaimOutcome, TurnClaim

logger = logging.getLogger(__name__)

_SUFFIX = ".json"
_LOCK_NAME = ".lock"
_ADMISSION_NAME = ".sweeper-admission"

#: The longest an admission may sit unreleased before another sweeper may take
#: it. A host killed mid-sweep releases nothing — that is the case recovery is
#: for — and an admission nobody can ever take again is a sweep that silently
#: stops happening.
ADMISSION_TTL = timedelta(minutes=15)

#: The longest a record's own file name may be before it is hashed instead. A
#: turn id is a caller's string — a ticket slug, a stage and a timestamp reach
#: this — and 255 bytes is the per-component limit on every filesystem this
#: runs on, so an id used verbatim raises ``OSError`` from inside ``claim()``
#: at the one moment the turn has started and nothing has recorded it.
MAX_NAME_LENGTH = 120


def record_name(turn_id: str) -> str:
    """A file name for that turn, reversible for the ids a human reads.

    Percent-encoded rather than sanitised by replacement. A store that mapped
    ``/`` to ``_`` would collapse ``a/b`` and ``a_b`` into one claim, so two
    different turns would share it: the second host is told its turn is in
    flight and the first is given up by somebody else's teardown. A name too
    long for a filesystem falls back to a digest, which is still one name per
    id — the id itself is kept inside the record either way.
    """
    quoted = urllib.parse.quote(turn_id, safe="")
    if len(quoted) <= MAX_NAME_LENGTH:
        return quoted
    digest = hashlib.sha256(turn_id.encode("utf-8")).hexdigest()
    return f"{quoted[:MAX_NAME_LENGTH - 65]}.{digest}"


def _encode(claim: TurnClaim) -> str:
    return json.dumps(
        {
            "turn_id": claim.turn_id,
            "backend_id": claim.backend_id,
            "owner_token": claim.owner_token,
            "claimed_at": claim.claimed_at.isoformat(),
            "attempts": claim.attempts,
            "terminal": claim.terminal,
            "labels": dict(claim.labels),
        },
        indent=2,
    )


def _decode(text: str) -> TurnClaim:
    raw = json.loads(text)
    return TurnClaim(
        turn_id=raw["turn_id"],
        backend_id=raw["backend_id"],
        owner_token=raw["owner_token"],
        claimed_at=datetime.fromisoformat(raw["claimed_at"]),
        attempts=raw.get("attempts") or 1,
        terminal=raw.get("terminal") or "",
        labels=raw.get("labels") or {},
    )


def _taken(held: TurnClaim, offered: TurnClaim) -> ClaimOutcome:
    """What a claim over an already-held turn answers."""
    if held.owner_token != offered.owner_token:
        return ClaimOutcome.HELD_BY_OTHER
    return ClaimOutcome.ALREADY_HELD


def _refreshed(held: TurnClaim, offered: TurnClaim) -> TurnClaim:
    """The owner's own re-claim: new labels, nothing else moved.

    A backend learns what only it understands — a container id, the identity
    token a sweeper re-proves the owner with — only once the turn is running,
    and the claim is written before that by design. So the owner refreshes its
    half; the attempt count, the moment it was claimed and the owner itself
    are not the backend's to change.
    """
    return replace(held, backend_id=offered.backend_id, labels=dict(offered.labels))


class InMemoryTurnClaimStore:
    """A claim store for one process. Durable for exactly as long as it lives."""

    def __init__(self) -> None:
        self._held: dict[str, TurnClaim] = {}
        self._admission: str = ""

    def claim(self, claim: TurnClaim) -> ClaimOutcome:
        held = self._held.get(claim.turn_id)
        if held is None:
            self._held[claim.turn_id] = claim
            return ClaimOutcome.CLAIMED
        outcome = _taken(held, claim)
        if outcome is ClaimOutcome.ALREADY_HELD:
            self._held[claim.turn_id] = _refreshed(held, claim)
        return outcome

    def claim_for(self, turn_id: str) -> TurnClaim | None:
        return self._held.get(turn_id)

    def claims(self) -> tuple[TurnClaim, ...]:
        return tuple(self._held.values())

    def clear(self, turn_id: str, *, owner_token: str, terminal: str = "") -> bool:
        held = self._held.get(turn_id)
        if held is None or held.owner_token != owner_token:
            return False
        del self._held[turn_id]
        return True

    def begin_attempt(self, turn_id: str, *, owner_token: str) -> ClaimOutcome:
        held = self._held.get(turn_id)
        if held is None or held.owner_token != owner_token:
            return ClaimOutcome.HELD_BY_OTHER
        spent = spend_attempt(held)
        if spent is None:
            self._held[turn_id] = exhausted(held)
            return ClaimOutcome.EXHAUSTED
        self._held[turn_id] = spent
        return ClaimOutcome.CLAIMED

    @contextmanager
    def admit_sweeper(self, *, sweeper_token: str) -> Iterator[bool]:
        if self._admission:
            yield False
            return
        self._admission = sweeper_token
        try:
            yield True
        finally:
            self._hand_back_admission(sweeper_token)

    def _hand_back_admission(self, token: str) -> None:
        if self._admission == token:
            self._admission = ""


class FileTurnClaimStore:
    """A claim store on disk, readable by any process that can see the path.

    Survives **process death** and not **power loss**, for the reason this
    module's own docstring gives: every record goes through ``os.replace``,
    and there is no Fsync of the record or of its directory.

    Constructing one touches nothing — no claim is read, no directory entry is
    written, no recovery pass runs. A host that merely opened the store would
    otherwise end another host's turns as a side effect of starting up.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    # -- reads -------------------------------------------------------------

    def claim_for(self, turn_id: str) -> TurnClaim | None:
        return self._read(self._path(turn_id))

    def claims(self) -> tuple[TurnClaim, ...]:
        """Every readable claim, and nothing else.

        A sweeper's whole job is to read a directory written by processes that
        died, so the leftovers of a write that died before its rename, and a
        record that cannot be parsed at all, each cost that record rather than
        the pass. One bad file stopping every turn on the host from being
        recovered is the failure this avoids.
        """
        found = []
        try:
            paths = sorted(self.root.glob(f"*{_SUFFIX}"))
        except OSError as exc:
            # Every turn on this host looks unheld when the root cannot be
            # listed, which is the one outcome a sweeper must not reach quietly.
            logger.warning("claim directory %s could not be listed: %s", self.root, exc)
            return ()
        for path in paths:
            held = self._read(path)
            if held is not None:
                found.append(held)
        return tuple(found)

    # -- guarded writes ----------------------------------------------------

    def claim(self, claim: TurnClaim) -> ClaimOutcome:
        with self._locked():
            path = self._path(claim.turn_id)
            held = self._read(path)
            if held is None:
                self._write(path, claim)
                return ClaimOutcome.CLAIMED
            outcome = _taken(held, claim)
            if outcome is ClaimOutcome.ALREADY_HELD:
                self._write(path, _refreshed(held, claim))
            return outcome

    def clear(self, turn_id: str, *, owner_token: str, terminal: str = "") -> bool:
        with self._locked():
            path = self._path(turn_id)
            held = self._read(path)
            if held is None or held.owner_token != owner_token:
                return False
            path.unlink(missing_ok=True)
            return True

    def begin_attempt(self, turn_id: str, *, owner_token: str) -> ClaimOutcome:
        with self._locked():
            path = self._path(turn_id)
            held = self._read(path)
            if held is None or held.owner_token != owner_token:
                return ClaimOutcome.HELD_BY_OTHER
            spent = spend_attempt(held)
            if spent is None:
                self._write(path, exhausted(held))
                return ClaimOutcome.EXHAUSTED
            self._write(path, spent)
            return ClaimOutcome.CLAIMED

    @contextmanager
    def admit_sweeper(self, *, sweeper_token: str) -> Iterator[bool]:
        """Admit one sweeper by a guarded record, not by a lock on the machine."""
        admitted = self._take_admission(sweeper_token)
        if not admitted:
            yield False
            return
        try:
            yield True
        finally:
            self._hand_back_admission(sweeper_token)

    # -- plumbing ----------------------------------------------------------

    def _path(self, turn_id: str) -> Path:
        return self.root / f"{record_name(turn_id)}{_SUFFIX}"

    def _read(self, path: Path) -> TurnClaim | None:
        try:
            return _decode(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError):
            return None

    def _write(self, path: Path, claim: TurnClaim) -> None:
        """Write the record whole: a reader never sees half of one."""
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(_encode(claim), encoding="utf-8")
        os.replace(tmp, path)

    def _take_admission(self, token: str) -> bool:
        with self._locked():
            path = self.root / _ADMISSION_NAME
            standing = self._standing_admission(path)
            if standing:
                return False
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text(
                json.dumps(
                    {"token": token, "at": datetime.now(timezone.utc).isoformat()}
                ),
                encoding="utf-8",
            )
            os.replace(tmp, path)
            return True

    def _standing_admission(self, path: Path) -> bool:
        """Whether somebody else's admission is still worth respecting."""
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            taken = datetime.fromisoformat(raw["at"])
        except FileNotFoundError:  # py-silent: allow - nobody holds it, which is the answer
            return False
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("admission file %s could not be read: %s", path, exc)
            return False
        return datetime.now(timezone.utc) - taken < ADMISSION_TTL

    def _hand_back_admission(self, token: str) -> None:
        with self._locked():
            path = self.root / _ADMISSION_NAME
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if raw.get("token") == token:
                path.unlink(missing_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Exclusive across processes, held across the comparison and the write."""
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / _LOCK_NAME, "a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


__all__ = [
    "ADMISSION_TTL",
    "FileTurnClaimStore",
    "InMemoryTurnClaimStore",
    "MAX_NAME_LENGTH",
    "record_name",
]
