"""The Django settings every Django-flavoured test in this suite runs under.

One module, declared once in ``pyproject.toml`` as ``DJANGO_SETTINGS_MODULE``,
rather than the imperative ``configure_django()`` this file replaces.
``settings.configure()`` is one-shot per process and the old helper returned
early when settings were already configured, so the first caller in a run
decided the settings for every other — a second project's ``ROOT_URLCONF``
would have been silently ignored rather than refused.

Three entries are load-bearing and easy to mistake for boilerplate:

- ``CsrfViewMiddleware`` is in the default ``MIDDLEWARE`` of every
  ``startproject``, and without the MCP view's ``csrf_exempt`` it rejects every
  POST with 403 before the handler runs. A suite that omitted it would pass
  while real hosts got 403s.
- ``LORE_EDEN_AUDIT_USER_MODEL`` is **deliberately absent**. A library must be
  usable by a host that has no user model at all, so the unconfigured case is
  the one the shared app exercises; the configured case needs the audit columns
  to exist at class-definition time, which no second call in this process can
  arrange, and runs in a fresh interpreter in
  ``test_django_audit_user_model.py``.
- ``LocMemCache`` is per process. DRF's throttles count in the cache, so the
  counters here are this process's own — which is what the throttle tests
  assert about rather than around.
"""

from __future__ import annotations

SECRET_KEY = "lore-eden-conformance-tests"
DEBUG = False
ALLOWED_HOSTS = ["testserver"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "django_app",
]

MIDDLEWARE = ["django.middleware.csrf.CsrfViewMiddleware"]

ROOT_URLCONF = "django_urlconf"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "lore-eden-tests",
    }
}

USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
