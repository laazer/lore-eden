/**
 * The command palette's data model: sources, groups, entries, and the four pure
 * functions that turn a host's catalog into the rows the palette renders.
 *
 * No React and no DOM, deliberately. Ranking, the scope filter, the declared
 * group order, the trim arithmetic and the path line are the part of the palette
 * that can be wrong while every rendered assertion still passes, so they are
 * functions with their own suite rather than closures inside a component.
 *
 * - **A source namespaces its entries.** `collectEntries` rewrites every id to
 *   `source:entry`, so two sources that both call their row `new` cannot key the
 *   same React child, and a shortcut binding cannot be claimed by the wrong one.
 *   The delimiter is escaped rather than assumed absent — see {@link namespaceId}.
 * - **Group order is declared, not scored.** `groupRanked` renders the `groups`
 *   array's order at every query, so the group holding the most common action
 *   stays first even when the best-scoring row is somewhere else.
 * - **A path is shortened here, not by CSS.** `text-overflow` cuts at whichever
 *   end the box runs out, which for two same-named siblings is exactly the
 *   disambiguating part; `shortenPath` keeps the end and says that it cut.
 */

/** What a row acts on, for the host's sub-action resolver to read. */
export interface PaletteSubject {
  kind: string;
  id: string;
}

/** Where a picked command should open, which the embedding decides. */
export interface PaletteRunContext {
  openTarget: 'overlay' | 'in-place';
}

/**
 * One row of the palette.
 *
 * There is no `shortcut` field, and its absence is load-bearing: a row reads its
 * hint from the shortcut registry (`./shortcuts`), so a rebind reaches the row
 * with no second edit. A field here would let an author satisfy the row visually
 * while defeating that.
 */
export interface PaletteEntry {
  id: string;
  title: string;
  /** Which declared group the row is listed under. */
  groupId: string;
  /** A second line, e.g. what the command will act on. */
  description?: string;
  /** Other words that should find it, e.g. `['abort']` for Cancel. */
  aliases?: readonly string[];
  /** Where the row lives, for telling two same-named siblings apart. */
  path?: readonly string[];
  subject?: PaletteSubject;
  /** Set when the command cannot run now; says why. */
  disabledReason?: string;
  run: (ctx: PaletteRunContext) => void;
}

export interface PaletteGroup {
  id: string;
  title: string;
  /** Rows shown before "Show N more", while the query is empty. Default 5. */
  collapseAfter?: number;
}

/**
 * A registered provider of entries.
 *
 * `pending`, `error` and `onRetry` are flags the host sets; the palette never
 * owns a request. A source that fetched and failed renders a notice rather than
 * zero rows, because zero rows reads as "that command does not exist".
 */
export interface CommandSource {
  id: string;
  /** The human name the loading and failure copy uses. */
  title: string;
  entries: readonly PaletteEntry[];
  /** Scopes this source applies to. Absent means always in play. */
  scope?: readonly string[];
  pending?: boolean;
  error?: string;
  onRetry?: () => void;
}

export interface PaletteSubAction {
  id: string;
  label: string;
  run: (ctx: PaletteRunContext) => void;
}

/** Rows shown trims hidden: `groupRanked`'s answer for one group. */
export interface PaletteRenderGroup {
  group: PaletteGroup;
  rows: readonly PaletteEntry[];
  hiddenCount: number;
}

/** Rows a group shows before it collapses, when it declares no threshold of its own. */
export const DEFAULT_COLLAPSE_AFTER = 5;

/** Path segments a row's second line keeps. */
const DEFAULT_PATH_SEGMENTS = 3;

/** Separators a title is split on for the word-prefix tier. */
const WORD_SEPARATORS = /[\s/·-]+/;

/**
 * One segment of a namespaced id, with the structural characters escaped.
 *
 * `${source.id}:${entry.id}` is only collision-free while no id contains the
 * delimiter, and an entry id that does is not exotic — a navigation target is
 * the obvious source of one. Escaping makes the join injective instead of
 * merely unlikely to collide: `a` + `b:c` and `a:b` + `c` stay two rows.
 */
