/**
 * AC3, second half — every action Button carries a `consequence`, rendered
 * through `aria-describedby` and a CSS tooltip and **never** through `title`.
 *
 * This is the one requirement in the ticket whose obvious implementation is
 * wrong, so most of this file is written against that implementation rather
 * than against an absent one.
 *
 * `title={consequence}` is one line, passes every test this package had before
 * today, and quietly regresses AC5. `title` is in
 * `gates/lore_eden_gates/ts_ux_states_check.cjs`'s NAMING_ATTRS (line 70), and
 * check 1 passes an icon-only `<button>` as soon as any naming attribute is
 * present — so a Button that always sets `title` silences the accessible-name
 * check for every icon-only button in every consumer, and makes a sentence
 * about what the action leaves behind into the control's *name*. APG rules 4
 * and 5 say it from the other side: a description is not a name.
 *
 * So three of the assertions below are absence assertions, and each names what
 * it would catch. The CSS form also fixes `title`'s own two defects: it never
 * appears on keyboard focus, and it is not reliably announced. `:focus-visible`
 * covers the first and `aria-describedby` covers the second.
 *
 * ## Required means required
 *
 * No default, no optional-with-fallback, no `consequence = ''`. The type is the
 * enumeration: `tsc --noEmit` over `src` and `tests` is what walks all
 * seventeen call sites, including one nobody listed. A runtime default would
 * make every one of them compile and this criterion unfalsifiable.
 *
 * ## The accepted limit
 *
 * A `::after` tooltip cannot escape an `overflow: hidden` ancestor and will
 * clip. Accepted: it is a hint, the description is the `aria-describedby`, and
 * a Tooltip primitive is out of scope for this ticket.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Button } from '../src/controls';
import { SRC, componentFiles, scanAcross } from './primitiveSourceFixture';

const REMOVE = 'Remove the worktree (un-merged work stays on its branch)';

const controlsCss = (): string => readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');

describe('the prop', () => {
  it('does not compile without a consequence', () => {
    /**
     * Type-level only: the element is built inside a function nothing calls, so
     * the assertion belongs to `tsc --noEmit` rather than to the renderer. A
     * `@ts-expect-error` on a line that compiles is itself a typecheck failure,
     * which is what makes this bite in both directions.
     */
    function missing() {
      // @ts-expect-error — `consequence` is required. If this line ever
      // compiles, the prop was made optional and AC3 is not met.
      return <Button>Save</Button>;
    }
    expect(missing).toBeTypeOf('function');
  });

  it('is a string, not a node: a consequence is a sentence', () => {
    function node() {
      // @ts-expect-error — a ReactNode consequence could not be `attr()`-ed
      // into the tooltip, and could not be the description's text either.
      return <Button consequence={<em>careful</em>}>Save</Button>;
    }
    expect(node).toBeTypeOf('function');
  });

  it('has no default anywhere in the definition', () => {
    // The shape that defeats the criterion while passing every render test:
    // `consequence = ''`. Asserted against the source because a default is
    // invisible from the call site.
    const source = readFileSync(join(SRC, 'controls', 'inputs.tsx'), 'utf8');
    expect(source).toMatch(/consequence:\s*string/);
    expect(source).not.toMatch(/consequence\?\s*:/);
    expect(source).not.toMatch(/consequence\s*=\s*['"`]/);
  });
});

describe('how it reaches a screen reader', () => {
  it('is announced as a description, not as the name', () => {
    /**
     * Both halves in one test, because each is false without the other: a
     * description that replaced the name would pass an aria-describedby
     * assertion on its own, and a name that was correct with no description
     * would pass a name assertion on its own.
     */
    render(
      <Button aria-label="Remove worktree" consequence={REMOVE}>
        <svg aria-hidden="true" />
      </Button>,
    );
    const button = screen.getByRole('button', { name: 'Remove worktree' });
    expect(button).toHaveAccessibleName('Remove worktree');
    expect(button).toHaveAccessibleDescription(REMOVE);

    const describedBy = button.getAttribute('aria-describedby');
    expect(describedBy).not.toBeNull();
    const description = document.getElementById(describedBy as string);
    expect(description?.textContent).toBe(REMOVE);
  });

  it('puts the description in a visually-hidden span, not in the label', () => {
    render(<Button consequence={REMOVE}>Remove</Button>);
    const button = screen.getByRole('button', { name: 'Remove' });
    const description = document.getElementById(button.getAttribute('aria-describedby') as string);
    expect(description?.tagName).toBe('SPAN');
    expect(description?.className).toContain('le-sr-only');
    // The visible label is unchanged: the sentence is not in the button's text.
    expect(button.textContent).toContain('Remove');
    expect(button.textContent).not.toContain('un-merged work');
  });

  it('gives each button its own description id, so two buttons do not share one', () => {
    // `getElementById` returns the FIRST match, so a hardcoded id would point
    // every button's description at the first button's sentence.
    render(
      <>
        <Button consequence={REMOVE}>Remove</Button>
        <Button consequence="Stops the run; the container keeps its logs.">Stop</Button>
      </>,
    );
    const ids = screen.getAllByRole('button').map((b) => b.getAttribute('aria-describedby'));
    expect(new Set(ids).size).toBe(2);
    expect(ids).not.toContain(null);
  });

  it('keeps a caller\'s own aria-describedby as well as its own', () => {
    // A Field wires its hint through aria-describedby. Overwriting it would
    // silence the hint — composition failures look like this: both halves
    // correct alone.
    render(
      <>
        <span id="hint-1">Only while the run is stopped.</span>
        <Button aria-describedby="hint-1" consequence={REMOVE}>
          Remove
        </Button>
      </>,
    );
    const button = screen.getByRole('button', { name: 'Remove' });
    expect(button.getAttribute('aria-describedby')).toContain('hint-1');
    expect(button).toHaveAccessibleDescription(/Only while the run is stopped/);
    expect(button).toHaveAccessibleDescription(/un-merged work/);
  });
});

