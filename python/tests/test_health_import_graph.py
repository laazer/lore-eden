"""What `lore_eden.mcp.servers.health` is allowed to drag into memory.

Every measurement here runs a **fresh interpreter**. That is not fastidiousness:
`sys.modules` inside a pytest process already holds most of this package, so an
in-process assertion about what an import loads is unfalsifiable — it would pass
no matter how wide the graph got. A subprocess is the only place the question
has an answer.

The rule the ticket exists to install: an import-graph constraint cannot be
written as an import *style* rule. `lor-shared-groundwork-184` wrote
"import the submodule, never the package" and it bought nothing, because
importing a submodule executes its package `__init__` first. So the constraint
is written here as a measurement that can be red.

Criterion ids (AC1-AC11) refer to this ticket's acceptance criteria,
`lor-shared-groundwork-187`.

Two criteria are deliberately absent. AC7 and AC10 are claims about the *shape
of the diff* ("edited only in their import statements", "no assertion
weakened") rather than about behaviour; nothing a test asserts at runtime can
distinguish an edited assertion from an original one, and the testing and
review stages read the diff. The parts of AC10 that are behaviour — the named
test files passing — are those files' own job.
"""

from __future__ import annotations

import ast
import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import lore_eden
import pytest
from source_literals import code_string_literals, parse_module

PACKAGE_ROOT = Path(lore_eden.__file__).resolve().parent
PYTHON_ROOT = PACKAGE_ROOT.parent
REPO_ROOT = PYTHON_ROOT.parent
GATES_ROOT = REPO_ROOT / "gates"
PYTHON_README = PYTHON_ROOT / "README.md"

#: Generous: the fresh interpreter imports httpx, pydantic and sqlmodel, and a
#: loaded machine is not a failing one. A hang still fails rather than wedging.
PROBE_TIMEOUT = 120.0

#: Directories whose contents are built rather than written, so a hit inside one
#: is a stale artifact and not a reference anybody maintains.
_GENERATED_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "node_modules",
    }
)

#: AC2. The whole of it, spelled out: a set with a name missing is a budget, and
#: a budget tells you a module arrived without telling you which one.
EXPECTED_HEALTH_GRAPH = frozenset(
    {
        "lore_eden",
        "lore_eden.env_names",
        "lore_eden.environment",
        "lore_eden.git",
        "lore_eden.mcp",
        "lore_eden.mcp.protocol",
        "lore_eden.mcp.servers",
        "lore_eden.mcp.servers.health",
        "lore_eden.mcp.servers.models",
        "lore_eden.mcp.servers.registry",
        "lore_eden.mcp.tools",
        "lore_eden.mcp.transports",
        "lore_eden.timestamps",
    }
)

#: AC3. Every name the sanitizer leaf owns, and owns alone.
SANITIZER_NAMES = (
    "CI_SIGNAL_KEYS",
    "CREDENTIAL_KEYWORDS",
    "CredentialMode",
    "DEFAULT_BOUNDARY_KEYS",
    "EnvironmentPolicy",
    "GIT_BOUNDARY_KEYS",
    "GIT_BOUNDARY_PREFIXES",
    "PROTECTED_SYSTEM_KEYS",
    "PROTECTED_SYSTEM_PREFIXES",
    "SanitizedEnvironment",
    "credential_mode_from_environment",
    "sanitize_environment",
)

#: AC9. The five the `lore_eden.agents` package facade is required to keep.
FACADE_NAMES = (
    "CredentialMode",
    "EnvironmentPolicy",
    "SanitizedEnvironment",
    "credential_mode_from_environment",
    "sanitize_environment",
)

# The dotted path this ticket retires, and the file path spelling of the same
# module. Assembled from pieces on purpose: written whole, either one would be
# found by `test_the_retired_import_path_appears_nowhere` in this very file, and
# the test would fail on itself forever.
_RETIRED_DOTTED = "lore_eden.agents" + "." + "environment"
_RETIRED_PATH = "lore_eden/agents" + "/" + "environment"


# --------------------------------------------------------------------------- #
# Measuring, and reading the tree
# --------------------------------------------------------------------------- #


