/**
 * The three menus and the hooks under them.
 *
 * Mapped to the spec artifact's requirements R1-R3 and R5-R9 (R4 is in
 * `anchoredPanel.test.tsx`); every `describe` names the requirement it covers
 * and every `it` is one of its numbered criteria. The criteria are deliberately
 * finer than the ticket's twelve, because AC4, AC10 and AC12 each bundle five
 * or more behaviours and a bundled criterion gets one test proving one of them.
 *
 * ## What jsdom cannot be asked, and what is asserted instead
 *
 * Four of these behaviours have no honest test in this environment, so each is
 * asserted at the nearest thing that is real. Stated here rather than buried,
 * because a reader who thinks they are covered will not add the browser test:
 *
 * 1. **`pointerdown` vs `mousedown`** — jsdom 25 has no `PointerEvent`, so
 *    `fireEvent.pointerDown` constructs a plain `Event` with no `pointerType`.
 *    The assertion is the *binding* (R1.3): the hook registers `pointerdown`
 *    and not `mousedown`. That pen and touch then dismiss follows from the
 *    platform, not from anything measured here.
 * 2. **The iframe behind the window-blur dismissal** — that focusing a
 *    same-page iframe fires `blur` on the parent window has no Tier-1 source
 *    and did not reproduce when probed (jsdom raises `Not implemented:
 *    window.focus` and fired zero parent blurs). The iframe is the motivation;
 *    the requirement, and all that is asserted, is that a `window` blur
 *    dismisses (R1.5).
 * 3. **Tab landing after the trigger** — jsdom implements no tab order, and
 *    this package has no `@testing-library/user-event` to simulate one. R3.7 is
 *    therefore asserted in three parts that together mean it: the press is not
 *    `preventDefault`ed (so the platform's own move happens), focus is *not*
 *    restored to the trigger, and the fixture's post-close tab order really
 *    does put `after` immediately after the trigger. The move itself is unproven
 *    here.
 * 4. **The synthesised click after Enter/Space** — jsdom does not synthesise a
 *    `click` from a `keydown`, so "the panel is not toggled straight back shut"
 *    is asserted as `defaultPrevented === true` on the keydown (R3.3), which is
 *    what suppresses that click in a browser.
 *
 * And one trap that *is* fully testable: a bare `fireEvent.click` gives
 * `detail === 0` in jsdom, which is the keyboard-activation shape. Every
 * pointer-open assertion below passes `{ detail: 1 }` explicitly, or it would
 * drive the keyboard path while claiming the pointer path (R3.4).
 */

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { useRef, type ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { nextMenuIndex } from '../src/hooks/useMenuKeyboard';
import { useDismissOnOutside, type MenuCloseReason } from '../src/hooks/useDismissOnOutside';
import { useMenuPanel } from '../src/hooks/useMenuPanel';
import { tabbableWithin } from '../src/hooks/useDialogFocusTrap';
import { useDialogDismiss } from '../src/hooks/useDialogDismiss';
import { ContextMenu, OverflowMenu, OverflowMenuItem } from '../src/menus';

const SRC = resolve(__dirname, '..', 'src');

/** Every TypeScript source file under `dir`, recursively. */
function sourceFilesUnder(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFilesUnder(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

/** The menu items in the open panel, in document order. */
function menuItems(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'));
}

/** What the focused element reads as, so a focus assertion names an item. */
function focusedText(): string | null {
  return document.activeElement?.textContent ?? null;
}

/** Press a key on whatever currently holds focus, as an operator would. */
function pressOnFocused(key: string): boolean {
  const target = document.activeElement;
  if (!(target instanceof HTMLElement)) throw new Error('nothing holds focus');
  return fireEvent.keyDown(target, { key });
}

/** A pointer activation, with the `detail` a real mouse click carries. */
function pointerClick(element: HTMLElement): void {
  element.focus();
  fireEvent.click(element, { detail: 1 });
}

afterEach(() => {
  vi.useRealTimers();
});

// ---------------------------------------------------------------------------
// R2 — `nextMenuIndex`, the one piece of index arithmetic
// ---------------------------------------------------------------------------

describe('R2 nextMenuIndex', () => {
  // R2.1 — the whole table, so a rewrite cannot quietly drop a row. Both
  // keyboard models call this, which is the point: the roving ring and
  // SearchMenu's aria-activedescendant index cannot drift apart.
  const CASES: Array<{ current: number; key: string; expected: number }> = [
    { current: -1, key: 'ArrowDown', expected: 0 },
    { current: 0, key: 'ArrowDown', expected: 1 },
    { current: 1, key: 'ArrowDown', expected: 2 },
    { current: 2, key: 'ArrowDown', expected: 0 },
    { current: -1, key: 'ArrowUp', expected: 2 },
    { current: 0, key: 'ArrowUp', expected: 2 },
    { current: 2, key: 'ArrowUp', expected: 1 },
    { current: 1, key: 'Home', expected: 0 },
    { current: 1, key: 'End', expected: 2 },
  ];

  it.each(CASES)('maps current=$current + $key to $expected over three items', ({
    current,
    key,
    expected,
  }) => {
    expect(nextMenuIndex(current, key, 3)).toBe(expected);
  });

  it('wraps at both ends, not just the bottom', () => {
    // R2.2. The one-sided version — wrapping down and sticking at the top — is
    // the plausible half-implementation, and `it.each` above would still pass
    // seven of its nine rows.
    expect(nextMenuIndex(0, 'ArrowUp', 3)).toBe(2);
    expect(nextMenuIndex(2, 'ArrowDown', 3)).toBe(0);
  });

  it('returns null for a key it does not own', () => {
    // R2.3. `null` is load-bearing, not tidiness: the caller must be able to
    // tell "stay put" from "not mine", because a key it does not own must not
    // be preventDefault'ed — a bare letter has to reach SearchMenu's input.
    expect(nextMenuIndex(1, 'Tab', 3)).toBeNull();
    expect(nextMenuIndex(1, 'a', 3)).toBeNull();
    expect(nextMenuIndex(1, 'Escape', 3)).toBeNull();
    expect(nextMenuIndex(1, 'Enter', 3)).toBeNull();
  });

  it('treats an empty ring as nothing to move through', () => {
    // R2.4.
    expect(nextMenuIndex(0, 'ArrowDown', 0)).toBeNull();
    expect(nextMenuIndex(-1, 'End', 0)).toBeNull();
    expect(nextMenuIndex(0, 'ArrowDown', 1)).toBe(0);
    expect(nextMenuIndex(0, 'ArrowUp', 1)).toBe(0);
  });

  it('clamps a current index from outside the ring back into it', () => {
    expect(nextMenuIndex(99, 'ArrowDown', 3)).toBe(0);
    expect(nextMenuIndex(-9, 'ArrowDown', 3)).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// R1 — `useDismissOnOutside`
// ---------------------------------------------------------------------------

/** The events this hook owns on `document`, so a spy can ignore React's. */
const OWNED_DOCUMENT_EVENTS = new Set(['pointerdown', 'mousedown', 'keydown']);

function DismissFixture({
  open,
  onDismiss,
  dismissOnTab,
}: {
  open: boolean;
  onDismiss: (reason: MenuCloseReason) => void;
  dismissOnTab?: boolean;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  useDismissOnOutside(open, rootRef, onDismiss, { dismissOnTab });
  return (
    <div>
      <div ref={rootRef} data-testid="root">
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

describe('R1 useDismissOnOutside', () => {
  it('dismisses on a pointerdown outside the root', () => {
    // R1.1.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} />);

    fireEvent.pointerDown(screen.getByTestId('outside'));

    expect(onDismiss).toHaveBeenCalledWith('outside');
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('leaves a pointerdown inside the root alone', () => {
    // R1.2.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} />);

    fireEvent.pointerDown(screen.getByTestId('inside'));

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('binds pointerdown and not mousedown', () => {
    // R1.3. The binding is all this environment can see: jsdom 25 has no
    // PointerEvent, so the event R1.1 dispatches carries no pointerType and
    // proves nothing about a pen. loregarden's hook already *names* its handler
    // `onPointerDown` while binding `mousedown`; the binding is the whole delta.
    const add = vi.spyOn(document, 'addEventListener');
    render(<DismissFixture open onDismiss={vi.fn()} />);

    const bound = add.mock.calls.map(([name]) => name).filter((name) => OWNED_DOCUMENT_EVENTS.has(String(name)));

    expect(bound).toContain('pointerdown');
    expect(bound).not.toContain('mousedown');
  });

  it('removes every listener it added, on unmount and on closing', () => {
    // R1.4. Asserted as "each handler added is also removed" rather than by
    // counting: React registers listeners of its own on `document` and this
    // test must not grade those.
    const add = vi.spyOn(document, 'addEventListener');
    const remove = vi.spyOn(document, 'removeEventListener');
    const addWindow = vi.spyOn(window, 'addEventListener');
    const removeWindow = vi.spyOn(window, 'removeEventListener');

    const view = render(<DismissFixture open onDismiss={vi.fn()} dismissOnTab />);
    const addedDocument = add.mock.calls.filter(([name]) => OWNED_DOCUMENT_EVENTS.has(String(name)));
    const addedWindow = addWindow.mock.calls.filter(([name]) => name === 'blur');

    // Closing is the first half: a closed panel must cost nothing.
    view.rerender(<DismissFixture open={false} onDismiss={vi.fn()} dismissOnTab />);
    view.unmount();

    expect(addedDocument.length).toBeGreaterThan(0);
    expect(addedWindow.length).toBe(1);
    for (const [name, handler] of [...addedDocument]) {
      expect(
        remove.mock.calls.some(([n, h]) => n === name && h === handler),
        `no removeEventListener for document ${String(name)}`,
      ).toBe(true);
    }
    for (const [name, handler] of [...addedWindow]) {
      expect(
        removeWindow.mock.calls.some(([n, h]) => n === name && h === handler),
        `no removeEventListener for window ${String(name)}`,
      ).toBe(true);
    }
  });

  it('dismisses on a window blur', () => {
    // R1.5. The reason this path exists is a click inside an embedded iframe,
    // which never reaches this document as a pointerdown — but see the header:
    // that mechanism is the motivation and is not what this asserts. A window
    // blur dismissing is.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} />);

    act(() => {
      window.dispatchEvent(new Event('blur'));
    });

    expect(onDismiss).toHaveBeenCalledWith('blur');
  });

  it('dismisses on Tab when asked, without preventing the move', () => {
    // R1.6. Not preventing the default is the whole point: Tab must dismiss
    // *and* let focus walk on to the next control, or it is a visible no-op.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} dismissOnTab />);

    const notPrevented = fireEvent.keyDown(document, { key: 'Tab' });

    expect(onDismiss).toHaveBeenCalledWith('tab');
    expect(notPrevented).toBe(true);
  });

  it('ignores Tab by default, because a combobox keeps Tab as an ordinary move', () => {
    // R1.7. SearchMenu is the caller that must not get this.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} />);

    fireEvent.keyDown(document, { key: 'Tab' });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('registers no Escape handler of its own', () => {
    // R1.8. A document-level Escape listener here reintroduces verbatim the
    // defect `useDialogDismiss` was written to fix — a menu inside a dialog
    // closing both on one press. Escape lives on the panel (R3.8), and R3.9 is
    // the other half of this guarantee; neither test alone is enough.
    const onDismiss = vi.fn();
    render(<DismissFixture open onDismiss={onDismiss} dismissOnTab />);

    fireEvent.keyDown(document, { key: 'Escape' });

    expect(onDismiss).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// R3 — `useMenuPanel`: open intent, the roving ring, reasoned focus return
// ---------------------------------------------------------------------------

function MenuPanelFixture({
  items = ['One', 'Two', 'Three'],
  dismissOnTab = true,
  autoFocusChild = false,
  onSelect,
}: {
  items?: string[];
  dismissOnTab?: boolean;
  autoFocusChild?: boolean;
  onSelect?: (label: string) => void;
}) {
  const { open, close, triggerProps, panelProps } = useMenuPanel({ dismissOnTab });
  return (
    <div>
      <button type="button" {...triggerProps} data-testid="trigger">
        Open
      </button>
      {open ? (
        <div {...panelProps} data-testid="panel" aria-label="Fixture menu">
          {autoFocusChild ? <input autoFocus data-testid="autofocused" /> : null}
          {items.map((label) => (
            <button
              key={label}
              type="button"
              role="menuitem"
              onClick={() => {
                onSelect?.(label);
                close('select');
              }}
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

function renderMenuPanel(props: Parameters<typeof MenuPanelFixture>[0] = {}) {
  const view = render(<MenuPanelFixture {...props} />);
  const trigger = screen.getByTestId('trigger');
  trigger.focus();
  return { ...view, trigger };
}

/** Open from the keyboard and return the trigger, which is also the opener. */
function openWithKey(key: string): HTMLElement {
  const trigger = screen.getByTestId('trigger');
  trigger.focus();
  fireEvent.keyDown(trigger, { key });
  return trigger;
}

describe('R3 useMenuPanel — opening', () => {
  it.each(['Enter', ' ', 'ArrowDown'])(
    'opens on %s from the trigger and focuses the first item',
    (key) => {
      // R3.1. The decision is made at the trigger's own keydown, not guessed
      // from `event.detail` on a click — MDN says nothing about the detail of a
      // keyboard-activated click, and in jsdom the two are indistinguishable.
      renderMenuPanel();

      openWithKey(key);

      expect(screen.getByTestId('panel')).toBeInTheDocument();
      expect(document.activeElement).toBe(menuItems()[0]);
    },
  );

  it('opens on ArrowUp focusing the last item', () => {
    // R3.2.
    renderMenuPanel();

    openWithKey('ArrowUp');

    expect(focusedText()).toBe('Three');
  });

  it.each(['Enter', ' ', 'ArrowDown', 'ArrowUp'])(
    'prevents the default on %s, so the synthesised click cannot toggle it shut',
    (key) => {
      // R3.3. jsdom does not synthesise a click from a keydown, so what a
      // browser would then do is unprovable here; `defaultPrevented` is exactly
      // the mechanism that suppresses it, and is what this asserts.
      const { trigger } = renderMenuPanel();

      const notPrevented = fireEvent.keyDown(trigger, { key });

      expect(notPrevented).toBe(false);
      expect(screen.getByTestId('panel')).toBeInTheDocument();
    },
  );

  it('opens on a pointer click without taking focus off the trigger', () => {
    // R3.4. `{ detail: 1 }` is mandatory. A bare fireEvent.click gives
    // detail === 0 in jsdom 25 — the keyboard-activation shape — so without it
    // this test drives the keyboard path while claiming the pointer path.
    const { trigger } = renderMenuPanel();

    pointerClick(trigger);

    expect(screen.getByTestId('panel')).toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
    expect(menuItems()).not.toContain(document.activeElement);
  });
});

describe('R3 useMenuPanel — the roving ring', () => {
  // R3.5, one assertion per key. Focus is real DOM focus here, unlike
  // SearchMenu's activedescendant index, and both go through `nextMenuIndex`.
  it.each([
    { presses: ['ArrowDown'], expected: 'Two' },
    { presses: ['ArrowDown', 'ArrowDown'], expected: 'Three' },
    { presses: ['ArrowDown', 'ArrowDown', 'ArrowDown'], expected: 'One' },
    { presses: ['ArrowUp'], expected: 'Three' },
    { presses: ['ArrowDown', 'Home'], expected: 'One' },
    { presses: ['End'], expected: 'Three' },
  ])('$presses from the first item leaves focus on $expected', ({ presses, expected }) => {
    renderMenuPanel();
    openWithKey('Enter');

    for (const key of presses) pressOnFocused(key);

    expect(focusedText()).toBe(expected);
  });

  it('consumes the arrow keys it acts on and nothing else', () => {
    renderMenuPanel();
    openWithKey('Enter');

    expect(pressOnFocused('ArrowDown')).toBe(false);
    expect(pressOnFocused('a')).toBe(true);
  });
});

describe('R3 useMenuPanel — focus return carries a reason', () => {
  // R3.6. Unconditional restore is what both source repos do today
  // (loregarden client/src/components/OverflowMenu.tsx:38-47) and it is what
  // makes Tab a visible no-op: focus walks forward and is yanked straight back.
  it('returns focus to the opener on Escape', () => {
    const { trigger } = renderMenuPanel();
    openWithKey('Enter');

    pressOnFocused('Escape');

    expect(document.activeElement).toBe(trigger);
  });

  it('returns focus to the opener when an item is selected', () => {
    const onSelect = vi.fn();
    const { trigger } = renderMenuPanel({ onSelect });
    openWithKey('Enter');

    fireEvent.click(menuItems()[0], { detail: 1 });

    expect(onSelect).toHaveBeenCalledWith('One');
    expect(document.activeElement).toBe(trigger);
  });

  it('returns focus to the opener when the panel turns out to be empty', () => {
    const { trigger } = renderMenuPanel({ items: [] });

    openWithKey('Enter');

    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('does not restore focus on an outside pointerdown', () => {
    const { trigger } = renderMenuPanel();
    openWithKey('Enter');

    fireEvent.pointerDown(screen.getByTestId('after'));

    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
    expect(document.activeElement).not.toBe(trigger);
  });

  it('does not restore focus on a window blur', () => {
    // A window blur also fires on a tab switch and on opening devtools.
    // Restoring here would yank focus back into a page the operator left.
    const { trigger } = renderMenuPanel();
    openWithKey('Enter');

    act(() => {
      window.dispatchEvent(new Event('blur'));
    });

    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
    expect(document.activeElement).not.toBe(trigger);
  });

  it('does not restore focus on Tab', () => {
    const { trigger } = renderMenuPanel();
    openWithKey('Enter');

    pressOnFocused('Tab');

    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
    expect(document.activeElement).not.toBe(trigger);
  });

  it('leaves the platform to move focus to the element after the trigger', () => {
    // R3.7, asserted in the three parts jsdom can carry — see the header. The
    // move itself needs a real browser or `@testing-library/user-event`, which
    // this package does not depend on; what is proved here is that nothing in
    // the menu stops it and that the fixture's tab order really does put
    // `after` immediately after the trigger once the panel is gone.
    const { trigger } = renderMenuPanel();
    openWithKey('Enter');

    const notPrevented = pressOnFocused('Tab');

    expect(notPrevented).toBe(true);
    expect(document.activeElement).not.toBe(trigger);
    const order = tabbableWithin(document.body);
    expect(order[order.indexOf(trigger) + 1]).toBe(screen.getByTestId('after'));
  });

  it('moves focus nowhere when it is mounted and never opened', () => {
    // R3.10, loregarden's `hasOpened` ref carried over with its reason: twelve
    // stage rows mounting at once must not each grab focus.
    render(
      <button type="button" data-testid="elsewhere">
        Elsewhere
      </button>,
    );
    const elsewhere = screen.getByTestId('elsewhere');
    elsewhere.focus();

    const view = render(<MenuPanelFixture />);
    view.unmount();

    expect(document.activeElement).toBe(elsewhere);
  });

  it('returns focus to the trigger even when the panel autofocuses a child', () => {
    // R3.11, and the test that separates a during-render opener read from an
    // effect-time one. With no autoFocus inside the panel an effect-time read
    // still finds the trigger and every test above goes green; React applies
    // autoFocus while committing a *child* host node, before any effect here,
    // so an effect-time read remembers the input and restores focus to a node
    // it just unmounted — focus lands on <body>.
    // `ts/src/hooks/useDialogFocusTrap.ts:40-49` records exactly this.
    const { trigger } = renderMenuPanel({ autoFocusChild: true });

    openWithKey('Enter');
    pressOnFocused('Escape');

    expect(document.activeElement).toBe(trigger);
    expect(document.activeElement).not.toBe(document.body);
  });
});

describe('R3 useMenuPanel — Escape belongs to the panel', () => {
  it('closes on Escape pressed on the panel, and claims the press', () => {
    // R3.8.
    renderMenuPanel();
    openWithKey('Enter');

    const notPrevented = pressOnFocused('Escape');

    expect(notPrevented).toBe(false);
    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
  });

  it('does not also close the dialog it sits inside', () => {
    // R3.9. One press, one closure. `useDialogDismiss` stands down on a press
    // already claimed (`useDialogDismiss.ts:61-70`), which only works because
    // the panel's handler calls preventDefault and no second document-level
    // Escape listener exists (R1.8).
    function DialogWithMenu({ onDialogClose }: { onDialogClose: () => void }) {
      useDialogDismiss(onDialogClose);
      return (
        <div role="dialog" aria-label="Host dialog">
          <MenuPanelFixture />
        </div>
      );
    }
    const onDialogClose = vi.fn();
    render(<DialogWithMenu onDialogClose={onDialogClose} />);
    openWithKey('Enter');

    pressOnFocused('Escape');

    expect(screen.queryByTestId('panel')).not.toBeInTheDocument();
    expect(onDialogClose).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// R5 — `OverflowMenu`, relocated and rewired
// ---------------------------------------------------------------------------

function renderOverflow(children: ReactNode) {
  const view = render(
    <div>
      <OverflowMenu label="Actions">{children}</OverflowMenu>
      <button type="button" data-testid="outside">
        Outside
      </button>
    </div>,
  );
  const trigger = screen.getByRole('button', { name: 'Actions' });
  trigger.focus();
  return { ...view, trigger };
}

function openOverflow(): HTMLElement {
  const trigger = screen.getByRole('button', { name: 'Actions' });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: 'Enter' });
  return trigger;
}

describe('R5 OverflowMenu', () => {
  it('marks a disabled item aria-disabled rather than disabled', () => {
    // R5.3. A `<button disabled>` is unfocusable and `.focus()` on it is a
    // silent no-op, so the roving ring would skip a slot; APG keeps a disabled
    // menu item focusable. The `disabled` prop name is unchanged, and `ts/` has
    // no OverflowMenuItem consumers, so no caller moves.
    renderOverflow(
      <OverflowMenuItem onSelect={vi.fn()} disabled>
        Delete
      </OverflowMenuItem>,
    );
    openOverflow();

    const item = screen.getByRole('menuitem', { name: 'Delete' });

    expect(item).toHaveAttribute('aria-disabled', 'true');
    expect(item.tabIndex).toBe(-1);
    expect(item).not.toHaveAttribute('disabled');
  });

  it('stops on a disabled item instead of skipping it', () => {
    // R5.4, the criterion AC4 exists for. The likeliest wrong turn in this
    // ticket is building the ring on `tabbableWithin`, which is exported and
    // looks like the obvious reuse — it filters out aria-disabled="true"
    // (`useDialogFocusTrap.ts:102-107,136`), so the disabled item would vanish
    // from the ring and this test is what catches it.
    renderOverflow(
      <>
        <OverflowMenuItem onSelect={vi.fn()}>First</OverflowMenuItem>
        <OverflowMenuItem onSelect={vi.fn()} disabled>
          Second
        </OverflowMenuItem>
        <OverflowMenuItem onSelect={vi.fn()}>Third</OverflowMenuItem>
      </>,
    );
    openOverflow();

    pressOnFocused('ArrowDown');

    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Second' }));
  });

  it('does nothing when a disabled item is activated', () => {
    // R5.5. The guarded activation stays a no-op now that the item is focusable
    // and therefore reachable by Enter as well as by click.
    const onSelect = vi.fn();
    renderOverflow(
      <OverflowMenuItem onSelect={onSelect} disabled>
        Delete
      </OverflowMenuItem>,
    );
    openOverflow();

    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }), { detail: 1 });

    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('closes synchronously on select and returns focus to the trigger', () => {
    // R5.6. Synchronous matters: `onSelect` is fire-and-forget, and a second
    // activation is impossible only because the panel is already gone.
    const onSelect = vi.fn();
    const trigger = renderOverflow(
      <OverflowMenuItem onSelect={onSelect}>Rename</OverflowMenuItem>,
    ).trigger;
    openOverflow();

    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }), { detail: 1 });

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('never paints an empty panel', () => {
    // R5.7. A host with nothing to offer passes `disabled` on the trigger; a
    // panel that opens with nothing in it closes itself rather than showing an
    // empty box, because the menus own no empty state of their own.
    const { trigger } = renderOverflow(null);

    pointerClick(trigger);

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('leaves no in-flight affordance behind for a slow onSelect', () => {
    // R5.8. A slow action's feedback belongs to the surface that invoked it.
    const onSelect = vi.fn(() => new Promise<void>(() => undefined));
    renderOverflow(<OverflowMenuItem onSelect={onSelect}>Publish</OverflowMenuItem>);
    openOverflow();

    fireEvent.click(screen.getByRole('menuitem', { name: 'Publish' }), { detail: 1 });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.querySelector('[aria-busy="true"]')).toBeNull();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('renders in place rather than through a portal', () => {
    // R5.9. The fifteen existing call sites all sit in flow and work;
    // portalling them would move fifteen working panels out of their stacking
    // context for no gain. Only ContextMenu portals, and only because a canvas
    // ancestor clips (R6.5).
    renderOverflow(<OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>);
    openOverflow();

    const panel = screen.getByRole('menu');

    expect(panel.closest('.overflow-menu')).not.toBeNull();
    expect(panel.parentElement).not.toBe(document.body);
  });

  it('keeps the dismissal paths loregarden has', () => {
    // R5.10, the superset reading of AC3: loregarden's own OverflowMenu has
    // none of AC4-AC8, so the test is that nothing its version does is missing
    // here. Its outside dismissal and its Escape are these two.
    renderOverflow(<OverflowMenuItem onSelect={vi.fn()}>Rename</OverflowMenuItem>);

    openOverflow();
    fireEvent.pointerDown(screen.getByTestId('outside'));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    openOverflow();
    pressOnFocused('Escape');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('offers no icon and no description prop, checked by the typechecker', () => {
    // AC12's "no icon column, no description line under an item". A prop that
    // does not exist cannot be rendered, so the assertion is a type error:
    // `@ts-expect-error` fails `npm run typecheck` if the prop is ever added.
    render(
      <OverflowMenu label="Actions">
        {/* @ts-expect-error the panel stays operator chrome: no icon column. */}
        <OverflowMenuItem onSelect={vi.fn()} icon="x">
          Rename
        </OverflowMenuItem>
        {/* @ts-expect-error the panel stays operator chrome: no description line. */}
        <OverflowMenuItem onSelect={vi.fn()} description="why">
          Delete
        </OverflowMenuItem>
      </OverflowMenu>,
    );

    expect(screen.getByRole('button', { name: 'Actions' })).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// R6 — `ContextMenu`
// ---------------------------------------------------------------------------
//
// There is no prior instance to compare against: `onContextMenu` has zero hits
// across all three source repos, so every behaviour here is specified rather
// than ported. The prop shape these tests pin — `label`, `menu` for the items
// and `children` for the region that owns the right-click — is an invention of
// this stage; the spec fixed SearchMenu's props and left ContextMenu's unnamed,
// and a test cannot be written against an unnamed symbol. See the stage report.

const ORIGINAL_INNER_WIDTH = window.innerWidth;
const ORIGINAL_INNER_HEIGHT = window.innerHeight;

function setViewport(width: number, height: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
  Object.defineProperty(window, 'innerHeight', { value: height, configurable: true });
}

afterEach(() => {
  setViewport(ORIGINAL_INNER_WIDTH, ORIGINAL_INNER_HEIGHT);
});

/** Make every element report one rect — jsdom reports all zeros. */
function stubEveryRect(rect: Partial<DOMRect>): void {
  const full = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect };
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    ...full,
    toJSON: () => full,
  } as DOMRect);
}

function renderContextMenu({
  items = ['Cut', 'Copy'],
  clipped = false,
}: { items?: string[]; clipped?: boolean } = {}) {
  const menu = items.map((label) => (
    <button key={label} type="button" role="menuitem">
      {label}
    </button>
  ));
  const tree = (
    <ContextMenu label="Canvas actions" menu={<>{menu}</>}>
      <div data-testid="target">canvas</div>
    </ContextMenu>
  );
  const view = render(
    <div>
      <button type="button" data-testid="opener">
        Opener
      </button>
      {clipped ? (
        <div data-testid="clip" style={{ overflow: 'hidden' }}>
          {tree}
        </div>
      ) : (
        tree
      )}
    </div>,
  );
  const opener = screen.getByTestId('opener');
  opener.focus();
  return { ...view, opener, target: screen.getByTestId('target') };
}

describe('R6 ContextMenu', () => {
  it('opens at the pointer with no gap', () => {
    // R6.1. The 6px gap that is right below a trigger is wrong here: it would
    // leave the first item out from under the cursor.
    const { target } = renderContextMenu();

    fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });

    const panel = screen.getByRole('menu');
    expect(panel.style.top).toBe('240px');
    expect(panel.style.left).toBe('120px');
  });

  it('suppresses the browser menu', () => {
    // R6.2.
    const { target } = renderContextMenu();

    const notPrevented = fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });

    expect(notPrevented).toBe(false);
  });

  it('anchors a keyboard invocation to the focused element rather than to 0,0', () => {
    // R6.3. The keyboard route (the menu key, Shift+F10) arrives through the
    // same single contextmenu listener and carries no usable coordinates, so it
    // goes through the existing element path at the rect's bottom-left — which
    // is why that path is widened and never replaced. Whether Chromium really
    // sends zeros is a recorded hold needing a real browser; the predicate
    // asserted here (clientX !== 0 || clientY !== 0 means a point) is
    // deterministic, and in jsdom a MouseEvent defaults both to 0.
    stubEveryRect({ top: 300, bottom: 330, left: 40, right: 240, width: 200, height: 30 });
    const { target } = renderContextMenu();

    fireEvent.contextMenu(target, { clientX: 0, clientY: 0 });

    const panel = screen.getByRole('menu');
    expect(panel.style.top).toBe('336px');
    expect(panel.style.top).not.toBe('0px');
  });

  it('serves both routes from the one contextmenu listener', () => {
    // R6.4. No second keydown listener for the menu key or Shift+F10: browsers
    // dispatch `contextmenu` for both, and a component that also watched keydown
    // would open twice on one press.
    const { target } = renderContextMenu();

    fireEvent.keyDown(target, { key: 'ContextMenu' });
    fireEvent.keyDown(target, { key: 'F10', shiftKey: true });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    fireEvent.contextMenu(target, { clientX: 0, clientY: 0 });
    expect(screen.getAllByRole('menu')).toHaveLength(1);
  });

  it('portals out of a clipping ancestor', () => {
    // R6.5, and the one reason any of the three portals: a canvas context menu's
    // ancestors clip (overflow: hidden, the TinkerCG T11 target) and the panel
    // is position: fixed rendered in place, so an overflow: hidden ancestor
    // would cut it off.
    const { target } = renderContextMenu({ clipped: true });

    fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });

    const panel = screen.getByRole('menu');
    expect(screen.getByTestId('clip').contains(panel)).toBe(false);
    expect(document.body.contains(panel)).toBe(true);
  });

  it('stays inside the viewport near the bottom-right corner', () => {
    // R6.6, R4.4 at the component level.
    setViewport(400, 300);
    stubEveryRect({ width: 120, height: 100 });
    const { target } = renderContextMenu();

    fireEvent.contextMenu(target, { clientX: 380, clientY: 290 });

    const panel = screen.getByRole('menu');
    expect(Number.parseInt(panel.style.top, 10) + 100).toBeLessThanOrEqual(300 - 8);
    expect(Number.parseInt(panel.style.left, 10) + 120).toBeLessThanOrEqual(400 - 8);
    expect(Number.parseInt(panel.style.top, 10)).toBeGreaterThanOrEqual(8);
    expect(Number.parseInt(panel.style.left, 10)).toBeGreaterThanOrEqual(8);
  });

  it('returns focus on Escape to whatever held it when the menu opened', () => {
    // R6.7. There is no trigger button to go back to, so the opener is the
    // element that had focus — the same during-render read OverflowMenu uses,
    // where that element happens to be the trigger.
    const { target, opener } = renderContextMenu();
    fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });

    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
  });

  it('dismisses on Tab from an item without restoring focus', () => {
    // R6.8. role="menu", so Tab-dismiss is enabled here as it is on
    // OverflowMenu — and as it is not on SearchMenu.
    const { target, opener } = renderContextMenu();
    fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'ArrowDown' });
    expect(focusedText()).toBe('Cut');

    pressOnFocused('Tab');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).not.toBe(opener);
  });

  it('never paints an empty panel', () => {
    // R6.9.
    const { target } = renderContextMenu({ items: [] });

    fireEvent.contextMenu(target, { clientX: 120, clientY: 240 });

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes and returns focus when an item in it is selected', () => {
    // AC-1's ContextMenu clause: "an item selected return[s] focus to the
    // trigger (for ContextMenu, to whatever element held focus when it
    // opened)". The kit ships exactly one menu-item primitive, and a context
    // menu is only consumable with items in it, so this is that select path.
    const onSelect = vi.fn();
    render(
      <div>
        <button type="button" data-testid="opener">
          Opener
        </button>
        <ContextMenu
          label="Canvas actions"
          menu={<OverflowMenuItem onSelect={onSelect}>Cut</OverflowMenuItem>}
        >
          <div data-testid="target">canvas</div>
        </ContextMenu>
      </div>,
    );
    const opener = screen.getByTestId('opener');
    opener.focus();
    fireEvent.contextMenu(screen.getByTestId('target'), { clientX: 120, clientY: 240 });

    fireEvent.click(screen.getByRole('menuitem'), { detail: 1 });

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
  });
});

// ---------------------------------------------------------------------------
// R8 — `menus.css`: one entrance, and the motion budget
// ---------------------------------------------------------------------------
//
// Read as text rather than through a rendered element. jsdom applies no
// stylesheet and computes no animation, so a `getComputedStyle` assertion here
// would read back the default and pass whatever the file says; the idiom of
// asserting the sheet's own source is `tests/colorPicker.test.tsx:422`.

const MENUS_CSS_PATH = resolve(SRC, 'menus', 'menus.css');

function menusCss(): string {
  return readFileSync(MENUS_CSS_PATH, 'utf8');
}

/** Declaration blocks paired with the selector that introduces them. */
function cssRules(text: string): Array<{ selector: string; body: string }> {
  return Array.from(text.matchAll(/([^{}]+)\{([^{}]*)\}/g)).map((match) => ({
    selector: match[1].trim(),
    body: match[2],
  }));
}

describe('R8 menus.css', () => {
  it('is the one stylesheet the menus directory carries', () => {
    // R8.1. `tests/assets.test.ts` proves the import resolves; this proves the
    // file landed at the new path rather than the import merely being renamed,
    // which is the failure a rename invites.
    expect(existsSync(MENUS_CSS_PATH)).toBe(true);
    expect(existsSync(resolve(SRC, 'components', 'OverflowMenu.css'))).toBe(false);
    expect(menusCss()).toContain('.overflow-menu');
  });

  it('declares exactly one entrance, on opacity and transform, in tokens', () => {
    // R8.2. One state change is all a menu has — *this opened* — so one
    // keyframes serves all three panels.
    const text = menusCss();
    const keyframes = Array.from(text.matchAll(/@keyframes\s+([\w-]+)/g)).map((m) => m[1]);

    expect(keyframes).toHaveLength(1);
    const block = text.slice(text.indexOf('@keyframes'));
    const animated = Array.from(block.matchAll(/^\s*([a-z-]+)\s*:/gm)).map((m) => m[1]);
    expect(new Set(animated)).toEqual(new Set(['opacity', 'transform']));
    const animation = text.match(/animation:[^;]+;/g) ?? [];
    expect(animation.length).toBeGreaterThan(0);
    for (const declaration of animation) {
      expect(declaration).toContain('var(--t-med)');
      expect(declaration).toContain('var(--ease-out)');
      expect(declaration).toContain(keyframes[0]);
    }
  });

  it('carries no exit animation and no transition on the focus ring', () => {
    // R8.3. No exit because `ts/` has no motion/react dependency, so
    // AnimatePresence is unavailable and adding a dependency is not this
    // ticket's call. No transition on the ring because it has to keep up with a
    // held arrow key.
    const text = menusCss();
    const ringRules = cssRules(text).filter((rule) => rule.selector.includes(':focus'));

    expect(ringRules.length).toBeGreaterThan(0);
    for (const rule of ringRules) expect(rule.body).not.toContain('transition');
  });

  it('transitions item hover on background-color over the fast token', () => {
    // R8.4, matching `ts/src/controls/controls.css:136`.
    const hover = cssRules(menusCss()).filter(
      (rule) => rule.selector.includes(':hover') && rule.body.includes('transition'),
    );

    expect(hover.length).toBeGreaterThan(0);
    const declarations = hover.map((rule) => rule.body).join(' ');
    expect(declarations).toContain('background-color');
    expect(declarations).toContain('var(--t-fast)');
  });

  it('collapses the entrance for prefers-reduced-motion in its own block', () => {
    // R8.5. `ts/` has no app-wide rule, so the per-file copy at
    // `ts/src/chat/ChatLook.css:244` is the precedent, and the 1ms step is what
    // the motion gate's reduced-motion exemption permits.
    const text = menusCss();
    const index = text.indexOf('@media (prefers-reduced-motion: reduce)');

    expect(index).toBeGreaterThan(-1);
    expect(text.slice(index)).toContain('1ms');
  });

  it('colours a disabled item instead of fading it', () => {
    // R8.6. `opacity: 0.5` on 13.5px --fs-body text yields 4.31:1, which fails
    // WCAG AA for text an operator can now focus and read; var(--dim) at full
    // opacity is 5.02:1 dark and 4.84:1 light. Those are arithmetic on the token
    // values in `ts/src/tokens/specs.ts`, not a reading off a rendered element —
    // lor-what-new-108 owns that helper, and if a rendered reading disagrees,
    // trust the rendered element.
    const text = menusCss();

    expect(text).not.toMatch(/opacity:\s*0?\.5/);
    expect(text).not.toContain('.overflow-menu-item:disabled');
    const disabled = cssRules(text).filter((rule) =>
      rule.selector.includes('[aria-disabled="true"]'),
    );
    expect(disabled.length).toBeGreaterThan(0);
    expect(disabled.map((rule) => rule.body).join(' ')).toContain('var(--dim)');
  });
});

// ---------------------------------------------------------------------------
// R9 — exports, barrels, and the old path's deletion
// ---------------------------------------------------------------------------
//
// Compatibility posture is internal: every consumer of what moves lives in this
// repository, so there is no shim, no re-export from the old path and no
// deprecation window. The old path is deleted and the callers move.

describe('R9 the package surface', () => {
  it('moved OverflowMenu into the menus directory', () => {
    // R5.1.
    expect(existsSync(resolve(SRC, 'menus', 'OverflowMenu.tsx'))).toBe(true);
    expect(existsSync(resolve(SRC, 'components', 'OverflowMenu.tsx'))).toBe(false);
  });

  it('leaves nothing importing the old path', () => {
    // R9.2.
    const offenders = sourceFilesUnder(SRC).filter((file) =>
      readFileSync(file, 'utf8').includes('components/OverflowMenu'),
    );

    expect(offenders).toEqual([]);
  });

  it('keeps the barrel a barrel', () => {
    // R9.3; `ts_organization_check.cjs` caps an index file at 80 lines.
    const barrel = readFileSync(resolve(SRC, 'menus', 'index.ts'), 'utf8');

    expect(barrel.split('\n').length).toBeLessThanOrEqual(80);
  });

  it('publishes all three menus and the new hooks from the subpaths that export them', async () => {
    // R5.2 and R9: the same props, reachable by a consumer, plus the hooks the
    // components are built on, which `tin-slice-card-15` and the fifteen call
    // sites import.
    //
    // This read `await import('../src')` — the root barrel over the whole
    // package, which lor-extract-lore-36 deletes: `.` now resolves to tokens
    // plus theme, and every area has its own subpath. The claim is unchanged,
    // and now names where each symbol is published rather than relying on one
    // barrel to republish it: the menus from `./menus`, the hooks from
    // `./hooks`.
    const menus = (await import('../src/menus')) as Record<string, unknown>;
    const hooks = (await import('../src/hooks')) as Record<string, unknown>;

    for (const name of ['OverflowMenu', 'OverflowMenuItem', 'OverflowMenuSection', 'ContextMenu', 'SearchMenu']) {
      expect(typeof menus[name], `@lore-eden/ui/menus exports ${name}`).toBe('function');
    }
    for (const name of ['useDismissOnOutside', 'useMenuPanel', 'nextMenuIndex', 'useAnchoredPanelPosition']) {
      expect(typeof hooks[name], `@lore-eden/ui/hooks exports ${name}`).toBe('function');
    }
  });
});
