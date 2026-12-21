"""Running the commands that gate a transition.

Every command here is supplied by the test as configuration. That is the claim:
the runner knows nothing about linters, and nothing about this repo's toolchain.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from lore_eden import git as git_module
from lore_eden.workflow import (
    GateOutcome,
    GatesConfig,
    WorkflowStageDef,
    gates_can_run,
    run_autofix,
    run_gates,
    run_gates_with_autofix,
    transition_name,
)
from lore_eden.workflow import gates as gates_module
from source_literals import code_string_literals, parse_module

CONTEXT = {"transition": "draft_to_review", "from_stage": "draft", "to_stage": "review"}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "src").mkdir()
    return tmp_path


def python_command(body: str) -> str:
    """A gate command that is just Python, so the tests carry no tool dependency."""
    return f"{sys.executable} -c {body!r}"


def test_a_passing_command_passes(repo):
    config = GatesConfig(enabled=True, commands=[python_command("print('all good')")])

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is True
    assert result.outcome is GateOutcome.PASSED
    assert "1 gate command" in result.message


def test_a_failing_command_blocks_and_reports_why(repo):
    config = GatesConfig(
        enabled=True,
        commands=[python_command("import sys; print('three problems'); sys.exit(1)")],
    )

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is False
    assert result.outcome is GateOutcome.FAILED
    assert "three problems" in result.message


def test_a_command_that_cannot_run_is_unavailable_not_failed(repo):
    """A missing toolchain is a fact about the machine. Reporting it as a gate
    failure sends it to the stage's agent to fix, and no agent can install
    something it cannot see."""
    config = GatesConfig(enabled=True, commands=["/nonexistent/linter --check"])

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is False
    assert result.outcome is GateOutcome.UNAVAILABLE


def test_a_malformed_command_does_not_take_down_the_evaluation(repo):
    config = GatesConfig(enabled=True, commands=['echo "unterminated'])

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.outcome is GateOutcome.UNAVAILABLE
    assert "malformed" in result.message


def test_a_timeout_is_unavailable(repo, monkeypatch):
    monkeypatch.setattr(gates_module, "GATE_TIMEOUT_SECONDS", 1)
    config = GatesConfig(enabled=True, commands=[python_command("import time; time.sleep(30)")])

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.outcome is GateOutcome.UNAVAILABLE
    assert "timed out" in result.message


def test_gates_off_reads_as_disabled_not_passed(repo):
    """A run that passed a real gate and one where gates are off must not
    collapse into the same success."""
    result = run_gates(GatesConfig(enabled=False, commands=["true"]), repo_root=repo, context=CONTEXT)

    assert result.ok is True
    assert result.outcome is GateOutcome.DISABLED


def test_gates_on_with_nothing_configured_reads_as_skipped(repo):
    result = run_gates(GatesConfig(enabled=True), repo_root=repo, context=CONTEXT)

    assert result.ok is True
    assert result.outcome is GateOutcome.SKIPPED


def test_a_blank_command_entry_gates_nothing(repo):
    """It must not inflate the count an operator uses to tell real gates apart."""
    result = run_gates(GatesConfig(enabled=True, commands=["", "   "]), repo_root=repo, context=CONTEXT)

    assert result.outcome is GateOutcome.SKIPPED


def test_a_stage_can_add_its_own_gate_commands(repo):
    config = GatesConfig(enabled=True, commands=[python_command("print('profile')")])
    stage = WorkflowStageDef(
        key="review", name="Review", gate_commands=[python_command("print('stage')")]
    )

    result = run_gates(config, repo_root=repo, context=CONTEXT, stage_def=stage)

    assert result.outcome is GateOutcome.PASSED
    assert "2 gate command" in result.message


def test_placeholders_are_filled_from_the_context(repo):
    config = GatesConfig(
        enabled=True,
        commands=[sys.executable + " -c \"import sys; assert sys.argv[1]=='draft_to_review'\" {transition}"],
    )

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is True, result.message


def test_an_unknown_placeholder_runs_verbatim_rather_than_failing(repo):
    """The brace may be meant literally; a warning names it either way."""
    config = GatesConfig(enabled=True, commands=[python_command("print('{not_a_placeholder}')")])

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is True


def test_a_missing_repo_root_fails_rather_than_passing_over_nothing(tmp_path):
    config = GatesConfig(enabled=True, commands=[python_command("print('hi')")])

    result = run_gates(config, repo_root=tmp_path / "gone", context=CONTEXT)

    assert result.ok is False
    assert result.outcome is GateOutcome.FAILED


def test_commands_run_in_the_given_repo_root(repo):
    """Gates must run in the tree the stage wrote in. Run them elsewhere and
    every gate passes on work it never saw."""
    (repo / "marker.txt").write_text("here", encoding="utf-8")
    config = GatesConfig(
        enabled=True,
        commands=[python_command("import pathlib,sys; sys.exit(0 if pathlib.Path('marker.txt').exists() else 1)")],
    )

    assert run_gates(config, repo_root=repo, context=CONTEXT).ok is True


# --- the environment a gate is handed --------------------------------------
#
# This module once carried its own four-name fork of
# `lore_eden.git.GIT_LOCATION_ENV_VARS` and no `GIT_CONFIG_KEY_`/`VALUE_`
# handling at all. The three tests below are written so that neither the fork
# nor a re-fork under another name can come back: every variable name comes
# from `lore_eden.git`, none is spelled out here, and the scrub is observed by
# a real child process rather than by the presence of an import.

#: Read from the module object, so the assertion follows the installed package.
GATES_SOURCE = Path(gates_module.__file__)


def git_boundary_names() -> list[str]:
    """Every name a scrubbed child must not see, read from `lore_eden.git`.

    The nine location variables plus one numbered config pair — a pair is what
    makes `GIT_CONFIG_COUNT` dangerous, so the count without the pair would
    prove only half of it.
    """
    pairs = [f"{prefix}0" for prefix in git_module.GIT_CONFIG_ENV_PREFIXES]
    return [*git_module.GIT_LOCATION_ENV_VARS, *pairs]


def test_no_git_boundary_variable_name_is_written_as_a_literal_in_the_module():
    """The names belong to `lore_eden.git`; a literal here is a fork waiting to
    drift, and this one already had.

    Docstrings are exempt (see `docstring_nodes`) — saying in prose which
    variables are scrubbed is good; defining the set from literals is the
    defect. Checking literals rather than the absence of one tuple name means a
    re-fork under any other name fails too.

    Kept alongside the repo-wide rule in
    `gates/lore_eden_gates/py_git_subprocess_check.py`, which is the authority
    over *every* graded `.py` and so the only one that can see a fork land in a
    file nobody has guarded. It does not replace this one: that rule is a
    pre-commit hook, diff-scoped to touched lines, skippable with `--no-verify`,
    and its whole-repository mode is a flag someone has to pass. This test runs
    in the suite, on this file, on every change.
    """
    literals = set(code_string_literals(parse_module(GATES_SOURCE)))

    for name in git_module.GIT_LOCATION_ENV_VARS:
        assert name not in literals, f"{name} is a literal in {GATES_SOURCE.name}"
    for prefix in git_module.GIT_CONFIG_ENV_PREFIXES:
        assert prefix not in literals, f"{prefix} is a literal in {GATES_SOURCE.name}"


def test_the_per_file_guard_records_why_the_repo_wide_rule_does_not_replace_it():
    """Two checks now cover this, and the overlap is deliberate — in writing.

    `gates/lore_eden_gates/py_git_subprocess_check.py` carries the repo-wide
    literal rule: every graded `.py`, with the sanctioned definitions exempt by
    name. It is a pre-commit hook, so it is diff-scoped and `--no-verify`
    skips it, and its whole-repository mode is a flag someone has to pass. The
    guard above runs in pytest on every change to this module instead. Neither
    subsumes the other, and a reader finding both needs to be told which is
    which rather than deleting one.
    """
    doc = test_no_git_boundary_variable_name_is_written_as_a_literal_in_the_module.__doc__ or ""
    assert "py_git_subprocess_check" in doc, doc


def test_the_scrub_delegates_rather_than_filtering_a_second_time():
    """`scrubbed_git_env()` holds no filter of its own — it asks `lore_eden.git`.

    The literal check above would still pass if this module imported the two
    constants and looped over them here, and that shape is how the drift
    happened: a second hand-rolled implementation of the scrub, which omitted
    the config-prefix pass. A delegating one-liner cannot omit a pass.
    """
    scrub = next(
        node
        for node in ast.walk(parse_module(GATES_SOURCE))
        if isinstance(node, ast.FunctionDef) and node.name == "scrubbed_git_env"
    )
    loops = [
        node
        for node in ast.walk(scrub)
        if isinstance(node, (ast.For, ast.comprehension, ast.While))
    ]

    assert loops == [], "scrubbed_git_env() filters the environment itself"


def test_every_git_boundary_variable_is_scrubbed_from_a_gates_child(repo, monkeypatch):
    """GIT_DIR overrides cwd. A gate aimed at the wrong repository examines
    nothing and exits 0 — a pass over unread work.

    The child prints the survivors and exits 0 **unconditionally**, and the
    assertion is on stdout. It must not exit non-zero on a leak: `run_command`
    maps an exec failure and a timeout to `UNAVAILABLE` with the same
    `ok=False` a real failure carries, so a non-zero child cannot be told apart
    from one that never ran — and a scrub test that cannot tell those apart
    passes for the wrong reason the day the command stops launching.

    `run_command`, not `run_gates`: `run_gates`' passing result carries only
    `message` and drops the child's stdout.
    """
    names = git_boundary_names()
    for name in names:
        monkeypatch.setenv(name, "/somewhere/else/.git")
    body = f"import os,sys; [print(n) for n in {names!r} if n in os.environ]; sys.exit(0)"

    result = gates_module.run_command(python_command(body), repo)

    assert result.outcome is GateOutcome.PASSED
    assert result.stdout == ""


def test_the_scrub_is_an_overlay_not_a_replacement(repo, monkeypatch):
    """A gate still needs `PATH`, `HOME` and whatever else the host set: only
    the variables that redirect git come out.

    Mirrors `test_git.py::TestScrubbedEnv::test_it_is_an_overlay_not_a_replacement`,
    one process further out — a scrub that handed the child an empty
    environment would satisfy the leak test above and break every real gate.
    """
    probe = "LORE_EDEN_SCRUB_PROBE"
    binding = git_module.GIT_LOCATION_ENV_VARS[0]
    monkeypatch.setenv(probe, "kept")
    monkeypatch.setenv(binding, "/somewhere/else/.git")
    body = (
        "import os,sys; "
        f"print(os.environ.get({probe!r}, '<missing>')); "
        "print(bool(os.environ.get('PATH'))); "
        f"print({binding!r} in os.environ); "
        "sys.exit(0)"
    )

    result = gates_module.run_command(python_command(body), repo)

    assert result.outcome is GateOutcome.PASSED
    assert result.stdout.splitlines() == ["kept", "True", "False"]


def test_the_module_names_neither_boundary_constant():
    """Delegation means it does not hold the set at all — not even by import.

    `test_the_scrub_delegates_rather_than_filtering_a_second_time` looks for a
    loop *inside* `scrubbed_git_env`. An implementation that imports the two
    constants and filters in a module-level private helper has no loop inside
    `scrubbed_git_env`, writes no name as a literal, and is the same second
    hand-rolled scrub this ticket exists to delete — the one that drifted by
    omitting a pass. A module that never names the constants cannot forget one
    of them.
    """
    forbidden = {"GIT_LOCATION_ENV_VARS", "GIT_CONFIG_ENV_PREFIXES"}
    spelled = set()
    for node in ast.walk(parse_module(GATES_SOURCE)):
        if isinstance(node, ast.Name):
            spelled.add(node.id)
        elif isinstance(node, ast.Attribute):
            spelled.add(node.attr)
        elif isinstance(node, ast.alias):
            spelled.add(node.asname or node.name)

    referenced = sorted(forbidden & spelled)

    assert referenced == [], (
        f"{GATES_SOURCE.name} rebuilds the scrub from {referenced} "
        "instead of asking lore_eden.git for it"
    )


def test_the_module_no_longer_reads_the_ambient_environment_itself():
    """`os.environ` was read in exactly one place, and that place now delegates.

    A second reader of the ambient environment is a second scrub waiting to be
    written. This is also the assertion behind AC1's `import os` clause: that
    import existed only for the comprehension, so leaving it behind is a ruff
    F401 — and reaching for `os.environ` again is how the comprehension comes
    back.
    """
    tree = parse_module(GATES_SOURCE)
    environ_reads = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "environ"
    ]
    os_imports = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "os"
    ]

    assert environ_reads == [], f"{GATES_SOURCE.name} reads the environment itself"
    assert os_imports == [], f"{GATES_SOURCE.name} still imports os (ruff F401)"


def test_every_child_process_is_launched_with_an_explicit_env():
    """The scrub protects whatever goes through it, which is one call today.

    `run_command` is the module's only `subprocess` call site, so the behaviour
    tests above cover every child it starts. Nothing holds that true: a second
    launcher added for a transition script or a fixer, written without `env=`,
    inherits the host's `GIT_DIR` and no existing test fails. This pins the
    invariant rather than today's count.
    """
    calls = [
        node
        for node in ast.walk(parse_module(GATES_SOURCE))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "subprocess"
    ]
    unscrubbed = [
        node.func.attr
        for node in calls
        if "env" not in {keyword.arg for keyword in node.keywords}
    ]

    assert calls, "no subprocess call site found — has the module been restructured?"
    assert unscrubbed == [], f"subprocess.{unscrubbed} starts a child with the host env"


def test_a_config_pair_outside_the_counted_range_is_scrubbed_too(repo, monkeypatch):
    """The prefixes are scrubbed by prefix, not by walking `GIT_CONFIG_COUNT`.

    `GIT_CONFIG_KEY_0` is the pair every other test sets, and an implementation
    that reads `GIT_CONFIG_COUNT` and strips `range(count)` passes all of them.
    git ignores a pair above its count — but this process is not the only
    reader, and a stale high-index pair left in the environment is a key the
    child may re-count once it sets its own `GIT_CONFIG_COUNT`. So: no count at
    all, a two-digit index, and the bare prefix.
    """
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    strays = ["GIT_CONFIG_KEY_10", "GIT_CONFIG_VALUE_10", "GIT_CONFIG_KEY_"]
    for name in strays:
        monkeypatch.setenv(name, "core.attributesFile")
    body = f"import os,sys; [print(n) for n in {strays!r} if n in os.environ]; sys.exit(0)"

    result = gates_module.run_command(python_command(body), repo)

    assert result.outcome is GateOutcome.PASSED
    assert result.stdout == ""


def test_gates_can_run_is_honest_about_doing_nothing(repo):
    """`enabled` with nothing runnable gates nothing, and reporting that as
    enabled shows green for a config that lets everything through."""
    assert gates_can_run(GatesConfig(enabled=False, commands=["x"]), repo) is False
    assert gates_can_run(GatesConfig(enabled=True), repo) is False
    assert gates_can_run(GatesConfig(enabled=True, commands=["  "]), repo) is False
    assert gates_can_run(GatesConfig(enabled=True, commands=["x"]), repo) is True


def test_transition_name_is_the_edge():
    assert transition_name("draft", "review") == "draft_to_review"


# --- autofix ---------------------------------------------------------------


def marker_gate(repo) -> str:
    """Fails until `fixed.txt` exists."""
    return python_command(
        "import pathlib,sys; sys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)"
    )


def test_autofix_then_retry_clears_a_failure(repo):
    """The whole point of the cycle: a mechanical fixer repairs it and the
    re-run passes, without a human."""
    config = GatesConfig(
        enabled=True,
        commands=[marker_gate(repo)],
        autofix_commands=[python_command("import pathlib; pathlib.Path('fixed.txt').write_text('x')")],
    )

    cycle = run_gates_with_autofix(config, repo_root=repo, context=CONTEXT)

    assert cycle.first_failure is not None, "the gate must have failed first"
    assert cycle.first_failure.outcome is GateOutcome.FAILED
    assert cycle.autofix.ran is True
    assert cycle.result.ok is True
    assert cycle.result.outcome is GateOutcome.PASSED


def test_autofix_that_does_not_help_leaves_the_failure(repo):
    config = GatesConfig(
        enabled=True,
        commands=[marker_gate(repo)],
        autofix_commands=[python_command("print('tried nothing')")],
    )

    cycle = run_gates_with_autofix(config, repo_root=repo, context=CONTEXT)

    assert cycle.autofix.ran is True
    assert cycle.result.ok is False
    assert cycle.result.outcome is GateOutcome.FAILED


def test_a_passing_gate_never_runs_the_fixers(repo):
    config = GatesConfig(
        enabled=True,
        commands=[python_command("print('fine')")],
        autofix_commands=[python_command("import pathlib; pathlib.Path('ran.txt').write_text('x')")],
    )

    cycle = run_gates_with_autofix(config, repo_root=repo, context=CONTEXT)

    assert cycle.autofix is None
    assert not (repo / "ran.txt").exists()


def test_an_unavailable_gate_is_not_retried(repo):
    """No fixer installs a missing toolchain; re-running only spends the
    timeout twice."""
    config = GatesConfig(
        enabled=True,
        commands=["/nonexistent/linter"],
        autofix_commands=[python_command("import pathlib; pathlib.Path('ran.txt').write_text('x')")],
    )

    cycle = run_gates_with_autofix(config, repo_root=repo, context=CONTEXT)

    assert cycle.result.outcome is GateOutcome.UNAVAILABLE
    assert cycle.autofix is None
    assert not (repo / "ran.txt").exists()


def test_a_fixers_exit_code_is_ignored(repo):
    """A fixer exits non-zero when unfixable issues remain, which says nothing
    about whether it fixed the others. Only the re-run answers that."""
    config = GatesConfig(
        enabled=True,
        commands=[marker_gate(repo)],
        autofix_commands=[
            python_command(
                "import pathlib,sys; pathlib.Path('fixed.txt').write_text('x'); sys.exit(2)"
            )
        ],
    )

    cycle = run_gates_with_autofix(config, repo_root=repo, context=CONTEXT)

    assert cycle.result.ok is True


def test_autofix_output_is_captured_and_ansi_stripped(repo):
    config = GatesConfig(
        enabled=True,
        autofix_commands=[python_command(r"print('\x1b[31mred\x1b[0m fixed 2 files')")],
    )

    result = run_autofix(config, repo_root=repo, context=CONTEXT)

    assert result.ran is True
    assert "red fixed 2 files" in result.output
    assert "\x1b[" not in result.output


def test_no_autofix_configured_reports_that_it_did_not_run(repo):
    result = run_autofix(GatesConfig(enabled=True), repo_root=repo, context=CONTEXT)

    assert result.ran is False


# --- transition script -----------------------------------------------------


def test_a_repo_transition_script_runs_and_receives_its_arguments(repo):
    script = repo / "gate.sh"
    script.write_text(
        "#!/bin/sh\n"
        "printf '%s' \"$1\" > script_saw.txt\n"
        "touch script_ran.txt\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    config = GatesConfig(enabled=True, transition_script="gate.sh")

    result = run_gates(
        config,
        repo_root=repo,
        context=CONTEXT,
        transition_script_argv=["--transition", "{transition}"],
    )

    assert result.ok is True, result.message
    assert result.outcome is GateOutcome.PASSED
    assert (repo / "script_ran.txt").exists(), "the script did not run"
    assert (repo / "script_saw.txt").read_text() == "--transition"


def test_an_unmodeled_transition_is_not_a_rejection(repo):
    """A repo may gate only some edges. An unmodeled one means "no gate here" —
    treating it as a rejection wedges the whole workflow."""
    script = repo / "gate.sh"
    script.write_text("#!/bin/sh\necho 'error: argument --transition: invalid choice' >&2\nexit 2\n", encoding="utf-8")
    script.chmod(0o755)
    config = GatesConfig(enabled=True, transition_script="gate.sh")

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is True
    assert result.outcome is GateOutcome.SKIPPED


def test_a_real_script_failure_still_blocks(repo):
    script = repo / "gate.sh"
    script.write_text("#!/bin/sh\necho 'the diff is not signed off' >&2\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    config = GatesConfig(enabled=True, transition_script="gate.sh")

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.ok is False
    assert result.outcome is GateOutcome.FAILED
    assert "not signed off" in result.message


def test_a_missing_transition_script_is_simply_absent(repo):
    config = GatesConfig(enabled=True, transition_script="not_there.py")

    result = run_gates(config, repo_root=repo, context=CONTEXT)

    assert result.outcome is GateOutcome.SKIPPED


def test_the_package_names_no_specific_toolchain():
    """Gates are configuration. A linter named in the engine would be a default
    every host inherits whether or not it has that tool."""
    from pathlib import Path

    source = Path(gates_module.__file__).read_text(encoding="utf-8")
    for tool in ("ruff", "oxlint", "eslint", "pylint", "mypy"):
        assert tool not in source.lower(), f"{tool} is named in the gate runner"
