/**
 * Adversarial cover for the palette's pure layer — stage `test-break`.
 *
 * `paletteCatalog.test.ts` walks the spec's requirement table and proves R1,
 * R4, R5, R6 and R7 once each, with the example values the spec wrote down.
 * This file attacks the implementations that pass that whole table and are
 * still wrong: the inputs nobody passes on purpose (an empty source list, a
 * negative threshold, a query made of regex metacharacters), the neighbours of
 * every covered boundary, and the two properties the requirement table states
 * as prose and never as an assertion — that these functions are PURE, and that
 * `collectEntries` really does make a collision impossible rather than merely
 * unlikely.
 *
 * Every test names the risk it exists for and, where it sits next to a covered
 * case, which one and why the neighbour is the one that fails.
 *
 * ## Two places this file forces a decision the spec left open
 *
 * Both are marked `DECISION` in the test name. They are inputs the spec's R1
 * and R6 make claims about without saying what happens at the edge, so an
 * implementer cannot read the answer off the spec and the test-design stage was
 * right not to guess. The assertion here is the weakest one the CRITERION
 * still implies, and the comment says what the alternative resolution would be
 * and what to change if it is chosen. Nothing here invents a behaviour the
 * criteria do not already require.
 */

import { describe, expect, it, vi } from 'vitest';

import {
  collectEntries,
  groupRanked,
  rankEntries,
  scoreEntry,
  shortenPath,
  type CommandSource,
  type PaletteEntry,
  type PaletteGroup,
} from '../src/shell';

const entry = (id: string, title: string, extra: Partial<PaletteEntry> = {}): PaletteEntry => ({
  id,
  title,
  groupId: 'go',
  run: vi.fn(),
  ...extra,
});

const source = (
  id: string,
  entries: readonly PaletteEntry[],
  extra: Partial<CommandSource> = {},
): CommandSource => ({ id, title: id, entries, ...extra });

const GROUPS: PaletteGroup[] = [
  { id: 'go', title: 'Go to' },
  { id: 'run', title: 'Run' },
  { id: 'admin', title: 'Admin' },
];

const ids = (entries: readonly PaletteEntry[]): string[] => entries.map((e) => e.id);

/* --- collectEntries: emptiness, collisions, purity ------------------------ */

