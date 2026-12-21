"""The identity token, and the verdict table it feeds.

AC1 and AC11, spec R2 and R3. Three things here are not test preferences but
design constraints the context stage measured:

- **No environment runs both probes.** CI is ``ubuntu-latest`` on every job and
  development happens on darwin, which has no ``/proc``. So neither probe is
  exercised against the host it was written for: ``ProcStatIdentity`` is driven
  by a temporary ``/proc``-shaped tree, and ``PsIdentity`` by a fixed output
  string through a fake runner. That is also why probe selection is a
  constructor argument rather than a ``sys.platform`` branch (R2.6) — an inline
  branch would make one probe unreachable from every environment that exists.
- **The ``comm`` field can contain ``") ("``.** ``/proc/<pid>/stat`` field 2 is
  the executable name in parentheses, so ``content.split()[21]`` reads the
  wrong field for a process whose name has a space or a bracket in it. The
  fixture's ``comm`` is adversarial on purpose (R2.3).
- **``ps -o lstart=`` is TZ dependent.** Measured on darwin: one pid at one
  instant reads ``Tue Nov 24 21:51:05 2026`` ambient and
  ``Wed Nov 25 02:51:05 2026`` under ``TZ=UTC``. One assertion holds the
  pinning closed — the same token under two ambient zones (R2.4).

Pid existence is taken from the real process table rather than a mock: this
process is alive, and ``_ABSENT_PID`` is not. ``os.kill(pid, 0)`` is the one
observation both probes share, and faking it would fake away row 5.
"""

from __future__ import annotations

import ast
import os
import socket
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from lore_eden.supervision import (
    Liveness,
    LivenessReason,
    NoIdentityProbe,
    ProbeKind,
    ProcStatIdentity,
    PsIdentity,
)
from lore_eden.supervision import identity as identity_module


def _package_modules() -> list[Path]:
    from test_supervision_packaging import package_modules

    return package_modules()


def _attribute_path(node: ast.Attribute) -> str:
    """``sys.platform`` for ``ast.Attribute(Name("sys"), "platform")``."""
    if isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return node.attr


