/**
 * The dev server for the fixture gallery, and nothing else.
 *
 * The package itself is built by `tsup` (see `tsup.config.ts`); this config
 * exists so `ts/gallery-host/index.html` is reachable at a URL. Nothing here
 * affects `dist/`, and `npm pack` cannot see the host at all.
 *
 * `vite` is pinned to `^5.4` deliberately. `vitest@2.1.9` declares `vite ^5.0.0`
 * and 5.4.21 is already resolved, so a newer major installs a SECOND vite tree
 * whose `vite/client` types diverge from the one vitest type-checks against —
 * and the breakage then surfaces as a type error in vitest rather than in vite.
 *
 * No `@vitejs/plugin-react`: `tsconfig`'s `jsx` is `react-jsx` and esbuild
 * handles the automatic runtime, so the plugin buys Fast Refresh and a second
 * dependency.
 */
import { defineConfig } from 'vite';

export default defineConfig({
  root: 'gallery-host',
  server: { open: '/' },
  build: { outDir: '../gallery-dist', emptyOutDir: true },
});
