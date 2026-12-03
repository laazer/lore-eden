"""Three-valued liveness where it reaches a person: the registry's rounding
sites, what a row may offer, the SIGKILL escalation, forget, the CLI and MCP.

AC1, AC3, AC5, AC8, AC9, AC10; spec R5.2, R5.3, R5.4, R5.5, R6, R9.

Every test here drives a `ScriptedProbe` rather than the host's real one. That
is not a convenience: no environment runs both identity backends (CI is
``ubuntu-latest`` on every job, development is darwin with no ``/proc``), so a
suite that let the host choose would exercise one verdict on one machine and a
different one on the other, and ``UNKNOWN`` would be reachable on neither.
``test_supervision_identity.py`` is where the probes themselves are tested; here
the probe is an input and the rounding is what is under test.

**Each rounding site has two tests, not one.** The ``UNKNOWN`` branch, and the
``ALIVE``/``DEAD`` branch it must not disturb. A partial fix passes the easy
cases, and the whole risk this change carries is that one site was missed and
quietly rounds ``UNKNOWN`` to dead.
"""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from lore_eden.instances import (
    FileInstanceRegistry,
    InstanceAction,
    InstanceKind,
    InstanceRecord,
    InstanceRole,
    InstanceState,
    LivenessUnknownError,
    NotManagedError,
    RegistrationSource,
    SpecTemplate,
    TemplateCatalog,
    TemplateParamError,
    TemplateSpec,
    instance_manager,
    make_instances_router,
    reaping_instance_manager,
    register_self,
)
from lore_eden.instances import __main__ as cli
from lore_eden.instances import manager as manager_module
from lore_eden.instances import tools as tools_module
from lore_eden.instances.failures import EXPECTED_FAILURES, FailureKind, classify
from lore_eden.instances.registry import derive_state
from lore_eden.supervision import Liveness, LivenessAnswer, LivenessReason, ProbeKind

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)

#: Above every pid ceiling, so no process can hold it.
ABSENT_PID = 2**22 + 7

#: A port a test record claims. Not one anything on this machine serves.
A_PORT = 8101


def answer(
    liveness: Liveness,
    reason: LivenessReason | None = None,
    detail: str = "no /proc, and ps is unavailable",
) -> LivenessAnswer:
    default = {
        Liveness.ALIVE: LivenessReason.IDENTITY_MATCHED,
        Liveness.DEAD: LivenessReason.OWNER_ABSENT,
        Liveness.UNKNOWN: LivenessReason.IDENTITY_UNPROVABLE,
    }[liveness]
    return LivenessAnswer(
        liveness=liveness,
        reason=reason or default,
        probed_at=NOW,
        detail=detail if liveness is Liveness.UNKNOWN else "",
    )


class ScriptedProbe:
    """An identity probe whose verdict is whatever the test says it is.

    ``mint`` returns a token naming the pid, so a record carries something and
    the ``no_token`` row is reached only when a test leaves the token out.
    ``default`` is the answer for a token nothing else was said about.
    """

    kind = ProbeKind.NONE

    def __init__(self, default: Liveness = Liveness.ALIVE) -> None:
        self.default = default
        self.by_token: dict[str, LivenessAnswer] = {}
        self.scripted: list[LivenessAnswer] = []
        self.asked: list[str | None] = []
        #: How many times a caller opened a memoised window, and the window
        #: itself. ``asked`` therefore counts what reached the *host*, which is
        #: what R5.5.4 is a claim about — not how often a caller asked.
        self.scans = 0
        self._memo: dict[str, LivenessAnswer] | None = None

    def mint(self, pid: int) -> str:
        return f"probe=none|host=test|boot=|pid={pid}|start=1000"

    def verdict(self, identity_token: str | None) -> LivenessAnswer:
        if self._memo is not None and identity_token and identity_token in self._memo:
            return self._memo[identity_token]
        answered = self._verdict(identity_token)
        if self._memo is not None and identity_token:
            self._memo[identity_token] = answered
        return answered

    def _verdict(self, identity_token: str | None) -> LivenessAnswer:
        self.asked.append(identity_token)
        if not identity_token:
            return LivenessAnswer(
                liveness=Liveness.UNKNOWN, reason=LivenessReason.NO_TOKEN, probed_at=NOW
            )
        if self.scripted:
            return self.scripted.pop(0)
        return self.by_token.get(identity_token, answer(self.default))

    def says(
        self,
        record: InstanceRecord,
        liveness: Liveness,
        reason: LivenessReason | None = None,
    ) -> None:
        assert record.identity_token is not None
        self.by_token[record.identity_token] = answer(liveness, reason)

    @contextmanager
    def memoised(self) -> Iterator[None]:
        self.scans += 1
        self._memo = {}
        try:
            yield
        finally:
            self._memo = None


@pytest.fixture
def probe() -> ScriptedProbe:
    return ScriptedProbe()


@pytest.fixture
def registry(tmp_path: Path, probe: ScriptedProbe) -> FileInstanceRegistry:
    return FileInstanceRegistry(tmp_path / "registry", probe=probe)


@pytest.fixture
def reaper(registry: FileInstanceRegistry) -> Any:
    return reaping_instance_manager(registry, TemplateCatalog())


@pytest.fixture
def viewer(registry: FileInstanceRegistry) -> Any:
    """A manager handed a view, so it may look and forget but not stop."""
    return instance_manager(registry, TemplateCatalog())


def a_record(registry: FileInstanceRegistry, **overrides: Any) -> InstanceRecord:
    fields: dict[str, Any] = {
        "id": "demo-x",
        "project": "demo",
        "name": "x",
        "kind": InstanceKind.SERVER,
        "role": InstanceRole.BRANCH,
        "pid": 4242,
        "pgid": 4242,
        "host": "127.0.0.1",
        "port": A_PORT,
        "url": f"http://127.0.0.1:{A_PORT}",
        "started_at": NOW,
        "ready_at": NOW,
    }
    fields = {**fields, **overrides}
    # Minted from the pid this record names, so two records in one test carry
    # distinct tokens and a scripted verdict reaches only the one it is for.
    fields.setdefault("identity_token", registry.probe.mint(int(fields["pid"])))
    record = InstanceRecord(**fields)
    registry.put(record)
    return record


# -- R5.3.1: derive_state is a table over three answers --------------------


