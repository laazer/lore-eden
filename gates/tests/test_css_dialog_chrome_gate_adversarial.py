"""R8's four rules, attacked from both sides.

``test_css_dialog_chrome_gate.py`` plants a violation per rule and asserts each
detector fires. That is the right shape and it leaves two questions a gate that
ships to three repositories has to answer:

**What does a violation look like if the person writing it has read the rule?**
The designed fixtures write ``background: rgba(0, 0, 0, 0.5)``, ``animation:``
and ``backdrop-filter:`` in their canonical spellings. A detector that matched
only those passes every case there and misses the token-valued scrim, the
vendor-prefixed blur and the longhand ``animation-name`` — and the first of
those three is what a consumer reaches for the moment ``--scrim-tint`` is
exported, which is this ticket's own doing.

**What does the rule cost a sheet that is not a dialog at all?** This is the
half with teeth. The rules grade *every* ``.css`` in scope in loregarden (17
``role="dialog"`` files among hundreds of sheets) and in blobert, and the test
design's own checkpoint already names one in-repo false positive the spec did
not (``ts/src/controls/meter.css:68-78``). The cases below name four more
shapes that are ordinary CSS and must stay clean: a sticky header pinned on
three edges, ``position: fixed`` and ``inset: 0`` in two *different* blocks, an
animation whose *name* contains ``modal``, and a commented-out violation. A
gate that cries on those gets ``--no-verify``'d in the consumer repos, and a
disabled gate is indistinguishable from a gate that found nothing.

The third question is narrower and is about the waiver itself: a waiver is a
per-line marker in every other rule of this gate, and the designed suite proves
it clears one violation in a one-line file. A gate implemented as
``if WAIVER in content: return []`` passes that case and switches the whole
sheet off. ``TestTheWaiverIsPerLine`` is what tells the two apart.

Nothing here changes what the four rules are supposed to do. Where a case is
stricter than the designed suite, the docstring quotes the sentence of R8 it is
reading.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from repo_paths import GATES_ROOT, REPO_ROOT

sys.path.insert(0, str(GATES_ROOT / "lore_eden_gates"))

WAIVER = "css-org: allow-dialog-chrome"
OWNER_MARKER = "css-org: dialog-chrome-owner"

#: A header good enough for rule 4, so a case about rules 1-3 yields one finding
#: and not two. Fifteen words, open-design's own shape.
GOOD_HEADER = """/*
 * Layout only — the scrim material comes from the shared <Dialog> backdrop.
 * See ts/src/controls/dialog.css for the sheet itself.
 */
"""


def rules():
    """The three pure functions, imported inside the call.

    A missing symbol fails the assertion that needs it with a sentence rather
    than collect-erroring this whole file, including the cases that are about
    what the rules must *not* do.
    """
    from css_organization_check import (  # noqa: PLC0415
        declares_chrome_owner,
        dialog_chrome_findings,
        dialog_panel_header_finding,
    )

    return declares_chrome_owner, dialog_chrome_findings, dialog_panel_header_finding


def _split(content: str) -> tuple[list[str], list[str]]:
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


@pytest.fixture(scope="module")
def shell_sheet() -> str:
    """The shell's own ``dialog.css``, read once for this whole file."""
    path = REPO_ROOT / "ts" / "src" / "controls" / "dialog.css"
    if not path.exists():
        pytest.fail(
            "ts/src/controls/dialog.css does not exist; it is the one sheet in this tree "
            "the exemption is for, and the owner cases below are about nothing without it"
        )
    return path.read_text(encoding="utf-8")