@functools.cache
def loaded_lore_eden_modules(target: str) -> frozenset[str]:
    """The `lore_eden*` keys in a fresh interpreter's `sys.modules` after `target`.

    Cached per target because the measurement is a pure function of the source
    tree and the subprocess is the expensive part; no test here edits a file.

    `PYTHONPATH` is dropped and `cwd` is the package's own parent, so the
    measurement is of this checkout rather than of whatever the caller's shell
    had on the path.
    """
    script = (
        "import json, sys\n"
        f"__import__({target!r})\n"
        "import lore_eden\n"
        "print(json.dumps({"
        '"origin": lore_eden.__file__, "modules": sorted('
        'k for k in sys.modules if k == "lore_eden" or k.startswith("lore_eden.")'
        ")}))\n"
    )
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)

    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=env,
        timeout=PROBE_TIMEOUT,
        # Read back below with a message that names the target; `check=True`
        # would raise before the stderr could be reported.
        check=False,
    )

    assert proc.returncode == 0, (
        f"a fresh interpreter could not import {target}:\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    # The last line only: a warning printed to stdout by something on the path
    # should not be read as the measurement.
    measured = json.loads(proc.stdout.strip().splitlines()[-1])

    # The measurement is worthless if it was taken of another copy of the
    # package. The editable install in this checkout binds `lore_eden` to an
    # absolute path through a `sys.meta_path` finder, and a non-editable install
    # would put a whole second tree on the subprocess's path; either way an
    # import-graph assertion about a tree nobody edited passes while the tree
    # under review stays wide. `cwd` is set above to make the local copy win —
    # this is the check that it did.
    origin = Path(measured["origin"]).resolve()
    expected_origin = PACKAGE_ROOT / "__init__.py"
    assert origin == expected_origin, (
        f"the fresh interpreter importing {target} resolved lore_eden to "
        f"{origin}, not to this checkout's {expected_origin}; every graph "
        "measurement here would be of the wrong tree"
    )

    return frozenset(measured["modules"])


def package_sources() -> list[Path]:
    """Every `.py` file under `lore_eden/`, build artifacts excluded."""
    return sorted(
        path
        for path in PACKAGE_ROOT.rglob("*.py")
        if not _GENERATED_DIRS.intersection(path.parts)
    )


def relative(path: Path) -> str:
    """A path as a failure message should spell it: relative to the repo root."""
    return str(path.relative_to(REPO_ROOT))


#: Statements that hold more module-level statements without opening a new
#: scope. A name bound inside one is bound on the module.
_BLOCK_STATEMENTS = tuple(
    node
    for node in (
        ast.If,
        ast.Try,
        getattr(ast, "TryStar", ast.Try),
        ast.With,
        ast.AsyncWith,
        ast.For,
        ast.AsyncFor,
        ast.While,
    )
)


def module_level_definitions(tree: ast.Module) -> set[str]:
    """Names this module *defines* at module level — not names it imports.

    The distinction is the point of AC3 and AC8: a class statement is a
    definition site, a `from ... import` is a binding, and only the first may
    exist twice in one tree without something having forked.

    Module-level `if`/`try`/`with`/loop bodies count, because a name bound
    inside one is bound on the module. Read from `tree.body` alone, a forked
    `class EnvironmentPolicy` under `if not TYPE_CHECKING:` — two lines of
    indentation — would be invisible to every check here, which is a second
    definition site hidden by the thing that makes it look careful. Function
    and class bodies are *not* descended into: a name defined in one is local
    to it and is no definition site for this package.
    """
    names: set[str] = set()

    def visit(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                names.update(
                    target.id for target in node.targets if isinstance(target, ast.Name)
                )
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, _BLOCK_STATEMENTS):
                for attr in ("body", "orelse", "finalbody"):
                    visit(getattr(node, attr, None) or [])
                for handler in getattr(node, "handlers", None) or []:
                    visit(handler.body)

    visit(tree.body)
    return names


def absolute_import_module(node: ast.ImportFrom, source: Path) -> str:
    """The dotted module an `ImportFrom` names, relative spellings resolved.

    `from ..environment import X` inside `lore_eden/agents/` names the same
    module as `from lore_eden.environment import X`, and a check that compared
    `node.module` to the absolute string would call the relative spelling an
    absent import — a red test over a correct tree, which is the failure mode
    that gets a test deleted rather than read.
    """
    if not node.level:
        return node.module or ""

    parts = list(source.resolve().relative_to(PACKAGE_ROOT.parent).parts)
    package = parts[:-1]
    climb = node.level - 1
    package = package[: len(package) - climb] if climb else package
    return ".".join(package + ([node.module] if node.module else []))


def imported_from(tree: ast.Module, module: str, source: Path) -> set[str]:
    """The names bound by `from <module> import ...` anywhere in the tree.

    `source` is the file the tree was parsed from, so a relative import can be
    resolved to the module it actually names.
    """
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and absolute_import_module(
            node, source
        ) == module:
            bound.update(alias.asname or alias.name for alias in node.names)
    return bound


def _string_elements(value: ast.expr) -> set[str]:
    """The string constants of a sequence literal, through `+` concatenation."""
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        return {
            element.value
            for element in value.elts
            if isinstance(element, ast.Constant) and isinstance(element.value, str)
        }
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return _string_elements(value.left) | _string_elements(value.right)
    return set()


def declared_all(tree: ast.Module) -> set[str]:
    """Every name a module publishes in `__all__`, however it is assembled.

    `__all__ = _BASE + ["sanitize_environment"]` and a later `__all__ += [...]`
    each publish a name. Reading only the first plain assignment's list, a
    module that re-exports through either spelling reads as clean — and
    "assemble the list in two statements" is a one-line move away from any
    check that does.
    """
    published: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in node.targets
        ):
            published |= _string_elements(node.value)
        elif (
            isinstance(node, ast.AugAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        ):
            published |= _string_elements(node.value)
    return published


# The modules under test are imported inside the test bodies. Two of them do not
# exist yet, and a module-level import of a missing module is a collection
# error for the whole file — which would take the criteria that *are* satisfied
# down with it and report one error where there are several distinct failures.


def env_names_module():
    """`lore_eden.env_names` — AC4's leaf."""
    import lore_eden.env_names as module

    return module


def environment_module():
    """`lore_eden.environment` — AC3's leaf."""
    import lore_eden.environment as module

    return module


def registry_module():
    """`lore_eden.instances.registry` — AC5's other end."""
    import lore_eden.instances.registry as module

    return module


def health_module():
    import lore_eden.mcp.servers.health as module

    return module


def agents_package():
    import lore_eden.agents as module

    return module


def boundary_names() -> tuple[str, str]:
    """The two boundary variable names, read from the leaf that owns them.

    Restated as literals here, this test would pass while the leaf defined a
    third name — which is the drift the whole rule exists to prevent,
    reproduced inside its own check.
    """
    names = env_names_module()
    return names.ENV_INSTANCE_ID, names.ENV_REGISTRY_DIR


# --------------------------------------------------------------------------- #
# AC1 - the heavy packages are absent
# --------------------------------------------------------------------------- #


def test_the_heavy_packages_are_absent_from_healths_graph() -> None:
    """AC1. The three families 184 pulled in, named one at a time on failure.

    `lore_eden.agents` is matched exactly as well as by prefix: the package
    module itself is the edge that costs the whole subtree, and a check written
    only as `startswith("lore_eden.agents.")` would miss it.
    """
    loaded = loaded_lore_eden_modules("lore_eden.mcp.servers.health")

    offenders = sorted(
        key
        for key in loaded
        if key == "lore_eden.agents"
        or key.startswith(
            ("lore_eden.agents.", "lore_eden.instances.", "lore_eden.supervision.")
        )
    )

    assert offenders == [], (
        "importing lore_eden.mcp.servers.health loaded "
        f"{len(offenders)} module(s) from agents/instances/supervision: {offenders}"
    )


def test_the_probe_can_see_the_keys_it_is_supposed_to_catch() -> None:
    """The control for AC1. A measurement that saw nothing would also be green.

    If the probe silently returned an empty set — a swallowed error, a changed
    output format — every absence assertion above would pass for the wrong
    reason. So: ask it about the two keys AC1 forbids, at a target that
    certainly loads them, and insist it reports them.

    Each target *is* the key it is asked about, which is what makes this control
    structure-independent. Written as "importing `lore_eden.agents` must show
    something under `lore_eden.instances.`" it would have been red the moment
    this ticket landed — narrowing the sanitizer's graph takes the agents
    package's only edge to `instances` with it — and a control that fails on
    the change it exists to guard gets deleted, taking every absence assertion
    with it. For the same reason both targets are modules this ticket does not
    create: a control that cannot run until the implementation lands is no
    control over the implementation.
    """
    agents = loaded_lore_eden_modules("lore_eden.agents")
    assert "lore_eden.agents" in agents

    instances = loaded_lore_eden_modules("lore_eden.instances.registry")
    assert any(key.startswith("lore_eden.instances.") for key in instances)


def test_the_probe_fails_loudly_when_the_import_does_not_work() -> None:
    """The other half of the control: an error is not an empty set.

    `subprocess.run` is called with `check=False`, so a target that cannot be
    imported returns a process whose stdout is empty. If that were read as a
    measurement, "no modules loaded" would satisfy every absence assertion in
    this file at once — the single green-for-the-wrong-reason that would make
    the whole suite decorative.
    """
    with pytest.raises(AssertionError, match="could not import"):
        loaded_lore_eden_modules("lore_eden.no_such_module_exists_here")


def test_the_expected_graph_never_re_admits_a_heavy_family() -> None:
    """AC1 over AC2's own data, so the pin cannot be widened into a shrug.

    `EXPECTED_HEALTH_GRAPH` is the one place a future change could make
    `test_the_health_graph_is_exactly_the_expected_thirteen_modules` green by
    writing the arrival down instead of removing it — and the message on that
    assertion invites exactly that for a deliberate arrival. This says which
    arrivals may never be written down: the three families AC1 names.
    """
    offenders = sorted(
        key
        for key in EXPECTED_HEALTH_GRAPH
        if key == "lore_eden.agents"
        or key.startswith(
            ("lore_eden.agents.", "lore_eden.instances.", "lore_eden.supervision.")
        )
    )

    assert offenders == [], (
        "EXPECTED_HEALTH_GRAPH admits modules AC1 forbids outright: "
        f"{offenders}. A widening of health's graph into agents, instances or "
        "supervision is the defect this ticket exists to fix, not a line to "
        "add to the expected set"
    )


def test_the_measurements_are_taken_against_a_source_checkout() -> None:
    """The premise of every source assertion below, asserted once.

    `relative()`, the repo-wide literal walk and AC8's byte scan are all
    rooted at `lore_eden.__file__`'s grandparent. Imported from an installed
    copy rather than from this checkout, `GATES_ROOT` would simply not exist,
    `rglob` over it would yield nothing, and AC8 would be green over a tree it
    never read — a vacuous pass is the one failure mode a scan cannot report
    about itself.
    """
    assert (PYTHON_ROOT / "pyproject.toml").is_file(), (
        f"{PYTHON_ROOT} is not this project's `python/` directory; lore_eden "
        "is being imported from somewhere other than this checkout"
    )
    assert PYTHON_README.is_file()
    assert GATES_ROOT.is_dir(), f"{GATES_ROOT} does not exist"

    scanned = {path.name for path in scannable_files(GATES_ROOT)}
    assert "py_organization_check.py" in scanned, (
        "the AC8 scan walked gates/ and did not find a file that is certainly "
        f"there; it is reading the wrong tree or excluding too much: {sorted(scanned)[:20]}"
    )


# --------------------------------------------------------------------------- #
# AC2 - the whole graph is pinned
# --------------------------------------------------------------------------- #


def test_the_health_graph_is_exactly_the_expected_thirteen_modules() -> None:
    """AC2. The symmetric difference, so an added import names itself.

    An assertion on the *count* would say the graph widened. This one says
    which module arrived, which is the difference between a test that fails and
    a test that helps.
    """
    loaded = loaded_lore_eden_modules("lore_eden.mcp.servers.health")

    arrived = sorted(loaded - EXPECTED_HEALTH_GRAPH)
    departed = sorted(EXPECTED_HEALTH_GRAPH - loaded)

    assert loaded == EXPECTED_HEALTH_GRAPH, (
        f"health's import graph is {len(loaded)} module(s), expected "
        f"{len(EXPECTED_HEALTH_GRAPH)}.\n"
        f"  arrived unexpectedly: {arrived}\n"
        f"  expected but absent:  {departed}\n"
        "If an arrival is deliberate, widen EXPECTED_HEALTH_GRAPH in the same "
        "change and say why — do not delete this assertion."
    )


# --------------------------------------------------------------------------- #
# AC3 - lore_eden/environment.py is the sanitizer's only home, and a leaf
# --------------------------------------------------------------------------- #


def test_the_sanitizer_leaf_exists_and_the_old_home_is_gone() -> None:
    """AC3. A move, not a copy: the old module is deleted, not left re-exporting."""
    assert (PACKAGE_ROOT / "environment.py").is_file()

    old_home = PACKAGE_ROOT / "agents" / "environment.py"
    assert not old_home.exists(), (
        f"{relative(old_home)} still exists; AC3 and AC8 want the module moved, "
        "not shadowed by a compatibility stub"
    )


def test_nothing_answers_to_the_retired_module_name() -> None:
    """AC3 and AC8. Asked of the import system, not of one filename.

    `agents/environment.py` being gone is checked above as a path. A package —
    `agents/environment/__init__.py` — is a different path and the *same*
    importable module, so an import of the retired dotted path keeps
    working through it. That is the backward-compatibility shim AC8 refuses,
    wearing the one shape the file check cannot see; measured, a star-importing
    stub in that position passes every other assertion in this file.

    Asked in a fresh interpreter because this process may already hold the
    module from an earlier test, and `find_spec` consults a cached parent
    package's `__path__`.
    """
    probe = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.find_spec({_RETIRED_DOTTED!r})\n"
        "print(getattr(spec, 'origin', None) or '')\n"
    )
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        cwd=PYTHON_ROOT,
        env=env,
        timeout=PROBE_TIMEOUT,
        check=False,
    )

    # A missing module raises ModuleNotFoundError from find_spec when a *parent*
    # is absent, and returns None when the parent is there and the child is not.
    # Either is the answer this test wants; a zero exit with an origin is not.
    if proc.returncode != 0:
        assert "ModuleNotFoundError" in proc.stderr, (
            f"the probe for {_RETIRED_DOTTED} failed for an unexpected reason:\n"
            f"{proc.stderr}"
        )
        return

    origin = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    assert origin == "", (
        f"{_RETIRED_DOTTED} is still importable, from {origin}; a module in "
        "that position is a compatibility shim however it is spelled on disk"
    )


