"""AC5 and AC6 — a primitive never imports an adapter, proven on source.

``ts/tests/distOutput.test.ts:333`` already proves this on *built output*: it
walks each primitive subpath's emitted bundle and asserts no adapter marker
appears in it. That test is the stronger one and it stays. What it cannot do is
run at pre-commit, because it needs `ts/dist`, and a build is not something a
hook can afford. So this gate proves the same property on source, diff-scoped
and with no build — and the two are expected to agree.

## The tiers come from `surface.ts`, and the gate enumerates nothing

This is AC6's half, and it is why these cases mutate a synthetic ``surface.ts``
rather than asserting against this repository's real tiers. A gate carrying its
own list of adapter directories would pass every test written against today's
tree and go silently wrong the day a third adapter is added — which is exactly
the drift ``registry.py``'s docstring describes ("the gate list existed in four
places and had already drifted"). ``TestTheTiersComeFromSurfaceTs`` moves a
directory between tiers and asserts the *verdict* moves with it. A gate that
restated the list would fail those two cases and nothing else.

## The direction matters

``sockets/thinkingTransport.ts:25-26`` imports ``../chat/thinking``. That is
adapter → primitive and it is legal: an adapter is allowed to know the
primitives it carries over a wire. A gate keyed on "these two directories are
special" rather than on the direction would flag it, and the first thing anyone
would do is waive the rule.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import GATES_DIR, whole_tree_scope
from repo_paths import GATES_ROOT

sys.path.insert(0, str(GATES_DIR))

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

GATE = "ts_layering_check.cjs"

#: A `surface.ts` in the real one's shape: two exported arrays, nothing else the
#: gate is allowed to need.
SURFACE_TEMPLATE = """export type Tier = 'primitive' | 'adapter';

export interface PublicSubpath {{
  subpath: string;
  dir: string;
  tier: Tier;
}}

export const PUBLIC_SUBPATHS: PublicSubpath[] = [
{entries}
];

