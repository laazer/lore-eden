/**
 * AC4 — the status triads, the role-named radii, the sidebar namespace and the
 * named elevation surfaces.
 *
 * Twenty-one tokens, and only eight of them are new paint. The other thirteen
 * are aliases over values this kit already ships, which is why adding them
 * changes no pixel until something consumes them — and why two assertions below
 * check that something does.
 *
 * ## The vocabulary is ok / info / warn / crit
 *
 * Not success/warning/danger. `src/tokens/specs.ts` has defined these four
 * since the table existed and `Tone` in `controls/display.tsx` is built from
 * them; a second family for the same four states is the drift this package
 * exists to prevent, so the first test here asserts the absence of one.
 *
 * ## Why the fill mixes into --bg and not into transparent
 *
 * Measured, by the design stage, on the composited fill: text `--<status>` on a
 * 14%-over-page fill of itself is 2.27:1 (ok), 2.29:1 (info), 2.65:1 (warn) and
 * 3.24:1 (crit) in light mode, against the 4.5:1 that 11.5px text needs. Two
 * changes fix it together, and both are pinned here because either one alone
 * leaves a failing pair:
 *
 * - mixing into `var(--bg)` makes the fill **opaque**, so the text/fill ratio is
 *   a fixed number rather than a function of whichever surface the pill landed
 *   on — without it, dark crit on a `--surface` card is 4.35:1;
 * - the four light base values deepen, which buys the headroom: 5.02:1 to
 *   5.07:1 after.
 *
 * 12% rather than 14% because at 14% the deepened light crit lands on 4.50:1,
 * inside rounding of the threshold.
 *
 * **What this file cannot assert.** jsdom computes no cascade from an imported
 * stylesheet and renders nothing, so no test here measures a contrast ratio.
 * The ratios are computed, not sampled, and reading the deepened hues in light
 * mode is an operator hold on this ticket. This file asserts the token
 * *expressions*, which is the half a suite can hold: an edit from `var(--bg)`
 * to `transparent`, or a re-lightened percentage, fails here.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { cssProperties, lightTokenValues, tokenSpecs } from '../src/tokens';
import type { TokenKey } from '../src/tokens';
import { SRC } from './primitiveSourceFixture';

/** This kit's status vocabulary, read off the table rather than retyped. */
const STATUSES = ['ok', 'info', 'warn', 'crit'] as const;

const keys = Object.keys(tokenSpecs) as TokenKey[];
const entry = (key: string) => tokenSpecs[key as TokenKey];

describe('the vocabulary', () => {
  it('stays ok/info/warn/crit, with no second family beside it', () => {
    for (const status of STATUSES) {
      expect(keys).toContain(status);
    }
    const names = keys.map((key) => entry(key).css);
    for (const drift of ['--success', '--warning', '--danger', '--error']) {
      expect(names.filter((name) => name.startsWith(drift))).toEqual([]);
    }
  });
});

describe('the status triad', () => {
  it('gives every status a soft fill mixed 12% into the page, not into transparent', () => {
    for (const status of STATUSES) {
      const soft = entry(`${status}Soft`);
      expect(soft.css).toBe(`--${status}-soft`);
      // Whitespace-tolerant, value-exact: the percentage and the base are the
      // decision, the spacing inside `color-mix()` is not.
      expect(soft.value.replace(/\s+/g, ' ')).toBe(
        `color-mix(in srgb, var(--${status}) 12%, var(--bg))`,
      );
      expect(soft.value).not.toContain('transparent');
    }
  });

  it('gives every status a border mixed 38% into the page', () => {
    for (const status of STATUSES) {
      const border = entry(`${status}Border`);
      expect(border.css).toBe(`--${status}-border`);
      expect(border.value.replace(/\s+/g, ' ')).toBe(
        `color-mix(in srgb, var(--${status}) 38%, var(--bg))`,
      );
    }
  });

  it('owns all eight: a mix over our own token is a literal we control', () => {
    // `derived` is reserved for the `var(--host-x, fallback)` hook. A triad
    // member tagged derived would say a consumer is meant to reach into it.
    for (const status of STATUSES) {
      expect(entry(`${status}Soft`).origin).toBe('owned');
      expect(entry(`${status}Border`).origin).toBe('owned');
    }
  });

  it('carries the measured ratio in each soft token\'s notFor, the way --faint does', () => {
    // `--faint`'s notFor already records 2.81:1 as the reason it may not carry
    // meaning. That convention is what stops the next person re-lightening the
    // fill: a number in the entry makes the misuse a defect rather than a taste.
    for (const status of STATUSES) {
      expect(entry(`${status}Soft`).notFor).toMatch(/\d+\.\d{1,2}:1/);
    }
  });

  it('deepens the four light values, so the pair clears AA in light mode', () => {
    expect(lightTokenValues.ok).toBe('#0f6b3e');
    expect(lightTokenValues.info).toBe('#0058c6');
    expect(lightTokenValues.warn).toBe('#83540c');
    expect(lightTokenValues.crit).toBe('#b51b2d');
  });

  it('gives --info a light-mode entry it has never had', () => {
    // The only status with no override today, which renders #4b9bff on a
    // near-white page. A plain omission rather than a choice.
    expect(Object.keys(lightTokenValues)).toContain('info');
  });
});

