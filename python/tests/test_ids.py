"""RFC 9562 UUIDs, and the one thing that makes them worth having: order.

`lore_eden.ids` exists because loremaker generates every primary key with a
version-8 UUID and the standard library did not grow `uuid6`/`uuid7`/`uuid8`
until Python 3.14, which is four minor versions above this package's floor. So
the module is a backport with a shelf life, and these tests are written to say
when the shelf life ends: where the interpreter ships the functions, the
module's output is checked to agree with them, and where it does not, that check
skips with its reason named rather than silently passing.

The sharp assertion is the ordering one. A v7 UUID whose only merit over `uuid4`
is its shape is worth nothing — the point of the time-ordered versions is index
locality, and a generator that returns a *lower* value than its predecessor
because two calls landed in the same clock tick has lost exactly that, while
still producing a perfectly well-formed UUID that every structural assertion
here would pass.
"""

from __future__ import annotations

import ast
import sys
import uuid
from pathlib import Path

import pytest
from lore_eden import ids

IDS_SOURCE = Path(ids.__file__).resolve()

#: AC9. `secrets`, `time`, `uuid` — and `__future__`, which is a compiler
#: directive rather than a dependency: it loads no module at run time and is the
#: first line of every other file in this package.
ALLOWED_IMPORT_ROOTS = frozenset({"__future__", "secrets", "time", "uuid"})

#: How many values each ordering assertion draws. A tight loop is the point: the
#: defect it catches is two calls inside one clock tick, which a loop with any
#: sleep in it cannot produce.
DRAWS = 500

GENERATORS = (("uuid6", 6), ("uuid7", 7), ("uuid8", 8))

#: The versions whose ordering RFC 9562 and this module both promise. v8's
#: layout is the implementation's own, so its ordering is not pinned here.
ORDERED_GENERATORS = ("uuid6", "uuid7")


def _import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


class TestTheValuesAreUuidsOfTheVersionTheyClaim:
    @pytest.mark.parametrize(("name", "version"), GENERATORS)
    def test_it_returns_a_uuid_carrying_the_right_version_nibble(
        self, name: str, version: int
    ) -> None:
        """AC9. `uuid.UUID` by type and by version: a 128-bit int or a hex string
        would satisfy every caller in this package and be rejected by Django's
        `UUIDField` on the way to the database."""
        value = getattr(ids, name)()

        assert isinstance(value, uuid.UUID)
        assert value.version == version
        assert (value.int >> 76) & 0xF == version

    @pytest.mark.parametrize(("name", "version"), GENERATORS)
    def test_it_sets_the_rfc_4122_variant_bits(self, name: str, version: int) -> None:
        """AC9. The two bits that say which document the rest of the layout
        follows. Left unset, the value reads as an Apollo NCS UUID and
        `value.version` is meaningless — so this is asserted separately from the
        version rather than alongside it."""
        value = getattr(ids, name)()

        assert (value.int >> 62) & 0b11 == 0b10
        assert value.variant == uuid.RFC_4122


class TestTheTimeOrderedVersionsAreActuallyOrdered:
    @pytest.mark.parametrize("name", ORDERED_GENERATORS)
    def test_a_tight_loop_never_goes_backwards(self, name: str) -> None:
        """AC9. Non-decreasing, drawn as fast as the interpreter can.

        Two calls inside one clock tick is the whole defect: without a guard on
        the last timestamp issued, the second call reuses the tick and its random
        low bits decide the order, so roughly half of such pairs invert. At 500
        draws that is not a flake, it is a certainty.
        """
        generate = getattr(ids, name)
        drawn = [generate().int for _ in range(DRAWS)]

        inversions = [
            (index, drawn[index], drawn[index + 1])
            for index in range(len(drawn) - 1)
            if drawn[index + 1] < drawn[index]
        ]

        assert inversions == [], f"{name} went backwards at {len(inversions)} of {DRAWS} draws"

    @pytest.mark.parametrize("name", ORDERED_GENERATORS)
    def test_the_values_are_distinct(self, name: str) -> None:
        """Non-decreasing is satisfied by a generator that returns one constant.
        Said separately so a degenerate implementation cannot pass the ordering
        assertion by never moving at all."""
        drawn = {getattr(ids, name)() for _ in range(DRAWS)}

        assert len(drawn) == DRAWS


class TestItAgreesWithTheStandardLibraryWhereThereIsOne:
    @pytest.mark.parametrize(("name", "version"), GENERATORS)
    def test_the_stdlib_and_this_module_produce_the_same_shape(
        self, name: str, version: int
    ) -> None:
        """AC9. Python 3.14 ships these; this package floors at 3.10.

        The agreement checked is on version and variant, not on bytes: both
        draw entropy, so equal values would mean a broken generator. Skipped
        with the interpreter named, because a silent pass here is how a backport
        outlives the thing it backported.
        """
        stdlib = getattr(uuid, name, None)
        if stdlib is None:
            pytest.skip(
                f"uuid.{name} arrived in Python 3.14; this interpreter is "
                f"{sys.version_info.major}.{sys.version_info.minor}, so there is "
                "nothing to agree with"
            )

        theirs = stdlib()
        ours = getattr(ids, name)()

        assert ours.version == theirs.version == version
        assert ours.variant == theirs.variant == uuid.RFC_4122


class TestTheModuleStaysFrameworkFree:
    def test_it_imports_nothing_but_secrets_time_and_uuid(self) -> None:
        """AC9. The module is imported by `lore_eden.django.fields` as a field
        default, which Django serialises into a migration by import path — so
        anything it pulls in becomes something every consuming project's
        migrations depend on."""
        roots = _import_roots(IDS_SOURCE)

        assert roots <= ALLOWED_IMPORT_ROOTS, f"unexpected imports: {sorted(roots - ALLOWED_IMPORT_ROOTS)}"

    def test_it_lives_outside_the_django_package(self) -> None:
        """AC9 reads `lore_eden/ids.py`, not `lore_eden/django/ids.py`. A
        framework-free generator placed inside the framework package is reachable
        only by installing the framework."""
        assert IDS_SOURCE.parent.name == "lore_eden"