describe('collectEntries — the inputs nobody passes on purpose (R1)', () => {
  it('returns an empty array for no sources at all, rather than throwing or returning undefined', () => {
    // The ticket's own test-design checkpoint named `sources: []` as untested.
    // What the PURE function does with it is answerable from R1 alone (the
    // concatenation of nothing is nothing); what the COMPONENT renders for it
    // is a different question, asked in commandPaletteAdversarial.test.tsx.
    expect(collectEntries([], ['editor'])).toEqual([]);
    expect(collectEntries([])).toEqual([]);
  });

  it('returns an empty array for sources that are all empty, and keeps the array type', () => {
    const collected = collectEntries([source('nav', []), source('run', [], { scope: ['editor'] })], [
      'editor',
    ]);
    expect(collected).toEqual([]);
    expect(Array.isArray(collected)).toBe(true);
  });

  it('matches a scope by EXACT string, never by substring on either side', () => {
    // The neighbour of AC1.1. A filter written as
    // `scope.some((s) => activeScopes.some((a) => a.includes(s)))` passes
    // AC1.1 and AC1.2 and leaks an admin source into an 'administrator' scope.
    const scoped = [source('run', [entry('render', 'Render now')], { scope: ['edit'] })];
    expect(ids(collectEntries(scoped, ['editor']))).toEqual([]);
    expect(ids(collectEntries([source('run', [entry('r', 'R')], { scope: ['editor'] })], ['edit']))).toEqual(
      [],
    );
    // And the exact string still matches, so the assertion above is not green
    // over a filter that drops everything.
    expect(ids(collectEntries(scoped, ['edit']))).toEqual(['run:render']);
  });

  it('treats an EMPTY scope array as a scope that matches nothing, not as an absent scope', () => {
    // R1: 'a source with a `scope` array contributes nothing unless at least
    // one of its scope strings appears in activeScopes'. An empty array has no
    // strings, so nothing can appear. An implementation testing
    // `scope === undefined || scope.some(...)` gets this right; one testing
    // `!scope?.length || scope.some(...)` silently promotes it to unscoped.
    const empty = [source('run', [entry('render', 'Render now')], { scope: [] })];
    expect(ids(collectEntries(empty, ['editor']))).toEqual([]);
    expect(ids(collectEntries(empty, []))).toEqual([]);
  });

  it('is unaffected by duplicates or empty strings in activeScopes', () => {
    const scoped = [source('run', [entry('render', 'Render now')], { scope: ['editor'] })];
    expect(ids(collectEntries(scoped, ['editor', 'editor', '']))).toEqual(['run:render']);
    expect(ids(collectEntries(scoped, ['', '']))).toEqual([]);
  });

  it('DECISION: emits no two rows under one id, even for two sources sharing an id', () => {
    // Criterion 1 is 'each id namespaced by its source so two sources cannot
    // key the same row'. `${source.id}:${entry.id}` makes that true for two
    // sources with DIFFERENT ids and false here — the host has registered the
    // same source id twice, and the palette hands React two children with one
    // key and the input an aria-activedescendant that resolves to whichever
    // row the browser saw last.
    //
    // The assertion is the invariant, not a mechanism: ids are distinct.
    // Throwing on a duplicate source id is an equally good resolution — it is
    // a host programming error — in which case change this to
    // `expect(() => collectEntries(...)).toThrow()`. What is NOT acceptable is
    // returning two rows under one id, which is what the obvious
    // implementation does.
    const collected = collectEntries(
      [source('nav', [entry('home', 'Home')]), source('nav', [entry('home', 'Home again')])],
      [],
    );
    expect(new Set(ids(collected)).size).toBe(collected.length);
  });

  it('DECISION: keeps two entries apart when the source id and entry id straddle the delimiter', () => {
    // The same invariant, reached without any duplicate id: source 'a' with
    // entry 'b:c' and source 'a:b' with entry 'c' both render as 'a:b:c' under
    // a bare join. An entry id containing the delimiter is not exotic — the
    // objective's 'navigation targets' are the obvious source of one, and
    // lor-what-new-62's registry will key bindings by this string.
    //
    // Escaping the delimiter, rejecting it in an entry id, or choosing one that
    // cannot occur are all fine. Two rows under one id is not.
    const collected = collectEntries(
      [source('a', [entry('b:c', 'Left')]), source('a:b', [entry('c', 'Right')])],
      [],
    );
    expect(collected).toHaveLength(2);
    expect(new Set(ids(collected)).size).toBe(2);
  });

  it('does not mutate the sources, the entry arrays or the entries it was given', () => {
    // The host's catalog is a prop. An implementation that rewrites `entry.id`
    // in place passes every assertion in paletteCatalog.test.ts on the first
    // call and corrupts the catalog for every later render.
    const original = Object.freeze(entry('home', 'Home'));
    const entries = Object.freeze([original]);
    const sources = Object.freeze([Object.freeze(source('nav', entries))]);

    expect(() => collectEntries(sources, [])).not.toThrow();
    expect(original.id).toBe('home');
    expect(entries[0]).toBe(original);
  });

  it('is idempotent over the same sources: calling it twice namespaces once, not twice', () => {
    // The observable half of the purity claim above, and the one a frozen
    // object would not catch if the implementation rebuilt the entry but kept
    // a cache keyed by object identity.
    const sources = [source('nav', [entry('home', 'Home')])];
    expect(ids(collectEntries(sources, []))).toEqual(['nav:home']);
    expect(ids(collectEntries(sources, []))).toEqual(['nav:home']);
    expect(ids(collectEntries(sources, []))).toEqual(['nav:home']);
  });

  it('keeps source order and entry order through a scope filter that drops a middle source', () => {
    // AC1.1 drops the LAST source. Dropping one in the middle is where an
    // index-based merge puts the survivors back in the wrong order.
    const collected = collectEntries(
      [
        source('nav', [entry('a', 'A'), entry('b', 'B')]),
        source('mid', [entry('c', 'C')], { scope: ['nope'] }),
        source('run', [entry('d', 'D'), entry('e', 'E')]),
      ],
      [],
    );
    expect(ids(collected)).toEqual(['nav:a', 'nav:b', 'run:d', 'run:e']);
  });
});

/* --- scoreEntry: metacharacters, tier order, odd text --------------------- */

