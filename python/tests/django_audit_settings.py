"""The same project as ``django_settings``, with the audit target configured.

A second module rather than a second call, because the audit columns are decided
when a ``CommonMetadata`` subclass's class body executes: ``settings.configure()``
runs once per process and the models are built once from whatever it said, so
"set" and "unset" cannot both be exercised in one interpreter. The default
module leaves the setting absent — a host with no user model is the case a
library has to work for — and this one is loaded by ``django_audit_probe.py`` in
a fresh interpreter.

The target is a model in the same test app, which is the point of the seam: the
library learns the host's user reference from a setting and knows nothing about
it beyond ``from_user`` and a primary key.
"""

from __future__ import annotations

from django_settings import *  # noqa: F401,F403 - the whole project, then one addition

LORE_EDEN_AUDIT_USER_MODEL = "django_app.AuditUserReference"
