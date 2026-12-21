"""What every write through `CommonMetadataService` does to a row's timestamps.

AC11.

`created_at` is `auto_now_add` and `updated_at` is `auto_now`, so both are the
model's to maintain and neither is the caller's to remember. That holds for a
write that goes through an instance's `save()` and *not* for one that goes
through `QuerySet.update()`: `auto_now` is implemented in
`DateTimeField.pre_save`, and a queryset update compiles straight to UPDATE
without ever instantiating a row, so it writes the columns it was handed and
leaves `updated_at` at whatever the last `save()` left there. A row updated
that way reports a modification time from before its own modification, and
every consumer that sorts or syncs on `updated_at` — including this service's
own `DEFAULT_SORT_FIELD`, which is `updated_at` — silently misses the change.

So this file reads both columns before and after each of the service's write
methods, rather than reasoning about which of them happens to call `save()`.

## The methods are enumerated, not listed

`METHOD_BEHAVIOUR` classifies every function `CommonMetadataService` publishes,
and `test_every_method_is_classified` enumerates the class itself and fails
naming anything missing. A write added to the service later is therefore a
failure here until somebody says what it does to the timestamps — which is the
whole point of enumerating rather than writing `["create_object",
"update_object", "delete_object"]` and trusting the next author to come back.

Reads are in the table too. They are not exercised here (`test_django_services`
covers them), but they have to be *classified*, because a table that only knows
about writes cannot tell a new write from a new read.

## Why the baseline is pinned instead of timed

Each in-place case first stamps the row's two columns to a fixed past instant
with a bare queryset update — deliberately using the mechanism under test as
the fixture, because it is the one way to put a known stale value in an
`auto_now` column — and then asserts the write moved `updated_at` past it and
left `created_at` on it exactly. Comparing against a wall-clock reading taken
in the test would make the assertion depend on the clock's resolution being
finer than the gap between two statements; comparing against a date in 2020
does not.
"""

from __future__ import annotations

import datetime as dt
import inspect
import typing
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from django_app.models import Widget
from django_app.services import WidgetService
from lore_eden.django.services import CommonMetadataService

#: The instant each in-place case pins both columns to before writing. A date
#: in the past, so "advanced" and "unchanged" are both unambiguous whatever the
#: suite's clock says.
STALE = dt.datetime(2020, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)

#: What a caller passes when it means to set `updated_at` itself — a migration
#: replaying history, or a sync carrying the source system's modification time.
#: Distinct from `STALE` so "the caller's value won" cannot be confused with
#: "nothing happened".
CALLER_SUPPLIED = dt.datetime(2021, 6, 15, 12, 30, 45, tzinfo=dt.timezone.utc)


@dataclass(frozen=True)
class Behaviour:
    """What one method of the service does, and how to make it do it.

    Attributes:
        kind: `read` (not exercised here), `insert` (makes the row), `in_place`
            (writes a row that survives), `remove` (the row does not survive)
            or `internal` (a helper, or a manager accessor — not a write).
        apply: Called as `apply(service, row)` for `in_place` and `remove`, and
            as `apply(service, None)` for `insert`. Returns whatever the method
            returned.
        apply_with_updated_at: Optional. Called as `apply(service, row, when)`
            and must make the method write `when` into `updated_at`.
    """

    kind: str
    apply: Callable[..., object] | None = None
    apply_with_updated_at: Callable[..., object] | None = None


