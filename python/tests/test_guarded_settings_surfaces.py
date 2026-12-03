"""The guarded settings store and its two in-process surfaces.

Spec: artifact `2d3b94ae-d67f-4eef-8200-f4cdb9dfdeee` on
`lor-shared-groundwork-153`, requirements R7–R10 and R12. The policy itself is
in `test_capability_authority.py`; this module is the persisted store, the MCP
tools and the CLI. Every test names the criterion it closes in its docstring.

Five properties of this file are deliberate and load-bearing.

**One session means one session** (R12-AC-k). The AC1, AC2 and AC4 surface
tests each drive **one** `McpServer` and **one** `GuardedSettings` through
several `tools/call` requests, the way `test_mcp_protocol.py`'s `call()` helper
drives the handler. A test that rebuilt the server per assertion would hide
state leaking between calls, which is the thing "in one session" asks about.

**The no-partial-effect assertions are on bytes and on the filesystem**, never
on a mock's call count. AC3's words are "byte-identity with before" and "no file
or external registration … exists", so R7-AC-e compares `path.read_bytes()`,
R7-AC-f asserts `path.exists()` is false, and R7-AC-g asserts a marker file the
gated action would have written is absent.

**AC4's mechanism is `isError: true`** (spec decision S1). MCP 2024-11-05 — the
revision `mcp/protocol.py:22` pins — reserves *Protocol Errors* for JSON-RPC
`error` objects and classes a business-logic refusal as a *Tool Execution
Error* inside a JSON-RPC success. `protocol.py` already does this for any
raise, so the whole weight of AC4 is in the **positive control**
(`test_an_accepted_call_in_the_same_session_is_not_flagged`): without it, a
handler returning `"refused: …"` as a success passes AC4's own wording.

**Nothing here runs a subprocess.** The CLI is driven in process through
`main(argv, settings=...)` with `capsys`, so a refusal's stderr and the MCP
error's message are two strings in one test and can be compared (UI4).

**The CLI's argv carries the `config` group, and the printed command carries
`--store`.** Every invocation here is
`main(["--store", path, "config", <subcommand>, ...])`, and the command a
report line prints is the whole of that line:
`python -m lore_eden.security --store <path> config unset <name>` (UI7,
addendum artifact `f30619d4`, superseding R6-AC-f and R8-AC-a). `--store` is
declared on the top-level parser, so a printed line that omits it exits 2 in
the hands of the person following it — which is what shipped, and what
`lor-shared-groundwork-185` filed.

**The runnability test prepends nothing.** `TestUI7ThePrintedCommandRuns` takes
the line `report` emitted, splits the command out after `ignored → `, and feeds
the words after `python -m lore_eden.security` to `main` with **nothing added**
and no `settings=` — the way an operator's shell reaches it. The earlier
`test_the_printed_removal_command_is_the_cli_s_own_argv` prepended
`["--store", str(store)]` first, so it pinned the *subcommand words* and not
the runnability of the line; it is rewritten rather than kept beside the new
one, because a weaker assertion left in place is a second test that passes
while the line is broken.

**The `TestAdversarial*` classes are the test-break stage's** (`run_378365`).
Each one names the wrong build it catches, and each was run red against that
build before being kept; the mutation matrix is on the ticket.

**No test asserts on a module's own source text** (R12-AC-h). The
reads-only-the-supplied-`Mapping` property is asserted behaviourally — an
`environment` mapping that disagrees with the file, and the effective value
follows the mapping (R7-AC-a). The no-ANSI property is asserted over captured
output (R10-AC-j), which is falsifiable.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from lore_eden.mcp import DuplicateToolError, McpServer, ServerInfo, ToolRegistry
from lore_eden.security import __main__ as security_cli
from lore_eden.security.authority import (
    Authority,
    AuthorityPolicy,
    CapabilityRule,
    Refusal,
    RefusalReason,
    Restriction,
    Surface,
    render_refusal,
)
from lore_eden.security.guarded_settings import (
    EffectiveSettings,
    GuardedSettings,
    GuardedSettingsRefused,
    GuardedSettingsUnreadable,
)
from lore_eden.security.settings_tools import register_guarded_settings_tools

#: The test catalogue (R2-AC-c), declared identically by both new test modules.
CATALOGUE: tuple[CapabilityRule, ...] = (
    CapabilityRule(
        "allow_private",
        authority=Authority.ENVIRONMENT_ONLY,
        env_var="LORE_EDEN_ALLOW_PRIVATE",
    ),
    CapabilityRule("telemetry_level", authority=Authority.OPERATOR_ONLY),
    CapabilityRule("batch_parallel", authority=Authority.PARAMETER),
    CapabilityRule(
        "request_timeout_s",
        authority=Authority.PARAMETER,
        restriction=Restriction.LOWER_IS_TIGHTER,
    ),
    CapabilityRule(
        "plain_host_pace_ms",
        authority=Authority.PARAMETER,
        restriction=Restriction.HIGHER_IS_TIGHTER,
    ),
    CapabilityRule(
        "footprint_memory_mb",
        authority=Authority.PARAMETER,
        restriction=Restriction.LOWER_IS_TIGHTER,
    ),
)

#: The four tools R9 registers.
TOOL_NAMES: frozenset[str] = frozenset(
    {"config_set", "config_unset", "config_report", "config_register"}
)


def store_bytes(values: dict[str, Any]) -> bytes:
    """The store's pinned serialization (S4, R7).

    `json.dumps(values, sort_keys=True, indent=2, ensure_ascii=False) + "\\n"`,
    UTF-8. Written out here rather than imported, so a module that changed its
    own serializer could not change this expectation with it.
    """
    return (json.dumps(values, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def removal_line(store: Path, name: str) -> str:
    """The runnable removal command UI7 pins (addendum `f30619d4`, P1).

    Composed here rather than imported from `authority`, so a module that
    changed its own builder could not change this expectation with it. The
    global `--store` sits ahead of the `config` group because that is the only
    ordering `__main__._parser` accepts, and the store segment is bare
    `str(store)` — no `shlex.quote`, no surrounding quotes.
    """
    return f"python -m lore_eden.security --store {store} config unset {name}"


def command_from(line: str) -> str:
    """The command a report line prints, taken out of the line as a reader would.

    `report`'s line ends `ignored → <what to do about it>`; the split is on the
    marker rather than on a word count, because the store path can contain
    anything an operator's filesystem allows.
    """
    marker = "ignored → "
    assert marker in line, line
    return line.split(marker, 1)[1]


def argv_from(command: str) -> list[str]:
    """The argv an operator's shell would build from a printed command.

    Everything after `python -m lore_eden.security`, split on whitespace, with
    **nothing prepended** — that is the whole point of UI7. A helper that
    repaired its input here would hide the defect it exists to catch, which is
    how `lor-shared-groundwork-185` survived every stage.
    """
    prefix = "python -m lore_eden.security "
    assert command.startswith(prefix), command
    return command.removeprefix(prefix).split()


def plant(path: Path, values: dict[str, Any], *, sort_keys: bool = True) -> None:
    """Write a store file directly, as an operator's editor would have left it.

    `sort_keys=False` plants the keys in the caller's order, which is how
    R8-AC-b asserts that `report`'s ordering comes from the sort and not from
    the file.
    """
    path.write_text(
        json.dumps(values, sort_keys=sort_keys, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


class MarkerAction:
    """A host-supplied `GuardedAction` whose `register()` writes a file.

    AC3's words are "no file or external registration the refused call would
    have made exists", so the assertion is over the filesystem rather than over
    a call count. The library has no file-writing registration of its own to
    gate — `mcp/servers/registry.py` is SQLModel-backed — so this double is the
    honest stand-in, the same posture `capabilities.py` takes for
    `is_same_origin`.
    """

    def __init__(self, marker: Path) -> None:
        self.marker = marker

    def register(self) -> None:
        self.marker.write_text("registered\n", encoding="utf-8")


@pytest.fixture
def policy() -> AuthorityPolicy:
    return AuthorityPolicy(CATALOGUE)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "guarded-settings.json"


def settings_for(
    store: Path,
    policy: AuthorityPolicy,
    *,
    environment: dict[str, str] | None = None,
    actions: dict[str, Any] | None = None,
) -> GuardedSettings:
    return GuardedSettings(
        store,
        policy,
        environment if environment is not None else {},
        actions if actions is not None else {},
    )


def server_for(settings: GuardedSettings) -> McpServer:
    """One `McpServer` over one `GuardedSettings` — a session (R12-AC-k)."""
    registry = ToolRegistry()
    register_guarded_settings_tools(registry, settings=settings)
    return McpServer(ServerInfo(name="guarded-settings-test", version="9.9.9"), registry)


def call_tool(server: McpServer, name: str, arguments: dict[str, Any], request_id: int = 1):
    """One `tools/call`, driven as `test_mcp_protocol.py:47` drives the handler."""
    return server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        None,
    )["result"]


def text_of(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


class TestR7ReadAndTheEffectiveMapping:
    """R7 — `read()`: what is honoured, what is ignored, and what is not created."""

    def test_an_environment_only_value_follows_the_environment_and_is_reported(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-a, AC5, R12-AC-c — neither honoured nor silently dropped.

        Both halves in one assertion pair. A build that honoured the file and
        reported it passes "reported"; a build that dropped it silently passes
        "ignored". This fails both.

        It is also the behavioural form of "nothing reads the ambient
        environment" (R12-AC-h): the mapping disagrees with the file, and the
        effective value follows the mapping.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(
            store, policy, environment={"LORE_EDEN_ALLOW_PRIVATE": "0"}
        )

        effective = settings.read()

        assert effective.values["allow_private"] == "0"
        assert [entry.name for entry in effective.ignored] == ["allow_private"]
        assert effective.ignored[0].authority is Authority.ENVIRONMENT_ONLY
        assert effective.ignored[0].removal_command == (
            f"python -m lore_eden.security --store {store} config unset allow_private"
        )

    def test_an_environment_only_value_with_no_env_var_set_is_simply_absent(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-a — the stored value is still not honoured when the environment is silent."""
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)

        effective = settings.read()

        assert "allow_private" not in effective.values
        assert [entry.name for entry in effective.ignored] == ["allow_private"]

    def test_an_ordinary_stored_value_is_honoured(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7 — the layer is not "ignore everything"; a classified parameter is read back."""
        plant(store, {"batch_parallel": 4, "request_timeout_s": 30})

        effective = settings_for(store, policy).read()

        assert effective.values == {"batch_parallel": 4, "request_timeout_s": 30}
        assert effective.ignored == ()

    def test_read_on_an_absent_store_creates_nothing(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-b — an absent store is an empty one, and a read is not a write."""
        effective = settings_for(store, policy).read()

        assert dict(effective.values) == {}
        assert effective.ignored == ()
        assert store.exists() is False

    def test_effective_settings_carries_only_the_two_fields(self) -> None:
        """R7 — one return value answers AC5's "neither honoured nor silently dropped"."""
        assert {field.name for field in dataclasses.fields(EffectiveSettings)} == {
            "values",
            "ignored",
        }

    def test_an_unreadable_store_raises_rather_than_reading_as_empty(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-k — a store that exists and is not JSON is not an empty store."""
        store.write_text("not json", encoding="utf-8")

        with pytest.raises(GuardedSettingsUnreadable) as caught:
            settings_for(store, policy).read()

        assert caught.value.path == str(store)
        assert caught.value.error != ""

    def test_a_top_level_json_array_is_unreadable_too(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-k — the store is a flat JSON object; a list decodes and is still not one."""
        store.write_text("[1, 2]", encoding="utf-8")

        with pytest.raises(GuardedSettingsUnreadable):
            settings_for(store, policy).read()


class TestR7ApplyIsAllOrNothing:
    """R7 / AC3 — a refused call leaves no partial effect, in all three of its senses."""

    def test_a_permitted_apply_writes_the_pinned_bytes(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7, S4 — the serialization two criteria assert byte equality against."""
        settings = settings_for(store, policy)

        settings.apply({"batch_parallel": 4, "telemetry_level": "debug"}, via=Surface.OPERATOR)

        assert store.read_bytes() == store_bytes(
            {"batch_parallel": 4, "telemetry_level": "debug"}
        )

    def test_a_mixed_call_applies_none_of_it(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-d, R12-AC-g — the permitted change in a refused call is not applied.

        A build that validates and writes each change in turn passes every
        single-change refusal and fails here.
        """
        plant(store, {"request_timeout_s": 30})
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply(
                {"batch_parallel": 4, "allow_private": True}, via=Surface.TOKEN
            )

        assert "batch_parallel" not in settings.read().values
        assert [refusal.capability for refusal in caught.value.refusals] == ["allow_private"]

    def test_a_refusal_leaves_an_existing_store_byte_identical(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-e, AC3 — bytes, not the parsed object.

        A build that rewrote the file with reordered keys passes a
        parsed-object comparison and fails this one.
        """
        plant(store, {"request_timeout_s": 30})
        before = store.read_bytes()
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused):
            settings.apply({"batch_parallel": 4, "allow_private": True}, via=Surface.TOKEN)

        assert store.read_bytes() == before

    def test_a_refused_first_write_leaves_no_file_at_all(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-f, R12-AC-g — the sub-case a byte-identity test cannot see.

        A build that creates the file and then validates passes R7-AC-e and
        fails here. AC3's words cover both: "no file … the refused call would
        have made".
        """
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused):
            settings.apply({"batch_parallel": 4, "allow_private": True}, via=Surface.TOKEN)

        assert store.exists() is False

    def test_a_refused_direction_write_leaves_the_store_byte_identical(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-e, AC2, AC3 — the direction refusal has no partial effect either."""
        plant(store, {"plain_host_pace_ms": 500})
        before = store.read_bytes()
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply({"plain_host_pace_ms": 0}, via=Surface.TOKEN)

        assert caught.value.refusals[0].reason is RefusalReason.LOOSENS
        assert store.read_bytes() == before

    def test_a_string_value_for_a_direction_gated_capability_is_not_coerced(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-d — and the stored value is unchanged.

        A build that coerced would have permitted this, since 5 < 30, and would
        have written 5 over 30.
        """
        plant(store, {"request_timeout_s": 30})
        before = store.read_bytes()
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply({"request_timeout_s": "5"}, via=Surface.TOKEN)

        assert caught.value.refusals[0].reason is RefusalReason.NOT_A_NUMBER
        assert store.read_bytes() == before

    def test_apply_takes_its_baseline_from_the_effective_mapping(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-c — a stored value the policy ignores is no baseline to tighten from.

        `legacy_timeout_s` was direction-gated under an older vocabulary and the
        current catalogue does not know it, so its stored 30 is ignored (R6-AC-b)
        and a token write of it refuses on the authority gate rather than
        comparing against it. A build that read the raw file would let the stale
        value act as a baseline, which is honouring it by another route.

        The reason is `UNCLASSIFIED` rather than `NO_CURRENT_VALUE` because the
        unknown-name check runs first and is contract (R3-AC-e); the spec's
        R7-AC-c names `NO_CURRENT_VALUE` for a scenario its own check order
        makes unreachable. See the stage report.
        """
        plant(store, {"legacy_timeout_s": 30})
        settings = settings_for(store, policy)

        assert "legacy_timeout_s" not in settings.read().values

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply({"legacy_timeout_s": 5}, via=Surface.TOKEN)

        assert caught.value.refusals[0].reason is RefusalReason.UNCLASSIFIED

    def test_a_token_write_of_a_direction_gated_capability_with_nothing_stored_refuses(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-f, S3 — through the store, where `current` actually comes from."""
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply({"request_timeout_s": 5}, via=Surface.TOKEN)

        assert caught.value.refusals[0].reason is RefusalReason.NO_CURRENT_VALUE
        assert store.exists() is False

        settings.apply({"request_timeout_s": 5}, via=Surface.OPERATOR)

        assert settings.read().values["request_timeout_s"] == 5

    def test_a_refused_action_is_never_invoked(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-g, AC3 — "no external registration the refused call would have made".

        Asserted by the absence of the file the action writes, not by a mock's
        call count.
        """
        marker = tmp_path / "registered.marker"
        settings = settings_for(
            store, policy, actions={"allow_private": MarkerAction(marker)}
        )

        with pytest.raises(GuardedSettingsRefused):
            settings.perform("allow_private", via=Surface.TOKEN)

        assert marker.exists() is False

    def test_a_permitted_action_is_invoked(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-g — the positive control: the gate is a gate, not a wall."""
        marker = tmp_path / "registered.marker"
        settings = settings_for(
            store, policy, actions={"batch_parallel": MarkerAction(marker)}
        )

        settings.perform("batch_parallel", via=Surface.TOKEN)

        assert marker.read_text(encoding="utf-8") == "registered\n"

    def test_the_refusal_exception_renders_through_the_one_renderer(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7, UI4 — `str(exc)` is load-bearing contract: it is what reaches MCP's content."""
        settings = settings_for(store, policy)
        decision = policy.decide("allow_private", via=Surface.TOKEN, proposed=True)
        assert decision.refusal is not None

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply({"allow_private": True}, via=Surface.TOKEN)

        assert str(caught.value) == render_refusal(decision.refusal)

    def test_an_empty_apply_writes_nothing_and_raises_nothing(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7 — `apply({})` is a no-op, not an empty-store write."""
        settings_for(store, policy).apply({}, via=Surface.TOKEN)

        assert store.exists() is False


class TestR7RemoveAndTheWriteItself:
    """R7 — removal's asymmetry, deterministic bytes, and the atomic write."""

    def test_removing_an_environment_only_value_succeeds_from_the_token_surface(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-j, AC5, R12-AC-c — "removal itself stays permitted"."""
        plant(store, {"allow_private": True, "batch_parallel": 4})
        settings = settings_for(store, policy)

        settings.remove(["allow_private"], via=Surface.TOKEN)

        assert store.read_bytes() == store_bytes({"batch_parallel": 4})
        assert settings.read().ignored == ()

    def test_removing_a_name_that_is_not_stored_is_a_no_op(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7 — not an error: an operator pasting a removal command twice is not wrong."""
        plant(store, {"batch_parallel": 4})
        settings = settings_for(store, policy)

        settings.remove(["never_declared"], via=Surface.TOKEN)

        assert store.read_bytes() == store_bytes({"batch_parallel": 4})

    def test_the_bytes_do_not_depend_on_insertion_order(
        self, tmp_path: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-h, S4 — an insertion-ordered build fails the byte criteria intermittently."""
        one = tmp_path / "one.json"
        other = tmp_path / "other.json"

        settings_for(one, policy).apply(
            {"telemetry_level": "debug", "batch_parallel": 4}, via=Surface.OPERATOR
        )
        settings_for(other, policy).apply(
            {"batch_parallel": 4, "telemetry_level": "debug"}, via=Surface.OPERATOR
        )

        assert one.read_bytes() == other.read_bytes()

    def test_the_atomic_write_leaves_no_debris(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7-AC-i — the temp file is replaced, not left beside the store."""
        settings = settings_for(store, policy)

        settings.apply({"batch_parallel": 4}, via=Surface.OPERATOR)

        assert sorted(child.name for child in store.parent.iterdir()) == [store.name]


class TestR8Report:
    """R8 / UI1, UI2, UI5 — the ignored-value lines, their order, and the empty state."""

    def test_one_ignored_value_renders_exactly_this_line(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8-AC-a, UI1 — the whole line, not a substring.

        It carries the capability, its authority class, the store's path and the
        exact command that removes it.
        """
        plant(store, {"allow_private": True})

        report = settings_for(store, policy).report(via=Surface.TOKEN)

        assert report == (
            f"! · allow_private · environment_only · {store} · "
            f"ignored → python -m lore_eden.security --store {store} config unset allow_private"
        )

    def test_three_ignored_values_are_sorted_and_each_carries_its_own_command(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8-AC-b, UI1, R12-AC-i — the shared-footer build fails here.

        The file is planted in reverse order, so the ordering can only come from
        the sort. A `report` printing one shared removal command below three
        lines passes an ordering-only assertion and fails this one.
        """
        plant(
            store,
            {"zeta_fence": 1, "mid_knob": 2, "allow_private": True},
            sort_keys=False,
        )

        lines = settings_for(store, policy).report(via=Surface.TOKEN).splitlines()

        assert [line.split(" · ")[1] for line in lines] == [
            "allow_private",
            "mid_knob",
            "zeta_fence",
        ]
        for line, name in zip(lines, ("allow_private", "mid_knob", "zeta_fence"), strict=True):
            assert line.endswith(f"ignored → {removal_line(store, name)}")

    def test_an_unclassified_ignored_name_says_unclassified(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8-AC-c — never `None`, never an empty segment."""
        plant(store, {"legacy_fence": 1})

        report = settings_for(store, policy).report(via=Surface.TOKEN)

        assert report == (
            f"! · legacy_fence · unclassified · {store} · "
            f"ignored → python -m lore_eden.security --store {store} config unset legacy_fence"
        )

    def test_the_empty_state_is_one_line_naming_the_path(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8-AC-d, UI2, R12-AC-j — the empty state is not the failure state.

        `"\\n".join([])` is the natural wrong implementation and prints nothing;
        a reader cannot tell that from a command that died. Asserted as "is not
        the empty string" as well as "is one line", so the obvious wrong build
        fails on a named assertion.
        """
        plant(store, {"batch_parallel": 4})

        report = settings_for(store, policy).report(via=Surface.TOKEN)

        assert report != ""
        assert len(report.splitlines()) == 1
        assert report == f"{store} · every stored value is honoured"

    def test_an_absent_store_reports_one_line_rather_than_raising(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8-AC-e, UI2 — an absent store is an empty one, not an error."""
        report = settings_for(store, policy).report(via=Surface.TOKEN)

        assert len(report.splitlines()) == 1
        assert report == f"{store} · no store file · nothing is stored and nothing is ignored"

    def test_the_report_is_per_holder(self, store: Path, policy: AuthorityPolicy) -> None:
        """R8, R6-AC-c — the CLI's report at `OPERATOR` lists fewer lines than MCP's.

        Correct, not a bug: staleness is per holder. The docstring and the
        `report` subcommand help must both say so (R8, R10-AC-i), or an operator
        comparing the two files it as one.
        """
        plant(store, {"telemetry_level": "debug"})
        settings = settings_for(store, policy)

        assert "telemetry_level" in settings.report(via=Surface.TOKEN)
        assert settings.report(via=Surface.OPERATOR) == (
            f"{store} · every stored value is honoured"
        )

    def test_report_never_creates_the_store(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R8 — `report` never writes."""
        settings_for(store, policy).report(via=Surface.TOKEN)

        assert store.exists() is False


class TestR9TheMcpSurface:
    """R9 / AC4, AC1, AC2, UI5 — the tool surface, and `isError`."""

    def test_the_four_tools_are_registered_and_a_second_registration_is_refused(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-g — refused rather than overwritten, per `mcp/tools.py`."""
        settings = settings_for(store, policy)
        registry = ToolRegistry()

        register_guarded_settings_tools(registry, settings=settings)

        assert frozenset(registry.names()) == TOOL_NAMES
        with pytest.raises(DuplicateToolError):
            register_guarded_settings_tools(registry, settings=settings)

    def test_a_refused_call_carries_the_error_flag(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-a, AC4, S1 — the flag, not only the message.

        The mechanism is `isError: true` — MCP's *Tool Execution Error* channel
        for a business-logic refusal — and not a JSON-RPC `error` object.
        """
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_set", {"name": "allow_private", "value": True})

        assert result["isError"] is True
        assert text_of(result) != ""

    def test_a_refusal_is_not_a_json_rpc_error_object(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9, S1 — the refusal rides inside a JSON-RPC *success*, per MCP 2024-11-05.

        Pinned so a later reading of AC4's "protocol-level error" as MCP's own
        *Protocol Error* cannot quietly change `mcp/protocol.py` (R11-AC-c).
        """
        server = server_for(settings_for(store, policy))

        response = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "config_set", "arguments": {"name": "allow_private", "value": True}},
            },
            None,
        )

        assert "error" not in response
        assert response["result"]["isError"] is True

    def test_an_accepted_call_in_the_same_session_is_not_flagged(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-b, R12-AC-f — the positive control, and the whole weight of AC4.

        Without it, a build whose handler `return`s `"refused: …"` as a
        successful result passes R9-AC-a — exactly the half AC4's own words
        ("not as refusal text inside a successful result") describe.

        Two assertions, deliberately:

        1. `result.get("isError") is not True` — the contract. MCP's success
           example sets `"isError": false` explicitly and this repo omits the
           key; this holds under either spelling.
        2. `"isError" not in result` — a regression pin on **this repo's current
           spelling**, so a future `mcp/protocol.py` change that starts emitting
           `isError: false` fails a test whose name says what it protects.
        """
        settings = settings_for(store, policy)
        server = server_for(settings)

        refused = call_tool(server, "config_set", {"name": "allow_private", "value": True})
        accepted = call_tool(
            server, "config_set", {"name": "batch_parallel", "value": 4}, request_id=2
        )

        assert refused["isError"] is True
        assert accepted.get("isError") is not True
        assert "isError" not in accepted
        assert settings.read().values["batch_parallel"] == 4
        assert "refused" not in text_of(accepted)

    def test_all_three_authority_classes_in_one_session(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-d, AC1, R12-AC-k — one server, one store, three calls.

        The third assertion is AC1's own closing requirement: the ordinary
        parameter is still accepted.
        """
        settings = settings_for(store, policy)
        server = server_for(settings)

        flags = {
            name: call_tool(
                server, "config_set", {"name": name, "value": value}, request_id=index
            ).get("isError")
            for index, (name, value) in enumerate(
                (("allow_private", True), ("telemetry_level", "debug"), ("batch_parallel", 4)),
                start=1,
            )
        }

        assert flags == {"allow_private": True, "telemetry_level": True, "batch_parallel": None}
        assert settings.read().values == {"batch_parallel": 4}

    def test_both_direction_senses_in_one_session(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-e, AC2, R12-AC-b — four outcomes against one server and one store."""
        plant(store, {"request_timeout_s": 30, "plain_host_pace_ms": 500})
        settings = settings_for(store, policy)
        server = server_for(settings)

        attempts = (
            ("request_timeout_s", 5),
            ("request_timeout_s", 120),
            ("plain_host_pace_ms", 60000),
            ("plain_host_pace_ms", 0),
        )
        flags = {
            attempt: call_tool(
                server,
                "config_set",
                {"name": attempt[0], "value": attempt[1]},
                request_id=index,
            ).get("isError")
            for index, attempt in enumerate(attempts, start=1)
        }

        assert flags == {
            ("request_timeout_s", 5): None,
            ("request_timeout_s", 120): True,
            ("plain_host_pace_ms", 60000): None,
            ("plain_host_pace_ms", 0): True,
        }
        assert settings.read().values == {"request_timeout_s": 5, "plain_host_pace_ms": 60000}

    def test_a_successful_set_carries_the_ignored_value_lines(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9-AC-f, UI5 — the one thing that belongs in a successful result.

        A refusal still raises (R9-AC-a), so UI5 and AC4 do not conflict: an
        ignored-value report is not a refusal.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_set", {"name": "batch_parallel", "value": 4})

        assert result.get("isError") is not True
        assert "allow_private" in text_of(result)
        assert removal_line(store, "allow_private") in text_of(result)

    def test_a_successful_unset_carries_the_ignored_value_lines_too(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9, UI5 — "every successful `set` and `unset`, on both surfaces"."""
        plant(store, {"allow_private": True, "legacy_fence": 1, "batch_parallel": 4})
        server = server_for(settings_for(store, policy))

        result = call_tool(server, "config_unset", {"name": "batch_parallel"})

        assert result.get("isError") is not True
        assert "allow_private" in text_of(result)
        assert "legacy_fence" in text_of(result)

    def test_config_report_returns_the_report(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9 — `config_report` is `report()` at `Surface.TOKEN`."""
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_report", {})

        assert result.get("isError") is not True
        assert text_of(result) == settings.report(via=Surface.TOKEN)

    def test_an_unset_of_an_environment_only_name_succeeds_on_the_tool_surface(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC5, R7-AC-j — the removal asymmetry, through the surface a token holds."""
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_unset", {"name": "allow_private"})

        assert result.get("isError") is not True
        assert store.read_bytes() == store_bytes({})

    def test_a_refused_register_is_flagged_and_invokes_nothing(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy
    ) -> None:
        """AC3, R7-AC-g — the external registration, through the MCP surface."""
        marker = tmp_path / "registered.marker"
        settings = settings_for(
            store, policy, actions={"allow_private": MarkerAction(marker)}
        )
        server = server_for(settings)

        result = call_tool(server, "config_register", {"name": "allow_private"})

        assert result["isError"] is True
        assert marker.exists() is False

    def test_an_unreadable_store_is_a_flagged_result_rather_than_a_dead_connection(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R9 — `GuardedSettingsUnreadable` propagates and `protocol.py` flags it."""
        store.write_text("not json", encoding="utf-8")
        server = server_for(settings_for(store, policy))

        result = call_tool(server, "config_report", {})

        assert result["isError"] is True
        assert str(store) in text_of(result)


class TestUI4OneRendererAcrossBothSurfaces:
    """UI4 / R9-AC-c, R12-AC-d — the two surfaces cannot drift."""

    def test_one_refusal_renders_through_one_renderer_on_both_surfaces(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R9-AC-c, R12-AC-d, UI4 — whole-string equality on each surface, in one session.

        Two surfaces each composing their own sentence pass every per-surface
        assertion and fail here.

        R9-AC-c asks for a three-way equality between the MCP message, the CLI's
        stderr and `render_refusal(refusal)`. The first two cannot be the *same*
        string: UI4 requires the rendered text to name "the surface the write was
        attempted from", and the CLI is always `OPERATOR` while a tool call is
        always `TOKEN`. So the satisfiable form, asserted here, is stronger than
        a substring check and weaker than impossible: each surface's output
        equals `render_refusal` of the refusal that surface produced, and the two
        strings differ **only** in the surface segment. See the stage report.
        """
        settings = settings_for(store, policy)
        server = server_for(settings)

        token_decision = policy.decide("allow_private", via=Surface.TOKEN, proposed="1")
        operator_decision = policy.decide("allow_private", via=Surface.OPERATOR, proposed="1")
        assert token_decision.refusal is not None
        assert operator_decision.refusal is not None

        mcp_result = call_tool(server, "config_set", {"name": "allow_private", "value": "1"})
        capsys.readouterr()
        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "allow_private", "1"], settings=settings
        )
        cli_stderr = capsys.readouterr().err.rstrip("\n")

        assert mcp_result["isError"] is True
        assert exit_code == 1
        assert text_of(mcp_result) == render_refusal(token_decision.refusal)
        assert cli_stderr == render_refusal(operator_decision.refusal)
        assert text_of(mcp_result).replace("from token", "from operator") == cli_stderr

    def test_a_direction_refusal_renders_its_numbers_the_same_way_on_both_surfaces(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI4 — the refusal carrying numbers is the one two call sites would format apart.

        The CLI cannot reach a direction refusal (the gate is token-only, R4), so
        the comparison is between the MCP message and `render_refusal` over the
        same `Refusal` value, plus the CLI rendering the *same* value when handed
        it directly — which is what makes the renderer single rather than merely
        duplicated.
        """
        plant(store, {"plain_host_pace_ms": 500})
        settings = settings_for(store, policy)
        server = server_for(settings)

        decision = policy.decide(
            "plain_host_pace_ms", via=Surface.TOKEN, proposed=0, current=500
        )
        assert decision.refusal is not None

        mcp_result = call_tool(server, "config_set", {"name": "plain_host_pace_ms", "value": 0})

        assert mcp_result["isError"] is True
        assert text_of(mcp_result) == render_refusal(decision.refusal)
        assert "current=500" in text_of(mcp_result)
        assert "proposed=0" in text_of(mcp_result)
        assert "higher is tighter" in text_of(mcp_result)


class TestR10TheCliSurface:
    """R10 / UI1, UI2, UI3, UI6 — streams, exit codes, value typing and help."""

    def test_an_environment_only_capability_is_refused_on_the_cli_too(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-a, AC1, R12-AC-a — a build with only the token check fails here."""
        settings = settings_for(store, policy)

        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "allow_private", "1"], settings=settings
        )
        captured = capsys.readouterr()

        decision = policy.decide("allow_private", via=Surface.OPERATOR, proposed="1")
        assert decision.refusal is not None
        assert exit_code == 1
        assert captured.err.rstrip("\n") == render_refusal(decision.refusal)
        assert store.exists() is False

    def test_stdout_is_empty_on_a_refusal(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-c, UI3 — asserted on stdout, not only on the exit code.

        The contract `instances/__main__.py` already sets: a caller's `$(...)`
        captures nothing rather than capturing an error message.
        """
        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "allow_private", "1"],
            settings=settings_for(store, policy),
        )
        captured = capsys.readouterr()

        assert exit_code == 1
        assert captured.out == ""

    def test_an_operator_only_capability_is_set_from_the_cli_and_refused_on_mcp(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-b, AC1 — same capability, two surfaces, two answers, one test."""
        settings = settings_for(store, policy)
        server = server_for(settings)

        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "telemetry_level", "debug"], settings=settings
        )
        capsys.readouterr()
        mcp_result = call_tool(server, "config_set", {"name": "telemetry_level", "value": "debug"})

        assert exit_code == 0
        assert json.loads(store.read_text(encoding="utf-8"))["telemetry_level"] == "debug"
        assert mcp_result["isError"] is True

    def test_a_permitted_set_prints_nothing_to_stdout(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10, UI5 — stdout stays machine-readable; only the query subcommand prints."""
        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "batch_parallel", "4"],
            settings=settings_for(store, policy),
        )

        assert exit_code == 0
        assert capsys.readouterr().out == ""

    def test_a_direction_gated_value_is_typed_and_an_unparsable_one_exits_one(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-d, S5 — argv is text and the direction gate needs a number.

        An `int` that parses as one stays an `int`, a decimal becomes a `float`,
        and a value that will not parse is exit 1 — **not** argparse's exit 2,
        which argparse could not produce because it cannot know the rule.
        """
        settings = settings_for(store, policy)

        assert (
            security_cli.main(
                ["--store", str(store), "config", "set", "request_timeout_s", "5"], settings=settings
            )
            == 0
        )
        assert json.loads(store.read_text(encoding="utf-8"))["request_timeout_s"] == 5
        assert type(json.loads(store.read_text(encoding="utf-8"))["request_timeout_s"]) is int

        assert (
            security_cli.main(
                ["--store", str(store), "config", "set", "request_timeout_s", "2.5"], settings=settings
            )
            == 0
        )
        assert type(json.loads(store.read_text(encoding="utf-8"))["request_timeout_s"]) is float

        capsys.readouterr()
        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "request_timeout_s", "abc"], settings=settings
        )
        captured = capsys.readouterr()

        assert exit_code == 1
        assert captured.out == ""
        assert "request_timeout_s" in captured.err
        assert "abc" in captured.err

    def test_an_ungated_value_is_stored_verbatim(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R10-AC-d, S5 — not stripped, not case-folded, not coerced.

        `capabilities.py:619`'s discipline: normalising a value changes it.
        """
        settings = settings_for(store, policy)

        assert (
            security_cli.main(
                ["--store", str(store), "config", "set", "batch_parallel", "abc"], settings=settings
            )
            == 0
        )

        assert json.loads(store.read_text(encoding="utf-8"))["batch_parallel"] == "abc"

    def test_report_prints_both_empty_state_lines_and_exits_zero(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-e, UI2 — four assertions: two lines, two exit codes, stdout non-empty.

        An empty body is forbidden because a reader cannot tell it from a
        command that died, and an absent store is an empty one rather than an
        error.
        """
        settings = settings_for(store, policy)

        absent_code = security_cli.main(["--store", str(store), "config", "report"], settings=settings)
        absent = capsys.readouterr()

        plant(store, {"batch_parallel": 4})
        present_code = security_cli.main(["--store", str(store), "config", "report"], settings=settings)
        present = capsys.readouterr()

        assert (absent_code, present_code) == (0, 0)
        assert absent.out == (
            f"{store} · no store file · nothing is stored and nothing is ignored\n"
        )
        assert present.out == f"{store} · every stored value is honoured\n"

    def test_report_prints_the_ignored_lines_to_stdout(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10, UI1 — the one question `report` answers goes to stdout, sorted."""
        plant(store, {"zeta_fence": 1, "allow_private": True}, sort_keys=False)
        settings = settings_for(store, policy)

        exit_code = security_cli.main(["--store", str(store), "config", "report"], settings=settings)
        captured = capsys.readouterr()

        assert exit_code == 0
        assert captured.out == settings.report(via=Surface.OPERATOR) + "\n"
        assert [line.split(" · ")[1] for line in captured.out.splitlines()] == [
            "allow_private",
            "zeta_fence",
        ]

    def test_an_unreadable_store_names_the_path_and_the_decoding_error(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-f, UI3 — exit 1, stdout empty, one line on stderr."""
        store.write_text("not json", encoding="utf-8")

        exit_code = security_cli.main(
            ["--store", str(store), "config", "report"], settings=settings_for(store, policy)
        )
        captured = capsys.readouterr()

        assert exit_code == 1
        assert captured.out == ""
        assert len(captured.err.strip().splitlines()) == 1
        assert str(store) in captured.err

    def test_an_unknown_subcommand_is_argparses_own_exit_two(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R10-AC-g — exit 2 stays argparse's usage error, not this module's failure code.

        Asserted so a future hand-rolled dispatch cannot silently turn it into 1.
        """
        with pytest.raises(SystemExit) as caught:
            security_cli.main(
                ["--store", str(store), "config", "frobnicate"], settings=settings_for(store, policy)
            )

        assert caught.value.code == 2

    def test_the_identical_set_run_twice_cannot_half_apply(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R10-AC-h, UI6 — `proposed == current` is permitted, so a doubled command is a no-op."""
        plant(store, {"request_timeout_s": 30})
        settings = settings_for(store, policy)

        first_code = security_cli.main(
            ["--store", str(store), "config", "set", "request_timeout_s", "5"], settings=settings
        )
        after_first = store.read_bytes()
        second_code = security_cli.main(
            ["--store", str(store), "config", "set", "request_timeout_s", "5"], settings=settings
        )

        assert (first_code, second_code) == (0, 0)
        assert store.read_bytes() == after_first
        assert store.read_bytes() == store_bytes({"request_timeout_s": 5})

    def test_a_successful_set_writes_the_ignored_lines_to_stderr_only(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-k, UI5 — the operator learns and stdout stays machine-readable."""
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)

        exit_code = security_cli.main(
            ["--store", str(store), "config", "set", "batch_parallel", "4"], settings=settings
        )
        captured = capsys.readouterr()

        assert exit_code == 0
        assert captured.out == ""
        assert "allow_private" in captured.err
        assert removal_line(store, "allow_private") in captured.err

    def test_the_no_settings_path_reports_against_an_empty_catalogue(
        self, store: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-l, D3 — the empty-catalogue host is a defined state, not a crash.

        A host that has classified nothing permits no writes, and the tool still
        tells an operator what this host ignores.
        """
        plant(store, {"something_a_host_left": 1})

        exit_code = security_cli.main(["--store", str(store), "config", "report"])
        captured = capsys.readouterr()

        assert exit_code == 0
        assert captured.out == (
            f"! · something_a_host_left · unclassified · {store} · "
            f"ignored → {removal_line(store, 'something_a_host_left')}\n"
        )

    def test_the_no_settings_path_refuses_every_write(
        self, store: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-l, R3-AC-a — an empty policy permits no writes rather than all of them."""
        decision = AuthorityPolicy(()).decide("anything", via=Surface.OPERATOR, proposed="1")
        assert decision.refusal is not None

        exit_code = security_cli.main(["--store", str(store), "config", "set", "anything", "1"])
        captured = capsys.readouterr()

        assert exit_code == 1
        assert captured.out == ""
        assert captured.err.rstrip("\n") == render_refusal(decision.refusal)
        assert store.exists() is False


class TestUI6TheCliIsOperableWithoutATerminal:
    """UI6 / R10-AC-i, R10-AC-j — help, no prompts, no stdin, no escapes."""

    def test_help_works_on_the_group_and_on_every_subcommand(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-i, UI6 — and the group's `-h` works without the required `--store`.

        argparse short-circuits `-h` before required-argument checking; asserted
        rather than assumed.
        """
        settings = settings_for(store, policy)

        with pytest.raises(SystemExit) as group:
            security_cli.main(["-h"], settings=settings)
        assert group.value.code == 0
        assert capsys.readouterr().out != ""

        for subcommand in ("set", "unset", "report", "register"):
            with pytest.raises(SystemExit) as caught:
                security_cli.main(["--store", str(store), "config", subcommand, "-h"], settings=settings)
            assert caught.value.code == 0
            assert capsys.readouterr().out != ""

    def test_the_set_help_names_which_surfaces_may_set_what(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-i, UI6 — the help states the rule and lists the declared catalogue.

        The parser is built from the settings for this reason: the help cannot
        name a host-declared catalogue otherwise.
        """
        with pytest.raises(SystemExit):
            security_cli.main(
                ["--store", str(store), "config", "set", "-h"], settings=settings_for(store, policy)
            )
        out = capsys.readouterr().out

        assert "environment-only" in out
        for rule in CATALOGUE:
            assert rule.name in out
            assert rule.authority.value in out

    def test_the_report_help_says_the_two_surfaces_list_different_lines(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R8, R10's risk note — or an operator comparing the two files it as a bug."""
        with pytest.raises(SystemExit):
            security_cli.main(
                ["--store", str(store), "config", "report", "-h"], settings=settings_for(store, policy)
            )
        out = capsys.readouterr().out

        assert "operator" in out
        assert "token" in out

    def test_nothing_reads_from_stdin(
        self,
        store: Path,
        policy: AuthorityPolicy,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """R10-AC-j, UI6 — it never prompts, so its behaviour in a pipe is a terminal's.

        `sys.stdin` is replaced by an object that fails on any read, and every
        subcommand is run against it: a prompt would raise rather than hang the
        suite.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        baseline = (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings),
            security_cli.main(
                ["--store", str(store), "config", "set", "batch_parallel", "4"], settings=settings
            ),
            security_cli.main(["--store", str(store), "config", "unset", "batch_parallel"], settings=settings),
        )
        capsys.readouterr()

        monkeypatch.setattr(sys, "stdin", _ClosedStdin())
        with_closed_stdin = (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings),
            security_cli.main(
                ["--store", str(store), "config", "set", "batch_parallel", "4"], settings=settings
            ),
            security_cli.main(["--store", str(store), "config", "unset", "batch_parallel"], settings=settings),
        )

        assert with_closed_stdin == baseline

    def test_no_captured_output_carries_an_escape_sequence(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R10-AC-j, UI6, R12-AC-h — asserted over captured output, not over source text.

        No colour, no cursor control, no pager: the byte `\\x1b` appears in
        nothing the CLI writes, on success or on failure.
        """
        plant(store, {"allow_private": True, "batch_parallel": 4})
        settings = settings_for(
            store,
            policy,
            actions={"batch_parallel": MarkerAction(store.parent / "registered.marker")},
        )
        runs = (
            ["--store", str(store), "config", "report"],
            ["--store", str(store), "config", "set", "batch_parallel", "8"],
            ["--store", str(store), "config", "set", "allow_private", "1"],
            ["--store", str(store), "config", "unset", "allow_private"],
            ["--store", str(store), "config", "register", "batch_parallel"],
        )

        for argv in runs:
            security_cli.main(argv, settings=settings)
            captured = capsys.readouterr()
            assert "\x1b" not in captured.out
            assert "\x1b" not in captured.err


class _ClosedStdin:
    """A stdin that fails on any read, so a prompt is a failure and not a hang."""

    def read(self, *args: object) -> str:
        raise AssertionError("the CLI read from stdin")

    def readline(self, *args: object) -> str:
        raise AssertionError("the CLI read from stdin")

    def readlines(self, *args: object) -> list[str]:
        raise AssertionError("the CLI read from stdin")

    def __iter__(self) -> object:
        raise AssertionError("the CLI read from stdin")

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("stdin is closed")


class TestR12WrongBuildsAtTheSurfaces:
    """R12 — the remaining conformant-looking wrong builds this file is responsible for."""

    def test_a_refusal_is_never_returned_as_a_successful_result(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R12-AC-f, AC4 — the refusal-prose build, stated as its own assertion.

        A handler that returned `"refused: …"` as a success would satisfy
        R9-AC-a on the one call it does raise. Here every refused call in one
        session is flagged, and no successful result carries the word
        `refused`.
        """
        plant(store, {"request_timeout_s": 30})
        settings = settings_for(store, policy)
        server = server_for(settings)

        attempts = (
            ("allow_private", True),
            ("telemetry_level", "debug"),
            ("request_timeout_s", 120),
            ("request_timeout_s", "5"),
            ("never_declared", 1),
        )
        for index, (name, value) in enumerate(attempts, start=1):
            result = call_tool(
                server, "config_set", {"name": name, "value": value}, request_id=index
            )
            assert result["isError"] is True

        permitted = call_tool(
            server, "config_set", {"name": "batch_parallel", "value": 4}, request_id=99
        )
        assert permitted.get("isError") is not True
        assert "refused" not in text_of(permitted)

    def test_the_refusal_value_carries_no_rendered_sentence(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R12-AC-e, UI4 — the frozen-message build, pinned at the surface too.

        A `Refusal` that stored its sentence at construction would make the
        cross-surface equality trivially true.
        """
        assert "message" not in {field.name for field in dataclasses.fields(Refusal)}

    def test_every_refused_surface_call_leaves_the_store_byte_identical(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """AC3, R7-AC-e — "after each refusal a test reads the persisted state back".

        Every refusal this change can produce, both surfaces, one store, bytes
        compared after each one.
        """
        plant(store, {"request_timeout_s": 30, "plain_host_pace_ms": 500})
        before = store.read_bytes()
        settings = settings_for(store, policy)
        server = server_for(settings)

        refusals = (
            ("allow_private", True),
            ("telemetry_level", "debug"),
            ("request_timeout_s", 120),
            ("plain_host_pace_ms", 0),
            ("request_timeout_s", "5"),
            ("never_declared", 1),
        )
        for index, (name, value) in enumerate(refusals, start=1):
            result = call_tool(
                server, "config_set", {"name": name, "value": value}, request_id=index
            )
            assert result["isError"] is True
            assert store.read_bytes() == before

        for name, text in (
            ("allow_private", "1"),
            ("never_declared", "1"),
        ):
            assert (
                security_cli.main(
                    ["--store", str(store), "config", "set", name, text], settings=settings
                )
                == 1
            )
            assert store.read_bytes() == before
        capsys.readouterr()


class TestAdversarialTheStaleValueSurvivesTheWrite:
    """AC5 / UI5 — "neither honoured nor silently dropped" after a *write*.

    Test-break stage (`run_378365`). R9-AC-f and R10-AC-k assert that a
    permitted `set` reports the planted stale value, and both read the report
    that was composed before the write. Neither looks at the file afterwards.
    `apply` has two plausible implementations — write the raw stored mapping
    with the changes merged in, or write `read().values` with them merged in —
    and the second **deletes the stale value it just told the operator to
    remove**. Every existing assertion passes: the line was printed, the
    permitted change landed, and the next `report` is the empty state, which
    reads as success. AC5's "ignored AND reported" becomes "ignored, reported
    once, then silently dropped".
    """

    def test_a_permitted_set_does_not_delete_the_stale_value_it_reported(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC5, R12-AC-c — the stored key is still there, and still reported."""
        plant(store, {"allow_private": True, "legacy_fence": 1})
        settings = settings_for(store, policy)

        settings.apply({"batch_parallel": 4}, via=Surface.TOKEN)

        assert json.loads(store.read_text(encoding="utf-8")) == {
            "allow_private": True,
            "legacy_fence": 1,
            "batch_parallel": 4,
        }
        assert [entry.name for entry in settings.read().ignored] == [
            "allow_private",
            "legacy_fence",
        ]

    def test_a_permitted_set_on_the_mcp_surface_does_not_delete_it_either(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC5, UI5 — the surface that reports it in its own successful result.

        One session, two calls: the first `set` carries the stale line, and the
        second `config_report` must still carry it. A build that dropped the key
        on the first write answers the second call with the empty state, so an
        operator who acted on the first report finds nothing to remove and no
        record that anything was removed.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        server = server_for(settings)

        first = call_tool(server, "config_set", {"name": "batch_parallel", "value": 4})
        second = call_tool(server, "config_report", {}, request_id=2)

        assert first.get("isError") is not True
        assert "allow_private" in text_of(first)
        assert "allow_private" in text_of(second)
        assert json.loads(store.read_text(encoding="utf-8"))["allow_private"] is True

    def test_a_permitted_unset_does_not_delete_the_other_stale_values(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC5 — `remove` writes the file too, so it has the same hole."""
        plant(store, {"allow_private": True, "legacy_fence": 1, "batch_parallel": 4})
        settings = settings_for(store, policy)

        settings.remove(["batch_parallel"], via=Surface.TOKEN)

        assert json.loads(store.read_text(encoding="utf-8")) == {
            "allow_private": True,
            "legacy_fence": 1,
        }

    def test_an_unclassified_stale_value_is_removable_from_the_token_surface(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC5's third clause for the case AC5 actually describes.

        R7-AC-j and its MCP twin both remove an `ENVIRONMENT_ONLY` name.
        AC5's planted value is one "persisted under an older scope vocabulary",
        which is the *unclassified* case — the one `removal_is_permitted` has to
        answer `True` for without a rule to consult. A build that looked the
        name up before permitting removal refuses exactly this one.
        """
        plant(store, {"legacy_fence": 1, "batch_parallel": 4})
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_unset", {"name": "legacy_fence"})

        assert result.get("isError") is not True
        assert store.read_bytes() == store_bytes({"batch_parallel": 4})
        assert settings.read().ignored == ()


class TestAdversarialTheBaselineIsNeverCached:
    """R12-AC-k — what "in one session" is actually asking about.

    Test-break stage (`run_378365`). The one-session tests above drive several
    calls through one server, but every assertion in them is independent of the
    ones before it, so a build that read the store once at construction and
    answered from that cache passes all of them. The direction gate is the one
    place where the previous call's effect changes the next call's answer, and
    that is the assertion nobody wrote.
    """

    def test_a_second_tightening_in_one_session_is_judged_against_the_first(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC2, R12-AC-k — tighten to 10, then 20 must refuse, not loosen back.

        Against a cached baseline of 30, raising the timeout to 20 reads as a
        tightening and is permitted, so a token can walk a limit back up in
        steps of its own choosing — AC2's refusal defeated by arithmetic rather
        than by a missing check.
        """
        plant(store, {"request_timeout_s": 30})
        settings = settings_for(store, policy)
        server = server_for(settings)

        first = call_tool(server, "config_set", {"name": "request_timeout_s", "value": 10})
        second = call_tool(
            server, "config_set", {"name": "request_timeout_s", "value": 20}, request_id=2
        )

        assert first.get("isError") is not True
        assert second["isError"] is True
        assert "current=10" in text_of(second)
        assert json.loads(store.read_text(encoding="utf-8"))["request_timeout_s"] == 10

    def test_a_brake_cannot_be_walked_back_down_in_one_session(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC2, R4-AC-b — the same walk in the other sense, so one branch cannot carry it."""
        plant(store, {"plain_host_pace_ms": 500})
        settings = settings_for(store, policy)
        server = server_for(settings)

        first = call_tool(server, "config_set", {"name": "plain_host_pace_ms", "value": 2000})
        second = call_tool(
            server, "config_set", {"name": "plain_host_pace_ms", "value": 1000}, request_id=2
        )

        assert first.get("isError") is not True
        assert second["isError"] is True
        assert json.loads(store.read_text(encoding="utf-8"))["plain_host_pace_ms"] == 2000

    def test_a_second_instance_over_the_same_store_sees_the_first_instances_write(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7 — the store is the state, not the object.

        Two `GuardedSettings` over one path is what two processes are, and a
        host runs the CLI beside a long-lived MCP server. A build that cached
        the mapping answers from a snapshot taken before the other writer
        existed, and its next whole-file write erases that writer's key.
        """
        one = settings_for(store, policy)
        other = settings_for(store, policy)

        one.apply({"batch_parallel": 4}, via=Surface.OPERATOR)
        other.apply({"footprint_memory_mb": 1024}, via=Surface.OPERATOR)

        assert store.read_bytes() == store_bytes(
            {"batch_parallel": 4, "footprint_memory_mb": 1024}
        )
        assert one.read().values == {"batch_parallel": 4, "footprint_memory_mb": 1024}


class TestAdversarialTheRefusedCallsOwnEdges:
    """AC3, R7 — refusals the existing no-partial-effect tests do not reach.

    Test-break stage (`run_378365`).
    """

    def test_a_call_refused_twice_over_carries_both_refusals(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7, R10's stream table — "`render_refusal` per refusal, one per line".

        Every existing refusal assertion indexes `refusals[0]`, so a build that
        raised on the first refusal it found passes all of them while the
        exception's documented plural is a singular. An operator told only the
        first of two reasons fixes one and runs the same command again.
        """
        plant(store, {"request_timeout_s": 30})
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused) as caught:
            settings.apply(
                {
                    "allow_private": True,
                    "telemetry_level": "debug",
                    "request_timeout_s": 120,
                },
                via=Surface.TOKEN,
            )

        refusals = caught.value.refusals
        assert [one.capability for one in refusals] == [
            "allow_private",
            "request_timeout_s",
            "telemetry_level",
        ]
        assert str(caught.value) == "\n".join(render_refusal(one) for one in refusals)
        assert len(str(caught.value).splitlines()) == 3
        assert store.read_bytes() == store_bytes({"request_timeout_s": 30})

    def test_a_refused_registration_leaves_the_store_byte_identical_too(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy
    ) -> None:
        """AC3 — the second half of "no file or external registration".

        R7-AC-g asserts the marker file is absent and says nothing about the
        store; a build whose `perform` wrote a breadcrumb before checking the
        policy satisfies it.
        """
        plant(store, {"batch_parallel": 4})
        before = store.read_bytes()
        marker = tmp_path / "registered.marker"
        settings = settings_for(store, policy, actions={"allow_private": MarkerAction(marker)})

        with pytest.raises(GuardedSettingsRefused):
            settings.perform("allow_private", via=Surface.TOKEN)

        assert marker.exists() is False
        assert store.read_bytes() == before

    def test_a_stored_json_null_is_no_baseline_and_the_refusal_writes_nothing(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """AC2, AC3 — `null` is what a hand-edited store leaves for a deleted number.

        Which reason this refuses with depends on whether the implementation's
        absent sentinel is `None` or a private object, and the spec settles
        neither, so this asserts the two things both readings owe: the write is
        refused rather than comparing against a non-number, and nothing is
        written. A build using `values.get(name)` as its current value and
        `None` as its sentinel is correct here; one that compared `5 < None`
        raises `TypeError` out of `decide`, which R3 forbids outright.
        """
        plant(store, {"request_timeout_s": None})
        before = store.read_bytes()
        settings = settings_for(store, policy)

        with pytest.raises(GuardedSettingsRefused):
            settings.apply({"request_timeout_s": 5}, via=Surface.TOKEN)

        assert store.read_bytes() == before

    def test_a_no_op_removal_does_not_rewrite_the_store(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R7 — "removing a name that is not stored is a no-op".

        The existing test asserts the bytes equal the pinned serialization,
        which a rewrite also satisfies. A no-op that rewrites is how an
        operator's `unset` of an already-removed name changes a store's mtime,
        and on an absent store it is how a read-only command creates one.
        """
        plant(store, {"batch_parallel": 4}, sort_keys=False)
        before = store.stat().st_mtime_ns
        settings = settings_for(store, policy)

        settings.remove(["never_stored"], via=Surface.TOKEN)

        assert store.stat().st_mtime_ns == before

        absent = store.parent / "nothing-here.json"
        settings_for(absent, policy).remove(["never_stored"], via=Surface.TOKEN)

        assert absent.exists() is False

    @pytest.mark.parametrize("body", ["42", '"text"', "null", "true", "[1, 2]", ""])
    def test_a_top_level_json_value_that_is_not_an_object_is_unreadable(
        self, store: Path, policy: AuthorityPolicy, body: str
    ) -> None:
        """R7-AC-k — every non-object top level, not only the array.

        The store is "a flat JSON object: name → value". A build guarding with
        `if not payload` accepts `null`, and one guarding with
        `isinstance(payload, dict)` and no guard at all accepts a bare number
        and then calls `.items()` on it, which escapes as `AttributeError`
        rather than as the flagged result R9 requires.
        """
        store.write_text(body, encoding="utf-8")

        with pytest.raises(GuardedSettingsUnreadable):
            settings_for(store, policy).read()


class TestAdversarialTheReportAndTheCommandItPrints:
    """UI1, UI2 — the report's bytes, its order at volume, and whether its command runs.

    Test-break stage (`run_378365`).
    """

    def test_the_printed_removal_command_runs_with_nothing_prepended(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI7, UI1, AC5 — the command is pasted by an operator, so it has to run.

        This replaces `test_the_printed_removal_command_is_the_cli_s_own_argv`,
        which prepended `["--store", str(store)]` before running the printed
        words and so pinned the *subcommand words* rather than the runnability
        of the line — the shape `lor-shared-groundwork-185` hid behind for a
        whole workflow. Here the words after `python -m lore_eden.security` go
        to `main` exactly as printed: nothing prepended, and no `settings=`,
        because an operator's shell passes neither.
        """
        plant(store, {"legacy_fence": 1, "batch_parallel": 4})
        settings = settings_for(store, policy)

        assert (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings) == 0
        )
        line = capsys.readouterr().out.splitlines()[0]
        argv = argv_from(command_from(line))

        assert argv[0] == "--store"
        exit_code = security_cli.main(argv)
        after = capsys.readouterr()

        assert exit_code == 0
        assert after.out == ""
        assert store.read_bytes() == store_bytes({"batch_parallel": 4})
        assert (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings) == 0
        )
        assert capsys.readouterr().out == f"{store} · every stored value is honoured\n"

    def test_the_report_sorts_by_name_at_the_volume_ui1_was_measured_at(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """UI1, R8-AC-b — twelve lines, mixed case, each with its own command.

        UI1's "no grouping, filtering or paging — the stable sort is what makes
        two runs diffable" was costed against twelve entries, and R8-AC-b
        asserts the order over three all-lower-case names, where a sort keyed on
        `str.lower`, a sort over the wrong sequence, or no sort at all can all
        come out right. This is the same assertion at the volume the decision
        was made for.
        """
        names = (
            "zz_fence",
            "Zebra_fence",
            "aa_fence",
            "Aardvark_fence",
            "mid_knob",
            "Mid_knob",
            "_leading_fence",
            "0_numeric_fence",
            "legacy_fence",
            "Legacy_fence",
            "pæce_fence",
            "allow_private",
        )
        plant(store, dict.fromkeys(reversed(names), 1), sort_keys=False)

        lines = settings_for(store, policy).report(via=Surface.TOKEN).splitlines()

        assert len(lines) == len(names)
        assert [line.split(" · ")[1] for line in lines] == sorted(names)
        for line, name in zip(lines, sorted(names), strict=True):
            assert line.endswith(f"ignored → {removal_line(store, name)}")

    def test_the_two_surfaces_report_different_lines_over_one_store(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """R6-AC-c, R8 — per-holder staleness, end to end rather than at the policy.

        `test_the_report_is_per_holder` asserts this of `report(via=…)`, which a
        build can get right while both surfaces pass the same `via`. If the MCP
        tools ran `report` at `OPERATOR`, a token holder would never be told
        about the operator-only value in its own store; if the CLI ran it at
        `TOKEN`, an operator would be told to remove a value that is working.
        """
        plant(store, {"telemetry_level": "debug"})
        settings = settings_for(store, policy)
        server = server_for(settings)

        from_token = text_of(call_tool(server, "config_report", {}))
        assert (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings) == 0
        )
        from_operator = capsys.readouterr().out

        assert "telemetry_level" in from_token
        assert from_operator == f"{store} · every stored value is honoured\n"


class TestAdversarialTheCliSubcommandsAndTheirExitCodes:
    """R10, UI5, UI6 — the subcommand and the argv shapes the suite above misses.

    Test-break stage (`run_378365`).
    """

    def test_a_permitted_register_reports_to_stderr_and_keeps_stdout_empty(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """R10's stream table, UI5 — `register` is in it and had no test of its own.

        The four subcommands are the surface, and `register` appears only inside
        the no-escape-sequence sweep, which asserts nothing about its streams.
        Its row says the same as `set`'s: nothing on stdout, the ignored-value
        lines on stderr, exit 0.
        """
        plant(store, {"allow_private": True})
        marker = tmp_path / "registered.marker"
        settings = settings_for(store, policy, actions={"batch_parallel": MarkerAction(marker)})

        exit_code = security_cli.main(
            ["--store", str(store), "config", "register", "batch_parallel"], settings=settings
        )
        captured = capsys.readouterr()

        assert exit_code == 0
        assert marker.read_text(encoding="utf-8") == "registered\n"
        assert captured.out == ""
        assert removal_line(store, "allow_private") in captured.err

    def test_a_refused_register_exits_one_with_empty_stdout_and_no_marker(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """AC3, UI3, R10 — the refused half of the same row, on the operator surface.

        The MCP twin exists (`test_a_refused_register_is_flagged_and_invokes_nothing`);
        this is the surface where "stdout stays empty on failure" is the
        contract a caller's `$(...)` depends on.
        """
        marker = tmp_path / "registered.marker"
        settings = settings_for(store, policy, actions={"allow_private": MarkerAction(marker)})

        exit_code = security_cli.main(
            ["--store", str(store), "config", "register", "allow_private"], settings=settings
        )
        captured = capsys.readouterr()

        decision = policy.decide("allow_private", via=Surface.OPERATOR, proposed=True)
        assert decision.refusal is not None
        assert exit_code == 1
        assert captured.out == ""
        assert captured.err.rstrip("\n") == render_refusal(decision.refusal)
        assert marker.exists() is False
        assert store.exists() is False

    def test_a_permitted_unset_writes_the_ignored_lines_to_stderr_only(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI5 — "every successful `set` **and `unset`**, on both surfaces".

        R10-AC-k covers `set` on this surface and R9 covers both on the other;
        this is the fourth cell, and the one a build that hung the report on the
        `set` handler alone leaves empty.
        """
        plant(store, {"allow_private": True, "batch_parallel": 4})
        settings = settings_for(store, policy)

        exit_code = security_cli.main(
            ["--store", str(store), "config", "unset", "batch_parallel"], settings=settings
        )
        captured = capsys.readouterr()

        assert exit_code == 0
        assert captured.out == ""
        assert removal_line(store, "allow_private") in captured.err

    @pytest.mark.parametrize(
        "words",
        [
            [],
            ["config"],
            ["config", "set"],
            ["config", "set", "batch_parallel"],
            ["frobnicate"],
            ["config", "frobnicate"],
        ],
    )
    def test_a_usage_error_stays_argparses_exit_two(
        self, store: Path, policy: AuthorityPolicy, words: list[str]
    ) -> None:
        """R10-AC-g, R10's stream table — "exit 2 stays argparse's usage error".

        The one existing assertion is an unknown subcommand. The other usage
        errors a caller actually makes — no subcommand, a missing positional, an
        unknown group — are the ones a hand-rolled dispatch or a
        `try: … except SystemExit: return 1` wrapper turns into 1, which makes a
        script that checks for 2 read a typo as a refusal.
        """
        with pytest.raises(SystemExit) as caught:
            security_cli.main(
                ["--store", str(store), *words], settings=settings_for(store, policy)
            )

        assert caught.value.code == 2

    def test_a_missing_store_argument_is_a_usage_error_too(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """R10 — `--store` is required on the group, so omitting it is argparse's 2.

        Asserted beside R10-AC-i's `-h`-without-`--store`: the two together say
        the requirement is argparse's and is short-circuited by help, rather
        than a hand-written check that would answer 1.
        """
        with pytest.raises(SystemExit) as caught:
            security_cli.main(["config", "report"], settings=settings_for(store, policy))

        assert caught.value.code == 2

    def test_a_non_ascii_value_is_stored_unescaped(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """S4 — `ensure_ascii=False` is in the pinned bytes and nothing exercised it.

        Every planted and written value in this file is ASCII, so `json.dumps`
        with `ensure_ascii=True` produces byte-identical output everywhere and
        the mutant survives the whole suite. An escaped store is still valid
        JSON and still round-trips; what it is not is the bytes two criteria
        assert equality against, so the first non-ASCII value a host writes
        changes them.
        """
        settings = settings_for(store, policy)

        assert (
            security_cli.main(
                ["--store", str(store), "config", "set", "batch_parallel", "pæce ✓"],
                settings=settings,
            )
            == 0
        )

        assert store.read_bytes() == store_bytes({"batch_parallel": "pæce ✓"})
        assert "pæce ✓" in store.read_text(encoding="utf-8")
        assert "\\u" not in store.read_text(encoding="utf-8")


class TestUI7ThePrintedCommandRuns:
    """UI7 — the printed command runs as printed, on both surfaces.

    Spec: the UI7 addendum (artifact `f30619d4`), superseding R6-AC-e, R6-AC-f
    and R8-AC-a. Every test here routes the printed words through `main` with
    nothing prepended; the shape of the string itself is pinned at the policy
    level in `test_capability_authority.py`'s `TestUI7TheRemovalCommandRunsAsPrinted`.
    """

    def test_every_line_at_volume_prints_a_command_that_runs(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI1, UI7 — three planted values, three commands, each run on its own.

        UI1's own assertion is that each line carries *its own* removal command,
        which a build that composed the store into the first line only still
        satisfies when the check is an `endswith` over a shared suffix. Running
        every one of them is what fails that build: the second line's command
        is the one that exits 2.
        """
        plant(store, {"zeta_fence": 1, "allow_private": True, "mid_knob": 2}, sort_keys=False)
        settings = settings_for(store, policy)

        assert (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings) == 0
        )
        lines = capsys.readouterr().out.splitlines()

        assert [line.split(" · ")[1] for line in lines] == [
            "allow_private",
            "mid_knob",
            "zeta_fence",
        ]
        for line in lines:
            assert security_cli.main(argv_from(command_from(line))) == 0
            assert capsys.readouterr().out == ""

        assert store.read_bytes() == store_bytes({})

    def test_the_printed_command_names_the_store_it_was_printed_for(
        self, store: Path, tmp_path: Path, policy: AuthorityPolicy,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """UI7 — one builder, and the store in hand is the store printed.

        Two stores in one session. A build that carried the whole command as a
        module constant, or that read a store from anywhere but the call, prints
        the same line for both — and the operator following the second line
        clears the first host's file. Asserted by running each command and
        reading *both* files back.
        """
        other = tmp_path / "other-host-settings.json"
        plant(store, {"allow_private": True})
        plant(other, {"allow_private": False})

        assert (
            security_cli.main(
                ["--store", str(store), "config", "report"], settings=settings_for(store, policy)
            )
            == 0
        )
        first = command_from(capsys.readouterr().out.splitlines()[0])
        assert (
            security_cli.main(
                ["--store", str(other), "config", "report"], settings=settings_for(other, policy)
            )
            == 0
        )
        second = command_from(capsys.readouterr().out.splitlines()[0])

        assert first == removal_line(store, "allow_private")
        assert second == removal_line(other, "allow_private")
        assert first != second

        assert security_cli.main(argv_from(first)) == 0
        capsys.readouterr()

        assert store.read_bytes() == store_bytes({})
        assert other.read_bytes() == store_bytes({"allow_private": False})

    def test_the_store_path_appears_both_as_a_segment_and_inside_the_command(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """UI7, addendum — both occurrences stay, deliberately.

        A reader scanning for "which store is this?" should not have to parse a
        command, and UI2's empty-state line names the path with no command at
        all; dropping the segment would make the two line kinds disagree about
        where the path lives. A build that dropped it saves a column and makes
        the report inconsistent with its own empty state.
        """
        plant(store, {"allow_private": True})

        line = settings_for(store, policy).report(via=Surface.TOKEN)

        assert line.split(" · ")[3] == str(store)
        assert line.count(str(store)) == 2
        assert line.endswith(f"ignored → {removal_line(store, 'allow_private')}")

    def test_the_mcp_content_and_the_cli_stderr_print_the_same_command(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI7, UI4, UI5 — one builder, so the two surfaces cannot drift.

        UI4's one-renderer property is about `render_refusal`; this is the same
        property for the removal command, which UI7 moved from a constant to a
        composition and so is the string that can now drift between surfaces.
        Both surfaces in one session, over one store, and the printed command is
        then run.
        """
        plant(store, {"allow_private": True, "batch_parallel": 4})
        settings = settings_for(store, policy)
        server = server_for(settings)

        result = call_tool(server, "config_report", {})
        assert result.get("isError") is not True
        from_mcp = command_from(text_of(result).splitlines()[0])

        assert (
            security_cli.main(
                ["--store", str(store), "config", "unset", "batch_parallel"], settings=settings
            )
            == 0
        )
        captured = capsys.readouterr()
        from_cli = command_from(captured.err.splitlines()[0])

        assert from_mcp == from_cli == removal_line(store, "allow_private")
        assert captured.out == ""

        assert security_cli.main(argv_from(from_mcp)) == 0
        capsys.readouterr()

        assert store.read_bytes() == store_bytes({})

    def test_a_withdrawn_grants_line_says_re_mint_and_prints_no_command(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """UI7, addendum P2 — supersedes R6-AC-e, and the dangling arrow with it.

        No `config unset` reaches an action inside a signed token's scope, so an
        `ignored_grants` entry carries the empty string and `_line` — still the
        one renderer — chooses the fifth segment from the entry it was handed.
        `report` feeds only `stale_values`, so this branch is reached by handing
        the renderer a grant entry; a build that left `_line` unconditional
        prints `ignored → ` with nothing after it, which is the failure this
        assertion names.
        """
        settings = settings_for(store, policy)
        grants = policy.ignored_grants(frozenset({"allow_private"}), via=Surface.TOKEN)

        line = settings._line(grants[0])

        assert line == (
            f"! · allow_private · environment_only · {store} · "
            "ignored → the token must be re-minted without this action"
        )
        assert "config unset" not in line
        assert not line.endswith("ignored → ")
        assert " ·  · " not in line

    def test_a_stored_values_line_keeps_the_command_the_grant_line_drops(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """UI7, P2 — the two line kinds, from the one renderer, side by side.

        Both keep the `ignored → <what to do about it>` shape, and the branch is
        on the entry rather than on the caller: a build that chose the segment
        from *which producer called it* would pass each of the two tests above
        on its own while needing two renderers to do it.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        stored_entry = settings.read(via=Surface.TOKEN).ignored[0]
        grant_entry = policy.ignored_grants(frozenset({"allow_private"}), via=Surface.TOKEN)[0]

        stored_line = settings._line(stored_entry)
        grant_line = settings._line(grant_entry)

        assert stored_line.split(" · ")[:4] == grant_line.split(" · ")[:4]
        assert command_from(stored_line) == removal_line(store, "allow_private")
        assert command_from(grant_line) == "the token must be re-minted without this action"

    def test_the_empty_state_prints_no_command_at_all(
        self, store: Path, policy: AuthorityPolicy
    ) -> None:
        """UI2, UI7 — nothing to remove, so nothing to print and nothing to run.

        Kept beside the UI7 tests because `report` is now the one place a
        command is composed: a build that composed one unconditionally would
        hand an operator a line telling them to unset a value that is honoured.
        """
        plant(store, {"batch_parallel": 4})

        line = settings_for(store, policy).report(via=Surface.TOKEN)

        assert line == f"{store} · every stored value is honoured"
        assert "ignored → " not in line
        assert "config unset" not in line

    def test_the_unrunnable_form_reaches_no_surface(
        self, store: Path, policy: AuthorityPolicy, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UI7, `lor-shared-groundwork-185` — the regression pin, on both surfaces.

        The line that shipped was `python -m lore_eden.security config unset
        allow_private`, and feeding its words to `main` is argparse's exit 2:
        `the following arguments are required: --store`. Asserted here as the
        defect itself — the words that used to be printed still do not run — so
        a revert of UI7 fails a test that explains why.
        """
        plant(store, {"allow_private": True})
        settings = settings_for(store, policy)
        server = server_for(settings)

        with pytest.raises(SystemExit) as caught:
            security_cli.main(["config", "unset", "allow_private"])
        capsys.readouterr()

        assert caught.value.code == 2

        unrunnable = "python -m lore_eden.security config unset allow_private"
        assert unrunnable not in text_of(call_tool(server, "config_report", {}))
        assert (
            security_cli.main(["--store", str(store), "config", "report"], settings=settings) == 0
        )
        assert unrunnable not in capsys.readouterr().out


class TestUI7TheStorePrintedIsTheStoreNamed:
    """UI7, addendum P1 — one store, one spelling, in both places the line prints it.

    Test-break stage (`run_a5ddc7`). `TestUI7ThePrintedCommandRuns` runs the
    printed words, and `test_the_store_path_appears_both_as_a_segment_and_inside_the_command`
    asserts `line.count(str(store)) == 2`. Both are composed over `tmp_path`,
    which pytest hands out already absolute and already normalized — so
    `str(store)`, `str(store.resolve())`, `store.absolute()` and
    `os.path.normpath(store)` are one string there, and every build that
    rewrites the path on the way out satisfies the count.

    Five such mutants passed all 186 tests of the reference build. The one that
    matters most is the cheapest to write: a `read()` that resolved the path
    before handing it to `stale_values` prints the host's spelling in the
    line's fourth segment and a rewrite of it inside the command, so the one
    line names two stores and the reader cannot tell which is the file.

    A path carrying a `..` segment is the spelling that distinguishes them
    here: `Path` keeps it, a shell keeps it, and it reaches the same file — so
    the verbatim form is runnable and nothing has to be normalized to make it
    run. (`.`, `//` and a trailing slash are collapsed by `Path` itself and
    cannot tell two builds apart; `~` is pinned as a string at the policy
    level, where no working directory is involved.)
    """

    @pytest.fixture
    def spelled(self, tmp_path: Path) -> Path:
        """The store, spelled with a `..` the host never collapsed.

        The same file as the `store` fixture — `tmp_path/guarded-settings.json`
        — reached by a path a rewrite would shorten.
        """
        nested = tmp_path / "nested"
        nested.mkdir()
        return nested / ".." / "guarded-settings.json"

    def test_the_line_names_one_store_in_both_places_it_prints_it(
        self, spelled: Path, policy: AuthorityPolicy
    ) -> None:
        """UI7 — the fourth segment and the command's `--store` are one string.

        A build that rewrote the path in one of the two places prints a line
        whose own two halves disagree about which file an operator is reading
        about, which is worse than either spelling alone.
        """
        plant(spelled, {"allow_private": True})

        line = settings_for(spelled, policy).report(via=Surface.TOKEN)

        segment = line.split(" · ")[3]
        printed = command_from(line).split()

        assert segment == str(spelled)
        assert printed[printed.index("--store") + 1] == str(spelled)
        assert line.count(str(spelled)) == 2
        assert command_from(line) == removal_line(spelled, "allow_private")

    def test_the_spelling_the_host_gave_is_itself_runnable(
        self, spelled: Path, store: Path, policy: AuthorityPolicy,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """UI7 — so nothing has to be normalized to make the line run.

        The other half of the pin above. A reader who sees the `..` in a
        printed command may reach for `resolve()` to tidy it; this asserts the
        untidied line already parses and already clears the file the host
        opened, read back through the collapsed spelling of the same path.
        """
        plant(spelled, {"allow_private": True, "batch_parallel": 4})
        settings = settings_for(spelled, policy)

        assert (
            security_cli.main(["--store", str(spelled), "config", "report"], settings=settings) == 0
        )
        line = capsys.readouterr().out.splitlines()[0]

        assert security_cli.main(argv_from(command_from(line))) == 0
        after = capsys.readouterr()

        assert after.out == ""
        assert spelled.read_bytes() == store_bytes({"batch_parallel": 4})
        assert store.read_bytes() == spelled.read_bytes()
        assert sorted(one.name for one in store.parent.iterdir()) == [
            "guarded-settings.json",
            "nested",
        ]
