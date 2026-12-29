// @vitest-environment node
/**
 * AC8, first half, adversarially — the inputs `placement.test.ts` does not send.
 *
 * That file pins the contract: prefer, flip, clamp, in that order, on well-formed
 * geometry. This one sends the geometry a real `getBoundingClientRect()` produces
 * on a bad day and the geometry that sits exactly on a comparison's boundary,
 * because those are the two places a correct-looking implementation is wrong:
 *
 *   1. **The exact fit.** `fits` is one comparison, and `<` against `<=` is the
 *      commonest single-character defect in placement code. A side that fits with
 *      nothing to spare must be kept; one pixel more must flip. Neither case is
 *      reachable from the contract suite's inputs, which clear or overrun by
 *      tens of pixels.
 *   2. **The cross axis.** "Then clamp" is asserted there only where *no* side
 *      fits. An element hung off an anchor near the right edge of the viewport
 *      has a side that fits perfectly and a `left` that overruns by 164px, and an
 *      implementation that clamps only along the chosen axis returns it. Every
 *      assertion in the contract suite passes on that implementation.
 *   3. **Degenerate rects.** A zero-size anchor (a context menu at a point), a
 *      negative one (a rect captured before a scroll), a fractional one (the
 *      ordinary case on a non-integer device pixel ratio) and a gap larger than
 *      the viewport. None may produce `NaN`, and none may put the element
 *      outside the padding box when it would fit inside it.
 *
 * The fuzz at the end is seeded arithmetic, not `Math.random()`: a failure here
 * reproduces on the next run from the printed index, and the suite clock stays
 * hermetic.
 *
 * Node environment, imported by file path, for the reasons `placement.test.ts`
 * gives in full: AC8's claim is about a module with no DOM behind it, and the
 * barrel must not be the thing that answers for it.
 */

import { describe, expect, it } from 'vitest';

import { resolvePlacement } from '../src/style/placement';
import type { PlacementInput } from '../src/style/placement';

const BOUNDS = { width: 1024, height: 768, padding: 8 } as const;
const GAP = 6;

/** The padding box the element may never leave. */
const LIMIT = {
  left: BOUNDS.padding,
  top: BOUNDS.padding,
  right: BOUNDS.width - BOUNDS.padding,
  bottom: BOUNDS.height - BOUNDS.padding,
} as const;

function at(overrides: Partial<PlacementInput>) {
  return resolvePlacement({
    anchor: { x: 100, y: 100, width: 120, height: 32 },
    element: { width: 200, height: 160 },
    gap: GAP,
    bounds: BOUNDS,
    side: 'bottom',
    ...overrides,
  });
}

describe('the exact fit, where a single comparison decides the side', () => {
  /**
   * The element is 160 tall and the gap is 6, so an anchor whose bottom edge is
   * at `768 - 8 - 160 - 6 = 594` leaves the element ending exactly on the
   * padding box's bottom edge. That is a fit: a side with nothing to spare is
   * still a side the element is wholly inside of.
   */
  const exactBottom = 594 - 32;

  it('keeps a side that fits with nothing to spare', () => {
    const placement = at({ anchor: { x: 100, y: exactBottom, width: 120, height: 32 } });
    expect(placement.side).toBe('bottom');
    expect(placement.top + 160).toBe(LIMIT.bottom);
  });

  it('flips one pixel past it', () => {
    // The mirror. Without both halves, `>=` and `>` are indistinguishable and
    // the defect is a one-pixel sliver of the viewport nobody clicks in.
    const placement = at({ anchor: { x: 100, y: exactBottom + 1, width: 120, height: 32 } });
    expect(placement.side).toBe('top');
  });

  it('keeps a horizontal side that fits with nothing to spare, and flips one pixel past it', () => {
    const anchorRight = LIMIT.right - 200 - GAP - 120;
    expect(at({ anchor: { x: anchorRight, y: 100, width: 120, height: 32 }, side: 'right' }).side).toBe(
      'right',
    );
    expect(
      at({ anchor: { x: anchorRight + 1, y: 100, width: 120, height: 32 }, side: 'right' }).side,
    ).toBe('left');
  });

  it('treats an element exactly as large as the padding box as fitting it', () => {
    // 1008 x 752 is the padding box itself. An implementation comparing with `<`
    // decides nothing fits and falls through to the clamp — same answer here, but
    // it reports the preferred side for the wrong reason, and the reason is what
    // the next element size depends on.
    const placement = at({
      anchor: { x: 500, y: 400, width: 0, height: 0 },
      element: { width: 1008, height: 752 },
      gap: 0,
    });
    expect(placement.left).toBe(LIMIT.left);
    expect(placement.top).toBe(LIMIT.top);
  });
});

