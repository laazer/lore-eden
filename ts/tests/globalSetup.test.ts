import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { BUILD_INPUTS, buildDecision } from './globalSetup';
import { TS_ROOT, tsupConfigText } from './surfaceFixture';

/**
 * The suite builds what it reads. Without this, a fresh checkout's `npm test`
 * (a landing, a criterion rerun, a person) is red for want of a build step only
 * CI knew to run, and a correct change fails to land.
 */
describe('the suite builds dist/ before reading it', () => {
  it('registers the build as vitest globalSetup, so every entry point runs it', () => {
    // setupFiles run once per test FILE, inside its worker; globalSetup runs
    // once per vitest run, before any file. Only the second covers
    // `npm test`, `npx vitest` and scripts/criterion-vitest.cjs alike.
    const config = readFileSync(join(TS_ROOT, 'vitest.config.ts'), 'utf8');
    expect(config).toMatch(/globalSetup:\s*\[\s*'tests\/globalSetup\.ts'\s*\]/);
  });

  it('builds when dist is missing', () => {
    expect(buildDecision(null, 1)).toEqual({ build: true, reason: 'dist is missing' });
  });

  it('builds when dist is empty', () => {
    expect(buildDecision({ files: 0, newest: 0 }, 1)).toEqual({
      build: true,
      reason: 'dist is empty',
    });
  });

  it('builds when any input is newer than the newest emitted file', () => {
    expect(buildDecision({ files: 10, newest: 100 }, 101)).toEqual({
      build: true,
      reason: 'dist is older than its inputs',
    });
  });

  it('does not build when dist is at least as new as every input', () => {
    expect(buildDecision({ files: 10, newest: 100 }, 100)).toEqual({ build: false });
  });

  it('counts the build configuration among the inputs, not only src/', () => {
    // A sourcemap or entry change in tsup.config.ts changes dist/ without
    // touching src/; a staleness check over src/ alone would keep the old build.
    expect(tsupConfigText()).toContain('defineConfig');
    expect(BUILD_INPUTS).toEqual(
      expect.arrayContaining(['src', 'tsup.config.ts', 'scripts/build-styles.cjs', 'package.json']),
    );
  });
});
