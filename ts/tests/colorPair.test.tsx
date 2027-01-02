/**
 * `UiColorPair`, `uiColorPair`, `defaultUiColorPairs` and `UiColorPicker` —
 * the type-separated UI colour mode.
 *
 * Written at the `test-design` stage of lor-what-new-75, **before** the module
 * exists; the whole file is red until `src/controls/colorPair.tsx` and the two
 * new exports in `src/style/color.ts` land. Spec artifact
 * `27a3397e-2abc-47a8-917e-3d5422da358e`, requirements R6 (the branded pair and
 * its two typed refusals), R7 (the computed default set), R8 (caller swatches)
 * and R9 (the grid and its refusal row).
 *
 * ## Why nothing here is a copied table
 *
 * §0.1 of the spec exists because a *measured* table — light `--crit` at
 * `#e23a4e`, 4.24:1 — was written into the design artifact and then read by
 * three stages as fact. The value was never in this repository. R7 answers that
 * by forbidding the set to be written down at all, and this file answers it the
 * same way: every expected background, foreground and ratio below is recomputed
 * from `resolveTokens(mode)` at assertion time. The only literals are
 * **decisions** — which six tokens are candidates (D5), what they are called,
 * and that the floor is 4.5 — never measurements.
 *
 * Two literal ratios do appear, in R6.3 and R6.4, and they are deliberate: a
 * floor test whose expected ratio is computed by the code under test cannot
 * fail. Those two are the independent anchor, taken from §0.1's table and
 * asserted to 2dp.
 *
 * ## The circularity, and why it is not one
 *
 * R7's expectations call `contrastRatio`, which is itself under test. That is
 * sound only because R6.5 pins `contrastRatio` against `tinycolor.readability`
 * directly, and R6.3/R6.4 pin it against two externally measured numbers. If
 * `contrastRatio` is wrong, those three fail first.
 */

import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

import React from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import tinycolor from 'tinycolor2';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ColorPairAlphaError,
  ColorPairContrastError,
  UiColorPicker,
  defaultUiColorPairs,
  uiColorPair,
  uiColorPairsFromTokens,
} from '../src/controls/colorPair';
import type { UiColorPair, UiColorSwatchInput } from '../src/controls/colorPair';
import { EasyColor, UI_PAIR_CONTRAST_FLOOR, contrastRatio } from '../src/style/color';
import { ThemeProvider, resolveTokens } from '../src/theme';
import type { ThemeMode } from '../src/theme';
import type { TokenKey } from '../src/tokens/specs';

/** Every `.ts`/`.tsx` under `src`, read once for the text-level checks. */
const SRC_FILES: string[] = (() => {
  const root = resolve(__dirname, '..', 'src');
  const found: string[] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir)) {
      const full = join(dir, entry);
      if (statSync(full).isDirectory()) walk(full);
      else if (/\.tsx?$/.test(entry)) found.push(full);
    }
  };
  walk(root);
  return found;
})();

const pairSource = (): string => readFileSync(resolve(__dirname, '..', 'src', 'controls', 'colorPair.tsx'), 'utf8');

afterEach(cleanup);

// ── the decisions, written down; the measurements, never ──────────────

/**
 * The candidate fills, in `tokenSpecs` order (design D5). This list is a
 * product decision, so it is a literal. `--ok` is absent on purpose: in dark it
 * is byte-identical to `--accent`, and a default grid with two identical
 * swatches is a defect (spec `out_of_scope`).
 */
const CANDIDATES: readonly { token: TokenKey; name: string }[] = [
  { token: 'accent', name: 'Accent' },
  { token: 'accentBright', name: 'Accent bright' },
  { token: 'accentDeep', name: 'Accent deep' },
  { token: 'info', name: 'Info' },
  { token: 'warn', name: 'Warn' },
  { token: 'crit', name: 'Crit' },
];

