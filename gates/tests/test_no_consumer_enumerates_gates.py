"""No consumer file enumerates gates. Adding one is an edit to the library.

AC3 and R1. The gate list was enumerated in four places and had already
drifted: `.github/workflows/reusable-gates.yml` ran 7 of the 13 gates the
installer writes into hooks, so css-organization, css-motion, sh-shellcheck,
data-formats, py-complexity and py-statements ran at pre-commit and never in
the reusable CI workflow. Nobody had decided that.

The census this walks, from the specification's R1 — written to the field
rather than to the three sites the ticket's wording suggests:

| E1 | `install_workspace_hooks.py:MANAGED_GATES` | becomes the registry — not a consumer |
| E2 | `gates/Taskfile.gates.yml`                 | profile targets only                  |
| E3 | `.github/workflows/reusable-gates.yml`     | one profile invocation                |
| E4 | `lefthook.yml` (generated)                 | one command naming `precommit`        |
| E5 | `gates/README.md`                          | held by the README test, see below    |
| E6 | `gate_coverage_check.py:GATED_SUFFIXES`    | unchanged — a different question      |

E5 is excluded from the name check deliberately: AC3 makes the README the only
place outside the registry where a profile's gate set may be written down, and
every refusal sends the reader there, so a test forbidding gate names in the
README would forbid the thing D11 requires.

Both halves below are required. Half (a) alone passes against a file that
enumerates gates under names the registry does not use; half (b) is the one
that fails when someone reintroduces an enumeration.
"""

from __future__ import annotations

import pytest
from gate_contract import synthetic_gate
from install_workspace_hooks import COMMAND_NAME, render_block
from registry import GATES
from repo_paths import GATES_ROOT, PACKAGE_DIR, REPO_ROOT

#: E2, E3 and E4: every file a consumer repository carries, or that this
#: repository carries in the same role. Read once.
CONSUMER_FILES = (
    REPO_ROOT / "lefthook.yml",
    REPO_ROOT / ".github" / "workflows" / "reusable-gates.yml",
    GATES_ROOT / "Taskfile.gates.yml",
)

#: `.github/workflows/ci.yml` is a FIFTH enumeration the specification's census
#: does not list: two `for gate in \ ...` loops naming eleven gate scripts,
#: exactly E3's shape. It is held to the loop rule below rather than to the
#: no-script-name rule, because its *positive controls* name one gate each on
#: purpose — they plant a violation and assert that gate fails, which is the
#: only reason a green gates job means the gates ran at all. Deleting those to
#: satisfy a name check would remove the evidence to protect the rule.
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"


@pytest.fixture(scope="module")
def consumer_text() -> dict[str, str]:
    """The consumer files' text, read once for the whole module."""
    return {
        str(path.relative_to(REPO_ROOT)): path.read_text(encoding="utf-8")
        for path in CONSUMER_FILES
        if path.is_file()
    }


def _offenders(text: str, needles) -> list[str]:
    return sorted(needle for needle in needles if needle in text)


class TestHalfANoConsumerFileNamesAGate:
    def test_every_censused_file_is_actually_present(self, consumer_text):
        """A census that silently skips a missing file is a census that passes
        by not looking."""
        assert len(consumer_text) == len(CONSUMER_FILES)

    def test_no_consumer_file_names_a_registry_key(self, consumer_text):
        keys = {entry.key for entry in GATES}
        found = {name: _offenders(text, keys) for name, text in consumer_text.items()}
        assert {name: hits for name, hits in found.items() if hits} == {}

    def test_no_consumer_file_names_a_gate_script(self, consumer_text):
        scripts = {entry.script for entry in GATES}
        found = {name: _offenders(text, scripts) for name, text in consumer_text.items()}
        assert {name: hits for name, hits in found.items() if hits} == {}

    def test_no_workflow_loops_over_a_gate_list(self):
        """The exact shape the drift lived in: `for gate in \\ ...` with the
        names spelled out underneath. Asked of every workflow, not just the
        reusable one — `ci.yml` carries the same shape and the census missed
        it."""
        looping = sorted(
            path.name
            for path in WORKFLOW_DIR.glob("*.yml")
            if "for gate in" in path.read_text(encoding="utf-8")
        )
        assert looping == []

    def test_the_reusable_workflow_names_a_profile_instead(self, consumer_text):
        assert "profile" in consumer_text[".github/workflows/reusable-gates.yml"]

    def test_the_taskfile_names_profiles_instead_of_per_gate_targets(self, consumer_text):
        text = consumer_text["gates/Taskfile.gates.yml"]
        assert "profile" in text

    def test_this_repositorys_own_hook_block_names_a_profile(self, consumer_text):
        text = consumer_text["lefthook.yml"]
        assert COMMAND_NAME in text
        assert "precommit" in text


class TestHalfBAddingAGateChangesNoConsumerFile:
    """Rendered before and after, byte for byte. Half (a) checks the names a
    consumer file happens to contain today; this checks that the consumer file
    is not a function of the gate list at all."""

    EXTRA = synthetic_gate()

    def _block(self, gates, **kwargs) -> str:
        return "\n".join(render_block(PACKAGE_DIR, "    ", gates=gates, **kwargs))

    def test_the_managed_block_is_byte_identical_with_an_extra_gate(self):
        assert self._block(GATES) == self._block((*GATES, self.EXTRA))

    def test_that_holds_in_package_mode_too(self):
        before = self._block(GATES, mode="package")
        after = self._block((*GATES, self.EXTRA), mode="package")
        assert before == after

    def test_it_also_holds_when_a_gate_is_removed(self):
        """Removing one is the other direction of the same edit, and the one
        that quietly leaves a consumer hook invoking something that is gone."""
        assert self._block(GATES) == self._block(GATES[:-1])

    def test_the_block_contains_no_gate_key_or_script_at_all(self):
        rendered = self._block(GATES)
        assert _offenders(rendered, {entry.key for entry in GATES}) == []
        assert _offenders(rendered, {entry.script for entry in GATES}) == []

    def test_the_block_is_one_command(self):
        """Thirteen commands became one. Counting them is how "it still names a
        profile, and also lists every gate underneath" gets caught."""
        rendered = self._block(GATES)
        assert rendered.count(f"{COMMAND_NAME}:") == 1


class TestTheRegistryIsTheOnlyEnumeration:
    def test_the_installer_no_longer_holds_its_own_gate_list(self):
        """E1. `MANAGED_GATES` moved; a module that still defines it is a
        second list, and the second list is the one that drifts."""
        import install_workspace_hooks

        assert not hasattr(install_workspace_hooks, "MANAGED_GATES")
        assert not hasattr(install_workspace_hooks, "PY_GLOB")

    def test_gate_coverage_keeps_its_own_suffix_table(self):
        """E6. It answers a different question — is any gate looking at this
        *file type* at all — and folding it into the registry would change what
        that gate reports."""
        import gate_coverage_check

        assert gate_coverage_check.GATED_SUFFIXES