describe('scoreEntry — queries that are not words (R4)', () => {
  const plain = entry('new', 'New render', { description: 'Starts a render', aliases: ['go'] });

  it('treats regex metacharacters as literal text, in both directions', () => {
    // The single most likely way this function is wrong: `new RegExp(query)`.
    // '.*' then matches every entry (criterion 4 reports green while the
    // ranking is noise) and '(' throws (the palette crashes as the operator
    // types an opening bracket, which is how you type 'Export (CSV)').
    for (const q of ['.*', '(', ')', '[', ']', '\\', '+', '?', '|', '^', '$', '{', '}', '.+']) {
      expect(() => scoreEntry(q, plain), `query ${JSON.stringify(q)} threw`).not.toThrow();
      expect(scoreEntry(q, plain), `query ${JSON.stringify(q)} matched an entry with no such text`)
        .toBeNull();
    }
  });

  it('still matches a metacharacter that is really in the title', () => {
    // The guard that makes the test above mean something: the fix is to escape
    // the query, not to strip it.
    const csv = entry('csv', 'Export (CSV)');
    // '(csv)' is a word of the title once it is split on whitespace, so the
    // bracket is matched as a word prefix (tier 1); 'csv)' is a substring of no
    // word and of the title (tier 2). Both are literal-text matches.
    expect(scoreEntry('(csv', csv)).toBe(1);
    expect(scoreEntry('csv)', csv)).toBe(2);
    const dotted = entry('dot', 'Reset .gitignore');
    expect(scoreEntry('.git', dotted)).toBe(1);
  });

  it('returns the BEST tier, not the first one an unordered implementation happens to test', () => {
    // 'cse' is a subsequence of 'Compose sheet' (tier 4) and a substring of the
    // alias 'cse-mode' (tier 3). Lower wins. An implementation that tests the
    // subsequence before the other-text pass returns 4, which reorders every
    // alias match below every accidental letter run — criterion 4 would still
    // find the row, so paletteCatalog.test.ts's tier table is the only thing
    // standing between this and a silently worse ranking.
    const compose = entry('compose', 'Compose sheet', { aliases: ['cse-mode'] });
    expect(scoreEntry('cse', compose)).toBe(3);

    // And the same shape one tier up: a title substring beats an alias.
    const render = entry('render', 'Re-render the view', { aliases: ['render'] });
    expect(scoreEntry('render', render)).toBe(1);
  });

  it('requires the subsequence tier to be IN ORDER', () => {
    // 'New render' holds every letter of 'rwn' and holds none of them in that
    // order. An `every((ch) => text.includes(ch))` implementation returns 4.
    expect(scoreEntry('rwn', entry('new', 'New render'))).toBeNull();
    expect(scoreEntry('nwr', entry('new', 'New render'))).toBe(4);
  });

  it('splits a title into words on every separator the tier-1 rule names', () => {
    // paletteCatalog.test.ts covers the space ('Go to Library'). These are the
    // other three in /[\s/·-]+/, and a hyphen is the one this repo's own names
    // are full of.
    expect(scoreEntry('eden', entry('x', 'Open lore-eden'))).toBe(1);
    expect(scoreEntry('settings', entry('x', 'workspace/settings'))).toBe(1);
    expect(scoreEntry('home', entry('x', 'Go · Home'))).toBe(1);
    // Consecutive separators collapse rather than producing an empty word that
    // every query prefixes.
    expect(scoreEntry('zzz', entry('x', 'Go -- Home'))).toBeNull();
  });

  it('does not split the QUERY, so an internal space still has to be there', () => {
    const cancel = entry('cancel', 'Cancel the running job');
    expect(scoreEntry('running job', cancel)).toBe(2);
    expect(scoreEntry('cancel job', cancel)).toBeNull();
  });

  it('survives an empty title, an empty description and an empty alias', () => {
    const hollow = entry('x', '', { description: '', aliases: [''] });
    expect(scoreEntry('', hollow)).toBe(0);
    // An empty alias must not make every query match: `''.includes(q)` is
    // false, but an inverted `q.includes(alias)` is true for everything.
    expect(scoreEntry('anything', hollow)).toBeNull();
    expect(scoreEntry('anything', entry('y', 'Title', { aliases: [''] }))).toBeNull();
  });

  it('does not let an empty group title match everything either', () => {
    expect(scoreEntry('zzz', entry('x', 'Title'), '')).toBeNull();
    expect(scoreEntry('zzz', entry('x', 'Title'), undefined)).toBeNull();
  });

  it('folds case over non-ASCII text as well as ASCII', () => {
    const cafe = entry('cafe', 'Café settings', { aliases: ['CAFÉ'] });
    expect(scoreEntry('café', cafe)).toBe(0);
    expect(scoreEntry('CAFÉ', cafe)).toBe(0);
    expect(scoreEntry('É', cafe)).toBe(2);
  });

  it('handles a query longer than everything it is matched against', () => {
    const long = 'x'.repeat(500);
    expect(scoreEntry(long, entry('x', 'Short'))).toBeNull();
    expect(scoreEntry('short', entry('x', long))).toBeNull();
  });

  it('is deterministic: the same arguments score the same every time', () => {
    const cancel = entry('cancel', 'Cancel the running job', { aliases: ['abort'] });
    const scores = Array.from({ length: 20 }, () => scoreEntry('abort', cancel, 'Run'));
    expect(new Set(scores).size).toBe(1);
    expect(scores[0]).toBe(3);
  });
});