/** The two text-on-fill tokens a pair may take its foreground from (D6). */
const FOREGROUNDS: readonly TokenKey[] = ['onAccent', 'text'];

/** The set `defaultUiColorPairs(mode)` owes, recomputed from the token table. */
function expectedSet(mode: ThemeMode): { name: string; background: string; foreground: string; ratio: number }[] {
  const tokens = resolveTokens(mode);
  const built = [];
  for (const { token, name } of CANDIDATES) {
    const background = tokens[token];
    let best = { foreground: '', ratio: -1 };
    for (const key of FOREGROUNDS) {
      const ratio = contrastRatio(background, tokens[key]);
      if (ratio > best.ratio) best = { foreground: tokens[key], ratio };
    }
    if (best.ratio >= UI_PAIR_CONTRAST_FLOOR) {
      built.push({ name, background, foreground: best.foreground, ratio: best.ratio });
    }
  }
  return built;
}

const round2 = (n: number): number => Math.round(n * 100) / 100;

/** A pair that clears the floor comfortably, for use as a fixture. */
const passing = (name = 'Fixture'): UiColorPair => uiColorPair(name, '#000000', '#ffffff');

// ── R6: the branded pair and its constructor ──────────────────────────

describe('R6.1 — a background cannot arrive without a foreground, or with a ratio nobody measured', () => {
  it('rejects an object literal at compile time', () => {
    // `tsc --noEmit` covers tests/; each directive below fails the typecheck
    // if the line under it ever compiles. The brand is the whole point: an
    // unbranded literal could carry a `ratio` that disagrees with its own
    // colours, which is the defect the measured-table correction found.
    // @ts-expect-error a plain literal is not branded, however right it looks
    const forged: UiColorPair = { name: 'Fake', background: '#000000', foreground: '#ffffff', ratio: 21 };
    // @ts-expect-error a background with no foreground is not a pair
    const half: UiColorPair = { name: 'Half', background: '#000000' };
    expect([forged, half]).toHaveLength(2);
  });

  it('has no `as UiColorPair` escape hatch anywhere in ts/src', () => {
    // A brand is only as good as the absence of a cast (spec R6 risk 2).
    // Text only, no parser: the tree is read once and every file that cannot
    // match is skipped before anything else looks at it.
    const offenders = SRC_FILES.filter((file) => /\bas\s+UiColorPair\b/.test(readFileSync(file, 'utf8')));
    expect(offenders).toEqual([]);
    expect(SRC_FILES.length).toBeGreaterThan(0);
  });

  it('computes the ratio rather than taking one', () => {
    const pair = uiColorPair('Black on white', '#000000', '#ffffff');
    expect(round2(pair.ratio)).toBe(21);
    expect(pair.background).toBe('#000000');
    expect(pair.foreground).toBe('#ffffff');
    expect(pair.name).toBe('Black on white');
  });
});

describe('R6.2 — a translucent member is refused, because readability() cannot see alpha', () => {
  it('throws ColorPairAlphaError for the case that measures 21 and is invisible', () => {
    // THE MEASURED DEFECT (context artifact 4ec74a91): `tinycolor.readability`
    // ignores alpha entirely, so a fully transparent white on black scores
    // exactly 21 — the maximum — while being wholly unreadable. Proven here
    // against the library itself, so the test states the hazard rather than
    // alluding to it.
    expect(round2(tinycolor.readability('rgba(255,255,255,0)', '#000000'))).toBe(21);
    expect(() => uiColorPair('Invisible', '#000000', 'rgba(255,255,255,0)')).toThrow(ColorPairAlphaError);
  });

  it('refuses a translucent background too, and names which member', () => {
    let thrown: unknown;
    try {
      uiColorPair('Ghost', 'rgba(0,0,0,0.5)', '#ffffff');
    } catch (error) {
      thrown = error;
    }
    expect(thrown).toBeInstanceOf(ColorPairAlphaError);
    expect((thrown as ColorPairAlphaError).member).toBe('background');
  });

  it('refuses an 8-digit hex whose alpha pair is below ff', () => {
    expect(() => uiColorPair('Hex8', '#00000080', '#ffffff')).toThrow(ColorPairAlphaError);
    expect(() => uiColorPair('Hex8 opaque', '#000000ff', '#ffffff')).not.toThrow();
  });

  it('an alpha refusal is not a contrast refusal', () => {
    // `undefined` could not tell these apart, which is why §0.2 of the spec
    // replaced the plan's `undefined` return with two typed throws: the
    // refusal row has to name the cause.
    expect(() => uiColorPair('Invisible', '#000000', 'rgba(255,255,255,0)')).not.toThrow(ColorPairContrastError);
  });
});

