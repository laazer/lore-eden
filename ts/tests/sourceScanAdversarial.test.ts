/**
 * The scanners six criteria are built on, attacked directly.
 *
 * AC2, AC3, AC4, AC8, AC10 and AC12 are all statements about the source tree,
 * and every one of them is read through `primitiveSourceFixture`. A criterion
 * is only as true as the scan behind it, and a scan has a failure mode no
 * assertion about the tree can show: **it reads less than it claims to.** A
 * stripper that blanks a real declaration, a `font-size` pattern that misses a
 * legal spelling, and a line-at-a-time scan of a construct that wraps are all
 * green on a tree that violates the criterion.
 *
 * So this file does not assert anything about `ts/src`. It feeds each scanner
 * text written to slip past it, and asserts it does not.
 *
 * Every case here is one keystroke from live. Eight declarations under `ts/src`
 * already write the `font:` shorthand; `.5px` is CSS a browser accepts; and the
 * four stylesheets holding the 43 burn-down literals are being edited by three
 * sibling tickets as this lands.
 */

import { describe, expect, it } from 'vitest';

import {
  ABSOLUTE_FONT_SIZE,
  FONT_SHORTHAND_SIZE,
  dialectOf,
  fontShorthandSizes,
  fontSizeLiterals,
  scanAcross,
  stripComments,
  stylesheets,
} from './primitiveSourceFixture';
import type { SourceFile } from './primitiveSourceFixture';

/** A `SourceFile` over text that is not on disk, read in the given dialect. */
function synthetic(rel: string, text: string): SourceFile {
  return { path: rel, rel, text, code: stripComments(text, dialectOf(rel)) };
}

/** The absolute `font-size` pattern, re-read through the public scan. */
function sizesIn(rel: string, text: string): Array<{ value: number; unit: string }> {
  const file = synthetic(rel, text);
  const found: Array<{ value: number; unit: string }> = [];
  for (const match of file.code.matchAll(ABSOLUTE_FONT_SIZE)) {
    found.push({ value: Number(match[1]), unit: match[2] });
  }
  return found;
}

describe('the comment stripper reads CSS as CSS (AC2, AC4, AC8, AC12)', () => {
  it('does not treat // as a comment in a stylesheet, because CSS has none', () => {
    // The payload is everything after the `//`. A stripper that blanks to end
    // of line deletes a real `font-size` and a real `var()` from the scan, and
    // AC8's "every reference resolves" and AC12's "nothing below 10px" both go
    // green for a line nobody read.
    const css = `.x { background: url(https://example.com/a.svg); font-size: 8px; color: var(--nope); }`;
    const code = stripComments(css, 'css');
    expect(code).toContain('font-size: 8px');
    expect(code).toContain('var(--nope)');
    expect(code).toHaveLength(css.length);
  });

  it('still strips a /* … */ comment in a stylesheet', () => {
    // The mirror. A stripper that stopped stripping would make the AC8 control
    // in `tokenOrigins.test.ts` the only thing standing between a docstring and
    // a false finding, and that control only watches one name.
    const code = stripComments('/* font-size: 4px; */\n.x { color: red; }', 'css');
    expect(code).not.toContain('4px');
    expect(code).toContain('color: red');
    expect(code.split('\n')).toHaveLength(2);
  });

  it('classifies a .css path as CSS and everything else as TS', () => {
    expect(dialectOf('ts/src/panes/paneChrome.css')).toBe('css');
    expect(dialectOf('ts/src/menus/SearchMenu.tsx')).toBe('ts');
    expect(dialectOf('ts/src/tokens/specs.ts')).toBe('ts');
  });
});

