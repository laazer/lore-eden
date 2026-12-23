"""R8 — four dialog-chrome rules that grade every ``.css`` in scope.

The rule that makes AC7 and AC9 hold in the repositories they exist for. Four
named rules inside ``css_organization_check.py``:

1. ``backdrop-filter`` on any rule. The shell owns the blur.
2. A non-``transparent`` background on a block that also sets
   ``position: fixed|absolute`` together with ``inset: 0``.
3. ``animation`` on a selector matching ``dialog|modal|overlay|sheet``.
4. A stylesheet containing a dialog-panel selector that does not open with a
   header naming what it owns and what the shell supplies — accepted in full or
   as a pointer to the shell's own sheet.

**Every case here plants its own violation, and that is not a style choice.**
After lor-what-new-67 every ``.css`` in this repository is the kit's own and
the only sheet with dialog chrome in it is the shell's, so the rule is green
here *by construction*. A later stage must not read that greenness as evidence
the rule works: these fixtures are the only proof, and
``ts/tests/stylesheetContract.test.ts`` is the other half — that this tree
complies. A clean tree proves nothing about a detector, and a working detector
proves nothing about a tree.

**Two scope assertions carry the design's weight (D14).** The rules must *not*
be scoped by ``token_source_tree()`` the way ``header-reason`` is. In lore-eden
that tree is ``ts/``, which holds every stylesheet, so a tree-scoped rule would
grade everything here and nothing in loregarden or blobert — green by
construction in exactly the repositories AC7 and AC9 exist for. And the shell's
exemption keys on a **declared owner marker in its header**, never on the
filename: renaming a consumer's sheet to ``dialog.css`` must buy it nothing.

The gate must expose ``declares_chrome_owner(lines)``,
``dialog_chrome_findings(lines, code)`` and
``dialog_panel_header_finding(path, lines, code)`` as pure functions and route
all of them through ``check_file``. Both halves are asserted: the units are
what these cases drive, and the ``check_file`` routing is what makes the rules
actually run at pre-commit rather than existing unreferenced.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from repo_paths import GATES_ROOT, REPO_ROOT

sys.path.insert(0, str(GATES_ROOT / "lore_eden_gates"))

from css_organization_check import (  # noqa: E402
    check_file,
    load_token_names_and_colours,
    third_party_packages,
)
from house_rules import load_house_rules  # noqa: E402

#: The waiver, spelled the way this gate's other per-rule markers are.
WAIVER = "css-org: allow-dialog-chrome"

#: The marker a sheet puts in its header to declare it OWNS the dialog chrome.
OWNER_MARKER = "css-org: dialog-chrome-owner"

TOKENS_TS = """
const specs = define({
  accent: { css: "--accent", value: "#34d77f" },
  scrimTint: { css: "--scrim-tint", value: "rgba(10, 8, 18, .62)" },
  scrimBackdrop: { css: "--scrim-backdrop", value: "blur(2px)" },
});
"""

#: A consumer's own blur — rule 1. The shell owns it and nobody else may.
BLURRED = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop { backdrop-filter: blur(6px); }
"""

BLURRED_WAIVED = f"""/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop {{ backdrop-filter: blur(6px); }} /* {WAIVER} (a print preview, not an overlay) */
"""

#: A hand-rolled scrim — rule 2, and the shape blobert ships ten distinct
#: copies of. The header is good so only rule 2 can account for the finding.
SCRIM = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
}
"""

#: The same block, transparent. A full-viewport hit area is not a scrim.
TRANSPARENT_SCRIM = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  background: transparent;
}
"""

#: Fixed and full-bleed with no background at all. Nothing is being painted.
NO_BACKGROUND = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  pointer-events: none;
}
"""

#: A consumer's own entrance — rule 3.
ANIMATED_PANEL = """/*
 * Layout only — the entrance comes from the shared <Dialog> panel, which
 * supplies the backdrop, the elevation and the pop-in. See dialog.css.
 */
