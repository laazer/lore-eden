"""What a built distribution must carry, checked against the source tree.

The wheel is the thing a consumer installs, and until this ticket nothing had
ever built one. Two of these assertions exist because the obvious spelling
failed silently: `license-files = ["../LICENSE"]` was accepted by setuptools
without complaint and shipped no licence at all — metadata claiming AGPL with
nothing behind it.
"""

from __future__ import annotations

import ast
import functools
import importlib.metadata as metadata
from pathlib import Path

import pytest

# tomllib is 3.11+; this package's floor is 3.10.
import tomli
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO = Path(__file__).resolve().parents[2]
PYPROJECT = REPO / "python" / "pyproject.toml"
DJANGO_PACKAGE = REPO / "python" / "lore_eden" / "django"

#: AC4. The two extras and what each one is for. The split is the claim: a host
#: that wants fields, models, audit and services gets Django and no DRF; a host
#: that also wants views, routers and throttles asks for the second one.
DJANGO_EXTRA = "django"
DJANGO_API_EXTRA = "django-api"

#: Which distribution each framework import comes from, so a module's imports
#: decide its extra rather than a list somebody maintained by hand.
FRAMEWORK_DISTRIBUTIONS = {"django": "django", "rest_framework": "djangorestframework"}

#: The floors the spec settled, measured against PyPI rather than inherited from
#: the plan: djangorestframework 3.18 declares `django>=5.2` as a hard
#: dependency, so `django>=4.2` beside any DRF this matrix runs is an internally
#: contradictory declaration.
DECLARED_FLOORS = {"django": Version("5.2"), "djangorestframework": Version("3.16")}


def config() -> dict:
    return tomli.loads(PYPROJECT.read_text(encoding="utf-8"))


def extras() -> dict[str, list[str]]:
    return config()["project"]["optional-dependencies"]


def requirements(extra: str) -> dict[str, Requirement]:
    """The extra's requirements, keyed by canonical distribution name.

    Self-references (`lore-eden[django]`) are followed one level, so an extra
    written as "the other one, plus DRF" is read as what it installs rather than
    as a single opaque line.
    """
    found: dict[str, Requirement] = {}
    for line in extras()[extra]:
        parsed = Requirement(line)
        name = canonicalize_name(parsed.name)
        if name == canonicalize_name(config()["project"]["name"]):
            for inherited in parsed.extras:
                found.update(requirements(inherited))
            continue
        found[name] = parsed
    return found


def floor_of(requirement: Requirement) -> Version:
    """The `>=` bound a requirement declares, which is the only one these
    assertions are about. A requirement with no lower bound has none, and that
    is a failure rather than a zero."""
    lower = [spec for spec in requirement.specifier if spec.operator in (">=", "==")]
    assert lower, f"{requirement} declares no lower bound"
    return min(Version(spec.version) for spec in lower)


