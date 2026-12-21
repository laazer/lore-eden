"""Every printed remedy names a fix the reader can actually perform.

AC11 and R8. This change falsifies the premise of four operator-facing
messages. After AC3 a consumer's hook names a **profile**, so "remove the X
gate from this repo's hooks" is an instruction nobody can follow — there is no
gate list in the hook to remove anything from. And in package mode there is no
lore-eden checkout at all, so a message naming `scripts/bootstrap-worktree.sh`
sends the reader to a file they have not got.

The census, found by grepping printed strings rather than by taking the
ticket's word for which sites exist:

| M1 | `precommit_git_diff.require_tool_ran`   | "remove the {tool} gate from this repo's hooks" |
| M2 | `sh_shellcheck_check.py:107-108`       | same, for the shell gate                        |
| M3 | `interpreter.unsupported_interpreter_message` | "the lefthook block ... runs these gates with a bare python3" |
| M4 | `gates/scripts/gate-python.sh:38`      | "Run scripts/bootstrap-worktree.sh in $ROOT"    |

`ts_gate_harness.cjs`'s "npm ci in its directory" is deliberately **not** in
this census: after `package.json` moves inside the package, `__dirname` is
exactly where it now lives, so that sentence becomes more true rather than
less, and its wording belongs to `lor-what-new-213`'s AC2.

This is a **class**, not four fixes. The scan below is what makes a fifth site
fail — four assertions over four literal strings is a test that passes against
a message nobody listed.
"""

from __future__ import annotations

import re
import subprocess

import pytest
from interpreter import unsupported_interpreter_message
from precommit_git_diff import UnexaminableError, require_tool_ran
from repo_paths import GATES_ROOT, PACKAGE_DIR

#: Text that can only be acted on inside a lore-eden checkout, or that assumes
#: the consumer's hook carries a gate list.
HOOK_GATE_LIST = "from this repo's hooks"

#: Imperative shapes, so the scan catches a *remedy* rather than a comment
#: recounting history. `ts_gate_harness.cjs:116` mentions
#: `scripts/bootstrap-worktree.sh` in a comment about worktree ordering and is
#: deliberately untouched — matching it would force an edit to a file
#: `lor-what-new-213` owns in order to satisfy a rule about printed output.
FORBIDDEN_IMPERATIVES = (
    r"from this repo's hooks",
    r"(remove|drop) the [^.\n]*gate",
    r"run (`)?scripts/",
)

#: What a remedy may name instead: the consumer's own declaration, or a
#: subcommand the installed package provides in both modes.
PERFORMABLE = (".lore-eden-gates.json", "lore-eden-gates")

SOURCE_SUFFIXES = (".py", ".cjs", ".sh")
SKIP_DIRS = {"node_modules", "build", "dist", ".eggs", "tests", "lore_eden_gates.egg-info"}


@pytest.fixture(scope="module")
def sources() -> dict[str, str]:
    """Every shipped source file's text, read once.

    Tests are excluded: this file names the forbidden phrases on purpose, and a
    scan that caught its own documentation would be unfixable.
    """
    found = {}
    for path in sorted(GATES_ROOT.rglob("*")):
        if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
            continue
        if SKIP_DIRS & set(path.relative_to(GATES_ROOT).parts):
            continue
        found[str(path.relative_to(GATES_ROOT))] = path.read_text(encoding="utf-8")
    return found


