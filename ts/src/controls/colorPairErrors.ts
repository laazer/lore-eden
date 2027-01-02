/**
 * The three refusals `uiColorPair` makes, and the one its floor argument makes.
 *
 * Typed rather than an absent value, because a refusal has to name its cause:
 * `UiColorPicker`'s row says *why* a swatch is missing, and one `undefined`
 * cannot tell a translucent member from a sub-floor pair from a string that was
 * never a colour. They live in their own module so the constructor, the grid and
 * any caller that wants to branch on a cause can all reach them without reaching
 * the component.
 *
 * Why three and not the two the specification names: `tinycolor.readability`
 * cannot see alpha **or** validity. `rgba(255,255,255,0)` on black measures 21
 * and so does `'garbage'` on white, because an unparseable colour parses to
 * black and black on white is the best ratio there is. Both would be certified
 * by a constructor that measured first and asked afterwards, so both are
 * refused before the measurement — and the alpha refusal comes first, because
 * the ratio a contrast error would carry was taken by a function that could not
 * see the alpha, and "2.54, below the floor" about an invisible colour is a
 * wrong reason stated precisely.
 */

import { UI_PAIR_CONTRAST_FLOOR } from '../style/color';

/** Which member of a pair a refusal is about. */
export type UiColorPairMember = 'background' | 'foreground' | 'name';

/** How many decimal places a ratio is stated at, here and on screen. */
const RATIO_PLACES = 2;

/** A member that is not a colour at all — or a name that is not a string. */
export class ColorPairValueError extends Error {
  constructor(
    readonly member: UiColorPairMember,
    readonly supplied: unknown,
  ) {
    super(`A pair's ${member} must be a colour; got ${JSON.stringify(String(supplied))}`);
    this.name = 'ColorPairValueError';
  }
}

/**
 * A member with alpha below 1.
 *
 * Refused rather than composited over a declared base (a third colour in a type
 * the requirement calls a pair, and a wrong base measures a ratio nobody sees)
 * or measured as its opaque projection, which reintroduces the defect quietly.
 */
export class ColorPairAlphaError extends Error {
  constructor(
    readonly member: UiColorPairMember,
    readonly supplied: string,
  ) {
    super(`A pair's ${member} must be opaque; ${supplied} is translucent and no ratio of it is legible`);
    this.name = 'ColorPairAlphaError';
  }
}

/** A pair that measured below the floor, carrying the ratio it measured. */
export class ColorPairContrastError extends Error {
  constructor(
    readonly pairName: string,
    readonly ratio: number,
    readonly required: number,
  ) {
    super(`${pairName} measures ${ratio.toFixed(RATIO_PLACES)}:1, below the required ${required}:1`);
    this.name = 'ColorPairContrastError';
  }
}

/**
 * A `minRatio` that is not a number the floor can be raised to.
 *
 * `2.54 < NaN` is `false`, so without this a typo in a prop turns the floor off
 * and reports nothing — a floor that can be removed by accident, which is the
 * one property a floor must not have. It can be raised; it cannot be lowered.
 */
export class ColorPairFloorError extends Error {
  constructor(readonly supplied: unknown) {
    super(
      `minRatio must be a finite number at or above the ${UI_PAIR_CONTRAST_FLOOR}:1 floor; ` +
        `got ${JSON.stringify(String(supplied))}. The floor can be raised, not removed.`,
    );
    this.name = 'ColorPairFloorError';
  }
}
