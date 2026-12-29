/**
 * The build that turns `src/` into something a consumer can install.
 *
 * Four properties are load-bearing, and each is asserted by a test rather
 * than trusted — the first three in `tests/distOutput.test.ts`, the fourth in
 * `tests/packaging.test.ts`:
 *
 * 1. **CSS leaves the JavaScript.** esbuild extracts every `import './x.css'`
 *    into a sibling stylesheet, so no emitted module asks its consumer to
 *    configure `identity-obj-proxy` or any other CSS transform.
 * 2. **Both module systems.** Jest's default runtime is CommonJS, so an
 *    ESM-only artifact would cost every consumer `--experimental-vm-modules`.
 *    Each entry emits `.js` (ESM), `.cjs` (CommonJS) and `.d.ts`.
 * 3. **One entry per area.** The entry map is derived from `src/surface.ts`,
 *    never hand-listed, so an area added to the surface is built without
 *    anyone remembering to edit this file.
 * 4. **No sourcemaps.** A map's `sourcesContent` carries the whole of `src/`
 *    verbatim into the tarball, which is a disclosure nobody here chose. The
 *    reasoning is written beside the setting below, and pinned by a test over
 *    `npm pack --dry-run --json`.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';

import { defineConfig } from 'tsup';

import { PUBLIC_SUBPATHS } from './src/surface';

/** `{ panes: 'src/panes/index.ts', … }` — the name becomes `dist/<name>.*`. */
const areaEntries = Object.fromEntries(
  PUBLIC_SUBPATHS.map((entry) => [entry.dir, `src/${entry.dir}/index.ts`]),
);

const entries: Record<string, string> = { index: 'src/index.ts', ...areaEntries };

/** Generated, gitignored: one re-export per entry, all in this one folder. */
const DTS_ENTRY_DIR = '.dts-entry';

/**
 * The same entries for the declaration build, as re-exports in one folder.
 *
 * The declaration plugin tsup bundles (rollup-plugin-dts) starts a new
 * TypeScript program whenever the next entry sits in a different folder from
 * the last. One folder per area made that 19 programs, each holding the whole
 * project: 2.8 GB, against 0.6 GB this way, for byte-identical output. Over
 * the heap limit it dies with `ERR_WORKER_OUT_OF_MEMORY` and no mention of
 * declarations. `tests/buildMemory.test.ts` builds under a limit the
 * per-folder form cannot meet.
 */
function dtsEntries(): Record<string, string> {
  mkdirSync(DTS_ENTRY_DIR, { recursive: true });
  return Object.fromEntries(
    Object.entries(entries).map(([name, source]) => {
      if (/\bexport\s+default\b|\bas\s+default\b/.test(readFileSync(source, 'utf8'))) {
        throw new Error(
          `${source} has a default export, which \`export *\` does not carry: its types would be ` +
            'missing from the package. Name the export, or teach dtsEntries() to re-export it.',
        );
      }
      const stub = `${DTS_ENTRY_DIR}/${name}.ts`;
      writeFileSync(stub, `export * from '../${source.replace(/\.ts$/, '')}';\n`);
      return [name, stub];
    }),
  );
}

export default defineConfig({
  entry: entries,
  format: ['esm', 'cjs'],
  dts: { entry: dtsEntries() },
  // Decided, not defaulted (S8). Nothing in this repository debugs `dist/`
  // — every test file imports `src` by relative path — so a map buys an
  // installed consumer only the ability to read our annotated source. A map
  // carries that source verbatim in `sourcesContent`, 2.75 MB across 80
  // files, and `files: ["dist"]` ships all of it while the pack-listing and
  // smoke guards stay green, because a map is a `.map` and its `sources`
  // point inside `dist/`. Stripping `sourcesContent` instead would leave an
  // inert map referencing files the tarball does not carry: cost, no reader.
  // Turning these back on is a disclosure choice; make it deliberately, and
  // record the new answer in the AC12 test that this value is pinned by.
  sourcemap: false,
  clean: true,
  // Shared modules become chunks rather than being duplicated into every
  // entry that touches them. The absence tests in distOutput.test.ts follow
  // relative specifiers out of an entry and into its chunks for this reason:
  // reading the entry file alone would call a dependency absent while the
  // consumer still downloads it.
  splitting: true,
  treeshake: true,
  target: 'es2022',
  outDir: 'dist',
});
