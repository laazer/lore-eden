"""The field types a ``CommonMetadata`` subclass is built from.

Thin subclasses that fix one decision each, which is the point: a project with
forty models should state "a name is 256 characters" once, and a migration that
serialises ``StrNameField`` records *which decision* was made rather than the
number it came out as.

That same serialisation is the reason these classes are worth moving carefully.
Django's autodetector compares a field by ``deconstruct()``, which includes the
field's import path, so every historical migration naming these classes names
the module they lived in when it was written. Moving them is an ``AlterField``
in every consuming project — which is why this package ships them and the
consuming project's repoint is a change of its own.
"""

from __future__ import annotations

from django.db import models

from lore_eden import ids

#: What a row's version is before anything has versioned it. A default rather
#: than a nullable column: "no version" and "the first version" are the same
#: state, and a nullable column makes every reader handle both spellings.
DEFAULT_VERSION = "0.0.1"

#: Long enough for a sentence, short enough to index. Named so the number is
#: stated once for every model in a project rather than once per declaration.
NAME_MAX_LENGTH = 256
VERSION_MAX_LENGTH = 128


class StrNameField(models.CharField):
    """A human-facing name: required, bounded, no default.

    No default on purpose. A library that defaults a name has named the host's
    row — the code this is extracted from defaults it to a placeholder string,
    and a project whose list view is full of placeholders cannot tell the rows
    nobody named from the rows a client failed to send a name for.
    """

    def __init__(self, *args, **kwargs):
        kwargs["max_length"] = NAME_MAX_LENGTH
        kwargs.setdefault("blank", False)
        kwargs.setdefault("null", False)
        super().__init__(*args, **kwargs)


class StrVersionField(models.CharField):
    """A version string, defaulting to :data:`DEFAULT_VERSION`."""

    def __init__(self, *args, **kwargs):
        kwargs["max_length"] = VERSION_MAX_LENGTH
        kwargs.setdefault("blank", False)
        kwargs.setdefault("null", False)
        kwargs.setdefault("default", DEFAULT_VERSION)
        super().__init__(*args, **kwargs)


class UUIDField(models.UUIDField):
    """A UUID column that generates its own values, time-ordered.

    The default is :func:`lore_eden.ids.uuid8` rather than :func:`uuid.uuid4`
    because a random primary key scatters inserts across the index; the
    time-ordered versions are the reason that module exists. ``editable=False``
    and ``unique=True`` are defaults rather than fixed, so a host that wants a
    non-unique UUID column can still have one.
    """

    def __init__(self, *args, **kwargs):
        if not kwargs.get("default"):
            kwargs["default"] = ids.uuid8
        kwargs.setdefault("editable", False)
        kwargs.setdefault("unique", True)
        super().__init__(*args, **kwargs)


class UUIDPrimaryKeyField(UUIDField):
    """:class:`UUIDField` as the primary key, which is what it is usually for."""

    def __init__(self, *args, **kwargs):
        kwargs["primary_key"] = True
        super().__init__(*args, **kwargs)
