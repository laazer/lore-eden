/**
 * Prefer a side, flip if it does not fit, then clamp — the geometry a consumer
 * product may not re-derive.
 *
 * Arithmetic only. No React, no `document`, no `window`, nothing measured: every
 * number is an input and the same input always produces the same output. That is
 * what makes this importable from a worker, a test with no DOM, or a product
 * that renders on a server, and it is why `useAnchoredPanelPosition` calls this
 * rather than keeping a second copy of the same three rules beside it.
 *
 * ## The order is the contract
 *
 * **Flip before shift.** The side is decided against the unclamped geometry; the
 * offsets are clamped along it afterwards. Clamping first makes an overflowing
 * side look like it fits — the element is pushed into the padding box, reports
 * as fitting, and the flip never happens, so the panel covers its own anchor.
 *
 * **Both axes are clamped, not only the one the side is on.** A panel hung below
 * an anchor near the right edge has a side that fits perfectly and a `left` that
 * paints off the screen.
 *
 * **When neither side fits, the preferred side is kept and the element is
 * clamped into the padding box.** That answer is not re-chosen here: it is what
 * `useAnchoredPanelPosition` has always done, in both its point path and its
 * element path, and `anchoredPanel.test.tsx` is the regression net for the
 * refactor that moved the arithmetic in.
 *
 * ## The subtlety the hook recorded in a comment
 *
 * A flip has to *fit* as well as clear the padding. An anchor below the
 * viewport's own bottom edge — a stale rect after a resize, a drag that left the
 * window — produces an "above" offset that is positive and still overruns, and a
 * flip guarded only by `above >= padding` takes it and draws the element off the
 * bottom of the screen.
 */

/** Which side of the anchor the element is placed on. */
export type PlacementSide = 'top' | 'bottom' | 'left' | 'right';

/** Where along the chosen side the element's edges line up with the anchor's. */
export type PlacementAlign = 'start' | 'end';

/** The thing being hung off, in the coordinate space the bounds are given in. */
export interface PlacementRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** What is being placed. Only its size matters; its position is the answer. */
export interface PlacementSize {
  width: number;
  height: number;
}

/** What the element must stay inside, and how far in from the edge. */
export interface PlacementBounds {
  width: number;
  height: number;
  padding: number;
}

export interface PlacementInput {
  anchor: PlacementRect;
  element: PlacementSize;
  /** Space left between the anchor and the element along the chosen side. */
  gap: number;
  bounds: PlacementBounds;
  /** The side to use when it fits. */
  side: PlacementSide;
  /** Along the side. `start` lines up the near edges, `end` the far ones. */
  align?: PlacementAlign;
}

/** The side that was chosen and where to paint, together. */
export interface Placement {
  side: PlacementSide;
  top: number;
  left: number;
}

const OPPOSITE: Record<PlacementSide, PlacementSide> = {
  top: 'bottom',
  bottom: 'top',
  left: 'right',
  right: 'left',
};

/**
 * `value` pulled inside `[low, high]`.
 *
 * `low` wins when the range is inverted. A padding box can be inverted — a 4×4
 * iframe measured before layout has one — and "inside it" is then unsatisfiable;
 * answering with the low edge keeps the answer a number rather than a `NaN` that
 * surfaces as a panel at the top left of the screen three components later.
 */
const clamp = (value: number, low: number, high: number): number =>
  Math.max(low, Math.min(value, high));

/** Where the element's leading edge sits for a side, before any clamping. */
function offsetFor(input: PlacementInput, side: PlacementSide): { top: number; left: number } {
  const { anchor, element, gap, align = 'start' } = input;
  const alongX = align === 'end' ? anchor.x + anchor.width - element.width : anchor.x;
  const alongY = align === 'end' ? anchor.y + anchor.height - element.height : anchor.y;

  switch (side) {
    case 'top':
      return { top: anchor.y - gap - element.height, left: alongX };
    case 'bottom':
      return { top: anchor.y + anchor.height + gap, left: alongX };
    case 'left':
      return { top: alongY, left: anchor.x - gap - element.width };
    case 'right':
      return { top: alongY, left: anchor.x + anchor.width + gap };
  }
}

/**
 * Whether the element placed at `offset` is wholly inside the padding box.
 *
 * Inclusive at both edges: a side with nothing to spare is still a side the
 * element is entirely inside of, and `<` against `<=` here is the commonest
 * single-character defect in placement code — it costs a one-pixel sliver of the
 * viewport in which the panel flips for no reason.
 */
function fits(
  offset: { top: number; left: number },
  element: PlacementSize,
  bounds: PlacementBounds,
): boolean {
  return (
    offset.top >= bounds.padding &&
    offset.left >= bounds.padding &&
    offset.top + element.height <= bounds.height - bounds.padding &&
    offset.left + element.width <= bounds.width - bounds.padding
  );
}

/**
 * `offset` pulled inside the padding box, on both axes.
 *
 * The clamp half of this module, exported for a caller that decides a side on
 * one axis only — `useAnchoredPanelPosition`'s element path flips vertically and
 * never horizontally, so its horizontal answer is this and nothing else.
 * Exported rather than re-written there, because two copies of a clamp that
 * agree today is the duplication this module exists to end.
 */
export function clampIntoBounds(
  offset: { top: number; left: number },
  element: PlacementSize,
  bounds: PlacementBounds,
): { top: number; left: number } {
  return {
    top: clamp(offset.top, bounds.padding, bounds.height - bounds.padding - element.height),
    left: clamp(offset.left, bounds.padding, bounds.width - bounds.padding - element.width),
  };
}

/**
 * The side to use and where to paint it.
 *
 * Pure: the input is not read after it returns and is never mutated, so the same
 * object can be handed to it twice and compared.
 */
export function resolvePlacement(input: PlacementInput): Placement {
  const { element, bounds, side } = input;

  const preferred = offsetFor(input, side);
  let chosen = side;
  let offset = preferred;

  if (!fits(preferred, element, bounds)) {
    const flipped = offsetFor(input, OPPOSITE[side]);
    if (fits(flipped, element, bounds)) {
      chosen = OPPOSITE[side];
      offset = flipped;
    }
    // Neither fits: the preferred side is kept and the clamp below does the
    // rest. Picking "the side with more room" would be a behaviour change
    // dressed as a refactor.
  }

  return { side: chosen, ...clampIntoBounds(offset, element, bounds) };
}
