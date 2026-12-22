"""The URLconf a Django host would write, executed by the suite.

Two MCP routes because the conformance suite needs a server with a
request-scoped context and one without, and a real host wires each view at its
own path.

The first route is the README's Django snippet. Keeping it executed here is the
closing audit's lesson from the FastAPI side, where a README line that had never
been run showed a mount that raises.

The Django-extra routes come from ``django_app.routers.router.url_patterns``
rather than being re-spelled here: the router is what the package ships, so a
route it fails to build has to show up as a missing URL rather than as a URLconf
that still works because the test wrote the path itself.
"""

from __future__ import annotations

from django.urls import path
from django_app.routers import router
from django_app.views import ThrottledView
from lore_eden.mcp import make_mcp_django_view
from mcp_transport_fixtures import build_server, next_context

urlpatterns = [
    path("mcp", make_mcp_django_view(build_server())),
    path("mcp-ctx", make_mcp_django_view(build_server(), next_context)),
    path("throttled", ThrottledView.as_view()),
    *router.url_patterns,
]
