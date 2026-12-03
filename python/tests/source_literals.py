"""Reading a module's own source, for the tests that assert on how it is written.

A module that *documents* which environment variables it strips is doing the
right thing; a module that *defines* its set from literals is a fork waiting to
drift. Telling those apart needs the module's AST with its docstrings excluded,
which two test modules now want — `test_agent_environment.py` about
`environment.py` and `test_workflow_gates.py` about `workflow/gates.py`.

So it lives here once. Two copies of the rule that catches duplicated constants
would have been a poor joke.
"""

from __future__ import annotations

import ast
from pathlib import Path

_DOCSTRING_HOLDERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def parse_module(path: Path) -> ast.Module:
    """The AST of the module at ``path``, read from disk rather than imported.

    Call sites pass ``Path(some_module.__file__)`` so the assertion follows the
    installed package instead of a path spelled out in a test.
    """
    return ast.parse(path.read_text(encoding="utf-8"))


def docstring_nodes(tree: ast.AST) -> set[int]:
    """Ids of the string constants that are docstrings, so a doc mention is free.

    Without this split, a check for a forbidden literal would punish a module
    for explaining itself in prose — which is the behaviour worth encouraging —
    in order to catch the one that defines its set from literals.
    """
    found: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _DOCSTRING_HOLDERS):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            found.add(id(first.value))
    return found


def code_string_literals(tree: ast.Module) -> list[str]:
    """Every string literal in the module that is not a docstring."""
    skip = docstring_nodes(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skip
    ]
