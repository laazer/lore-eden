import { existsSync, readFileSync, statSync } from 'node:fs';
import { basename, join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  DIST,
  areasWithStylesheets,
  conditionTargets,
  distJavaScript,
  distStylesheets,
  exportsMapOrThrow,
  loadSurface,
  reachableText,
  requireFreshDist,
  sourceFiles,
} from './surfaceFixture';

/**
 * What the build actually emits.
 *
 * AC3 a primitive's output never reaches sockets/ or instances/
 * AC4 importing one area does not pull another
 * AC5 no emitted JavaScript imports a stylesheet; the aggregate is generated
 * AC6 every public subpath emits ESM, CommonJS and a .d.ts
 *
 * These tests read `ts/dist`. When it is absent or older than `ts/src` they
 * FAIL, naming `npm run build` — they never skip. A skipped build-output test
 * is a green suite proving nothing, and it is green for exactly as long as
 * nobody builds.
 *
 * Every absence assertion here is paired with a control in this same file
 * that finds, in the same run, the thing the absence assertion claims is
 * absent elsewhere. The controls are written against the emitted entries
 * alone, so they are green both before and after the tier change: none of
 * them depends on the `src/index.ts` barrel the change deletes.
 */

/**
 * Markers that identify one area inside a bundle.
 *
 * Each is a symbol or a runtime string literal, never prose: the first
 * markers tried here were taken from doc comments, and a bundler strips
 * comments, so the "absent" assertions were green and the controls were green
 * for the same empty reason. A marker's own area is asserted to contain it,
 * and `markers appear only in their own area's source` below proves each
 * still means the area it names.
 */
const AREA_MARKERS: Record<string, string[]> = {
  sockets: ['ReconnectingSocket', 'createWebSocketThinkingTransport', 'openEventStream'],
  instances: ['InstancesApiError', 'Could not load instances'],
};
const ADAPTER_MARKERS = Object.values(AREA_MARKERS).flat();
const CHAT_MARKER = 'react-markdown';

/** The emitted runtime files a consumer loads for one export subpath. */
function runtimeTargets(subpath: string): string[] {
  const targets = conditionTargets(subpath);
  return [targets.import, targets.require, targets.default].filter(
    (target): target is string => typeof target === 'string' && existsSync(target),
  );
}

function reachableFromSubpath(subpath: string): string {
  return runtimeTargets(subpath).map(reachableText).join('\n');
}

describe('the build output exists and is current', () => {
  it('fails naming `npm run build` when ts/dist is missing or stale', () => {
    // The freshness rule itself, named as a test so the suite says out loud
    // what every other test in this file silently depends on.
    expect(() => requireFreshDist()).not.toThrow();
  });

  it('control: ts/dist holds at least one emitted JavaScript file', () => {
    expect(distJavaScript().length).toBeGreaterThanOrEqual(1);
  });
});