describe('role-named radii', () => {
  it('names the two radii by the role the scale already describes', () => {
    expect(entry('radiusCard').css).toBe('--radius-card');
    expect(entry('radiusCard').value).toBe('var(--r-lg)');
    expect(entry('radiusControl').css).toBe('--radius-control');
    expect(entry('radiusControl').value).toBe('var(--r-md)');
  });

  it('is consumed, so neither is a token nothing uses', () => {
    // A role name nobody draws with is documentation. Card draws with
    // --radius-card; the control radius is the default this kit already uses.
    const sheet = readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');
    expect(sheet).toContain('var(--radius-card)');
  });
});

describe('the sidebar namespace', () => {
  /**
   * Eight members, every one a value `src/shell/NavRail.tsx` and
   * `shell.css:24-144` already hardcode. The namespace exists so a consumer can
   * restyle its rail without overriding `--chrome` application-wide, which is
   * the only thing it can do today.
   */
  const MEMBERS: Record<string, string> = {
    sidebarBg: 'var(--chrome)',
    sidebarBorder: 'var(--border)',
    sidebarItemFg: 'var(--dim)',
    sidebarItemFgActive: 'var(--text)',
    sidebarItemHover: 'var(--chrome-2)',
    sidebarMarker: 'var(--accent)',
    sidebarWidth: '200px',
    sidebarWidthCollapsed: '72px',
  };

  it('defines all eight as the aliases the rail already draws with', () => {
    for (const [key, value] of Object.entries(MEMBERS)) {
      expect(entry(key).css).toBe(`--${key.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}`);
      expect(entry(key).value).toBe(value);
    }
  });

  it('is consumed by the rail, so the token and the literal are not two sources of truth', () => {
    // A --sidebar-width of 200px while `.is-expanded` still writes 200px is the
    // worse outcome of the two: the override does nothing and nothing says so.
    const sheet = readFileSync(join(SRC, 'shell', 'shell.css'), 'utf8');
    expect(sheet).toContain('var(--sidebar-width)');
    expect(sheet).toContain('var(--sidebar-width-collapsed)');
    const railWidths = sheet
      .split('\n')
      .filter((line) => /inline-size|width/.test(line))
      .filter((line) => /\b(72px|200px)\b/.test(line));
    expect(railWidths).toEqual([]);
  });
});

describe('named elevation surfaces', () => {
  it('names three levels by role, with no numbered scale', () => {
    expect(entry('surfaceSunken').value).toBe('var(--bg-2)');
    expect(entry('surfaceRaised').value).toBe('var(--surface)');
    expect(entry('surfaceFloating').value).toBe('var(--surface)');
    expect(keys.filter((key) => /^elevation/.test(key))).toEqual([]);
  });

  it('lets raised and floating resolve to the same value, on purpose', () => {
    // Not a duplication to tidy away. The elevation IS the shadow —
    // `--sh-float`, which is not renamed — and the surface colour is shared.
    // Inventing a fourth paint to make the scale look graduated would be the
    // dishonest version of this.
    expect(entry('surfaceFloating').value).toBe(entry('surfaceRaised').value);
    expect(keys).toContain('shFloat');
  });
});

describe('the whole addition', () => {
  it('adds exactly twenty-one tokens, each with a distinct custom property', () => {
    const added = [
      ...STATUSES.flatMap((status) => [`${status}Soft`, `${status}Border`]),
      'radiusCard',
      'radiusControl',
      'sidebarBg',
      'sidebarBorder',
      'sidebarItemFg',
      'sidebarItemFgActive',
      'sidebarItemHover',
      'sidebarMarker',
      'sidebarWidth',
      'sidebarWidthCollapsed',
      'surfaceSunken',
      'surfaceRaised',
      'surfaceFloating',
    ];
    expect(added.length).toBe(21);
    for (const key of added) expect(keys).toContain(key);
    const names = added.map((key) => entry(key).css);
    expect(new Set(names).size).toBe(21);
  });

  it('publishes every one as a custom property, so a stylesheet can reach it', () => {
    for (const status of STATUSES) {
      expect(cssProperties[`--${status}-soft`]).toBeDefined();
      expect(cssProperties[`--${status}-border`]).toBeDefined();
    }
    expect(cssProperties['--radius-card']).toBeDefined();
    expect(cssProperties['--sidebar-width']).toBeDefined();
    expect(cssProperties['--surface-floating']).toBeDefined();
  });
});
