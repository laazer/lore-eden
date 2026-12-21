/**
 * The build that turns `src/` into something a consumer can install.
 *
 * Three properties are load-bearing, and each is asserted by a test in
 * `tests/distOutput.test.ts` rather than trusted:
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
  sourcemap: true,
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
