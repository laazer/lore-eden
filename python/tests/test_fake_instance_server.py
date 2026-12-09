"""The fake instance never outlives the test process that launched it."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

FAKE_INSTANCE_SERVER = Path(__file__).with_name("fake_instance_server.py")

#: Stands in for a pytest worker: launches the fake the way `InstanceManager`
#: does (a session of its own), reports its pid, then waits to be killed.
_LAUNCHER = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, sys.argv[1], '--ok'], start_new_session=True)\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(120)\n"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _answers(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
            return bool(response.status == 200)
    except OSError:
        return False


@pytest.fixture
def orphan_candidate() -> Iterator[tuple[subprocess.Popen[str], int, int]]:
    """A launcher with a fake serving under it; whatever survives is killed after."""
    port = _free_port()
    launcher = subprocess.Popen(
        [sys.executable, "-c", _LAUNCHER, str(FAKE_INSTANCE_SERVER)],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PORT": str(port)},
    )
    assert launcher.stdout is not None
    fake_pid = int(launcher.stdout.readline())
    deadline = time.monotonic() + 15
    while not _answers(port):
        assert time.monotonic() < deadline, "the fake never answered /health"
        time.sleep(0.1)
    yield launcher, fake_pid, port
    launcher.kill()
    launcher.wait()
    if _alive(fake_pid):
        os.kill(fake_pid, signal.SIGKILL)


def test_a_fake_whose_test_process_is_killed_exits_by_itself(
    orphan_candidate: tuple[subprocess.Popen[str], int, int],
) -> None:
    launcher, fake_pid, port = orphan_candidate
    # SIGKILL: no teardown runs, exactly as when a wall-clock limit kills pytest.
    launcher.kill()
    launcher.wait()
    deadline = time.monotonic() + 10
    while _alive(fake_pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(fake_pid)
    assert not _answers(port)


def test_a_fake_whose_test_process_lives_keeps_serving(
    orphan_candidate: tuple[subprocess.Popen[str], int, int],
) -> None:
    _launcher, fake_pid, port = orphan_candidate
    time.sleep(1)
    assert _alive(fake_pid)
    assert _answers(port)
