"""The claim: one conformance suite over both stores, the resume path, and the
attempt counter that stops a crash-loop.

AC29, AC32, AC33, AC34 and AC36. Two store implementations under **one** suite,
the way `test_capacity_store_conformance.py` and
`test_work_item_store_conformance.py` do it: a second suite is a second place for
the contract to be half-written, and the file store is the one that has to hold
across processes.

The shape is `supervision/protocols.py`'s, copied rather than redesigned — the
conditional statement **is** the protocol. There is no `load`/`save` pair, no
`atomic()` context manager and no method handing back a mutable record, because
each re-opens the window between "check the owner" and "take the record" that the
interface exists to close. `capacity/protocols.py`'s docstring records the
measurement that settled it: 70 of 80 increments lost to read-then-write, against
80 of 80 as one guarded update.

Two things here are easy to get backwards, and both are the whole point:

- **The attempt counter is incremented *before* the resume.** Incrementing after
  it means a backend evicted *inside* its resume never spends an attempt — and
  the counter that exists to stop a crash-loop becomes the thing that permits
  one. The killed-mid-resume proof is in `test_execution_durability.py`, which is
  where the real `SIGKILL` lives.
- **It is reset only by a terminal.** Reset on anything else and a turn that
  keeps nearly-finishing spends attempts for ever.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from lore_eden.execution.claim_stores import FileTurnClaimStore, InMemoryTurnClaimStore
from lore_eden.execution.claims import MAX_RESUME_ATTEMPTS
from lore_eden.execution.records import ClaimOutcome, TurnClaim
from source_literals import called_names, parse_module

NOON = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)

PACKAGE = Path(__file__).resolve().parents[1] / "lore_eden" / "execution"

#: The calls the documented limit is about. `os.sync` is process-wide and says
#: nothing about this store's write; `O_SYNC` and `O_DSYNC` are open flags and
#: not calls at all, so neither is here.
DURABILITY_CALLS = frozenset({"fsync", "fdatasync"})

#: D9. The number, asserted here so a literal at a call site cannot satisfy
#: AC36 — the constant is the thing the criterion names.
EXPECTED_CAP = 10


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path) -> Iterator[object]:
    if request.param == "memory":
        yield InMemoryTurnClaimStore()
        return
    yield FileTurnClaimStore(tmp_path / "claims")


def durability_calls_in(tree: ast.Module) -> list[str]:
    """The calls in ``tree`` that would make a module an offender.

    One rule, read by the assertion and by its controls alike: a control that
    restates the rule in its own words stops testing the rule the assertion
    uses the moment one of the two is edited.
    """
    return [
        name for name in called_names(tree) if name.rsplit(".", 1)[-1] in DURABILITY_CALLS
    ]


def a_claim(turn_id: str = "turn-1", owner: str = "owner-a", **overrides) -> TurnClaim:
    fields = {
        "turn_id": turn_id,
        "backend_id": "local",
        "owner_token": owner,
        "claimed_at": NOON,
        **overrides,
    }
    return TurnClaim(**fields)


# --------------------------------------------------------------------------- #
# AC29 - what a claim is, and what taking one answers
# --------------------------------------------------------------------------- #


class TestTakingAClaim:
    def test_a_fresh_claim_is_taken_and_readable(self, store) -> None:
        outcome = store.claim(a_claim())

        assert outcome is ClaimOutcome.CLAIMED
        held = store.claim_for("turn-1")
        assert held is not None
        assert held.owner_token == "owner-a"
        assert held.turn_id == "turn-1"

    def test_a_duplicate_claim_by_the_same_owner_is_a_no_op(self, store) -> None:
        """AC33. A resume takes the claim through the same call a fresh start
        uses, so taking one twice has to be ordinary rather than an error — a
        resume that had to ask "is it mine already?" first would be the
        read-then-write this interface exists to remove."""
        store.claim(a_claim())

        outcome = store.claim(a_claim())

        assert outcome is ClaimOutcome.ALREADY_HELD
        assert store.claim_for("turn-1").owner_token == "owner-a"

    def test_a_claim_held_by_someone_else_is_refused_without_raising(self, store) -> None:
        """AC33. Refused, and **distinguishable** from a fresh claim: a caller that
        could not tell the two apart would treat another host's in-flight turn as
        its own to start."""
        store.claim(a_claim(owner="owner-a"))

        outcome = store.claim(a_claim(owner="owner-b"))

        assert outcome is ClaimOutcome.HELD_BY_OTHER
        assert outcome is not ClaimOutcome.CLAIMED
        assert store.claim_for("turn-1").owner_token == "owner-a"

    def test_the_three_outcomes_are_distinct_values(self, store) -> None:
        """The pairing: if two of them were the same value, every assertion above
        would pass while a caller could not act on the answer."""
        assert len({ClaimOutcome.CLAIMED, ClaimOutcome.ALREADY_HELD,
                    ClaimOutcome.HELD_BY_OTHER, ClaimOutcome.EXHAUSTED}) == 4

    def test_an_unclaimed_turn_reads_as_absent_rather_than_as_an_error(self, store) -> None:
        assert store.claim_for("never-claimed") is None

    def test_every_in_flight_claim_is_listed(self, store) -> None:
        """What a sweep reads. A store that could only answer about an id already
        known would make an orphan sweep impossible: an orphan is precisely the
        turn nobody remembers."""
        store.claim(a_claim("turn-1"))
        store.claim(a_claim("turn-2"))

        listed = {held.turn_id for held in store.claims()}

        assert listed == {"turn-1", "turn-2"}

    def test_clearing_is_the_owners_to_do_and_nobody_elses(self, store) -> None:
        """AC29. Teardown only clears it — and only the owner's teardown. A store
        that let anyone clear would turn a sweeper's misread into another host's
        turn being forgotten mid-run."""
        store.claim(a_claim(owner="owner-a"))

        assert store.clear("turn-1", owner_token="owner-b", terminal="done") is False
        assert store.claim_for("turn-1") is not None
        assert store.clear("turn-1", owner_token="owner-a", terminal="done") is True

    def test_clearing_a_turn_nobody_claimed_is_false_rather_than_an_error(
        self, store
    ) -> None:
        """Recovery is at-least-once (AC44), so a clear can genuinely arrive twice.
        The second one is a no-op a caller reads, not an exception it has to
        catch."""
        assert store.clear("turn-1", owner_token="owner-a", terminal="done") is False

    def test_a_claim_cannot_be_edited_in_place(self) -> None:
        """A store handing back a mutable record would let a caller change the
        owner with no write and no lock, and the two stores would disagree about
        whether it could."""
        claim = a_claim()

        with pytest.raises((dataclasses.FrozenInstanceError, AttributeError, TypeError)):
            claim.owner_token = "forged"  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# AC34, AC36 - the attempt counter
# --------------------------------------------------------------------------- #


class TestTheAttemptCounter:
    def test_a_fresh_claim_starts_at_one_attempt(self, store) -> None:
        """The first run is an attempt. Starting at zero makes the cap eleven,
        which is a different number from the one the criterion names."""
        store.claim(a_claim())

        assert store.claim_for("turn-1").attempts == 1

    def test_beginning_an_attempt_increments_before_the_resume_runs(self, store) -> None:
        """AC34. The increment is observable *before* the resumed turn starts,
        which is the whole mechanism: a backend evicted inside its resume has
        already spent the attempt, so the counter that exists to stop a crash-loop
        cannot be bypassed by dying in the middle of one."""
        store.claim(a_claim())

        outcome = store.begin_attempt("turn-1", owner_token="owner-a")

        assert outcome is ClaimOutcome.CLAIMED
        assert store.claim_for("turn-1").attempts == 2

    def test_it_climbs_once_per_resume(self, store) -> None:
        store.claim(a_claim())
        for _ in range(3):
            store.begin_attempt("turn-1", owner_token="owner-a")

        assert store.claim_for("turn-1").attempts == 4

    def test_another_owner_cannot_spend_an_attempt(self, store) -> None:
        store.claim(a_claim(owner="owner-a"))

        outcome = store.begin_attempt("turn-1", owner_token="owner-b")

        assert outcome is ClaimOutcome.HELD_BY_OTHER
        assert store.claim_for("turn-1").attempts == 1

    def test_the_cap_is_the_named_constant_rather_than_a_literal(self) -> None:
        """AC36/D9. A literal `10` at a call site does not satisfy this: the
        criterion names a constant so the number is changed in one place and found
        by whoever is asking why a turn stopped being retried."""
        import lore_eden.execution.claims as claims_module

        assert MAX_RESUME_ATTEMPTS == EXPECTED_CAP
        source = Path(claims_module.__file__).read_text(encoding="utf-8")
        assignment = re.search(r"^MAX_RESUME_ATTEMPTS\s*=\s*(\d+)", source, re.MULTILINE)

        assert assignment, "MAX_RESUME_ATTEMPTS is not a module-level constant"
        assert int(assignment.group(1)) == EXPECTED_CAP

    def test_the_cap_is_read_by_name_where_it_is_enforced(self) -> None:
        """The other half of AC36, and the failure the criterion actually names: a
        constant nothing reads is documentation, and the comparison is then
        against a literal that the assertion above cannot see."""
        import ast

        import lore_eden.execution.claims as claims_module

        parsed = ast.parse(Path(claims_module.__file__).read_text(encoding="utf-8"))
        reads = [
            node
            for node in ast.walk(parsed)
            if isinstance(node, ast.Name)
            and node.id == "MAX_RESUME_ATTEMPTS"
            and isinstance(node.ctx, ast.Load)
        ]

        assert reads, "MAX_RESUME_ATTEMPTS is defined and never read"

    def test_going_over_the_cap_is_refused_and_recorded_as_exhaustion(self, store) -> None:
        """AC36. A backend that can be evicted repeatedly must not crash-loop the
        scheduler, and the stop has to leave something behind saying why — a turn
        that silently stops being resumed is a turn nobody can diagnose."""
        store.claim(a_claim())
        for _ in range(MAX_RESUME_ATTEMPTS):
            store.begin_attempt("turn-1", owner_token="owner-a")

        outcome = store.begin_attempt("turn-1", owner_token="owner-a")

        assert outcome is ClaimOutcome.EXHAUSTED
        held = store.claim_for("turn-1")
        assert held is not None
        assert held.terminal, "nothing says why it stopped being resumed"
        assert "attempt" in held.terminal.lower() or "exhaust" in held.terminal.lower()

    def test_the_counter_is_reset_only_by_a_terminal(self, store) -> None:
        """AC34. Reset on anything else — a line of output, a successful read, a
        reconnect — and a turn that keeps nearly-finishing spends attempts for
        ever while the cap never bites."""
        store.claim(a_claim())
        store.begin_attempt("turn-1", owner_token="owner-a")
        assert store.claim_for("turn-1").attempts == 2

        store.clear("turn-1", owner_token="owner-a", terminal="finished")
        store.claim(a_claim())

        assert store.claim_for("turn-1").attempts == 1

    def test_a_resumed_turn_keeps_its_count_across_a_reopened_store(
        self, tmp_path
    ) -> None:
        """The file store's own case, and the reason there are two
        implementations: the counter is durable or it is decoration. A fresh store
        object over the same directory is what a recovering host actually has."""
        first = FileTurnClaimStore(tmp_path / "claims")
        first.claim(a_claim())
        first.begin_attempt("turn-1", owner_token="owner-a")

        second = FileTurnClaimStore(tmp_path / "claims")

        assert second.claim_for("turn-1").attempts == 2


# --------------------------------------------------------------------------- #
# AC32 - the durability limit, stated rather than implied
# --------------------------------------------------------------------------- #


class TestTheFileStoreSaysWhatItSurvives:
    def test_it_writes_through_os_replace(self, tmp_path, monkeypatch) -> None:
        """AC32. Observed on the path the store actually takes: a store can declare
        a temp path and write through a different one, and asserting the declared
        name alone passes while a reader sees half a record."""
        from lore_eden.execution import claim_stores as module

        store = FileTurnClaimStore(tmp_path / "claims")
        seen: list[tuple[Path, Path]] = []
        real = module.os.replace

        def recording(src, dst):
            seen.append((Path(src), Path(dst)))
            return real(src, dst)

        monkeypatch.setattr(module.os, "replace", recording)
        store.claim(a_claim())

        assert seen, "the claim was not written through a rename"
        source, destination = seen[-1]
        assert source != destination
        assert source.name.endswith(".tmp")

    def test_a_write_that_dies_before_the_rename_leaves_the_prior_claim(
        self, tmp_path, monkeypatch
    ) -> None:
        """Process death at the one instant that matters, reached without a signal
        so it is deterministic. Not a softening of the `SIGKILL` case — that lives
        in `test_execution_durability.py` and stays — this pins the consequence."""
        from lore_eden.execution import claim_stores as module

        store = FileTurnClaimStore(tmp_path / "claims")
        store.claim(a_claim(owner="owner-a"))
        monkeypatch.setattr(module.os, "replace", lambda src, dst: None)

        store.begin_attempt("turn-1", owner_token="owner-a")

        monkeypatch.undo()
        held = FileTurnClaimStore(tmp_path / "claims").claim_for("turn-1")
        assert held is not None
        assert held.attempts == 1
        assert held.owner_token == "owner-a"

    def test_the_docstring_says_process_death_and_not_power_loss(self) -> None:
        """AC32/D1. The limit is documented rather than implied, and in those
        words: `os.replace` is a POSIX rename covering process death; power loss
        would need an fsync of the file **and** its directory, which is not here.
        A later ticket that wants fsync changes this docstring in the same edit —
        the rule `capacity/file_store.py:14` already writes down."""
        from lore_eden.execution import claim_stores

        doc = " ".join(
            ((claim_stores.__doc__ or "") + (FileTurnClaimStore.__doc__ or "")).split()
        ).lower()

        assert "process death" in doc
        assert "power loss" in doc
        assert "fsync" in doc
        assert "os.replace" in doc
        # Distinguished, not merely both mentioned: a docstring claiming power
        # loss *is* covered would satisfy a bare membership check.
        assert re.search(r"(not|does not|without)[^.]{0,200}power loss", doc) or re.search(
            r"power loss[^.]{0,200}(not|no[t]? cover)", doc
        ), f"the docstring mentions power loss without saying it is uncovered: {doc!r}"

    def test_nothing_in_the_package_calls_fsync(self) -> None:
        """AC32. Named so that adding one is a deliberate change with a docstring
        update rather than a quiet strengthening of a documented contract.

        Decided from each module's *calls* and never from its text. A substring
        check over the source made this package's own documented limit an
        offender — the docstring that says there is no fsync contains the word —
        and the only way to hold both at once was a mid-sentence capital nobody
        could see was load-bearing. Do not take this back to a text match: it is
        also the weaker check, since `from os import fsync; fsync(fd)` reads as a
        prose mention to a substring and as an offender here.

        The non-empty guard is load-bearing. An absence check over a glob is
        green before the code it reads exists, and a control in a sibling test
        does not stop that."""
        modules = sorted(PACKAGE.rglob("*.py"))
        assert modules, f"no modules under {PACKAGE}: this check would be vacuous"

        offenders = [
            f"{path.name}:{name}"
            for path in modules
            for name in durability_calls_in(parse_module(path))
        ]

        assert offenders == [], f"a durability call is made at {offenders}"

    def test_the_reader_would_see_a_durability_call_if_one_were_there(self, tmp_path) -> None:
        """The positive control for the assertion above, and a separate test
        method so pytest reports the two independently — an absence check decided
        from a parse is green against a package that calls fsync on every line if
        the parse quietly returns nothing.

        `test_execution_durability.py::TestRecoveryDependsOnNoHook` is the
        pattern, minus one thing: its own control parses with its own inline
        `ast.parse`, which proves nothing about the reader the assertion uses.
        This reads through the same `parse_module` + `called_names` pair."""
        module = tmp_path / "offender.py"
        module.write_text(
            "import os\n"
            "\n"
            "def flush(fd):\n"
            "    os.fsync(fd)\n"
            "    fsync(fd)\n"
            "    os.fdatasync(fd)\n",
            encoding="utf-8",
        )
        tree = parse_module(module)

        names = called_names(tree)
        assert "os.fsync" in names
        assert "fsync" in names, "a bare `fsync(fd)` is an offender too"
        assert "os.fdatasync" in names, "the same call under its other name"
        assert durability_calls_in(tree) == ["os.fsync", "fsync", "os.fdatasync"]

    def test_the_reader_reads_this_packages_own_files(self) -> None:
        """The other half of the control, against the real file the assertion
        reads rather than a fixture: a reader that returned nothing for the
        installed package would pass the synthetic control above and leave the
        assertion measuring nothing.

        The leading non-emptiness is the half that fails loudly if the reader
        breaks, and the half that survives if a later ticket rewrites the write
        path. `os.replace` is the write AC32 requires and the module docstring
        documents."""
        from lore_eden.execution import claim_stores

        names = called_names(parse_module(Path(claim_stores.__file__)))

        assert names and "os.replace" in names

    def test_the_word_written_in_prose_is_not_an_offender(self, tmp_path) -> None:
        """What makes "the docstring may spell it plainly" a tested property
        rather than a one-time observation. Under the raw-text check this class
        used to carry, a module documenting that it performs *no* fsync was
        itself the offender, which is what forced the capital at
        `claim_stores.py:10`. Same offender rule as the assertion, over a module
        whose docstring and whose comment both say the word in lower case and
        whose only call is the rename."""
        module = tmp_path / "documented.py"
        module.write_text(
            '"""A record written whole through os.replace, with no fsync of it\n'
            "or of its directory: process death is survived, power loss is not.\n"
            '"""\n'
            "import os\n"
            "\n"
            "def save(src, dst):\n"
            "    # No fsync here either, and that is deliberate.\n"
            "    os.replace(src, dst)\n",
            encoding="utf-8",
        )
        tree = parse_module(module)

        assert "fsync" in module.read_text(encoding="utf-8"), (
            "the fixture lost the prose it exists to carry"
        )
        assert durability_calls_in(tree) == []
        assert "os.replace" in called_names(tree), "the reader saw nothing at all"


