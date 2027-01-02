/**
 * UI colour as a **pair**: a background, the foreground that will be typeset on
 * it, and the contrast ratio measured between them.
 *
 * ## Why this exists beside the free picker
 *
 * `ColorPicker` (`./color`) hands back one colour. That is the right answer for
 * content colour — a shape fill, a stroke, a gradient stop — where nothing this
 * kit typesets will sit on top. It is the wrong answer for a UI accent, because
 * a single colour leaves the component to guess the text on it, and the guess
 * is wrong somewhere in the plane by construction. So UI colour is chosen from
 * *pairs* instead, and the separation is structural rather than documentary:
 * there is no tab, mode or conversion from here into a free saturation/value
 * plane, and {@link UiColorPair} cannot be built out of a background alone.
 *
 * ## The brand, and what it is guarding
 *
 * `ratio` is a measurement, so the only way to get a `UiColorPair` is
 * {@link uiColorPair}, which takes the measurement itself. A `unique symbol`
 * brand stops an object literal satisfying the type, because a literal could
 * carry a `ratio` that disagrees with its own colours — which is the exact
 * defect that put a hand-copied contrast table into this ticket's design
 * artifact and had three stages read it as fact. For the same reason nothing in
 * here trusts a pair it is *handed*: {@link UiColorPicker} re-measures every
 * swatch input through the constructor, because a runtime cast gets past a
 * compile-time brand and the grid puts that number on screen as a measurement.
 *
 * ## Two refusals, both typed, both before the measurement
 *
 * `tinycolor.readability` cannot see alpha and cannot see validity:
 * `rgba(255,255,255,0)` on black measures 21 and so does `'garbage'` on white,
 * because an unparseable colour is silently `000000`. Both would therefore be
 * *certified* by a constructor that measured first and asked questions later —
 * the most broken input a caller can supply producing the most reassuring
 * number the type can carry. So a member is checked for being a colour, then
 * for being opaque, and only then measured. A third refusal guards the floor
 * itself: `ratio < NaN` is `false`, so a malformed `minRatio` would otherwise
 * turn the floor off without a word.
 *
 * ## Nothing here is written down
 *
 * No pair, no ratio and no count is a literal in this file. The default set is
 * derived from `resolveTokens(mode)` on every call, so a token value that moves
 * takes the set with it — see {@link uiColorPairsFromTokens}. Freezing today's
 * measured table into an array is the defect this module was corrected for.
 */

import React, { useMemo, useRef, useState } from 'react';
import tinycolor from 'tinycolor2';

import {
  ColorPairAlphaError,
  ColorPairContrastError,
  ColorPairFloorError,
  ColorPairValueError,
} from './colorPairErrors';
import type { UiColorPairMember } from './colorPairErrors';
import { UI_PAIR_CONTRAST_FLOOR, contrastRatio } from '../style/color';
import { resolveTokens } from '../theme/resolve';
import type { ThemeMode } from '../theme/resolve';
import { useThemeMode } from '../theme/useTheme';
import type { TokenKey } from '../tokens/specs';
import './color.css';

/**
 * The refusals, re-exported so a caller branching on a cause imports one module.
 * They are defined in `./colorPairErrors` rather than here so the constructor
 * and the grid can both reach them without reaching the component.
 */
export {
  ColorPairAlphaError,
  ColorPairContrastError,
  ColorPairFloorError,
  ColorPairValueError,
} from './colorPairErrors';
export type { UiColorPairMember } from './colorPairErrors';

// ── the pair ──────────────────────────────────────────────────────────

/**
 * The brand, as a module-private `unique symbol`.
 *
 * A real runtime key rather than a `declare`d phantom one, so the constructor
 * can satisfy the type by *building* it, with no cast to the pair type anywhere
 * in the package — which is what makes the brand worth having, since a brand is
 * only as good as the absence of an escape hatch. The symbol is not exported,
 * so no object literal outside this file can carry the key.
 */
const UI_COLOR_PAIR_BRAND: unique symbol = Symbol('UiColorPair');

/**
 * A background, the foreground that goes on it, and their measured ratio.
 *
 * Build one with {@link uiColorPair}. The brand is what makes that the only
 * way: a background cannot arrive without a foreground, and a ratio cannot
 * arrive without having been measured.
 */
export interface UiColorPair {
  readonly name: string;
  readonly background: string;
  readonly foreground: string;
  /** Measured, never supplied. WCAG contrast ratio, 1–21. */
  readonly ratio: number;
  readonly [UI_COLOR_PAIR_BRAND]: true;
}