.foo-modal-panel { animation: foo-pop 0.22s ease; }
"""

#: The same declaration on something that is not a dialog. Rule 3 is scoped by
#: what the selector names, and a rail that slides is nobody's defect.
ANIMATED_SIDEBAR = """/*
 * The nav rail's own slide, which is not dialog chrome and has no shell to
 * inherit it from. Composition, not values, so a token cannot express it.
 */
.sidebar { animation: slide-in 0.3s ease; }
"""

#: A dialog panel with no header at all — rule 4.
PANEL_NO_HEADER = """.foo-dialog-panel { padding: 16px; }
"""

#: open-design's own pointer, 15 words. "One line per file" is compatible with
#: the 10-word floor; a literal short one-liner is not.
PANEL_POINTER_HEADER = """/* Layout only — the scrim material comes from the shared <Dialog> backdrop. See dialog.css. */
.foo-dialog-panel { padding: 16px; }
"""

#: Nine words. One below ``MIN_HEADER_WORDS``, which is the boundary 8d names.
PANEL_NINE_WORD_HEADER = """/* Layout only, the scrim comes from the shared Dialog backdrop */
.foo-dialog-panel { padding: 16px; }
"""

#: A sheet with no dialog-panel selector in it. Rule 4 asks nothing of it.
NOT_A_DIALOG = """.sidebar { padding: 16px; }
"""


def chrome_repo(repo):
    """A repo laid out like this one: a TypeScript token table under ``ts/``.

    The token source matters for the *other* rules in this gate, not for these
    four — ``TestScope`` below is what asserts these are not scoped to that
    tree. Importers are written for every fixture so the orphan rule does not
    add a second finding to each case and turn a count into a count of the
    wrong thing.
    """
    repo.write("ts/src/tokens/specs.ts", TOKENS_TS)
    repo.write(
        ".lore-eden-gates.json",
        json.dumps({"css_token_source": "ts/src/tokens/specs.ts"}) + "\n",
    )
    repo.write("package.json", json.dumps({"dependencies": {}}) + "\n")
    for name in ("panel.css", "dialog.css", "other.css"):
        repo.write(f"ts/src/x/use-{name}.ts", f"import './{name}';\nexport const X = 1;\n")
    repo.write(
        "app/index.ts", "import './vendor.css';\nimport './panel.css';\nexport const A = 1;\n"
    )
    repo.commit("layout")
    return repo


def rules():
    """The three pure functions, imported inside the call.

    A missing symbol should fail the one assertion that needs it with a
    sentence, not collect-error this whole file including the cases that prove
    the detector works.
    """
    from css_organization_check import (  # noqa: PLC0415
        declares_chrome_owner,
        dialog_chrome_findings,
        dialog_panel_header_finding,
    )

    return declares_chrome_owner, dialog_chrome_findings, dialog_panel_header_finding


def _split(content: str) -> tuple[list[str], list[str]]:
    """``(lines, code)`` the way ``check_file`` computes them."""
    from css_organization_check import _strip_comments  # noqa: PLC0415

    return content.splitlines(), _strip_comments(content).splitlines()


def chrome(content: str) -> list[str]:
    """Rules 1-3 against one sheet's text, as messages."""
    _, dialog_chrome_findings, _ = rules()
    lines, code = _split(content)
    return [f.message for f in dialog_chrome_findings(lines, code)]


def header(content: str, name: str = "panel.css") -> list[str]:
    """Rule 4 against one sheet's text, as messages."""
    _, _, dialog_panel_header_finding = rules()
    lines, code = _split(content)
    finding = dialog_panel_header_finding(Path(name), lines, code)
    return [] if finding is None else [finding.message]


def findings(repo, relpath: str) -> list[str]:
    """Every rule against one stylesheet, unscoped — the whole-file answer."""
    root = Path(repo.root)
    rules_config = load_house_rules(root)
    names, colours = load_token_names_and_colours(root, rules_config)
    path = root / relpath
    return check_file(
        path,
        content=path.read_text(encoding="utf-8"),
        touched_lines=None,
        net_growing=False,
        repo=root,
        token_names=names,
        token_colours=colours,
        third_party=third_party_packages(root),
    )


