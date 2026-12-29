/**
 * The fixture gallery — a dev surface, not a published entry.
 *
 * Internal in `src/surface.ts`: `tsup` builds no entry for it and the export map
 * names it nowhere, so no consumer can pin our fixtures. It lives inside `src/`
 * rather than beside it because the primitive census refuses a primitive with no
 * importer under `src`, and a test is not an importer — so the gallery is what
 * makes the five new primitives legal rather than optional decoration.
 */

export * from './Gallery';
export * from './fixtures';
