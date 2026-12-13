/**
 * The one piece of index arithmetic every menu in the kit shares.
 *
 * Two keyboard models call it and that is the point: `OverflowMenu` and
 * `ContextMenu` move real DOM focus across a roving ring, `SearchMenu` moves an
 * `aria-activedescendant` index while its input keeps focus. They are different
 * mechanisms over the same arithmetic, and three copies of a wrap would drift —
 * the usual way being that one of them wraps at the bottom and sticks at the
 * top.
 *
 * Pure: no DOM, no React, no module state. A held arrow key repeats faster than
 * React commits, so callers read their current position from the DOM and ask
 * this for the next one; a cursor cached here would make the second press of a
 * held key disagree with the first.
 */

/**
 * The next active index for `key`, or `null` for a key this does not own.
 *
 * `null` rather than `current` is load-bearing. The caller has to tell "stay
 * put" from "not mine", because a key it does not own must not be
 * `preventDefault`ed: a bare letter has to reach `SearchMenu`'s input, and
 * PageDown has to reach the page.
 *
 * `count` arrives from a `querySelectorAll(...).length`, so a negative is
 * unreachable today. It still answers `null` rather than computing with it,
 * because the alternative is handing a caller an index it will `.focus()`.
 */
export function nextMenuIndex(current: number, key: string, count: number): number | null {
  if (!Number.isInteger(count) || count <= 0) return null;

  // Clamped before the keys are read, not inside one of their branches: `End`
  // and `Home` are as reachable with a stale index as `ArrowDown` is.
  const index = Math.min(Math.max(Math.trunc(current), -1), count - 1);

  switch (key) {
    // `-1` means nothing is active yet, which is why `ArrowDown` from it lands
    // on the first item and `ArrowUp` on the last.
    case 'ArrowDown':
      return index >= count - 1 ? 0 : index + 1;
    case 'ArrowUp':
      return index <= 0 ? count - 1 : index - 1;
    case 'Home':
      return 0;
    case 'End':
      return count - 1;
    default:
      return null;
  }
}
