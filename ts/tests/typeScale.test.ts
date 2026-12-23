/**
 * AC9 — the six type steps become root-relative, and render byte-identically.
 *
 * ## The no-op is the whole point
 *
 * Each step floors at the value it holds today, so at the default root `max()`
 * selects the floor and the hostless render does not move by a pixel. A spec
 * that wrote the offsets without the floors would ship a silent restyle of every
 * surface in the kit, and **nothing in `ts/tests` asserts a rendered font size**
 * — there is no test that would have gone red. That is why this file compares
 * the resolved value against the exact strings `specs.ts:88-93` held at
 * c531dee51fd1, restated here as data rather than read back off the file being
 * changed.
 *
 * ## Why the arithmetic is done here and not by a browser
 *
 * `ts/` runs vitest under jsdom, which has no layout engine and does not
 * compute `max()` or `calc()`: `getComputedStyle(el).fontSize` hands back the
 * declaration verbatim. Resolving the step therefore means parsing the string
 * this suite requires and evaluating it, which is exactly what
 * {@link resolveStep} does. The parse is strict — a value that is not the
 * `max(<floor>, calc(var(--fs-root) <offset>))` shape fails rather than
 * resolving to something plausible — so the test cannot pass by mis-reading a
 * value it did not understand.
 *
 * The default root is 13.5px, not the 13px `AlysisCode` uses and not the 11-24
 * range the ticket description quotes. 13.5 is today's `--fs-body`, and it is
 * the only root under which the switch is a no-op.
 */

import { describe, expect, it } from 'vitest';

import { cssProperties, tokenSpecs } from '../src/tokens';
import type { TokenKey } from '../src/tokens';
import { moduleFiles, stylesheets } from './primitiveSourceFixture';

type Entry = { css: string; value: string; origin?: string };
const entry = (key: TokenKey): Entry => tokenSpecs[key] as unknown as Entry;

/** The root step every other step is computed from. */
const ROOT_KEY = 'fsRoot' as TokenKey;
const ROOT_CSS = '--fs-root';
const HOST_PROPERTY = '--host-font-size';
const DEFAULT_ROOT_PX = 13.5;

/**
 * The six steps: the token key, the offset from the root, and the floor.
 *
 * Floor and offset are both stated because they are both load-bearing and they
 * disagree deliberately at the bottom of the scale: `--fs-micro`'s floor of 10
 * is AC12's functional floor, and its offset of -3.5 is what makes it 10 at the
 * default root. Either one alone describes a different scale.
 */
const STEPS: ReadonlyArray<{ key: TokenKey; css: string; offset: number; floor: number }> = [
  { key: 'fsDisplay' as TokenKey, css: '--fs-display', offset: 20.5, floor: 34 },
  { key: 'fsH1' as TokenKey, css: '--fs-h1', offset: 8.5, floor: 22 },
  { key: 'fsH2' as TokenKey, css: '--fs-h2', offset: 2.5, floor: 16 },
  { key: 'fsBody' as TokenKey, css: '--fs-body', offset: 0, floor: 13.5 },
  { key: 'fsLabel' as TokenKey, css: '--fs-label', offset: -2, floor: 11.5 },
  { key: 'fsMicro' as TokenKey, css: '--fs-micro', offset: -3.5, floor: 10 },
];

/**
 * What `specs.ts:88-93` held at c531dee51fd1, as written.
 *
 * Strings, not numbers: AC9 says the resolved value is "the exact string the
 * absolute token held", and `13.5px` and `13.50px` are the same number and
 * different strings.
 */
const AT_C531DEE: Record<string, string> = {
  '--fs-display': '34px',
  '--fs-h1': '22px',
  '--fs-h2': '16px',
  '--fs-body': '13.5px',
  '--fs-label': '11.5px',
  '--fs-micro': '10px',
};

/** `max(<floor>px, calc(var(--fs-root) <+|-> <offset>px))`, and nothing else. */
const STEP_SHAPE =
  /^max\(\s*(\d+(?:\.\d+)?)px\s*,\s*calc\(\s*var\(\s*--fs-root\s*\)\s*(?:([+-])\s*(\d+(?:\.\d+)?)px\s*)?\)\s*\)$/;

export interface ParsedStep {
  floor: number;
  offset: number;
}

/**
 * The declaration, read as the two numbers it encodes.
 *
 * Throws rather than returning null: a step this suite cannot parse is a step
 * whose rendered size nobody has checked, and a soft failure here reads as a
 * passing no-op assertion.
 */
export function parseStep(value: string): ParsedStep {
  const match = STEP_SHAPE.exec(value.trim());
  if (!match) {
    throw new Error(
      `"${value}" is not max(<floor>px, calc(var(--fs-root) <offset>px)). AC9 requires that ` +
        'exact shape: the floor is what makes the switch a no-op at the default root, and ' +
        'a value without one is a silent restyle of every surface.',
    );
  }
  const floor = Number(match[1]);
  const offset = match[2] === undefined ? 0 : Number(match[3]) * (match[2] === '-' ? -1 : 1);
  return { floor, offset };
}

/** The px the browser would resolve this step to, at a given root. */
export function resolveStep(value: string, rootPx: number): number {
  const { floor, offset } = parseStep(value);
  return Math.max(floor, rootPx + offset);
}

