"""No class in the Django package keeps a mutable container on the class.

AC5. This is a *class* criterion rather than a per-site one, and that is the
whole point of how it is written. The defect was found in
`CommonMetadataRouter.routes` / `._url_patterns`, which are class-level lists
mutated with `.extend()` and `.append()` — so every router instance in a process
shares one route table, and a second host app registering its own object spaces
adds them to the first one's URLs. It is not the only site: the service base
carries `_prefetch_related: list[str] = []` and an `_abridged_properties` list,
and a reader who fixed the three sites named in a review would leave the fourth.

So the test enumerates the package's classes with `inspect` and `vars` instead
of naming them. A class nobody listed fails it too, which is the property a list
of names cannot have.

The second half is the consequence, because an attribute-shape assertion on its
own is a style rule. Routes registered on one router must appear on neither a
second instance nor a subclass — which is the behaviour a shared class list
breaks, stated as behaviour.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from typing import Any

import lore_eden.django as django_package
import pytest
from lore_eden.django.routers import CommonMetadataRouter, PkType
from lore_eden.django.services import CommonMetadataService

MUTABLE_CONTAINERS = (list, dict, set)

#: Names the class machinery writes rather than the author: dunders, and the
#: "sunder" names `enum.EnumMeta` installs (`_member_map_`, `_member_names_`,
#: `_value2member_map_`). Excluded by shape rather than by name, so a future
#: Python adding another one does not read as a finding.
_MACHINERY = re.compile(r"^__.*__$|^_[A-Za-z0-9_]*_$")


def _package_classes() -> dict[str, type]:
    """Every class *defined* in `lore_eden.django`, keyed `module.ClassName`.

    Defined, not merely reachable: `__module__` is checked, so DRF's `ViewSet`
    and Django's `Model` — imported by these modules and carrying plenty of
    mutable class state of their own — are not this package's problem.
    """
    found: dict[str, type] = {}
    for info in pkgutil.walk_packages(django_package.__path__, f"{django_package.__name__}."):
        module = importlib.import_module(info.name)
        for name, member in vars(module).items():
            if not inspect.isclass(member):
                continue
            if not member.__module__.startswith(django_package.__name__):
                continue
            found[f"{member.__module__}.{name}"] = member
    return found


def _own_attributes(cls: type) -> dict[str, Any]:
    """What this class itself declares, minus what the machinery declared for it."""
    return {
        name: value
        for name, value in vars(cls).items()
        if not _MACHINERY.match(name)
    }


def mutable_class_attributes(cls: type) -> dict[str, Any]:
    """The findings for one class: its own attributes that are list/dict/set."""
    return {
        name: value
        for name, value in _own_attributes(cls).items()
        if isinstance(value, MUTABLE_CONTAINERS)
    }


CLASSES = _package_classes()


class TestNoClassInThePackageHoldsAMutableContainer:
    def test_the_enumeration_found_the_package(self) -> None:
        """Every assertion below is an absence, and an empty enumeration
        satisfies all of them. The names are the ones the criteria call out, so
        a package that imported but exported nothing fails here."""
        short = {name.rsplit(".", 1)[1] for name in CLASSES}

        assert {
            "CommonMetadata",
            "ChangeLogEntry",
            "CommonMetadataService",
            "CommonMetadataViewSet",
            "CommonMetadataRouter",
            "PkType",
        } <= short, f"missing: {sorted(short)}"

    @pytest.mark.parametrize("qualified", sorted(CLASSES))
    def test_it_carries_no_list_dict_or_set_on_the_class(self, qualified: str) -> None:
        """AC5. One case per class, so the failure names the class rather than
        the package. A per-instance accumulator belongs in `__init__`; a
        declarative constant is a tuple or a frozenset."""
        findings = mutable_class_attributes(CLASSES[qualified])

        assert findings == {}, (
            f"{qualified} holds {sorted(findings)} on the class; every instance and "
            "every subclass shares that object"
        )

    def test_the_check_catches_a_class_that_does_hold_one(self) -> None:
        """The control. `mutable_class_attributes` returning `{}` for everything
        — because the machinery filter swallowed the author's names too — would
        satisfy every case above."""

        class Offender:
            routes: list[str] = []
            lookup: dict[str, str] = {}
            seen: set[str] = set()
            allowed = ("a", "b")
            frozen = frozenset({"c"})

        findings = mutable_class_attributes(Offender)

        assert sorted(findings) == ["lookup", "routes", "seen"]

    def test_the_check_does_not_mistake_enum_machinery_for_a_finding(self) -> None:
        """The other side of the control: `EnumMeta` installs two dicts and a
        list on every enum, so a filter that let those through would fail
        `PkType` for something nobody wrote."""
        assert mutable_class_attributes(PkType) == {}
        assert "_member_map_" in vars(PkType)


class TestTheDeclarativeConstantsAreImmutable:
    """AC5's second clause, stated positively. "No list on the class" is also
    satisfied by deleting the constant, so what replaced it is asserted."""

    def test_the_abridged_properties_are_a_tuple_or_frozenset(self) -> None:
        value = CommonMetadataService._abridged_properties

        assert isinstance(value, (tuple, frozenset))
        assert value, "the abridged projection cannot be empty"

    def test_the_prefetch_list_is_a_tuple(self) -> None:
        """Empty by default and overridden per service. As a list it was the
        same object on every subclass that did not override it."""
        assert isinstance(CommonMetadataService._prefetch_related, tuple)


class TestRoutesDoNotLeakBetweenRouters:
    """AC5's consequence, which is the reason the shape rule exists."""

    def test_a_second_instance_sees_none_of_the_first_instances_routes(self) -> None:
        first = CommonMetadataRouter(app_name="alpha")
        second = CommonMetadataRouter(app_name="beta")

        first.register_object_space("widgets", _AViewSet, pk_type=PkType.INTEGER)

        assert first.url_patterns, "the registration did not reach the router it was made on"
        assert second.url_patterns == ()
        assert second.routes == ()

    def test_a_subclass_sees_none_of_the_base_instances_routes(self) -> None:
        """The subclass case is separate because the per-instance fix can be
        written in a way that still shares through the class: an `__init__` that
        assigns `type(self).routes = []` passes the test above and fails this
        one."""

        class HostRouter(CommonMetadataRouter):
            pass

        base = CommonMetadataRouter(app_name="alpha")
        base.register_object_space("widgets", _AViewSet, pk_type=PkType.INTEGER)
        derived = HostRouter(app_name="gamma")

        assert derived.url_patterns == ()
        assert derived.routes == ()

    def test_two_registrations_on_one_router_both_land(self) -> None:
        """The positive half: per-instance state that accumulates nothing is not
        a fix. Two object spaces, four routes — a collection route and an item
        route each."""
        router = CommonMetadataRouter(app_name="alpha")

        router.register_object_space("widgets", _AViewSet, pk_type=PkType.INTEGER)
        router.register_object_space("gadgets", _AViewSet, pk_type=PkType.UUID)

        assert len(router.url_patterns) == 4
        assert len(router.routes) == 4

    def test_the_router_will_not_name_a_hosts_namespace_for_it(self) -> None:
        """`app_name` is required rather than defaulted. loremaker's router
        carries `app_name = 'loremaker'` as a class attribute, and a library
        cannot ship a default that names one host's URL namespace."""
        with pytest.raises(TypeError):
            CommonMetadataRouter()


class _AViewSet:
    """The least a router needs: something with the handler names the default
    mappings look for. A real viewset would drag DRF's whole view machinery into
    an assertion about route bookkeeping."""

    @classmethod
    def as_view(cls, mapping, **initkwargs):
        return lambda request: None

    def get_page(self, request):
        return None

    def get_by_id(self, request, pk):
        return None
