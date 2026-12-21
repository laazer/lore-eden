"""Where the ceiling came from, carried with the number.

R4. Four outcomes rather than a number and a shrug, because the remediations
differ and because a stale measurement is still usable while an absent one is
not. A probe that fails is not a machine with no capacity, and it is not a
machine with infinite capacity either — it is a machine nobody has measured,
and admission refuses on it.

One case per ``source``, each asserting the value *and* the data carried with
it: a `STALE_PROBE` that lost the earlier `probed_at` would be indistinguishable
from a fresh one at the point a payload quotes it.
"""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from lore_eden.capacity import (
    CapacityProbe,
    CapacitySettings,
    Ceiling,
    CeilingOrigin,
    DockerInfoSource,
    ProbeOutcome,
    resolve_ceiling,
)
from lore_eden.capacity.ceiling import ProbeCache

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
EARLIER = NOON - timedelta(hours=1)

#: 8 cores, 16 GiB — what a probe of a developer machine returns.
EIGHT_CORES = CapacityProbe(outcome=ProbeOutcome.OK, ncpu=8, mem_total_bytes=16 * 1024**3)


class Probes:
    """A ``CeilingSource`` double that counts, so "no probe was invoked" is
    assertable rather than assumed."""

    def __init__(self, *answers: CapacityProbe) -> None:
        self._answers = list(answers)
        self.calls = 0

    def probe(self) -> CapacityProbe:
        self.calls += 1
        return self._answers[min(self.calls - 1, len(self._answers) - 1)]


class RefusesToBeAsked:
    """A source that fails the test if anything calls it."""

    def probe(self) -> CapacityProbe:  # pragma: no cover - the assertion is that it is not reached
        raise AssertionError("the ceiling was probed when it should not have been")


def completed(stdout: str = "", *, returncode: int = 0, stderr: str = ""):
    return subprocess.CompletedProcess(
        args=["docker", "info"], returncode=returncode, stdout=stdout, stderr=stderr
    )


