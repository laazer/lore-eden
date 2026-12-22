"""Where this checkout is, asked once.

Every test that reads a file of the repository — the reusable workflow, the
Taskfile, lefthook.yml, the README the refusals point at — needs the same three
paths. Computed here rather than in each test body, because a path spelled as
``Path(__file__).parents[N]`` is a path that breaks silently the moment a test
file moves one directory, and it breaks by *finding the wrong tree* rather than
by raising.
"""

from __future__ import annotations

from pathlib import Path

#: ``gates/tests``.
TESTS_DIR = Path(__file__).resolve().parent

#: ``gates`` — the installable project root (pyproject.toml, package.json).
GATES_ROOT = TESTS_DIR.parent

#: ``gates/lore_eden_gates`` — the importable package, where every gate script
#: and, after this ticket, ``package.json`` lives.
PACKAGE_DIR = GATES_ROOT / "lore_eden_gates"

#: The repository root: the checkout that carries ``lefthook.yml`` and
#: ``.github/``.
REPO_ROOT = GATES_ROOT.parent
