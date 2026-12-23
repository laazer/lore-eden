/**
 * AC6 — the admission rule for the shared location has exactly one home.
 *
 * The plan proposed a layer manifest in `.lore-eden-gates.json` naming shared
 * directories against feature directories. There is no such split in this tree:
 * `ts/src` is 20 flat area directories, 18 tiered `primitive` and 2
 * (`sockets`, `instances`) `adapter`, by `ts/src/surface.ts` — which already
 * *is* the stated, checkable admission rule, enforced by
 * `ts/tests/surfaceContract.test.ts:54-113`. A second manifest would be exactly
 * the drift `gates/lore_eden_gates/registry.py`'s own docstring was written to
 * end: "the gate list existed in four places and had already drifted".
 *
 * So this file asserts an absence as hard as it asserts a presence. The prose
 * lives in `ts/README.md`, the enumeration lives in `surface.ts`, and
 * `.lore-eden-gates.json` gains nothing. The gate's half of AC6 — that the
 * layering gate *derives* its tiers from `surface.ts` rather than restating
 * them — is `gates/tests/test_ts_layering_gate.py`, because that is a property
 * of the gate's behaviour and only a behavioural test can show it.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { REPO_ROOT, TS_ROOT } from './primitiveSourceFixture';
import { loadSurface } from './surfaceFixture';

const readme = (): string => readFileSync(join(TS_ROOT, 'README.md'), 'utf8');

const gatesConfig = (): Record<string, unknown> =>
  JSON.parse(readFileSync(join(REPO_ROOT, '.lore-eden-gates.json'), 'utf8'));

/**
 * Key names a layer manifest would arrive under.
 *
 * Named rather than inferred, because this assertion is the one that has to
 * survive somebody adding the manifest in good faith: the plan asked for it, so
 * the refusal has to be specific enough to be recognised as deliberate.
 */
const FORBIDDEN_MANIFEST_KEYS = [
  'shared_dirs',
  'shared_directories',
  'feature_dirs',
  'feature_directories',
  'layers',
  'layer_manifest',
  'ts_layers',
  'ts_shared_dirs',
  'primitive_dirs',
  'adapter_dirs',
];

describe('the prose home is ts/README.md (AC6)', () => {
  it('control: ts/README.md has content to read', () => {
    expect(readme().length).toBeGreaterThan(1000);
  });

  it('states what a primitive is — no data dependency, no I/O', () => {
    expect(readme()).toMatch(/\*\*primitive\*\*[^.]*no data dependency[^.]*no I\/O/i);
  });

  it('states what an adapter is — it knows a wire format or an endpoint', () => {
    expect(readme()).toMatch(/\*\*adapter\*\*[^.]*(?:wire format|endpoint)/i);
  });

  it('states what internal means — the package’s own plumbing', () => {
    expect(readme()).toMatch(/internal/i);
    expect(readme()).toMatch(/plumbing/i);
  });

  it('names src/surface.ts as the single enumeration that decides it', () => {
    // The prose has to *point at* the enumeration, or it becomes a second
    // statement of the rule that can disagree with the first.
    expect(readme()).toMatch(/src\/surface\.ts/);
  });
});

describe('the enumeration home is ts/src/surface.ts (AC6)', () => {
  it('exports the two lists the rule is decided from', async () => {
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    expect(PUBLIC_SUBPATHS.length).toBeGreaterThanOrEqual(15);
    expect(INTERNAL_DIRS.length).toBeGreaterThanOrEqual(1);
  });

  it('tiers every public area, so a gate reading it needs no list of its own', async () => {
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const untiered = PUBLIC_SUBPATHS.filter(
      (subpath) => !['primitive', 'adapter'].includes(subpath.tier),
    ).map((subpath) => subpath.dir);
    expect(untiered).toEqual([]);
  });
});

describe('no second manifest is added (AC6)', () => {
  it('control: .lore-eden-gates.json parses and holds the keys it already had', () => {
    // Without this, "the file has no shared_dirs key" is green for a file that
    // failed to parse, was emptied, or was deleted.
    const config = gatesConfig();
    expect(Object.keys(config).length).toBeGreaterThanOrEqual(3);
    expect(config).toHaveProperty('css_token_source', 'ts/src/tokens/specs.ts');
  });

  it('gains no shared or feature directory list', () => {
    const config = gatesConfig();
    const added = FORBIDDEN_MANIFEST_KEYS.filter((key) => key in config);
    expect(
      added,
      'ts/src/surface.ts already is the single enumeration; a second one in ' +
        '.lore-eden-gates.json is the drift registry.py’s docstring was written to end',
    ).toEqual([]);
  });

  it('lists no ts/src area directory under any key in the gates config', async () => {
    // The sharper form of the same assertion: a layer manifest could arrive
    // under a key nobody predicted, but it cannot arrive without *listing*
    // directories — `sockets` and `instances` would be the first two in it. So
    // the check is over list-shaped values, not over the whole file:
    // `css_token_source: "ts/src/tokens/specs.ts"` legitimately contains the
    // substring `tokens`, and a plain grep calls that a manifest.
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    const areas = new Set([...PUBLIC_SUBPATHS.map((subpath) => subpath.dir), ...INTERNAL_DIRS]);
    const named: string[] = [];
    const walk = (value: unknown, path: string): void => {
      if (Array.isArray(value)) {
        for (const item of value) {
          if (typeof item === 'string' && areas.has(item.replace(/^\.?\/*|\/*$/g, ''))) {
            named.push(`${path}: ${item}`);
          }
        }
        return;
      }
      if (value && typeof value === 'object') {
        for (const [key, child] of Object.entries(value)) {
          // A key naming an area is a manifest entry however its value reads —
          // `{"sockets": "adapter"}` is the same list written sideways.
          if (areas.has(key.replace(/^\.?\/*|\/*$/g, ''))) named.push(`${path}.${key}`);
          walk(child, `${path}.${key}`);
        }
      }
    };
    walk(gatesConfig(), '$');
    expect(
      named,
      'ts/src/surface.ts already is the single enumeration; a directory list here is the ' +
        'second one registry.py’s docstring was written to end',
    ).toEqual([]);
  });

  it('keeps ts/src flat — no features/<domain>/ reorganisation', async () => {
    // Out of scope entry 8. The reference's layout answers a 2,000-file product
    // app; `ts/src` is 20 flat area directories in a published library, and
    // moving them would rewrite every export subpath for no measured problem.
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    const dirs = [...PUBLIC_SUBPATHS.map((subpath) => subpath.dir), ...INTERNAL_DIRS];
    expect(dirs).not.toContain('features');
    expect(dirs).not.toContain('shared');
    for (const dir of dirs) expect(dir).not.toContain('/');
  });
});
