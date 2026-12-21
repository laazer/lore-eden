"""The ways each guard in this suite can be satisfied without being true.

Every assertion here exists because a test already in the suite passes in a
world where the criterion it names is false. They are grouped by the guard they
stand behind rather than by criterion, because that is what a reader checking
whether a hole is still open will be looking for.

Six holes, and what closes each:

1. **The source walk sees only `import` statements.** `importlib.import_module`
   and `__import__` are imports the AST walk in `test_django_import_boundary.py`
   cannot see — they are calls with a string argument. A module outside
   `lore_eden/django/` that reached DRF that way would pass every assertion
   there, and the fresh-interpreter probe only measures the four targets it
   names.

2. **The allow-list is data, and nothing pins what is in it.** AC3 names exactly
   one excused module. A later change that adds a second entry turns the guard
   green again, and the diff that did it is one line in a table whose whole
   purpose is to be edited.

3. **The probe's Django control controls nothing.** `_probe` runs
   `django.setup()` before importing its target, and that alone loads `django`,
   `django.db.models` and `django.urls` — measured, not assumed. So
   `assert "django" in loaded` is true for every target the probe can be pointed
   at, including `rest_framework.throttling`. A falsifiable Django control has to
   name a submodule `django.setup()` does *not* reach.

4. **`vars(cls)` cannot see a mutable default argument.** The class the AC5
   enumeration walks is the one place this package's shared-mutable defect was
   found; upstream's router carries the same defect twice more, as
   `space_mapping_extensions: dict = {}` in a signature. A verbatim port keeps
   it, and `mutable_class_attributes` returns `{}` for a class that has it.
   Nor can the enumeration see a class defined inside a function body.

5. **A structural assertion on one random draw is an assertion about one
   draw.** `test_ids.py` checks the version nibble and the variant bits on a
   single value per generator. A generator that masks the variant bits on most
   paths but not all — a two-line slip — passes that roughly seven times in
   eight, and `uuid8` is checked for neither ordering nor distinctness at all,
   so one returning a constant passes the whole file.

6. **A generator that never advances hangs rather than fails.** `page_through`
   tests draw the whole stream into a list. An implementation that forgets to
   increment the page yields the first page for ever: the suite does not fail,
   it stops, and CI reports a timeout against whatever test was running. The
   bounded draws here turn that into an assertion.

And one gap rather than a hole: `register_function_to_object_space` is named in
the ticket's objective as part of what `CommonMetadataRouter` ships, and no
criterion mentions it, so nothing in the suite touches it. Its tests are at the
end, written against the upstream signature and path shape the rest of the
suite already pins.
"""

from __future__ import annotations

import ast
import functools
import re
import uuid
from itertools import islice
from pathlib import Path

import lore_eden
import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django_app.models import Widget
from django_app.services import WidgetService
from lore_eden.django.routers import CommonMetadataRouter, PkType
from lore_eden.django.security import api_security_classes
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView
from test_django_import_boundary import (
    FRAMEWORK_ALLOW_LIST,
    FRAMEWORK_PACKAGE,
    loaded_modules,
)

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent
DJANGO_PACKAGE = PACKAGE_ROOT / "django"

#: The frameworks the boundary is about, as import roots.
FRAMEWORKS = ("django", "rest_framework")

#: The functions that import by name rather than by statement. `importlib`
#: itself is not forbidden — reading a module the caller names at run time is
#: ordinary — so it is the *argument* that decides, which is why this is a check
#: on calls and their literals rather than on imports.
DYNAMIC_IMPORTERS = frozenset({"__import__", "import_module", "importlib.import_module"})

#: Call targets that build a mutable container. `list`, `dict` and `set` are the
#: three AC5 names; the rest are the same object with a different import, and a
#: `defaultdict` on a class is the version of this defect that also grows.
MUTABLE_CONSTRUCTORS = frozenset(
    {"list", "dict", "set", "defaultdict", "deque", "Counter", "OrderedDict", "bytearray"}
)

#: How many values the structural UUID assertions draw. The variant bits are two
#: bits: a generator that fails to mask them passes a single-draw assertion with
#: probability 3/4, and this one with probability 3/4 ** 500.
DRAWS = 500

#: Settings names for the throttle cases here. Absent from `django_settings`, so
#: the factory's declared defaults are what the rates come from.
IP_SETTING = "PROBE_RATELIMIT_IP"
USER_SETTING = "PROBE_RATELIMIT_USER"