def test_the_leaf_is_the_single_definition_site_of_every_sanitizer_name() -> None:
    """AC3. Walked repo-wide, so a second definition anywhere is caught.

    Imports are not definitions, so the `lore_eden.agents` facade of AC9 and the
    three consumers that use the names are all free here. A `class
    EnvironmentPolicy` in a second module is not.
    """
    expected = PACKAGE_ROOT / "environment.py"
    definitions = {
        path: module_level_definitions(parse_module(path)) for path in package_sources()
    }

    wrong_home = {
        name: sorted(
            relative(path) for path, defined in definitions.items() if name in defined
        )
        for name in SANITIZER_NAMES
    }
    broken = {
        name: sites
        for name, sites in wrong_home.items()
        if sites != [relative(expected)]
    }

    assert broken == {}, (
        "each sanitizer name must be defined in "
        f"{relative(expected)} and nowhere else; found: {broken}"
    )


def test_importing_the_sanitizer_leaf_loads_four_modules() -> None:
    """AC3. The leaf is a leaf — which is what the whole ticket turns on.

    A "leaf" placed *inside* a heavy package would be no leaf at all: importing
    it executes that package's `__init__` first. `lore_eden/__init__.py` holds a
    docstring and a version string, and that is the load-bearing fact.
    """
    loaded = loaded_lore_eden_modules("lore_eden.environment")

    assert loaded == {
        "lore_eden",
        "lore_eden.env_names",
        "lore_eden.environment",
        "lore_eden.git",
    }, f"lore_eden.environment is not a leaf; it loaded {sorted(loaded)}"


