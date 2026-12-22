"""Two CommonMetadata subclasses, a ChangeLogEntry subclass and an audit target.

TWO subclasses in ONE app is the point of the pair, not thoroughness. The audit
fields carry ``related_name="%(app_label)s_%(class)s_created"``; a literal name
there is accepted on the first subclass and reported as ``fields.E304``/
``fields.E305`` on the second, so a single-model app cannot tell a working
interpolation from a broken one.

``AuditUserReference`` is declared here and pointed at by
``LORE_EDEN_AUDIT_USER_MODEL`` only in ``django_audit_settings``. Under the
default settings module the setting is absent, so ``Widget`` and ``Gadget``
carry no audit columns at all — which is the configuration a host with no user
model gets, and the one this app proves works.
"""

from __future__ import annotations

from django.db import models
from lore_eden.django.fields import UUIDPrimaryKeyField
from lore_eden.django.models import ChangeLogEntry, CommonMetadata


class AuditUserReference(models.Model):
    """What a host's user reference looks like from the library's side: a row
    with a primary key and a ``from_user`` classmethod. The library knows
    nothing else about it, which is the whole of the seam."""

    reference_id = models.CharField(max_length=64, unique=True)
    source = models.CharField(max_length=32, default="test")

    @classmethod
    def from_user(cls, user: object) -> AuditUserReference:
        """Resolve (or create) the reference row for ``user``.

        Returning a row rather than looking one up is deliberate: the test needs
        to see that ``save(user=...)`` reached this method, and a method that
        only ever returns an existing row cannot be told apart from one that was
        never called.
        """
        reference_id = str(getattr(user, "pk", None) or user)
        row, _ = cls.objects.get_or_create(reference_id=reference_id)
        return row


class Widget(CommonMetadata):
    """The model the end-to-end viewset is registered over. Integer primary key,
    so the router's ``PkType.INTEGER`` path is the one under test."""

    colour = models.CharField(max_length=32, default="plain")

    class Meta:
        app_label = "django_app"


class Gadget(CommonMetadata):
    """The second subclass. Its UUID primary key also exercises
    ``UUIDPrimaryKeyField``, which no other model here uses."""

    id = UUIDPrimaryKeyField()

    class Meta:
        app_label = "django_app"


class WidgetChange(ChangeLogEntry):
    """A concrete ``ChangeLogEntry``. It declares no ``entity_changed``: the
    abstract base drops the upstream copy's foreign key to an abstract model, and
    ``django.core.checks`` running clean over this app is the proof the drop is
    complete rather than merely compiling."""

    class Meta:
        app_label = "django_app"
