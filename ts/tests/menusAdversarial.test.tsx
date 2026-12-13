/**
 * Adversarial cover for the menus — stage `test-break`.
 *
 * `menus.test.tsx` walks the spec's requirement table and proves each numbered
 * criterion once. This file attacks the places where an implementation can pass
 * that whole table and still be wrong: the named risks the spec wrote down but
 * gave no criterion, the off-by-one neighbours of the cases that are covered,
 * and the state that survives one open/close cycle into the next.
 *
 * Every test below names the risk it exists for. None of them restates a
 * criterion `menus.test.tsx` already asserts — where a case is adjacent to a
 * covered one, the comment says which and why the neighbour is the one that
 * fails.
 *
 * ## The four honest limits are inherited, not re-litigated
 *
 * This file adds no browser-only assertion. `pointerdown` is still asserted as a
 * binding, the window blur is still synthetic, Tab's landing is still unproven,
 * and the synthesised click after Enter is still asserted as `defaultPrevented`.
 * See `menus.test.tsx`'s header; those limits are a property of jsdom 25 and of
 * this package's dependency set, and nothing here changes either.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { nextMenuIndex } from '../src/hooks/useMenuKeyboard';
import { useDismissOnOutside, type MenuCloseReason } from '../src/hooks/useDismissOnOutside';
import { useMenuPanel } from '../src/hooks/useMenuPanel';
import {
  ContextMenu,
  OverflowMenu,
  OverflowMenuItem,
  OverflowMenuSection,
} from '../src/menus';

/** The events `useDismissOnOutside` owns on `document`; React adds others. */
const OWNED_DOCUMENT_EVENTS = new Set(['pointerdown', 'mousedown', 'keydown']);

const ORIGINAL_INNER_WIDTH = window.innerWidth;
const ORIGINAL_INNER_HEIGHT = window.innerHeight;