# --------------------------------------------------------------------------- #
# AC4 - lore_eden/env_names.py owns the two boundary names, repo-wide
# --------------------------------------------------------------------------- #


def test_the_env_names_leaf_imports_nothing_from_this_package() -> None:
    """AC4. Nothing from `lore_eden`, absolute or relative — the bottom of the graph."""
    source = PACKAGE_ROOT / "env_names.py"
    assert source.is_file()

    tree = parse_module(source)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            offenders.extend(
                alias.name
                for alias in node.names
                if alias.name == "lore_eden" or alias.name.startswith("lore_eden.")
            )
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                offenders.append(f"relative import, level {node.level}")
            elif node.module and (
                node.module == "lore_eden" or node.module.startswith("lore_eden.")
            ):
                offenders.append(node.module)

    assert offenders == [], f"{relative(source)} imports from lore_eden: {offenders}"


def test_importing_the_env_names_leaf_loads_only_itself() -> None:
    """AC4. Two modules: the package's own `__init__` and the leaf."""
    loaded = loaded_lore_eden_modules("lore_eden.env_names")

    assert loaded == {
        "lore_eden",
        "lore_eden.env_names",
    }, f"lore_eden.env_names is not a leaf; it loaded {sorted(loaded)}"


def test_the_env_names_leaf_actually_writes_the_two_literals() -> None:
    """AC4's premise. Somewhere has to spell them, and it is this file.

    Without this, `test_no_other_module_writes_a_boundary_name_as_a_literal`
    would be green over a tree where the names had been spelled nowhere at all,
    or built by concatenation to dodge the rule.
    """
    literals = set(code_string_literals(parse_module(PACKAGE_ROOT / "env_names.py")))
    instance_id, registry_dir = boundary_names()

    assert {instance_id, registry_dir} <= literals