class TestRuleTwoDoesNotCryOnOrdinaryCss:
    """Rule 2's false-positive surface, which R8 §3 calls the widest of the four.

    Every shape here is CSS a consumer repository is full of, and a finding on
    any of them is a finding nobody will act on.
    """

    def test_a_sticky_header_pinned_on_three_edges_is_clean(self):
        # `position: fixed`, three zero offsets, a real background: every app
        # bar in loregarden and blobert. Not full-bleed, so not a scrim. A rule
        # matching "fixed plus any zero offset plus a background" flags all of
        # them.
        text = GOOD_HEADER + """
.topbar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  background: var(--panel);
}
"""
        assert chrome(text) == [], chrome(text)

    def test_fixed_in_one_block_and_inset_zero_in_another_is_clean(self):
        # The cross-block match. `position:\\s*fixed[\\s\\S]*?inset:\\s*0` over
        # whole-file text joins a tooltip in one rule to a grid in the next, and
        # neither block covers anything. Rule 2 is stated about "a block that
        # also sets" — one block, both declarations.
        text = GOOD_HEADER + """
.tooltip { position: fixed; z-index: 4; }

.grid-fill { inset: 0; background: var(--panel); }
"""
        assert chrome(text) == [], chrome(text)

    def test_inset_zero_with_a_background_but_no_positioning_is_clean(self):
        # `inset` on a statically positioned element does nothing at all.
        text = GOOD_HEADER + """
.card { inset: 0; background: var(--panel); }
"""
        assert chrome(text) == [], chrome(text)

    def test_a_commented_out_scrim_is_clean(self):
        # The gate is handed `code` with comments stripped precisely so a rule
        # reads declarations and not prose. A rule reading `lines` instead
        # flags a sheet whose author deleted the scrim by commenting it out —
        # which is what deleting a scrim looks like in a migration diff.
        text = GOOD_HEADER + """
/* Was a hand-rolled scrim; the shell supplies it now.
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
}
*/
.foo-modal-panel { padding: 16px; }
"""
        assert chrome(text) == [], chrome(text)


class TestRuleTwoReadsTheDeclarationNotTheColour:
    """"A non-transparent background", not "an rgba literal"."""

    def test_a_token_valued_full_viewport_background_is_a_finding(self):
        # The one this ticket creates. `--scrim-tint` is exported by R7, so the
        # next hand-rolled overlay is written `background: var(--scrim-tint)` —
        # tokenised, passing every colour rule in this gate, and still a second
        # scrim competing with the shell's. The designed fixtures are all rgba
        # literals, so a detector keyed on `rgba(` is green for all of them and
        # blind to this.
        text = GOOD_HEADER + """
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  background: var(--scrim-tint);
}
"""
        assert len(chrome(text)) == 1, chrome(text)

    def test_the_background_color_longhand_counts(self):
        text = GOOD_HEADER + """
.foo-modal-backdrop {
  position: fixed;
  inset: 0;
  background-color: #000;
}
"""
        assert len(chrome(text)) == 1, chrome(text)

    def test_background_none_is_not_a_scrim(self):
        # `transparent` has its case in the designed suite; `none` is the other
        # spelling of the same intent and the rule names both.
        text = GOOD_HEADER + """
.foo-modal-backdrop { position: fixed; inset: 0; background: none; }
"""
        assert chrome(text) == [], chrome(text)

    def test_inset_zero_spelled_with_a_unit_counts(self):
        text = GOOD_HEADER + """
.foo-modal-backdrop {
  position: fixed;
  inset: 0px;
  background: rgba(0, 0, 0, 0.5);
}
"""
        assert len(chrome(text)) == 1, chrome(text)


class TestRuleOneTheBlurHasMoreThanOneSpelling:
    def test_the_webkit_prefix_counts(self):
        # Safari needed `-webkit-backdrop-filter` until recently and blobert's
        # overlays are hand-written, so the prefixed spelling is the one a
        # consumer copies. A rule anchored on the bare property is satisfied by
        # deleting four characters.
        text = GOOD_HEADER + """
.foo-modal-backdrop { -webkit-backdrop-filter: blur(6px); }
"""
        assert len(chrome(text)) == 1, chrome(text)

    def test_backdrop_filter_none_is_not_a_blur(self):
        # The reduced-motion and low-end-device escape hatch, and the exact
        # parallel of `animation: none`, which the designed suite protects. A
        # rule that flagged it would make turning the blur *off* a finding.
        text = GOOD_HEADER + """
@media (prefers-reduced-transparency: reduce) {
  .foo-modal-backdrop { backdrop-filter: none; }
}
"""
        assert chrome(text) == [], chrome(text)


