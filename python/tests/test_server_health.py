"""Health checks: does a registered server actually answer MCP?

The check is a real `initialize` handshake rather than a ping. A URL that
returns 200 for anything, or a command that starts and does nothing, is not a
working MCP server, and a check that called either healthy would be worse than
no check at all — so these tests assert on that distinction specifically.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from lore_eden.environment import (
    DEFAULT_BOUNDARY_KEYS,
    GIT_BOUNDARY_KEYS,
    GIT_BOUNDARY_PREFIXES,
    CredentialMode,
    EnvironmentPolicy,
)
from lore_eden.instances.registry import ENV_INSTANCE_ID, ENV_REGISTRY_DIR
from lore_eden.mcp.servers import (
    McpServerCreate,
    check_server,
    create_server,
    health,
    record_health,
    to_view,
)
from lore_eden.mcp.servers.models import McpServerRecord

FAKE_SERVER = Path(__file__).resolve().parent / "fake_stdio_server.py"


def stdio_record(**overrides) -> McpServerRecord:
    fields = {
        "name": "fake",
        "transport": "stdio",
        "command": sys.executable,
        "args_json": json.dumps([str(FAKE_SERVER)]),
    }
    fields.update(overrides)
    return McpServerRecord(**fields)


def test_a_real_handshake_reports_healthy_and_lists_tools():
    """End to end against this package's own server, over a real subprocess."""
    result = check_server(stdio_record())

    assert result.ok, result.error
    assert result.error == ""
    assert result.server_name == "fake-stdio"
    assert result.tools == ["lookup", "summarize"]


def test_a_command_that_is_not_an_mcp_server_is_not_healthy():
    """`true` starts and exits cleanly. A check that called that healthy would
    be worse than no check."""
    result = check_server(stdio_record(command="/usr/bin/true", args_json="[]"))

    assert result.ok is False
    assert result.error


def test_a_command_that_prints_non_json_is_not_healthy():
    result = check_server(
        stdio_record(command="/bin/echo", args_json=json.dumps(["definitely not json"]))
    )

    assert result.ok is False


def test_a_missing_command_is_reported_as_such():
    result = check_server(stdio_record(command="/nonexistent/mcp-server", args_json="[]"))

    assert result.ok is False
    assert "not found" in result.error.lower()


def test_no_command_configured_is_reported_without_spawning():
    result = check_server(stdio_record(command="", args_json="[]"))

    assert result.ok is False
    assert "No command configured" in result.error


def test_a_missing_credential_is_named_before_dialling(monkeypatch):
    """The operator needs to know which variable to export."""
    monkeypatch.delenv("FAKE_TOKEN", raising=False)

    result = check_server(stdio_record(auth_env_var="FAKE_TOKEN"))

    assert result.ok is False
    assert "FAKE_TOKEN" in result.error


def test_an_unreachable_http_server_is_not_healthy():
    """Port 1 on localhost refuses immediately — no network egress needed."""
    result = check_server(
        McpServerRecord(name="dead", transport="http", url="http://127.0.0.1:1/mcp")
    )

    assert result.ok is False
    assert result.error


def test_check_server_never_raises():
    """A check that blew up would be indistinguishable from a server that is
    down, and the operator needs to know which."""
    result = check_server(McpServerRecord(name="bad", transport="http", url="not-a-url"))

    assert result.ok is False
    assert result.error


def test_recording_health_updates_the_record_and_the_view(session):
    created = create_server(
        session,
        McpServerCreate(
            name="fake", transport="stdio", command=sys.executable, args=[str(FAKE_SERVER)]
        ),
    )
    result = check_server(created)

    record_health(session, created, result)
    session.commit()

    view = to_view(created)
    assert view.last_health_ok is True
    assert view.last_checked_at != ""
    assert view.tools == ["lookup", "summarize"]
    assert view.tools_listed_at != ""


def test_recording_health_does_not_touch_updated_at(session):
    """A check observes the server, it does not change how it is configured.
    Bumping updated_at would make every check look like an edit."""
    created = create_server(
        session,
        McpServerCreate(name="fake", transport="http", url="http://127.0.0.1:1/mcp"),
    )
    before = created.updated_at

    record_health(session, created, check_server(created))
    session.commit()

    assert created.updated_at == before


