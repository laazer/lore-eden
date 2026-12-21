import { existsSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { beforeAll, describe, expect, it } from 'vitest';

import { REPO_ROOT, TS_ROOT, packListing, requireFreshDist } from './surfaceFixture';

/**
 * The artifact a consumer installs, and the two things that prove it.
 *
 * AC7 ts/scripts/consumer-smoke.sh — packs, installs outside this checkout, imports
 * AC8 `npm pack --dry-run --json` lists the build and no source
 * AC9 CI builds before testing, and a ui-package job runs the smoke script
 *
 * `npm pack` costs over a second, so it runs once in a `beforeAll` and every
 * assertion reads the cached listing. The hook fails — it does not skip —
 * when there is no build to pack.
 */

const SMOKE = join(TS_ROOT, 'scripts', 'consumer-smoke.sh');
const CI = join(REPO_ROOT, '.github', 'workflows', 'ci.yml');
const REUSABLE = join(REPO_ROOT, '.github', 'workflows', 'reusable-node.yml');

describe('the packed tarball (AC8)', () => {
  // `npm pack` costs over a second; it runs once here and every assertion
  // below reads the cached listing. The failure is stored rather than thrown
  // so each test FAILS with it — a hook that throws marks its tests skipped,
  // and a skipped packaging test is the green-for-nothing outcome AC8 and
  // AC4's fail-never-skip rule both exist to prevent.
  let packed: string[] = [];
  let packFailure: Error | null = null;

  beforeAll(() => {
    try {
      requireFreshDist();
      packed = packListing();
    } catch (error) {
      packFailure = error instanceof Error ? error : new Error(String(error));
    }
  }, 60_000);

  const listing = (): string[] => {
    if (packFailure) throw packFailure;
    return packed;
  };

  it('control: the pack listing is non-empty', () => {
    // Every "the tarball contains no X" assertion below is a statement about
    // this listing. An empty one makes them all true at once.
    expect(listing().length).toBeGreaterThanOrEqual(4);
  });

  it('ships the emitted JavaScript, CommonJS, declarations and the aggregate stylesheet', () => {
    const missing = [
      ['an ESM bundle', listing().some((path) => /^dist\/.+\.(js|mjs)$/.test(path))],
      ['a CommonJS bundle', listing().some((path) => /^dist\/.+\.cjs$/.test(path))],
      ['a declaration file', listing().some((path) => path.endsWith('.d.ts'))],
      ['dist/styles.css', listing().includes('dist/styles.css')],
    ]
      .filter(([, present]) => !present)
      .map(([what]) => what);
    expect(missing).toEqual([]);
  });

  it('ships nothing from src/', () => {
    expect(listing().filter((path) => path.startsWith('src/'))).toEqual([]);
  });

  it('ships no TypeScript source, only declarations', () => {
    // `files: ["dist"]` alone does not stop a build that emits .ts into dist.
    const sources = listing().filter((path) => path.endsWith('.ts') && !path.endsWith('.d.ts'));
    expect(sources).toEqual([]);
  });
});

describe('the throwaway-consumer script (AC7)', () => {
  const script = (): string => {
    if (!existsSync(SMOKE)) {
      throw new Error(
        'ts/scripts/consumer-smoke.sh does not exist. AC7 asks for a script ' +
          'that packs the package, installs the tarball under `mktemp -d` ' +
          'outside this checkout, and imports it from there.',
      );
    }
    return readFileSync(SMOKE, 'utf8');
  };

  it('control: the script exists and is more than a stub', () => {
    // Every substring assertion below is a claim about this text.
    expect(script().split('\n').length).toBeGreaterThanOrEqual(20);
  });

  it('is executable', () => {
    expect(Boolean(statSync(SMOKE).mode & 0o111)).toBe(true);
  });

  it('runs under set -euo pipefail', () => {
    // Without `-e`, every import below it can fail and the script still
    // exits 0 — which is the one way a smoke test lies.
    expect(script()).toMatch(/set -euo pipefail/);
  });

  it('packs the package and installs the tarball under mktemp -d', () => {
    const text = script();
    expect(text).toMatch(/npm pack/);
    expect(text).toMatch(/mktemp -d/);
    expect(text).toMatch(/npm (install|i)\b/);
  });

  it('imports the three named subpaths as ESM and requires them as CommonJS', () => {
    const text = script();
    for (const subpath of ['@lore-eden/ui/panes', '@lore-eden/ui/chat', '@lore-eden/ui/tokens']) {
      expect(text, `consumer-smoke.sh exercises ${subpath}`).toContain(subpath);
    }
    expect(text).toMatch(/require\(/);
    expect(text).toMatch(/\bimport\b/);
    expect(text).toContain('@lore-eden/ui/styles.css');
  });

  it('asserts the installed tree contains no TypeScript source', () => {
    expect(script()).toMatch(/\*\.ts/);
  });
});

describe('CI builds the package and proves it (AC9)', () => {
  const ci = (): string => readFileSync(CI, 'utf8');

  it('control: ci.yml is read and still defines the ui-tests job', () => {
    // Without this, every "ci.yml contains X" assertion below would be a
    // claim about a file this test failed to find.
    expect(ci()).toMatch(/^ {2}ui-tests:$/m);
    expect(ci()).toContain('reusable-node.yml');
  });

  it('builds before running the ui tests, through the caller test input', () => {
    // reusable-node.yml is consumed by other repositories; the build goes in
    // the caller's `test` input, not in the reusable workflow.
    const uiTests = ci().slice(ci().search(/^ {2}ui-tests:$/m));
    const job = uiTests.slice(0, uiTests.search(/\n {2}[a-z][a-z0-9-]*:\n/));
    expect(job).toMatch(/test:\s*.*npm run build/);
  });

  it('gains a ui-package job that builds, packs and runs the smoke script', () => {
    expect(ci()).toMatch(/^ {2}ui-package:$/m);
    const uiPackage = ci().slice(ci().search(/^ {2}ui-package:$/m));
    const job = uiPackage.slice(0, uiPackage.search(/\n {2}[a-z][a-z0-9-]*:\n/) + 1 || undefined);
    expect(job).toMatch(/npm run build/);
    expect(job).toMatch(/npm pack/);
    expect(job).toContain('consumer-smoke.sh');
  });

  it('leaves reusable-node.yml a typecheck-and-test workflow', () => {
    // Other repositories consume it. A build step added there is a change to
    // their contract, made from this repository without their knowledge.
    const reusable = readFileSync(REUSABLE, 'utf8');
    expect(reusable).not.toContain('consumer-smoke.sh');
    expect(reusable).not.toMatch(/npm run build/);
  });

  it('runs both jobs with no consuming application checked out', () => {
    // AC4's CI half, already true at this commit and easy to lose: neither
    // job may check out or install another repository to run.
    const text = ci();
    const uiSection = text.slice(text.search(/^ {2}ui-tests:$/m));
    const upTo = uiSection.slice(0, uiSection.search(/^ {2}self-check:$/m) + 1 || undefined);
    expect(upTo).not.toMatch(/repository:\s*\S/);
  });
});
