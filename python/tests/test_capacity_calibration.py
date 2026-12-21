"""Every threshold the ledger exposes carries its calibration at its declaration.

AC6. The collection rule **is** the criterion, so it is derived rather than
listed: the collector walks the package and every threshold it finds must carry
a :class:`Calibration`. A threshold added next month is therefore covered by
default, and covered as a failure until somebody says where its number came
from.

Three things this test deliberately is not:

- **not a source-text search.** ``grep "calibration" settings.py`` passes on
  the import line alone, and a test that can be satisfied by an import is not a
  test (inherited learning: a needle that is part of the module's own
  vocabulary is unfalsifiable).
- **not ``__all__``-reachable only.** ``DEFAULT_TIMEOUT_SECONDS`` is not
  exported and is plainly a tunable. A rule that cannot reach the package's one
  real uncalibrated timeout is not the rule the criterion asks for.
- **not unfalsifiable.** The negative control at the bottom runs the same
  collector over a dataclass defined here carrying an uncalibrated numeric
  field, and asserts it is rejected. Without it a collector that returned
  nothing would pass every case above.

The package under test is located from the **imported** module rather than from
a path relative to this file, so the rule is applied to whatever
``lore_eden.capacity`` the test run actually imported.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
import importlib.util
import pkgutil
import re
import typing
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from lore_eden import capacity
from lore_eden.capacity import (
    Calibration,
    CapacitySettings,
    EvenShare,
    FifoQueue,
    HardCount,
    LimitKind,
)
from lore_eden.capacity.ceiling import CLASS_WEIGHTS

PACKAGE_DIR = Path(capacity.__file__).resolve().parent

#: A module-level threshold, by name.
CONSTANT_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")

#: The one name excluded, with its reason recorded here rather than in a
#: comment somewhere: ``MIB`` is a unit conversion — bytes to mebibytes — and
#: not a limit anybody could tune. A bloated exclusion list is where a real
#: threshold hides, so this set stays at one entry until a reviewer agrees
#: otherwise. ``DEFAULT_LEDGER_NAME``, ``HOST_POOL_ID`` and ``DOCKER_POOL_ID``
#: need no entry: they are strings, and the type filter already excludes them.
EXCLUDED: dict[str, str] = {
    "lore_eden.capacity.ceiling.MIB": "a unit conversion, not a limit",
}

#: The three policies. Listed because they are the implementations of a
#: Protocol, which has no registry to introspect — but each one's *fields* are
#: still discovered rather than listed, so a policy that grows a knob fails.
POLICIES: tuple[type, ...] = (FifoQueue, HardCount, EvenShare)

#: fatsearch's published figures. Read from release notes, never executed here,
#: and the scheduler implementing the first of them was never read — so no
#: calibration may cite one as this project's own measurement.
BORROWED_FIGURES = ("250 ms", "250ms", "8 lanes", "225 MB", "225MB")


# ---- the collector ------------------------------------------------------


def package_modules() -> list[ModuleType]:
    found = [
        importlib.import_module(f"{capacity.__name__}.{info.name}")
        for info in pkgutil.iter_modules([str(PACKAGE_DIR)])
    ]
    assert len(found) >= 10, f"the walk reached only {len(found)} modules under {PACKAGE_DIR}"
    return found


def numeric_fields(cls: type) -> dict[str, Any]:
    """Every ``int`` or ``float`` field of a dataclass, resolved not read.

    ``from __future__ import annotations`` makes every annotation a string, so
    the declared type has to be resolved before it can be filtered on.
    """
    assert dataclasses.is_dataclass(cls), f"{cls.__name__} is not a dataclass"
    hints = typing.get_type_hints(cls)
    return {
        field.name: field
        for field in dataclasses.fields(cls)
        if hints.get(field.name) in (int, float)
    }


def dataclass_thresholds(cls: type) -> dict[str, Calibration | None]:
    """``field name -> its calibration``, with ``None`` where there is none."""
    return {
        f"{cls.__module__}.{cls.__name__}.{name}": field.metadata.get("calibration")
        for name, field in numeric_fields(cls).items()
    }


def assigned_names(module: ModuleType) -> set[str]:
    """The names this module's own file assigns at module level.

    Read off the syntax tree rather than from ``vars()`` so that a constant
    *imported* into a module is attributed to the module that declares it, and
    calibrated there once instead of everywhere it is used.
    """
    source = Path(module.__file__ or "").read_text(encoding="utf-8")
    found: set[str] = set()
    for node in ast.parse(source).body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                found.add(target.id)
    return found


def module_thresholds(module: ModuleType) -> dict[str, Calibration | None]:
    """``qualified name -> its calibration`` for every module-level threshold.

    ``bool`` is excluded explicitly: ``isinstance(True, int)`` is true, and a
    flag is not a threshold. Enum members are class attributes rather than
    module-level names, so they never reach this.
    """
    table = getattr(module, "CALIBRATIONS", {})
    declared = assigned_names(module)
    found: dict[str, Calibration | None] = {}
    for name, value in vars(module).items():
        if name not in declared or not CONSTANT_NAME.match(name):
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        qualified = f"{module.__name__}.{name}"
        if qualified in EXCLUDED:
            continue
        found[qualified] = table.get(name)
    return found


def collect() -> dict[str, Calibration | None]:
    """Every threshold the rule reaches, in one mapping."""
    found: dict[str, Calibration | None] = {}
    found.update(dataclass_thresholds(CapacitySettings))
    for policy in POLICIES:
        found.update(dataclass_thresholds(policy))
    for module in package_modules():
        found.update(module_thresholds(module))
    weights = getattr(importlib.import_module(f"{capacity.__name__}.ceiling"), "CALIBRATIONS", {})
    found["lore_eden.capacity.ceiling.CLASS_WEIGHTS"] = weights.get("CLASS_WEIGHTS")
    return found


def uncalibrated(found: dict[str, Calibration | None]) -> list[str]:
    """The names the collector reached that carry no usable calibration.

    One function, used by the real cases *and* by the negative control, so the
    control genuinely exercises the bar the package is held to.
    """
    bad = []
    for name, calibration in sorted(found.items()):
        if not isinstance(calibration, Calibration):
            bad.append(f"{name}: no calibration at its declaration")
            continue
        if not isinstance(calibration.kind, LimitKind):
            bad.append(f"{name}: kind is {calibration.kind!r}, not a LimitKind")
        for attribute in ("measurement", "sample", "guards"):
            if not str(getattr(calibration, attribute, "")).strip():
                bad.append(f"{name}: {attribute} is empty")
    return bad


# ---- the rule in force --------------------------------------------------


class TestEveryThresholdSaysWhereItsNumberCameFrom:
    def test_the_collector_reaches_enough_to_be_worth_running(self) -> None:
        """A derived rule that found nothing would pass silently. The counts
        are floors rather than exact numbers so that adding a threshold is a
        failure of the rule above, not of this one."""
        found = collect()

        settings_fields = [name for name in found if ".CapacitySettings." in name]
        assert len(settings_fields) >= 10, settings_fields
        # `HardCount` and `EvenShare` each carry a number. `FifoQueue` carries
        # only a pool id today, so the rule has nothing to reach in it — which
        # is checked by asserting it is a dataclass, the shape the rule needs
        # the day it grows a knob.
        for policy in (HardCount, EvenShare):
            assert any(f".{policy.__name__}." in name for name in found), policy.__name__
        assert dataclasses.is_dataclass(FifoQueue)
        assert numeric_fields(FifoQueue) == {}
        assert "lore_eden.capacity.ceiling.CLASS_WEIGHTS" in found
        assert "lore_eden.capacity.docker_source.DEFAULT_TIMEOUT_SECONDS" in found

    def test_every_threshold_carries_a_calibration_with_a_kind_and_three_reasons(
        self,
    ) -> None:
        found = collect()

        assert uncalibrated(found) == []

    def test_the_exclusion_list_holds_exactly_one_name_and_says_why(self) -> None:
        """The exclusions are where a real threshold hides, so the list itself
        is asserted rather than merely consulted."""
        assert list(EXCLUDED) == ["lore_eden.capacity.ceiling.MIB"]
        assert EXCLUDED["lore_eden.capacity.ceiling.MIB"].strip()
        ceiling = importlib.import_module(f"{capacity.__name__}.ceiling")
        assert ceiling.MIB == 1024 * 1024, "the excluded name is not the one described"

    def test_the_class_weights_table_is_calibrated_as_one_entry(self) -> None:
        """Four named sizes, one provenance. Calibrating each of the eight
        numbers separately would say the same sentence eight times."""
        found = collect()

        assert isinstance(found["lore_eden.capacity.ceiling.CLASS_WEIGHTS"], Calibration)
        assert set(CLASS_WEIGHTS), "the table the calibration describes is empty"

    def test_no_bare_number_is_slept_on(self) -> None:
        """A collection rule that cannot reach a magic number is not a rule.

        ``time.sleep(0.001)`` in the board's contention retry is a latency
        threshold wearing a literal, invisible to every rule above until it is
        promoted to a named module-level constant — which then has to be
        calibrated like everything else. Asserted over the syntax tree rather
        than as a text search, so renaming the constant cannot defeat it.
        """
        literals = []
        for path in sorted(PACKAGE_DIR.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
                if name != "sleep":
                    continue
                for argument in node.args:
                    if isinstance(argument, ast.Constant) and isinstance(
                        argument.value, (int, float)
                    ):
                        literals.append(f"{path.name}:{node.lineno}")

        assert literals == [], f"a bare interval no calibration rule can reach: {literals}"

    def test_no_calibration_claims_another_project_s_measurement_as_ours(self) -> None:
        """The fatsearch survey read 250 ms, 8 lanes and 225 MB off release
        notes, ran nothing, and never read the scheduler implementing the
        first. A calibration may cite them **as fatsearch's**; it may not
        report them as a measurement taken here."""
        offenders = []
        for name, calibration in collect().items():
            if not isinstance(calibration, Calibration):
                continue
            prose = " ".join(
                str(getattr(calibration, attribute, ""))
                for attribute in ("measurement", "sample", "guards")
            )
            for figure in BORROWED_FIGURES:
                if figure in prose and "fatsearch" not in prose.lower():
                    offenders.append(f"{name}: cites {figure!r} unattributed")

        assert offenders == [], offenders

    def test_an_unmeasured_number_is_allowed_to_say_so(self) -> None:
        """Honesty, asserted as a shape rather than as a word: a calibration
        whose ``measurement`` is "ported from loregarden, never measured" is
        conformant. What is not conformant is an empty one, which the rule
        above already refuses. This case exists so a later reader does not
        "fix" an admitted absence by inventing a figure."""
        admitted = Calibration(
            kind=LimitKind.POLICY,
            measurement="ported from loregarden, never measured here",
            sample="none taken",
            guards="over-subscription of a machine nobody measured",
        )

        assert uncalibrated({"a.b.C.d": admitted}) == []


# ---- the negative control ----------------------------------------------


@dataclasses.dataclass(frozen=True)
class AThresholdNobodyExplained:
    """Defined here, never imported by the package. The control's subject."""

    lanes: int = 8
    label: str = "not a threshold"


