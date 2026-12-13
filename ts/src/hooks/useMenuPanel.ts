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
 * ## Why there are two places a menu key is handled
 *
 * A pointer open deliberately leaves focus on the trigger, which is *outside*
 * the panel — and for `ContextMenu` focus stays wherever the right-click left
 * it, which need not be inside the component at all. The panel's own
 * `onKeyDown` is a React handler on the panel element, so neither press ever
 * reaches it: the trigger is the panel's sibling, and `ContextMenu`'s panel is
 * portalled to `document.body`, so there is no ancestor they share. On that
 * route — the majority route, since most operators click — arrows and Escape
 * would be inert, which AC1 forbids.
 *
 * So the panel's handler owns a press from inside the panel, and a listener on
 * `document` owns a press from anywhere else while the menu is open. It is
 * registered in the **capture** phase, and that is the whole reason the two can
 * coexist with `useDialogDismiss`: that hook listens on `document` in the
 * bubble phase and stands down on a press already claimed
 * (`useDialogDismiss.ts:61-70`), but a *bubble* listener here would be
 * registered after the host dialog's — a dialog mounts before the menu inside
 * it opens — and so would run second, which is exactly the one-press-two-
 * closures defect AC4 names. Capturing runs before every bubble listener
 * regardless of registration order, so the claim lands first.
 *
 * This is not the document-level Escape listener R1.8 forbids. That one is
 * forbidden in `useDismissOnOutside`, where it would fire for a press the panel
 * had already handled; here the first thing the handler does is hand a press
 * from inside the panel back to the panel.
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
  useEffect,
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

  // Mirrors `open` for the two callbacks that must not be rebuilt when it
  // changes: `openMenu` is spread into `triggerProps` and onto `ContextMenu`'s
  // region, and a new identity each time the panel opens would re-register the
  // listeners hanging off it mid-interaction.
  const openRef = useRef(false);
  openRef.current = open;

  const openMenu = useCallback((intent: MenuFocusIntent = null) => {
    // Only on the way in. A second `contextmenu` over an already-open
    // ContextMenu would otherwise overwrite the opener with whatever holds
    // focus now — a menu item that is about to unmount — and the Escape that
    // follows would restore focus to a detached node, dropping it on `<body>`.
    if (!openRef.current) openerRef.current = document.activeElement;
    intentRef.current = intent;
    setOpen(true);
  }, []);

  /**
   * Move focus along the ring for `key`, answering whether it was this menu's.
   *
   * `false` for a key the ring does not own, so the caller knows not to
   * `preventDefault` it — PageDown has to reach the page.
   */
  const moveFocus = useCallback((key: string): boolean => {
    const panel = panelRef.current;
    if (!panel) return false;

    const items = menuItemsIn(panel);
    // Read from the DOM rather than from state: a held arrow key repeats faster
    // than React commits, and an index in `useState` would give every press of
    // the burst the same stale answer. From outside the panel it is -1, which is
    // what makes ArrowDown enter at the first item and ArrowUp at the last.
    const current = items.indexOf(document.activeElement as HTMLElement);
    const next = nextMenuIndex(current, key, items.length);
    if (next === null) return false;

    items[next].focus();
    return true;
  }, []);

  useDismissOnOutside(open, rootRef ?? panelRef, close, { dismissOnTab });

  // The keyboard for a press that lands outside the panel — see the header.
  useEffect(() => {
    if (!open) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      const panel = panelRef.current;
      const target = event.target;
      // A press from inside the panel belongs to the panel's own handler, which
      // runs later in the same dispatch. Handling it here as well would close
      // the menu twice and, worse, claim it before a control inside the panel
      // that owns the key could see it.
      if (panel && target instanceof Node && panel.contains(target)) return;

      if (event.key === 'Escape') {
        event.preventDefault();
        close('escape');
        return;
      }
      if (moveFocus(event.key)) event.preventDefault();
    };

    document.addEventListener('keydown', onKeyDown, true);
    return () => document.removeEventListener('keydown', onKeyDown, true);
  }, [open, close, moveFocus]);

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
      // Opening only. While the panel is open these same keys are the ring and
      // Escape, and the document listener above has already dealt with them —
      // `openMenu` on an open panel is a `setOpen(true)` no-op that also
      // swallows the arrow, which is the shape this used to have. Letting
      // Enter and Space through instead means the browser's synthesised click
      // reaches `onTriggerClick` and toggles the panel shut, which is what
      // pressing the trigger again should do.
      if (openRef.current) return;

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

      if (moveFocus(event.key)) event.preventDefault();
    },
    [close, moveFocus],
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
