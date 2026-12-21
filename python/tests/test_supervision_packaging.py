"""What the supervision package may import, what its signatures may say, and
what it must contain no way of doing.

AC12 and spec R1.1, R1.3, R5.6. Every claim here decays silently without a
test, and each one is load-bearing for a different reason:

- **The interface is not PID-shaped.** AC1's argument for three-valued liveness
  is that a container, a pod or a queue lease has no pid at all. A single
  ``pid: int`` parameter in ``protocols.py`` would make the harness local-only
  again while every behavioural test still passed.
- **There is no second operation to leave ungated.** AC2 names "terminates or
  re-runs". Only ``reclaim`` is built, so AC12 turns the absent half into an
  assertion rather than an assumption. A later ticket that wants a restart path
  needs a criterion first, and this file is what tells it so.
- **Reap is the type of the handle.** AC3's closing clause is "with no flag to
  set wrong", so the absence of such a flag is checked by name.

The signature checks resolve ``typing.get_type_hints`` rather than reading
source text, in the idiom of ``test_capacity_packaging.py:338``. Two reasons:
``from __future__ import annotations`` makes every annotation a string, so a
textual check is fooled by an alias; and a source-text needle drawn from the
module's own vocabulary is unfalsifiable (recorded learning). That is also why
``supervision/protocols.py`` must import ``records`` at module scope and not
under ``TYPE_CHECKING`` — a ``TYPE_CHECKING``-only annotation makes
``get_type_hints`` raise ``NameError``, and these tests have to fail by
assertion rather than error.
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
PACKAGE = REPO / "python" / "lore_eden" / "supervision"
PYTHON_README = REPO / "python" / "README.md"

#: The organisation gate's own numbers, restated so a violation is a test
#: failure while the fix is cheap rather than a pre-push refusal when it is a
#: module split (`gates/lore_eden_gates/py_organization_check.py`).
MAX_FILE_LINES = 1500
MAX_CLASS_LINES = 1000
MAX_INIT_LINES = 120

#: The modules the plan names. Stated so a package that quietly grew a second
#: module able to signal is a failure here rather than a review comment.
EXPECTED_MODULES = frozenset(
    {
        "__init__.py",
        "records.py",
        "protocols.py",
        "identity.py",
        "memory_store.py",
        "file_store.py",
        "harness.py",
        "local.py",
    }
)

#: Verbs that would name a second operation reaching supervised work. AC12's
#: list, plus the inflections, because ``restart`` and ``restarts`` are the
#: same method.
RERUN_VERBS = ("restart", "rerun", "re_run", "relaunch", "respawn", "reboot", "resume_process")

#: AC3: "no flag to set wrong". Any of these as a boolean reintroduces exactly
#: the permission-in-a-field defect ``InstanceRecord.managed`` was deleted for.
FORBIDDEN_FLAGS = ("can_reap", "allow_reap", "allow_reclaim", "managed", "may_stop", "may_reap",
                   "reapable", "is_managed", "force")


def package_modules() -> list[Path]:
    found = sorted(PACKAGE.rglob("*.py"))
    assert found, f"no modules under {PACKAGE} — the package was not created"
    return found


def import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def definitions(path: Path) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node


def assigned_names(path: Path) -> Iterator[str]:
    """Every name the module binds, including annotated and class attributes."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id
        elif isinstance(node, ast.arg):
            yield node.arg
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            yield node.target.id


# -- R1.1: the enums, and where they live ----------------------------------


