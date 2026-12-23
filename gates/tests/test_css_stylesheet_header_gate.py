"""AC2 — a stylesheet under the token-source tree states why it exists.

Twelve stylesheets, 3,010 lines, against one token file. The reference this
ticket surveys has essentially one stylesheet behind 1,099 components, and this
kit is nowhere near that. The rule is not "have fewer sheets": it is that each
one carries, in writing, the reason its styling cannot be expressed in tokens —
so the thirteenth has to make that argument before it lands, and a reviewer can
tell a sheet that earns its place from one that was the path of least
resistance.

**Every case here plants its own violation.** Once the twelve headers land the
tree supplies none, and a rule validated only against a clean tree is a rule
nobody has seen fire — which is the exact shape ``gate_coverage_check.py``'s
docstring was written about one level up.

The gate must expose ``header_reason_finding(path, lines, *, repo, rules)`` as a
pure function and route it through ``check_file``. Both are asserted: the unit
is what these cases drive, and the ``check_file`` routing is what makes the rule
actually run at pre-commit rather than existing unreferenced.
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
  fsBody: { css: "--fs-body", value: "13.5px" },
  border: { css: "--border", value: "rgba(139,123,216,.18)" },
});
"""

#: A header that states a reason, in the shape the twelve real ones take.
GOOD_HEADER = """/*
 * Pane chrome: the header row, the empty state and the primitive picker.
 *
 * These cannot be expressed as tokens because they are *composition* — a grid
 * whose columns depend on which slots a pane was registered with — and a token
 * is one value, not a relationship between three of them.
 */
.pane-header { color: var(--accent); }
"""

#: No header at all.
NO_HEADER = """.pane-header { color: var(--accent); }
"""

#: A header that is a label, not a reason. The failure mode the rule is for:
#: satisfying "has a comment" costs one word.
LABEL_ONLY_HEADER = """/* paneChrome.css */
.pane-header { color: var(--accent); }
"""

#: A reason, but below the first rule, where a reader opening the file does not
#: meet it. "Opens with" is part of the criterion.
LATE_HEADER = """.pane-header { color: var(--accent); }

/*
 * Pane chrome: composition rather than values, which a token cannot express
 * because a token is one value and this is a relationship between three.
 */
.pane-empty { color: var(--border); }
"""


def token_repo(repo):
    """A repo whose ``css_token_source`` is a TypeScript token table.

    Mirrors this repository: ``css_token_source`` is ``ts/src/tokens/specs.ts``,
    so the token-source *tree* the rule is scoped to is ``ts/``. A stylesheet
    outside that tree is a consumer's own and is not graded by this rule, which
    is the scope assertion at the bottom of this file.
    """
    repo.write("ts/src/tokens/specs.ts", TOKENS_TS)
    repo.write(
        ".lore-eden-gates.json",
        json.dumps({"css_token_source": "ts/src/tokens/specs.ts"}) + "\n",
    )
    repo.write("package.json", json.dumps({"dependencies": {}}) + "\n")
    # An importer, so the orphan rule does not add a second finding to every
    # case here and turn each `len(found) == 1` into a count of the wrong thing.
    repo.write("ts/src/panes/index.ts", "import './paneChrome.css';\nexport const P = 1;\n")
    repo.write("ts/src/other/index.ts", "import './other.css';\nexport const O = 1;\n")
    repo.write("app/index.ts", "import './vendor.css';\nexport const A = 1;\n")
    repo.commit("layout")
    return repo


@pytest.fixture(scope="module")
def shipped_stylesheets() -> list[Path]:
    """Every ``.css`` under this repository's own ``ts/src``, read once.

    Module-scoped: the tree is walked for the whole file rather than per
    assertion, which is the standing requirement for a test that scans.
    """
    return sorted((GATES_ROOT.parent / "ts" / "src").rglob("*.css"))


def findings(repo, relpath: str) -> list[str]:
    """Every rule against one stylesheet, unscoped — the whole-file answer."""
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


def header_findings(repo, relpath: str) -> list[str]:
    """Only the header rule's findings, so a case cannot pass on another rule."""
    return [f for f in findings(repo, relpath) if "reason" in f or "header" in f]


class TestTheRuleIsWired:
    """The rule runs through ``check_file``, not merely beside it.

    A pure function nothing calls is a rule that is off, and a rule that is off
    is indistinguishable from a rule that found nothing — which is what this
    whole library refuses.
    """

    def test_check_file_reports_a_reasonless_stylesheet(self, repo):
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", NO_HEADER)
        found = header_findings(repo, "ts/src/panes/paneChrome.css")
        assert found, f"check_file did not route the header rule:\n{findings(repo, 'ts/src/panes/paneChrome.css')}"

    def test_the_gate_exposes_the_rule_as_its_own_function(self, repo):
        # Imported inside the test rather than at module scope: a missing symbol
        # should fail this one assertion with a sentence, not collect-error the
        # whole file including the cases that prove the detector works.
        from css_organization_check import header_reason_finding  # noqa: PLC0415

        assert callable(header_reason_finding)