@dataclasses.dataclass(frozen=True)
class AThresholdSomebodyExplained:
    lanes: int = dataclasses.field(
        default=8,
        metadata={
            "calibration": Calibration(
                kind=LimitKind.CPU_GUARD,
                measurement="invented for this test",
                sample="one dataclass in a test file",
                guards="nothing; this type exists to prove the collector can pass",
            )
        },
    )


class TestTheCollectorCanFail:
    def test_it_rejects_an_uncalibrated_numeric_field(self) -> None:
        """Without this the suite above is unfalsifiable: a collector that
        quietly returned an empty mapping would pass every case."""
        reached = dataclass_thresholds(AThresholdNobodyExplained)

        assert list(reached) == [
            f"{__name__}.AThresholdNobodyExplained.lanes"
        ], "the string field was collected, or the numeric one was not"
        assert uncalibrated(reached) != []

    def test_it_accepts_the_same_field_once_it_is_calibrated(self) -> None:
        """The other branch: the control fails for the stated reason and not
        because the collector rejects everything."""
        assert uncalibrated(dataclass_thresholds(AThresholdSomebodyExplained)) == []

    @pytest.mark.parametrize(
        "blank",
        ["measurement", "sample", "guards"],
    )
    def test_a_calibration_that_says_nothing_is_not_a_calibration(self, blank: str) -> None:
        """Three ways to carry the shape without carrying the content.

        A ``Calibration`` that refuses to be built with a blank field is
        stricter than the bar and passes here by raising; one that allows it
        has to be caught by the collector, or "every threshold is calibrated"
        means "every threshold has an object next to it".
        """
        fields = {"measurement": "m", "sample": "s", "guards": "g"}
        fields[blank] = "   "
        try:
            built = Calibration(kind=LimitKind.CPU_GUARD, **fields)
        except (TypeError, ValueError):
            return

        assert uncalibrated({"a.b.C.d": built}) != []

    def test_something_that_is_not_a_calibration_at_all_is_rejected(self) -> None:
        """A string beside the constant is the cheapest way to look calibrated."""
        assert uncalibrated({"a.b.C.d": "measured on my laptop"}) != []
        assert uncalibrated({"a.b.C.d": None}) != []