@pytest.fixture(scope="module")
def shell_sheet() -> str:
    """The shell's own ``dialog.css``, read once for the whole file."""
    path = REPO_ROOT / "ts" / "src" / "controls" / "dialog.css"
    if not path.exists():
        pytest.fail(
            "ts/src/controls/dialog.css does not exist. It is the sheet rules 1-3 exempt, "
            "and without it 8e and 8f are assertions about nothing"
        )
    return path.read_text(encoding="utf-8")


class TestTheRulesAreWired:
    """The rules run through ``check_file``, not merely beside it.

    A pure function nothing calls is a rule that is off, and a rule that is off
    is indistinguishable from a rule that found nothing.
    """

    def test_check_file_reports_a_hand_rolled_scrim(self, repo):
        chrome_repo(repo)
        repo.write("ts/src/x/panel.css", SCRIM)
        found = findings(repo, "ts/src/x/panel.css")
        assert any("inset" in f or "scrim" in f or "backdrop" in f for f in found), found

    def test_check_file_reports_a_headerless_dialog_panel(self, repo):
        chrome_repo(repo)
        repo.write("app/panel.css", PANEL_NO_HEADER)
        found = findings(repo, "app/panel.css")
        assert found, (
            "check_file routed no rule to a dialog-panel sheet outside the token-source "
            "tree; in loregarden and blobert that is every sheet there is"
        )

    def test_the_gate_exposes_each_rule_as_its_own_function(self):
        for rule in rules():
            assert callable(rule)

    def test_the_rules_need_no_new_registry_entry(self):
        # `registry.py` is the only gate list, and
        # `test_no_consumer_enumerates_gates.py` renders each consumer with a
        # synthetic entry and asserts byte-identical output. Rules added inside
        # an existing gate need no wiring at all, and editing a consumer to
        # wire them fails that landed test (8g).
        from registry import GATES  # noqa: PLC0415

        scripts = {getattr(gate, "script", "") for gate in GATES}
        assert "css_organization_check.py" in scripts, sorted(scripts)
        for consumer in (
            "lefthook.yml",
            ".github/workflows/ci.yml",
            "gates/lore_eden_gates/gate_coverage_check.py",
            "gates/scripts/install_workspace_hooks.py",
        ):
            path = REPO_ROOT / consumer
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            assert "dialog-chrome" not in text, (
                f"{consumer} names the new rules. Rules inside an existing gate need no "
                "wiring, and any consumer edit fails test_no_consumer_enumerates_gates.py"
            )


class TestRuleOneTheBlur:
    def test_backdrop_filter_is_a_finding(self):
        assert len(chrome(BLURRED)) == 1, chrome(BLURRED)

    def test_the_waiver_on_the_line_clears_it(self):
        # Rule 2's false-positive surface is the widest of the four and the
        # waiver is the intended answer; this is the case that says it works.
        assert chrome(BLURRED_WAIVED) == []

    def test_a_sheet_with_no_blur_is_clean(self):
        assert chrome(NOT_A_DIALOG) == []


class TestRuleTwoTheScrim:
    def test_a_full_viewport_background_is_a_finding(self):
        assert len(chrome(SCRIM)) == 1, chrome(SCRIM)

    def test_transparent_is_not_a_scrim(self):
        assert chrome(TRANSPARENT_SCRIM) == []

    def test_inset_zero_with_no_background_is_not_a_scrim(self):
        assert chrome(NO_BACKGROUND) == []

    def test_all_four_offsets_at_zero_counts_as_inset_zero(self):
        # `inset: 0` is the short spelling; a detector that reads only the short
        # one is a style rule, and the long one is what most of the forty
        # hand-written overlays are written in.
        longhand = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
.foo-modal-backdrop {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  left: 0;
  background: rgba(0, 0, 0, 0.5);
}
"""
        assert len(chrome(longhand)) == 1, chrome(longhand)

    def test_a_background_on_a_statically_positioned_block_is_clean(self):
        # The rule is about a sheet covering the viewport, not about colour.
        static = """/*
 * A card's own surface, which is neither fixed nor full-bleed and is therefore
 * not a scrim by any reading of this rule.
 */