export const INTERNAL_DIRS: string[] = ['util'];
"""


def surface(**tiers: str) -> str:
    """`surface.ts` with the tiers a case wants, written as the real one writes them."""
    entries = "\n".join(
        f"  {{ subpath: './{dir_}', dir: '{dir_}', tier: '{tier}' }},"
        for dir_, tier in tiers.items()
    )
    return SURFACE_TEMPLATE.format(entries=entries)


DEFAULT_TIERS = {
    "chat": "primitive",
    "controls": "primitive",
    "panes": "primitive",
    "sockets": "adapter",
    "instances": "adapter",
}


def layered_repo(repo, *, tiers: dict[str, str] | None = None):
    repo.write("package.json", json.dumps({"name": "graded", "private": True}) + "\n")
    repo.write("ts/src/surface.ts", surface(**(tiers or DEFAULT_TIERS)))
    repo.write("ts/src/util/ids.ts", "export const id = () => '1';\n")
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
    return f"{result.stdout}\n{result.stderr}"


def assert_examined(result) -> None:
    """A pass over zero files is not a pass. The JS scope helper once meant
    `git diff HEAD` while the orchestrator committed the whole tree at every
    stage boundary, which selected zero files exactly when it mattered."""
    text = output(result)
    assert "examined 0 file(s)" not in text, f"the gate examined nothing:\n{text}"


class TestTheRuleItself:
    def test_a_primitive_importing_an_adapter_fails(self, repo):
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { connect } from '../sockets/transport';\nexport function ChatMessages() { return null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "sockets" in output(result)
        assert "ChatMessages.tsx" in output(result)
        assert_examined(result)

    def test_an_adapter_importing_a_primitive_passes(self, repo):
        # `sockets/thinkingTransport.ts:25-26` → `../chat/thinking`. Legal, and
        # the only remaining cross-tier import in the real tree.
        layered_repo(repo)
        repo.write(
            "ts/src/sockets/thinkingTransport.ts",
            "import { parse } from '../chat/thinking';\nexport const t = parse;\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)
        assert_examined(result)

    def test_a_primitive_importing_a_primitive_passes(self, repo):
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatComposer.tsx",
            "import { Button } from '../controls/Button';\nexport function ChatComposer() { return null; }\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_an_adapter_importing_an_adapter_passes(self, repo):
        layered_repo(repo)
        repo.write(
            "ts/src/instances/client.ts",
            "import { connect } from '../sockets/transport';\nexport const c = connect;\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_a_package_subpath_import_is_caught_too(self, repo):
        # A primitive can reach an adapter the long way round:
        # `from '@lore-eden/ui/sockets'`. Relative-path matching alone misses it.
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { connect } from '@lore-eden/ui/sockets';\nexport function ChatMessages() { return null; }\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 1

    def test_a_type_only_import_is_not_a_dependency(self, repo):
        # `import type` is erased at compile time, so it cannot pull an adapter
        # into a primitive's bundle — which is the property `distOutput.test.ts`
        # measures. Flagging it would disagree with the test this gate mirrors.
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import type { Frame } from '../sockets/transport';\nexport function ChatMessages() { return null as Frame | null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_a_comment_naming_an_adapter_is_not_an_import(self, repo):
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "// Deliberately does not import from ../sockets: chat is a primitive.\n"
            "export function ChatMessages() { return null; }\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0

    def test_an_internal_directory_is_reachable_from_either_tier(self, repo):
        # `util/` is plumbing, not a tier. Treating it as a third tier would
        # flag most of the kit.
        layered_repo(repo)
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { id } from '../util/ids';\nexport function ChatMessages() { return id(); }\n",
        )
        repo.write(
            "ts/src/sockets/transport.ts",
            "import { id } from '../util/ids';\nexport const connect = id;\n",
        )
        assert run(repo, "--scope", "worktree").returncode == 0


class TestTheTiersComeFromSurfaceTs:
    """AC6 — the gate derives, it does not restate.

    These two cases are the whole assertion. The same import is legal or illegal
    depending only on what `surface.ts` says, so a gate carrying its own list
    fails them while passing every case above.
    """

    def test_retiering_a_directory_to_adapter_makes_the_import_illegal(self, repo):
        # `media` is a primitive in the real tree. Declared an adapter here, a
        # primitive importing it must become a finding.
        layered_repo(repo, tiers={**DEFAULT_TIERS, "media": "adapter"})
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { Gallery } from '../media/Gallery';\nexport function ChatMessages() { return null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 1, output(result)
        assert "media" in output(result)

    def test_retiering_a_directory_to_primitive_makes_the_import_legal(self, repo):
        # The mirror, and the one that kills a gate with `sockets` hard-coded:
        # declared a primitive, importing it is fine.
        layered_repo(repo, tiers={**DEFAULT_TIERS, "sockets": "primitive"})
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { connect } from '../sockets/transport';\nexport function ChatMessages() { return null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode == 0, output(result)

    def test_a_directory_surface_ts_does_not_classify_is_reported_not_guessed(self, repo):
        # `surfaceContract.test.ts` already calls an unclassified directory a
        # test failure. The gate must not quietly default it to a tier, because
        # defaulting to `primitive` silently widens the rule and defaulting to
        # `adapter` silently narrows it.
        layered_repo(repo)
        repo.write("ts/src/newarea/Thing.tsx", "export function Thing() { return null; }\n")
        result = run(repo, "--scope", "worktree")
        assert result.returncode != 0, output(result)
        assert "newarea" in output(result)

    def test_a_missing_surface_ts_refuses_rather_than_passing(self, repo):
        # With no tiers there is no rule. A gate that reports a pass here has
        # been off since whenever the file moved.
        layered_repo(repo)
        (Path(repo.root) / "ts/src/surface.ts").unlink()
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { connect } from '../sockets/transport';\nexport function ChatMessages() { return null; }\n",
        )
        result = run(repo, "--scope", "worktree")
        assert result.returncode != 0, output(result)
        assert "surface.ts" in output(result)

    def test_an_unparseable_surface_ts_refuses_rather_than_passing(self, repo):
        layered_repo(repo)
        repo.write("ts/src/surface.ts", "export const PUBLIC_SUBPATHS = /* nothing */;\n")
        repo.write(
            "ts/src/chat/ChatMessages.tsx",
            "import { connect } from '../sockets/transport';\nexport function ChatMessages() { return null; }\n",
        )
        assert run(repo, "--scope", "worktree").returncode != 0


class TestTheGateIsRegisteredOnce:
    """AC6 — `registry.py::GATES` is the one enumeration.

    `MANAGED_GATES` was removed in `acbd478` and
    `gates/tests/test_no_consumer_enumerates_gates.py` fails anything that adds
    a second list, so these two only have to check the entry landed in the right
    place and that nothing else names it.
    """

    def test_both_new_gates_are_in_the_registry(self):
        from registry import GATES  # noqa: PLC0415

        scripts = {entry.script for entry in GATES}
        assert GATE in scripts, sorted(scripts)
        assert "ts_primitive_census_check.cjs" in scripts, sorted(scripts)

    def test_the_installer_does_not_enumerate_them(self):
        # `install_workspace_hooks.py` must stay free of a gate list. The plan
        # named it as the place to register these; the context stage found
        # `MANAGED_GATES` already gone.
        installer = (GATES_DIR / "install_workspace_hooks.py").read_text(encoding="utf-8")
        assert GATE not in installer
        assert "ts_primitive_census_check.cjs" not in installer
        assert "MANAGED_GATES" not in installer

    def test_the_gates_config_gains_no_layer_manifest(self):
        # AC6's absence half, checked from the gates side as well as from
        # `ts/tests/admissionRule.test.ts`: `surface.ts` is the enumeration, and
        # a directory list here would be the second one.
        config = json.loads((GATES_ROOT.parent / ".lore-eden-gates.json").read_text(encoding="utf-8"))
        for key in ("shared_dirs", "feature_dirs", "layers", "layer_manifest", "ts_layers"):
            assert key not in config, key


class TestThisRepositorysOwnTree:
    def test_the_gate_passes_on_this_repository(self):
        root = GATES_ROOT.parent
        result = subprocess.run(
            ["node", str(GATES_DIR / GATE), "--repo", str(root), *whole_tree_scope(root)],
            capture_output=True,
            text=True,
            check=False,
            cwd=root,
        )
        text = f"{result.stdout}\n{result.stderr}"
        assert result.returncode == 0, text
        assert "examined 0 file(s)" not in text, text

    def test_it_agrees_with_the_built_output_test_about_sockets(self):
        # `distOutput.test.ts:333` proves no primitive bundle reaches an
        # adapter, and `sockets/thinkingTransport.ts` imports `../chat/thinking`
        # in the other direction. If this source gate ever flagged that file,
        # the two would disagree and one of them would be waived — so the
        # agreement is asserted rather than assumed.
        root = GATES_ROOT.parent
        offender = root / "ts/src/sockets/thinkingTransport.ts"
        assert offender.is_file(), "thinkingTransport.ts moved; re-check this assertion"
        result = subprocess.run(
            ["node", str(GATES_DIR / GATE), "--repo", str(root), str(offender)],
            capture_output=True,
            text=True,
            check=False,
            cwd=root,
        )
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
