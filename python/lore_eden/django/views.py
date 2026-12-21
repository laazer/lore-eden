"""The DRF viewsets a host mounts, and the service they are bound to.

Two classes: a read-only base with ``get_by_id`` and ``get_page``, and a writer
that adds create, update and delete. They hold no ORM — everything goes through
a :class:`~lore_eden.django.services.CommonMetadataService` the subclass binds —
and they hold no authentication or permission policy, which is the host's.

## A subclass that forgets its service fails at import, not in production

``_base_service`` defaults to ``None``. Upstream it defaults to a service over
the abstract base, which means a viewset that never bound one is not broken in
any visible way: it answers requests, reaches the database, and asks for a table
nobody ever declared. :exc:`ServiceNotConfiguredError` from
:meth:`CommonMetadataViewSet.get_service` names the attribute and the class, so
the error arrives at the wiring that is wrong.

## The list body

``{"items", "total", "page", "size"}`` — the field names
:class:`lore_eden.service.pagination.Page` already uses, because two vocabularies
for the same four numbers is what the pagination reconciliation existed to avoid.
The pydantic model itself is still not returned; see
:mod:`lore_eden.django.services` for why.

## What a create does not do

It does not name the caller's row. Upstream defaults a missing ``name`` to a
placeholder string; a library must not name a host's rows, so a create without
one is a 400 and a host that wants a default sets it on its own model.
"""

from __future__ import annotations

from typing import Any

from rest_framework import status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response

from lore_eden.django.services import (
    DEFAULT_PAGE_SIZE,
    DEFAULT_SORT_DIR,
    DEFAULT_SORT_FIELD,
    CommonMetadataService,
)

#: The query parameters :meth:`CommonMetadataViewSet.get_page` reads. Named here
#: so the 400 a bad value earns can quote the parameter back.
PAGE_PARAM = "page"
PAGE_SIZE_PARAM = "page_size"
ORDER_BY_PARAM = "order_by"
ORDER_DIR_PARAM = "order_dir"
NAME_LIKE_PARAM = "name_like"


class ServiceNotConfiguredError(RuntimeError):
    """A viewset was asked for its service and no subclass ever bound one.

    Raised by :meth:`CommonMetadataViewSet.get_service` when ``_base_service`` is
    still ``None``. The fix is a line in the subclass::

        class WidgetViewSet(CommonMetadataWriterViewSet):
            _base_service = WidgetService()

    It is a distinct exception type rather than an ``AttributeError`` because the
    attribute does exist — it is the binding that is missing — and because this
    is the one mistake a host makes while wiring these views up.
    """


def _detail(message: str, code: int) -> Response:
    """A body shaped the way DRF shapes its own errors, so one client-side reader
    handles both this package's refusals and the framework's."""
    return Response({"detail": message}, status=code)


class CommonMetadataViewSet(viewsets.ViewSet):
    """Read-only access to one :class:`~lore_eden.django.models.CommonMetadata`
    subclass: one row by key, and a page of them."""

    #: Bound by the subclass. ``None`` here on purpose; see the module docstring.
    _base_service: CommonMetadataService | None = None

    def get_service(self) -> CommonMetadataService:
        """The service this viewset reads and writes through.

        Raises:
            ServiceNotConfiguredError: no subclass bound one.
        """
        if self._base_service is None:
            raise ServiceNotConfiguredError(
                f"{type(self).__name__} has no _base_service: set it on the "
                "subclass to a CommonMetadataService over the concrete model "
                "this viewset serves."
            )
        return self._base_service

    def get_by_id(self, request: Request, pk: int | str) -> Response:
        """200 with the serialised row, or 404."""
        found = self.get_service().get_by_id(pk)
        if found is None:
            return _detail(f"no such object: {pk}", status.HTTP_404_NOT_FOUND)
        return Response(found.serialize(), status=status.HTTP_200_OK)

    def get_page(self, request: Request) -> Response:
        """200 with ``{items, total, page, size}``, or 400 for an unreadable parameter.

        ``total`` is the size of the whole collection and ``len(items)`` the size
        of this page — the pair a bare list cannot express, and the reason the
        body is an object. ``size`` is what the caller asked for rather than what
        came back: a short final page reporting a smaller ``size`` tells a client
        its page size changed partway through.
        """
        try:
            page = _positive_int(request.query_params, PAGE_PARAM, 1)
            page_size = _positive_int(request.query_params, PAGE_SIZE_PARAM, DEFAULT_PAGE_SIZE)
        except ValueError as error:
            return _detail(str(error), status.HTTP_400_BAD_REQUEST)

        service = self.get_service()
        name_like = request.query_params.get(NAME_LIKE_PARAM) or None
        rows = service.query_by(
            name_like=name_like,
            page=page,
            page_size=page_size,
            order_by=request.query_params.get(ORDER_BY_PARAM) or DEFAULT_SORT_FIELD,
            order_dir=request.query_params.get(ORDER_DIR_PARAM) or DEFAULT_SORT_DIR,
        )
        return Response(
            {
                "items": [row.serialize() for row in rows],
                "total": service.count_by(name_like=name_like),
                "page": page,
                "size": page_size,
            },
            status=status.HTTP_200_OK,
        )


class CommonMetadataWriterViewSet(CommonMetadataViewSet):
    """:class:`CommonMetadataViewSet` plus create, update and delete."""

    def create_object(self, request: Request) -> Response:
        """201 with the created row, or 400 when the body names nothing.

        ``name`` is required rather than defaulted; see the module docstring.
        """
        body: dict[str, Any] = dict(request.data or {})
        if not body.get("name"):
            return _detail(
                "name is required: this library will not name a row for you",
                status.HTTP_400_BAD_REQUEST,
            )
        created = self.get_service().create_object(**body)
        return Response(created.serialize(), status=status.HTTP_201_CREATED)

    def update_object(self, request: Request, pk: int | str) -> Response:
        """204 when a row changed, 404 when there was none to change.

        400 when the body names no field to write: the service refuses that
        rather than reporting zero rows changed, because zero is how it says
        there is no such row, and a request that asked for nothing is the
        client's mistake rather than a missing row.
        """
        body: dict[str, Any] = dict(request.data or {})
        try:
            changed = self.get_service().update_object(pk, **body)
        except ValueError as error:
            return _detail(str(error), status.HTTP_400_BAD_REQUEST)
        if changed == 0:
            return _detail(f"no such object: {pk}", status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def delete_object(self, request: Request, pk: int | str) -> Response:
        """204 when a row went, 404 when there was none to delete."""
        if self.get_service().delete_object(pk) == 0:
            return _detail(f"no such object: {pk}", status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _positive_int(params, name: str, default: int) -> int:
    """One query parameter as a page number or size.

    A parameter that is absent is the default; one that is present and not a
    positive integer is a :class:`ValueError` naming it, which the caller turns
    into a 400. Coercing an unreadable value to the default would answer a
    request nobody made with a page nobody asked for.
    """
    raw = params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from error
    if value < 1:
        raise ValueError(f"{name} must be 1 or greater, got {value}")
    return value
