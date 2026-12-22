#!/usr/bin/env bash
# Path-mode entry point for `lore-eden-gates`.
#
# The managed hook block a lore-eden checkout installs runs this rather than the
# bare command name: there is no wheel installed, so there is nothing on PATH to
# invoke. It exists for one more reason than that — `gate-python.sh` puts the
# checkout's `python/.venv/bin` at the head of PATH and execs its interpreter, so
# every Python gate the runner then starts with `sys.executable` is the one that
# has ruff, pylint and shellcheck, and `shellcheck` is found by name.
#
# Package mode has no such virtualenv and does not come through here: the runner
# selects the interpreter itself, which is the honest answer when there is only
# whatever `python3` resolved the installed command.
#
# Usage: workspace-gates.sh run --profile precommit --surface hook --scope staged
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

exec bash "$HERE/gate-python.sh" "$HERE/../lore_eden_gates/cli.py" "$@"
