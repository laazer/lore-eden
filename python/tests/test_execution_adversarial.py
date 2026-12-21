"""What the seven execution-backend suites would let through.

The `test-break` stage, run `run_6c2411`, against the suites committed at
`355b409`. Everything here is aimed at an implementation that **passes those
suites and is still wrong**, so each class names the test it hardens and the
defect that survives without it. Nothing here restates a criterion the existing
files already drive; where a test below overlaps one of theirs, it is because
theirs cannot fail for the reason it is named after.

The eight holes, in the order the classes appear:

1. **"Importing the package starts no process" is not measured.**
   `test_execution_packaging.py::…::test_importing_the_package_starts_no_process`
   imports the package and asserts `records` is in `sys.modules` and `stderr` is
   empty. A module that ran `subprocess.run(["true"])` at import satisfies both.
   `test_execution_sweep.py::…::test_a_fresh_interpreter_importing_the_package_starts_nothing`
   does better — it patches `subprocess.Popen` — but `os.posix_spawn`,
   `os.fork` and `os.system` walk straight past it. An audit hook sees all of
   them.
2. **"Teardown asks then insists" is proved against a turn that dies when asked.**
   `test_execution_turns.py::TestTeardown` drives `fake_agent.py quiet`, which
   has no handler and so exits on the `SIGTERM`. A supervisor that asks and never
   escalates passes every assertion in that class. The new `stubborn` mode
   refuses the ask, so only a `SIGKILL` ends the turn — which is what AC19 says
   happens.
3. **The resume cap's position is unpinned.** `test_going_over_the_cap_is_refused_and_recorded_as_exhaustion`
   spends ten attempts without checking any of them, then asserts the eleventh
   call is `EXHAUSTED`. A cap that bit at 11, at 20 or at 100 passes it. D9 names
   a number; this pins where it bites.
4. **Every `ExitReason.LOST` assertion is missing its control.** AC25 has two
   tests that an unclassifiable docker outcome is `LOST` and none that a
   *classifiable* one is not. A `ContainerBackend` answering `LOST`
   unconditionally passes both, plus `test_the_exit_code_is_read_from_inspect_and_not_from_the_run`
   (which reads `handle.returncode`, not the reason).
5. **`docker create --rm` is the measured trap with no test.** The context stage
   measured that `--rm` leaves `docker inspect` unable to read the exit code —
   which turns D3's "the result comes from inspect by id" into *every turn is
   `LOST`*. No suite forbids it. Its pairing: forbidding `--rm` means the backend
   owes an explicit `rm`, or every run leaks a container.
6. **The flag bans are exact-match only.** `--mount`/`-v`/`--volume`/`--name` are
   checked with `in call.argv`, so `--mount=type=bind,…`, `--volume=/a:/b`,
   `-v/a:/b` and `--name=turn-1` all satisfy AC23 and AC24 while doing the thing
   those criteria forbid.
7. **The guarded write is never raced.** `test_execution_claims.py`'s own
   docstring cites the measurement that settled the interface — 70 of 80
   increments lost to read-then-write — and then tests `claim` and
   `begin_attempt` from one process only. `admit_sweeper` is the one operation
   driven from two real processes, and it is not the one a turn depends on.
8. **`read_line`/`write_line`'s conventions are type-checked and never driven.**
   D5's three answers and AC12's `False`-rather-than-raise are asserted against
   `TurnHandle`'s *annotations* in `test_execution_packaging.py`. A `LocalTurnHandle`
   returning `None` for a timeout — the exact mistake AC8's docstring test is
   worried about — passes every suite, because no test reads past end-of-stream
   or writes to a turn that has gone.

Plus four input-shape classes the matrix asks for and no suite covers: a
`turn_id` that is not a safe filename (the file store names records after it), a
store directory holding the `.tmp` the suites' own "died before the rename" case
leaves behind, a payload key that is a path, and annotations nested one level
deeper than `typing.get_args` reaches.

Imports are inside the tests on purpose. The behavioural suites import
`lore_eden.execution` at module scope and so error as a file; the point of this
one is that each hole is individually visible to whoever implements the package.
"""

from __future__ import annotations

import enum
import os
import subprocess
import sys
import textwrap
import time
import typing
from dataclasses import dataclass
from pathlib import Path

import pytest
from execution_fakes import FakeDocker, agent_argv, container_backend, local_backend

PACKAGE = Path(__file__).resolve().parents[1] / "lore_eden" / "execution"
PYTHON_ROOT = Path(__file__).resolve().parents[1]

posix_only = pytest.mark.skipif(os.name != "posix", reason="needs real OS processes")

#: `test_execution_turns.py`'s number, so a failure here and a failure there mean
#: the same thing. Raised with it from 0.3s by the implement stage — see the
#: note on that constant: a 0.3s budget is shorter than a fresh CPython
#: interpreter's worst measured startup on a loaded machine, so it fires on
#: turns that were merely starting.
IDLE = 1.5

#: How long a teardown may take before "it insisted" is not a fair reading. The
#: existing suite allows 20s for the same claim.
TEARDOWN_BUDGET = 20.0

#: How long the multi-process races may take before they are called a hang.
RACE_TIMEOUT = 60.0

#: Six, matching `supervision/file_store.py`'s own suite. Under the cap of ten,
#: so the attempt race cannot be answered by exhaustion instead of by locking.
RACERS = 6

MODULE_NAMES = (
    "lore_eden.execution",
    "lore_eden.execution.records",
    "lore_eden.execution.protocols",
    "lore_eden.execution.supervisor",
    "lore_eden.execution.local",
    "lore_eden.execution.container",
    "lore_eden.execution.claims",
    "lore_eden.execution.claim_stores",
)


# --------------------------------------------------------------------------- #
# 1. AC44 - the import really is inert, measured by an audit hook
# --------------------------------------------------------------------------- #