/* --- rankEntries: stability, purity, agreement with scoreEntry ------------- */

describe('rankEntries — the properties the ordering rests on (R1)', () => {
  it('agrees exactly with scoreEntry about which entries match', () => {
    // A second, divergent predicate inside rankEntries is invisible to every
    // assertion in paletteCatalog.test.ts, because each of those fixes both
    // the query and the entry set.
    const entries = [
      entry('a', 'Alpha', { aliases: ['abort'] }),
      entry('b', 'Beta', { description: 'Second letter' }),
      entry('c', 'Gamma'),
      entry('d', 'Delta', { aliases: [''] }),
      entry('e', 'Export (CSV)'),
    ];
    for (const q of ['a', 'al', 'second', '(csv', 'zzz', '.*', 'é']) {
      const expected = entries.filter((e) => scoreEntry(q, e) !== null).map((e) => e.id);
      expect(ids(rankEntries(q, entries)).sort(), `query ${JSON.stringify(q)}`).toEqual(
        expected.sort(),
      );
    }
  });

  it('is a STABLE sort across a long run of equal scores', () => {
    // AC1.4 asserts a tie of two. A comparator that returns a boolean, or a
    // bucket sort that reverses within a bucket, keeps two in order and
    // scrambles twenty.
    const many = Array.from({ length: 20 }, (_, i) => entry(`e${i}`, `Place ${i}`));
    expect(ids(rankEntries('place', many))).toEqual(ids(many));
    expect(ids(rankEntries('', many))).toEqual(ids(many));
  });

  it('does not mutate the array it was given', () => {
    // `entries.sort()` in place rewrites the host's collected array, and the
    // palette calls this on every keystroke.
    const given = [entry('cal', 'Calibrate'), entry('lib', 'Library')];
    const before = ids(given);
    rankEntries('lib', given);
    expect(ids(given)).toEqual(before);
    expect(() => rankEntries('lib', Object.freeze(given))).not.toThrow();
  });

  it('returns an empty array for an empty entry list at any query', () => {
    expect(rankEntries('', [])).toEqual([]);
    expect(rankEntries('lib', [])).toEqual([]);
  });
});

/* --- groupRanked: the arithmetic a trim must satisfy ---------------------- */