describe('every public subpath is consumable from both module systems (AC6)', () => {
  it('control: PUBLIC_SUBPATHS enumerates at least 15 entries', async () => {
    // The loops below are over this list; an empty one makes them all pass.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    expect(PUBLIC_SUBPATHS.length).toBeGreaterThanOrEqual(15);
  });

  it('emits ESM, CommonJS and a .d.ts for every entry in PUBLIC_SUBPATHS', async () => {
    // Enumerated from surface.ts, never hand-listed, so a subpath added later
    // is covered without editing this test.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    expect(PUBLIC_SUBPATHS.length).toBeGreaterThanOrEqual(15);
    const missing: string[] = [];
    for (const entry of PUBLIC_SUBPATHS) {
      const targets = conditionTargets(entry.subpath);
      for (const condition of ['types', 'import', 'require']) {
        const target = targets[condition];
        if (!target) missing.push(`${entry.subpath}: no ${condition} condition`);
        else if (!existsSync(target)) missing.push(`${entry.subpath}: ${condition} -> missing file`);
        else if (statSync(target).size === 0) missing.push(`${entry.subpath}: ${condition} -> empty`);
      }
    }
    expect(missing).toEqual([]);
  });

  it('emits a require target that is really CommonJS, not the ESM file twice', async () => {
    // Pointing `require` and `import` at the same ESM file satisfies a
    // file-exists check and throws ERR_REQUIRE_ESM in the Jest consumer AC7
    // names. This is the mutation that check cannot see.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const wrong: string[] = [];
    for (const entry of PUBLIC_SUBPATHS) {
      const targets = conditionTargets(entry.subpath);
      if (!targets.import || !targets.require) continue;
      if (targets.import === targets.require) {
        wrong.push(`${entry.subpath}: import and require resolve to the same file`);
        continue;
      }
      if (!existsSync(targets.require) || !existsSync(targets.import)) continue;
      const cjs = readFileSync(targets.require, 'utf8');
      const esm = readFileSync(targets.import, 'utf8');
      // `exports.x = …`, `module.exports = …`, and the getter form a bundler
      // emits for a re-export barrel — `Object.defineProperty(exports, "x",
      // {get…})` — are all CommonJS. Only the first two were recognised at
      // first, which called three barrel entries (`./tokens`, `./theme`,
      // `./controls`) not-CommonJS while `require()` on them worked. The
      // claim is unchanged: the require target must export through the
      // CommonJS object, not be the ESM file under a second name.
      if (!/module\.exports|exports\.[A-Za-z_$]|Object\.defineProperty\(\s*exports/.test(cjs)) {
        wrong.push(`${entry.subpath}: require target has no CommonJS export`);
      }
      if (/^\s*export[\s{*]/m.test(cjs)) {
        wrong.push(`${entry.subpath}: require target uses ESM export syntax`);
      }
      if (!/^\s*export[\s{*]/m.test(esm)) {
        wrong.push(`${entry.subpath}: import target has no ESM export`);
      }
    }
    expect(wrong).toEqual([]);
  });

  it('emits declarations that declare something', async () => {
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const wrong: string[] = [];
    for (const entry of PUBLIC_SUBPATHS) {
      const types = conditionTargets(entry.subpath).types;
      if (!types || !existsSync(types)) continue;
      if (!types.endsWith('.d.ts')) wrong.push(`${entry.subpath}: types target is not a .d.ts`);
      else if (!/\b(declare|export)\b/.test(readFileSync(types, 'utf8'))) {
        wrong.push(`${entry.subpath}: types target declares nothing`);
      }
    }
    expect(wrong).toEqual([]);
  });

  /**
   * The declaration a consumer resolves for `subpath` under one runtime
   * condition, walked the way TypeScript walks a conditions object: keys in
   * their written order, `types` and the named runtime condition both
   * matching, `default` matching last, and a nested object walked the same
   * way. A flat `types` sitting first therefore answers for `require` as
   * well as for `import`.
   */
  const resolvedTypes = (subpath: string, runtime: 'import' | 'require'): string | undefined => {
    const matches = ['types', runtime, 'default'];
    const walk = (entry: unknown): string | undefined => {
      if (typeof entry === 'string') return entry;
      if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return undefined;
      for (const [key, value] of Object.entries(entry as Record<string, unknown>)) {
        if (!matches.includes(key)) continue;
        const hit = walk(value);
        if (hit) return hit;
      }
      return undefined;
    };
    return walk(exportsMapOrThrow()[subpath]);
  };

  it('control: the build emits a CommonJS declaration beside every ESM one', async () => {
    // The assertion below says the map must name these files. If the build
    // did not emit them it would be asking for something that does not exist,
    // and the failure would belong to tsup rather than to the export map.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    expect(PUBLIC_SUBPATHS.length).toBeGreaterThanOrEqual(15);
    const absent = PUBLIC_SUBPATHS.filter(
      (entry) => !existsSync(join(DIST, `${entry.dir}.d.cts`)),
    ).map((entry) => entry.subpath);
    expect(absent).toEqual([]);
  });

  it('control: the condition walker resolves the import condition to a declaration', async () => {
    // Without this, "require resolves to the wrong declaration" could be a
    // statement about a walker that resolves nothing at all.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const unresolved = PUBLIC_SUBPATHS.filter(
      (entry) => !resolvedTypes(entry.subpath, 'import')?.endsWith('.d.ts'),
    ).map((entry) => entry.subpath);
    expect(unresolved).toEqual([]);
  });

  it('resolves a CommonJS declaration for the require condition, not the ESM .d.ts', async () => {
    // `"type": "module"` makes every `.d.ts` in this package an ES-module
    // declaration. A flat `types` key is the first matching condition for
    // `require` as well as for `import`, so a TypeScript consumer on
    // `module: node16` with CommonJS output resolves the ESM declaration and
    // gets TS1479 — "the referenced file is an ECMAScript module and cannot
    // be imported with 'require'" — on every subpath, measured against an
    // installed tarball. Jest's default runtime is CommonJS, which is the
    // consumer AC6 names, so the `.d.cts` the build already emits for each
    // entry has to be what the `require` condition resolves to.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const wrong: string[] = [];
    for (const entry of PUBLIC_SUBPATHS) {
      const target = resolvedTypes(entry.subpath, 'require');
      if (!target) {
        wrong.push(`${entry.subpath}: the require condition resolves to no declaration`);
      } else if (!target.endsWith('.d.cts')) {
        wrong.push(`${entry.subpath}: require resolves types to ${target}`);
      }
    }
    expect(wrong).toEqual([]);
  });
});

describe('CSS leaves the JavaScript (AC5)', () => {
  it('control: ts/dist holds at least one emitted stylesheet', () => {
    // The two absence assertions below are statements about this scan.
    expect(distStylesheets().length).toBeGreaterThanOrEqual(1);
  });

  it('emits no JavaScript that imports or requires a stylesheet', () => {
    // Jest resolves neither a bare `import './x.css'` nor ESM. A surviving
    // CSS import forces every consumer to configure identity-obj-proxy, which
    // is the transform AC7 exists to refuse.
    const offenders: string[] = [];
    for (const file of distJavaScript()) {
      const text = readFileSync(file, 'utf8');
      for (const match of text.matchAll(
        /(?:from\s*|require\(\s*|import\s*)['"]([^'"]*\.css)['"]/g,
      )) {
        offenders.push(`${basename(file)} -> ${match[1]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('emits a sibling dist/<area>.css for every src area that ships CSS', () => {
    const missing = areasWithStylesheets().filter(
      (area) => !existsSync(join(DIST, `${area}.css`)),
    );
    expect(areasWithStylesheets().length).toBeGreaterThanOrEqual(1);
    expect(missing).toEqual([]);
  });

  it('declares an export key for every stylesheet the build emits', () => {
    // AC1 asks for "one `./<area>.css` per area that ships CSS". Which areas
    // ship CSS is a fact about `dist`, not about `src`: an area whose own
    // directory holds no `.css` file still emits one when it imports a
    // stylesheet from another area, and `src/surfaces/` does exactly that —
    // it pulls `src/panes/paneChrome.css` through ContainerPane, so the build
    // emits `dist/surfaces.css`. The key set derived from a `src` scan misses
    // it, and the file then ships in the tarball, is named in the generated
    // aggregate, and resolves to ERR_PACKAGE_PATH_NOT_EXPORTED for the
    // consumer who asks for it by name.
    const emitted = distStylesheets()
      .map((file) => basename(file))
      .filter((name) => name !== 'styles.css');
    // Control: an empty scan would make the containment below vacuously true.
    expect(emitted.length).toBeGreaterThanOrEqual(1);
    const declared = Object.keys(exportsMapOrThrow()).filter((key) => key.endsWith('.css'));
    const unexported = emitted
      .map((name) => `./${name}`)
      .filter((key) => !declared.includes(key))
      .sort();
    expect(unexported).toEqual([]);
  });

  it('generates dist/styles.css from exactly the emitted stylesheets', () => {
    // Equality, not containment. Containment passes on a hand-written
    // @import list that still names a stylesheet the build stopped emitting —
    // which is the drift the criterion asks to make impossible.
    const aggregate = join(DIST, 'styles.css');
    expect(existsSync(aggregate), 'ts/dist/styles.css is not emitted').toBe(true);
    const emitted = distStylesheets()
      .map((file) => basename(file))
      .filter((name) => name !== 'styles.css')
      .sort();
    expect(emitted.length).toBeGreaterThanOrEqual(1);
    const text = readFileSync(aggregate, 'utf8');
    const named = [...text.matchAll(/['"(]\.?\/?([A-Za-z0-9_.-]+\.css)['")]/g)]
      .map((match) => match[1])
      .filter((name) => name !== 'styles.css');
    expect([...new Set(named)].sort()).toEqual(emitted);
  });
});

describe('the primitive tier is enforced, not conventional (AC3)', () => {
  // Controls. They depend only on the ./sockets and ./instances entries being
  // emitted, so they are green before and after the tier change.
  it('control: markers appear only in their own area under ts/src', () => {
    // A marker that leaked into a second area would make the absence
    // assertion below mean something other than "does not reach the adapter".
    const strays: string[] = [];
    for (const [area, markers] of Object.entries(AREA_MARKERS)) {
      for (const file of sourceFiles()) {
        if (!/\.tsx?$/.test(file) || file.includes(`/src/${area}/`)) continue;
        const text = readFileSync(file, 'utf8');
        for (const marker of markers) {
          if (text.includes(marker)) strays.push(`${marker} in ${file}`);
        }
      }
    }
    expect(strays).toEqual([]);
  });

  it('control: the ./sockets output reaches every sockets marker', () => {
    const text = reachableFromSubpath('./sockets');
    for (const marker of AREA_MARKERS.sockets) expect(text).toContain(marker);
  });

  it('control: the ./instances output reaches every instances marker', () => {
    const text = reachableFromSubpath('./instances');
    for (const marker of AREA_MARKERS.instances) expect(text).toContain(marker);
  });

  it('control: at least ten primitive entries have output to read', async () => {
    // An absence assertion looped over an empty list is green for nothing.
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const readable = PUBLIC_SUBPATHS.filter(
      (entry) => entry.tier === 'primitive' && runtimeTargets(entry.subpath).length > 0,
    );
    expect(readable.length).toBeGreaterThanOrEqual(10);
  });

  it('reaches no adapter module from any primitive entry', async () => {
    const { PUBLIC_SUBPATHS } = await loadSurface();
    const offenders: string[] = [];
    for (const entry of PUBLIC_SUBPATHS) {
      if (entry.tier !== 'primitive') continue;
      const text = reachableFromSubpath(entry.subpath);
      for (const marker of ADAPTER_MARKERS) {
        if (text.includes(marker)) offenders.push(`${entry.subpath} reaches "${marker}"`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

describe('importing one area does not pull another (AC4)', () => {
  it('control: the ./chat output reaches react-markdown', () => {
    // The marker is real and the probe can see it. Without this, the absence
    // assertion below is green whenever the probe reads the wrong files.
    expect(reachableFromSubpath('./chat')).toContain(CHAT_MARKER);
  });

  it('control: the ./panes output is non-empty', () => {
    expect(reachableFromSubpath('./panes').length).toBeGreaterThan(200);
  });

  it('does not reach react-markdown from the ./panes output', () => {
    expect(reachableFromSubpath('./panes')).not.toContain(CHAT_MARKER);
  });

  it('declares the chat dependency in exactly one area', () => {
    // Belt and braces on the marker's uniqueness: if a second area grew a
    // react-markdown import, the ./panes assertion would still pass while the
    // marker stopped meaning "chat".
    const map = exportsMapOrThrow();
    const reaching = Object.keys(map)
      .filter((key) => !key.endsWith('.css') && key !== '.')
      .filter((key) => reachableFromSubpath(key).includes(CHAT_MARKER));
    expect(reaching).toEqual(['./chat']);
  });
});
