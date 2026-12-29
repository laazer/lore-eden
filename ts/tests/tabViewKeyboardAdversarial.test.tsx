/**
 * AC7 adversarially — the strips and the key presses `tabViewKeyboard.test.tsx`
 * does not send.
 *
 * It drives a three-tab strip through the pattern. These are the shapes a real
 * caller builds and the presses a real keyboard produces, each of which a
 * correct-looking roving-focus handler gets wrong:
 *
 *   1. **A strip of one.** `(i + 1) % length` is right; `tabs[i + 1]` with a
 *      wrap-around branch is nearly right and reads `tabs[1]` of a one-element
 *      array. The crash — or the focus going to `undefined` — happens only at
 *      length 1, and a one-tab strip is what every TabView looks like for the
 *      first render of a list that is still loading.
 *   2. **A strip with no tabs at all, or only dividers.** `tabs=[]` is what a
 *      filtered set yields; `reconcileSelection` already answers `''` for it
 *      (`TabView.tsx:60`). An arrow press must not throw into the consumer's
 *      error boundary.
 *   3. **A modified arrow.** `Alt+ArrowRight` is Back in every browser, and
 *      `Cmd+ArrowRight` is end-of-line on macOS. A handler that keys on
 *      `event.key` alone swallows both, and the operator loses a navigation
 *      shortcut on every page with a tab strip. This is the exact shape of the
 *      Up/Down rule the contract suite already pins, applied to the keys that
 *      *are* handled.
 *   4. **A controlled strip.** With `selectedKey` set, the caller owns the
 *      selection and the component may only ask. The contract suite drives the
 *      uncontrolled form; a roving handler that calls `setInternalKey` and
 *      assumes the paint follows makes a controlled strip jump to a tab the
 *      caller never selected — and then back, on the next render.
 *   5. **The invariant after every press, not after one.** "Exactly one tabIndex
 *      0" is asserted there at rest and after a click. Asserting it after each
 *      press of a long sequence is what catches a handler that sets the new tab
 *      to 0 without clearing the old one — two tab stops, visible to nobody
 *      until an operator tabs through the page.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { TAB_DIVIDER, TabView } from '../src/controls';
import type { TabEntry } from '../src/controls';

const strip = (...keys: string[]): TabEntry[] =>
  keys.map((key) => ({ key, label: key, content: `panel-${key}` }));

const allTabs = (): HTMLElement[] => screen.queryAllByRole('tab');
const focusedLabel = (): string => (document.activeElement as HTMLElement | null)?.textContent ?? '';
const press = (key: string, init: Record<string, unknown> = {}): void => {
  fireEvent.keyDown(document.activeElement as HTMLElement, { key, ...init });
};

/** Focus whichever tab the strip says is selected. */
function focusSelected(): void {
  const current = allTabs().find((tab) => tab.getAttribute('aria-selected') === 'true');
  current?.focus();
}

/** The roving invariant: one tab stop on the strip, and it is the selected tab. */
function expectOneTabStop(where: string): void {
  const stops = allTabs().filter((tab) => tab.getAttribute('tabindex') === '0');
  expect(stops.length, `${where}: ${stops.length} tab stops`).toBe(1);
  expect(stops[0].getAttribute('aria-selected'), where).toBe('true');
}

describe('a strip of one tab', () => {
  it('stays on it through every key the pattern handles', () => {
    // `% length` is correct here and `tabs[i + 1]` is not, and the two are
    // indistinguishable at any length above one.
    render(<TabView tabs={strip('only')} />);
    focusSelected();
    for (const key of ['ArrowRight', 'ArrowLeft', 'Home', 'End', 'ArrowRight']) {
      press(key);
      expect(focusedLabel(), key).toBe('only');
      expectOneTabStop(`after ${key}`);
    }
  });
});

