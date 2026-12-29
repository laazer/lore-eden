/**
 * AC7 — TabView's roving focus, its per-instance ids, its token styling, and
 * the count slot that can tell 0 from "not yet".
 *
 * A **repair** of the component that exists, not a second Tabs beside it.
 * `reconcileSelection` is the reason TabView exists, it has its own suite in
 * `primitiveHooks.test.tsx`, and nothing here touches it — that suite is the
 * guard, and this file's last test is the one place the two meet: when the tab
 * set changes and the selection moves, the roving tabIndex has to move with it,
 * or the keyboard lands on a tab that no longer exists.
 *
 * ## The pattern, and where this kit is stricter than it
 *
 * WAI-ARIA's tabs pattern, with automatic activation: every panel is already
 * rendered and merely hidden (`TabView.tsx:131-148`), so showing one costs
 * nothing and APG's manual-activation exception — which is for expensive
 * panels — does not apply. Left and Right **wrap**, because a strip of four
 * tabs that stops at the ends makes the operator reverse direction to reach the
 * neighbour they can see. Home and End are Optional in the pattern and required
 * here, deliberately.
 *
 * Up and Down are **not handled**, and that is asserted rather than left
 * untested: the strip is horizontal in all three of its variants, APG note 3
 * says a horizontal tablist must leave Up and Down to the browser's scrolling,
 * and a well-meaning later edge that adds them takes a scroll away from every
 * operator who uses one.
 *
 * ## The count slot's shape, chosen here
 *
 * D15 requires that a count still in flight renders a Skeleton and never a '0',
 * and a bare `count?: number` cannot say that: `undefined` already means "this
 * tab has no counter". The shape is therefore a discriminated slot, resolved in
 * the type rather than by a sentinel value:
 *
 *     count?: { kind: 'count'; value: number; total?: number } | { kind: 'pending' }
 *
 * Absent is "no counter". `{ kind: 'pending' }` is "a counter, value not
 * arrived". `total` folds the ratio form into the same slot, because a total
 * with no count is not a state this strip has.
 *
 * ## One more attribute this file pins
 *
 * `data-tabview` on the component's root. Two strips on one page have to be
 * told apart to assert that each tab's `aria-controls` resolves inside its own
 * instance, and `container.firstElementChild` cannot do it when both are
 * rendered as siblings of one fragment. The attribute is the component's own
 * answer to "which instance is this", the same role `data-status` plays on
 * StatusPill.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TAB_DIVIDER, TabView } from '../src/controls';
import type { TabEntry } from '../src/controls';
import { SRC } from './primitiveSourceFixture';

const tabsOf = (...keys: string[]): TabEntry[] =>
  keys.map((key) => ({ key, label: key, content: `panel-${key}` }));

const tabs = (): HTMLElement[] => screen.getAllByRole('tab');
const tabNamed = (name: string | RegExp): HTMLElement => screen.getByRole('tab', { name });
const active = (): string => (document.activeElement as HTMLElement | null)?.textContent ?? '';
const selectedTab = (): string =>
  tabs().find((tab) => tab.getAttribute('aria-selected') === 'true')?.textContent ?? '';

/** Focus the active tab, the way Tab into the strip does. */
function focusActive(): HTMLElement {
  const current = tabs().find((tab) => tab.getAttribute('aria-selected') === 'true');
  if (current === undefined) throw new Error('no tab is selected, so none can be focused');
  current.focus();
  return current;
}

describe('roving tabIndex', () => {
  it('puts a single tab stop on the strip, on the active tab', () => {
    // Four tab stops for four tabs is the defect this replaces: an operator
    // tabbing through a page walks every tab in the strip before reaching its
    // panel.
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    const indices = tabs().map((tab) => tab.getAttribute('tabindex'));
    expect(indices).toEqual(['0', '-1', '-1']);
  });

  it('moves the tab stop with the selection', () => {
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    fireEvent.click(tabNamed('c'));
    expect(tabs().map((tab) => tab.getAttribute('tabindex'))).toEqual(['-1', '-1', '0']);
  });
});

