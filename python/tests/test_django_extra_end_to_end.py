"""The extra, driven as a host would drive it.

AC1. Everything else in this suite measures one piece. This file is the only
place where the pieces are assembled the way the package claims they assemble:
an app declaring two abstract-base subclasses and a change-log subclass, a
service over one of them, a writer viewset bound to that service, and a router
instance mounted in the project's URLconf — then six HTTP exchanges through
Django's own test client.

Two of those exchanges are worth saying out loud.

`django.core.checks` running clean over the app is an assertion about the
*models*, not about the views: a foreign key to an abstract model is reported as
`fields.E300` and `fields.E307`, and an audit field carrying a literal
`related_name` instead of the interpolated one is `fields.E304`/`E305` on the
*second* subclass only. Both are errors a single-model app, or an app nobody
ran checks over, carries silently.

And the 404. A writer viewset whose update and delete return 204 whatever the
primary key was is indistinguishable from a working one until a client deletes a
row that was never there and is told it worked.
"""

from __future__ import annotations

import pytest
from django.core import checks
from django.urls import resolve
from django_app.models import Gadget, Widget, WidgetChange

SPACE = "/django_app/widgets/"

pytestmark = pytest.mark.django_db


def _item(pk: object) -> str:
    return f"{SPACE}{pk}"


@pytest.fixture(autouse=True)
def _attach_client(request, client):
    """pytest-django's test client, reachable as `self.client`.

    The classes here group exchanges rather than share state, so the fixture is
    attached rather than inherited from a base class — a base class would be a
    second place to look for what a test is driving.
    """
    if request.instance is not None:
        request.instance.client = client


class TestTheAppItselfIsWellFormed:
    def test_django_reports_no_errors_for_it(self) -> None:
        """AC1. The whole registry, filtered to errors. Warnings are a host's
        business — `django.core.checks` emits several about defaults a library
        does not get to choose — but an ERROR is a model Django will not build."""
        errors = [
            issue
            for issue in checks.run_checks()
            if issue.level >= checks.ERROR
        ]

        assert errors == [], "\n".join(str(issue) for issue in errors)

    def test_two_subclasses_of_the_abstract_base_live_in_one_app(self) -> None:
        """AC1. The pair is the proof. An interpolated `related_name` and a
        literal one are indistinguishable on the first subclass."""
        assert Widget._meta.app_label == Gadget._meta.app_label == "django_app"
        assert Widget._meta.abstract is False
        assert Gadget._meta.abstract is False

    def test_the_change_log_subclass_is_concrete_and_carries_no_entity_key(self) -> None:
        """AC1. The dropped foreign key, checked where it was dropped. It was a
        key to an abstract model that every concrete subclass already
        overrode — so nothing ever used the base's version of it."""
        fields = {field.name for field in WidgetChange._meta.get_fields()}

        assert "entity_changed" not in fields
        assert {"change_title", "new_version", "change_diff", "created_at"} <= fields

    def test_the_change_log_entry_serialises_without_the_dropped_key(self) -> None:
        """`as_dict()` reads it through `getattr(..., None)`, so a host that
        *does* declare its own `entity_changed` still gets it and one that does
        not gets `None` rather than an `AttributeError`."""
        entry = WidgetChange.objects.create(
            change_title="first", new_version="0.0.2", created_by=1
        )

        body = entry.as_dict()

        assert body["change_title"] == "first"
        assert body["new_version"] == "0.0.2"
        assert body.get("entity_changed") is None


class TestTheRouterMountedTheViewset:
    def test_the_collection_and_item_routes_both_resolve(self) -> None:
        """Resolved rather than merely requested, so the route *names* the router
        builds are part of the contract — a host reverses them in templates and
        redirects, and a renamed route breaks that silently."""
        assert resolve(SPACE).url_name == "django_app-widgets-space"
        assert resolve(_item(7)).url_name == "django_app-widgets-item"
        assert resolve(_item(7)).kwargs == {"pk": "7"}

    def test_the_collection_route_does_not_swallow_the_item_route(self) -> None:
        """The two patterns differ only in a trailing capture, and the
        collection's trailing slash is optional — so an order or a regex that
        let the first match an item path would answer every detail request with
        the list."""
        assert resolve(SPACE).func is not resolve(_item(7)).func


class TestTheSixExchanges:
    def test_the_list_page_answers_with_a_page_rather_than_a_list(self) -> None:
        """AC1. `items`, `total`, `page`, `size` — the field names
        `lore_eden.service.pagination.Page` uses, because a second vocabulary for
        the same four numbers is the thing the reconciliation existed to avoid.
        `total` is the collection's size and `len(items)` is the page's, which is
        the pair a bare list cannot express."""
        Widget.objects.bulk_create(
            [Widget(name=f"w{index:03d}", version="0.0.1") for index in range(3)]
        )

        response = self.client.get(SPACE, {"page": 1, "page_size": 2, "order_by": "name", "order_dir": "asc"})

        assert response.status_code == 200
        body = response.json()
        assert [row["name"] for row in body["items"]] == ["w000", "w001"]
        assert body["total"] == 3
        assert body["page"] == 1
        assert body["size"] == 2

    def test_an_item_fetch_returns_the_serialised_row(self) -> None:
        widget = Widget.objects.create(name="solo", version="1.2.3")

        response = self.client.get(_item(widget.pk))

        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "solo"
        assert body["version"] == "1.2.3"
        assert body["id"] == widget.pk

    def test_a_create_stores_the_row_and_returns_it(self) -> None:
        response = self.client.post(
            SPACE, data={"name": "made", "version": "0.1.0"}, content_type="application/json"
        )

        assert response.status_code == 201
        assert response.json()["name"] == "made"
        assert Widget.objects.filter(name="made").count() == 1

    def test_a_create_without_a_name_is_refused_rather_than_named_for_the_caller(self) -> None:
        """Out of scope, and the criterion it would otherwise quietly break: the
        upstream copy defaults a missing name to a placeholder string. A library
        must not name a host's rows, and a host that wants a default sets one on
        its own model."""
        response = self.client.post(SPACE, data={"version": "0.1.0"}, content_type="application/json")

        assert response.status_code == 400
        assert Widget.objects.count() == 0

    def test_an_update_changes_the_row(self) -> None:
        widget = Widget.objects.create(name="before", version="0.1.0")

        response = self.client.put(
            _item(widget.pk), data={"name": "after"}, content_type="application/json"
        )

        assert response.status_code == 204
        widget.refresh_from_db()
        assert widget.name == "after"

    def test_a_delete_removes_the_row(self) -> None:
        widget = Widget.objects.create(name="doomed", version="0.1.0")

        response = self.client.delete(_item(widget.pk))

        assert response.status_code == 204
        assert Widget.objects.filter(pk=widget.pk).count() == 0


class TestAMissingIdIsAMissingId:
    """AC1's last exchange, for each verb that takes one. A 204 from a delete
    that deleted nothing is the failure this catches, and it is silent."""

    MISSING = 987654321

    def test_fetching_one_is_a_404(self) -> None:
        response = self.client.get(_item(self.MISSING))

        assert response.status_code == 404

    def test_updating_one_is_a_404(self) -> None:
        response = self.client.put(
            _item(self.MISSING), data={"name": "x"}, content_type="application/json"
        )

        assert response.status_code == 404

    def test_deleting_one_is_a_404(self) -> None:
        response = self.client.delete(_item(self.MISSING))

        assert response.status_code == 404