def test_a_failed_check_records_why(session):
    created = create_server(
        session,
        McpServerCreate(name="dead", transport="http", url="http://127.0.0.1:1/mcp"),
    )

    record_health(session, created, check_server(created))
    session.commit()

    view = to_view(created)
    assert view.last_health_ok is False
    assert view.last_health_error != ""
    # Checked-and-failing, not never-checked. Those are different facts.
    assert view.last_checked_at != ""


# --- The child's environment ------------------------------------------------
#
# `_check_stdio` spawns a process, and until lor-shared-groundwork-184 it handed
# that process `dict(os.environ)` with no strip of any kind. Everything below
# proves what the child was given by reading what the child itself saw: the
# fixture dumps its own variable *names* to a file when given a second argv
# element. A test that asserted `health.py` imports a sanitizer, or that
# inspected the policy constant, would pass against a policy that strips nothing
# at the boundary — so the boundary is where these read.
#
# The git name lists are imported, never restated. lor-shared-groundwork-183
# removed one fork of them from this repo; a literal here would start another.


def _child_environment(dump: Path):
    """Run the health check against the fixture and return what the child saw.

    Returns `(result, raw_text, names)`. `raw_text` is kept so a test can assert
    that no *value* reached the file, which `names` alone cannot show.
    """
    result = check_server(stdio_record(args_json=json.dumps([str(FAKE_SERVER), str(dump)])))
    assert result.ok, result.error
    raw = dump.read_text()
    return result, raw, [line for line in raw.splitlines() if line]


def test_the_child_does_not_inherit_the_control_planes_instance_identity(monkeypatch, tmp_path):
    """AC1 — Layer A, proved at the process boundary.

    A child that finds `LORE_EDEN_INSTANCE_ID` already set declines to register
    itself (`instances/registry.py:register_self`), so the health checker's own
    record silently stands in for the server's. That is the correctness problem
    Layer A exists to prevent, and it is why Layer A is unconditional.
    """
    monkeypatch.setenv(ENV_INSTANCE_ID, "health-checker-instance")
    monkeypatch.setenv(ENV_REGISTRY_DIR, str(tmp_path / "registry"))

    _result, _raw, names = _child_environment(tmp_path / "env.txt")

    assert ENV_INSTANCE_ID not in names
    assert ENV_REGISTRY_DIR not in names


def test_the_child_does_not_inherit_gits_location_variables(monkeypatch, tmp_path):
    """AC2 — the git strip, exact-name branch, at the boundary.

    `health.py` passes no `cwd=` to `Popen`, so a child that shells out to git
    under an inherited `GIT_DIR` operates on whatever repository the health
    checker was bound to — never on the one the server was configured against.
    """
    for name in GIT_BOUNDARY_KEYS:
        monkeypatch.setenv(name, f"inherited-{name}")

    _result, _raw, names = _child_environment(tmp_path / "env.txt")

    assert [name for name in GIT_BOUNDARY_KEYS if name in names] == []


def test_the_child_does_not_inherit_gits_numbered_config_pairs(monkeypatch, tmp_path):
    """AC3 — the git strip, *prefix* branch, at the boundary.

    Separate from the exact-name case on purpose, and not redundant with it:
    `EnvironmentPolicy.boundary_prefixes` defaults to `()`, so a policy that
    adds `GIT_BOUNDARY_KEYS` and forgets `GIT_BOUNDARY_PREFIXES` passes the test
    above and must fail this one. `GIT_CONFIG_KEY_0`/`GIT_CONFIG_VALUE_0` carry
    ad-hoc git config as effectively as `GIT_DIR` carries a repository.
    """
    numbered = [f"{prefix}0" for prefix in GIT_BOUNDARY_PREFIXES]
    assert numbered, "GIT_BOUNDARY_PREFIXES is empty; this test would prove nothing"
    for name in numbered:
        monkeypatch.setenv(name, f"inherited-{name}")

    _result, _raw, names = _child_environment(tmp_path / "env.txt")

    assert [name for name in numbered if name in names] == []