def test_exactly_one_module_is_named_env_names() -> None:
    """AC4's exemption is matched by filename, so the filename must be unique.

    AC4 asks for the exemption by filename on purpose — a path-identity
    comparison passes vacuously the day the leaf moves. The cost is that a
    *second* `env_names.py` anywhere in the tree inherits the exemption:
    measured, `lore_eden/instances/env_names.py` restating both literals passes
    the repo-wide literal rule below. So the exemption is kept by filename and
    the filename is pinned to one file.
    """
    named = sorted(
        relative(path) for path in package_sources() if path.name == "env_names.py"
    )

    assert named == [relative(PACKAGE_ROOT / "env_names.py")], (
        "the literal rule exempts every file named env_names.py, so there must "
        f"be exactly one; found {named}"
    )


def test_no_other_module_writes_a_boundary_name_as_a_literal() -> None:
    """AC4. Every `.py` under `lore_eden/`, exempted by filename and nothing else.

    Matched by filename rather than by comparing a resolved path to the leaf's:
    a path-identity exemption passes vacuously the day the leaf moves or the
    comparison is written against the wrong `Path`, and the rule is then
    enforced over a tree that no longer contains its own definition site.

    Docstrings are free (`code_string_literals`), and so are comments, which
    never reach the AST at all. Documenting which variables are stripped is the
    behaviour worth encouraging; defining the set from literals is the defect.
    """
    instance_id, registry_dir = boundary_names()

    offenders = {
        relative(path): sorted(
            {instance_id, registry_dir}.intersection(
                code_string_literals(parse_module(path))
            )
        )
        for path in package_sources()
        if path.name != "env_names.py"
        and {instance_id, registry_dir}.intersection(
            code_string_literals(parse_module(path))
        )
    }

    assert offenders == {}, (
        "only lore_eden/env_names.py may write these names as literals; "
        f"import them instead. Offenders: {offenders}"
    )