describe('the comment stripper reads strings as code (AC3, AC8)', () => {
  it('does not open a comment at a /* inside a string literal', () => {
    // The worst of the four: `'/*'` in a string blanks forward to the next
    // `*/`, which may be the next docstring hundreds of lines down — taking
    // every `var(--…)`, every `role="dialog"` and every exported symbol between
    // them out of the scan, with no error and no count to notice it by.
    const source = [
      `const glob = '/*.css';`,
      `export function Panel() { return <div role="dialog" style={{ color: 'var(--text)' }} />; }`,
      `/** a real docstring, which is where the swallow would have ended */`,
      `export function Second() { return null; }`,
    ].join('\n');
    const code = stripComments(source, 'ts');
    expect(code).toContain('role="dialog"');
    expect(code).toContain('var(--text)');
    expect(code).toMatch(/^export function Second/m);
    expect(code).not.toContain('a real docstring');
  });

  it('does not open a line comment at a // inside a string literal', () => {
    const source = `const base = 'https://example.com'; const size = 'var(--fs-body)';`;
    const code = stripComments(source, 'ts');
    expect(code).toContain('var(--fs-body)');
    expect(code).toHaveLength(source.length);
  });

  it('reads a quote inside a comment as prose, not as a string opener', () => {
    // The inverse confusion: an apostrophe in a docstring must not put the
    // scanner into a string state that swallows the code after it.
    const source = [`/* the panel's own gap */`, `export const Gap = 'var(--sp-2)';`].join('\n');
    const code = stripComments(source, 'ts');
    expect(code).toMatch(/^export const Gap/m);
    expect(code).toContain('var(--sp-2)');
  });

  it('does not let an apostrophe in CSS prose swallow the rest of the sheet', () => {
    // `menus.css` and `paneChrome.css` both write prose with apostrophes in
    // their headers, and AC2 is about to add ten more headers like them.
    const source = [`.a { font-size: 7px; } /* the pane's chrome */`, `.b { font-size: 6px; }`].join(
      '\n',
    );
    const file = synthetic('x.css', source);
    expect(file.code).toContain('font-size: 7px');
    expect(file.code).toContain('font-size: 6px');
  });
});

describe('an absolute font-size is found however it is spelled (AC4, AC12)', () => {
  it('finds a leading-dot length, which is below the floor and reads as nothing', () => {
    // `font-size: .5px` is CSS a browser renders. A pattern requiring a digit
    // before the dot reports zero literals for it, so it fails neither AC12's
    // floor nor AC4's ratchet.
    expect(sizesIn('x.css', '.a { font-size: .5px; }')).toEqual([{ value: 0.5, unit: 'px' }]);
  });

  it('finds an uppercase unit, which CSS treats as the same unit', () => {
    expect(sizesIn('x.css', '.a { font-size: 9.5PX; }')).toEqual([{ value: 9.5, unit: 'PX' }]);
  });

  it('finds a signed length', () => {
    expect(sizesIn('x.css', '.a { font-size: +9px; }')).toEqual([{ value: 9, unit: 'px' }]);
  });

  it('finds none of the forms that are not an absolute literal', () => {
    // The other half. A pattern loose enough to count `var()`, a percentage or
    // a relative unit makes AC4's measured count disagree with its recorded one
    // the first time anybody tokenises a declaration, which is the direction the
    // ratchet exists to allow.
    for (const value of ['var(--fs-micro)', '100%', '0.9rem', '1.1em', 'inherit', 'smaller']) {
      expect(sizesIn('x.css', `.a { font-size: ${value}; }`), value).toEqual([]);
    }
  });

  it('control: the hardened pattern still measures this tree the same way', () => {
    // Widening a pattern that feeds a ratchet is how a burn-down silently
    // rises. None of the three spellings above is live here, so the measured
    // count may only move for a reason somebody wrote down.
    //
    // It was 43 at c531dee51fd1 and it is 40, and the three that went are the
    // three AC12 names by line — paneChrome.css:101, :132 and :199, all 9.5px
    // mono, all now `font-size: var(--fs-micro)`. Those three literals were
    // simultaneously AC4's count and AC12's violations, so raising them to the
    // floor necessarily lowers the count; that is the direction the ratchet
    // allows. Both numbers are stated so this stays a control: a widened
    // pattern raises the figure, and only a conversion lowers it.
    expect(fontSizeLiterals().length).toBe(40);
    expect(fontSizeLiterals().filter((literal) => literal.value < 10)).toEqual([]);
  });
});