def _code_only(path: Path) -> str:
    """The module with its docstrings removed.

    A needle drawn from the module's own vocabulary is unfalsifiable, and the
    prose explaining a rule is exactly where that vocabulary appears. What is
    under test is the code.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(ast.fix_missing_locations(tree))


#: Above the Linux and darwin pid ceilings, so no process can hold it.
_ABSENT_PID = 2**22 + 7

#: A real process this host can see: this one.
_LIVE_PID = os.getpid()

_BOOT_ID = "9d4e7a1c-0f3b-4a8e-bd27-5c6f1a2b3c4d"
_OTHER_BOOT_ID = "00000000-1111-2222-3333-444444444444"

#: Field 22 of ``/proc/<pid>/stat``, in raw clock ticks since boot.
_START_TICKS = 884411

#: ``comm`` is the executable name in parentheses and may contain ") (" —
#: a process can be named anything, including something that looks like the
#: field separator. ``content.split()[21]`` reads the wrong field for this one.
_ADVERSARIAL_COMM = "my) (server"

#: ``ps -p <pid> -o lstart=`` prints the headerless form with trailing padding.
_LSTART_UTC = "Wed Nov 25 02:51:05 2026   "
#: The same instant as `_LSTART_UTC`, printed by a `ps` whose TZ was ambient.
_LSTART_AMBIENT = "Tue Nov 24 21:51:05 2026   "
_LSTART_EPOCH = int(datetime(2026, 11, 25, 2, 51, 5, tzinfo=timezone.utc).timestamp())


# -- the /proc fixture ------------------------------------------------------


def write_proc_tree(
    root: Path,
    *,
    boot_id: str = _BOOT_ID,
    pids: dict[int, int] | None = None,
    comm: str = _ADVERSARIAL_COMM,
) -> Path:
    """A ``/proc``-shaped tree: a ``boot_id`` and a ``stat`` file per pid.

    ``pids`` maps a pid to its field-22 tick count. A pid left out of it has
    no ``stat`` file, which is how an unreadable start time is staged.
    """
    boot = root / "sys" / "kernel" / "random"
    boot.mkdir(parents=True, exist_ok=True)
    (boot / "boot_id").write_text(f"{boot_id}\n", encoding="utf-8")
    for pid, ticks in (pids or {}).items():
        entry = root / str(pid)
        entry.mkdir(parents=True, exist_ok=True)
        # Fields 1..22 of the real format, with field 22 at its real position.
        before = [str(pid), f"({comm})", "S", "1", str(pid), str(pid), "0", "-1", "4194304"]
        middle = [str(n) for n in range(100, 112)]  # fields 10..21
        (entry / "stat").write_text(
            " ".join([*before, *middle, str(ticks), "1", "2", "3"]) + "\n", encoding="utf-8"
        )
    return root


@pytest.fixture
def proc_root(tmp_path: Path) -> Path:
    return write_proc_tree(tmp_path / "proc", pids={_LIVE_PID: _START_TICKS})


@pytest.fixture
def proc_probe(proc_root: Path) -> ProcStatIdentity:
    return ProcStatIdentity(proc_root=proc_root)


# -- the fake `ps` runner ---------------------------------------------------


class FakePsRunner:
    """A ``ps`` that prints what it was told to, and records how it was called."""

    def __init__(self, output: str | OSError = _LSTART_UTC) -> None:
        self.output = output
        self.calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def __call__(self, argv: Sequence[str], env: Any) -> str:
        self.calls.append((tuple(argv), dict(env)))
        if isinstance(self.output, OSError):
            raise self.output
        return self.output


@pytest.fixture
def ps_probe() -> PsIdentity:
    return PsIdentity(FakePsRunner())


def token_for(probe: Any, pid: int) -> str:
    return probe.mint(pid)


# -- R2.1: the token form ---------------------------------------------------


class TestTheTokenForm:
    """R2.1. A single line of ``key=value`` pairs, in a fixed order, with the
    probe kind that minted it among them."""

    def test_a_proc_stat_token_names_its_probe_host_boot_pid_and_raw_ticks(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        minted = proc_probe.mint(_LIVE_PID)

        assert minted == (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_LIVE_PID}|start={_START_TICKS}"
        )

    def test_a_ps_token_names_its_probe_and_carries_no_boot_value(
        self, ps_probe: PsIdentity
    ) -> None:
        """``boot_id`` is a Linux value. A ``ps`` token has no equivalent, and
        says so by leaving the field empty rather than inventing one."""
        minted = ps_probe.mint(_LIVE_PID)

        assert minted == (
            f"probe=ps_lstart|host={socket.gethostname()}|boot="
            f"|pid={_LIVE_PID}|start={_LSTART_EPOCH}"
        )

    @pytest.mark.parametrize("probe_name", ["proc_probe", "ps_probe"])
    def test_no_value_in_a_token_contains_the_separators(
        self, probe_name: str, request: pytest.FixtureRequest
    ) -> None:
        """A value carrying ``|`` or ``=`` would make the token ambiguous to
        the one module that reads it."""
        minted = request.getfixturevalue(probe_name).mint(_LIVE_PID)

        pairs = [part.split("=", 1) for part in minted.split("|")]
        assert [len(pair) for pair in pairs] == [2] * 5
        for _key, value in pairs:
            assert "|" not in value

    def test_minting_the_same_pid_twice_gives_the_same_token(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """The token is a fact about the process, not about the moment it was
        asked. A token that varied would answer ``pid_reused`` against itself."""
        assert proc_probe.mint(_LIVE_PID) == proc_probe.mint(_LIVE_PID)


# -- R2.2 and R2.3: reading /proc ------------------------------------------


class TestTheProcStatProbe:
    def test_it_reads_field_22_through_the_last_bracket_not_by_splitting_on_space(
        self, tmp_path: Path
    ) -> None:
        """R2.3. ``comm`` holds ``") ("`` here, so a probe that did
        ``content.split()[21]`` reads a different field and mints a token that
        never matches. The parse splits on the **last** ``)``.
        """
        root = write_proc_tree(
            tmp_path / "proc", pids={_LIVE_PID: _START_TICKS}, comm=_ADVERSARIAL_COMM
        )
        probe = ProcStatIdentity(proc_root=root)

        assert probe.mint(_LIVE_PID).endswith(f"|start={_START_TICKS}")

    def test_a_comm_with_no_bracket_trouble_reads_the_same_field(self, tmp_path: Path) -> None:
        """The other branch: the easy name must give the same answer, or the
        parse has been fixed by reading some other field entirely."""
        root = write_proc_tree(tmp_path / "proc", pids={_LIVE_PID: _START_TICKS}, comm="python3")
        probe = ProcStatIdentity(proc_root=root)

        assert probe.mint(_LIVE_PID).endswith(f"|start={_START_TICKS}")

    def test_the_start_value_is_raw_ticks_and_no_clock_is_consulted(
        self, proc_probe: ProcStatIdentity, tmp_path: Path
    ) -> None:
        """R2.2, J2. Not ``btime + ticks/HZ``: ``proc_stat(5)`` guarantees
        nothing about ``btime`` across a clock step, an NTP slew or a
        suspend, and a drift's failure mode is a false ``pid_reused`` →
        ``DEAD`` → terminating the live owner the record really names. The
        fixture has no ``/proc/stat`` at all, so a probe that reached for
        ``btime`` could not mint anything.
        """
        assert not (proc_probe.proc_root / "stat").exists()

        minted = proc_probe.mint(_LIVE_PID)

        assert minted.endswith(f"|start={_START_TICKS}")

    def test_the_boot_value_is_the_kernels_boot_id_stripped(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """``boot_id`` is written with a trailing newline, and a token must
        carry no whitespace."""
        assert f"|boot={_BOOT_ID}|" in proc_probe.mint(_LIVE_PID)


# -- R2.4: reading `ps`, with the environment pinned ------------------------


class TestThePsProbe:
    def test_it_asks_ps_for_exactly_one_pids_headerless_start_time(self) -> None:
        runner = FakePsRunner()
        PsIdentity(runner).mint(_LIVE_PID)

        [(argv, _env)] = runner.calls
        assert argv == ("ps", "-p", str(_LIVE_PID), "-o", "lstart=")

    def test_the_child_environment_is_built_explicitly_and_pins_the_format(self) -> None:
        """R2.4, J3. ``LC_ALL`` fixes the month and weekday names; ``TZ`` fixes
        the hour. Nothing is inherited, so a developer's ambient ``TZ`` or
        ``LC_TIME`` cannot change what is minted."""
        runner = FakePsRunner()
        PsIdentity(runner).mint(_LIVE_PID)

        [(_argv, env)] = runner.calls
        assert env == {"LC_ALL": "C", "TZ": "UTC"}

    def test_the_headerless_forms_trailing_padding_is_stripped(self) -> None:
        """``-o lstart=`` pads its column; the padding is not part of the time."""
        padded = PsIdentity(FakePsRunner(_LSTART_UTC)).mint(_LIVE_PID)
        bare = PsIdentity(FakePsRunner(_LSTART_UTC.strip())).mint(_LIVE_PID)

        assert padded == bare
        assert padded.endswith(f"|start={_LSTART_EPOCH}")

    @pytest.mark.parametrize(
        ("printed", "epoch"),
        [
            pytest.param(
                "Wed Nov 25 02:51:05 2026",
                int(datetime(2026, 11, 25, 2, 51, 5, tzinfo=timezone.utc).timestamp()),
                id="two-digit-day",
            ),
            pytest.param(
                "Thu Nov  5 02:51:05 2026",
                int(datetime(2026, 11, 5, 2, 51, 5, tzinfo=timezone.utc).timestamp()),
                id="space-padded-single-digit-day",
            ),
        ],
    )
    def test_both_day_forms_ps_prints_are_parsed(self, printed: str, epoch: int) -> None:
        """**The spec's format string is C's, not Python's.** R2.4 writes
        ``"%a %b %e %H:%M:%S %Y"``, which is what `ps` prints; ``%e`` is not a
        CPython ``strptime`` directive and raises
        ``ValueError: 'e' is a bad directive``. Python's ``%d`` accepts the
        space-padded day ``%e`` produces, so ``"%a %b %d %H:%M:%S %Y"`` is the
        parse format — and the first nine days of a month are the case a
        verbatim transcription of the spec would fail on, every verdict
        becoming ``UNKNOWN`` until someone looked.
        """
        minted = PsIdentity(FakePsRunner(printed)).mint(_LIVE_PID)

        assert minted.endswith(f"|start={epoch}")

    def test_the_output_is_parsed_as_utc_rather_than_as_local_time(self) -> None:
        """The string `ps` prints under ``TZ=UTC`` must be read back as UTC. A
        probe that let ``strptime`` default to the ambient zone would mint a
        different epoch on every developer machine for one process."""
        minted = PsIdentity(FakePsRunner(_LSTART_UTC)).mint(_LIVE_PID)

        assert minted.endswith(f"|start={_LSTART_EPOCH}")

    @pytest.mark.parametrize("ambient", ["UTC", "America/New_York", "Asia/Kolkata"])
    def test_the_same_pid_mints_the_same_token_whatever_the_ambient_zone_is(
        self, ambient: str
    ) -> None:
        """**The one assertion that holds J3 closed.** Measured on darwin: the
        same pid at the same instant reads ``Tue Nov 24 21:51:05 2026`` ambient
        and ``Wed Nov 25 02:51:05 2026`` under ``TZ=UTC``. An unpinned probe
        therefore mints and re-reads different tokens for one process, and
        answers ``pid_reused`` → ``DEAD`` on a process that never changed.
        """
        runner = FakePsRunner()
        with mock.patch.dict(os.environ, {"TZ": ambient}):
            minted = PsIdentity(runner).mint(_LIVE_PID)

        assert minted.endswith(f"|start={_LSTART_EPOCH}")
        assert runner.calls[0][1]["TZ"] == "UTC"

    def test_an_ambiently_zoned_ps_would_have_minted_a_different_token(self) -> None:
        """The falsifying half of the test above: the two strings really are
        different tokens, so the assertion is not vacuous."""
        pinned = PsIdentity(FakePsRunner(_LSTART_UTC)).mint(_LIVE_PID)
        unpinned = PsIdentity(FakePsRunner(_LSTART_AMBIENT)).mint(_LIVE_PID)

        assert pinned != unpinned


class TestTheRealRunner:
    """``run_command`` is the one place in the package that spawns, so what it
    does with a nonzero exit is the probe's whole error contract. ``ps`` exists
    on both CI's ubuntu and the development darwin, so this is portable."""

    def test_a_nonzero_ps_exit_is_an_answer_rather_than_an_exception(self) -> None:
        """``ps -p <pid>`` exits 1 for a pid no process holds. Under
        ``check=True`` that is a ``CalledProcessError``, which is neither an
        ``OSError`` the probe catches nor a value it can read — so the probe
        raises out of a listing instead of answering a verdict.
        """
        from lore_eden.supervision import run_command

        output = run_command(
            ["ps", "-p", str(_ABSENT_PID), "-o", "lstart="], {"LC_ALL": "C", "TZ": "UTC"}
        )

        assert output.strip() == ""

    def test_the_real_runner_answers_dead_for_a_pid_nothing_holds(self) -> None:
        """End to end against the host's own ``ps``: an absent pid is
        ``DEAD``/``owner_absent``, not an error and not ``UNKNOWN``. Without it
        ``claimed_ports()`` would never release a port on this host again."""
        from lore_eden.supervision import run_command

        probe = PsIdentity(run_command)
        token = (
            f"probe=ps_lstart|host={socket.gethostname()}|boot="
            f"|pid={_ABSENT_PID}|start={_LSTART_EPOCH}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.OWNER_ABSENT

    def test_it_passes_the_environment_it_was_given_and_inherits_nothing(self) -> None:
        """J3, at the layer that actually spawns. ``FakePsRunner`` proves the
        *probe* composes ``LC_ALL=C``/``TZ=UTC``; it cannot prove the runner
        hands them to the child, and a runner that forgot ``env=`` — or passed
        ``{**os.environ, **env}`` "to be safe" — mints a token that changes
        with the ambient zone while every faked test stays green. The sentinel
        is the half that catches the merge: it is in this process's
        environment and must not reach the child.
        """
        from lore_eden.supervision import run_command

        with mock.patch.dict(
            os.environ, {"TZ": "America/New_York", "LC_ALL": "de_DE.UTF-8", "LORE_EDEN_SENTINEL": "leaked"}
        ):
            printed = run_command(
                ["sh", "-c", 'echo "${TZ-unset}:${LC_ALL-unset}:${LORE_EDEN_SENTINEL-unset}"'],
                {"LC_ALL": "C", "TZ": "UTC"},
            )

        assert printed.strip() == "UTC:C:unset"

    def test_the_real_runner_proves_this_very_process_is_itself(self) -> None:
        """The one test that exercises a real probe against a real process on
        whatever host runs it, which is the only thing the fixtures cannot do."""
        from lore_eden.supervision import run_command

        probe = PsIdentity(run_command)

        answer = probe.verdict(probe.mint(_LIVE_PID))

        assert answer.liveness is Liveness.ALIVE
        assert answer.reason is LivenessReason.IDENTITY_MATCHED


# -- R2.7: pidfd is not the mechanism --------------------------------------


def test_no_module_in_the_package_resolves_a_pid_with_pidfd_open() -> None:
    """R2.7. Rejected with a reason rather than omitted, so a later
    "simplification" does not reach for it: ``os.pidfd_open`` resolves a pid at
    call time and returns an fd to the *new* process for a recycled pid. Its
    reuse-immunity holds only for an fd held continuously, which a supervisor
    reading a persisted record does not have.
    """
    for path in _package_modules():
        called = [
            _attribute_path(node)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute) and node.attr == "pidfd_open"
        ]

        assert called == [], f"{path.name} reaches for {called}"