describe('R6.3, R6.4 — the floor refuses, and it also accepts', () => {
  it('refuses the measured 2.54 control and carries the ratio it measured', () => {
    // Dark `--crit` under dark `--text`. 2.54 is from §0.1 of the spec, which
    // measured it independently of this code — so this number is an anchor,
    // not an echo.
    let thrown: unknown;
    try {
      uiColorPair('Crit', '#ff5a6a', '#ece9f7');
    } catch (error) {
      thrown = error;
    }
    expect(thrown).toBeInstanceOf(ColorPairContrastError);
    expect(round2((thrown as ColorPairContrastError).ratio)).toBe(2.54);
    expect((thrown as ColorPairContrastError).required).toBe(UI_PAIR_CONTRAST_FLOOR);
    expect(String(thrown)).toContain('2.54');
  });

  it('accepts the same fill with the other foreground, at 6.58 — the non-vacuity control', () => {
    // R6.4. A floor test with no passing case proves only that the
    // constructor throws, which `() => { throw }` would also satisfy.
    const pair = uiColorPair('Crit', '#ff5a6a', '#0a0712');
    expect(round2(pair.ratio)).toBe(6.58);
  });

  it('minRatio 7 refuses what the default floor accepts (R6.6)', () => {
    // Dark `--accent-deep` on `--on-accent`: 5.73, above AA and below AAA.
    expect(() => uiColorPair('Accent deep', '#1f9d5a', '#0a0712')).not.toThrow();
    expect(() => uiColorPair('Accent deep', '#1f9d5a', '#0a0712', 7)).toThrow(ColorPairContrastError);
  });

  it('a pair exactly at the floor is kept, not refused', () => {
    // `>=`, not `>`. A boundary nobody pins is a boundary that drifts.
    const atFloor = uiColorPair('Edge', '#000000', '#767676');
    expect(atFloor.ratio).toBeGreaterThanOrEqual(UI_PAIR_CONTRAST_FLOOR);
    expect(() => uiColorPair('Edge', '#000000', '#767676', atFloor.ratio)).not.toThrow();
  });
});

describe('R6.5 — contrastRatio is a policy over tinycolor.readability, not a second implementation', () => {
  it('agrees with the library on every candidate fill, in both themes', () => {
    for (const mode of ['dark', 'light'] as const) {
      const tokens = resolveTokens(mode);
      for (const { token } of CANDIDATES) {
        for (const key of FOREGROUNDS) {
          expect(contrastRatio(tokens[token], tokens[key])).toBeCloseTo(
            tinycolor.readability(tokens[token], tokens[key]),
            10,
          );
        }
      }
    }
  });

  it('is symmetric, as WCAG’s definition is', () => {
    expect(contrastRatio('#b51b2d', '#ffffff')).toBeCloseTo(contrastRatio('#ffffff', '#b51b2d'), 10);
  });

  it('states the floor by name, and the name is 4.5 — AA, not AAA', () => {
    // SC 1.4.3 is 4.5:1; 7:1 is SC 1.4.6, a level this kit does not claim,
    // and §0.1's table shows the light palette tops out at 6.65 — a 7:1 floor
    // would ship a UI palette with no danger accent in either theme.
    expect(UI_PAIR_CONTRAST_FLOOR).toBe(4.5);
  });

  it('leaves contrastingColor alone — it answers a different question', () => {
    // YIQ black-or-white, with callers. The new helper is added beside it,
    // not in place of it (spec `out_of_scope`).
    expect(new EasyColor('#ffffff').contrastingColor().toHex()).toBe('#000000');
  });
});

