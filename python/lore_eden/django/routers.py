"""URL patterns for the metadata viewsets, built per router instance.

A host builds one of these in its ``urls.py``, registers an object space per
resource, and splices ``router.url_patterns`` into ``urlpatterns``. Each object
space becomes two routes — a collection and an item — named
``<app_name>-<space>-space`` and ``<app_name>-<space>-item``, which is what a
template or a redirect reverses.

## Every router keeps its own routes

Upstream, ``routes`` and ``_url_patterns`` are **class** attributes extended in
place. One list, shared by every instance in the process and by every subclass:
a second host application registering its own object spaces appends them to the
first one's URLs, and the first one serves them. Here both are built in
``__init__`` and exposed as tuples, so a caller cannot reach in and extend them
either.

## ``app_name`` is required

Upstream carries ``app_name = 'loremaker'`` as a class attribute — its own
project's name, as the default for every consumer. A library cannot ship a
default that names one host's URL namespace, for the same reason the writer
viewset no longer defaults a row's ``name``, so there is no default and
``CommonMetadataRouter()`` is a ``TypeError``.

## A handler the viewset does not have registers nothing

The method mappings are filtered against the viewset before a route is built. A
mapping that comes out empty is refused by name: upstream's single-function
entry point delegates to its multi-function sibling, which logs a warning and
returns — so the ``ValueError`` written for exactly this case is unreachable and
a typo in a handler name becomes a route that 404s in production. Refusing is
the loud half of that choice, and registering nothing is the other: either way no
route is bound to a method that does not exist.
"""

from __future__ import annotations

from enum import Enum

from django.urls import re_path
from rest_framework.routers import Route

#: The handlers a collection route dispatches to, by HTTP method.
_DEFAULT_SPACE_MAPPINGS = (("get", "get_page"), ("post", "create_object"))

#: And an item route's.
_DEFAULT_OBJECT_MAPPINGS = (
    ("get", "get_by_id"),
    ("put", "update_object"),
    ("delete", "delete_object"),
)


class PkType(Enum):
    """How a primary key is spelled in a URL.

    The pattern is part of the route rather than a catch-all, so that
    ``/widgets/abc`` against an integer-keyed resource is a 404 from the URL
    resolver instead of a database error about an invalid literal.
    """

    INTEGER = "integer"
    STRING = "string"
    UUID = "uuid"


#: The capture each :class:`PkType` becomes. A mapping rather than a chain of
#: comparisons so that a new member is a missing key — a ``KeyError`` naming the
#: member — rather than a silent fall through to the last branch.
_PK_PATTERNS = {
    PkType.INTEGER: r"(?P<pk>\d+)",
    PkType.STRING: r"(?P<pk>[^/]+)",
    PkType.UUID: r"(?P<pk>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
}


def _usable_mappings(viewset, mappings) -> dict[str, str]:
    """``mappings`` narrowed to the handlers ``viewset`` actually defines."""
    return {
        method: handler
        for method, handler in mappings
        if hasattr(viewset, handler)
    }