#: Every audited way a CPython process can start another one, plus the socket
#: connect a backend reaching a daemon at import would need. `subprocess.Popen`
#: is the one the existing probe patches; the rest are the ways around it.
SPAWN_PROBE = r'''
import sys

WATCHED = (
    "subprocess.Popen",
    "os.fork",
    "os.forkpty",
    "os.posix_spawn",
    "os.posix_spawnp",
    "os.system",
    "os.exec",
    "os.spawn",
    "pty.spawn",
    "socket.connect",
)
seen = []


def hook(event, args):
    if event in WATCHED:
        seen.append(event)


sys.addaudithook(hook)

mode = sys.argv[1]
for name in sys.argv[2:]:
    __import__(name)

if mode == "control":
    import subprocess

    subprocess.run([sys.executable, "-c", "pass"], check=True)

print(",".join(sorted(set(seen))) or "quiet")
'''


def run_spawn_probe(mode: str, *modules: str) -> str:
    """The audit-hook probe, in a fresh interpreter, over the modules named.

    The modules are arguments rather than baked in so the control below can be
    pointed at a module that exists **before** this change and after it. A control
    that cannot run until the implementation does is no control over it.
    """
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, "-c", SPAWN_PROBE, mode, *modules],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=environment,
        timeout=RACE_TIMEOUT,
        check=False,
    )
    assert result.returncode == 0, f"the probe failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout.strip().splitlines()[-1]


class TestTheImportIsInertAndItIsMeasured:
    def test_importing_every_module_raises_no_spawn_audit_event(self) -> None:
        """AC44. The existing probe asserts `records` is in `sys.modules` and
        `stderr` is empty, which a module that spawned at import also satisfies;
        the sweep file's probe patches `subprocess.Popen` and so cannot see
        `os.posix_spawn`, `os.fork` or `os.system`. An audit hook is handed every
        one of them by the interpreter, so the absence is measured rather than
        assumed from a quiet exit."""
        assert run_spawn_probe("measure", *MODULE_NAMES) == "quiet"

    def test_the_probe_sees_a_spawn_when_there_is_one(self) -> None:
        """The control, and green on both sides of this change: the same probe,
        the same hook, with one deliberate `subprocess.run` after the imports.
        Without it "quiet" above is satisfied by a hook that was never called.

        Pointed at `supervision.identity` rather than at `execution`, so it runs
        today: a control that cannot be green until the implementation exists
        cannot tell anyone whether the probe works."""
        answer = run_spawn_probe("control", "lore_eden.supervision.identity")

        assert "subprocess.Popen" in answer, answer


# --------------------------------------------------------------------------- #
# 2. AC19 - a turn that refuses the ask
# --------------------------------------------------------------------------- #


@dataclass
class Harness:
    """One backend and its cleanup — `test_execution_turns.py`'s, shortened.

    Rebuilt here rather than imported so a failure in this file names a hole in
    the suite rather than a change to that file's fixture.
    """

    name: str
    backend: object
    docker: FakeDocker | None = None

    def supervisor(self, *args: str, **kwargs):
        from lore_eden.execution.supervisor import TurnSupervisor

        kwargs.setdefault("idle_timeout", IDLE)
        return TurnSupervisor(backend=self.backend, argv=agent_argv(*args), **kwargs)

    def close(self) -> None:
        if self.docker is not None:
            self.docker.close()


@pytest.fixture(params=["local", "container"])
def harness(request):
    from lore_eden.execution.claim_stores import InMemoryTurnClaimStore

    claims = InMemoryTurnClaimStore()
    if request.param == "local":
        built = Harness("local", local_backend(claims))
    else:
        docker = FakeDocker()
        built = Harness("container", container_backend(claims, docker), docker)
    yield built
    built.close()


class TestTeardownInsistsOnATurnThatRefusesTheAsk:
    def test_a_turn_that_ignores_the_terminate_is_gone_when_the_run_returns(
        self, harness: Harness
    ) -> None:
        """AC19/C4. The existing teardown class drives `fake_agent.py quiet`,
        which installs no handler and therefore exits on the `SIGTERM` — so a
        supervisor that asks and never escalates passes all four of its tests.
        `stubborn` ignores `SIGTERM`, `SIGINT` and `SIGHUP`, so "asks **then
        insists**" is the only behaviour that ends this turn."""
        handles: list[object] = []

        result = harness.supervisor("stubborn", "120").run(on_started=handles.append)

        from lore_eden.execution.records import TimeoutKind

        assert result.timed_out is TimeoutKind.IDLE
        assert handles, "the turn never started, so nothing was torn down"
        assert handles[0].returncode is not None, (
            "the turn ignored the ask and outlived the run: teardown asked and "
            "never insisted"
        )

    def test_insisting_does_not_take_longer_than_the_run_is_allowed(
        self, harness: Harness
    ) -> None:
        """AC19. The other half: a teardown that waits for a turn that will never
        exit is indistinguishable from no teardown at all from the caller's side —
        the run simply does not come back."""
        started = time.monotonic()

        harness.supervisor("stubborn", "120").run()

        assert time.monotonic() - started < TEARDOWN_BUDGET, "teardown did not insist"

    @posix_only
    def test_a_stubborn_turn_leaves_no_process_behind(self, harness: Harness) -> None:
        """AC19. `returncode is not None` is satisfied by a handle that read a
        status for a process still running under a different parent. This asks the
        OS: every child the backend started is unwaitable afterwards, which is the
        observable form of "the turn is gone"."""
        harness.supervisor("stubborn", "120").run()

        if harness.docker is not None:
            for child in harness.docker.children:
                assert child.poll() is not None, "a container's child is still running"


# --------------------------------------------------------------------------- #
# 3. AC36/D9 - where the cap actually bites
# --------------------------------------------------------------------------- #


NOON_ARGS = {"backend_id": "local", "owner_token": "owner-a"}


def a_claim(turn_id: str = "turn-1", **overrides):
    # `timezone.utc` rather than the `datetime.UTC` alias ruff prefers:
    # `requires-python = ">=3.10"` and the alias is 3.11. The sibling suites
    # spell it the same way.
    from datetime import datetime, timezone

    from lore_eden.execution.records import TurnClaim

    fields = {
        "turn_id": turn_id,
        "claimed_at": datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc),  # noqa: UP017
        **NOON_ARGS,
        **overrides,
    }
    return TurnClaim(**fields)


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    from lore_eden.execution.claim_stores import (
        FileTurnClaimStore,
        InMemoryTurnClaimStore,
    )

    if request.param == "memory":
        yield InMemoryTurnClaimStore()
    else:
        yield FileTurnClaimStore(tmp_path / "claims")


