/**
 * `UiColorPair` and `UiColorPicker` — adversarial. Written at the
 * `test-break` stage of lor-what-new-75 against the contract
 * `colorPair.test.tsx` pins.
 *
 * ## THE FINDING THIS FILE EXISTS FOR
 *
 * The ticket's headline defect is that **`tinycolor.readability()` ignores
 * alpha**, so `rgba(255,255,255,0)` on black measures 21:1 and an invisible
 * foreground passes the floor. R6.2 closes it by refusing a translucent
 * member. Correct — and it closes one of two holes with the same shape, the
 * same cause and the same consequence. Measured against the installed
 * `tinycolor2` at this HEAD:
 *
 *     tinycolor.readability('garbage', '#ffffff')    === 21
 *     tinycolor.readability('', '#ffffff')           === 21
 *     tinycolor.readability(undefined, '#ffffff')    === 21
 *     tinycolor('garbage').toHex()                   === '000000'
 *
 * **`readability()` ignores validity too.** An unparseable colour is silently
 * black, and black against white is the best ratio there is — so the most
 * broken input a caller can supply produces the most reassuring number the
 * type can carry. `uiColorPair('Brand', props.brandColour, '#ffffff')` with an
 * undefined prop does not refuse, does not warn, and returns a branded pair
 * whose `ratio` is 21 and whose `background` is a string no renderer can
 * paint. The spec specifies exactly two refusals — alpha and contrast — and
 * neither catches it. Nothing in `colorPair.test.tsx` supplies an invalid
 * colour to anything.
 *
 * This is the same class the spec's own closing section names: *a refusal
 * reported only to a console* — except here it is not reported at all, because
 * the library coerces instead of refusing. The block below is the test that
 * fails.
 *
 * ## The rest
 *
 * - **Alpha, reached by the spellings a string check misses.** R6.2's cases
 *   are `rgba(…)` and an 8-digit hex. `#f008` is 4-digit CSS with alpha 0.53
 *   and `hsla(…)` is another; an implementation that tested `isHex8(value)`
 *   rather than the parsed alpha passes R6.2 and lets both through.
 * - **The boundary the refusal sits on.** `a < 1` refuses; `a === 1` must
 *   not. An implementation written `a <= 1` refuses every colour there is,
 *   and every other test in both suites uses opaque colours — so it fails
 *   everywhere at once, which reads as a broken module rather than as a
 *   boundary. Pinned explicitly.
 * - **`minRatio` as an argument rather than a decision.** `ratio < NaN` is
 *   `false`, so a malformed `minRatio` silently disables the floor. That is a
 *   floor that can be turned off by accident, which is the one property it
 *   must not have.
 * - **A forged pair.** R8 lets a caller hand `UiColorPicker` a finished
 *   `UiColorPair`. The brand stops an object literal at compile time and
 *   nothing stops `as unknown as UiColorPair` at runtime — so the grid can be
 *   handed a pair whose `ratio` disagrees with its own colours, and R9.2 puts
 *   that number on screen as a measurement.
 */

import React from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import tinycolor from 'tinycolor2';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ColorPairAlphaError,
  UiColorPicker,
  defaultUiColorPairs,
  uiColorPair,
  uiColorPairsFromTokens,
} from '../src/controls/colorPair';
import type { UiColorPair, UiColorSwatchInput } from '../src/controls/colorPair';
import { UI_PAIR_CONTRAST_FLOOR, contrastRatio } from '../src/style/color';
import { ThemeProvider, resolveTokens } from '../src/theme';
import type { TokenKey } from '../src/tokens/specs';

afterEach(cleanup);

function renderPicker(props: Partial<React.ComponentProps<typeof UiColorPicker>> = {}): {
  onChange: ReturnType<typeof vi.fn>;
} {
  const onChange = vi.fn();
  render(
    <ThemeProvider mode={props.theme ?? 'dark'}>
      <UiColorPicker onChange={onChange} {...props} />
    </ThemeProvider>,
  );
  return { onChange };
}

const gridOrNull = (): HTMLElement | null => screen.queryByRole('radiogroup');
const options = (): HTMLElement[] => {
  const grid = gridOrNull();
  return grid === null ? [] : within(grid).queryAllByRole('radio');
};
const statusText = (): string => screen.getByRole('status').textContent ?? '';

