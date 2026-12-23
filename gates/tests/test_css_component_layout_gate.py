"""AC10 — a primitive's own layout is sized by its container, not the viewport.

A published component kit has no viewport of its own. A pane can be a third of a
screen or eighty pixels tall, and the same primitive is drawn in both — so a
``@media (max-width: 720px)`` inside a kit stylesheet is answering a question
about the *browser window* while the thing that actually changed is the pane.
``@container`` is the query that asks the right one.

**The tree supplies no violation.** All eight ``@media`` blocks under ``ts/src``
are ``prefers-reduced-motion: reduce``, which is the reader's own preference and
not a layout decision at all. So every case here plants the query it is meant to
catch, and the exemptions the design chose on purpose are pinned as cases that
must stay clean — a detector that also flagged reduced-motion would make this
criterion unsatisfiable while passing every positive case.

The gate must expose ``component_layout_findings(code)`` as a pure function over
comment-stripped text and route it through ``check_file``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from repo_paths import GATES_ROOT

sys.path.insert(0, str(GATES_ROOT / "lore_eden_gates"))

from css_organization_check import (  # noqa: E402
    check_file,
    load_token_names_and_colours,
    third_party_packages,
)
from house_rules import load_house_rules  # noqa: E402

TOKENS_TS = """
const specs = define({
  accent: { css: "--accent", value: "#34d77f" },
  sp3: { css: "--sp-3", value: "12px" },
});
"""

#: Every stylesheet in these cases carries the header AC2 requires, so a case
#: cannot pass or fail on the other new rule.
HEADER = (
    "/*\n"
    " * A test fixture: the layout rule's own subject, which cannot be a token\n"
    " * because a breakpoint is a relationship between a size and a ruleset.\n"
    " */\n"
)

VIEWPORT_WIDTH_QUERY = HEADER + """
.pane-body { padding: var(--sp-3); }

@media (max-width: 720px) {
  .pane-body { padding: 0; }
}
"""

CONTAINER_QUERY = HEADER + """
.pane-shell { container-type: inline-size; }

@container (max-width: 720px) {
  .pane-body { padding: 0; }
}
"""

REDUCED_MOTION = HEADER + """
.pane-body { transition: transform var(--sp-3); }

@media (prefers-reduced-motion: reduce) {
  .pane-body { transition: none; }
}
"""


def layout_repo(repo):
    repo.write("ts/src/tokens/specs.ts", TOKENS_TS)
    repo.write(
        ".lore-eden-gates.json",
        json.dumps({"css_token_source": "ts/src/tokens/specs.ts"}) + "\n",
    )
    repo.write("package.json", json.dumps({"dependencies": {}}) + "\n")
    repo.write("ts/src/panes/index.ts", "import './paneChrome.css';\nexport const P = 1;\n")
    repo.commit("layout")
    return repo


def findings(repo, relpath: str) -> list[str]:
    root = Path(repo.root)
    rules = load_house_rules(root)
    names, colours = load_token_names_and_colours(root, rules)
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


def detector(source: str) -> list[str]:
    """The rule on its own, over raw text. Imported per call so a missing symbol
    fails one assertion rather than the module's collection."""
    from css_organization_check import _strip_comments, component_layout_findings  # noqa: PLC0415

    return [f.message for f in component_layout_findings(_strip_comments(source).splitlines())]