#: Every function on the service and what it does. Keyed by method name;
#: `test_every_method_is_classified` is what keeps it honest.
METHOD_BEHAVIOUR: dict[str, Behaviour] = {
    # Construction and the manager accessors.
    "__init__": Behaviour(kind="internal"),
    "reader": Behaviour(kind="internal"),
    "writer": Behaviour(kind="internal"),
    # Reads. Covered by test_django_services; classified so that a method
    # arriving later cannot hide among them.
    "get_by_id": Behaviour(kind="read"),
    "get_by_name": Behaviour(kind="read"),
    "count_by": Behaviour(kind="read"),
    "query_by": Behaviour(kind="read"),
    "page_through": Behaviour(kind="read"),
    # Writes.
    "create_object": Behaviour(
        kind="insert",
        apply=lambda service, _row: service.create_object(name="fresh"),
    ),
    "update_object": Behaviour(
        kind="in_place",
        apply=lambda service, row: service.update_object(row.pk, name="renamed"),
        apply_with_updated_at=lambda service, row, when: service.update_object(
            row.pk, name="renamed", updated_at=when
        ),
    ),
    "delete_object": Behaviour(
        kind="remove",
        apply=lambda service, row: service.delete_object(row.pk),
    ),
    # Internals.
    "_conditions": Behaviour(kind="internal"),
    "_filtered": Behaviour(kind="internal"),
}

IN_PLACE = sorted(
    name for name, how in METHOD_BEHAVIOUR.items() if how.kind == "in_place"
)
CARRY_CALLER_TIMESTAMP = sorted(
    name
    for name, how in METHOD_BEHAVIOUR.items()
    if how.apply_with_updated_at is not None
)


def _service_methods() -> set[str]:
    """Every function `CommonMetadataService` publishes, down its whole MRO.

    `inspect.getmembers` walks the MRO rather than one class body, so a write
    introduced on a mixin base later counts as well. `typing.Generic` and
    `object` contribute nothing this file is about and are dropped by owner, not
    by name — a list of their methods would itself go stale.
    """
    uninteresting = {
        name
        for base in (typing.Generic, object)
        for name, member in vars(base).items()
        if inspect.isfunction(member) or inspect.ismethod(member)
    }
    return {
        name
        for name, _member in inspect.getmembers(
            CommonMetadataService, inspect.isfunction
        )
        if name not in uninteresting
    }


def _stale_row() -> Widget:
    """One widget whose two timestamps both read `STALE`.

    The bare `QuerySet.update()` here is the mechanism this file exists to
    refuse in the service — used on purpose, because `auto_now` means no
    `save()` can put a chosen value in `updated_at`, which is exactly the
    property that makes a queryset update wrong for a real write and right for
    this fixture.
    """
    row = Widget.objects.create(name="original")
    Widget.objects.filter(pk=row.pk).update(created_at=STALE, updated_at=STALE)
    row.refresh_from_db()
    assert row.created_at == STALE
    assert row.updated_at == STALE
    return row


# --------------------------------------------------------------------------- #
# The enumeration itself
# --------------------------------------------------------------------------- #


class TestTheTableCoversTheClass:
    def test_every_method_is_classified(self):
        """A method the service grows later fails here until somebody says what
        it does to the timestamps."""
        unclassified = _service_methods() - set(METHOD_BEHAVIOUR)
        assert not unclassified, (
            "CommonMetadataService has methods this file does not classify: "
            f"{sorted(unclassified)}. Add each to METHOD_BEHAVIOUR; if it writes, "
            "give it an `apply` so its effect on created_at/updated_at is asserted."
        )

    def test_the_table_names_nothing_the_class_does_not_have(self):
        """The other direction: a renamed or deleted method leaves a stale entry
        asserting nothing, and a stale entry is how coverage quietly lapses."""
        stale = set(METHOD_BEHAVIOUR) - _service_methods()
        assert not stale, (
            f"METHOD_BEHAVIOUR names methods that no longer exist: {sorted(stale)}"
        )

    def test_update_object_is_a_write_whose_row_survives(self):
        """AC11 names `update_object` specifically. Classifying it any other way
        would make every assertion below vacuous while the file still passed."""
        assert "update_object" in IN_PLACE
        assert "update_object" in CARRY_CALLER_TIMESTAMP

    def test_each_write_kind_has_an_entry(self):
        """A guard against the table being emptied rather than corrected."""
        kinds = {how.kind for how in METHOD_BEHAVIOUR.values()}
        assert {"insert", "in_place", "remove"} <= kinds

    def test_every_write_declares_how_to_invoke_it(self):
        missing = sorted(
            name
            for name, how in METHOD_BEHAVIOUR.items()
            if how.kind in {"insert", "in_place", "remove"} and how.apply is None
        )
        assert not missing, (
            f"write methods with no `apply`, so nothing is asserted: {missing}"
        )


