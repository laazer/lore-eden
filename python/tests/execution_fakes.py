"""The stand-ins the execution-backend suites share, and the one place a name changes.

Three jobs, each of which exists because the obvious alternative proves nothing:

**A fake ``docker`` that is a real process boundary.** ``ContainerBackend`` reaches
the CLI through constructor-injected callables (spec R5, following
``capacity/docker_source.py:89-99``). :class:`FakeDocker` answers ``create``,
``cp``, ``inspect``, ``stop`` and ``rm`` from canned state, and for the attached
``start`` it launches the command the ``create`` call named — as a **real child
process**. So the deadline loop, the line-at-a-time read, the stdin write and the
teardown all run against a real pipe on the container path too. A fake that
returned a canned string for ``start`` would make every timeout assertion in
``test_execution_turns.py`` a test of this file.

**One place the constructor keywords live.** The spec fixes ``invoke``; it does
not name the seam the *attached* run goes through, and it cannot be ``invoke``
because that answers a ``CompletedProcess`` — a value that only exists once the
process is over, which is the opposite of streaming. AC14 also forbids
``container.py`` importing ``subprocess`` at all. So the container backend takes
a second seam, ``spawn``, defaulting to a module-level function, and every suite
builds the backend through :func:`container_backend` here. An implementation that
spells either keyword differently changes this file and nothing else.

**A claim store that records what order it was called in.** AC29 is an ordering
claim — the claim is durable *before* the turn starts — and ordering is not
observable from the final state. :class:`RecordingClaims` writes the order down.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

FAKE_AGENT = Path(__file__).resolve().parent / "fake_agent.py"

#: The image the container suites ask for. Never pulled: :class:`FakeDocker`
#: answers without a daemon, and the one real-daemon test names its own.
FAKE_IMAGE = "example.invalid/lore-eden-fake:latest"

#: What the real-daemon test uses, and the two environment variables that decide
#: whether it runs. ``alpine`` rather than a built image: the test proves the
#: backend's pipeline, not a Dockerfile.
REAL_IMAGE = "alpine:3.20"
REQUIRE_DOCKER_ENV = "LORE_EDEN_REQUIRE_DOCKER"
DOCKER_IMAGE_ENV = "LORE_EDEN_TEST_DOCKER_IMAGE"


def agent_argv(*args: str) -> list[str]:
    """The fake agent's command line, as a turn's ``argv``."""
    return [sys.executable, str(FAKE_AGENT), *args]


# --------------------------------------------------------------------------- #
# A fake docker CLI
# --------------------------------------------------------------------------- #


@dataclass
class DockerCall:
    """One invocation, as the backend spelled it."""

    argv: tuple[str, ...]

    @property
    def verb(self) -> str:
        """The docker sub-command, skipping any global flags before it."""
        for token in self.argv[1:]:
            if not token.startswith("-"):
                return token
        return ""


class FakeDocker:
    """``docker`` without a daemon, including a real child for the attached run.

    ``inspect_exit_code`` and ``inspect_state`` are what ``docker inspect`` will
    report, so a suite can hand back the ambiguous and unclassifiable answers the
    context stage measured (an unreachable daemon exits 1 for *both* "no such
    object" and "cannot connect") without a daemon to break.

    ``run_returncode`` is deliberately separate from ``inspect_exit_code``: D3
    says the turn's result comes from ``inspect`` by **id** and never from the
    rc of the run, and the only way to assert that is to make the two disagree.
    """

    def __init__(
        self,
        *,
        container_id: str = "c0ffee" * 10 + "abcd",
        started_at: str = "2026-11-27T12:00:00.123456789Z",
        inspect_exit_code: int | None = 0,
        inspect_state: str = "exited",
        inspect_returncode: int = 0,
        inspect_stderr: str = "",
        run_returncode: int = 99,
        create_returncode: int = 0,
        cp_returncode: int = 0,
        cp_stderr: str = "",
    ) -> None:
        self.container_id = container_id
        self.started_at = started_at
        self.inspect_exit_code = inspect_exit_code
        self.inspect_state = inspect_state
        self.inspect_returncode = inspect_returncode
        self.inspect_stderr = inspect_stderr
        self.run_returncode = run_returncode
        self.create_returncode = create_returncode
        self.cp_returncode = cp_returncode
        self.cp_stderr = cp_stderr

        self.calls: list[DockerCall] = []
        self.events: list[str] = []
        #: What ``docker create`` was told to run, so the attached start can be it.
        self.container_command: list[str] = []
        #: ``docker cp`` sources and destinations, as the backend named them.
        self.copies: list[tuple[str, str]] = []
        self.children: list[subprocess.Popen] = []

    # -- the one-shot seam -------------------------------------------------

    def invoke(self, argv: Sequence[str]) -> subprocess.CompletedProcess:
        call = DockerCall(tuple(argv))
        self.calls.append(call)
        self.events.append(f"docker {call.verb}")
        handler = {
            "create": self._create,
            "cp": self._cp,
            "inspect": self._inspect,
            "run": self._run,
            "start": self._start_detached,
            "stop": self._gone,
            "kill": self._gone,
            "rm": self._gone,
        }.get(call.verb, self._unknown)
        return handler(list(argv))

    def _completed(
        self, argv: Sequence[str], returncode: int, stdout: str = "", stderr: str = ""
    ) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(list(argv), returncode, stdout, stderr)

    def _create(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.container_command = _command_after_image(argv)
        if self.create_returncode != 0:
            return self._completed(argv, self.create_returncode, "", "no such image")
        return self._completed(argv, 0, self.container_id + "\n")

    def _cp(self, argv: list[str]) -> subprocess.CompletedProcess:
        positional = [token for token in argv[2:] if not token.startswith("-")]
        if len(positional) >= 2:
            self.copies.append((positional[-2], positional[-1]))
        if self.cp_returncode != 0:
            return self._completed(argv, self.cp_returncode, "", self.cp_stderr)
        return self._completed(argv, 0)

    def _inspect(self, argv: list[str]) -> subprocess.CompletedProcess:
        if self.inspect_returncode != 0:
            return self._completed(argv, self.inspect_returncode, "", self.inspect_stderr)
        payload = {
            "Id": self.container_id,
            "State": {
                "Status": self.inspect_state,
                "ExitCode": self.inspect_exit_code,
                "StartedAt": self.started_at,
            },
        }
        requested = _format_template(argv)
        if requested:
            return self._completed(argv, 0, _render(requested, payload) + "\n")
        return self._completed(argv, 0, json.dumps([payload]) + "\n")

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        """``docker run``'s rc, which D3 says must never be the turn's result."""
        return self._completed(argv, self.run_returncode, "", "")

    def _start_detached(self, argv: list[str]) -> subprocess.CompletedProcess:
        return self._completed(argv, 0, self.container_id + "\n")

    def _gone(self, argv: list[str]) -> subprocess.CompletedProcess:
        """``stop``/``kill``/``rm`` against a container that is already gone.

        rc=1 with the daemon's own wording, measured by the context stage: a
        teardown that treats this as a failure reports the wrong cause for a turn
        whose container was evicted.
        """
        return self._completed(argv, 1, "", "No such container: " + self.container_id)

    def _unknown(self, argv: list[str]) -> subprocess.CompletedProcess:
        return self._completed(argv, 125, "", f"unknown command: {argv!r}")

    # -- the streaming seam ------------------------------------------------

    def spawn(self, argv: Sequence[str]) -> subprocess.Popen:
        """Stand in for ``docker start -a <id>``, running the command for real.

        The argv handed in is the *docker* one, which is what the assertions in
        ``test_execution_container.py`` read. What actually runs is the command
        ``docker create`` was given, so the stream, the stdin pipe and the exit
        are a genuine process boundary rather than a canned string.
        """
        self.calls.append(DockerCall(tuple(argv)))
        self.events.append("docker start -a")
        command = self.container_command or agent_argv("ok")
        child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.children.append(child)
        return child

    def close(self) -> None:
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait()


def _command_after_image(argv: list[str]) -> list[str]:
    """Everything after the image name in a ``docker create`` argv.

    The image is the first positional token that is not the sub-command and is
    not the value of a preceding flag. Flags with values are the awkward part, so
    they are matched by name rather than guessed at.
    """
    valued = {"-e", "--env", "-w", "--workdir", "--name", "--entrypoint", "-u", "--user",
              "--mount", "-v", "--volume", "--label", "--network"}
    tokens = argv[1:]
    position = 0
    # Skip the sub-command itself.
    if tokens and tokens[0] == "create":
        position = 1
    while position < len(tokens):
        token = tokens[position]
        if token in valued:
            position += 2
            continue
        if token.startswith("-"):
            position += 1
            continue
        return tokens[position + 1 :]
    return []


def _format_template(argv: Sequence[str]) -> str:
    for index, token in enumerate(argv):
        if token == "--format" and index + 1 < len(argv):
            return argv[index + 1]
        if token.startswith("--format="):
            return token.split("=", 1)[1]
    return ""


def _render(template: str, payload: Mapping[str, object]) -> str:
    """Enough of Go's text/template to answer the three fields the backend asks for."""
    rendered = template
    state = payload.get("State") or {}
    substitutions = {
        "{{.Id}}": str(payload.get("Id", "")),
        "{{.State.ExitCode}}": str(state.get("ExitCode")),  # type: ignore[union-attr]
        "{{.State.StartedAt}}": str(state.get("StartedAt", "")),  # type: ignore[union-attr]
        "{{.State.Status}}": str(state.get("Status", "")),  # type: ignore[union-attr]
    }
    for needle, value in substitutions.items():
        rendered = rendered.replace(needle, value)
    return rendered


# --------------------------------------------------------------------------- #
# Building the two backends
# --------------------------------------------------------------------------- #


def local_backend(claims, **kwargs):
    """``LocalSubprocessBackend`` over ``claims``."""
    from lore_eden.execution.local import LocalSubprocessBackend

    return LocalSubprocessBackend(claims=claims, **kwargs)


def container_backend(claims, docker: FakeDocker, **kwargs):
    """``ContainerBackend`` over ``claims``, reaching ``docker`` only through seams.

    The two keyword names live here and nowhere else — see this module's
    docstring for why there are two.
    """
    from lore_eden.execution.container import ContainerBackend

    kwargs.setdefault("image", FAKE_IMAGE)
    return ContainerBackend(claims=claims, invoke=docker.invoke, spawn=docker.spawn, **kwargs)


# --------------------------------------------------------------------------- #
# A claim store that remembers the order
# --------------------------------------------------------------------------- #


@dataclass
class RecordingClaims:
    """Wraps a claim store and writes down the order of calls.

    AC29 says the claim is durable *before* the turn starts. The finished state
    cannot tell a claim written first from one written after the spawn, so the
    order is recorded and asserted against the backend's own events.
    """

    inner: object
    events: list[str] = field(default_factory=list)
    #: Set to refuse every claim, so a start that spawned anyway is visible.
    refuse: bool = False

    def __getattr__(self, name: str):  # pragma: no cover - plain delegation
        return getattr(self.inner, name)

    def claim(self, claim):
        # `records`, not `claims`: AC2 puts every enum in the package in
        # `records.py`, so an implementation that obeys it has no `ClaimOutcome`
        # to import from `claims` and every suite that touches this class would
        # error on the import rather than fail on an assertion.
        from lore_eden.execution.records import ClaimOutcome

        self.events.append("claim")
        if self.refuse:
            return ClaimOutcome.HELD_BY_OTHER
        return self.inner.claim(claim)  # type: ignore[attr-defined]

    def clear(self, turn_id: str, **kwargs):
        self.events.append("clear")
        return self.inner.clear(turn_id, **kwargs)  # type: ignore[attr-defined]

    def begin_attempt(self, turn_id: str, **kwargs):
        self.events.append("begin_attempt")
        return self.inner.begin_attempt(turn_id, **kwargs)  # type: ignore[attr-defined]


@contextmanager
def refusing_admission() -> Iterator[Callable[[], bool]]:
    """A ``sweep_admission`` stand-in that always refuses, for AC41."""

    def admitted() -> bool:
        return False

    yield admitted
