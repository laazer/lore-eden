"""The three operations a sweep of orphaned turns needs, and a recovery pass that
does nothing until a host asks.

AC37-AC44. Criterion 8 names three operations and criterion 10 says the pass is
inert; between them they are where this ticket is most likely to ship something
that looks right.

**Reuse, do not fork.** `lore_eden/supervision/` was delivered by
lor-shared-groundwork-145 and already holds the owner-dead proof
(`identity.py`'s reuse-proof token) and the capability-as-handle-type instrument
(`harness.py`: `SupervisorView` has no `reclaim` attribute at all). A second
three-valued liveness enum or a second local identity token inside `execution/`
is a **defect**, not a parallel implementation — a token minted against one
vocabulary and read against another answers `DEAD` about a live owner. Only
"admit exactly one sweeper" is new.

**Admission is against the store, not the machine.** flock(2) NOTES: since Linux
2.6.37 the kernel supports a mode that treats `flock()` locks as *local*
(`local_lock` in nfs(5)), and up to 5.4 flock is not propagated over SMB at all.
So a lock file in the store's directory delivers machine-exclusion and
store-exclusion only under a precondition nothing states. The admission is the
guarded conditional write this repo already has two implementations and one
conformance suite for; `flock` stays *inside* the file store's write, where it is
correct. Driven from **≥2 real OS processes**, as `supervision/file_store.py`'s
own suite is driven from six: a threaded test proves the wrong thing.

**`UNKNOWN` refuses.** `docker inspect` exits 1 for *both* "no such object" and
"failed to connect to the docker API" (measured, 29.9.3); only stderr separates
them. Anything the backend cannot classify is `UNKNOWN`/`IDENTITY_UNPROVABLE`,
never rounded to dead — rounding it to dead is how a sweeper terminates the live
owner the claim really names.
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import os
import subprocess
import sys
import textwrap
import typing
from datetime import datetime, timezone
from pathlib import Path

import pytest
from execution_fakes import FakeDocker, container_backend, local_backend
from lore_eden.execution.claim_stores import FileTurnClaimStore, InMemoryTurnClaimStore
from lore_eden.execution.records import TurnClaim
from lore_eden.supervision.identity import NoIdentityProbe
from lore_eden.supervision.records import Liveness, LivenessAnswer, LivenessReason, ProbeKind

PACKAGE = Path(__file__).resolve().parents[1] / "lore_eden" / "execution"
NOON = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)

posix_only = pytest.mark.skipif(os.name != "posix", reason="needs real OS processes")

#: How long the two-process admission race may take before it is called a hang.
RACE_TIMEOUT = 60.0

#: Two sweepers, started together, each asking the shared store to admit it. Run
#: as real processes: an in-process threaded version shares the store object and
#: would be answered by Python's own locking rather than by the store's.
SWEEPER = """
import sys
from lore_eden.execution.claim_stores import FileTurnClaimStore

root, token = sys.argv[1], sys.argv[2]
store = FileTurnClaimStore(root)
# Held for the whole of the sweep, as a context manager, so an admitted sweeper
# that dies gives the admission back rather than wedging the next pass.
with store.admit_sweeper(sweeper_token=token) as admitted:
    print("admitted" if admitted else "refused")
    if admitted:
        # Long enough that the sibling's attempt certainly overlaps it. A race
        # whose two halves do not overlap proves nothing about exclusion.
        import time
        time.sleep(3.0)