describe('the cross axis is clamped too, not only the side being decided', () => {
  /**
   * `bottom` fits vertically for all of these; the defect is horizontal. An
   * anchor at x=980 with a 200-wide element gives `left: 980`, which paints 156px
   * of the element past the right edge of a 1024 viewport. Every assertion in
   * `placement.test.ts` passes on an implementation that returns it, because
   * none of its inputs puts a fitting side near a perpendicular edge.
   */
  it('pulls an element back inside the right edge while keeping the side', () => {
    const placement = at({ anchor: { x: 980, y: 100, width: 20, height: 32 } });
    expect(placement.side).toBe('bottom');
    expect(placement.left + 200).toBeLessThanOrEqual(LIMIT.right);
    expect(placement.left).toBeGreaterThanOrEqual(LIMIT.left);
  });

  it('pushes it back inside the left edge, which is the same defect mirrored', () => {
    const placement = at({ anchor: { x: -40, y: 100, width: 20, height: 32 }, align: 'end' });
    expect(placement.side).toBe('bottom');
    expect(placement.left).toBeGreaterThanOrEqual(LIMIT.left);
  });

  it('clamps the vertical offset of a horizontal placement', () => {
    const placement = at({ anchor: { x: 100, y: 740, width: 120, height: 20 }, side: 'right' });
    expect(placement.side).toBe('right');
    expect(placement.top + 160).toBeLessThanOrEqual(LIMIT.bottom);
    expect(placement.top).toBeGreaterThanOrEqual(LIMIT.top);
  });

  it('clamps an `end` alignment as readily as a `start` one', () => {
    // `align: 'end'` subtracts the element width, so its overflow is to the
    // left and an implementation that clamps only the right edge misses it.
    const placement = at({ anchor: { x: 0, y: 100, width: 10, height: 32 }, align: 'end' });
    expect(placement.left).toBeGreaterThanOrEqual(LIMIT.left);
  });
});

describe('the rects a real measurement produces on a bad day', () => {
  it('accepts a zero-size anchor, which is what a context menu at a point is', () => {
    const placement = at({ anchor: { x: 300, y: 300, width: 0, height: 0 }, gap: 0 });
    expect(placement.top).toBe(300);
    expect(placement.left).toBe(300);
  });

  it('accepts a rect captured before a scroll, whose coordinates are negative', () => {
    const placement = at({ anchor: { x: -500, y: -500, width: 120, height: 32 } });
    expect(Number.isFinite(placement.top)).toBe(true);
    expect(Number.isFinite(placement.left)).toBe(true);
    expect(placement.top).toBeGreaterThanOrEqual(LIMIT.top);
    expect(placement.left).toBeGreaterThanOrEqual(LIMIT.left);
  });

  it('accepts the fractional values getBoundingClientRect actually returns', () => {
    // A non-integer device pixel ratio gives rects like 100.5 x 31.33. The
    // answer may be fractional; it may not be NaN, and it may not leave the box.
    const placement = at({
      anchor: { x: 100.5, y: 100.25, width: 120.75, height: 31.5 },
      element: { width: 200.5, height: 160.125 },
      gap: 6.5,
    });
    expect(Number.isNaN(placement.top)).toBe(false);
    expect(Number.isNaN(placement.left)).toBe(false);
    expect(placement.top).toBeCloseTo(100.25 + 31.5 + 6.5, 5);
  });

  it('survives a gap larger than the bounds it has to fit inside', () => {
    // A caller passing a gap in the wrong unit. Neither side can fit, so the
    // settled fallback applies and the element stays in the padding box.
    const placement = at({ gap: 5000 });
    expect(placement.top).toBeGreaterThanOrEqual(LIMIT.top);
    expect(placement.top + 160).toBeLessThanOrEqual(LIMIT.bottom);
  });

  it('survives bounds smaller than the padding it was given', () => {
    // Degenerate, and reachable: a 4x4 iframe measured before layout. The
    // padding box is inverted, so "inside it" is unsatisfiable; what must still
    // hold is that the answer is a number rather than NaN.
    const placement = resolvePlacement({
      anchor: { x: 0, y: 0, width: 0, height: 0 },
      element: { width: 10, height: 10 },
      gap: 2,
      bounds: { width: 4, height: 4, padding: 8 },
      side: 'bottom',
    });
    expect(Number.isFinite(placement.top)).toBe(true);
    expect(Number.isFinite(placement.left)).toBe(true);
  });
});