# --------------------------------------------------------------------------- #
# Driving the no-fsync assertion itself, so it cannot go quiet
# --------------------------------------------------------------------------- #

#: A module whose only `fsync` is in prose, written twice over: once in the
#: docstring and once in a comment, which is the shape `claim_stores.py` has.
DOCUMENTED_MODULE = (
    '"""A record written whole through os.replace, with no fsync of it or of\n'
    "its directory: process death is survived, power loss is not.\n"
    '"""\n'
    "import os\n"
    "\n"
    "\n"
    "def save(src, dst):\n"
    "    # No fsync here either, and that is deliberate.\n"
    "    os.replace(src, dst)\n"
)


def _run_the_absence_assertion(monkeypatch, root: Path) -> None:
    """Run the real `test_nothing_in_the_package_calls_fsync` against ``root``.

    The assertion is the subject here, not a rule restated about it. Repointing
    the module-level `PACKAGE` and calling the bound method means these tests
    exercise the glob, the non-empty guard, the reader and the offender rule
    exactly as the committed assertion composes them — so an edit that loosens
    any one of the four turns a test here red rather than passing quietly.
    """
    monkeypatch.setitem(globals(), "PACKAGE", root)
    TestTheFileStoreSaysWhatItSurvives().test_nothing_in_the_package_calls_fsync()


