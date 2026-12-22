"""The throttle factory, and the claim it is not allowed to repeat.

AC8. loremaker's security mixin is three near-identical copies — Stratos,
Terminus and Atlas — and two of them say in their docstrings that they rate-limit
"per IP and per user to all views". They do not. DRF's `AnonRateThrottle`
returns `None` from `get_cache_key` for an authenticated request, so the per-IP
throttle counts nothing an authenticated caller does: authenticated traffic is
per-user only, and a host reading that docstring sizes its per-IP allowance for
a load that never reaches it.

So the factory ships with the correction, and this file proves the correction
rather than the docstring: two rates that disagree, an authenticated caller that
the tight per-IP allowance would have refused, and an anonymous caller that it
does refuse.

The other thing the factory must not do is read `THROTTLE_RATES`. DRF's
`SimpleRateThrottle.__init__` calls `get_rate()`, whose default implementation
looks the scope up in `api_settings.DEFAULT_THROTTLE_RATES` and raises
`ImproperlyConfigured` when it is missing — so a factory that leaves `get_rate`
alone produces classes that cannot be *instantiated* in a project which has not
configured the rates table, which is every project that thought passing a
default to the factory was enough.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import override_settings
from lore_eden.django import security as security_module
from lore_eden.django.security import api_security_classes
from rest_framework import throttling
from rest_framework.settings import api_settings
from rest_framework.test import APIRequestFactory, force_authenticate

#: The settings names this file uses. Absent from `django_settings` on purpose:
#: "the setting is not there" is half of what `get_rate()` has to handle.
IP_SETTING = "PROBE_RATELIMIT_IP"
USER_SETTING = "PROBE_RATELIMIT_USER"


@pytest.fixture(autouse=True)
def _a_clean_counter():
    """Throttle counts live in the cache, and `LocMemCache` is per process —
    so without this every test here inherits the previous one's history and the
    order they run in decides the result."""
    cache.clear()
    yield
    cache.clear()


def _classes(*, ip_default: str = "2/min", user_default: str = "10/min"):
    return api_security_classes(
        scope_prefix="probe",
        ip_setting=IP_SETTING,
        user_setting=USER_SETTING,
        ip_default=ip_default,
        user_default=user_default,
    )


class TestTheFactoryReturnsTheTwoThrottles:
    def test_it_returns_an_anon_throttle_and_a_user_throttle(self) -> None:
        anon, user = _classes()

        assert issubclass(anon, throttling.AnonRateThrottle)
        assert issubclass(user, throttling.UserRateThrottle)

    def test_the_scopes_are_derived_from_the_prefix(self) -> None:
        """Two modules sharing a scope name share a bucket. Terminus copied
        Stratos's scope names *and* its settings keys verbatim, so the two
        modules' callers counted against one another — which is why the prefix
        is a parameter rather than a constant."""
        anon, user = _classes()

        assert anon.scope == "probe_anon"
        assert user.scope == "probe_user"
        assert anon.scope != user.scope


class TestGetRateAnswersWithoutTheRatesTable:
    def test_the_declared_default_is_what_an_absent_setting_returns(self) -> None:
        """AC8. The first half of `get_rate()`: no setting, so the default the
        caller passed to the factory."""
        anon, user = _classes(ip_default="5/min", user_default="7/min")

        assert anon().get_rate() == "5/min"
        assert user().get_rate() == "7/min"

    def test_a_present_setting_overrides_the_default(self) -> None:
        """AC8. The second half, and the reason the setting names are
        parameters: a host tunes the rate without subclassing anything."""
        anon, user = _classes(ip_default="5/min", user_default="7/min")

        with override_settings(**{IP_SETTING: "11/min", USER_SETTING: "13/min"}):
            assert anon().get_rate() == "11/min"
            assert user().get_rate() == "13/min"

    def test_the_rates_table_is_not_where_the_rate_comes_from(self) -> None:
        """AC8. `never via THROTTLE_RATES`. The scopes are absent from the
        table, and the classes still instantiate — which the inherited
        `get_rate` cannot do, because it raises `ImproperlyConfigured` on a
        scope the table does not list."""
        anon, user = _classes()

        assert anon.scope not in api_settings.DEFAULT_THROTTLE_RATES
        assert user.scope not in api_settings.DEFAULT_THROTTLE_RATES
        assert anon().rate == "2/min"
        assert user().rate == "10/min"

    def test_the_inherited_implementation_would_have_refused(self) -> None:
        """The control. "The classes instantiate" is only evidence that
        `get_rate` was overridden if not overriding it would have failed —
        otherwise the assertion above passes on a DRF that defaults quietly."""
        from django.core.exceptions import ImproperlyConfigured

        class Unoverridden(throttling.AnonRateThrottle):
            scope = "probe_anon"

        with pytest.raises(ImproperlyConfigured):
            Unoverridden()


class TestAnAuthenticatedRequestIsCountedByTheUserThrottle:
    """AC8. The behavioural half, and the reason the rates disagree: the per-IP
    allowance is 2 and the per-user allowance is 10, so three authenticated
    requests getting through can only mean the anon throttle did not count them.
    """

    def _view(self):
        from django_app.views import ThrottledView

        return ThrottledView.as_view()

    def _call(self, *, user: object | None) -> int:
        request = APIRequestFactory().get("/throttled")
        if user is not None:
            force_authenticate(request, user=user)
        return self._view()(request).status_code

    def test_three_authenticated_requests_pass_the_tight_per_ip_allowance(self) -> None:
        caller = SimpleNamespace(pk=42, is_authenticated=True)

        codes = [self._call(user=caller) for _ in range(3)]

        assert codes == [200, 200, 200], (
            "the third authenticated request was refused at the per-IP allowance of 2, "
            "so the anonymous throttle counted traffic DRF does not give it a key for"
        )

    def test_the_eleventh_authenticated_request_is_refused_by_the_user_allowance(self) -> None:
        """The other side: the user throttle counts, so its own limit bites.
        Without this, "authenticated requests pass" is also satisfied by a pair
        of throttles that count nothing at all."""
        caller = SimpleNamespace(pk=42, is_authenticated=True)

        codes = [self._call(user=caller) for _ in range(11)]

        assert codes[:10] == [200] * 10
        assert codes[10] == 429

    def test_the_third_anonymous_request_is_refused_by_the_per_ip_allowance(self) -> None:
        """And the anon throttle does count unauthenticated traffic, which is
        the only traffic it ever sees."""
        codes = [self._call(user=None) for _ in range(3)]

        assert codes == [200, 200, 429]

    def test_two_callers_do_not_share_a_bucket(self) -> None:
        """The per-user claim, stated as behaviour: the second caller's first
        request is not the first caller's eleventh."""
        first = SimpleNamespace(pk=1, is_authenticated=True)
        second = SimpleNamespace(pk=2, is_authenticated=True)

        exhausted = [self._call(user=first) for _ in range(11)][-1]
        fresh = self._call(user=second)

        assert exhausted == 429
        assert fresh == 200


class TestTheModuleSaysWhatItActuallyDoes:
    def test_it_records_the_correction_and_the_counter_it_runs_on(self) -> None:
        """AC8. Two things a host cannot find out from the code: that the per-IP
        throttle does not see authenticated traffic, and that under `LocMemCache`
        the counter is per process — so a four-worker deployment grants four
        times the rate it configured."""
        doc = (security_module.__doc__ or "").lower()

        assert "authenticated" in doc, "the module repeats the 'per IP and per user' claim"
        assert "locmem" in doc, "the module does not say where the counter lives"

    def test_it_returns_no_authentication_or_permission_classes(self) -> None:
        """Out of scope, and worth pinning: Atlas's copy also fixes
        `authentication_classes` and `permission_classes`. Those are a host's
        policy, and a factory returning them makes every host adopt Atlas's."""
        returned = _classes()

        assert len(returned) == 2
        assert all(isinstance(item, type) for item in returned)