# --------------------------------------------------------------------------- #
# AC11 - what the writes do to the two columns
# --------------------------------------------------------------------------- #


@pytest.mark.django_db
class TestEveryWriteAdvancesUpdatedAt:
    @pytest.mark.parametrize("method_name", IN_PLACE)
    def test_updated_at_advances_and_created_at_does_not(self, method_name: str):
        """The criterion itself, read off the row before and after the call.

        `update_object` cannot be a bare `QuerySet.update()` and pass this: that
        path never runs `auto_now`'s `pre_save`, so `updated_at` comes back on
        `STALE`.
        """
        row = _stale_row()
        METHOD_BEHAVIOUR[method_name].apply(WidgetService(), row)

        row.refresh_from_db()
        assert row.updated_at > STALE, (
            f"{method_name} left updated_at at {row.updated_at!r}: a write that does not "
            "advance it reports a modification time from before its own modification, and "
            "the service sorts on updated_at by default."
        )
        assert row.created_at == STALE, (
            f"{method_name} moved created_at to {row.created_at!r}; a row is created once."
        )

    def test_creating_a_row_stamps_both_columns(self):
        """`insert`'s half of the same question: `auto_now_add` and `auto_now`
        both fire, so neither column is left null or stale."""
        created = METHOD_BEHAVIOUR["create_object"].apply(WidgetService(), None)

        created.refresh_from_db()
        assert created.created_at is not None
        assert created.updated_at is not None
        assert created.created_at > STALE
        assert created.updated_at > STALE

    def test_deleting_a_row_removes_it(self):
        """`remove`'s half: there is no surviving row to carry a timestamp, which
        is why the kind exists rather than being asserted the same way."""
        row = _stale_row()
        removed = METHOD_BEHAVIOUR["delete_object"].apply(WidgetService(), row)

        assert removed == 1
        assert not Widget.objects.filter(pk=row.pk).exists()


@pytest.mark.django_db
class TestACallerCanStillSetUpdatedAtItself:
    @pytest.mark.parametrize("method_name", CARRY_CALLER_TIMESTAMP)
    def test_the_caller_s_value_wins(self, method_name: str):
        """A migration replaying history, or a sync carrying the source's own
        modification time, passes `updated_at` and must get it back.

        This is the constraint that stops "advance `updated_at`" from being
        implemented by overwriting the column unconditionally.
        """
        row = _stale_row()
        METHOD_BEHAVIOUR[method_name].apply_with_updated_at(
            WidgetService(), row, CALLER_SUPPLIED
        )

        row.refresh_from_db()
        assert row.updated_at == CALLER_SUPPLIED, (
            f"{method_name} ignored the caller's updated_at and wrote "
            f"{row.updated_at!r} instead."
        )
        assert row.created_at == STALE


@pytest.mark.django_db
class TestUpdateObjectStillReturnsItsRowCount:
    """The viewset's 404 is `update_object(...) == 0` (views.py's
    `update_object`), so the return value is part of the contract and an
    implementation that switches to `save()` must keep counting."""

    def test_one_for_a_row_that_exists(self):
        row = _stale_row()
        assert WidgetService().update_object(row.pk, name="renamed") == 1

    def test_zero_for_an_id_that_does_not(self):
        existing = _stale_row()
        assert WidgetService().update_object(existing.pk + 1000, name="renamed") == 0

    def test_zero_means_nothing_was_written(self):
        """A count of 0 and a row quietly created would both pass the test above."""
        before = Widget.objects.count()
        assert WidgetService().update_object(9_999_999, name="renamed") == 0
        assert Widget.objects.count() == before