def test_the_strip_is_a_strip_and_the_dump_carries_no_values(monkeypatch, tmp_path):
    """AC4 — a boundary strip, not a wipe, and names only.

    A sanitizer call that returned the wrong half of the pair, or an overbroad
    policy, would leave the child unable to run at all — and would still pass
    the three tests above, which only assert absence. So: a planted variable
    that is neither a boundary name nor a credential name survives *in the same
    dump* that shows the boundary names gone — both halves of one observation,
    so this case is red against an unsanitized environment too rather than
    passing trivially. The same dump also shows that no *value* was written: a
    dump of `os.environ.items()` would put whatever the parent held into a temp
    file.
    """
    monkeypatch.setenv("FAKE_HEALTH_MARKER", "marker-value-5f3a9c")
    monkeypatch.setenv(ENV_INSTANCE_ID, "instance-value-5f3a9c")
    for name in GIT_BOUNDARY_KEYS:
        monkeypatch.setenv(name, "git-value-5f3a9c")

    _result, raw, names = _child_environment(tmp_path / "env.txt")

    assert ENV_INSTANCE_ID not in names
    assert [name for name in GIT_BOUNDARY_KEYS if name in names] == []
    assert "FAKE_HEALTH_MARKER" in names
    # The names went in; none of the values did, kept or stripped.
    assert "marker-value-5f3a9c" not in raw
    assert "instance-value-5f3a9c" not in raw
    assert "git-value-5f3a9c" not in raw


def test_a_configured_credential_still_reaches_the_child_under_ci(monkeypatch, tmp_path):
    """AC6 — Layer B stays OFF, and this is the test that says so.

    `health.py:329` reads `auth_env_var` back out of the dict it just sanitized.
    Under `SCRUB` that read fails for any variable carrying a
    `TOKEN`/`KEY`/`SECRET`/`PASSWORD` segment — which is nearly every auth
    variable there is, `FAKE_TOKEN` included — and the check then reports a
    correctly configured server as unset. `CI=1` is set here precisely so that
    reaching for `credential_mode_from_environment(os.environ)` is red: CI is
    exactly where operators read health output, so a false negative there is
    worse than no check.
    """
    monkeypatch.setenv("CI", "1")
    monkeypatch.setenv("FAKE_TOKEN", "token-value-5f3a9c")

    dump = tmp_path / "env.txt"
    result = check_server(
        stdio_record(
            auth_env_var="FAKE_TOKEN",
            args_json=json.dumps([str(FAKE_SERVER), str(dump)]),
        )
    )

    assert result.ok is True, result.error
    assert "FAKE_TOKEN" in dump.read_text().splitlines()


def test_the_policy_records_the_git_decision_where_a_reviewer_looks(monkeypatch, tmp_path):
    """AC9 — the decision is a named module-level constant, not an inline call.

    Asserted on the constant's composition rather than on `health.py`'s source
    text. This is not a boundary proof and is not offered as one — the four
    tests above are. It pins that the deliberate choice has a findable name, so
    the next reader of `health.py` does not have to reconstruct it from an
    argument list.
    """
    policy = health._CHILD_ENVIRONMENT_POLICY

    assert set(DEFAULT_BOUNDARY_KEYS) <= set(policy.boundary_keys)
    assert set(GIT_BOUNDARY_KEYS) <= set(policy.boundary_keys)
    assert policy.boundary_prefixes == GIT_BOUNDARY_PREFIXES
    assert policy.credential_mode is CredentialMode.OFF


def test_the_fixture_writes_no_dump_when_it_is_not_asked_for(tmp_path):
    """AC10 — the shared fixture stays backward compatible.

    Six existing cases invoke it with `[FAKE_SERVER]` alone. The dump is an
    option, not a behaviour change: given no second argv element it writes
    nothing anywhere.
    """
    result = check_server(stdio_record())

    assert result.ok, result.error
    assert result.tools == ["lookup", "summarize"]
    assert list(tmp_path.iterdir()) == []


