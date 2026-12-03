"""Two hosts with different storage, holding leases on one board.

R7. The whole ticket is the seam, not the logic: loregarden's SQLModel tables
must not become lore-eden's interface. The only way to prove that is to
implement the interface twice over **one** database and run both at the same
board, with one queue order.

``SqlCapacityStore`` is the SQLModel side. ``fake_sqlite_capacity_store`` is the
other — raw ``sqlite3``, no SQLModel, no SQLAlchemy — standing in for a
Django-ORM host. Its module docstring says why its claim is the same single
guarded UPDATE, and the short version is that a read-then-write version would
make this test pass only on the runs where the race failed to fire.

"Different storage" is read as a different store *implementation* over one
backing store. Two databases would be two boards, which "on the same board"
forbids.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Any

import pytest
from fake_sqlite_capacity_store import (
    LEASE_COLUMNS,
    LEASE_TABLE,
    POOL_COLUMNS,
    POOL_TABLE,
    FakeSqliteCapacityStore,
    create_schema,
    table_columns,
)
from lore_eden.capacity import (
    HOST_POOL_ID,
    CapacityBoard,
    CapacitySettings,
    Claim,
    UnusableLedgerPolicy,
)
from lore_eden.supervision import Liveness

#: Three slots, so both sides must be refused something and the ceiling is a
#: number the assertions can name.
CEILING = 3
SETTINGS = CapacitySettings(
    ceiling_cpus=float(CEILING), ceiling_memory_mb=CEILING * 1024, max_leases=CEILING
)

#: Both sides, measured: 20 of 20 grants against a ceiling of 20 with no
#: over-booking and no lock errors. The recipe is the configuration, not an
#: accident of timing.
WAL = {"wal": True, "busy_timeout_ms": 30000}


def claim(label: str) -> Claim:
    return Claim(
        holder_label=label,
        on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
        cpus=1.0,
        memory_mb=1024,
    )


@pytest.fixture
def ledger(tmp_path):
    """One SQLite file, with both schemas applied to it.

    The SQLModel side creates the tables; the fake's DDL is applied too and is
    a no-op because every statement is ``IF NOT EXISTS``. Both orders are
    exercised somewhere in this module, which is how a column only one side
    knows about would show up.
    """
    from sqlmodel import Session, SQLModel, create_engine

    path = tmp_path / "shared.db"
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 30})
    SQLModel.metadata.create_all(engine)
    create_schema(path)
    # WAL before any thread opens the file. Switching the journal mode needs
    # exclusive access and SQLite refuses it with SQLITE_BUSY without calling
    # the busy handler, so six claimants racing to switch it is a lock error in
    # a constructor rather than contention the ledger gets to answer. Done once
    # here, every store below finds the file already in WAL and asks for no
    # switch. Part of the measured recipe: it is the configuration, not an
    # accident of timing.
    with sqlite3.connect(str(path)) as setup:
        setup.execute("PRAGMA journal_mode=WAL")
    setup.close()
    with Session(engine) as session:
        from lore_eden.store.sql import SqlCapacityStore

        CapacityBoard(SqlCapacityStore(session), settings=SETTINGS).refresh_ceiling(HOST_POOL_ID)
    yield path, engine
    engine.dispose()


def sqlmodel_board(engine) -> tuple[Any, Any]:
    from lore_eden.store.sql import SqlCapacityStore
    from sqlmodel import Session

    session = Session(engine)
    return CapacityBoard(SqlCapacityStore(session), settings=SETTINGS), session


def fake_board(path) -> tuple[Any, Any]:
    store = FakeSqliteCapacityStore(path, **WAL)
    return CapacityBoard(store, settings=SETTINGS), store


class TestTheSchemaIsAContractBothSidesAgreeOn:
    def test_the_two_schemas_declare_the_same_columns(self, tmp_path) -> None:
        """Two stores sharing one file share its columns. A column only one side
        knows about is a write the other silently drops, which is exactly the
        class of bug "the tables must not become the interface" is about."""
        from sqlmodel import SQLModel, create_engine

        sqlmodel_path = tmp_path / "sqlmodel.db"
        fake_path = tmp_path / "fake.db"
        engine = create_engine(f"sqlite:///{sqlmodel_path}")
        SQLModel.metadata.create_all(engine)
        engine.dispose()
        create_schema(fake_path)

        for table in (POOL_TABLE, LEASE_TABLE):
            assert set(table_columns(sqlmodel_path, table)) == set(
                table_columns(fake_path, table)
            ), table

    def test_the_fakes_declared_column_lists_match_its_own_ddl(self, tmp_path) -> None:
        """The lists the fake binds its parameters positionally against. A
        mismatch here writes every value into the wrong column."""
        path = tmp_path / "fake.db"
        create_schema(path)

        assert set(table_columns(path, POOL_TABLE)) == set(POOL_COLUMNS)
        assert set(table_columns(path, LEASE_TABLE)) == set(LEASE_COLUMNS)

    def test_the_fake_imports_no_orm_at_all(self) -> None:
        """If the second implementation reached for SQLModel it would prove
        nothing: the claim is that a host with its *own* persistence can join
        the board."""
        import ast
        import pathlib

        import fake_sqlite_capacity_store as module

        tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])

        # Read from the import graph, not from a substring scan, so the module
        # may name in prose what it refuses to import.
        assert not roots & {"sqlmodel", "sqlalchemy", "django", "psycopg"}
        assert "sqlite3" in roots


class TestBothSidesHoldLeasesOnOneBoard:
    def test_each_side_sees_what_the_other_granted(self, ledger) -> None:
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        granted = sql_side.reserve(claim("sqlmodel host"))

        assert granted.granted is True
        assert [lease.holder_label for lease in other_side.status().held] == ["sqlmodel host"]
        assert other_side.status().pools[0].held_count == 1
        session.close()
        store.close()

    def test_a_lease_one_side_granted_is_releasable_by_the_other(self, ledger) -> None:
        """One board, not two that happen to share a file. A host that cannot
        hand back a peer's expired lease is not on the same board."""
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)
        granted = sql_side.reserve(claim("sqlmodel host"))

        released = other_side.release(granted.lease_id)

        assert released.released is True
        assert sql_side.status().pools[0].held_count == 0
        session.close()
        store.close()

    def test_the_two_sides_share_one_queue_order(self, ledger) -> None:
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        places = [
            sql_side.reserve(claim("a")).position,
            other_side.reserve(claim("b")).position,
            sql_side.reserve(claim("c")).position,
            other_side.reserve(claim("d")).position,
        ]

        assert places == sorted(places)
        assert len(set(places)) == 4
        session.close()
        store.close()


