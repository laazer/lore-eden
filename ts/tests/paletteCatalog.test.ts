/**
 * The pure half of the command palette: spec 9f37e12b, R1, R4, R5, R6, R7.
 *
 * `ts/src/shell/paletteCatalog.ts` is the data model the component renders —
 * no React, no DOM — so the ranking, the scope filter, the declared group
 * order, the path shortening and the trim threshold are all assertable as
 * functions. They are asserted here rather than through the rendered palette
 * because a render test that happens to show the right rows cannot say WHY,
 * and four of the five traps the spec's risk register names (R-A2, R-A4, R-A5
 * and the vacuous group-order pass) are properties of these functions.
 *
 * Imported through `../src/shell`, not the module path: A7 makes the barrel
 * re-export the contract, so a module that exists but is not re-exported is a
 * failure this file is supposed to catch.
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

describe('collectEntries — merged sources, namespaced ids, scope filter (R1)', () => {
  /** Three sources: one unscoped, one scoped to 'editor', one to 'admin'. */
  const sources = (): CommandSource[] => [
    source('nav', [entry('home', 'Home'), entry('library', 'Library')]),
    source('run', [entry('render', 'Render now', { groupId: 'run' }), entry('cancel', 'Cancel', { groupId: 'run' })], {
      scope: ['editor'],
    }),
    source('admin', [entry('purge', 'Purge cache', { groupId: 'admin' })], { scope: ['admin'] }),
  ];

  it('AC1.1 merges the sources in play, in source order, and drops the one out of scope', () => {
    const collected = collectEntries(sources(), ['editor']);
    expect(collected.map((e) => e.id)).toEqual(['nav:home', 'nav:library', 'run:render', 'run:cancel']);
    expect(collected.some((e) => e.id.startsWith('admin:'))).toBe(false);
  });

  it('AC1.2 treats an absent activeScopes as the empty set, so only unscoped sources contribute', () => {
    expect(collectEntries(sources()).map((e) => e.id)).toEqual(['nav:home', 'nav:library']);
    // Explicitly empty must mean the same thing as absent.
    expect(collectEntries(sources(), []).map((e) => e.id)).toEqual(['nav:home', 'nav:library']);
  });

  it('AC1.2 keeps a scoped source whose scope overlaps the active set on ANY of its strings', () => {
    const multi = [source('run', [entry('render', 'Render now')], { scope: ['editor', 'viewer'] })];
    expect(collectEntries(multi, ['viewer']).map((e) => e.id)).toEqual(['run:render']);
    expect(collectEntries(multi, ['other']).map((e) => e.id)).toEqual([]);
  });

  it('AC1.3 namespaces unconditionally, so two sources carrying the same entry id cannot collide', () => {
    const collided = collectEntries(
      [source('nav', [entry('new', 'New render')]), source('run', [entry('new', 'New render')])],
      [],
    );
    expect(collided.map((e) => e.id)).toEqual(['nav:new', 'run:new']);
    expect(new Set(collided.map((e) => e.id)).size).toBe(2);
  });

  it('AC1.3 leaves the entry otherwise untouched: the namespaced id is the only field rewritten', () => {
    const original = entry('home', 'Home', { description: 'The dashboard', aliases: ['start'] });
    const [collected] = collectEntries([source('nav', [original])], []);
    expect(collected.title).toBe('Home');
    expect(collected.description).toBe('The dashboard');
    expect(collected.aliases).toEqual(['start']);
    expect(collected.run).toBe(original.run);
  });

  it('collects a pending or failed source’s entries rather than dropping the source (D10, D11)', () => {
    const collected = collectEntries(
      [
        source('tickets', [], { pending: true }),
        source('nav', [entry('home', 'Home')]),
        source('search', [], { error: 'HTTP 503' }),
      ],
      [],
    );
    expect(collected.map((e) => e.id)).toEqual(['nav:home']);
  });
});

