/**
 * Shared readers for the `@lore-eden/ui` export-boundary tests.
 *
 * Every helper here reads the repository, not a mock: the boundary is a fact
 * about files on disk (package.json, src/surface.ts, dist/, README.md,
 * ci.yml), and a fixture that stood in for any of them would make the whole
 * suite a test of the fixture.
 *
 * Reads are memoised per module instance so a file is walked once per vitest
 * file rather than once per assertion.
 */
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { basename, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export const TS_ROOT = resolve(__dirname, '..');
export const REPO_ROOT = resolve(TS_ROOT, '..');
export const SRC = join(TS_ROOT, 'src');
export const DIST = join(TS_ROOT, 'dist');

export type Tier = 'primitive' | 'adapter';
export interface PublicSubpath {
  subpath: string;
  dir: string;
  tier: Tier;
}
export interface Surface {
  PUBLIC_SUBPATHS: PublicSubpath[];
  INTERNAL_DIRS: string[];
}

export function memo<T>(load: () => T): () => T {
  let value: T;
  let loaded = false;
  return () => {
    if (!loaded) {
      value = load();
      loaded = true;
    }
    return value;
  };
}

/**
 * `src/surface.ts`, imported for real and shape-checked.
 *
 * Imported by computed URL rather than a static specifier so that a missing
 * file fails one test with a sentence naming what is missing, instead of
 * failing the whole file at collection time — including the controls that are
 * meant to prove the probe can see anything at all.
 */
export async function loadSurface(): Promise<Surface> {
  const file = join(SRC, 'surface.ts');
  if (!existsSync(file)) {
    throw new Error(
      'ts/src/surface.ts does not exist. It must export PUBLIC_SUBPATHS ' +
        '({subpath, dir, tier}) and INTERNAL_DIRS — the public/internal split ' +
        'is data, not prose.',
    );
  }
  const mod = await import(/* @vite-ignore */ pathToFileURL(file).href);
  const publicSubpaths = mod.PUBLIC_SUBPATHS;
  const internalDirs = mod.INTERNAL_DIRS;
  if (!Array.isArray(publicSubpaths)) {
    throw new Error('ts/src/surface.ts exports no PUBLIC_SUBPATHS array');
  }
  if (!Array.isArray(internalDirs)) {
    throw new Error('ts/src/surface.ts exports no INTERNAL_DIRS array');
  }
  return {
    PUBLIC_SUBPATHS: publicSubpaths as PublicSubpath[],
    INTERNAL_DIRS: internalDirs as string[],
  };
}

/** Top-level directory names under `ts/src`, sorted. `surface.ts` is a file, not an area. */
export const srcDirectories = memo((): string[] =>
  readdirSync(SRC)
    .filter((entry) => statSync(join(SRC, entry)).isDirectory())
    .sort(),
);

function filesUnder(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    return statSync(full).isDirectory() ? filesUnder(full) : [full];
  });
}

export const sourceFiles = memo((): string[] => filesUnder(SRC));

/** Top-level `src` areas that ship at least one stylesheet, sorted. */
export const areasWithStylesheets = memo((): string[] =>
  srcDirectories()
    .filter((dir) => filesUnder(join(SRC, dir)).some((file) => file.endsWith('.css')))
    .sort(),
);

export const packageJsonText = memo((): string => readFileSync(join(TS_ROOT, 'package.json'), 'utf8'));

/**
 * `ts/package.json`, parsed. `JSON.parse` preserves the key order of the file,
 * which is what makes the `types`-before-`import` assertion possible at all.
 */
export const packageJson = memo((): Record<string, unknown> => JSON.parse(packageJsonText()));

export const readmeText = memo((): string => readFileSync(join(TS_ROOT, 'README.md'), 'utf8'));

/** `ts/tsup.config.ts` as written. The build's settings are read, not trusted. */
export const tsupConfigText = memo((): string => {
  const file = join(TS_ROOT, 'tsup.config.ts');
  if (!existsSync(file)) {
    throw new Error(
      'ts/tsup.config.ts does not exist. The build configuration is what AC12 ' +
        'pins: its sourcemap setting must be a recorded decision, not a default.',
    );
  }
  return readFileSync(file, 'utf8');
});

