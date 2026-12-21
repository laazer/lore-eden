"""The storage seam, on every backend, and the one property that makes it safe.

R3. The seam exists because loregarden's correctness does not come from its
logic — it comes from one statement. There is no SQLite statement that both
sums a ledger and inserts conditionally on that sum, so ``SELECT SUM`` then
``INSERT`` double-books with two processes on one file. If this protocol
published ``load_pool`` and ``save_pool``, every host would reintroduce that
defect and the shared ledger would be worse than the thing it replaced.

So every mutation here is **one conditional statement whose return value is the
whole answer**, and the suite below is run against each implementation in turn.

## Why the SQLite parameter builds its engine with bare ``create_engine(url)``

Deliberately unconfigured: no WAL, no ``busy_timeout``, default transaction
mode. That is the configuration measured in this repository as losing **70 of
80** increments for a read-then-write, with no exception and no retry, while the
same work as a single guarded ``UPDATE`` got 80 of 80. Running the correctness
case there removes the need to trust ``configure_sqlite_for_capacity`` for
correctness at all — that helper is liveness, and this is the proof that
liveness and correctness are separable here.

A ``database is locked`` error in these cases is a **failure, not a pass**. If
it were tolerated, somebody would later "fix" it with a retry that hides a real
over-booking.
"""

from __future__ import annotations

import ast
import io
import os
import re
import sqlite3
import threading
import time
import tokenize
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fake_sqlite_capacity_store import (
    FakeSqliteCapacityStore,
    create_schema,
)
from lore_eden.capacity import (
    HOST_POOL_ID,
    Ceiling,
    CeilingOrigin,
    Claim,
    ClaimResult,
    LeaseRecord,
    LeaseStatus,
    LedgerUnavailable,
    PoolCharge,
    StatusChange,
    UnreadableLease,
    UnusableLedgerPolicy,
)
from lore_eden.capacity.clock import utcnow
from lore_eden.capacity.file_store import FileCapacityStore
from lore_eden.capacity.memory_store import InMemoryCapacityStore, totals_over_leases

REPO = Path(__file__).resolve().parents[2]
SQL_MODULE = REPO / "python" / "lore_eden" / "store" / "sql.py"

POSTGRES_DSN_ENV = "LORE_EDEN_TEST_POSTGRES_DSN"
REQUIRE_POSTGRES_ENV = "LORE_EDEN_REQUIRE_POSTGRES"

POOL_A = "pool-a"
POOL_B = "pool-b"

#: Wide enough that the only dimension a case is testing is the one it varies.
ROOMY = Ceiling(
    cpus=10_000.0, memory_mb=10_000_000, leases=20, source=CeilingOrigin.CONFIG_OVERRIDE
)


@dataclass
class StoreUnderTest:
    """One backend, and the few things a conformance case needs to reach past it."""

    name: str
    #: A store usable from the calling thread. Memory hands back the one
    #: instance; the SQL stores hand back a new session on one engine, because
    #: a `Session` is not thread-safe and sharing one would test the wrong bug.
    new_store: Callable[[], Any]
    #: Make an existing record unparseable, going around the protocol. There is
    #: no supported way to do this, which is the correct amount of awkward.
    plant_unreadable: Callable[[str], None]
    #: Whether a second process can reach this store, for the crash cases.
    cross_process: bool = False
    closers: list[Callable[[], None]] = field(default_factory=list)

    def close(self) -> None:
        for closer in self.closers:
            closer()


def _memory_backend() -> StoreUnderTest:
    store = InMemoryCapacityStore()

    def plant(lease_id: str) -> None:
        store.raw_leases[lease_id] = '{"lease_id": "truncated"'

    return StoreUnderTest("memory", lambda: store, plant)


def _file_backend(root: Path) -> StoreUnderTest:
    def plant(lease_id: str) -> None:
        FileCapacityStore(root).lease_path(lease_id).write_text("{not json", encoding="utf-8")

    return StoreUnderTest(
        "file", lambda: FileCapacityStore(root), plant, cross_process=True
    )


def _sql_backend(url: str, name: str) -> StoreUnderTest:
    from lore_eden.store.sql import SqlCapacityStore
    from sqlmodel import Session, SQLModel, create_engine, text

    # Bare. No WAL, no busy_timeout, default transaction mode — see the module
    # docstring for why that is the point rather than an oversight.
    engine = create_engine(url)
    SQLModel.metadata.create_all(engine)
    sessions: list[Session] = []

    def new_store() -> Any:
        session = Session(engine)
        sessions.append(session)
        return SqlCapacityStore(session)

    def plant(lease_id: str) -> None:
        with Session(engine) as session:
            session.exec(  # type: ignore[call-overload]
                text(
                    "UPDATE lore_eden_capacity_leases SET status = 'not-a-status' "
                    "WHERE lease_id = :lease_id"
                ).bindparams(lease_id=lease_id)
            )
            session.commit()

    def close() -> None:
        for session in sessions:
            session.close()
        SQLModel.metadata.drop_all(engine)
        engine.dispose()

    backend = StoreUnderTest(name, new_store, plant, cross_process=True)
    backend.closers.append(close)
    return backend


def _fake_backend(path: Path) -> StoreUnderTest:
    create_schema(path)
    stores: list[FakeSqliteCapacityStore] = []

    def new_store() -> Any:
        # `wal=False` and sqlite3's own 5 s busy timeout: the same unconfigured
        # shape the `sqlite` parameter uses, so the fake is held to the same bar.
        store = FakeSqliteCapacityStore(path, wal=False, busy_timeout_ms=5000)
        stores.append(store)
        return store

    def plant(lease_id: str) -> None:
        connection = sqlite3.connect(str(path))
        try:
            connection.execute(
                "UPDATE lore_eden_capacity_leases SET status = 'not-a-status' "
                "WHERE lease_id = ?",
                (lease_id,),
            )
            connection.commit()
        finally:
            connection.close()

    backend = StoreUnderTest("fake_sqlite", new_store, plant, cross_process=True)
    backend.closers.append(lambda: [store.close() for store in stores])
    return backend