class TestTheCapBitesAtTheNumberItNames:
    def test_the_tenth_run_is_the_last_one(self, store) -> None:
        """AC36/D9. `test_going_over_the_cap_is_refused_and_recorded_as_exhaustion`
        spends ten attempts without looking at any of them and then asserts the
        eleventh call is refused — which a cap of 11, of 20 or of 100 also
        satisfies. A fresh claim is attempt 1 (the suite's own
        `test_a_fresh_claim_starts_at_one_attempt`), so ten runs means nine
        resumes are allowed and the tenth is not. That boundary is the criterion."""
        from lore_eden.execution.claims import MAX_RESUME_ATTEMPTS
        from lore_eden.execution.records import ClaimOutcome

        store.claim(a_claim())
        outcomes = [
            store.begin_attempt("turn-1", owner_token="owner-a")
            for _ in range(MAX_RESUME_ATTEMPTS)
        ]

        allowed = outcomes[: MAX_RESUME_ATTEMPTS - 1]
        assert all(outcome is ClaimOutcome.CLAIMED for outcome in allowed), outcomes
        assert outcomes[-1] is ClaimOutcome.EXHAUSTED, (
            f"resume {MAX_RESUME_ATTEMPTS} was allowed, so the cap is not "
            f"{MAX_RESUME_ATTEMPTS} runs"
        )

    def test_the_count_stops_climbing_once_it_is_exhausted(self, store) -> None:
        """AC36. A counter that keeps incrementing after the refusal makes the
        number a host reads meaningless, and an `attempts` that climbs for ever is
        a scheduler that cannot tell a turn refused once from one refused a
        thousand times."""
        from lore_eden.execution.claims import MAX_RESUME_ATTEMPTS
        from lore_eden.execution.records import ClaimOutcome

        store.claim(a_claim())
        for _ in range(MAX_RESUME_ATTEMPTS + 5):
            store.begin_attempt("turn-1", owner_token="owner-a")

        held = store.claim_for("turn-1")
        assert held is not None
        assert held.attempts <= MAX_RESUME_ATTEMPTS, held.attempts
        assert (
            store.begin_attempt("turn-1", owner_token="owner-a") is ClaimOutcome.EXHAUSTED
        )

    def test_an_exhausted_turn_is_still_refused_after_the_store_is_reopened(
        self, tmp_path
    ) -> None:
        """AC36. The exhaustion is durable or it is advice: a host that restarts
        and re-reads the store must not get ten more runs."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore
        from lore_eden.execution.claims import MAX_RESUME_ATTEMPTS
        from lore_eden.execution.records import ClaimOutcome

        first = FileTurnClaimStore(tmp_path / "claims")
        first.claim(a_claim())
        for _ in range(MAX_RESUME_ATTEMPTS):
            first.begin_attempt("turn-1", owner_token="owner-a")

        second = FileTurnClaimStore(tmp_path / "claims")

        assert (
            second.begin_attempt("turn-1", owner_token="owner-a") is ClaimOutcome.EXHAUSTED
        )


# --------------------------------------------------------------------------- #
# 4. AC24/AC25 - the control the LOST assertions do not have
# --------------------------------------------------------------------------- #


def a_spec(*args: str, **overrides):
    from lore_eden.execution.records import TurnSpec

    fields = {
        "turn_id": "turn-1",
        "argv": tuple(agent_argv(*args)),
        "idle_timeout": IDLE,
        **overrides,
    }
    return TurnSpec(**fields)


def supervised(backend, *args: str):
    from lore_eden.execution.supervisor import TurnSupervisor

    return TurnSupervisor(
        backend=backend, argv=agent_argv(*args), idle_timeout=IDLE
    ).run()


class TestAClassifiableContainerOutcomeIsNotLost:
    """The pairing AC25 is missing.

    `test_an_unreadable_inspect_is_lost_rather_than_a_clean_exit` and
    `test_an_unrecognised_outcome_is_lost_even_when_it_exits_zero` are both
    satisfied by a backend that answers `ExitReason.LOST` for every container it
    ever sees — and the third test in that class reads `handle.returncode`, not
    the reason. Without these three, "unrecognised is LOST" is unfalsifiable.
    """

    def test_a_container_that_exited_cleanly_is_not_reported_as_lost(self, tmp_path) -> None:
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import ExitReason

        docker = FakeDocker(inspect_state="exited", inspect_exit_code=0)
        try:
            result = supervised(container_backend(InMemoryTurnClaimStore(), docker), "ok")

            assert result.exit_reason is not ExitReason.LOST, (
                "a clean container exit is reported as lost, so every LOST "
                "assertion in test_execution_container.py measures nothing"
            )
            assert result.returncode == 0
        finally:
            docker.close()

    def test_an_ordinary_nonzero_exit_keeps_its_own_code(self, tmp_path) -> None:
        """A failing agent is a turn that ran, not a turn that was lost: a host
        acting on `LOST` resumes, and resuming a turn that genuinely failed is the
        crash-loop criterion 9 exists to stop."""
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import ExitReason

        docker = FakeDocker(inspect_state="exited", inspect_exit_code=7)
        try:
            result = supervised(container_backend(InMemoryTurnClaimStore(), docker), "ok")

            assert result.returncode == 7
            assert result.exit_reason is not ExitReason.LOST
        finally:
            docker.close()

    def test_a_container_the_daemon_killed_is_a_real_exit_and_not_a_loss(self) -> None:
        """128+9. An OOM-killed container has a perfectly readable exit code, and
        reading it as unclassifiable hides the one fault an operator can act on."""
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import ExitReason

        docker = FakeDocker(inspect_state="exited", inspect_exit_code=137)
        try:
            result = supervised(container_backend(InMemoryTurnClaimStore(), docker), "ok")

            assert result.returncode == 137
            assert result.exit_reason is not ExitReason.LOST
        finally:
            docker.close()


# --------------------------------------------------------------------------- #
# 5, 6. The create argv - the measured trap, and the flag spellings
# --------------------------------------------------------------------------- #


#: Every spelling of a bind mount, as a prefix. `test_execution_container.py`
#: checks membership, so the `=` forms — which is how docker's own documentation
#: writes `--mount` — satisfy AC23 while mounting.
MOUNT_PREFIXES = ("--mount", "--volume", "--tmpfs", "--volumes-from", "-v")


def docker_argv(docker: FakeDocker, verb: str) -> tuple[str, ...]:
    matching = [call.argv for call in docker.calls if call.verb == verb]
    assert matching, f"the backend never ran `docker {verb}`: {[c.argv for c in docker.calls]}"
    return matching[0]


def drive(handle, *, timeout: float = 0.2) -> None:
    assert handle is not None, "the turn never started"
    while True:
        if handle.read_line(timeout) is None:
            return


class TestTheCreateArgvDoesNotDefeatTheInspect:
    @pytest.fixture
    def started(self):
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import TurnPayload

        docker = FakeDocker()
        backend = container_backend(InMemoryTurnClaimStore(), docker)
        try:
            handle = backend.start(a_spec("ok"), backend.stage(TurnPayload())).handle
            if handle is not None:
                drive(handle)
            yield docker, handle
        finally:
            docker.close()

    def test_create_does_not_ask_the_daemon_to_remove_the_container(self, started) -> None:
        """D3's precondition, measured by the `context` stage and tested nowhere:
        `docker create --rm` is accepted and then **`docker inspect` cannot read
        the exit code**, because the container is gone the moment it exits. D3
        says the result comes from inspect by id — so with `--rm` every single
        turn becomes `ExitReason.LOST`, and no fake catches it, because a fake has
        no daemon doing the removing."""
        docker, _handle = started
        create = docker_argv(docker, "create")

        offenders = [token for token in create if token == "--rm" or token.startswith("--rm=")]
        assert offenders == [], f"{offenders} in {create}: inspect cannot read an exit code"

    def test_the_container_is_removed_once_its_result_has_been_read(self, started) -> None:
        """The pairing, and the cost of the test above: a backend that may not use
        `--rm` owes an explicit removal, or every turn leaks a container on the
        host until somebody prunes. Ordered against the inspect, because removing
        first is `--rm` with extra steps."""
        docker, _handle = started

        assert "docker rm" in docker.events, (
            f"nothing removed the container: {docker.events}. Without --rm (above) "
            "a turn leaks a container per run."
        )
        assert docker.events.index("docker inspect") < docker.events.index("docker rm"), (
            f"the container was removed before its exit code was read: {docker.events}"
        )

    def test_the_removal_names_the_container_by_id(self, started) -> None:
        """D2. A name is reusable the moment the container is removed, so a
        removal by name can remove somebody else's container."""
        docker, _handle = started

        assert docker.container_id in docker_argv(docker, "rm")


