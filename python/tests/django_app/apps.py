from __future__ import annotations

from django.apps import AppConfig


class DjangoAppConfig(AppConfig):
    """Named explicitly, because the app label is interpolated into the audit
    fields' ``related_name`` and a test asserts on the result."""

    name = "django_app"
    label = "django_app"
    default_auto_field = "django.db.models.BigAutoField"
