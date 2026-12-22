"""The router instance the URLconf mounts.

Built at import time, exactly as a host's ``urls.py`` would build it, so the
instance under test is one that was registered on by ordinary module execution
rather than by a fixture.

``app_name`` is passed rather than inherited. The upstream copy carries it as a
class attribute naming its own project, and a library cannot ship a default that
names one host's URL namespace — the same reason the writer viewset no longer
defaults a row's ``name``.
"""

from __future__ import annotations

from lore_eden.django.routers import CommonMetadataRouter, PkType

from django_app.views import WidgetViewSet

router = CommonMetadataRouter(app_name="django_app")
router.register_object_space("widgets", WidgetViewSet, pk_type=PkType.INTEGER)
