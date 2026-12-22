"""The service base: how it pages, and what it refuses to be constructed without.

AC6, AC7, AC10.

Two things here are reversals of the code this package is extracted from, and
both are deliberate.

**Pages start at 1.** loremaker's `query_by(page=0)` is zero-based.
`lore_eden/service/pagination.py` already settled that question the other way,
on evidence, in its own docstring — it names loremaker's `get_previous_link`
raising `AttributeError` at `page_number == 1` as what zero-based paging costs —
and shipping a zero-based `query_by` one import away would publish two
contradictory conventions from one package. So `page=0` is a `ValueError` that
names the parameter, not a value silently coerced to the first page: silent
coercion is the same off-by-one with the error removed.

**Only the numbering is reconciled.** `query_by` still returns a sliced
`QuerySet`, not a `service.pagination.Page[T]`. `Page` is a pydantic model, so
returning one would materialise every queryset the Django layer produces — the
layer's whole value is handing back something the caller can still narrow.

**The placeholder service is gone.** loremaker's `CommonMetadataService()` takes
no model and stands the abstract base in for `T` with a `cast`, so a viewset
subclass that forgets to bind a service gets a service over an abstract model
and an error from the database layer about a table that does not exist. A
required `model_cls` and a `_base_service` that defaults to `None` move that to
the line that got it wrong.
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

import lore_eden
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django_app.models import Widget
from django_app.services import WidgetService
from lore_eden.django.models import CommonMetadata
from lore_eden.django.services import CommonMetadataService

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent

#: The projection `abridged=True` returns. The five columns a `CommonMetadata`
#: subclass always has — the audit pair is absent unless the host configured it,
#: so a projection naming it would be a crash for every host that did not.
ABRIDGED_KEYS = {"id", "name", "version", "created_at", "updated_at"}

_OFFSET = re.compile(r"OFFSET (\d+)")


def _make(count: int, *, prefix: str = "w") -> None:
    """`count` widgets, named so that an ascending sort on `name` is the order
    they were created in. Zero-padded, because `w10` sorts before `w2`."""
    Widget.objects.bulk_create(
        [Widget(name=f"{prefix}{index:03d}", version="0.0.1") for index in range(count)]
    )


def _offsets(queries: list[dict[str, str]]) -> list[int]:
    """Every OFFSET a captured query asked for.

    This is how "no query after the last page" is measured. Counting queries
    would pin an implementation — fetching one row past the page and counting
    first are both correct and issue different numbers — whereas an OFFSET at or
    beyond the total is the defect itself, whichever way it is reached.
    """
    return sorted(int(match) for query in queries for match in _OFFSET.findall(query["sql"]))


# --------------------------------------------------------------------------- #
# AC6 - the numbering
# --------------------------------------------------------------------------- #


class TestPagesAreNumberedFromOne:
    def test_the_defaults_say_so(self) -> None:
        """AC6. The signature is the first thing a caller reads, and a default
        of 0 beside a docstring promising 1-based paging is the docstring
        losing."""
        assert inspect.signature(CommonMetadataService.query_by).parameters["page"].default == 1
        assert (
            inspect.signature(CommonMetadataService.page_through).parameters["start_page"].default
            == 1
        )

    @pytest.mark.django_db
    def test_page_one_is_the_first_page(self) -> None:
        """AC6. The assertion zero-based paging passes by accident: with
        `page=1` meaning the *second* page, this returns rows 3 and 4."""
        _make(4)
        service = WidgetService()

        first = list(service.query_by(page=1, page_size=2, order_by="name", order_dir="asc"))

        assert [widget.name for widget in first] == ["w000", "w001"]

    @pytest.mark.django_db
    def test_page_two_follows_page_one(self) -> None:
        _make(4)
        service = WidgetService()

        second = list(service.query_by(page=2, page_size=2, order_by="name", order_dir="asc"))

        assert [widget.name for widget in second] == ["w002", "w003"]

    def test_page_zero_is_refused_by_name(self) -> None:
        """AC6. `ValueError` naming the parameter, not a coercion. A caller
        passing 0 believes pages start at 0, and every page they ask for after
        this one is off by one — an error at the first call is the only place
        that is cheap to find."""
        service = WidgetService()

        with pytest.raises(ValueError, match="page"):
            service.query_by(page=0)

    def test_a_negative_page_is_refused_too(self) -> None:
        """`page=-1` slices a queryset from the end in Python and raises in
        Django; either way it is the same mistake as 0."""
        service = WidgetService()

        with pytest.raises(ValueError, match="page"):
            service.query_by(page=-1)

    def test_start_page_zero_is_refused_by_name(self) -> None:
        """AC6 names both parameters. `page_through` is a generator, so the
        refusal has to happen when it is called rather than when it is first
        iterated — a `ValueError` that waits for the first `next()` reaches the
        caller from somewhere it did not call."""
        service = WidgetService()

        with pytest.raises(ValueError, match="start_page"):
            service.page_through(start_page=0)

    def test_the_module_records_the_reconciliation_and_its_limit(self) -> None:
        """AC6. The choice is the kind that looks arbitrary six months later, and
        the limit of it — only the numbering, not the return type — is what stops
        the next reader "finishing the job" by returning a `Page`."""
        import lore_eden.django.services as services_module

        doc = (services_module.__doc__ or "").lower()

        assert "pagination" in doc, "the module does not say what it was reconciled with"
        assert "queryset" in doc, "the module does not say what it still returns"

    @pytest.mark.django_db
    def test_what_comes_back_is_still_a_queryset(self) -> None:
        """AC6. Sliced, lazy, and narrowable by the caller. A list or a `Page`
        here means the service materialised rows the caller may not want."""
        from django.db.models import QuerySet

        _make(3)

        result = WidgetService().query_by(page=1, page_size=2)

        assert isinstance(result, QuerySet)


# --------------------------------------------------------------------------- #
# AC7 - page_through
# --------------------------------------------------------------------------- #


@pytest.mark.django_db
class TestPageThroughVisitsEveryRowOnce:
    @pytest.mark.parametrize("total", [1, 4, 5, 6, 9, 10])
    def test_it_yields_every_row_exactly_once_and_in_order(self, total: int) -> None:
        """AC7. `page_size=5` against totals either side of the boundary and on
        it. The on-it case is the one loremaker's recursion gets wrong in the
        other direction: it stops only on a short page, so an exact multiple
        always costs one empty query."""
        _make(total)

        seen = [
            widget.name
            for widget in WidgetService().page_through(
                page_size=5, order_by="name", order_dir="asc"
            )
        ]

        assert seen == [f"w{index:03d}" for index in range(total)]

    def test_an_exact_multiple_of_the_page_size_queries_no_further(self) -> None:
        """AC7. The sharp case. Ten rows at five a page is two full pages, and a
        generator that cannot tell "full" from "not last" asks for a third."""
        _make(10)

        with CaptureQueriesContext(connection) as captured:
            list(WidgetService().page_through(page_size=5, order_by="name", order_dir="asc"))

        asked = _offsets(list(captured.captured_queries))

        assert asked, "no paged query was captured; the measurement is of nothing"
        assert max(asked) < 10, f"a page was fetched at offset {max(asked)} of 10 rows"

    def test_it_queries_no_further_across_a_boundary_either(self) -> None:
        _make(7)

        with CaptureQueriesContext(connection) as captured:
            list(WidgetService().page_through(page_size=5, order_by="name", order_dir="asc"))

        asked = _offsets(list(captured.captured_queries))

        assert max(asked) < 7

    def test_an_empty_table_yields_nothing(self) -> None:
        """AC7. The total-is-zero case, which a `while True` with a break on a
        short page handles and a `do/while` on a full one does not."""
        seen = list(WidgetService().page_through(page_size=5))

        assert seen == []

    def test_a_later_start_page_yields_that_page_on(self) -> None:
        """AC7. `start_page=2` is rows 6 to 12 of 12, not all of them and not
        rows 11 to 12."""
        _make(12)

        seen = [
            widget.name
            for widget in WidgetService().page_through(
                start_page=2, page_size=5, order_by="name", order_dir="asc"
            )
        ]

        assert seen == [f"w{index:03d}" for index in range(5, 12)]

    def test_a_start_page_past_the_end_yields_nothing(self) -> None:
        _make(3)

        assert list(WidgetService().page_through(start_page=9, page_size=5)) == []

    def test_abridged_yields_dicts_of_only_the_abridged_properties(self) -> None:
        """AC7. `.values(*props)` rather than serialised instances: the caller
        asked not to pay for the rest of the row, so a dict carrying `colour`
        would mean it paid anyway."""
        _make(6)

        rows = list(
            WidgetService().page_through(
                page_size=5, abridged=True, order_by="name", order_dir="asc"
            )
        )

        assert len(rows) == 6
        assert all(isinstance(row, dict) for row in rows)
        assert {key for row in rows for key in row} == ABRIDGED_KEYS
        assert [row["name"] for row in rows] == [f"w{index:03d}" for index in range(6)]

    def test_the_abridged_projection_names_only_columns_the_model_has(self) -> None:
        """A projection naming the audit pair is a crash for every host that did
        not configure one — which is the default. Checked against the model
        rather than against a list, so it stays true when the audit columns are
        present as well."""
        concrete = {field.name for field in Widget._meta.concrete_fields}

        assert ABRIDGED_KEYS <= concrete
        assert set(CommonMetadataService._abridged_properties) <= ABRIDGED_KEYS


# --------------------------------------------------------------------------- #
# AC10 - no service over an abstract model
# --------------------------------------------------------------------------- #


class TestTheServiceRefusesToStandInForAConcreteModel:
    def test_it_cannot_be_built_without_a_model(self) -> None:
        """AC10. loremaker's `model_cls` is optional and falls back to the
        abstract base, which is how a viewset could carry a default service at
        all."""
        with pytest.raises(TypeError):
            CommonMetadataService()  # type: ignore[call-arg]

    def test_it_refuses_the_abstract_base_itself(self) -> None:
        """AC10. The fallback spelled out by hand. `ImproperlyConfigured` rather
        than `ValueError`: it is Django's own name for this, and the message a
        host sees should point at its own wiring."""
        with pytest.raises(ImproperlyConfigured, match="CommonMetadata"):
            CommonMetadataService(CommonMetadata)

    def test_it_accepts_a_concrete_subclass(self) -> None:
        """The positive half, so "refuses everything" cannot pass the pair."""
        service = CommonMetadataService(Widget)

        assert service.model_cls is Widget

    def test_no_module_in_the_package_casts_the_abstract_base(self) -> None:
        """AC10's last clause. `cast(type[T], CommonMetadata)` is how the
        placeholder was built, and a `cast` is invisible at run time — it changes
        nothing except what the type checker will let past."""
        offenders = []
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            if "cast" not in text or "CommonMetadata" not in text:
                continue
            for node in ast.walk(ast.parse(text)):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                if name == "cast" and "CommonMetadata" in ast.unparse(node):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT).as_posix()}: {ast.unparse(node)}")

        assert offenders == []


class TestTheViewsetCarriesNoDefaultService:
    """AC10's other half. The upstream base sets
    `_base_service = CommonMetadataService()` at class level, so a subclass that
    forgets to bind one is not broken — it is bound to a service over an abstract
    model, and the first request reaches the database asking for a table that was
    never created. `None` plus a named error moves the failure to the wiring.
    """

    def test_the_base_declares_no_service(self) -> None:
        from lore_eden.django.views import CommonMetadataViewSet

        assert CommonMetadataViewSet._base_service is None

    def test_get_service_raises_a_named_error_when_nothing_was_bound(self) -> None:
        from lore_eden.django.views import CommonMetadataViewSet, ServiceNotConfiguredError

        with pytest.raises(ServiceNotConfiguredError, match="_base_service"):
            CommonMetadataViewSet().get_service()

    def test_the_error_is_documented(self) -> None:
        """"Named" is worth little if the name is all there is: the host reading
        this traceback has to find out what to set and to what."""
        from lore_eden.django.views import ServiceNotConfiguredError

        assert (ServiceNotConfiguredError.__doc__ or "").strip()

    def test_a_subclass_that_bound_one_gets_it(self) -> None:
        """The positive half, so "always raises" cannot pass the pair."""
        from django_app.views import WidgetViewSet

        service = WidgetViewSet().get_service()

        assert service.model_cls is Widget
