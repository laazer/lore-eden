/**
 * The dev host for the fixture gallery.
 *
 * Outside `src/` on purpose: it is a page, not a module a consumer installs.
 * `npm pack` cannot reach it (`files: ["dist"]`), `tsup` builds no entry for it,
 * and the export map names it nowhere.
 *
 * It mounts through `mountGallery` rather than rendering `<Gallery/>` itself, so
 * the component has an importer inside `src/` — see `src/gallery/mount.ts` for
 * why that matters to the primitive census.
 */

import { mountGallery } from '../src/gallery/mount';

const container = document.getElementById('gallery');
if (container === null) {
  // Loud, not silent: an absent mount point means the host page and this module
  // disagree, and a blank page with no message is the hardest version of that to
  // diagnose.
  throw new Error('gallery-host/index.html has no #gallery element to mount into');
}

mountGallery(container);
