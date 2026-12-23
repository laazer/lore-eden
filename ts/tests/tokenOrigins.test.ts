/**
 * AC8 and AC11 — every custom property has a declared origin, and every token
 * says what it is for and what it is not.
 *
 * The defect behind AC8 is live at c531dee and renders as nothing: `var(--bd)`
 * at `FlexGridSurface.tsx:336`, `CanvasSurface.tsx:470` and
 * `CanvasItemView.tsx:373` names a property the token file never defines, so
 * on a non-inherited property the declaration is invalid at computed-value time
 * and is dropped — the splitter background is transparent and both borders
 * resolve to `medium none currentcolor`. `var(--txl)` at
 * `PrimitiveErrorBoundary.tsx:53` makes `color` inherit. Four call sites, two
 * names, no console message. That is the class of defect an origin rule ends.
 *
 * Three origins, because the kit genuinely has three kinds of property:
 *
 * - `owned`   — a literal value we control, in the token file
 * - `derived` — `var(--host-x, <our fallback>)`, the one place a consumer is
 *               meant to override us
 * - `local`   — declared and consumed inside one stylesheet, `--lg-` prefixed,
 *               never global. `--lg-chat-avatar-gutter` (ChatLook.css:95) and
 *               `--lg-chat-walker-size` (:181) are the two, and they must not
 *               be dragged into the token file to satisfy the rule.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { cssProperties, tokenSpecs } from '../src/tokens';
import type { TokenKey } from '../src/tokens';
import {
  REPO_ROOT,
  declaredIn,
  localDeclarations,
  stylesheets,
  uncommentedVarReferenceNames,
  varReferences,
} from './primitiveSourceFixture';

const keys = Object.keys(tokenSpecs) as TokenKey[];

/** Entries as the test reads them, before the implementation widens TokenSpec. */
type Entry = { css: string; value: string; origin?: string; job?: string; notFor?: string };
const entry = (key: TokenKey): Entry => tokenSpecs[key] as unknown as Entry;

const ORIGINS = ['owned', 'derived'] as const;

/** `var(--host-x, <fallback>)` — a consumer's hook, with our value if they set none. */
const DERIVED_SHAPE = /^var\(\s*--host-[a-z0-9-]+\s*,\s*(.+)\)\s*$/;

/** A stylesheet-local property. Prefixed so it cannot be mistaken for a token. */
const LOCAL_PREFIX = '--lg-';

/** The names the four broken call sites must resolve to. */
const RESOLUTIONS: Record<string, string> = { '--bd': '--border', '--txl': '--text' };

describe('every token declares an origin (AC8)', () => {
  it('control: the token table has entries to grade', () => {
    // Every loop below is over `keys`. Empty, and the whole file is green.
    expect(keys.length).toBeGreaterThanOrEqual(50);
  });

  it('gives every entry an origin of owned or derived', () => {
    const bad = keys
      .filter((key) => !ORIGINS.includes(entry(key).origin as (typeof ORIGINS)[number]))
      .map((key) => `${key} (${entry(key).css}): origin=${String(entry(key).origin)}`);
    expect(bad).toEqual([]);
  });

  it('writes every derived token as var(--host-x, <our fallback>)', () => {
    const derived = keys.filter((key) => entry(key).origin === 'derived');
    expect(
      derived.length,
      'no token is derived, so the one hook a consumer is meant to reach does not exist',
    ).toBeGreaterThan(0);
    const malformed = derived
      .filter((key) => !DERIVED_SHAPE.test(entry(key).value))
      .map((key) => `${key}: ${entry(key).value}`);
    expect(malformed).toEqual([]);
  });

  it('gives every derived token a non-empty fallback, so a consumer who sets nothing still renders', () => {
    for (const key of keys.filter((k) => entry(k).origin === 'derived')) {
      const fallback = entry(key).value.match(DERIVED_SHAPE)?.[1]?.trim();
      expect(fallback, `${key} has a --host- hook with no fallback`).toBeTruthy();
    }
  });

  it('writes no owned token as a reference to a host property', () => {
    // The mirror: a token tagged `owned` whose value reaches outside is the
    // same drift one direction over, and the tag would be the only thing saying
    // otherwise.
    const leaking = keys
      .filter((key) => entry(key).origin === 'owned' && /--host-/.test(entry(key).value))
      .map((key) => `${key}: ${entry(key).value}`);
    expect(leaking).toEqual([]);
  });
});

describe('every var() reference under ts/src resolves (AC8)', () => {
  it('control: the scan finds references to resolve', () => {
    expect(varReferences().length).toBeGreaterThanOrEqual(50);
  });

  it('control: the comment stripper is doing the work, not blanking the file', () => {
    // `specs.ts:13` discusses `var(--sp4)` in prose — a bug that was fixed. A
    // scan that read raw text would fail this criterion on a docstring, so the
    // fixture strips comments. This asserts the two scans actually differ,
    // which is the only way to know the stripper ran.
    const raw = uncommentedVarReferenceNames();
    const stripped = new Set(varReferences().map((r) => r.name));
    expect(raw, 'the prose reference specs.ts:13 discusses is gone — re-check this control')
      .toContain('--sp4');
    expect([...stripped]).not.toContain('--sp4');
  });

  it('matches every bare reference to an owned, derived or local origin', () => {
    const owned = new Set(Object.keys(cssProperties));
    const locals = localDeclarations();
    const unresolved = varReferences()
      // A `var(--x, fallback)` renders its fallback, so it is never dropped —
      // which is the whole reason `derived` is spelled that way.
      .filter((reference) => !reference.hasFallback)
      .filter((reference) => !owned.has(reference.name))
      .filter((reference) => !locals.has(reference.name))
      .map((reference) => `${reference.rel}:${reference.line}: var(${reference.name})`);
    expect(unresolved).toEqual([]);
  });

  it('resolves the four broken call sites to the tokens they meant', () => {
    // Named rather than only counted: `--bd` → `--border` and `--txl` → `--text`
    // is a decision (D5), and a test that asserted only "nothing unresolved"
    // would be equally satisfied by deleting the declarations.
    const referenced = new Set(varReferences().map((reference) => reference.name));
    for (const [broken, resolution] of Object.entries(RESOLUTIONS)) {
      expect(referenced, `var(${broken}) is still referenced under ts/src`).not.toContain(broken);
      expect(
        new Set(Object.keys(cssProperties)),
        `${resolution} must exist for var(${broken}) to resolve to it`,
      ).toContain(resolution);
    }
  });
});

