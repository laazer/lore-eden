"""The TypeScript UX-states gate: the four shapes, the look-alikes, the waiver.

Extracted from loregarden's ``.lefthook/scripts/ts_ux_states_check.cjs``. Most
of that gate's value is in the cases that look like violations and are not, so
those are pinned alongside the shapes. Every repo here has no ``node_modules``
of its own; the parser and the scope come from ``ts_gate_harness.cjs``, shared
with the organization and silent-failure gates.
"""

from __future__ import annotations

import shutil

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

GATE = "ts_ux_states_check.cjs"


def ts_repo(repo, relpath: str, content: str):
    """TypeScript under src/, uncommitted so every line is an addition."""
    repo.write("package.json", '{"name":"graded","private":true}\n')
    repo.commit("layout")
    repo.write(relpath, content)
    return repo


def output(result) -> str:
    return f"{result.stdout}\n{result.stderr}"


def run_gate(repo, *files: str):
    return repo.gate(GATE, "--repo", str(repo.root), "--scope", "worktree", *files)


def assert_fails(result, needle: str) -> None:
    assert result.returncode == 1, output(result)
    assert needle in output(result), output(result)


def assert_passes(result) -> None:
    assert result.returncode == 0, output(result)
    assert "examined 1 file(s)" in output(result), output(result)
    assert "user-experience checks passed" in output(result), output(result)


def component(jsx: str, preamble: str = "") -> str:
    return (
        f"{preamble}"
        "export function Row({ close }: { close: () => void }) {\n"
        f"  return (\n    {jsx}\n  );\n"
        "}\n"
    )