/** Clears the floor comfortably: `--crit` dark on `--on-accent`, 6.58. */
const aboveFloor = (name: string): UiColorSwatchInput => ({
  name,
  background: '#ff5a6a',
  foreground: '#0a0712',
});

// ── the finding ───────────────────────────────────────────────────────

describe('readability() ignores VALIDITY as well as alpha — an unparseable colour measures 21', () => {
  /** Everything a caller's prop, token lookup or API response can be. */
  const UNPARSEABLE: readonly [string, unknown][] = [
    ['an undefined prop', undefined],
    ['a null prop', null],
    ['an empty string', ''],
    ['whitespace', '   '],
    ['a word', 'garbage'],
    ['a css keyword that is not a colour', 'inherit'],
    ['a missing token reference', 'var(--accent)'],
    ['a half-written hex', '#12345'],
    ['non-hex digits', '#gggggg'],
    ['a number', 0],
    ['an object', {}],
  ];

  it.each(UNPARSEABLE)('refuses %s as a background rather than measuring it as black', (_label, value) => {
    // THE DEFECT. `tinycolor('garbage').toHex()` is `'000000'` and
    // `readability('garbage', '#ffffff')` is 21 — so the most broken input a
    // caller can supply produces the best ratio the type can carry, and the
    // brand then certifies it. The pair's own doc says `background` is
    // `#rrggbb`; a value that is not a colour at all cannot satisfy that, and
    // the constructor is the only place that can say so.
    //
    // Which error it throws is deliberately not asserted: the spec names two
    // and this is a third, so naming one here would be this stage inventing
    // the API. That it does not hand back a certified pair is the contract.
    expect(() => uiColorPair('Brand', value as string, '#ffffff')).toThrow();
  });

  it.each(UNPARSEABLE)('refuses %s as a foreground too', (_label, value) => {
    expect(() => uiColorPair('Brand', '#000000', value as string)).toThrow();
  });

  it('never returns a pair whose ratio disagrees with its own colours', () => {
    // The invariant behind the finding, stated once and checked over every
    // input that does produce a pair: `ratio` is a MEASUREMENT of
    // `background` against `foreground`. If an unparseable background is
    // kept, `contrastRatio(pair.background, pair.foreground)` cannot
    // reproduce `pair.ratio` — because the measurement was taken of black and
    // the field holds a word.
    for (const [, value] of UNPARSEABLE) {
      let pair: UiColorPair | null = null;
      try {
        pair = uiColorPair('Brand', value as string, '#ffffff');
      } catch {
        continue;
      }
      if (pair === null) continue;
      expect(contrastRatio(pair.background, pair.foreground)).toBeCloseTo(pair.ratio, 10);
      expect(tinycolor(pair.background).isValid()).toBe(true);
      expect(tinycolor(pair.foreground).isValid()).toBe(true);
    }
  });

  it('the measurement that makes this a defect, pinned against the library', () => {
    // If a later tinycolor starts refusing invalid input, this goes green on
    // its own and the refusal above becomes belt-and-braces. Recording the
    // measurement is what tells the next reader which of those happened.
    expect(tinycolor.readability('garbage', '#ffffff')).toBe(21);
    expect(tinycolor('garbage').isValid()).toBe(false);
    expect(tinycolor('garbage').toHex()).toBe('000000');
  });

  it('UiColorPicker counts an unparseable swatch as a refusal, not as a black one', () => {
    // The consequence in the UI: without a validity refusal the grid renders
    // a black swatch captioned `Brand — 21.00:1`, which is both the most
    // broken swatch and the most reassuring label on the screen.
    expect(() =>
      renderPicker({
        swatches: [aboveFloor('Fine'), { name: 'Brand', background: 'garbage', foreground: '#ffffff' }],
      }),
    ).not.toThrow();
    expect(options()).toHaveLength(1);
    expect(statusText()).toMatch(/1 of 2/);
    expect(screen.queryByRole('radio', { name: /Brand/ })).toBeNull();
  });
});

// ── alpha, by the spellings a string check misses ──────────────────────

