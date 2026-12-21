"""What `lore_eden.execution` contains, what its seams may say, and what it has
no way of doing.

AC1-AC12, AC14, AC30, AC32, AC39 and AC45 of the spec document
(`0c82fe78-ecd8-41e1-8f84-db8c09f8cc31`). Written in the idiom of
`test_supervision_packaging.py`, deliberately, because the two packages make the
same kind of promise: a vocabulary two hosts have to agree on decays silently
without a test that reads it structurally.

Three things here are load-bearing for reasons a reviewer cannot see from the
assertion alone:

- **`Any` is the live dodge, and today's code already uses it.** `bridge.py:153`
  takes `def started(proc: Any)` and `bridge.py:216` holds `_RunState.proc: Any`.
  A suite that resolved hints and asserted "no subprocess type reaches the
  bridge" would be **green against the code this ticket exists to change**,
  having measured nothing. So `Any` is forbidden on the seams by name, here and
  in `test_execution_import_boundary.py`.
- **`TurnSpec` must survive a round trip through `json`.** A `Path` added "just
  for `cwd`" is the one change that would undo criterion 6 silently: a value with
  a `Path` in it does not cross to another host, and every behavioural test still
  passes. So it is asserted structurally rather than reviewed.
- **The module list is closed.** A ninth module — a `probe.py`, a `tokens.py` —
  is where a second subprocess importer, a second liveness enum or a second
  identity token would arrive. The list is an assertion so the diff that adds one
  has to argue for it.

The signature checks resolve `typing.get_type_hints` rather than reading source
text: `from __future__ import annotations` makes every annotation a string, so a
textual check is fooled by an alias, and a needle drawn from a module's own
vocabulary is unfalsifiable (recorded learning). That is why `protocols.py` must
import `records` at module scope — under `TYPE_CHECKING` these tests would raise
`NameError` and fail as errors rather than as assertions.
"""

from __future__ import annotations

import ast
import dataclasses
import enum
import inspect
import json
import subprocess
import sys
import typing
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "python" / "lore_eden" / "execution"
PYTHON_README = REPO / "python" / "README.md"
ROOT_README = REPO / "README.md"
AGENTS_PACKAGE = REPO / "python" / "lore_eden" / "agents"

#: The organisation gate's own numbers, restated so a violation fails a test
#: while the fix is cheap rather than refusing a push when it is a module split
#: (`gates/lore_eden_gates/py_organization_check.py:77-85`).
MAX_FILE_LINES = 1500
MAX_CLASS_LINES = 1000
MAX_INIT_LINES = 120

#: AC1. Eight modules, no ninth.
EXPECTED_MODULES = frozenset(
    {
        "__init__.py",
        "records.py",
        "protocols.py",
        "supervisor.py",
        "local.py",
        "container.py",
        "claims.py",
        "claim_stores.py",
    }
)

#: AC7. Exactly these, and no seventh — `returncode` included, as a property.
TURN_HANDLE_MEMBERS = frozenset(
    {"read_line", "write_line", "close_stdin", "drain_errors", "terminate", "returncode"}
)

#: AC9. Exactly these. `backend_id` is an attribute rather than a method, so it
#: is checked against the annotations rather than the functions.
EXECUTION_BACKEND_METHODS = frozenset(
    {"stage", "start", "owner_liveness", "sweep_admission", "sweep_authority"}
)

#: AC11. Words that would make a seam transport-specific. `proc` is in the list
#: because that is the name today's bridge uses for the leak this ticket removes.
FORBIDDEN_SEAM_NAMES = ("pid", "pgid", "popen", "proc", "container", "container_id",
                        "host", "image", "docker")


def package_modules() -> list[Path]:
    found = sorted(PACKAGE.rglob("*.py"))
    assert found, f"no modules under {PACKAGE} — the package was not created"
    return found


def module_names() -> list[str]:
    return sorted(path.name for path in package_modules())