describe('a strip with nothing selectable in it', () => {
  it('renders and takes an arrow press without throwing, with no tabs', () => {
    // `reconcileSelection` already answers '' for an empty set; the keyboard
    // handler has to agree, or a filtered list that matched nothing takes the
    // consumer's error boundary down with it.
    const { container } = render(<TabView tabs={[]} />);
    expect(allTabs()).toHaveLength(0);
    expect(() => fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowRight' })).not.toThrow();
    expect(container.querySelector('[role="tablist"]')).not.toBeNull();
  });

  it('takes an arrow press on a strip that is only dividers', () => {
    expect(() => {
      render(<TabView tabs={[TAB_DIVIDER, TAB_DIVIDER]} />);
      fireEvent.keyDown(screen.getByRole('tablist'), { key: 'End' });
    }).not.toThrow();
    expect(allTabs()).toHaveLength(0);
  });

  it('wraps past a trailing divider rather than onto it', () => {
    // The contract suite skips a divider between two tabs. A divider at the end
    // is the one a `% length` over the full entry array lands on, because the
    // wrap point and the divider coincide there and nowhere else.
    render(<TabView tabs={[...strip('a', 'b'), TAB_DIVIDER]} />);
    focusSelected();
    press('ArrowRight');
    expect(focusedLabel()).toBe('b');
    press('ArrowRight');
    expect(focusedLabel()).toBe('a');
  });
});

describe('a modified arrow belongs to the browser', () => {
  it.each([
    ['altKey', 'Back, in every browser'],
    ['metaKey', 'end-of-line, on macOS'],
    ['ctrlKey', 'a window-manager binding on Linux'],
  ])('leaves %s + ArrowRight alone (%s)', (modifier) => {
    render(<TabView tabs={strip('a', 'b', 'c')} />);
    focusSelected();
    press('ArrowRight', { [modifier]: true });
    expect(focusedLabel()).toBe('a');
    expect(allTabs()[0].getAttribute('aria-selected')).toBe('true');
  });

  it('leaves Shift+Home alone, which is a selection gesture and not a jump', () => {
    render(<TabView tabs={strip('a', 'b', 'c')} />);
    allTabs()[2].focus();
    press('Home', { shiftKey: true });
    expect(focusedLabel()).toBe('c');
  });
});

describe('a controlled strip is the caller\'s to change', () => {
  it('asks rather than moves: onSelect fires and the selection does not', () => {
    /**
     * With `selectedKey` given, `active` is the caller's value
     * (`TabView.tsx:88`). A roving handler that treats its own `setInternalKey`
     * as the answer paints a selection the caller never chose — and the caller's
     * next render snaps it back, so the operator sees the tab flicker and land
     * where it started.
     */
    const onSelect = vi.fn();
    render(<TabView tabs={strip('a', 'b', 'c')} selectedKey="a" onSelect={onSelect} />);
    focusSelected();
    press('ArrowRight');

    expect(onSelect).toHaveBeenCalledWith('b');
    const selected = allTabs().filter((tab) => tab.getAttribute('aria-selected') === 'true');
    expect(selected).toHaveLength(1);
    expect(selected[0].textContent).toBe('a');
  });

  it('puts the tab stop where the caller says, not where the keyboard went', () => {
    // The roving index is derived from the selection, so in a controlled strip
    // it is derived from the caller. A handler holding its own cursor would
    // disagree with the paint here and nowhere in the uncontrolled suite.
    const view = render(<TabView tabs={strip('a', 'b', 'c')} selectedKey="a" />);
    focusSelected();
    press('ArrowRight');
    expectOneTabStop('controlled, after ArrowRight');

    view.rerender(<TabView tabs={strip('a', 'b', 'c')} selectedKey="c" />);
    expectOneTabStop('controlled, after the caller selected c');
    expect(allTabs()[2].getAttribute('tabindex')).toBe('0');
  });
});

describe('the roving invariant after every press of a long sequence', () => {
  it('never leaves two tab stops, or none, anywhere in a full traversal', () => {
    // Twice round a four-tab strip in both directions, with the invariant read
    // after each press. A handler that sets the new stop before clearing the old
    // one has two for one render — which no end-state assertion can see.
    render(<TabView tabs={strip('a', 'b', 'c', 'd')} />);
    focusSelected();
    const sequence = [
      ...Array<string>(5).fill('ArrowRight'),
      ...Array<string>(5).fill('ArrowLeft'),
      'End',
      'Home',
      'End',
    ];
    sequence.forEach((key, i) => {
      press(key);
      expectOneTabStop(`press ${i} (${key})`);
      expect(document.activeElement, `press ${i} (${key}) left focus nowhere`).not.toBe(
        document.body,
      );
    });
    // Five rights then five lefts over four tabs is a net zero — the traversal
    // comes back to 'a', which is what makes wrapping a cycle rather than a
    // drift — and the trailing End leaves it on the last tab.
    expect(focusedLabel()).toBe('d');
  });
});

describe('two strips on one page do not reach into each other', () => {
  it('moves focus only inside the strip the key was pressed in', () => {
    render(
      <div>
        <TabView tabs={strip('a1', 'b1')} />
        <TabView tabs={strip('a2', 'b2')} />
      </div>,
    );
    const [first, , second] = allTabs();
    expect(second.textContent).toBe('a2');

    first.focus();
    press('ArrowRight');
    expect(focusedLabel()).toBe('b1');
    // The second strip is untouched: still selected on its own first tab, still
    // holding its own single tab stop.
    expect(second.getAttribute('aria-selected')).toBe('true');
    expect(second.getAttribute('tabindex')).toBe('0');
  });
});

describe('the count slot at its edges', () => {
  it('renders a ratio whose numerator is zero', () => {
    // `0/10` is the first paint of every ratio, and `{value && …}` drops it —
    // leaving a tab labelled `/10`, which reads as a broken template.
    render(
      <TabView
        tabs={[{ key: 'tasks', label: 'Tasks', count: { kind: 'count', value: 0, total: 10 }, content: 'x' }]}
      />,
    );
    expect(screen.getByRole('tab').textContent?.replace(/\s+/g, ' ').trim()).toBe('Tasks 0/10');
  });

  it('renders a ratio whose total is zero rather than dividing by it', () => {
    render(
      <TabView
        tabs={[{ key: 'tasks', label: 'Tasks', count: { kind: 'count', value: 0, total: 0 }, content: 'x' }]}
      />,
    );
    const text = screen.getByRole('tab').textContent ?? '';
    expect(text).toContain('0/0');
    expect(text).not.toMatch(/NaN|Infinity/);
  });

  it('replaces a pending counter with its number when the count arrives', () => {
    // The handover. A Skeleton rendered from a `useState` initialiser stays a
    // Skeleton for the life of the strip, and the tab never gets its count.
    const view = render(
      <TabView tabs={[{ key: 't', label: 'Tasks', count: { kind: 'pending' }, content: 'x' }]} />,
    );
    expect(screen.getByRole('tab').querySelector('.le-skeleton')).not.toBeNull();

    view.rerender(
      <TabView
        tabs={[{ key: 't', label: 'Tasks', count: { kind: 'count', value: 12 }, content: 'x' }]}
      />,
    );
    const tab = screen.getByRole('tab');
    expect(tab.querySelector('.le-skeleton')).toBeNull();
    expect(tab.textContent).toContain('12');
  });
});
