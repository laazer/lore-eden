/**
 * A corner-anchored item grows once and never shrinks while it is on screen.
 *
 * A toast is pinned by its bottom-right corner, so its height is measured
 * *upwards*: every pixel it loses walks its top edge back down the screen. The
 * hook keeps the tallest height this presentation has reached in a ref and
 * hands it back as a `minBlockSize` floor, so the opposite edge can rise and
 * then stays put. The floor belongs to one toast id and dies with the element,
 * because the next toast in that slot is a different presentation.
 *
 * ## What actually changes height here — and what does not
 *
 * **Not the body.** The dedupe key holds the toast's text, so a changed detail
 * is a *new* toast and nothing ever replaces text in place. The in-place
 * height change on this surface is the **action slot swapping** — Retry
 * becoming the disabled "Retrying…" control, or an action disappearing when a
 * remedy is withdrawn — and the notice path, where a title arrives with and
 * without a supporting line. A reader who assumes this guards body replacement
 * will go looking for a test that replaces a body, and there is none.
 *
 * ## The two alternatives, and why each was rejected
 *
 * - **Reserve the tallest height the toast could ever be.** It pads the short
 *   state with dead space on every toast that never reaches it, which is most
 *   of them, and a corner full of empty boxes is worse than an edge that moves
 *   once.
 * - **Animate the height between the two.** Animating a layout property is a
 *   gate failure rather than a style opinion: `css_motion_check.cjs:41-42`
 *   fails a transition on `height`, `min-height`, `inset`, `bottom` or `gap`,
 *   and it is right to — a layout property animates off the compositor and
 *   drags a relayout through every frame.
 *
 * No `ResizeObserver`: jsdom ships none, and the trigger is a content change
 * the host has already re-rendered for, so a layout effect reading the rect
 * sees everything an observer would and nothing it would not.
 */

import { useLayoutEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';

export interface HeightRatchet {
  /** Attach to the element whose height should only grow. */
  ref: RefObject<HTMLElement | null>;
  /** The floor, in pixels, or `undefined` before the first measurement. */
  minBlockSize: number | undefined;
}

export function useHeightRatchet(id: string): HeightRatchet {
  const ref = useRef<HTMLElement | null>(null);
  const tallest = useRef(0);
  const [floor, setFloor] = useState<number | undefined>(undefined);

  // A new id in the same element is a new presentation, and a presentation
  // starts low. React reuses DOM nodes across a list, so without this the
  // previous toast's floor would be inherited by the next one.
  useLayoutEffect(() => {
    tallest.current = 0;
    setFloor(undefined);
  }, [id]);

  // No dependency list: the measurement has to follow every commit, because
  // the commit is the only signal that the content changed.
  useLayoutEffect(() => {
    const node = ref.current;
    if (node === null) return;
    const height = node.getBoundingClientRect().height;
    if (!Number.isFinite(height) || height <= tallest.current) return;
    tallest.current = height;
    setFloor(height);
  });

  return { ref, minBlockSize: floor };
}
