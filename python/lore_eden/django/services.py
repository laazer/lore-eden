"""Reading and writing ``CommonMetadata`` rows: one query service, paged from 1.

A thin service over a concrete model — fetch one, filter a page, count, walk the
whole table — so that the view layer holds no ORM and a host's own business
logic has somewhere to sit that is neither a model method nor a view.

## Pages start at 1, and that is a reversal

The code this is extracted from numbers ``query_by(page=...)`` from 0.
:mod:`lore_eden.service.pagination` already settled that question the other way
in this package, on evidence it records in its own docstring, and shipping a
0-based ``page`` one import away from a 1-based ``Page`` would publish two
contradictory conventions from one distribution. So the numbering here is
reconciled with ``service.pagination``: ``page=1`` is the first page, and
``page=0`` is a :class:`ValueError` naming the parameter rather than a value
quietly coerced to the first page — silent coercion is the same off-by-one with
the error taken out, and the caller who passed 0 is wrong about every page after
it too.

**Only the numbering is reconciled.** :meth:`CommonMetadataService.query_by`
still returns a sliced **queryset**, not a ``service.pagination.Page[T]``.
``Page`` is a pydantic model, so returning one would force this layer to
materialise every row of every query it runs, and handing back something the
caller can still narrow, defer or ``select_related`` is most of what a queryset
is for. That is the limit of the reconciliation, written down here so the next
reader does not finish a job that was not started.

## There is no service over an abstract model

``model_cls`` is required and a ``CommonMetadata`` subclass must be concrete.
Upstream it is optional and falls back to the abstract base through a ``cast``,
which exists so the view base can carry a class-level default service — and the
cost is that a viewset which forgets to bind a service is not broken at import,
it is broken at the first request, with an error from the database layer about
a table nobody declared. Refusing at construction puts the error on the line
that got it wrong.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
from typing import Any, Generic, TypeVar

from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.utils import timezone

from lore_eden.django.models import CommonMetadata

#: A module-qualified logger, rather than the per-class
#: ``getLogger(self.__class__.__name__)`` mixin upstream gives every service.
#: A bare class name is a root-level logger name: a host cannot raise or silence
#: this package's logging without naming each class, and two packages with a
#: class of the same name share a logger.
logger = logging.getLogger(__name__)

#: Deliberately larger than ``service.pagination``'s 20: this is the size a
#: server-side walk over its own table uses, not the size an HTTP client is
#: offered.
DEFAULT_PAGE_SIZE = 100
DEFAULT_SORT_FIELD = "updated_at"
DEFAULT_SORT_DIR = "desc"

T = TypeVar("T", bound=CommonMetadata)


class CommonMetadataService(Generic[T]):
    """Query and persistence for one concrete :class:`CommonMetadata` subclass."""

    #: The projection ``abridged=True`` returns: the five columns every subclass
    #: has. A tuple, not a list — one list here is one object shared by every
    #: subclass that does not replace it. The audit pair is **not** in it: those
    #: columns exist only where the host configured a target, so a projection
    #: naming them is a crash for every host that did not, which is the default.
    _abridged_properties: tuple[str, ...] = (
        "id",
        "name",
        "version",
        "created_at",
        "updated_at",
    )

    #: Relations :meth:`get_by_id` prefetches. Empty here and overridden per
    #: service; a tuple for the same reason as above.
    _prefetch_related: tuple[str, ...] = ()

    def __init__(self, model_cls: type[T]) -> None:
        """Bind the service to a concrete model.

        Args:
            model_cls: A concrete :class:`CommonMetadata` subclass.

        Raises:
            ImproperlyConfigured: ``model_cls`` is abstract. ``Django``'s own
                name for a wiring mistake, and the same type
                :mod:`lore_eden.django.audit` raises, so one class of mistake has
                one exception type.
        """
        if model_cls._meta.abstract:
            raise ImproperlyConfigured(
                f"{model_cls.__name__} is abstract, so it has no table to query. "
                "CommonMetadataService needs a concrete CommonMetadata subclass; "
                "pass the model this service is for."
            )
        self.model_cls = model_cls

    # -- reading ---------------------------------------------------------- #

    def reader(self) -> models.Manager:
        """The manager reads go through. Separate from :meth:`writer` so a host
        with a replica can send them somewhere else."""
        return self.model_cls.objects

    def writer(self) -> models.Manager:
        """The manager writes go through."""
        return self.model_cls.objects

    def get_by_id(self, obj_id: int | str) -> T | None:
        """One row by primary key, or ``None``."""
        query = self.reader().filter(pk=obj_id)
        if self._prefetch_related:
            query = query.prefetch_related(*self._prefetch_related)
        return query.first()

    def get_by_name(self, obj_name: str) -> list[T]:
        """Every row whose name contains ``obj_name``, case-insensitively."""
        return list(self._filtered(name__icontains=obj_name))

    def count_by(self, name_like: str | None = None, **filters) -> int:
        """How many rows match — the total a paged response reports."""
        return self._filtered(**self._conditions(name_like, **filters)).count()

    def query_by(
        self,
        name_like: str | None = None,
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
        order_by: str = DEFAULT_SORT_FIELD,
        order_dir: str = DEFAULT_SORT_DIR,
        abridged: bool = False,
        **filters,
    ) -> models.QuerySet:
        """One page of matching rows, ordered, as a sliced queryset.

        Args:
            name_like: Case-insensitive substring of ``name``, or ``None``.
            page: 1-based page number. See the module docstring.
            page_size: Rows per page.
            order_by: Column to sort on.
            order_dir: ``"asc"`` or ``"desc"``.
            abridged: Return ``.values()`` dicts of :attr:`_abridged_properties`
                instead of instances, for a caller that asked not to pay for the
                rest of the row.
            **filters: Further ORM filter keywords.

        Returns:
            A sliced queryset — still lazy, still narrowable.

        Raises:
            ValueError: ``page`` or ``page_size`` is below 1.
        """
        _require_positive("page", page)
        _require_positive("page_size", page_size)

        query = self._filtered(**self._conditions(name_like, **filters))
        if abridged:
            query = query.values(*self._abridged_properties)
        query = query.order_by(f"-{order_by}" if order_dir == "desc" else order_by)

        start = (page - 1) * page_size
        return query[start : start + page_size]

    def page_through(
        self,
        name_like: str | None = None,
        start_page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
        order_by: str = DEFAULT_SORT_FIELD,
        order_dir: str = DEFAULT_SORT_DIR,
        abridged: bool = False,
        **filters,
    ) -> Iterator[T | dict[str, Any]]:
        """Every matching row from ``start_page`` on, one page of queries at a time.

        Each row is yielded exactly once and in order, and no page is fetched
        past the last one that can hold a row: the total is counted first and the
        walk stops when the next offset would reach it. Counting is one extra
        query and the alternative — stopping on a short page — costs an empty
        query on every table whose size is an exact multiple of ``page_size``,
        which for a walk with a fixed page size is not a rare case.

        Raises:
            ValueError: ``start_page`` or ``page_size`` is below 1. Raised when
                this is *called* rather than when it is first iterated, which is
                why the generator is a nested function: a ``ValueError`` from a
                bare generator surfaces at the caller's first ``next()``, in a
                frame that did not pass the bad argument.
        """
        _require_positive("start_page", start_page)
        _require_positive("page_size", page_size)

        def walk() -> Generator[T | dict[str, Any], None, None]:
            total = self.count_by(name_like, **filters)
            page = start_page
            while (page - 1) * page_size < total:
                yield from self.query_by(
                    name_like=name_like,
                    page=page,
                    page_size=page_size,
                    order_by=order_by,
                    order_dir=order_dir,
                    abridged=abridged,
                    **filters,
                )
                page += 1

        return walk()

    # -- writing ---------------------------------------------------------- #

    def create_object(self, **kwargs) -> T:
        """Build and save one row. ``kwargs`` are the model's own field values."""
        created = self.model_cls(**kwargs)
        created.save()
        logger.debug("created %s %s", self.model_cls.__name__, created.pk)
        return created

    def update_object(self, obj_id: int | str, **kwargs) -> int:
        """Update one row by primary key, returning how many rows changed.

        Zero means there was no such row, and nothing else — which is what the
        view layer turns into a 404. ``id`` is dropped from ``kwargs``: a payload
        echoing the key back is ordinary, and repointing a row's primary key is
        not an update.

        ``updated_at`` is stamped here rather than left to the column's
        ``auto_now``. ``auto_now`` lives in ``DateTimeField.pre_save``, and
        ``pre_save`` runs only for a write that instantiates the row; an UPDATE
        compiled from a queryset never does, so the upstream copy of this method
        wrote the caller's fields and left ``updated_at`` reading from before the
        modification it describes — under a service whose own
        ``DEFAULT_SORT_FIELD`` *is* ``updated_at``, so the changed row does not
        even sort as changed. The value written is ``timezone.now()``, which is
        what ``auto_now`` would have written, taken inside this call.

        A caller that names ``updated_at`` itself keeps it: a migration replaying
        history, or a sync carrying the source system's modification time, is
        telling this service something it cannot derive, and overwriting it would
        be the same defect in the other direction.

        Loading the row and calling ``save()`` would stamp the column too, and is
        not what this does. A ``save()`` writes columns the caller never named —
        resetting any the loaded instance has stale — and, on a model whose
        primary key the caller supplies rather than the database, an id matching
        no row is an INSERT rather than the zero the 404 depends on. One UPDATE
        statement has neither failure mode and needs no SELECT before it.

        Raises:
            ValueError: ``kwargs`` names no field to write.
                ``QuerySet.update()`` with no values compiles to no statement and
                reports zero rows changed, which would make ``0`` mean both "no
                such row" and "nothing was asked", and answer 404 for a row
                sitting in the table. Refusing keeps the count the view layer
                reads unambiguous.
        """
        kwargs.pop("id", None)
        if not kwargs:
            raise ValueError(
                f"update_object({obj_id!r}) names no field to write: pass the "
                "fields to change. An update with no fields cannot be reported "
                "as rows changed, because 0 is how this method says there is no "
                "such row."
            )
        kwargs.setdefault("updated_at", timezone.now())
        return self.writer().filter(pk=obj_id).update(**kwargs)

    def delete_object(self, obj_id: int | str) -> int:
        """Delete one row by primary key, returning how many rows went.

        ``QuerySet.delete()`` returns ``(count, per_model_counts)``; the count is
        taken out of it here rather than returned whole, because the upstream
        copy compares that tuple to ``0`` — which is never equal — so its "404
        when nothing was deleted" branch could not be reached and a client
        deleting a row that never existed was told it worked.
        """
        deleted, _ = self.writer().filter(pk=obj_id).delete()
        return deleted

    # -- internals -------------------------------------------------------- #

    def _conditions(self, name_like: str | None = None, **filters) -> dict[str, Any]:
        """``name_like`` folded into ORM filter keywords beside ``filters``."""
        return {"name__icontains": name_like, **filters}

    def _filtered(self, **filters) -> models.QuerySet:
        """``filters`` with the ``None``s dropped, applied to the read manager.

        ``None`` means "the caller did not ask", not "match NULL": every optional
        filter would otherwise have to be assembled by the caller rather than
        passed.
        """
        return self.reader().filter(
            **{name: value for name, value in filters.items() if value is not None}
        )


def _require_positive(name: str, value: int) -> None:
    """Refuse a page number or size below 1, naming the parameter.

    The name is in the message because that is the whole value of refusing: a
    caller who passed 0 believes pages start at 0 and needs to be told which
    argument disagrees, not that something was out of range.
    """
    if value < 1:
        raise ValueError(
            f"{name} must be 1 or greater, got {value}: pages are numbered from 1, "
            "matching lore_eden.service.pagination"
        )