/** How many decimal places a ratio is shown and compared at. */
const RATIO_PLACES = 2;

const formatRatio = (ratio: number): string => `${ratio.toFixed(RATIO_PLACES)}:1`;

/**
 * The floor in force, refusing a `minRatio` that would lower or disable it.
 *
 * `2.54 < NaN` is `false`, so a typo in a prop would otherwise accept
 * everything, reporting nothing. A caller may raise the floor and may not
 * remove it.
 */
function isRaisedFloor(minRatio: unknown): minRatio is number {
  return (
    typeof minRatio === 'number' &&
    Number.isFinite(minRatio) &&
    minRatio >= UI_PAIR_CONTRAST_FLOOR
  );
}

function requiredRatio(minRatio: number | undefined): number {
  if (minRatio === undefined) return UI_PAIR_CONTRAST_FLOOR;
  if (!isRaisedFloor(minRatio)) throw new ColorPairFloorError(minRatio);
  return minRatio;
}

/**
 * A four-component `rgba()`/`hsla()` whose alpha is written as a percentage.
 *
 * `rgba(0, 0, 0, 50%)` is valid CSS Color 4 and `tinycolor` parses it to alpha
 * **1** — it reads the number and drops the unit. So the one alpha spelling the
 * library cannot see is the one that would otherwise be certified, which is the
 * same shape as the two holes above it. Four components are required by the
 * pattern on purpose: `hsl(0, 100%, 50%)` ends in a percentage that is a
 * lightness, not an alpha.
 */
const PERCENT_ALPHA = /^\s*(?:rgba?|hsla?)\(\s*[^,]+,\s*[^,]+,\s*[^,]+,\s*(\d+(?:\.\d+)?)%\s*\)\s*$/i;

const WHOLE_PERCENT = 100;

/** A member that can be measured: a real colour, and an opaque one. */
function measurable(member: UiColorPairMember, supplied: unknown): string {
  if (typeof supplied !== 'string') throw new ColorPairValueError(member, supplied);
  const parsed = tinycolor(supplied);
  if (!parsed.isValid()) throw new ColorPairValueError(member, supplied);
  const declared = PERCENT_ALPHA.exec(supplied);
  const percentAlpha = declared === null ? WHOLE_PERCENT : Number.parseFloat(declared[1]);
  if (parsed.getAlpha() < 1 || percentAlpha < WHOLE_PERCENT) {
    throw new ColorPairAlphaError(member, supplied);
  }
  return supplied;
}

/**
 * The only constructor of a {@link UiColorPair}. Throws rather than answering
 * `undefined`, because a refusal has to name its cause: the grid's refusal row
 * says *why* a swatch is missing, and one absent value cannot tell an alpha
 * refusal from a contrast one.
 *
 * Frozen on the way out — `readonly` is erased at compile time, and a caller
 * who assigns to `ratio` turns the brand's one guarantee into a lie for every
 * later reader of that object.
 */
export function uiColorPair(
  name: string,
  background: string,
  foreground: string,
  minRatio?: number,
): UiColorPair {
  if (typeof name !== 'string') throw new ColorPairValueError('name', name);
  const required = requiredRatio(minRatio);
  const bg = measurable('background', background);
  const fg = measurable('foreground', foreground);
  const ratio = contrastRatio(bg, fg);
  if (ratio < required) throw new ColorPairContrastError(name, ratio, required);
  const pair: UiColorPair = {
    name,
    background: bg,
    foreground: fg,
    ratio,
    [UI_COLOR_PAIR_BRAND]: true,
  };
  return Object.freeze(pair);
}

// ── the default set, computed from the token table ─────────────────────

/**
 * The candidate fills, in `tokenSpecs` order.
 *
 * Palette order, not descending by ratio: a position in a six-item grid is
 * learned in a day, and a ratio sort reshuffles the whole grid when one token
 * value changes. `--ok` is absent deliberately — in dark it is byte-identical
 * to `--accent`, and a default grid with two identical swatches is a defect.
 * The neutral surfaces are absent too: a page's own background is not something
 * an operator picks from a colour control.
 */