class TestUnnamedControls:
    def test_an_icon_only_button_fails(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<button onClick={close}><TrashIcon /></button>"))
        assert_fails(run_gate(repo), "<button> has no text and no aria-label/title")

    def test_an_icon_only_anchor_fails(self, repo):
        ts_repo(repo, "src/Row.tsx", component('<a href="/x"><LinkIcon /></a>'))
        assert_fails(run_gate(repo), "<a> has no text")

    @pytest.mark.parametrize(
        "jsx",
        [
            '<button aria-label="Delete row" onClick={close}><TrashIcon /></button>',
            '<button title="Delete row" onClick={close}><TrashIcon /></button>',
            "<button onClick={close}>Delete</button>",
            "<button onClick={close}>{label}</button>",
        ],
    )
    def test_a_named_button_passes(self, repo, jsx):
        ts_repo(repo, "src/Row.tsx", component(jsx, "const label = 'x';\n"))
        assert_passes(run_gate(repo))

    def test_the_failure_names_the_policy_it_is_half_of(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<button onClick={close}><TrashIcon /></button>"))
        assert_fails(run_gate(repo), "policy/ux-definition-of-done.md")


class TestKeyboardReach:
    def test_onclick_on_a_div_fails(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<div onClick={close}>row</div>"))
        assert_fails(run_gate(repo), "<div onClick> is missing role, tabIndex, a key handler")

    def test_a_div_with_role_tabindex_and_a_key_handler_passes(self, repo):
        jsx = '<div role="button" tabIndex={0} onClick={close} onKeyDown={close}>row</div>'
        ts_repo(repo, "src/Row.tsx", component(jsx))
        assert_passes(run_gate(repo))

    @pytest.mark.parametrize(
        "jsx",
        [
            "<button onClick={close}>Close</button>",
            "<label onClick={close}>Name</label>",
            '<div role="dialog" onClick={(e) => e.stopPropagation()}>panel</div>',
            "<Card onClick={close}>row</Card>",
        ],
    )
    def test_native_controls_containers_and_components_pass(self, repo, jsx):
        # label is clicked through its control; a dialog panel stopping
        # propagation is structure, not a control; a component may well render
        # a button inside, and the gate cannot see in.
        ts_repo(repo, "src/Row.tsx", component(jsx))
        assert_passes(run_gate(repo))


class TestBackdropEscape:
    BACKDROP = '<div role="presentation" onClick={close}>backdrop</div>'

    def test_a_backdrop_in_a_file_that_never_handles_escape_fails(self, repo):
        ts_repo(repo, "src/Modal.tsx", component(self.BACKDROP))
        assert_fails(run_gate(repo), "nothing in this file handles Escape")

    def test_the_same_backdrop_with_an_escape_handler_passes(self, repo):
        escape = (
            "const onKey = (e: KeyboardEvent) => {\n"
            '  if (e.key === "Escape") dismiss();\n'
            "};\n"
        )
        ts_repo(repo, "src/Modal.tsx", component(self.BACKDROP, escape))
        assert_passes(run_gate(repo))

    def test_a_backdrop_is_not_asked_for_tabindex(self, repo):
        # role="presentation" is deliberate: its keyboard obligation is Escape,
        # and demanding tabIndex would ask it to be announced.
        escape = 'const ESC = "Escape";\n'
        ts_repo(repo, "src/Modal.tsx", component(self.BACKDROP, escape))
        result = run_gate(repo)
        assert "is missing" not in output(result), output(result)
        assert_passes(result)


class TestEmptyState:
    FETCHED = (
        "export function Rows() {\n"
        "  const [rows, setRows] = useState<string[]>([]);\n"
        '  useEffect(() => { void fetch("/rows").then((r) => r.json()).then(setRows); }, []);\n'
        "  return <ul>{rows.map((row) => <li key={row}>{row}</li>)}</ul>;\n"
        "}\n"
    )

    def test_a_fetched_list_with_no_empty_case_fails(self, repo):
        ts_repo(repo, "src/Rows.tsx", self.FETCHED)
        assert_fails(run_gate(repo), "rows.map() renders rows")

    def test_the_same_list_with_an_empty_case_passes(self, repo):
        handled = self.FETCHED.replace(
            "  return <ul>", "  if (rows.length === 0) return <p>No rows yet</p>;\n  return <ul>"
        )
        ts_repo(repo, "src/Rows.tsx", handled)
        assert_passes(run_gate(repo))

    def test_a_handwritten_list_is_not_a_fetched_one(self, repo):
        source = self.FETCHED.replace("rows.map", "TABS.map")
        ts_repo(repo, "src/Rows.tsx", source)
        assert_passes(run_gate(repo))

    def test_options_in_a_select_are_not_a_blank_pane(self, repo):
        # `aria-label` is on the select because check 5 grades it too, and an
        # unnamed control is a real finding this fixture does not want to make.
        # The claim here is about check 4 — options are not a blank pane.
        source = self.FETCHED.replace(
            "<ul>{rows.map((row) => <li key={row}>{row}</li>)}</ul>",
            '<select aria-label="Row">{rows.map((row) => <option key={row}>{row}</option>)}</select>',
        )
        ts_repo(repo, "src/Rows.tsx", source)
        assert_passes(run_gate(repo))


class TestTheWaiverContract:
    def test_a_substantive_reason_waives_the_line(self, repo):
        jsx = (
            "<div>\n"
            "      {/* ux-ok: backdrop; Esc closes and the dialog traps focus */}\n"
            "      <div onClick={close}>x</div>\n"
            "    </div>"
        )
        ts_repo(repo, "src/Row.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_the_bare_marker_still_fails(self, repo):
        jsx = "<div>\n      {/* ux-ok: */}\n      <div onClick={close}>x</div>\n    </div>"
        ts_repo(repo, "src/Row.tsx", component(jsx))
        result = run_gate(repo)
        assert_fails(result, "'ux-ok:' with no substantive reason")
        assert "is missing role" in output(result)

    def test_a_short_reason_is_reported_once(self, repo):
        # The source walked up from every touched line beneath a comment block
        # and reported the same marker once per line — three findings for one.
        source = (
            "export function V({ close }: { close: () => void }) {\n"
            "  // ux-ok: meh\n"
            "  // more words about this that are long enough\n"
            "  return <div onClick={close}>x</div>;\n"
            "}\n"
        )
        ts_repo(repo, "src/V.tsx", source)
        result = run_gate(repo)
        assert result.returncode == 1, output(result)
        assert output(result).count("'ux-ok:' with no substantive reason") == 1, output(result)


class TestTheSeams:
    def test_it_runs_without_a_parser_in_the_graded_repo(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<div onClick={close}>row</div>"))
        assert not (repo.root / "node_modules").exists()
        assert_fails(run_gate(repo), "is missing role")

    def test_staged_files_as_lefthook_passes_them(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<div onClick={close}>row</div>"))
        repo.stage("src/Row.tsx")
        result = repo.gate(GATE, "src/Row.tsx")
        assert result.returncode == 1, output(result)
        assert "pre-commit: user-experience check failed" in output(result)

    def test_an_unknown_scope_is_refused(self, repo):
        ts_repo(repo, "src/Row.tsx", component("<div onClick={close}>row</div>"))
        result = repo.gate(GATE, "--repo", str(repo.root), "--scope", "wrokTree")
        assert result.returncode == 1, output(result)
        assert "unknown scope" in output(result)

    def test_an_unparseable_file_is_refused_not_skipped(self, repo):
        ts_repo(repo, "src/Broken.tsx", "export function ( { { {\n")
        result = run_gate(repo)
        assert result.returncode == 1, output(result)
        assert "could not parse" in output(result)


class TestDefectsFixedInExtraction:
    """Each fails against the loregarden source's behaviour."""

    def test_an_image_with_alt_text_names_its_button(self, repo):
        # Accessible-name computation takes an image's alt as the text it
        # contributes. The source reported this — the canonical accessible
        # icon button — as having no name.
        jsx = '<button onClick={close}><img src="/trash.svg" alt="Delete row" /></button>'
        ts_repo(repo, "src/Row.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_an_empty_alt_is_decorative_and_names_nothing(self, repo):
        # The control for the above: alt="" is the explicit "decorative".
        jsx = '<button onClick={close}><img src="/trash.svg" alt="" /></button>'
        ts_repo(repo, "src/Row.tsx", component(jsx))
        assert_fails(run_gate(repo), "<button> has no text")

    def test_a_generic_arrow_in_a_ts_file_is_graded(self, repo):
        # jsx: true for every file made `<T>(...) =>` unparseable in a `.ts`
        # file, and the source skipped what it could not parse — along with
        # the bare waiver in it.
        source = (
            "// ux-ok:\n"
            "export const firstOf = <T>(items: T[]): T | undefined => items[0];\n"
        )
        ts_repo(repo, "src/first.ts", source)
        result = run_gate(repo)
        assert_fails(result, "'ux-ok:' with no substantive reason")
        assert "could not parse" not in output(result)


class TestDefectsFixedInReview:
    """Each fails against the gate as first extracted (PR #59 review)."""

    def test_a_component_child_may_be_the_label(self, repo):
        # A childless component was read as "no text", so a translated label
        # was reported as an unnamed control.
        source = component(
            '<button onClick={close}><FormattedMessage id="save" /></button>',
            preamble='import { FormattedMessage } from "react-intl";\n',
        )
        ts_repo(repo, "src/Row.tsx", source)
        assert_passes(run_gate(repo))

    @pytest.mark.parametrize(
        ("preamble", "jsx"),
        [
            ('import { Trash } from "lucide-react";\n', "<Trash />"),
            ('import { FaTrash } from "react-icons/fa";\n', "<FaTrash />"),
            ("", "<IconTrash />"),
            ("", "<Icons.Trash />"),
        ],
    )
    def test_an_icon_component_still_names_nothing(self, repo, preamble, jsx):
        source = component(f"<button onClick={{close}}>{jsx}</button>", preamble=preamble)
        ts_repo(repo, "src/Row.tsx", source)
        assert_fails(run_gate(repo), "<button> has no text and no aria-label/title")

    def test_a_comment_child_does_not_name_the_control(self, repo):
        # `{/* ... */}` renders nothing, but was read as an unknown expression,
        # so any comment inside an icon-only button let it pass unnamed.
        source = component(
            "<button onClick={close}>{/* the trash can */}<TrashIcon /></button>"
        )
        ts_repo(repo, "src/Row.tsx", source)
        assert_fails(run_gate(repo), "<button> has no text and no aria-label/title")

    def test_a_waiver_on_a_nested_element_does_not_waive_the_control(self, repo):
        # A marker anywhere in the button's span waived it, so the reason
        # written for the inner element excused the unnamed button too.
        jsx = (
            "<button onClick={close}>\n"
            "      <span onClick={close /* ux-ok: the button handles the key path */} />\n"
            "      <TrashIcon />\n"
            "    </button>"
        )
        ts_repo(repo, "src/Row.tsx", component(jsx))
        result = run_gate(repo)
        assert_fails(result, "<button> has no text and no aria-label/title")
        assert "<span onClick>" not in output(result)


class TestUnnamedFormControls:
    """Check 5 — a form control nothing can name (lor-extract-lore-56, AC5).

    The fifth shape, beside the four this gate shipped with. Checks 1 and 2
    cover ``<button>``, ``<a>`` and a clickable div; a raw ``<input>``,
    ``<select>`` or ``<textarea>`` with no accessible name passes all four,
    which is how ``ts/src/chat/ChatComposer.tsx:113`` — a textarea named only by
    its placeholder — sat in a tree whose UX gate was green.

    Both directions are driven here on fixtures, because that is what proves the
    detector rather than the tree: a clean tree says nothing about whether the
    check can see anything, and a check that reports zero may have examined
    nothing.

    The four exemption shapes are each a real construct in this package, and a
    detector that reads attributes alone accuses three of them. They are pinned
    as passes so a later tightening cannot quietly start failing the kit's own
    source.
    """

    def test_an_unnamed_input_fails(self, repo):
        ts_repo(repo, "src/Form.tsx", component('<input type="text" />'))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_an_unnamed_textarea_fails(self, repo):
        ts_repo(repo, "src/Form.tsx", component("<textarea rows={2} />"))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_an_unnamed_select_fails(self, repo):
        ts_repo(repo, "src/Form.tsx", component("<select><option>a</option></select>"))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_a_placeholder_is_not_a_name(self, repo):
        # The assertion that stops a later loosening. Accepting `placeholder`
        # would pass ChatComposer.tsx:113 and the detector would have found
        # nothing at all — and a placeholder disappears the moment the operator
        # types, which is exactly when they would need it. APG rule 4.
        ts_repo(repo, "src/Form.tsx", component('<textarea placeholder="Message" />'))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_the_failure_names_what_to_add(self, repo):
        ts_repo(repo, "src/Form.tsx", component('<input type="text" />'))
        result = run_gate(repo)
        assert "aria-label" in output(result), output(result)

    @pytest.mark.parametrize(
        "jsx",
        [
            '<input type="text" aria-label="Branch name" />',
            '<input type="text" aria-labelledby="branch-label" />',
            # `title` is accepted because NAMING_ATTRS already accepts it for
            # button and a; consistency inside one gate beats a second rule.
            # `ts/src/controls/color.tsx:172` is the live case.
            '<input type="color" title="Pick a colour" />',
        ],
    )
    def test_a_named_control_passes(self, repo, jsx):
        ts_repo(repo, "src/Form.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_an_id_alone_is_not_a_name(self, repo):
        # An `id` is what a label POINTS AT, not a name. Accepting it would pass
        # every control in a form whose labels were never written — and an id is
        # the one attribute such a control always has, because something has to
        # address it.
        ts_repo(repo, "src/Form.tsx", component('<input type="text" id="branch" />'))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_a_label_pointing_at_it_from_the_same_file_names_it(self, repo):
        # The explicit form, which is what `Field` produces once its child is a
        # raw control: the label carries `htmlFor` and the control carries the
        # matching `id`. Matched on the id, not on the mere presence of a label
        # somewhere in the file — two controls and one label is the shape that
        # would otherwise pass both.
        jsx = (
            "<>\n"
            '      <label htmlFor="branch">Branch name</label>\n'
            '      <input type="text" id="branch" />\n'
            "    </>"
        )
        ts_repo(repo, "src/Form.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_a_label_for_a_different_control_does_not_name_this_one(self, repo):
        jsx = (
            "<>\n"
            '      <label htmlFor="branch">Branch name</label>\n'
            '      <input type="text" id="branch" />\n'
            '      <input type="text" id="remote" />\n'
            "    </>"
        )
        ts_repo(repo, "src/Form.tsx", component(jsx))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_an_implicit_wrapping_label_names_the_control(self, repo):
        # `ts/src/controls/ConfirmDialog.tsx:92`. The control IS named — by the
        # label it sits inside — and a reader that looks only at the input's own
        # attributes calls it unnamed. This exemption needs tree context, which
        # is the expensive half of check 5.
        jsx = (
            "<label>\n"
            "      Delete the worktree\n"
            '      <input type="checkbox" />\n'
            "    </label>"
        )
        ts_repo(repo, "src/Confirm.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_an_aria_hidden_control_is_not_in_the_tree_to_name(self, repo):
        # `ts/src/media/FileDropZone.tsx:195` — the file input a styled button
        # clicks for the operator. Demanding a name for a control no
        # accessibility tree contains is asking for the opposite of what
        # aria-hidden means.
        ts_repo(repo, "src/Drop.tsx", component('<input type="file" aria-hidden="true" />'))
        assert_passes(run_gate(repo))

    def test_a_definition_that_spreads_rest_cannot_be_statically_named(self, repo):
        # The whole of `ts/src/controls/inputs.tsx`. The name arrives from the
        # caller through `{...rest}`, and a gate that cannot tell must not
        # accuse — the same rule check 1 already applies to a spread.
        source = (
            "export function TextInput(props: Record<string, unknown>) {\n"
            "  const { ...rest } = props;\n"
            "  return <input {...rest} />;\n"
            "}\n"
        )
        ts_repo(repo, "src/inputs.tsx", source)
        assert_passes(run_gate(repo))

    def test_a_waiver_with_a_reason_is_honoured(self, repo):
        jsx = (
            '<input type="text" /* ux-ok: named by the column header it sits '
            'under, which the grid renders */ />'
        )
        ts_repo(repo, "src/Grid.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_a_bare_waiver_is_not(self, repo):
        jsx = '<input type="text" /* ux-ok: */ />'
        ts_repo(repo, "src/Grid.tsx", component(jsx))
        assert_fails(run_gate(repo), "'ux-ok:' with no substantive reason")

    def test_an_option_is_not_a_control_that_owes_a_name(self, repo):
        # `option` is named by its own text content; demanding an aria-label on
        # every option would be forty findings per select.
        jsx = '<select aria-label="Branch"><option value="main">main</option></select>'
        ts_repo(repo, "src/Form.tsx", component(jsx))
        assert_passes(run_gate(repo))


class TestCheckFiveAdversarial:
    """Check 5 against the attributes a form actually carries.

    ``TestUnnamedFormControls`` drives the shapes the spec enumerates. These are
    the ones a real form has that the enumeration does not reach, and each is
    the gate's own precedent applied one step further:

    * ``alt=""`` is already pinned as "decorative, and names nothing"
      (:class:`TestDefectsFixedInExtraction`). An ``aria-label=""`` — or one
      holding a space — is the same claim about the same kind of attribute, and
      a detector keyed on *presence* accepts it. The loophole matters because
      ``aria-label={t(key)}`` resolves to ``""`` for every key a translation
      file is missing, so a whole form goes unnamed without one line of it
      looking wrong.
    * A control that is not in the accessibility tree owes no name. The
      ``aria-hidden`` exemption says so; ``type="hidden"`` is the same fact
      written in HTML rather than in ARIA, and there is at least one in most
      forms.
    * ``<input type="submit">`` is named by its ``value``, which is neither a
      naming attribute in the gate's list nor text content.
    * The implicit wrapping ``<label>`` wraps; it does not have to wrap
      *directly*. ``<label><span>…</span><input/></label>`` is the ordinary
      styled form of the construct the exemption exists for, and a check that
      looks only at its immediate children accuses it.
    * **Every** unnamed control is reported, not the first. The defect this
      criterion comes from is graphify's ``graph.html`` — 141 checkboxes that
      read as ``checkbox "on"`` — and a gate that stops after one finding per
      file turns 141 into 1 while still exiting non-zero, so nothing looks wrong
      until the 140 are found again by a person.
    """

    def test_an_empty_naming_attribute_names_nothing(self, repo):
        # The three spellings in one fixture rather than three: each gate run
        # spawns node, and the count assertion additionally proves all three
        # were reached rather than the run stopping at the first.
        controls = "\n".join(
            f'      <input type="text" {attr} />'
            for attr in ('aria-label=""', 'aria-label="   "', 'title=""')
        )
        ts_repo(repo, "src/Form.tsx", component(f"<fieldset>\n{controls}\n    </fieldset>"))
        result = run_gate(repo)
        assert result.returncode == 1, output(result)
        assert output(result).count("has no accessible name") == 3, output(result)

    def test_a_hidden_input_is_not_in_the_tree_to_name(self, repo):
        # The HTML spelling of the aria-hidden exemption. A hidden input carries
        # a CSRF token or a form key and is addressed by name, never by a label.
        ts_repo(repo, "src/Form.tsx", component('<input type="hidden" name="csrf" />'))
        assert_passes(run_gate(repo))

    def test_a_submit_input_is_named_by_its_value(self, repo):
        # The three controls whose name comes from `value`. Each is a button
        # written as an input, and demanding an aria-label on one would ask for
        # the name twice. One fixture, one node spawn.
        jsx = (
            "<fieldset>\n"
            '      <input type="submit" value="Save" />\n'
            '      <input type="button" value="Open the backlog" />\n'
            '      <input type="reset" value="Clear" />\n'
            "    </fieldset>"
        )
        ts_repo(repo, "src/Form.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_a_valueless_submit_input_is_still_unnamed(self, repo):
        # The control for the above: without `value` the browser renders its own
        # localised "Submit", which is not a name this form chose.
        ts_repo(repo, "src/Form.tsx", component('<input type="submit" />'))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_a_wrapping_label_names_a_control_it_does_not_wrap_directly(self, repo):
        # The styled form of ConfirmDialog.tsx:92's construct. The label still
        # wraps the control, so the control is still named; a check that looks
        # only at immediate children reports the kit's own markup.
        jsx = (
            "<label className=\"le-check\">\n"
            "      <span>Delete the worktree</span>\n"
            '      <input type="checkbox" />\n'
            "    </label>"
        )
        ts_repo(repo, "src/Confirm.tsx", component(jsx))
        assert_passes(run_gate(repo))

    def test_a_wrapping_label_with_no_text_names_nothing(self, repo):
        # The mirror, and the same judgment the gate already makes about
        # `alt=""`: a label wrapping an icon and a control carries no words, so
        # the control is unnamed and the markup looks correct.
        jsx = (
            "<label>\n"
            "      <TrashIcon />\n"
            '      <input type="checkbox" />\n'
            "    </label>"
        )
        ts_repo(repo, "src/Confirm.tsx", component(jsx))
        assert_fails(run_gate(repo), "has no accessible name")

    def test_every_unnamed_control_is_reported_not_the_first(self, repo):
        # graphify's 141, in miniature. A gate that reports one finding per file
        # still exits 1, so the run looks identical — and the fix lands on one
        # control while 140 stay unnamed.
        rows = "\n".join(f'      <input type="checkbox" name="row{i}" />' for i in range(4))
        ts_repo(repo, "src/Grid.tsx", component(f"<fieldset>\n{rows}\n    </fieldset>"))
        result = run_gate(repo)
        assert result.returncode == 1, output(result)
        assert output(result).count("has no accessible name") == 4, output(result)

    def test_a_waiver_waives_only_the_control_it_is_written_on(self, repo):
        # The same rule the nested-waiver test pins for check 1: a reason
        # written for one control must not excuse the one beside it, or the
        # first waiver in a form silences the form.
        jsx = (
            "<fieldset>\n"
            '      <input type="checkbox" /* ux-ok: named by the column header the grid renders */ />\n'
            '      <input type="checkbox" name="other" />\n'
            "    </fieldset>"
        )
        ts_repo(repo, "src/Grid.tsx", component(jsx))
        result = run_gate(repo)
        assert result.returncode == 1, output(result)
        assert output(result).count("has no accessible name") == 1, output(result)