class TestTheInvariantOverEveryShippedFile:
    """The class, not the four. A refusal written next month is caught here."""

    def test_the_scan_actually_read_the_sites_it_claims_to_cover(self, sources):
        for name in (
            "lore_eden_gates/precommit_git_diff.py",
            "lore_eden_gates/sh_shellcheck_check.py",
            "lore_eden_gates/interpreter.py",
            "scripts/gate-python.sh",
        ):
            assert name in sources, sorted(sources)

    def test_no_printed_remedy_tells_the_reader_to_edit_a_hooks_gate_list(self, sources):
        offenders = sorted(name for name, text in sources.items() if HOOK_GATE_LIST in text)
        assert offenders == []

    @pytest.mark.parametrize("pattern", FORBIDDEN_IMPERATIVES)
    def test_no_file_prints_a_remedy_only_a_lore_eden_checkout_can_follow(
        self, sources, pattern
    ):
        """One scan per shape, over every shipped file. This is what makes a
        fifth site fail; four assertions over four literal strings is a test
        that passes against a message nobody listed.

        "run `scripts/...`" is the imperative that names a lore-eden script a
        consumer in package mode has not got.
        """
        expression = re.compile(pattern, re.IGNORECASE)
        offenders = [
            f"{name}:{number}"
            for name, text in sources.items()
            for number, line in enumerate(text.splitlines(), start=1)
            if expression.search(line)
        ]
        assert offenders == []

    def test_the_wrapper_that_lost_its_remedy_gained_a_performable_one(self, sources):
        """`gate-python.sh` still runs in this repository and its note still
        has to be true here — removing the sentence and replacing it with
        nothing would be a gate that says less, not a remedy that works."""
        text = sources["scripts/gate-python.sh"]
        assert any(remedy in text for remedy in PERFORMABLE)


class TestM1TheSharedToolRefusal:
    def _message(self) -> str:
        proc = subprocess.CompletedProcess(args=["ruff"], returncode=1, stdout="", stderr="boom")
        with pytest.raises(UnexaminableError) as caught:
            require_tool_ran("ruff", proc)
        return str(caught.value)

    def test_it_still_refuses_rather_than_reading_a_verdict_out_of_silence(self):
        assert "ruff" in self._message()

    def test_it_no_longer_points_at_a_gate_list_in_a_hook(self):
        assert HOOK_GATE_LIST not in self._message()

    def test_it_names_something_the_reader_can_do_in_either_install_mode(self):
        assert any(remedy in self._message() for remedy in PERFORMABLE)

    def test_a_tool_that_ran_and_found_things_is_still_not_a_refusal(self):
        """The guard's other half, unchanged: a non-zero exit with findings on
        stdout is the normal case for a linter."""
        require_tool_ran(
            "ruff",
            subprocess.CompletedProcess(args=["ruff"], returncode=1, stdout="[]", stderr=""),
        )


class TestM3TheInterpreterRefusal:
    def _message(self) -> str:
        return unsupported_interpreter_message((3, 10), (3, 9), "/usr/bin/python3")

    def test_it_still_says_which_interpreter_and_which_floor(self):
        message = self._message()
        assert "3.10" in message
        assert "3.9" in message
        assert "/usr/bin/python3" in message

    def test_it_no_longer_claims_the_block_runs_a_bare_python3(self):
        """In package mode the block runs `lore-eden-gates`, so the sentence
        was false — and it was the sentence telling the reader where to look."""
        message = self._message()
        assert "install-workspace-hooks.sh" not in message

    def test_it_names_a_remedy_that_holds_in_both_modes(self):
        assert any(remedy in self._message() for remedy in PERFORMABLE)


class TestM2AndM4AreFixedWhereTheyLive:
    def test_the_shell_gates_refusal_no_longer_names_a_hooks_gate_list(self, sources):
        text = sources["lore_eden_gates/sh_shellcheck_check.py"]
        assert HOOK_GATE_LIST not in text
        assert "shellcheck-py" in text, "the install command itself must survive"

    def test_the_shell_gates_refusal_names_the_declaration(self, sources):
        assert any(
            remedy in sources["lore_eden_gates/sh_shellcheck_check.py"] for remedy in PERFORMABLE
        )

    def test_the_typescript_harness_is_left_alone(self):
        """Out of scope by name: `lor-what-new-213`'s AC2 owns that wording,
        and this ticket ships the `bootstrap-node` command it will name."""
        harness = (PACKAGE_DIR / "ts_gate_harness.cjs").read_text(encoding="utf-8")
        assert "npm ci" in harness
