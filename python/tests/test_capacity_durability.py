"""A record is written whole, and freshness comes from inside it.

R9, in four parts, each of which is a bug this ledger would otherwise have:

(a) a writer killed mid-write must leave the **prior** record, not a mix of two;
(b) a record that is genuinely corrupt must be *reported*, never silently
    replaced by the prior value — because the prior value is gone, and
    "no such lease" makes the board grant the same capacity twice;
(c) nothing may judge freshness from a file's mtime, which a backup, a copy or
    a ``touch`` moves;
(d) a clock that steps backwards counts as no time elapsed, never as a negative
    interval.

(a) needs a real ``fork`` and ``SIGKILL``. It is not softened into "mock the
write to raise", which would test the mock. It is guarded with a POSIX skip
instead.

**No ``fsync``, and that is stated rather than implied.** ``os.replace`` is a
POSIX rename guarantee covering **process death**, which is what this asks for.
It does not cover **power loss** without fsyncing the file and its directory,
and the prior art in ``instances/registry.py`` does not fsync either.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from lore_eden.capacity import (
    HOST_POOL_ID,
    LEASE_GLOB,
    CapacityBoard,
    CapacitySettings,
    Claim,
    ClaimOutcome,
    FileCapacityStore,
    LeaseRecord,
    LeaseStatus,
    LedgerUnavailable,
    StatusChange,
    UnreadableLease,
    UnusableLedgerPolicy,
    elapsed,
)

REPO = Path(__file__).resolve().parents[2]
CAPACITY_PACKAGE = REPO / "python" / "lore_eden" / "capacity"

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)

#: Big enough that a single write is not atomic at the filesystem level, so
#: being killed inside one is reachable rather than theoretical. The source
#: pattern was measured green at this size.
BIG = 5 * 1024 * 1024

posix_only = pytest.mark.skipif(os.name != "posix", reason="needs fork and SIGKILL")

#: A child that writes the same lease over and over with a large payload, then
#: is killed from outside. Run as a child rather than in-process because a
#: SIGKILL cannot be caught, which is the whole point.
CHILD = """
import sys, time
from datetime import datetime, timezone
from pathlib import Path
from lore_eden.capacity import FileCapacityStore, LeaseRecord

root, lease_id, size = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
store = FileCapacityStore(root)
while True:
    store.put_lease(
        LeaseRecord(
            lease_id=lease_id,
            pool_ids=["host"],
            holder_label="rewriter",
            requested_at=datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc),
            note="y" * size,
        )
    )