class TestTheFlagBansSurviveTheEqualsSpelling:
    @pytest.fixture
    def calls(self):
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import TurnPayload

        docker = FakeDocker()
        backend = container_backend(InMemoryTurnClaimStore(), docker)
        try:
            backend.start(a_spec("ok"), backend.stage(TurnPayload()))
            yield docker
        finally:
            docker.close()

    def test_no_bind_mount_reaches_the_argv_in_any_spelling(self, calls) -> None:
        """AC23. `assert flag not in call.argv` is what the existing suite does,
        so `--mount=type=bind,src=/host,dst=/work` — docker's own documented
        spelling — passes it while mounting the caller's filesystem into the
        container, which is the single assumption criterion 6 removes."""
        for call in calls.calls:
            for token in call.argv:
                offending = [
                    prefix
                    for prefix in MOUNT_PREFIXES
                    if token == prefix or token.startswith(prefix + "=")
                    or (prefix == "-v" and token.startswith("-v") and token != "-version")
                ]
                assert offending == [], f"{token!r} in {call.argv}"

    def test_no_container_is_addressed_by_name_in_any_spelling(self, calls) -> None:
        """AC24/D2. `--name=turn-1` satisfies `assert "--name" not in call.argv`
        and reintroduces exactly the reusable identifier D2 forbids."""
        for call in calls.calls:
            for token in call.argv:
                assert token != "--name", call.argv
                assert not token.startswith("--name="), call.argv


# --------------------------------------------------------------------------- #
# 7. The guarded write, raced from real processes
# --------------------------------------------------------------------------- #


CLAIMER = """
import sys, time
from datetime import datetime, timezone
from pathlib import Path
from lore_eden.execution.claim_stores import FileTurnClaimStore
from lore_eden.execution.records import TurnClaim

root, owner, go, operation = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
store = FileTurnClaimStore(root)
# A two-sided barrier: say we are here, then wait for the parent's go, so all
# six writes genuinely overlap. A race whose halves do not overlap proves nothing
# about the guard, and a parent that simply slept would be racing the slowest
# interpreter start on the machine.
go.with_name(go.name + "-" + owner).write_text("here", encoding="utf-8")
deadline = time.monotonic() + 30.0
while not go.exists() and time.monotonic() < deadline:
    time.sleep(0.005)

if operation == "claim":
    outcome = store.claim(
        TurnClaim(
            turn_id="turn-raced",
            backend_id="local",
            owner_token=owner,
            claimed_at=datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc),
        )
    )
else:
    outcome = store.begin_attempt("turn-raced", owner_token="owner-a")
print(getattr(outcome, "name", outcome))
"""


def race(root: Path, go: Path, operation: str) -> list[str]:
    children = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                textwrap.dedent(CLAIMER),
                str(root),
                f"owner-{index}",
                str(go),
                operation,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=PYTHON_ROOT,
        )
        for index in range(RACERS)
    ]
    waiting = time.monotonic() + RACE_TIMEOUT
    while time.monotonic() < waiting:
        if len(list(go.parent.glob(go.name + "-owner-*"))) == RACERS:
            break
        time.sleep(0.01)
    else:  # pragma: no cover - a child that never started is a harness failure
        raise AssertionError("not every racer reached the barrier")
    go.write_text("go", encoding="utf-8")
    answers = []
    for child in children:
        stdout, stderr = child.communicate(timeout=RACE_TIMEOUT)
        assert child.returncode == 0, stderr
        answers.append(stdout.strip())
    return answers