describe('groupRanked — trimming is accounting, and it has to balance (R5, R7)', () => {
  const twelve = (groupId = 'go'): PaletteEntry[] =>
    Array.from({ length: 12 }, (_, i) => entry(`${groupId}-${i}`, `Place ${i}`, { groupId }));

  it('never loses or invents a row: rows + hiddenCount === total, at every threshold', () => {
    // The property behind AC7.1. The covered case is collapseAfter 5 over 12,
    // where `slice(0, 5)` and `12 - 5` agree. The thresholds either side of a
    // group's size, and zero, are where a `Math.max`, a `slice` with a
    // negative end or an off-by-one stops balancing — and a group that shows
    // 10 rows and says 'Show 2 more' when 12 exist is exactly the mistake
    // criterion 7 is about.
    for (let collapseAfter = 0; collapseAfter <= 14; collapseAfter += 1) {
      const groups: PaletteGroup[] = [{ id: 'go', title: 'Go to', collapseAfter }];
      const [group] = groupRanked(twelve(), groups, { trim: true });
      expect(group.rows.length + group.hiddenCount, `collapseAfter ${collapseAfter}`).toBe(12);
      expect(group.hiddenCount, `collapseAfter ${collapseAfter}`).toBeGreaterThanOrEqual(0);
      expect(group.rows.length, `collapseAfter ${collapseAfter}`).toBeLessThanOrEqual(12);
    }
  });

  it('keeps the books balanced for a negative collapseAfter too', () => {
    // Not a value a careful host passes; the point is that `slice(0, -2)`
    // drops rows from the END and reports nothing hidden, which is the silent
    // half of the same defect.
    const groups: PaletteGroup[] = [{ id: 'go', title: 'Go to', collapseAfter: -2 }];
    const [group] = groupRanked(twelve(), groups, { trim: true });
    expect(group.rows.length + group.hiddenCount).toBe(12);
    expect(group.hiddenCount).toBeGreaterThanOrEqual(0);
  });

  it('shows the FIRST rows of the ranked order and hides the tail, never the reverse', () => {
    // Which end gets trimmed is the whole value of the ranking: trimming the
    // head hides the best matches behind 'Show 7 more' and still balances.
    const [group] = groupRanked(twelve(), [{ id: 'go', title: 'Go to', collapseAfter: 4 }], {
      trim: true,
    });
    expect(ids(group.rows)).toEqual(['go-0', 'go-1', 'go-2', 'go-3']);
  });

  it('reports hiddenCount 0 whenever it rendered every row', () => {
    // The inverse of the balance property, and the one a 'Show 0 more' row
    // would violate while the sum still came out right.
    for (const options of [undefined, { trim: false }, { trim: true }]) {
      for (const size of [0, 1, 5, 6]) {
        const rows = Array.from({ length: size }, (_, i) => entry(`go-${i}`, `Place ${i}`));
        const [group] = groupRanked(rows, GROUPS, options);
        if (group === undefined) {
          expect(size).toBe(0);
          continue;
        }
        if (group.rows.length === size) expect(group.hiddenCount).toBe(0);
      }
    }
  });

  it('returns no groups at all for an empty ranked list, rather than one empty group per declaration', () => {
    // An empty group is the thing AC5.1 forbids; the empty-everything case is
    // its neighbour, and it is what the component renders the empty state from.
    expect(groupRanked([], GROUPS)).toEqual([]);
    expect(groupRanked([], GROUPS, { trim: true })).toEqual([]);
  });

  it('puts every row in exactly one group when NO group is declared', () => {
    // `groups: []` makes every groupId undeclared. R5's fallback has to carry
    // the whole list, not drop it.
    const ranked = [
      entry('a', 'A', { groupId: 'go' }),
      entry('b', 'B', { groupId: 'run' }),
      entry('c', 'C', { groupId: 'go' }),
    ];
    const grouped = groupRanked(ranked, []);
    expect(grouped.map((g) => g.group.id)).toEqual(['go', 'run']);
    expect(grouped.flatMap((g) => ids(g.rows))).toEqual(['a', 'c', 'b']);
    for (const group of grouped) expect(group.group.title.length).toBeGreaterThan(0);
  });

  it('renders a group declared twice once, with its rows once', () => {
    // A declaration list is assembled by a host, often by concatenation. Two
    // entries for 'go' must not produce two headings, and must not produce one
    // heading whose rows are doubled.
    const duplicated: PaletteGroup[] = [
      { id: 'go', title: 'Go to' },
      { id: 'run', title: 'Run' },
      { id: 'go', title: 'Go to (again)' },
    ];
    const grouped = groupRanked([entry('a', 'A', { groupId: 'go' })], duplicated);
    expect(grouped.map((g) => g.group.id)).toEqual(['go']);
    expect(ids(grouped[0].rows)).toEqual(['a']);
  });

  it('interleaves declared and undeclared groups without reordering either', () => {
    // AC5.2 covers two undeclared ids in first-appearance order. This is the
    // case where a declared group appears BETWEEN them in the ranked order,
    // which is where a single-pass partition loses the appearance order.
    const ranked = [
      entry('m1', 'M1', { groupId: 'misc' }),
      entry('g1', 'G1', { groupId: 'go' }),
      entry('o1', 'O1', { groupId: 'other' }),
      entry('m2', 'M2', { groupId: 'misc' }),
    ];
    const grouped = groupRanked(ranked, GROUPS);
    expect(grouped.map((g) => g.group.id)).toEqual(['go', 'misc', 'other']);
    expect(ids(grouped[1].rows)).toEqual(['m1', 'm2']);
  });

  it('treats the empty string as a groupId like any other, not as "no group"', () => {
    const grouped = groupRanked([entry('a', 'A', { groupId: '' })], GROUPS);
    expect(grouped).toHaveLength(1);
    expect(ids(grouped[0].rows)).toEqual(['a']);
    expect(grouped[0].group.title.length).toBeGreaterThan(0);
  });

  it('does not mutate the ranked list or the group declarations', () => {
    const ranked = Object.freeze(twelve());
    const groups = Object.freeze([Object.freeze({ id: 'go', title: 'Go to', collapseAfter: 5 })]);
    expect(() => groupRanked(ranked, groups, { trim: true })).not.toThrow();
    expect(ids(ranked)).toEqual(ids(twelve()));
    expect(groups[0].collapseAfter).toBe(5);
  });

  it('is deterministic: two calls on one input are deeply equal', () => {
    const ranked = [...twelve('go'), ...twelve('run')];
    const once = groupRanked(ranked, GROUPS, { trim: true });
    const twice = groupRanked(ranked, GROUPS, { trim: true });
    expect(twice).toEqual(once);
  });
});