# --------------------------------------------------------------------------- #
# AC5 - the registry and the leaf hold one object, not two
# --------------------------------------------------------------------------- #


def test_the_registry_and_the_leaf_share_one_object() -> None:
    """AC5. Identity, not equality: two equal literals is exactly the fork.

    `tests/test_server_health.py:27` and `tests/test_agent_environment.py` read
    these names off the registry. Equality would let the registry keep its own
    copy and still pass; identity says there is one object.
    """
    registry = registry_module()
    names = env_names_module()

    assert registry.ENV_INSTANCE_ID is names.ENV_INSTANCE_ID
    assert registry.ENV_REGISTRY_DIR is names.ENV_REGISTRY_DIR


def test_the_registry_imports_the_two_names_and_assigns_neither() -> None:
    """AC5. How the identity above is achieved, pinned so it cannot regress.

    Python interns short identifiers, so `is` between two equal literals can be
    true by accident. The identity assertion alone would therefore not notice a
    re-introduced literal. This one reads the registry's own source and insists
    the binding is an import.
    """
    source = PACKAGE_ROOT / "instances" / "registry.py"
    tree = parse_module(source)

    bound = imported_from(tree, "lore_eden.env_names", source)
    assert {"ENV_INSTANCE_ID", "ENV_REGISTRY_DIR"} <= bound, (
        f"{relative(source)} must bind both names via "
        f"`from lore_eden.env_names import ...`; it binds {sorted(bound)}"
    )

    defined = module_level_definitions(tree)
    assert not {"ENV_INSTANCE_ID", "ENV_REGISTRY_DIR"} & defined, (
        f"{relative(source)} assigns a boundary name instead of importing it: "
        f"{sorted({'ENV_INSTANCE_ID', 'ENV_REGISTRY_DIR'} & defined)}"
    )


# --------------------------------------------------------------------------- #
# AC6 - 184's named module-level policy survives the move
# --------------------------------------------------------------------------- #


def test_the_child_policy_is_still_a_module_level_constant() -> None:
    """AC6. 184's C4: a reviewer can find the git decision in one named place."""
    source = PACKAGE_ROOT / "mcp" / "servers" / "health.py"
    tree = parse_module(source)

    assert "_CHILD_ENVIRONMENT_POLICY" in module_level_definitions(tree), (
        f"{relative(source)} no longer defines _CHILD_ENVIRONMENT_POLICY at "
        "module level; a function-local import or a policy built inside "
        "_check_stdio is what AC6 forbids"
    )