class TestTheNoFsyncAssertionCannotMeasureNothing:
    """R1, as tests rather than as a verification somebody ran once.

    An absence assertion that measures nothing is green against a package that
    calls fsync on every line, and the three controls above all sit *beside* the
    assertion: each proves the reader works, none proves the assertion uses it
    over the files it claims to. Deleting `assert modules` from the assertion, or
    narrowing its `rglob` to `glob`, left all 46 tests in this file passing.
    """

    def test_an_empty_package_fails_the_assertion_rather_than_passing_it(
        self, tmp_path, monkeypatch
    ) -> None:
        """The non-empty guard, and the reason it is not decoration: with the
        guard removed this is the state in which the assertion reports success
        having read nothing at all."""
        empty = tmp_path / "execution"
        empty.mkdir()

        with pytest.raises(AssertionError, match="vacuous"):
            _run_the_absence_assertion(monkeypatch, empty)

    def test_an_offender_in_a_subpackage_is_still_in_reach(
        self, tmp_path, monkeypatch
    ) -> None:
        """`lore_eden/execution` is flat today, so `rglob` and `glob` cannot be
        told apart by any assertion over the real tree — the narrowing is
        invisible until the day somebody adds `execution/backends/`, which is
        exactly the day a durability call could arrive unseen."""
        package = tmp_path / "execution"
        (package / "backends").mkdir(parents=True)
        (package / "__init__.py").write_text(DOCUMENTED_MODULE, encoding="utf-8")
        (package / "backends" / "flusher.py").write_text(
            "import os\n\n\ndef flush(fd):\n    os.fsync(fd)\n", encoding="utf-8"
        )

        with pytest.raises(AssertionError, match="flusher.py"):
            _run_the_absence_assertion(monkeypatch, package)

    def test_a_tree_of_documented_modules_passes_the_assertion(
        self, tmp_path, monkeypatch
    ) -> None:
        """The other half, so the two preceding tests cannot both be satisfied by
        an assertion that simply always fails. Prose immunity end to end: the word
        in a docstring and in a comment, at two directory depths, through the real
        assertion rather than through the offender rule alone."""
        package = tmp_path / "execution"
        (package / "backends").mkdir(parents=True)
        (package / "__init__.py").write_text(DOCUMENTED_MODULE, encoding="utf-8")
        (package / "backends" / "store.py").write_text(
            DOCUMENTED_MODULE, encoding="utf-8"
        )

        _run_the_absence_assertion(monkeypatch, package)

    def test_the_reader_finds_a_call_in_every_position_a_call_can_sit_in(
        self, tmp_path
    ) -> None:
        """The positive control above puts its three calls side by side in one
        function body, which a reader that walked only one level deep would still
        pass. These are the positions that are awkward to reach — and one of them
        is not hypothetical: a reader blind to calls nested inside another call's
        arguments left all 46 tests in this file green, while `os.replace(a,
        os.fsync(fd))` went unreported."""
        module = tmp_path / "awkward.py"
        module.write_text(
            "import os\n"
            "\n"
            "\n"
            "def nested_in_an_argument(a, fd):\n"
            "    return os.replace(a, os.fsync(fd))\n"
            "\n"
            "\n"
            "def in_a_comprehension(fds):\n"
            "    return [os.fdatasync(fd) for fd in fds]\n"
            "\n"
            "\n"
            "def in_a_lambda(fd):\n"
            "    return lambda: fsync(fd)\n"
            "\n"
            "\n"
            "def in_a_keyword_argument(fd):\n"
            "    return dict(flushed=os.fsync(fd))\n"
            "\n"
            "\n"
            "class Deep:\n"
            "    def method(self, fd):\n"
            "        def inner():\n"
            "            try:\n"
            "                return os.fdatasync(fd)\n"
            "            except OSError:\n"
            "                return os.fsync(fd)\n"
            "\n"
            "        return inner\n",
            encoding="utf-8",
        )
        tree = parse_module(module)

        found = durability_calls_in(tree)

        assert sorted(found) == [
            "fsync",
            "os.fdatasync",
            "os.fdatasync",
            "os.fsync",
            "os.fsync",
            "os.fsync",
        ], f"a call position is out of the reader's reach: {found}"