describe('rankEntries — best first, ties in collected order (R1)', () => {
  it('AC1.4 puts a title-prefix match above a substring match, and keeps collected order on a tie', () => {
    const library = entry('lib', 'Library');
    const calibrate = entry('cal', 'Calibrate');
    expect(rankEntries('lib', [calibrate, library]).map((e) => e.id)).toEqual(['lib', 'cal']);

    const a = entry('a', 'Alpha');
    const b = entry('b', 'Beta');
    const c = entry('c', 'Gamma');
    expect(rankEntries('', [c, a, b]).map((e) => e.id)).toEqual(['c', 'a', 'b']);
  });

  it('drops the entries that do not match at all', () => {
    expect(rankEntries('lib', [entry('cal', 'Calibrate'), entry('zed', 'Zed')]).map((e) => e.id)).toEqual([
      'cal',
    ]);
  });

  it('reads the group title through the resolver it is given, so a group match ranks', () => {
    const cancel = entry('cancel', 'Stop the job', { groupId: 'run' });
    const titleOf = (id: string): string | undefined => GROUPS.find((g) => g.id === id)?.title;
    expect(rankEntries('run', [cancel], titleOf).map((e) => e.id)).toEqual(['cancel']);
    // With no resolver the group title is not matchable and the entry drops out.
    expect(rankEntries('run', [cancel]).map((e) => e.id)).toEqual([]);
  });
});

describe('scoreEntry — title, group, description and aliases (R4)', () => {
  const cancel = entry('cancel', 'Cancel the running job', {
    groupId: 'run',
    description: 'Stops the active render',
    aliases: ['abort'],
  });
  const fresh = entry('new', 'New render');
  const library = entry('lib', 'Go to Library');
  const calibrate = entry('cal', 'Calibrate');

  it('scores the five tiers in the documented order (A3)', () => {
    expect(scoreEntry('new', fresh)).toBe(0);
    expect(scoreEntry('lib', library)).toBe(1);
    expect(scoreEntry('lib', calibrate)).toBe(2);
    expect(scoreEntry('abort', cancel)).toBe(3);
    expect(scoreEntry('nwr', fresh)).toBe(4);
  });

  it('AC4.1 matches an alias that appears in no displayed field at all', () => {
    // 'abort' is in neither the title nor the description; the alias is the
    // only place it exists. The rendered half of this is in
    // commandPalette.test.tsx, which asserts the row shows no 'abort'.
    expect(cancel.title.toLowerCase()).not.toContain('abort');
    expect((cancel.description ?? '').toLowerCase()).not.toContain('abort');
    expect(scoreEntry('abort', cancel)).toBe(3);
  });

  it('AC4.2 matches through the group title for an entry whose own text has no such word', () => {
    const stop = entry('stop', 'Halt the job', { groupId: 'run', description: 'Ends it' });
    expect(scoreEntry('run', stop, 'Run')).toBe(3);
    // Without the group title the same query finds nothing: the group title is
    // doing the matching, not a stray substring of the entry.
    expect(scoreEntry('run', stop)).toBeNull();
  });

  it('AC4.2 matches through the description', () => {
    expect(scoreEntry('active render', cancel)).toBe(3);
  });

  it('AC4.3 returns null for a query that matches nothing', () => {
    expect(scoreEntry('zzz', fresh)).toBeNull();
    expect(scoreEntry('zzz', cancel, 'Run')).toBeNull();
  });

  it('AC4.4 scores every entry 0 for an empty or whitespace-only query', () => {
    for (const q of ['', '   ', '\t']) {
      expect(scoreEntry(q, fresh)).toBe(0);
      expect(scoreEntry(q, cancel)).toBe(0);
    }
  });

  it('compares case-insensitively on both sides', () => {
    expect(scoreEntry('CANCEL', cancel)).toBe(0);
    expect(scoreEntry('ABORT', cancel)).toBe(3);
    expect(scoreEntry('cancel', entry('x', 'CANCEL THE JOB'))).toBe(0);
  });

  it('trims the query before matching', () => {
    expect(scoreEntry('  new  ', fresh)).toBe(0);
  });
});