function newestMtime(files: string[]): number {
  return files.reduce((newest, file) => Math.max(newest, statSync(file).mtimeMs), 0);
}

/**
 * Fail — never skip — when `ts/dist` is absent or older than `ts/src`.
 *
 * A build-output test that skips when there is no build output is a green
 * suite proving nothing, which is precisely the failure the criteria name.
 */
export const requireFreshDist = memo((): string[] => {
  if (!existsSync(DIST)) {
    throw new Error('ts/dist does not exist, so tests/globalSetup.ts did not run or did not finish: run the suite through vitest (`npm test`), which builds it.');
  }
  const emitted = filesUnder(DIST);
  if (emitted.length === 0) {
    throw new Error('ts/dist is empty, so tests/globalSetup.ts did not run or did not finish: run the suite through vitest (`npm test`), which builds it.');
  }
  const newestSrc = newestMtime(sourceFiles());
  const newestDist = newestMtime(emitted);
  if (newestSrc > newestDist) {
    throw new Error(
      'ts/dist is older than ts/src, so tests/globalSetup.ts did not run or did not finish: run the suite through vitest (`npm test`), which builds it. ' +
        'A stale dist makes every assertion about the build output a claim about ' +
        'a previous commit.',
    );
  }
  return emitted;
});

export const distFiles = (): string[] => requireFreshDist();

export const distJavaScript = (): string[] =>
  distFiles().filter((file) => /\.(js|mjs|cjs)$/.test(file));

export const distStylesheets = (): string[] => distFiles().filter((file) => file.endsWith('.css'));

/** Every sourcemap the build emitted, `.js.map`, `.cjs.map` and `.css.map` alike. */
export const distSourcemaps = (): string[] => distFiles().filter((file) => file.endsWith('.map'));

/**
 * Does this sourcemap carry the source it maps, verbatim?
 *
 * The question AC12 pins. A map's `sources` are paths, and a tarball that
 * ships only paths discloses nothing a consumer cannot already see; a map with
 * `sourcesContent` carries the annotated source itself, inside the archive.
 *
 * A map that cannot be parsed is reported as carrying content rather than as
 * carrying none: the honest answer to "is anything disclosed here" when the
 * file is unreadable is not "no".
 */
export function carriesSourcesContent(file: string): boolean {
  let parsed: unknown;
  try {
    parsed = JSON.parse(readFileSync(file, 'utf8'));
  } catch {
    return true;
  }
  const content = (parsed as { sourcesContent?: unknown }).sourcesContent;
  if (!Array.isArray(content)) return false;
  return content.some((entry) => typeof entry === 'string' && entry.length > 0);
}

/**
 * The areas whose stylesheet the build actually emits, sorted, aggregate excluded.
 *
 * Which areas ship CSS is a fact about `dist`, not about `src`. A
 * CSS-extracting bundler follows the import graph, so an area emits a
 * stylesheet whenever anything it *reaches* has one, not only when it owns
 * one: `src/surfaces/` holds no `.css` file and still emits
 * `dist/surfaces.css`, because `CanvasItemView.tsx` pulls
 * `src/panes/paneChrome.css` in through `ContainerPane`.
 *
 * The export map's `.css` keys were first derived from
 * `areasWithStylesheets()` — a scan of `src` — and so was the test that
 * checked them, which made the map and its test two copies of one wrong
 * premise agreeing with each other while `./surfaces.css` went undeclared and
 * resolved to ERR_PACKAGE_PATH_NOT_EXPORTED for the consumer who asked for the
 * stylesheet the generated aggregate names. Derive from the output.
 */
export const emittedStylesheetAreas = memo((): string[] =>
  distStylesheets()
    .map((file) => basename(file, '.css'))
    .filter((name) => name !== 'styles')
    .sort(),
);

/** The `exports` map as written, or `undefined` when the field is absent. */
export function exportsMap(): Record<string, unknown> | undefined {
  const map = packageJson().exports;
  return map && typeof map === 'object' ? (map as Record<string, unknown>) : undefined;
}

