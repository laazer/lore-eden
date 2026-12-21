"""Django and DRF bases: abstract models, typed fields, services, views, routers.

What a project built on this package declares instead of writing again:

- :mod:`~lore_eden.django.fields` and :mod:`~lore_eden.django.models` — the
  typed field classes and the ``CommonMetadata`` / ``ChangeLogEntry`` abstract
  bases.
- :mod:`~lore_eden.django.audit` — the host-configurable audit foreign key
  target, ``LORE_EDEN_AUDIT_USER_MODEL``.
- :mod:`~lore_eden.django.services` — ``CommonMetadataService``, the query and
  persistence layer over one concrete model.
- :mod:`~lore_eden.django.views`, :mod:`~lore_eden.django.routers` and
  :mod:`~lore_eden.django.security` — the DRF half: viewsets, URL patterns and
  the per-module throttle factory.

## Two extras, and why this file imports neither framework

``lore-eden[django]`` installs Django alone and reaches the first three groups;
``lore-eden[django-api]`` adds DRF and reaches all of them. That split is only
real if importing ``lore_eden.django`` does not pull DRF in — otherwise the
Django-only extra resolves cleanly and then raises ``ImportError`` the first
time anything touches it.

So every name below is bound on first use through PEP 562's ``__getattr__``,
which is the pattern :mod:`lore_eden.mcp` already sets for the same reason:
``from lore_eden.django import CommonMetadataService`` still reads as an
ordinary import, and ``import lore_eden.django`` loads nothing but this
docstring. A test measures that in a fresh interpreter rather than trusting it.

It also means this module imports no framework at all, which is what makes the
Django-only extra the narrowest one that reaches it — and that is the reading of
"covered by exactly one extra" the packaging test applies.
"""

from typing import TYPE_CHECKING

# PEP 562: bound rather than defined, because a package initialiser is for
# re-exporting, not for behaviour. What it does is in `exports`.
from lore_eden.django.exports import (
    load_export as __getattr__,  # noqa: F401 - PEP 562 hook, not an unused import
)

if TYPE_CHECKING:  # pragma: no cover - import-time typing only
    from lore_eden.django.audit import AUDIT_USER_MODEL_SETTING, audit_user_model
    from lore_eden.django.fields import (
        StrNameField,
        StrVersionField,
        UUIDField,
        UUIDPrimaryKeyField,
    )
    from lore_eden.django.models import ChangeLogEntry, CommonMetadata
    from lore_eden.django.routers import CommonMetadataRouter, PkType
    from lore_eden.django.security import api_security_classes
    from lore_eden.django.services import CommonMetadataService
    from lore_eden.django.views import (
        CommonMetadataViewSet,
        CommonMetadataWriterViewSet,
        ServiceNotConfiguredError,
    )

__all__ = [
    "AUDIT_USER_MODEL_SETTING",
    "ChangeLogEntry",
    "CommonMetadata",
    "CommonMetadataRouter",
    "CommonMetadataService",
    "CommonMetadataViewSet",
    "CommonMetadataWriterViewSet",
    "PkType",
    "ServiceNotConfiguredError",
    "StrNameField",
    "StrVersionField",
    "UUIDField",
    "UUIDPrimaryKeyField",
    "api_security_classes",
    "audit_user_model",
]