# -- R3.1: the verdict table, one test per row ------------------------------


class TestTheVerdictTableRowByRow:
    """R3.1 and R3.3. Eight rows, first match wins, and each row asserts both
    the verdict *and* the reason — ``DEAD`` for the wrong reason is a different
    defect from ``DEAD`` for the right one.

    Rows 6, 7 and 8 share one call path and differ only in whether the start
    value was readable and whether it matched, so a suite exercising only row 6
    passes against a probe that cannot tell 7 from 8 apart (recorded learning).
    All three are here.
    """

    def test_row_1_a_record_with_no_token_is_unknown_and_no_token(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        for empty in (None, ""):
            answer = proc_probe.verdict(empty)

            assert answer.liveness is Liveness.UNKNOWN
            assert answer.reason is LivenessReason.NO_TOKEN

    @pytest.mark.parametrize(
        "token",
        [
            pytest.param("", id="empty-is-row-1-not-row-2"),
            pytest.param("not a token at all", id="unparsable"),
            pytest.param("probe=proc_stat|host=h|boot=b|pid=x|start=1", id="pid-not-an-integer"),
            pytest.param("probe=proc_stat|host=h|boot=b|start=1", id="pid-missing"),
            pytest.param("probe=nonsense|host=h|boot=b|pid=1|start=1", id="unknown-probe-kind"),
        ],
    )
    def test_row_2_a_token_that_does_not_parse_is_unknown_and_malformed(
        self, proc_probe: ProcStatIdentity, token: str
    ) -> None:
        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason in (LivenessReason.MALFORMED_TOKEN, LivenessReason.NO_TOKEN)

    @pytest.mark.parametrize("pid", [0, -1])
    def test_row_2_a_token_naming_a_nonpositive_pid_is_malformed_not_dead(
        self, proc_probe: ProcStatIdentity, pid: int
    ) -> None:
        """``os.kill(0, …)`` signals the caller's own group and ``os.kill(-1, …)``
        signals everything the user owns, so a token naming either must never
        reach a signal — and must not read as ``DEAD`` either, because that is
        an answer about a process."""
        token = f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}|pid={pid}|start=1"

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN

    def test_row_2_a_token_from_another_probe_kind_is_never_dead(
        self, proc_probe: ProcStatIdentity, ps_probe: PsIdentity
    ) -> None:
        """AC11: a token carries the probe kind that minted it, so one compared
        against another answers ``UNKNOWN``/``malformed_token``. The two kinds'
        ``start`` values mean different things — raw ticks and epoch seconds —
        so comparing them as numbers would answer ``pid_reused`` on a live
        process."""
        ps_token = ps_probe.mint(_LIVE_PID)

        answer = proc_probe.verdict(ps_token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN

    def test_row_3_a_token_written_on_another_host_is_unknown_and_foreign(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """Not ``DEAD``: a pid on another host says nothing about this process
        table, and the record names a process that may well be running."""
        token = f"probe=proc_stat|host=some-other-host|boot={_BOOT_ID}|pid={_LIVE_PID}|start=1"

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.FOREIGN_HOST

    def test_row_4_a_token_from_a_previous_boot_of_this_host_is_dead(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """Same host, different kernel instance: every pid it named is gone, so
        this is a proof about the token rather than an existence check. It
        fires even though `_LIVE_PID` is a process that exists right now."""
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_OTHER_BOOT_ID}"
            f"|pid={_LIVE_PID}|start={_START_TICKS}"
        )

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.BOOT_CHANGED

    def test_row_5_a_pid_no_process_holds_is_dead_and_owner_absent(
        self, tmp_path: Path
    ) -> None:
        """J1. Admitted as a ``DEAD``: once host and boot have matched, the
        token names a ``(host, boot)`` namespace that *is* this one, so "no
        process holds this pid here" means no process satisfies this token.
        Every ``DEAD`` the table produces is a refusal to kill, not a kill.
        """
        root = write_proc_tree(tmp_path / "proc", pids={})
        probe = ProcStatIdentity(proc_root=root)
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_ABSENT_PID}|start={_START_TICKS}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.OWNER_ABSENT

    def test_row_6_a_pid_whose_start_value_still_matches_is_alive(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        answer = proc_probe.verdict(proc_probe.mint(_LIVE_PID))

        assert answer.liveness is Liveness.ALIVE
        assert answer.reason is LivenessReason.IDENTITY_MATCHED

    def test_row_7_a_pid_whose_start_value_has_changed_is_dead_and_reused(
        self, tmp_path: Path
    ) -> None:
        """The pid exists, so a bare existence check reads it as alive — which
        is opencode's bug. The start value says it is a different process."""
        root = write_proc_tree(tmp_path / "proc", pids={_LIVE_PID: _START_TICKS})
        probe = ProcStatIdentity(proc_root=root)
        recorded = probe.mint(_LIVE_PID)
        write_proc_tree(root, pids={_LIVE_PID: _START_TICKS + 5000})

        answer = probe.verdict(recorded)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.PID_REUSED

    def test_row_8_a_pid_whose_start_value_cannot_be_read_is_unknown(
        self, tmp_path: Path
    ) -> None:
        """**The inverse property, stricter than AC1 demands and kept:**
        ``ALIVE`` never follows from pid existence alone. This is
        ``registry.py:71-72``'s ``except PermissionError: return True`` — which
        also skipped the pgid check entirely, so a recycled pid owned by
        another user read as alive — closed by construction.
        """
        root = write_proc_tree(tmp_path / "proc", pids={_LIVE_PID: _START_TICKS})
        probe = ProcStatIdentity(proc_root=root)
        recorded = probe.mint(_LIVE_PID)
        (root / str(_LIVE_PID) / "stat").unlink()

        answer = probe.verdict(recorded)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.IDENTITY_UNPROVABLE

    def test_row_8_an_unreadable_proc_entry_is_unknown_rather_than_an_exception(
        self, tmp_path: Path
    ) -> None:
        """A probe that raised would stop a listing, which is worse than an
        unprovable row: ``scan()`` loops over every record."""
        root = write_proc_tree(tmp_path / "proc", pids={_LIVE_PID: _START_TICKS})
        probe = ProcStatIdentity(proc_root=root)
        recorded = probe.mint(_LIVE_PID)
        (root / str(_LIVE_PID) / "stat").write_text("truncated", encoding="utf-8")

        answer = probe.verdict(recorded)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.IDENTITY_UNPROVABLE


class TestTheTableUnderThePsProbeToo:
    """Rows 5-8 again, through the other probe. Both backends must agree on the
    table; the probe only supplies the observation."""

    def test_a_pid_whose_start_time_still_matches_is_alive(self) -> None:
        probe = PsIdentity(FakePsRunner())

        answer = probe.verdict(probe.mint(_LIVE_PID))

        assert answer.liveness is Liveness.ALIVE
        assert answer.reason is LivenessReason.IDENTITY_MATCHED

    def test_a_pid_whose_start_time_has_changed_is_dead_and_reused(self) -> None:
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        recorded = probe.mint(_LIVE_PID)
        runner.output = "Wed Nov 25 09:00:00 2026   "

        answer = probe.verdict(recorded)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.PID_REUSED

    def test_a_pid_no_process_holds_is_dead_and_owner_absent(self) -> None:
        probe = PsIdentity(FakePsRunner())
        token = (
            f"probe=ps_lstart|host={socket.gethostname()}|boot="
            f"|pid={_ABSENT_PID}|start={_LSTART_EPOCH}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.OWNER_ABSENT

    @pytest.mark.parametrize(
        "output",
        [
            pytest.param(FileNotFoundError(2, "No such file or directory: 'ps'"), id="ps-missing"),
            pytest.param(PermissionError(1, "Operation not permitted"), id="ps-refused"),
            pytest.param("", id="ps-printed-nothing"),
            pytest.param("not a date", id="ps-printed-something-else"),
        ],
    )
    def test_a_ps_that_cannot_answer_is_unknown_and_never_dead(self, output: Any) -> None:
        """The pid exists in every one of these. ``DEAD`` here would terminate
        a live process on the strength of a missing tool."""
        probe = PsIdentity(FakePsRunner(output))
        token = (
            f"probe=ps_lstart|host={socket.gethostname()}|boot="
            f"|pid={_LIVE_PID}|start={_LSTART_EPOCH}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.IDENTITY_UNPROVABLE

    def test_the_detail_explains_the_probe_side_and_names_no_pid(self) -> None:
        """R1.2. ``detail`` is the probe's half of the sentence; the pid comes
        from the caller's own record, and the operator-facing sentence is
        composed at the ``instances`` layer."""
        probe = PsIdentity(FakePsRunner(FileNotFoundError(2, "no ps")))
        token = (
            f"probe=ps_lstart|host={socket.gethostname()}|boot="
            f"|pid={_LIVE_PID}|start={_LSTART_EPOCH}"
        )

        answer = probe.verdict(token)

        assert answer.detail != ""
        assert str(_LIVE_PID) not in answer.detail


class TestTheProbeThatCanProveNothing:
    """R2.5. ``NoIdentityProbe`` is for a POSIX host with neither path. It is
    constructed explicitly and is never a silent fallback inside another probe.
    """

    def test_a_pid_that_exists_is_unknown_rather_than_alive(self) -> None:
        probe = NoIdentityProbe()

        answer = probe.verdict(probe.mint(_LIVE_PID))

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.IDENTITY_UNPROVABLE

    def test_a_pid_no_process_holds_is_still_dead(self) -> None:
        """J1's concrete regression, stated as a test: if this answered
        ``UNKNOWN``, ``claimed_ports()`` would never release a port again on a
        host with this probe."""
        probe = NoIdentityProbe()

        answer = probe.verdict(probe.mint(_ABSENT_PID))

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.OWNER_ABSENT

    def test_its_probe_kind_is_none_so_its_token_is_never_read_by_another_probe(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        probe = NoIdentityProbe()
        assert probe.kind is ProbeKind.NONE

        answer = proc_probe.verdict(probe.mint(_LIVE_PID))

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN

    def test_the_other_probes_never_fall_back_to_it(self, tmp_path: Path) -> None:
        """A probe that quietly degraded to "I cannot tell" would hide a
        misconfigured ``/proc`` root behind a row the operator must clear by
        hand. An unreadable ``boot_id`` is an error at mint time."""
        probe = ProcStatIdentity(proc_root=tmp_path / "absent")

        assert probe.available() is False
        with pytest.raises(OSError):
            probe.mint(_LIVE_PID)


# -- R2.6 and J4: selection is injected ------------------------------------


class TestProbeSelectionIsInjectedRatherThanBranchedOn:
    """J4. CI is ``ubuntu-latest`` on every job and development happens on
    darwin, so an inline ``sys.platform`` branch makes one probe unreachable
    from every environment that exists — and therefore untested on both.
    """

    @pytest.mark.parametrize("path", _package_modules(), ids=lambda path: path.name)
    def test_no_module_in_the_package_picks_a_probe_by_asking_the_platform(
        self, path: Path
    ) -> None:
        """Read from the AST, not from the source text. A module whose
        docstring explains *why* it does not branch on ``sys.platform`` would
        fail a substring check — a needle drawn from the module's own
        vocabulary is unfalsifiable (recorded learning). What is forbidden is
        the attribute access, so that is what is looked for.
        """
        asked = sorted(
            _attribute_path(node)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute)
            and _attribute_path(node) in ("sys.platform", "os.name", "platform.system", "os.uname")
        )

        assert asked == [], f"{path.name} asks the platform which probe to use: {asked}"

    def test_both_probes_are_constructible_on_whatever_host_runs_this(
        self, proc_root: Path
    ) -> None:
        """The property that makes the suite portable: neither constructor
        reads the real filesystem or spawns anything."""
        assert ProcStatIdentity(proc_root=proc_root).kind is ProbeKind.PROC_STAT
        assert PsIdentity(FakePsRunner()).kind is ProbeKind.PS_LSTART


# -- R5.5.4: one probe per record per scan ---------------------------------


class TestMemoisationWithinOneScan:
    """R5.5.4, and R2's measured risk: ``scan()`` and ``claimed_ports()`` loop
    over records, so an unguarded ``ps`` costs one process per record per poll.
    """

    def test_one_tokens_verdict_is_asked_of_the_host_once_inside_a_scan(self) -> None:
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        token = probe.mint(_LIVE_PID)
        runner.calls.clear()

        with probe.memoised():
            first = probe.verdict(token)
            second = probe.verdict(token)

        assert first == second
        assert len(runner.calls) == 1

    def test_the_next_scan_re_probes_rather_than_serving_a_stale_answer(self) -> None:
        """A memo that outlived the listing would report a stopped process as
        alive for as long as the probe object lived."""
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        token = probe.mint(_LIVE_PID)
        runner.calls.clear()

        with probe.memoised():
            probe.verdict(token)
        with probe.memoised():
            probe.verdict(token)

        assert len(runner.calls) == 2

    def test_outside_a_scan_every_call_re_probes(self) -> None:
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        token = probe.mint(_LIVE_PID)
        runner.calls.clear()

        probe.verdict(token)
        probe.verdict(token)

        assert len(runner.calls) == 2

    def test_two_records_are_each_probed_once(self) -> None:
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        first = probe.mint(_LIVE_PID)
        second = probe.mint(os.getppid())
        runner.calls.clear()

        with probe.memoised():
            probe.verdict(first)
            probe.verdict(second)
            probe.verdict(first)

        assert len(runner.calls) == 2


# -- R1.2: the answer carries no pid ---------------------------------------


def test_a_liveness_answer_carries_a_verdict_a_reason_and_when_it_was_probed(
    proc_probe: ProcStatIdentity,
) -> None:
    """R1.2. Frozen, and with no ``pid`` field — a backend with no pid at all
    (a container, a pod, a queue lease) returns the same value."""
    answer = proc_probe.verdict(proc_probe.mint(_LIVE_PID))

    assert isinstance(answer.probed_at, datetime)
    assert answer.probed_at.tzinfo is not None
    assert not hasattr(answer, "pid")
    with pytest.raises((AttributeError, TypeError)):
        answer.liveness = Liveness.DEAD  # type: ignore[misc]


def test_identity_is_the_only_module_that_knows_the_token_format() -> None:
    """AC11. To the rest of the package a token is an opaque string. The
    separators appearing in a second module is the drift this catches."""
    readers = {
        path.name
        for path in _package_modules()
        if "probe=" in _code_only(path)
    }

    assert readers <= {"identity.py"}, readers


def test_the_module_name_is_what_is_under_test() -> None:
    """Guards the needles above: a renamed module would make them vacuous."""
    assert identity_module.__name__ == "lore_eden.supervision.identity"


# -- R3.1: first match wins, where two rows both apply ---------------------


class TestWhichRowWinsWhenTwoApply:
    """R3.1's "first match wins", which the row-by-row tests above cannot
    reach: each of them stages exactly one observation, so a probe that
    evaluated the table in any other order passes all eight.

    The order is not cosmetic. Rows 1-3 are checks on the *token* and rows 4-7
    are checks on the *process table*, so a probe written the natural way --
    ask the cheap ``os.kill(pid, 0)`` first, parse afterwards -- answers
    ``DEAD``/``owner_absent`` for a token this host must not draw any
    conclusion from at all. The cost is concrete: ``DEAD`` releases the port in
    ``claimed_ports()`` and puts Dismiss on the row (R5.2.4's
    ``launcher``/``DEAD`` row), both on the strength of a pid that was never
    this host's to look up.
    """

    def _absent(self, tmp_path: Path) -> ProcStatIdentity:
        return ProcStatIdentity(proc_root=write_proc_tree(tmp_path / "proc", pids={}))

    def test_a_foreign_token_naming_an_absent_pid_is_foreign_not_dead(
        self, tmp_path: Path
    ) -> None:
        """Row 3 before row 5. The pid is absent *here*, which says nothing
        about the host the record was written on — where it may be serving."""
        probe = self._absent(tmp_path)
        token = (
            f"probe=proc_stat|host=some-other-host|boot={_BOOT_ID}"
            f"|pid={_ABSENT_PID}|start={_START_TICKS}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.FOREIGN_HOST

    def test_a_foreign_token_from_another_boot_is_foreign_not_boot_changed(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """Row 3 before row 4. ``boot_id`` is unique per kernel instance, so a
        boot value that differs from this host's tells us nothing when the
        token was not minted here — every other host's boot value differs."""
        token = (
            f"probe=proc_stat|host=some-other-host|boot={_OTHER_BOOT_ID}"
            f"|pid={_LIVE_PID}|start={_START_TICKS}"
        )

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.FOREIGN_HOST

    def test_a_previous_boots_token_for_an_absent_pid_is_dead_for_the_boot_reason(
        self, tmp_path: Path
    ) -> None:
        """Row 4 before row 5. Both answer ``DEAD``, so only the reason
        distinguishes them — and the reason is what reaches the operator in
        ``liveness_detail`` and the log line of R5.5.2."""
        probe = self._absent(tmp_path)
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_OTHER_BOOT_ID}"
            f"|pid={_ABSENT_PID}|start={_START_TICKS}"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.DEAD
        assert answer.reason is LivenessReason.BOOT_CHANGED

    def test_a_malformed_token_naming_an_absent_pid_is_malformed_not_dead(
        self, tmp_path: Path
    ) -> None:
        """Row 2 before row 5. A token whose ``start`` cannot be read is not a
        token, and a non-token must not be the grounds for concluding
        anything about a process."""
        probe = self._absent(tmp_path)
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_ABSENT_PID}|start=whenever"
        )

        answer = probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN

    def test_a_token_from_another_probe_kind_is_malformed_before_it_is_foreign(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """Row 2 before row 3, so the reason names the real defect: the record
        was written by a host with a different probe, which is a different
        thing to tell an operator from "another machine wrote this"."""
        token = f"probe=ps_lstart|host=some-other-host|boot=|pid={_LIVE_PID}|start=1"

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN


class TestTokensThatAreShapedWrong:
    """Row 2 again, over the mutations a hand-edited or half-written record
    produces. Every one of them must be ``UNKNOWN``: a ``DEAD`` here frees a
    port and offers Dismiss, and an ``ALIVE`` admits a kill.
    """

    @pytest.mark.parametrize(
        "start",
        [
            pytest.param("", id="empty"),
            pytest.param("whenever", id="words"),
            pytest.param("884411.0", id="a-float-not-ticks"),
            pytest.param("0x884411", id="hex"),
        ],
    )
    def test_a_start_value_that_is_not_an_integer_is_malformed(
        self, proc_probe: ProcStatIdentity, start: str
    ) -> None:
        """R2.1 fixes ``start`` as an integer and R2.2 fixes the comparison as
        integer equality. A probe comparing the two sides as *strings* passes
        every row above — minting and re-reading agree — and then answers
        ``pid_reused`` → ``DEAD`` the first time a record is written by a build
        that formatted it differently.
        """
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_LIVE_PID}|start={start}"
        )

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN

    def test_a_token_repeating_a_key_is_never_an_answer_about_a_process(
        self, proc_probe: ProcStatIdentity
    ) -> None:
        """A token with two ``pid`` values has two readings, and which one a
        ``dict(pairs)`` parse takes is an implementation accident. An ambiguous
        token is not a proof of anything, so neither ``ALIVE`` nor ``DEAD`` is
        available: both would be a decision taken on the strength of a coin
        flip between two pids.
        """
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_LIVE_PID}|pid={_ABSENT_PID}|start={_START_TICKS}"
        )

        answer = proc_probe.verdict(token)

        assert answer.liveness is Liveness.UNKNOWN

    @pytest.mark.parametrize("probe_name", ["proc_probe", "ps_probe"])
    def test_a_pid_no_kernel_can_hold_is_answered_rather_than_raised(
        self, probe_name: str, request: pytest.FixtureRequest
    ) -> None:
        """``os.kill(2**63, 0)`` raises ``OverflowError``, which is **not** an
        ``OSError`` — so the one `except` clause a probe naturally writes does
        not catch it and the exception leaves the middle of a ``scan()``,
        taking the whole listing with it for one bad record. The pid ceiling is
        ``/proc/sys/kernel/pid_max`` on Linux and far below this on darwin, so
        no process can hold it and ``ALIVE`` is never the answer.
        """
        probe = request.getfixturevalue(probe_name)
        token = (
            f"probe={probe.kind.value}|host={socket.gethostname()}"
            f"|boot={_BOOT_ID if probe.kind is ProbeKind.PROC_STAT else ''}"
            f"|pid={2**63}|start=1"
        )

        answer = probe.verdict(token)

        assert answer.liveness is not Liveness.ALIVE