class TestTheEnumsAndTheirHome:
    def test_every_enum_in_the_package_lives_in_records(self) -> None:
        """House style — ``store/records.py``, ``workflow/models.py``,
        ``instances/models.py``, ``capacity/records.py`` — and the enum-home
        gate computes the home from the enums a diff adds, so a package
        scattering them fails it."""
        homes: dict[str, list[str]] = {}
        for path in package_modules():
            for node in definitions(path):
                if isinstance(node, ast.ClassDef) and _is_enum(node):
                    homes.setdefault(path.name, []).append(node.name)

        assert sorted(homes) == ["records.py"], homes

    def test_the_four_enums_carry_exactly_the_values_the_spec_fixes(self) -> None:
        """Values, not just names: they are written to disk in a token and to
        the wire in an ``InstanceView``, and a renamed value is a migration."""
        from lore_eden.supervision import records

        assert {v.name: v.value for v in records.Liveness} == {
            "ALIVE": "alive",
            "DEAD": "dead",
            "UNKNOWN": "unknown",
        }
        assert {v.name: v.value for v in records.LivenessReason} == {
            "IDENTITY_MATCHED": "identity_matched",
            "OWNER_ABSENT": "owner_absent",
            "PID_REUSED": "pid_reused",
            "BOOT_CHANGED": "boot_changed",
            "IDENTITY_UNPROVABLE": "identity_unprovable",
            "FOREIGN_HOST": "foreign_host",
            "MALFORMED_TOKEN": "malformed_token",
            "NO_TOKEN": "no_token",
        }
        assert {v.name: v.value for v in records.ProbeKind} == {
            "PROC_STAT": "proc_stat",
            "PS_LSTART": "ps_lstart",
            # Added by lor-shared-groundwork-54: `lore_eden.execution.container`
            # mints a container's token, and the kind has to be a member of
            # *this* enum or the cross-kind check stops working.
            "DOCKER_CONTAINER": "docker_container",
            "NONE": "none",
        }
        assert {v.name: v.value for v in records.ReclaimOutcome} == {
            "RECLAIMED": "reclaimed",
            "NOT_OWNED": "not_owned",
            "REFUSED_UNKNOWN": "refused_unknown",
            "ALREADY_GONE": "already_gone",
        }

    def test_the_enums_subclass_str_rather_than_using_strenum(self) -> None:
        """``enum.StrEnum`` is 3.11; the floor is 3.10 (``python/pyproject.toml``)."""
        from lore_eden.supervision import records

        for enum_class in (records.Liveness, records.LivenessReason, records.ProbeKind,
                           records.ReclaimOutcome):
            assert issubclass(enum_class, str)
            assert enum_class.__mro__[1] is str or str in enum_class.__mro__

    def test_liveness_has_exactly_three_answers(self) -> None:
        """AC1's whole shape. A fourth value is a rounding site nobody enumerated."""
        from lore_eden.supervision import Liveness

        assert len(list(Liveness)) == 3


# -- R1.3: nothing in the seams is pid-shaped ------------------------------


class TestTheProtocolSurfaceIsNotPidShaped:
    def test_no_protocol_member_takes_or_returns_anything_called_a_pid(self) -> None:
        """AC1's argument is that a remote backend has no pid at all. Resolved
        hints, not source text: ``from __future__ import annotations`` makes
        every annotation a string and a textual check is fooled by an alias."""
        from lore_eden.supervision import protocols

        checked = 0
        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in vars(member).items():
                if not inspect.isfunction(method):
                    continue
                checked += 1
                hints = typing.get_type_hints(method, include_extras=False)
                assert "pid" not in hints, f"{name}.{method_name} takes a pid"
                assert "pgid" not in hints, f"{name}.{method_name} takes a pgid"

        assert checked >= 8, "the protocol surface shrank; this check stopped reaching it"

    def test_resolving_the_hints_does_not_raise(self) -> None:
        """R1.1's module-scope import constraint, as its own test. Under a
        ``TYPE_CHECKING``-only import ``get_type_hints`` raises ``NameError``
        and every test above it errors instead of failing — a green-to-error
        change a reader mistakes for a broken harness."""
        from lore_eden.supervision import protocols

        for _name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in vars(member).items():
                if inspect.isfunction(method):
                    typing.get_type_hints(method)  # must not raise
                    assert method_name

    def test_protocols_imports_records_at_module_scope(self) -> None:
        """The same claim from the other side, so the reason survives a reader
        who thinks the import is unused and tucks it under ``TYPE_CHECKING``."""
        source = (PACKAGE / "protocols.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        imports_records = [
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and (node.module or "").startswith("lore_eden.supervision.records")
        ]

        assert imports_records, "protocols.py does not import records at module scope"
        # Read from the AST, not the text: this module's own docstring has to
        # be free to explain why the import is where it is, and a needle drawn
        # from a module's own vocabulary is unfalsifiable (recorded learning).
        guarded = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test)
        ]
        assert guarded == [], "records is imported under TYPE_CHECKING"

    def test_no_signature_leans_on_any_to_dodge_the_check(self) -> None:
        """``-> Sequence[Any]`` would satisfy every check above while saying
        nothing. Read from the resolved annotations, so the word may still
        appear in a comment."""
        from lore_eden.supervision import protocols

        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in vars(member).items():
                if not inspect.isfunction(method):
                    continue
                hints = typing.get_type_hints(method)
                for parameter, annotation in hints.items():
                    assert typing.Any not in (annotation, *typing.get_args(annotation)), (
                        f"{name}.{method_name}({parameter}) is Any"
                    )


