/**
 * The resizable pane's geometry: what to paint, given a container and whatever
 * the operator saved.
 *
 * Arithmetic only — no React, no `document`, no `window`. Every number is an
 * input, so a consumer can resolve a pane's size in a test, in a worker, or on a
 * server, and two surfaces painting the same pane cannot disagree by each
 * computing their own answer.
 *
 * ## THE INVARIANT: ONE CALL DECIDES THE FIRST PAINT
 *
 * A pane is often painted by more than one surface — the real view, and a
 * pending or optimistic stand-in rendered while the real one loads. **Both must
 * resolve their first paint through this function**, with the same container and
 * the same saved preference, so the two produce identical geometry. A stand-in
 * that paints its own default is the column moving at the handover: the operator
 * sees the layout jump at the moment the data arrives, which reads as the data
 * being at fault.
 *
 * `ResizablePane` renders both forms itself for exactly that reason, so no
 * consumer has to remember the rule — but a consumer painting a pane by hand
 * owes it too.
 *
 * ## Why the preference is a record and not a number
 *
 * A bare number cannot tell "the operator dragged the splitter to 320" from "the
 * default happened to be 320 on the window it was first painted on". Read as a
 * choice, the second freezes an unset pane at the default of whichever window it
 * first opened on and stops it tracking the container forever. So `customized`
 * is in the type rather than in a comment, and `{size: 0, customized: true}` — a
 * pane the operator dragged shut — is a choice rather than an absence, which
 * `preference.size || defaultSize` gets wrong for every zero.
 *
 * ## The default and the bounds are both functions of the container
 *
 * The default is {@link DEFAULT_SHARE} of the container, and the ceiling is
 * {@link MAX_SHARE} of it — so the equal split is reachable on a large window
 * while an ordinary window keeps a ceiling. Both are then held inside the
 * container itself, which is what keeps the answer coherent at the container of
 * `0` a `ResizeObserver` reports before layout.
 */

/** What was saved for a pane, and whether anybody chose it. */
export interface PanePreference {
  /** The saved size in pixels. Meaningless unless `customized`. */
  size: number;
  /** True only when the operator moved the splitter themselves. */
  customized: boolean;
}

export interface PaneResolveInput {
  /** The space the pane and its neighbour share, in pixels. */
  container: number;
  /** What was saved. Absent is the same as never customized. */
  preference?: PanePreference;
}

/** Everything a surface needs to paint the pane, resolved together. */
export interface ResolvedPaneSize {
  /** What to paint. */
  size: number;
  /** What is left for the pane beside it. `size + remainder === container`. */
  remainder: number;
  /** The floor at this container. */
  min: number;
  /** The ceiling at this container. */
  max: number;
  /** What an unset pane takes here. */
  defaultSize: number;
}

/**
 * The floor a pane is useful at, in pixels.
 *
 * Below this a pane holds a scrollbar and a truncated word. It is a floor rather
 * than a share because the smallest useful pane is a function of the text in it,
 * not of the window around it.
 */
export const MIN_PANE_PX = 180;

/** An unset pane's share of its container. */
export const DEFAULT_SHARE = 0.28;

/** The ceiling's share of its container. Over half, so the 1:1 split is reachable. */
export const MAX_SHARE = 0.6;

const clamp = (value: number, low: number, high: number): number =>
  value < low ? low : value > high ? high : value;

/**
 * The size to paint, and the bounds it was resolved against.
 *
 * Pure, and a fixed point: resolving what it painted paints the same thing, so a
 * drag that resolves, paints and persists does not walk the pane a few pixels on
 * every reload.
 */
export function resolvePaneSize(input: PaneResolveInput): ResolvedPaneSize {
  const container = Math.max(0, input.container);

  // The floor cannot exceed the container it sits in. At a container of 0 that
  // makes every figure 0, which is the only coherent answer to the first
  // `ResizeObserver` report — rather than a negative remainder or a `NaN`.
  const min = Math.min(MIN_PANE_PX, container);
  // Held under `container - min` so the pane beside it still has room to be a
  // pane, and at or above `min` so the range is never inverted.
  const max = Math.max(min, Math.min(container - min, Math.round(container * MAX_SHARE)));
  const defaultSize = clamp(Math.round(container * DEFAULT_SHARE), min, max);

  const chosen = input.preference?.customized === true;
  const size = chosen ? clamp(input.preference?.size ?? 0, min, max) : defaultSize;

  return { size, remainder: container - size, min, max, defaultSize };
}