@posix_only
class TestTheGuardedWriteHoldsAcrossRealProcesses:
    """`test_execution_claims.py`'s docstring cites the measurement that chose
    this interface — 70 of 80 increments lost to read-then-write against 80 of 80
    as one guarded update — and then exercises `claim` and `begin_attempt` from a
    single process, where a read-then-write implementation passes every
    assertion. `admit_sweeper` is the only operation that suite races, and it is
    not the one a turn's durability rests on.
    """

    def test_six_real_processes_claiming_one_turn_admit_exactly_one(self, tmp_path) -> None:
        """AC29/AC33. Two hosts starting the same turn is the case the claim
        exists for; a store that read, compared and then wrote lets both through
        and the turn runs twice."""
        root = tmp_path / "claims"
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        FileTurnClaimStore(root)

        answers = race(root, tmp_path / "go", "claim")

        assert answers.count("CLAIMED") == 1, answers
        assert sorted(set(answers) - {"CLAIMED"}) == ["HELD_BY_OTHER"], answers
        held = FileTurnClaimStore(root).claim_for("turn-raced")
        assert held is not None
        assert held.attempts == 1, "a refused claim spent an attempt"

    def test_no_attempt_is_lost_when_six_real_processes_resume_at_once(
        self, tmp_path
    ) -> None:
        """AC34/AC36. The counter is the crash-loop brake, so a lost increment is
        a turn that gets more runs than the cap allows — and the loss only appears
        under contention, which is why it is raced rather than looped. Six racers
        from a fresh claim of 1 lands at 7, under the cap of 10, so exhaustion
        cannot stand in for the lock."""
        root = tmp_path / "claims"
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        FileTurnClaimStore(root).claim(a_claim("turn-raced"))

        answers = race(root, tmp_path / "go", "attempt")

        assert answers.count("CLAIMED") == RACERS, answers
        held = FileTurnClaimStore(root).claim_for("turn-raced")
        assert held is not None
        assert held.attempts == RACERS + 1, (
            f"{held.attempts} after {RACERS} concurrent resumes from 1: "
            "increments were lost to a read-then-write"
        )


# --------------------------------------------------------------------------- #
# 8. D5/AC12 - the sentinels, driven rather than annotated
# --------------------------------------------------------------------------- #


class TestTheHandleKeepsItsThreeAnswers:
    """D5's convention is asserted against `TurnHandle.read_line`'s *annotation*
    and its docstring (`test_execution_packaging.py::TestTheTurnHandleSeam`), and
    `str | None` cannot distinguish `""` from a line. So a handle that answered
    `None` on a timeout — the exact mistake that docstring test is written to
    prevent — passes every suite, and every idle budget becomes an end-of-stream.
    Driven here against both implementations.
    """

    @pytest.fixture
    def handle(self, request, harness: Harness):
        from lore_eden.execution.records import TurnPayload

        staged = harness.backend.stage(TurnPayload())
        started = harness.backend.start(a_spec(*request.param), staged)
        assert started.handle is not None, started.detail
        yield started.handle
        started.handle.terminate()

    @pytest.mark.parametrize("handle", [("quiet", "30")], indirect=True)
    def test_nothing_within_the_timeout_is_the_empty_string_and_not_the_end(
        self, handle
    ) -> None:
        """D5. `None` means end-of-stream and nothing else does. A handle that
        returns `None` for a timeout makes the supervisor stop reading a turn that
        is merely slow, and report it as finished.

        The first read drains the line `fake_agent.py` emits before it reads its
        mode at all — its `init` event, which every mode announces and which
        `test_agent_bridge.py` reads the session id out of. Added by the
        implement stage: as written this test read once and asserted `""`, so it
        was measuring that the init line had not arrived yet rather than what a
        timeout answers. The claim is unchanged; `quiet 30` says nothing for
        thirty seconds *after* that line, which is the silence being timed.
        """
        assert handle.read_line(5.0), "the turn emitted nothing at all"

        answer = handle.read_line(0.2)

        assert answer == "", f"a timeout answered {answer!r} rather than the empty string"
        assert answer is not None

    @pytest.mark.parametrize("handle", [("ok",)], indirect=True)
    def test_the_end_of_the_stream_keeps_answering_the_end(self, handle) -> None:
        """D5. Asked again after end-of-stream the answer does not change: the
        deadline loop calls `read_line` once per iteration and a handle that
        answered `""` after `None` would spin until the hard cap on a turn that
        finished instantly."""
        while handle.read_line(1.0) is not None:
            pass

        assert handle.read_line(0.1) is None
        assert handle.read_line(0.1) is None

    @pytest.mark.parametrize("handle", [("quiet", "30")], indirect=True)
    def test_a_zero_timeout_is_a_poll_rather_than_an_error(self, handle) -> None:
        """The boundary. `timeout` is a float with no stated floor, and the
        supervisor computes it from two deadlines — so it reaches zero on the
        iteration the budget runs out, and raising there turns a timeout into a
        traceback."""
        assert handle.read_line(0.0) in ("", None)

    @pytest.mark.parametrize("handle", [("ok",)], indirect=True)
    def test_writing_to_a_turn_that_has_gone_answers_false(self, handle) -> None:
        """AC12. Checked as a return annotation and never driven. The case is the
        one `PermissionBridge._flush`'s docstring already names: the agent died
        between the request and the answer, and a `BrokenPipeError` out of the
        read loop reports the wrong cause for the run."""
        while handle.read_line(1.0) is not None:
            pass

        assert handle.write_line('{"type": "control_response"}') is False

    @pytest.mark.parametrize("handle", [("ok",)], indirect=True)
    def test_closing_stdin_twice_is_not_a_failure(self, handle) -> None:
        """AC19. Recovery is at-least-once, so a teardown can genuinely run
        twice; and the bridge closes stdin on a turn the supervisor may already
        have torn down."""
        handle.close_stdin()
        handle.close_stdin()

    @pytest.mark.parametrize("handle", [("ok",)], indirect=True)
    def test_draining_errors_answers_a_string_even_when_there_were_none(
        self, handle
    ) -> None:
        """`drain_errors` feeds `TurnResult.stderr`; a `None` from the quiet path
        becomes a `TypeError` in whatever concatenates it, on the one run that had
        nothing to report."""
        while handle.read_line(1.0) is not None:
            pass

        assert isinstance(handle.drain_errors(), str)

    @pytest.mark.parametrize("handle", [("quiet", "30")], indirect=True)
    def test_terminating_twice_is_not_a_failure(self, handle) -> None:
        """Asserted for the container backend only
        (`test_a_teardown_against_a_container_that_is_gone_is_not_a_failure`).
        The local handle has the same obligation: the supervisor insists after it
        asks, and a second `terminate` on a reaped child must not raise."""
        handle.terminate()
        handle.terminate()