#: Spelled the same way `test_django_services.py` spells it: the OFFSET a paged
#: query asked for is the measurement, because counting queries pins an
#: implementation and an offset at or beyond the total is the defect itself.
_OFFSET = re.compile(r"OFFSET (\d+)")


@functools.cache
def _package_sources() -> tuple[tuple[str, str], ...]:
    """Every module under `lore_eden/`, as (package-relative path, text).

    Read once for the whole file. Three scans over a ~100-module tree reading it
    three times is three times the I/O for one answer, and every scan below
    rejects most files on a substring before parsing anything.
    """
    found = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        found.append((path.relative_to(PACKAGE_ROOT).as_posix(), path.read_text(encoding="utf-8")))
    return tuple(found)


def _call_name(node: ast.Call) -> str:
    return ast.unparse(node.func)


def dynamic_framework_imports(relative: str, text: str) -> list[str]:
    """Calls in `text` that import a framework by name rather than by statement.

    `__import__("rest_framework")` and `importlib.import_module("django.db")`
    are edges in the import graph that the AST walk in
    `test_django_import_boundary.py` does not count, because they are calls.
    """
    if not any(framework in text for framework in FRAMEWORKS):
        return []
    found = []
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if _call_name(node) not in DYNAMIC_IMPORTERS:
            continue
        first = node.args[0]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            continue
        root = first.value.split(".")[0]
        if root in FRAMEWORKS:
            found.append(f"{relative}: {ast.unparse(node)}")
    return found


class TestAFrameworkCannotArriveByName:
    """Hole 1. The walk reads statements; these are calls."""

    def test_no_module_outside_the_package_imports_a_framework_dynamically(self) -> None:
        """AC3. The same boundary the statement walk measures, measured again
        over the one spelling it is blind to."""
        offenders = sorted(
            finding
            for relative, text in _package_sources()
            if not relative.startswith(FRAMEWORK_PACKAGE)
            for finding in dynamic_framework_imports(relative, text)
        )

        assert offenders == []

    def test_the_scan_catches_the_call_it_is_looking_for(self) -> None:
        """The control. Every assertion above is an absence, and a detector that
        matches nothing satisfies it — which is the failure mode of a check keyed
        on a callee's spelling."""
        assert dynamic_framework_imports(
            "service/pagination.py",
            'import importlib\nmod = importlib.import_module("rest_framework.views")\n',
        ) == ['service/pagination.py: importlib.import_module(\'rest_framework.views\')']
        assert dynamic_framework_imports("store/records.py", '__import__("django.db")\n')

    def test_importing_something_else_by_name_is_not_a_finding(self) -> None:
        """The other side. Dynamic import is not the offence; the argument is."""
        assert dynamic_framework_imports(
            "mcp/transports.py", 'import_module("lore_eden.mcp.router")\n'
        ) == []

    def test_a_framework_named_in_a_string_that_is_not_an_import_is_not_a_finding(self) -> None:
        """A module that *documents* the boundary, or that compares a string to
        one, is doing the right thing."""
        assert dynamic_framework_imports(
            "service/pagination.py", 'BANNED = "rest_framework"\nif name == BANNED:\n    pass\n'
        ) == []


class TestTheAllowListIsTheOneTheCriterionNames:
    """Hole 2. `FRAMEWORK_ALLOW_LIST` is deliberately a table so that widening
    the boundary is a visible edit — which is only true if something notices the
    edit. AC3 names one excused module and no excused DRF importer at all.
    """

    def test_django_is_excused_for_exactly_one_module(self) -> None:
        assert FRAMEWORK_ALLOW_LIST["django"] == frozenset({"mcp/django_router.py"})

    def test_no_module_outside_the_package_is_excused_for_drf(self) -> None:
        """The DRF half has no exception at all. An allow-list that grew one
        would make `lore-eden[django]` raise ImportError on first use for every
        host that installed it without DRF."""
        assert FRAMEWORK_ALLOW_LIST["rest_framework"] == frozenset()

    def test_the_table_covers_both_frameworks_and_no_third_thing(self) -> None:
        """A framework dropped from the table is a boundary nobody measures: the
        parametrised case that would have failed simply stops being generated."""
        assert set(FRAMEWORK_ALLOW_LIST) == set(FRAMEWORKS)


