import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { TS_ROOT } from './surfaceFixture';

/**
 * The build must fit well inside a CI runner's default heap.
 *
 * It once needed over 2 GB, near the limit, so the same commit passed one run
 * and died in the next. This limit is far from both sides: the build peaks
 * around 0.6 GB, and one TypeScript program per entry needs more than 2 GB.
 */
const HEAP_LIMIT_MB = 1024;
const BUILD_TIMEOUT_MS = 5 * 60 * 1000;

describe('the build under a bounded heap', () => {
  let outDir: string;

  beforeEach(() => {
    outDir = mkdtempSync(join(tmpdir(), 'lore-eden-build-memory-'));
  });
  afterEach(() => {
    rmSync(outDir, { recursive: true, force: true });
  });

  it(
    `emits declarations for both module systems in ${HEAP_LIMIT_MB} MB`,
    () => {
      const tsup = join(TS_ROOT, 'node_modules', 'tsup', 'dist', 'cli-default.js');
      const result = spawnSync(process.execPath, [tsup, '--out-dir', outDir], {
        cwd: TS_ROOT,
        encoding: 'utf8',
        env: { ...process.env, NODE_OPTIONS: `--max-old-space-size=${HEAP_LIMIT_MB}` },
        timeout: BUILD_TIMEOUT_MS,
      });
      const output = `${result.error?.message ?? ''}\n${result.stdout}\n${result.stderr}`;
      expect(result.status, output.slice(-3000)).toBe(0);
      expect(existsSync(join(outDir, 'index.d.ts'))).toBe(true);
      expect(existsSync(join(outDir, 'index.d.cts'))).toBe(true);
    },
    BUILD_TIMEOUT_MS,
  );
});