class TestAViewportQueryFails:
    def test_a_max_width_media_query_is_flagged(self):
        found = detector(VIEWPORT_WIDTH_QUERY)
        assert len(found) == 1, found
        assert "container" in found[0].lower()

    def test_a_min_width_media_query_is_flagged(self):
        assert len(detector(HEADER + "@media (min-width: 340px) { .a { padding: 0; } }\n")) == 1

    def test_a_height_media_query_is_flagged(self):
        # Height is half of `paneTierFor`'s own answer: a pane 900px wide and
        # 90px tall is `compact`. A rule that caught only width would let the
        # vertical half through.
        assert len(detector(HEADER + "@media (max-height: 400px) { .a { padding: 0; } }\n")) == 1

    def test_a_combined_query_is_flagged_once(self):
        # One finding per at-rule, not one per feature: a reader fixing it
        # rewrites the whole query.
        found = detector(HEADER + "@media screen and (min-width: 340px) and (max-width: 719px) { .a { padding: 0; } }\n")
        assert len(found) == 1, found

    def test_a_range_syntax_query_is_flagged(self):
        # `(width >= 340px)` is the modern spelling of the same thing, and a
        # detector keyed only on `min-width:` reads it as clean.
        assert len(detector(HEADER + "@media (width >= 340px) { .a { padding: 0; } }\n")) == 1

    def test_an_aspect_ratio_query_is_flagged(self):
        # Aspect ratio is a viewport-shape question with no container answer. It
        # is in scope because a primitive asking it is asking about the window.
        assert len(detector(HEADER + "@media (min-aspect-ratio: 16/9) { .a { padding: 0; } }\n")) == 1


class TestTheExemptionsStayClean:
    def test_a_reduced_motion_query_is_not_a_layout_query(self):
        # All eight `@media` blocks under `ts/src` are this. A detector that
        # flagged them would make AC10 unsatisfiable without deleting the
        # accessibility behaviour the motion gate requires.
        assert detector(REDUCED_MOTION) == []

    def test_a_container_query_is_the_answer_not_the_offence(self):
        assert detector(CONTAINER_QUERY) == []

    def test_a_print_query_is_not_a_width_query(self):
        assert detector(HEADER + "@media print { .a { color: #000; } }\n") == []

    def test_a_width_declaration_is_not_a_query(self):
        # `width: 340px` on a rule is a size, not a breakpoint. A detector
        # keyed on the word rather than on the at-rule would flag most of the kit.
        assert detector(HEADER + ".a { width: 340px; min-height: 200px; }\n") == []

    def test_prose_about_a_media_query_is_not_a_query(self):
        # The kit documents its decisions at length, and the sentence explaining
        # why there is no width query would otherwise be the only violation.
        source = (
            "/*\n"
            " * No @media (max-width: 720px) here: a pane is not a viewport, so the\n"
            " * breakpoints are @container at paneSize.ts's own thresholds.\n"
            " */\n"
            ".a { padding: var(--sp-3); }\n"
        )
        assert detector(source) == []


class TestTheRuleIsWired:
    def test_check_file_reports_a_viewport_query(self, repo):
        # A pure function nothing calls is a rule that is off.
        layout_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", VIEWPORT_WIDTH_QUERY)
        found = findings(repo, "ts/src/panes/paneChrome.css")
        assert any("container" in f.lower() for f in found), found

    def test_check_file_passes_the_container_form(self, repo):
        layout_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", CONTAINER_QUERY)
        assert findings(repo, "ts/src/panes/paneChrome.css") == []

    def test_check_file_passes_the_reduced_motion_form(self, repo):
        layout_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", REDUCED_MOTION)
        assert findings(repo, "ts/src/panes/paneChrome.css") == []


class TestThisRepositorysOwnStylesheets:
    """The real tree, graded by the gate that will grade it at pre-commit."""

    @pytest.fixture(scope="class")
    def shipped(self) -> list[Path]:
        return sorted((GATES_ROOT.parent / "ts" / "src").rglob("*.css"))

    def test_control_the_tree_has_media_queries_to_classify(self, shipped):
        # "No viewport query under ts/src" is green over a tree with no `@media`
        # at all. The eight reduced-motion blocks are what make it meaningful.
        text = "\n".join(path.read_text(encoding="utf-8") for path in shipped)
        assert text.count("@media") >= 8, text.count("@media")

    def test_no_shipped_stylesheet_keys_a_query_on_a_width_or_height(self, shipped):
        root = GATES_ROOT.parent
        offenders = []
        for path in shipped:
            for message in detector(path.read_text(encoding="utf-8")):
                offenders.append(f"{path.relative_to(root)}: {message}")
        assert offenders == []
