/**
 * `useAnchoredPanelPosition`, both anchors.
 *
 * The element path is not new — the vertical flip and the two-axis clamp are in
 * the hook today — but it had no test at all, so nothing would have noticed the
 * flip disappearing when the point-anchor path landed beside it. These element
 * assertions are therefore the regression test, written against the hook after
 * the widening (spec R4.5), not a record of what passed before.
 *
 * ## Two stubs, not one
 *
 * jsdom has no layout engine: `getBoundingClientRect` returns all zeros and
 * `window.innerHeight` defaults to 768. Stub only the rects and the flip branch
 * never executes — `0 + 0 > 768 - 8` is false — so the test goes green while
 * proving nothing. `doesNotFlipWithoutTheViewportStub` below is the guard: it
 * is the same trigger with the viewport left at its default, and it asserts the
 * panel stays *below*. If someone deletes the `innerHeight` stub from the flip
 * test, that pair stops disagreeing and one of them fails.
 *
 * The idiom for the stub itself is `tests/flex.test.tsx:34-46`.
 */

import { renderHook } from '@testing-library/react';
import type { CSSProperties, RefObject } from 'react';
import { afterEach, describe, expect, it } from 'vitest';

import { useAnchoredPanelPosition } from '../src/hooks/useAnchoredPanelPosition';

/** The hook's own constants, restated so the expectations read as arithmetic. */
const VIEWPORT_PADDING = 8;
const PANEL_GAP = 6;

const ORIGINAL_WIDTH = window.innerWidth;
const ORIGINAL_HEIGHT = window.innerHeight;

function viewport(width: number, height: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
  Object.defineProperty(window, 'innerHeight', { value: height, configurable: true });
}

afterEach(() => {
  viewport(ORIGINAL_WIDTH, ORIGINAL_HEIGHT);
  document.body.innerHTML = '';
});

/** An attached element reporting the rect it was given rather than jsdom's zeros. */
function elementWithRect(rect: Partial<DOMRect>): HTMLElement {
  const element = document.createElement('div');
  document.body.appendChild(element);
  const full = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect };
  element.getBoundingClientRect = () => ({ ...full, toJSON: () => full }) as DOMRect;
  return element;
}

function refTo(element: HTMLElement): RefObject<HTMLElement | null> {
  return { current: element };
}

type Anchor = RefObject<HTMLElement | null> | { x: number; y: number };
type Options = { align?: 'left' | 'right'; matchWidth?: boolean };

/** The style the hook settles on for an open panel of the given size. */
function positionOf(anchor: Anchor, panel: Partial<DOMRect>, options?: Options): CSSProperties {
  const panelRef = refTo(elementWithRect(panel));
  const { result } = renderHook(() => useAnchoredPanelPosition(true, anchor, panelRef, options));
  const style = result.current;
  if (!style) throw new Error('the hook produced no style for an open panel');
  return style;
}

/** A trigger 30px tall whose bottom edge sits `bottom` from the viewport top. */
function triggerAt({ top, left, width }: { top: number; left: number; width: number }) {
  return refTo(
    elementWithRect({ top, bottom: top + 30, left, right: left + width, width, height: 30 }),
  );
}