class TestTheFreshInterpreterProbeHasAFalsifiableDjangoControl:
    """Hole 3. Measured, not reasoned: `django.setup()` under
    `django_probe_settings` already holds `django`, `django.db.models` and
    `django.urls` before the probe's target is imported.
    """

    #: Loaded by `lore_eden.mcp.django_router` (it decorates its view with
    #: `csrf_exempt`) and by nothing `django.setup()` does. The one Django
    #: submodule in this suite whose presence is a statement about the target.
    CSRF_DECORATORS = "django.views.decorators.csrf"

    def test_setting_django_up_alone_does_not_reach_the_csrf_decorators(self) -> None:
        """The premise. If a future Django loads this during `setup()`, every
        assertion below becomes vacuous in the same way the one it replaces
        already is — so the premise is asserted rather than relied on."""
        assert self.CSRF_DECORATORS not in loaded_modules("rest_framework.throttling")

    def test_the_django_importing_module_reaches_it(self) -> None:
        """AC3's Django control, made falsifiable. `assert "django" in loaded`
        is satisfied by the probe's own preamble; this is satisfied only by the
        target importing what it is excused for importing."""
        assert self.CSRF_DECORATORS in loaded_modules("lore_eden.mcp.django_router")

    def test_the_django_only_half_of_the_extra_does_not_reach_drf_by_any_name(self) -> None:
        """The absence restated over submodules rather than the root package: a
        `rest_framework.fields` loaded without `rest_framework` itself is not
        possible, but a check written only against the root reads as though it
        were the whole question."""
        for target in (
            "lore_eden.django",
            "lore_eden.django.models",
            "lore_eden.django.fields",
            "lore_eden.django.audit",
            "lore_eden.django.services",
        ):
            leaked = sorted(
                name for name in loaded_modules(target) if name.split(".")[0] == "rest_framework"
            )
            assert leaked == [], f"{target} loaded {leaked}"


