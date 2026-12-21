"""The MCP surface for guarded settings — four tools, running at ``Surface.TOKEN``.

A tool call is a token holder's surface, so every handler here decides at
``Surface.TOKEN``. The host supplies the registry, so these tools sit beside
whatever else that server offers rather than needing a server of their own.

**A refusal raises.** ``McpServer._call_tool`` turns any raise into
``{"content": [...], "isError": True}`` inside a JSON-RPC *success*, which is
MCP's own channel for a business-logic refusal: the 2024-11-05 revision this
package pins reserves *Protocol Errors* for JSON-RPC ``error`` objects (unknown
tool, invalid arguments) and classes a refused call as a *Tool Execution Error*,
``isError: true``. So nothing here catches a refusal and nothing here builds a
JSON-RPC error, and ``mcp/protocol.py`` needs no change.

What that flag buys is labelling, not hiding: MCP's design intent is that the
model reads an ``isError`` result and tries something else. The refusal is
marked as a failure rather than handed over as an answer.

**The ignored-value report rides inside the successful result, and that is not a
contradiction.** A refusal must never travel as text in a successful result. An
ignored-value report is not a refusal — it is the one thing that legitimately
belongs in one, because an operator who never asks for it still needs to learn
that this host is ignoring a value in its own store. Both rules hold at once: a
successful ``config_set`` returns the report lines, and a refused one raises.
"""

from __future__ import annotations

from typing import Any

from lore_eden.mcp.tools import ToolDefinition, ToolRegistry
from lore_eden.security.authority import Surface
from lore_eden.security.guarded_settings import GuardedSettings

#: What a token holder may send as a value. Typed by JSON, so a number arrives
#: as a number and no conversion happens on this surface — a value of the wrong
#: shape for a direction-gated capability is refused by the policy, not coerced
#: into one that passes.
_VALUE_SCHEMA: dict[str, Any] = {"type": ["number", "string", "boolean"]}

_NAME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def register_guarded_settings_tools(
    registry: ToolRegistry, *, settings: GuardedSettings
) -> None:
    """Register ``config_set``, ``config_unset``, ``config_report``, ``config_register``.

    Registering twice raises ``DuplicateToolError`` rather than overwriting, per
    the registry's own posture: a silently replaced tool means the call that
    used to work now runs someone else's code.
    """

    def report() -> str:
        return settings.report(via=Surface.TOKEN)

    def config_set(_context: Any, arguments: dict[str, Any]) -> str:
        settings.apply({arguments["name"]: arguments["value"]}, via=Surface.TOKEN)
        return report()

    def config_unset(_context: Any, arguments: dict[str, Any]) -> str:
        settings.remove([arguments["name"]], via=Surface.TOKEN)
        return report()

    def config_report(_context: Any, _arguments: dict[str, Any]) -> str:
        return report()

    def config_register(_context: Any, arguments: dict[str, Any]) -> str:
        settings.perform(arguments["name"], via=Surface.TOKEN)
        return report()

    registry.register(
        ToolDefinition(
            name="config_set",
            description=(
                "Set one guarded setting. Refused when this holder may not write that "
                "capability, or when the change loosens a limit it may only tighten."
            ),
            input_schema={
                "type": "object",
                "properties": {"name": {"type": "string"}, "value": _VALUE_SCHEMA},
                "required": ["name", "value"],
            },
        ),
        config_set,
    )
    registry.register(
        ToolDefinition(
            name="config_unset",
            description=(
                "Clear one stored setting. Permitted for every name, including one this "
                "policy no longer classifies — removal only narrows authority."
            ),
            input_schema=_NAME_SCHEMA,
        ),
        config_unset,
    )
    registry.register(
        ToolDefinition(
            name="config_report",
            description=(
                "Which stored values this host is ignoring for this holder, and the "
                "command that removes each."
            ),
            input_schema={"type": "object"},
        ),
        config_report,
    )
    registry.register(
        ToolDefinition(
            name="config_register",
            description=(
                "Run a host-supplied registration gated by the same policy. A refused "
                "call does not invoke it."
            ),
            input_schema=_NAME_SCHEMA,
        ),
        config_register,
    )