describe('the answer is stable under being asked again', () => {
  it('does not move an element that is already where it was told to go', () => {
    // Re-measuring is what a ResizeObserver makes a surface do. A resolver whose
    // output is not a fixed point oscillates between two positions on every
    // observation, which reads as a flickering panel.
    const first = at({ anchor: { x: 980, y: 740, width: 20, height: 20 } });
    const again = resolvePlacement({
      anchor: { x: 980, y: 740, width: 20, height: 20 },
      element: { width: 200, height: 160 },
      gap: GAP,
      bounds: BOUNDS,
      side: first.side,
    });
    expect(again).toEqual(first);
  });
});

describe('a seeded sweep of the whole input space', () => {
  /**
   * Not `Math.random()`: a failure must reproduce. This is a 32-bit LCG with
   * the Numerical Recipes constants, so index 173 is the same input on every
   * machine and the printed index is a complete bug report.
   *
   * What is asserted is only what holds for *every* input — finite numbers, one
   * of the four sides, and containment in the padding box whenever the element
   * is small enough to be contained. Anything narrower would be the contract
   * suite's job, and anything wider would be false for the degenerate cases
   * above.
   */
  it('returns a finite point on one of four sides, inside the box whenever that is possible', () => {
    let seed = 0x2545f491;
    const next = (bound: number): number => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return (seed >>> 8) % bound;
    };

    for (let i = 0; i < 400; i += 1) {
      const input: PlacementInput = {
        anchor: { x: next(1400) - 200, y: next(1100) - 200, width: next(300), height: next(120) },
        element: { width: 1 + next(600), height: 1 + next(500) },
        gap: next(40),
        bounds: BOUNDS,
        side: (['top', 'bottom', 'left', 'right'] as const)[next(4)],
        align: (['start', 'end'] as const)[next(2)],
      };
      const placement = resolvePlacement(input);
      const where = `index ${i}: ${JSON.stringify(input)} -> ${JSON.stringify(placement)}`;

      expect(Number.isFinite(placement.top), where).toBe(true);
      expect(Number.isFinite(placement.left), where).toBe(true);
      expect(['top', 'bottom', 'left', 'right'], where).toContain(placement.side);

      if (input.element.height <= LIMIT.bottom - LIMIT.top) {
        expect(placement.top, where).toBeGreaterThanOrEqual(LIMIT.top);
        expect(placement.top + input.element.height, where).toBeLessThanOrEqual(LIMIT.bottom);
      }
      if (input.element.width <= LIMIT.right - LIMIT.left) {
        expect(placement.left, where).toBeGreaterThanOrEqual(LIMIT.left);
        expect(placement.left + input.element.width, where).toBeLessThanOrEqual(LIMIT.right);
      }
    }
  });
});