"""


def a_lease(lease_id: str = "lease-1", **kwargs) -> LeaseRecord:
    kwargs.setdefault("holder_label", "a suite")
    return LeaseRecord(
        lease_id=lease_id, pool_ids=[HOST_POOL_ID], requested_at=NOON, **kwargs
    )


class StoppedClock:
    def __init__(self, at: datetime = NOON) -> None:
        self.now = at

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def store(tmp_path) -> FileCapacityStore:
    return FileCapacityStore(tmp_path / "ledger")


# ---- (a) killed mid-write ------------------------------------------------


class TestAKilledWriterLeavesAReadableRecord:
    def test_the_temp_file_name_is_not_matched_by_the_scan_glob(self, store) -> None:
        """Asserted independently of the "no residue" case below, because that
        case passes trivially if the glob is wrong in both the store and the
        test. Both halves of the pairing are checked here.

        A store naming its temp ``*.tmp.json``, or globbing ``*``, reads a
        half-written file as a lease — which is the failure, not a tidiness
        issue.
        """
        temp = store.temp_path("lease-1")

        assert re.search(r"\.json\.\d+\.tmp$", temp.name), temp.name
        assert temp.name.endswith(f".json.{os.getpid()}.tmp")
        assert fnmatch.fnmatch(temp.name, LEASE_GLOB) is False
        assert fnmatch.fnmatch(store.lease_path("lease-1").name, LEASE_GLOB) is True

    def test_the_temp_name_carries_the_writers_pid(self, store) -> None:
        """So two processes writing the same record do not land on one temp
        file and splice their payloads together."""
        assert str(os.getpid()) in store.temp_path("lease-1").name

    def test_the_writer_writes_through_the_temp_path_it_declares(self, store, monkeypatch) -> None:
        """The pairing, checked on the path the store actually takes.

        The two cases above assert the *declared* ``temp_path`` and the absence
        of residue, and a store can satisfy both while its writer uses a
        different name — a mutation that renamed only the writer's temp file to
        ``*.tmp.<pid>.json`` passed them both. So the rename is observed: the
        syscall is wrapped to record what it was handed, nothing is faked, and
        the real write runs.
        """
        from lore_eden.capacity import file_store as module

        seen: list[tuple[Path, Path]] = []
        real = module.os.replace

        def recording(src, dst):
            seen.append((Path(src), Path(dst)))
            return real(src, dst)

        monkeypatch.setattr(module.os, "replace", recording)
        store.put_lease(a_lease())

        renames = [pair for pair in seen if pair[1] == store.lease_path("lease-1")]
        assert renames, f"the record was not written through a rename: {seen}"
        source, destination = renames[-1]
        assert source == store.temp_path("lease-1")
        assert fnmatch.fnmatch(source.name, LEASE_GLOB) is False, (
            f"a half-written file named {source.name} is picked up as a lease"
        )
        assert destination.name == "lease-1.json"

    def test_a_write_that_dies_before_the_rename_leaves_the_prior_record(
        self, store, monkeypatch
    ) -> None:
        """Process death at the one instant that matters, reached without a
        signal so it is deterministic.

        Not a softening of the SIGKILL case below — that one stays, because it
        is the only thing that proves the pattern against a real kill. This one
        pins the *consequence*: the prior record is intact, the leftover is
        invisible to the scan, and the reader never sees a blend.
        """
        from lore_eden.capacity import file_store as module

        store.put_lease(a_lease(holder_label="the original"))
        monkeypatch.setattr(module.os, "replace", lambda src, dst: None)

        store.put_lease(a_lease(holder_label="the replacement", note="z" * 4096))

        monkeypatch.undo()
        assert store.get_lease("lease-1").holder_label == "the original"
        assert sorted(path.name for path in store.leases_dir.glob(LEASE_GLOB)) == ["lease-1.json"]
        assert store.scan_leases().unreadable == ()
        leftovers = [path for path in store.leases_dir.iterdir() if path.name.endswith(".tmp")]
        assert leftovers, "nothing was written before the rename, so nothing was proved"

    @posix_only
    def test_the_next_read_sees_the_prior_record_rather_than_a_blend(self, store, tmp_path) -> None:
        store.put_lease(a_lease(note="x" * BIG, holder_label="the original"))
        before = store.get_lease("lease-1")

        child = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(store.root), "lease-1", str(BIG)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            # Long enough to be inside a write of a 5 MB payload. The assertion
            # holds whether or not the kill landed mid-write — the reader must
            # see one whole record either way — and the residue case below is
            # what catches a half-written file being picked up.
            time.sleep(0.15)
            child.kill()
        finally:
            child.wait(timeout=30)

        assert child.returncode != 0, "the child exited on its own; it was meant to be killed"
        after = store.get_lease("lease-1")

        assert after is not None
        assert after.holder_label in (before.holder_label, "rewriter")
        assert len(after.note) == BIG, "a blended record: the payload is not one whole write"

    @posix_only
    def test_no_residue_is_picked_up_as_a_lease(self, store) -> None:
        store.put_lease(a_lease(note="x" * BIG))

        child = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(store.root), "lease-1", str(BIG)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.15)
        child.kill()
        child.wait(timeout=30)

        scanned = sorted(path.name for path in store.leases_dir.glob(LEASE_GLOB))

        assert scanned == ["lease-1.json"]
        assert store.scan_leases().unreadable == ()
        assert len(store.scan_leases().records) == 1


# ---- (b) a corrupt record ------------------------------------------------


class TestACorruptRecordIsReportedRatherThanReplaced:
    def test_truncated_json_renamed_into_place_reads_as_unreadable(self, store) -> None:
        store.put_lease(a_lease(holder_label="the original"))
        whole = store.lease_path("lease-1").read_text(encoding="utf-8")
        temp = store.temp_path("lease-1")
        temp.write_text(whole[: len(whole) // 2], encoding="utf-8")
        os.replace(temp, store.lease_path("lease-1"))

        with pytest.raises(LedgerUnavailable) as caught:
            store.get_lease("lease-1")

        assert isinstance(caught.value.unreadable, UnreadableLease)
        assert caught.value.unreadable.path.endswith("lease-1.json")

    def test_it_does_not_return_the_prior_value(self, store) -> None:
        """The prior value is genuinely gone. That is why detection has to be a
        value in the read API rather than an exception a caller can swallow into
        a default — a default here is a second grant of the same capacity."""
        store.put_lease(a_lease(holder_label="the original"))
        store.lease_path("lease-1").write_text("{not json", encoding="utf-8")

        with pytest.raises(LedgerUnavailable):
            store.get_lease("lease-1")

        assert store.scan_leases().records == ()
        assert len(store.scan_leases().unreadable) == 1

    def test_the_scan_keeps_the_good_records_beside_the_bad_one(self, store) -> None:
        store.put_lease(a_lease("lease-good"))
        store.put_lease(a_lease("lease-bad"))
        store.lease_path("lease-bad").write_text("{", encoding="utf-8")

        scan = store.scan_leases()

        assert [record.lease_id for record in scan.records] == ["lease-good"]
        assert len(scan.unreadable) == 1

    def test_the_write_path_states_which_failure_it_covers(self) -> None:
        """A later reader must not assume the stronger guarantee. ``os.replace``
        covers process death; power loss needs an fsync of the file *and* its
        directory, and there is none here."""
        from lore_eden.capacity import file_store

        doc = _prose((file_store.__doc__ or "") + (FileCapacityStore.__doc__ or ""))

        # Whitespace-normalised: read as raw text this failed on a docstring
        # that says exactly the right thing with a line break inside the
        # phrase, which is a formatting assertion dressed as a contract one.
        assert "process death" in doc
        assert "power loss" in doc
        assert "fsync" in doc
        # And the two must be distinguished from each other rather than both
        # merely mentioned, which a docstring claiming power loss *is* covered
        # would also satisfy.
        assert re.search(r"power loss[^.]{0,200}(not|никогда|no[t]? cover)", doc) or re.search(
            r"(not|does not|without)[^.]{0,200}power loss", doc
        ), f"the docstring mentions power loss without saying it is uncovered: {doc!r}"

    def test_nothing_in_the_package_calls_fsync(self) -> None:
        """Named so that adding one is a deliberate change with a docstring
        update, rather than a quiet strengthening of a documented contract."""
        for path in sorted(CAPACITY_PACKAGE.rglob("*.py")):
            assert "fsync" not in _code(path), path


# ---- (c) mtime is not a clock -------------------------------------------


class TestFreshnessComesFromInsideTheRecord:
    def test_moving_a_records_mtime_does_not_move_its_expiry(self, store) -> None:
        """A backup, a ``cp -p``, a container image build and a ``touch`` all
        move an mtime. None of them renews a lease."""
        clock = StoppedClock()
        board = CapacityBoard(
            store,
            settings=CapacitySettings(ceiling_cpus=4.0, ceiling_memory_mb=4096, max_leases=4),
            clock=clock,
        )
        board.refresh_ceiling(HOST_POOL_ID)
        granted = board.reserve(
            Claim(
                holder_label="holder",
                on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                cpus=1.0,
                memory_mb=1024,
                ttl_seconds=600,
            )
        )
        path = store.lease_path(granted.lease_id)
        before = store.get_lease(granted.lease_id).expires_at

        hour_later = path.stat().st_mtime + 3600
        os.utime(path, (hour_later, hour_later))

        assert store.get_lease(granted.lease_id).expires_at == before
        clock.now = NOON + timedelta(seconds=599)
        assert board.reclaim_expired().reclaimed == ()
        clock.now = NOON + timedelta(seconds=601)
        assert len(board.reclaim_expired().reclaimed) == 1

    def test_nothing_in_the_package_reads_a_modification_time(self) -> None:
        """The only thing standing between this requirement and a future
        convenience. ``if path.stat().st_mtime < cutoff`` is a natural thing to
        write and silently reintroduces the defect."""
        offenders = []
        for path in sorted(CAPACITY_PACKAGE.rglob("*.py")):
            source = _code(path)
            for spelling in ("st_mtime", "getmtime", "st_ctime", "st_atime"):
                if spelling in source:
                    offenders.append(f"{path.name}: {spelling}")

        assert offenders == []

    def test_the_record_version_is_bumped_on_every_write(self, store) -> None:
        """What tells two successive reads apart with no clock at all, which is
        why the compare-and-set compares it rather than a timestamp."""
        first = store.put_lease(a_lease())
        assert first.record_version == 1

        store.claim_lease_status(
            "lease-1",
            expected_status=LeaseStatus.WAITING,
            expected_record_version=1,
            change=StatusChange(last_renewed_at=NOON),
        )
        store.claim_lease_status(
            "lease-1",
            expected_status=LeaseStatus.WAITING,
            expected_record_version=2,
            change=StatusChange(last_renewed_at=NOON),
        )

        assert store.get_lease("lease-1").record_version == 3

    def test_the_compare_and_set_is_what_the_version_guards(self, store) -> None:
        store.put_lease(a_lease())
        store.claim_lease_status(
            "lease-1",
            expected_status=LeaseStatus.WAITING,
            expected_record_version=1,
            change=StatusChange(last_renewed_at=NOON),
        )

        assert (
            store.claim_lease_status(
                "lease-1",
                expected_status=LeaseStatus.WAITING,
                expected_record_version=1,
                change=StatusChange(to_status=LeaseStatus.HELD),
            )
            is False
        )


# ---- (d) a backwards clock ----------------------------------------------


class TestABackwardsClockIsNoTimeElapsed:
    def test_the_interval_clamps_at_zero(self) -> None:
        assert elapsed(NOON, NOON - timedelta(hours=1)) == timedelta(0)
        assert elapsed(NOON, NOON + timedelta(hours=1)) == timedelta(hours=1)

    def test_a_backwards_step_promotes_no_waiter_whose_turn_has_not_come(self, store) -> None:
        """Without the clamp, an NTP correction backwards makes every lease look
        expired at once and every waiter believe its turn has come — a fair
        queue turned into a stampede, which is the one arithmetic error here
        that is catastrophic rather than merely wrong."""
        clock = StoppedClock()
        board = CapacityBoard(
            store,
            settings=CapacitySettings(ceiling_cpus=1.0, ceiling_memory_mb=1024, max_leases=1),
            clock=clock,
        )
        board.refresh_ceiling(HOST_POOL_ID)

        def claim(label: str) -> Claim:
            return Claim(
                holder_label=label,
                on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                cpus=1.0,
                memory_mb=1024,
                ttl_seconds=600,
            )

        holder = board.reserve(claim("holder"))
        first = board.reserve(claim("first-in-line"))
        second = board.reserve(claim("second-in-line"))
        assert holder.granted
        assert (first.outcome, second.outcome) == (ClaimOutcome.QUEUED, ClaimOutcome.QUEUED)

        clock.now = NOON - timedelta(hours=1)

        assert board.reclaim_expired().reclaimed == ()
        assert board.drain() == ()
        waiting = [lease.holder_label for lease in board.status().waiting]
        assert waiting == ["first-in-line", "second-in-line"]
        assert [lease.holder_label for lease in board.status().held] == ["holder"]

        # And once the holder really does expire, the turn that had come is the
        # only one taken.
        clock.now = NOON + timedelta(seconds=601)
        promoted = board.reclaim_expired().promoted

        assert promoted == [
            lease.lease_id for lease in board.status().held
        ] or promoted == (first.lease_id,)
        assert [lease.holder_label for lease in board.status().held] == ["first-in-line"]


def _prose(text: str) -> str:
    """Lowercased, with every run of whitespace collapsed to one space.

    So a two-word phrase that a line wrap split is still found, and the
    assertion is about what the docstring says rather than about how it is
    filled.
    """
    return re.sub(r"\s+", " ", text).lower()


def _code(path: Path) -> str:
    """The file with its docstrings and comments dropped.

    Every scan in this module reads code rather than prose, so a module may
    explain the rule it obeys — ``st_mtime``, ``fsync`` — in the docstring that
    says why, without tripping the assertion that it does not use it.
    """
    import ast
    import io
    import tokenize

    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                docstrings.add(doc)
    kept: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            continue
        if token.type == tokenize.STRING and _literal(token.string) in docstrings:
            continue
        kept.append(token.string)
    return "\n".join(kept)


def _literal(text: str) -> object:
    import ast

    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):  # pragma: no cover - an f-string or similar
        return None


FOUR_SLOTS = CapacitySettings(ceiling_cpus=4.0, ceiling_memory_mb=4096, max_leases=4)


class TestADirectoryThatCannotBeListedIsNotAnIdleMachine:
    """R8a's rule one layer below the board: a store must *say* it is unusable.

    Found by driving the real surface rather than by reading. ``Path.glob``
    answers a directory it cannot read with an empty iterator and no error, so
    a ``FileCapacityStore`` whose volume went away returned a scan of zero
    records — which is exactly what an idle machine returns. ``status()``
    reported ``unusable=False`` and a healthy empty board, and ``reserve()``
    went on to grant capacity that the records it could not read were already
    holding. The board's ``LedgerUnavailable`` arm never fired, because
    nothing raised.

    The distinction R8a draws is the one asserted here: a directory that could
    not be *listed* is the board being gone, while a single record that could
    not be *read* is a repairable fact about a board that answered.
    """

    @pytest.fixture
    def ledger(self, tmp_path: Path) -> FileCapacityStore:
        store = FileCapacityStore(tmp_path / "ledger")
        board = CapacityBoard(store, settings=FOUR_SLOTS, ledger_name="the host board")
        board.refresh_ceiling(HOST_POOL_ID)
        board.reserve(
            Claim(
                holder_label="already holding",
                on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                cpus=1.0,
                memory_mb=512,
            )
        )
        return store

    @staticmethod
    def _unreadable(path: Path) -> None:
        os.chmod(path, 0o000)
        if os.access(path, os.R_OK):  # pragma: no cover - running as root
            pytest.skip("this user can read a mode-000 directory")

    def test_an_unlistable_directory_raises_rather_than_scanning_empty(self, ledger) -> None:
        self._unreadable(ledger.leases_dir)
        try:
            with pytest.raises(LedgerUnavailable) as caught:
                ledger.scan_leases()
        finally:
            os.chmod(ledger.leases_dir, 0o755)

        assert caught.value.unreadable is not None
        assert str(ledger.leases_dir) in caught.value.unreadable.path

    def test_the_board_calls_it_unusable_instead_of_idle(self, ledger) -> None:
        board = CapacityBoard(ledger, settings=FOUR_SLOTS, ledger_name="the host board")
        self._unreadable(ledger.leases_dir)
        try:
            answer = board.status()
        finally:
            os.chmod(ledger.leases_dir, 0o755)

        assert answer.unusable is True, "a ledger that could not be read reported as idle"
        assert answer.ledger_name == "the host board"
        assert (answer.held, answer.waiting) == ((), ())

    def test_a_refusing_claim_is_refused_rather_than_granted(self, ledger) -> None:
        """The consequence, and the reason this is a defect and not a polish
        item: the grant went through over a board whose held records could not
        be read, which is the double-booking the package exists to refuse."""
        board = CapacityBoard(ledger, settings=FOUR_SLOTS, ledger_name="the host board")
        self._unreadable(ledger.leases_dir)
        try:
            answer = board.reserve(
                Claim(
                    holder_label="second",
                    on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
                    cpus=1.0,
                    memory_mb=512,
                )
            )
        finally:
            os.chmod(ledger.leases_dir, 0o755)

        assert answer.outcome is ClaimOutcome.LEDGER_UNREACHABLE
        assert answer.may_start is False

    def test_a_proceeding_claim_still_proceeds_unmetered(self, ledger) -> None:
        """The other direction of AC8, so the fix cannot be met by failing
        every claim over a damaged ledger."""
        board = CapacityBoard(ledger, settings=FOUR_SLOTS, ledger_name="the host board")
        self._unreadable(ledger.leases_dir)
        try:
            answer = board.reserve(
                Claim(
                    holder_label="second",
                    on_unusable_ledger=UnusableLedgerPolicy.PROCEED_UNMETERED,
                    cpus=1.0,
                    memory_mb=512,
                )
            )
        finally:
            os.chmod(ledger.leases_dir, 0o755)

        assert answer.outcome is ClaimOutcome.UNMETERED
        assert (answer.may_start, answer.metered) == (True, False)

    def test_one_unreadable_record_is_still_a_readable_board(self, ledger) -> None:
        """The line held from the other side. A board that *was* listed
        reports the bad record and stays usable — collapsing the two would
        lose what ``UnreadableLease`` is for."""
        board = CapacityBoard(ledger, settings=FOUR_SLOTS, ledger_name="the host board")
        bad = ledger.leases_dir / "wrecked.json"
        bad.write_text("{", encoding="utf-8")
        os.chmod(bad, 0o000)
        try:
            answer = board.status()
        finally:
            os.chmod(bad, 0o644)

        assert answer.unusable is False
        assert [item.path for item in answer.unreadable] == [str(bad)]
        assert len(answer.held) == 1