class TestRuleThreeIsScopedByTheSelector:
    def test_an_animation_whose_name_contains_modal_is_clean(self):
        # The designed sidebar case animates `slide-in`, so it cannot tell a
        # rule scoped by the selector from one scoped by the whole block. This
        # is the same sidebar with a keyframes name that happens to carry the
        # word, and R8 says "a selector matching dialog|modal|overlay|sheet".
        text = GOOD_HEADER + """
.sidebar { animation: modal-pop 0.3s ease; }
"""
        assert chrome(text) == [], chrome(text)

    def test_the_animation_name_longhand_on_a_panel_is_a_finding(self):
        text = GOOD_HEADER + """
.foo-modal-panel { animation-name: foo-pop; animation-duration: 0.3s; }
"""
        assert len(chrome(text)) == 1, chrome(text)

    def test_a_transition_on_a_panel_is_not_rule_three(self):
        # Deliberate, and recorded in `out_of_scope`: the rules implement AC7's
        # three prohibitions literally and a transition-based entrance is the
        # next thing a determined consumer reaches for. The case exists so that
        # the limit is a decision with a test on it rather than an oversight —
        # if a later ticket widens rule 3, this is the assertion it edits.
        text = GOOD_HEADER + """
.foo-modal-panel { transition: opacity 0.3s ease; }
"""
        assert chrome(text) == [], chrome(text)


class TestTheWaiverIsPerLine:
    """A waiver clears the line it is on, not the file it is in."""

    def test_a_waived_blur_does_not_clear_an_unwaived_scrim(self):
        # The mutation that passes the designed suite: `if WAIVER in content:
        # return []`. Its one fixture is a single-violation file, so a
        # file-scoped waiver and a line-scoped one are the same answer there.
        # Here they differ by exactly one finding, and the file-scoped reading
        # turns one honest exception into a licence for the whole sheet.
        text = GOOD_HEADER + f"""
.print-preview {{ backdrop-filter: blur(6px); }} /* {WAIVER} (a print preview, not an overlay) */

.foo-modal-backdrop {{
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
}}
"""
        found = chrome(text)
        assert len(found) == 1, (
            "a waiver on the blur cleared the hand-rolled scrim four lines below it; the "
            f"waiver is read against the file rather than against the line. Findings: {found}"
        )

    def test_the_waiver_clears_rule_two(self):
        text = GOOD_HEADER + f"""
.meter-fill {{
  position: absolute;
  inset: 0; /* {WAIVER} (a meter fill inside its own track) */
  background: var(--accent);
}}
"""
        assert chrome(text) == [], chrome(text)

    def test_the_waiver_clears_rule_three(self):
        text = GOOD_HEADER + f"""
.foo-sheet-music {{ animation: page-turn 0.3s ease; }} /* {WAIVER} (sheet music, not a sheet) */
"""
        assert chrome(text) == [], chrome(text)


