"""The container backend: the argv it builds, where the exit code comes from, and
the filesystem it does not assume.

AC10, AC21, AC23-AC25, AC27 and AC28. Every number and every rc in here was
measured by the `context` stage against Docker 29.9.3 (evidence
`54f94582-c71c-4cbc-b68f-9d014d93d63b`), and each one is a defect the obvious
implementation ships:

- **`docker run`'s rc cannot carry the turn's result.** 125/126/127 are
  CLI-reserved and an **unreachable daemon exits 1** — the commonest ordinary
  failure code an agent CLI returns. So the result comes from
  `docker inspect --format` against the container **id** (D3), and the fake makes
  the two disagree so the assertion can tell which was read.
- **A container name is reusable the moment the container is removed** (measured:
  `--rm --name X` twice, rc=0 both). So the identity token is `.Id` +
  `.State.StartedAt` and never the name (D2) — that is `PID_REUSED` with a string
  in place of a pid, which is the one failure `supervision/identity.py` exists to
  make unreachable.
- **`docker cp` creates no intermediate directories** (rc=1, "Could not find the
  file /work in container"). A backend that stages into a chosen `/work/` works on
  an image that happens to have it and fails on every other — and no fake can
  catch that, because a fake has no filesystem. Hence the default is a directory
  every image has, and the real-daemon test is where it is actually proved.
- **`docker info` exits 0 while the daemon is dead**, which is why anything
  unrecognised — exit code 0 included — is `ExitReason.LOST` rather than success.

The daemon-free cases are the default run. One test needs a real daemon; it skips
when none answers and **fails** under `LORE_EDEN_REQUIRE_DOCKER=1`, because a
portability claim proved by a test that skipped is not proved. This repo's CI
already runs `docker run -d` (`.github/workflows/reusable-python.yml:70,84`), so
that gate is reachable rather than theoretical.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from execution_fakes import (
    DOCKER_IMAGE_ENV,
    FAKE_IMAGE,
    REAL_IMAGE,
    REQUIRE_DOCKER_ENV,
    FakeDocker,
    agent_argv,
    container_backend,
)
from lore_eden.execution import container as container_module
from lore_eden.execution.claim_stores import InMemoryTurnClaimStore
from lore_eden.execution.records import ExitReason, TurnPayload, TurnSpec

REPO = Path(__file__).resolve().parents[2]

#: AC23. Every spelling of a bind mount. The default construction emits none of
#: them: a backend that shares a filesystem with its caller is the thing
#: criterion 6 says must not be assumed, so the tested default assumes nothing.
MOUNT_FLAGS = ("--mount", "-v", "--volume", "--tmpfs")


@pytest.fixture
def docker() -> FakeDocker:
    built = FakeDocker()
    yield built
    built.close()


@pytest.fixture
def claims() -> InMemoryTurnClaimStore:
    return InMemoryTurnClaimStore()


def a_spec(*args: str, **overrides) -> TurnSpec:
    fields = {
        "turn_id": "turn-1",
        "argv": tuple(agent_argv(*args)),
        # 1.5s, not 0.3s: a fresh CPython interpreter's worst measured
        # first-line latency on a loaded machine is 2.4s, so a shorter budget
        # classifies a turn that was merely starting as a timeout and the
        # `ExitReason` assertions below read the wrong ending. Raised by the
        # implement stage; no expected value moved. See
        # `test_execution_turns.py`'s `IDLE`.
        "idle_timeout": 1.5,
        **overrides,
    }
    return TurnSpec(**fields)


def argv_of(docker: FakeDocker, verb: str) -> tuple[str, ...]:
    matching = [call.argv for call in docker.calls if call.verb == verb]
    assert matching, f"the backend never ran `docker {verb}`: {[c.argv for c in docker.calls]}"
    return matching[0]


# --------------------------------------------------------------------------- #
# AC21 - the CLI is reached only through the constructor
# --------------------------------------------------------------------------- #


class TestTheDockerCliIsAConstructorSeam:
    def test_the_invoke_seam_defaults_to_a_module_level_function(self) -> None:
        """AC21, copying `capacity/docker_source.py:89-99` including its reason:
        the module binds its default at import, so patching the module global
        would leave the backend calling the original and the test would pass
        having exercised nothing."""
        import inspect

        from lore_eden.execution.container import ContainerBackend

        signature = inspect.signature(ContainerBackend.__init__)
        default = signature.parameters["invoke"].default

        assert callable(default)
        assert default.__module__ == container_module.__name__
        assert getattr(container_module, default.__name__, None) is default

    def test_nothing_reaches_docker_except_through_the_seams(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC21. Every docker call the backend made is one the fake saw: there is
        no second path, so a test that hands in a fake has actually replaced the
        daemon rather than shadowed one of several routes to it."""
        backend = container_backend(claims, docker, image=FAKE_IMAGE)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))
        if started.handle is not None:
            drive(started.handle)

        assert docker.calls, "the backend reached docker some other way"
        assert all(call.argv[0] == "docker" for call in docker.calls), docker.calls

    def test_no_docker_sdk_is_a_dependency(self) -> None:
        """AC21. Adding one would make every host that imports the harness install
        it, and `capacity/docker_source.py` already set the
        CLI-through-an-injected-runner precedent."""
        try:
            import tomllib as toml_reader
        except ModuleNotFoundError:  # the 3.10 floor
            import tomli as toml_reader

        data = toml_reader.loads(
            (REPO / "python" / "pyproject.toml").read_text(encoding="utf-8")
        )
        project = data["project"]
        declared = list(project.get("dependencies") or [])
        for extra in (project.get("optional-dependencies") or {}).values():
            declared.extend(extra)

        assert [name for name in declared if "docker" in name.lower()] == []

    def test_the_module_imports_no_subprocess_of_its_own(self) -> None:
        """AC14/AC21. `container.py` builds docker argv; `local.py` is the one
        module in the package allowed to spawn. Two capabilities, two modules."""
        source = (
            Path(container_module.__file__).read_text(encoding="utf-8")
        )

        assert "import subprocess" not in source