def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def import_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def definitions(path: Path) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]:
    for node in ast.walk(tree(path)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node


def code_of(path: Path) -> str:
    """The module's source with every docstring and comment removed.

    A packaging assertion read off raw text fails on a docstring that explains
    the rule, which is a formatting assertion dressed up as a contract one.
    """
    parsed = tree(path)
    for node in ast.walk(parsed):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    body.pop(0)
    return ast.unparse(parsed)


def protocol_members(protocol: type) -> dict[str, object]:
    return {
        name: member
        for name, member in vars(protocol).items()
        if not name.startswith("_")
        and not isinstance(member, (classmethod, staticmethod))
    }


def _is_enum(node: ast.ClassDef) -> bool:
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id in ("Enum", "IntEnum", "StrEnum"):
            return True
        if isinstance(base, ast.Attribute) and base.attr in ("Enum", "IntEnum", "StrEnum"):
            return True
    return False


# --------------------------------------------------------------------------- #
# AC1, AC6 - the package and the house gates
# --------------------------------------------------------------------------- #


class TestThePackageHoldsEightModules:
    def test_it_holds_exactly_the_eight_modules_the_spec_names(self) -> None:
        """AC1. A ninth module is where a second spawner, a second liveness enum
        or a second identity token arrives, and each of those is a defect rather
        than a parallel implementation."""
        assert set(module_names()) == EXPECTED_MODULES

    def test_every_module_carries_a_docstring(self) -> None:
        for path in package_modules():
            assert ast.get_docstring(tree(path)), path.name

    @pytest.mark.parametrize("name", sorted(EXPECTED_MODULES))
    def test_no_module_exceeds_the_file_limit(self, name: str) -> None:
        """AC6."""
        lines = len((PACKAGE / name).read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_FILE_LINES, f"{name} is {lines} lines"

    @pytest.mark.parametrize("name", sorted(EXPECTED_MODULES))
    def test_no_class_exceeds_the_class_limit(self, name: str) -> None:
        for node in definitions(PACKAGE / name):
            if isinstance(node, ast.ClassDef) and node.end_lineno:
                span = node.end_lineno - node.lineno
                assert span <= MAX_CLASS_LINES, f"{name}:{node.name} is {span} lines"

    def test_the_barrel_stays_under_its_line_limit(self) -> None:
        lines = len((PACKAGE / "__init__.py").read_text(encoding="utf-8").splitlines())

        assert lines <= MAX_INIT_LINES, f"{lines} lines"

    def test_the_package_reaches_back_into_no_host_project(self) -> None:
        for path in package_modules():
            assert "loregarden" not in import_roots(path), path.name


# --------------------------------------------------------------------------- #
# AC2, AC3, AC4 - the vocabulary and where it lives
# --------------------------------------------------------------------------- #


class TestTheEnumsAndTheirHome:
    def test_every_enum_in_the_package_lives_in_records(self) -> None:
        """AC2. House style — `store/records.py`, `capacity/records.py`,
        `supervision/records.py` — and the enum-home gate computes a package's
        home from the enums a diff adds, so a package scattering them fails it
        (`gates/lore_eden_gates/py_organization_check.py:717-772`)."""
        homes: dict[str, list[str]] = {}
        for path in package_modules():
            for node in definitions(path):
                if isinstance(node, ast.ClassDef) and _is_enum(node):
                    homes.setdefault(path.name, []).append(node.name)

        assert sorted(homes) == ["records.py"], homes

    def test_timeout_kind_lives_in_records_with_its_values_unchanged(self) -> None:
        """AC3. Moving the enum's home is in scope; changing its member values is
        explicitly not — `runner/report.py:105` reads them and
        `environment.py:127` says it follows the same convention."""
        from lore_eden.execution.records import TimeoutKind

        assert TimeoutKind.__module__ == "lore_eden.execution.records"
        assert {member.name: member.value for member in TimeoutKind} == {
            "NONE": "none",
            "IDLE": "idle",
            "HARD": "hard",
        }
        assert issubclass(TimeoutKind, str)

    def test_timeout_kind_is_not_re_exported_from_the_agents_barrel(self) -> None:
        """AC3. The compatibility posture is **internal**: every caller is in this
        repository and is migrated in this change, so a barrel re-export to make
        the move invisible is the shim the posture forbids. `runner/report.py`
        imports it from `lore_eden.execution`."""
        import lore_eden.agents as agents

        assert "TimeoutKind" not in getattr(agents, "__all__", ())
        assert not hasattr(agents, "TimeoutKind")
        assert not hasattr(agents, "ProcessSupervisor")
        assert not hasattr(agents, "ProcessResult")

    def test_the_old_process_module_is_gone(self) -> None:
        """AC13/D7. Deleted, not kept as a re-export: a module that still exists
        is a second home for the timeout model."""
        assert not (AGENTS_PACKAGE / "process.py").exists()

        with pytest.raises(ImportError):
            __import__("lore_eden.agents.process")

    def test_the_exit_reason_enum_names_the_four_never_ran_shapes(self) -> None:
        """AC10. `ProcessResult`'s docstring already paid for the distinction
        between a refusal, a binary that is not there, an unreachable backend and
        a turn that was never started; collapsing them loses what a host acts on."""
        from lore_eden.execution.records import ExitReason

        names = {member.name for member in ExitReason}

        assert {"REFUSED", "NEVER_STARTED", "LOST", "CANCELLED"} <= names

    def test_records_imports_neither_a_process_nor_a_database(self) -> None:
        """AC4. A record that spawned would put the probe inside the value it
        describes; one that imported a driver would make every host that handles
        one install it."""
        roots = import_roots(PACKAGE / "records.py")

        assert not roots & {"subprocess", "signal", "multiprocessing", "socket"}
        assert not roots & {"sqlalchemy", "sqlmodel", "psycopg", "sqlite3", "django"}


# --------------------------------------------------------------------------- #
# AC5 - the turn is a value that can cross a host boundary
# --------------------------------------------------------------------------- #


class TestTheTurnIsAValueAndNotAHandle:
    def test_turn_spec_is_frozen(self) -> None:
        from lore_eden.execution.records import TurnSpec

        assert dataclasses.is_dataclass(TurnSpec)
        spec = a_spec()

        with pytest.raises((dataclasses.FrozenInstanceError, AttributeError, TypeError)):
            spec.turn_id = "forged"  # type: ignore[misc]

    def test_no_field_is_a_path_an_io_object_or_any(self) -> None:
        """AC5. This is the single change that would undo criterion 6 silently: a
        `Path` added "just for `cwd`" leaves every behavioural test green and the
        value uncrossable. `cwd` is a string the **backend** interprets, never a
        path the caller dereferences."""
        import collections.abc
        import io
        import pathlib

        from lore_eden.execution.records import TurnSpec

        hints = typing.get_type_hints(TurnSpec)
        assert hints, "TurnSpec declares no annotations to check"
        forbidden = (pathlib.Path, pathlib.PurePath, io.IOBase, typing.IO, typing.TextIO,
                     typing.BinaryIO)
        for name, annotation in hints.items():
            parts = (annotation, *typing.get_args(annotation))
            # Python 3.10 calls `Sequence[str]` a class; `issubclass` then raises.
            # Its origin is the class the alias stands for, so check that.
            origin = typing.get_origin(annotation) or annotation
            for part in parts:
                assert part not in forbidden, f"TurnSpec.{name} is {part!r}"
                assert part is not typing.Any, f"TurnSpec.{name} is Any"
            assert not (
                inspect.isclass(origin)
                and issubclass(origin, (pathlib.PurePath, io.IOBase))
            ), f"TurnSpec.{name} is {annotation!r}"
            assert not (
                inspect.isclass(origin)
                and issubclass(origin, collections.abc.Generator)
            ), f"TurnSpec.{name} is a generator"

    def test_it_round_trips_through_json_unchanged(self) -> None:
        """AC5. The claim is not "it has no Path in it" but "it crosses", and the
        only way to say that is to make it cross. `json`, not `pickle`: a pickle
        round trip proves nothing about a backend on another host."""
        from lore_eden.execution.records import TurnSpec

        spec = a_spec()
        encoded = json.dumps(spec_as_dict(spec))
        restored = TurnSpec(**json.loads(encoded))

        # Compared as data rather than with `==`: whether the round trip returns a
        # tuple or a list for `argv` is a normalisation choice this criterion does
        # not make, and asserting on it would pin something nothing asks for.
        assert spec_as_dict(restored) == spec_as_dict(spec)

    def test_the_payload_carries_text_rather_than_a_filename(self) -> None:
        """AC28/AC5. `InvocationRequest.prompt_file` was a **host path that became
        a child argv element** (`invocation.py:193-194`) — the shared-filesystem
        assumption criterion 6 is about. The prompt's *contents* travel instead."""
        from lore_eden.execution.records import TurnPayload

        hints = typing.get_type_hints(TurnPayload)
        assert hints
        for name, annotation in hints.items():
            for part in (annotation, *typing.get_args(annotation)):
                assert part is not typing.Any, f"TurnPayload.{name} is Any"
        payload = TurnPayload(files={"system-prompt": "be brief"})

        assert json.loads(json.dumps(dict(payload.files))) == {"system-prompt": "be brief"}


# --------------------------------------------------------------------------- #
# AC7-AC12 - the two protocols
# --------------------------------------------------------------------------- #


class TestTheTurnHandleSeam:
    def test_it_declares_exactly_the_six_members_the_spec_fixes(self) -> None:
        """AC7. Exactly, not at least: a seventh member is where a backend-specific
        escape hatch (`.proc`, `.container_id`) arrives, and the whole point of the
        seam is that the layer above cannot reach one."""
        from lore_eden.execution.protocols import TurnHandle

        declared = set(protocol_members(TurnHandle))

        assert declared == TURN_HANDLE_MEMBERS

    def test_read_line_takes_a_timeout_and_answers_a_line_or_a_sentinel(self) -> None:
        """AC8/D5. One method with two sentinels: `""` for nothing within the
        timeout and `None` for end-of-stream. Two methods, or a second attribute,
        would be something to race against the read."""
        from lore_eden.execution.protocols import TurnHandle

        hints = typing.get_type_hints(TurnHandle.read_line)

        assert hints["timeout"] is float
        assert hints["return"] == str | None

    def test_the_convention_is_written_down_where_an_implementer_reads_it(self) -> None:
        """AC8. The signature `str | None` cannot distinguish "" from a line, so
        the meaning of each of the three answers has to be stated. A later backend
        reading only the type would return `None` for a timeout and make every
        idle budget fire as an end-of-stream."""
        from lore_eden.execution.protocols import TurnHandle

        doc = " ".join((TurnHandle.read_line.__doc__ or "").split()).lower()

        assert "end" in doc, doc
        assert "timeout" in doc or "nothing arrived" in doc, doc

    def test_write_line_answers_whether_it_sent_rather_than_raising(self) -> None:
        """AC12. `PermissionBridge._flush`'s docstring already records the reason:
        a process that died between the request and the answer must not raise out
        of the read loop, because a `BrokenPipeError` on top of a failed run
        reports the wrong cause."""
        from lore_eden.execution.protocols import TurnHandle

        hints = typing.get_type_hints(TurnHandle.write_line)

        assert hints["text"] is str
        assert hints["return"] is bool

    def test_returncode_is_a_property_rather_than_a_field(self) -> None:
        """AC7. A container's exit code is not known until `docker inspect` is
        asked, and a field would have to be filled in by a writer the protocol
        does not name."""
        from lore_eden.execution.protocols import TurnHandle

        member = vars(TurnHandle)["returncode"]

        assert isinstance(member, property)
        assert typing.get_type_hints(member.fget)["return"] == int | None


class TestTheBackendSeam:
    def test_it_declares_exactly_the_six_members_the_spec_fixes(self) -> None:
        """AC9."""
        from lore_eden.execution.protocols import ExecutionBackend

        methods = {
            name for name, member in protocol_members(ExecutionBackend).items()
            if inspect.isfunction(member)
        }

        assert methods == EXECUTION_BACKEND_METHODS
        assert "backend_id" in typing.get_type_hints(ExecutionBackend)

    def test_it_is_a_protocol_rather_than_a_base_class(self) -> None:
        """AC9. A host's own backend satisfies it structurally; a base class would
        make `lore_eden` a dependency of the thing being plugged in."""
        from lore_eden.execution.protocols import ExecutionBackend

        assert typing.Protocol in ExecutionBackend.__mro__ or getattr(
            ExecutionBackend, "_is_protocol", False
        )

    def test_owner_liveness_answers_the_supervision_packages_own_value(self) -> None:
        """AC37/AC39. Not a second three-valued enum: `lore_eden/supervision/`
        already ships the owner-dead proof, built and tested
        (lor-shared-groundwork-145). A parallel one here is a defect."""
        from lore_eden.execution.protocols import ExecutionBackend
        from lore_eden.supervision.records import LivenessAnswer

        hints = typing.get_type_hints(ExecutionBackend.owner_liveness)

        assert hints["return"] is LivenessAnswer

    def test_sweep_admission_answers_a_context_manager_of_a_bool(self) -> None:
        """AC40/AC41. A context manager, so a sweeper that was admitted gives the
        admission back even when it fails — and a bool, so the refused sweeper's
        normal path is "it said no" rather than an exception."""
        from lore_eden.execution.protocols import ExecutionBackend

        hints = typing.get_type_hints(ExecutionBackend.sweep_admission)
        annotation = hints["return"]

        assert bool in typing.get_args(annotation), annotation


class TestNothingInTheSeamsNamesATransport:
    def test_no_member_takes_or_returns_anything_transport_shaped(self) -> None:
        """AC11. Resolved hints and parameter names, not source text: with
        `from __future__ import annotations` every annotation is a string, and a
        textual check is fooled by an alias."""
        from lore_eden.execution import protocols

        checked = 0
        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in protocol_members(member).items():
                function = method.fget if isinstance(method, property) else method
                if not inspect.isfunction(function):
                    continue
                checked += 1
                hints = typing.get_type_hints(function, include_extras=False)
                for parameter in hints:
                    assert parameter.lower() not in FORBIDDEN_SEAM_NAMES, (
                        f"{name}.{method_name} takes {parameter}"
                    )
                for annotation in hints.values():
                    for part in (annotation, *typing.get_args(annotation)):
                        module = getattr(part, "__module__", "")
                        assert module != "subprocess", (
                            f"{name}.{method_name} mentions {part!r}"
                        )

        assert checked >= 10, "the protocol surface shrank; this check stopped reaching it"

    def test_no_signature_leans_on_any_to_dodge_the_check(self) -> None:
        """AC11, and the one assertion that makes criterion 5 falsifiable.
        `-> Sequence[Any]` or `proc: Any` satisfies every other check here while
        saying nothing — and `Any` is not hypothetical: it is what `bridge.py:153`
        and `bridge.py:216` use today."""
        from lore_eden.execution import protocols

        for name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in protocol_members(member).items():
                function = method.fget if isinstance(method, property) else method
                if not inspect.isfunction(function):
                    continue
                hints = typing.get_type_hints(function)
                for parameter, annotation in hints.items():
                    assert typing.Any not in (annotation, *typing.get_args(annotation)), (
                        f"{name}.{method_name}({parameter}) is Any"
                    )

    def test_protocols_imports_records_at_module_scope(self) -> None:
        """AC11. Under a `TYPE_CHECKING`-only import `get_type_hints` raises
        `NameError`, and every test above it errors instead of failing — a
        green-to-error change a reader mistakes for a broken harness."""
        parsed = tree(PACKAGE / "protocols.py")

        imports_records = [
            node
            for node in parsed.body
            if isinstance(node, ast.ImportFrom)
            and (node.module or "").startswith("lore_eden.execution.records")
        ]
        assert imports_records, "protocols.py does not import records at module scope"

        guarded = [
            node
            for node in ast.walk(parsed)
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test)
        ]
        assert guarded == [], "records is imported under TYPE_CHECKING"

    def test_resolving_every_hint_in_the_module_does_not_raise(self) -> None:
        """The same claim from the other side, so the reason survives a reader who
        thinks the import is unused."""
        from lore_eden.execution import protocols

        for _name, member in vars(protocols).items():
            if not inspect.isclass(member) or member.__module__ != protocols.__name__:
                continue
            for method_name, method in protocol_members(member).items():
                function = method.fget if isinstance(method, property) else method
                if inspect.isfunction(function):
                    typing.get_type_hints(function)  # must not raise
                    assert method_name


# --------------------------------------------------------------------------- #
# AC14, AC30, AC39 - what the package has no way of doing
# --------------------------------------------------------------------------- #


class TestWhatMayReachAProcess:
    def test_exactly_one_module_imports_subprocess(self) -> None:
        """AC14. `local.py` is the only module permitted to spawn. Asserted as its
        own case rather than lumped in with `signal`: the capacity suite's idiom
        (`test_capacity_packaging.py:139-145`) puts both in one spawner set, and a
        single set assertion passes with both in one module."""
        spawners = {
            path.name
            for path in package_modules()
            if import_roots(path) & {"subprocess", "multiprocessing"}
        }

        assert spawners == {"local.py"}

    def test_only_the_container_module_builds_docker_argv(self) -> None:
        """AC14. The other half of the pairing: `container.py` knows the docker
        CLI and imports no `subprocess`, so the two capabilities are never in one
        module. Read off the code with docstrings stripped, so the modules that
        *explain* the rule do not fail it."""
        offenders = {
            path.name for path in package_modules() if "docker" in code_of(path).lower()
        }

        assert offenders == {"container.py"}
        assert "subprocess" not in import_roots(PACKAGE / "container.py")

    def test_no_module_imports_atexit_or_signal(self) -> None:
        """AC30. Criterion 7 forbids a recovery that depends on a shutdown hook: a
        host killed with `SIGKILL` runs neither, and a claim that only survives a
        tidy exit is a claim that is absent exactly when it is needed."""
        for path in package_modules():
            roots = import_roots(path)
            assert "atexit" not in roots, path.name
            assert "signal" not in roots, path.name

    def test_no_claim_is_cleared_from_a_finally_block(self) -> None:
        """AC30. The other half, and the one a reviewer misses: a `finally` runs on
        an exception but not on a `SIGKILL`, so clearing there produces a claim
        that is reliably absent on the tidy failures and reliably present on the
        ones recovery exists for — the inverse of what is wanted."""
        offenders: list[str] = []
        for path in package_modules():
            for node in ast.walk(tree(path)):
                if not isinstance(node, ast.Try) or not node.finalbody:
                    continue
                body = "\n".join(ast.unparse(statement) for statement in node.finalbody)
                if any(verb in body for verb in ("clear", "release", "unlink", "remove")):
                    offenders.append(f"{path.name}:{node.lineno}")

        assert offenders == [], f"a claim is cleared in a finally block at {offenders}"

    def test_nothing_substitutes_pidfd_open_for_the_identity_token(self) -> None:
        """AC39. `supervision/identity.py`'s docstring records why: `pidfd_open`
        resolves a pid at call time and returns an fd to the *new* process for a
        recycled pid, so its reuse-immunity holds only for an fd held
        continuously — which a sweeper reading a persisted claim does not have."""
        for path in package_modules():
            assert "pidfd" not in code_of(path), path.name

    def test_the_package_defines_no_second_liveness_enum(self) -> None:
        """AC39. A parallel three-valued liveness enum is a defect, not a second
        implementation: `supervision.records.Liveness` is the one, and a token
        minted against one vocabulary and read against another answers `DEAD` on
        a live owner."""
        from lore_eden.supervision.records import Liveness

        for path in package_modules():
            for node in definitions(path):
                if not (isinstance(node, ast.ClassDef) and _is_enum(node)):
                    continue
                assert "liveness" not in node.name.lower(), f"{path.name}:{node.name}"

        from lore_eden.execution import records

        for name, member in vars(records).items():
            if inspect.isclass(member) and issubclass(member, enum.Enum):
                values = {str(item.value) for item in member}
                assert values != {item.value for item in Liveness}, name

    def test_importing_the_package_starts_no_process(self) -> None:
        """AC44's import half, measured in a fresh interpreter: an earlier test in
        a shared pytest process has already imported plenty and would mask it."""
        probe = (
            "import lore_eden.execution\n"
            "import sys\n"
            "print('ok' if 'lore_eden.execution.records' in sys.modules else 'missing')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )

        assert result.stdout.strip() == "ok"
        assert result.stderr == ""


# --------------------------------------------------------------------------- #
# AC45 - the walkthrough, and the two examples that would otherwise lie
# --------------------------------------------------------------------------- #


class TestTheReadmeTeachesTheThingsOnlyTheTestsWouldOtherwiseSay:
    def test_the_python_readme_gains_a_heading_naming_the_execution_backend(self) -> None:
        """AC45. A heading, not a mention: the closing audit of the first
        milestone found a README snippet that had never been run, so anything the
        front page claims is a test somewhere."""
        headings = [
            line
            for line in PYTHON_README.read_text(encoding="utf-8").splitlines()
            if line.startswith("#")
        ]

        assert any("execution" in line.lower() for line in headings), headings

    def test_the_walkthrough_names_every_module_a_reader_has_to_find(self) -> None:
        readme = PYTHON_README.read_text(encoding="utf-8")

        for module in ("records", "protocols", "supervisor", "local", "container",
                       "claims", "claim_stores"):
            assert f"`{module}`" in readme, f"the walkthrough does not mention {module}"

    def test_a_reader_learns_the_three_things_the_tests_would_otherwise_hold(self) -> None:
        """AC45. Why the claim precedes the start, why recovery is at-least-once,
        and that durability covers process death but not power loss. Each is a
        thing a host gets wrong by assuming the comfortable answer."""
        readme = " ".join(PYTHON_README.read_text(encoding="utf-8").split()).lower()

        assert "at-least-once" in readme
        assert "before the turn starts" in readme
        assert "process death" in readme
        assert "power loss" in readme
        assert "idempotent" in readme

    def test_the_stale_process_supervisor_examples_are_gone(self) -> None:
        """AC45. `python/README.md:325-358` and the root `README.md:130-132` name
        types that no longer exist. Left alone they document a type that is gone,
        which is worse than no example."""
        for readme in (PYTHON_README, ROOT_README):
            text = readme.read_text(encoding="utf-8")
            assert "ProcessSupervisor" not in text, readme.name
            assert "ProcessResult" not in text, readme.name
            assert "agents.process" not in text, readme.name

    def test_no_new_markdown_file_was_added_for_it(self) -> None:
        """AC45. The walkthrough edits `python/README.md`. A new file is how a
        walkthrough nobody reads gets written."""
        found = sorted(
            path.name
            for path in (REPO / "python").glob("*.md")
            if path.name != "README.md"
        )

        assert found == [], found


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def a_spec(**overrides):
    from lore_eden.execution.records import TurnSpec

    fields = {
        "turn_id": "turn-1",
        "argv": ("/bin/echo", "hi"),
        "cwd": "/work",
        "idle_timeout": 1.0,
        **overrides,
    }
    return TurnSpec(**fields)


def spec_as_dict(spec) -> dict:
    """The spec as plain JSON data, with tuples and mappings made concrete.

    Deliberately written here rather than assumed to exist on the value: AC5 asks
    that the record *be* JSON-serializable, not that it ship a serializer, and a
    test that called `spec.to_json()` would be satisfied by one that flattened a
    `Path` on the way out.
    """
    plain: dict[str, object] = {}
    for item in dataclasses.fields(spec):
        value = getattr(spec, item.name)
        if isinstance(value, tuple):
            value = list(value)
        elif isinstance(value, dict):
            value = dict(value)
        elif hasattr(value, "items"):
            value = dict(value.items())
        plain[item.name] = value
    return plain
