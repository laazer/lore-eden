"""The smallest settings a Django module can be imported under, and no DRF.

The import-graph probe needs *some* settings module — `lore_eden.django.models`
reads `LORE_EDEN_AUDIT_USER_MODEL` while its class bodies execute, and any
access to `django.conf.settings` without one raises `ImproperlyConfigured`
before the measurement can be taken.

It must not be ``django_settings``. That module lists ``rest_framework`` in
INSTALLED_APPS, which is a second way for DRF to arrive — one that says nothing
about what `lore_eden.django.models` imports, and that would make the probe's
central assertion unfalsifiable in the other direction. So: no installed apps,
no audit target, nothing. A test asserts this file names no framework.
"""

from __future__ import annotations

SECRET_KEY = "lore-eden-import-probe"
INSTALLED_APPS: list[str] = []
DATABASES: dict[str, dict] = {}
USE_TZ = True