// ── R7: the default set, computed ─────────────────────────────────────

describe('R7 — the default set is computed from the token table, never written down', () => {
  it.each(['dark', 'light'] as const)(
    'every %s pair clears the floor and matches the tokens, recomputed not copied',
    (mode) => {
      const actual = defaultUiColorPairs(mode);
      const expected = expectedSet(mode);
      expect(actual.map((pair) => pair.name)).toEqual(expected.map((pair) => pair.name));
      for (const [index, pair] of actual.entries()) {
        expect(pair.background).toBe(expected[index].background);
        expect(pair.foreground).toBe(expected[index].foreground);
        expect(pair.ratio).toBeCloseTo(expected[index].ratio, 10);
        expect(pair.ratio).toBeGreaterThanOrEqual(UI_PAIR_CONTRAST_FLOOR);
      }
    },
  );

  it('is the candidates that clear the floor, in tokenSpecs order (R7.2)', () => {
    // At this HEAD that is six and six — but the *number* is not asserted
    // against a literal, because D7 ("no light danger pair, so five") was
    // exactly such a literal and it was wrong. The membership is derived.
    for (const mode of ['dark', 'light'] as const) {
      const names = defaultUiColorPairs(mode).map((pair) => pair.name);
      expect(names).toEqual(expectedSet(mode).map((pair) => pair.name));
      // Order is palette order, not descending ratio: a ratio sort reshuffles
      // the whole grid when one token value changes (D5).
      const order = CANDIDATES.map((candidate) => candidate.name);
      expect(names).toEqual(order.filter((name) => names.includes(name)));
    }
  });

  it('light --crit is #b51b2d and does have a pair — D7 is void', () => {
    // The correction §0.1 makes, asserted against the token table rather than
    // against the design artifact that got it wrong. If somebody restores
    // `#e23a4e`, or re-drops the light danger pair, this is what says so.
    expect(resolveTokens('light').crit).toBe('#b51b2d');
    expect(round2(contrastRatio('#b51b2d', resolveTokens('light').onAccent))).toBe(6.65);
    expect(defaultUiColorPairs('light').map((pair) => pair.name)).toContain('Crit');
  });

  it('differs between the themes — the same token takes a different foreground (R7.4)', () => {
    const dark = defaultUiColorPairs('dark');
    const light = defaultUiColorPairs('light');
    expect(light).not.toEqual(dark);
    const accentDark = dark.find((pair) => pair.name === 'Accent');
    const accentLight = light.find((pair) => pair.name === 'Accent');
    expect(accentDark?.foreground).toBe(resolveTokens('dark').onAccent);
    expect(accentLight?.foreground).toBe(resolveTokens('light').text);
  });

  it('drops a sub-floor fill rather than shipping it below the floor (R7.3)', () => {
    // The same builder over a stubbed token map. A fill that cannot be read
    // on either text colour must be ABSENT — a loud absence a length
    // assertion catches — never present at 1.1:1.
    // CORRECTED BY lor-what-new-75 `implement`: the stub was `'#100f14'`, which
    // is not sub-floor. Measured with the installed tinycolor2, `#100f14` is
    // 1.05:1 against dark `--on-accent` (#0a0712) and **15.96:1** against dark
    // `--text` (#ece9f7) — a near-black fill reads beautifully under light
    // text, so D6's rule keeps it and `Warn` was never going to be absent. The
    // stub a sub-floor test needs is a MID grey, which clears neither end:
    // `#707070` is 4.03:1 and 4.14:1, both under the 4.5 floor. The test's rule
    // — a candidate whose better foreground misses the floor is absent, not
    // present below it — is unchanged and is what the three assertions pin.
    const tokens = { ...resolveTokens('dark'), warn: '#707070' } as Record<TokenKey, string>;
    const built = uiColorPairsFromTokens(tokens);
    const baseline = uiColorPairsFromTokens(resolveTokens('dark'));

    expect(built.map((pair) => pair.name)).not.toContain('Warn');
    expect(built).toHaveLength(baseline.length - 1);
    expect(built.every((pair) => pair.ratio >= UI_PAIR_CONTRAST_FLOOR)).toBe(true);
  });

  it('defaultUiColorPairs is uiColorPairsFromTokens over resolveTokens, with nothing in between', () => {
    for (const mode of ['dark', 'light'] as const) {
      expect(defaultUiColorPairs(mode)).toEqual(uiColorPairsFromTokens(resolveTokens(mode)));
    }
  });

  it('no pair, ratio or count is a literal in the module', () => {
    // R7's constraint, checked at the text rather than trusted. A six-digit
    // hex or a `4.5`/`6.65`-shaped number in `colorPair.tsx` is the frozen
    // table coming back; the floor itself lives in `style/color.ts`.
    const source = pairSource()
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/\/\/.*$/gm, '');
    expect(source).not.toMatch(/#[0-9a-fA-F]{6}\b/);
    expect(source).not.toMatch(/\b\d+\.\d\d\b/);
  });
});