class TestAReasonlessStylesheetFails:
    def test_a_stylesheet_with_no_header_at_all_is_flagged(self, repo):
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", NO_HEADER)
        found = header_findings(repo, "ts/src/panes/paneChrome.css")
        assert len(found) == 1, found
        assert "paneChrome.css:1" in found[0]

    def test_a_header_that_is_only_a_label_is_flagged(self, repo):
        # The cheapest way to satisfy "has a comment" is the filename. If this
        # passes, the rule grades punctuation.
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", LABEL_ONLY_HEADER)
        assert len(header_findings(repo, "ts/src/panes/paneChrome.css")) == 1

    def test_a_reason_below_the_first_rule_is_flagged(self, repo):
        # "Opens with" is in the criterion. A reason a reader meets on line 40
        # is a reason they meet after deciding what the file is.
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", LATE_HEADER)
        assert len(header_findings(repo, "ts/src/panes/paneChrome.css")) == 1

    def test_an_empty_comment_is_flagged(self, repo):
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", "/* */\n.pane-header { color: var(--accent); }\n")
        assert len(header_findings(repo, "ts/src/panes/paneChrome.css")) == 1


class TestAStatedReasonPasses:
    """The other half. A rule that flags everything satisfies every case above
    and makes the criterion unsatisfiable."""

    def test_a_header_stating_a_reason_is_clean(self, repo):
        token_repo(repo)
        repo.write("ts/src/panes/paneChrome.css", GOOD_HEADER)
        assert findings(repo, "ts/src/panes/paneChrome.css") == []

    def test_a_single_line_comment_carrying_a_sentence_is_clean(self, repo):
        # The rule asks for a reason, not for a particular comment style. A
        # gate that required a specific banner would be grading formatting.
        token_repo(repo)
        repo.write(
            "ts/src/panes/paneChrome.css",
            "/* Composition, not values: the column count depends on which slots "
            "a pane was registered with, and a token is one value. */\n"
            ".pane-header { color: var(--accent); }\n",
        )
        assert findings(repo, "ts/src/panes/paneChrome.css") == []


class TestScope:
    """Only the token-source tree. A consumer's stylesheet is their business."""

    def test_a_stylesheet_outside_the_token_source_tree_is_not_graded(self, repo):
        # `css_token_source` is `ts/src/tokens/specs.ts`, so the tree is `ts/`.
        # A sheet under `app/` has no relationship to our tokens and no claim to
        # answer about them.
        token_repo(repo)
        repo.write("app/vendor.css", NO_HEADER)
        assert header_findings(repo, "app/vendor.css") == []

    def test_a_second_stylesheet_inside_the_tree_is_graded(self, repo):
        # The control for the scope assertion above: without it, "outside is not
        # graded" would also be green for a rule that grades nothing anywhere.
        token_repo(repo)
        repo.write("ts/src/other/other.css", NO_HEADER)
        assert len(header_findings(repo, "ts/src/other/other.css")) == 1

    def test_the_rule_is_off_rather_than_wrong_without_a_token_source(self, repo):
        # No `css_token_source` means no token-source tree to scope to. The rule
        # must go quiet rather than grade every stylesheet in the repository
        # against a tree it had to guess.
        repo.write("app/vendor.css", NO_HEADER)
        repo.write("app/index.ts", "import './vendor.css';\n")
        repo.write(".lore-eden-gates.json", json.dumps({}) + "\n")
        repo.commit("no token source")
        root = Path(repo.root)
        rules = load_house_rules(root)
        names, colours = load_token_names_and_colours(root, rules)
        assert names == frozenset()
        path = root / "app/vendor.css"
        found = check_file(
            path,
            content=path.read_text(encoding="utf-8"),
            touched_lines=None,
            net_growing=False,
            repo=root,
            token_names=names,
            token_colours=colours,
            third_party=third_party_packages(root),
        )
        assert found == []


class TestThisRepositorysOwnStylesheets:
    """The twelve, graded by the gate that will grade them at pre-commit.

    The unit cases above drive synthetic text. This one drives the real tree, so
    a header that satisfies this suite's idea of a reason but not the gate's
    cannot pass here and fail in CI.
    """

    def test_control_the_tree_has_stylesheets_to_grade(self, shipped_stylesheets) -> None:
        # A parametrised sweep over an empty glob reports zero cases and a green
        # run. The whole criterion is about twelve files; if the scan finds none,
        # the sweep below proved nothing and this says so instead.
        assert len(shipped_stylesheets) >= 12, shipped_stylesheets

    def test_every_shipped_stylesheet_states_its_reason(self, shipped_stylesheets) -> None:
        from css_organization_check import header_reason_finding  # noqa: PLC0415

        root = GATES_ROOT.parent
        rules = load_house_rules(root)
        offenders = []
        for path in shipped_stylesheets:
            lines = path.read_text(encoding="utf-8").splitlines()
            finding = header_reason_finding(path, lines, repo=root, rules=rules)
            if finding is not None:
                offenders.append(f"{path.relative_to(root)}: {finding.message}")
        assert offenders == []