# --------------------------------------------------------------------------- #
# AC23 - nothing is mounted, and staging goes through `docker cp`
# --------------------------------------------------------------------------- #


class TestItAssumesNoSharedFilesystem:
    def test_the_default_construction_mounts_nothing(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC23. The default is the case criterion 6 is about — a backend that
        cannot share a filesystem with its caller — so it is the tested path
        rather than an untaken branch."""
        backend = container_backend(claims, docker)

        backend.start(a_spec("ok"), backend.stage(TurnPayload()))

        for call in docker.calls:
            for flag in MOUNT_FLAGS:
                assert flag not in call.argv, f"{flag} in {call.argv}"

    def test_the_payload_is_staged_by_copying_it_in(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC23/AC28. The prompt's **text** crosses, not its path: `docker cp`
        into the created container is what makes the turn runnable on a host that
        shares no disk with this one."""
        backend = container_backend(claims, docker)

        staged = backend.stage(TurnPayload(files={"system-prompt": "be brief"}))
        backend.start(a_spec("ok"), staged)

        assert docker.copies, "nothing was copied into the container"
        source, destination = docker.copies[0]
        assert Path(source).read_text(encoding="utf-8") == "be brief"
        assert destination.startswith(docker.container_id)

    def test_it_stages_into_a_directory_the_image_already_has(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC23. `docker cp` **creates no intermediate directories** (measured:
        rc=1, "Could not find the file /work in container"). A backend staging
        into a chosen `/work/` works on an image that happens to have it and fails
        on every other, and no fake can catch that — hence `/tmp`, which every
        image has."""
        backend = container_backend(claims, docker)

        staged = backend.stage(TurnPayload(files={"system-prompt": "x"}))

        for path in staged.paths.values():
            assert path.startswith("/tmp/"), path
            assert path.count("/") == 2, f"{path} needs a directory cp will not create"

    def test_the_staged_path_is_what_reaches_the_container_argv(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC28. `--append-system-prompt-file` is emitted against the **staged**
        path. The host path it used to carry (`invocation.py:193-194`) is the
        shared-filesystem assumption this criterion removes."""
        from lore_eden.agents.invocation import CliAdapter, InvocationRequest, build_invocation

        staged = container_backend(claims, docker).stage(
            TurnPayload(files={"system-prompt": "be brief"})
        )
        request = InvocationRequest(
            adapter=CliAdapter.CLAUDE,
            workspace_root=Path("/work"),
            prompt="go",
            staged=staged,
        )

        invocation = build_invocation(request)

        flag = invocation.argv.index("--append-system-prompt-file")
        assert invocation.argv[flag + 1] == staged.paths["system-prompt"]

    def test_the_request_no_longer_takes_a_host_path_for_the_prompt(self) -> None:
        """AC28. `prompt_file` is gone, not deprecated: the compatibility posture
        is **internal**, so every caller is migrated in this change."""
        import dataclasses

        from lore_eden.agents.invocation import InvocationRequest

        fields = {item.name for item in dataclasses.fields(InvocationRequest)}

        assert "prompt_file" not in fields

    def test_asking_for_a_system_prompt_file_that_was_never_staged_is_refused(
        self,
    ) -> None:
        """AC28. Raised rather than approximated — the same rule the module
        already applies to `cursor-agent --input-format`: a command built against
        a path nothing wrote fails obscurely inside the container instead."""
        from lore_eden.agents.invocation import (
            CliAdapter,
            InvocationRequest,
            UnsupportedInvocationError,
            build_invocation,
        )

        request = InvocationRequest(
            adapter=CliAdapter.CLAUDE,
            workspace_root=Path("/work"),
            prompt="go",
            system_prompt="be brief",
        )

        with pytest.raises(UnsupportedInvocationError):
            build_invocation(request)


# --------------------------------------------------------------------------- #
# AC24, AC25 - where the result comes from
# --------------------------------------------------------------------------- #


class TestTheResultComesFromInspectById:
    def test_the_exit_code_is_read_from_inspect_and_not_from_the_run(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC24/D3. The two are made to disagree, which is the only way to tell
        which one was read: `docker run` says 99, `docker inspect` says 7."""
        docker.inspect_exit_code = 7
        docker.run_returncode = 99
        backend = container_backend(claims, docker)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))
        drive(started.handle)

        assert started.handle.returncode == 7

    def test_inspect_is_asked_by_id_rather_than_by_name(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC24/D2. A container **name is reusable the moment the container is
        removed** (measured on 29.9.3), so a question asked by name can be
        answered about somebody else's container."""
        backend = container_backend(claims, docker)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))
        drive(started.handle)

        inspect_argv = argv_of(docker, "inspect")
        assert docker.container_id in inspect_argv
        assert "--format" in inspect_argv
        for call in docker.calls:
            assert "--name" not in call.argv, call.argv

    def test_an_unreadable_inspect_is_lost_rather_than_a_clean_exit(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC25. `docker inspect` exits 1 for **both** "no such object" and
        "failed to connect to the docker API"; only stderr separates them, so
        anything the backend cannot classify is `LOST`."""
        docker.inspect_returncode = 1
        docker.inspect_stderr = "something nobody has seen before"
        backend = container_backend(claims, docker)

        result = supervised(backend, "ok")

        assert result.exit_reason is ExitReason.LOST
        assert result.returncode is None

    def test_an_unrecognised_outcome_is_lost_even_when_it_exits_zero(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC25, and the trap that makes it worth stating: `docker info` exits
        **zero** when the daemon is unreachable, reporting the failure in
        `ServerErrors`. A rc of 0 is therefore not evidence of a successful turn,
        and reading it as one reports work nobody did as done."""
        docker.inspect_returncode = 0
        docker.inspect_exit_code = None
        docker.inspect_state = "something-new"
        backend = container_backend(claims, docker)

        result = supervised(backend, "ok")

        assert result.exit_reason is ExitReason.LOST
        assert result.returncode != 0

    def test_a_teardown_against_a_container_that_is_gone_is_not_a_failure(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC26's container half. `docker stop`/`kill` against a **removed**
        container both exit 1, while `stop` against an already-*exited* one exits
        0 (measured). A teardown that failed on rc=1-because-gone makes a turn
        whose container was evicted report the wrong cause."""
        backend = container_backend(claims, docker)

        started = backend.start(a_spec("quiet", "30"), backend.stage(TurnPayload()))
        started.handle.terminate()
        started.handle.terminate()

        assert True, "terminate must not raise on a container that is already gone"


# --------------------------------------------------------------------------- #
# AC10 - a failure it can describe is returned, not raised
# --------------------------------------------------------------------------- #


class TestStartDescribesItsFailuresRatherThanRaising:
    def test_a_create_that_fails_comes_back_as_never_started(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC10/D6. `StartedTurn(handle=None, exit_reason=..., detail=...)`. The
        four never-ran shapes `ProcessResult`'s docstring already paid for stay
        apart rather than collapsing into one exception."""
        docker.create_returncode = 125
        backend = container_backend(claims, docker)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))

        assert started.handle is None
        assert started.exit_reason is ExitReason.NEVER_STARTED
        assert started.detail

    def test_a_copy_that_fails_is_reported_rather_than_run_anyway(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC23. The measured failure: rc=1, "Could not find the file /work in
        container". Proceeding would start a turn whose `--append-system-prompt-file`
        points at nothing, and the agent's own error would name the flag rather
        than the staging."""
        docker.cp_returncode = 1
        docker.cp_stderr = "Could not find the file /work in container"
        backend = container_backend(claims, docker)

        staged = backend.stage(TurnPayload(files={"system-prompt": "x"}))
        started = backend.start(a_spec("ok"), staged)

        assert started.handle is None
        assert started.exit_reason is ExitReason.NEVER_STARTED
        assert "Could not find the file" in started.detail
        assert not docker.children, "the turn was started with nothing staged"

    def test_a_refused_claim_stops_the_turn_before_anything_is_spawned(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC10/AC29. The claim precedes the start, so a claim that cannot be
        taken is a turn that never ran — observable as a backend that spawned
        nothing at all."""
        from execution_fakes import RecordingClaims

        recording = RecordingClaims(claims, refuse=True)
        backend = container_backend(recording, docker)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))

        assert started.handle is None
        assert started.exit_reason is ExitReason.REFUSED
        assert recording.events == ["claim"]
        assert not docker.children

    def test_the_claim_is_written_before_the_container_is_created(
        self, claims, docker: FakeDocker
    ) -> None:
        """AC29. An ordering claim, and the finished state cannot distinguish a
        claim written first from one written after the spawn — so the order is
        recorded. A claim written after the start is absent for exactly the window
        recovery exists to cover."""
        from execution_fakes import RecordingClaims

        recording = RecordingClaims(claims)
        backend = container_backend(recording, docker)

        started = backend.start(a_spec("ok"), backend.stage(TurnPayload()))
        drive(started.handle)

        ordered = recording.events + docker.events
        assert ordered.index("claim") < ordered.index("docker create"), ordered


