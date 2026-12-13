/**
 * Everything a menu caller would otherwise reimplement: open state, *how* it
 * was opened, the roving focus ring, and focus return that carries a reason.
 *
 * ## Why the open intent lives at the trigger's keydown
 *
 * Opening from the keyboard focuses the first item and opening with the pointer
 * does not, and the two have to be told apart rather than guessed. The decision
 * is read from the trigger's own `onKeyDown`, **not** from `event.detail` on
 * the click that follows: MDN's `UIEvent.detail` says nothing about
 * keyboard-activated clicks, and in jsdom a bare click reports `detail === 0`,
 * which is indistinguishable from the keyboard shape.
 *
 * Each of those presses is `preventDefault`ed, and that is load-bearing rather
 * than tidy: a `<button>` fires a synthesised `click` after Enter and Space, so
 * without it the panel opens on the keydown and `onClick` toggles it straight
 * back shut.
 *
 * ## Why the opener is recorded at open time
 *
 * Not in an effect. React applies `autoFocus` while committing a child host
 * node, before any effect here — layout effects included — so an effect that
 * read `document.activeElement` on the way in would remember the panel's own
 * field as the opener and, on close, restore focus to a node it had just
 * unmounted. Focus lands on `<body>`, which is the defect
 * `useDialogFocusTrap.ts:40-49` records at length. Recording it in the handler
 * that opens the menu is earlier still: it runs before React commits anything,
 * while the trigger demonstrably holds focus.
 *
 * For `ContextMenu`, which has no trigger button, "the opener" is whatever
 * element held focus when the menu opened. The same read gives both.
 *
 * ## Why the ring is not built on `tabbableWithin`
 *
 * `tabbableWithin` is exported, sits in this directory, and looks like the
 * obvious reuse — and it filters out `aria-disabled="true"`
 * (`useDialogFocusTrap.ts:102-107,136`). A disabled menu item is a *stop* in
 * this ring, not a gap in it, so the ring queries `[role="menuitem"]` directly.
 */

import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from 'react';

import { nextMenuIndex } from './useMenuKeyboard';
import { useDismissOnOutside, type MenuCloseReason } from './useDismissOnOutside';

/**
 * The reasons that hand focus back to the opener.
 *
 * The other three — `'outside'`, `'blur'`, `'tab'` — are cases where focus has
 * already moved on purpose. A `window` blur fires on a tab switch and on
 * opening devtools, so restoring there yanks focus back into a page the
 * operator left.
 */
const RESTORING_REASONS: ReadonlySet<MenuCloseReason> = new Set<MenuCloseReason>([
  'escape',
  'select',
  'empty',
]);

/** Where focus should land when the panel opens, or nowhere for a pointer open. */
export type MenuFocusIntent = 'first' | 'last' | null;

export type MenuPanelOptions = {
  /** Whether Tab dismisses. `role="menu"` panels pass true; a combobox does not. */
  dismissOnTab?: boolean;
  /**
   * What counts as "inside" for the outside-dismissal check.
   *
   * Defaults to the panel. `OverflowMenu` passes its own root instead, so that
   * a press on its trigger is not read as outside — otherwise the press
   * dismisses and the click that follows reopens. `ContextMenu` takes the
   * default, which is the *portalled* panel: that panel is not a DOM descendant
   * of the component, so checking an in-flow container would read the first
   * press inside the menu as outside and close it before an item can be used.
   */
  rootRef?: RefObject<HTMLElement | null>;
};

/** The menu items under `panel`, in document order, disabled ones included. */
export function menuItemsIn(panel: HTMLElement): HTMLElement[] {
  return Array.from(panel.querySelectorAll<HTMLElement>('[role="menuitem"]'));
}