@functools.cache
def framework_imports() -> dict[str, frozenset[str]]:
    """Every module under `lore_eden/django/`, mapped to the frameworks it imports.

    Read from the source rather than by importing: importing `views.py` needs
    DRF installed, which is exactly the thing these assertions are about.
    """
    found = {}
    for path in sorted(DJANGO_PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        roots: set[str] = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        found[path.relative_to(DJANGO_PACKAGE).as_posix()] = frozenset(
            roots & set(FRAMEWORK_DISTRIBUTIONS)
        )
    return found


def covering_extras(frameworks: frozenset[str]) -> list[str]:
    """The narrowest extras whose requirements supply every framework a module imports.

    Narrowest, not merely sufficient, and that distinction is load-bearing. The
    api extra installs everything the django extra installs and DRF besides, so
    it *supplies* every module in the package — including the ones that need no
    framework at all, such as the package initialiser, which imports neither
    eagerly because it follows `lore_eden/mcp/__init__.py`'s PEP 562 pattern.
    Counted by sufficiency alone, that module is covered by two extras and reads
    as a split that does not hold; counted by narrowness, it is covered by the
    one a host can install to reach it, which is what "exactly one" is about.

    An extra whose requirements are a strict superset of another supplying
    extra's covers the module by inheriting that extra, which is not a second
    answer to the question.
    """
    needed = {canonicalize_name(FRAMEWORK_DISTRIBUTIONS[name]) for name in frameworks}
    supplying = [
        extra for extra in (DJANGO_EXTRA, DJANGO_API_EXTRA) if needed <= set(requirements(extra))
    ]
    return [
        extra
        for extra in supplying
        if not any(
            other != extra and set(requirements(other)) < set(requirements(extra))
            for other in supplying
        )
    ]


class TestTheLicenceIsRealRatherThanDeclared:
    def test_the_packaged_copy_matches_the_repository_licence(self) -> None:
        """A copy, because setuptools cannot reach `../`. A copy that drifts is
        worse than no copy, so it is compared rather than trusted."""
        packaged = (REPO / "python" / "LICENSE").read_text(encoding="utf-8")
        root = (REPO / "LICENSE").read_text(encoding="utf-8")

        assert packaged == root

    def test_the_licence_file_is_declared_and_inside_the_project(self) -> None:
        declared = config()["project"]["license-files"]

        assert declared == ["LICENSE"]
        for name in declared:
            assert not name.startswith(".."), (
                f"{name} is outside the project directory; setuptools accepts it "
                "silently and ships nothing"
            )

    def test_the_expression_matches_the_licence_actually_shipped(self) -> None:
        expression = config()["project"]["license"]

        assert "AGPL-3.0" in expression
        assert "AFFERO" in (REPO / "python" / "LICENSE").read_text(encoding="utf-8").upper()


class TestTheMetadataAConsumerReads:
    def test_the_fields_that_are_blank_by_default_are_filled(self) -> None:
        """Each of these is absent unless someone writes it, and each is what a
        package index shows instead of the package."""
        project = config()["project"]

        for field in ("readme", "license", "authors", "classifiers", "urls"):
            assert project.get(field), f"[project].{field} is missing"

    def test_the_declared_python_floor_appears_in_the_classifiers(self) -> None:
        """Two statements of the same fact, and they disagree the moment one is
        updated alone."""
        project = config()["project"]
        floor = project["requires-python"].lstrip(">=")

        assert f"Programming Language :: Python :: {floor}" in project["classifiers"]

    def test_the_gates_package_is_not_in_the_wheel(self) -> None:
        """It is invoked by path from a checkout. Shipping it inside an
        importable package would imply a second, unsupported way to reach it."""
        include = config()["tool"]["setuptools"]["packages"]["find"]["include"]

        assert include == ["lore_eden*"]


class TestTheDjangoExtrasSplitAlongWhatTheyActuallyNeed:
    """AC4. Two extras, and a test that reads the table instead of restating it.

    The restated version of this test is the one worth not writing: a list of
    module names and extra names kept in the test file passes for ever after the
    package grows a module nobody added to it. Here the modules come from the
    source tree, the extras come from `pyproject.toml`, and the only hand-written
    data is which distribution supplies which import.
    """

    def test_both_extras_are_declared(self) -> None:
        declared = extras()

        assert DJANGO_EXTRA in declared
        assert DJANGO_API_EXTRA in declared

    def test_the_django_only_extra_brings_no_drf(self) -> None:
        """The whole point of the split. An extra named `django` that installs
        DRF is one extra wearing two names."""
        assert "djangorestframework" not in requirements(DJANGO_EXTRA)
        assert "django" in requirements(DJANGO_EXTRA)

    def test_the_api_extra_brings_both(self) -> None:
        """Views, routers and throttles are DRF, and they are also Django — a
        host that asked only for `django-api` must not have to know to ask for
        `django` as well."""
        installed = requirements(DJANGO_API_EXTRA)

        assert "djangorestframework" in installed
        assert "django" in installed

    def test_every_module_in_the_package_is_covered_by_exactly_one_extra(self) -> None:
        """AC4. `exactly one`: a module reachable from neither extra is a module
        nobody can install, and one that needs both is a split that does not
        hold."""
        imports = framework_imports()

        assert imports, "no modules found under lore_eden/django/"
        uncovered = {
            module: sorted(frameworks)
            for module, frameworks in imports.items()
            if len(covering_extras(frameworks)) != 1
        }

        assert uncovered == {}

    def test_a_framework_free_module_is_covered_by_the_narrower_extra(self) -> None:
        """AC4's `exactly one`, at the case that decides what the rule means.

        The package initialiser imports neither framework eagerly — that is what
        `test_django_import_boundary.py` requires of it, and the house pattern
        `lore_eden/mcp/__init__.py` sets. Read as "which extras supply what it
        needs", the answer is both, and "exactly one" would force a gratuitous
        eager import into the initialiser to get green. Read as "which is the
        narrowest extra that reaches it", the answer is the Django-only one.
        """
        assert covering_extras(frozenset()) == [DJANGO_EXTRA]

    def test_the_coverage_rule_still_separates_the_two_halves(self) -> None:
        """The control. A rule that answered `[DJANGO_EXTRA]` for everything
        would satisfy the case above and every case in the test below it."""
        assert covering_extras(frozenset({"django"})) == [DJANGO_EXTRA]
        assert covering_extras(frozenset({"rest_framework"})) == [DJANGO_API_EXTRA]
        assert covering_extras(frozenset({"django", "rest_framework"})) == [DJANGO_API_EXTRA]

    def test_the_drf_bound_modules_are_the_ones_the_api_extra_names(self) -> None:
        """The positive half: `views`, `routers` and `security` are DRF and the
        rest is not. Stated as a set so a module that quietly grew a DRF import
        fails here with its name, rather than passing a rule about counts."""
        drf_bound = {
            module
            for module, frameworks in framework_imports().items()
            if "rest_framework" in frameworks
        }

        assert drf_bound == {"views.py", "routers.py", "security.py"}


class TestTheDeclaredFloorsAreOnesSomethingActuallyRuns:
    """AC4. A floor nothing resolves is a pin that passes installation and has
    never been run: the plan proposed `django>=4.2` with
    `djangorestframework>=3.14`, a combination upstream no longer supports and
    CI never resolves.
    """

    @pytest.mark.parametrize("distribution", sorted(DECLARED_FLOORS))
    def test_the_table_declares_the_settled_floor(self, distribution: str) -> None:
        extra = DJANGO_EXTRA if distribution == "django" else DJANGO_API_EXTRA
        declared = requirements(extra)[canonicalize_name(distribution)]

        assert floor_of(declared) >= DECLARED_FLOORS[distribution]

    @pytest.mark.parametrize("distribution", sorted(DECLARED_FLOORS))
    def test_the_installed_version_satisfies_the_declared_floor(self, distribution: str) -> None:
        """The declaration and the thing the suite just ran against, compared.
        A floor above what is installed means every test here passed on a
        version the package says it does not support."""
        extra = DJANGO_EXTRA if distribution == "django" else DJANGO_API_EXTRA
        declared = requirements(extra)[canonicalize_name(distribution)]
        installed = Version(metadata.version(distribution))

        assert declared.specifier.contains(installed, prereleases=True), (
            f"{distribution} {installed} is installed and the table declares {declared}"
        )

    def test_the_django_floor_is_not_below_what_the_installed_drf_requires(self) -> None:
        """AC4's sharpest clause, and the one that makes the next bump need no
        spec stage: DRF's own metadata states the Django it needs, so the two
        declarations are compared rather than both being written down.
        """
        drf_requires = [
            Requirement(line)
            for line in metadata.requires("djangorestframework") or []
            if canonicalize_name(Requirement(line).name) == "django"
        ]

        assert drf_requires, "the installed DRF declares no Django dependency to compare against"
        required = max(floor_of(requirement) for requirement in drf_requires)
        declared = floor_of(requirements(DJANGO_EXTRA)["django"])

        assert declared >= required, (
            f"the table declares django>={declared} and the installed DRF requires "
            f"django>={required}; a host installing the floor gets a DRF that refuses it"
        )

    def test_the_development_extra_agrees_with_the_shipped_floor(self) -> None:
        """`[dev]` is what this suite runs on. A dev floor below the shipped one
        means the green run proves nothing about the version a consumer gets."""
        dev = {canonicalize_name(Requirement(line).name): Requirement(line) for line in extras()["dev"]}

        assert floor_of(dev["django"]) >= DECLARED_FLOORS["django"]
        assert floor_of(dev["djangorestframework"]) >= DECLARED_FLOORS["djangorestframework"]