def test_the_policy_is_off_even_when_it_is_built_under_ci(monkeypatch):
    """AC6, second branch — the credential mode is hard-wired, not CI-derived.

    The case above catches a `credential_mode_from_environment(os.environ)` read
    made *inside* `_check_stdio`. It cannot catch the same read made where the
    policy constant is built, because that happens at import, before any
    `monkeypatch` runs — and on a developer machine with `CI` unset that mutant
    is indistinguishable from the correct code while being broken in exactly the
    place the health output is read. So: build the module again with `CI=1`
    standing, in its own module object so the live one is not disturbed, and
    assert the policy is still `OFF`.
    """
    monkeypatch.setenv("CI", "1")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    name = "health_imported_under_ci"
    spec = importlib.util.spec_from_file_location(name, Path(health.__file__))
    under_ci = importlib.util.module_from_spec(spec)
    # Registered before execution and undone by `monkeypatch` afterwards:
    # `health.py` defines a dataclass, and `dataclasses` resolves annotations
    # through `sys.modules[cls.__module__]`.
    monkeypatch.setitem(sys.modules, name, under_ci)
    spec.loader.exec_module(under_ci)

    assert under_ci._CHILD_ENVIRONMENT_POLICY.credential_mode is CredentialMode.OFF


# --- Mutants the cases above let through ------------------------------------
#
# Everything from here answers a specific wrong implementation that passes the
# criteria suite. Each docstring names the mutant it kills, because a test whose
# reason is not written down gets deleted by the next person who reads it.


def test_the_named_policy_is_the_one_the_check_actually_consults(monkeypatch, tmp_path):
    """Kills the decorative constant.

    AC9 reads `health._CHILD_ENVIRONMENT_POLICY` and AC1-AC4 read the child's
    dump, but nothing ties the two together: an implementation that defines the
    constant for the reviewer and then builds an equivalent policy *inline* in
    the `sanitize_environment` call satisfies every one of them while violating
    C4 — and the next edit to the constant would then change nothing at the
    boundary, silently.

    So: swap the constant for one that strips a planted name, and read the
    child. The strip follows the constant or it does not. `_check_stdio` must
    therefore look the policy up on the module when it runs; binding it as a
    default argument (`def _check_stdio(server, policy=_CHILD_ENVIRONMENT_POLICY)`)
    freezes it at import and is red here on purpose.
    """
    monkeypatch.setenv("FAKE_SWAPPED_POLICY_TARGET", "swapped-value-5f3a9c")
    monkeypatch.setenv("FAKE_HEALTH_MARKER", "marker-value-5f3a9c")
    monkeypatch.setattr(
        health,
        "_CHILD_ENVIRONMENT_POLICY",
        EnvironmentPolicy(boundary_keys=("FAKE_SWAPPED_POLICY_TARGET",)),
        raising=True,
    )

    _result, _raw, names = _child_environment(tmp_path / "env.txt")

    assert "FAKE_SWAPPED_POLICY_TARGET" not in names
    # The control: a swap that wiped everything would also satisfy the line above.
    assert "FAKE_HEALTH_MARKER" in names