class TestDeriveState:
    @pytest.mark.parametrize(
        ("liveness", "ready_at", "age", "expected"),
        [
            pytest.param(Liveness.UNKNOWN, NOW, 0, InstanceState.UNKNOWN, id="unknown-and-ready"),
            pytest.param(Liveness.UNKNOWN, None, 0, InstanceState.UNKNOWN, id="unknown-starting"),
            pytest.param(Liveness.UNKNOWN, None, 9999, InstanceState.UNKNOWN, id="unknown-stale"),
            pytest.param(Liveness.DEAD, NOW, 0, InstanceState.EXITED, id="dead-beats-ready"),
            pytest.param(Liveness.ALIVE, NOW, 0, InstanceState.READY, id="alive-and-ready"),
            pytest.param(Liveness.ALIVE, None, 9999, InstanceState.STALLED, id="alive-over-budget"),
            pytest.param(Liveness.ALIVE, None, 0, InstanceState.STARTING, id="alive-within-budget"),
        ],
    )
    def test_the_whole_table(
        self,
        registry: FileInstanceRegistry,
        liveness: Liveness,
        ready_at: datetime | None,
        age: int,
        expected: InstanceState,
    ) -> None:
        """``UNKNOWN`` wins over everything else, including a stamped
        ``ready_at``: a record that once answered its probe says nothing about
        whether that pid is still the process that answered."""
        record = a_record(
            registry,
            ready_at=ready_at,
            started_at=NOW - timedelta(seconds=age),
            ready_timeout_seconds=10,
        )

        assert derive_state(record, liveness=liveness, now=NOW) == expected

    def test_it_takes_a_liveness_rather_than_a_boolean(self) -> None:
        """The ``alive: bool`` parameter is gone, not defaulted: a caller that
        still passes a bool must fail, because a bool has no third answer."""
        import inspect

        parameters = inspect.signature(derive_state).parameters

        assert "alive" not in parameters
        assert parameters["liveness"].kind is inspect.Parameter.KEYWORD_ONLY


def test_the_binary_probes_are_deleted_rather_than_deprecated() -> None:
    """X1, and AC1's enforcement mechanism. Every rounding site becomes an
    import or attribute failure rather than a silent survivor; a shim that kept
    answering ``bool`` would let one missed site round ``UNKNOWN`` to dead."""
    from lore_eden.instances import registry as registry_module

    assert not hasattr(registry_module, "pid_alive")
    assert not hasattr(FileInstanceRegistry, "is_alive")


# -- R5.3.2: every rounding site, both branches ----------------------------


class TestClaimedPortsRoundsUnknownToClaimed:
    """The port may still be held, and handing it out is a collision."""

    def test_an_unprovable_record_keeps_its_port(self, registry: FileInstanceRegistry) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        assert registry.claimed_ports() == {A_PORT}

    def test_an_alive_record_keeps_its_port(self, registry: FileInstanceRegistry) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.ALIVE)

        assert registry.claimed_ports() == {A_PORT}

    def test_a_proved_dead_record_releases_its_port(self, registry: FileInstanceRegistry) -> None:
        """The branch that must not be disturbed. If ``UNKNOWN`` were the
        answer here, no port on a host with ``NoIdentityProbe`` would ever be
        released again — the concrete regression J1 weighed."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.DEAD)

        assert registry.claimed_ports() == set()


class TestFindMainRequiresAProvedIdentity:
    def test_an_unprovable_main_is_not_returned(self, registry: FileInstanceRegistry) -> None:
        """A target whose identity cannot be proved is not one to launch
        against: the port may be someone else's now."""
        record = a_record(registry, id="demo-main", role=InstanceRole.MAIN)
        registry.probe.says(record, Liveness.UNKNOWN)

        assert registry.find_main("demo") is None

    def test_an_alive_main_is_returned(self, registry: FileInstanceRegistry) -> None:
        record = a_record(registry, id="demo-main", role=InstanceRole.MAIN)
        registry.probe.says(record, Liveness.ALIVE)

        found = registry.find_main("demo")
        assert found is not None and found.id == "demo-main"

    def test_a_dead_main_is_not_returned(self, registry: FileInstanceRegistry) -> None:
        record = a_record(registry, id="demo-main", role=InstanceRole.MAIN)
        registry.probe.says(record, Liveness.DEAD)

        assert registry.find_main("demo") is None


class TestResolveRanksUnknownBetweenAliveAndDead:
    def test_an_alive_record_beats_an_unprovable_one(self, registry: FileInstanceRegistry) -> None:
        unprovable = a_record(registry, id="demo-a", name="api", pid=1001, started_at=NOW)
        alive = a_record(
            registry, id="demo-b", name="api", pid=1002, started_at=NOW - timedelta(hours=1)
        )
        registry.probe.says(unprovable, Liveness.UNKNOWN)
        registry.probe.says(alive, Liveness.ALIVE)

        found = registry.resolve("demo", "api")

        assert found is not None and found.id == "demo-b"

    def test_an_unprovable_record_beats_a_proved_dead_one(
        self, registry: FileInstanceRegistry
    ) -> None:
        """"Live ones win" still holds, and an unprovable record is closer to
        live than a proved-dead one is."""
        dead = a_record(registry, id="demo-a", name="api", pid=1001, started_at=NOW)
        unprovable = a_record(
            registry, id="demo-b", name="api", pid=1002, started_at=NOW - timedelta(hours=1)
        )
        registry.probe.says(dead, Liveness.DEAD)
        registry.probe.says(unprovable, Liveness.UNKNOWN)

        found = registry.resolve("demo", "api")

        assert found is not None and found.id == "demo-b"

    def test_resolving_by_id_is_unaffected_by_liveness(
        self, registry: FileInstanceRegistry
    ) -> None:
        """A direct id lookup must keep returning the record whatever the
        verdict, or an operator cannot name the row they want to clear."""
        record = a_record(registry, id="demo-x")
        registry.probe.says(record, Liveness.UNKNOWN)

        found = registry.resolve("demo", "demo-x")

        assert found is not None and found.id == "demo-x"