/* --- shortenPath: the suffix property ------------------------------------- */

describe('shortenPath — it is a suffix, at every length (R6)', () => {
  /** The segments a rendered path line claims, ellipsis prefix removed. */
  const segmentsOf = (rendered: string): string[] =>
    rendered === ''
      ? []
      : rendered
          .replace(/^…\s*\/\s*/, '')
          .split(' / ')
          .filter((segment) => segment !== '');

  it('always renders a SUFFIX of the path, for every max from -1 upward', () => {
    // AC6.2 pins three exact strings at the default. The property underneath
    // them is the one D5 actually argued: the END of the path is the part that
    // disambiguates. `path.slice(-max)` with a negative max returns the
    // LEADING segments, and `path.slice(max)` returns them for every max — both
    // still render a plausible-looking line of real segments.
    const path = ['org', 'workspace', 'lore-eden', 'ui', 'settings'];
    for (let max = -1; max <= 7; max += 1) {
      const segments = segmentsOf(shortenPath(path, max));
      expect(segments, `max ${max}`).toEqual(path.slice(path.length - segments.length));
      if (max >= 0) expect(segments.length, `max ${max}`).toBeLessThanOrEqual(Math.max(0, max));
    }
  });

  it('marks that it dropped segments exactly when it dropped some', () => {
    // The ellipsis is a claim about the path, and a line that drops silently is
    // indistinguishable from a short path — which is what criterion 6 asks the
    // operator to read.
    const path = ['a', 'b', 'c', 'd', 'e'];
    for (let max = 1; max <= 6; max += 1) {
      const rendered = shortenPath(path, max);
      expect(rendered.startsWith('…'), `max ${max}`).toBe(max < path.length);
    }
  });

  it('renders no dangling separator for an empty segment in the middle of a path', () => {
    // A path segment is a host string. One that is empty must not leave the
    // line starting or ending in ' / ', which reads as a missing level.
    for (const path of [['', 'settings'], ['ui', '', 'settings'], ['settings', ''], ['']]) {
      const rendered = shortenPath(path);
      expect(rendered.trim(), JSON.stringify(path)).toBe(rendered);
      expect(rendered.startsWith('/'), JSON.stringify(path)).toBe(false);
      expect(rendered.endsWith('/'), JSON.stringify(path)).toBe(false);
    }
  });

  it('keeps a segment that contains the separator readable rather than dropping it', () => {
    const rendered = shortenPath(['a / b', 'settings']);
    expect(rendered).toContain('a / b');
    expect(rendered).toContain('settings');
  });

  it('keeps non-ASCII segments intact', () => {
    expect(shortenPath(['équipe', 'réglages'])).toBe('équipe / réglages');
  });

  it('handles a path far longer than anything a host would build', () => {
    const deep = Array.from({ length: 1000 }, (_, i) => `level-${i}`);
    expect(shortenPath(deep)).toBe('… / level-997 / level-998 / level-999');
  });

  it('does not mutate the path it was given', () => {
    const path = Object.freeze(['a', 'b', 'c', 'd']);
    expect(() => shortenPath(path)).not.toThrow();
    expect(path).toEqual(['a', 'b', 'c', 'd']);
  });

  it('is deterministic over repeated calls', () => {
    const path = ['a', 'b', 'c', 'd'];
    expect(new Set(Array.from({ length: 10 }, () => shortenPath(path))).size).toBe(1);
  });
});