# --------------------------------------------------------------------------- #
# The input shapes no suite covers
# --------------------------------------------------------------------------- #


#: Ids that are not safe filenames. `FileTurnClaimStore` names its records after
#: the turn, and nothing in `test_execution_claims.py` hands it anything but
#: `turn-1`.
UNSAFE_IDS = ("../escaped", "a/b", "/absolute", ".", "..", "with space", "näme", "a:b")


class TestATurnIdIsNotAFilename:
    def test_an_id_that_looks_like_a_path_cannot_write_outside_the_store(
        self, tmp_path
    ) -> None:
        """A `turn_id` is a caller's string — `stage_runner` builds it from a
        ticket and a stage — and the file store names records after it. `../`
        in one is a claim written outside the directory a sweeper reads: the turn
        is then invisible to recovery, and the write lands somewhere nobody
        swept."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        store = FileTurnClaimStore(root)
        outside_before = outside(tmp_path, root)

        store.claim(a_claim("../escaped"))

        assert outside(tmp_path, root) == outside_before, (
            "the claim was written outside the store directory"
        )

    @pytest.mark.parametrize("turn_id", UNSAFE_IDS)
    def test_an_unsafe_id_still_round_trips_as_itself(self, tmp_path, turn_id: str) -> None:
        """The pairing: refusing to write it outside is not the same as storing
        it. A store that silently normalises the id answers a sweeper about a turn
        nobody named."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        store = FileTurnClaimStore(tmp_path / "claims")

        store.claim(a_claim(turn_id))
        held = store.claim_for(turn_id)

        assert held is not None, f"{turn_id!r} was not readable back"
        assert held.turn_id == turn_id
        assert turn_id in {item.turn_id for item in store.claims()}

    def test_ids_that_differ_only_in_their_unsafe_characters_stay_distinct(
        self, tmp_path
    ) -> None:
        """A store that sanitises by replacement collapses these four into one,
        and two different turns then share a claim: the second host is told the
        turn is already in flight and the first is cleared by somebody else's
        teardown."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore
        from lore_eden.execution.records import ClaimOutcome

        store = FileTurnClaimStore(tmp_path / "claims")
        variants = ("a/b", "a_b", "a:b", "a b")

        for turn_id in variants:
            assert store.claim(a_claim(turn_id)) is ClaimOutcome.CLAIMED, turn_id

        assert {item.turn_id for item in store.claims()} == set(variants)

    def test_an_id_too_long_for_a_filename_is_still_storable(self, tmp_path) -> None:
        """255 bytes is the per-component limit on every filesystem this runs on,
        so an id built from a ticket slug and a stage and a timestamp reaches it.
        A store that uses the id verbatim raises `OSError` from inside `claim()` —
        at the one moment the turn has started and nothing has recorded it."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore
        from lore_eden.execution.records import ClaimOutcome

        store = FileTurnClaimStore(tmp_path / "claims")
        long_id = "turn-" + "x" * 600

        assert store.claim(a_claim(long_id)) is ClaimOutcome.CLAIMED
        held = store.claim_for(long_id)
        assert held is not None
        assert held.turn_id == long_id

    def test_an_empty_owner_token_cannot_clear_a_held_claim(self, tmp_path) -> None:
        """The ownership comparison is the whole of the interface, and `""` is
        what a caller that forgot to mint a token passes. A store treating a
        falsy token as "no owner given, allow it" lets any host clear any turn."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        store = FileTurnClaimStore(tmp_path / "claims")
        store.claim(a_claim())

        assert store.clear("turn-1", owner_token="", terminal="done") is False
        assert store.claim_for("turn-1") is not None


def outside(tmp_path: Path, root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(tmp_path))
        for path in tmp_path.rglob("*")
        if path != root and root not in path.parents
    )


class TestTheStoreReadsADirectoryItDidNotWriteAlone:
    def test_the_temp_file_a_dead_write_leaves_does_not_break_a_read(
        self, tmp_path
    ) -> None:
        """`test_a_write_that_dies_before_the_rename_leaves_the_prior_claim`
        creates exactly this state and then never lists the directory. A
        `claims()` that globs everything and parses it hits the `.tmp` and raises
        — so the first thing a recovering host does fails, and it fails *because*
        a previous host died, which is the only time recovery runs."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        store = FileTurnClaimStore(root)
        store.claim(a_claim("turn-good"))
        leftover = next(iter(root.rglob("*turn-good*")), None)
        assert leftover is not None, "the store does not name records after the turn"
        (leftover.parent / (leftover.name + ".tmp")).write_text(
            "half a reco", encoding="utf-8"
        )

        listed = {item.turn_id for item in store.claims()}

        assert listed == {"turn-good"}
        assert store.claim_for("turn-good") is not None

    def test_a_corrupt_record_does_not_hide_the_readable_ones(self, tmp_path) -> None:
        """A sweeper's whole job is to read a directory written by processes that
        died. One unparseable record must cost that record, not the pass: the
        alternative is a single bad file stopping every turn on the host from ever
        being recovered."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        store = FileTurnClaimStore(root)
        store.claim(a_claim("turn-good"))
        store.claim(a_claim("turn-bad"))
        for path in root.rglob("*turn-bad*"):
            if path.is_file():
                path.write_text("{not json", encoding="utf-8")

        listed = {item.turn_id for item in store.claims()}

        assert "turn-good" in listed, "one corrupt record hid a readable one"
        assert store.claim_for("turn-good") is not None

    def test_a_store_over_a_directory_that_does_not_exist_yet_reads_as_empty(
        self, tmp_path
    ) -> None:
        """AC44. Constructing a store touches no claim, so the directory may not
        be there — and the first thing a host does is ask what is in flight."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        store = FileTurnClaimStore(tmp_path / "not" / "created" / "yet")

        assert list(store.claims()) == []
        assert store.claim_for("turn-1") is None