export function useMenuPanel({ dismissOnTab = false, rootRef }: MenuPanelOptions) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const openerRef = useRef<Element | null>(null);
  const intentRef = useRef<MenuFocusIntent>(null);
  const restoreRef = useRef(false);

  /**
   * Close, saying why.
   *
   * `reason` has no default on purpose: a bare `close()` anywhere reintroduces
   * the unconditional restore both source repos ship, which is what makes Tab a
   * visible no-op.
   */
  const close = useCallback((reason: MenuCloseReason) => {
    // Recorded rather than acted on here: focusing the opener before React has
    // unmounted the panel would be undone by the unmount of whatever item holds
    // focus, which drops it on `<body>`. The layout effect below runs after.
    restoreRef.current = RESTORING_REASONS.has(reason) && openerRef.current !== null;
    setOpen(false);
  }, []);

  const openMenu = useCallback((intent: MenuFocusIntent = null) => {
    openerRef.current = document.activeElement;
    intentRef.current = intent;
    setOpen(true);
  }, []);

  useDismissOnOutside(open, rootRef ?? panelRef, close, { dismissOnTab });

  // What the panel does the moment it exists: refuse to be empty, then take
  // focus if it was opened from the keyboard.
  useLayoutEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (!panel) return;

    const items = menuItemsIn(panel);
    // A panel with nothing in it closes rather than painting an empty box. A
    // host with nothing to offer disables its trigger; this is the case where it
    // did not, and a panel of section headings alone is the same picture.
    if (items.length === 0) {
      close('empty');
      return;
    }

    const intent = intentRef.current;
    if (intent === 'first') items[0].focus();
    else if (intent === 'last') items[items.length - 1].focus();
  }, [open, close]);

  // Focus return, after the panel has gone. `restoreRef` is also the
  // `hasOpened` gate loregarden carried: it is only ever set by `close`, so a
  // menu that mounts and unmounts without opening moves focus nowhere — twelve
  // stage rows mounting at once must not each grab it.
  useLayoutEffect(() => {
    if (open || !restoreRef.current) return;
    restoreRef.current = false;

    const opener = openerRef.current;
    // Re-checked rather than trusted: the same interaction that closed the menu
    // can have unmounted the row that opened it, and focusing a detached node
    // silently drops focus on `<body>`.
    if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
  }, [open]);

  const onTriggerKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLElement>) => {
      // `' '` is how React and jsdom report Space; IE's `'Spacebar'` is not
      // supported here.
      if (event.key === 'Enter' || event.key === ' ' || event.key === 'ArrowDown') {
        event.preventDefault();
        openMenu('first');
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        openMenu('last');
      }
    },
    [openMenu],
  );

  const onTriggerClick = useCallback(() => {
    // Activating the trigger again is the operator closing it deliberately, so
    // focus stays with the trigger — the same focus contract `'select'` carries,
    // and it already holds focus by virtue of having been clicked.
    if (open) close('select');
    else openMenu(null);
  }, [open, close, openMenu]);

  const onPanelKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLElement>) => {
      // Escape is handled here, on the panel, and claimed — so a dialog this
      // menu sits inside stands down instead of closing on the same press.
      if (event.key === 'Escape') {
        event.preventDefault();
        close('escape');
        return;
      }

      const panel = panelRef.current;
      if (!panel) return;

      const items = menuItemsIn(panel);
      // Read from the DOM rather than from state: a held arrow key repeats
      // faster than React commits, and an index in `useState` would give every
      // press of the burst the same stale answer.
      const current = items.indexOf(document.activeElement as HTMLElement);
      const next = nextMenuIndex(current, event.key, items.length);
      if (next === null) return;

      event.preventDefault();
      items[next].focus();
    },
    [close],
  );

  return {
    open,
    close,
    openMenu,
    triggerRef,
    panelRef,
    triggerProps: {
      ref: triggerRef,
      'aria-expanded': open,
      'aria-haspopup': 'menu' as const,
      onClick: onTriggerClick,
      onKeyDown: onTriggerKeyDown,
    },
    panelProps: {
      ref: panelRef,
      role: 'menu' as const,
      onKeyDown: onPanelKeyDown,
    },
  };
}
