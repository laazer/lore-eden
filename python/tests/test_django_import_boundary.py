"""Where Django and DRF are allowed to be, measured rather than agreed.

AC3. Two measurements, because neither one alone is the claim.

**The source walk** reads every module under `lore_eden/` and asks which ones
import `django` or `rest_framework`. It catches a lazy import inside a function
body, which no graph measurement can see, and it is the half that can name an
offender. Its allow-list is written as *data* — one frozenset per framework —
so widening the boundary is an edit to a visible table rather than a condition
added to a loop, and so this file can be pointed at a tree that does not exist
on disk to prove the guard can fail.

**The fresh-interpreter probe** asks what importing `lore_eden.django.models`
actually loads. `sys.modules` inside a pytest process already holds DRF — this
suite's own test app imports it — so an in-process `assert "rest_framework" not
in sys.modules` is unfalsifiable: it would pass no matter how wide the graph
got, and here it would simply fail for an unrelated reason. A subprocess is the
only place the question has an answer, and the probe carries controls on both
sides: one target that *does* import DRF, one that *does* import Django, and an
unimportable target, so "nothing loaded" cannot be read as "nothing leaked".

The boundary matters past tidiness. `lore_eden[django]` is a Django-only extra:
a host installing it gets fields, models, audit and services and no DRF at all.
One `rest_framework` import reached from `lore_eden.django.models` makes that
extra uninstallable-in-practice — it resolves, and then raises ImportError on
first use.
"""

from __future__ import annotations

import ast
import functools
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import lore_eden
import pytest
from source_literals import code_string_literals, parse_module

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent
PYTHON_ROOT = PACKAGE_ROOT.parent
TESTS_ROOT = Path(__file__).resolve().parent

#: Generous: a fresh interpreter imports Django's settings machinery and, on
#: some targets, pydantic. A loaded machine is not a failing one; a hang still
#: fails rather than wedging the run.
PROBE_TIMEOUT = 120.0

#: AC3, as data. Keys are the frameworks; values are the package-relative paths
#: allowed to import them *outside* `lore_eden/django/`, which is allowed both.
#:
#: `mcp/django_router.py` is the single exception and it is an old one: the MCP
#: transport is deliberately plain Django, with no DRF, and its own docstring
#: argues the case. It is named here rather than pattern-matched so that a
#: second Django-importing module cannot arrive under a rule written to admit
#: the first.
FRAMEWORK_ALLOW_LIST: dict[str, frozenset[str]] = {
    "django": frozenset({"mcp/django_router.py"}),
    "rest_framework": frozenset(),
}

#: The package the frameworks live in. Everything under it may import either.
FRAMEWORK_PACKAGE = "django/"


@dataclass(frozen=True)
class SourceFile:
    """One module, read once."""

    relative: str
    text: str


@functools.cache
def _sources() -> tuple[SourceFile, ...]:
    """Every module under `lore_eden/`, read once for the whole file.

    Cached rather than re-walked per test: this is a whole-tree scan, and three
    tests reading the tree three times is three times the I/O for one answer.
    """
    found = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        found.append(
            SourceFile(
                relative=path.relative_to(PACKAGE_ROOT).as_posix(),
                text=path.read_text(encoding="utf-8"),
            )
        )
    return tuple(found)


def importers_of(framework: str, sources: tuple[SourceFile, ...]) -> list[str]:
    """Package-relative paths of the modules that import `framework`.

    The text check comes first and the parse second. A whole-tree scan that
    `ast.parse`s every file pays the parse on the ~95% of modules that cannot
    possibly match; the substring test rejects those for the price of a read
    that already happened.
    """
    found = []
    for source in sources:
        if framework not in source.text:
            continue
        for node in ast.walk(ast.parse(source.text)):
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots = [node.module.split(".")[0]]
            else:
                continue
            if framework in roots:
                found.append(source.relative)
                break
    return found


def offenders(framework: str, sources: tuple[SourceFile, ...], allowed: frozenset[str]) -> list[str]:
    """The importers that are neither inside `lore_eden/django/` nor allow-listed."""
    return sorted(
        relative
        for relative in importers_of(framework, sources)
        if not relative.startswith(FRAMEWORK_PACKAGE) and relative not in allowed
    )


# --------------------------------------------------------------------------- #
# The source walk
# --------------------------------------------------------------------------- #


