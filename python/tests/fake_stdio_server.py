"""A real MCP server on stdio, built from this package's own protocol handler.

Used by the health-check tests. Serving with `McpServer` rather than a
hand-written script means the test exercises both halves of this package against
each other — the transport answering, and the health checker dialling — instead
of asserting that a fixture agrees with itself.

An optional second argv element is a path to dump this process's environment
*variable names* to, one per line. It exists so a test can prove what the health
checker did or did not hand its child at the real process boundary, rather than
asserting on the checker's source. Names only, never values — the same rule
`SanitizedEnvironment.removed` follows; a dump of values would write whatever
secrets the parent held into a temp file. With no second argument this script
behaves exactly as it did before the option existed.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from lore_eden.mcp import McpServer, ServerInfo, ToolRegistry


def _dump_environment_names(destination: Path) -> None:
    """Write our own variable names, then close. Before the stdin loop, always.

    `stdout` is JSON-RPC and unusable for this, and a dump written after the
    loop would never arrive: the health checker reads the file once the
    handshake is done and the process is gone.
    """
    destination.write_text("".join(f"{name}\n" for name in sorted(os.environ)))


def main() -> int:
    if len(sys.argv) > 1:
        _dump_environment_names(Path(sys.argv[1]))

    tools = ToolRegistry()

    @tools.tool("lookup", "Look something up.")
    def lookup(context, arguments):
        return "found it"

    @tools.tool("summarize", "Summarize some text.")
    def summarize(context, arguments):
        return "summary"

    server = McpServer(ServerInfo(name="fake-stdio", version="1.2.3"), tools)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        response = server.handle_request(json.loads(line), None)
        # A notification gets no reply; writing one would be a protocol error.
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
