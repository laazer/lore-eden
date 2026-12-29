import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';

import {
  SRC,
  emittedStylesheetAreas,
  exportsMap,
  exportsMapOrThrow,
  isStylesheetKey,
  loadSurface,
  packageJson,
  readmeText,
  sourceFiles,
  srcDirectories,
} from './surfaceFixture';

/**
 * The export boundary of `@lore-eden/ui`, checked against the manifest.
 *
 * Only the `.css` half of AC1's key set needs the build: which areas ship a
 * stylesheet is a property of the emitted output, not of `src` (see
 * `emittedStylesheetAreas`). That half fails naming `npm run build` when
 * `ts/dist` is absent or stale — it never skips.
 *
 * AC1  the export map's keys, and `types` before every runtime condition
 * AC2  surface.ts classifies every directory exactly once
 * AC8  the package is pinnable (metadata half; the tarball half is packaging.test.ts)
 * AC10 src/components/ is dissolved into src/controls/
 * AC11 the README table cannot drift from PUBLIC_SUBPATHS
 *
 * Every absence assertion below carries its control in this same file: an
 * empty scan makes "X is not there" green for nothing, and a suite of absence
 * assertions over an empty scan is green all at once.
 */

const TIERS = ['primitive', 'adapter'];

/** The export keys the map must carry, derived — never hand-listed. */
async function expectedExportKeys(): Promise<string[]> {
  const { PUBLIC_SUBPATHS } = await loadSurface();
  return [
    '.',
    ...PUBLIC_SUBPATHS.map((entry) => entry.subpath),
    './styles.css',
    // Derived from the emitted stylesheets, never from a scan of `src`: the
    // map was written from that scan and so was this expectation, so the two
    // agreed with each other and both missed `./surfaces.css`.
    ...emittedStylesheetAreas().map((area) => `./${area}.css`),
  ].sort();
}

describe('surface.ts is the public/internal split (AC2)', () => {
  // Control. Every classification assertion below is a statement about this
  // scan; if it found nothing, they are all vacuously true at once.
  it('control: the scan of ts/src finds at least 20 top-level directories', () => {
    expect(srcDirectories().length).toBeGreaterThanOrEqual(20);
  });

  it('classifies every directory under ts/src exactly once', async () => {
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    // Exactly once, not at least once: a directory listed as both public and
    // internal would satisfy an `includes` check from either side.
    const counts = Object.fromEntries(
      srcDirectories().map((dir) => [
        dir,
        PUBLIC_SUBPATHS.filter((entry) => entry.dir === dir).length +
          INTERNAL_DIRS.filter((name) => name === dir).length,
      ]),
    );
    const expected = Object.fromEntries(srcDirectories().map((dir) => [dir, 1]));
    expect(counts).toEqual(expected);
  });

  it('classifies no directory that does not exist', async () => {
    // Kills the mutant that reaches full coverage by listing phantom areas.
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    const named = [...PUBLIC_SUBPATHS.map((entry) => entry.dir), ...INTERNAL_DIRS];
    expect(named.filter((dir) => !srcDirectories().includes(dir))).toEqual([]);
  });

  it('gives every public entry a ./<dir> subpath and a declared tier', async () => {
    const { PUBLIC_SUBPATHS } = await loadSurface();
    expect(PUBLIC_SUBPATHS.length).toBeGreaterThanOrEqual(15);
    const malformed = PUBLIC_SUBPATHS.filter(
      (entry) => entry.subpath !== `./${entry.dir}` || !TIERS.includes(entry.tier),
    );
    expect(malformed).toEqual([]);
  });

  it('keeps util and the fixture gallery internal', async () => {
    // `components` was the second internal directory when this test was
    // written, and AC10 dissolves it into `src/controls/` in the same change:
    // a list naming it would then name a directory that does not exist, which
    // `classifies no directory that does not exist` above forbids, and AC10's
    // own `no longer has a src/components directory` makes impossible. One
    // internal directory is left, and the count still adds up — 19 public
    // areas plus `util` is the 20 the scan control requires.
    //
    // `gallery` is the second (lor-extract-lore-56). It lives INSIDE `src/`
    // rather than beside it because `ts_primitive_census_check.cjs` refuses a
    // primitive with no importer under `src` — a barrel re-export is not an
    // importer and a test is not an importer — so the gallery is what makes the
    // five new primitives legal. It is internal rather than public for the
    // opposite reason: it is a dev surface, tsup builds no entry for it, and a
    // consumer that could pin `./gallery` would be pinning our fixtures.
    const { PUBLIC_SUBPATHS, INTERNAL_DIRS } = await loadSurface();
    expect([...INTERNAL_DIRS].sort()).toEqual(['gallery', 'util']);
    expect(PUBLIC_SUBPATHS.map((entry) => entry.dir)).not.toContain('util');
    expect(PUBLIC_SUBPATHS.map((entry) => entry.dir)).not.toContain('gallery');
  });

  it('tiers sockets and instances as adapters, and nothing else', async () => {
    // The tier is what AC3's enforcement test measures. If everything were
    // tiered `primitive` the enforcement loop would include the two areas it
    // exists to exempt; if everything were `adapter` it would be empty.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const adapters = PUBLIC_SUBPATHS.filter((entry) => entry.tier === 'adapter').map((e) => e.dir);
    expect([...adapters].sort()).toEqual(['instances', 'sockets']);
  });
});