describe('R6.2 deepened — alpha is read off the parsed colour, not off the string', () => {
  it.each([
    ['4-digit css shorthand', '#f008'],
    ['hsla', 'hsla(0, 100%, 50%, 0.5)'],
    ['rgba with a float', 'rgba(0, 0, 0, 0.99)'],
    ['rgba with a percentage', 'rgba(0, 0, 0, 50%)'],
    ['an 8-digit hex one byte down', '#000000fe'],
    ['an 8-digit hex with no hash', '000000fe'],
    ['transparent', 'transparent'],
  ])('refuses a %s background', (_label, value) => {
    // R6.2's two cases are `rgba(…,0)` and an 8-digit hex. An implementation
    // that asked `isHex8(value)` rather than `tinycolor(value).getAlpha() < 1`
    // passes both and lets every spelling here through — including
    // `transparent`, which is alpha 0 and measures 21 against white.
    expect(() => uiColorPair('Ghost', value as string, '#ffffff')).toThrow(ColorPairAlphaError);
  });

  it.each([
    ['4-digit css shorthand', '#fff8'],
    ['hsla', 'hsla(0, 0%, 100%, 0.5)'],
    ['transparent', 'transparent'],
  ])('refuses a %s foreground', (_label, value) => {
    expect(() => uiColorPair('Ghost', '#000000', value as string)).toThrow(ColorPairAlphaError);
  });

  it('accepts alpha exactly 1, in every spelling — the boundary the refusal sits on', () => {
    // `a < 1` refuses and `a === 1` must not. An implementation written
    // `a <= 1` refuses EVERY colour, which fails every test in both suites at
    // once and therefore reads as a broken import rather than as an off-by-one
    // on a boundary. This is the test that names it.
    for (const opaque of ['#000000', '000000', '#000000ff', 'rgba(0, 0, 0, 1)', 'rgb(0, 0, 0)', '#000f']) {
      const pair = uiColorPair('Solid', opaque, '#ffffff');
      expect(pair.ratio).toBeCloseTo(21, 6);
    }
  });

  it('refuses a member whose alpha is one byte below opaque, not only a fully transparent one', () => {
    // 254/255 is invisible to the eye and invisible to `readability()` alike.
    // A refusal written `getAlpha() === 0` passes R6.2's headline case — the
    // fully transparent one — and nothing else.
    expect(() => uiColorPair('Nearly', '#000000fe', '#ffffff')).toThrow(ColorPairAlphaError);
    expect(() => uiColorPair('Nearly', '#000000', '#fffffffe')).toThrow(ColorPairAlphaError);
  });

  it('tells an alpha refusal from a contrast refusal when BOTH are true', () => {
    // A translucent member that would also fail the floor. The alpha check
    // has to come first, because the ratio the contrast error would carry was
    // measured by a function that could not see the alpha — so reporting
    // "2.54, below the floor" about an invisible colour is a wrong reason
    // stated precisely.
    expect(() => uiColorPair('Both', '#ff5a6a80', '#ece9f7')).toThrow(ColorPairAlphaError);
  });
});

// ── the floor as an argument ───────────────────────────────────────────

describe('the floor cannot be turned off by a malformed minRatio', () => {
  const SUB_FLOOR = ['Dim', '#ff5a6a', '#ece9f7'] as const; // measures 2.54

  it.each([
    ['NaN', Number.NaN],
    ['Infinity', Number.POSITIVE_INFINITY],
    ['-Infinity', Number.NEGATIVE_INFINITY],
    ['a negative number', -1],
    ['zero', 0],
    ['a string', '4.5'],
    ['null', null],
  ])('does not silently accept a 2.54 pair because minRatio is %s', (_label, minRatio) => {
    // `2.54 < NaN` is `false`, so a `NaN` floor accepts everything — a floor
    // that a typo in a prop turns off, reporting nothing. `0` and a negative
    // number are the same hole reached deliberately: the FLOOR is a floor, so
    // a caller may raise it and may not remove it.
    //
    // Either answer is a correct one — refuse the pair, or refuse the
    // argument — so this asserts that one of them happens, and that what
    // cannot happen is a certified sub-floor pair.
    let pair: UiColorPair | null = null;
    try {
      pair = uiColorPair(SUB_FLOOR[0], SUB_FLOOR[1], SUB_FLOOR[2], minRatio as number);
    } catch {
      return;
    }
    if (pair === null) return;
    expect(pair.ratio).toBeGreaterThanOrEqual(UI_PAIR_CONTRAST_FLOOR);
  });

  it('accepts a pair at exactly the supplied minRatio, because the comparison is >= and not >', () => {
    // The boundary from the other side, and the one case where an exact
    // expectation is available: the measured ratio itself is handed back as
    // `minRatio`. Under `>` this refuses; under `>=` it does not.
    const measured = contrastRatio('#ff5a6a', '#0a0712');
    const pair = uiColorPair('Edge', '#ff5a6a', '#0a0712', measured);
    expect(pair.ratio).toBeCloseTo(measured, 10);
  });

  it('a minRatio above 21 refuses everything, including black on white', () => {
    // 21 is the maximum a ratio can be. A caller asking for more has asked
    // for something impossible and must be told, not handed the best
    // available pair.
    expect(() => uiColorPair('Impossible', '#000000', '#ffffff', 21.5)).toThrow();
  });
});

