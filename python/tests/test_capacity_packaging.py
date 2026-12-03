"""What the package may import, what may appear in its signatures, and its size.

R1, R2 and R13. Three separate claims, each of which decays silently without a
test:

- **nothing here imports loregarden.** The point of the extraction is that a
  second project can use the ledger. One re-export would undo it, and nothing
  else in the suite would notice.
- **no storage type appears in the public interface.** "loregarden's SQLModel
  tables must not become lore-eden's interface" is the ticket's own sentence,
  and the way it breaks is one convenient ``Session`` parameter.
- **the house gates are satisfied by construction**, not discovered at the
  gate, when splitting a module is most expensive.

The signature check resolves ``typing.get_type_hints`` rather than reading
annotations as text. ``from __future__ import annotations`` makes every
annotation a string, so a textual check is fooled by an alias — and an alias is
exactly how a storage type arrives.
"""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
import typing
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "python" / "lore_eden" / "capacity"
STORE_BARREL = REPO / "python" / "lore_eden" / "store" / "__init__.py"
PYTHON_README = REPO / "python" / "README.md"
TESTS = Path(__file__).resolve().parent

#: The gate's own numbers (`gates/lore_eden_gates/py_organization_check.py`),
#: restated here so a violation is a test failure during implementation rather
#: than a pre-push refusal when the fix is a module split.
MAX_FILE_LINES = 1500
MAX_CLASS_LINES = 1000
MAX_INIT_LINES = 120

#: Every module whose root a database type could arrive from.
STORAGE_ROOTS = frozenset({"sqlalchemy", "sqlmodel", "psycopg", "psycopg2", "sqlite3", "django"})

CAPACITY_TESTS = (
    "test_capacity_packaging.py",
    "test_capacity_records.py",
    "test_capacity_ceiling.py",
    "test_capacity_board.py",
    "test_capacity_store_conformance.py",
    "test_capacity_two_hosts.py",
    "test_capacity_durability.py",
    "test_capacity_adversarial.py",
    "test_capacity_policies.py",
    "test_capacity_audit.py",
    "test_capacity_calibration.py",
    "test_capacity_queue.py",
    "fake_sqlite_capacity_store.py",
)


def package_modules() -> list[Path]:
    found = sorted(PACKAGE.rglob("*.py"))
    assert found, f"no modules under {PACKAGE}"
    return found


def import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