.foo-card { background: var(--accent); }
"""
        assert chrome(static) == []


class TestRuleThreeTheEntrance:
    def test_animation_on_a_dialog_panel_is_a_finding(self):
        assert len(chrome(ANIMATED_PANEL)) == 1, chrome(ANIMATED_PANEL)

    def test_the_same_animation_on_a_sidebar_is_clean(self):
        assert chrome(ANIMATED_SIDEBAR) == []

    @pytest.mark.parametrize("word", ["dialog", "modal", "overlay", "sheet"])
    def test_each_of_the_four_selector_words_is_matched(self, word):
        text = f"""/*
 * Layout only — the entrance comes from the shared Dialog panel. See dialog.css
 * for what the shell already supplies to every consumer.
 */
.foo-{word}-panel {{ animation: pop 0.3s ease; }}
"""
        assert len(chrome(text)) == 1, (word, chrome(text))

    def test_the_match_is_case_insensitive(self):
        text = """/*
 * Layout only — the entrance comes from the shared Dialog panel. See dialog.css
 * for what the shell already supplies to every consumer.
 */
.fooModalPanel { animation: pop 0.3s ease; }
"""
        assert len(chrome(text)) == 1, chrome(text)

    def test_animation_none_is_not_an_entrance(self):
        # The reduced-motion block every sheet carrying motion must have writes
        # `animation: none`. A rule that flagged it would make the accessibility
        # behaviour the motion gate requires unsatisfiable.
        text = """/*
 * Layout only — the entrance comes from the shared Dialog panel. See dialog.css
 * for what the shell already supplies to every consumer.
 */
@media (prefers-reduced-motion: reduce) {
  .foo-modal-panel { animation: none; }
}
"""
        assert chrome(text) == []


class TestRuleFourTheHeader:
    def test_a_dialog_panel_with_no_header_is_a_finding(self):
        assert len(header(PANEL_NO_HEADER)) == 1

    def test_open_designs_fifteen_word_pointer_is_accepted(self):
        # Accepted in full OR as a pointer, because open-design's own second
        # dialog stylesheet is two lines. A rule that demanded the full
        # statement would be asking for prose nobody reads.
        assert header(PANEL_POINTER_HEADER) == []

    def test_a_nine_word_header_is_a_finding(self):
        # The 10-word floor, `css_organization_check.py:158`, restated at
        # `stylesheetContract.test.ts:126-129`. This is the boundary case: one
        # word below is a label, ten is a sentence.
        assert len(header(PANEL_NINE_WORD_HEADER)) == 1

    def test_a_sheet_with_no_dialog_selector_is_not_asked(self):
        # AC9's "every consumer stylesheet" is read as "a stylesheet containing
        # a dialog-panel selector". A literal reading would put a header on all
        # thirteen `.css` files under ts/src, three of which render no dialog.
        assert header(NOT_A_DIALOG) == []

    def test_the_header_must_open_the_file(self):
        late = """.foo-dialog-panel { padding: 16px; }

