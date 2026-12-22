"""The viewsets a host writes, and one view that exists only to be throttled."""

from __future__ import annotations

from lore_eden.django.security import api_security_classes
from lore_eden.django.views import CommonMetadataWriterViewSet
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from django_app.services import WidgetService

#: Two rates that disagree on purpose. The per-user allowance is loose and the
#: per-IP one is tight, so an authenticated caller that the anonymous throttle
#: wrongly counted would be refused on its third request — which is how the test
#: tells "the user throttle counted it" from "something counted it".
ThrottleClasses = api_security_classes(
    scope_prefix="probe",
    ip_setting="PROBE_RATELIMIT_IP",
    user_setting="PROBE_RATELIMIT_USER",
    ip_default="2/min",
    user_default="10/min",
)


class WidgetViewSet(CommonMetadataWriterViewSet):
    _base_service = WidgetService()


class ThrottledView(APIView):
    """A view whose only job is to be refused. ``throttle_classes`` is the whole
    of the security mixin pattern: a host composes the pair onto its own views
    rather than inheriting a base that also pins authentication and permission,
    which are its policy and not a throttle's."""

    throttle_classes = list(ThrottleClasses)

    def get(self, request):
        return Response({"ok": True}, status=status.HTTP_200_OK)
