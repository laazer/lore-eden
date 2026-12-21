"""The service a host writes: a concrete model and nothing else."""

from __future__ import annotations

from lore_eden.django.services import CommonMetadataService

from django_app.models import Gadget, Widget


class WidgetService(CommonMetadataService[Widget]):
    def __init__(self) -> None:
        super().__init__(Widget)


class GadgetService(CommonMetadataService[Gadget]):
    def __init__(self) -> None:
        super().__init__(Gadget)