describe('the element anchor — unchanged by the widening', () => {
  it('sits one gap below the trigger when there is room', () => {
    const style = positionOf(triggerAt({ top: 100, left: 300, width: 60 }), {
      width: 120,
      height: 80,
    });

    expect(style.top).toBe(130 + PANEL_GAP);
  });

  it('flips above the trigger when the panel would overrun the viewport bottom', () => {
    // 300px tall viewport, trigger bottom at 280, panel 100 tall: below would
    // be 286 and end at 386, past 300 - 8. Above is 250 - 6 - 100 = 144.
    viewport(400, 300);

    const style = positionOf(triggerAt({ top: 250, left: 100, width: 60 }), {
      width: 120,
      height: 100,
    });

    expect(style.top).toBe(250 - PANEL_GAP - 100);
  });

  it('does not flip when the viewport stub is missing, which is why the flip test carries one', () => {
    // Identical trigger and panel to the test above, with `innerHeight` left at
    // jsdom's 768. The flip branch never runs. This is the assertion that makes
    // deleting the viewport stub above a failure rather than a silent pass.
    const style = positionOf(triggerAt({ top: 250, left: 100, width: 60 }), {
      width: 120,
      height: 100,
    });

    expect(style.top).toBe(280 + PANEL_GAP);
  });

  it('clamps to the bottom when the panel fits neither below nor above', () => {
    viewport(400, 120);

    const style = positionOf(triggerAt({ top: 40, left: 100, width: 60 }), {
      width: 120,
      height: 100,
    });

    expect(style.top).toBe(120 - VIEWPORT_PADDING - 100);
  });

  it('clamps to the right edge', () => {
    viewport(400, 768);

    const style = positionOf(triggerAt({ top: 40, left: 335, width: 60 }), {
      width: 120,
      height: 80,
    });

    expect(style.left).toBe(400 - VIEWPORT_PADDING - 120);
  });

  it('clamps to the left edge', () => {
    viewport(400, 768);

    const style = positionOf(
      triggerAt({ top: 40, left: 2, width: 60 }),
      { width: 120, height: 80 },
      { align: 'left' },
    );

    expect(style.left).toBe(VIEWPORT_PADDING);
  });

  it('matches the trigger width when asked', () => {
    const style = positionOf(
      triggerAt({ top: 40, left: 100, width: 220 }),
      { width: 120, height: 80 },
      { matchWidth: true },
    );

    expect(style.minWidth).toBe(220);
    expect(style.maxWidth).toBe(220);
  });
});

describe('the point anchor', () => {
  it('puts the panel top-left exactly on the point, with no gap', () => {
    // The 6px gap is right for an element anchor and wrong for a pointer: it
    // would leave the first item out from under the cursor.
    const style = positionOf({ x: 100, y: 200 }, { width: 120, height: 100 });

    expect(style.top).toBe(200);
    expect(style.left).toBe(100);
  });

  it('keeps a panel near the bottom-right corner inside the viewport', () => {
    viewport(400, 300);

    const style = positionOf({ x: 380, y: 290 }, { width: 120, height: 100 });

    expect(Number(style.top)).toBeGreaterThanOrEqual(VIEWPORT_PADDING);
    expect(Number(style.left)).toBeGreaterThanOrEqual(VIEWPORT_PADDING);
    expect(Number(style.top) + 100).toBeLessThanOrEqual(300 - VIEWPORT_PADDING);
    expect(Number(style.left) + 120).toBeLessThanOrEqual(400 - VIEWPORT_PADDING);
  });

  it('clamps when the panel fits on neither side of the point', () => {
    viewport(400, 120);

    const style = positionOf({ x: 100, y: 100 }, { width: 120, height: 100 });

    expect(style.top).toBe(120 - VIEWPORT_PADDING - 100);
  });

  it('is fixed and visible, so neither path first-paints in the corner', () => {
    const style = positionOf({ x: 100, y: 200 }, { width: 120, height: 100 });

    expect(style.position).toBe('fixed');
    expect(style.visibility).toBe('visible');
  });

  it('ignores align and matchWidth, which describe an element it does not have', () => {
    const style = positionOf(
      { x: 100, y: 200 },
      { width: 120, height: 100 },
      { align: 'right', matchWidth: true },
    );

    expect(style.left).toBe(100);
    expect(style.minWidth).toBeUndefined();
  });
});

describe('both anchors', () => {
  it('produce no style while closed, so a closed panel is never positioned', () => {
    const panelRef = refTo(elementWithRect({ width: 120, height: 100 }));
    const anchor = triggerAt({ top: 40, left: 100, width: 60 });

    const element = renderHook(() => useAnchoredPanelPosition(false, anchor, panelRef));
    const point = renderHook(() => useAnchoredPanelPosition(false, { x: 10, y: 20 }, panelRef));

    expect(element.result.current).toBeUndefined();
    expect(point.result.current).toBeUndefined();
  });
});
