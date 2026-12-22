"""Who wrote a row, resolved from a setting rather than named by the library.

The code this package is extracted from names its own identity application as a
hard-coded ``"<app_label>.<model>"`` string in two field declarations, and
resolves the same pair of labels a third time inside ``save()``. That is correct
in one application and unusable in a library: an abstract model shared between
projects cannot name one project's app label, and an installation that does not
have that app gets a field pointing nowhere and a ``makemigrations`` that
refuses. (The label itself is not repeated here — a test asserts that no module
this package ships contains it, because the hazard was a *string* and an
import-graph check would see nothing at all.)

So the target is ``settings.LORE_EDEN_AUDIT_USER_MODEL``, an
``app_label.ModelName`` string, and **absent means no audit columns at all** —
not nullable columns pointing at a placeholder. A host adopting
``lore-eden[django]`` for its metadata base has no reason to own a user
reference model, and that host is the default case rather than the exotic one.

The library's whole knowledge of the configured model is two things: it has a
primary key, and it has a ``from_user`` classmethod that turns the host's user
object into a reference row. Everything else about identity is the host's.
"""

from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

#: The setting, named once. Every error raised here carries it, because
#: ``apps.get_model`` has no idea why anything was asking and a host reading
#: "No installed app with label 'nosuchapp'" is left grepping for the caller.
AUDIT_USER_MODEL_SETTING = "LORE_EDEN_AUDIT_USER_MODEL"


def audit_user_model_label() -> str | None:
    """The configured ``app_label.ModelName``, or ``None`` when unset.

    Read from ``settings`` on every call rather than captured at import: a test
    (and a host's own ``override_settings``) changes it at run time, and a cached
    answer would report the value the process started with.
    """
    # py-org: allow-dynamic - an optional Django setting has no other spelling.
    # `settings` resolves names lazily and raises AttributeError for one the host
    # never declared, and not declaring this one is the ordinary case.
    label = getattr(settings, AUDIT_USER_MODEL_SETTING, None)  # py-org: allow-dynamic
    return label or None


def audit_user_model() -> type[models.Model] | None:
    """The configured user-reference model, or ``None`` when none is configured.

    Raises:
        ImproperlyConfigured: the setting names a model no installed app
            provides, or a value that is not ``app_label.ModelName``. Both are
            the same mistake from the host's side, and ``apps.get_model`` reports
            them as two different exception types — ``LookupError`` and
            ``ValueError`` — neither of which names the setting that was read.
    """
    label = audit_user_model_label()
    if label is None:
        return None
    try:
        return apps.get_model(label)
    except (LookupError, ValueError) as error:
        raise ImproperlyConfigured(
            f"{AUDIT_USER_MODEL_SETTING} is set to {label!r}, which no installed "
            f"app provides as app_label.ModelName: {error}"
        ) from error


def require_audit_user_model() -> type[models.Model]:
    """The configured model, refusing to proceed when there is none.

    This is the ``save(user=...)`` path. Dropping the argument on an
    unconfigured project would be the worse answer: the caller believes it is
    writing an audit trail and gets a row with no author and no complaint.
    """
    model = audit_user_model()
    if model is None:
        raise ImproperlyConfigured(
            f"a user was passed to save(), but {AUDIT_USER_MODEL_SETTING} is not "
            "set, so this model declares no created_by/updated_by columns to "
            f"write it to. Set {AUDIT_USER_MODEL_SETTING} to the "
            "app_label.ModelName of a model with a from_user() classmethod."
        )
    return model


def audit_fields() -> tuple[tuple[str, models.ForeignKey], ...]:
    """The two audit columns for the configured target, or nothing.

    ``related_name`` is interpolated — ``%(app_label)s_%(class)s_created`` —
    rather than literal, which is not a style choice: a literal name is accepted
    on the first ``CommonMetadata`` subclass and reported as ``fields.E304`` and
    ``fields.E305`` on the second, so an installation with one such model cannot
    tell a working name from a broken one.

    ``PROTECT`` rather than ``SET_NULL``: a reference row that rows still cite as
    their author is not a row to delete quietly, and the host that wants it gone
    has to say what should happen to the trail.
    """
    label = audit_user_model_label()
    if label is None:
        return ()
    return (
        (
            "created_by",
            models.ForeignKey(
                label,
                on_delete=models.PROTECT,
                related_name="%(app_label)s_%(class)s_created",
                null=True,
                help_text="Reference to the user who created this record.",
            ),
        ),
        (
            "updated_by",
            models.ForeignKey(
                label,
                on_delete=models.PROTECT,
                related_name="%(app_label)s_%(class)s_updated",
                null=True,
                help_text="Reference to the user who last modified this record.",
            ),
        ),
    )
