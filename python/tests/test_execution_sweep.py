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
        store.claim(a_claim())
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
        store.claim(a_claim())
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