class TestNothingOutsideTheDjangoPackageImportsAFramework:
    @pytest.mark.parametrize("framework", sorted(FRAMEWORK_ALLOW_LIST))
    def test_only_the_allow_listed_modules_do(self, framework: str) -> None:
        """AC3. One case per framework, so a failure says which boundary moved."""
        assert offenders(framework, _sources(), FRAMEWORK_ALLOW_LIST[framework]) == []

    def test_the_allow_listed_module_is_still_there_importing_django(self) -> None:
        """An allow-list entry for a module that no longer imports what it was
        excused for is a hole nobody can see. Checked by the same walk, so the
        entry has to earn its place on every run."""
        assert "mcp/django_router.py" in importers_of("django", _sources())

    def test_the_django_package_is_where_the_frameworks_live(self) -> None:
        """The positive half. Every absence assertion above is also satisfied by
        a package that imports nothing because it does not exist."""
        django_importers = importers_of("django", _sources())
        drf_importers = importers_of("rest_framework", _sources())

        assert [name for name in django_importers if name.startswith(FRAMEWORK_PACKAGE)]
        assert [name for name in drf_importers if name.startswith(FRAMEWORK_PACKAGE)]


class TestTheGuardFailsWhenAnImportIsAdded:
    """AC3's last clause: the guard is *shown* to fail.

    Pointed at a synthetic tree rather than at the real one, because the only
    other way to demonstrate it is to add a forbidden import to the package and
    take it out again — which proves the guard worked at a commit nobody keeps.
    """

    def test_a_new_django_import_outside_the_package_is_reported(self) -> None:
        sources = (
            SourceFile(relative="service/pagination.py", text="from django.db import models\n"),
        )

        assert offenders("django", sources, FRAMEWORK_ALLOW_LIST["django"]) == [
            "service/pagination.py"
        ]

    def test_a_new_drf_import_outside_the_package_is_reported(self) -> None:
        sources = (SourceFile(relative="store/records.py", text="import rest_framework\n"),)

        assert offenders("rest_framework", sources, FRAMEWORK_ALLOW_LIST["rest_framework"]) == [
            "store/records.py"
        ]

    def test_a_lazy_import_inside_a_function_is_reported_too(self) -> None:
        """The reason the source walk exists beside the graph probe: an import
        on a branch nothing took loads nothing, and is still an edge."""
        sources = (
            SourceFile(
                relative="service/middleware.py",
                text="def wire():\n    import rest_framework\n    return rest_framework\n",
            ),
        )

        assert offenders("rest_framework", sources, frozenset()) == ["service/middleware.py"]

    def test_the_same_import_inside_the_django_package_is_not_reported(self) -> None:
        """The other side of the rule, so the walk is not simply "any import of
        DRF anywhere"."""
        sources = (SourceFile(relative="django/views.py", text="import rest_framework\n"),)

        assert offenders("rest_framework", sources, frozenset()) == []

    def test_a_mention_in_prose_is_not_an_import(self) -> None:
        """A module that *documents* the boundary is doing the right thing. The
        substring pre-filter admits it and the parse is what decides."""
        sources = (
            SourceFile(
                relative="service/pagination.py",
                text='"""Transport, and therefore rest_framework, stays out."""\n',
            ),
        )

        assert offenders("rest_framework", sources, frozenset()) == []


# --------------------------------------------------------------------------- #
# The fresh-interpreter probe
# --------------------------------------------------------------------------- #


