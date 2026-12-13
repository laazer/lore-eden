// Ported from loregarden's client/src/hooks/useDismissOnOutside.ts, extended.
/**
 * The ways an open panel stops being open without anyone choosing anything.
 *
 * Every caller would otherwise write this effect itself, and the fifteen that
 * did wrote three of the four paths at most. Two deltas from the version this
 * came from:
 *
 * 1. **`pointerdown`, not `mousedown`.** loregarden's hook already *names* its
 *    handler `onPointerDown` while binding `mousedown`, so pen and touch
 *    outside the panel never dismissed it. The binding is the whole change.
 *    Honestly: `pointerdown` does not strictly dominate `mousedown` — with one
 *    button already held, a second button's press fires `mousedown` and not
 *    `pointerdown`, so that one interaction dismisses under the old binding and
 *    not this one. Pen and touch matter more than a two-button chord.
 * 2. **A `window` blur dismisses too.** A click inside an embedded iframe — a
 *    terminal, a sandbox preview — never reaches this document as a
 *    `pointerdown`, so a menu left open over it stays open. That an iframe
 *    focus fires `blur` on the parent window has no Tier-1 source and did not
 *    reproduce under jsdom, so it is the *motivation* here and not a proven
 *    mechanism; the behaviour this hook owns is that a window blur dismisses.
 *    Because that blur also fires on a tab switch and on opening devtools, the
 *    `'blur'` reason must not restore focus — see `useMenuPanel`.
 *
 * ## Escape is deliberately not here
 *
 * A document-level Escape listener in this hook reintroduces, verbatim, the
 * defect `useDialogDismiss.ts:33-38,61-70` was written to fix: a menu inside a
 * dialog closing both on one press, because nothing decided whose press it was.
 * Escape belongs on the panel, where it can `preventDefault` and the dialog
 * underneath can stand down. `useMenuPanel` handles it there.
 *
 * ## Tab is opt-in
 *
 * `role="menu"` panels take it: focus must not walk out of a panel that stays
 * open. A combobox must not — the APG pattern keeps its input in the page tab
 * sequence, where Tab is an ordinary forward move and not a command the widget
 * intercepts. Either way the press is never `preventDefault`ed, or Tab becomes
 * a visible no-op: the menu closes and focus never moves.
 */

import { useEffect, useRef, type RefObject } from 'react';

/**
 * Why a menu closed, which decides whether focus goes back to the opener.
 *
 * `'escape'`, `'select'` and `'empty'` restore it — the operator is still here
 * and still driving. `'outside'`, `'blur'` and `'tab'` do not: focus has
 * already gone somewhere deliberately, and yanking it back is what makes Tab
 * look broken.
 */
export type MenuCloseReason = 'escape' | 'select' | 'outside' | 'blur' | 'tab' | 'empty';

export type DismissOnOutsideOptions = {
  /** Whether a Tab press dismisses. Off by default; `role="menu"` turns it on. */
  dismissOnTab?: boolean;
};

/**
 * Report the ways `rootRef`'s panel stops being wanted, while `open`.
 *
 * Listeners attach only while open, so a closed panel costs nothing — fifteen
 * `OverflowMenu`s mount closed on a single stage list.
 *
 * `onDismiss` is read through a ref rather than listed as a dependency. A
 * caller passing an inline arrow re-renders with a new identity every time, and
 * a dependency on it would tear down and re-register all three listeners on
 * every render of the host.
 */
export function useDismissOnOutside(
  open: boolean,
  rootRef: RefObject<HTMLElement | null>,
  onDismiss: (reason: MenuCloseReason) => void,
  options: DismissOnOutsideOptions = {},
): void {
  const { dismissOnTab = false } = options;

  const handlerRef = useRef(onDismiss);
  handlerRef.current = onDismiss;

  useEffect(() => {
    if (!open) return;

    const dismiss = (reason: MenuCloseReason) => handlerRef.current(reason);

    const onPointerDown = (event: Event) => {
      // `?.contains` and not `!.contains`: for the one render after `open`
      // flips, the panel has not attached yet and the root is null. A null root
      // dismisses, which is loregarden's reading and the safe one — the
      // alternative is a press that throws.
      if (!rootRef.current?.contains(event.target as Node)) dismiss('outside');
    };
    const onWindowBlur = () => dismiss('blur');
    const onKeyDown = (event: KeyboardEvent) => {
      // Shift+Tab as well as Tab: `event.key === 'Tab' && !event.shiftKey` is
      // how a focus trap is spelled, and this hook sits beside two of them, but
      // focus walking *backwards* out of an open panel is the same defect.
      if (event.key !== 'Tab') return;
      // Not prevented: the platform's own move is the point.
      dismiss('tab');
    };

    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('blur', onWindowBlur);
    if (dismissOnTab) document.addEventListener('keydown', onKeyDown);

    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('blur', onWindowBlur);
      if (dismissOnTab) document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, dismissOnTab, rootRef]);
}