describe('the arrow keys', () => {
  it('moves right, and wraps from the last tab to the first', () => {
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('b');
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('c');
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('a');
  });

  it('moves left, and wraps from the first tab to the last', () => {
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowLeft' });
    expect(active()).toBe('c');
  });

  it('activates as it moves, so the panel follows the focus', () => {
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(selectedTab()).toBe('b');
    expect(screen.getByText('panel-b').closest('[role="tabpanel"]')?.hasAttribute('hidden')).toBe(
      false,
    );
  });

  it('skips a divider rather than focusing it', () => {
    // A divider is rendered, not selectable, and skipped by reconciliation —
    // so it must be skipped by the keyboard too, or Right lands on a span with
    // no role and the strip goes quiet.
    render(<TabView tabs={[...tabsOf('a'), TAB_DIVIDER, ...tabsOf('b')]} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('b');
  });

  it('leaves ArrowUp and ArrowDown to the browser', () => {
    // APG note 3: a horizontal tablist must not take the scrolling keys. The
    // strip is horizontal in all three variants and `aria-orientation` is not
    // written, because horizontal is the tablist default.
    render(<TabView tabs={tabsOf('a', 'b', 'c')} />);
    focusActive();
    for (const key of ['ArrowDown', 'ArrowUp']) {
      fireEvent.keyDown(document.activeElement as HTMLElement, { key });
      expect(active()).toBe('a');
      expect(selectedTab()).toBe('a');
    }
  });
});

describe('Home and End', () => {
  it('jumps to the first and the last tab', () => {
    render(<TabView tabs={tabsOf('a', 'b', 'c', 'd')} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'End' });
    expect(active()).toBe('d');
    expect(selectedTab()).toBe('d');
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'Home' });
    expect(active()).toBe('a');
    expect(selectedTab()).toBe('a');
  });
});

describe('the panel', () => {
  it('is reachable by keyboard even when it holds nothing focusable', () => {
    // Without tabIndex=0 a panel of plain text cannot be scrolled or read by a
    // keyboard at all: Tab leaves the strip and skips straight past it.
    render(<TabView tabs={tabsOf('a', 'b')} />);
    const panel = screen.getByText('panel-a').closest('[role="tabpanel"]');
    expect(panel).toHaveAttribute('tabindex', '0');
  });
});

describe('ids are per instance', () => {
  it('generates disjoint id sets for two strips on one page', () => {
    /**
     * `tab-<key>` and `tabpanel-<key>` are document-wide, so two strips sharing
     * a key — and `a`, `b`, `overview`, `logs` are exactly the keys two strips
     * share — produce duplicate ids. `getElementById` returns the FIRST match,
     * so the second strip's `aria-controls` points into the first strip's
     * panels, and a screen reader reads the wrong panel for the right tab.
     */
    render(
      <>
        <TabView tabs={tabsOf('a', 'b')} />
        <TabView tabs={tabsOf('a', 'b')} />
      </>,
    );
    const ids = tabs().map((tab) => tab.id);
    expect(ids.filter((id) => id !== '')).toHaveLength(4);
    expect(new Set(ids).size).toBe(4);

    const panelIds = screen
      .getAllByRole('tabpanel', { hidden: true })
      .map((panel) => panel.id);
    expect(new Set(panelIds).size).toBe(panelIds.length);
  });

  it('resolves every aria-controls inside its own instance', () => {
    render(
      <>
        <TabView tabs={tabsOf('a', 'b')} />
        <TabView tabs={tabsOf('a', 'b')} />
      </>,
    );
    for (const tab of tabs()) {
      const controlled = document.getElementById(tab.getAttribute('aria-controls') ?? '');
      expect(controlled).not.toBeNull();
      // The control for the comparison below: without it, two tabs with no
      // instance root both answer `null`, `null === null`, and the assertion
      // passes for a strip whose ids collide — which is the defect.
      const instance = tab.closest('[data-tabview]');
      expect(instance).not.toBeNull();
      // The panel the tab names is in the same strip as the tab.
      expect(instance).toBe(controlled?.closest('[data-tabview]'));
      expect(controlled?.getAttribute('aria-labelledby')).toBe(tab.id);
    }
  });
});

