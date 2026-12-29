/**
 * Mount the gallery into a host page.
 *
 * The seam between `src/gallery` and `ts/gallery-host/`, and the reason it is a
 * function rather than the host importing `Gallery` directly: the host is
 * outside `src/`, so a host-only import would leave `Gallery` a primitive with
 * no importer under `src` — which the primitive census refuses, and which the
 * gallery exists to stop happening to the five new primitives.
 *
 * `react-dom/client` is imported here and nowhere else in the kit. This module
 * is never built into `dist/`: the entry map is derived from `PUBLIC_SUBPATHS`,
 * and `gallery` is internal.
 */

import { createElement } from 'react';
import { createRoot } from 'react-dom/client';

import { ThemeProvider } from '../theme';
import { Gallery } from './Gallery';

/**
 * Render the gallery into `container`, and return the root so a host can stop it.
 *
 * Wrapped in `ThemeProvider`, which is what publishes the token custom properties
 * the primitives draw with. Without it every `var(--…)` in the sheets resolves to
 * nothing and the gallery renders unstyled — which would make the gallery lie
 * about the kit it exists to show.
 */
export function mountGallery(container: HTMLElement): ReturnType<typeof createRoot> {
  const root = createRoot(container);
  root.render(createElement(ThemeProvider, null, createElement(Gallery)));
  return root;
}