class TestStagingCannotBeToldToWriteOutsideItsDirectory:
    def test_a_payload_name_that_looks_like_a_path_stays_inside_the_staging_dir(
        self,
    ) -> None:
        """AC23 pins the staged path to one component under `/tmp` because
        `docker cp` creates no intermediate directories — and the keys of
        `TurnPayload.files` are the caller's strings. `../../etc/passwd` as a key
        is a `docker cp` writing over the container's own files; the suite stages
        `system-prompt` and nothing else."""
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import TurnPayload

        docker = FakeDocker()
        try:
            backend = container_backend(InMemoryTurnClaimStore(), docker)
            for name in ("../../etc/passwd", "a/b", "/etc/shadow", ".."):
                try:
                    staged = backend.stage(TurnPayload(files={name: "x"}))
                except (ValueError, KeyError) as refused:
                    assert str(refused)
                    continue
                for path in staged.paths.values():
                    assert path.startswith("/tmp/"), f"{name!r} staged to {path!r}"
                    assert path.count("/") == 2, f"{name!r} staged to {path!r}"
                    assert ".." not in path, f"{name!r} staged to {path!r}"
        finally:
            docker.close()

    def test_two_files_are_staged_to_two_distinct_paths(self) -> None:
        """One staged path per logical name, and `/tmp/<one component>` is a flat
        namespace — two files whose names collide after sanitising means the
        second overwrites the first and the turn reads the wrong prompt."""
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import TurnPayload

        docker = FakeDocker()
        try:
            backend = container_backend(InMemoryTurnClaimStore(), docker)

            staged = backend.stage(
                TurnPayload(files={"system-prompt": "be brief", "settings": "{}"})
            )

            assert set(staged.paths) == {"system-prompt", "settings"}
            assert len(set(staged.paths.values())) == 2, staged.paths
        finally:
            docker.close()

    def test_an_empty_payload_stages_and_copies_nothing(self) -> None:
        """The default every other case in `test_execution_container.py` passes,
        asserted once: an unconditional `docker cp` of an empty staging directory
        exits 1, and `test_a_copy_that_fails_is_reported_rather_than_run_anyway`
        would then make every turn with no payload `NEVER_STARTED`."""
        from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
        from lore_eden.execution.records import TurnPayload

        docker = FakeDocker()
        try:
            backend = container_backend(InMemoryTurnClaimStore(), docker)

            staged = backend.stage(TurnPayload())
            started = backend.start(a_spec("ok"), staged)

            assert dict(staged.paths) == {}
            assert docker.copies == [], docker.copies
            assert started.handle is not None, started.detail
            drive(started.handle)
        finally:
            docker.close()


# --------------------------------------------------------------------------- #
# The structural checks, one level deeper than the existing ones reach
# --------------------------------------------------------------------------- #


def flatten(annotation) -> list[object]:
    """Every type in an annotation, however deeply nested.

    `test_execution_packaging.py` walks `(annotation, *typing.get_args(annotation))`
    — one level. `Mapping[str, Sequence[Path]]` has `Path` at the second, and
    `Mapping[str, Any]` inside a `tuple[...]` likewise, so both of its
    load-bearing bans are reachable around.
    """
    found = [annotation]
    for argument in typing.get_args(annotation):
        found.extend(flatten(argument))
    return found


#: `test_execution_packaging.py`'s list, reused so the two agree.
FORBIDDEN_SEAM_NAMES = (
    "pid", "pgid", "popen", "proc", "container", "container_id", "host", "image", "docker",
)


class TestTheAnnotationBansReachNestedTypes:
    @pytest.mark.parametrize("record", ["TurnSpec", "TurnPayload", "StagedPaths"])
    def test_no_nested_annotation_is_a_path_an_io_object_or_any(self, record: str) -> None:
        """AC5. The ban that makes criterion 6 real, closed at every depth:
        `argv: tuple[str, ...]` is fine and `files: Mapping[str, Sequence[Path]]`
        is the same defect one level further in — a value that will not cross to
        another host, with every behavioural test still green."""
        import io
        import pathlib

        from lore_eden.execution import records

        subject = getattr(records, record)
        hints = typing.get_type_hints(subject)
        assert hints, f"{record} declares no annotations to check"
        for name, annotation in hints.items():
            for part in flatten(annotation):
                assert part is not typing.Any, f"{record}.{name} nests Any"
                assert part not in (
                    pathlib.Path, pathlib.PurePath, io.IOBase,
                    typing.IO, typing.TextIO, typing.BinaryIO,
                ), f"{record}.{name} nests {part!r}"

    def test_no_nested_annotation_on_either_protocol_is_any_or_a_process(self) -> None:
        """AC11. The same depth problem on the seams: `-> Mapping[str, Sequence[Any]]`
        satisfies the existing one-level check while saying nothing, and `Any` is
        the live dodge in this tree (`bridge.py:153,216`)."""
        import inspect

        from lore_eden.execution import protocols

        checked = 0
        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in vars(member).items():
                if method_name.startswith("_"):
                    continue
                function = method.fget if isinstance(method, property) else method
                if not inspect.isfunction(function):
                    continue
                checked += 1
                for parameter, annotation in typing.get_type_hints(function).items():
                    for part in flatten(annotation):
                        assert part is not typing.Any, (
                            f"{name}.{method_name}({parameter}) nests Any"
                        )
                        assert getattr(part, "__module__", "") != "subprocess", (
                            f"{name}.{method_name}({parameter}) nests {part!r}"
                        )

        assert checked >= 10, "the protocol surface shrank; this check stopped reaching it"