class TestUnderContentionFromBothSides:
    def test_three_threads_a_side_grant_exactly_the_ceiling(self, ledger) -> None:
        """Six claimants, three slots, one WAL file, both released from one
        barrier. Conserved quantities only: grants equal the ceiling, held
        finishes at the ceiling, nothing over-books, no lock errors — and both
        sides grant at least one, because a run where one side wins everything
        proves nothing about sharing.
        """
        path, engine = ledger
        granted: list[tuple[str, str]] = []
        failures: list[BaseException] = []
        guard = threading.Lock()
        barrier = threading.Barrier(6)

        def worker(side: str, index: int) -> None:
            closers = []
            try:
                board, handle = (
                    sqlmodel_board(engine) if side == "sqlmodel" else fake_board(path)
                )
                closers.append(handle)
                barrier.wait(timeout=60)
                answer = board.reserve(claim(f"{side}-{index}"))
                with guard:
                    if answer.granted:
                        granted.append((side, answer.lease_id))
            except BaseException as exc:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(exc)
            finally:
                for handle in closers:
                    handle.close()

        threads = [
            threading.Thread(target=worker, args=(side, index))
            for side in ("sqlmodel", "fake")
            for index in range(3)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)

        assert not any(thread.is_alive() for thread in threads)
        assert not failures, f"a lock error or a raise, not a queue: {failures}"

        board, session = sqlmodel_board(engine)
        # Over-booking first, on the state the threads left: it is the
        # dangerous direction and does not depend on who wrote last.
        assert len(board.status().held) <= CEILING, "the ceiling was over-booked"
        # Then settle, for the same reason as the eight-thread case in
        # `test_capacity_board.py` — a record landing after the last peer's
        # drain leaves a free slot with a waiter beside it, which the next poll
        # corrects. See the comment there.
        board.drain()
        status = board.status()
        session.close()

        assert len(status.held) == CEILING, "the ceiling was over- or under-booked"
        assert status.pools[0].held_count == CEILING
        assert status.pools[0].held_cpus == float(CEILING)
        assert status.pools[0].reconciled is True
        assert len(granted) <= CEILING
        # Which side won is NOT asserted. It was, and it flaked: on a loaded
        # machine all three slots can go to one side's threads, and the case
        # went red 2 runs in 3 after the rest of the capacity suite while
        # passing 5 of 5 on its own. "Both sides grant at least one" is a claim
        # about scheduling, and this module's own rule is to assert a conserved
        # quantity and never a winner. The claim it was making is worth having,
        # so it is made deterministically instead, in
        # `test_both_sides_hold_a_lease_at_the_same_time` below.
        places = [lease.position for lease in [*status.held, *status.waiting]]
        assert len(set(places)) == len(places) == 6

    def test_both_sides_hold_a_lease_at_the_same_time(self, ledger) -> None:
        """What the threaded case above used to assert by racing for it.

        Three slots and one claim from each side, in order, with no threads: if
        the two implementations were really two boards that happen to share a
        file, one of these grants would be invisible to the other and the
        totals would disagree with the records.
        """
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        from_sqlmodel = sql_side.reserve(claim("sqlmodel host"))
        from_peer = other_side.reserve(claim("fake host"))

        assert (from_sqlmodel.granted, from_peer.granted) == (True, True)
        for board in (sql_side, other_side):
            status = board.status()
            assert {lease.holder_label for lease in status.held} == {
                "sqlmodel host",
                "fake host",
            }
            assert status.pools[0].held_count == 2
            assert status.pools[0].held_cpus == 2.0
            assert status.pools[0].reconciled is True
        session.close()
        store.close()

    def test_no_claim_is_ever_granted_past_the_ceiling(self, ledger) -> None:
        """Run twice as a sweep: release everything and claim again, so a leak
        in the refund path shows up as a second round that cannot fill."""
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        for _ in range(2):
            answers = [
                (sql_side if index % 2 == 0 else other_side).reserve(claim(f"round-{index}"))
                for index in range(CEILING + 2)
            ]
            assert len([answer for answer in answers if answer.granted]) == CEILING
            for answer in answers:
                (sql_side if answer.granted else other_side).release(answer.lease_id)
            assert sql_side.status().pools[0].held_count == 0

        session.close()
        store.close()