describe('the attribute it must never write', () => {
  it('writes no title, even though title would silence check 1', () => {
    render(
      <Button aria-label="Remove worktree" consequence={REMOVE}>
        <svg aria-hidden="true" />
      </Button>,
    );
    expect(screen.getByRole('button')).not.toHaveAttribute('title');
  });

  it('leaves an icon-only Button with no name still catchable by the gate', () => {
    /**
     * The correct outcome, and the reason for the decision. Because
     * `consequence` writes no naming attribute, an icon-only Button still owes
     * its own `aria-label` — so check 1 still catches the one that forgot.
     */
    render(
      <Button consequence={REMOVE}>
        <svg aria-hidden="true" />
      </Button>,
    );
    const button = screen.getByRole('button');
    expect(button).not.toHaveAttribute('title');
    expect(button).not.toHaveAttribute('aria-label');
    expect(button).toHaveAccessibleName('');
  });

  it('is not reintroduced anywhere in the kit', () => {
    // A future implementer adding `title={consequence}` back — "so it shows on
    // hover in Safari" — is the regression this requirement exists to prevent,
    // and a render test on one component cannot see it. The scan can.
    const hits = scanAcross(componentFiles(), /title=\{[^}]*consequence/);
    expect(hits.map((hit) => `${hit.rel}:${hit.line}`)).toEqual([]);
  });
});

describe('the tooltip the sheet draws', () => {
  it('renders the sentence into a data attribute the CSS can read', () => {
    render(<Button consequence={REMOVE}>Remove</Button>);
    expect(screen.getByRole('button')).toHaveAttribute('data-consequence', REMOVE);
  });

  it('shows on hover AND on keyboard focus', () => {
    // `title`'s first defect: it never appears on focus, so a keyboard operator
    // never sees the consequence at all.
    const css = controlsCss();
    const rules = [...css.matchAll(/([^{}]*data-consequence[^{}]*)\{/g)].map(([, sel]) => sel);
    expect(rules.join(' ')).toContain(':hover');
    expect(rules.join(' ')).toContain(':focus-visible');
    expect(css).toMatch(/content:\s*attr\(data-consequence\)/);
  });

  it('fades in on --t-fast and does not fade out', () => {
    // A tooltip that lingers follows the pointer onto the next control, and
    // `--t-fast` is already this kit's floor, so one step faster is not
    // available. Opacity only: a transform would move a hint the reader is
    // trying to read.
    const after = /\[data-consequence\]::after[^{]*\{([^}]*)\}/.exec(controlsCss())?.[1] ?? '';
    expect(after).not.toBe('');
    expect(after).toMatch(/transition:\s*opacity\s+var\(--t-fast\)/);
    expect(after).not.toMatch(/transition:[^;]*transform/);
  });
});

describe('the visually-hidden utility', () => {
  it('exists, and hides without removing from the accessibility tree', () => {
    /**
     * New in this change: a grep for `sr-only` or `clip-path` across
     * `ts/src/**\/*.css` returned nothing before it. `display: none` and
     * `visibility: hidden` would take the description out of the tree, which is
     * the opposite of what it is for — so the 1px/clip-path form is the one
     * asserted.
     */
    const rule = /\.le-sr-only[^{]*\{([^}]*)\}/.exec(controlsCss())?.[1] ?? '';
    expect(rule).not.toBe('');
    expect(rule).toMatch(/clip-path|clip:/);
    expect(rule).not.toMatch(/display:\s*none/);
    expect(rule).not.toMatch(/visibility:\s*hidden/);
  });
});