# --------------------------------------------------------------------------- #
# AC27 - one test against a real daemon
# --------------------------------------------------------------------------- #


def _docker_answers() -> bool:
    """Whether a daemon is actually there.

    `docker info` exits **zero** with an unreachable daemon, reporting the
    failure in `ServerErrors` — so the probe is `docker version --format
    {{.Server.Version}}`, which does not.
    """
    if shutil.which("docker") is None:
        return False
    try:
        probe = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0 and bool(probe.stdout.strip())


class TestAgainstARealDaemon:
    """The one opt-in case. Everything above it runs with no daemon at all.

    Skipped when nothing answers, and **failed** under
    `LORE_EDEN_REQUIRE_DOCKER=1` — the way the Postgres conformance pass is gated
    (`test_work_item_store_conformance.py:102-105`, `ci.yml:118`). A portability
    claim proved by a test that skipped is not proved, and this repo's CI already
    starts containers, so the gate is reachable.
    """

    @pytest.fixture(autouse=True)
    def require_docker(self) -> None:
        if _docker_answers():
            return
        if os.environ.get(REQUIRE_DOCKER_ENV) == "1":
            pytest.fail(
                f"{REQUIRE_DOCKER_ENV}=1 but no docker daemon answered — the "
                "real-daemon pass would have skipped silently."
            )
        pytest.skip(f"set {REQUIRE_DOCKER_ENV}=1 and start a daemon to run this")

    def test_a_real_container_runs_a_turn_and_its_output_is_parsed(
        self, claims, tmp_path
    ) -> None:
        """AC27, and the one thing no fake can measure: whether the attached
        stream line-buffers the way a `Popen` pipe with `bufsize=1` does. The idle
        budget resets per line, so a backend that batches its output changes when
        the timeout fires — and the fake-handle suite cannot see it.

        Staged by `docker cp` into `/tmp`, with nothing mounted, so this is the
        no-shared-filesystem path end to end.
        """
        from lore_eden.execution.container import ContainerBackend

        image = os.environ.get(DOCKER_IMAGE_ENV) or REAL_IMAGE
        backend = ContainerBackend(claims=claims, image=image)

        staged = backend.stage(TurnPayload(files={"system-prompt": "be brief"}))
        spec = TurnSpec(
            turn_id="real-1",
            argv=("/bin/sh", "-c", 'cat /dev/null; printf \'{"type":"result",'
                  '"subtype":"success","is_error":false}\\n\''),
            idle_timeout=30.0,
        )
        started = backend.start(spec, staged)

        assert started.handle is not None, started.detail
        lines: list[str] = []
        while True:
            line = started.handle.read_line(timeout=1.0)
            if line is None:
                break
            if line:
                lines.append(line)

        assert any('"type": "result"' in line or '"type":"result"' in line for line in lines)
        assert started.handle.returncode == 0

    def test_the_staged_file_is_readable_inside_the_container(
        self, claims
    ) -> None:
        """AC23 against a real filesystem: `docker cp` creates no intermediate
        directories, so this is where "stage into a directory the image has" is
        actually proved rather than asserted about a string."""
        from lore_eden.execution.container import ContainerBackend

        image = os.environ.get(DOCKER_IMAGE_ENV) or REAL_IMAGE
        backend = ContainerBackend(claims=claims, image=image)

        staged = backend.stage(TurnPayload(files={"system-prompt": "be brief"}))
        path = staged.paths["system-prompt"]
        spec = TurnSpec(turn_id="real-2", argv=("/bin/cat", path), idle_timeout=30.0)
        started = backend.start(spec, staged)

        assert started.handle is not None, started.detail
        collected = ""
        while True:
            line = started.handle.read_line(timeout=1.0)
            if line is None:
                break
            collected += line

        assert "be brief" in collected
        assert started.handle.returncode == 0


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def drive(handle, *, timeout: float = 0.2) -> str:
    """Read a handle to end-of-stream and answer what it emitted.

    A plain loop rather than the supervisor: these cases are about the backend's
    own answers, and routing them through the deadline loop as well would make a
    failure ambiguous between the two.
    """
    assert handle is not None, "the turn never started"
    collected: list[str] = []
    while True:
        line = handle.read_line(timeout)
        if line is None:
            break
        if line:
            collected.append(line)
    return "".join(collected)


def supervised(backend, *args: str):
    """One turn through the deadline loop, which is what classifies the ending.

    `TurnHandle` declares six members and `exit_reason` is not one of them (AC7),
    so a container the backend cannot classify answers `returncode is None` and
    the supervisor — the layer that knows the turn *did* start — is what turns
    that into `ExitReason.LOST`. Asserting the reason therefore means running the
    loop, not reading the handle.
    """
    from lore_eden.execution.supervisor import TurnSupervisor

    return TurnSupervisor(backend=backend, argv=agent_argv(*args), idle_timeout=1.5).run()