class TestNothingHereReachesBackIntoLoregarden:
    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_module_in_the_package_imports_it(self, path: Path) -> None:
        assert "loregarden" not in import_roots(path)

    @pytest.mark.parametrize("name", CAPACITY_TESTS)
    def test_no_capacity_test_imports_it_either(self, name: str) -> None:
        """A suite that reached for the source project would prove the extraction
        ran while leaving the dependency in place."""
        path = TESTS / name
        assert path.exists(), f"{name} is named by the acceptance criteria and is missing"
        assert "loregarden" not in import_roots(path)

    def test_importing_the_package_pulls_in_no_database_driver(self) -> None:
        """Run in a subprocess, because an earlier test in a shared pytest
        process has already imported SQLModel and would mask this entirely — the
        kind of purity test that passes for the wrong reason.
        """
        probe = (
            "import sys\n"
            "import lore_eden.capacity\n"
            "leaked = sorted(m for m in ('sqlmodel', 'sqlalchemy', 'psycopg', 'django')\n"
            "                if m in sys.modules)\n"
            "print(','.join(leaked))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )

        assert result.stdout.strip() == "", f"importing the package pulled in {result.stdout!r}"

    def test_the_sql_store_is_reached_by_its_own_path_rather_than_the_barrel(self) -> None:
        """``lore_eden.store`` is the barrel a host without a database imports.
        Re-exporting ``SqlCapacityStore`` there would make that import pull in
        SQLModel, which is the property the barrel's own docstring promises."""
        probe = (
            "import sys\n"
            "import lore_eden.store\n"
            "print('sqlmodel' in sys.modules)\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )

        assert result.stdout.strip() == "False"
        from lore_eden.store.sql import SqlCapacityStore  # noqa: F401 - reachable by path


class TestTheValuesCarryNoDatabaseAndNoProcess:
    def test_the_records_module_imports_neither(self) -> None:
        """A record that imported a driver would make every host that handles
        one install it, and a record that imported ``subprocess`` would put the
        probe inside the value it describes."""
        roots = import_roots(PACKAGE / "records.py")

        assert not roots & STORAGE_ROOTS
        assert "subprocess" not in roots

    def test_only_the_docker_source_may_spawn_a_process(self) -> None:
        """One module, named, so "the only thing in the package that spawns a
        process" is a fact rather than an intention."""
        spawners = {
            path.name
            for path in package_modules()
            if import_roots(path) & {"subprocess", "multiprocessing", "signal"}
        }

        assert spawners == {"docker_source.py"}

    def test_the_package_holds_its_enums_in_one_module(self) -> None:
        """House style: ``store/records.py``, ``workflow/models.py`` and
        ``instances/models.py`` each hold their own. The enum-home gate computes
        the home from the enums a diff adds, so a package scattering them across
        modules fails it."""
        homes = {}
        for path in package_modules():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef) and _is_enum(node):
                    homes.setdefault(path.name, []).append(node.name)

        assert sorted(homes) == ["records.py"], homes


class TestNoStorageTypeAppearsInThePublicInterface:
    def test_every_protocol_method_resolves_to_plain_types(self) -> None:
        """Resolved, not string-matched: ``from __future__ import annotations``
        makes annotations strings, and a textual check is fooled by an alias.

        The rule in force, by example: ``get_lease(lease_id: str) ->
        LeaseRecord | None`` is conformant; ``get_lease(session: Session) ->
        CapacityLeaseRow`` is not, and neither is ``-> Sequence[Any]`` used to
        dodge the check.
        """
        from lore_eden.capacity import protocols

        checked = 0
        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in vars(member).items():
                if not inspect.isfunction(method):
                    continue
                checked += 1
                _assert_clean(f"{name}.{method_name}", method)

        assert checked >= 10, "the protocol surface shrank; this check stopped reaching it"

    def test_every_public_board_method_resolves_to_plain_types(self) -> None:
        from lore_eden.capacity import CapacityBoard

        public = [
            (name, member)
            for name, member in vars(CapacityBoard).items()
            if inspect.isfunction(member) and not name.startswith("_")
        ]

        assert {name for name, _ in public} >= {
            "reserve",
            "renew",
            "release",
            "force_release",
            "reclaim_expired",
            "status",
        }
        for name, member in public:
            _assert_clean(f"CapacityBoard.{name}", member)

    def test_no_signature_leans_on_any_to_dodge_the_check(self) -> None:
        from lore_eden.capacity import protocols

        source = (PACKAGE / "protocols.py").read_text(encoding="utf-8")

        assert "Any" not in source
        assert protocols.__name__

    def test_the_barrel_publishes_the_whole_surface_a_host_needs(self) -> None:
        import lore_eden.capacity as package

        published = set(package.__all__)

        assert {
            "CapacityBoard",
            "CapacityLedgerStore",
            "Claim",
            "ClaimOutcome",
            "LeaseRecord",
            "PoolRecord",
            "LedgerUnavailable",
            "Reservation",
            "UnusableLedgerPolicy",
        } <= published
        for name in published:
            assert hasattr(package, name), f"__all__ names {name}, which is not there"

    def test_the_capacity_protocol_is_not_filed_with_the_work_item_protocols(self) -> None:
        """Stated as a test so a reviewer does not read the placement as an
        oversight. The eight protocols in ``store/protocols.py`` are all storage
        for the work-item engine; a capacity protocol among them tells every
        host reading that file it must implement a ledger."""
        from lore_eden.store import protocols as store_protocols

        assert not hasattr(store_protocols, "CapacityLedgerStore")


class TestItFitsInsideTheHouseGates:
    def test_the_store_barrel_stays_under_its_line_limit(self) -> None:
        """97 lines before this change, and the limit is 120. The headroom is
        the reason the SQL store is documented there rather than re-exported
        with a docstring per symbol."""
        lines = len(STORE_BARREL.read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_INIT_LINES, f"{lines} lines"

    def test_the_package_barrel_stays_under_its_line_limit(self) -> None:
        lines = len((PACKAGE / "__init__.py").read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_INIT_LINES, f"{lines} lines"

    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_module_exceeds_the_file_limit(self, path: Path) -> None:
        """``board.py`` is the one at risk: it carries the substance of a
        1083-line module. The split, if it is needed, is by behaviour — the
        read-side reporting and the fitting arithmetic come out, and the
        mutators stay, so both of the board's structural assertions keep
        reaching them."""
        lines = len(path.read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_FILE_LINES, f"{path.name} is {lines} lines"

    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_class_exceeds_the_class_limit(self, path: Path) -> None:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef) and node.end_lineno:
                span = node.end_lineno - node.lineno
                assert span <= MAX_CLASS_LINES, f"{path.name}:{node.name} is {span} lines"

    def test_every_module_carries_a_docstring(self) -> None:
        """The house style, and the only place the measured reasoning behind
        the drain's ordering and the conditional statements can live."""
        for path in package_modules():
            assert ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))), path.name

    def test_the_readme_gains_the_package_walkthrough(self) -> None:
        readme = PYTHON_README.read_text(encoding="utf-8")

        assert "lore_eden.capacity" in readme
        for module in (
            "records",
            "clock",
            "protocols",
            "claims",
            "outcomes",
            "ceiling",
            "docker_source",
            "policies",
            "line",
            "board",
            "memory_store",
            "file_store",
        ):
            assert f"`{module}`" in readme, f"the walkthrough does not mention {module}"

    def test_the_readme_capacity_section_describes_what_the_package_now_is(self) -> None:
        """AC9. A front page still explaining a ledger with one line and one
        policy documents a package that no longer exists — and unlike the
        collection rules elsewhere in this suite, nothing else in the repo
        notices. These four words are not part of this module's own
        vocabulary, so the check cannot pass on an import line.
        """
        readme = PYTHON_README.read_text(encoding="utf-8").lower()

        for word in ("domain", "grant policy", "warrant", "audit"):
            assert word in readme, f"the capacity section does not mention {word}"

    def test_the_readme_snippet_runs(self) -> None:
        """The closing audit of the first milestone found a README snippet that
        had never been run and showed a mount that raises. Anything the front
        page claims should be a test somewhere."""
        from lore_eden.capacity import (
            CapacityBoard,
            CapacitySettings,
            Claim,
            InMemoryCapacityStore,
            UnusableLedgerPolicy,
        )

        board = CapacityBoard(
            InMemoryCapacityStore(),
            settings=CapacitySettings(ceiling_cpus=4.0, ceiling_memory_mb=8192, max_leases=2),
        )
        assert not hasattr(CapacitySettings(), "queue_pool_id"), (
            "the single queue counter moved onto FifoQueue; the field is gone"
        )
        board.refresh_ceiling("host")

        answer = board.reserve(
            Claim(
                holder_label="my e2e suite",
                cpus=2.0,
                memory_mb=4096,
                on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
            )
        )

        assert answer.may_start is True


def _is_enum(node: ast.ClassDef) -> bool:
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id in ("Enum", "IntEnum", "StrEnum"):
            return True
        if isinstance(base, ast.Attribute) and base.attr in ("Enum", "IntEnum", "StrEnum"):
            return True
    return False


def _assert_clean(label: str, method) -> None:
    hints = typing.get_type_hints(method, include_extras=False)
    for parameter, annotation in hints.items():
        for root in _roots(annotation):
            assert root not in STORAGE_ROOTS, f"{label}({parameter}) resolves to {root}"


def _roots(annotation: object) -> Iterator[str]:
    module = getattr(annotation, "__module__", "")
    if module:
        yield module.split(".")[0]
    for argument in typing.get_args(annotation):
        yield from _roots(argument)
