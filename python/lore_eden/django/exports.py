"""Which submodule defines which exported name, and importing it only when asked.

:func:`load_export` is bound as ``__getattr__`` in :mod:`lore_eden.django`
(PEP 562), so ``from lore_eden.django import CommonMetadataService`` reads as an
ordinary import while ``import lore_eden.django`` loads no web framework at all.
That matters because the package ships behind two extras: ``lore-eden[django]``
installs Django alone, and an eager re-export of the DRF-bound half would make
that extra resolve cleanly and then raise ``ImportError`` the first time
anything touched it.

It lives here rather than in ``__init__.py`` for the same reason
:mod:`lore_eden.mcp.transports` does: behaviour in a package initialiser is the
thing the organization gate exists to stop, and this is the shape that package
already set.

The dispatch is written as explicit branches rather than as a name-to-module
table resolved with ``getattr``. The table is shorter and says less: these
branches are what lets a reader — and a type checker — see every lazy name and
which import each one pays for.
"""

from __future__ import annotations

from typing import Any


def load_export(name: str) -> Any:  # noqa: C901 - one branch per lazy name, by design
    """Return one exported name, importing the module that defines it."""
    if name == "AUDIT_USER_MODEL_SETTING":
        from lore_eden.django.audit import AUDIT_USER_MODEL_SETTING

        return AUDIT_USER_MODEL_SETTING
    if name == "audit_user_model":
        from lore_eden.django.audit import audit_user_model

        return audit_user_model
    if name == "StrNameField":
        from lore_eden.django.fields import StrNameField

        return StrNameField
    if name == "StrVersionField":
        from lore_eden.django.fields import StrVersionField

        return StrVersionField
    if name == "UUIDField":
        from lore_eden.django.fields import UUIDField

        return UUIDField
    if name == "UUIDPrimaryKeyField":
        from lore_eden.django.fields import UUIDPrimaryKeyField

        return UUIDPrimaryKeyField
    if name == "CommonMetadata":
        from lore_eden.django.models import CommonMetadata

        return CommonMetadata
    if name == "ChangeLogEntry":
        from lore_eden.django.models import ChangeLogEntry

        return ChangeLogEntry
    if name == "CommonMetadataService":
        from lore_eden.django.services import CommonMetadataService

        return CommonMetadataService
    if name == "CommonMetadataViewSet":
        from lore_eden.django.views import CommonMetadataViewSet

        return CommonMetadataViewSet
    if name == "CommonMetadataWriterViewSet":
        from lore_eden.django.views import CommonMetadataWriterViewSet

        return CommonMetadataWriterViewSet
    if name == "ServiceNotConfiguredError":
        from lore_eden.django.views import ServiceNotConfiguredError

        return ServiceNotConfiguredError
    if name == "CommonMetadataRouter":
        from lore_eden.django.routers import CommonMetadataRouter

        return CommonMetadataRouter
    if name == "PkType":
        from lore_eden.django.routers import PkType

        return PkType
    if name == "api_security_classes":
        from lore_eden.django.security import api_security_classes

        return api_security_classes
    raise AttributeError(f"module 'lore_eden.django' has no attribute {name!r}")