describe('the count slot', () => {
  it('renders a zero as "0"', () => {
    render(
      <TabView
        tabs={[{ key: 'tasks', label: 'Tasks', count: { kind: 'count', value: 0 }, content: 'x' }]}
      />,
    );
    expect(tabNamed(/Tasks/).textContent).toContain('0');
  });

  it('renders a count that has not arrived as a Skeleton, never as "0"', () => {
    // The same rule as CountBadge's from the other side: 0 is an answer and a
    // count still in flight must not borrow its appearance.
    render(
      <TabView tabs={[{ key: 'tasks', label: 'Tasks', count: { kind: 'pending' }, content: 'x' }]} />,
    );
    const tab = tabNamed(/Tasks/);
    expect(tab.querySelector('.le-skeleton')).not.toBeNull();
    expect(tab.textContent).not.toContain('0');
  });

  it('renders the ratio form as text when a denominator exists', () => {
    render(
      <TabView
        tabs={[
          { key: 'tasks', label: 'Tasks', count: { kind: 'count', value: 9, total: 10 }, content: 'x' },
        ]}
      />,
    );
    // "Tasks 9/10" — one reading, as tabular-nums text, not two badges the eye
    // has to combine.
    expect(tabNamed(/Tasks/).textContent?.replace(/\s+/g, ' ').trim()).toBe('Tasks 9/10');
  });

  it('renders no counter at all when the slot is absent', () => {
    render(<TabView tabs={tabsOf('a')} />);
    expect(tabNamed('a').querySelector('.le-count')).toBeNull();
    expect(tabNamed('a').querySelector('.le-skeleton')).toBeNull();
  });
});

describe('the styling moves to the sheet', () => {
  it('writes no inline style object in the component', () => {
    // `TabView.tsx:122` is an inline `style={{ display: 'flex', overflowX: … }}`
    // and `:129` another for the fullWidth variant. An inline style is a value
    // no theme can reach and no consumer can override.
    const source = readFileSync(join(SRC, 'controls', 'TabView.tsx'), 'utf8');
    expect(source).not.toMatch(/style=\{\{/);
  });

  it('keeps the caller\'s own style prop, which is not the same thing', () => {
    render(<TabView tabs={tabsOf('a')} style={{ marginTop: 4 }} />);
    expect(screen.getByRole('tablist').closest('[data-tabview]')).toHaveStyle({ marginTop: '4px' });
  });
});

describe('where the repair meets the reconciliation', () => {
  it('moves the tab stop when the tab set changes under it', () => {
    /**
     * The one interaction to test together (D15). `reconcileSelection` moves
     * the selection when a tab is added or removed; if the roving tabIndex is
     * computed from a stale key, the strip ends up with a tabIndex 0 on a tab
     * that no longer exists — and the next Tab press lands nowhere.
     *
     * `reconcileSelection` itself is NOT retested here. Its suite is
     * `primitiveHooks.test.tsx`, and it must pass unedited: a roving-focus
     * change that needed it edited would have rewritten the reconciliation.
     */
    const view = render(<TabView tabs={tabsOf('a', 'b', 'c')} defaultSelectedKey="c" />);
    expect(tabs().map((tab) => tab.getAttribute('tabindex'))).toEqual(['-1', '-1', '0']);

    view.rerender(<TabView tabs={tabsOf('b', 'c')} />);
    const after = tabs();
    expect(after.map((tab) => tab.getAttribute('tabindex'))).toEqual(['-1', '0']);
    expect(selectedTab()).toBe('c');

    // And the keyboard still works from there, which is the thing a stale key
    // breaks silently.
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('b');
  });
});

describe('a disabled tab (static QA finding — not skipped)', () => {
  /**
   * `TabDefinition.disabled`'s own doc comment (`TabView.tsx:72-73`) says a
   * disabled tab is "Rendered, announced as disabled, and skipped by the
   * keyboard." `onKeyDown`/`moveTo` walk `keysOf(tabs)`, which does not filter
   * on `disabled`, and the rendered `<button>` carries `aria-disabled` but no
   * `disabled` attribute and no guard in its `onClick` — so a disabled tab is
   * neither skipped by the keyboard nor blocked from a mouse click. Both tests
   * fail against the current implementation.
   */
  it('does not select a disabled tab on click', () => {
    render(<TabView tabs={[...tabsOf('a'), { key: 'b', label: 'B', disabled: true }]} />);
    fireEvent.click(screen.getByRole('tab', { name: 'B' }));
    expect(tabNamed('B').getAttribute('aria-selected')).toBe('false');
  });

  it('skips a disabled tab with ArrowRight', () => {
    render(<TabView tabs={[...tabsOf('a'), { key: 'b', label: 'B', disabled: true }, ...tabsOf('c')]} />);
    focusActive();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(active()).toBe('c');
  });
});
