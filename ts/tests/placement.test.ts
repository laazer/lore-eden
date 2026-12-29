// @vitest-environment node
/**
 * AC8, first half — `resolvePlacement`, the geometry a consumer may not
 * re-derive.
 *
 * Run under the **node** environment on purpose, not as a courtesy. AC8 asks
 * for a function "importable without React or a DOM", and the only way to prove
 * that is to import it where neither exists: under this pragma `document` and
 * `window` are `undefined`, so a module that reaches for either throws at
 * import time and this file goes red at collection. `vitest.config.ts` sets
 * jsdom globally, so without the pragma every assertion below would pass
 * against a module that secretly measured the viewport.
 *
 * The module is imported by **file path**, not through `../src/style`. The
 * barrel re-exports `anchor.ts`, `color.ts` and four more; if one of those ever
 * takes a value import of react, the barrel decides whether AC8 holds and this
 * file would report it as a defect in `placement.ts`. One module, one claim.
 *
 * ## What the function owes, in order
 *
 * Flip **before** shift. The side is decided first, against the unclamped
 * geometry; the offsets are clamped along it afterwards. Clamping first makes
 * an overflowing side look like it fits — the element is pushed into the
 * padding box, reports as fitting, and the flip never happens.
 *
 * The no-side-fits answer is already settled in this repository and is
 * preserved rather than re-chosen: keep the preferred side and clamp to the
 * viewport-padding box. `useAnchoredPanelPosition.ts` does exactly that in both
 * its point path and its element path, and `anchoredPanel.test.tsx` and
 * `anchoredPanelAdversarial.test.tsx` are the regression net for the refactor
 * that moves the arithmetic here. Those two suites must pass **unedited**: if
 * they need editing, the behaviour changed and the refactor is not one.
 *
 * ## The shape this suite pins
 *
 * `resolvePlacement` is new, so its signature is this stage's to choose. It is
 * chosen so that a caller cannot reorder the two answers — the side and the
 * offsets come back together, in one object:
 *
 *     resolvePlacement({
 *       anchor: { x, y, width, height },   // the thing to hang off
 *       element: { width, height },        // what is being placed
 *       gap,                               // space between the two
 *       bounds: { width, height, padding },// what it must stay inside
 *       side,                              // the preferred side
 *       align?,                            // 'start' | 'end' along the side
 *     }) => { side, top, left }
 *
 * Every number is an input. Nothing is measured, nothing is read off a global,
 * and the same input always produces the same output — which is what makes the
 * assertions below deterministic without a DOM, a clock or a mock.
 */

import { describe, expect, it } from 'vitest';

import { resolvePlacement } from '../src/style/placement';
import type { PlacementInput } from '../src/style/placement';

/** A 1024×768 viewport with this kit's own 8px padding (VIEWPORT_PADDING). */
const BOUNDS = { width: 1024, height: 768, padding: 8 } as const;

/** The element path's gap, from `useAnchoredPanelPosition.ts` (PANEL_GAP). */
const GAP = 6;

function place(overrides: Partial<PlacementInput> = {}) {
  const input: PlacementInput = {
    anchor: { x: 100, y: 100, width: 120, height: 32 },
    element: { width: 200, height: 160 },
    gap: GAP,
    bounds: BOUNDS,
    side: 'bottom',
    ...overrides,
  };
  return resolvePlacement(input);
}

describe('the preferred side, when it fits', () => {
  it('is kept, and the element sits one gap below the anchor', () => {
    const placement = place();
    expect(placement.side).toBe('bottom');
    // 100 + 32 + 6. Asserted as the arithmetic rather than as 138 so a reader
    // can see which three inputs produced it.
    expect(placement.top).toBe(100 + 32 + GAP);
  });

  it('is kept on the left and the right too, so the preference is not a bottom-only idea', () => {
    expect(place({ side: 'right' }).side).toBe('right');
    expect(place({ side: 'top', anchor: { x: 100, y: 400, width: 120, height: 32 } }).side).toBe(
      'top',
    );
    expect(place({ side: 'left', anchor: { x: 600, y: 100, width: 120, height: 32 } }).side).toBe(
      'left',
    );
  });
});