export function exportsMapOrThrow(): Record<string, unknown> {
  const map = exportsMap();
  if (!map) {
    throw new Error(
      'ts/package.json declares no `exports` map. The map is the contract a ' +
        'consumer pins; without it every path into the package is public by accident.',
    );
  }
  return map;
}

export const isStylesheetKey = (key: string): boolean => key.endsWith('.css');

/**
 * The first target a resolver reaches when the conditions it offers are
 * `matches`, walked the way Node and TypeScript walk a conditions object:
 * keys in their written order, `default` always matching, and a nested
 * object walked the same way rather than skipped.
 *
 * The nesting is not hypothetical. `types` written as one flat string is the
 * first matching condition for `require` as well as for `import`, and
 * `"type": "module"` makes every `.d.ts` here an ES-module declaration — so a
 * CommonJS TypeScript consumer resolved the ESM declaration and got TS1479 on
 * all 19 subpaths while the 26 `.d.cts` files the build emits sat
 * unreferenced. The map now nests `types` per runtime, and a walker that
 * dropped every non-string value would read nothing out of it.
 */
function matchCondition(entry: unknown, matches: string[]): string | undefined {
  if (typeof entry === 'string') return entry;
  if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return undefined;
  for (const [condition, target] of Object.entries(entry as Record<string, unknown>)) {
    if (condition !== 'default' && !matches.includes(condition)) continue;
    const hit = matchCondition(target, matches);
    if (hit !== undefined) return hit;
  }
  return undefined;
}

/**
 * The on-disk targets of one export key's `types` / `import` / `require`
 * conditions, resolved against `ts/`.
 *
 * `types` is the declaration an ESM consumer resolves and `requireTypes` the
 * one a CommonJS consumer resolves — two answers where the flat shape had
 * one, because that is what the map now distinguishes. Callers asking "does
 * this subpath ship a declaration at all" keep reading `types` unchanged.
 */
export function conditionTargets(key: string): Record<string, string> {
  const entry = exportsMapOrThrow()[key];
  if (entry === undefined) return {};
  if (typeof entry === 'string') return { default: resolve(TS_ROOT, entry) };
  const targets: Record<string, string> = {};
  for (const [name, matches] of [
    ['types', ['types', 'import']],
    ['requireTypes', ['types', 'require']],
    ['import', ['import']],
    ['require', ['require']],
    ['default', ['default']],
  ] as Array<[string, string[]]>) {
    const target = matchCondition(entry, matches);
    if (target !== undefined) targets[name] = resolve(TS_ROOT, target);
  }
  return targets;
}

const RELATIVE_SPECIFIER = /(?:from\s*|require\(\s*|import\s*)['"](\.[^'"]*)['"]/g;

/**
 * Every byte a consumer loads when it imports `entry`: the entry file plus,
 * transitively, the relative chunks it pulls in from inside `dist`.
 *
 * Reading only the entry file would be a false negative under code splitting —
 * a bundler is free to move the whole of `sockets` into a shared chunk and
 * leave the entry a one-line re-export, and an absence assertion over that one
 * line would be green while the consumer still downloads it.
 */
export function reachableText(entry: string): string {
  const seen = new Set<string>();
  const parts: string[] = [];
  const visit = (file: string): void => {
    if (seen.has(file) || !existsSync(file) || !statSync(file).isFile()) return;
    seen.add(file);
    const text = readFileSync(file, 'utf8');
    parts.push(text);
    for (const match of text.matchAll(RELATIVE_SPECIFIER)) {
      const base = resolve(file, '..', match[1]);
      for (const suffix of ['', '.js', '.mjs', '.cjs', '/index.js', '/index.cjs']) {
        if (existsSync(base + suffix) && statSync(base + suffix).isFile()) {
          visit(base + suffix);
          break;
        }
      }
    }
  };
  visit(entry);
  return parts.join('\n');
}

export interface PackedFile {
  path: string;
}

/** `npm pack --dry-run --json`'s file listing for `ts/`. */
export function packListing(): string[] {
  const stdout = execFileSync('npm', ['pack', '--dry-run', '--json', '--ignore-scripts'], {
    cwd: TS_ROOT,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const report = JSON.parse(stdout) as Array<{ files?: PackedFile[] }>;
  return (report[0]?.files ?? []).map((file) => file.path);
}
