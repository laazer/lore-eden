"""Rate limits for a module's views, as two throttle classes a host composes.

``api_security_classes`` returns an anonymous throttle and a per-user throttle
for one module, scoped and configured from the host's own settings. A host puts
them on its views::

    class WidgetView(APIView):
        throttle_classes = list(api_security_classes(...))

Composed rather than inherited from a base view, because the pattern this
replaces also pins ``authentication_classes`` and ``permission_classes`` in one
of its three copies — and authentication and permission are a host's policy. A
factory that returned them would make every host adopt one application's
posture along with its rate limits.

## The claim this module does not repeat

Two of the three copies this is extracted from say in their docstrings that they
rate-limit "per IP and per user to all views". They do not.
``AnonRateThrottle.get_cache_key`` returns ``None`` for a request DRF considers
**authenticated**, and a ``None`` key means the throttle counts nothing — so
authenticated traffic is limited per user only, and the per-IP allowance applies
to anonymous traffic alone. A host that sized its per-IP limit for its real load
sized it for a load that never arrives.

## Where the counter lives

DRF throttles count in Django's cache. Under the default ``LocMemCache`` that
cache is **per process**, so a four-worker deployment grants four times the rate
it configured and a rolling restart forgets every count. A host that means the
configured number has to point ``CACHES["default"]`` at something shared.

## Why ``get_rate`` is overridden rather than configured

``SimpleRateThrottle.__init__`` calls ``get_rate()``, whose default
implementation looks the scope up in ``DEFAULT_THROTTLE_RATES`` and raises
``ImproperlyConfigured`` when it is absent. So a factory that passed a default
rate and left ``get_rate`` alone would return classes that cannot be
*instantiated* in a project which never filled in that table — which is every
project that thought passing the default was enough. The override reads the
host's setting, falls back to the declared default, and never touches the rates
table at all.
"""

from __future__ import annotations

from django.conf import settings
from rest_framework import throttling


def api_security_classes(
    scope_prefix: str,
    ip_setting: str,
    user_setting: str,
    ip_default: str,
    user_default: str,
) -> tuple[type[throttling.SimpleRateThrottle], type[throttling.SimpleRateThrottle]]:
    """Build one module's throttle pair.

    Args:
        scope_prefix: Names this module's buckets — ``<prefix>_anon`` and
            ``<prefix>_user``. A parameter rather than a constant because two
            modules sharing a scope share a bucket: in the code this is
            extracted from, one module copied another's scope names *and* its
            settings keys, so the two modules' callers counted against one
            allowance and each saw half the traffic it had configured for.
        ip_setting: Settings name a host sets to override the anonymous rate.
        user_setting: Settings name for the per-user rate.
        ip_default: The anonymous rate when ``ip_setting`` is absent, in DRF's
            ``"<count>/<period>"`` spelling.
        user_default: The per-user rate when ``user_setting`` is absent.

    Returns:
        ``(anonymous, per_user)`` — two fresh classes. Fresh on every call, so
        two modules asking for the same prefix still get classes they can
        subclass independently; the bucket they share is the scope name, which is
        what the prefix is for.
    """

    class _ScopedAnonThrottle(throttling.AnonRateThrottle):
        """Anonymous callers, by IP. Counts nothing for authenticated requests;
        see the module docstring."""

        scope = f"{scope_prefix}_anon"

        def get_rate(self) -> str:
            # py-org: allow-dynamic - the settings name is the caller's argument,
            # so this is a lookup by name by construction; as in `audit.py`.
            return getattr(settings, ip_setting, None) or ip_default  # py-org: allow-dynamic

    class _ScopedUserThrottle(throttling.UserRateThrottle):
        """Authenticated callers, by user id."""

        scope = f"{scope_prefix}_user"

        def get_rate(self) -> str:
            return getattr(settings, user_setting, None) or user_default  # py-org: allow-dynamic

    return (_ScopedAnonThrottle, _ScopedUserThrottle)