class CommonMetadataRouter:
    """Routes for one application's metadata resources.

    Args:
        app_name: The URL namespace and path prefix for everything registered
            here. Required; see the module docstring.
    """

    def __init__(self, app_name: str) -> None:
        self.app_name = app_name
        # Per instance, which is the whole point of this class existing rather
        # than the upstream one being copied.
        self._routes: list[Route] = []
        self._patterns: list = []

    @property
    def routes(self) -> tuple[Route, ...]:
        """What has been registered, as DRF ``Route`` records.

        A tuple, not the list behind it: handing out the list would let a caller
        extend this router's routes from somewhere that is not a registration.
        """
        return tuple(self._routes)

    @property
    def url_patterns(self) -> tuple:
        """What to splice into a project's ``urlpatterns``."""
        return tuple(self._patterns)

    @staticmethod
    def pk_capture_pattern(pk_type: PkType) -> str:
        """The regular-expression capture a :class:`PkType` becomes in a URL.

        Named for what it returns rather than for its argument: this is a regex
        fragment, not a member of any vocabulary, and the upstream
        ``pk_path_str_by_type`` reads as though it returned one.

        Raises:
            ValueError: ``pk_type`` is not a :class:`PkType`.
        """
        try:
            return _PK_PATTERNS[pk_type]
        except KeyError as error:
            raise ValueError(f"not a primary key type: {pk_type!r}") from error

    def register_object_space(
        self,
        object_space: str,
        viewset,
        pk_type: PkType = PkType.INTEGER,
        space_mapping_extensions: dict[str, str] | None = None,
        object_mapping_extensions: dict[str, str] | None = None,
    ) -> None:
        """Register a resource: a collection route and an item route.

        Args:
            object_space: The path segment, e.g. ``"widgets"``.
            viewset: The viewset class the routes dispatch to.
            pk_type: How the item route captures a primary key.
            space_mapping_extensions: Extra method→handler pairs for the
                collection route.
            object_mapping_extensions: Extra pairs for the item route.

        The extension arguments default to ``None`` rather than to ``{}``: a
        mutable default is one object shared by every call that omits the
        argument, which is the same defect as the class-level route lists this
        class was rewritten to remove.
        """
        space_mapping = _usable_mappings(
            viewset, (*_DEFAULT_SPACE_MAPPINGS, *(space_mapping_extensions or {}).items())
        )
        object_mapping = _usable_mappings(
            viewset, (*_DEFAULT_OBJECT_MAPPINGS, *(object_mapping_extensions or {}).items())
        )

        prefix = self._formatted_path(object_space)
        pk_path = self.pk_capture_pattern(pk_type)

        if space_mapping:
            self._add(
                rf"^{prefix}?$",
                space_mapping,
                f"{self.app_name}-{object_space}-space",
                viewset,
                detail=False,
            )
        if object_mapping:
            self._add(
                rf"^{prefix}{pk_path}(/)?$",
                object_mapping,
                f"{self.app_name}-{object_space}-item",
                viewset,
                detail=True,
            )

    def register_functions_to_object_space(
        self,
        object_space: str,
        object_subspace: str,
        viewset,
        mapped_functions: dict[str, str],
        pk_type: PkType = PkType.INTEGER,
    ) -> None:
        """Register one sub-resource of an item: ``<space>/<pk>/<subspace>/``.

        One route, however many methods it maps — a sub-space is a single path,
        not an object space of its own, so routing it through
        :meth:`register_object_space` would mount a second pattern nothing
        dispatches to.

        Raises:
            ValueError: none of ``mapped_functions`` names a handler ``viewset``
                has, or only some of them do. Partial is refused as well as
                empty: a mapping that silently lost its ``delete`` is a route
                that answers some verbs and 405s the rest, and the host finds out
                from a client.
        """
        mapping = _usable_mappings(viewset, tuple(mapped_functions.items()))
        if len(mapping) != len(mapped_functions):
            missing = sorted(set(mapped_functions.values()) - set(mapping.values()))
            raise ValueError(
                f"{viewset.__name__} has no handler named "
                f"{', '.join(missing)}; nothing was registered for "
                f"{object_space}/{object_subspace}"
            )

        prefix = self._formatted_path(object_space)
        pk_path = self.pk_capture_pattern(pk_type)
        self._add(
            rf"^{prefix}{pk_path}/{object_subspace}/?$",
            mapping,
            f"{self.app_name}-{object_space}-{object_subspace}-multi",
            viewset,
            detail=True,
        )

    def register_function_to_object_space(
        self,
        object_space: str,
        object_subspace: str,
        viewset,
        rest_method: str,
        mapped_function_name: str,
        pk_type: PkType = PkType.INTEGER,
    ) -> None:
        """One method on one sub-resource. Delegates to the plural form."""
        self.register_functions_to_object_space(
            object_space,
            object_subspace,
            viewset,
            {rest_method: mapped_function_name},
            pk_type=pk_type,
        )

    def _add(self, url: str, mapping: dict[str, str], name: str, viewset, *, detail: bool) -> None:
        """Record one route and the pattern that serves it, on this instance."""
        self._routes.append(
            Route(url=url, mapping=mapping, name=name, detail=detail, initkwargs={})
        )
        self._patterns.append(re_path(url, viewset.as_view(mapping), name=name))

    def _formatted_path(self, object_space: str) -> str:
        return f"{self.app_name}/{object_space}/"