class TestTheSeamsDeclareNoAttributeBesideTheirMembers:
    """AC7 and AC9 say "exactly", and both are checked against `vars()` — which
    holds functions and properties and **not** annotation-only attributes. A
    `container_id: str` or `proc: Popen[str]` declared on `TurnHandle` is
    therefore invisible to `test_it_declares_exactly_the_six_members_the_spec_fixes`,
    and it is exactly the backend-specific escape hatch that test exists to
    forbid.
    """

    def test_the_turn_handle_declares_no_extra_attribute(self) -> None:
        from lore_eden.execution.protocols import TurnHandle

        declared = {
            name
            for name in getattr(TurnHandle, "__annotations__", {})
            if not name.startswith("_")
        }

        assert declared == set(), f"TurnHandle also declares {sorted(declared)}"

    def test_the_backend_declares_nothing_beside_its_identifier(self) -> None:
        from lore_eden.execution.protocols import ExecutionBackend

        declared = {
            name
            for name in getattr(ExecutionBackend, "__annotations__", {})
            if not name.startswith("_")
        }

        assert declared == {"backend_id"}, f"ExecutionBackend declares {sorted(declared)}"

    def test_no_attribute_name_on_either_protocol_names_a_transport(self) -> None:
        """The pairing: a closed set is only as good as what is allowed into it,
        and `backend_id` is permitted while `container_id` is the thing AC11
        names."""
        from lore_eden.execution.protocols import ExecutionBackend, TurnHandle

        for protocol in (TurnHandle, ExecutionBackend):
            for name in getattr(protocol, "__annotations__", {}):
                assert name.lower() not in FORBIDDEN_SEAM_NAMES, (
                    f"{protocol.__name__}.{name}"
                )


class TestTheEnumHomeIsCheckedAtRuntimeAndNotByBaseName:
    def test_every_enum_the_package_defines_lives_in_records(self) -> None:
        """AC2. `test_every_enum_in_the_package_lives_in_records` reads the AST and
        recognises a base spelled `Enum`, `IntEnum` or `StrEnum` — so
        `class Capability(Flag)`, `class Kind(ReprEnum)` or a base reached through
        an alias is not an enum as far as it is concerned, and a ninth kind of
        enum in `local.py` passes it. Asked of the objects instead."""
        import importlib

        strays = []
        for name in MODULE_NAMES:
            module = importlib.import_module(name)
            for attribute, member in vars(module).items():
                if not isinstance(member, type) or not issubclass(member, enum.Enum):
                    continue
                if not member.__module__.startswith("lore_eden.execution"):
                    continue
                if member.__module__ != "lore_eden.execution.records":
                    strays.append(f"{member.__module__}.{attribute}")

        assert sorted(set(strays)) == [], strays

    def test_no_enum_in_the_package_is_a_second_liveness_vocabulary(self) -> None:
        """AC39. `test_the_package_defines_no_second_liveness_enum` rejects a class
        name containing "liveness" and otherwise compares member **values**
        against `supervision.records.Liveness` — so `class OwnerState(str, Enum)`
        with `UP`/`GONE`/`UNSURE` passes both halves while being the second
        three-valued vocabulary AC39 forbids, and a token minted against one and
        read against the other answers `DEAD` about a live owner.

        Matched against the words a liveness vocabulary is spelled in instead,
        whatever the class is called. Checked for false positives against the
        three enums the spec does name: none of `TimeoutKind`, `ExitReason` or
        `ClaimOutcome` has a member in this list."""
        import importlib

        liveness_words = {
            "alive", "live", "dead", "unknown", "gone", "absent", "missing",
            "up", "down", "running", "stopped", "unsure", "reaped", "exited",
        }
        offenders: list[str] = []
        for name in MODULE_NAMES:
            module = importlib.import_module(name)
            for attribute, member in vars(module).items():
                if not isinstance(member, type) or not issubclass(member, enum.Enum):
                    continue
                if not member.__module__.startswith("lore_eden.execution"):
                    continue
                spoken = {item.name.lower().strip("_") for item in member} & liveness_words
                if len(spoken) >= 2:
                    offenders.append(f"{attribute}{sorted(spoken)}")

        assert sorted(set(offenders)) == [], (
            f"{offenders} is a second liveness vocabulary; reuse "
            "supervision.records.Liveness"
        )


class TestTheClearIsNotHiddenInAContextManagersExit:
    def test_no_exit_method_in_the_package_clears_a_claim(self) -> None:
        """AC30. The `finally` ban is tested twice (packaging and durability) and
        a `with` block is the same defect written differently: `__exit__` runs on
        an exception and on a tidy return, and runs on neither a `SIGKILL` nor an
        eviction. A teardown moved into one satisfies both existing checks."""
        import ast

        modules = sorted(PACKAGE.rglob("*.py"))
        assert modules, f"no modules under {PACKAGE}: this check would be vacuous"
        offenders: list[str] = []
        for path in modules:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name not in ("__exit__", "__aexit__", "__del__"):
                    continue
                body = "\n".join(ast.unparse(statement) for statement in node.body)
                if any(verb in body for verb in ("clear(", "release(", "unlink(")):
                    offenders.append(f"{path.name}:{node.lineno} {node.name}")

        assert offenders == [], f"a claim is cleared from {offenders}"

    def test_the_reader_would_notice_one(self) -> None:
        """The control for the absence above, pointed at a method that exists
        before this change and after it: without it, a parse that silently found
        no functions at all is green however many `__exit__`s arrive."""
        import ast

        source = (
            Path(__file__).resolve().parents[1]
            / "lore_eden"
            / "supervision"
            / "file_store.py"
        ).read_text(encoding="utf-8")
        found = [
            node.name
            for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]

        assert found, "the function reader saw nothing at all"