class TestRuleFourReadsForThePointer:
    """R8: a header "naming what it owns and what the shell supplies"."""

    def test_a_ten_word_header_that_names_neither_is_a_finding(self):
        # The designed suite tests the word floor at nine and ten and nothing
        # else, so a pure counter passes it. A counter accepts the header below
        # — twelve words, about colours, naming no owner and no shell — and the
        # convention AC9 exists for is a word count nobody reads.
        text = """/* The colours and the spacing for the main application view, as of today. */
.foo-dialog-panel { padding: 16px; }
"""
        found = header(text)
        assert len(found) == 1, (
            "a twelve-word header naming neither what the sheet owns nor what the shell "
            f"supplies was accepted; rule 4 counts words and reads nothing. Findings: {found}"
        )

    def test_a_dialog_selector_only_inside_a_comment_is_not_asked_for_a_header(self):
        # Rule 4 is "a stylesheet containing a dialog-panel selector". A
        # selector named in prose is not one, and a sheet that mentions the
        # shell in order to say it is not using it would otherwise be required
        # to mention it again in a header.
        text = """/* The nav rail. The dialog panel's own sheet is ts/src/controls/dialog.css. */
.sidebar { padding: 16px; }
"""
        assert header(text) == [], header(text)

    def test_the_owner_marker_is_not_itself_a_header(self, shell_sheet):
        # The designed suite proves the marker exempts rules 1-3 and not
        # `!important`. Rule 4 is the one it would most plausibly be read as
        # exempting too — and must not be: the shell's sheet is the one every
        # consumer author is pointed at, so it is the last file that should be
        # allowed to open with a bare marker and no sentence.
        found = header(shell_sheet, name="dialog.css")
        assert found == [], (
            "the shell's own dialog.css does not satisfy rule 4. Its header carries the "
            f"owner marker, which exempts the three chrome prohibitions and nothing else: {found}"
        )


class TestTheRulesStayQuietOnThisTree:
    """Every ``.css`` under ``ts/src`` is graded, and the tree has to be clean.

    ``stylesheetContract.test.ts`` asserts this from the TypeScript side with
    regexes of its own. This is the same question asked of the gate's actual
    functions, which is the only version of it that can be wrong in the
    direction that matters — the gate runs at pre-commit in three repositories
    and the TypeScript regexes run in one.
    """

    def test_no_stylesheet_in_the_kit_trips_a_chrome_rule(self):
        declares_chrome_owner, _, _ = rules()
        offenders: dict[str, list[str]] = {}
        for path in sorted((REPO_ROOT / "ts" / "src").rglob("*.css")):
            content = path.read_text(encoding="utf-8")
            if declares_chrome_owner(content.splitlines()):
                continue
            found = chrome(content)
            if found:
                offenders[str(path.relative_to(REPO_ROOT))] = found
        assert offenders == {}, offenders

    def test_every_dialog_panel_stylesheet_in_the_kit_carries_its_header(self):
        offenders: dict[str, list[str]] = {}
        for path in sorted((REPO_ROOT / "ts" / "src").rglob("*.css")):
            found = header(path.read_text(encoding="utf-8"), name=path.name)
            if found:
                offenders[str(path.relative_to(REPO_ROOT))] = found
        assert offenders == {}, offenders


class TestTheGateStaysCheap:
    """The gate is a pre-commit hook; the rules may not import the world.

    ``css_organization_check.py`` runs on every commit that touches a
    stylesheet in three repositories. A rule that reached for a CSS parser, or
    for anything that pulls one in, would be paid for on each of them.
    """

    def test_the_gate_imports_no_third_party_css_parser(self):
        source = (GATES_ROOT / "lore_eden_gates" / "css_organization_check.py").read_text(
            encoding="utf-8"
        )
        for module in ("tinycss", "cssutils", "cssselect", "lxml", "bs4"):
            assert f"import {module}" not in source, (
                f"css_organization_check.py imports {module}; every commit touching a "
                "stylesheet in three repositories pays for that import"
            )

    def test_the_rules_answer_from_a_sheets_own_text(self):
        # All three are documented as pure functions over `(lines, code)`: no
        # path, no repository, no config. R8's exemption is deliberately a
        # marker *in the file* rather than anything looked up, so a rule that
        # needed the repo to answer could not be the rule R8 describes — and
        # could not be driven by a string the way every case here drives it.
        text = GOOD_HEADER + ".foo-modal-panel { animation: pop 0.3s ease; }\n"
        assert len(chrome(text)) == 1, chrome(text)