@functools.cache
def _probe(target: str) -> dict[str, list[str]]:
    """What a fresh interpreter holds after importing `target`.

    `PYTHONPATH` is dropped and `cwd` is the package's parent, so the
    measurement is of this checkout rather than of whatever the caller's shell
    had on the path — and the origin is asserted, because a graph measurement
    taken of a second installed copy passes while this tree stays wide.

    `DJANGO_SETTINGS_MODULE` is *replaced* rather than dropped. Dropped, the
    measurement cannot be taken at all: `lore_eden.django.models` reads
    `LORE_EDEN_AUDIT_USER_MODEL` while its class bodies execute, and any access
    to `django.conf.settings` without a settings module raises
    `ImproperlyConfigured`. Left as the suite's own, DRF arrives through
    INSTALLED_APPS — a second path that says nothing about what the models
    module imports. `django_probe_settings` is neither: no installed apps, no
    audit target, and a test below asserts it names no framework.
    """
    # `django.setup()` first, because a module that declares models cannot be
    # imported without it: `ModelBase.__new__` asks the app registry which app
    # contains the module, and an unready registry raises `AppRegistryNotReady`
    # before the import finishes. With INSTALLED_APPS empty, setup loads the app
    # registry and nothing else — which is why the probe needs its own settings
    # module rather than the suite's.
    script = (
        "import json, sys\n"
        "import django\n"
        "django.setup()\n"
        f"__import__({target!r})\n"
        "import lore_eden\n"
        'print(json.dumps({"origin": lore_eden.__file__, "modules": sorted(sys.modules)}))\n'
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(TESTS_ROOT)
    env["DJANGO_SETTINGS_MODULE"] = "django_probe_settings"

    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=env,
        timeout=PROBE_TIMEOUT,
        check=False,
    )

    assert proc.returncode == 0, (
        f"a fresh interpreter could not import {target}:\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    measured = json.loads(proc.stdout.strip().splitlines()[-1])
    origin = Path(measured["origin"]).resolve()
    assert origin == PACKAGE_ROOT / "__init__.py", (
        f"the fresh interpreter resolved lore_eden to {origin}, not to this "
        "checkout; every graph measurement here would be of the wrong tree"
    )
    return measured


def loaded_modules(target: str) -> frozenset[str]:
    return frozenset(_probe(target)["modules"])


class TestImportingTheModelsLoadsNoDrf:
    def test_the_models_module_pulls_in_django_and_not_rest_framework(self) -> None:
        """AC3. The `django` extra's whole promise in one measurement: models,
        fields, audit and services reachable with Django alone."""
        loaded = loaded_modules("lore_eden.django.models")

        assert "django" in loaded, "the models module should need Django"
        assert "rest_framework" not in loaded
        assert [name for name in loaded if name.startswith("rest_framework")] == []

    @pytest.mark.parametrize(
        "target",
        ["lore_eden.django.fields", "lore_eden.django.audit", "lore_eden.django.services"],
    )
    def test_the_rest_of_the_django_only_half_does_not_either(self, target: str) -> None:
        """AC4 names fields, models, audit and services as the `django` extra's
        contents. Each is its own case, so a failure says which one grew the
        edge."""
        assert "rest_framework" not in loaded_modules(target)

    def test_the_package_initialiser_is_importable_without_drf(self) -> None:
        """`lore_eden.mcp.__init__` is the house pattern for this: eager
        re-export of the framework-free names, PEP 562 `__getattr__` for the
        framework-bound ones. An eager `from .views import …` here would make the
        `django` extra raise ImportError on `import lore_eden.django`."""
        assert "rest_framework" not in loaded_modules("lore_eden.django")

    def test_the_probe_sees_drf_when_something_imports_it(self) -> None:
        """The control, and the reason it points where it does. Every assertion
        above is an absence, and "nothing loaded" satisfies all of them at once.
        `rest_framework.throttling` is not this change's code, so this case is
        green before the package exists and stays green after."""
        loaded = loaded_modules("rest_framework.throttling")

        assert "rest_framework" in loaded
        assert "rest_framework.throttling" in loaded

    def test_the_probe_sees_django_when_something_imports_it(self) -> None:
        """The second control, pointed at the one pre-existing module the
        allow-list excuses — untouched by this change, so green on both sides of
        it."""
        assert "django" in loaded_modules("lore_eden.mcp.django_router")

    def test_the_probe_fails_loudly_when_the_import_does_not_work(self) -> None:
        """The other half of the control: an error is not an empty set."""
        with pytest.raises(AssertionError, match="could not import"):
            loaded_modules("lore_eden.django.no_such_module_exists_here")

    def test_the_probes_settings_module_names_no_framework(self) -> None:
        """The probe runs under `django_probe_settings` precisely so that DRF
        cannot arrive by a route the measurement is not about. If that module
        ever grows an INSTALLED_APPS entry, every absence assertion above
        becomes a statement about the settings file instead."""
        literals = code_string_literals(parse_module(TESTS_ROOT / "django_probe_settings.py"))

        assert not [name for name in literals if "rest_framework" in name]
        assert not [name for name in literals if name.startswith("django_app")]


# --------------------------------------------------------------------------- #
# AC1's last sentence
# --------------------------------------------------------------------------- #


class TestTheDemonstrationAppNamesNoUpstreamProject:
    """AC1: nothing in the app or the end-to-end test imports or names the
    project the code came from.

    Asserted from here rather than from inside those files, for the obvious
    reason: a file that checks itself for a string contains it.
    """

    #: The app and the executed proof, which together are criterion 1.
    SCANNED = ("django_app", "test_django_extra_end_to_end.py", "django_settings.py")

    def test_no_file_in_the_app_or_its_proof_mentions_the_upstream_project(self) -> None:
        tests_root = Path(__file__).resolve().parent
        checked = []
        for name in self.SCANNED:
            target = tests_root / name
            paths = sorted(target.rglob("*.py")) if target.is_dir() else [target]
            for path in paths:
                checked.append(path)
                assert "loremaker" not in path.read_text(encoding="utf-8"), (
                    f"{path.relative_to(tests_root)} names the upstream project; the "
                    "extracted package has to stand on its own"
                )

        assert len(checked) >= 6, f"the scan found only {len(checked)} files to read"