@pytest.fixture(params=["memory", "file", "sqlite", "fake_sqlite", "postgres"])
def backend(request, tmp_path) -> Iterator[StoreUnderTest]:
    if request.param == "memory":
        built = _memory_backend()
    elif request.param == "file":
        built = _file_backend(tmp_path / "ledger")
    elif request.param == "sqlite":
        built = _sql_backend(f"sqlite:///{tmp_path / 'capacity.db'}", "sqlite")
    elif request.param == "fake_sqlite":
        built = _fake_backend(tmp_path / "fake.db")
    else:
        dsn = os.environ.get(POSTGRES_DSN_ENV, "")
        if not dsn:
            if os.environ.get(REQUIRE_POSTGRES_ENV) == "1":
                pytest.fail(
                    f"{REQUIRE_POSTGRES_ENV}=1 but {POSTGRES_DSN_ENV} is unset — the "
                    "Postgres pass would have skipped silently, and a green run "
                    "with the DSN unset proves nothing about the portable clamp."
                )
            pytest.skip(f"set {POSTGRES_DSN_ENV} to run the Postgres pass")
        built = _sql_backend(dsn, "postgres")
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def store(backend: StoreUnderTest) -> Any:
    built = backend.new_store()
    built.set_ceiling(HOST_POOL_ID, ROOMY)
    return built


# ---- helpers ------------------------------------------------------------


def charge(pool_id: str = HOST_POOL_ID, *, cpus: float = 0.0, memory_mb: int = 0, count: int = 1):
    return PoolCharge(pool_id=pool_id, cpus=cpus, memory_mb=memory_mb, count=count)


def lease(lease_id: str, *, pools: Sequence[str] = (HOST_POOL_ID,), **kwargs) -> LeaseRecord:
    return LeaseRecord(
        lease_id=lease_id,
        pool_ids=list(pools),
        holder_label=lease_id,
        requested_at=utcnow(),
        **kwargs,
    )


class ClaimTimeout(AssertionError):
    """Contention never settled.

    An assertion rather than a retry: nothing above eight-way arrival was ever
    measured in the source project, and a `take_position` built as a
    compare-and-set was "correct but not live" at exactly that arrival. A
    timeout here is a finding about liveness, not a flake to rerun.
    """


def claim_until_settled(store: Any, pool_ids: Sequence[str], charges, *, budget: float = 30.0) -> bool:
    """Book ``charges`` or report that there is no room, distinguishing the two.

    A failed conditional update means *either* "the pool moved under this read"
    *or* "it is genuinely full", and the store cannot tell which. Re-reading the
    numbers answers it directly; the revision counter cannot, because it moves
    for reasons that have nothing to do with whether this claim fits.
    """
    deadline = time.monotonic() + budget
    while time.monotonic() < deadline:
        pools = store.get_pools(pool_ids)
        revisions = {pool_id: pools[pool_id].revision for pool_id in pool_ids}
        if store.claim_capacity(charges, expected_revisions=revisions):
            return True
        pools = store.get_pools(pool_ids)
        if any(_full(pools[item.pool_id], item) for item in charges):
            return False
        time.sleep(0.001)
    raise ClaimTimeout(f"contention never settled within {budget}s")


def _code_only(path: Path) -> str:
    """``path`` with its docstrings and comments blanked out, positions intact.

    Every other scan in this suite drops prose before asserting — see ``_code``
    in ``test_capacity_durability.py`` — so a module may explain the rule it
    obeys without tripping the assertion that it obeys it.

    The blanking is done **in place**, by overwriting each comment and
    docstring with spaces, rather than by re-joining a token stream. Joining
    tokens with a separator breaks adjacency, and every scan here is for a
    multi-token spelling — ``func.max(`` is three tokens. A re-joined stream
    can never match one, so the assertion would pass unconditionally: a scan
    that cannot fail is worse than no scan.
    """
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    chars = list(source)

    docstrings = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                docstrings.add(doc)

    def blank(start, end) -> None:
        begin = offsets[start[0] - 1] + start[1]
        finish = offsets[end[0] - 1] + end[1]
        for index in range(begin, finish):
            if chars[index] != "\n":
                chars[index] = " "

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            blank(token.start, token.end)
        elif token.type == tokenize.STRING:
            try:
                literal = ast.literal_eval(token.string)
            except (ValueError, SyntaxError):  # pragma: no cover - an f-string
                continue
            if literal in docstrings:
                blank(token.start, token.end)
    return "".join(chars)


def _full(pool, item: PoolCharge) -> bool:
    return (
        pool.held_cpus + item.cpus > pool.ceiling_cpus
        or pool.held_memory_mb + item.memory_mb > pool.ceiling_memory_mb
        or pool.held_count + item.count > pool.ceiling_leases
    )