describe('a local stays local (AC8)', () => {
  it('control: the tree has stylesheet-local properties to check', () => {
    const locals = [...localDeclarations().keys()].filter((name) => name.startsWith(LOCAL_PREFIX));
    expect(locals.length, 'no --lg- local found; AC8’s third origin has nothing to govern')
      .toBeGreaterThanOrEqual(2);
  });

  it('prefixes every stylesheet-local property with --lg-', () => {
    const owned = new Set(Object.keys(cssProperties));
    const unprefixed: string[] = [];
    for (const file of stylesheets()) {
      for (const name of declaredIn(file)) {
        if (owned.has(name) || name.startsWith(LOCAL_PREFIX)) continue;
        unprefixed.push(`${file.rel}: ${name}`);
      }
    }
    expect(unprefixed).toEqual([]);
  });

  it('declares and consumes each local inside exactly one stylesheet', () => {
    // "Never global" is the property. A local declared in two sheets is a token
    // that skipped the token file.
    const spread = [...localDeclarations().entries()]
      .filter(([name]) => name.startsWith(LOCAL_PREFIX))
      .filter(([, files]) => files.length > 1)
      .map(([name, files]) => `${name} declared in ${files.join(', ')}`);
    expect(spread).toEqual([]);

    const byFile = new Map(stylesheets().map((file) => [file.rel, file]));
    const escaped: string[] = [];
    for (const [name, files] of localDeclarations()) {
      if (!name.startsWith(LOCAL_PREFIX)) continue;
      const home = files[0];
      for (const reference of varReferences()) {
        if (reference.name === name && reference.rel !== home) {
          escaped.push(`var(${name}) is read from ${reference.rel} but declared in ${home}`);
        }
      }
      expect(byFile.has(home), `${name} is declared outside a stylesheet (${home})`).toBe(true);
    }
    expect(escaped).toEqual([]);
  });

  it('keeps every local out of the token file', () => {
    // Trap 3 from the ui-design handoff: `--lg-chat-avatar-gutter` and
    // `--lg-chat-walker-size` must NOT be dragged in to satisfy the origin
    // rule. That is what the third origin is for.
    const owned = Object.keys(cssProperties).filter((name) => name.startsWith(LOCAL_PREFIX));
    expect(owned).toEqual([]);
  });
});

describe('every token states its job and the jobs it may not do (AC11)', () => {
  it('control: the token table has entries to grade', () => {
    expect(keys.length).toBeGreaterThanOrEqual(50);
  });

  it('gives every entry a non-empty job', () => {
    const missing = keys
      .filter((key) => !(entry(key).job ?? '').trim())
      .map((key) => `${key} (${entry(key).css})`);
    expect(missing).toEqual([]);
  });

  it('gives every entry a non-empty notFor', () => {
    const missing = keys
      .filter((key) => !(entry(key).notFor ?? '').trim())
      .map((key) => `${key} (${entry(key).css})`);
    expect(missing).toEqual([]);
  });

  it('carries the measured number on --faint, the one case where a misuse is a defect', () => {
    // `--faint` is rgba(236,233,247,.34) over `--bg` #18171d. The sentence
    // forbidding body text in it is only checkable by a reader if the contrast
    // ratio is beside it; without the number it is taste. AC11 says no gate
    // reads the prose, so this asserts a number is present and nothing about
    // whether the sentence is true.
    const faint = entry('faint' as TokenKey);
    expect(faint, 'the --faint token is gone').toBeTruthy();
    expect(faint.value).toBe('rgba(236,233,247,.34)');
    expect(
      `${faint.job} ${faint.notFor}`,
      '--faint’s entry carries no figure, so "not for body text" is an opinion',
    ).toMatch(/\d/);
  });

  it('does not let a job double as the notFor', () => {
    // The cheapest way to satisfy two required string fields is to write the
    // same sentence twice, which records nothing.
    const duplicated = keys
      .filter((key) => (entry(key).job ?? '').trim() === (entry(key).notFor ?? '').trim())
      .map((key) => `${key}`);
    expect(duplicated).toEqual([]);
  });

  it('reads the prose from the token file and grades none of it', () => {
    // AC11's last sentence, asserted as a property of this suite: whether a
    // sentence is TRUE stays a reviewer's judgement. If a later change adds a
    // gate that parses these strings, this test is the record that it should
    // not have.
    const specs = readFileSync(join(REPO_ROOT, 'ts/src/tokens/specs.ts'), 'utf8');
    expect(specs).toMatch(/\bjob\b/);
    expect(specs).toMatch(/\bnotFor\b/);
  });
});
