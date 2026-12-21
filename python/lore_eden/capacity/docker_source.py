"""The ``docker info`` implementation of ``CeilingSource``.

The only module in this package that spawns a process, which
``test_capacity_packaging.py`` asserts by name rather than by intention.

``docker info`` exits **zero** when the daemon is unreachable, reporting the
failure in ``ServerErrors`` and returning client-side data only. Without that
branch it is diagnosed as malformed output, sending whoever reads it to hunt a
version incompatibility when the answer is "start Docker".
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lore_eden.capacity.records import Calibration, CapacityProbe, LimitKind, ProbeOutcome

DOCKER_INFO_ARGV = ("docker", "info", "--format", "{{json .}}")

#: How long to wait for `docker info` before calling it timed out.
DEFAULT_TIMEOUT_SECONDS = 20

CALIBRATIONS = {
    "DEFAULT_TIMEOUT_SECONDS": Calibration(
        kind=LimitKind.LATENCY,
        measurement=(
            "ported from loregarden, never measured here. Twenty seconds is far "
            "longer than a healthy `docker info`, which answers in well under "
            "one; it is sized for a daemon that is starting up rather than for "
            "one that is running"
        ),
        sample="none taken",
        guards=(
            "a wedged or starting daemon holding the ceiling probe open, and with "
            "it every claim behind it, with no answer and no error"
        ),
    )
}


class DaemonErrors(BaseModel):
    """The half of ``docker info`` a client fills in with no daemon to ask.

    Read first and on its own, because this is the half that decides *which*
    failure it is: a payload with no ``NCPU`` in it is an unreachable daemon,
    not a version incompatibility, and diagnosing it as malformed output sends
    whoever reads the error to hunt one.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    server_errors: list[str] = Field(default_factory=list, alias="ServerErrors")


class MachineSize(BaseModel):
    """How big the daemon says the machine is.

    Parsed rather than checked field by field, so the two numbers are either
    both there and both usable or the payload is malformed — there is no third
    state for the ceiling arithmetic to inherit. Zero is as unusable as absent:
    a zero-core machine is a measurement that cannot be right.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    ncpu: int = Field(alias="NCPU", gt=0)
    mem_total_bytes: int = Field(alias="MemTotal", gt=0)


def run_docker_info(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        check=False,
    )


class DockerInfoSource:
    """``invoke`` is a constructor seam, so a test hands in a canned result.

    This module binds its default at import, so patching the module global
    would leave the probe calling the original and the test would pass having
    exercised nothing.
    """

    def __init__(
        self,
        *,
        invoke: Callable[[Sequence[str]], subprocess.CompletedProcess] = run_docker_info,
        argv: Sequence[str] = DOCKER_INFO_ARGV,
    ) -> None:
        self._invoke = invoke
        self._argv = tuple(argv)

    def probe(self) -> CapacityProbe:
        try:
            result = self._invoke(self._argv)
        except FileNotFoundError as exc:
            return CapacityProbe(
                outcome=ProbeOutcome.BINARY_MISSING, error=f"no docker binary: {exc}"
            )
        except subprocess.TimeoutExpired as exc:
            return CapacityProbe(outcome=ProbeOutcome.TIMED_OUT, error=f"timed out: {exc}")
        if result.returncode != 0:
            return CapacityProbe(
                outcome=ProbeOutcome.DAEMON_UNREACHABLE,
                error=(result.stderr or result.stdout or "docker info failed").strip(),
            )
        try:
            payload = json.loads(result.stdout)
        except (ValueError, TypeError) as exc:
            return CapacityProbe(
                outcome=ProbeOutcome.MALFORMED_OUTPUT,
                error=f"docker info output could not be parsed: {exc}",
            )
        try:
            reported = DaemonErrors.model_validate(payload)
        except ValidationError as exc:
            # Anything that is not an object: a list, a bare number, `null`.
            return CapacityProbe(
                outcome=ProbeOutcome.MALFORMED_OUTPUT,
                error=f"docker info returned something other than an object: {exc}",
            )
        if reported.server_errors:
            return CapacityProbe(
                outcome=ProbeOutcome.DAEMON_UNREACHABLE,
                error="; ".join(reported.server_errors),
            )
        try:
            size = MachineSize.model_validate(payload)
        except ValidationError as exc:
            return CapacityProbe(
                outcome=ProbeOutcome.MALFORMED_OUTPUT,
                error=f"docker info reported no usable machine size: {exc}",
            )
        return CapacityProbe(
            outcome=ProbeOutcome.OK,
            ncpu=size.ncpu,
            mem_total_bytes=size.mem_total_bytes,
        )