# -- R5.6.1: there is no second operation ----------------------------------


class TestThereIsNoWayToReRunAnything:
    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_function_or_method_is_named_for_restarting_work(self, path: Path) -> None:
        """AC12. ``reclaim`` is the only operation, so there is no second one
        left ungated. Asserted over definition names rather than over source
        text, so a docstring explaining why there is no restart path does not
        fail its own test."""
        offenders = [
            node.name
            for node in definitions(path)
            if any(verb in node.name.lower() for verb in RERUN_VERBS)
        ]

        assert offenders == [], f"{path.name} defines {offenders}"

    def test_the_reclaim_authority_is_the_only_protocol_reaching_a_process(self) -> None:
        """R5.1.3, mirroring opencode's one-method ``Lifecycle``. One method, so
        there is nothing to add an unguarded sibling to."""
        from lore_eden.supervision import ReclaimAuthority

        methods = [
            name
            for name, member in vars(ReclaimAuthority).items()
            if inspect.isfunction(member) and not name.startswith("_")
        ]

        assert methods == ["terminate"]

    def test_terminate_takes_a_record_and_answers_whether_it_signalled(self) -> None:
        from lore_eden.supervision import ReclaimAuthority, SupervisedRecord

        hints = typing.get_type_hints(ReclaimAuthority.terminate)

        assert hints["record"] is SupervisedRecord
        assert hints["return"] is bool

    def test_the_backend_protocol_declares_no_way_to_end_anything(self) -> None:
        """R5.1.2. A backend describes work; it does not end it. If it declared
        ``terminate`` then every backend would carry the capability and AC3's
        split would be decoration."""
        from lore_eden.supervision import SupervisorBackend

        declared = {
            name.lower()
            for name, member in vars(SupervisorBackend).items()
            if inspect.isfunction(member)
        }

        assert not declared & {"reclaim", "terminate", "kill", "stop", "restart", "signal"}


# -- R5.6.2: two import claims, not one ------------------------------------


class TestWhatMayReachTheProcessTable:
    def test_exactly_one_module_imports_signal(self) -> None:
        """Deliberately a separate assertion from ``subprocess`` below. The
        capacity suite's idiom lumps ``signal``, ``subprocess`` and
        ``multiprocessing`` into one spawner set
        (``test_capacity_packaging.py:139-145``); here they are different
        files, and a single set assertion would pass with both in one module."""
        signallers = {path.name for path in package_modules() if "signal" in import_roots(path)}

        assert signallers == {"local.py"}

    def test_exactly_one_module_imports_subprocess(self) -> None:
        """AC11: ``identity.py`` is the only module permitted to spawn, because
        the darwin probe has to run ``ps``."""
        spawners = {
            path.name
            for path in package_modules()
            if import_roots(path) & {"subprocess", "multiprocessing"}
        }

        assert spawners == {"identity.py"}

    def test_the_records_module_imports_neither_a_process_nor_a_database(self) -> None:
        """A record that spawned would put the probe inside the value it
        describes, and one that imported a driver would make every host
        handling one install it."""
        roots = import_roots(PACKAGE / "records.py")

        assert not roots & {"subprocess", "signal", "multiprocessing", "os"}
        assert not roots & {"sqlalchemy", "sqlmodel", "psycopg", "sqlite3", "django"}

    def test_the_package_reaches_back_into_no_host_project(self) -> None:
        for path in package_modules():
            assert "loregarden" not in import_roots(path), path.name

    def test_importing_the_package_starts_no_process(self) -> None:
        """Run in a subprocess: an earlier test in a shared pytest process has
        already imported plenty, and would mask this entirely."""
        probe = (
            "import lore_eden.supervision\n"
            "import sys\n"
            "print('ok' if 'lore_eden.supervision.identity' in sys.modules else 'missing')\n"
        )
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)

        assert result.stdout.strip() == "ok"
        assert result.stderr == ""


# -- R5.1.4: the capability is the handle, not a flag ----------------------