@pytest.mark.parametrize("under_ci", [True, False], ids=["ci", "not-ci"])
def test_the_boundary_strip_holds_whatever_ci_says(monkeypatch, tmp_path, under_ci):
    """Kills the CI-gated strip, and the CI-gated credential mode, together.

    AC1-AC4 never touch `CI`, so they inherit whatever the machine has: a strip
    written as `if os.environ.get("CI")` is green on a CI runner and red on a
    laptop, and one written `if not ...` is the reverse. Neither is caught by a
    test that leaves the variable alone — the suite would pass in one place and
    fail in the other, which reads as flake rather than as a defect.

    Both CI signals are pinned here, in both states, and the case carries the
    full combination in one child: the two Layer A defaults, both git branches,
    a configured credential, and a survivor. The credential and the survivor are
    what make this red against an overbroad policy rather than only against an
    absent one.
    """
    for signal in ("CI", "GITHUB_ACTIONS"):
        if under_ci:
            monkeypatch.setenv(signal, "1")
        else:
            monkeypatch.delenv(signal, raising=False)

    monkeypatch.setenv(ENV_INSTANCE_ID, "health-checker-instance")
    monkeypatch.setenv(ENV_REGISTRY_DIR, str(tmp_path / "registry"))
    for name in GIT_BOUNDARY_KEYS:
        monkeypatch.setenv(name, f"inherited-{name}")
    # A two-digit index as well as a first one: the prefix branch is a
    # `startswith`, and a policy that enumerated `..._0` would not be.
    numbered = [f"{prefix}{index}" for prefix in GIT_BOUNDARY_PREFIXES for index in (0, 7, 11)]
    for name in numbered:
        monkeypatch.setenv(name, "inherited")
    monkeypatch.setenv("FAKE_TOKEN", "token-value-5f3a9c")
    monkeypatch.setenv("FAKE_HEALTH_MARKER", "marker-value-5f3a9c")

    dump = tmp_path / "env.txt"
    result = check_server(
        stdio_record(
            auth_env_var="FAKE_TOKEN",
            args_json=json.dumps([str(FAKE_SERVER), str(dump)]),
        )
    )

    assert result.ok is True, result.error
    names = [line for line in dump.read_text().splitlines() if line]
    stripped = (ENV_INSTANCE_ID, ENV_REGISTRY_DIR, *GIT_BOUNDARY_KEYS, *numbered)
    assert [name for name in stripped if name in names] == []
    assert "FAKE_TOKEN" in names
    assert "FAKE_HEALTH_MARKER" in names


def test_an_inherited_empty_boundary_value_is_still_stripped(monkeypatch, tmp_path):
    """Kills the hand-rolled strip that tests truthiness instead of presence.

    `_is_boundary_name` documents the rule — *presence, not truthiness: an
    inherited empty value is inherited* — and every case above plants a non-empty
    value, so a hand-written `{k: v for k, v in os.environ.items() if not (k in
    BOUNDARY and v)}` passes all of them. The distinction is not academic at
    this site: `LORE_EDEN_INSTANCE_ID=` is what a shell leaves behind when a
    launcher exports it and then clears it, and a child handed an empty one is
    still a child that was told about the control plane's identity.
    """
    monkeypatch.setenv(ENV_INSTANCE_ID, "")
    monkeypatch.setenv(ENV_REGISTRY_DIR, "")
    for name in GIT_BOUNDARY_KEYS:
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("FAKE_HEALTH_MARKER", "")

    _result, _raw, names = _child_environment(tmp_path / "env.txt")

    assert ENV_INSTANCE_ID not in names
    assert ENV_REGISTRY_DIR not in names
    assert [name for name in GIT_BOUNDARY_KEYS if name in names] == []
    # Empty is not itself a reason to strip, in either direction.
    assert "FAKE_HEALTH_MARKER" in names


def test_the_credential_is_read_out_of_the_sanitized_environment_not_the_ambient_one(
    monkeypatch, tmp_path
):
    """Kills the reordered read — the `os.environ` check that outlives the strip.

    `health.py:329` must read `auth_env_var` out of the dict it just sanitized,
    which is what makes the credential mode a correctness constraint rather than
    a preference. An implementation that kept the check against `os.environ` and
    sanitized afterwards behaves identically for every ordinary variable name,
    so no case above separates them.

    A boundary name as the auth variable does: the parent has it, the child may
    not be given it, and the check must report the server unconfigured rather
    than dial a child it has deliberately withheld the variable from. Pathological
    as a configuration, and exactly the probe that tells the two orders apart.
    """
    monkeypatch.setenv(ENV_INSTANCE_ID, "health-checker-instance")

    result = check_server(
        stdio_record(
            auth_env_var=ENV_INSTANCE_ID,
            args_json=json.dumps([str(FAKE_SERVER), str(tmp_path / "env.txt")]),
        )
    )

    assert result.ok is False
    assert result.error == f"{ENV_INSTANCE_ID} is not set in this process"
    # Reported before dialling, as the error says: no child ran, so no dump.
    assert not (tmp_path / "env.txt").exists()