describe('the export map (AC1)', () => {
  it('control: ts/package.json declares an exports map with at least 20 keys', () => {
    // Without this, every "the keys are exactly …" comparison could be
    // satisfied by an absent or empty map in some future rewrite.
    const map = exportsMap();
    expect(map, 'ts/package.json declares no `exports` field').toBeTruthy();
    expect(Object.keys(map ?? {}).length).toBeGreaterThanOrEqual(20);
  });

  it('control: the build emits at least one per-area stylesheet', () => {
    // The per-area `.css` half of the key set is derived from this scan; an
    // empty one would make the key-set equality below green for nothing.
    expect(emittedStylesheetAreas().length).toBeGreaterThanOrEqual(1);
  });

  it('declares exactly the public subpaths, the root, the aggregate and one key per area with CSS', async () => {
    expect(Object.keys(exportsMapOrThrow()).sort()).toEqual(await expectedExportKeys());
  });

  it('exposes no internal area and no wildcard key', async () => {
    // A subset check would pass on a map that also carried './util'; the
    // equality above covers it, and this names the failure when it happens.
    const keys = Object.keys(exportsMapOrThrow());
    expect(keys).not.toContain('./util');
    expect(keys).not.toContain('./components');
    expect(keys.filter((key) => key.includes('*'))).toEqual([]);
  });

  it('lists types before import and require on every JavaScript subpath', async () => {
    // TypeScript resolves the first matching condition, so `types` after a
    // runtime condition silently resolves the wrong thing while looking right.
    const map = exportsMapOrThrow();
    const wrong: string[] = [];
    for (const [key, entry] of Object.entries(map)) {
      if (isStylesheetKey(key)) continue;
      if (!entry || typeof entry !== 'object' || Array.isArray(entry)) {
        wrong.push(`${key}: not a condition object`);
        continue;
      }
      const conditions = Object.keys(entry as Record<string, unknown>);
      if (conditions[0] !== 'types') wrong.push(`${key}: first condition is ${conditions[0]}`);
      for (const runtime of ['import', 'require']) {
        if (!conditions.includes(runtime)) wrong.push(`${key}: no ${runtime} condition`);
        else if (conditions.indexOf('types') > conditions.indexOf(runtime)) {
          wrong.push(`${key}: types after ${runtime}`);
        }
      }
    }
    expect(wrong).toEqual([]);
  });

  it('points every stylesheet subpath at a .css file', async () => {
    const map = exportsMapOrThrow();
    const stylesheetKeys = Object.keys(map).filter(isStylesheetKey);
    expect(stylesheetKeys.length).toBeGreaterThanOrEqual(2);
    const wrong = stylesheetKeys.filter((key) => {
      const target = map[key];
      return typeof target !== 'string' || !target.endsWith('.css');
    });
    expect(wrong).toEqual([]);
  });

  it('resolves neither main nor types into src/', () => {
    // `main`/`types` pointing at src/index.ts is how the package ships raw
    // TypeScript today; a consumer that ignores `exports` must not find it.
    const pkg = packageJson();
    for (const field of ['main', 'types', 'module']) {
      const value = pkg[field];
      if (value === undefined) continue;
      expect(String(value), `package.json ${field}`).not.toMatch(/(^|\/)src\//);
    }
  });

  it('declares a build script, which the build-output tests name when dist is stale', () => {
    const scripts = (packageJson().scripts ?? {}) as Record<string, string>;
    expect(Object.keys(scripts)).toContain('build');
  });
});

describe('the root entry is tokens and theme only (AC1)', () => {
  const indexText = (): string => readFileSync(join(SRC, 'index.ts'), 'utf8');
  const reExports = (): string[] =>
    [...indexText().matchAll(/export\s+(?:\*|\{[^}]*\}|type\s+\{[^}]*\})\s+from\s+'([^']+)'/g)].map(
      (match) => match[1],
    );

  it('control: the scan of src/index.ts finds at least two re-export statements', () => {
    // Without this, renaming or emptying index.ts would make "it re-exports
    // nothing it should not" green while the barrel lived on elsewhere.
    expect(reExports().length).toBeGreaterThanOrEqual(2);
  });

  it('re-exports tokens and theme and nothing else', () => {
    expect([...new Set(reExports())].sort()).toEqual(['./theme', './tokens']);
  });
});