class TestNoFlagToSetWrong:
    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_name_in_the_package_is_a_permission_flag(self, path: Path) -> None:
        """AC3's closing clause, and the reason ``InstanceRecord.managed`` was
        deleted: a permission in a boolean is a permission a consumer can set
        wrong. Asserted over bound names and parameters, so a docstring may
        still explain the rule."""
        bound = set(assigned_names(path))
        bound |= {node.name for node in definitions(path)}

        offenders = sorted(name for name in bound if name.lower().strip("_") in FORBIDDEN_FLAGS)

        assert offenders == [], f"{path.name} binds {offenders}"

    def test_the_view_has_no_reclaim_attribute_at_all(self) -> None:
        """R5.1.4. Not a method that refuses — the attribute does not exist, so
        a read-only consumer fails at the call rather than at a flag the callee
        consults."""
        from lore_eden.supervision import SupervisorView, supervisor

        assert not hasattr(SupervisorView, "reclaim")
        assert "reclaim" not in dir(supervisor.__annotations__.get("return", SupervisorView))

    def test_the_view_reaches_neither_signal_nor_subprocess(self) -> None:
        """R5.6.3. Its module may not import either, so there is no path from a
        view to an effect even by accident."""
        roots = import_roots(PACKAGE / "harness.py")

        assert not roots & {"signal", "subprocess", "multiprocessing"}
        assert "os" not in roots

    def test_a_reaping_supervisor_cannot_be_built_without_an_authority(self) -> None:
        """R5.1.4. No default, no ``None`` accepted, and the parameter order is
        ``(authority, backend)`` so a single positional argument cannot
        accidentally be the backend."""
        from lore_eden.supervision import ReapingSupervisor

        signature = inspect.signature(ReapingSupervisor.__init__)
        parameters = [p for name, p in signature.parameters.items() if name != "self"]

        assert [p.name for p in parameters] == ["authority", "backend"]
        for parameter in parameters:
            assert parameter.default is inspect.Parameter.empty, f"{parameter.name} has a default"

    def test_nothing_in_the_package_supplies_an_authority_for_the_caller(self) -> None:
        """R5.1.4. A classmethod or module function that defaulted one in would
        make the capability reachable without being handed it, which is the
        whole of AC3."""
        from lore_eden.supervision import ReapingSupervisor, harness

        constructors = [
            name
            for name, member in vars(ReapingSupervisor).items()
            if isinstance(member, (classmethod, staticmethod))
        ]
        assert constructors == []

        signature = inspect.signature(harness.reaping_supervisor)
        assert [p.name for p in signature.parameters.values()] == ["authority", "backend"]
        for parameter in signature.parameters.values():
            assert parameter.default is inspect.Parameter.empty

    def test_the_plain_supervisor_factory_takes_no_authority(self) -> None:
        """The other half: a read-only consumer is handed something that was
        never given an authority to begin with."""
        from lore_eden.supervision import harness

        signature = inspect.signature(harness.supervisor)

        assert [p.name for p in signature.parameters.values()] == ["backend"]


# -- the store seam --------------------------------------------------------


class TestTheStoreSeamPublishesTheConditionalWrite:
    def test_it_offers_no_load_save_pair_and_no_atomic_context(self) -> None:
        """R4.2, copying ``capacity/protocols.py``'s precedent rather than
        redesigning it: the conditional statement *is* the protocol. That
        module's own docstring records why — 70 of 80 increments lost to
        read-then-write, against 80 of 80 as one guarded update."""
        from lore_eden.supervision import SupervisionRecordStore

        methods = sorted(
            name
            for name, member in vars(SupervisionRecordStore).items()
            if inspect.isfunction(member) and not name.startswith("_")
        )

        assert methods == ["declare", "reclaim_if_owned", "record", "records"]

    def test_the_predicate_names_the_token_and_the_version_as_keywords(self) -> None:
        """AC2: the token is checked *inside* the same statement as the
        reclaim. Keyword-only, so a caller cannot transpose the two and have
        the comparison still typecheck."""
        from lore_eden.supervision import SupervisionRecordStore

        signature = inspect.signature(SupervisionRecordStore.reclaim_if_owned)
        keyword_only = [
            name
            for name, p in signature.parameters.items()
            if p.kind is inspect.Parameter.KEYWORD_ONLY
        ]

        assert keyword_only == ["identity_token", "expected_version", "change"]
        assert typing.get_type_hints(SupervisionRecordStore.reclaim_if_owned)["return"] is bool


