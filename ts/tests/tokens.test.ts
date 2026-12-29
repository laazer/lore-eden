/**
 * The token table and the four views derived from it.
 *
 * The views used to be four hand-written lists that had to agree, and they did
 * not. Most of what is asserted here is that they agree by construction now.
 */

import { describe, expect, it } from 'vitest';

import {
  colors,
  cssName,
  cssProperties,
  cssVar,
  cssVars,
  lightCssProperties,
  lightTokenValues,
  motion,
  overlay,
  radius,
  shadows,
  sidebar,
  spacing,
  tokenSpecs,
  tokens,
  typography,
  vars,
} from '../src/tokens';
import type { TokenKey } from '../src/tokens';

const keys = Object.keys(tokenSpecs) as TokenKey[];

describe('the table', () => {
  it('carries every token exactly once', () => {
    // 58 at fd026c2; the Dialog shell's `--scrim-tint` and `--scrim-backdrop`
    // are the two that make it 60 (lor-what-new-67, R7's 7a).
    //
    // 81 with AC4's twenty-one (lor-extract-lore-56): eight status triad
    // members (`--<status>-soft` and `--<status>-border` for ok, info, warn and
    // crit), two role-named radii, the eight `--sidebar-*` members and three
    // elevation role names. The breakdown is pinned member by member in
    // `statusTriad.test.ts`; this is the count, so a twenty-second token
    // arriving unannounced fails here rather than passing quietly.
    expect(keys.length).toBe(81);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('gives every token a distinct CSS custom property', () => {
    const names = keys.map((key) => tokenSpecs[key].css);
    expect(new Set(names).size).toBe(names.length);
  });

  it('names every custom property in the `--kebab-case` form CSS expects', () => {
    for (const key of keys) {
      expect(tokenSpecs[key].css).toMatch(/^--[a-z0-9]+(-[a-z0-9]+)*$/);
    }
  });
});

describe('the three access modes', () => {
  it('gives raw values, keyed by token', () => {
    expect(tokens.accent).toBe('#34d77f');
    expect(tokens.sp4).toBe('16px');
    expect(tokens.fontUi).toContain('IBM Plex Sans');
  });

  it('gives var() references, keyed by token', () => {
    expect(cssVars.accent).toBe('var(--accent)');
    expect(cssVars.sp4).toBe('var(--sp-4)');
    expect(vars).toBe(cssVars);
  });

  it('gives a custom-property map for injection', () => {
    expect(cssProperties['--accent']).toBe('#34d77f');
    expect(cssProperties['--sp-4']).toBe('16px');
    expect(Object.keys(cssProperties).length).toBe(keys.length);
  });

  it('computes a reference for a token chosen at runtime', () => {
    expect(cssVar('accentBright')).toBe('var(--accent-bright)');
    expect(cssName('accentBright')).toBe('--accent-bright');
  });
});

describe('the views cannot disagree', () => {
  it('resolves cssVar() and the cssVars map to the same name for every token', () => {
    // The regression this whole shape exists to prevent. In the source these
    // were computed two different ways and differed for 9 of 54 tokens — every
    // spacing stop among them, plus the helper's own documented example.
    for (const key of keys) {
      expect(cssVar(key)).toBe(cssVars[key]);
    }
  });

  it('resolves every reference to a property the injected block defines', () => {
    // A var() naming an undefined property resolves to nothing and the
    // declaration is silently dropped, so this is the check that catches it.
    for (const key of keys) {
      expect(cssProperties).toHaveProperty(cssName(key));
    }
  });

  it('agrees between the raw values and the injected block', () => {
    for (const key of keys) {
      expect(cssProperties[cssName(key)]).toBe(tokens[key]);
    }
  });

  it('spells the documented example correctly', () => {
    // `cssVar('sp4')` was documented as "var(--sp-4)" and returned
    // "var(--sp4)".
    expect(cssVar('sp4')).toBe('var(--sp-4)');
  });
});

describe('light overrides', () => {
  it('lists only tokens that actually differ', () => {
    for (const [key, value] of Object.entries(lightTokenValues)) {
      expect(value).not.toBe(tokens[key as TokenKey]);
    }
  });

  it('overrides a subset, not everything', () => {
    const count = Object.keys(lightTokenValues).length;
    expect(count).toBeGreaterThan(0);
    expect(count).toBeLessThan(keys.length);
  });

  it('maps to the same custom properties as the dark block', () => {
    for (const name of Object.keys(lightCssProperties)) {
      expect(cssProperties).toHaveProperty(name);
    }
  });

  it('deepens the accent for legibility on white', () => {
    expect(tokens.accent).toBe('#34d77f');
    expect(lightTokenValues.accent).toBe('#149a59');
  });
});

describe('category views', () => {
  it('partition the table without loss', () => {
    const categorised = new Set([
      ...Object.keys(colors),
      ...Object.keys(typography),
      ...Object.keys(spacing),
      ...Object.keys(radius),
      ...Object.keys(shadows),
      ...Object.keys(motion),
      // A blur is not a colour, a spacing, a radius, a shadow, a typography
      // value or a motion value, which is what forces a seventh view rather
      // than a home in an existing one. The union must equal the whole table,
      // so a new group needs an edit in BOTH `categories.ts` and here.
      ...Object.keys(overlay),
      // The rail's own namespace (lor-extract-lore-56, AC4). An eighth view
      // for the same reason as the seventh: `--sidebar-width` is a width and
      // `--sidebar-bg` is a colour, so the eight members do not share a home in
      // any existing view, and a namespace split across four of them is not a
      // namespace. The triad members join `status`, the role-named radii join
      // `radius` and the three elevation names join `surfaces`.
      ...Object.keys(sidebar),
    ]);
    expect(categorised.size).toBe(keys.length);
  });

  it('include chrome2, which the extracted theme object had dropped', () => {
    expect(colors.chrome2).toBe(tokens.chrome2);
    expect(colors.chrome2).toBeDefined();
  });

  it('carry values, not references', () => {
    expect(colors.accent).toBe('#34d77f');
    expect(spacing.sp4).toBe('16px');
  });
});
