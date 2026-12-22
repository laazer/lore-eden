/**
 * AC7 — the second theme and the native widget chrome both key on our own
 * `data-theme`, never on the OS.
 *
 * The reference writes `color-scheme: light dark` and this kit deliberately
 * does not. `light dark` hands native scrollbars, form controls and the canvas
 * default to `prefers-color-scheme`, which this repository bans and which can
 * disagree with the mode we are actually rendering: an operator on a light OS
 * reading a dark board would get a light scrollbar down the side of it. A kit
 * with a host app can afford to delegate that; a hostless kit cannot. So the
 * declaration is split across the two blocks `tokenStyleSheet()` already emits,
 * and it follows `data-theme` like everything else.
 *
 * The thing `color-scheme` does NOT do is theme anything we style ourselves —
 * that is settled externally (MDN: authors wanting to respond to the OS must use
 * `prefers-color-scheme`), and it is why the comment AC7 requires has to say so.
 * Without it the next reader sees a one-line "dark mode" declaration beside a
 * 57-entry token table and reasonably concludes one of them is redundant.
 */

import { describe, expect, it } from 'vitest';

import { LIGHT_ATTRIBUTE, tokenStyleSheet } from '../src/theme/ThemeProvider';
import { cssProperties, lightCssProperties, lightTokenValues, tokenSpecs } from '../src/tokens';
import type { TokenKey } from '../src/tokens';
import { allSourceFiles } from './primitiveSourceFixture';

/** The two selectors the sheet is built from, spelled as the provider spells them. */
const DARK_SELECTOR = ':root';
const LIGHT_SELECTOR = `:root[${LIGHT_ATTRIBUTE}="light"]`;

/** One block of the emitted sheet, by selector. */
function block(selector: string): string {
  const sheet = tokenStyleSheet();
  // Anchored at a line start so `:root` does not also match
  // `:root[data-theme="light"]`, which contains it.
  const pattern = new RegExp(
    `^${selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\s*\\{([\\s\\S]*?)\\n\\}`,
    'm',
  );
  const match = pattern.exec(sheet);
  if (!match) {
    throw new Error(
      `tokenStyleSheet() emits no \`${selector} { … }\` block. It emitted:\n${sheet.slice(0, 400)}`,
    );
  }
  return match[1];
}

describe('the emitted sheet still has the two blocks AC7 keys on', () => {
  it('control: tokenStyleSheet() emits both blocks with declarations in them', () => {
    // Every assertion below reads one of these two blocks. If the sheet's shape
    // changed, they would each fail with a regex message rather than with the
    // sentence that explains what went missing.
    expect(block(DARK_SELECTOR).split('\n').filter(Boolean).length).toBeGreaterThanOrEqual(50);
    expect(block(LIGHT_SELECTOR).split('\n').filter(Boolean).length).toBeGreaterThanOrEqual(10);
  });
});

describe('native widget chrome follows data-theme (AC7)', () => {
  it('emits color-scheme: dark in the :root block', () => {
    expect(block(DARK_SELECTOR)).toMatch(/color-scheme:\s*dark\s*;/);
  });

  it('emits color-scheme: light in the :root[data-theme="light"] block', () => {
    expect(block(LIGHT_SELECTOR)).toMatch(/color-scheme:\s*light\s*;/);
  });

  it('never writes `light dark`, which would hand the chrome back to the OS', () => {
    // The reference's spelling, refused on purpose. This is the assertion that
    // makes the two above mean something: `color-scheme: light dark` satisfies
    // a loose "mentions color-scheme" check and is the exact thing AC7 forbids.
    expect(tokenStyleSheet()).not.toMatch(/color-scheme:\s*light\s+dark/);
  });

  it('says in a comment that it governs chrome only, not our tokens', () => {
    const sheet = tokenStyleSheet();
    const comments = [...sheet.matchAll(/\/\*([\s\S]*?)\*\//g)].map((m) => m[1]).join(' ');
    expect(
      comments,
      'tokenStyleSheet() emits no comment; AC7 requires one saying color-scheme governs ' +
        'scrollbars, form controls and the canvas default only',
    ).toBeTruthy();
    // The three things it does govern, named. Not a prose grade — the point is
    // that the next reader can tell this is not a second theming mechanism.
    expect(comments).toMatch(/scrollbar/i);
    expect(comments).toMatch(/form control/i);
    expect(comments).toMatch(/canvas/i);
  });
});

describe('prefers-color-scheme appears nowhere in ts/ (AC7)', () => {
  it('control: the scan reads the whole ts/src tree', () => {
    expect(allSourceFiles().length).toBeGreaterThanOrEqual(100);
  });

  it('finds no prefers-color-scheme in any file under ts/src', () => {
    const offenders = allSourceFiles()
      .flatMap((file) =>
        file.text
          .split('\n')
          .map((text, index) => ({ rel: file.rel, line: index + 1, text }))
          .filter((row) => /prefers-color-scheme/.test(row.text)),
      )
      .map((row) => `${row.rel}:${row.line}`);
    expect(offenders).toEqual([]);
  });

  it('finds none in the sheet the provider injects either', () => {
    // The scan above reads source. This reads the generated output, which is
    // where a `@media (prefers-color-scheme: dark)` block would be added if
    // somebody decided the token table should follow the OS after all.
    expect(tokenStyleSheet()).not.toMatch(/prefers-color-scheme/);
  });
});

describe('the light set stays a Partial of the dark table (AC7)', () => {
  it('control: there are light overrides to check', () => {
    expect(Object.keys(lightTokenValues).length).toBeGreaterThanOrEqual(10);
  });

  it('overrides only tokens the dark table already declares', () => {
    // "No colour is declared only inside a theme block": a key present in light
    // and absent from dark would render in light mode and resolve to nothing in
    // dark, which is half a component changing — the exact failure
    // `ThemeProvider`'s docstring describes.
    const dark = new Set(Object.keys(tokenSpecs) as TokenKey[]);
    const orphans = (Object.keys(lightTokenValues) as TokenKey[]).filter((key) => !dark.has(key));
    expect(orphans).toEqual([]);
  });

  it('emits no custom property in the light block that the dark block does not define', () => {
    // The same property one level down, on the emitted CSS rather than on the
    // table — the two can disagree through `lightCssProperties`.
    const dark = new Set(Object.keys(cssProperties));
    const orphans = Object.keys(lightCssProperties).filter((name) => !dark.has(name));
    expect(orphans).toEqual([]);
  });

  it('leaves color-scheme out of the token table, since it is not a token', () => {
    // It is a declaration the sheet emits, not a value anything reads with
    // `var()`. A `--color-scheme` token would make it overridable per-component,
    // which is not a thing a reader could then reason about.
    expect(Object.keys(cssProperties)).not.toContain('--color-scheme');
  });
});