const CANDIDATE_FILLS: readonly { readonly token: TokenKey; readonly name: string }[] = [
  { token: 'accent', name: 'Accent' },
  { token: 'accentBright', name: 'Accent bright' },
  { token: 'accentDeep', name: 'Accent deep' },
  { token: 'info', name: 'Info' },
  { token: 'warn', name: 'Warn' },
  { token: 'crit', name: 'Crit' },
];

/** The two text-on-fill tokens a pair may take its foreground from. */
const FOREGROUND_TOKENS: readonly TokenKey[] = ['onAccent', 'text'];

/** What a refusal was about, for the row that names the cause. */
type RefusalCause = 'contrast' | 'translucent' | 'value';

type Attempt = { readonly pair: UiColorPair } | { readonly cause: RefusalCause };

function causeOf(error: unknown): RefusalCause {
  if (error instanceof ColorPairAlphaError) return 'translucent';
  if (error instanceof ColorPairContrastError) return 'contrast';
  return 'value';
}

/**
 * Build one pair, answering with the cause instead of throwing.
 *
 * The one place a refusal is turned into data, so that both readers — the
 * default-set builder, which drops a candidate, and the grid, which counts and
 * names it — agree about what a refusal is.
 */
function attemptPair(
  name: unknown,
  background: unknown,
  foreground: unknown,
  minRatio: number | undefined,
): Attempt {
  try {
    return { pair: uiColorPair(name as string, background as string, foreground as string, minRatio) };
  } catch (error) {
    return { cause: causeOf(error) };
  }
}

/**
 * The curated set over an arbitrary token map.
 *
 * Exported so the rule can be proven over a *stubbed* table — a sub-floor fill
 * has to be **absent** from the set, which is a loud absence a length assertion
 * catches, rather than present at a ratio nobody can read. For each candidate
 * it takes whichever foreground measures higher and keeps the pair only when
 * that maximum clears the floor; a candidate whose token is missing, or whose
 * value is translucent, is dropped by the same constructor that refuses it
 * anywhere else, rather than waved through because the input came from a table.
 *
 * A fresh array every call: a memoized one handed out by reference is how one
 * consumer's `.sort()` reorders another consumer's grid.
 */
export function uiColorPairsFromTokens(
  tokens: Record<TokenKey, string>,
  minRatio?: number,
): readonly UiColorPair[] {
  const built: UiColorPair[] = [];
  for (const { token, name } of CANDIDATE_FILLS) {
    let best: UiColorPair | null = null;
    for (const key of FOREGROUND_TOKENS) {
      const attempt = attemptPair(name, tokens[token], tokens[key], minRatio);
      if ('pair' in attempt && (best === null || attempt.pair.ratio > best.ratio)) best = attempt.pair;
    }
    if (best !== null) built.push(best);
  }
  return built;
}

/**
 * The default set for a theme, computed from that theme's token values.
 *
 * Never written down. The same six candidates can produce a different
 * foreground per theme — `--accent` takes `--text` in light and `--on-accent`
 * in dark — and which of them clear the floor is a property of the token values
 * at the moment of the call, not a number somebody counted once.
 */
export function defaultUiColorPairs(theme: ThemeMode, minRatio?: number): readonly UiColorPair[] {
  return uiColorPairsFromTokens(resolveTokens(theme), minRatio);
}

// ── UiColorPicker ─────────────────────────────────────────────────────

/**
 * What a caller may hand the grid: a pair it already built, or the three fields
 * one is built from. Either way the grid builds it again — see the head comment
 * on re-measuring.
 */
export type UiColorSwatchInput =
  | UiColorPair
  | { readonly name: string; readonly background: string; readonly foreground: string };

export interface UiColorPickerProps {
  /** The pair chosen, with its measured ratio. */
  onChange: (pair: UiColorPair) => void;
  /** The current selection, matched by name and colours rather than by reference. */
  value?: UiColorPair;
  /**
   * The options. Omit for {@link defaultUiColorPairs}; an **empty array** is a
   * caller saying "these, and there are none", which is not the same answer and
   * does not fall back.
   */
  swatches?: readonly UiColorSwatchInput[];
  /** Raise the floor, e.g. `7` for AAA. It cannot be lowered. */
  minRatio?: number;
  /** Overrides the theme the default set is computed for. */
  theme?: ThemeMode;
  label?: string;
}

/** The causes, in a fixed order, so the row reads the same way twice. */
const CAUSE_ORDER: readonly RefusalCause[] = ['contrast', 'translucent', 'value'];