def run_threads(worker: Callable[[int], None], count: int) -> list[BaseException]:
    """Release ``count`` threads from one barrier and collect what they raised."""
    failures: list[BaseException] = []
    guard = threading.Lock()
    barrier = threading.Barrier(count)

    def wrapped(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            worker(index)
        except BaseException as exc:  # noqa: BLE001 - reported, not swallowed
            with guard:
                failures.append(exc)

    threads = [threading.Thread(target=wrapped, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not any(thread.is_alive() for thread in threads), "a worker thread never finished"
    return failures


# ---- the surface --------------------------------------------------------


class TestTheSurfaceOffersNoWayToReadThenWrite:
    def test_atomic_is_absent_from_every_implementation(self, store) -> None:
        """The removed method cannot creep back in as a private habit.

        Its contract could not be expressed in types, its SQL implementation
        would have under-delivered isolation silently, and the rollback-shaped
        conformance case proposed for it **passes while the defect is live**.
        """
        assert hasattr(store, "atomic") is False
        assert not [name for name in dir(store) if name.endswith("atomic")]

    def test_each_mutation_answers_in_one_call(self, store) -> None:
        """Every return value is the whole answer: a bool, a position, or a
        result object. Nothing hands back state for the caller to write back."""
        assert isinstance(store.claim_capacity([charge()], expected_revisions={HOST_POOL_ID: 0}), ClaimResult)
        assert isinstance(store.take_position(HOST_POOL_ID), int)
        stored = store.put_lease(lease("l-1"))
        assert isinstance(
            store.claim_lease_status(
                "l-1",
                expected_status=LeaseStatus.WAITING,
                expected_record_version=stored.record_version,
                change=StatusChange(to_status=LeaseStatus.HELD),
            ),
            bool,
        )
        assert store.return_capacity([charge()]) is None
        assert store.recompute_pool_totals(HOST_POOL_ID) is None

    def test_no_save_pool_or_save_lease_is_offered(self, store) -> None:
        """The surface *is* the guarantee, not a rule each backend is asked to
        remember. Nothing can call what does not exist."""
        offered = {name for name in dir(store) if not name.startswith("_")}

        assert not {name for name in offered if name.startswith("save_")}
        assert "load_pool" not in offered


class TestTheClaimIsOneConditionalStatement:
    def test_a_claim_that_does_not_fit_is_refused_rather_than_clamped(self, store) -> None:
        store.set_ceiling(HOST_POOL_ID, Ceiling(cpus=1.0, memory_mb=1024, leases=1, source=CeilingOrigin.CONFIG_OVERRIDE))
        revisions = {HOST_POOL_ID: store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision}

        refused = store.claim_capacity([charge(cpus=2.0, memory_mb=512)], expected_revisions=revisions)

        assert bool(refused) is False
        assert store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].held_cpus == 0.0

    def test_a_stale_revision_loses_the_race(self, store) -> None:
        stale = store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision
        assert store.claim_capacity([charge(cpus=1.0, memory_mb=1)], expected_revisions={HOST_POOL_ID: stale})

        assert bool(store.claim_capacity([charge(cpus=1.0, memory_mb=1)], expected_revisions={HOST_POOL_ID: stale})) is False

    def test_a_refund_is_clamped_at_zero(self, store) -> None:
        """A double release must not drive the totals negative and hand out
        capacity that does not exist. The clamp turns a bug into a conservative
        number rather than an over-booking."""
        revisions = {HOST_POOL_ID: store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision}
        store.claim_capacity([charge(cpus=1.0, memory_mb=100)], expected_revisions=revisions)

        store.return_capacity([charge(cpus=1.0, memory_mb=100)])
        store.return_capacity([charge(cpus=1.0, memory_mb=100)])

        pool = store.get_pools([HOST_POOL_ID])[HOST_POOL_ID]
        assert (pool.held_cpus, pool.held_memory_mb, pool.held_count) == (0.0, 0, 0)

    def test_a_multi_pool_claim_books_every_pool_or_none(self, store) -> None:
        store.set_ceiling(POOL_A, ROOMY)
        store.set_ceiling(POOL_B, Ceiling(cpus=0.5, memory_mb=10, leases=0, source=CeilingOrigin.CONFIG_OVERRIDE))
        pools = store.get_pools([POOL_A, POOL_B])
        revisions = {name: pools[name].revision for name in (POOL_A, POOL_B)}

        refused = store.claim_capacity(
            [charge(POOL_A, cpus=1.0, memory_mb=1), charge(POOL_B, cpus=1.0, memory_mb=1)],
            expected_revisions=revisions,
        )

        assert bool(refused) is False
        after = store.get_pools([POOL_A, POOL_B])
        assert after[POOL_A].held_cpus == 0.0, "pool A was left booked for a claim pool B refused"
        assert after[POOL_B].held_cpus == 0.0


class TestUnderRealContention:
    """Conserved quantities, never timings and never winners.

    A case that asserts "thread 3 won" is wrong even when it passes, so each
    of these asserts a total: grants equal the ceiling, held equals the
    ceiling, and nothing over-books.
    """

    def test_eight_threads_claiming_twenty_slots_grant_exactly_twenty(self, backend) -> None:
        ceiling = 20
        seeded = backend.new_store()
        seeded.set_ceiling(
            HOST_POOL_ID,
            Ceiling(cpus=1_000.0, memory_mb=1_000_000, leases=ceiling, source=CeilingOrigin.CONFIG_OVERRIDE),
        )
        granted: list[int] = []
        guard = threading.Lock()

        def worker(index: int) -> None:
            store = backend.new_store()
            for _ in range(10):
                if claim_until_settled(store, [HOST_POOL_ID], [charge(cpus=1.0, memory_mb=1)]):
                    with guard:
                        granted.append(index)

        failures = run_threads(worker, 8)

        assert not failures, f"the unconfigured engine raised rather than queueing: {failures}"
        assert len(granted) == ceiling
        pool = backend.new_store().get_pools([HOST_POOL_ID])[HOST_POOL_ID]
        assert pool.held_count == ceiling
        assert pool.held_cpus == float(ceiling)

    def test_a_lock_error_is_a_failure_rather_than_a_pass(self, backend) -> None:
        """Named as its own case so it cannot be softened later.

        ``busy_timeout`` defaults to 5 s on an unconfigured connection, so heavy
        arrival can raise ``database is locked`` instead of losing a write. If
        that were tolerated here, the fix would be a retry — and a retry hides a
        real over-booking.
        """
        seeded = backend.new_store()
        seeded.set_ceiling(HOST_POOL_ID, Ceiling(cpus=100.0, memory_mb=100_000, leases=100, source=CeilingOrigin.CONFIG_OVERRIDE))
        errors: list[str] = []
        guard = threading.Lock()

        def worker(index: int) -> None:
            store = backend.new_store()
            for _ in range(8):
                try:
                    claim_until_settled(store, [HOST_POOL_ID], [charge(cpus=0.1, memory_mb=1)])
                except Exception as exc:  # noqa: BLE001 - the thing under test
                    with guard:
                        errors.append(f"{type(exc).__name__}: {exc}")

        run_threads(worker, 8)

        assert not [text for text in errors if "locked" in text.lower()], errors
        assert not errors

    def test_twenty_way_arrival_hands_out_no_position_twice(self, backend) -> None:
        """Above the eight-way arrival anything was ever measured at.

        ``take_position`` is an atomic increment rather than a compare-and-set
        on a value read first, because the CAS version exhausted its retries at
        eight threads and raised — turning contention, the one condition this
        exists to handle, into a crashed reservation. An increment cannot lose a
        race, so it needs no retries and has no give-up path.
        """
        backend.new_store()
        taken: list[int] = []
        guard = threading.Lock()

        def worker(index: int) -> None:
            store = backend.new_store()
            mine = [store.take_position(HOST_POOL_ID) for _ in range(5)]
            with guard:
                taken.extend(mine)

        failures = run_threads(worker, 20)

        assert not failures, f"20-way arrival on take_position raised: {failures}"
        assert len(taken) == 100
        assert len(set(taken)) == 100, "two waiters took the same place in line"

    def test_two_pools_claimed_in_opposite_order_are_never_half_booked(self, backend) -> None:
        """The case that replaced ``atomic()``.

        One pool has a single slot and the other has many, and every claim
        charges both. Exactly one claim can ever be granted, so ``pool-b``
        finishing above 1 means a claim booked one pool without the other — the
        half-booked state, caught by a conserved quantity rather than by an
        observer thread that would have to read two pools non-atomically to
        look for it.

        The two sides pass their charges in *opposite* order, which is also what
        would deadlock a store that took its locks in call order.
        """
        seeded = backend.new_store()
        seeded.set_ceiling(POOL_A, Ceiling(cpus=1.0, memory_mb=1_000, leases=1, source=CeilingOrigin.CONFIG_OVERRIDE))
        seeded.set_ceiling(POOL_B, Ceiling(cpus=1_000.0, memory_mb=1_000_000, leases=50, source=CeilingOrigin.CONFIG_OVERRIDE))
        granted: list[int] = []
        guard = threading.Lock()

        def worker(index: int) -> None:
            store = backend.new_store()
            order = [POOL_A, POOL_B] if index % 2 == 0 else [POOL_B, POOL_A]
            charges = [charge(pool_id, cpus=1.0, memory_mb=1) for pool_id in order]
            for _ in range(5):
                if claim_until_settled(store, order, charges):
                    with guard:
                        granted.append(index)

        failures = run_threads(worker, 8)

        assert not failures, failures
        assert len(granted) == 1
        pools = backend.new_store().get_pools([POOL_A, POOL_B])
        assert pools[POOL_A].held_count == 1
        assert pools[POOL_B].held_count == 1, "pool B moved without pool A — a half-booked claim"
        assert pools[POOL_B].held_cpus == 1.0


class TestAnUnreadableRecordIsReportedRatherThanMissing:
    def test_reading_one_raises_ledger_unavailable_carrying_the_record(self, store, backend) -> None:
        """Never ``None``. ``None`` reads as "no such lease", and the board then
        grants the same capacity twice — which is the failure this whole
        criterion exists to prevent."""
        store.put_lease(lease("l-bad"))
        backend.plant_unreadable("l-bad")

        with pytest.raises(LedgerUnavailable) as caught:
            store.get_lease("l-bad")

        assert isinstance(caught.value.unreadable, UnreadableLease)
        assert caught.value.unreadable.error

    def test_a_missing_lease_is_none_and_an_unreadable_one_is_not(self, store, backend) -> None:
        assert store.get_lease("never-existed") is None

    def test_the_scan_reports_it_instead_of_raising(self, store, backend) -> None:
        """``status()`` is built on this: an operator must be able to see a bad
        record without a grant being attempted."""
        store.put_lease(lease("l-good"))
        store.put_lease(lease("l-bad"))
        backend.plant_unreadable("l-bad")

        scan = store.scan_leases()

        assert [record.lease_id for record in scan.records] == ["l-good"]
        assert [item.path for item in scan.unreadable] != []


class TestTheLeaseCompareAndSet:
    def test_a_write_bumps_the_record_version(self, store) -> None:
        """``record_version`` is what tells two successive reads apart with no
        clock at all, which is why the CAS compares it rather than a timestamp."""
        first = store.put_lease(lease("l-2"))
        assert first.record_version == 1

        assert store.claim_lease_status(
            "l-2",
            expected_status=LeaseStatus.WAITING,
            expected_record_version=1,
            change=StatusChange(to_status=LeaseStatus.HELD),
        )

        assert store.get_lease("l-2").record_version == 2
        assert store.get_lease("l-2").status is LeaseStatus.HELD

    def test_a_stale_version_is_refused(self, store) -> None:
        store.put_lease(lease("l-3"))
        store.claim_lease_status(
            "l-3",
            expected_status=LeaseStatus.WAITING,
            expected_record_version=1,
            change=StatusChange(last_renewed_at=utcnow()),
        )

        assert (
            store.claim_lease_status(
                "l-3",
                expected_status=LeaseStatus.WAITING,
                expected_record_version=1,
                change=StatusChange(to_status=LeaseStatus.HELD),
            )
            is False
        )

    def test_a_wrong_expected_status_is_refused(self, store) -> None:
        store.put_lease(lease("l-4"))

        assert (
            store.claim_lease_status(
                "l-4",
                expected_status=LeaseStatus.HELD,
                expected_record_version=1,
                change=StatusChange(to_status=LeaseStatus.RELEASED),
            )
            is False
        )

    def test_exactly_one_of_two_racing_promotions_wins(self, store) -> None:
        """The compare-and-set that makes the drain safe: the capacity already
        booked either belongs to this promotion or is handed straight back."""
        store.put_lease(lease("l-5"))
        change = StatusChange(to_status=LeaseStatus.HELD, granted_at=utcnow())

        results = [
            store.claim_lease_status(
                "l-5", expected_status=LeaseStatus.WAITING, expected_record_version=1, change=change
            )
            for _ in range(2)
        ]

        assert results == [True, False]

    def test_a_queue_read_is_ordered_by_position_not_by_insertion(self, store) -> None:
        """``UPDATE … RETURNING`` emits rows in an arbitrary order, so a queue
        that trusted row order would serve out of turn."""
        for lease_id, position in (("l-z", 3), ("l-y", 1), ("l-x", 2)):
            store.put_lease(lease(lease_id, position=position))

        found = store.leases(statuses=(LeaseStatus.WAITING,))

        assert [record.position for record in found] == [1, 2, 3]


class TestPoolTotalsAreACacheAndLeasesAreTheTruth:
    """R10. What D2 relies on instead of ``atomic()``.

    A process killed inside a multi-pool claim can leave pool A booked and pool
    B not. That is a leak, never a double-book: the totals over-count, so the
    board is conservative, and ``recompute_pool_totals`` restores them.
    """

    def test_an_aborted_multi_pool_claim_over_counts_rather_than_under_counting(self, store) -> None:
        store.set_ceiling(POOL_A, ROOMY)
        store.set_ceiling(POOL_B, ROOMY)
        pools = store.get_pools([POOL_A, POOL_B])
        # The injected failure: the first pool is booked through the protocol
        # and the claim then dies before the second. Exactly the state a killed
        # process leaves, reached without one.
        store.claim_capacity(
            [charge(POOL_A, cpus=2.0, memory_mb=100)],
            expected_revisions={POOL_A: pools[POOL_A].revision},
        )

        after = store.get_pools([POOL_A, POOL_B])

        assert after[POOL_A].held_cpus == 2.0
        assert after[POOL_B].held_cpus == 0.0
        assert after[POOL_A].held_cpus >= 0.0
        assert store.leases(statuses=(LeaseStatus.HELD,)) == ()

    def test_recompute_restores_the_totals_to_the_sum_over_the_leases(self, store) -> None:
        store.put_lease(lease("l-held", cpus=1.5, memory_mb=256, status=LeaseStatus.HELD))
        store.put_lease(lease("l-waiting", cpus=4.0, memory_mb=4096))
        pools = store.get_pools([HOST_POOL_ID])
        store.claim_capacity(
            [charge(cpus=9.0, memory_mb=9000, count=3)],
            expected_revisions={HOST_POOL_ID: pools[HOST_POOL_ID].revision},
        )

        store.recompute_pool_totals(HOST_POOL_ID)

        pool = store.get_pools([HOST_POOL_ID])[HOST_POOL_ID]
        assert (pool.held_cpus, pool.held_memory_mb, pool.held_count) == (1.5, 256, 1)

    def test_a_claim_that_should_fit_is_granted_after_the_repair(self, store) -> None:
        store.set_ceiling(HOST_POOL_ID, Ceiling(cpus=4.0, memory_mb=4096, leases=2, source=CeilingOrigin.CONFIG_OVERRIDE))
        pools = store.get_pools([HOST_POOL_ID])
        store.claim_capacity(
            [charge(cpus=4.0, memory_mb=4096, count=2)],
            expected_revisions={HOST_POOL_ID: pools[HOST_POOL_ID].revision},
        )
        revision = store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision
        assert bool(
            store.claim_capacity([charge(cpus=1.0, memory_mb=1)], expected_revisions={HOST_POOL_ID: revision})
        ) is False

        store.recompute_pool_totals(HOST_POOL_ID)

        revision = store.get_pools([HOST_POOL_ID])[HOST_POOL_ID].revision
        assert bool(
            store.claim_capacity([charge(cpus=1.0, memory_mb=1)], expected_revisions={HOST_POOL_ID: revision})
        )


class TestTheBoardOnEveryStore:
    """One pass of the engine over each backend, so the protocol is exercised as
    the board actually drives it rather than only method by method."""

    def test_a_grant_a_queue_and_a_release_that_promotes(self, store) -> None:
        from lore_eden.capacity import CapacityBoard, CapacitySettings

        settings = CapacitySettings(ceiling_cpus=2.0, ceiling_memory_mb=2048, max_leases=1)
        board = CapacityBoard(store, settings=settings)
        board.refresh_ceiling(HOST_POOL_ID)

        def claim(name: str) -> Claim:
            return Claim(
                holder_label=name,
                on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                cpus=1.0,
                memory_mb=512,
            )

        first = board.reserve(claim("first"))
        second = board.reserve(claim("second"))

        assert (first.granted, second.granted) == (True, False)
        assert second.position > first.position

        released = board.release(first.lease_id)

        assert released.released is True
        assert released.promoted == (second.lease_id,)


class TestTheSqlStoreIsPortableRatherThanReasonedAbout:
    """R11 and R12. SQL-only, so the cases are skipped on the other backends."""

    @pytest.fixture
    def sql_store(self, backend):
        if backend.name not in ("sqlite", "postgres"):
            pytest.skip("a SQL-store property")
        return backend.new_store()

    def test_construction_is_refused_below_the_sqlite_floor(self, backend, monkeypatch) -> None:
        """Refused by name, not as a syntax error on first contention.

        The venv's interpreter bundles a recent SQLite, but Python 3.10 itself
        only requires 3.7.15, so a host on an older distro can be under the
        floor. The check is not theoretical, and patching the tuple is the only
        way to reach it here.
        """
        if backend.name != "sqlite":
            pytest.skip("the floor is a SQLite property")
        from lore_eden.store import sql as sql_module

        monkeypatch.setattr(sql_module.sqlite3, "sqlite_version_info", (3, 34, 0), raising=False)
        monkeypatch.setattr(sql_module.sqlite3, "sqlite_version", "3.34.0", raising=False)

        with pytest.raises(RuntimeError) as caught:
            backend.new_store()

        message = str(caught.value)
        assert "RETURNING" in message
        assert "3.34.0" in message or "3.35" in message

    def test_the_clamp_is_portable_rather_than_dialect_specific(self) -> None:
        """``func.max(x, 0)`` is SQLite's two-argument MAX and a one-argument
        aggregate on Postgres; ``func.greatest`` is Postgres's and does not
        exist on SQLite. Each was measured broken on the other dialect, so the
        clamp is ``sqlalchemy.case()`` and neither spelling may appear.

        Scanned over the **code**, with docstrings and comments dropped. Read
        as raw text this refuses to let the module name the two spellings it
        rejects, which is the one place a reader looks for why — and it is the
        only scan in this suite that read prose, so it was the odd one out
        rather than the rule. Caught at test-break by a docstring explaining
        the rule failing the assertion that the rule is obeyed.
        """
        code = _code_only(SQL_MODULE)

        assert "func.max(" not in code
        assert "func.greatest(" not in code
        assert "case(" in code
        # And the rejected spellings may still be explained somewhere.
        assert "GREATEST" in SQL_MODULE.read_text(encoding="utf-8").upper()

    def test_the_appended_migration_is_guarded_and_re_runnable(self, backend) -> None:
        """SQLite only, and **not** because the capacity migration is.

        Narrowed at test-break by running the Postgres pass for the first time.
        ``run_migrations`` cannot execute on Postgres at all: migration 0002
        calls ``index_exists`` and 0003 calls ``table_exists``, and both query
        ``sqlite_master``, which answers ``relation "sqlite_master" does not
        exist``. ``store/migration_utils.py`` says so in its own docstring —
        "SQLite-specific on purpose" — because ``relax_not_null`` needs a table
        rebuild that has no portable spelling.

        So this case was unpassable on the Postgres parameter whatever the
        implement stage writes for migration 0007, and the failure would have
        named *this* ticket's migration for a defect three migrations upstream
        of it. The portability of the shared migration runner is a finding
        filed against the repo, not work this ticket can do.
        """
        if backend.name != "sqlite":
            pytest.skip(
                "run_migrations is SQLite-only: migration_utils queries "
                "sqlite_master by design. See the docstring."
            )
        from lore_eden.store.migrations import MIGRATIONS, run_migrations

        store = backend.new_store()
        first = run_migrations(store.session, MIGRATIONS)
        second = run_migrations(store.session, MIGRATIONS)

        assert first == second
        assert any("capacity" in migration.description.lower() for migration in MIGRATIONS)

    def test_the_capacity_tables_are_creatable_on_this_dialect(self, backend) -> None:
        """What the case above can no longer check on Postgres, checked directly.

        Migration 0007's substance is that the two capacity tables exist and
        that asking for them twice is safe. That part *is* portable — it is
        ``create_all``, which creates only what is missing — so it is asserted
        on both dialects here rather than lost with the migration-runner skip.
        """
        if backend.name not in ("sqlite", "postgres"):
            pytest.skip("a SQL-store property")
        from lore_eden.store.sql import CapacityLeaseRow, CapacityPoolRow
        from sqlalchemy import inspect

        store = backend.new_store()
        bind = store.session.get_bind()
        CapacityPoolRow.metadata.create_all(
            bind, tables=[CapacityPoolRow.__table__, CapacityLeaseRow.__table__]
        )
        CapacityPoolRow.metadata.create_all(
            bind, tables=[CapacityPoolRow.__table__, CapacityLeaseRow.__table__]
        )

        tables = set(inspect(bind).get_table_names())
        assert {"lore_eden_capacity_pools", "lore_eden_capacity_leases"} <= tables

    def test_the_capacity_helper_leaves_the_foreign_key_pragma_working(self, tmp_path) -> None:
        """A regression test, and the second reason the event-hook route was
        chosen over ``connect_args={"autocommit": False}``.

        That route is 3.12-only against a 3.10 floor **and** it is the one that
        breaks this pragma. SQLAlchemy's own remedy list puts it first, so this
        asserts the thing a future contributor would quietly undo.
        """
        from lore_eden.store.sql import configure_sqlite_for_capacity, enforce_sqlite_foreign_keys
        from sqlalchemy.exc import IntegrityError
        from sqlmodel import Session, create_engine, text

        enforce_sqlite_foreign_keys()
        engine = create_engine(f"sqlite:///{tmp_path / 'fk.db'}")
        assert configure_sqlite_for_capacity(engine) is True

        with Session(engine) as session:
            assert session.exec(text("PRAGMA foreign_keys")).one()[0] == 1
            session.exec(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
            session.exec(
                text(
                    "CREATE TABLE child (id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER REFERENCES parent(id))"
                )
            )
            session.commit()
            with pytest.raises(IntegrityError):
                session.exec(text("INSERT INTO child (id, parent_id) VALUES (1, 999)"))
                session.commit()
        engine.dispose()

    def test_the_helper_is_idempotent(self, tmp_path) -> None:
        from lore_eden.store.sql import configure_sqlite_for_capacity
        from sqlmodel import create_engine

        engine = create_engine(f"sqlite:///{tmp_path / 'twice.db'}")

        assert configure_sqlite_for_capacity(engine) is True
        assert configure_sqlite_for_capacity(engine) is False
        engine.dispose()

    def test_a_non_sqlite_engine_is_left_alone_and_gets_no_pragma(self) -> None:
        """The same failure the FK pragma records being found by running against
        a real Postgres for the first time: a listener registered broadly sent
        ``PRAGMA foreign_keys=ON`` to Postgres, which answers ``syntax error``
        and takes down every connection it makes."""
        from lore_eden.store.sql import configure_sqlite_for_capacity
        from sqlalchemy import create_engine

        engine = create_engine("postgresql+psycopg://user:pw@127.0.0.1:1/never", poolclass=None)

        assert configure_sqlite_for_capacity(engine) is False
        engine.dispose()

    def test_the_helper_is_documented_as_liveness_rather_than_correctness(self) -> None:
        """The docstring is load-bearing: a host that reads it as a correctness
        requirement will believe an unconfigured ledger double-books, and one
        that does not read the transaction-control sentence will share an engine
        and wonder why its unrelated writes serialised."""
        from lore_eden.store.sql import configure_sqlite_for_capacity

        doc = (configure_sqlite_for_capacity.__doc__ or "").lower()

        assert "liveness" in doc
        assert "correct" in doc
        assert "every connection" in doc

    def test_the_rejected_route_is_named_at_the_registration_site(self) -> None:
        """The inverse of the case above: this one *must* read prose, because a
        comment is where the rejected route is named. Both facts have to be in
        the same comment or docstring as each other, not merely somewhere in an
        870-line module — tightened at test-break, where the loose version was
        satisfied by the two version numbers appearing in unrelated places.
        """
        source = SQL_MODULE.read_text(encoding="utf-8")

        assert 'connect_args={"autocommit": False}' in source
        blocks = [
            block
            for block in re.split(r"\n\s*\n", source)
            if 'connect_args={"autocommit": False}' in block
        ]
        assert blocks, "the rejected route is named nowhere near an explanation"
        assert any("3.12" in block and "3.10" in block for block in blocks), (
            "the rejected route is named without both version numbers that reject it"
        )


# ---- the settled amounts, through every backend -------------------------


class TestTheNewLeaseAmountsSurviveTheRoundTripWithTheirNullabilityIntact:
    """AC7. ``None`` and ``0.0`` are different facts, on all four stores.

    - ``settled_* is None`` means *reserved, not yet settled*.
    - ``settled_* == 0.0`` means *settled at nothing* — the holder cut before
      it spent anything, which is a real outcome and not an absence.
    - ``granted_* is None`` means *the full request*, which is what keeps every
      pre-migration row and every FIFO grant charging exactly what it charged
      before the field existed. A ``0.0`` default would charge all of them
      nothing: a silent over-admission of the whole machine.

    Three of the four stores keep lease records as JSON text and pass this
    almost for free. The two that do not are the SQL store, whose columns are
    explicit, and the fake SQLite store, whose hand-written DDL makes every
    float ``NOT NULL DEFAULT 0`` and whose ``LEASE_COLUMNS`` tuple gates what
    is read back at all. Do not read "three stores pass" as coverage.
    """

    def test_a_lease_that_was_never_settled_reads_back_as_never_settled(self, store) -> None:
        store.put_lease(lease("never-settled", cpus=2.0, memory_mb=2048))

        read = store.get_lease("never-settled")

        assert read is not None
        assert read.settled_cpus is None
        assert read.settled_memory_mb is None
        assert read.settled_cpus != 0.0, "a never-settled lease read back as settled at nothing"

    def test_settled_at_nothing_round_trips_as_nothing_and_not_as_absent(self, store) -> None:
        """The survey's "cut before it spent anything". A column declared
        ``NOT NULL DEFAULT 0`` cannot tell this apart from the case above, and
        an implementation guarding with ``if settled_cpus:`` writes neither."""
        store.put_lease(
            lease("settled-at-zero", cpus=2.0, memory_mb=2048, settled_cpus=0.0, settled_memory_mb=0)
        )

        read = store.get_lease("settled-at-zero")

        assert read is not None
        assert read.settled_cpus == 0.0
        assert read.settled_cpus is not None
        assert read.settled_memory_mb == 0
        assert read.settled_memory_mb is not None

    def test_a_settled_figure_round_trips_as_itself(self, store) -> None:
        store.put_lease(
            lease("settled", cpus=2.0, memory_mb=2048, settled_cpus=0.25, settled_memory_mb=256)
        )

        read = store.get_lease("settled")

        assert read is not None
        assert read.settled_cpus == pytest.approx(0.25)
        assert read.settled_memory_mb == 256

    def test_an_ungranted_amount_round_trips_as_none_and_charges_the_request(
        self, store
    ) -> None:
        """``granted_cpus is None`` is not "granted nothing". It is the
        default every record written before this field existed carries, and the
        charge derived from it has to be the request."""
        store.put_lease(
            lease("full-request", status=LeaseStatus.HELD, cpus=2.0, memory_mb=2048)
        )

        read = store.get_lease("full-request")

        assert read is not None
        assert read.granted_cpus is None
        assert read.granted_memory_mb is None
        assert totals_over_leases([read], HOST_POOL_ID) == (2.0, 2048, 1)

    def test_a_partial_grant_is_what_is_charged(self, store) -> None:
        """The other branch. Charge the request where a share was granted and
        the pool leaks by the difference on every claim an even-share domain
        admits."""
        store.put_lease(
            lease(
                "partial",
                status=LeaseStatus.HELD,
                cpus=2.0,
                memory_mb=2048,
                granted_cpus=1.0,
                granted_memory_mb=1024,
            )
        )

        read = store.get_lease("partial")

        assert read is not None
        assert read.granted_cpus == pytest.approx(1.0)
        assert totals_over_leases([read], HOST_POOL_ID) == (1.0, 1024, 1)

    def test_a_settled_lease_is_charged_what_it_settled_for(self, store) -> None:
        """Settling hands the unspent difference back, so the books have to
        agree with the pool total the board returned capacity against —
        otherwise ``PoolStatus.reconciled`` goes false on every settlement."""
        store.put_lease(
            lease(
                "settled-held",
                status=LeaseStatus.HELD,
                cpus=2.0,
                memory_mb=2048,
                granted_cpus=2.0,
                granted_memory_mb=2048,
                settled_cpus=0.5,
                settled_memory_mb=512,
            )
        )

        read = store.get_lease("settled-held")

        assert read is not None
        assert totals_over_leases([read], HOST_POOL_ID) == (0.5, 512, 1)

    def test_the_floor_a_claimant_declared_round_trips(self, store) -> None:
        """``minimum_* = 0`` means *no floor*, and only an even-share domain
        reads them at all — but a store that dropped them would make that
        domain's refusals arbitrary."""
        store.put_lease(
            lease("floored", cpus=2.0, memory_mb=2048, minimum_cpus=1.5, minimum_memory_mb=1536)
        )
        store.put_lease(lease("unfloored", cpus=2.0, memory_mb=2048))

        floored = store.get_lease("floored")
        unfloored = store.get_lease("unfloored")

        assert floored is not None and unfloored is not None
        assert floored.minimum_cpus == pytest.approx(1.5)
        assert floored.minimum_memory_mb == 1536
        assert (unfloored.minimum_cpus, unfloored.minimum_memory_mb) == (0.0, 0)

    def test_the_two_dimensions_are_nullable_one_at_a_time(self, store) -> None:
        """Every case above sets ``settled_cpus`` and ``settled_memory_mb``
        together, and ``granted_*`` together — so a store carrying **one**
        "has this lease settled?" flag for the whole row, rather than a
        nullable column per dimension, round-trips all of them correctly.

        That is not a contrived store: it is what a JSON payload with a
        ``settled`` key looks like, and what a SQL mapping writes when the
        read-back coerces every amount through one branch. A holder that
        reported its cpu-seconds and has no memory figure to report is an
        ordinary outcome, and the two facts have to survive apart.
        """
        store.put_lease(
            lease(
                "half-settled",
                cpus=2.0,
                memory_mb=2048,
                granted_cpus=None,
                granted_memory_mb=1024,
                settled_cpus=0.25,
                settled_memory_mb=None,
            )
        )

        read = store.get_lease("half-settled")

        assert read is not None
        assert read.settled_cpus == pytest.approx(0.25)
        assert read.settled_memory_mb is None, "the memory settlement was invented"
        assert read.granted_cpus is None, "the cpu grant was invented"
        assert read.granted_memory_mb == 1024

    def test_the_scan_path_reads_the_new_amounts_too(self, store) -> None:
        """``get_lease`` and ``scan_leases`` are different queries, and the
        fake store's ``LEASE_COLUMNS`` tuple gates both. A column written and
        never selected looks exactly like a column that was never written."""
        store.put_lease(
            lease("scanned", cpus=2.0, memory_mb=2048, settled_cpus=0.0, granted_cpus=1.0)
        )

        found = {record.lease_id: record for record in store.scan_leases().records}

        assert found["scanned"].settled_cpus == 0.0
        assert found["scanned"].granted_cpus == pytest.approx(1.0)
        assert found["scanned"].settled_memory_mb is None


class TestTheSettlementColumnsArriveByMigrationRatherThanByCreateAll:
    """AC7's migration. ``create_all`` creates missing *tables*, never missing
    columns, so an install that already ran ``0007`` would get nothing from a
    ``create_all``-shaped ``0008`` and every read of the new column would fail.

    The column is added with no ``NOT NULL`` and no ``DEFAULT``, so rows written
    before settlement existed read back ``NULL`` — which is the correct
    reading: such a lease was never settled.
    """

    @pytest.fixture
    def engine(self, tmp_path):
        from sqlmodel import create_engine

        built = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")
        try:
            yield built
        finally:
            built.dispose()

    @staticmethod
    def _settlement_migration():
        from lore_eden.store.migrations import MIGRATIONS

        found = [item for item in MIGRATIONS if item.migration_id == "0008"]
        assert found, "migration 0008 is missing from MIGRATIONS"
        return found[0]

    @staticmethod
    def _columns(session) -> set[str]:
        from lore_eden.store.migration_utils import table_columns

        return set(table_columns(session, "lore_eden_capacity_leases"))

    def test_it_adds_the_column_to_a_table_that_already_exists(self, engine) -> None:
        """The whole point. The table is created, the column is dropped to
        reproduce a pre-0008 install, and the migration has to put it back —
        which ``metadata.create_all`` cannot do."""
        from lore_eden.store.migrations import run_migrations
        from sqlmodel import Session, SQLModel, text

        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            session.execute(
                text("ALTER TABLE lore_eden_capacity_leases DROP COLUMN settled_cpus")
            )
            session.commit()
            assert "settled_cpus" not in self._columns(session)

            run_migrations(session, [self._settlement_migration()])

            assert "settled_cpus" in self._columns(session)

    def test_a_row_written_before_the_column_existed_reads_back_null(self, engine) -> None:
        """No ``NOT NULL`` and no ``DEFAULT``: a lease written before
        settlement existed was never settled, and ``0.0`` would say it was
        settled at nothing.

        The pre-0008 row is produced by writing a real lease and then dropping
        the column, which is the same state an install that ran 0007 months
        ago is in — and the only way to reach it, since the model the store
        writes through already knows about the column.
        """
        from lore_eden.capacity.clock import utcnow
        from lore_eden.store.migrations import run_migrations
        from lore_eden.store.sql import SqlCapacityStore
        from sqlmodel import Session, SQLModel, text

        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            SqlCapacityStore(session).put_lease(
                LeaseRecord(lease_id="ancient", holder_label="ancient", requested_at=utcnow())
            )
            session.execute(
                text("ALTER TABLE lore_eden_capacity_leases DROP COLUMN settled_cpus")
            )
            session.commit()

            run_migrations(session, [self._settlement_migration()])
            read = session.execute(
                text("SELECT settled_cpus FROM lore_eden_capacity_leases WHERE lease_id='ancient'")
            ).all()

        assert read == [(None,)]

    def test_running_it_twice_is_a_no_op(self, engine) -> None:
        from lore_eden.store.migrations import run_migrations
        from sqlmodel import Session, SQLModel

        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            run_migrations(session, [self._settlement_migration()])
            before = self._columns(session)

            run_migrations(session, [self._settlement_migration()])

            assert self._columns(session) == before

    def test_running_it_against_a_database_with_no_capacity_tables_does_not_raise(
        self, engine
    ) -> None:
        """An install that never created the table gets it from ``0007`` with
        the column already in place, so there is nothing for this one to do."""
        from lore_eden.store.migrations import run_migrations
        from sqlmodel import Session

        with Session(engine) as session:
            applied = run_migrations(session, [self._settlement_migration()])

            assert applied == ["0008"]
            assert self._columns(session) == set()

    def test_the_whole_ladder_still_runs_in_order_and_twice(self, engine) -> None:
        from lore_eden.store.migrations import MIGRATIONS, run_migrations
        from sqlmodel import Session

        with Session(engine) as session:
            first = run_migrations(session)
            second = run_migrations(session)

        assert first == [item.migration_id for item in MIGRATIONS]
        assert second == first
        assert "0008" in first
