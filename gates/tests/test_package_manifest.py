"""A wheel built from `gates/` ships every file the registry's gates execute.

AC10, AC1's second half, and R7. Measured baseline at 0ca9586, before this
ticket: **28 entries, 18 `.py`, 6 `.cjs`, 0 `.sh`, no `package.json`, no
`package-lock.json`, no entry points.** So package mode could not have started:
it had no `lore-eden-gates` on PATH, and the TypeScript gates had no parser to
load.

The expected set is **derived from the registry**, not listed here. A gate
added to `registry.py` without its file shipped fails this test, which is the
only way a manifest stays true: a hand-written list is correct on the day it is
written.

`package.json` and `package-lock.json` live inside `lore_eden_gates/` because
`[tool.setuptools.package-data]` maps package names to globs *inside* the
package directory, and setuptools states there is no supported facility to
reliably ship data files from outside one. `ts_gate_harness.cjs`'s first parser
resolution already walks up from `__dirname`, so the move needs no edit there.

These two fixtures are the slowest thing in this suite: they build a wheel and
create a virtualenv. Both are session-scoped so the cost is paid once, and
neither is allowed to skip — a packaging test that quietly does not run is the
exact shape of failure this library exists to remove.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from registry import GATES
from repo_paths import GATES_ROOT

#: Files no registry entry names but every run needs: the TypeScript harness
#: each `.cjs` gate requires, its waiver reader, and the two npm manifests
#: `bootstrap-node` installs from.
REQUIRED_EXTRAS = (
    "ts_gate_harness.cjs",
    "ts_waivers.cjs",
    "package.json",
    "package-lock.json",
)

ENTRY_POINT = "lore-eden-gates"
PACKAGE = "lore_eden_gates"


def _build(destination: Path) -> Path:
    """Build the wheel, preferring the interpreter's own setuptools.

    Build isolation downloads setuptools, which a machine without a network
    cannot do; without isolation it needs setuptools present. Both are tried,
    and a failure is reported rather than skipped.
    """
    attempts = (
        ["--no-build-isolation"],
        [],
    )
    errors = []
    for extra in attempts:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(destination),
             *extra, str(GATES_ROOT)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            break
        errors.append(proc.stdout + proc.stderr)
    wheels = sorted(destination.glob("lore_eden_gates-*.whl"))
    if not wheels:
        raise AssertionError(
            "no wheel was built from gates/; pip needs setuptools>=68 either "
            "installed or reachable:\n" + "\n---\n".join(errors)
        )
    return wheels[0]


@pytest.fixture(scope="session")
def wheel(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("wheel"))


@pytest.fixture(scope="session")
def manifest(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        return archive.namelist()


def _package_files(manifest: list[str]) -> set[str]:
    prefix = f"{PACKAGE}/"
    return {name[len(prefix):] for name in manifest if name.startswith(prefix)}


class TestEveryGateTheRegistryNamesIsInTheWheel:
    def test_one_entry_per_gate_script(self, manifest):
        shipped = _package_files(manifest)
        missing = sorted({entry.script for entry in GATES} - shipped)
        assert missing == []

    def test_the_typescript_harness_and_the_two_npm_manifests_ship(self, manifest):
        shipped = _package_files(manifest)
        missing = sorted(name for name in REQUIRED_EXTRAS if name not in shipped)
        assert missing == []

    def test_the_npm_manifests_are_inside_the_package_not_beside_it(self, manifest):
        """The baseline shipped neither, because they sat in `gates/` and
        package-data cannot reach outside the package directory."""
        assert f"{PACKAGE}/package.json" in manifest
        assert f"{PACKAGE}/package-lock.json" in manifest

    def test_the_readme_every_refusal_points_at_travels_with_the_package(self, manifest):
        """D11's destination has to resolve in a consumer repository that has
        no lore-eden checkout."""
        assert f"{PACKAGE}/README.md" in manifest

    def test_the_shared_diff_module_ships(self, manifest):
        """Not named by any registry entry and imported by all of them."""
        shipped = _package_files(manifest)
        for module in ("precommit_git_diff.py", "house_rules.py", "gate_cli.py", "interpreter.py"):
            assert module in shipped

    def test_the_new_runner_modules_ship(self, manifest):
        shipped = _package_files(manifest)
        for module in ("registry.py", "profiles.py", "environment.py", "plan.py", "cli.py", "classify_changes.py"):
            assert module in shipped

    def test_the_baseline_is_beaten_on_every_count_it_failed(self, manifest):
        """28 entries, 0 `.sh`, no manifest, no entry points. The counts are
        recorded so a regression reads as a regression rather than as a number
        nobody has context for."""
        shipped = _package_files(manifest)
        assert len(shipped) > 28
        assert {name for name in shipped if name.endswith(".cjs")} >= {
            entry.script for entry in GATES if entry.script.endswith(".cjs")
        }


class TestTheVersionIsOneLiteral:
    """`--require-version` compares against `version.VERSION`, and the wheel is
    built from `pyproject.toml`'s. Two literals, so the one thing worth asserting
    is that they agree — a consumer pinned to the published version and refused by
    the installed one would be told to fix an end that is already right."""

    def test_the_project_metadata_and_the_module_agree(self):
        import re

        from version import VERSION

        declared = re.search(
            r'^version\s*=\s*"([^"]+)"',
            (GATES_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        assert declared is not None, "pyproject.toml declares no literal version"
        assert declared.group(1) == VERSION


class TestTheCommandIsDeclaredAndInstallable:
    def test_the_wheel_declares_the_entry_point(self, manifest, wheel: Path):
        entry_points = [name for name in manifest if name.endswith("entry_points.txt")]
        assert entry_points, "the wheel declares no entry points at all"
        with zipfile.ZipFile(wheel) as archive:
            text = archive.read(entry_points[0]).decode("utf-8")
        assert ENTRY_POINT in text
        assert f"{PACKAGE}.cli" in text

    @pytest.fixture(scope="session")
    def installed(self, wheel: Path, tmp_path_factory) -> Path:
        """A clean virtualenv with nothing in it but this wheel.

        `--no-index --no-deps` on purpose: the package is deliberately
        dependency-free, so an install that reached the network would be
        hiding a dependency this library says it does not have.
        """
        venv = tmp_path_factory.mktemp("venv") / "env"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
        python = venv / "bin" / "python"
        proc = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return venv

    def test_installing_it_puts_the_command_on_path(self, installed: Path):
        assert (installed / "bin" / ENTRY_POINT).is_file()

    def test_the_installed_command_prints_the_plan(self, installed: Path):
        """AC1's provable half: a wheel built from `gates/`, in a venv with
        nothing else in it, lists what `full` would run."""
        result = subprocess.run(
            [str(installed / "bin" / ENTRY_POINT), "--list", "--profile", "full", "--surface", "ci"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "lore-eden-py-organization" in result.stdout

    def test_it_needed_no_dependency_to_do_that(self, installed: Path):
        """Dependency-free is load-bearing: these gates run against arbitrary
        repositories that may have no virtualenv."""
        result = subprocess.run(
            [str(installed / "bin" / "python"), "-m", "pip", "freeze"],
            capture_output=True, text=True, check=False,
        )
        # A wheel installed by path is frozen as `name @ file:///…` (PEP 610),
        # not `name==version`, so the name has to be taken before either.
        installed_names = {
            line.split("==")[0].split(" @ ")[0].strip().lower().replace("_", "-")
            for line in result.stdout.splitlines()
            if line.strip()
        }
        assert installed_names <= {"lore-eden-gates"}