def test_the_policy_holds_the_imported_lists_and_nothing_besides(monkeypatch, tmp_path):
    """AC5, as something a test can fail — kills the fork that has not drifted yet.

    AC2 catches a *drifted* copy of the git names, because it plants every name
    the imported list holds. It cannot catch a copy that is still correct, and a
    copy that is still correct is how every fork starts; `lor-shared-groundwork-183`
    removed this repo's last one. Identity rather than equality is the only
    difference between an imported tuple and a literal that agrees with it.

    `boundary_keys` is composed, so it cannot be the same object — it gets the
    other half of the pair instead: set equality in *both* directions, which
    AC9's `<=` subset assertions do not give, so a policy carrying extra names
    nobody decided about is red.
    """
    policy = health._CHILD_ENVIRONMENT_POLICY

    assert policy.boundary_prefixes is GIT_BOUNDARY_PREFIXES
    assert set(policy.boundary_keys) == set(DEFAULT_BOUNDARY_KEYS) | set(GIT_BOUNDARY_KEYS)
    # Layer B has no allowlist to narrow, and an allowlist here would read as a
    # STRICT policy half-applied.
    assert policy.credential_allowlist == ()


def test_the_dump_carries_name_shaped_lines_only(monkeypatch, tmp_path):
    """Hardens AC4's three sentinels into the general rule.

    AC4 proves that three *planted* values did not reach the file. It cannot say
    anything about the rest of the ambient environment, and a literal reading of
    "no value of any variable appears" is not testable: an inherited value can
    be empty, a single digit, or equal to another variable's name. The form is
    testable. A dump built from `os.environ.items()` writes `NAME=value`, and no
    variable name contains `=`, a space, or a newline.
    """
    monkeypatch.setenv("FAKE_HEALTH_MARKER", "marker value with spaces = and signs")

    _result, raw, names = _child_environment(tmp_path / "env.txt")

    assert names, "an empty dump would pass every assertion below"
    assert "=" not in raw
    assert [name for name in names if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)] == []
    assert names == sorted(names)


def test_the_fixture_dumps_before_it_serves_not_after(tmp_path):
    """AC10's ordering clause, as something a test can fail.

    "Written and closed before the stdin loop" is load-bearing: a dump written
    after the loop is written after the handshake, and the health checker reads
    the file once the child is gone — so a dump moved to the end of `main` would
    still pass every case above, which only reads the file after
    `communicate()` has returned. It would stop working the moment a test wanted
    to inspect a child that had not finished.

    Proved by never finishing it: stdin is held open, so the loop cannot end,
    and the file must appear anyway.
    """
    dump = tmp_path / "env.txt"
    proc = subprocess.Popen(
        [sys.executable, str(FAKE_SERVER), str(dump)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # Generous: this waits on interpreter startup, not on the write.
        deadline = time.monotonic() + 20.0
        while not dump.exists() and time.monotonic() < deadline:
            assert proc.poll() is None, "the fixture exited without being asked to"
            time.sleep(0.05)

        assert dump.exists(), "no dump while stdin was still open: it is written after the loop"
        assert dump.read_text().splitlines(), "the dump was created but not written and closed"
    finally:
        proc.kill()
        proc.communicate()


def test_the_http_branch_still_reads_the_ambient_environment(monkeypatch):
    """Guards the out-of-scope line the fix is most likely to cross.

    The HTTP branch reads `os.environ` for the auth variable and spawns no
    child, so it has nothing to sanitize. A sanitizer applied one level up — in
    `check_server`, or to a module-level dict — would be invisible to every
    stdio case and would make a correctly configured HTTP server report its
    token unset. `CI=1` stands here for the same reason it does in AC6.
    """
    monkeypatch.setenv("CI", "1")
    monkeypatch.setenv("FAKE_TOKEN", "token-value-5f3a9c")

    result = check_server(
        McpServerRecord(
            name="dead", transport="http", url="http://127.0.0.1:1/mcp", auth_env_var="FAKE_TOKEN"
        )
    )

    # Port 1 refuses, so unhealthy either way — but it must be the dial that
    # failed, not the credential read.
    assert result.ok is False
    assert "is not set in this process" not in result.error