/* Layout only — the scrim material comes from the shared <Dialog> backdrop. See dialog.css. */
.foo-dialog-body { overflow: auto; }
"""
        assert len(header(late)) == 1


class TestTheOwnerExemption:
    """8e and 8f — the exemption keys on a declared marker, never on a name."""

    def test_the_shells_own_sheet_passes_all_three(self, shell_sheet):
        # It legitimately does all three of rules 1-3: it declares the blur, it
        # paints the full-viewport scrim and it animates the panel. That is what
        # "the shell owns the chrome" means, and an exemption it did not have
        # would make R6 and R8 contradict each other.
        assert chrome(shell_sheet) == [], chrome(shell_sheet)

    def test_the_shells_sheet_declares_ownership_in_its_header(self, shell_sheet):
        declares_chrome_owner, _, _ = rules()
        assert declares_chrome_owner(shell_sheet.splitlines()), (
            f"ts/src/controls/dialog.css does not carry `{OWNER_MARKER}` in its header, so "
            "its pass above came from somewhere else — a filename, or a rule that is off"
        )

    def test_the_same_sheet_without_the_marker_does_not_pass(self, shell_sheet):
        # The control for the case above. Without it, "the shell passes" is also
        # green for a rule that grades nothing anywhere.
        stripped = shell_sheet.replace(OWNER_MARKER, "the dialog chrome")
        assert OWNER_MARKER not in stripped
        assert chrome(stripped), (
            "the shell's own sheet passes with its owner marker removed, so the exemption "
            "is keyed on something other than the marker"
        )

    def test_a_fixture_named_dialog_css_is_still_graded(self, repo):
        # 8f. Renaming a consumer's sheet to `dialog.css` must buy it nothing.
        chrome_repo(repo)
        repo.write("ts/src/x/dialog.css", SCRIM)
        assert len(chrome(SCRIM)) == 1
        assert findings(repo, "ts/src/x/dialog.css"), (
            "a consumer sheet called dialog.css is exempt; the exemption keys on the "
            "filename rather than on the declared owner marker"
        )

    def test_the_owner_marker_exempts_rules_one_to_three_only(self):
        # An owner is exempt from the chrome prohibitions, not from the rest of
        # the gate. A blanket exemption would make `dialog.css` the place to put
        # anything that failed any rule.
        owner = f"""/*
 * {OWNER_MARKER} — this sheet is the one the shell ships, so it declares the
 * scrim, the elevation and both transitions on behalf of every consumer.
 */
.le-dialog-backdrop {{
  position: fixed;
  inset: 0;
  background: var(--scrim-tint);
  backdrop-filter: var(--scrim-backdrop);
}}
.le-dialog {{ z-index: 9 !important; }}
"""
        assert chrome(owner) == []
        lines, code = _split(owner)
        from css_organization_check import important_findings  # noqa: PLC0415

        assert important_findings(lines, code, frozenset()), (
            "the owner marker cleared the `!important` rule as well; it exempts the three "
            "chrome prohibitions and nothing else"
        )


class TestScope:
    """D14 — every ``.css`` in scope, not only the token-source tree."""

    def test_a_sheet_outside_the_token_source_tree_is_graded(self, repo):
        # `header-reason` is scoped to the tree and goes quiet outside it. These
        # four must not be: in lore-eden the tree is `ts/`, which holds every
        # stylesheet, so a tree-scoped rule grades everything here and nothing
        # in loregarden or blobert — green by construction in exactly the
        # repositories AC7 and AC9 exist for.
        chrome_repo(repo)
        repo.write("app/panel.css", SCRIM)
        assert findings(repo, "app/panel.css"), (
            "a consumer sheet outside ts/ is not graded, which is the failure mode D14 names"
        )

    def test_a_repo_with_no_token_source_is_still_graded(self, repo):
        # loregarden and blobert both leave `css_token_source` unset, so the
        # token-source tree is None there. The chrome rules are the whole point
        # of shipping this to them, and a rule that switched itself off would
        # be a rule that is only ever green.
        repo.write(".lore-eden-gates.json", json.dumps({}) + "\n")
        repo.write("package.json", json.dumps({"dependencies": {}}) + "\n")
        repo.write("src/index.ts", "import './panel.css';\nexport const A = 1;\n")
        repo.write("src/panel.css", SCRIM)
        repo.commit("no token source")
        assert findings(repo, "src/panel.css"), (
            "with no css_token_source the chrome rules went quiet. header-reason is "
            "supposed to; these four are not"
        )


class TestTheDocumentation:
    def test_the_gates_readme_names_the_four_rules_and_the_waiver(self):
        # 8h. A waiver nobody can find is a waiver nobody uses, and the gate
        # gets worked around instead.
        readme = (GATES_ROOT / "README.md").read_text(encoding="utf-8")
        assert WAIVER in readme, f"gates/README.md does not name `{WAIVER}`"
        for phrase in ("backdrop-filter", "inset: 0", "animation"):
            assert phrase in readme, f"gates/README.md does not document the `{phrase}` rule"