# --------------------------------------------------------------------------- #
# The seam itself
# --------------------------------------------------------------------------- #


class TestTheStoreSeamPublishesTheGuardedWrite:
    def test_it_offers_no_load_save_pair_and_no_atomic_context(self) -> None:
        """`capacity/protocols.py`'s precedent, copied rather than redesigned: the
        conditional statement *is* the protocol. A `load`/`save` pair re-opens the
        window between checking the owner and taking the record."""
        from lore_eden.execution.claims import TurnClaimStore

        methods = sorted(
            name
            for name, member in vars(TurnClaimStore).items()
            if inspect.isfunction(member) and not name.startswith("_")
        )

        assert "load" not in methods
        assert "save" not in methods
        assert "atomic" not in methods
        assert {"claim", "claim_for", "claims", "clear", "begin_attempt"} <= set(methods)

    def test_the_owner_is_named_as_a_keyword_everywhere_it_is_checked(self) -> None:
        """Keyword-only, so a caller cannot transpose the turn and the owner and
        have the comparison still typecheck."""
        from lore_eden.execution.claims import TurnClaimStore

        for name in ("clear", "begin_attempt"):
            signature = inspect.signature(getattr(TurnClaimStore, name))
            keyword_only = [
                parameter
                for parameter, value in signature.parameters.items()
                if value.kind is inspect.Parameter.KEYWORD_ONLY
            ]
            assert "owner_token" in keyword_only, name

    def test_the_claim_separates_the_turn_from_who_is_running_it(self) -> None:
        """The same split `SupervisedRecord` makes, for the same reason: the
        discovery half can outlive the process, and only the owner token makes
        "this claim names the turn I am about to resume" provable."""
        fields = {item.name for item in dataclasses.fields(TurnClaim)}

        assert {"turn_id", "backend_id", "claimed_at"} <= fields
        assert {"owner_token", "attempts", "terminal"} <= fields
        assert "pid" not in fields, "a pid in the shared claim makes recovery local-only"


# --------------------------------------------------------------------------- #
# Two stores, one contract
# --------------------------------------------------------------------------- #


class TestBothStoresAnswerTheSameWay:
    def test_an_expired_looking_claim_is_not_silently_dropped(self, store) -> None:
        """R6's preserving default: an unexplained disappearance **keeps** the
        claim rather than dropping the work. A store that cleared on anything it
        did not recognise would turn a recoverable turn into a lost one."""
        store.claim(a_claim(claimed_at=NOON - timedelta(days=7)))

        assert store.claim_for("turn-1") is not None
        assert store.claims()

    def test_labels_are_the_backends_half_and_survive_a_round_trip(self, store) -> None:
        """Where a backend keeps what only it understands — a container id, a
        pgid — without any of it reaching the shared vocabulary."""
        store.claim(a_claim(labels={"container_id": "c0ffee"}))

        held = store.claim_for("turn-1")

        assert dict(held.labels) == {"container_id": "c0ffee"}
