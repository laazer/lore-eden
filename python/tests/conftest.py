"""A database containing nothing but this package's own table.

The registry is DB-backed, so the tests need a real one. They create the schema
from `lore_eden`'s metadata alone — if anything here depended on a host
application's tables, `create_all` would not be able to build it.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from unittest import mock

import pytest
from lore_eden.instances import (
    CommandTemplate,
    FileInstanceRegistry,
    InstanceAction,
    InstanceKind,
    ReapingInstanceManager,
    TemplateCatalog,
    TemplateParam,
    reaping_instance_manager,
)
from lore_eden.instances import manager as instance_manager_module
from lore_eden.instances.ports import DEFAULT_PORT_RANGE, allocate_port

# Imported for its side effect: registering the table on SQLModel.metadata.
from lore_eden.mcp.servers.models import McpServerRecord  # noqa: F401
from lore_eden.store.sql import enforce_sqlite_foreign_keys
from lore_eden.testing import pytest_profile
from sqlmodel import Session, SQLModel, create_engine

# SQLite ignores foreign keys unless asked, per connection. The library's own
# registration is used rather than a copy here: this file had one, it fired on
# every engine of every dialect, and the Postgres conformance pass died on
# `syntax error at or near "PRAGMA"` in the test harness as well as in the
# library. Two copies of a rule is two places for it to be wrong.
enforce_sqlite_foreign_keys()


def pytest_configure(config):
    """Profile this run when `LORE_EDEN_PROFILE` asks for it; otherwise do nothing."""
    pytest_profile.register(config, suite="python")


def _worker_port_range() -> tuple[int, int]:
    """This xdist worker's own slice of `DEFAULT_PORT_RANGE`, or all of it alone.

    The manager allocates the lowest free port under its registry's lock, so
    launchers sharing a registry never collide. Tests do not share one: each has
    its own throwaway registry, so parallel workers each picked the same lowest
    free port, and every child but the first died in `bind` with "Address
    already in use". The test then read EXITED where it expected READY: 2 to 7
    failures per run at `-n 8`, more under load.
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    count = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
    if not worker.startswith("gw") or count <= 1:
        return DEFAULT_PORT_RANGE
    low, high = DEFAULT_PORT_RANGE
    width = (high - low + 1) // count
    start = low + int(worker[2:]) * width
    return (start, start + width - 1)


@pytest.fixture(autouse=True)
def _a_port_slice_per_worker() -> Iterator[None]:
    """Launches that ask for the default range get this worker's slice of it.

    A test that names its own range keeps it: what it asked for is what it tests.
    """
    worker_range = _worker_port_range()

    def allocate(
        host: str,
        *,
        port_range: tuple[int, int] = DEFAULT_PORT_RANGE,
        claimed: Iterable[int] = (),
    ) -> int:
        chosen = worker_range if tuple(port_range) == DEFAULT_PORT_RANGE else port_range
        return allocate_port(host, port_range=chosen, claimed=claimed)

    with mock.patch.object(instance_manager_module, "allocate_port", allocate):
        yield


@pytest.fixture
def session(tmp_path) -> Iterator[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db_session:
        yield db_session


FAKE_INSTANCE_SERVER = Path(__file__).resolve().parent / "fake_instance_server.py"


@pytest.fixture
def instance_registry(tmp_path: Path) -> FileInstanceRegistry:
    return FileInstanceRegistry(tmp_path / "registry")


@pytest.fixture
def instance_manager(
    instance_registry: FileInstanceRegistry, tmp_path: Path
) -> Iterator[ReapingInstanceManager]:
    """A manager with one template, ``api``, launching `fake_instance_server.py`.

    Its ``mode`` parameter picks how the fake behaves. Everything launched is
    stopped afterwards, so a failing test cannot leave a server holding a port.
    """
    catalog = TemplateCatalog()
    catalog.register(
        CommandTemplate(
            project="demo",
            name="api",
            kind=InstanceKind.SERVER,
            command=[sys.executable, str(FAKE_INSTANCE_SERVER), "{param:mode}"],
            cwd=str(tmp_path),
            params=[
                TemplateParam(
                    key="mode",
                    label="Mode",
                    default="--ok",
                    choices=["--ok", "--exit=3", "--never-ready", "--ignore-term"],
                )
            ],
            ready_timeout_seconds=15,
        )
    )
    built = reaping_instance_manager(instance_registry, catalog)
    yield built
    for view in built.list().instances:
        # What may be stopped is what the server says may be stopped, not a
        # flag read off the record. A row offering neither is forgotten, so a
        # failing test cannot leave a record behind for the next one.
        if InstanceAction.STOP in view.actions:
            built.stop(view.id)
        else:
            built.forget(view.id)
