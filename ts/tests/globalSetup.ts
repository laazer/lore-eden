/**
 * Build `ts/dist` before any test reads it, whichever way vitest was started.
 *
 * The export-boundary tests read the build output, and `dist/` is gitignored,
 * so a fresh checkout has none. Asking every caller to build first is a rule
 * each caller has to know: CI wrote `npm run build && npm test`, agents built
 * by hand, and a landing that ran plain `npm --prefix ts test` in a fresh tree
 * failed on a correct change. A `pretest` script would only cover `npm test`,
 * not `npx vitest` or the criterion runner (`scripts/criterion-vitest.cjs`),
 * which call vitest directly.
 *
 * Vitest runs `globalSetup` once per run, before any test file, from every
 * entry point. So the suite produces what it reads: when `dist/` is missing,
 * empty, or older than anything the build reads, it builds; when the build
 * fails, the run fails with the build's own output. It never skips — a
 * build-output test that skips is a green suite proving nothing (AC4).
 *
 * `requireFreshDist` in surfaceFixture.ts stays as the check that this ran.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

const TS_ROOT = resolve(__dirname, '..');
const DIST = join(TS_ROOT, 'dist');

/** Everything the build reads. A change to any of them makes `dist/` stale. */
export const BUILD_INPUTS = ['src', 'tsup.config.ts', 'scripts/build-styles.cjs', 'package.json'];

// A cold tsup build with declarations takes seconds; under a loaded machine,
// minutes. Past this it is hung, and the run fails saying so.
const BUILD_TIMEOUT_MS = 10 * 60 * 1000;

export type BuildDecision =
  | { build: false }
  | { build: true; reason: 'dist is missing' | 'dist is empty' | 'dist is older than its inputs' };

/** Whether to build, from what is on disk. Pure, so a test can drive every branch. */
export function buildDecision(dist: { files: number; newest: number } | null, newestInput: number): BuildDecision {
  if (dist === null) return { build: true, reason: 'dist is missing' };
  if (dist.files === 0) return { build: true, reason: 'dist is empty' };
  if (newestInput > dist.newest) return { build: true, reason: 'dist is older than its inputs' };
  return { build: false };
}

function filesUnder(path: string): string[] {
  if (!existsSync(path)) return [];
  if (!statSync(path).isDirectory()) return [path];
  return readdirSync(path).flatMap((entry) => filesUnder(join(path, entry)));
}

function newestMtime(files: string[]): number {
  return files.reduce((newest, file) => Math.max(newest, statSync(file).mtimeMs), 0);
}

function readDist(): { files: number; newest: number } | null {
  if (!existsSync(DIST)) return null;
  const files = filesUnder(DIST);
  return { files: files.length, newest: newestMtime(files) };
}

export default function setup(): void {
  const inputs = BUILD_INPUTS.flatMap((input) => filesUnder(join(TS_ROOT, input)));
  if (inputs.length === 0) {
    throw new Error(`No build inputs found under ${TS_ROOT}: cannot tell whether dist/ is current.`);
  }
  const decision = buildDecision(readDist(), newestMtime(inputs));
  if (!decision.build) return;
  const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  const result = spawnSync(npm, ['run', 'build'], {
    cwd: TS_ROOT,
    encoding: 'utf8',
    timeout: BUILD_TIMEOUT_MS,
  });
  if (result.error || result.status !== 0) {
    const cause = result.error
      ? result.error.message
      : `exit ${result.status ?? `signal ${result.signal}`}`;
    const output = `${result.stdout ?? ''}${result.stderr ?? ''}`.trim().split('\n').slice(-40).join('\n');
    throw new Error(
      `The test suite builds dist/ before reading it (${decision.reason}), and \`npm run build\` ` +
        `failed (${cause}). Every build-output test depends on it, so nothing ran.\n${output}`,
    );
  }
}