/** `13.5px` from `var(--host-font-size, 13.5px)`. */
function rootFallbackPx(): number {
  const match = /^var\(\s*--host-font-size\s*,\s*(\d+(?:\.\d+)?)px\s*\)$/.exec(
    entry(ROOT_KEY).value.trim(),
  );
  if (!match) {
    throw new Error(
      `--fs-root is "${entry(ROOT_KEY).value}", not var(--host-font-size, <px>). It is the one ` +
        'token a consumer is meant to override, and the fallback is what renders when they do not.',
    );
  }
  return Number(match[1]);
}

/** A px value as CSS would print it — `34px`, `13.5px`, never `13.50px`. */
function px(value: number): string {
  return `${Number(value.toFixed(4))}px`;
}

describe('the scale hangs off one root (AC9)', () => {
  it('declares --fs-root as a derived token over --host-font-size', () => {
    expect(
      Object.keys(cssProperties),
      'the token table defines no --fs-root; the scale has no root to hang off',
    ).toContain(ROOT_CSS);
    expect(entry(ROOT_KEY).css).toBe(ROOT_CSS);
    expect(entry(ROOT_KEY).origin).toBe('derived');
  });

  it('defaults the root to 13.5px — today’s --fs-body, which is what makes the switch a no-op', () => {
    expect(rootFallbackPx()).toBe(DEFAULT_ROOT_PX);
  });

  it('control: all six steps are in the token table', () => {
    // Every loop below is over STEPS. A renamed token would make them all pass
    // by iterating over entries that no longer exist.
    for (const step of STEPS) {
      expect(Object.keys(cssProperties), `${step.css} is gone`).toContain(step.css);
      expect(entry(step.key).css).toBe(step.css);
    }
  });

  it('writes each step as max(<floor>, calc(var(--fs-root) <offset>))', () => {
    for (const step of STEPS) {
      const parsed = parseStep(entry(step.key).value);
      expect(parsed, `${step.css}: ${entry(step.key).value}`).toEqual({
        floor: step.floor,
        offset: step.offset,
      });
    }
  });
});

describe('with no --host-font-size set, nothing moves (AC9)', () => {
  it('resolves every step to the exact string it held at c531dee51fd1', () => {
    const resolved = Object.fromEntries(
      STEPS.map((step) => [step.css, px(resolveStep(entry(step.key).value, rootFallbackPx()))]),
    );
    expect(resolved).toEqual(AT_C531DEE);
  });

  it('control: the comparison would notice a step that moved', () => {
    // The assertion above is the one the whole criterion rests on, and it is an
    // equality against a literal table. This proves the comparison discriminates
    // rather than passing on anything: a floor one pixel lower resolves lower.
    expect(px(resolveStep('max(33px, calc(var(--fs-root) + 20.5px))', DEFAULT_ROOT_PX))).toBe('34px');
    expect(px(resolveStep('max(34px, calc(var(--fs-root) + 19.5px))', DEFAULT_ROOT_PX))).toBe('34px');
    // …but drop both and it does move, which is the restyle AC9 forbids.
    expect(px(resolveStep('max(33px, calc(var(--fs-root) + 19.5px))', DEFAULT_ROOT_PX))).toBe('33px');
  });
});

describe('raising the root raises the scale; lowering it changes nothing (AC9)', () => {
  it('raises all six steps at --host-font-size: 16px', () => {
    const risen = STEPS.map((step) => ({
      css: step.css,
      before: resolveStep(entry(step.key).value, DEFAULT_ROOT_PX),
      after: resolveStep(entry(step.key).value, 16),
    }));
    const stuck = risen.filter((row) => row.after <= row.before).map((row) => row.css);
    expect(stuck, 'these steps did not rise with the root, so the scale is not root-relative')
      .toEqual([]);
    expect(risen.map((row) => px(row.after))).toEqual([
      '36.5px',
      '24.5px',
      '18.5px',
      '16px',
      '14px',
      '12.5px',
    ]);
  });

  it('changes nothing at a root below the default, because the floors hold', () => {
    // Asymmetry by design: a host that wants smaller text does not get to take
    // the kit below the sizes it was drawn at, and AC12's 10px floor is the
    // bottom of that.
    for (const root of [13.5, 12, 10, 8, 1]) {
      const resolved = Object.fromEntries(
        STEPS.map((step) => [step.css, px(resolveStep(entry(step.key).value, root))]),
      );
      expect(resolved, `root ${root}px moved the scale`).toEqual(AT_C531DEE);
    }
  });

  it('never resolves below AC12’s 10px floor at any root', () => {
    for (const root of [0, 1, 8, 13.5, 16, 24, 64]) {
      for (const step of STEPS) {
        expect(resolveStep(entry(step.key).value, root)).toBeGreaterThanOrEqual(10);
      }
    }
  });
});

describe('the kit sets no host property of its own (AC9, out of scope)', () => {
  it('declares --host-font-size nowhere under ts/src', () => {
    // Out of scope entry 5: raising the root would scale the 48 tokenised
    // declarations and freeze the 43 literals inside the same component, so a
    // pane header would grow while its controls did not. Nothing in the kit —
    // and nothing in loregarden — sets it until the burn-down reaches zero.
    const setters = [...stylesheets(), ...moduleFiles()]
      .flatMap((file) =>
        file.code
          .split('\n')
          .map((text, index) => ({ rel: file.rel, line: index + 1, text }))
          .filter((row) => new RegExp(`${HOST_PROPERTY}\\s*:`).test(row.text)),
      )
      // The token's own `var(--host-font-size, 13.5px)` is a *read*, not a set.
      .filter((row) => !/var\(/.test(row.text))
      .map((row) => `${row.rel}:${row.line}: ${row.text.trim()}`);
    expect(setters).toEqual([]);
  });
});
