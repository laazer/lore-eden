/**
 * The token table's contracts, graded against the cheapest way to satisfy them.
 *
 * AC7, AC8, AC9 and AC11 all say "every entry …", and `tokens.test.ts`,
 * `tokenOrigins.test.ts` and `typeScale.test.ts` each assert that over the
 * entries they know about. The gap is the entry nobody knows about yet: AC9 is
 * driven from a six-row `STEPS` table written by hand, so **a seventh size
 * token holding an absolute literal satisfies every assertion in the suite** —
 * it is not in `STEPS`, so no shape check reads it, and "the six steps are
 * root-relative" stays true while the scale stops being one.
 *
 * The same shape appears three more times:
 *
 * - AC7's two `color-scheme` assertions read one block each, so a sheet that
 *   emitted *both* values in *both* blocks passes them both.
 * - AC11 requires `job` and `notFor` non-empty and not identical, which
 *   `job: 'a'` / `notFor: 'b'` satisfies while recording nothing.
 * - This ticket adds `--fs-root` to a table keyed by name, and a `css` name
 *   that collides with an existing one is dropped silently by
 *   `Object.fromEntries` — a token that is in `tokenSpecs`, absent from
 *   `cssProperties`, and therefore never emitted.
 *
 * So every assertion here is driven from the table itself rather than from a
 * list beside it. A token added tomorrow is graded tomorrow.
 */

import { describe, expect, it } from 'vitest';

import { LIGHT_ATTRIBUTE, tokenStyleSheet } from '../src/theme/ThemeProvider';
import { cssProperties, lightCssProperties, tokenSpecs } from '../src/tokens';
import type { TokenKey } from '../src/tokens';

type Entry = { css: string; value: string; origin?: string; job?: string; notFor?: string };

const keys = Object.keys(tokenSpecs) as TokenKey[];
const entry = (key: TokenKey): Entry => tokenSpecs[key] as unknown as Entry;

/** Every token whose CSS name is a step on the type scale. Read, not listed. */
function sizeTokens(): TokenKey[] {
  return keys.filter((key) => /^--fs-/.test(entry(key).css));
}

/** The six steps AC9 names, plus the root it hangs off. Seven names, no more. */
const SCALE_NAMES = [
  '--fs-root',
  '--fs-display',
  '--fs-h1',
  '--fs-h2',
  '--fs-body',
  '--fs-label',
  '--fs-micro',
];