function causeText(cause: RefusalCause, required: number): string {
  if (cause === 'contrast') return `below the ${required}:1 contrast floor`;
  if (cause === 'translucent') return 'a translucent colour cannot be measured';
  return 'not a colour';
}

const sameChoice = (a: UiColorPair, b: UiColorPair): boolean =>
  a.name === b.name && a.background === b.background && a.foreground === b.foreground;

/**
 * A radiogroup of measured pairs, and a row naming whatever it had to refuse.
 *
 * The refusal row is deliberately poorer than an error state: it cannot be
 * dismissed and offers no retry, because a sub-floor swatch is a defect in the
 * caller's code rather than a transient condition. Dismissing it would read as
 * "all clear" over an illegible palette, a retry would re-run the same
 * arithmetic on the same numbers, and there is no recovery destination because
 * the fix is a code change by the caller. A console warning is permitted
 * alongside it and never instead of it.
 */
export function UiColorPicker({
  onChange,
  value,
  swatches,
  minRatio,
  theme,
  label = 'UI colour',
}: UiColorPickerProps): React.ReactElement {
  const contextMode = useThemeMode();
  const mode = theme ?? contextMode;
  const [active, setActive] = useState(0);
  const optionRefs = useRef<(HTMLButtonElement | null)[]>([]);

  // A `minRatio` that is not a floor refuses every swatch through the
  // constructor rather than disabling the floor; the row then names the count.
  // The copy still states the real floor, because that is the bar being applied.
  const required = isRaisedFloor(minRatio) ? minRatio : UI_PAIR_CONTRAST_FLOOR;

  const { pairs, counts, total } = useMemo(() => {
    const inputs: readonly UiColorSwatchInput[] = swatches ?? defaultUiColorPairs(mode, minRatio);
    const kept: UiColorPair[] = [];
    const seen = new Map<RefusalCause, number>();
    for (const input of inputs) {
      const record = input as { name?: unknown; background?: unknown; foreground?: unknown };
      const attempt = attemptPair(record?.name, record?.background, record?.foreground, minRatio);
      if ('pair' in attempt) kept.push(attempt.pair);
      else seen.set(attempt.cause, (seen.get(attempt.cause) ?? 0) + 1);
    }
    return { pairs: kept, counts: seen, total: inputs.length };
  }, [swatches, minRatio, mode]);

  const dropped = [...counts.values()].reduce((sum, count) => sum + count, 0);
  const causes = CAUSE_ORDER.filter((cause) => counts.has(cause)).map((cause) =>
    causeText(cause, required),
  );
  const checkedIndex = value === undefined ? -1 : pairs.findIndex((pair) => sameChoice(pair, value));
  const tabbable = Math.min(Math.max(active, 0), Math.max(pairs.length - 1, 0));

  const moveTo = (index: number): void => {
    const next = ((index % pairs.length) + pairs.length) % pairs.length;
    setActive(next);
    optionRefs.current[next]?.focus();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number): void => {
    if (event.ctrlKey || event.metaKey || event.altKey || pairs.length === 0) return;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') moveTo(index + 1);
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') moveTo(index - 1);
    else if (event.key === 'Home') moveTo(0);
    else if (event.key === 'End') moveTo(pairs.length - 1);
    else return;
    event.preventDefault();
  };

  return (
    <div className="le-color-pair-picker">
      {dropped > 0 && (
        <p role="status" className="le-color-pair-refused">
          {`${dropped} of ${total} swatches dropped: ${causes.join('; ')}.`}
        </p>
      )}
      {pairs.length === 0 ? (
        <p className="le-color-pair-none">{`No pair here clears ${required}:1 in this theme.`}</p>
      ) : (
        <div className="le-color-pair-grid" role="radiogroup" aria-label={label}>
          {pairs.map((pair, index) => (
            <button
              key={`${pair.name}:${pair.background}:${pair.foreground}:${String(index)}`}
              ref={(element) => {
                optionRefs.current[index] = element;
              }}
              type="button"
              role="radio"
              className="le-color-pair-option"
              aria-checked={index === checkedIndex}
              aria-label={`${pair.name} — ${formatRatio(pair.ratio)}`}
              tabIndex={index === tabbable ? 0 : -1}
              style={{ backgroundColor: pair.background, color: pair.foreground }}
              onClick={() => {
                setActive(index);
                onChange(pair);
              }}
              onKeyDown={(event) => handleKeyDown(event, index)}
            >
              <span className="le-color-pair-glyph">Aa</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