# ---- the half of the collector nothing above can falsify ----------------


class TestTheModuleLevelHalfOfTheCollectorCanFail:
    """``TestTheCollectorCanFail`` controls the dataclass branch only.

    ``module_thresholds`` is the other half of the rule and the half that
    reaches ``DEFAULT_TIMEOUT_SECONDS`` and the promoted sleep interval, and
    every case above exercises it only against a package that passes. A
    ``module_thresholds`` that mistakenly handed back a calibration it had not
    found — a ``table.get(name, SOMETHING)`` with a default, the obvious slip
    — would make the package-wide half of AC6 vacuous while
    ``test_every_threshold_carries_a_calibration_with_a_kind_and_three_reasons``
    stayed green. The control is a module written here and imported, because
    the branch reads ``module.__file__``.
    """

    @staticmethod
    def _module(tmp_path: Path, name: str, source: str) -> ModuleType:
        path = tmp_path / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_it_rejects_a_module_constant_with_no_entry_beside_it(
        self, tmp_path: Path
    ) -> None:
        module = self._module(
            tmp_path,
            "a_threshold_nobody_explained",
            "LANES = 8\nNAME = 'not a threshold'\nENABLED = True\n",
        )

        reached = module_thresholds(module)

        assert list(reached) == [f"{module.__name__}.LANES"], (
            "the string or the flag was collected, or the number was not"
        )
        assert uncalibrated(reached) != []

    def test_it_accepts_the_same_constant_once_the_table_beside_it_names_it(
        self, tmp_path: Path
    ) -> None:
        """The other branch, so the control above fails for the stated reason
        and not because the collector rejects every module."""
        module = self._module(
            tmp_path,
            "a_threshold_somebody_explained",
            "from lore_eden.capacity import Calibration, LimitKind\n"
            "LANES = 8\n"
            "CALIBRATIONS = {\n"
            "    'LANES': Calibration(\n"
            "        kind=LimitKind.CPU_GUARD,\n"
            "        measurement='invented for this test',\n"
            "        sample='one module in a temporary directory',\n"
            "        guards='nothing; this module exists to prove the branch can pass',\n"
            "    )\n"
            "}\n",
        )

        assert list(module_thresholds(module)) == [f"{module.__name__}.LANES"]
        assert uncalibrated(module_thresholds(module)) == []

    def test_a_constant_merely_imported_into_a_module_is_not_demanded_there(
        self, tmp_path: Path
    ) -> None:
        """``assigned_names`` reads the syntax tree so that a threshold is
        calibrated once, where it is declared, rather than everywhere it is
        used. Nothing above can tell that apart from a collector that simply
        failed to see it: the package calibrates every constant it declares,
        so both readings are green there.
        """
        module = self._module(
            tmp_path,
            "a_borrower",
            "from lore_eden.capacity.ceiling import MIB\n"
            "from lore_eden.capacity.docker_source import DEFAULT_TIMEOUT_SECONDS\n"
            "OWN_LIMIT = 3\n",
        )

        reached = module_thresholds(module)

        assert list(reached) == [f"{module.__name__}.OWN_LIMIT"], (
            "a constant this module only imported was demanded of it"
        )