// ── the pair as a value ────────────────────────────────────────────────

describe('a pair is a measurement, and measurements do not depend on argument order', () => {
  it('measures the same ratio whichever way round the members are given', () => {
    // WCAG's definition is symmetric and `readability()` is too. If the
    // wrapper's alpha policy is applied to only one argument, this is where
    // the asymmetry shows.
    const forward = uiColorPair('A', '#ff5a6a', '#0a0712');
    const backward = uiColorPair('A', '#0a0712', '#ff5a6a');
    expect(forward.ratio).toBeCloseTo(backward.ratio, 10);
  });

  it('keeps the members in the order it was given, even though the ratio is symmetric', () => {
    // Symmetric measurement, asymmetric meaning: the background is painted
    // and the foreground is typeset. A constructor that normalized them (say,
    // darker always the background) would render every pair inverted.
    const pair = uiColorPair('A', '#ff5a6a', '#0a0712');
    expect(pair.background.toLowerCase()).toContain('ff5a6a');
    expect(pair.foreground.toLowerCase()).toContain('0a0712');
  });

  it('is not mutable through the object it hands back', () => {
    // `ratio` is documented `readonly`, which TypeScript erases. A caller who
    // assigns to it turns the brand's one guarantee — that the number was
    // measured — into a lie for every later reader of that object.
    const pair = uiColorPair('A', '#ff5a6a', '#0a0712');
    const before = pair.ratio;
    try {
      (pair as { ratio: number }).ratio = 21;
    } catch {
      // A frozen object throws in strict mode, which is the stronger answer.
    }
    expect(pair.ratio).toBe(before);
  });

  it('accepts an empty name rather than inventing one, and does not use the name to decide anything', () => {
    // The name is a label. If it is ever read as an identity — deduplicating
    // swatches, keying a list — two differently-coloured pairs sharing a name
    // become one, and a colour silently disappears.
    expect(() => uiColorPair('', '#000000', '#ffffff')).not.toThrow();
    const a = uiColorPair('Same', '#000000', '#ffffff');
    const b = uiColorPair('Same', '#ff5a6a', '#0a0712');
    expect(a.background).not.toBe(b.background);
  });
});

// ── the default set ───────────────────────────────────────────────────