const escapeSegment = (text: string): string => text.replace(/[\\:#]/g, (char) => `\\${char}`);

/**
 * The id a row is keyed by, everywhere: React, `aria-activedescendant` and the
 * shortcut registry.
 *
 * `occurrence` disambiguates a source id the host registered twice. Without it
 * two sources named `nav` hand React two children with one key and the input an
 * `aria-activedescendant` that resolves to whichever row the browser saw last —
 * which is the failure criterion 1's namespacing exists to make impossible, not
 * merely unlikely.
 */
function namespaceId(sourceId: string, occurrence: number, entryId: string): string {
  const namespace =
    occurrence === 0 ? escapeSegment(sourceId) : `${escapeSegment(sourceId)}#${occurrence}`;
  return `${namespace}:${escapeSegment(entryId)}`;
}

/**
 * The sources in play for `activeScopes`, in the order they were registered.
 *
 * Exported because the palette needs the same answer for a source's loading and
 * failure notices as `collectEntries` gives for its entries: a source that is
 * out of scope must not announce that it failed to load commands nobody in this
 * scope can run. One definition of "in scope", read from two places.
 */
export function sourcesInScope(
  sources: readonly CommandSource[],
  activeScopes?: readonly string[],
): CommandSource[] {
  const scopes = activeScopes ?? [];
  // Absent means always in play; an EMPTY array is a scope that matches
  // nothing, because it has no string that could appear in the active set.
  return sources.filter(
    (source) => source.scope === undefined || source.scope.some((scope) => scopes.includes(scope)),
  );
}

/**
 * Every in-scope source's entries, in source order then entry order, with each
 * id namespaced by its source.
 *
 * Pure: the host's catalog is a prop, so the entry is rebuilt rather than
 * rewritten in place. `activeScopes` absent behaves as the empty array — a
 * scoped source contributes nothing until a scope asks for it.
 */
export function collectEntries(
  sources: readonly CommandSource[],
  activeScopes?: readonly string[],
): PaletteEntry[] {
  const inPlay = new Set(sourcesInScope(sources, activeScopes));
  const seen = new Map<string, number>();
  const collected: PaletteEntry[] = [];
  for (const source of sources) {
    // Counted over every source given, not only the ones in play, so a row's id
    // does not move when a scope opens or closes.
    const occurrence = seen.get(source.id) ?? 0;
    seen.set(source.id, occurrence + 1);
    if (!inPlay.has(source)) continue;
    for (const entry of source.entries) {
      collected.push({ ...entry, id: namespaceId(source.id, occurrence, entry.id) });
    }
  }
  return collected;
}

/** Whether the letters of `q` appear in `text` in order. */
function isSubsequence(q: string, text: string): boolean {
  let at = 0;
  for (const char of text) {
    if (char === q[at]) at += 1;
    if (at === q.length) return true;
  }
  return false;
}

/**
 * How well `entry` matches `query`: lower is better, null is no match.
 *
 * Five tiers, in the order the palette has always ranked by: title prefix, then
 * a word of the title, then anywhere in the title, then the group title, the
 * description or an alias, then the letters of the query in order. Aliases join
 * the fourth tier rather than outranking a title substring, so "lib" still puts
 * "Library" above "Calibrate".
 *
 * The query is matched as literal text, never compiled: `(` is how a person
 * types "Export (CSV)", and `new RegExp(query)` would throw on it.
 */
export function scoreEntry(
  query: string,
  entry: PaletteEntry,
  groupTitle?: string,
): number | null {
  const q = query.trim().toLowerCase();
  if (q === '') return 0;
  const title = entry.title.toLowerCase();
  if (title.startsWith(q)) return 0;
  const words = title.split(WORD_SEPARATORS).filter((word) => word !== '');
  if (words.some((word) => word.startsWith(q))) return 1;
  if (title.includes(q)) return 2;
  const extra = [groupTitle, entry.description, ...(entry.aliases ?? [])].filter(
    (text): text is string => text !== undefined && text !== '',
  );
  if (extra.some((text) => text.toLowerCase().includes(q))) return 3;
  // The loosest tier, and only for a single word: "nwr" finding "New render" is
  // the abbreviation this is for, while "cancel job" is a subsequence of
  // "Cancel the running job" by accident and the operator meant the phrase.
  if (!/\s/.test(q) && isSubsequence(q, title)) return 4;
  return null;
}

/**
 * The entries matching `query`, best first; ties keep their given order, so an
 * empty query lists everything exactly as the sources were registered.
 *
 * `groupTitleOf` is how the group title becomes matchable without this function
 * knowing about the group list. Without it a group-title match does not rank —
 * the entry is simply not found by its group's name.
 */
export function rankEntries(
  query: string,
  entries: readonly PaletteEntry[],
  groupTitleOf?: (groupId: string) => string | undefined,
): PaletteEntry[] {
  return entries
    .map((entry, index) => ({
      entry,
      index,
      score: scoreEntry(query, entry, groupTitleOf?.(entry.groupId)),
    }))
    .filter((row): row is { entry: PaletteEntry; index: number; score: number } => row.score !== null)
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map((row) => row.entry);
}

/** A group a row named that no declaration covers: visible, rather than dropped. */
const undeclaredGroup = (groupId: string): PaletteGroup => ({
  id: groupId,
  // The id reads as a heading often enough to be worth showing; a blank one
  // would render a heading with nothing in it, which is worse than a word the
  // host did not choose.
  title: groupId === '' ? 'Other' : groupId,
});

/**
 * `ranked` split into groups, in the DECLARED order of `groups`, with the groups
 * nobody declared after them in first-appearance order.
 *
 * A group with no matching row is absent rather than rendered empty. Rows keep
 * the ranked order they arrived in; the group never moves because one of its
 * rows scored well, which is the whole point of declaring the order.
 *
 * `options.trim` is the empty-query state: each group shows `collapseAfter`
 * rows and reports the rest as `hiddenCount`. With no options nothing is
 * trimmed, so a caller cannot hide rows by omission.
 */
export function groupRanked(
  ranked: readonly PaletteEntry[],
  groups: readonly PaletteGroup[],
  options?: { trim: boolean },
): PaletteRenderGroup[] {
  const declared = new Map<string, PaletteGroup>();
  // First declaration wins: a host assembles this list by concatenation, and two
  // entries for one id must not render two headings.
  for (const group of groups) if (!declared.has(group.id)) declared.set(group.id, group);

  const rowsByGroup = new Map<string, PaletteEntry[]>();
  for (const entry of ranked) {
    const rows = rowsByGroup.get(entry.groupId);
    if (rows === undefined) rowsByGroup.set(entry.groupId, [entry]);
    else rows.push(entry);
  }

  const order = [
    ...Array.from(declared.keys()).filter((id) => rowsByGroup.has(id)),
    ...Array.from(rowsByGroup.keys()).filter((id) => !declared.has(id)),
  ];

  return order.map((groupId) => {
    const group = declared.get(groupId) ?? undeclaredGroup(groupId);
    const rows = rowsByGroup.get(groupId) ?? [];
    if (options?.trim !== true) return { group, rows, hiddenCount: 0 };
    // Clamped: a negative threshold through `slice(0, -2)` drops rows from the
    // END and reports nothing hidden, which is the silent half of the defect
    // the "show N more" affordance exists to prevent.
    const keep = Math.max(0, group.collapseAfter ?? DEFAULT_COLLAPSE_AFTER);
    const shown = rows.slice(0, keep);
    return { group, rows: shown, hiddenCount: rows.length - shown.length };
  });
}

/**
 * A path as a row's second line: the last `max` segments, joined by ` / `, with
 * `… / ` in front when it dropped some.
 *
 * A function rather than a CSS truncation because the end of the path is the
 * part that disambiguates two same-named siblings, and `text-overflow` cuts
 * whichever end the box runs out of. Empty segments are dropped so the line
 * never starts or ends in a separator, which reads as a missing level.
 */
export function shortenPath(
  path: readonly string[] | undefined,
  max: number = DEFAULT_PATH_SEGMENTS,
): string {
  if (path === undefined) return '';
  const segments = path.filter((segment) => segment !== '');
  if (segments.length === 0) return '';
  const keep = Math.max(0, max);
  const shown = segments.slice(Math.max(0, segments.length - keep));
  if (shown.length === 0) return '';
  const line = shown.join(' / ');
  return shown.length < segments.length ? `… / ${line}` : line;
}
