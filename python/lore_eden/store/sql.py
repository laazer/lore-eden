"""SQLModel implementations of the stores, for a host without its own database.

Optional. `pip install "lore-eden[sql]"` — the protocol layer and the in-memory
stores need none of this, which is checked by a test walking their import graph.

## Foreign keys, and where the PRAGMA goes

SQLite ignores foreign key constraints unless asked, **per connection**. So a
schema declaring them enforces nothing by default, and a test that writes a
child row with a made-up parent id passes — proving the opposite of what it
looks like it proves.

:func:`enforce_sqlite_foreign_keys` registers the PRAGMA on the SQLAlchemy
``Engine`` *class*, so every engine gets it: the application's, each test's, and
a one-off script's. Registering per engine means the one engine somebody forgot
is the one that writes the orphan.

Migrations deliberately run with foreign keys **off**. A table rebuild —
SQLite's only way to alter most things — drops and recreates, and a constraint
enforced mid-rebuild fails against rows that are about to be fine.
"""

from __future__ import annotations

import json
import sqlite3
import weakref
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import UniqueConstraint, case, event, func, text
from sqlalchemy import update as sa_update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, SQLModel, select

from lore_eden.ledger import EntityType, LedgerEvent, LedgerSequenceConflict
from lore_eden.store.records import (
    ANY_STATE,
    CursorRecord,
    CycleRecord,
    RelationKind,
    RelationRecord,
    RunRecord,
    RunStatus,
    WorkItemRecord,
    WorkItemState,
    WorkItemType,
    utcnow,
)
from lore_eden.usage import Measure, UsageRecord

_FK_LISTENER_REGISTERED = False


#: The driver module a stdlib SQLite connection comes from. Compared by name
#: rather than with ``isinstance`` because the object belongs to a driver, not
#: to us, and because importing `sqlite3` to type-check a Postgres connection
#: would be absurd.
SQLITE_DRIVER_MODULE = "sqlite3"


def pragma_foreign_keys_if_sqlite(dbapi_connection: object) -> bool:
    """Turn on FK enforcement, but only on a connection that understands it.

    Returns whether the PRAGMA was issued, so a test can tell "skipped" from
    "ran" without reading the database.

    ## Why the guard exists

    The listener this backs is registered on the ``Engine`` *class*, which is
    what makes it reach every engine a host builds rather than only the ones it
    remembered to decorate. That breadth is the point — and it means a host with
    a Postgres engine got ``PRAGMA foreign_keys=ON`` sent to Postgres, which
    answers ``syntax error at or near "PRAGMA"`` and takes down every connection
    it makes.

    Found by running the store's conformance suite against a real Postgres for
    the first time. Nothing in a SQLite-only test run could have shown it, which
    is the whole argument for testing the second database.
    """
    if type(dbapi_connection).__module__.split(".")[0] != SQLITE_DRIVER_MODULE:
        return False
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    return True


def enforce_sqlite_foreign_keys() -> None:
    """Turn on FK enforcement for every SQLite engine in this process.

    Idempotent, so a host that also registers it does not end up with two
    listeners firing the same PRAGMA on every connect. Call it once, at import
    of the host's database module. Engines of any other dialect are left alone —
    see :func:`pragma_foreign_keys_if_sqlite`.
    """
    global _FK_LISTENER_REGISTERED
    if _FK_LISTENER_REGISTERED:
        return

    @event.listens_for(Engine, "connect")
    def _pragma(dbapi_connection, connection_record) -> None:  # noqa: ANN001
        pragma_foreign_keys_if_sqlite(dbapi_connection)

    _FK_LISTENER_REGISTERED = True


class CursorRow(SQLModel, table=True):
    __tablename__ = "lore_eden_cursors"

    item_id: str = Field(primary_key=True)
    stage_key: str = ""
    stage_statuses_json: str = "{}"
    blocking_issues: str = ""
    agent_override: str = ""
    updated_at: datetime = Field(default_factory=utcnow)


class RunRow(SQLModel, table=True):
    __tablename__ = "lore_eden_runs"

    run_id: str = Field(primary_key=True)
    # Indexed because "what happened to this item?" is the query a UI makes on
    # every page load, and a table scan for it grows with total history.
    item_id: str = Field(index=True)
    stage_key: str = Field(index=True)
    agent_id: str = ""
    status: str = RunStatus.RUNNING.value
    attempt: int = 1
    argv_json: str = "[]"
    outcome: str = ""
    summary: str = ""
    reason: str = ""
    started_at: datetime = Field(default_factory=utcnow)
    # Indexed: the stale-run sweep filters on it, and that sweep runs on a timer
    # against every row that ever ran.
    heartbeat_at: datetime = Field(default_factory=utcnow, index=True)
    ended_at: datetime | None = None
    metadata_json: str = "{}"


def _to_run(row: RunRow) -> RunRecord:
    return RunRecord(
        item_id=row.item_id,
        stage_key=row.stage_key,
        agent_id=row.agent_id,
        run_id=row.run_id,
        status=RunStatus(row.status),
        attempt=row.attempt,
        argv=json.loads(row.argv_json),
        outcome=row.outcome,
        summary=row.summary,
        reason=row.reason,
        started_at=row.started_at,
        heartbeat_at=row.heartbeat_at,
        ended_at=row.ended_at,
        metadata=json.loads(row.metadata_json),
    )


def _apply_run(row: RunRow, record: RunRecord) -> RunRow:
    row.item_id = record.item_id
    row.stage_key = record.stage_key
    row.agent_id = record.agent_id
    row.status = record.status.value
    row.attempt = record.attempt
    row.argv_json = json.dumps(record.argv)
    row.outcome = record.outcome
    row.summary = record.summary
    row.reason = record.reason
    row.started_at = record.started_at
    row.heartbeat_at = record.heartbeat_at
    row.ended_at = record.ended_at
    row.metadata_json = json.dumps(dict(record.metadata))
    return row


class SqlCursorStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_cursor(self, item_id: str) -> CursorRecord | None:
        row = self.session.get(CursorRow, item_id)
        if row is None:
            return None
        return CursorRecord(
            item_id=row.item_id,
            stage_key=row.stage_key,
            stage_statuses=json.loads(row.stage_statuses_json),
            blocking_issues=row.blocking_issues,
            agent_override=row.agent_override,
            updated_at=row.updated_at,
        )

    def save_cursor(self, record: CursorRecord) -> CursorRecord:
        row = self.session.get(CursorRow, record.item_id) or CursorRow(
            item_id=record.item_id
        )
        row.stage_key = record.stage_key
        row.stage_statuses_json = json.dumps(record.stage_statuses)
        row.blocking_issues = record.blocking_issues
        # Not written here: `save_cursor` must not resurrect a pin that
        # `take_agent_override` just consumed, and a caller holding a record
        # read before the take would do exactly that.
        row.updated_at = utcnow()
        self.session.add(row)
        self.session.commit()
        return replace(record, updated_at=row.updated_at)

    def set_agent_override(self, item_id: str, agent_id: str) -> None:
        row = self.session.get(CursorRow, item_id) or CursorRow(item_id=item_id)
        row.agent_override = agent_id
        self.session.add(row)
        self.session.commit()

    def take_agent_override(self, item_id: str) -> str:
        row = self.session.get(CursorRow, item_id)
        if row is None or not row.agent_override:
            return ""
        pinned = row.agent_override
        row.agent_override = ""
        self.session.add(row)
        self.session.commit()
        return pinned

    def list_cursors(self, *, stage_key: str = "") -> Sequence[CursorRecord]:
        statement = select(CursorRow)
        if stage_key:
            statement = statement.where(CursorRow.stage_key == stage_key)
        found = self.session.exec(statement).all()
        return [self.get_cursor(row.item_id) for row in found]  # type: ignore[misc]


class SqlRunStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def start_run(self, record: RunRecord) -> RunRecord:
        row = _apply_run(RunRow(run_id=record.run_id), record)
        self.session.add(row)
        self.session.commit()
        return replace(record)

    def get_run(self, run_id: str) -> RunRecord | None:
        row = self.session.get(RunRow, run_id)
        return _to_run(row) if row is not None else None

    def beat(self, run_id: str, *, now: datetime | None = None) -> RunRecord | None:
        row = self.session.get(RunRow, run_id)
        if row is None:
            return None
        row.heartbeat_at = now or utcnow()
        self.session.add(row)
        self.session.commit()
        return _to_run(row)

    def finish_run(self, record: RunRecord) -> RunRecord:
        row = self.session.get(RunRow, record.run_id) or RunRow(run_id=record.run_id)
        _apply_run(row, record)
        self.session.add(row)
        self.session.commit()
        return replace(record)

    def list_runs(
        self, *, item_id: str = "", stage_key: str = "", limit: int = 50
    ) -> Sequence[RunRecord]:
        statement = select(RunRow)
        if item_id:
            statement = statement.where(RunRow.item_id == item_id)
        if stage_key:
            statement = statement.where(RunRow.stage_key == stage_key)
        statement = statement.order_by(RunRow.started_at.desc()).limit(limit)  # type: ignore[attr-defined]
        return [_to_run(row) for row in self.session.exec(statement).all()]

    def stale_runs(
        self, *, stale_after: timedelta, now: datetime | None = None
    ) -> Sequence[RunRecord]:
        moment = now or utcnow()
        statement = select(RunRow).where(RunRow.status == RunStatus.RUNNING.value)
        # Filtered in Python rather than SQL: SQLite stores naive datetimes and
        # comparing an aware cutoff against them in the database silently
        # compares strings. `effective_status` already normalizes.
        return [
            record
            for record in (_to_run(row) for row in self.session.exec(statement).all())
            if record.effective_status(moment, stale_after) is RunStatus.ABANDONED
        ]


# --- async, for a host whose whole stack is async -----------------------------
#
# `corpocoin` and `bridgepath` both wire this, and their two files differ by one
# variable name and two optional pool keyword arguments. The one difference was
# my stated reason for declining to share them, which was wrong: pool sizes are
# arguments, not a reason.
#
# The deeper gap it hid: everything above is *sync* SQLAlchemy, so this store
# could not serve either backend at all.


def make_async_engine(
    url: str,
    *,
    echo: bool = False,
    pool_size: int | None = None,
    max_overflow: int | None = None,
):
    """An async engine with the settings both backends chose identically.

    ``pool_pre_ping`` is on in both and is the one worth keeping without being
    asked: a pooled connection that a database restart or an idle timeout has
    killed looks fine until it is used, and the failure surfaces as one
    arbitrary request dying rather than as anything about the pool.

    ``pool_size`` and ``max_overflow`` are passed through only when given, so
    SQLAlchemy's defaults stay the defaults rather than this function inventing
    numbers for a host it knows nothing about.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    options: dict[str, object] = {"echo": echo, "pool_pre_ping": True}
    if pool_size is not None:
        options["pool_size"] = pool_size
    if max_overflow is not None:
        options["max_overflow"] = max_overflow
    return create_async_engine(url, **options)


def make_async_session_factory(engine):
    """A session factory with ``expire_on_commit=False``.

    Both backends set that flag and neither said why, so: without it, every
    attribute of a committed object is expired, and the next read of one issues
    a fresh query — which in an async session raises rather than lazily loading.
    So returning a just-committed row from a request handler blows up, and the
    fix looks like a mysterious `MissingGreenlet`. Off is the right default for
    a request-scoped session, and it is worth carrying with the reason attached.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# The work-item engine's tables.
#
# Everything below goes through SQLModel's expression API rather than text SQL,
# which is what makes it portable: the same store runs on SQLite for a host that
# wants no server and on Postgres for one that has one, and CI proves both
# rather than assuming. The one dialect-specific thing in this module is the
# SQLite foreign-key PRAGMA above, which Postgres does not need because it never
# had the problem.
# ---------------------------------------------------------------------------