describe('defaultUiColorPairs — determinism, purity, and a token table that is not there', () => {
  it.each(['dark', 'light'] as const)('answers identically every time for %s', (mode) => {
    const runs = [defaultUiColorPairs(mode), defaultUiColorPairs(mode), defaultUiColorPairs(mode)];
    expect(runs[1]).toEqual(runs[0]);
    expect(runs[2]).toEqual(runs[0]);
  });

  it.each(['dark', 'light'] as const)('does not hand out a set a caller can mutate for the next caller in %s', (mode) => {
    // A module-level array memoized and returned by reference is how one
    // consumer's `.sort()` reorders another consumer's grid. The set is
    // derived per call (R7), so either a fresh array or a frozen one is
    // correct — a shared mutable one is not.
    const first = defaultUiColorPairs(mode);
    const snapshot = first.map((pair: UiColorPair) => pair.name);
    try {
      (first as UiColorPair[]).reverse();
      (first as UiColorPair[]).push(uiColorPair('Injected', '#000000', '#ffffff'));
    } catch {
      // Frozen. The stronger answer.
    }
    expect(defaultUiColorPairs(mode).map((pair: UiColorPair) => pair.name)).toEqual(snapshot);
  });

  it('every returned pair is one the constructor would itself accept', () => {
    // The set is built from the token table, and a token value can move. If
    // one ever becomes translucent or unparseable, the builder must drop it
    // for the same reason `uiColorPair` refuses it — not bypass its own
    // constructor because the input came from a table it trusts.
    for (const mode of ['dark', 'light'] as const) {
      for (const pair of defaultUiColorPairs(mode)) {
        expect(() => uiColorPair(pair.name, pair.background, pair.foreground)).not.toThrow();
        expect(contrastRatio(pair.background, pair.foreground)).toBeCloseTo(pair.ratio, 10);
      }
    }
  });

  it('does not build pairs out of tokens that are missing from the table', () => {
    // The §0.1 defect's nearest living relative: a token KEY that is absent
    // rather than a token VALUE that is stale. `tokens.crit` being
    // `undefined` makes `readability(undefined, …)` 21, so a missing token
    // becomes the best-contrast swatch in the grid instead of an absence.
    const tokens = { ...resolveTokens('dark') } as Record<TokenKey, string>;
    delete (tokens as Record<string, string>).crit;
    let built: readonly UiColorPair[] | null = null;
    try {
      built = uiColorPairsFromTokens(tokens);
    } catch {
      return; // Refusing the table is a correct answer.
    }
    if (built === null) return;
    expect(built.map((pair) => pair.name)).not.toContain('Crit');
    for (const pair of built) {
      expect(tinycolor(pair.background).isValid()).toBe(true);
    }
  });

  it('drops a translucent fill rather than measuring it opaque', () => {
    // A token value with an alpha pair. `readability()` reads it as opaque,
    // so the pair would be kept at a ratio nobody can see.
    const tokens = { ...resolveTokens('dark'), warn: '#f2b34280' } as Record<TokenKey, string>;
    let built: readonly UiColorPair[] | null = null;
    try {
      built = uiColorPairsFromTokens(tokens);
    } catch {
      return;
    }
    if (built === null) return;
    expect(built.map((pair: UiColorPair) => pair.name)).not.toContain('Warn');
  });

  it('drops every candidate when no fill clears the floor, and returns an empty set rather than throwing', () => {
    // The whole-table version of R7.3. An empty set is a state `UiColorPicker`
    // has copy for (R9.6); an exception here is a blank panel instead.
    const grey = '#7a7a7a';
    const tokens = Object.fromEntries(
      Object.entries(resolveTokens('dark')).map(([key]) => [key, grey]),
    ) as Record<TokenKey, string>;
    expect(() => uiColorPairsFromTokens(tokens)).not.toThrow();
    expect(uiColorPairsFromTokens(tokens)).toHaveLength(0);
  });
});

// ── the grid ──────────────────────────────────────────────────────────