class TestSelfRegistrationComparesTheTokenNotThePid:
    def test_it_removes_its_own_record(self, registry: FileInstanceRegistry) -> None:
        handle = register_self(
            registry,
            project="demo",
            name="main",
            kind=InstanceKind.SERVER,
            host="127.0.0.1",
            port=A_PORT,
        )
        assert handle is not None

        handle.release()

        assert registry.get(handle.record.id) is None

    def test_it_leaves_a_record_a_newer_process_overwrote(
        self, registry: FileInstanceRegistry
    ) -> None:
        """The same pid, a different token: a restarted main the kernel handed
        the same pid. ``current.pid == self.record.pid`` was the right instinct
        with the wrong token — a recycled pid is the same number."""
        handle = register_self(
            registry,
            project="demo",
            name="main",
            kind=InstanceKind.SERVER,
            host="127.0.0.1",
            port=A_PORT,
        )
        assert handle is not None
        registry.put(handle.record.model_copy(update={"identity_token": "a-newer-process"}))

        handle.release()

        assert registry.get(handle.record.id) is not None

    def test_it_removes_nothing_when_its_own_record_carries_no_token(
        self, registry: FileInstanceRegistry
    ) -> None:
        """No token is no proof of ownership, and removing a record on no proof
        is how a live server disappears from the list."""
        handle = register_self(
            registry,
            project="demo",
            name="main",
            kind=InstanceKind.SERVER,
            host="127.0.0.1",
            port=A_PORT,
        )
        assert handle is not None
        handle.record = handle.record.model_copy(update={"identity_token": None})

        handle.release()

        assert registry.get(handle.record.id) is not None

    def test_a_self_registration_records_that_it_registered_itself(
        self, registry: FileInstanceRegistry
    ) -> None:
        handle = register_self(
            registry,
            project="demo",
            name="main",
            kind=InstanceKind.SERVER,
            host="127.0.0.1",
            port=A_PORT,
        )

        assert handle is not None
        assert handle.record.registration is RegistrationSource.SELF
        assert handle.record.identity_token is not None


# -- R5.2.2 / R5.2.3: the end of `managed` --------------------------------


class TestTheRecordCarriesProvenanceNotPermission:
    def test_managed_is_gone_from_the_record(self) -> None:
        """AC3's "no flag to set wrong", at the layer the flag was on. Its own
        docstring was "True when the launcher started it and *may therefore
        stop it*" — a permission, in a bool, in a world-readable JSON file."""
        assert "managed" not in InstanceRecord.model_fields

    def test_registration_defaults_to_the_launcher(self) -> None:
        """A record written by the launcher is the common case, and a default
        of ``self`` would make every launched instance unstoppable."""
        field = InstanceRecord.model_fields["registration"]

        assert field.default is RegistrationSource.LAUNCHER

    @pytest.mark.parametrize(
        ("legacy", "expected"),
        [
            pytest.param({"managed": False}, RegistrationSource.SELF, id="self-registered"),
            pytest.param({"managed": True}, RegistrationSource.LAUNCHER, id="launcher-started"),
            pytest.param({}, RegistrationSource.LAUNCHER, id="neither-field"),
        ],
    )
    def test_a_legacy_record_on_disk_migrates_on_read(
        self, legacy: dict[str, Any], expected: RegistrationSource
    ) -> None:
        """X5. Without the ``mode="before"`` validator, pydantic's default
        ``extra="ignore"`` drops ``managed`` and takes the field default —
        silently promoting the self-registered main server to ``launcher`` and
        offering Stop on it. One test per legacy shape."""
        raw = {
            "id": "demo-main",
            "project": "demo",
            "name": "main",
            "kind": "server",
            "role": "main",
            "pid": 4242,
            "host": "127.0.0.1",
            "port": A_PORT,
            "url": f"http://127.0.0.1:{A_PORT}",
            "started_at": "2026-10-20T00:00:00Z",
            **legacy,
        }

        record = InstanceRecord.model_validate(raw)

        assert record.registration is expected

    def test_a_legacy_record_carries_no_identity_token_and_probes_unknown(
        self, registry: FileInstanceRegistry
    ) -> None:
        """R5.2.1. Optional, so a record already on disk stays readable: it
        probes ``no_token`` -> ``UNKNOWN`` -> reclaim refused, rather than being
        killed on a pid nobody can vouch for."""
        record = a_record(registry, identity_token=None)

        verdict = registry.liveness(record)

        assert verdict.liveness is Liveness.UNKNOWN
        assert verdict.reason is LivenessReason.NO_TOKEN

    def test_an_explicit_registration_survives_a_legacy_managed_beside_it(self) -> None:
        """A record written by a new launcher and read by a new reader must not
        be re-derived from a stale field a host left behind."""
        raw = {
            "id": "demo-main",
            "project": "demo",
            "name": "main",
            "kind": "server",
            "role": "main",
            "pid": 1,
            "host": "h",
            "port": A_PORT,
            "url": "u",
            "started_at": "2026-10-20T00:00:00Z",
            "managed": False,
            "registration": "launcher",
        }

        assert InstanceRecord.model_validate(raw).registration is RegistrationSource.LAUNCHER


# -- R5.2.4 / AC9: the server decides what a row may offer ----------------