class WorkItemRow(SQLModel, table=True):
    __tablename__ = "lore_eden_work_items"

    id: str = Field(primary_key=True)
    # Indexed: a host addresses items by the id its people type, not the UUID.
    external_id: str = Field(index=True)
    title: str = ""
    item_type: str = WorkItemType.TASK.value
    # Not indexed together with parent_id as a composite: the two are filtered
    # independently far more often than jointly, and a composite would serve
    # neither.
    state: str = Field(default="", index=True)
    parent_id: str = Field(default="", index=True)
    cycle_id: str = Field(default="", index=True)
    priority: int = 3
    description: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CycleRow(SQLModel, table=True):
    __tablename__ = "lore_eden_cycles"

    id: str = Field(primary_key=True)
    name: str = ""
    state: str = Field(default="", index=True)
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class DependencyRow(SQLModel, table=True):
    """One edge. Composite primary key, so re-adding one cannot duplicate it."""

    __tablename__ = "lore_eden_work_item_dependencies"

    item_id: str = Field(primary_key=True)
    # Indexed as well as keyed: the primary key serves "what does this wait
    # for", and the reverse question — "what waits on this" — is asked by every
    # attempt to close or reorder an item.
    depends_on_id: str = Field(primary_key=True, index=True)


class TagRow(SQLModel, table=True):
    __tablename__ = "lore_eden_work_item_tags"

    item_id: str = Field(primary_key=True)
    tag: str = Field(primary_key=True)
    # Tags are returned in the order the caller supplied, so the order has to be
    # stored. A set would come back alphabetised, silently reordering a host's
    # own display.
    position: int = 0


class RelationRow(SQLModel, table=True):
    __tablename__ = "lore_eden_work_item_relations"

    item_id: str = Field(primary_key=True)
    related_id: str = Field(primary_key=True)
    kind: str = Field(primary_key=True, default=RelationKind.RELATES_TO.value)