class TestTheTwoSidesAgreeOnValuesAndNotOnlyOnColumnNames:
    """Added at test-break. ``TestTheSchemaIsAContractBothSidesAgreeOn`` compares
    ``PRAGMA table_info`` — the column *names*. Two stores sharing one file must
    also agree on the **encoding** of what goes in them, and nothing above asks
    for that: every cross-side assertion in this module reads ``holder_label``,
    ``held_count`` or ``position``, which are a string and two integers.

    The field that actually breaks is an instant. One side writes
    ``datetime.isoformat()`` — ``2026-11-24T12:10:00+00:00``, offset included.
    A SQLModel side using a ``DATETIME`` column writes
    ``2026-11-24 12:10:00.000000`` and reads back a **naive** value, so the
    offset is gone: the two sides' instants compare unequal, and any clock
    arithmetic that does not tag a naive value as UTC either mis-judges every
    expiry or raises comparing it to an aware ``now``.

    That is a cross-host defect reachable with no contention at all, and the
    only case in this module that touches it today is the six-thread one, where
    it would read as a flake.
    """

    def test_an_instant_the_sqlmodel_host_wrote_reads_back_identically(self, ledger) -> None:
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        granted = sql_side.reserve(claim("sqlmodel host"))
        mine = store.get_lease(granted.lease_id)

        assert mine is not None
        assert mine.expires_at == granted.expires_at
        assert mine.expires_at.utcoffset() is not None, (
            "the instant lost its UTC offset crossing the seam"
        )
        assert mine.granted_at is not None
        session.close()
        store.close()

    def test_an_instant_the_other_host_wrote_reads_back_identically(self, ledger) -> None:
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)

        granted = other_side.reserve(claim("fake host"))
        from lore_eden.store.sql import SqlCapacityStore

        mine = SqlCapacityStore(session).get_lease(granted.lease_id)

        assert mine is not None
        assert mine.expires_at == granted.expires_at
        assert mine.expires_at.utcoffset() is not None
        session.close()
        store.close()

    def test_either_side_can_reclaim_a_lease_the_other_let_expire(self, ledger) -> None:
        """One board, judged by one clock. A host that cannot reclaim a peer's
        expired lease is not on the same board — and this is the case that
        exercises the peer-written ``expires_at`` against this side's clock,
        which is where a dropped offset surfaces.

        Deterministic: a stopped clock, no threads, and the assertion is on the
        conserved totals afterwards.
        """
        from datetime import datetime, timedelta, timezone

        path, engine = ledger
        noon = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

        class Stopped:
            def __init__(self) -> None:
                self.now = noon

            def __call__(self):
                return self.now

        clock = Stopped()
        from lore_eden.store.sql import SqlCapacityStore
        from sqlmodel import Session

        session = Session(engine)
        sql_side = CapacityBoard(
            SqlCapacityStore(session),
            settings=SETTINGS,
            clock=clock,
            holder_liveness=lambda pid, pgid: Liveness.DEAD,
        )
        store = FakeSqliteCapacityStore(path, **WAL)
        other_side = CapacityBoard(
            store, settings=SETTINGS, clock=clock, holder_liveness=lambda pid, pgid: Liveness.DEAD
        )

        short = Claim(
            holder_label="fake host",
            on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
            cpus=1.0,
            memory_mb=1024,
            ttl_seconds=600,
        )
        granted = other_side.reserve(short)
        assert granted.granted is True

        clock.now = noon + timedelta(seconds=599)
        assert sql_side.reclaim_expired().reclaimed == ()

        clock.now = noon + timedelta(seconds=601)
        reclaimed = sql_side.reclaim_expired()

        assert [item.holder_label for item in reclaimed.reclaimed] == ["fake host"]
        assert other_side.status().pools[0].held_count == 0
        assert other_side.status().pools[0].reconciled is True
        session.close()
        store.close()

    def test_either_side_can_renew_a_lease_the_other_granted(self, ledger) -> None:
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)
        granted = sql_side.reserve(claim("sqlmodel host"))

        renewed = other_side.renew(granted.lease_id, compose_project="peer-stack")

        assert renewed.renewed is True
        assert [lease.compose_project for lease in sql_side.status().held] == ["peer-stack"]
        session.close()
        store.close()

    def test_a_record_version_written_by_one_side_is_what_the_other_compares(
        self, ledger
    ) -> None:
        """``record_version`` is what the compare-and-set compares, so the two
        sides must bump it the same way. If one restarts the count on its own
        writes, the other's compare-and-set succeeds against a stale read —
        which is the promotion that double-books.
        """
        path, engine = ledger
        sql_side, session = sqlmodel_board(engine)
        other_side, store = fake_board(path)
        from lore_eden.store.sql import SqlCapacityStore

        granted = sql_side.reserve(claim("sqlmodel host"))
        sql_store = SqlCapacityStore(session)

        # Both directions. Asserting only the peer's write leaves the SQLModel
        # side's own bump unexercised here — a mutation removing it survived
        # this case until the second half was added.
        for writer, reader in ((other_side, sql_store), (sql_side, store)):
            before = reader.get_lease(granted.lease_id).record_version
            assert writer.renew(granted.lease_id).renewed is True
            after = reader.get_lease(granted.lease_id).record_version
            assert after == before + 1, (
                f"a write by {writer!r} did not advance the version the other side compares"
            )
        session.close()
        store.close()