def mutable_default_arguments(text: str) -> list[str]:
    """Signatures in `text` whose defaults are mutable containers.

    The same defect as a mutable class attribute and in the same package: one
    object, shared by every call that does not pass the argument. Upstream's
    router carries two (`space_mapping_extensions: dict = {}`,
    `object_mapping_extensions: dict = {}`), and `vars(cls)` cannot see either.
    """
    found = []
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        arguments = node.args
        defaults = [*arguments.defaults, *arguments.kw_defaults]
        for default in defaults:
            if default is None:
                continue
            if isinstance(default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
                found.append(f"{node.name}: {ast.unparse(default)}")
            elif isinstance(default, ast.Call) and _call_name(default) in MUTABLE_CONSTRUCTORS:
                found.append(f"{node.name}: {ast.unparse(default)}")
    return found


def class_body_mutables(text: str) -> list[str]:
    """Class-level assignments in `text` whose value is a mutable container.

    Read from the source rather than from `vars()`, which is the second half of
    why this exists: the runtime enumeration walks the package's modules and
    reads the classes they export, so a class defined inside a function body —
    a router built by a factory, say — is invisible to it and is shared by
    every call to that factory just the same.
    """
    found = []
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            if isinstance(statement, ast.AnnAssign):
                targets, value = [statement.target], statement.value
            elif isinstance(statement, ast.Assign):
                targets, value = statement.targets, statement.value
            else:
                continue
            if value is None:
                continue
            mutable = isinstance(
                value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
            ) or (isinstance(value, ast.Call) and _call_name(value) in MUTABLE_CONSTRUCTORS)
            if not mutable:
                continue
            for target in targets:
                found.append(f"{node.name}.{ast.unparse(target)}")
    return found


@functools.cache
def _django_package_sources() -> tuple[tuple[str, str], ...]:
    return tuple(
        (relative, text)
        for relative, text in _package_sources()
        if relative.startswith(FRAMEWORK_PACKAGE)
    )


class TestNoSharedMutableTheClassEnumerationCannotSee:
    """Hole 4. AC5's claim is about shared mutable state on a class; the test
    that measures it reads `vars(cls)` of the classes the package exports.
    """

    def test_the_scan_reads_the_package(self) -> None:
        """Both assertions below are absences over a file list, and an empty
        list satisfies them."""
        found = {relative for relative, _ in _django_package_sources()}

        assert found, "no modules found under lore_eden/django/"
        # Package-relative, as `_package_sources` yields them: the filter these
        # came through keeps exactly the paths under `django/`, so a bare
        # `models.py` is a name this set cannot hold and asserting it would make
        # the floor unreachable rather than strict.
        assert {"django/models.py", "django/routers.py"} <= found

    def test_no_function_in_the_package_defaults_an_argument_to_a_container(self) -> None:
        """AC5, through the spelling the enumeration misses. `{}` in a signature
        is evaluated once, at definition, and every caller that omits the
        argument gets that one object."""
        offenders = sorted(
            f"{relative}: {finding}"
            for relative, text in _django_package_sources()
            for finding in mutable_default_arguments(text)
        )

        assert offenders == []

    def test_no_class_body_in_the_package_assigns_a_container(self) -> None:
        """AC5 again, read from the source so that a class the runtime
        enumeration never sees — one defined inside a function — is covered by
        the same rule as one the package exports."""
        offenders = sorted(
            f"{relative}: {finding}"
            for relative, text in _django_package_sources()
            for finding in class_body_mutables(text)
        )

        assert offenders == []

    def test_the_default_argument_scan_catches_what_it_is_for(self) -> None:
        """The control, spelled as upstream spells it."""
        source = (
            "def register_object_space(self, space, viewset, "
            "space_mapping_extensions: dict = {}, object_mapping_extensions: dict = {}):\n"
            "    return None\n"
        )

        assert mutable_default_arguments(source) == [
            "register_object_space: {}",
            "register_object_space: {}",
        ]

    def test_the_default_argument_scan_passes_the_spellings_that_are_fine(self) -> None:
        """`None` is the fix, a tuple is a constant, and a call to something
        that is not a container is not a finding."""
        source = (
            "def fine(a=None, b=(), c=frozenset(), d='x', *, e=0, f=tuple()):\n"
            "    return None\n"
        )

        assert mutable_default_arguments(source) == []

    def test_the_class_body_scan_catches_a_class_defined_in_a_function(self) -> None:
        """The control for the half `vars()` cannot reach at all."""
        source = (
            "def make_router():\n"
            "    class Built:\n"
            "        routes: list = []\n"
            "        seen = set()\n"
            "        lookup = defaultdict(list)\n"
            "        allowed = ('a',)\n"
            "    return Built\n"
        )

        assert class_body_mutables(source) == ["Built.routes", "Built.seen", "Built.lookup"]


class TestTheUuidShapeHoldsOnEveryDrawRatherThanOne:
    """Hole 5. One draw per generator is one draw."""

    @pytest.mark.parametrize(("name", "version"), [("uuid6", 6), ("uuid7", 7), ("uuid8", 8)])
    def test_the_version_and_variant_bits_are_right_every_time(
        self, name: str, version: int
    ) -> None:
        """AC9. The variant is two bits; a generator that writes them on one
        branch and not another is a coin toss that a single-draw assertion wins
        three times in four."""
        from lore_eden import ids

        generate = getattr(ids, name)
        wrong = [
            value
            for value in (generate() for _ in range(DRAWS))
            if value.version != version or value.variant != uuid.RFC_4122
        ]

        assert wrong == [], f"{len(wrong)} of {DRAWS} {name} values carried the wrong bits"

    def test_version_eight_values_are_distinct_too(self) -> None:
        """AC9 pins ordering for v6 and v7 only, which is right — v8's layout is
        the implementation's own. But `test_ids.py` draws its distinctness
        assertion from the same tuple, so nothing checks that `uuid8` returns
        more than one value, and `uuid8` is the one loremaker generates every
        primary key with."""
        from lore_eden import ids

        drawn = {ids.uuid8() for _ in range(DRAWS)}

        assert len(drawn) == DRAWS

    def test_the_three_generators_do_not_return_each_others_values(self) -> None:
        """A module that defines `uuid7 = uuid8` passes every structural
        assertion for whichever version the alias reports."""
        from lore_eden import ids

        assert ids.uuid6 is not ids.uuid7
        assert ids.uuid7 is not ids.uuid8
        assert {ids.uuid6().version, ids.uuid7().version, ids.uuid8().version} == {6, 7, 8}


@pytest.mark.django_db
class TestPageThroughTerminatesRatherThanHanging:
    """Hole 6. The existing tests call `list()` on the generator."""

    #: Enough to prove the stream ended and few enough to stay well inside the
    #: per-test budget. Twelve rows at five a page is three pages; a generator
    #: that advances cannot yield a thirteenth.
    CAP = 40

    def _drawn(self, **kwargs) -> list[object]:
        return list(islice(WidgetService().page_through(**kwargs), self.CAP))

    def test_a_full_stream_ends_before_the_cap(self) -> None:
        """AC7, bounded. A `page_through` that never increments its page yields
        the first page for ever: `list()` on it does not fail, it stops the run,
        and the timeout is reported against whichever test was unlucky."""
        Widget.objects.bulk_create(
            [Widget(name=f"w{index:03d}", version="0.0.1") for index in range(12)]
        )

        drawn = self._drawn(page_size=5, order_by="name", order_dir="asc")

        assert len(drawn) == 12, (
            f"drew {len(drawn)} rows from a 12-row table; at the cap of {self.CAP} the "
            "generator is repeating a page rather than advancing"
        )

    def test_a_page_size_of_zero_does_not_produce_an_endless_stream(self) -> None:
        """A boundary no criterion names and every caller can reach: a page size
        read from a request, defaulted wrong, arrives as 0. A slice of width zero
        is empty whatever the offset, so a generator that stops on a short page
        stops and one that stops on an empty *result set* never does.

        Either answer is defensible — refusing it by name matches what `page=0`
        gets, and yielding nothing matches the slice — so this asserts only that
        the caller gets an answer.
        """
        Widget.objects.create(name="w000", version="0.0.1")

        try:
            drawn = self._drawn(page_size=0)
        except ValueError:
            # py-silent: allow - a ValueError naming the parameter is one of the
            # two acceptable answers, and this test is about the third (never
            # returning), so catching it here is the assertion rather than a
            # swallowed failure.
            return

        assert len(drawn) < self.CAP, (
            f"page_through(page_size=0) yielded {self.CAP} rows from a one-row table"
        )

    def test_a_negative_start_page_is_refused_by_name(self) -> None:
        """AC6 refuses `start_page=0`, and `test_django_services.py` checks
        `page=-1` as well as `page=0` — but not `start_page=-1`, which is the
        same mistake in the parameter whose refusal has to happen at call time
        because the function is a generator."""
        with pytest.raises(ValueError, match="start_page"):
            WidgetService().page_through(start_page=-1)

    def test_the_last_page_of_a_later_start_queries_no_further(self) -> None:
        """AC7 measures "no query after the last page" from `start_page=1` only.
        An implementation whose stop condition is derived from the page *index*
        rather than from the rows it got back is correct at 1 and wrong here."""
        Widget.objects.bulk_create(
            [Widget(name=f"w{index:03d}", version="0.0.1") for index in range(10)]
        )

        with CaptureQueriesContext(connection) as captured:
            list(
                WidgetService().page_through(
                    start_page=2, page_size=5, order_by="name", order_dir="asc"
                )
            )

        offsets = [
            int(match)
            for query in captured.captured_queries
            for match in _OFFSET.findall(query["sql"])
        ]

        assert offsets, "no offset query was captured; the measurement is of nothing"
        assert max(offsets) < 10, f"a page was fetched at offset {max(offsets)} of 10 rows"


@pytest.fixture
def _a_clean_counter():
    """Throttle counts live in the cache and `LocMemCache` is per process, so
    without this the order these run in decides the result."""
    cache.clear()
    yield
    cache.clear()


def _throttled_view(prefix: str):
    classes = api_security_classes(
        scope_prefix=prefix,
        ip_setting=IP_SETTING,
        user_setting=USER_SETTING,
        ip_default="2/min",
        user_default="10/min",
    )

    class Probe(APIView):
        throttle_classes = list(classes)

        def get(self, request):
            return Response({"ok": True})

    return Probe.as_view()


@pytest.mark.usefixtures("_a_clean_counter")
class TestTwoScopePrefixesAreTwoBuckets:
    """AC8's scope assertion is `anon.scope == "probe_anon"` — a statement about
    a string. The defect it stands for is behavioural: Terminus copied Stratos's
    scope names verbatim, so two modules' callers counted against one allowance
    and each module saw half the traffic it had configured for. A factory that
    ignored `scope_prefix` entirely passes the string assertion whenever the
    prefix it hard-codes happens to be the one the test passed.
    """

    def _call(self, view) -> int:
        return view(APIRequestFactory().get("/probe")).status_code

    def test_exhausting_one_prefix_leaves_the_other_untouched(self) -> None:
        alpha = _throttled_view("alpha")
        beta = _throttled_view("beta")

        exhausted = [self._call(alpha) for _ in range(3)]

        assert exhausted == [200, 200, 429], "the per-IP allowance of 2 did not bite"
        assert self._call(beta) == 200, (
            "the second prefix's first request was refused, so both factories' "
            "throttles are counting into one bucket"
        )

    def test_each_call_to_the_factory_returns_its_own_classes(self) -> None:
        """Classes, not instances: two modules that got the same class object
        back would share `scope` as well as the bucket."""
        first_anon, first_user = api_security_classes(
            scope_prefix="alpha",
            ip_setting=IP_SETTING,
            user_setting=USER_SETTING,
            ip_default="2/min",
            user_default="10/min",
        )
        second_anon, second_user = api_security_classes(
            scope_prefix="beta",
            ip_setting=IP_SETTING,
            user_setting=USER_SETTING,
            ip_default="2/min",
            user_default="10/min",
        )

        assert first_anon is not second_anon
        assert first_user is not second_user
        assert {first_anon.scope, second_anon.scope} == {"alpha_anon", "beta_anon"}


class _AViewSet:
    """The least a router needs: the handler names the mappings look for."""

    @classmethod
    def as_view(cls, mapping, **initkwargs):
        return lambda request: None

    def get_page(self, request):
        return None

    def get_by_id(self, request, pk):
        return None

    def get_audit_trail(self, request, pk):
        return None


class TestTheFunctionRegistrationIsAlsoPerInstance:
    """The gap rather than a hole. `register_function_to_object_space` is one of
    the three names the ticket's objective lists for `CommonMetadataRouter`, and
    no criterion mentions it, so nothing else in this suite calls it. Upstream it
    appends to the same two class-level lists `register_object_space` extends —
    so a port that fixed the one the criterion names and left this one sharing
    its state passes AC5's test and leaks routes between hosts anyway.

    The signature is upstream's, positionally: object space, subspace, viewset,
    REST method, handler name, and the primary key type.
    """

    def _registered(self, router: CommonMetadataRouter) -> None:
        router.register_function_to_object_space(
            "widgets", "audit", _AViewSet, "get", "get_audit_trail", PkType.INTEGER
        )

    def test_the_route_it_builds_matches_the_sub_space_path(self) -> None:
        router = CommonMetadataRouter(app_name="alpha")

        self._registered(router)

        matched = [
            pattern
            for pattern in router.url_patterns
            if pattern.resolve("alpha/widgets/7/audit/") is not None
        ]
        assert matched, (
            "no pattern the router built matches alpha/widgets/7/audit/; the "
            f"patterns are {[str(pattern.pattern) for pattern in router.url_patterns]}"
        )

    def test_it_does_not_reach_a_second_router(self) -> None:
        """AC5's consequence, for the registration AC5 does not name."""
        first = CommonMetadataRouter(app_name="alpha")
        second = CommonMetadataRouter(app_name="beta")

        self._registered(first)

        assert first.url_patterns, "the registration did not reach the router it was made on"
        assert second.url_patterns == ()
        assert second.routes == ()

    def test_it_does_not_reach_a_subclass_either(self) -> None:
        class HostRouter(CommonMetadataRouter):
            pass

        base = CommonMetadataRouter(app_name="alpha")
        self._registered(base)

        assert HostRouter(app_name="gamma").url_patterns == ()

    def test_it_adds_one_route_rather_than_a_pair(self) -> None:
        """A sub-space function is one route. Registering it through the object
        space machinery — which builds a collection route and an item route —
        would mount a second pattern nothing dispatches to."""
        router = CommonMetadataRouter(app_name="alpha")

        self._registered(router)

        assert len(router.url_patterns) == 1
        assert len(router.routes) == 1

    def test_a_handler_the_viewset_does_not_have_registers_no_route(self) -> None:
        """Upstream's single-function registration raises `ValueError` for this
        and its multi-function sibling logs a warning and returns — and the
        single-function entry point delegates to the sibling, so the raise is
        unreachable and a typo in a handler name is a silent no-op.

        Refusing it and registering nothing are both defensible; registering a
        route bound to a handler that does not exist is not, because the host
        learns about it from a 404 in production.
        """
        router = CommonMetadataRouter(app_name="alpha")

        try:
            router.register_function_to_object_space(
                "widgets", "audit", _AViewSet, "get", "no_such_handler", PkType.INTEGER
            )
        except (ValueError, AttributeError):
            # py-silent: allow - refusing the registration is one of the two
            # acceptable answers; this test is about the third, which is
            # registering a dead route, so the refusal is what is being allowed.
            return

        assert router.url_patterns == (), (
            "a route was registered for a handler the viewset does not have"
        )