def _to_item(row: WorkItemRow) -> WorkItemRecord:
    return WorkItemRecord(
        id=row.id,
        external_id=row.external_id,
        title=row.title,
        item_type=WorkItemType(row.item_type),
        state=row.state,
        parent_id=row.parent_id,
        cycle_id=row.cycle_id,
        priority=row.priority,
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _apply_item(row: WorkItemRow, record: WorkItemRecord) -> WorkItemRow:
    row.external_id = record.external_id
    row.title = record.title
    row.item_type = record.item_type.value
    row.state = record.state
    row.parent_id = record.parent_id
    row.cycle_id = record.cycle_id
    row.priority = record.priority
    row.description = record.description
    row.created_at = record.created_at
    row.updated_at = record.updated_at
    return row


class SqlWorkItemStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_item(self, item_id: str) -> WorkItemRecord | None:
        row = self.session.get(WorkItemRow, item_id)
        return _to_item(row) if row is not None else None

    def get_items(self, item_ids: Sequence[str]) -> Mapping[str, WorkItemRecord]:
        if not item_ids:
            return {}
        rows = self.session.exec(
            select(WorkItemRow).where(WorkItemRow.id.in_(list(item_ids)))
        ).all()
        return {row.id: _to_item(row) for row in rows}

    def save_item(self, record: WorkItemRecord) -> WorkItemRecord:
        row = self.session.get(WorkItemRow, record.id) or WorkItemRow(id=record.id)
        self.session.add(_apply_item(row, record))
        self.session.commit()
        self.session.refresh(row)
        return _to_item(row)

    def delete_item(self, item_id: str) -> bool:
        row = self.session.get(WorkItemRow, item_id)
        if row is None:
            return False
        self.session.delete(row)
        self.session.commit()
        return True

    def children_of(self, parent_ids: Sequence[str]) -> Mapping[str, Sequence[WorkItemRecord]]:
        found: dict[str, list[WorkItemRecord]] = {parent: [] for parent in parent_ids}
        if not parent_ids:
            return found
        # One query for every parent asked about. The loop that would have been
        # here instead is the N+1 a board of two hundred cards cannot afford.
        rows = self.session.exec(
            select(WorkItemRow).where(WorkItemRow.parent_id.in_(list(parent_ids)))
        ).all()
        for row in rows:
            found[row.parent_id].append(_to_item(row))
        return found

    def list_items(
        self,
        *,
        item_type: WorkItemType | None = None,
        state: WorkItemState = ANY_STATE,
        cycle_id: str = "",
        parent_id: str = "",
        limit: int = 100,
    ) -> Sequence[WorkItemRecord]:
        statement = select(WorkItemRow)
        if item_type is not None:
            statement = statement.where(WorkItemRow.item_type == item_type.value)
        if state:
            statement = statement.where(WorkItemRow.state == state)
        if cycle_id:
            statement = statement.where(WorkItemRow.cycle_id == cycle_id)
        if parent_id:
            statement = statement.where(WorkItemRow.parent_id == parent_id)
        statement = statement.order_by(
            WorkItemRow.priority, WorkItemRow.created_at, WorkItemRow.id
        ).limit(limit)
        return [_to_item(row) for row in self.session.exec(statement).all()]


class SqlDependencyStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_dependency(self, item_id: str, depends_on_id: str) -> bool:
        existing = self.session.get(DependencyRow, (item_id, depends_on_id))
        if existing is not None:
            return False
        self.session.add(DependencyRow(item_id=item_id, depends_on_id=depends_on_id))
        self.session.commit()
        return True

    def remove_dependency(self, item_id: str, depends_on_id: str) -> bool:
        row = self.session.get(DependencyRow, (item_id, depends_on_id))
        if row is None:
            return False
        self.session.delete(row)
        self.session.commit()
        return True

    def prerequisites_map(self, item_ids: Sequence[str]) -> Mapping[str, frozenset[str]]:
        found: dict[str, set[str]] = {item_id: set() for item_id in item_ids}
        if not item_ids:
            return {}
        rows = self.session.exec(
            select(DependencyRow).where(DependencyRow.item_id.in_(list(item_ids)))
        ).all()
        for row in rows:
            found[row.item_id].add(row.depends_on_id)
        return {item_id: frozenset(edges) for item_id, edges in found.items()}

    def dependents_map(self, item_ids: Sequence[str]) -> Mapping[str, frozenset[str]]:
        found: dict[str, set[str]] = {item_id: set() for item_id in item_ids}
        if not item_ids:
            return {}
        rows = self.session.exec(
            select(DependencyRow).where(DependencyRow.depends_on_id.in_(list(item_ids)))
        ).all()
        for row in rows:
            found[row.depends_on_id].add(row.item_id)
        return {item_id: frozenset(edges) for item_id, edges in found.items()}


class SqlCycleStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_cycle(self, cycle_id: str) -> CycleRecord | None:
        row = self.session.get(CycleRow, cycle_id)
        if row is None:
            return None
        return CycleRecord(
            id=row.id,
            name=row.name,
            state=row.state,
            starts_at=row.starts_at,
            ends_at=row.ends_at,
        )

    def save_cycle(self, record: CycleRecord) -> CycleRecord:
        row = self.session.get(CycleRow, record.id) or CycleRow(id=record.id)
        row.name = record.name
        row.state = record.state
        row.starts_at = record.starts_at
        row.ends_at = record.ends_at
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return replace(record)

    def list_cycles(
        self, *, state: WorkItemState = ANY_STATE
    ) -> Sequence[CycleRecord]:
        statement = select(CycleRow)
        if state:
            statement = statement.where(CycleRow.state == state)
        return [
            CycleRecord(
                id=row.id,
                name=row.name,
                state=row.state,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
            )
            for row in self.session.exec(statement).all()
        ]


class SqlTagStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def tags_for(self, item_ids: Sequence[str]) -> Mapping[str, tuple[str, ...]]:
        found: dict[str, list[tuple[int, str]]] = {item_id: [] for item_id in item_ids}
        if not item_ids:
            return {}
        rows = self.session.exec(
            select(TagRow).where(TagRow.item_id.in_(list(item_ids)))
        ).all()
        for row in rows:
            found[row.item_id].append((row.position, row.tag))
        return {
            item_id: tuple(tag for _, tag in sorted(pairs))
            for item_id, pairs in found.items()
        }

    def set_tags(self, item_id: str, tags: Sequence[str]) -> tuple[str, ...]:
        for row in self.session.exec(
            select(TagRow).where(TagRow.item_id == item_id)
        ).all():
            self.session.delete(row)
        ordered: list[str] = []
        for tag in tags:
            if tag not in ordered:
                ordered.append(tag)
        for position, tag in enumerate(ordered):
            self.session.add(TagRow(item_id=item_id, tag=tag, position=position))
        self.session.commit()
        return tuple(ordered)


class SqlRelationStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _key(self, record: RelationRecord) -> tuple[str, str, str]:
        return (record.item_id, record.related_id, record.kind.value)

    def add_relation(self, record: RelationRecord) -> bool:
        if self.session.get(RelationRow, self._key(record)) is not None:
            return False
        self.session.add(
            RelationRow(
                item_id=record.item_id,
                related_id=record.related_id,
                kind=record.kind.value,
            )
        )
        self.session.commit()
        return True

    def remove_relation(self, record: RelationRecord) -> bool:
        row = self.session.get(RelationRow, self._key(record))
        if row is None:
            return False
        self.session.delete(row)
        self.session.commit()
        return True

    def relations_for(
        self, item_ids: Sequence[str]
    ) -> Mapping[str, Sequence[RelationRecord]]:
        found: dict[str, list[RelationRecord]] = {item_id: [] for item_id in item_ids}
        if not item_ids:
            return {}
        rows = self.session.exec(
            select(RelationRow)
            .where(RelationRow.item_id.in_(list(item_ids)))
            .order_by(RelationRow.related_id, RelationRow.kind)
        ).all()
        for row in rows:
            found[row.item_id].append(
                RelationRecord(row.item_id, row.related_id, RelationKind(row.kind))
            )
        return found


class LedgerEventRow(SQLModel, table=True):
    """One recorded event.

    The uniqueness constraint on ``(entity_id, entity_type, sequence_number)``
    is what makes concurrent appends safe on a backend that cannot lock: two
    racers compute the same sequence number, one insert wins, and the loser gets
    an IntegrityError it can retry from. It is the guarantee, not a tidiness
    index — dropping it would leave a ledger that renumbers itself under load.
    """

    __tablename__ = "lore_eden_ledger_events"
    __table_args__ = (
        UniqueConstraint(
            "entity_id", "entity_type", "sequence_number", name="uq_lore_eden_ledger_sequence"
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    event_type: str = ""
    entity_id: str = Field(index=True)
    entity_type: str = Field(index=True)
    actor: str = ""
    payload_json: str = "{}"
    sequence_number: int = 0
    checksum: str = ""
    # NULL rather than "" for an absent key, because the uniqueness constraint
    # has to permit any number of events that carry no key at all, and SQL
    # treats NULLs as distinct while it treats empty strings as equal.
    idempotency_key: str | None = Field(default=None, unique=True, index=True)
    occurred_at: datetime = Field(default_factory=utcnow)


def _to_ledger_event(row: LedgerEventRow) -> LedgerEvent:
    return LedgerEvent(
        event_type=row.event_type,
        entity_id=row.entity_id,
        entity_type=row.entity_type,
        payload=json.loads(row.payload_json),
        sequence_number=row.sequence_number,
        checksum=row.checksum,
        actor=row.actor,
        idempotency_key=row.idempotency_key or "",
        occurred_at=row.occurred_at,
    )


class SqlLedgerStore:
    """The ledger on SQLModel.

    No update and no delete, matching the protocol. A host that wants to remove
    history has to go around this class, which is the point: the code cannot be
    read as offering it.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def last_event(self, entity_id: str, entity_type: EntityType) -> LedgerEvent | None:
        # `with_for_update` serializes concurrent appends on a backend that has
        # row locks. SQLite has none and SQLAlchemy renders nothing for it there,
        # which is why the uniqueness constraint and the caller's retry are the
        # real guarantee rather than a belt to this braces.
        statement = (
            select(LedgerEventRow)
            .where(
                LedgerEventRow.entity_id == entity_id,
                LedgerEventRow.entity_type == entity_type,
            )
            .order_by(LedgerEventRow.sequence_number.desc())
            .limit(1)
            .with_for_update()
        )
        row = self.session.exec(statement).first()
        return _to_ledger_event(row) if row is not None else None

    def append_event(self, event: LedgerEvent) -> LedgerEvent:
        row = LedgerEventRow(
            event_type=str(event.event_type),
            entity_id=event.entity_id,
            entity_type=str(event.entity_type),
            actor=event.actor,
            payload_json=json.dumps(dict(event.payload), sort_keys=True),
            sequence_number=event.sequence_number,
            checksum=event.checksum,
            idempotency_key=event.idempotency_key or None,
            occurred_at=event.occurred_at,
        )
        self.session.add(row)
        try:
            self.session.commit()
        except IntegrityError as exc:
            # The sequence was taken between this caller's read and its write,
            # or the key was. Roll back so the session is usable, and say which
            # kind of refusal this was rather than leaking the driver's message.
            self.session.rollback()
            raise LedgerSequenceConflict(
                f"sequence {event.sequence_number} is already recorded for "
                f"{event.entity_type} '{event.entity_id}'"
            ) from exc
        self.session.refresh(row)
        return _to_ledger_event(row)

    def events_for(self, entity_id: str, entity_type: EntityType) -> Sequence[LedgerEvent]:
        statement = (
            select(LedgerEventRow)
            .where(
                LedgerEventRow.entity_id == entity_id,
                LedgerEventRow.entity_type == entity_type,
            )
            .order_by(LedgerEventRow.sequence_number)
        )
        return [_to_ledger_event(row) for row in self.session.exec(statement).all()]

    def event_by_idempotency_key(self, idempotency_key: str) -> LedgerEvent | None:
        if not idempotency_key:
            return None
        statement = select(LedgerEventRow).where(
            LedgerEventRow.idempotency_key == idempotency_key
        )
        row = self.session.exec(statement).first()
        return _to_ledger_event(row) if row is not None else None


class UsageRow(SQLModel, table=True):
    """One recorded spend.

    ``amounts_json`` rather than columns per measure: one host counts four token
    figures and another counts money, and a schema migration per measure a host
    invents is a library asking to be forked.
    """

    __tablename__ = "lore_eden_usage"

    id: int | None = Field(default=None, primary_key=True)
    subject_id: str = Field(index=True)
    group_key: str = Field(index=True)
    amounts_json: str = "{}"
    # Indexed because every cost question has a window in it, and a scan over
    # all history to answer "last month" grows with the history rather than the
    # month.
    occurred_at: datetime = Field(default_factory=utcnow, index=True)


def _to_usage(row: UsageRow) -> UsageRecord:
    stored = json.loads(row.amounts_json)
    return UsageRecord(
        subject_id=row.subject_id,
        group_key=row.group_key,
        amounts={Measure(name): value for name, value in stored.items()},
        occurred_at=row.occurred_at,
    )


class SqlUsageStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_usage(self, record: UsageRecord) -> UsageRecord:
        row = UsageRow(
            subject_id=record.subject_id,
            group_key=record.group_key,
            amounts_json=json.dumps(
                {str(measure): value for measure, value in record.amounts.items()},
                sort_keys=True,
            ),
            occurred_at=record.occurred_at,
        )
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return _to_usage(row)

    def usage_for(
        self,
        group_keys: Sequence[str],
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> Mapping[str, Sequence[UsageRecord]]:
        found: dict[str, list[UsageRecord]] = {group_key: [] for group_key in group_keys}
        if not group_keys:
            return {}
        statement = select(UsageRow).where(UsageRow.group_key.in_(list(group_keys)))
        if since is not None:
            statement = statement.where(UsageRow.occurred_at >= since)
        if until is not None:
            statement = statement.where(UsageRow.occurred_at < until)
        for row in self.session.exec(statement.order_by(UsageRow.occurred_at)).all():
            found[row.group_key].append(_to_usage(row))
        return found


# ---- the capacity ledger -------------------------------------------------
#
# `lore_eden.capacity` publishes the engine and the protocol; this is the
# SQLModel implementation of that protocol, and the only place in this
# repository where a `Session` and a capacity record meet.
#
# Instants are stored as ISO-8601 **text** rather than in DATETIME columns.
# That is not a stylistic choice: a second host implementing the same protocol
# over the same file (`python/tests/fake_sqlite_capacity_store.py`, standing in
# for a Django-ORM host) writes `datetime.isoformat()`, and SQLAlchemy's SQLite
# DATETIME type cannot read that spelling back — it wants
# `YYYY-MM-DD HH:MM:SS.ffffff` and raises on the `T` and the offset. Two hosts
# on one board must agree on the encoding, not merely on the column names, and
# ISO-8601 text is the spelling that keeps the UTC offset.


class CapacityPoolRow(SQLModel, table=True):
    __tablename__ = "lore_eden_capacity_pools"

    pool_id: str = Field(primary_key=True)
    held_cpus: float = 0.0
    held_memory_mb: int = 0
    held_count: int = 0
    ceiling_cpus: float = 0.0
    ceiling_memory_mb: int = 0
    ceiling_leases: int = 0
    ceiling_source: str = "unknown"
    probed_at: str | None = None
    probe_error: str = ""
    external_cpus: float = 0.0
    revision: int = 0
    next_position: int = 1


class CapacityLeaseRow(SQLModel, table=True):
    __tablename__ = "lore_eden_capacity_leases"

    lease_id: str = Field(primary_key=True)
    status: str = "waiting"
    pool_ids_csv: str = ""
    holder_label: str = ""
    holder_pid: int | None = None
    holder_pgid: int | None = None
    compose_project: str = ""
    footprint: str = "custom"
    cpus: float = 0.0
    memory_mb: int = 0
    covered_cpus: float = 0.0
    covered_memory_mb: int = 0
    minimum_cpus: float = 0.0
    minimum_memory_mb: int = 0
    # Nullable, and the same spelling as `granted_at` two fields down. `None`
    # on a granted amount means *the full request* — a `float = 0.0` would
    # charge every row written before migration 0008 nothing, which is a silent
    # over-admission of the whole machine. `None` on a settled amount means
    # *reserved, not yet settled*, which has to stay distinguishable from
    # settled at nothing.
    granted_cpus: float | None = None
    granted_memory_mb: int | None = None
    settled_cpus: float | None = None
    settled_memory_mb: int | None = None
    takes_slot: bool = True
    queue_position: int = Field(default=0, index=True)
    ttl_seconds: int = 900
    requested_at: str = ""
    granted_at: str | None = None
    expires_at: str | None = None
    last_renewed_at: str | None = None
    released_at: str | None = None
    end_reason: str | None = None
    record_version: int = 1
    note: str = ""


#: Pools are keyed and read by this separator-delimited list, which is how a
#: store with no join table answers "every lease charging this pool".
CAPACITY_POOL_TAG = "|"

#: `UPDATE … RETURNING` is the only way to take a place in line in one
#: statement, and SQLite grew it in 3.35.
SQLITE_RETURNING_FLOOR = (3, 35)

_CAPACITY_CONFIGURED: weakref.WeakSet = weakref.WeakSet()


def configure_sqlite_for_capacity(engine: Engine) -> bool:
    """Make a SQLite engine's transactions serialise. **Liveness, not correctness.**

    Returns whether listeners were registered, so a caller can tell "already
    done" and "not a SQLite engine" from "applied". Idempotent: calling it twice
    on one engine registers one set of listeners.

    ## What it does and does not buy

    The capacity ledger is **correct** without this. Every mutation in
    :class:`SqlCapacityStore` is one conditional statement the database
    evaluates, so there is no read-then-write to lose and no window to lose it
    in — which is why the conformance suite runs its contention cases against a
    bare ``create_engine(url)``.

    What this buys is liveness under contention: pysqlite's default deferred
    transaction can take a read lock and then fail to upgrade it, which surfaces
    as ``database is locked`` rather than as a wrong number. Issuing
    ``BEGIN IMMEDIATE`` takes the write lock up front instead.

    ## What it costs

    It changes transaction control for **every connection** that engine makes,
    not only the ones the ledger uses. A host sharing one engine between the
    ledger and its own writes will find those writes serialising too.

    Measured, and the sharpest form of that cost: running
    :func:`lore_eden.store.migrations.run_migrations` through an **open
    session** on a configured engine self-deadlocks. The session is holding the
    write lock, ``create_all`` opens a second connection from the same engine
    and its ``BEGIN IMMEDIATE`` wants the same lock, and SQLite answers
    ``database is locked`` at once rather than waiting — no busy timeout
    applies, because a deadlock is not contention to wait out. Apply the
    migrations first and configure the engine afterwards, or give the ledger
    its own engine.

    A non-SQLite engine is left untouched and no PRAGMA is issued: a listener
    registered broadly once sent ``PRAGMA foreign_keys=ON`` to Postgres, which
    answers ``syntax error`` and takes down every connection it makes.
    """
    if engine.dialect.name != "sqlite":
        return False
    if engine in _CAPACITY_CONFIGURED:
        return False

    # The route NOT taken: `connect_args={"autocommit": False}`. It is
    # 3.12-only and this package floors at 3.10, and it is the route
    # SQLAlchemy's own notes list first among the ways to break
    # `PRAGMA foreign_keys` — the pragma is issued on connect and that
    # setting changes when the implicit transaction opens around it. The
    # event-hook pair below was measured to leave the pragma reading 1.
    @event.listens_for(engine, "connect")
    def _no_implicit_begin(dbapi_connection, connection_record) -> None:  # noqa: ANN001
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_immediate(connection) -> None:  # noqa: ANN001
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    _CAPACITY_CONFIGURED.add(engine)
    return True


class SqlCapacityStore:
    """``CapacityLedgerStore`` over SQLModel.

    Every mutation is one conditional statement whose return value is the whole
    answer. Nothing here hands the caller a value to write back.
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        bind = session.get_bind()
        if bind.dialect.name == "sqlite" and (
            sqlite3.sqlite_version_info < SQLITE_RETURNING_FLOOR
        ):
            raise RuntimeError(
                "SqlCapacityStore needs UPDATE … RETURNING, which SQLite grew in "
                f"3.35; this interpreter has {sqlite3.sqlite_version}. Taking a "
                "place in line cannot be done in one statement without it."
            )

    # -- reads -----------------------------------------------------------

    def get_pools(self, pool_ids):
        from lore_eden.capacity.records import PoolRecord

        for pool_id in pool_ids:
            self._ensure_pool(pool_id)
        rows = self.session.exec(
            select(CapacityPoolRow).where(CapacityPoolRow.pool_id.in_(list(pool_ids)))
        ).all()
        self.session.commit()
        return {row.pool_id: _pool_record(row, PoolRecord) for row in rows}

    def get_lease(self, lease_id: str):
        from lore_eden.capacity.protocols import LedgerUnavailable
        from lore_eden.capacity.records import UnreadableLease

        row = self.session.get(CapacityLeaseRow, lease_id)
        self.session.commit()
        if row is None:
            return None
        try:
            return _lease_record(row)
        except ValueError as exc:
            # Never `None`: that reads as "no such lease", and the board then
            # grants the same capacity twice.
            raise LedgerUnavailable(
                f"lease record {lease_id} could not be read",
                unreadable=UnreadableLease(path=f"lore_eden_capacity_leases:{lease_id}", error=str(exc)),
            ) from exc

    def leases(self, *, statuses=(), pool_id: str = ""):
        statement = select(CapacityLeaseRow)
        if statuses:
            statement = statement.where(
                CapacityLeaseRow.status.in_([status.value for status in statuses])
            )
        if pool_id:
            statement = statement.where(
                CapacityLeaseRow.pool_ids_csv.like(
                    f"%{CAPACITY_POOL_TAG}{pool_id}{CAPACITY_POOL_TAG}%"
                )
            )
        # Ordered by the stored position, never by the order rows come back in.
        rows = self.session.exec(
            statement.order_by(CapacityLeaseRow.queue_position, CapacityLeaseRow.lease_id)
        ).all()
        self.session.commit()
        return tuple(_lease_record(row) for row in rows)

    def scan_leases(self):
        from lore_eden.capacity.protocols import LeaseScan
        from lore_eden.capacity.records import UnreadableLease

        rows = self.session.exec(
            select(CapacityLeaseRow).order_by(CapacityLeaseRow.lease_id)
        ).all()
        self.session.commit()
        records = []
        unreadable = []
        for row in rows:
            try:
                records.append(_lease_record(row))
            except ValueError as exc:
                unreadable.append(
                    UnreadableLease(
                        path=f"lore_eden_capacity_leases:{row.lease_id}", error=str(exc)
                    )
                )
        return LeaseScan(records=tuple(records), unreadable=tuple(unreadable))

    # -- mutations -------------------------------------------------------

    def claim_capacity(self, charges, *, expected_revisions):
        from lore_eden.capacity.protocols import ClaimResult, names_a_pool_twice

        if names_a_pool_twice(charges):
            # Not reachable as a statement: the second charge against one pool
            # is guarded on the revision the first just moved. Refused up
            # front so the answer is the same here as on every other
            # implementation, rather than depending on which host was asked.
            return ClaimResult(booked=False)
        # Sorted, so two callers naming the same pools in opposite orders take
        # their locks in one order and cannot deadlock each other.
        ordered = sorted(charges, key=lambda charge: charge.pool_id)
        for charge in ordered:
            self._ensure_pool(charge.pool_id)
        for charge in ordered:
            booked_cpus = CapacityPoolRow.held_cpus
            if charge.load_gate:
                booked_cpus = CapacityPoolRow.held_cpus + CapacityPoolRow.external_cpus
            statement = (
                sa_update(CapacityPoolRow)
                .where(CapacityPoolRow.pool_id == charge.pool_id)
                .where(CapacityPoolRow.revision == expected_revisions[charge.pool_id])
                .where(booked_cpus + charge.cpus <= CapacityPoolRow.ceiling_cpus)
                .where(
                    CapacityPoolRow.held_memory_mb + charge.memory_mb
                    <= CapacityPoolRow.ceiling_memory_mb
                )
                .where(
                    CapacityPoolRow.held_count + charge.count
                    <= CapacityPoolRow.ceiling_leases
                )
                .values(
                    held_cpus=CapacityPoolRow.held_cpus + charge.cpus,
                    held_memory_mb=CapacityPoolRow.held_memory_mb + charge.memory_mb,
                    held_count=CapacityPoolRow.held_count + charge.count,
                    revision=CapacityPoolRow.revision + 1,
                )
            )
            if self.session.exec(statement).rowcount != 1:
                # All or none: whatever was booked in this transaction goes
                # back with the rollback, so no observer sees one pool booked
                # for a claim another pool refused.
                self.session.rollback()
                return ClaimResult(booked=False)
        self.session.commit()
        return ClaimResult(booked=True)

    def return_capacity(self, charges) -> None:
        for charge in charges:
            self.session.exec(
                sa_update(CapacityPoolRow)
                .where(CapacityPoolRow.pool_id == charge.pool_id)
                .values(
                    held_cpus=_clamped(CapacityPoolRow.held_cpus - charge.cpus, 0.0),
                    held_memory_mb=_clamped(
                        CapacityPoolRow.held_memory_mb - charge.memory_mb, 0
                    ),
                    held_count=_clamped(CapacityPoolRow.held_count - charge.count, 0),
                    revision=CapacityPoolRow.revision + 1,
                )
            )
        self.session.commit()

    def take_position(self, pool_id: str) -> int:
        self._ensure_pool(pool_id)
        row = self.session.exec(
            text(
                f"UPDATE {CapacityPoolRow.__tablename__} "
                "SET next_position = next_position + 1 "
                "WHERE pool_id = :pool_id RETURNING next_position"
            ).bindparams(pool_id=pool_id)
        ).one()
        self.session.commit()
        return int(row[0]) - 1

    def claim_lease_status(
        self, lease_id: str, *, expected_status, expected_record_version: int, change
    ) -> bool:
        values: dict[str, object] = {
            "record_version": CapacityLeaseRow.record_version + 1
        }
        for name, value in change.model_dump().items():
            if value is None:
                continue
            column = {"to_status": "status", "position": "queue_position"}.get(name, name)
            values[column] = _stored_value(value)
        updated = self.session.exec(
            sa_update(CapacityLeaseRow)
            .where(CapacityLeaseRow.lease_id == lease_id)
            .where(CapacityLeaseRow.status == expected_status.value)
            .where(CapacityLeaseRow.record_version == expected_record_version)
            .values(**values)
        ).rowcount
        self.session.commit()
        return updated == 1

    def put_lease(self, lease):
        row = self.session.get(CapacityLeaseRow, lease.lease_id)
        version = 1 if row is None else row.record_version + 1
        stored = lease.model_copy(update={"record_version": version})
        payload = _lease_values(stored)
        if row is None:
            self.session.add(CapacityLeaseRow(**payload))
        else:
            # One UPDATE of the whole row rather than a loop assigning each
            # mapped attribute, which `gates/lore_eden_gates/py_organization_
            # check.py` refuses outside tests — and which would need the row
            # expired from the identity map afterwards anyway.
            self.session.expire(row)
            self.session.exec(
                sa_update(CapacityLeaseRow)
                .where(CapacityLeaseRow.lease_id == lease.lease_id)
                .values(**{
                    name: value
                    for name, value in payload.items()
                    if name != "lease_id"
                })
            )
        self.session.commit()
        return stored

    def set_ceiling(self, pool_id: str, ceiling) -> None:
        self._ensure_pool(pool_id)
        self.session.exec(
            sa_update(CapacityPoolRow)
            .where(CapacityPoolRow.pool_id == pool_id)
            .values(
                ceiling_cpus=ceiling.cpus,
                ceiling_memory_mb=ceiling.memory_mb,
                ceiling_leases=ceiling.leases,
                ceiling_source=ceiling.source.value,
                probed_at=_stored_value(ceiling.probed_at),
                probe_error=ceiling.error,
                revision=CapacityPoolRow.revision + 1,
            )
        )
        self.session.commit()

    def recompute_pool_totals(self, pool_id: str) -> None:
        """Repair the cache from the truth: the sum over the lease records."""
        from lore_eden.capacity.records import OCCUPYING

        occupying = [status.value for status in OCCUPYING]
        tag = f"%{CAPACITY_POOL_TAG}{pool_id}{CAPACITY_POOL_TAG}%"
        mine = (
            select(CapacityLeaseRow)
            .where(CapacityLeaseRow.status.in_(occupying))
            .where(CapacityLeaseRow.pool_ids_csv.like(tag))
            .subquery()
        )
        # Clamped per record, the way the board charges: a cover larger than
        # the price must not subtract from the pool, or the repair and the
        # booking disagree and the pool never reconciles again. And charged off
        # the same ladder as `records.charged_cpus` — settled, else granted,
        # else the request — so a repair cannot sum the ask where the booking
        # charged the share.
        charged_cpus = func.coalesce(mine.c.settled_cpus, mine.c.granted_cpus, mine.c.cpus)
        charged_memory = func.coalesce(
            mine.c.settled_memory_mb, mine.c.granted_memory_mb, mine.c.memory_mb
        )
        cpus = select(
            func.coalesce(
                func.sum(_clamped(charged_cpus - mine.c.covered_cpus, 0.0)), 0.0
            )
        ).scalar_subquery()
        memory = select(
            func.coalesce(
                func.sum(_clamped(charged_memory - mine.c.covered_memory_mb, 0)), 0
            )
        ).scalar_subquery()
        count = select(
            func.coalesce(func.sum(_one_if(mine.c.takes_slot)), 0)
        ).scalar_subquery()
        self.session.exec(
            sa_update(CapacityPoolRow)
            .where(CapacityPoolRow.pool_id == pool_id)
            .values(
                held_cpus=cpus,
                held_memory_mb=memory,
                held_count=count,
                revision=CapacityPoolRow.revision + 1,
            )
        )
        self.session.commit()

    # -- internals -------------------------------------------------------

    def _ensure_pool(self, pool_id: str) -> None:
        if self.session.get(CapacityPoolRow, pool_id) is None:
            self.session.add(CapacityPoolRow(pool_id=pool_id))
            try:
                self.session.commit()
            except IntegrityError:
                # A peer created it between the read and the insert.
                self.session.rollback()


def _clamped(expression, floor):
    """``MAX(x, floor)``, portably.

    The two obvious spellings are each broken on one dialect and were measured
    broken on the other: ``func.max(x, 0)`` is SQLite's two-argument MAX and is
    a one-argument aggregate on Postgres, and ``func.greatest(x, 0)`` is
    Postgres's and does not exist on SQLite. ``case()`` is what both
    understand, so every clamp in this module is one.

    This docstring names both rejected spellings on purpose. The test that
    enforces the rule blanks comments and docstrings before it reads the
    module, so a module may explain the rule it obeys without tripping the
    assertion that it obeys it.
    """
    return case((expression > floor, expression), else_=floor)


def _one_if(expression):
    return case((expression, 1), else_=0)


def _stored_value(value: object) -> object:
    if hasattr(value, "value"):
        return value.value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _pool_record(row: CapacityPoolRow, PoolRecord):
    return PoolRecord(
        pool_id=row.pool_id,
        held_cpus=row.held_cpus,
        held_memory_mb=row.held_memory_mb,
        held_count=row.held_count,
        ceiling_cpus=row.ceiling_cpus,
        ceiling_memory_mb=row.ceiling_memory_mb,
        ceiling_leases=row.ceiling_leases,
        ceiling_source=row.ceiling_source,
        probed_at=row.probed_at,
        probe_error=row.probe_error,
        external_cpus=row.external_cpus,
        revision=row.revision,
        next_position=row.next_position,
    )


def _lease_values(lease) -> dict[str, object]:
    tag = (
        CAPACITY_POOL_TAG + CAPACITY_POOL_TAG.join(lease.pool_ids) + CAPACITY_POOL_TAG
        if lease.pool_ids
        else ""
    )
    return {
        "lease_id": lease.lease_id,
        "status": lease.status.value,
        "pool_ids_csv": tag,
        "holder_label": lease.holder_label,
        "holder_pid": lease.holder_pid,
        "holder_pgid": lease.holder_pgid,
        "compose_project": lease.compose_project,
        "footprint": lease.footprint.value,
        "cpus": lease.cpus,
        "memory_mb": lease.memory_mb,
        "covered_cpus": lease.covered_cpus,
        "covered_memory_mb": lease.covered_memory_mb,
        "minimum_cpus": lease.minimum_cpus,
        "minimum_memory_mb": lease.minimum_memory_mb,
        "granted_cpus": lease.granted_cpus,
        "granted_memory_mb": lease.granted_memory_mb,
        "settled_cpus": lease.settled_cpus,
        "settled_memory_mb": lease.settled_memory_mb,
        "takes_slot": lease.takes_slot,
        "queue_position": lease.position,
        "ttl_seconds": lease.ttl_seconds,
        "requested_at": _stored_value(lease.requested_at),
        "granted_at": _stored_value(lease.granted_at),
        "expires_at": _stored_value(lease.expires_at),
        "last_renewed_at": _stored_value(lease.last_renewed_at),
        "released_at": _stored_value(lease.released_at),
        "end_reason": _stored_value(lease.end_reason),
        "record_version": lease.record_version,
        "note": lease.note,
    }


def _lease_record(row: CapacityLeaseRow):
    from lore_eden.capacity.records import LeaseRecord

    return LeaseRecord(
        lease_id=row.lease_id,
        status=row.status,
        pool_ids=[part for part in row.pool_ids_csv.split(CAPACITY_POOL_TAG) if part],
        holder_label=row.holder_label,
        holder_pid=row.holder_pid,
        holder_pgid=row.holder_pgid,
        compose_project=row.compose_project,
        footprint=row.footprint,
        cpus=row.cpus,
        memory_mb=row.memory_mb,
        covered_cpus=row.covered_cpus,
        covered_memory_mb=row.covered_memory_mb,
        minimum_cpus=row.minimum_cpus,
        minimum_memory_mb=row.minimum_memory_mb,
        granted_cpus=row.granted_cpus,
        granted_memory_mb=row.granted_memory_mb,
        settled_cpus=row.settled_cpus,
        settled_memory_mb=row.settled_memory_mb,
        takes_slot=bool(row.takes_slot),
        position=row.queue_position,
        ttl_seconds=row.ttl_seconds,
        requested_at=row.requested_at,
        granted_at=row.granted_at,
        expires_at=row.expires_at,
        last_renewed_at=row.last_renewed_at,
        released_at=row.released_at,
        end_reason=row.end_reason,
        record_version=row.record_version,
        note=row.note,
    )