class TestOneCasePerSource:
    def test_config_override_states_the_limit_and_does_not_probe(self) -> None:
        settings = CapacitySettings(ceiling_cpus=3.5, ceiling_memory_mb=6000, max_leases=3)

        ceiling = resolve_ceiling(settings=settings, now=NOON, source=RefusesToBeAsked())

        assert ceiling.source is CeilingOrigin.CONFIG_OVERRIDE
        assert (ceiling.cpus, ceiling.memory_mb, ceiling.leases) == (3.5, 6000, 3)

    def test_half_an_override_is_not_an_override(self) -> None:
        """Both or neither. One number is not a ceiling, and treating it as one
        would enforce a limit in a dimension the operator never named."""
        source = Probes(EIGHT_CORES)

        ceiling = resolve_ceiling(
            settings=CapacitySettings(ceiling_cpus=3.5), now=NOON, source=source
        )

        assert ceiling.source is CeilingOrigin.PROBE
        assert source.calls == 1

    def test_probe_takes_the_headroom_fraction_less_the_reserve(self) -> None:
        settings = CapacitySettings(headroom=0.75, reserved_cpus=1.0, reserved_memory_mb=1024, max_leases=4)

        ceiling = resolve_ceiling(settings=settings, now=NOON, source=Probes(EIGHT_CORES))

        assert ceiling.source is CeilingOrigin.PROBE
        assert ceiling.cpus == 5.0
        assert ceiling.memory_mb == 12288 - 1024
        assert ceiling.probed_at == NOON

    def test_the_headroom_and_the_reserve_are_separate_knobs(self) -> None:
        """Headroom is "how much of this machine am I willing to book"; the
        reserve is "how much is already spoken for by containers no lease will
        ever account for". Collapsing them would make one unexpressible."""
        all_of_it = resolve_ceiling(
            settings=CapacitySettings(headroom=1.0), now=NOON, source=Probes(EIGHT_CORES)
        )
        most_of_it = resolve_ceiling(
            settings=CapacitySettings(headroom=1.0, reserved_cpus=2.0),
            now=NOON,
            source=Probes(EIGHT_CORES),
        )

        assert all_of_it.cpus == 8.0
        assert most_of_it.cpus == 6.0

    def test_stale_probe_keeps_the_earlier_numbers_and_carries_the_error(self) -> None:
        """Reservations keep working and nobody is told a stale number is a
        fresh one. The *earlier* ``probed_at`` is what makes that true: with
        ``now`` there, a payload quoting it reads as a measurement just taken.
        """
        previous = Ceiling(
            cpus=5.0, memory_mb=11264, leases=4, source=CeilingOrigin.PROBE, probed_at=EARLIER
        )
        failed = CapacityProbe(
            outcome=ProbeOutcome.DAEMON_UNREACHABLE, error="Cannot connect to the Docker daemon"
        )

        ceiling = resolve_ceiling(
            settings=CapacitySettings(), now=NOON, source=Probes(failed), previous=previous
        )

        assert ceiling.source is CeilingOrigin.STALE_PROBE
        assert (ceiling.cpus, ceiling.memory_mb, ceiling.leases) == (5.0, 11264, 4)
        assert ceiling.probed_at == EARLIER
        assert "Cannot connect" in ceiling.error

    def test_a_previous_unknown_is_not_something_to_fall_back_to(self) -> None:
        """Zeroes marked ``UNKNOWN`` are not a measurement, so keeping them as
        ``STALE_PROBE`` would turn "never measured" into "measured as nothing"."""
        never = Ceiling(cpus=0.0, memory_mb=0, leases=0, source=CeilingOrigin.UNKNOWN)
        failed = CapacityProbe(outcome=ProbeOutcome.BINARY_MISSING, error="no docker binary")

        ceiling = resolve_ceiling(
            settings=CapacitySettings(), now=NOON, source=Probes(failed), previous=never
        )

        assert ceiling.source is CeilingOrigin.UNKNOWN

    def test_unknown_reports_zeroes_and_no_probe_time(self) -> None:
        """Fail closed: a ledger that admits freely because it cannot see the
        machine is worse than one that says it cannot see it."""
        failed = CapacityProbe(outcome=ProbeOutcome.TIMED_OUT, error="timed out after 20s")

        ceiling = resolve_ceiling(settings=CapacitySettings(), now=NOON, source=Probes(failed))

        assert ceiling.source is CeilingOrigin.UNKNOWN
        assert (ceiling.cpus, ceiling.memory_mb, ceiling.leases) == (0.0, 0, 0)
        assert ceiling.probed_at is None
        assert ceiling.known is False
        assert "timed out" in ceiling.error

    def test_every_source_is_reachable(self) -> None:
        """Named as its own case because a ladder with an unreachable rung is a
        ladder with a bug in it, and nothing else here would notice."""
        reached = {
            resolve_ceiling(
                settings=CapacitySettings(ceiling_cpus=1.0, ceiling_memory_mb=1), now=NOON
            ).source,
            resolve_ceiling(settings=CapacitySettings(), now=NOON, source=Probes(EIGHT_CORES)).source,
            resolve_ceiling(
                settings=CapacitySettings(),
                now=NOON,
                source=Probes(CapacityProbe(outcome=ProbeOutcome.TIMED_OUT)),
                previous=Ceiling(
                    cpus=1.0, memory_mb=1, leases=1, source=CeilingOrigin.PROBE, probed_at=EARLIER
                ),
            ).source,
            resolve_ceiling(
                settings=CapacitySettings(),
                now=NOON,
                source=Probes(CapacityProbe(outcome=ProbeOutcome.TIMED_OUT)),
            ).source,
        }

        assert reached == set(CeilingOrigin)