"""


@pytest.fixture
def claims() -> InMemoryTurnClaimStore:
    return InMemoryTurnClaimStore()


def a_claim(turn_id: str = "turn-1", **overrides) -> TurnClaim:
    fields = {
        "turn_id": turn_id,
        "backend_id": "local",
        "owner_token": "owner-a",
        "claimed_at": NOON,
        **overrides,
    }
    return TurnClaim(**fields)


#: A pid no process holds. The twin of `test_supervision_identity.py`'s, and a
#: fixed absurd number rather than a spawned-then-reaped pid: a reaped pid is
#: reused, and a token naming a reused one answers `IDENTITY_UNPROVABLE` on a
#: host whose probe cannot read a start time, which flakes the control below
#: into `UNKNOWN` — the very value it exists to rule out.
ABSENT_PID = 2**22 + 7


def an_absent_pid_token() -> str:
    """A real identity token for a pid nothing holds, minted in this process.

    Minted **in process** and by `NoIdentityProbe` — the local backend's own
    default — because the token carries both the probe kind and
    `socket.gethostname()`. One minted by another probe answers
    `MALFORMED_TOKEN` and one minted on another host answers `FOREIGN_HOST`,
    both of which are `UNKNOWN`: a control built on either would keep passing
    while having stopped proving that an ordinary claim is *not* `UNKNOWN`.
    """
    return NoIdentityProbe().mint(ABSENT_PID)


def an_orphan_claim(turn_id: str = "turn-1", **overrides) -> TurnClaim:
    """A claim whose owner is genuinely gone: a token, for a pid nothing holds.

    What a sweep is for. Distinct from `a_claim()`, whose `labels` default to
    `{}` — a tokenless claim proves nothing about its owner, so a recovery test
    written on one is a test of the nothing-was-proved path and not of a sweep.
    """
    from lore_eden.execution.local import IDENTITY_LABEL

    return a_claim(turn_id, labels={IDENTITY_LABEL: an_absent_pid_token()}, **overrides)


# --------------------------------------------------------------------------- #
# AC37, AC39 - one liveness vocabulary, reused
# --------------------------------------------------------------------------- #


class TestLivenessComesFromTheSupervisionPackage:
    def test_both_backends_answer_the_supervision_packages_own_value(self, claims) -> None:
        """AC37. The same value type from a local process and from a container, so
        a host's sweep reads one vocabulary however the turn ran."""
        docker = FakeDocker()
        try:
            for backend in (local_backend(claims), container_backend(claims, docker)):
                answer = backend.owner_liveness(a_claim())

                assert isinstance(answer, LivenessAnswer), backend
                assert answer.liveness in set(Liveness)
                assert answer.reason in set(LivenessReason)
        finally:
            docker.close()

    def test_the_package_defines_no_second_identity_token_for_a_local_turn(self) -> None:
        """AC39. `supervision.identity` mints the reuse-proof token and is the only
        module permitted to; `execution/local.py` adapts it rather than re-deriving
        it. A second format is a second thing to get wrong, and the failure it
        produces — `PID_REUSED` on a process that never changed — is the one the
        existing module's docstring is written to prevent."""
        source = (PACKAGE / "local.py").read_text(encoding="utf-8")

        assert "IdentityProbe" in source or "identity" in source
        for path in sorted(PACKAGE.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            assert "/proc/" not in text, f"{path.name} reads the process table itself"
            assert "boot_id" not in text, f"{path.name} mints its own boot token"

    def test_the_identity_probe_is_handed_in_rather_than_chosen_by_platform(self) -> None:
        """AC39. Which probe a host uses is a constructor argument, never a branch
        on the platform: CI is `ubuntu-latest` and development is darwin with no
        `/proc`, so an inline branch makes one probe unreachable from every
        environment that exists."""
        from lore_eden.execution.local import LocalSubprocessBackend

        signature = inspect.signature(LocalSubprocessBackend.__init__)

        assert "probe" in signature.parameters
        source = (PACKAGE / "local.py").read_text(encoding="utf-8")
        assert "sys.platform" not in source
        assert "platform.system" not in source

    def test_no_pid_reaches_the_shared_vocabulary(self) -> None:
        """AC39. `IdentityProbe.mint(pid)` is pid-shaped, which is correct inside
        `supervision.identity` and is why the adaptation happens in
        `execution/local.py` — the one module that already knows a local turn has
        a pid."""
        import dataclasses

        from lore_eden.execution.protocols import ExecutionBackend

        assert "pid" not in {item.name for item in dataclasses.fields(TurnClaim)}
        for name, member in vars(ExecutionBackend).items():
            if inspect.isfunction(member):
                assert "pid" not in typing.get_type_hints(member), name


class TestTheContainerProbeCannotBeFooledByAReusedName:
    def test_the_token_the_backend_writes_carries_the_id_and_the_start_time(self) -> None:
        """AC38/D2. A container **name is reusable the moment the container is
        removed** — measured on 29.9.3, `docker run --rm --name X` twice, rc=0
        both. A sweeper proving the previous owner dead by name can be told
        "alive" by a different container that took the freed name, and will then
        reclaim work that is not its own.

        Read off the claim the backend actually wrote, not off a token this test
        minted: what matters is the value a later sweeper will find on disk.
        """
        docker = FakeDocker()
        store = InMemoryTurnClaimStore()
        try:
            claim = started_claim(store, docker)

            token = " ".join(f"{key}={value}" for key, value in claim.labels.items())
            assert docker.container_id in token
            assert docker.started_at in token
        finally:
            docker.close()

    def test_a_container_that_came_back_under_the_same_id_with_a_new_start_is_dead(
        self,
    ) -> None:
        """AC38. The start time is in the token precisely so a restarted container
        is not mistaken for the one the claim names — the container analogue of
        pid reuse, and the only field that distinguishes them. The id is held
        constant, so the verdict can only have come from the start time."""
        docker = FakeDocker()
        store = InMemoryTurnClaimStore()
        try:
            claim = started_claim(store, docker)
            docker.started_at = "2026-11-27T13:00:00.000000000Z"

            answer = container_backend(store, docker).owner_liveness(claim)

            assert answer.liveness is Liveness.DEAD
            assert answer.reason in (
                LivenessReason.PID_REUSED,
                LivenessReason.OWNER_ABSENT,
                LivenessReason.BOOT_CHANGED,
            )
        finally:
            docker.close()

    def test_the_same_container_still_running_is_alive(self) -> None:
        """The pairing. Without it, a probe that answered `DEAD` for everything
        would pass the case above."""
        docker = FakeDocker(inspect_state="running")
        store = InMemoryTurnClaimStore()
        try:
            claim = started_claim(store, docker)

            answer = container_backend(store, docker).owner_liveness(claim)

            assert answer.liveness is Liveness.ALIVE
            assert answer.reason is LivenessReason.IDENTITY_MATCHED
        finally:
            docker.close()

    def test_the_probe_kind_is_registered_where_the_others_live(self) -> None:
        """AC38. `supervision/records.py` is the enum's home, and the cross-kind
        check — a token from one kind compared against another answers
        `MALFORMED_TOKEN`, never `DEAD` — only keeps working if the container kind
        is a member of the same enum. Adding it there is the whole of the change
        to that package."""
        names = {member.name for member in ProbeKind}

        assert any("CONTAINER" in name or "DOCKER" in name for name in names), names

    def test_an_unclassifiable_inspect_failure_refuses_rather_than_rounding_to_dead(
        self, claims
    ) -> None:
        """AC42. `docker inspect` exits 1 for **both** "no such object" and
        "failed to connect to the docker API"; only stderr separates them. An
        unreachable daemon read as "no such container" is every in-flight turn on
        the host declared dead at once."""
        docker = FakeDocker(
            inspect_returncode=1, inspect_stderr="Cannot connect to the Docker daemon"
        )
        try:
            backend = container_backend(claims, docker)

            answer = backend.owner_liveness(a_claim(backend_id="container"))

            assert answer.liveness is Liveness.UNKNOWN
            assert answer.reason is LivenessReason.IDENTITY_UNPROVABLE
        finally:
            docker.close()

    def test_a_stderr_nobody_has_seen_before_is_also_unknown(self, claims) -> None:
        """AC42. The conservative default is the point: a new docker version's new
        wording must not become a reason to terminate."""
        docker = FakeDocker(inspect_returncode=1, inspect_stderr="a brand new message")
        try:
            backend = container_backend(claims, docker)

            answer = backend.owner_liveness(a_claim(backend_id="container"))

            assert answer.liveness is Liveness.UNKNOWN
        finally:
            docker.close()

    def test_a_claim_with_no_token_is_unknown_and_not_dead(self, claims) -> None:
        """Nothing was proved about anything — `SupervisorView.liveness`'s own
        rule, one layer up."""
        docker = FakeDocker()
        try:
            backend = container_backend(claims, docker)

            answer = backend.owner_liveness(a_claim(backend_id="container", labels={}))

            assert answer.liveness is Liveness.UNKNOWN
            assert answer.reason in (LivenessReason.NO_TOKEN, LivenessReason.MALFORMED_TOKEN)
        finally:
            docker.close()


# --------------------------------------------------------------------------- #
# AC40, AC41 - exactly one sweeper, admitted by the shared store
# --------------------------------------------------------------------------- #


class TestExactlyOneSweeperIsAdmitted:
    def test_a_second_sweeper_in_the_same_process_is_refused(self, tmp_path) -> None:
        """The cheap half, kept because it fails fast and names the behaviour. The
        real proof is the two-process case below."""
        store = FileTurnClaimStore(tmp_path / "claims")

        with store.admit_sweeper(sweeper_token="a") as first:
            with store.admit_sweeper(sweeper_token="b") as second:
                assert first is True
                assert second is False

    def test_the_admission_is_given_back_when_the_sweep_ends(self, tmp_path) -> None:
        """A context manager, so an admitted sweeper that raises does not wedge
        every later pass — the failure mode of an admission that is taken and
        never released is a sweep that stops happening with nothing saying so."""
        store = FileTurnClaimStore(tmp_path / "claims")

        with store.admit_sweeper(sweeper_token="a") as admitted:
            assert admitted is True
        with store.admit_sweeper(sweeper_token="b") as admitted:
            assert admitted is True

    def test_an_admitted_sweeper_that_raises_still_gives_it_back(self, tmp_path) -> None:
        store = FileTurnClaimStore(tmp_path / "claims")

        with pytest.raises(RuntimeError):
            with store.admit_sweeper(sweeper_token="a") as admitted:
                assert admitted is True
                raise RuntimeError("the sweep failed")

        with store.admit_sweeper(sweeper_token="b") as admitted:
            assert admitted is True

    @posix_only
    def test_two_real_processes_racing_one_store_admit_exactly_one(self, tmp_path) -> None:
        """AC40. Two **real OS processes**, as `supervision/file_store.py`'s suite
        is driven from six. A threaded version shares the store object and would be
        answered by Python's own locking rather than by the store's, which is the
        wrong question: the claim is that the *store* admits one, because that is
        what makes the admission hold for two hosts sharing it."""
        root = tmp_path / "claims"
        FileTurnClaimStore(root)

        children = [
            subprocess.Popen(
                [sys.executable, "-c", textwrap.dedent(SWEEPER), str(root), f"sweeper-{index}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for index in range(2)
        ]
        answers = []
        for child in children:
            stdout, stderr = child.communicate(timeout=RACE_TIMEOUT)
            assert child.returncode == 0, stderr
            answers.append(stdout.strip())

        assert sorted(answers) == ["admitted", "refused"], answers

    def test_a_refused_sweeper_returns_without_sweeping_and_without_raising(
        self, tmp_path
    ) -> None:
        """AC41. Criterion 8 does not say what happens to the sweeper that is
        refused; it is pinned here because leaving it to the reader produces either
        an exception a host has to catch on its normal path, or a second sweeper
        that sweeps anyway. A refused sweeper is **normal**."""
        from lore_eden.execution.claims import recovering_turn_runner

        store = FileTurnClaimStore(tmp_path / "claims")
        # An orphan a sweep would really take, so what saved the claim is the
        # refusal. On a tokenless claim the local backend refuses on its own
        # (nothing was proved about its owner), and this test would survive an
        # admission that had stopped working at all.
        store.claim(an_orphan_claim())
        backend = local_backend(store)
        runner = recovering_turn_runner(_AlwaysDead(), backend=backend, claims=store)

        with store.admit_sweeper(sweeper_token="the-other-host"):
            recovered = runner.recover()

        assert recovered == () or recovered == []
        assert store.claim_for("turn-1") is not None, "a refused sweeper swept anyway"


# --------------------------------------------------------------------------- #
# AC43 - the non-sweeping embedder is the type of the handle
# --------------------------------------------------------------------------- #


class TestTheCapabilityIsTheHandle:
    def test_the_plain_runner_has_no_recover_attribute_at_all(self, claims) -> None:
        """AC43. Not a method that refuses — the attribute does not exist, so an
        embedded consumer is unable to sweep by the shape of what it was given,
        with no flag to set wrong. `SupervisorView`/`ReapingSupervisor` applied one
        layer up."""
        from lore_eden.execution.claims import turn_runner

        runner = turn_runner(backend=local_backend(claims), claims=claims)

        assert not hasattr(runner, "recover")
        assert not hasattr(type(runner), "recover")

    def test_the_recovering_runner_cannot_be_built_without_an_authority(self) -> None:
        """AC43. No default and no `None` accepted: a `None` checked at the call
        site would be the runtime `if` the split exists to remove."""
        from lore_eden.execution.claims import recovering_turn_runner

        signature = inspect.signature(recovering_turn_runner)
        first = list(signature.parameters.values())[0]

        assert first.name == "authority"
        assert first.default is inspect.Parameter.empty
        with pytest.raises((TypeError, ValueError)):
            recovering_turn_runner()  # type: ignore[call-arg]

    def test_nothing_in_the_package_supplies_an_authority_for_the_caller(self) -> None:
        """AC43. A module function or classmethod that defaulted one in would make
        the capability reachable without being handed it, which is the whole of the
        criterion. Checked by construction: every public callable in the package is
        asked whether it answers something with a `recover`."""
        import lore_eden.execution as package
        from lore_eden.execution.claims import SweepAuthority

        suppliers = []
        for name in dir(package):
            member = getattr(package, name)
            if not callable(member) or name.startswith("_"):
                continue
            try:
                hints = typing.get_type_hints(member)
            except (TypeError, NameError):
                continue
            returned = hints.get("return")
            if returned is SweepAuthority:
                suppliers.append(name)

        assert suppliers == [], f"{suppliers} hands out a sweep authority"

    def test_the_authority_declares_one_operation(self) -> None:
        """Mirroring `ReclaimAuthority`'s one method: there is no sibling to add
        later without a criterion, and a handle that was never given one of these
        cannot reach a turn at all."""
        from lore_eden.execution.claims import SweepAuthority

        methods = [
            name
            for name, member in vars(SweepAuthority).items()
            if inspect.isfunction(member) and not name.startswith("_")
        ]

        assert len(methods) == 1, methods

    def test_no_name_in_the_package_is_a_permission_flag(self) -> None:
        """AC43's closing clause, and the reason `InstanceRecord.managed` was
        deleted: a permission in a boolean is a permission a consumer can set
        wrong."""
        forbidden = {"can_sweep", "allow_sweep", "may_sweep", "managed", "sweeper",
                     "can_recover", "allow_recover", "force"}
        for path in sorted(PACKAGE.rglob("*.py")):
            bound = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    bound.add(node.id)
                elif isinstance(node, ast.arg):
                    bound.add(node.arg)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    bound.add(node.target.id)

            offenders = sorted(name for name in bound if name.lower().strip("_") in forbidden)
            assert offenders == [], f"{path.name} binds {offenders}"


# --------------------------------------------------------------------------- #
# AC44 - inert until called, and at-least-once when it is
# --------------------------------------------------------------------------- #


class TestTheRecoveryPassIsInertUntilAHostCallsIt:
    def test_importing_the_package_and_building_everything_touches_no_claim(
        self, tmp_path
    ) -> None:
        """AC44. "A `recover()` called from a constructor so a host cannot forget"
        is the failure: a host that merely opened the store would then terminate
        another host's turns as a side effect of starting up."""
        root = tmp_path / "claims"
        FileTurnClaimStore(root).claim(a_claim())
        before = sorted(path.name for path in root.rglob("*"))

        store = FileTurnClaimStore(root)
        docker = FakeDocker()
        try:
            local_backend(store)
            container_backend(store, docker)
            from lore_eden.execution.claims import turn_runner

            turn_runner(backend=local_backend(store), claims=store)

            assert store.claim_for("turn-1") is not None
            assert sorted(path.name for path in root.rglob("*")) == before
            assert docker.calls == [], "constructing a backend reached docker"
            assert docker.children == [], "constructing a backend started a process"
        finally:
            docker.close()

    def test_a_fresh_interpreter_importing_the_package_starts_nothing(self) -> None:
        """AC44, measured where it can be: an in-process assertion is masked by
        everything the pytest process already imported."""
        probe = (
            "import subprocess\n"
            "real = subprocess.Popen\n"
            "spawned = []\n"
            "subprocess.Popen = lambda *a, **k: spawned.append(a) or real(*a, **k)\n"
            "import lore_eden.execution\n"
            "import lore_eden.execution.claim_stores\n"
            "import lore_eden.execution.container\n"
            "import lore_eden.execution.local\n"
            "import lore_eden.execution.supervisor\n"
            "print('spawned' if spawned else 'quiet')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )

        assert result.stdout.strip() == "quiet"

    def test_recover_says_it_is_at_least_once_and_what_that_costs_a_caller(self) -> None:
        """AC44. The phrase, and the consequence: a turn's external side effects
        must be idempotent, because the same orphan can be recovered twice — two
        hosts, or one host whose sweep died after acting and before recording."""
        from lore_eden.execution.claims import RecoveringTurnRunner

        doc = " ".join((RecoveringTurnRunner.recover.__doc__ or "").split()).lower()

        assert "at-least-once" in doc, doc
        assert "idempotent" in doc, doc

    def test_a_recovery_pass_asked_twice_does_not_report_the_same_turn_twice(
        self, tmp_path
    ) -> None:
        """The behavioural half of at-least-once, from the other side: the contract
        permits a repeat, so what must hold is that the *store* converges — a turn
        recovered once is no longer in flight, and the second pass has nothing to
        do rather than something to undo."""
        from lore_eden.execution.claims import recovering_turn_runner

        store = FileTurnClaimStore(tmp_path / "claims")
        # An orphan whose token names a pid nothing holds: `DEAD` here is a
        # proof about the owner. A tokenless claim would be the nothing-was-
        # proved path, which the local backend refuses, so the first pass would
        # report nothing and the convergence this test is about would be the
        # convergence of a sweep that never happened.
        store.claim(an_orphan_claim())
        runner = recovering_turn_runner(
            _AlwaysDead(), backend=local_backend(store), claims=store
        )

        first = list(runner.recover())
        second = list(runner.recover())

        assert [item.turn_id for item in first] == ["turn-1"]
        assert second == []

    def test_a_turn_whose_owner_cannot_be_proved_dead_is_left_alone(
        self, tmp_path
    ) -> None:
        """AC42 one layer up: `UNKNOWN` refuses — nothing written, nothing
        terminated. The refusal leaves the claim exactly as it was, so the same
        call retried after a probe that *can* answer still works."""
        from lore_eden.execution.claims import recovering_turn_runner

        store = FileTurnClaimStore(tmp_path / "claims")
        store.claim(a_claim())
        runner = recovering_turn_runner(
            _AlwaysDead(), backend=_UnprovableBackend(), claims=store
        )

        recovered = list(runner.recover())

        assert recovered == []
        assert store.claim_for("turn-1") is not None


# --------------------------------------------------------------------------- #
# LOR-189 - a tokenless local claim refuses rather than rounding to dead
# --------------------------------------------------------------------------- #
#
# `ExecutionBackend.owner_liveness` (protocols.py) already says it: "`UNKNOWN`
# refuses, and a probe failure this backend cannot classify is `UNKNOWN` rather
# than rounded to dead. Rounding it to dead is how a sweeper ends the live
# owner." The local backend was the one implementation that rounded a tokenless
# claim to `DEAD`/`OWNER_ABSENT`; the container backend and `SupervisorView`
# both answer `UNKNOWN`/`NO_TOKEN` for the same input.
#
# Module-level functions rather than a class: the ticket's fix-coverage record
# names `test_a_tokenless_local_claim_is_unknown_and_not_dead` by a two-part id,
# and a class segment would make that id uncollectable.


def test_a_tokenless_local_claim_is_unknown_and_not_dead(claims) -> None:
    """C1. Nothing was proved about the owner, so nothing may be concluded.

    Both spellings of absent — no `IDENTITY_LABEL` at all, and one whose value
    is `""` — and both get the same answer, because `_mint` writes no label on
    failure while a future caller could write an empty one.

    Asked of a backend whose probe answers `ALIVE` for *every* token, the empty
    one included. That is the instrument for "inline, not delegated": `probe` is
    a constructor argument, so a backend that answered by handing `""` to its
    probe would answer `ALIVE` here and would be correct only for probes that
    happen to map a falsy token to `NO_TOKEN`. The default-probe backend is
    asked the same question so the inline answer is not a special case either.
    """
    from lore_eden.execution.local import IDENTITY_LABEL

    probe = _AliveForAnyToken()
    backend = local_backend(claims, probe=probe)

    unlabelled = backend.owner_liveness(a_claim())
    empty = backend.owner_liveness(a_claim(labels={IDENTITY_LABEL: ""}))
    by_default = local_backend(claims).owner_liveness(a_claim())

    for answer, spelling in (
        (unlabelled, "no identity label"),
        (empty, "an empty identity label"),
        (by_default, "the default probe"),
    ):
        assert answer.liveness is Liveness.UNKNOWN, (spelling, answer)
        assert answer.reason is LivenessReason.NO_TOKEN, (spelling, answer)
        assert answer.detail.strip() != "", f"{spelling}: no detail to read"
    assert (unlabelled.liveness, unlabelled.reason) == (empty.liveness, empty.reason)
    assert probe.asked == [], f"the answer was delegated to the probe: {probe.asked}"


def test_a_local_claim_whose_token_names_an_absent_pid_is_still_dead(claims) -> None:
    """C2. The control, without which the test above is satisfied by a backend
    that answers `UNKNOWN` for every input — and such a backend can never reach
    an orphan at all.

    A token minted here by the backend's own default probe for a pid nothing
    holds: `OWNER_ABSENT` is a proof about the owner, not a bare existence
    check. The second assertion pins that the probe's own verdict on `""`
    agrees with the inline answer above, so the two spellings of the same rule
    cannot drift apart as the probe changes.
    """
    backend = local_backend(claims)

    answer = backend.owner_liveness(an_orphan_claim())

    assert answer.liveness is Liveness.DEAD, answer
    assert answer.reason is LivenessReason.OWNER_ABSENT, answer

    probes_own = NoIdentityProbe().verdict("")
    assert probes_own.liveness is Liveness.UNKNOWN, probes_own
    assert probes_own.reason is LivenessReason.NO_TOKEN, probes_own


def test_a_recovery_pass_leaves_a_tokenless_local_claim_in_flight(tmp_path) -> None:
    """C3. The verdict as a sweep sees it: the pass reports nothing **and** the
    claim is still there afterwards.

    Both halves are needed, and the second is the one that discriminates. A
    test asserting only that the sweep authority was never asked is green
    against the defect: `RecoveringTurnRunner._abandon` asks the authority only
    on `ALIVE`, and on `DEAD` it clears the claim without asking anyone. The
    bug does not kill a process — it drops the claim of a turn that is still
    running, and the next host to look sees a turn nobody owns.
    """
    from lore_eden.execution.claims import recovering_turn_runner

    store = FileTurnClaimStore(tmp_path / "claims")
    store.claim(a_claim())
    authority = _AlwaysDead()
    watch = _LivenessWatch(local_backend(store))
    runner = recovering_turn_runner(authority, backend=watch, claims=store)

    recovered = list(runner.recover())

    assert watch.asked == ["turn-1"], "the pass never examined the claim"
    assert recovered == []
    assert store.claim_for("turn-1") is not None, "the pass dropped a live turn's claim"
    assert authority.ended == []


@posix_only
def test_a_turn_whose_token_could_not_be_minted_is_not_swept_while_it_runs(
    claims,
) -> None:
    """C4. The whole path, from a host that cannot read its own process table.

    `_mint` catches `OSError` and returns `""` on purpose — such a host must
    still be able to start a turn — and `start()` then skips the re-claim that
    would have written the label. So the running turn's claim is tokenless, and
    before this fix the *same host's* next recovery pass declared the turn it
    was itself running dead.
    """
    from lore_eden.execution.claims import recovering_turn_runner
    from lore_eden.execution.local import IDENTITY_LABEL
    from lore_eden.execution.records import TurnPayload, TurnSpec

    spawned: list = []
    backend = local_backend(
        claims, probe=_MintRefusingProbe(), spawn=_recording_spawn(spawned)
    )
    # Long-running on purpose: a sweeper only ever sees a claim in flight, and a
    # turn that had already finished would have had its claim cleared.
    spec = TurnSpec(turn_id="turn-1", argv=("/bin/sleep", "30"), idle_timeout=0.3)
    started = backend.start(spec, backend.stage(TurnPayload()))
    try:
        assert started.exit_reason is None, started.detail
        assert started.handle is not None, started.detail
        held = claims.claim_for("turn-1")
        assert held is not None, "the backend started a turn without claiming it"
        assert held.labels.get(IDENTITY_LABEL, "") == "", "the mint did not fail"

        watch = _LivenessWatch(backend)
        runner = recovering_turn_runner(_AlwaysDead(), backend=watch, claims=claims)

        recovered = list(runner.recover())

        assert watch.asked == ["turn-1"], "the pass never examined the claim"
        assert recovered == []
        assert claims.claim_for("turn-1") is not None, "the running turn lost its claim"
        assert spawned[0].poll() is None, "the turn the sweep left alone is gone"
    finally:
        if started.handle is not None:
            started.handle.terminate()


@posix_only
def test_a_sweep_in_the_spawn_plus_mint_window_leaves_a_started_turn_alone(
    claims,
) -> None:
    """C5. The window every local turn passes through, on a working probe.

    `start()` writes the claim **before** the spawn — `ExecutionBackend.start`
    requires that order — and re-claims with the token only once `_mint` has
    returned. So every local turn's claim is tokenless for the spawn-plus-mint
    window, and a sweeper admitted inside it read a correctly-started turn on a
    healthy host as dead. Measured by running a real recovery pass from inside
    the injected spawner, which is exactly where that window is.

    The pass reporting nothing is what discriminates here, not the claim
    surviving: before the fix the inner pass cleared the claim and `start()`
    then re-created it with the token, so `claim_for` is not `None` either way
    — but the turn had already been reported recovered to a caller that would
    act on it.
    """
    from lore_eden.execution.claims import recovering_turn_runner
    from lore_eden.execution.local import IDENTITY_LABEL
    from lore_eden.execution.records import TurnPayload, TurnSpec

    spawned: list = []
    runner_box: list = []
    inner_passes: list = []
    record = _recording_spawn(spawned)

    def spawn(argv, cwd, env):
        process = record(argv, cwd, env)
        inner_passes.append([held.turn_id for held in runner_box[0].recover()])
        return process

    backend = local_backend(claims, spawn=spawn)
    watch = _LivenessWatch(backend)
    runner_box.append(recovering_turn_runner(_AlwaysDead(), backend=watch, claims=claims))
    spec = TurnSpec(turn_id="turn-1", argv=("/bin/sleep", "30"), idle_timeout=0.3)
    started = backend.start(spec, backend.stage(TurnPayload()))
    try:
        assert started.exit_reason is None, started.detail
        assert started.handle is not None, started.detail
        assert watch.asked == ["turn-1"], "the pass inside the window never ran liveness"
        assert inner_passes == [[]], "a correctly-started turn was swept mid-start"
        assert claims.claim_for("turn-1") is not None, "the started turn has no claim"
        assert spawned[0].poll() is None, "the turn the sweep left alone is gone"
        held = claims.claim_for("turn-1")
        assert held is not None and held.labels.get(IDENTITY_LABEL, "") != "", (
            "the probe on this host did not mint, so the window was not the reason"
        )
    finally:
        if started.handle is not None:
            started.handle.terminate()


def test_the_owner_liveness_docstring_does_not_still_state_the_rule_it_dropped(
    claims,
) -> None:
    """C7. The sentence the defect was built on, left standing over the new code,
    is a false comment that invites the bug back.

    `local.py`'s `owner_liveness` said "A claim with no token names no process
    this host can find: the owner is absent" — the rule, stated as a fact,
    which is why a reader restoring `DEAD` here would think they were restoring
    the contract. What has to be in its place is what a reader needs to not do
    that: that a tokenless claim proves nothing, the case `_mint` reaches on
    purpose, and the failure the refusal prevents — this host's own next sweep
    abandoning the turn it is itself still running.

    Asserted on the docstring because that is where the claim is made. The twin
    is `test_recover_says_it_is_at_least_once_and_what_that_costs_a_caller`,
    which pins `recover`'s contract the same way.
    """
    from lore_eden.execution.local import LocalSubprocessBackend

    doc = " ".join((LocalSubprocessBackend.owner_liveness.__doc__ or "").split()).lower()

    assert doc, "owner_liveness has no docstring to read the rule off at all"
    for gone in (
        "names no process this host can find",
        "the owner is absent",
    ):
        assert gone not in doc, f"the docstring still states the defect: {gone!r}"
    assert "proves nothing" in doc, (
        "the docstring does not say what a tokenless claim proves: " + doc
    )
    assert "_mint" in doc and "oserror" in doc, (
        "the docstring does not name the reachable case, `_mint`'s deliberate "
        '`""` on `OSError`: ' + doc
    )
    assert "sweep" in doc and "still running" in doc, (
        "the docstring does not name the failure the refusal prevents, this "
        "host's own next sweep abandoning the turn it is still running: " + doc
    )


def a_token_from(probe_kind: str | None = None, host: str | None = None) -> str:
    """A real token with one field rewritten — another probe's, or another host's.

    Derived from a token this process actually minted rather than hand-written,
    so every other field is the shape the reader really parses and the one
    rewritten field is the only difference under test.
    """
    fields = dict(
        part.split("=", 1) for part in an_absent_pid_token().split("|")
    )
    if probe_kind is not None:
        fields["probe"] = probe_kind
    if host is not None:
        fields["host"] = host
    return "|".join(f"{key}={value}" for key, value in fields.items())


def test_a_local_token_this_host_cannot_read_is_unknown_and_not_dead(claims) -> None:
    """The same rule in the branch the criteria leave to the probe: a token that
    is *present* and unreadable is still nothing proved.

    Reachable, and by the route the ticket's path 2 names. A shared
    `FileTurnClaimStore` across a fleet hands this host tokens it did not mint:
    one from a host running a different probe parses but answers
    `MALFORMED_TOKEN` (`identity.py`'s kind check — `proc_stat` and `none` do
    not mean the same thing by `start`), and one from another machine answers
    `FOREIGN_HOST`. Both are `UNKNOWN`.

    This is the mutant the committed suite does not kill: an `elif
    answer.reason is MALFORMED_TOKEN: return DEAD` added to `owner_liveness`
    passes every criterion here while being the *same* defect one branch over
    — a sweeper ending a live owner because this host could not read the proof
    another host wrote. `UNKNOWN` refuses; it does not refuse only for the
    empty string.
    """
    from lore_eden.execution.local import IDENTITY_LABEL

    backend = local_backend(claims)

    spellings = {
        "another probe's token": a_token_from(probe_kind=ProbeKind.PROC_STAT.value),
        "another host's token": a_token_from(host="a-host-this-one-is-not"),
        "a token that does not parse at all": "not-a-token",
    }

    for spelling, token in spellings.items():
        answer = backend.owner_liveness(a_claim(labels={IDENTITY_LABEL: token}))

        assert answer.liveness is Liveness.UNKNOWN, (spelling, answer)
        assert answer.liveness is not Liveness.DEAD, (spelling, answer)
        assert answer.reason is not LivenessReason.OWNER_ABSENT, (spelling, answer)


def test_a_recovery_pass_leaves_a_turn_claimed_by_another_host_in_flight(
    tmp_path,
) -> None:
    """Path 2, end to end: the shared store, and the host that did not mint.

    A claim written by host A, read by host B over the same
    `FileTurnClaimStore`. B cannot see A's process table at all, and the token
    says so — so B's pass must report nothing and leave the claim, exactly as
    it must for a tokenless one. Both halves asserted for the reason C3 gives:
    on `DEAD` the runner clears the claim without asking the authority, so a
    test watching only the authority is green against the defect.
    """
    from lore_eden.execution.claims import recovering_turn_runner
    from lore_eden.execution.local import IDENTITY_LABEL

    store = FileTurnClaimStore(tmp_path / "claims")
    store.claim(
        a_claim(labels={IDENTITY_LABEL: a_token_from(host="the-host-that-minted-it")})
    )
    authority = _AlwaysDead()
    watch = _LivenessWatch(local_backend(store))
    runner = recovering_turn_runner(authority, backend=watch, claims=store)

    recovered = list(runner.recover())

    assert watch.asked == ["turn-1"], "the pass never examined the claim"
    assert recovered == []
    assert store.claim_for("turn-1") is not None, (
        "a host that cannot read another host's token swept its live turn"
    )
    assert authority.ended == []


# --------------------------------------------------------------------------- #
# Stand-ins
# --------------------------------------------------------------------------- #


class _AlwaysDead:
    """A sweep authority that records what it was asked to end.

    Deliberately not a `Mock`: the assertion is about what the runner decided,
    and a mock that answers anything makes every decision look the same.
    """

    def __init__(self) -> None:
        self.ended: list[str] = []

    def abandon(self, claim) -> bool:
        self.ended.append(claim.turn_id)
        return True


def started_claim(store, docker: FakeDocker):
    """Start one container turn and hand back the claim the backend wrote.

    The claim is what a sweeper reads, so every token assertion is made against
    the value that actually reaches the store rather than one a test minted.
    """
    from lore_eden.execution.records import TurnPayload, TurnSpec

    backend = container_backend(store, docker)
    # Long-running on purpose: the claim is read while the turn is still in
    # flight, which is the only state a sweeper ever sees one in. A turn that has
    # already finished has had its claim cleared, and the assertion would then be
    # about an absence.
    spec = TurnSpec(turn_id="turn-1", argv=("/bin/sleep", "30"), idle_timeout=0.3)
    started = backend.start(spec, backend.stage(TurnPayload()))
    assert started.handle is not None, started.detail
    held = store.claim_for("turn-1")
    started.handle.terminate()
    assert held is not None, "the backend started a turn without claiming it"
    return held


class _UnprovableBackend:
    """A backend that can never prove its owner dead — the `UNKNOWN` path."""

    backend_id = "unprovable"

    def owner_liveness(self, claim) -> LivenessAnswer:
        return LivenessAnswer(
            liveness=Liveness.UNKNOWN,
            reason=LivenessReason.IDENTITY_UNPROVABLE,
            probed_at=datetime.now(timezone.utc),
            detail="no probe on this host",
        )


def _recording_spawn(spawned: list):
    """`spawn_child`, with the child process kept so a test can ask if it lives.

    The real spawner, not a fake one: the assertion is that a running turn is
    still running after a sweep, and a fake process is alive by construction.
    """
    from lore_eden.execution.local import spawn_child

    def spawn(argv, cwd, env):
        process = spawn_child(argv, cwd, env)
        spawned.append(process)
        return process

    return spawn


class _AliveForAnyToken:
    """A probe that answers `ALIVE` for every token, the empty one included.

    Deliberately wrong, as an instrument: a backend that answered a tokenless
    claim by delegating to `self._probe.verdict("")` would answer `ALIVE` here.
    `probe` is a constructor argument, so a probe like this is a caller's to
    pass and the tokenless answer has to hold without it.
    """

    kind = ProbeKind.NONE

    def __init__(self) -> None:
        self.asked: list[str | None] = []

    def available(self) -> bool:
        return True

    def mint(self, pid: int) -> str:
        return f"probe=alive|pid={pid}"

    def verdict(self, identity_token: str | None) -> LivenessAnswer:
        self.asked.append(identity_token)
        return LivenessAnswer(
            liveness=Liveness.ALIVE,
            reason=LivenessReason.IDENTITY_MATCHED,
            probed_at=datetime.now(timezone.utc),
            detail="alive for anything, including nothing",
        )

    def memoised(self):
        return contextlib.nullcontext()


class _MintRefusingProbe:
    """A host that cannot read its own process table: `mint` raises `OSError`.

    The reachable case `_mint` catches on purpose. `verdict` is the default
    probe's own, so the claim this produces is read by the rule that really
    reads it rather than by a second answer written here.
    """

    kind = ProbeKind.NONE

    def __init__(self) -> None:
        self.minted: list[int] = []

    def available(self) -> bool:
        return True

    def mint(self, pid: int) -> str:
        self.minted.append(pid)
        raise OSError("this host cannot read its own process table")

    def verdict(self, identity_token: str | None) -> LivenessAnswer:
        return NoIdentityProbe().verdict(identity_token)

    def memoised(self):
        return contextlib.nullcontext()


class _LivenessWatch:
    """A real backend, plus which claims a recovery pass examined.

    "The pass reported nothing" has two readings — the sweeper was refused
    admission and never looked, or it looked and refused to sweep — and only
    the second is the behaviour under test. A refused pass records nothing
    here, so the absence that matters is distinguishable from the absence that
    does not. Everything else is the real backend's.
    """

    def __init__(self, inner) -> None:
        self._inner = inner
        self.asked: list[str] = []

    @property
    def backend_id(self) -> str:
        return self._inner.backend_id

    def owner_liveness(self, claim) -> LivenessAnswer:
        self.asked.append(claim.turn_id)
        return self._inner.owner_liveness(claim)

    def __getattr__(self, name: str):  # pragma: no cover - plain delegation
        return getattr(self._inner, name)