describe('groupRanked — declared order wins at every query (R5)', () => {
  const rows = (...ids: string[]): PaletteEntry[] => ids.map((id) => entry(id, id, { groupId: id.split('-')[0] }));
  const headings = (groups: readonly { group: PaletteGroup }[]): string[] =>
    groups.map((g) => g.group.title);

  it('AC5.1 renders the declared order when every group has a match', () => {
    const ranked = rows('admin-1', 'go-1', 'run-1');
    expect(headings(groupRanked(ranked, GROUPS))).toEqual(['Go to', 'Run', 'Admin']);
  });

  it('AC5.1 omits a group with no matching row rather than reordering or rendering it empty', () => {
    // Query B of AC5.1: matches in 'admin' ALONE. The guard against R-A2 — two
    // match sets that both hit every group pass vacuously.
    const onlyAdmin = groupRanked(rows('admin-1'), GROUPS);
    expect(headings(onlyAdmin)).toEqual(['Admin']);
    expect(onlyAdmin.every((g) => g.rows.length > 0)).toBe(true);
  });

  it('AC5.1 keeps the declared order even when the best-scoring row is in a later group', () => {
    // Query C: 'admin' holds the best row, yet 'Go to' still renders first,
    // because the ranked order within a group never moves the group.
    const ranked = rows('admin-1', 'go-1');
    expect(headings(groupRanked(ranked, GROUPS))).toEqual(['Go to', 'Admin']);
    expect(groupRanked(ranked, GROUPS)[0].rows.map((r) => r.id)).toEqual(['go-1']);
  });

  it('AC5.1 sorts rows WITHIN a group by the ranked order it was given', () => {
    const ranked = [entry('b', 'B', { groupId: 'go' }), entry('a', 'A', { groupId: 'go' })];
    expect(groupRanked(ranked, GROUPS)[0].rows.map((r) => r.id)).toEqual(['b', 'a']);
  });

  it('AC5.2 puts an undeclared groupId after every declared group, in first-appearance order', () => {
    const ranked = [
      entry('m', 'M', { groupId: 'misc' }),
      entry('o', 'O', { groupId: 'other' }),
      entry('g', 'G', { groupId: 'go' }),
    ];
    expect(groupRanked(ranked, GROUPS).map((g) => g.group.id)).toEqual(['go', 'misc', 'other']);
  });

  it('AC5.2 gives an undeclared group a non-empty title, so its heading is readable', () => {
    const [, undeclared] = groupRanked(
      [entry('g', 'G', { groupId: 'go' }), entry('m', 'M', { groupId: 'misc' })],
      GROUPS,
    );
    expect(undeclared.group.title.length).toBeGreaterThan(0);
  });

  it('declares every group’s rows exactly once: no entry is dropped or duplicated', () => {
    const ranked = rows('go-1', 'go-2', 'run-1', 'admin-1');
    const flattened = groupRanked(ranked, GROUPS).flatMap((g) => g.rows.map((r) => r.id));
    expect(flattened.sort()).toEqual(['admin-1', 'go-1', 'go-2', 'run-1']);
  });
});