def test_no_policy_is_constructed_inside_a_function_in_health() -> None:
    """AC6. The tempting fix, refused: move the import, not the construction.

    A function-local `EnvironmentPolicy(...)` inside `_check_stdio` would narrow
    the graph and satisfy AC1 and AC2 while quietly undoing 184 — the decision
    would stop being greppable at module level. `test_server_health.py`'s
    monkeypatch test proves the call site *consults* the constant; this proves
    no second policy is built where a reviewer would not look.
    """
    source = PACKAGE_ROOT / "mcp" / "servers" / "health.py"
    tree = parse_module(source)

    offenders: list[str] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for inner in ast.walk(node):
            if not isinstance(inner, ast.Call):
                continue
            func = inner.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else ""
            )
            if name == "EnvironmentPolicy":
                offenders.append(f"{node.name} (line {inner.lineno})")

    assert offenders == [], (
        f"{relative(source)} constructs an EnvironmentPolicy inside a function: "
        f"{offenders}"
    )


def test_the_child_policy_is_built_from_the_imported_name_lists() -> None:
    """AC6. The constant's value, against the leaf's own objects.

    Asserted as values rather than as an AST shape: what matters is that the
    policy carries Layer A's two defaults plus git's location variables and its
    numbered config prefixes, however the expression is spelled.
    """
    health = health_module()
    env = environment_module()
    policy = health._CHILD_ENVIRONMENT_POLICY

    assert tuple(policy.boundary_keys) == tuple(
        env.DEFAULT_BOUNDARY_KEYS + env.GIT_BOUNDARY_KEYS
    )
    assert tuple(policy.boundary_prefixes) == tuple(env.GIT_BOUNDARY_PREFIXES)
    assert policy.credential_mode is env.CredentialMode.OFF


def test_the_reason_for_the_child_policy_is_written_above_it() -> None:
    """AC6. The `#:` comment: the decision's rationale, where the decision is.

    A constant whose reason lives in a commit message is a constant the next
    reader deletes. Only its presence is checkable here — whether it records the
    *narrowed* truth is a review judgement.
    """
    source = PACKAGE_ROOT / "mcp" / "servers" / "health.py"
    lines = source.read_text(encoding="utf-8").splitlines()

    index = next(
        i
        for i, line in enumerate(lines)
        if line.startswith("_CHILD_ENVIRONMENT_POLICY")
    )
    preceding = lines[index - 1].strip()

    assert preceding.startswith("#:"), (
        "the line above _CHILD_ENVIRONMENT_POLICY in "
        f"{relative(source)} is {preceding!r}, not a `#:` comment"
    )


# --------------------------------------------------------------------------- #
# AC8 - no shim, and no stale import path anywhere
# --------------------------------------------------------------------------- #


def scannable_files(root: Path) -> list[Path]:
    """Every file under `root` a human maintains, build output excluded."""
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and not _GENERATED_DIRS.intersection(path.parts)
        and not any(part.endswith(".egg-info") for part in path.parts)
    )


def test_the_retired_import_path_appears_nowhere() -> None:
    """AC8. Code, docstrings and prose alike, under `python/` and `gates/`.

    Both spellings are forbidden: the dotted module path, and the file path,
    which is the form the prose reference in `security/guarded_settings.py`
    uses. AC8 names that line as one to repoint, so a check that only looked for
    dots would call the criterion met while the stale reference stood.

    Read as bytes, so an unexpected file type cannot hide a hit behind a decode
    error.
    """
    needles = {_RETIRED_DOTTED.encode(), _RETIRED_PATH.encode()}
    offenders: list[str] = []

    for root in (PYTHON_ROOT, GATES_ROOT):
        for path in scannable_files(root):
            blob = path.read_bytes()
            for needle in needles:
                if needle in blob:
                    offenders.append(f"{relative(path)} ({needle.decode()})")

    assert offenders == [], (
        f"the retired module path still appears in: {sorted(set(offenders))}"
    )


def test_only_the_agents_facade_re_exports_the_sanitizer_names() -> None:
    """AC8. One sanctioned facade; no module invents a second.

    A re-export is a module that publishes a name in `__all__` without defining
    it. `lore_eden/agents/__init__.py` is required to do exactly that by AC9;
    anything else doing it is the backward-compatibility shim AC8 refuses.
    """
    sanctioned = relative(PACKAGE_ROOT / "agents" / "__init__.py")
    exporters: list[str] = []

    for path in package_sources():
        tree = parse_module(path)
        published = declared_all(tree) & set(FACADE_NAMES)
        if published and not published <= module_level_definitions(tree):
            exporters.append(relative(path))

    assert sorted(exporters) == [sanctioned], (
        "the only module permitted to re-export the sanitizer names is "
        f"{sanctioned}; found {sorted(exporters)}"
    )