describe('UiColorPicker — the grid under adversarial input', () => {
  it('renders 200 supplied swatches, because the cap is a layout rule and a dropped swatch is a missing colour', () => {
    // R8.2 pins 20. The rule (D15) is that there is NO cap, and 20 is under
    // `CARDS_AT_MOST`'s 12 doubled — a number an accidental `slice(0, 50)`
    // would survive.
    const many = Array.from({ length: 200 }, (_, i) => aboveFloor(`Swatch ${i}`));
    renderPicker({ swatches: many });
    expect(options()).toHaveLength(200);
  });

  it('renders both of two swatches that share a name', () => {
    // If the name is used as a React key or as a dedup key, one of these
    // disappears silently — and it is the second colour, not the second label,
    // that is lost.
    renderPicker({
      swatches: [
        { name: 'Accent', background: '#ff5a6a', foreground: '#0a0712' },
        { name: 'Accent', background: '#34d77f', foreground: '#0a0712' },
      ],
    });
    expect(options()).toHaveLength(2);
  });

  it('names the count when EVERY swatch is refused, so the worst case is not the quietest', () => {
    // R9.6 pins the empty copy and the absent grid. What it does not pin is
    // that the refusal row survives the same state — and "everything you gave
    // me is illegible" is precisely when the caller most needs the count. A
    // grid that shows only `No pair here clears 4.5:1` has dropped 8 swatches
    // without saying so.
    const eight = Array.from({ length: 8 }, (_, i) => ({
      name: `Dim ${i}`,
      background: '#ff5a6a',
      foreground: '#ece9f7',
    }));
    renderPicker({ swatches: eight });
    expect(gridOrNull()).toBeNull();
    expect(statusText()).toMatch(/8 of 8/);
    expect(statusText()).toMatch(/contrast floor/i);
  });

  it('re-measures a forged pair instead of trusting the ratio on it', () => {
    // THE BRAND'S RUNTIME ESCAPE HATCH. R6.1 stops an object literal at
    // COMPILE time, and R8 lets a caller pass a finished `UiColorPair`. A
    // cast gets past both, and R9.2 then prints the forged number on screen
    // as a measurement — `Forged — 21.00:1` over a swatch measuring 2.54.
    // `uiColorPair` is the only thing that has ever measured anything, so the
    // grid must either re-measure what it is handed or refuse it.
    const forged = {
      name: 'Forged',
      background: '#ff5a6a',
      foreground: '#ece9f7',
      ratio: 21,
    } as unknown as UiColorPair;

    renderPicker({ swatches: [aboveFloor('Fine'), forged] });
    expect(screen.queryByRole('radio', { name: /21(\.00)?:1/ })).toBeNull();
    expect(options()).toHaveLength(1);
    expect(statusText()).toMatch(/1 of 2/);
  });

  it('does not throw out of the render for any malformed swatch input', () => {
    // Structure mutations on the input type: the grid builds each input in a
    // `try` (§0.2), and the `try` has to cover reading the fields as well as
    // measuring them. A `null` in the array is a missing `.name` read, which
    // is a TypeError outside the `try` that catches `uiColorPair`.
    const malformed = [
      null,
      undefined,
      {},
      { name: 'No colours' },
      { background: '#000000', foreground: '#ffffff' },
      { name: 'Numbers', background: 0, foreground: 1 },
      { name: 'Nested', background: { hex: '#000' }, foreground: '#fff' },
      'just a string',
      42,
      aboveFloor('The one good one'),
    ] as unknown as UiColorSwatchInput[];

    expect(() => renderPicker({ swatches: malformed })).not.toThrow();
    expect(options()).toHaveLength(1);
    expect(statusText()).toMatch(/9 of 10/);
  });

  it('treats an empty supplied list as empty, and a missing prop as the defaults', () => {
    // `swatches={[]}` and `swatches={undefined}` are different answers to
    // "what should the grid show", and `??` on an array conflates them: an
    // explicitly empty list falls back to the six defaults, which is a grid
    // the caller asked not to have. (The companion pins the empty list; the
    // pair of them is what catches the conflation.)
    renderPicker({ swatches: [] });
    expect(options()).toHaveLength(0);
    cleanup();
    renderPicker();
    expect(options()).toHaveLength(defaultUiColorPairs('dark').length);
  });

  it('keeps exactly one option in the tab order however the selection moves', () => {
    // A roving `tabIndex` that is set on mount and never moved leaves two tab
    // stops after the first arrow press, and the grid stops being one stop.
    renderPicker({ swatches: [aboveFloor('One'), aboveFloor('Two'), aboveFloor('Three')] });
    const tabbable = (): number => options().filter((option) => option.getAttribute('tabindex') === '0').length;
    expect(tabbable()).toBe(1);
    fireEvent.keyDown(options()[0], { key: 'ArrowRight' });
    expect(tabbable()).toBe(1);
    fireEvent.keyDown(options()[1], { key: 'ArrowRight' });
    expect(tabbable()).toBe(1);
    fireEvent.keyDown(options()[2], { key: 'ArrowRight' });
    expect(tabbable()).toBe(1);
  });

  it('keeps one tab stop when the supplied value matches no option', () => {
    // A controlled `value` the caller built from a pair that is no longer in
    // the set — a theme change, a narrowed `minRatio`. With nothing checked,
    // a roving index keyed off the checked option has no home and every
    // option falls to `tabIndex={-1}`, so the grid leaves the tab order
    // entirely.
    const absent = uiColorPair('Absent', '#34d77f', '#0a0712');
    renderPicker({ swatches: [aboveFloor('One'), aboveFloor('Two')], value: absent });
    expect(options()).toHaveLength(2);
    expect(options().filter((option) => option.getAttribute('tabindex') === '0')).toHaveLength(1);
    expect(options().filter((option) => option.getAttribute('aria-checked') === 'true')).toHaveLength(0);
  });

  it('emits a pair a caller can hand straight back as a value', () => {
    // Round-trip: what comes out of `onChange` must be accepted by `value`
    // and come back checked. A component that emits a plain object but
    // compares by reference never re-checks the option the user picked.
    const { onChange } = renderPicker({ swatches: [aboveFloor('One'), aboveFloor('Two')] });
    fireEvent.click(options()[1]);
    const emitted = onChange.mock.calls[0][0] as UiColorPair;
    cleanup();
    renderPicker({ swatches: [aboveFloor('One'), aboveFloor('Two')], value: emitted });
    expect(options().filter((option) => option.getAttribute('aria-checked') === 'true')).toHaveLength(1);
  });
});
