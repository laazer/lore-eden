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
import { defineConfig } from 'tsup';

import { PUBLIC_SUBPATHS } from './src/surface';

/** `{ panes: 'src/panes/index.ts', … }` — the name becomes `dist/<name>.*`. */
const areaEntries = Object.fromEntries(
  PUBLIC_SUBPATHS.map((entry) => [entry.dir, `src/${entry.dir}/index.ts`]),
);

export default defineConfig({
  entry: { index: 'src/index.ts', ...areaEntries },
  format: ['esm', 'cjs'],
  dts: true,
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