describe('the font: shorthand cannot smuggle a size past the floor (AC12)', () => {
  // `font: 9px/1.2 ui-monospace` declares a 9px font size, and a scan for
  // `font-size:` cannot see it. The shorthand is live idiom here — eight
  // declarations under `ts/src` write `font: inherit` — so the next author
  // reaching for it has a clean path below AC12's floor that also leaves AC4's
  // burn-down untouched.

  it('finds the size in a shorthand', () => {
    const found = fontShorthandSizes();
    const synthetic = [
      ...stripComments('.a { font: 9px/1.2 ui-monospace; }', 'css').matchAll(
        FONT_SHORTHAND_SIZE,
      ),
    ];
    expect(synthetic.map((m) => [Number(m[1]), m[2]])).toEqual([[9, 'px']]);
    // And the real tree, which uses the shorthand only for `inherit`.
    expect(found.map((hit) => `${hit.rel}:${hit.line}: ${hit.value}${hit.unit}`)).toEqual([]);
  });

  it('control: the tree writes the shorthand, so the scan is over real input', () => {
    // Without this the assertion above is green because nothing writes `font:`
    // at all, which is a different and much weaker fact.
    const shorthands = scanAcross(stylesheets(), /(?<![-\w])font:\s*[^;{}]+/g);
    expect(
      shorthands.length,
      'no `font:` shorthand under ts/src — re-check whether this scan still has a subject',
    ).toBeGreaterThanOrEqual(8);
  });

  it('declares no size below the floor through the shorthand either', () => {
    const below = fontShorthandSizes()
      .filter((hit) => hit.unit.toLowerCase() === 'px' && hit.value < 10)
      .map((hit) => `${hit.rel}:${hit.line}: font: … ${hit.value}${hit.unit}`);
    expect(below).toEqual([]);
  });
});

describe('a viewport query is found even when it wraps (AC10)', () => {
  // AC10's detector in `stylesheetContract.test.ts` filters line by line. A
  // long at-rule prelude wraps, and `@media` on one line with `(min-width:` on
  // the next matches no per-line pattern at all — the exact construct the
  // criterion forbids, invisible to the test that forbids it.

  const WRAPPED = [
    '.pane {',
    '  color: red;',
    '}',
    '@media screen and (orientation: landscape) and',
    '  (min-width: 720px) {',
    '  .pane { display: grid; }',
    '}',
  ].join('\n');

  /** The prelude is everything up to the `{`, so the scan has to be too. */
  const VIEWPORT_SIZE_QUERY_ACROSS_LINES =
    /@media[^{]*\(\s*(?:min-|max-)?(?:width|height|device-width|device-height|aspect-ratio)\s*[:<>=]/gi;

  it('a line-at-a-time scan misses a wrapped query, which is why this one is not', () => {
    const perLine = WRAPPED.split('\n').filter((line) =>
      /@media[^{]*\(\s*(?:min-|max-)?(?:width|height)\s*[:<>=]/i.test(line),
    );
    expect(perLine, 'a per-line scan saw a wrapped viewport query — re-check this case').toEqual(
      [],
    );
    const across = scanAcross([synthetic('x.css', WRAPPED)], VIEWPORT_SIZE_QUERY_ACROSS_LINES);
    expect(across).toHaveLength(1);
    expect(across[0].line).toBe(4);
  });

  it('finds no wrapped viewport query in this tree', () => {
    const offenders = scanAcross(stylesheets(), VIEWPORT_SIZE_QUERY_ACROSS_LINES).map(
      (hit) => `${hit.rel}:${hit.line}: ${hit.text}`,
    );
    expect(offenders).toEqual([]);
  });

  it('control: the across-lines scan reads the eight reduced-motion blocks', () => {
    // Over a scan that matched nothing, "no viewport query" is green for
    // nothing. These eight are the `@media` blocks the tree does have.
    const motion = scanAcross(stylesheets(), /@media[^{]*prefers-reduced-motion/gi);
    expect(motion.length).toBeGreaterThanOrEqual(8);
    // …and the detector must not call any of them a layout query.
    expect(
      scanAcross(stylesheets(), VIEWPORT_SIZE_QUERY_ACROSS_LINES).length,
      'the width detector fired on a reader-preference block',
    ).toBe(0);
  });

  it('control: scanAcross reports the line a match starts on, not the file’s first', () => {
    // Every failure message above is `rel:line`. A locator that always said 1
    // would send the reader to the licence header of the wrong file.
    const hits = scanAcross([synthetic('x.css', '\n\n\n.a { font-size: 4px; }')], /font-size/g);
    expect(hits).toEqual([{ rel: 'x.css', line: 4, text: 'font-size' }]);
  });
});