/** `max(<floor>px, calc(var(--fs-root) …))` — AC9's shape for a step. */
const STEP_SHAPE = /^max\(\s*\d+(?:\.\d+)?px\s*,\s*calc\(\s*var\(\s*--fs-root\s*\)/;
/** `var(--host-font-size, <px>)` — AC9's shape for the root. */
const ROOT_SHAPE = /^var\(\s*--host-font-size\s*,\s*\d+(?:\.\d+)?px\s*\)$/;

describe('the table cannot hold a size the scale does not govern (AC9)', () => {
  it('control: the table holds size tokens to grade', () => {
    expect(sizeTokens().length).toBeGreaterThanOrEqual(6);
  });

  it('names no --fs- token outside the root and the six steps', () => {
    // A seventh step is the quiet way to reintroduce an absolute size: it is
    // not in `typeScale.test.ts`'s `STEPS`, so nothing reads its value, and
    // "all six steps rise with the root" is still true of the six.
    const unexpected = sizeTokens()
      .map((key) => entry(key).css)
      .filter((css) => !SCALE_NAMES.includes(css));
    expect(
      unexpected,
      'a --fs- token that is neither the root nor one of AC9’s six steps: either it is a ' +
        'step and must be root-relative, or it is a size the scale does not govern',
    ).toEqual([]);
  });

  it('leaves no --fs- token holding a bare absolute literal', () => {
    // The assertion `typeScale.test.ts` cannot make, because it iterates a list
    // rather than the table. Driven from the table, this catches the step that
    // was renamed as well as the one that was added.
    const absolute = sizeTokens()
      .filter((key) => {
        const value = entry(key).value.trim();
        return entry(key).css === '--fs-root'
          ? !ROOT_SHAPE.test(value)
          : !STEP_SHAPE.test(value);
      })
      .map((key) => `${entry(key).css}: ${entry(key).value}`);
    expect(absolute).toEqual([]);
  });

  it('declares every scale name the criterion lists', () => {
    // The mirror: a step deleted rather than converted also makes "no bare
    // literal" true.
    const present = sizeTokens().map((key) => entry(key).css);
    for (const name of SCALE_NAMES) {
      expect(present, `${name} is not in the token table`).toContain(name);
    }
  });
});

describe('a token that is in the table is a token that is emitted (AC8, AC9)', () => {
  it('emits one CSS property per entry, so no name collides', () => {
    // `cssProperties` is `Object.fromEntries` over the table, keyed by `css`.
    // Two entries with the same name leave one of them silently unemitted — in
    // `tokenSpecs` with an origin and a job, absent from the rendered sheet, and
    // every `var()` reading it resolving to nothing. This ticket adds a token to
    // this table, which is when that happens.
    const names = keys.map((key) => entry(key).css);
    const duplicated = names.filter((name, index) => names.indexOf(name) !== index);
    expect([...new Set(duplicated)]).toEqual([]);
    expect(Object.keys(cssProperties)).toHaveLength(keys.length);
  });

  it('gives every entry a non-empty value', () => {
    const empty = keys.filter((key) => !entry(key).value.trim()).map((key) => entry(key).css);
    expect(empty).toEqual([]);
  });

  it('names every property --something, never a bare word', () => {
    const malformed = keys
      .filter((key) => !/^--[a-z][a-z0-9-]*$/.test(entry(key).css))
      .map((key) => `${key}: ${entry(key).css}`);
    expect(malformed).toEqual([]);
  });

  it('emits every entry into the sheet the provider injects', () => {
    // The end of the chain. A property in `cssProperties` that the sheet does
    // not carry resolves to nothing at runtime, and no assertion over the table
    // would notice.
    const sheet = tokenStyleSheet();
    const missing = Object.keys(cssProperties).filter(
      (name) => !new RegExp(`${name}\\s*:`).test(sheet),
    );
    expect(missing).toEqual([]);
  });
});

describe('color-scheme is declared once per block, with the right value (AC7)', () => {
  /** Every `color-scheme: …` in the sheet, with the selector it sits under. */
  function declarations(): Array<{ selector: string; value: string }> {
    const sheet = tokenStyleSheet();
    const found: Array<{ selector: string; value: string }> = [];
    let selector = '<before any block>';
    for (const line of sheet.split('\n')) {
      const open = /^([^{\s][^{]*)\{\s*$/.exec(line);
      if (open) selector = open[1].trim();
      const declaration = /color-scheme:\s*([^;]+);/.exec(line);
      if (declaration) found.push({ selector, value: declaration[1].trim() });
    }
    return found;
  }

  it('declares it exactly twice, once under each selector', () => {
    // The two assertions in `colorScheme.test.ts` read one block each and ask
    // only whether the value appears in it. A sheet emitting `dark` and `light`
    // in BOTH blocks satisfies both of them, and renders a light scrollbar on a
    // dark board — the exact failure AC7 was written against.
    expect(declarations()).toEqual([
      { selector: ':root', value: 'dark' },
      { selector: `:root[${LIGHT_ATTRIBUTE}="light"]`, value: 'light' },
    ]);
  });

  it('declares it nowhere outside those two blocks', () => {
    // A third declaration — in a media block, or before any selector — is a
    // second mechanism, which is what AC7's comment requirement exists to stop a
    // reader concluding.
    const strays = declarations().filter(
      (row) => row.selector !== ':root' && row.selector !== `:root[${LIGHT_ATTRIBUTE}="light"]`,
    );
    expect(strays).toEqual([]);
  });

  it('control: the sheet is parsed into blocks, not read as one string', () => {
    // Without this the two assertions above could both be green over an empty
    // list, which is what a selector regex that matched nothing would produce.
    expect(declarations().length).toBeGreaterThan(0);
  });
});

describe('the light block overrides and never introduces (AC7)', () => {
  it('emits no light value identical to the dark one it overrides', () => {
    // A light override equal to the dark value is a row that does nothing and
    // reads as a theme decision. `overrides only tokens the dark table already
    // declares` is green for every one of them.
    const pointless = Object.entries(lightCssProperties)
      .filter(([name, value]) => cssProperties[name] === value)
      .map(([name, value]) => `${name}: ${value}`);
    expect(pointless).toEqual([]);
  });

  it('control: the light block overrides something', () => {
    expect(Object.keys(lightCssProperties).length).toBeGreaterThanOrEqual(10);
  });
});

describe('job and notFor record something a reader can use (AC11)', () => {
  // AC11's last sentence keeps whether a sentence is TRUE out of the suite, and
  // that is right. Whether a field is a *sentence at all* is not a judgement:
  // `job: 'a'` satisfies non-empty, and `notFor: 'b'` satisfies not-identical,
  // and between them they record nothing. The floor here is the same one AC2's
  // header check uses — word count, no grading.

  const words = (text: string): number => text.trim().split(/\s+/).filter(Boolean).length;
  /** Case and punctuation removed, so "Body text." and "body text" are one answer. */
  const normalise = (text: string): string =>
    text.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

  it('control: the table has entries to grade', () => {
    expect(keys.length).toBeGreaterThanOrEqual(50);
  });

  it('writes a job of at least three words', () => {
    const thin = keys
      .filter((key) => words(entry(key).job ?? '') < 3)
      .map((key) => `${entry(key).css}: "${entry(key).job ?? ''}"`);
    expect(thin).toEqual([]);
  });

  it('writes a notFor of at least three words', () => {
    const thin = keys
      .filter((key) => words(entry(key).notFor ?? '') < 3)
      .map((key) => `${entry(key).css}: "${entry(key).notFor ?? ''}"`);
    expect(thin).toEqual([]);
  });

  it('does not let notFor restate the job with different punctuation', () => {
    // `tokenOrigins.test.ts` compares the two trimmed strings exactly, so
    // `job: 'Body text'` / `notFor: 'body text.'` passes it. Two spellings of
    // one sentence is still one sentence.
    const restated = keys
      .filter((key) => normalise(entry(key).job ?? '') === normalise(entry(key).notFor ?? ''))
      .map((key) => entry(key).css);
    expect(restated).toEqual([]);
  });

  it('does not let one sentence be pasted across every entry', () => {
    // The other cheap satisfaction: fill both fields on 57 tokens with the same
    // two strings. Every per-entry assertion passes and the table records one
    // fact. A handful of genuine repeats is normal, so the bar is that the
    // commonest sentence is not most of the table.
    const counts = new Map<string, number>();
    for (const key of keys) {
      const text = normalise(entry(key).job ?? '');
      counts.set(text, (counts.get(text) ?? 0) + 1);
    }
    const commonest = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    expect(
      commonest[1],
      `"${commonest[0]}" is the job of ${commonest[1]} of ${keys.length} tokens`,
    ).toBeLessThan(Math.ceil(keys.length / 2));
  });
});
