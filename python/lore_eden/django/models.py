"""The abstract models a project's own models are built on.

:class:`CommonMetadata` is the base nearly every entity in a content-modelling
project wants: an identity, a human name, a version, when it was made, when it
was touched, and — when the host has configured one — who did each. It is the
shape the code this package is extracted from had already converged on across
three applications, which is the argument for shipping it rather than letting a
fourth project rediscover it.

## The audit columns are decided at import, once

A ``CommonMetadata`` subclass's columns are fixed while its class body executes,
and the audit pair exists only when ``LORE_EDEN_AUDIT_USER_MODEL`` names a model
(see :mod:`lore_eden.django.audit` for why the target is a setting at all). So
the pair is contributed to this abstract base immediately after the class is
built, before any subclass can inherit from it, and ``settings`` is read exactly
once per process — which is also why "configured" and "unconfigured" are two
interpreters in the test suite rather than two test cases.

:meth:`CommonMetadata.add_to_class` rather than a conditional class body because
a class body cannot be conditional: names assigned through ``locals()`` in one
are not guaranteed to reach the namespace the metaclass receives, and the two
alternatives — building the class with ``type()`` or inheriting from one of two
abstract mixins — hide the field declarations somewhere a reader of this file
would not look for them.

## What ``ChangeLogEntry`` deliberately does not carry

Upstream it declares ``entity_changed``, a ``ForeignKey`` to ``CommonMetadata``
— which is abstract, so the key cannot resolve. Django reports it as
``fields.E300`` and ``fields.E307``; it survived only because the class holding
it is itself abstract and every concrete subclass in that project overrode it,
meaning the base's version was never once used. It is dropped rather than
ported. :meth:`ChangeLogEntry.as_dict` still reads the attribute, so a host that
declares its own gets it serialised, and a ``django.core.checks`` run over a
concrete subclass is what proves the drop is clean.
"""

from __future__ import annotations

from typing import Any

from django.db import models

from lore_eden.django import audit
from lore_eden.django.fields import (
    StrNameField,
    StrVersionField,
    UUIDPrimaryKeyField,
)

__all__ = ["AUDIT_COLUMNS", "ChangeLogEntry", "CommonMetadata"]

#: The columns :func:`lore_eden.django.audit.audit_fields` contributed in this
#: process: both names, or none at all. Read by :meth:`CommonMetadata.as_dict`,
#: so that a serialised row carries no key the host's project can never fill —
#: a key that is always ``None`` teaches a client to expect a field that does
#: not exist.
AUDIT_COLUMNS: tuple[str, ...] = tuple(name for name, _ in audit.audit_fields())


class CommonMetadata(models.Model):
    """Name, version, timestamps, and optionally who wrote them.

    Abstract. A subclass gets its own table and, unless the host configured an
    audit target, exactly five columns.
    """

    name: str = StrNameField()
    version: str = StrVersionField()
    created_at = models.DateTimeField(null=False, auto_now_add=True)
    updated_at = models.DateTimeField(null=False, auto_now=True)

    class Meta:
        abstract = True

    def as_dict(self) -> dict[str, Any]:
        """The full representation a viewset returns.

        The audit pair is serialised as the reference row's primary key rather
        than as a nested object: this library knows the configured model has a
        key and a ``from_user``, and a host whose reference row carries fields
        worth exposing can override this method, which is cheaper than the
        library guessing at field names it was told nothing about.
        """
        body: dict[str, Any] = {
            "id": self.pk,
            "name": self.name,
            "version": self.version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        for column in AUDIT_COLUMNS:
            # py-org: allow-dynamic - the column names come from the audit table,
            # which is empty or holds both; naming them explicitly here would mean
            # writing each twice behind the same condition.
            body[column] = getattr(self, f"{column}_id")  # py-org: allow-dynamic
        return body

    def as_mixin(self) -> dict[str, Any]:
        """The minimum needed to cite this row from another one."""
        return {"id": self.pk, "name": self.name, "version": self.version}

    def serialize(self) -> dict[str, Any]:
        """Alias for :meth:`as_dict`, which is the name the viewsets call."""
        return self.as_dict()

    def save(self, *args, **kwargs):
        """Save, optionally recording ``user`` as the author.

        Args:
            user: The host's user object, popped from ``kwargs``. Resolved
                through the configured audit model's ``from_user``, which is the
                only thing that knows how to turn a user into a reference row.

        Raises:
            ImproperlyConfigured: ``user`` was given and no audit model is
                configured, so there are no columns to write it to.

        ``_state.adding`` rather than ``not self.pk`` decides whether this is an
        insert. They differ for exactly the models this package encourages: a
        :class:`~lore_eden.django.fields.UUIDPrimaryKeyField` generates its key
        from a default, so a brand-new instance already has a ``pk`` and the
        ``pk``-based test would never set ``created_by`` for it at all.
        """
        user = kwargs.pop("user", None)
        if user is not None:
            reference = audit.require_audit_user_model().from_user(user)
            if self._state.adding:
                self.created_by = reference
            self.updated_by = reference
        super().save(*args, **kwargs)


class ChangeLogEntry(models.Model):
    """One recorded change to something: what changed, from what, to what, by whom.

    Abstract, and intended to be subclassed once per entity that needs a trail,
    with the subclass declaring the foreign key to its own entity. See the module
    docstring for why this base declares none.

    ``created_by`` is a ``BigIntegerField`` holding a user id rather than a
    foreign key to the audit model that :class:`CommonMetadata` uses. That is the
    upstream type and it is deliberately unchanged here: making the two agree is
    a column type change in a live database, which belongs with the migration
    that performs it rather than with the extraction.
    """

    id = UUIDPrimaryKeyField()
    change_title = StrNameField()
    change_description = models.TextField(null=True)
    new_version = StrVersionField()
    old_version = StrVersionField(null=True)
    change_diff = models.JSONField(null=True)
    created_at = models.DateTimeField(null=False, auto_now_add=True)
    created_by = models.BigIntegerField(null=False)

    class Meta:
        abstract = True

    def as_dict(self) -> dict[str, Any]:
        """The entry as a body.

        ``entity_changed`` is read with a default because this base does not
        declare it: a host that declares its own gets it serialised, and one
        that does not gets ``None`` rather than an ``AttributeError``.
        """
        # py-org: allow-dynamic - the attribute may not exist, which is the whole
        # point: this base declares no `entity_changed` and a host may.
        changed = getattr(self, "entity_changed", None)  # py-org: allow-dynamic
        return {
            "id": str(self.id),
            "entity_changed": changed.as_dict() if changed is not None else None,
            "change_title": self.change_title,
            "change_description": self.change_description,
            "new_version": self.new_version,
            "old_version": self.old_version,
            "change_diff": self.change_diff,
            "created_at": self.created_at,
            "created_by": self.created_by,
        }

    def serialize(self) -> dict[str, Any]:
        """Alias for :meth:`as_dict`."""
        return self.as_dict()


# Contributed after the class is built rather than declared inside it; see the
# module docstring. This runs at import, so every subclass defined afterwards —
# which is every subclass, since a subclass has to import this module — inherits
# whichever answer the host's settings gave.
for _column, _field in audit.audit_fields():
    CommonMetadata.add_to_class(_column, _field)