afterEach(() => {
  Object.defineProperty(window, 'innerWidth', {
    value: ORIGINAL_INNER_WIDTH,
    configurable: true,
  });
  Object.defineProperty(window, 'innerHeight', {
    value: ORIGINAL_INNER_HEIGHT,
    configurable: true,
  });
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/** Give one element a rect of its own; jsdom reports all zeros for every node. */
function rectOn(element: Element, rect: Partial<DOMRect>): void {
  const full = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect };
  element.getBoundingClientRect = () => ({ ...full, toJSON: () => full }) as DOMRect;
}

/** The menu items currently in the document, in document order. */
function menuItems(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'));
}

/** What the focused element reads as, so a focus assertion can name an item. */
function focusedText(): string | null {
  return document.activeElement?.textContent ?? null;
}

/** Press a key on whatever holds focus; returns false when it was prevented. */
function pressOnFocused(key: string): boolean {
  const target = document.activeElement;
  if (!(target instanceof HTMLElement)) throw new Error('nothing holds focus');
  return fireEvent.keyDown(target, { key });
}

/** A pointer activation, carrying the `detail` a real mouse click carries. */
function pointerClick(element: HTMLElement): void {
  element.focus();
  fireEvent.click(element, { detail: 1 });
}

// ---------------------------------------------------------------------------
// R2 — the arithmetic's neighbours
// ---------------------------------------------------------------------------

describe('R2 nextMenuIndex — the cases next to the covered ones', () => {
  it('clamps before applying every key, not only ArrowDown', () => {
    // `menus.test.tsx` clamps 99 and -9 under ArrowDown alone. The spec says a
    // `current` outside `[-1, count - 1]` is clamped "before the table applies",
    // so an implementation that clamps inside its ArrowDown branch passes there
    // and returns nonsense for the other three keys.
    expect(nextMenuIndex(99, 'ArrowUp', 3)).toBe(1);
    expect(nextMenuIndex(99, 'End', 3)).toBe(2);
    expect(nextMenuIndex(99, 'Home', 3)).toBe(0);
    expect(nextMenuIndex(-9, 'ArrowUp', 3)).toBe(2);
  });

  it('wraps a two-item ring at both ends', () => {
    // Two items is where "wrap" and "advance" are the same arithmetic in one
    // direction and not the other, so a `Math.min(current + 1, count - 1)`
    // sticks at the bottom and still satisfies every three-item row.
    expect(nextMenuIndex(0, 'ArrowDown', 2)).toBe(1);
    expect(nextMenuIndex(1, 'ArrowDown', 2)).toBe(0);
    expect(nextMenuIndex(1, 'ArrowUp', 2)).toBe(0);
    expect(nextMenuIndex(0, 'ArrowUp', 2)).toBe(1);
  });

  it('owns no key by a case-insensitive or prefix match', () => {
    // A `key.toLowerCase().startsWith('arrow')` style match would consume
    // `ArrowLeft` and `ArrowRight`, which belong to the host — and in a
    // SearchMenu input they are text-cursor moves the widget must not claim.
    for (const key of ['arrowdown', 'ARROWUP', 'ArrowLeft', 'ArrowRight', 'home', 'END ']) {
      expect(nextMenuIndex(1, key, 3)).toBeNull();
    }
  });

  it('refuses a negative or fractional count rather than computing with it', () => {
    // `count` arrives from `querySelectorAll(...).length`, so a negative is
    // unreachable today; `null` is still the only answer that cannot be turned
    // into an out-of-range `.focus()` by a caller that trusts the number.
    expect(nextMenuIndex(0, 'ArrowDown', -1)).toBeNull();
    expect(nextMenuIndex(0, 'End', -5)).toBeNull();
    expect(nextMenuIndex(0, 'Home', 0)).toBeNull();
    expect(nextMenuIndex(0, 'ArrowUp', 0)).toBeNull();
  });

  it('is pure: the same arguments give the same answer however often it is asked', () => {
    // The spec says "no DOM, no React, no module state". A memo or a cursor held
    // at module scope would make the second press of a held arrow key disagree
    // with the first, which no single-call test can see.
    const answers = Array.from({ length: 5 }, () => nextMenuIndex(1, 'ArrowDown', 3));

    expect(new Set(answers)).toEqual(new Set([2]));
    expect(nextMenuIndex(2, 'ArrowDown', 3)).toBe(0);
    expect(nextMenuIndex(1, 'ArrowDown', 3)).toBe(2);
  });
});

// ---------------------------------------------------------------------------
// R1 — the listener contract under churn, and the root the spec allows to be null
// ---------------------------------------------------------------------------

function DismissProbe({
  open,
  onDismiss,
  attachRoot = true,
  dismissOnTab,
}: {
  open: boolean;
  onDismiss: (reason: MenuCloseReason) => void;
  attachRoot?: boolean;
  dismissOnTab?: boolean;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  // An inline arrow, deliberately: a new `onDismiss` identity on every render is
  // what a careless caller passes, and the hook lists it in a dependency array.
  useDismissOnOutside(open, rootRef, (reason: MenuCloseReason) => onDismiss(reason), {
    dismissOnTab,
  });
  return (
    <div>
      <div ref={attachRoot ? rootRef : undefined} data-testid="root">
        <button type="button" data-testid="inside">
          inside
        </button>
      </div>
      <button type="button" data-testid="outside">
        outside
      </button>
    </div>
  );
}

/** How many of `name`'s listeners are still live: adds minus removes. */
function netListeners(
  add: ReturnType<typeof vi.spyOn>,
  remove: ReturnType<typeof vi.spyOn>,
  name: string,
): number {
  const added = add.mock.calls.filter(([event]) => event === name).length;
  const removed = remove.mock.calls.filter(([event]) => event === name).length;
  return added - removed;
}

describe('R1 useDismissOnOutside — adversarial', () => {
  it('holds one pointerdown listener across many renders with an unstable handler', () => {
    // The spec's own R1 risk list: "A caller passing an inline arrow
    // re-registers all three listeners on every render … a test for R1.4 with a
    // deliberately unstable handler would catch a leak." R1.4 as written renders
    // once, so a hook that re-registers without removing passes it — the single
    // add and the single remove match. Twenty renders are what tell them apart.
    const add = vi.spyOn(document, 'addEventListener');
    const remove = vi.spyOn(document, 'removeEventListener');
    const view = render(<DismissProbe open onDismiss={vi.fn()} />);

    for (let i = 0; i < 20; i += 1) {
      view.rerender(<DismissProbe open onDismiss={vi.fn()} />);
    }

    expect(netListeners(add, remove, 'pointerdown')).toBe(1);
    view.unmount();
    expect(netListeners(add, remove, 'pointerdown')).toBe(0);
  });

  it('fires once per outside press even after those renders', () => {
    // The other half of the leak: a hook that re-registers *without* removing
    // also calls `onDismiss` once per surviving registration, so the count is
    // the assertion that catches it from the behaviour side rather than from
    // the spy. One press, one call — at any render count.
    const onDismiss = vi.fn();
    const view = render(<DismissProbe open onDismiss={onDismiss} />);
    for (let i = 0; i < 5; i += 1) view.rerender(<DismissProbe open onDismiss={onDismiss} />);

    fireEvent.pointerDown(screen.getByTestId('outside'));

    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(onDismiss).toHaveBeenCalledWith('outside');
  });

  it('binds nothing at all for a menu that mounts closed', () => {
    // R1.4 proves teardown after an open. It does not prove a menu that never
    // opens is free, and fifteen call sites mount closed: a hook that registers
    // unconditionally and only *checks* `open` inside the handler passes every
    // other test in both files.
    const add = vi.spyOn(document, 'addEventListener');
    const addWindow = vi.spyOn(window, 'addEventListener');

    render(<DismissProbe open={false} onDismiss={vi.fn()} dismissOnTab />);

    const bound = add.mock.calls
      .map(([name]) => String(name))
      .filter((name) => OWNED_DOCUMENT_EVENTS.has(name));
    expect(bound).toEqual([]);
    expect(addWindow.mock.calls.filter(([name]) => name === 'blur')).toEqual([]);
  });

  it('dismisses when the root ref was never attached', () => {
    // loregarden's `rootRef.current?.contains(...)` reads this way and the spec
    // adopts it outright: a null root dismisses. It is the state every menu is
    // in for one render after `open` flips, and an implementation that reads
    // `rootRef.current!.contains` throws there instead.
    const onDismiss = vi.fn();
    render(<DismissProbe open onDismiss={onDismiss} attachRoot={false} />);

    fireEvent.pointerDown(screen.getByTestId('inside'));

    expect(onDismiss).toHaveBeenCalledWith('outside');
  });

  it('treats a press on a node already detached from the document as outside', () => {
    // A row that removes itself under the pointer — a deleted list item, a
    // closed pane — leaves the event target orphaned. `contains` is false for
    // it, so the menu must close rather than stay open over a gone surface.
    //
    // The node is detached *during dispatch* rather than before it. An event
    // fired at a node that was never in the document propagates only to that
    // node, so no `document` listener of any implementation can see it — the
    // first draft of this test asserted a dismissal nothing could deliver. A
    // capturing listener reaches `document` before the hook's bubble-phase one
    // and removes the target there; the propagation path was computed at
    // dispatch, so the hook still runs, with `event.target` now orphaned.
    const onDismiss = vi.fn();
    render(<DismissProbe open onDismiss={onDismiss} />);
    const orphan = document.createElement('button');
    document.body.appendChild(orphan);
    document.addEventListener('pointerdown', () => orphan.remove(), {
      capture: true,
      once: true,
    });

    fireEvent.pointerDown(orphan);

    expect(orphan.isConnected).toBe(false);
    expect(onDismiss).toHaveBeenCalledWith('outside');
  });

  it('reports every outside press while it is still open, latching nothing', () => {
    // The hook owns no open state — the caller does — so a second press before
    // the caller has re-rendered must still be reported. A `useRef` "already
    // dismissed" guard inside the hook would strand a menu whose host closed and
    // reopened it inside one commit.
    const onDismiss = vi.fn();
    render(<DismissProbe open onDismiss={onDismiss} />);
    const outside = screen.getByTestId('outside');

    fireEvent.pointerDown(outside);
    fireEvent.pointerDown(outside);

    expect(onDismiss).toHaveBeenCalledTimes(2);
    expect(new Set(onDismiss.mock.calls.map(([reason]) => reason))).toEqual(new Set(['outside']));
  });

  it('keeps Tab out of the dismissal path when only the option is toggled off', () => {
    // R1.6 and R1.7 are two renders of two fixtures. This is one mounted hook
    // whose option flips, which is what a caller doing `dismissOnTab={isMenu}`
    // produces — a handler captured at the first registration keeps the old
    // answer and dismisses a combobox on Tab.
    const onDismiss = vi.fn();
    const view = render(<DismissProbe open onDismiss={onDismiss} dismissOnTab />);
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(onDismiss).toHaveBeenCalledTimes(1);

    view.rerender(<DismissProbe open onDismiss={onDismiss} dismissOnTab={false} />);
    fireEvent.keyDown(document, { key: 'Tab' });

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('dismisses on Shift+Tab as well, without preventing the backward move', () => {
    // AC-1 names "Tab/Shift+Tab" and R1.6 fires a bare Tab. A handler written as
    // `event.key === 'Tab' && !event.shiftKey` — which is how a focus trap is
    // spelled, and this hook sits next to two of them — leaves the backward move
    // walking focus out of a panel that stays open, which is the exact defect
    // AC-6 exists for, in the one direction nothing tests.
    const onDismiss = vi.fn();
    render(<DismissProbe open onDismiss={onDismiss} dismissOnTab />);

    const notPrevented = fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });

    expect(onDismiss).toHaveBeenCalledWith('tab');
    expect(notPrevented).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// R3 — what survives one open/close cycle into the next
// ---------------------------------------------------------------------------

function PanelProbe({
  items = ['One', 'Two', 'Three'],
  dismissOnTab = true,
}: {
  items?: string[];
  dismissOnTab?: boolean;
}) {
  const { open, close, triggerProps, panelProps } = useMenuPanel({ dismissOnTab });
  return (
    <div>
      <button type="button" {...triggerProps} data-testid="trigger">
        Open
      </button>
      {open ? (
        <div {...panelProps} data-testid="panel" aria-label="Probe menu">
          {items.map((label) => (
            <button
              key={label}
              type="button"
              role="menuitem"
              onClick={() => close('select')}
            >
              {label}
            </button>
          ))}
        </div>
      ) : null}
      <button type="button" data-testid="after">
        After
      </button>
    </div>
  );
}

function mountPanelProbe(props: Parameters<typeof PanelProbe>[0] = {}) {
  const view = render(<PanelProbe {...props} />);
  const trigger = screen.getByTestId('trigger');
  trigger.focus();
  return { ...view, trigger };
}

describe('R3 useMenuPanel — state that outlives a cycle', () => {
  it('forgets a keyboard open when the next open is a pointer click', () => {
    // The highest-value test in this file. Every R3.1-R3.4 assertion is a fresh
    // mount, so `openedFromKeyboard` stored in state or a ref and never cleared
    // passes all four — and then the second open of any real menu focuses the
    // first item after a mouse click, which is the bug an operator reports as
    // "it jumps". One mounted component, keyboard first, pointer second.
    const { trigger } = mountPanelProbe();

    fireEvent.keyDown(trigger, { key: 'Enter' });
    expect(document.activeElement).toBe(menuItems()[0]);
    pressOnFocused('Escape');

    pointerClick(trigger);

    expect(screen.getByTestId('panel')).toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
    expect(menuItems()).not.toContain(document.activeElement);
  });

  it('focuses the last item on a second ArrowUp open, not a remembered first', () => {
    // The mirror: open with ArrowDown, close, open with ArrowUp. An
    // implementation that records "focus the first item" once and replays it
    // sends focus to the wrong end on the second open.
    const { trigger } = mountPanelProbe();

    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    expect(focusedText()).toBe('One');
    pressOnFocused('Escape');

    fireEvent.keyDown(trigger, { key: 'ArrowUp' });

    expect(focusedText()).toBe('Three');
  });

  it('returns focus on the second Escape as well as the first', () => {
    // `hasOpened` is a ref that must gate the *first* close only. Implemented as
    // a latch that is set once and never re-read, the second cycle stops
    // restoring focus — and the single-cycle tests in `menus.test.tsx` cannot
    // see it.
    const { trigger } = mountPanelProbe();

    for (let cycle = 0; cycle < 3; cycle += 1) {
      fireEvent.keyDown(trigger, { key: 'Enter' });
      expect(screen.getByTestId('panel')).toBeInTheDocument();
      pressOnFocused('Escape');
      expect(document.activeElement).toBe(trigger);
    }
  });

  it('re-reads the opener instead of replaying the first one', () => {
    // ContextMenu's opener is whatever held focus, so a stale recorded opener
    // sends focus to the element that opened the menu *last time*. Here the
    // outside button takes focus between cycles; the second Escape must return
    // to the trigger, which is what held focus at the second open.
    const { trigger } = mountPanelProbe();
    fireEvent.keyDown(trigger, { key: 'Enter' });
    pressOnFocused('Escape');

    screen.getByTestId('after').focus();
    trigger.focus();
    fireEvent.keyDown(trigger, { key: 'Enter' });
    pressOnFocused('Escape');

    expect(document.activeElement).toBe(trigger);
  });

  it('wraps a two-item ring, where advance and wrap differ in one direction only', () => {
    // R3.5 runs three items. The spec's own wording for it names the two-item
    // case ("wraps to the first (2 items) or advances (3+)") and no test takes
    // it; `Math.min(index + 1, count - 1)` passes every three-item row.
    mountPanelProbe({ items: ['One', 'Two'] });
    fireEvent.keyDown(screen.getByTestId('trigger'), { key: 'Enter' });

    pressOnFocused('ArrowDown');
    expect(focusedText()).toBe('Two');
    pressOnFocused('ArrowDown');
    expect(focusedText()).toBe('One');
    pressOnFocused('ArrowUp');
    expect(focusedText()).toBe('Two');
  });

  it('moves focus nowhere and consumes nothing for a single-item ring', () => {
    // One item is the median call site's floor and the ring's degenerate case:
    // every key resolves to the item already focused. The press is still the
    // menu's (it must not scroll the page), and focus must not land on the
    // panel or on <body>.
    mountPanelProbe({ items: ['Only'] });
    fireEvent.keyDown(screen.getByTestId('trigger'), { key: 'Enter' });
    const only = menuItems()[0];

    expect(pressOnFocused('ArrowDown')).toBe(false);
    expect(document.activeElement).toBe(only);
    expect(pressOnFocused('End')).toBe(false);
    expect(document.activeElement).toBe(only);
  });

  it('keeps the ring honest under a held arrow key', () => {
    // A held key repeats faster than React commits. The ring reads focus from
    // the DOM rather than from state for exactly this reason; an implementation
    // that tracks the index in `useState` lands on the second item for all ten
    // presses, because every press reads the same not-yet-committed zero.
    mountPanelProbe();
    fireEvent.keyDown(screen.getByTestId('trigger'), { key: 'Enter' });

    for (let press = 0; press < 10; press += 1) pressOnFocused('ArrowDown');

    // Ten advances over three items from index 0 lands on index (0 + 10) % 3.
    expect(focusedText()).toBe('Two');
  });

  it('reports aria-expanded on the trigger, and flips it back on close', () => {
    // `triggerProps` are specified to carry `aria-expanded` and
    // `aria-haspopup`, and nothing asserts either: the panel's presence is what
    // every other test reads, so a trigger stuck at `aria-expanded="true"` —
    // which is what a screen reader announces — passes the entire suite.
    const { trigger } = mountPanelProbe();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(trigger).toHaveAttribute('aria-haspopup', 'menu');

    fireEvent.keyDown(trigger, { key: 'Enter' });
    expect(trigger).toHaveAttribute('aria-expanded', 'true');

    pressOnFocused('Escape');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  it('puts role="menu" on the panel through panelProps, not on the caller', () => {
    // The fixtures in `menus.test.tsx` find the panel by `data-testid`, so the
    // role could be missing there and present only where `OverflowMenu` spells
    // it itself — leaving ContextMenu and any future caller without it.
    mountPanelProbe();
    fireEvent.keyDown(screen.getByTestId('trigger'), { key: 'Enter' });

    expect(screen.getByTestId('panel')).toHaveAttribute('role', 'menu');
  });

  it('leaves a key it does not own to the host, focus and default both', () => {
    // `nextMenuIndex` returning `null` is only load-bearing if the panel acts on
    // it. PageDown and a bare letter must reach the page: a handler that
    // preventDefaults every keydown it sees passes R3.5 and breaks type-ahead
    // and scrolling.
    mountPanelProbe();
    fireEvent.keyDown(screen.getByTestId('trigger'), { key: 'Enter' });
    const first = menuItems()[0];

    expect(pressOnFocused('PageDown')).toBe(true);
    expect(pressOnFocused('ArrowLeft')).toBe(true);
    expect(document.activeElement).toBe(first);
  });

  it('refuses a reason-less close, checked by the typechecker', () => {
    // The spec: "Any code path calling a bare `close()` reintroduces
    // unconditional restore. `MenuCloseReason` being a required parameter is
    // what prevents it — do not give it a default." A default parameter is
    // invisible at runtime, so the assertion has to be a type error.
    function ReasonlessClose() {
      const { close } = useMenuPanel({});
      // @ts-expect-error close(reason) takes a required MenuCloseReason.
      useEffect(() => close(), [close]);
      return null;
    }
    function BadReason() {
      const { close } = useMenuPanel({});
      // @ts-expect-error 'dismiss' is not one of the six reasons.
      useEffect(() => close('dismiss'), [close]);
      return null;
    }

    expect(typeof ReasonlessClose).toBe('function');
    expect(typeof BadReason).toBe('function');
  });

  it('survives an opener that left the document before the close', () => {
    // `useDialogFocusTrap.ts:234-236` re-checks `isConnected` before `.focus()`
    // and the spec carries that forward. A row that unmounts while its menu is
    // open — a deleted stage, a closed pane — leaves the opener detached;
    // `.focus()` on it is a silent no-op in jsdom but the read before it is not
    // if the implementation reaches for `opener.ownerDocument.body`.
    function Vanishing() {
      const [present, setPresent] = useState(true);
      return (
        <div>
          {present ? (
            <button type="button" data-testid="opener" onClick={() => undefined}>
              Opener
            </button>
          ) : null}
          <button type="button" data-testid="remove" onClick={() => setPresent(false)}>
            Remove
          </button>
          <ContextMenu
            label="Row actions"
            menu={
              <button type="button" role="menuitem">
                Delete
              </button>
            }
          >
            <div data-testid="region">row</div>
          </ContextMenu>
        </div>
      );
    }
    render(<Vanishing />);
    screen.getByTestId('opener').focus();
    fireEvent.contextMenu(screen.getByTestId('region'), { clientX: 10, clientY: 20 });
    expect(screen.getByRole('menu')).toBeInTheDocument();

    act(() => {
      screen.getByTestId('remove').click();
    });
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(document.body);
  });
});

// ---------------------------------------------------------------------------
// R5 — OverflowMenu's ring over real panel contents
// ---------------------------------------------------------------------------

function renderActions(children: ReactNode) {
  const view = render(
    <div>
      <OverflowMenu label="Actions">{children}</OverflowMenu>
      <button type="button" data-testid="elsewhere">
        Elsewhere
      </button>
    </div>,
  );
  const trigger = screen.getByRole('button', { name: 'Actions' });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: 'Enter' });
  return { ...view, trigger };
}

describe('R5 OverflowMenu — adversarial', () => {
  it('steps over a section heading rather than onto it', () => {
    // Every ring test in `menus.test.tsx` uses a panel of nothing but items.
    // `OverflowMenuSection` is what the real call sites interleave, and a ring
    // built on `panel.children` — which looks right and reads the same for a
    // flat list — would stop on the heading, a <div> that cannot take focus.
    renderActions(
      <>
        <OverflowMenuSection title="Edit" />
        <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>
        <OverflowMenuSection title="Danger" />
        <OverflowMenuItem onSelect={vi.fn()} danger>
          Delete
        </OverflowMenuItem>
      </>,
    );

    expect(focusedText()).toBe('Rename');
    pressOnFocused('ArrowDown');
    expect(focusedText()).toBe('Delete');
    pressOnFocused('ArrowDown');
    expect(focusedText()).toBe('Rename');
  });

  it('finds items nested inside a wrapper the host put around them', () => {
    // `children` is anything, and callers group with fragments and <div>s. A
    // ring reading only direct children sees none of these; the spec says
    // "descendants in document order", which is what this pins.
    renderActions(
      <div>
        <div>
          <OverflowMenuItem onSelect={vi.fn()}>Nested one</OverflowMenuItem>
        </div>
        <OverflowMenuItem onSelect={vi.fn()}>Nested two</OverflowMenuItem>
      </div>,
    );

    expect(focusedText()).toBe('Nested one');
    pressOnFocused('End');
    expect(focusedText()).toBe('Nested two');
  });

  it('opens on a panel whose every item is disabled without stranding focus', () => {
    // Twelve stage rows with every action unavailable is a real state, and it is
    // not the empty panel: there are items, so the `'empty'` self-close must not
    // fire, and the ring must land on a disabled item rather than on <body>.
    renderActions(
      <>
        <OverflowMenuItem onSelect={vi.fn()} disabled>
          Rename
        </OverflowMenuItem>
        <OverflowMenuItem onSelect={vi.fn()} disabled>
          Delete
        </OverflowMenuItem>
      </>,
    );

    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(focusedText()).toBe('Rename');
    pressOnFocused('ArrowDown');
    expect(focusedText()).toBe('Delete');
  });

  it('does not close when a disabled item is activated from the keyboard', () => {
    // R5.5 clicks. Now that the item is focusable it is also reachable by
    // Enter, and an `onKeyDown`-driven activation is a second code path that the
    // click guard does not cover.
    const onSelect = vi.fn();
    renderActions(
      <>
        <OverflowMenuItem onSelect={onSelect} disabled>
          Delete
        </OverflowMenuItem>
        <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>
      </>,
    );

    pressOnFocused('Enter');

    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('keeps title and danger working after the move', () => {
    // Assumption A5: these two props "stay as they are; nothing in the criteria
    // touches them" — which is exactly why a rewrite drops them silently. No
    // test in either file reads either one.
    renderActions(
      <OverflowMenuItem onSelect={vi.fn()} danger title="Cannot be undone">
        Delete
      </OverflowMenuItem>,
    );
    const item = screen.getByRole('menuitem', { name: 'Delete' });

    expect(item).toHaveAttribute('title', 'Cannot be undone');
    expect(item.className).toContain('overflow-menu-item--danger');
  });

  it('closes a panel whose only child is a section heading', () => {
    // "Zero `[role="menuitem"]` descendants" is the empty test, and a panel of
    // headings alone satisfies it while looking full. A self-close keyed on
    // `children == null` instead of on the items passes R5.7 and paints this.
    render(
      <OverflowMenu label="Actions">
        <OverflowMenuSection title="Edit" />
      </OverflowMenu>,
    );
    const trigger = screen.getByRole('button', { name: 'Actions' });

    pointerClick(trigger);

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('does not reopen itself on the click that follows a keyboard open', () => {
    // The trigger's `onClick` toggles. With the panel already open from Enter, a
    // click on the trigger must close it and not land on a closed-then-reopened
    // panel — the state churn that makes `aria-expanded` and the panel disagree.
    const { trigger } = renderActions(
      <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>,
    );

    pointerClick(trigger);

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });
});

// ---------------------------------------------------------------------------
// R6 — the portal, and the bug the spec named as most likely
// ---------------------------------------------------------------------------

function renderCanvas(items: string[] = ['Cut', 'Copy']) {
  const view = render(
    <div>
      <button type="button" data-testid="opener">
        Opener
      </button>
      <div data-testid="clip" style={{ overflow: 'hidden' }}>
        <ContextMenu
          label="Canvas actions"
          menu={
            <>
              {items.map((label) => (
                <button key={label} type="button" role="menuitem">
                  {label}
                </button>
              ))}
            </>
          }
        >
          <div data-testid="region">
            <span data-testid="deep">shape</span>
          </div>
        </ContextMenu>
      </div>
    </div>,
  );
  screen.getByTestId('opener').focus();
  return {
    ...view,
    region: screen.getByTestId('region'),
    // Counted after the render, not before it: Testing Library appends its own
    // container to `document.body` and leaves it there until cleanup, so a
    // baseline taken in `beforeEach` is one short for the whole test and no
    // implementation could ever match it. What these tests are for is that the
    // *portal* leaves nothing behind, which is this number returning to itself.
    bodyChildren: document.body.childElementCount,
  };
}

describe('R6 ContextMenu — adversarial', () => {
  it('does not dismiss itself on a pointerdown inside its own portalled panel', () => {
    // The spec calls this "the single most likely ContextMenu bug": a portalled
    // panel is not a DOM descendant of the component, so a naive
    // `rootRef.contains(target)` against the in-flow container reads the first
    // press *inside* the menu as outside and closes it before the item can be
    // used. Nothing in `menus.test.tsx` presses inside the panel — its own
    // dismissal test presses outside — so the suite is green with the menu
    // unusable by mouse, which is its primary input.
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });
    const item = screen.getByRole('menuitem', { name: 'Cut' });

    fireEvent.pointerDown(item);

    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('still dismisses on a pointerdown outside both the region and the panel', () => {
    // The other side of the same guard: widening "inside" to cover the portal
    // must not widen it to everything. Without this the fix for the test above
    // is `() => false`.
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });

    fireEvent.pointerDown(screen.getByTestId('opener'));

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('suppresses the browser menu on the keyboard route too', () => {
    // R6.2 fires the pointer route only. A `preventDefault` written inside the
    // `clientX !== 0` branch leaves Shift+F10 showing the browser's own menu
    // over ours, and R6.3 asserts position rather than the default.
    const { region } = renderCanvas();

    const notPrevented = fireEvent.contextMenu(region, { clientX: 0, clientY: 0 });

    expect(notPrevented).toBe(false);
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('anchors the keyboard route to the region, not to the deep node under the cursor', () => {
    // R6.3 stubs `Element.prototype`, so every node reports one rect and
    // `event.target` and `event.currentTarget` are indistinguishable — the test
    // passes either way. Here the inner span carries a rect far from the
    // region's: reading the target anchors the panel to the shape that happened
    // to be under the keyboard focus rather than to the region that owns the
    // menu, which on a canvas is an arbitrary offset.
    const { region } = renderCanvas();
    rectOn(region, { top: 300, bottom: 330, left: 40, right: 240, width: 200, height: 30 });
    if (region.parentElement) {
      rectOn(region.parentElement, {
        top: 300,
        bottom: 330,
        left: 40,
        right: 240,
        width: 200,
        height: 30,
      });
    }
    rectOn(screen.getByTestId('deep'), {
      top: 600,
      bottom: 620,
      left: 500,
      right: 560,
      width: 60,
      height: 20,
    });

    fireEvent.contextMenu(screen.getByTestId('deep'), { clientX: 0, clientY: 0 });

    expect(screen.getByRole('menu').style.top).toBe('336px');
  });

  it('moves to the second point instead of opening a second panel', () => {
    // Right-clicking again while the menu is open is ordinary use. Two panels,
    // or one stuck at the first point, are both plausible: the open-state guard
    // that prevents the second is the same one that prevents the move.
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });

    fireEvent.contextMenu(region, { clientX: 300, clientY: 100 });

    expect(screen.getAllByRole('menu')).toHaveLength(1);
    expect(screen.getByRole('menu').style.top).toBe('100px');
    expect(screen.getByRole('menu').style.left).toBe('300px');
  });

  it('leaves no portal container behind after repeated open and close', () => {
    // A portal host created on open and never removed accumulates one empty
    // <div> on `document.body` per right-click. Every role query stays green
    // because the nodes are empty; the page grows for the session's life.
    const { region, bodyChildren } = renderCanvas();

    for (let cycle = 0; cycle < 3; cycle += 1) {
      fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });
      expect(screen.getByRole('menu')).toBeInTheDocument();
      fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    }

    expect(document.body.childElementCount).toBe(bodyChildren);
  });

  it('takes the portalled panel down when the component unmounts around it', () => {
    // A canvas that unmounts with its menu open — a route change, a closed tab —
    // must not leave a fixed-position panel on <body> with no owner. The portal
    // is the only reason this is reachable here and not in R5.
    const { region, unmount, bodyChildren } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });
    expect(screen.getByRole('menu')).toBeInTheDocument();

    unmount();

    expect(document.querySelector('[role="menu"]')).toBeNull();
    expect(document.body.childElementCount).toBe(bodyChildren);
  });

  it('dismisses on a window blur, which the portal does not exempt it from', () => {
    // AC-5 is asserted on the hook and on `useMenuPanel`'s fixture. ContextMenu
    // composes both through a portal, and the portal is where a root-contains
    // rewrite lands — the same rewrite that could drop the blur path with it.
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });

    act(() => {
      window.dispatchEvent(new Event('blur'));
    });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes an all-headings panel rather than painting it inside the portal', () => {
    // R6.9's empty case with children that are not items — the same gap R5's
    // heading-only panel covers, repeated here because ContextMenu's panel
    // mounts into the portal, where the empty check is easy to run against the
    // wrong root.
    const { region, bodyChildren } = renderCanvas([]);

    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.body.childElementCount).toBe(bodyChildren);
  });
});

// ---------------------------------------------------------------------------
// R8 — the two stylesheet rules the criteria describe and no test reads
// ---------------------------------------------------------------------------

const MENUS_CSS = resolve(__dirname, '..', 'src', 'menus', 'menus.css');

describe('R8 menus.css — adversarial', () => {
  it('stops highlighting a disabled item on hover', () => {
    // R8's constraint list: `.overflow-menu-item:hover:not(:disabled)` becomes
    // `:hover:not([aria-disabled="true"])` — "otherwise a disabled item
    // highlights on hover". R8.6 reads the disabled rule and the hover rule's
    // own `:not()` is never read, so the selector that now matches nothing
    // (there is no `disabled` attribute any more) passes the suite.
    const text = readFileSync(MENUS_CSS, 'utf8');
    const hoverSelectors = Array.from(text.matchAll(/([^{}]*:hover[^{}]*)\{/g)).map((m) =>
      m[1].trim(),
    );

    expect(hoverSelectors.length).toBeGreaterThan(0);
    for (const selector of hoverSelectors) {
      expect(selector).not.toMatch(/:not\(\s*:disabled\s*\)/);
    }
    expect(text).toMatch(/:hover:not\(\[aria-disabled="true"\]\)/);
  });

  it('keeps the not-allowed cursor on the item it no longer fades', () => {
    // The `opacity: 0.5` rule carried `cursor: not-allowed` with it; R8 says the
    // cursor "stays". Deleting the rule wholesale and adding a colour elsewhere
    // satisfies R8.6 and loses the only pointer-level signal a disabled item
    // has, now that it is neither faded nor `disabled`.
    const text = readFileSync(MENUS_CSS, 'utf8');
    const disabledBlocks = Array.from(
      text.matchAll(/([^{}]*\[aria-disabled="true"\][^{}]*)\{([^{}]*)\}/g),
    );

    expect(disabledBlocks.length).toBeGreaterThan(0);
    expect(disabledBlocks.map((m) => m[2]).join(' ')).toContain('not-allowed');
  });
});

// ---------------------------------------------------------------------------
// AC1 — the keyboard model on the route that does not focus an item
// ---------------------------------------------------------------------------

/**
 * Open with the pointer, then try to drive the menu from the keyboard.
 *
 * Every ring and Escape test in both files opens from the keyboard first, so
 * focus is already inside the panel and the panel's own `onKeyDown` sees the
 * press. R3.4 then asserts that a pointer open must *not* focus an item — which
 * leaves focus on the trigger (or, for `ContextMenu`, wherever the right-click
 * left it), outside the panel. Nothing asserts what the keyboard does from
 * there, and because the panel is a sibling of the trigger and `ContextMenu`'s
 * is portalled besides, a keydown there never reaches the handler.
 *
 * AC1 says the menus are operable by keyboard — arrows, Enter, Escape — and a
 * pointer open is the majority route, so these are the presses an operator
 * actually makes.
 */
describe('AC1 — a pointer-opened menu is still operable by keyboard', () => {
  it('closes an OverflowMenu opened by click when Escape is pressed', () => {
    render(
      <div>
        <OverflowMenu label="Actions">
          <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>
          <OverflowMenuItem onSelect={vi.fn()}>Delete</OverflowMenuItem>
        </OverflowMenu>
      </div>,
    );
    const trigger = screen.getByRole('button', { name: 'Actions' });
    pointerClick(trigger);
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);

    pressOnFocused('Escape');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('moves focus into an OverflowMenu opened by click on ArrowDown', () => {
    render(
      <div>
        <OverflowMenu label="Actions">
          <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>
          <OverflowMenuItem onSelect={vi.fn()}>Delete</OverflowMenuItem>
        </OverflowMenu>
      </div>,
    );
    pointerClick(screen.getByRole('button', { name: 'Actions' }));

    pressOnFocused('ArrowDown');

    expect(focusedText()).toBe('Rename');
  });

  it('moves focus into an OverflowMenu opened by click on ArrowUp', () => {
    // The other end of the same ring: an implementation that answers ArrowDown
    // by focusing the first item unconditionally still strands ArrowUp, which
    // the trigger's own handler maps to the *last* item.
    render(
      <div>
        <OverflowMenu label="Actions">
          <OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>
          <OverflowMenuItem onSelect={vi.fn()}>Delete</OverflowMenuItem>
        </OverflowMenu>
      </div>,
    );
    pointerClick(screen.getByRole('button', { name: 'Actions' }));

    pressOnFocused('ArrowUp');

    expect(focusedText()).toBe('Delete');
  });

  it('closes a right-clicked ContextMenu when Escape is pressed', () => {
    // The same hole on the route that *is* ContextMenu's primary input, and
    // worse: its panel is portalled to `document.body`, so a press at the
    // focused element cannot reach the panel's handler by bubbling at all.
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByTestId('opener'));

    pressOnFocused('Escape');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('moves focus into a right-clicked ContextMenu on ArrowDown', () => {
    const { region } = renderCanvas();
    fireEvent.contextMenu(region, { clientX: 120, clientY: 240 });

    pressOnFocused('ArrowDown');

    expect(focusedText()).toBe('Cut');
  });
});