class TestWhatTheServerSaysACallerMayDo:
    @pytest.mark.parametrize(
        ("registration", "liveness", "actions", "reason"),
        [
            pytest.param(
                RegistrationSource.LAUNCHER, Liveness.ALIVE,
                [InstanceAction.STOP], None, id="launcher-alive",
            ),
            pytest.param(
                RegistrationSource.LAUNCHER, Liveness.DEAD,
                [InstanceAction.STOP], None, id="launcher-dead-dismiss",
            ),
            pytest.param(
                RegistrationSource.LAUNCHER, Liveness.UNKNOWN,
                [InstanceAction.FORGET],
                "Can't tell whether it is still the same process", id="launcher-unknown",
            ),
            pytest.param(
                RegistrationSource.SELF, Liveness.ALIVE, [],
                "It registered itself; stop it where it was started", id="self-alive",
            ),
            pytest.param(
                RegistrationSource.SELF, Liveness.DEAD,
                [InstanceAction.STOP], None, id="self-dead-is-a-stale-file",
            ),
            pytest.param(
                RegistrationSource.SELF, Liveness.UNKNOWN,
                [InstanceAction.FORGET],
                "Can't tell whether it is still the same process", id="self-unknown",
            ),
        ],
    )
    def test_the_whole_table(
        self,
        reaper: Any,
        registry: FileInstanceRegistry,
        registration: RegistrationSource,
        liveness: Liveness,
        actions: list[InstanceAction],
        reason: str | None,
    ) -> None:
        """R5.2.4. ``managed: bool`` mirrored to the client made the row decide
        from a permission flag it read out of a world-readable record; a client
        deciding from that flag reproduces the defect one layer up. Here the
        server states the allowed actions and the row obeys."""
        record = a_record(registry, registration=registration)
        registry.probe.says(record, liveness)

        view = reaper.view(record)

        assert view.actions == actions
        assert view.no_stop_reason == reason

    def test_stop_is_never_offered_on_an_unprovable_row(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """Stated on its own because it is the criterion: terminating on an
        unproven identity is the defect AC1 exists to prevent."""
        for registration in RegistrationSource:
            record = a_record(registry, registration=registration)
            registry.probe.says(record, Liveness.UNKNOWN)

            assert InstanceAction.STOP not in reaper.view(record).actions

    def test_a_view_only_manager_offers_stop_on_no_row_at_all(
        self, viewer: Any, registry: FileInstanceRegistry
    ) -> None:
        """AC3's capability split reaching the operator. A manager built
        without a reaping supervisor cannot stop anything, and says so instead
        of rendering a button that will fail."""
        record = a_record(registry, registration=RegistrationSource.LAUNCHER)
        registry.probe.says(record, Liveness.ALIVE)

        view = viewer.view(record)

        assert view.actions == []
        assert view.no_stop_reason == "This view cannot stop instances."

    def test_a_view_only_manager_still_offers_forget(
        self, viewer: Any, registry: FileInstanceRegistry
    ) -> None:
        """R6.2. ``forget`` signals nothing, so it needs no reclaim capability
        and must be reachable without one."""
        record = a_record(registry, registration=RegistrationSource.LAUNCHER)
        registry.probe.says(record, Liveness.UNKNOWN)

        assert viewer.view(record).actions == [InstanceAction.FORGET]

    @pytest.mark.parametrize(
        ("reason", "fragment"),
        [
            pytest.param(
                LivenessReason.IDENTITY_UNPROVABLE,
                "this host cannot prove that pid is still the same process", id="unprovable",
            ),
            pytest.param(LivenessReason.FOREIGN_HOST, "written on another host", id="foreign"),
            pytest.param(LivenessReason.MALFORMED_TOKEN, "no usable identity token", id="malformed"),
            pytest.param(LivenessReason.NO_TOKEN, "predates identity tokens", id="no-token"),
        ],
    )
    def test_the_unknown_row_says_which_probe_could_not_answer(
        self, reaper: Any, registry: FileInstanceRegistry, reason: LivenessReason, fragment: str
    ) -> None:
        """AC4. A row that says "Can't tell" and nothing more is a dead end the
        operator cannot act on. Each reason gets its own sentence, looked up
        from a table rather than an if-chain."""
        record = a_record(registry, pid=461)
        registry.probe.says(record, Liveness.UNKNOWN, reason)

        detail = reaper.view(record).liveness_detail

        assert detail is not None
        assert detail.startswith("Was launched as pid 461;")
        assert fragment in detail
        assert detail.endswith("Nothing has been signalled.")

    @pytest.mark.parametrize("liveness", [Liveness.ALIVE, Liveness.DEAD])
    def test_liveness_detail_is_set_only_for_the_unknown_verdict(
        self, reaper: Any, registry: FileInstanceRegistry, liveness: Liveness
    ) -> None:
        record = a_record(registry)
        registry.probe.says(record, liveness)

        assert reaper.view(record).liveness_detail is None

    def test_the_reason_is_not_put_in_last_error(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """``last_error`` means why the instance *failed*. A probe that cannot
        answer is not a failure of the instance, and conflating the two gives
        the row an error banner for something that may be running fine."""
        record = a_record(registry, last_error=None)
        registry.probe.says(record, Liveness.UNKNOWN)

        view = reaper.view(record)

        assert view.liveness_detail is not None
        assert view.last_error is None

    def test_an_unknown_row_is_not_reported_as_an_exit(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """``refresh`` stamps "process is no longer running" on a record that
        reads ``exited`` with no error. On ``unknown`` it must stamp nothing:
        the process may well be running."""
        record = a_record(registry, last_error=None)
        registry.probe.says(record, Liveness.UNKNOWN)

        view = reaper.refresh(record)

        assert view.state == InstanceState.UNKNOWN
        assert view.last_error is None
        stored = registry.get(record.id)
        assert stored is not None and stored.last_error is None

    def test_the_log_button_stays_driven_by_data_rather_than_permission(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """R5.2.4's closing clause: ``log_path`` is data, and reading a log is
        not an action that changes anything, so it is deliberately not an
        ``InstanceAction``."""
        assert set(InstanceAction) == {InstanceAction.STOP, InstanceAction.FORGET}

        record = a_record(registry, log_path="/tmp/x.log")
        registry.probe.says(record, Liveness.UNKNOWN)

        view = reaper.view(record)
        assert view.log_path == "/tmp/x.log"
        assert view.actions == [InstanceAction.FORGET]


# -- R5.4: stop refuses on UNKNOWN ----------------------------------------


class TestStopOnAnUnprovableIdentity:
    def test_it_raises_rather_than_signalling(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        with pytest.raises(LivenessUnknownError):
            reaper.stop(record.id)

    def test_the_message_names_the_instance_and_the_command_to_run_instead(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """AC8. A refusal that does not say what to do next ships a row the
        operator cannot clear by any means."""
        record = a_record(registry, id="demo-x", name="x", pid=461)
        registry.probe.says(record, Liveness.UNKNOWN)

        with pytest.raises(LivenessUnknownError) as raised:
            reaper.stop(record.id)

        message = str(raised.value)
        assert "cannot prove x (pid 461) is still the same process" in message
        assert "nothing was signalled" in message
        assert "python -m lore_eden.instances forget demo-x" in message

    def test_it_signals_nothing_deletes_nothing_and_removes_no_data(
        self, reaper: Any, registry: FileInstanceRegistry, tmp_path: Path
    ) -> None:
        """R5.4.3's proving test. ``os.kill`` and ``os.killpg`` are replaced
        with objects that fail the test if they are reached, and ``rmtree``
        likewise: "it refused" is not the claim — "it refused and touched
        nothing" is."""
        data_dir = tmp_path / "data" / "demo-x"
        data_dir.mkdir(parents=True)
        log_path = tmp_path / "demo-x.log"
        log_path.write_text("booted\n", encoding="utf-8")
        record = a_record(registry, data_dir=str(data_dir), log_path=str(log_path))
        registry.probe.says(record, Liveness.UNKNOWN)

        def refuse(*args: Any, **kwargs: Any) -> None:
            raise AssertionError(f"nothing should have been signalled or removed: {args}")

        with (
            mock.patch.object(manager_module.os, "kill", side_effect=refuse),
            mock.patch.object(manager_module.os, "killpg", side_effect=refuse),
            mock.patch.object(manager_module.shutil, "rmtree", side_effect=refuse),
        ):
            with pytest.raises(LivenessUnknownError):
                reaper.stop(record.id)

        assert registry.get(record.id) is not None
        assert data_dir.exists()
        assert log_path.exists()

    def test_a_self_registered_unprovable_record_is_not_a_not_managed_error(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """R5.4.5. "Stop it where it was started" is wrong advice for a record
        nobody can prove is still running, and the two failures are retried
        differently."""
        record = a_record(registry, registration=RegistrationSource.SELF)
        registry.probe.says(record, Liveness.UNKNOWN)

        with pytest.raises(LivenessUnknownError):
            reaper.stop(record.id)


class TestStopOnAProvedIdentity:
    """The branches the refusal must not disturb."""

    def test_a_live_self_registration_still_refuses_as_not_managed(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, registration=RegistrationSource.SELF)
        registry.probe.says(record, Liveness.ALIVE)

        with pytest.raises(NotManagedError):
            reaper.stop(record.id)

    def test_a_dead_self_registration_is_removed_as_a_stale_file(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, registration=RegistrationSource.SELF)
        registry.probe.says(record, Liveness.DEAD)

        reaper.stop(record.id)

        assert registry.get(record.id) is None

    def test_a_dead_launched_record_is_dismissed_without_signalling(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.DEAD)

        def refuse(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("a proved-dead record needs no signal")

        with mock.patch.object(manager_module.os, "killpg", side_effect=refuse):
            reaper.stop(record.id)

        assert registry.get(record.id) is None

    def test_stop_does_not_exist_on_a_view_only_manager(self, viewer: Any) -> None:
        """R5.4.1. Not a method that refuses — the attribute is absent, so a
        wrong handle is a failure at the call rather than a flag the callee
        consults."""
        assert not hasattr(viewer, "stop")

    def test_a_record_taken_by_another_writer_mid_stop_is_not_signalled(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """R5.4.2. The three-step ``get()`` / ``is_alive()`` / ``killpg()`` at
        ``manager.py:301-332`` had no lock and no version predicate, against a
        ``put()`` that is temp-then-``os.replace`` with last writer winning.
        The token is now checked inside the same write as the reclaim, so a
        record that changed in between signals nothing."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.ALIVE)
        real_lock = registry.lock

        @contextmanager
        def overwrite_then_lock() -> Iterator[None]:
            registry.put(record.model_copy(update={"identity_token": "a-different-process"}))
            with real_lock():
                yield

        def refuse(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("the record was not ours; nothing should have been signalled")

        with (
            mock.patch.object(registry, "lock", overwrite_then_lock),
            mock.patch.object(manager_module.os, "killpg", side_effect=refuse),
        ):
            with pytest.raises(EXPECTED_FAILURES):
                reaper.stop(record.id)


# -- R5.5 / AC10: the SIGKILL escalation ----------------------------------

_IGNORES_SIGTERM = (
    "import os, signal, sys, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    # Only now is it safe to signal: `Popen` returns before the interpreter has
    # started, so a SIGTERM sent straight after it lands on a process with the
    # default disposition and kills the child the test needs alive.
    "os.write(1, b'ready')\n"
    "sys.stdout.flush()\n"
    "time.sleep(30)\n"
)


class TestTheSigkillEscalation:
    """AC10, J6. The "has it gone?" poll may keep answering from bare group
    existence — a wrong "gone" there ends the loop having signalled *nothing*.
    The ``SIGKILL`` step may not: a pid recycled inside the ten-second grace
    window is exactly the stranger AC1 forbids killing, and this is
    structurally opencode's conceded gap.
    """

    @pytest.fixture
    def stubborn(self, reaper: Any, registry: FileInstanceRegistry) -> Iterator[Any]:
        """A real process group that ignores SIGTERM, so the loop reaches its
        deadline rather than the escalation being faked."""
        import sys

        child = subprocess.Popen(  # noqa: S603 - fixed argv
            [sys.executable, "-c", _IGNORES_SIGTERM],
            start_new_session=True,
            stdout=subprocess.PIPE,
        )
        assert child.stdout is not None
        assert child.stdout.read(5) == b"ready", "the child never installed its handler"
        record = a_record(registry, id="stubborn", pid=child.pid, pgid=child.pid)
        reaper._children["stubborn"] = child
        yield child, record
        reaper._children.pop("stubborn", None)
        if child.poll() is None:
            child.kill()
            child.wait()

    def test_it_does_not_sigkill_when_identity_cannot_be_proved_at_the_deadline(
        self, reaper: Any, registry: FileInstanceRegistry, stubborn: Any
    ) -> None:
        """``ALIVE`` at the SIGTERM step and ``UNKNOWN`` at the deadline: the
        pid was recycled inside the grace window, and whoever holds it now is
        not ours to kill."""
        child, record = stubborn
        # The loop's "has it gone?" poll asks the process table, not the
        # probe, so the one scripted answer is the re-probe at the deadline.
        registry.probe.scripted = [answer(Liveness.UNKNOWN)]
        sent: list[int] = []
        real_killpg = os.killpg

        def record_signal(pgid: int, sig: int) -> None:
            sent.append(sig)
            if sig != signal.SIGKILL:
                real_killpg(pgid, sig)

        with (
            mock.patch.object(manager_module, "STOP_GRACE_SECONDS", 0.2),
            mock.patch.object(manager_module, "_POLL_SECONDS", 0.05),
            mock.patch.object(manager_module.os, "killpg", side_effect=record_signal),
        ):
            reaper._terminate(record, "stubborn")

        assert signal.SIGTERM in sent
        assert signal.SIGKILL not in sent
        assert child.poll() is None, "the process was left alone, which is the point"

    def test_it_does_sigkill_when_identity_is_proved_throughout(
        self, reaper: Any, registry: FileInstanceRegistry, stubborn: Any
    ) -> None:
        """The other branch, and the reason the test above is not vacuous: a
        criterion about a partial fix needs a test on the side that must keep
        working (recorded learning)."""
        child, record = stubborn
        registry.probe.default = Liveness.ALIVE
        sent: list[int] = []
        real_killpg = os.killpg

        def record_signal(pgid: int, sig: int) -> None:
            sent.append(sig)
            real_killpg(pgid, sig)

        with (
            mock.patch.object(manager_module, "STOP_GRACE_SECONDS", 0.2),
            mock.patch.object(manager_module, "_POLL_SECONDS", 0.05),
            mock.patch.object(manager_module.os, "killpg", side_effect=record_signal),
        ):
            reaper._terminate(record, "stubborn")

        assert signal.SIGKILL in sent
        child.wait(timeout=5)

    def test_a_record_proved_dead_at_the_deadline_is_left_alone(
        self, reaper: Any, registry: FileInstanceRegistry, stubborn: Any
    ) -> None:
        """It is already gone; a SIGKILL would land on whatever took the pid."""
        _child, record = stubborn
        registry.probe.scripted = [answer(Liveness.DEAD)]
        sent: list[int] = []
        real_killpg = os.killpg

        def record_signal(pgid: int, sig: int) -> None:
            sent.append(sig)
            if sig != signal.SIGKILL:
                real_killpg(pgid, sig)

        with (
            mock.patch.object(manager_module, "STOP_GRACE_SECONDS", 0.2),
            mock.patch.object(manager_module, "_POLL_SECONDS", 0.05),
            mock.patch.object(manager_module.os, "killpg", side_effect=record_signal),
        ):
            reaper._terminate(record, "stubborn")

        assert signal.SIGKILL not in sent

    def test_the_refusal_is_logged_with_the_record_and_the_reason(
        self,
        reaper: Any,
        registry: FileInstanceRegistry,
        stubborn: Any,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """R5.5.2. A process left running with nothing said about it is a port
        held by nobody's record; the warning is the only trace there is."""
        _child, record = stubborn
        registry.probe.scripted = [answer(Liveness.UNKNOWN, LivenessReason.IDENTITY_UNPROVABLE)]
        real_killpg = os.killpg

        def record_signal(pgid: int, sig: int) -> None:
            if sig != signal.SIGKILL:
                real_killpg(pgid, sig)

        with (
            caplog.at_level("WARNING"),
            mock.patch.object(manager_module, "STOP_GRACE_SECONDS", 0.2),
            mock.patch.object(manager_module, "_POLL_SECONDS", 0.05),
            mock.patch.object(manager_module.os, "killpg", side_effect=record_signal),
        ):
            reaper._terminate(record, "stubborn")

        warnings = " ".join(r.getMessage() for r in caplog.records if r.levelname == "WARNING")
        assert "stubborn" in warnings
        assert "identity_unprovable" in warnings


# -- R6: forget ------------------------------------------------------------


class TestForget:
    def test_it_deletes_the_record(self, viewer: Any, registry: FileInstanceRegistry) -> None:
        record = a_record(registry)

        viewer.forget(record.id)

        assert registry.get(record.id) is None

    def test_it_is_reachable_on_a_manager_with_no_reclaim_capability(
        self, viewer: Any, registry: FileInstanceRegistry
    ) -> None:
        """R6.2, and AC5's reason for existing: without it, ``stop()`` refusing
        on ``UNKNOWN`` ships a class of row no operator can ever clear."""
        a_record(registry)

        assert not hasattr(viewer, "stop")
        viewer.forget("demo-x")

    def test_it_cannot_signal_even_on_a_live_record(
        self, viewer: Any, registry: FileInstanceRegistry
    ) -> None:
        """R6.3, structurally. ``os.kill`` and ``os.killpg`` are replaced with
        objects that fail the test when called: the dialog promises "nothing is
        signalled", and this is that promise."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.ALIVE)

        def refuse(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("forget signals nothing")

        with (
            mock.patch.object(manager_module.os, "kill", side_effect=refuse),
            mock.patch.object(manager_module.os, "killpg", side_effect=refuse),
        ):
            viewer.forget(record.id)

        assert registry.get(record.id) is None

    def test_it_leaves_the_data_directory_and_the_log_in_place(
        self, viewer: Any, registry: FileInstanceRegistry, tmp_path: Path
    ) -> None:
        """R6.1, matching the dialog copy word for word: "This removes the
        registry record only." A forget that deleted the log would destroy the
        evidence for a process that may still be running."""
        data_dir = tmp_path / "data" / "demo-x"
        data_dir.mkdir(parents=True)
        log_path = tmp_path / "demo-x.log"
        log_path.write_text("booted\n", encoding="utf-8")
        record = a_record(registry, data_dir=str(data_dir), log_path=str(log_path))

        viewer.forget(record.id)

        assert data_dir.exists()
        assert log_path.exists()

    def test_forgetting_what_is_not_there_is_a_not_found(self, viewer: Any) -> None:
        from lore_eden.instances import InstanceNotFoundError

        with pytest.raises(InstanceNotFoundError):
            viewer.forget("never-registered")


# -- R5.4.4 / R9.5: the agent and HTTP surfaces ---------------------------


class TestHowTheRefusalIsReported:
    def test_it_is_its_own_failure_kind_rather_than_not_managed(self) -> None:
        """R5.4.4. ``failures.py``'s own docstring is that a caller which
        cannot tell "that will never work" from "that may work later" retries
        the wrong one — and an unknown verdict may resolve on a later probe."""
        failure, _detail = classify(LivenessUnknownError("cannot prove it"))

        assert failure.kind is FailureKind.LIVENESS_UNKNOWN
        assert failure.status == 409
        assert failure.retryable is True

    def test_not_managed_stays_as_it_was(self) -> None:
        """The branch the new kind must not disturb: "stop it where it was
        started" never becomes true by retrying."""
        failure, _detail = classify(NotManagedError("registered itself"))

        assert failure.kind is FailureKind.NOT_MANAGED
        assert failure.retryable is False

    def test_the_refusal_is_an_expected_failure_so_callers_catch_it(self) -> None:
        """Unlisted, it escapes every caller's ``except EXPECTED_FAILURES`` and
        reaches an MCP client as bare exception text with no ``error_kind``."""
        assert LivenessUnknownError in EXPECTED_FAILURES


class TestTheMcpSurface:
    def test_the_unknown_next_step_is_among_the_explicit_branches(self) -> None:
        """R9.5's placement constraint, as a test. ``_next_step`` ends in a
        bare ``return`` that serves ``starting``; a branch appended after that
        line is dead code no test can tell from a missing branch."""
        import ast
        import inspect
        import textwrap

        source = textwrap.dedent(inspect.getsource(tools_module._next_step))
        function = ast.parse(source).body[0]
        assert isinstance(function, ast.FunctionDef)
        branches = [node for node in function.body if isinstance(node, ast.If)]
        trailing = [node for node in function.body if isinstance(node, ast.Return)]

        assert len(trailing) == 1, "the bare fallback is not the only trailing return"
        assert function.body[-1] is trailing[0]
        assert len(branches) == 4, "unknown is not among the explicit branches"

    def test_the_unknown_advice_is_not_the_starting_advice(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """What the placement test above protects: a missing branch falls
        through to "Still starting", which tells an agent to keep polling for a
        transition that will never come."""
        unprovable = a_record(registry, id="demo-x", pid=1001)
        registry.probe.says(unprovable, Liveness.UNKNOWN)
        starting = a_record(registry, id="demo-y", pid=1002, ready_at=None)
        registry.probe.says(starting, Liveness.ALIVE)

        advice = tools_module._next_step(reaper.view(unprovable))

        assert advice != tools_module._next_step(reaper.view(starting))
        assert "nothing was signalled" in advice
        assert "Poll instance_status again" in advice
        assert "person's call" in advice

    def test_the_summary_carries_the_reason_the_actions_and_the_provenance(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, pid=461)
        registry.probe.says(record, Liveness.UNKNOWN)

        summary = tools_module._summary(reaper.view(record))

        assert summary["state"] == "unknown"
        assert summary["liveness_detail"] is not None
        assert summary["actions"] == ["forget"]
        assert summary["registration"] == "launcher"
        assert "managed" not in summary

    def test_there_is_no_forget_tool(self) -> None:
        """Clearing the record of a possibly-live process is a person's
        judgement, so the agent surface gets the verdict and the advice, not
        the button."""
        from lore_eden.instances import INSTANCE_TOOL_NAMES

        assert INSTANCE_TOOL_NAMES == (
            "list_instances",
            "launch_instance",
            "instance_status",
            "restart_instance",
            "stop_instance",
        )


class TestTheHttpSurface:
    @pytest.fixture
    def client(self, reaper: Any) -> TestClient:
        app = FastAPI()
        app.include_router(make_instances_router(lambda: reaper), prefix="/api/instances")
        return TestClient(app)

    def test_forget_is_a_post_answering_204(
        self, client: TestClient, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry)

        response = client.post(f"/api/instances/{record.id}/forget")

        assert response.status_code == 204
        assert registry.get(record.id) is None

    def test_forgetting_an_unknown_id_is_a_404_with_the_shared_detail(
        self, client: TestClient
    ) -> None:
        response = client.post("/api/instances/never-registered/forget")

        assert response.status_code == 404
        assert "never-registered" in response.json()["detail"]

    def test_the_existing_delete_is_unchanged(
        self, client: TestClient, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.DEAD)

        assert client.delete(f"/api/instances/{record.id}").status_code == 204

    def test_stopping_an_unprovable_instance_is_a_409(
        self, client: TestClient, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        response = client.delete(f"/api/instances/{record.id}")

        assert response.status_code == 409
        assert "forget" in response.json()["detail"]

    def test_a_listing_with_an_unprovable_row_is_still_a_200(
        self, client: TestClient, registry: FileInstanceRegistry
    ) -> None:
        """AC7, from the server's side: a probe that cannot answer is not a
        listing failure, so the row is present and readable rather than the
        whole listing erroring."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        payload = client.get("/api/instances").json()

        assert [(i["id"], i["state"]) for i in payload["instances"]] == [(record.id, "unknown")]
        assert payload["instances"][0]["liveness_detail"] is not None
        assert payload["unreadable"] == []


# -- R9.1-R9.4: the CLI ---------------------------------------------------


class TestTheCli:
    @pytest.fixture(autouse=True)
    def _in_this_registry(self, registry: FileInstanceRegistry) -> Iterator[None]:
        """The CLI builds its own registry from the environment, so its probe
        is the host's. Patched to the scripted one, because ``UNKNOWN`` is not
        reachable on either CI or the development machine by accident."""
        with (
            mock.patch.dict(os.environ, {"LORE_EDEN_INSTANCES_DIR": str(registry.root)}),
            mock.patch.object(
                cli,
                "FileInstanceRegistry",
                lambda *a, **k: FileInstanceRegistry(registry.root, probe=registry.probe),
            ),
        ):
            yield

    def test_list_prints_the_unknown_state_value(
        self, registry: FileInstanceRegistry, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R9.1. The enum value, not the browser's "Can't tell": the CLI, the
        JSON and MCP all print ``unknown``, and only the browser relabels it."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        assert cli.main(["--project", "demo", "list"]) == 0

        assert "\tunknown\t" in capsys.readouterr().out

    def test_url_treats_unknown_as_not_connectable(
        self, registry: FileInstanceRegistry, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R9.2. The documented contract is that a caller's ``|| fallback`` is
        taken when nothing live matches, and printing a URL whose owner cannot
        be proved aims a script at a port someone else may now hold."""
        record = a_record(registry, name="api")
        registry.probe.says(record, Liveness.UNKNOWN)

        code = cli.main(["--project", "demo", "url", "api"])

        captured = capsys.readouterr()
        assert code == 1
        assert captured.out == ""
        assert "cannot prove" in captured.err

    @pytest.mark.parametrize(
        ("liveness", "code"),
        [
            pytest.param(Liveness.ALIVE, 0, id="alive-is-connectable"),
            pytest.param(Liveness.DEAD, 1, id="dead-is-not"),
        ],
    )
    def test_url_on_a_proved_verdict_is_unchanged(
        self,
        registry: FileInstanceRegistry,
        capsys: pytest.CaptureFixture[str],
        liveness: Liveness,
        code: int,
    ) -> None:
        record = a_record(registry, name="api")
        registry.probe.says(record, liveness)

        assert cli.main(["--project", "demo", "url", "api"]) == code

        captured = capsys.readouterr()
        assert captured.out.strip() == (record.url if code == 0 else "")

    def test_url_of_a_stalled_instance_is_still_connectable(
        self, registry: FileInstanceRegistry, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Connectable is ``state in {starting, ready, stalled}``: a stalled
        instance is running and holding its port, which is a different answer
        from exited."""
        record = a_record(
            registry,
            name="api",
            ready_at=None,
            started_at=datetime.now(timezone.utc) - timedelta(seconds=9999),
            ready_timeout_seconds=1,
        )
        registry.probe.says(record, Liveness.ALIVE)

        assert cli.main(["--project", "demo", "url", "api"]) == 0
        assert capsys.readouterr().out.strip() == record.url

    def test_stop_on_an_unprovable_instance_exits_1_with_the_command_to_run(
        self, registry: FileInstanceRegistry, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R9.3. The message already carries the exact command; the CLI's job
        is to print it rather than to traceback."""
        record = a_record(registry, id="demo-x", name="api")
        registry.probe.says(record, Liveness.UNKNOWN)

        code = cli.main(["--project", "demo", "stop", "api"])

        assert code == 1
        assert "python -m lore_eden.instances forget demo-x" in capsys.readouterr().err
        assert registry.get("demo-x") is not None

    def test_forget_clears_the_record_and_exits_0(self, registry: FileInstanceRegistry) -> None:
        """R9.4, R6.6."""
        record = a_record(registry, id="demo-x", name="api")
        registry.probe.says(record, Liveness.UNKNOWN)

        assert cli.main(["--project", "demo", "forget", "api"]) == 0
        assert registry.get("demo-x") is None

    def test_forget_of_nothing_exits_1_on_stderr(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli.main(["--project", "demo", "forget", "nothing-here"]) == 1
        assert "nothing-here" in capsys.readouterr().err


# -- R5.3.2: the two rounding sites in `spec.py` --------------------------


class TestATemplateWillNotAimAClientAtAnUnprovableServer:
    """R5.3.2's fifth and sixth rows — ``spec.py:_targets`` (the choices a
    launch form offers) and ``spec.py:_resolve_target`` (what a launch request
    resolves to). They are the two sites in that table nothing else here
    reaches.

    Both round ``UNKNOWN`` to **excluded**, for the reason ``find_main`` does:
    a client is launched with the chosen server's URL baked into its
    environment, so a target whose identity cannot be proved aims a long-lived
    process at a port someone else may now hold. ``registry.is_alive`` was the
    one call both sites made and it is the call that is gone — but an
    implementation that replaced it with ``liveness(...) is not DEAD`` passes
    every other test in this file, and that reading admits exactly the record
    AC1 is about.
    """

    @pytest.fixture
    def template(self, registry: FileInstanceRegistry) -> SpecTemplate:
        spec = TemplateSpec.model_validate(
            {
                "name": "web",
                "kind": "client",
                "command": ["/bin/true"],
                "target": {"env": "API_URL", "allow_main": False},
            }
        )
        return SpecTemplate(
            spec, name="demo/web", project="demo", worktrees=lambda: [], registry=registry
        )

    def _choices(self, template: SpecTemplate) -> list[str]:
        target = next(p for p in template.describe().params if p.key == "target")
        return list(target.choices or [])

    def test_an_unprovable_server_is_not_offered_as_a_target(
        self, template: SpecTemplate, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, kind=InstanceKind.SERVER)
        registry.probe.says(record, Liveness.UNKNOWN)

        assert self._choices(template) == []

    def test_a_proved_live_server_is_still_offered(
        self, template: SpecTemplate, registry: FileInstanceRegistry
    ) -> None:
        """The branch the exclusion must not disturb: without it the form
        offers nothing at all and every client template is unlaunchable."""
        record = a_record(registry, kind=InstanceKind.SERVER)
        registry.probe.says(record, Liveness.ALIVE)

        assert self._choices(template) == [record.id]

    def test_resolving_an_unprovable_target_refuses_without_claiming_it_is_gone(
        self, template: SpecTemplate, registry: FileInstanceRegistry
    ) -> None:
        """"server x is no longer running" is the message for a *proved* dead
        one, and it is false here — nobody knows whether it is running. A
        refusal that misreports why sends the operator to relaunch a server
        that may be serving on that port right now.
        """
        record = a_record(registry, kind=InstanceKind.SERVER)
        registry.probe.says(record, Liveness.UNKNOWN)

        with pytest.raises(TemplateParamError) as raised:
            template._resolve_target(registry, record.id)

        message = str(raised.value)
        assert record.id in message
        assert "no longer running" not in message
        assert "prove" in message

    def test_resolving_a_proved_dead_target_says_what_it_always_said(
        self, template: SpecTemplate, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, kind=InstanceKind.SERVER)
        registry.probe.says(record, Liveness.DEAD)

        with pytest.raises(TemplateParamError, match="no longer running"):
            template._resolve_target(registry, record.id)

    def test_resolving_a_proved_live_target_returns_it(
        self, template: SpecTemplate, registry: FileInstanceRegistry
    ) -> None:
        record = a_record(registry, kind=InstanceKind.SERVER)
        registry.probe.says(record, Liveness.ALIVE)

        assert template._resolve_target(registry, record.id).id == record.id


# -- R5.5.4: what a listing costs the host --------------------------------


class TestWhatAListingCostsTheHost:
    """R5.5.4, and R2's measured risk. On a ``/proc``-less host every verdict
    spawns a ``ps``, and the live registry holds nine records — so a listing
    that probes per *read* rather than per *record* turns one poll into dozens
    of processes, every five seconds, while nobody is looking at the panel.

    Measured where it is spent: ``ScriptedProbe`` records only what got past
    its memo, so ``asked`` counts what reached the host rather than how often a
    caller asked.
    """

    def test_three_records_cost_three_probes_inside_one_window(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        for index in range(3):
            record = a_record(registry, id=f"demo-{index}", name=f"n{index}", pid=5000 + index)
            registry.probe.says(record, Liveness.ALIVE)
        registry.probe.asked.clear()
        registry.probe.scans = 0

        listing = reaper.list()

        assert len(listing.instances) == 3
        assert registry.probe.scans >= 1, "the listing opened no memoised window"
        assert len(registry.probe.asked) == 3, registry.probe.asked

    def test_the_window_closes_so_the_next_listing_re_probes(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        """The other half: a memo that outlived the listing would report a
        process that has since stopped as ``ready`` for as long as the registry
        object lived — which, in the server, is the whole process lifetime."""
        record = a_record(registry)
        registry.probe.says(record, Liveness.ALIVE)
        reaper.list()
        registry.probe.asked.clear()

        reaper.list()

        assert len(registry.probe.asked) == 1


# -- R9.5: the evidence an unknown row still carries ----------------------


class TestInspectKeepsTheHealthProbe:
    """R9.5's closing clause: ``_inspect`` keeps ``health`` for an ``unknown``
    view, and **only** ``EXITED`` suppresses it. A successful health check on a
    row whose identity cannot be proved is the most useful thing an operator or
    an agent can be handed — it says *something* is answering on that port —
    and the natural reading of "unknown means we know nothing" is to suppress
    it, which throws that evidence away for the one state that needs it.
    """

    def test_an_unprovable_instance_is_still_health_probed(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        import json

        record = a_record(registry)
        registry.probe.says(record, Liveness.UNKNOWN)

        payload = json.loads(tools_module._inspect(reaper, {"instance_id": record.id}))

        assert payload["instance"]["state"] == "unknown"
        assert payload["health"] is not None

    def test_a_proved_dead_instance_is_not(
        self, reaper: Any, registry: FileInstanceRegistry
    ) -> None:
        import json

        record = a_record(registry)
        registry.probe.says(record, Liveness.DEAD)

        payload = json.loads(tools_module._inspect(reaper, {"instance_id": record.id}))

        assert payload["instance"]["state"] == "exited"
        assert payload["health"] is None