describe('the flip, when the preferred side does not fit and the opposite does', () => {
  it('flips bottom to top, and the element sits one gap above the anchor', () => {
    // An anchor near the floor: 700 + 32 + 6 + 160 overruns 768 - 8.
    const placement = place({ anchor: { x: 100, y: 700, width: 120, height: 32 }, side: 'bottom' });
    expect(placement.side).toBe('top');
    expect(placement.top).toBe(700 - GAP - 160);
  });

  it('flips top to bottom', () => {
    const placement = place({ anchor: { x: 100, y: 20, width: 120, height: 32 }, side: 'top' });
    expect(placement.side).toBe('bottom');
    expect(placement.top).toBe(20 + 32 + GAP);
  });

  it('flips right to left', () => {
    const placement = place({ anchor: { x: 900, y: 100, width: 120, height: 32 }, side: 'right' });
    expect(placement.side).toBe('left');
    expect(placement.left).toBe(900 - GAP - 200);
  });

  it('flips left to right', () => {
    const placement = place({ anchor: { x: 20, y: 100, width: 120, height: 32 }, side: 'left' });
    expect(placement.side).toBe('right');
    expect(placement.left).toBe(20 + 120 + GAP);
  });

  it('decides the side before clamping, so an overflowing side is not clamped into looking like it fits', () => {
    // The defect this orders against: clamp first and `bottom` becomes
    // top = 768 - 8 - 160 = 600, which is inside the padding box and therefore
    // "fits" — so the flip never runs and the element covers its own anchor.
    const placement = place({ anchor: { x: 100, y: 700, width: 120, height: 32 }, side: 'bottom' });
    expect(placement.side).not.toBe('bottom');
    expect(placement.top + 160).toBeLessThanOrEqual(700);
  });
});

describe('when neither side fits', () => {
  /**
   * The settled answer, preserved from `useAnchoredPanelPosition.ts`: keep the
   * preferred side and clamp into the padding box. Changing it to "pick the
   * side with more room" would be a behaviour change dressed as a refactor, and
   * the two anchoredPanel suites would catch it — this says so here as well,
   * because those suites must not be edited to accommodate this module.
   */
  it('keeps the preferred side and clamps the element inside the padding box', () => {
    const tall = { width: 200, height: 760 };
    const placement = place({
      anchor: { x: 100, y: 400, width: 120, height: 32 },
      element: tall,
      side: 'bottom',
    });
    expect(placement.side).toBe('bottom');
    expect(placement.top).toBe(Math.max(8, 768 - 8 - 760));
    expect(placement.top).toBeGreaterThanOrEqual(8);
  });

  it('never returns an offset above or left of the padding, however small the bounds', () => {
    const placement = resolvePlacement({
      anchor: { x: 0, y: 0, width: 10, height: 10 },
      element: { width: 400, height: 400 },
      gap: GAP,
      bounds: { width: 100, height: 100, padding: 8 },
      side: 'top',
    });
    expect(placement.top).toBeGreaterThanOrEqual(8);
    expect(placement.left).toBeGreaterThanOrEqual(8);
  });
});

describe('the subtlety the existing hook records in a comment', () => {
  /**
   * "`above` has to fit as well as clear the padding": an anchor below the
   * viewport's own bottom edge — a stale rect after a resize, a drag that left
   * the window — produces an `above` that is **positive** and still overruns.
   * A flip guarded only by `above >= padding` takes it, and the element is
   * drawn off the bottom of the screen.
   */
  it('does not flip onto a positive offset that still overruns the far edge', () => {
    const placement = resolvePlacement({
      anchor: { x: 100, y: 900, width: 0, height: 0 },
      element: { width: 200, height: 160 },
      gap: 0,
      bounds: BOUNDS,
      side: 'bottom',
    });
    expect(placement.top).toBeGreaterThanOrEqual(8);
    expect(placement.top + 160).toBeLessThanOrEqual(768 - 8);
  });
});

describe('alignment along the chosen side', () => {
  it("aligns the element's near edge with the anchor's by default", () => {
    expect(place({ side: 'bottom', align: 'start' }).left).toBe(100);
  });

  it("aligns the far edges when asked, which is this kit's `align: 'right'`", () => {
    // 100 + 120 - 200: the anchoredPanel hook's right-aligned element path.
    expect(place({ side: 'bottom', align: 'end' }).left).toBe(100 + 120 - 200);
  });
});

describe('purity', () => {
  it('returns the same answer for the same input, called twice', () => {
    const input: PlacementInput = {
      anchor: { x: 300, y: 300, width: 100, height: 20 },
      element: { width: 150, height: 150 },
      gap: GAP,
      bounds: BOUNDS,
      side: 'bottom',
    };
    expect(resolvePlacement(input)).toEqual(resolvePlacement(input));
  });

  it('does not mutate the input it was given', () => {
    const input: PlacementInput = {
      anchor: { x: 300, y: 300, width: 100, height: 20 },
      element: { width: 150, height: 150 },
      gap: GAP,
      bounds: BOUNDS,
      side: 'bottom',
    };
    const before = JSON.stringify(input);
    resolvePlacement(input);
    expect(JSON.stringify(input)).toBe(before);
  });

  it('runs at all in an environment with no window and no document', () => {
    // The control for this file's whole premise. If jsdom leaked in, every
    // assertion above would still pass and would prove nothing about AC8.
    expect(typeof document).toBe('undefined');
    expect(typeof window).toBe('undefined');
  });
});