def test_no_module_star_imports_the_leaves() -> None:
    """AC8. `from lore_eden.environment import *` publishes without naming.

    A star import binds every public name of the leaf and declares none of
    them, so it is invisible to the `__all__` check above while making the
    importing module a complete stand-in for the leaf. There is no legitimate
    use of it inside this package, and one line of it re-opens the second
    import path this ticket closes.
    """
    offenders: list[str] = []

    for path in package_sources():
        for node in ast.walk(parse_module(path)):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = absolute_import_module(node, path)
            if module in {"lore_eden.environment", "lore_eden.env_names"} and any(
                alias.name == "*" for alias in node.names
            ):
                offenders.append(f"{relative(path)} (from {module} import *)")

    assert offenders == [], f"star import of a leaf: {sorted(offenders)}"


def test_no_module_imports_a_sanitizer_name_only_to_republish_it() -> None:
    """AC8, without relying on `__all__` to confess.

    A module that imports a sanitizer name and never *uses* it has imported it
    for somebody else to import — which is a re-export whether or not it keeps
    an `__all__`. `lore_eden/agents/__init__.py` is required to do exactly that
    by AC9 and is the only module allowed to; a consumer that annotates a
    parameter `EnvironmentPolicy` or calls `sanitize_environment` references the
    name and is free.
    """
    sanctioned = relative(PACKAGE_ROOT / "agents" / "__init__.py")
    exporters: list[str] = []

    for path in package_sources():
        tree = parse_module(path)
        bound = imported_from(tree, "lore_eden.environment", path) & set(
            SANITIZER_NAMES
        )
        if not bound:
            continue

        used = {
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        } | {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }
        if not bound & used:
            exporters.append(relative(path))

    assert sorted(exporters) == [sanctioned], (
        "a module that imports a sanitizer name without using it is "
        f"republishing it; only {sanctioned} may. Found {sorted(exporters)}"
    )


# --------------------------------------------------------------------------- #
# AC9 - the agents facade is kept, and sourced from the leaf
# --------------------------------------------------------------------------- #


def test_the_five_facade_names_are_importable_from_the_agents_package() -> None:
    """AC9. The published flat namespace an earlier criterion settled, intact."""
    agents = agents_package()
    env = environment_module()

    for name in FACADE_NAMES:
        assert hasattr(agents, name), f"lore_eden.agents no longer exports {name}"
        assert name in agents.__all__, (
            f"{name} is missing from lore_eden.agents.__all__"
        )
        assert getattr(agents, name) is getattr(env, name), (
            f"lore_eden.agents.{name} is not the leaf's object"
        )


def test_the_agents_facade_is_sourced_from_the_leaf() -> None:
    """AC9. Sourced from `lore_eden.environment` — the only remaining re-export."""
    source = PACKAGE_ROOT / "agents" / "__init__.py"
    bound = imported_from(parse_module(source), "lore_eden.environment", source)

    assert set(FACADE_NAMES) <= bound, (
        f"{relative(source)} must take the sanitizer names from "
        f"lore_eden.environment; it takes {sorted(bound)}"
    )


# --------------------------------------------------------------------------- #
# AC11 - the docs tell a host the real import path
# --------------------------------------------------------------------------- #


def readme_section(heading: str) -> str:
    """One markdown section of `python/README.md`, heading to next heading."""
    text = PYTHON_README.read_text(encoding="utf-8")
    start = text.index(heading)
    rest = text[start + len(heading) :]
    end = rest.find("\n#")
    return rest if end == -1 else rest[:end]


def test_the_readme_worked_example_imports_from_the_leaf() -> None:
    """AC11. A host copying the example gets a line that runs."""
    text = PYTHON_README.read_text(encoding="utf-8")

    assert "from lore_eden.environment import GIT_BOUNDARY_KEYS" in text


def test_the_readme_points_the_boundary_names_at_the_env_names_leaf() -> None:
    """AC11. The prose, repointed with the code it describes.

    Documentation naming the old source is worse than none: it is the sentence a
    host trusts, and following it puts twenty-five modules back in their graph.
    """
    section = readme_section("### Two layers over the environment")

    assert "lore_eden.env_names" in section
    assert "lore_eden.instances.registry" not in section, (
        "the README still sources the two boundary names from "
        "lore_eden.instances.registry"
    )