class TestTheProbeCacheIsPerBoardRatherThanPerProcess:
    def test_a_second_read_inside_the_ttl_does_not_spawn_anything(self) -> None:
        source = Probes(EIGHT_CORES)
        cache = ProbeCache(ttl_seconds=60)

        cache.get(source, now=NOON)
        cache.get(source, now=NOON + timedelta(seconds=30))

        assert source.calls == 1

    def test_the_ttl_bounds_it(self) -> None:
        source = Probes(EIGHT_CORES)
        cache = ProbeCache(ttl_seconds=60)

        cache.get(source, now=NOON)
        cache.get(source, now=NOON + timedelta(seconds=61))

        assert source.calls == 2

    def test_two_caches_do_not_answer_each_other(self) -> None:
        """A deliberate behaviour change from the source project, which caches
        in a module global: two boards in one process there share one ceiling.
        Named here so a reviewer does not read it as an accident — the cost is
        one more ``docker info`` per board, bounded by the TTL.
        """
        source = Probes(EIGHT_CORES)

        ProbeCache(ttl_seconds=60).get(source, now=NOON)
        ProbeCache(ttl_seconds=60).get(source, now=NOON)

        assert source.calls == 2

    def test_a_backwards_clock_does_not_make_the_cache_eternally_fresh(self) -> None:
        """The freshness check goes through the clamped ``elapsed``, so a
        backwards step reads as no time passed — which means the *entry* stays
        fresh, not that it never expires again."""
        source = Probes(EIGHT_CORES)
        cache = ProbeCache(ttl_seconds=60)
        cache.get(source, now=NOON)

        cache.get(source, now=NOON - timedelta(hours=1))
        cache.get(source, now=NOON + timedelta(seconds=120))

        assert source.calls == 2


class TestTheDockerProbeDiagnosesWhatItActuallyFound:
    def test_a_good_payload_is_the_machine_size(self) -> None:
        source = DockerInfoSource(
            invoke=lambda argv: completed('{"NCPU": 8, "MemTotal": 17179869184}')
        )

        probe = source.probe()

        assert probe.ok is True
        assert (probe.ncpu, probe.mem_total_bytes) == (8, 17179869184)

    def test_exit_zero_with_server_errors_is_an_unreachable_daemon(self) -> None:
        """``docker info`` exits **zero** when the daemon is unreachable,
        reporting the failure in ``ServerErrors`` and returning client-side data
        only. Without this branch it is diagnosed as malformed output — sending
        whoever reads it to hunt a docker version incompatibility when the
        answer is "start Docker".
        """
        source = DockerInfoSource(
            invoke=lambda argv: completed(
                '{"ServerErrors": ["Cannot connect to the Docker daemon at unix:///var/run/docker.sock"]}'
            )
        )

        probe = source.probe()

        assert probe.outcome is ProbeOutcome.DAEMON_UNREACHABLE
        assert probe.outcome is not ProbeOutcome.MALFORMED_OUTPUT
        assert "Cannot connect" in probe.error

    def test_a_non_zero_exit_is_an_unreachable_daemon_and_keeps_its_stderr(self) -> None:
        source = DockerInfoSource(
            invoke=lambda argv: completed(returncode=1, stderr="error during connect")
        )

        probe = source.probe()

        assert probe.outcome is ProbeOutcome.DAEMON_UNREACHABLE
        assert "error during connect" in probe.error

    def test_a_missing_binary_is_an_install_rather_than_a_start(self) -> None:
        def missing(argv):
            raise FileNotFoundError("docker")

        assert DockerInfoSource(invoke=missing).probe().outcome is ProbeOutcome.BINARY_MISSING

    def test_a_timeout_is_a_machine_under_load(self) -> None:
        def slow(argv):
            raise subprocess.TimeoutExpired(cmd="docker info", timeout=20)

        assert DockerInfoSource(invoke=slow).probe().outcome is ProbeOutcome.TIMED_OUT

    @pytest.mark.parametrize(
        "stdout",
        ["not json at all", '{"NCPU": 8}', '{"NCPU": 0, "MemTotal": 0}'],
        ids=["unparseable", "half-a-payload", "zeroes"],
    )
    def test_output_this_parser_does_not_understand_says_so(self, stdout) -> None:
        """Each of these needs a different remediation from an unreachable
        daemon, which is why they get their own outcome."""
        probe = DockerInfoSource(invoke=lambda argv: completed(stdout)).probe()

        assert probe.outcome is ProbeOutcome.MALFORMED_OUTPUT
        assert probe.error

    def test_the_probe_reads_its_argv_rather_than_hard_coding_the_call(self) -> None:
        """The invocation is a constructor seam, so a test hands in a canned
        result instead of patching a module global. This module binds its
        default at import, so patching the source module would leave the probe
        calling the original and the test would pass having exercised nothing.
        """
        seen: list[tuple[str, ...]] = []
        DockerInfoSource(
            invoke=lambda argv: seen.append(tuple(argv)) or completed('{"NCPU": 1, "MemTotal": 1073741824}')
        ).probe()

        assert "info" in seen[0]