describe('the package is pinnable (AC8, metadata)', () => {
  it('is not private and carries version 0.2.0', () => {
    const pkg = packageJson();
    expect(pkg.private).toBeUndefined();
    expect(pkg.version).toBe('0.2.0');
  });

  it('ships dist and only dist', () => {
    expect(packageJson().files).toEqual(['dist']);
  });
});

describe('src/components is dissolved into src/controls (AC10)', () => {
  it('no longer has a src/components directory', () => {
    expect(existsSync(join(SRC, 'components'))).toBe(false);
  });

  it('has moved TabView into src/controls', () => {
    expect(existsSync(join(SRC, 'controls', 'TabView.tsx'))).toBe(true);
  });

  it('control: the import scan reads at least 30 source and test files', () => {
    // The "nothing imports components/" assertion below is a statement about
    // this scan.
    expect(scannedFiles().length).toBeGreaterThanOrEqual(30);
  });

  it('leaves no importer of components/ behind', () => {
    // Matched against the specifier of a real `import`/`require`/`from`, not
    // against any quoted substring in the file. The looser pattern this
    // started as let `[^'"]*` run across newlines, so a quote above a comment
    // and a quote below it bracketed the prose between them — it flagged this
    // file's own docstring, and `tests/menus.test.tsx`, for naming the old
    // path in a sentence. The assertion is the same: nothing *imports* from
    // `components/`.
    const specifier = /(?:from|import|require\(|vi\.mock\()\s*['"]([^'"]+)['"]/g;
    const offenders = scannedFiles().filter((file) =>
      [...readFileSync(file, 'utf8').matchAll(specifier)].some((match) =>
        /(^|\/)components\//.test(match[1]),
      ),
    );
    expect(offenders).toEqual([]);
  });

  it('exports TabView, TAB_DIVIDER and reconcileSelection from controls at runtime', async () => {
    // A runtime import, not a grep: a barrel line that re-exports a file that
    // does not export the symbol is green to a text search and red to a build.
    const controls = await import(
      /* @vite-ignore */ pathToFileURL(join(SRC, 'controls', 'index.ts')).href
    );
    expect(typeof controls.TabView).toBe('function');
    expect(controls.TAB_DIVIDER).toBeDefined();
    expect(typeof controls.reconcileSelection).toBe('function');
  });

  it('re-exports the TabView types from controls', () => {
    // Types vanish at runtime, so this one is necessarily textual.
    const barrel = readFileSync(join(SRC, 'controls', 'index.ts'), 'utf8');
    for (const name of ['TabDefinition', 'TabEntry', 'TabViewProps']) {
      expect(barrel, `src/controls/index.ts re-exports ${name}`).toContain(name);
    }
  });
});

function scannedFiles(): string[] {
  return [...sourceFiles(), ...testFiles()].filter((file) => /\.tsx?$/.test(file));
}

function testFiles(): string[] {
  const dir = join(SRC, '..', 'tests');
  return existsSync(dir) ? readdirSync(dir).map((entry) => join(dir, entry)) : [];
}

/** `ts/README.md`'s "Public surface" section, or `''` when the heading is gone. */
const section = (): string => {
  const text = readmeText();
  const start = text.search(/^##+\s+Public surface\s*$/m);
  if (start < 0) return '';
  const rest = text.slice(start + 1);
  const end = rest.search(/^##\s+/m);
  return end < 0 ? rest : rest.slice(0, end);
};

describe('the README table cannot drift from the contract (AC11)', () => {
  /** `| \`./panes\` | primitive | … |` → `{subpath: './panes', tier: 'primitive'}`. */
  const rows = (): Array<{ subpath: string; tier: string }> =>
    section()
      .split('\n')
      .filter((line) => line.trim().startsWith('|'))
      .map((line) =>
        line
          .split('|')
          .slice(1, -1)
          .map((cell) => cell.trim().replace(/`/g, '')),
      )
      .filter((cells) => /^\.\/[a-z-]+$/.test(cells[0] ?? ''))
      .map((cells) => ({ subpath: cells[0], tier: (cells[1] ?? '').toLowerCase() }));

  it('control: the Public surface section parses at least 10 table rows', () => {
    // Without this, a renamed heading or a reformatted table would make the
    // equality below compare two empty lists and pass.
    expect(section()).not.toBe('');
    expect(rows().length).toBeGreaterThanOrEqual(10);
  });

  it('states the tier rule', () => {
    const text = section().toLowerCase();
    for (const term of ['primitive', 'adapter', 'i/o']) {
      expect(text, `the Public surface section states "${term}"`).toContain(term);
    }
  });

  it('lists exactly the subpaths in PUBLIC_SUBPATHS', async () => {
    const { PUBLIC_SUBPATHS } = await loadSurface();
    expect(rows().map((row) => row.subpath).sort()).toEqual(
      PUBLIC_SUBPATHS.map((entry) => entry.subpath).sort(),
    );
  });

  it('gives each subpath the tier surface.ts gives it', async () => {
    // Subpath equality alone leaves the tier column free to say the opposite
    // of the contract it documents.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const documented = Object.fromEntries(rows().map((row) => [row.subpath, row.tier]));
    const declared = Object.fromEntries(
      PUBLIC_SUBPATHS.map((entry) => [entry.subpath, entry.tier as string]),
    );
    expect(documented).toEqual(declared);
  });
});

describe("the README's own examples resolve against the map (AC11)", () => {
  /**
   * Every `import { … } from '@lore-eden/ui'` in the README, with the symbols
   * it names and the line it sits on.
   *
   * The table above is derived from `PUBLIC_SUBPATHS` and so cannot drift.
   * The code samples underneath it are hand-written and are the half a reader
   * actually copies, so they are the half that drifts — and a sample that
   * imports from the bare root a symbol the root does not export is prose
   * contradicting the contract in the same file that documents it.
   */
  const rootImports = (): Array<{ names: string[]; line: number }> => {
    const lines = readmeText().split('\n');
    const found: Array<{ names: string[]; line: number }> = [];
    lines.forEach((text, index) => {
      const match = text.match(/^import\s*\{([^}]*)\}\s*from\s*'@lore-eden\/ui'\s*;?\s*$/);
      if (!match) return;
      const names = match[1]
        .split(',')
        .map((name) => name.trim().replace(/^type\s+/, '').split(/\s+as\s+/)[0])
        .filter((name) => name.length > 0);
      found.push({ names, line: index + 1 });
    });
    return found;
  };

  /** The symbols `.` actually resolves to, read off the emitted declaration. */
  const rootExports = (): string => {
    const types = join(SRC, '..', 'dist', 'index.d.ts');
    if (!existsSync(types)) {
      throw new Error('ts/dist/index.d.ts is not emitted — run `npm run build` in ts/.');
    }
    return readFileSync(types, 'utf8');
  };

  it('control: the README imports from the bare package root at least twice', () => {
    // Without this, a reformatted sample makes the assertion below compare an
    // empty list and pass for nothing.
    //
    // The bound was written as `>= 3` while four of the six root samples were
    // still wrong. `.` resolves to tokens plus theme, so exactly two samples
    // can legitimately import from the root — the tokens one and the theme one
    // — and the other four now name their own subpath. Three was therefore a
    // count of the defect, not of the contract, and holding it would mean
    // inventing a third root sample to keep a control green.
    expect(rootImports().length).toBeGreaterThanOrEqual(2);
  });

  it('control: the root declaration declares the symbols the root does export', () => {
    // The probe can see a symbol that is there. `tokens` and `ThemeProvider`
    // are the root's whole point, so their absence would mean the reader, not
    // the README, is broken.
    const declared = rootExports();
    for (const name of ['tokens', 'ThemeProvider']) {
      expect(declared, `dist/index.d.ts declares ${name}`).toMatch(
        new RegExp(`\\b${name}\\b`),
      );
    }
  });

  it('imports from the root only symbols the root exports', () => {
    // `.` resolves to tokens + theme and nothing else; every other area is
    // reached by its own subpath. A sample that writes
    // `import { Field } from '@lore-eden/ui'` tells the reader to write an
    // import that does not type-check and is undefined at runtime.
    const declared = rootExports();
    const unexported = rootImports().flatMap(({ names, line }) =>
      names
        .filter((name) => !new RegExp(`\\b${name}\\b`).test(declared))
        .map((name) => `README.md:${line} imports ${name} from the root`),
    );
    expect(unexported).toEqual([]);
  });
});

/**
 * The section states what a consumer receives, not only which subpaths exist (S8).
 *
 * The third obligation S8 put on the sourcemap decision: the tarball's
 * contents must not be something a consumer unpacks it to learn. A consumer
 * reading this section should be able to say, before installing, that they get
 * ESM, CommonJS, declarations and stylesheets — and no sourcemaps.
 */
describe('the README says what the tarball ships (S8)', () => {
  it('control: the Public surface section is found and is more than a heading', () => {
    // Every "the section says X" assertion below is a claim about this text.
    expect(section()).not.toBe('');
    expect(section().split('\n').length).toBeGreaterThanOrEqual(20);
  });

  it('names what a consumer receives beyond the emitted JavaScript', () => {
    // Weakness this exposes: a section that lists 19 subpaths and a tier rule
    // reads as complete while saying nothing about the artifact's shape, so
    // "does it ship types?" and "can I debug it?" are answered by unpacking.
    const text = section().toLowerCase();
    const missing = [
      ['declarations', /\.d\.ts|declaration|types/.test(text)],
      ['CommonJS as well as ESM', /commonjs|\.cjs/.test(text)],
      ['stylesheets', /stylesheet|\.css/.test(text)],
    ]
      .filter(([, present]) => !present)
      .map(([what]) => what);
    expect(missing, 'the Public surface section states what the tarball carries').toEqual([]);
  });

  it('states that no sourcemap ships, and why that is a decision', () => {
    // Pinned to the answer S8 gave, like the packaging test: prose saying
    // "sourcemaps are included" would be wrong against `sourcemap: false`, and
    // prose saying nothing leaves the disclosure question unanswered where the
    // consumer looks for it.
    const text = section().toLowerCase();
    expect(text, 'the Public surface section mentions sourcemaps').toMatch(/source\s?map/);
    expect(text, 'and says they are not shipped').toMatch(/\bno\b|\bnot\b|without/);
  });
});