describe('groupRanked — trimming only while the query is empty (R7)', () => {
  const twelve = (): PaletteEntry[] =>
    Array.from({ length: 12 }, (_, i) => entry(`go-${i}`, `Go ${i}`, { groupId: 'go' }));

  it('AC7.1 trims a group to five rows and reports the exact hidden count', () => {
    const [group] = groupRanked(twelve(), GROUPS, { trim: true });
    expect(group.rows).toHaveLength(5);
    expect(group.hiddenCount).toBe(7);
    expect(group.rows.map((r) => r.id)).toEqual(['go-0', 'go-1', 'go-2', 'go-3', 'go-4']);
  });

  it('AC7.2 trims nothing and hides nothing when trim is off', () => {
    const [group] = groupRanked(twelve(), GROUPS, { trim: false });
    expect(group.rows).toHaveLength(12);
    expect(group.hiddenCount).toBe(0);
  });

  it('defaults to no trimming when no options are given, so a caller cannot hide rows by omission', () => {
    expect(groupRanked(twelve(), GROUPS)[0].rows).toHaveLength(12);
  });

  it('honours a group’s own collapseAfter over the default five', () => {
    const groups: PaletteGroup[] = [{ id: 'go', title: 'Go to', collapseAfter: 3 }];
    const [group] = groupRanked(twelve(), groups, { trim: true });
    expect(group.rows).toHaveLength(3);
    expect(group.hiddenCount).toBe(9);
  });

  it('hides nothing in a group already at or under its threshold', () => {
    const five = Array.from({ length: 5 }, (_, i) => entry(`go-${i}`, `Go ${i}`));
    const [group] = groupRanked(five, GROUPS, { trim: true });
    expect(group.rows).toHaveLength(5);
    expect(group.hiddenCount).toBe(0);
  });

  it('counts the singular honestly: six entries hide one, not “1 more” of several', () => {
    const six = Array.from({ length: 6 }, (_, i) => entry(`go-${i}`, `Go ${i}`));
    expect(groupRanked(six, GROUPS, { trim: true })[0].hiddenCount).toBe(1);
  });

  it('trims each group independently rather than capping the whole list', () => {
    const mixed = [
      ...Array.from({ length: 7 }, (_, i) => entry(`go-${i}`, `Go ${i}`, { groupId: 'go' })),
      ...Array.from({ length: 7 }, (_, i) => entry(`run-${i}`, `Run ${i}`, { groupId: 'run' })),
    ];
    const trimmed = groupRanked(mixed, GROUPS, { trim: true });
    expect(trimmed.map((g) => [g.rows.length, g.hiddenCount])).toEqual([
      [5, 2],
      [5, 2],
    ]);
  });
});

describe('shortenPath — the disambiguating segments, not a CSS truncation (R6)', () => {
  it('AC6.2 keeps the last three segments and marks that it dropped some', () => {
    expect(shortenPath(['a', 'b', 'c', 'd', 'e'])).toBe('… / c / d / e');
  });

  it('AC6.2 leaves a short path whole, with no ellipsis', () => {
    expect(shortenPath(['a', 'b'])).toBe('a / b');
    expect(shortenPath(['a', 'b', 'c'])).toBe('a / b / c');
    expect(shortenPath(['a'])).toBe('a');
  });

  it('AC6.2 returns the empty string for an absent or empty path', () => {
    expect(shortenPath(undefined)).toBe('');
    expect(shortenPath([])).toBe('');
  });

  it('keeps the END of the path, which is the part that disambiguates two siblings (D5)', () => {
    const left = shortenPath(['workspace', 'lore-eden', 'settings']);
    const right = shortenPath(['workspace', 'tinkercg', 'settings']);
    expect(left).not.toBe(right);
    expect(left).toContain('settings');
    expect(right).toContain('settings');
  });

  it('takes the segment count as a parameter, so the three is the default and not a constant', () => {
    expect(shortenPath(['a', 'b', 'c', 'd'], 2)).toBe('… / c / d');
    expect(shortenPath(['a', 'b', 'c', 'd'], 4)).toBe('a / b / c / d');
  });

  it('ACCEPTED LIMIT: two siblings differing only above the third-from-last segment collide', () => {
    // D5 and the ticket's out-of-scope list both name this. Asserted rather
    // than left implicit, so a later stage cannot read the silence as a bug.
    expect(shortenPath(['org', 'alpha', 'x', 'y', 'z'])).toBe(shortenPath(['org', 'beta', 'x', 'y', 'z']));
  });
});
