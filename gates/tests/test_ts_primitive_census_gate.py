"""AC3 and AC4 — the primitive census, its dated allowlist, and the burn-down.

``empty.tsx`` and ``item.tsx`` shipped in this kit with zero importers
(`lor-what-new-83`). The reference has the same primitives *and imports them* —
18 files import its shared dialog. A primitive nobody imports is not a primitive,
it is a file, and the kit cannot tell the difference without counting.

The operator's answer (artifact fa048323) was **record them, delete nothing**: a
dated allowlist of today's zero-importer primitives that may only shrink, naming
the missing product app as the reason. So this gate's job is to stop the set
growing, not to empty it.

## Two contracts a number cannot carry

**What a primitive is** is fixed by spec: an exported Capitalized symbol defined
in a ``.tsx`` under the source root, excluding SCREAMING_CASE constants and
``*Props`` types. The looser reading that counts module constants (``ANY``,
``BORDER``, ``COMPACT``, ``EMPTY``, ``HOME``, ``ICON``, ``LAYER``, ``MAX``,
``MIN``, ``PANE``, ``RECT``, ``SCREEN``, ``XY``, ``ZOOM`` …) is the mistake that
produced the figure 27 plan v6 records. Every exclusion is driven here.

**What an importer is** the criterion does not fix, and it moves the answer by
ten entries. Measured on the clean worktree at c531dee51fd1: counting a barrel
``index.ts`` re-export as an importer gives 15 zero-importer primitives;
excluding it gives 25. The spec's figure of 24 is the second reading, and that
is the one asserted here — a primitive reachable only because its own area's
barrel re-exports it has no *consumer*, which is precisely the condition the
census exists to make visible. ``TestWhatCountsAsAnImporter`` pins it as
behaviour rather than leaving it to whichever regex the gate ships with.

**No figure is hard-coded against this repository.** The allowlist is measured at
the commit that introduces it and may only shrink; 16, 18, 24 and 27 are all
historical, and writing any of them down today makes the gate red on arrival.
Every case below builds its own small repo and states its own expected set.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from conftest import GATES_DIR, whole_tree_scope
from repo_paths import GATES_ROOT

sys.path.insert(0, str(GATES_DIR))

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

GATE = "ts_primitive_census_check.cjs"

#: The gate's own record: the dated allowlist and the burn-down, in one file.
#: ``source_root`` is a path, not a tier list — AC6 forbids a second
#: shared/feature *enumeration*, and this names the tree the census counts.
RECORD = "gates/lore_eden_gates/primitive_census_allowlist.json"


def record(**overrides) -> str:
    base = {
        "source_root": "ts/src",
        "measured_at": "2026-12-22",
        "measured_at_sha": "c531dee51fd1c45498da3b355b2e013f572ce2ba",
        "reason": "no product app exists in this repository; lor-what-new-61 builds it",
        "primitives": [],
        "font_size_literals": 0,
    }
    base.update(overrides)
    return json.dumps(base, indent=2) + "\n"


def census_repo(repo, *, allowlist: list[str], literals: int = 0, **extra):
    """A repo with a `ts/src` tree the census can count, and a record to check."""
    repo.write("package.json", json.dumps({"name": "graded", "private": True}) + "\n")
    repo.write(".lore-eden-gates.json", json.dumps({"css_token_source": "ts/src/tokens/specs.ts"}) + "\n")
    repo.write("ts/src/tokens/specs.ts", 'export const tokenSpecs = { a: { css: "--a", value: "1px" } };\n')
    repo.write(RECORD, record(primitives=allowlist, font_size_literals=literals, **extra))
    repo.commit("layout")
    return repo



#: A node process that could not load the gate, or threw before grading. It
#: exits **1**, which is also the gate's own "found a violation" code — so every
#: ``assert result.returncode == 1`` in this file is green against a gate that
#: does not exist. Seven of them were, before this guard: the suite reported
#: "7 passed" on a tree with no gate script in it at all.
_CRASHED = (
    "MODULE_NOT_FOUND",
    "Cannot find module",
    "SyntaxError",
    "ReferenceError",
    "TypeError:",
    "UnhandledPromiseRejection",
)


def assert_graded(result) -> None:
    """The gate ran and reached a verdict, rather than failing to start."""
    text = f"{result.stdout}\n{result.stderr}"
    for marker in _CRASHED:
        assert marker not in text, (
            f"the gate crashed rather than grading ({marker}); exit code 1 here is node's, "
            f"not a finding:\n{text}"
        )

def run(repo, *args):
    result = repo.gate(GATE, "--repo", str(repo.root), *args)
    assert_graded(result)
    return result


def output(result) -> str:
    """Everything the gate said. A test reading only one stream can assert a
    pass the gate never gave."""
    return f"{result.stdout}\n{result.stderr}"


def assert_examined(result) -> None:
    """A pass that examined nothing is not evidence. A census that counted no
    primitives and printed a pass is the exact shape this library refuses."""
    text = output(result)
    assert "examined 0" not in text, f"the census counted nothing:\n{text}"
    assert "0 primitive" not in text, f"the census counted nothing:\n{text}"


class TestTheDefinitionOfPrimitive:
    """Spec's definition, exclusion by exclusion. Each one is the difference
    between the figure 24 and the figure 27."""

    def test_counts_a_capitalized_export_from_a_tsx(self, repo):
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "Toast" in output(result)
        assert_examined(result)

    def test_does_not_count_a_screaming_case_constant(self, repo):
        # `ANY`, `BORDER`, `COMPACT`, `EMPTY` … — 27 of plan v6's 86 symbols,
        # not one of them a primitive. If this fails, the gate ships the
        # miscount as its contract.
        census_repo(repo, allowlist=[])
        repo.write(
            "ts/src/panes/constants.tsx",
            "export const EMPTY = 0;\nexport const PANE_TIERS = ['a'] as const;\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_does_not_count_a_props_type(self, repo):
        census_repo(repo, allowlist=[])
        repo.write(
            "ts/src/controls/Thing.tsx",
            "export interface ThingProps { a: string }\nexport type OtherProps = { b: number };\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_does_not_count_an_export_from_a_plain_ts_module(self, repo):
        # The definition says `.tsx`. A helper in a `.ts` is not a component,
        # and counting it is how `--fs-display` (a token with no consumer) would
        # end up in a census of components.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/style/Color.ts", "export function Color() { return null; }\n")
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_does_not_count_a_lowercase_export(self, repo):
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/helpers.tsx", "export function useThing() { return null; }\n")
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_does_not_count_a_type_only_export(self, repo):
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Kinds.tsx", "export type Tone = 'ok' | 'crit';\n")
        assert run(repo, "--scope", "worktree").returncode == 0


class TestWhatCountsAsAnImporter:
    """The contract the criterion leaves open, pinned as behaviour.

    Counting barrel re-exports moves the allowlist from 25 entries to 15 on this
    repository's own tree. Ten primitives reachable only through their own
    area's `index.ts` are the problem the census exists to show, so a barrel is
    not an importer.
    """

    def test_a_real_consumer_clears_a_primitive(self, repo):
        # `Shell` is allowlisted and `Toast` is not, which is the whole assertion:
        # the fixture tree has TWO zero-importer primitives, because the thing at
        # the top of an import chain is never imported either. Leaving `Shell`
        # off the list would make this case pass or fail on `Shell` rather than
        # on `Toast`, and the only rule that clears a composition point without
        # recording it — "a primitive that imports another primitive is exempt" —
        # would exempt ChatMessages, NavRail and StatusBar on the real tree,
        # which are exactly the unused composites the census exists to surface.
        census_repo(repo, allowlist=["Shell"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write(
            "ts/src/shell/Shell.tsx",
            "import { Toast } from '../controls/Toast';\nexport function Shell() { return <Toast />; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_a_barrel_re_export_is_not_an_importer(self, repo):
        # `export { Toast } from './Toast'` publishes it. It does not use it.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/index.ts", "export { Toast } from './Toast';\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "Toast" in output(result)

    def test_a_star_re_export_is_not_an_importer_either(self, repo):
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/index.ts", "export * from './Toast';\n")
        assert run(repo, "--scope", "worktree").returncode == 1

    def test_a_test_file_is_not_an_importer(self, repo):
        # "No importer outside `ts/tests`" is the criterion's own wording. A
        # primitive exercised only by its own unit test has no consumer.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write(
            "ts/tests/toast.test.tsx",
            "import { Toast } from '../src/controls/Toast';\nit('renders', () => {});\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)

    def test_the_defining_file_is_not_its_own_importer(self, repo):
        # A component that renders itself recursively would otherwise clear
        # itself, and a tree-view primitive does exactly that.
        census_repo(repo, allowlist=[])
        repo.write(
            "ts/src/controls/Tree.tsx",
            "export function Tree({ depth }: { depth: number }) {\n"
            "  return depth > 0 ? <Tree depth={depth - 1} /> : null;\n"
            "}\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 1

    def test_a_mention_in_a_comment_is_not_an_importer(self, repo):
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write(
            "ts/src/shell/Shell.tsx",
            "// Shell deliberately does not use Toast: see lor-what-new-83.\n"
            "export function Shell() { return null; }\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 1


class TestTheAllowlist:
    def test_an_allowlisted_primitive_passes(self, repo):
        census_repo(repo, allowlist=["Toast"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)
        assert_examined(result)

    def test_a_new_zero_importer_primitive_fails(self, repo):
        # The ratchet. `Toast` is recorded; `Switch` arrived afterwards and has
        # no consumer, which is the growth the allowlist exists to refuse.
        census_repo(repo, allowlist=["Toast"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/Switch.tsx", "export function Switch() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "Switch" in output(result)
        assert "Toast" not in output(result).split("Switch")[0].split("\n")[-1]

    def test_the_allowlist_may_shrink(self, repo):
        # A primitive that gained a consumer and is still listed is fine: the
        # list shrinking is the direction the operator asked for, and failing on
        # a stale entry would punish the fix.
        # `Shell` is on the list for the reason given in
        # `test_a_real_consumer_clears_a_primitive`: it is the top of the import
        # chain here, so nothing imports it either.
        census_repo(repo, allowlist=["Toast", "Switch", "Shell"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/Switch.tsx", "export function Switch() { return null; }\n")
        repo.write(
            "ts/src/shell/Shell.tsx",
            "import { Switch } from '../controls/Switch';\nexport function Shell() { return <Switch />; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_the_allowlist_may_not_grow(self, repo):
        # Adding the name to the list instead of adding a consumer is the move
        # the gate has to refuse, and it is indistinguishable from a legitimate
        # edit unless the gate compares against the committed record.
        census_repo(repo, allowlist=["Toast"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/Switch.tsx", "export function Switch() { return null; }\n")
        repo.commit("a new unused primitive, recorded in the tree")
        repo.write(RECORD, record(primitives=["Toast", "Switch"]))
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "grow" in output(result).lower() or "may only shrink" in output(result).lower()

    def test_the_record_names_why_the_set_is_not_empty(self, repo):
        # The operator's answer was "record them, and name the product app as
        # the thing that is missing". A dated list with no reason is a list
        # nobody can retire.
        census_repo(repo, allowlist=["Toast"], reason="")
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "reason" in output(result).lower()

    def test_the_record_is_dated(self, repo):
        census_repo(repo, allowlist=["Toast"], measured_at="")
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)

    def test_a_missing_record_refuses_rather_than_passing(self, repo):
        # The failure mode that matters most: no record means nothing to ratchet
        # against, and a gate that treats that as "no growth detected" has been
        # off since the day the file was deleted.
        census_repo(repo, allowlist=[])
        (Path(repo.root) / RECORD).unlink()
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode != 0, output(result)
        assert RECORD.rsplit("/", 1)[-1] in output(result)

    def test_nothing_is_deleted_to_satisfy_the_gate(self, repo):
        # Out of scope entry 2, as a property of the gate rather than of a diff:
        # a zero-importer primitive on the allowlist is CLEAN, so there is never
        # a reason to reach for deletion to go green.
        census_repo(repo, allowlist=["Toast", "Switch", "Checkbox"])
        for name in ("Toast", "Switch", "Checkbox"):
            repo.write(f"ts/src/controls/{name}.tsx", f"export function {name}() {{ return null; }}\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)
        for name in ("Toast", "Switch", "Checkbox"):
            assert (Path(repo.root) / f"ts/src/controls/{name}.tsx").exists()


class TestTheBurnDown:
    """AC4 — the count of absolute `font-size` literals, which can only fall."""

    SHEET = (
        "/*\n * A fixture sheet; its reason is irrelevant to the census.\n */\n"
        ".a { font-size: 11px; }\n"
        ".b { font-size: 12.5px; }\n"
    )

    def test_prints_the_measured_count(self, repo):
        # A number the gate does not print is a number nobody can check against
        # the record by reading the output.
        census_repo(repo, allowlist=[], literals=2)
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/shell/Shell.tsx", "import { Toast } from '../controls/Toast';\nexport const S = Toast;\n")
        repo.write("ts/src/panes/paneChrome.css", self.SHEET)
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)
        assert "2" in output(result)

    def test_fails_when_the_measured_count_exceeds_the_record(self, repo):
        census_repo(repo, allowlist=[], literals=1)
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/shell/Shell.tsx", "import { Toast } from '../controls/Toast';\nexport const S = Toast;\n")
        repo.write("ts/src/panes/paneChrome.css", self.SHEET)
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "font-size" in output(result)

    def test_passes_and_reports_when_the_count_falls(self, repo):
        # Falling is the point. The gate says the new number so the next commit
        # can lower the record to match, which is what makes it a ratchet rather
        # than a floor.
        census_repo(repo, allowlist=[], literals=5)
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/shell/Shell.tsx", "import { Toast } from '../controls/Toast';\nexport const S = Toast;\n")
        repo.write("ts/src/panes/paneChrome.css", self.SHEET)
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)
        assert "2" in output(result)

    def test_counts_no_var_reference_as_a_literal(self, repo):
        # `font-size: var(--fs-micro)` is the FIX. Counting it would make the
        # burn-down rise every time somebody burns one down.
        census_repo(repo, allowlist=[], literals=0)
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/shell/Shell.tsx", "import { Toast } from '../controls/Toast';\nexport const S = Toast;\n")
        repo.write(
            "ts/src/panes/paneChrome.css",
            "/*\n * A fixture sheet.\n */\n.a { font-size: var(--fs-micro); }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_counts_no_literal_inside_a_comment(self, repo):
        census_repo(repo, allowlist=[], literals=0)
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/shell/Shell.tsx", "import { Toast } from '../controls/Toast';\nexport const S = Toast;\n")
        repo.write(
            "ts/src/panes/paneChrome.css",
            "/*\n * Was `font-size: 9.5px`; raised to the floor by lor-what-new-110.\n */\n"
            ".a { font-size: var(--fs-micro); }\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0


class TestTheCensusCannotBeFooledIntoCountingNothing:
    """Four ways to be absent from a census that reports a pass.

    Each is a *silent* miss: the gate exits 0, prints a count, and the count is
    simply smaller than the tree. ``assert_examined`` catches a census that
    counted nothing at all; it cannot catch one that counted most things.
    """

    def test_a_tsx_holding_a_non_ascii_character_is_still_counted(self, repo):
        # MEASURED, not hypothetical. ``grep`` reads eight `.tsx` files under
        # `ts/src` as *binary* because of a UTF-8 character in their prose —
        # `controls/TabView.tsx`, `chat/ComposerCommandMenu.tsx`,
        # `chat/LiveThinkingStream.tsx`, `chat/ChatMessageBubble.tsx`,
        # `shell/CommandPalette.tsx`, `controls/meter.tsx`, `controls/trend.tsx`,
        # `instances/InstanceRow.tsx` — and prints "Binary file … matches"
        # instead of the line. A census shelling out to `grep` without `-a`
        # under-counts both the primitives in those files and their importers,
        # and the second is the dangerous half: an importer the gate cannot see
        # makes a *live* primitive look like a zero-importer one.
        #
        # The plan named this trap at the top of its handoff. Nothing tested it.
        census_repo(repo, allowlist=[])
        repo.write(
            "ts/src/controls/Toast.tsx",
            "/** A toast \u2014 dismissed on a timer. */\nexport function Toast() { return null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "Toast" in output(result), (
            "a primitive in a file holding an em dash was not counted; the census is "
            f"reading the file as binary:\n{output(result)}"
        )

    def test_an_importer_in_a_file_holding_a_non_ascii_character_still_clears_it(self, repo):
        # The same trap one direction over, and the one that produces a false
        # finding rather than a false pass.
        census_repo(repo, allowlist=["Shell"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write(
            "ts/src/shell/Shell.tsx",
            "/** The shell \u2014 holds the rail and the panes. */\n"
            "import { Toast } from '../controls/Toast';\n"
            "export function Shell() { return <Toast />; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, (
            "an importer in a file holding an em dash was not seen, so a live primitive "
            f"reads as a zero-importer one:\n{output(result)}"
        )

    def test_a_name_in_a_string_literal_is_not_an_importer(self, repo):
        # A comment is already excluded. A string is the same mention with no
        # comment marker: `logDev('Toast is not wired yet')` and a telemetry
        # label `'Toast'` both name it and import nothing. Whatever strips
        # comments has to read strings too, or the exclusion is cosmetic.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write(
            "ts/src/shell/Shell.tsx",
            "export function Shell() {\n"
            "  track('Toast');\n"
            "  return null;\n"
            "}\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 1, (
            "a primitive named only inside a string literal cleared itself"
        )

    def test_an_index_tsx_is_a_barrel_too(self, repo):
        # `isBarrel` asks whether the path ends `/index.ts`. An area whose
        # barrel is a `.tsx` — because it re-exports a component and a type
        # together — is then an ordinary module, and its re-export counts as an
        # importer for every primitive in the area at once.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        repo.write("ts/src/controls/index.tsx", "export { Toast } from './Toast';\n")
        assert run(repo, "--scope", "worktree").returncode == 1, (
            "an index.tsx re-export cleared a primitive that has no consumer"
        )


class TestTheDefinitionsEdges:
    """Export spellings the definition has to decide, and does not say.

    `export default Foo` is live at `ts/src/controls/TabView.tsx:158`, so the
    first of these is not a corner case — it is this tree.
    """

    def test_a_default_export_of_a_named_function_is_the_same_primitive_once(self, repo):
        # `export function TabView(…)` then `export default TabView` is one
        # primitive published twice. Counting it twice puts one name in the
        # census under two identities, and an allowlist can then clear only one.
        census_repo(repo, allowlist=["TabView"])
        repo.write(
            "ts/src/controls/TabView.tsx",
            "export function TabView() { return null; }\nexport default TabView;\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, (
            "one primitive exported twice was counted as two, and the allowlist "
            f"cleared only one of them:\n{output(result)}"
        )

    def test_an_async_exported_component_is_counted(self, repo):
        # `export async function X` matches no `export\s+(const|function|class)`
        # pattern that forgets the modifier, and an async server component is
        # exactly the shape a product app adds first.
        census_repo(repo, allowlist=[])
        repo.write("ts/src/panes/Pane.tsx", "export async function Pane() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "Pane" in output(result)

    def test_a_stale_allowlist_entry_is_reported_not_ignored(self, repo):
        # The allowlist may only shrink, and nothing is deleted — so a name in
        # it that the tree no longer defines means a RENAME, and the renamed
        # primitive is a new zero-importer one under a new name. An allowlist
        # that silently tolerates stale entries lets the set be laundered: add
        # the new name, keep the old, and the count never rises.
        census_repo(repo, allowlist=["Toast", "Gone"])
        repo.write("ts/src/controls/Toast.tsx", "export function Toast() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert "Gone" in output(result), (
            "the allowlist names a primitive the tree does not define and the gate said "
            f"nothing:\n{output(result)}"
        )


class TestThisRepositorysOwnRecord:
    """The gate against this repository, where the number is real.

    No expected figure is written here. The assertion is that the gate passes
    and that its record exists, is dated, and names a reason — the measured
    values are whatever the commit that introduces them measured.
    """

    def test_the_record_exists_and_is_shaped(self):
        path = GATES_ROOT.parent / RECORD
        assert path.is_file(), f"{RECORD} is missing"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data.get("primitives"), list)
        assert isinstance(data.get("font_size_literals"), int)
        assert data.get("measured_at"), "the allowlist is dated or it is not an allowlist"
        assert data.get("reason"), "the record names the product app as what is missing"
        assert data.get("source_root") == "ts/src"

    def test_the_gate_passes_on_this_repository(self):
        import subprocess  # noqa: PLC0415

        root = GATES_ROOT.parent
        result = subprocess.run(
            ["node", str(GATES_DIR / GATE), "--repo", str(root), *whole_tree_scope(root)],
            capture_output=True,
            text=True,
            check=False,
            cwd=root,
        )
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
        assert "examined 0" not in f"{result.stdout}\n{result.stderr}"