class TestNoIdentityProbeReadsOnlyItsOwnTokens:
    def test_a_proc_stat_token_handed_to_it_is_malformed_rather_than_dead(self) -> None:
        """The mirror of
        ``test_its_probe_kind_is_none_so_its_token_is_never_read_by_another_probe``.
        Both directions matter, because this is the probe a host falls to when
        it has neither path — and a record written before `/proc` went missing
        is exactly what it will be handed.
        """
        token = (
            f"probe=proc_stat|host={socket.gethostname()}|boot={_BOOT_ID}"
            f"|pid={_LIVE_PID}|start={_START_TICKS}"
        )

        answer = NoIdentityProbe().verdict(token)

        assert answer.liveness is Liveness.UNKNOWN
        assert answer.reason is LivenessReason.MALFORMED_TOKEN


class TestWhatTheMemoMayAndMayNotServe:
    """R5.5.4's other half. The tests above prove the memo *saves* a probe;
    these prove what it must not do with the answer it kept.
    """

    def test_two_tokens_naming_one_pid_get_their_own_answers(self) -> None:
        """A memo keyed on the **pid** rather than on the token serves the
        first record's verdict to the second. That is not a cache miss, it is a
        wrong verdict: two records naming one recycled pid are precisely the
        case the identity token exists for, and the second would read ``ALIVE``
        off the first one's proof.
        """
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        current = probe.mint(_LIVE_PID)
        stale = current.replace(f"start={_LSTART_EPOCH}", "start=1000000000")
        assert stale != current

        with probe.memoised():
            first = probe.verdict(current)
            second = probe.verdict(stale)

        assert first.liveness is Liveness.ALIVE
        assert second.liveness is Liveness.DEAD
        assert second.reason is LivenessReason.PID_REUSED

    def test_a_scan_that_raised_leaves_no_memo_behind(self) -> None:
        """``scan()`` loops over records, and any one of them can raise — an
        unreadable registry file, a ``KeyboardInterrupt`` at the console. A
        memo entered without ``try``/``finally`` outlives that scan, and then
        reports a process that has since stopped as ``ALIVE`` for as long as
        the probe object lives. The probe lives as long as the registry does.
        """
        runner = FakePsRunner()
        probe = PsIdentity(runner)
        token = probe.mint(_LIVE_PID)
        runner.calls.clear()

        with pytest.raises(RuntimeError):
            with probe.memoised():
                probe.verdict(token)
                raise RuntimeError("one record in the listing was unreadable")

        probe.verdict(token)

        assert len(runner.calls) == 2, "the answer from the abandoned scan was served again"
