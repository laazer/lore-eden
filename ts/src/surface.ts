/**
 * The public surface of `@lore-eden/ui`, as data.
 *
 * The split between what a consumer may import and what is the package's own
 * plumbing is a contract, and a contract written only in prose drifts from the
 * `exports` map it describes. So it lives here, once, and three things are
 * derived from it rather than restated: the export map's keys, the README's
 * table, and the tests that enforce both.
 *
 * The rule:
 *
 * - a **primitive** takes no data dependency and performs no I/O. It renders,
 *   computes, or holds state, and a consumer can use it without owning a
 *   server;
 * - an **adapter** is public, but knows a wire format or an endpoint. It is
 *   exported because applications want it, not because it is foundational, and
 *   tiering it says so out loud;
 * - an **internal** directory is the package's own plumbing. Exporting it would
 *   turn every helper inside it into something a consumer can pin.
 *
 * Adding a directory under `src/` without classifying it here is a test
 * failure, not an oversight that ships.
 */

export type Tier = 'primitive' | 'adapter';

export interface PublicSubpath {
  /** The export key a consumer writes, e.g. `./panes`. */
  subpath: string;
  /** The directory under `src/` it resolves to. */
  dir: string;
  tier: Tier;
}

const primitive = (dir: string): PublicSubpath => ({ subpath: `./${dir}`, dir, tier: 'primitive' });
const adapter = (dir: string): PublicSubpath => ({ subpath: `./${dir}`, dir, tier: 'adapter' });

/**
 * Every importable subpath, in the order the README documents them.
 *
 * The root key `.` is deliberately absent: it resolves to tokens plus theme
 * rather than to one directory, so it has no `dir` and no tier of its own. The
 * export map adds it; this list stays one-entry-per-area.
 */
export const PUBLIC_SUBPATHS: PublicSubpath[] = [
  primitive('tokens'),
  primitive('theme'),
  primitive('style'),
  primitive('flex'),
  primitive('layout'),
  primitive('panes'),
  primitive('surfaces'),
  primitive('chat'),
  primitive('controls'),
  primitive('menus'),
  primitive('media'),
  primitive('shell'),
  primitive('nav'),
  primitive('hooks'),
  primitive('observable'),
  primitive('collections'),
  primitive('query'),
  // Adapters. `instances/client.ts` is a fetch client for a named API router;
  // `sockets/` is generic transport, but it still opens a connection. Both are
  // wanted by applications, so they ship — tiered, and with a test that no
  // primitive's build output reaches them.
  adapter('sockets'),
  adapter('instances'),
];

/**
 * Directories under `src/` that are not a contract.
 *
 * `util/` is ids, errors, dev logging and byte formatting — the package's own
 * helpers. There is no `./util` subpath, and the barrel that used to re-export
 * it is gone.
 *
 * `gallery/` is the fixture gallery. It lives INSIDE `src/` rather than beside
 * it because the primitive census refuses a primitive with no importer under
 * `src` — a barrel re-export is not an importer and a test is not an importer —
 * so the gallery is what makes Card, StatusPill, CountBadge, Empty and Item
 * legal rather than optional decoration. It is internal rather than public for
 * the opposite reason: it is a dev surface, tsup builds no entry for it, and a
 * consumer who could pin `./gallery` would be pinning our fixtures.
 */
export const INTERNAL_DIRS: string[] = ['gallery', 'util'];