// ── R8, R9: the grid ──────────────────────────────────────────────────

/** Sub-floor inputs: `--crit` under `--text`, which measures 2.54. */
const subFloor = (name: string): UiColorSwatchInput => ({
  name,
  background: '#ff5a6a',
  foreground: '#ece9f7',
});
const aboveFloor = (name: string): UiColorSwatchInput => ({
  name,
  background: '#ff5a6a',
  foreground: '#0a0712',
});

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

const grid = (): HTMLElement => screen.getByRole('radiogroup');
const options = (): HTMLElement[] => within(grid()).getAllByRole('radio');

describe('R9.1, R9.2, R9.3 — the grid names its pairs and hands back the measured one', () => {
  it('is one named radiogroup of radios, with exactly one in the tab order', () => {
    renderPicker();
    expect(grid()).toHaveAccessibleName();
    const all = options();
    expect(all.length).toBeGreaterThan(0);
    for (const option of all) expect(option).toHaveAttribute('aria-checked');
    expect(all.filter((option) => option.getAttribute('tabindex') === '0')).toHaveLength(1);
  });

  it('puts the measured ratio in each option’s accessible name', () => {
    // R9.2. The ratio is on screen and speakable, not only in the value
    // object — which is what "returns a pair with its measured ratio" means
    // to somebody who cannot read the value object.
    renderPicker({ swatches: [aboveFloor('Crit')] });
    expect(options()[0]).toHaveAccessibleName('Crit — 6.58:1');
  });

  it('renders the foreground as a glyph on the background, so the pair is visible', () => {
    renderPicker({ swatches: [aboveFloor('Crit')] });
    expect(within(options()[0]).getByText('Aa')).toBeInTheDocument();
  });

  it('emits background, foreground and ratio together (R9.3)', () => {
    const { onChange } = renderPicker({ swatches: [aboveFloor('Crit')] });
    fireEvent.click(options()[0]);
    expect(onChange).toHaveBeenCalledTimes(1);
    const emitted = onChange.mock.calls[0][0] as UiColorPair;
    expect(emitted.background).toBe('#ff5a6a');
    expect(emitted.foreground).toBe('#0a0712');
    expect(round2(emitted.ratio)).toBe(6.58);
  });

  it('arrow keys move within the group and Tab leaves it (R9.7)', () => {
    renderPicker();
    const before = options();
    expect(before.length).toBeGreaterThan(1);
    before[0].focus();
    fireEvent.keyDown(before[0], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(options()[1]);
    // Tab is the platform's; the group must not swallow it into a trap.
    const notStopped = fireEvent.keyDown(options()[1], { key: 'Tab' });
    expect(notStopped).toBe(true);
  });
});

describe('R8 — caller-supplied swatches, uncapped', () => {
  it('renders all 20 of 20 supplied inputs (R8.2)', () => {
    // `CARDS_AT_MOST` (12) is a layout rule for summaries of equal weight. A
    // dropped swatch is a colour that silently does not exist (D15).
    const twenty = Array.from({ length: 20 }, (_, index) => aboveFloor(`Swatch ${index + 1}`));
    renderPicker({ swatches: twenty });
    expect(options()).toHaveLength(20);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('accepts a finished UiColorPair as an input, beside the plain objects', () => {
    renderPicker({ swatches: [passing('Built'), aboveFloor('Plain')] });
    expect(options()).toHaveLength(2);
    expect(screen.getByRole('radio', { name: /^Built — /i })).toBeInTheDocument();
  });

  it('with no swatches at all, renders the computed default set for the active theme (R8.3)', () => {
    for (const mode of ['dark', 'light'] as const) {
      cleanup();
      renderPicker({ theme: mode });
      expect(options()).toHaveLength(defaultUiColorPairs(mode).length);
      expect(options()[0]).toHaveAccessibleName(
        new RegExp(`^${defaultUiColorPairs(mode)[0].name} — `),
      );
    }
  });

  it('takes the theme from the provider when no theme prop is given', () => {
    render(
      <ThemeProvider mode="light">
        <UiColorPicker onChange={vi.fn()} />
      </ThemeProvider>,
    );
    const names = options().map((option) => option.getAttribute('aria-label') ?? '');
    const light = defaultUiColorPairs('light');
    expect(names).toHaveLength(light.length);
    expect(names[0]).toContain(`${round2(light[0].ratio)}:1`);
  });
});

describe('R9.4, R9.5 — a refused swatch is counted and named, never silently dropped', () => {
  const eight: readonly UiColorSwatchInput[] = [
    aboveFloor('One'),
    aboveFloor('Two'),
    subFloor('Three'),
    aboveFloor('Four'),
    aboveFloor('Five'),
    subFloor('Six'),
    aboveFloor('Seven'),
    aboveFloor('Eight'),
  ];

  it('renders 6 of 8 and a row naming the 2 and the cause', () => {
    // THE CASE THAT CATCHES THE SILENT FAILURE. A `try` that swallows the
    // refusal without rendering the row passes R9.1-R9.3 unnoticed; this is
    // the only assertion that fails. A `console.warn` does not satisfy it
    // (plan §4's warn-and-drop is superseded): a warning in a console nobody
    // is reading is precisely what `ts_no_silent_failures_check.cjs` exists
    // for.
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    renderPicker({ swatches: eight });

    expect(options()).toHaveLength(6);
    expect(screen.getByRole('status')).toHaveTextContent(
      '2 of 8 swatches dropped: below the 4.5:1 contrast floor.',
    );
    // A warning is permitted in addition, but never instead — so the row
    // above must be there whether or not this was called.
    warn.mockRestore();
  });

  it('throws nothing out of the render, and never leaves an empty panel', () => {
    expect(() => renderPicker({ swatches: eight })).not.toThrow();
    expect(options().length).toBeGreaterThan(0);
  });

  it('names the alpha cause differently from the contrast cause', () => {
    renderPicker({
      swatches: [
        aboveFloor('Fine'),
        { name: 'Ghost', background: '#000000', foreground: 'rgba(255,255,255,0)' },
      ],
    });
    expect(options()).toHaveLength(1);
    const row = screen.getByRole('status');
    expect(row).toHaveTextContent('1 of 2 swatches dropped');
    expect(row.textContent ?? '').toMatch(/translucent|alpha/i);
    expect(row.textContent ?? '').not.toMatch(/contrast floor/i);
  });

  it('counts both causes when both are present', () => {
    renderPicker({
      swatches: [
        aboveFloor('Fine'),
        subFloor('Dim'),
        { name: 'Ghost', background: '#000000', foreground: 'rgba(255,255,255,0)' },
      ],
    });
    expect(options()).toHaveLength(1);
    expect(screen.getByRole('status')).toHaveTextContent('2 of 3 swatches dropped');
  });

  it('the row offers no dismiss and no retry, and that is the intended behaviour (R9.5)', () => {
    // Deliberately poorer than the error state. A sub-floor swatch is a
    // defect in the CALLER'S CODE, not a transient condition: dismissing it
    // would read as "all clear" over an illegible palette, and a retry would
    // re-run the same arithmetic on the same numbers. There is also no
    // recovery destination — there is nowhere to send a person, because the
    // fix is a code change. All three are accepted limits, recorded in the
    // design's UX answers, not findings for the review stage to re-raise.
    renderPicker({ swatches: eight });
    const row = screen.getByRole('status');
    expect(within(row).queryByRole('button')).toBeNull();
    expect(row.textContent ?? '').not.toMatch(/dismiss|retry|try again/i);
  });

  it('a refusal is absent from the grid, never rendered disabled', () => {
    // A disabled swatch with no visible reason is forbidden by
    // `policy/ux-definition-of-done.md`.
    renderPicker({ swatches: eight });
    expect(options().map((option) => option.getAttribute('aria-disabled'))).toEqual(
      Array.from({ length: 6 }, () => null),
    );
    expect(screen.queryByRole('radio', { name: /^Three —/ })).toBeNull();
  });

  it('honours minRatio when deciding what to refuse', () => {
    renderPicker({ swatches: [aboveFloor('Crit')], minRatio: 7 });
    expect(screen.queryByRole('radiogroup')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('1 of 1');
  });
});

describe('R9.6 — zero renderable pairs is a sentence, not a blank panel', () => {
  it('renders the empty copy and no grid', () => {
    renderPicker({ swatches: [subFloor('Only')] });
    expect(screen.queryByRole('radiogroup')).toBeNull();
    expect(screen.getByText('No pair here clears 4.5:1 in this theme.')).toBeInTheDocument();
  });

  it('an empty supplied list is empty too, and says so rather than falling back to the defaults', () => {
    // `swatches: []` is a caller saying "these, and there are none" — quietly
    // substituting the default set would hide a filter that matched nothing.
    renderPicker({ swatches: [] });
    expect(screen.queryByRole('radiogroup')).toBeNull();
    expect(screen.getByText('No pair here clears 4.5:1 in this theme.')).toBeInTheDocument();
  });
});

// ── R4.2, D16: what UiColorPicker is not ──────────────────────────────

describe('R4.2, D16 — the separation is structural, and nothing animates', () => {
  it('renders no area, no hue slider and no free hex entry', () => {
    // The whole point of criterion 4: a caller wanting a UI accent is given a
    // pair-constrained mode rather than a free colour, and there is no tab,
    // mode or conversion leading from here into the area.
    renderPicker();
    expect(screen.queryAllByRole('slider')).toEqual([]);
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(document.querySelector('.le-color-area-plane')).toBeNull();
  });

  it('does not import colorArea', () => {
    expect(pairSource()).not.toMatch(/from '\.\/colorArea'/);
  });

  it('sets no inline transition or animation on an option', () => {
    renderPicker({ swatches: [aboveFloor('Crit')] });
    expect(options()[0].getAttribute('style') ?? '').not.toMatch(/transition|animation/i);
  });
});