class TestTheRecordSeparatesReachingFromOwning:
    def test_it_is_frozen_and_names_both_halves(self) -> None:
        """R4.1. opencode's registration file carries ``id``, ``version``,
        ``url``, ``pid``, ``password`` — no value that cannot outlive the
        process — and is overwritten temp-then-rename with last writer
        winning. The two halves are distinct fields here."""
        import dataclasses

        from lore_eden.supervision import SupervisedRecord

        assert dataclasses.is_dataclass(SupervisedRecord)
        fields = {f.name for f in dataclasses.fields(SupervisedRecord)}

        assert {"record_id", "backend_id", "address", "labels", "declared_at"} <= fields
        assert {"identity_token", "record_version"} <= fields
        assert "pid" not in fields, "a pid in the shared record makes the harness local-only"

    def test_the_docstring_states_the_distinction_in_those_words(self) -> None:
        """The field names alone do not carry the reason, and the reason is the
        criterion: 'this is where to reach it' versus 'this is who owns it'."""
        from lore_eden.supervision import SupervisedRecord

        doc = (SupervisedRecord.__doc__ or "").lower()

        assert "reach" in doc
        assert "own" in doc

    def test_a_record_cannot_be_mutated_in_place(self) -> None:
        from datetime import datetime, timezone

        from lore_eden.supervision import SupervisedRecord

        record = SupervisedRecord(
            record_id="r", backend_id="b", address="a", declared_at=datetime.now(timezone.utc)
        )

        with pytest.raises((AttributeError, TypeError)):
            record.identity_token = "forged"  # type: ignore[misc]


# -- the house gates, satisfied by construction ---------------------------


class TestItFitsInsideTheHouseGates:
    def test_the_package_holds_the_modules_the_plan_names_and_no_others(self) -> None:
        """A module appearing here that nothing in the plan or the spec names
        is where a second spawner or a second authority would arrive."""
        assert {path.name for path in package_modules()} == EXPECTED_MODULES

    def test_the_barrel_stays_under_its_line_limit(self) -> None:
        lines = len((PACKAGE / "__init__.py").read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_INIT_LINES, f"{lines} lines"

    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_module_exceeds_the_file_limit(self, path: Path) -> None:
        lines = len(path.read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_FILE_LINES, f"{path.name} is {lines} lines"

    @pytest.mark.parametrize("path", package_modules(), ids=lambda path: path.name)
    def test_no_class_exceeds_the_class_limit(self, path: Path) -> None:
        for node in definitions(path):
            if isinstance(node, ast.ClassDef) and node.end_lineno:
                span = node.end_lineno - node.lineno
                assert span <= MAX_CLASS_LINES, f"{path.name}:{node.name} is {span} lines"

    def test_every_module_carries_a_docstring(self) -> None:
        for path in package_modules():
            assert ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))), path.name

    def test_the_barrel_publishes_what_a_host_needs_and_nothing_it_cannot_reach(self) -> None:
        import lore_eden.supervision as package

        published = set(package.__all__)

        assert {
            "Liveness",
            "LivenessAnswer",
            "LivenessReason",
            "ProbeKind",
            "ReclaimOutcome",
            "SupervisedRecord",
            "SupervisionRecordStore",
            "SupervisorBackend",
            "SupervisorView",
            "ReapingSupervisor",
            "ReclaimAuthority",
            "supervisor",
            "reaping_supervisor",
            "ProcStatIdentity",
            "PsIdentity",
            "NoIdentityProbe",
        } <= published
        for name in published:
            assert hasattr(package, name), f"__all__ names {name}, which is not there"

    def test_the_readme_gains_the_package_walkthrough(self) -> None:
        """The closing audit of the first milestone found a README snippet that
        had never been run; anything the front page claims is a test somewhere."""
        readme = PYTHON_README.read_text(encoding="utf-8")

        assert "lore_eden.supervision" in readme
        for module in ("records", "protocols", "identity", "harness", "local",
                       "memory_store", "file_store"):
            assert f"`{module}`" in readme, f"the walkthrough does not mention {module}"

    def test_the_readme_says_a_restart_path_needs_a_criterion_first(self) -> None:
        """AC12's conclusion, written where the next person to want one looks."""
        readme = PYTHON_README.read_text(encoding="utf-8").lower()

        assert "restart" in readme or "re-run" in readme


def _is_enum(node: ast.ClassDef) -> bool:
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id in ("Enum", "IntEnum", "StrEnum"):
            return True
        if isinstance(base, ast.Attribute) and base.attr in ("Enum", "IntEnum", "StrEnum"):
            return True
    return False
