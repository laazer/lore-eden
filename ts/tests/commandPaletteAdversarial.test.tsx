/**
 * Adversarial cover for the rendered palette — stage `test-break`.
 *
 * `commandPalette.test.tsx` and `paletteSurfaces.test.tsx` walk the spec's
 * requirement table: each numbered criterion is proved once, on the fixture the
 * spec wrote down. This file attacks the implementations that pass both of
 * those files and are still wrong — the state that survives one open/close
 * cycle into the next, the highlight that points at a row the last keystroke
 * removed, the two rows that share a DOM id, the host text that reaches the
 * DOM as markup, and the arrow loop that has nothing left to land on.
 *
 * Every test names the risk it exists for. Where a case sits next to a covered
 * one, the comment says which and why the neighbour is the one that fails.
 *
 * ## The inherited limits are not re-litigated
 *
 * jsdom still does not move focus on a Tab keydown, still computes no layout
 * and still resolves no custom property, and this package still has no
 * `user-event`. Nothing below asserts a landing focus after Tab, a rendered
 * transform or a contrast ratio: those are `paletteSurfaces.test.tsx`'s
 * decomposition and visual-lane holds H1 and H2, and they stay there.
 *
 * ## One invariant is asserted everywhere rather than once
 *
 * `aria-activedescendant` is a promise that a given id is in the document and
 * is an option. A palette that keeps an index across a query change breaks it
 * without breaking any single criterion's assertion, because every covered
 * case reads the attribute at a moment when the list has not changed under it.
 * `expectActiveDescendantSound` below is called after each step of several
 * sequences for that reason.
 */

import { useState } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  CommandPalette,
  type CommandSource,
  type PaletteEntry,
  type PaletteGroup,
  type PaletteSubAction,
  type PaletteSubject,
} from '../src/shell';
import {
  GROUPS,
  InlineHost,
  OverlayHost,
  accessibleName,
  activeOption,
  entry,
  hintRow,
  host,
  interactiveElements,
  openFromButton,
  rowText,
  source,
  threeRows,
} from './paletteFixture';

afterEach(() => {
  vi.useRealTimers();
});

/**
 * The combobox's `aria-activedescendant` names an element that exists, is an
 * option, is inside this input's own listbox, and is not a row the arrows are
 * supposed to skip. An absent attribute is sound — it means nothing is active.
 */
function expectActiveDescendantSound(input: HTMLElement, note: string): void {
  // A detached input is not making the promise: an overlay that ran a command
  // has unmounted, and the attribute on the removed node refers to a list that
  // is equally gone. Asserting on it would be asserting about a document that
  // no longer has either element in it.
  if (!input.isConnected) return;
  const id = input.getAttribute('aria-activedescendant');
  if (id === null) return;
  const target = input.ownerDocument.getElementById(id);
  expect(target, `${note}: aria-activedescendant "${id}" resolves to nothing`).not.toBeNull();
  expect(target!.getAttribute('role'), `${note}: active descendant is not an option`).toBe('option');
  expect(target!.getAttribute('aria-disabled'), `${note}: the highlight is on a disabled row`).not.toBe(
    'true',
  );
  const listId = input.getAttribute('aria-controls');
  if (listId !== null) {
    const listbox = target!.closest('[role="listbox"]');
    expect(listbox?.id, `${note}: the active row belongs to another palette's listbox`).toBe(listId);
  }
}

/* --- the arrow loop has to terminate -------------------------------------- */

describe('the arrow sequence when there is nothing to land on (R10)', () => {
  it('terminates and highlights nothing when EVERY row is disabled', () => {
    // AC10.3 skips one disabled row among three. Wrap-around over a skip list
    // that is empty is the case where `while (!selectable(i)) i = (i + 1) % n`
    // never returns — the suite hangs rather than failing, and a hang in CI is
    // charged to whichever test the runner was on.
    const sources = [
      source('nav', [
        entry('a', 'Alpha', { disabledReason: 'Nothing is running' }),
        entry('b', 'Beta', { disabledReason: 'Nothing is running' }),
      ]),
    ];
    render(<OverlayHost sources={sources} />);
    const input = openFromButton();

    for (const key of ['ArrowDown', 'ArrowUp', 'ArrowDown', 'Enter']) {
      fireEvent.keyDown(input, { key });
      expectActiveDescendantSound(input, `all rows disabled, after ${key}`);
    }
    expect(input.getAttribute('aria-activedescendant')).toBeNull();
    for (const row of sources[0].entries) expect(row.run).not.toHaveBeenCalled();
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('terminates when the only rows are a pending source’s skeletons', () => {
    // The skip list grew with D10 and D11. A palette whose every row is
    // skipped is reachable the moment a host's one source is still loading,
    // which is the FIRST frame of every real session.
    render(<OverlayHost sources={[source('Tickets', [], { pending: true })]} />);
    const input = openFromButton();
    for (const key of ['ArrowDown', 'ArrowUp', 'Enter']) {
      fireEvent.keyDown(input, { key });
      expectActiveDescendantSound(input, `skeletons only, after ${key}`);
    }
    expect(host().textContent).toContain('Tickets');
  });

  it('stays on the single selectable row rather than un-selecting it', () => {
    // The boundary of wrap-around: with one row, ArrowDown's 'next' is itself.
    // `(at + 1) % 1 === 0` is right; `at + 1 >= n ? -1 : at + 1` is the version
    // that passes the three-row case and blanks the one-row case.
    render(<OverlayHost sources={[source('nav', [entry('a', 'Alpha')])]} />);
    const input = openFromButton();
    const only = screen.getByRole('option', { name: /Alpha/ });
    for (const key of ['ArrowDown', 'ArrowUp', 'ArrowDown']) {
      fireEvent.keyDown(input, { key });
      expect(activeOption(input), `after ${key}`).toBe(only);
    }
  });
});

/* --- the highlight across a changing list --------------------------------- */

describe('the highlight survives the list changing under it (R10)', () => {
  const twelve = (): CommandSource[] => [
    source(
      'nav',
      Array.from({ length: 12 }, (_, i) => entry(`go-${i}`, `Place ${i}`)),
    ),
  ];
  const wide: PaletteGroup[] = [{ id: 'go', title: 'Go to', collapseAfter: 20 }];

  it('never points aria-activedescendant at a row the query just removed', () => {
    // The defect this exists for: the active ROW INDEX is kept while the
    // ranked list is recomputed. Every covered assertion reads the attribute
    // at a moment when the list did not change, so the stale index is
    // invisible to the requirement table.
    render(<OverlayHost sources={twelve()} groups={wide} />);
    const input = openFromButton();
    for (let i = 0; i < 9; i += 1) fireEvent.keyDown(input, { key: 'ArrowDown' });
    expectActiveDescendantSound(input, 'after arrowing down the list');

    // 'Place 11' is one row; the highlight was on the tenth.
    fireEvent.change(input, { target: { value: 'Place 11' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);
    expectActiveDescendantSound(input, 'after narrowing to one match');
    expect(activeOption(input)).toBe(screen.getByRole('option', { name: /Place 11/ }));

    // ... and widening again must not restore an index into the old list.
    fireEvent.change(input, { target: { value: 'Place' } });
    expectActiveDescendantSound(input, 'after widening the query again');
    fireEvent.keyDown(input, { key: 'Enter' });
    expectActiveDescendantSound(input, 'after Enter');
  });

  it('stays sound through a query that matches nothing and then matches again', () => {
    // The empty state removes the listbox entirely (AC12.12). Coming back from
    // it is where a retained id points at a node React has unmounted.
    vi.useFakeTimers();
    render(<OverlayHost sources={twelve()} groups={wide} />);
    const input = openFromButton();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.change(input, { target: { value: 'zzz' } });
    expectActiveDescendantSound(input, 'in the empty state');
    expect(screen.queryByRole('listbox')).toBeNull();

    fireEvent.change(input, { target: { value: 'Place 3' } });
    expectActiveDescendantSound(input, 'back from the empty state');
    fireEvent.keyDown(input, { key: 'Enter' });
    act(() => {
      vi.runAllTimers();
    });
    // The row that ran is the one the operator could see highlighted.
    expect(screen.queryByRole('listbox')).toBeNull();
  });

  it('does not carry the query or the highlight from one open into the next', () => {
    // The component's own note says the body is mounted only while open, so
    // the query and highlight start fresh. A rewrite that hoists either into
    // the always-mounted wrapper reopens on yesterday's search, and no
    // criterion asserts the reopen.
    render(<OverlayHost sources={twelve()} groups={wide} />);
    const first = openFromButton();
    fireEvent.change(first, { target: { value: 'Place 7' } });
    fireEvent.keyDown(first, { key: 'ArrowDown' });
    fireEvent.keyDown(document, { key: 'Escape' });

    const second = openFromButton();
    expect((second as HTMLInputElement).value).toBe('');
    expect(screen.getAllByRole('option')).toHaveLength(12);
    expect(activeOption(second)).toBe(screen.getAllByRole('option')[0]);
  });
});

/* --- trimming: the arithmetic, read off the DOM --------------------------- */

describe('the trim affordance accounts for every row it hides (R7)', () => {
  const inGroup = (groupId: string, count: number): PaletteEntry[] =>
    Array.from({ length: count }, (_, i) => entry(`${groupId}-${i}`, `${groupId} place ${i}`, { groupId }));

  const groups: PaletteGroup[] = [
    { id: 'go', title: 'Go to', collapseAfter: 5 },
    { id: 'run', title: 'Run', collapseAfter: 5 },
  ];

  it('expands the group its Show-more row belongs to, not the first group', () => {
    // AC7.4 expands a palette with ONE group, where 'the group' and 'the first
    // group' are the same thing. With two, an implementation holding a single
    // `expanded` boolean, or indexing groups by the row's position in the flat
    // list, expands the wrong one and still shows twelve rows somewhere.
    render(<OverlayHost sources={[source('nav', [...inGroup('go', 7), ...inGroup('run', 7)])]} groups={groups} />);
    const input = openFromButton();
    const second = screen.getByRole('option', { name: 'Show 2 more in Run' });
    fireEvent.mouseDown(second);

    expect(screen.queryByRole('option', { name: 'Show 2 more in Run' })).toBeNull();
    expect(screen.getByRole('option', { name: 'Show 2 more in Go to' })).toBeInTheDocument();
    expect(screen.getAllByRole('option', { name: /run place/ })).toHaveLength(7);
    expect(screen.getAllByRole('option', { name: /go place/ })).toHaveLength(5);
    expectActiveDescendantSound(input, 'after expanding the second group');
  });

  it('never renders a group that is both fully expanded and still offering more', () => {
    // The state criterion 7 exists to forbid, stated as a DOM property rather
    // than as a count: a group cannot simultaneously show all its rows and
    // claim rows are hidden.
    render(<OverlayHost sources={[source('nav', [...inGroup('go', 7), ...inGroup('run', 7)])]} groups={groups} />);
    const input = openFromButton();
    const check = (note: string): void => {
      for (const [label, total] of [
        ['go', 7],
        ['run', 7],
      ] as const) {
        const shown = screen.queryAllByRole('option', { name: new RegExp(`${label} place`) }).length;
        const more = screen.queryByRole('option', {
          name: new RegExp(`Show \\d+ more in ${label === 'go' ? 'Go to' : 'Run'}`),
        });
        const hidden = more === null ? 0 : Number(/Show (\d+) more/.exec(accessibleName(more))![1]);
        expect(shown + hidden, `${note}: ${label} accounts for ${shown} + ${hidden}`).toBe(total);
      }
    };

    check('trimmed');
    fireEvent.mouseDown(screen.getByRole('option', { name: 'Show 2 more in Go to' }));
    check('after expanding Go to');
    fireEvent.change(input, { target: { value: 'place' } });
    check('with a query');
    fireEvent.change(input, { target: { value: '' } });
    check('back to the empty query');
  });

  it('keeps the Show-more row out of the run path even when it is picked with the mouse', () => {
    // AC7.4 covers Enter. The row is an option like any other, so whatever the
    // rows' own mouse binding is, this one must expand rather than run — and a
    // shared handler that reads `entry.run` finds `undefined` and either throws
    // or closes the palette on a row that was supposed to reveal more of it.
    const sources = [source('nav', inGroup('go', 7))];
    render(<OverlayHost sources={sources} groups={groups} />);
    openFromButton();
    fireEvent.mouseDown(screen.getByRole('option', { name: 'Show 2 more in Go to' }));
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    for (const row of sources[0].entries) expect(row.run).not.toHaveBeenCalled();
  });
});

/* --- two palettes, one document ------------------------------------------- */

describe('ids are unique across the whole document (R10)', () => {
  /** The overlay and the inline palette on one page — criterion 11's point. */
  function BothHost({ sources }: { sources: readonly CommandSource[] }) {
    const [open, setOpen] = useState(true);
    return (
      <div data-testid="palette-host">
        <CommandPalette embedding="inline" sources={sources} groups={GROUPS} />
        <CommandPalette
          embedding="overlay"
          open={open}
          onClose={() => setOpen(false)}
          sources={sources}
          groups={GROUPS}
        />
      </div>
    );
  }

  it('gives two palettes on one page distinct option ids, each resolving inside its own listbox', () => {
    // aria-activedescendant is a document-wide id reference. Two palettes that
    // derive row ids from the entry id — or from a module-level counter reset
    // per mount — hand both inputs the same string, and a screen reader reads
    // the wrong row. Criterion 11 makes a page with both embeddings the
    // expected arrangement, and no covered test renders two at once.
    render(<BothHost sources={threeRows()} />);
    const options = Array.from(host().querySelectorAll<HTMLElement>('[role="option"]'));
    expect(options).toHaveLength(6);

    const seen = options.map((option) => option.id);
    expect(seen.every((id) => id !== '')).toBe(true);
    expect(new Set(seen).size).toBe(6);

    for (const input of screen.getAllByRole('combobox')) {
      expectActiveDescendantSound(input, 'two palettes on one page');
    }
  });

  it('drives one palette without moving the other’s highlight', () => {
    render(<BothHost sources={threeRows()} />);
    const [inline, overlay] = screen.getAllByRole('combobox');
    const before = overlay.getAttribute('aria-activedescendant');
    fireEvent.keyDown(inline, { key: 'ArrowDown' });
    fireEvent.keyDown(inline, { key: 'ArrowDown' });
    expect(overlay.getAttribute('aria-activedescendant')).toBe(before);
    expect(inline.getAttribute('aria-activedescendant')).not.toBe(before);
    expectActiveDescendantSound(inline, 'after driving the inline palette');
    expectActiveDescendantSound(overlay, 'the untouched overlay');
  });
});

/* --- host text is text ----------------------------------------------------- */

describe('host text and operator text reach the DOM as text (R2, R12)', () => {
  it('renders a query that looks like markup as characters, injecting no element', () => {
    // The empty-state copy interpolates the operator's own query (D12). A
    // `dangerouslySetInnerHTML` or a `.innerHTML =` anywhere on that path turns
    // the search box into an injection point for whatever a shared link put in
    // it.
    const payload = '<img src=x onerror="window.__pwned = true">';
    render(<OverlayHost sources={threeRows()} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: payload } });

    expect(document.querySelectorAll('img')).toHaveLength(0);
    expect((window as unknown as { __pwned?: boolean }).__pwned).toBeUndefined();
    expect(screen.getByRole('status').textContent).toContain(payload);
  });

  it('renders a title, a description and a path that look like markup as characters', () => {
    const titled = entry('x', '<b>Settings</b>', {
      description: '<script>1</script>',
      path: ['<i>ui</i>', 'settings'],
    });
    render(<OverlayHost sources={[source('nav', [titled])]} />);
    openFromButton();
    const row = screen.getByRole('option', { name: /Settings/ });
    expect(row.querySelectorAll('b, i, script')).toHaveLength(0);
    expect(rowText(row)).toContain('<b>Settings</b>');
  });

  it('keeps the empty-state copy readable for a query of quotes and newlines', () => {
    // The copy wraps the query in typographic quotes; a query that already
    // contains them, or a newline, must not break the sentence into something
    // that reads as a different message.
    render(<OverlayHost sources={threeRows()} />);
    const input = openFromButton() as HTMLInputElement;
    for (const q of ['“”', '"git"', 'a\nb', '   zzz   ']) {
      fireEvent.change(input, { target: { value: q } });
      // Read back from the input rather than from `q`: an `<input>` sanitises
      // newlines out of its own value, so 'a\nb' is 'ab' by the time the
      // palette sees it and demanding the newline in the copy would be
      // demanding it of a control that cannot carry one.
      const typed = input.value.trim();
      if (typed === '') continue;
      const status = screen.getByRole('status');
      expect(status.textContent, `query ${JSON.stringify(q)}`).toContain(
        'Clear the query to see every command.',
      );
      expect(status.textContent).toContain(typed);
    }
  });

  it('names the Retry button even when the failed source carries an empty title', () => {
    // D11's copy is built from the source title. Criterion 2 is unconditional:
    // EVERY element with an interactive role carries a NON-EMPTY accessible
    // name. 'Retry loading ' is an empty name with a prefix, and AC2.1's
    // fixture gives every source a title, so nothing covered catches it.
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('home', 'Home')]),
          { id: 'tickets', title: '', entries: [], error: 'HTTP 503', onRetry: vi.fn() },
        ]}
      />,
    );
    openFromButton();
    const unnamed = interactiveElements(host())
      .filter((element) => accessibleName(element) === '')
      .map((element) => `${element.tagName.toLowerCase()}[role=${element.getAttribute('role')}]`);
    expect(unnamed).toEqual([]);
  });

  it('renders a very long title and a non-ASCII title without crashing or losing the name', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('long', 'L'.repeat(2000)),
            entry('uni', '设置 · réglages · 🎛'),
          ]),
        ]}
      />,
    );
    openFromButton();
    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(2);
    for (const option of options) expect(accessibleName(option).length).toBeGreaterThan(0);
  });
});

/* --- sources at their edges ------------------------------------------------ */

describe('sources at their edges (R1, R12)', () => {
  it('renders an empty source list without a crash and without an empty list box', () => {
    // Named as untested by this ticket's own test-design checkpoint, and left
    // undecided by the spec: with `sources: []` no source has loaded, so
    // AC12.12's precondition for the empty state is unmet, while AC12.11's
    // suppression rule has no pending or failed source to point at.
    //
    // What IS decided, and asserted here: the palette does not crash, and it
    // never renders a list box with no options in it (AC12.12, unconditional).
    // Which of the two messages it shows is deliberately not pinned.
    expect(() => {
      render(<OverlayHost sources={[]} />);
      openFromButton();
    }).not.toThrow();
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(screen.getByRole('combobox')).toBeInTheDocument();
  });

  it('renders a failed source that carries no onRetry without an unnamed or dead control', () => {
    // `onRetry` is optional on CommandSource. A notice that renders a Retry
    // button anyway gives the operator a control that does nothing — the
    // silent failure this repo's own gate is about — and AC12.11 only ever
    // passes one in.
    render(
      <OverlayHost
        sources={[source('nav', [entry('home', 'Home')]), source('Tickets', [], { error: 'HTTP 503' })]}
      />,
    );
    openFromButton();
    expect(host().textContent).toContain('Couldn’t load Tickets.');
    const unnamed = interactiveElements(host()).filter((el) => accessibleName(el) === '');
    expect(unnamed).toEqual([]);
    for (const button of within(host()).queryAllByRole('button')) {
      // Whatever is rendered must not be a Retry that cannot retry.
      if (/Retry/.test(accessibleName(button))) {
        expect(() => fireEvent.click(button)).not.toThrow();
      }
    }
  });

  it('does not claim a source is both loading and failed', () => {
    // Combinatorial: a host that sets `error` on a retry without clearing
    // `pending` renders three skeletons under a notice saying the load failed.
    render(
      <OverlayHost
        sources={[source('Tickets', [], { pending: true, error: 'HTTP 503', onRetry: vi.fn() })]}
      />,
    );
    openFromButton();
    const skeletons = host().querySelectorAll('.le-skeleton').length;
    const failed = host().textContent?.includes('Couldn’t load Tickets.') ?? false;
    // Exactly one of the two, so this cannot be green over a source that
    // vanished from the palette altogether — which is the failure D11 named.
    expect(
      [skeletons > 0, failed].filter(Boolean),
      'a source rendered as loading AND failed, or as neither',
    ).toHaveLength(1);
  });

  it('keeps a scoped source out of the rendered list, not merely out of the ranking', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('home', 'Home')]),
          source('admin', [entry('purge', 'Purge the cache', { groupId: 'admin' })], {
            scope: ['admin'],
          }),
        ]}
        activeScopes={[]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'purge' } });
    expect(screen.queryByRole('option', { name: /Purge/ })).toBeNull();
    expect(screen.getByRole('status')).toBeInTheDocument();
  });

  it('renders two hundred entries and still wraps to the last of them', () => {
    // Virtualisation is out of scope and no performance bar exists; what is
    // claimed is that the arrow sequence is over the rendered rows and not
    // over a window of them, which is where wrap-around quietly stops being
    // wrap-around.
    render(
      <OverlayHost
        sources={[
          source(
            'nav',
            Array.from({ length: 200 }, (_, i) => entry(`go-${i}`, `Place ${i}`)),
          ),
        ]}
        groups={[{ id: 'go', title: 'Go to', collapseAfter: 400 }]}
      />,
    );
    const input = openFromButton();
    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(200);
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe(options[199].id);
    expectActiveDescendantSound(input, 'wrapped to the last of 200');
  });
});

/* --- the sub-action strip at its edges -------------------------------------- */

describe('the sub-action strip at its edges (R9)', () => {
  const subjected = (): CommandSource[] => [
    source('nav', [
      entry('coll', 'Weekly drops', { subject: { kind: 'collection', id: 'c1' } }),
      entry('table', 'Print queue', { subject: { kind: 'table', id: 't1' } }),
    ]),
  ];

  it('renders no strip when the resolver returns an empty list for a subject', () => {
    // AC9.2 covers an entry with NO subject and a palette with NO resolver.
    // This is the third way a row has no actions, and it is the one that
    // renders an empty toolbar — a control-shaped element with nothing in it,
    // which criterion 2's enumeration then has to name.
    render(<OverlayHost sources={subjected()} subActionsFor={() => []} />);
    openFromButton();
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(0);
    expect(interactiveElements(host()).filter((el) => accessibleName(el) === '')).toEqual([]);
  });

  it('resolves only the ACTIVE row’s subject', () => {
    // Asserted as an observable fact rather than as a call count: a resolver
    // that throws for every subject but the active one leaves a palette that
    // renders. A component resolving every row's strip up front — cheap today
    // at 59 entries, and the reason a host's resolver may do real work — takes
    // the whole palette down with it.
    const resolver = (subject: PaletteSubject): PaletteSubAction[] => {
      if (subject.kind !== 'collection') throw new Error(`resolved an inactive subject: ${subject.kind}`);
      return [{ id: 'open', label: 'Open', run: vi.fn() }];
    };
    expect(() => {
      render(<OverlayHost sources={subjected()} subActionsFor={resolver} />);
      openFromButton();
    }).not.toThrow();
    expect(screen.getByRole('toolbar')).toBeInTheDocument();
  });

  it('does not re-render without end when the resolver returns a fresh array each call', () => {
    // A resolver is a prop, and the obvious host writes it inline. If its
    // result lands in a `useEffect` or `useMemo` dependency by identity, the
    // palette renders forever; vitest reports it as a timeout on whichever
    // test it happened in, which is not a report anybody can act on.
    let calls = 0;
    render(
      <OverlayHost
        sources={subjected()}
        subActionsFor={() => {
          calls += 1;
          return [{ id: 'open', label: 'Open', run: vi.fn() }];
        }}
      />,
    );
    openFromButton();
    expect(calls, 'the resolver ran away').toBeLessThan(40);
    expect(calls).toBeGreaterThan(0);
  });

  it('moves the strip when the QUERY changes the active row, not only when an arrow does', () => {
    // AC9.2 moves the active row with ArrowDown. A strip keyed off the arrow
    // handler rather than off the active row stays on the row the operator
    // just filtered out of the list.
    render(<OverlayHost sources={subjected()} subActionsFor={(subject) =>
      subject.kind === 'collection'
        ? [{ id: 'rename', label: 'Rename', run: vi.fn() }]
        : [{ id: 'export', label: 'Export CSV', run: vi.fn() }]
    } />);
    const input = openFromButton();
    expect(accessibleName(screen.getByRole('toolbar'))).toContain('Weekly drops');

    fireEvent.change(input, { target: { value: 'Print' } });
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(1);
    expect(accessibleName(screen.getByRole('toolbar'))).toContain('Print queue');
    expect(
      within(screen.getByRole('toolbar'))
        .getAllByRole('button')
        .map((button) => accessibleName(button)),
    ).toEqual(['Export CSV']);
  });

  it('keeps the strip out of the listbox’s option count', () => {
    // The presentation row S1 pins is a child of the <ul role=listbox>. A
    // palette that gave it role=option to make it arrow-reachable would pass
    // AC9.3 (no focusable DESCENDANT of an option) while breaking AC9.4.
    render(<OverlayHost sources={subjected()} subActionsFor={() => [{ id: 'o', label: 'Open', run: vi.fn() }]} />);
    const input = openFromButton();
    expect(screen.getAllByRole('option')).toHaveLength(2);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getAllByRole('option')).toHaveLength(2);
    expectActiveDescendantSound(input, 'with a strip rendered');
  });
});

/* --- running a command: once, and not swallowed ----------------------------- */

describe('running a command (R10, R-A12)', () => {
  it('runs a row once for a mouse press, even though a click follows it', () => {
    // The initiative's verdict document records a surface that passed 87 of its
    // own tests and bound the wrong mouse event. Here onMouseDown IS the spec
    // (CommandPalette.tsx:234-238, commented). The failure this guards is the
    // 'fix' that ADDS onClick: a real press fires both, and in the inline
    // embedding the row is still mounted to receive the second.
    vi.useFakeTimers();
    const run = vi.fn();
    render(
      <InlineHost sources={[source('nav', [{ id: 'home', title: 'Home', groupId: 'go', run }])]} />,
    );
    const input = screen.getByRole('combobox');
    input.focus();
    const row = screen.getByRole('option', { name: /Home/ });

    expect(fireEvent.mouseDown(row), 'the row must preventDefault to keep focus in the input').toBe(
      false,
    );
    fireEvent.click(row);
    act(() => {
      vi.runAllTimers();
    });
    expect(run).toHaveBeenCalledOnce();
    expect(input).toHaveFocus();
  });

  it('does not swallow an error thrown by a command it ran', () => {
    // The run is dispatched from a timer after the palette has gone (D13), so
    // a try/catch around it would discard the host's failure where nobody can
    // see it — and the palette is already unmounted, so there is no row left
    // to show it on either.
    vi.useFakeTimers();
    render(
      <OverlayHost
        sources={[
          source('nav', [
            {
              id: 'home',
              title: 'Home',
              groupId: 'go',
              run: () => {
                throw new Error('boom');
              },
            },
          ]),
        ]}
      />,
    );
    fireEvent.keyDown(openFromButton(), { key: 'Enter' });
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(() =>
      act(() => {
        vi.runAllTimers();
      }),
    ).toThrow('boom');
  });

  it('calls onClose once for one Escape, and not again once it is gone', () => {
    // AC3.2 presses Escape once. The second press lands while the overlay is
    // unmounted, and a dismissal registered on `document` that was never torn
    // down answers it — closing a dialog the host reopened underneath.
    const onClose = vi.fn();
    render(<OverlayHost sources={threeRows()} onClose={onClose} />);
    openFromButton();
    fireEvent.keyDown(document, { key: 'Escape' });
    fireEvent.keyDown(document, { key: 'Escape' });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('ignores Enter while the query matches nothing', () => {
    vi.useFakeTimers();
    const sources = threeRows();
    render(<OverlayHost sources={sources} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'zzz' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    act(() => {
      vi.runAllTimers();
    });
    for (const row of sources[0].entries) expect(row.run).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toBeInTheDocument();
  });
});

/* --- the inline embedding's quieter promises --------------------------------- */

describe('the inline embedding’s quieter promises (R11)', () => {
  it('clears the query on Escape and leaves the rows it had hidden back in the list', () => {
    // AC11.2 asserts the input's value. The rows are the half that matters:
    // an implementation clearing the input's DOM value without the state
    // behind it leaves an empty box filtering on yesterday's word.
    render(<InlineHost sources={threeRows()} />);
    const input = screen.getByRole('combobox') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'lib' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.value).toBe('');
    expect(screen.getAllByRole('option')).toHaveLength(3);
    expectActiveDescendantSound(input, 'after Escape cleared the query');
  });

  it('lets a whitespace-only query be cleared by Escape like any other non-empty query', () => {
    // 'Non-empty query' for Escape and 'empty query' for trimming are two
    // different tests on the same string (R-A4). A palette that uses
    // `query.trim() !== ''` for BOTH leaves the operator with three invisible
    // spaces in the box that Escape will not clear, and the host page's
    // dismissal firing instead.
    const onAncestorKeyDown = vi.fn();
    render(<InlineHost sources={threeRows()} onAncestorKeyDown={onAncestorKeyDown} />);
    const input = screen.getByRole('combobox') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '   ' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.value).toBe('');
  });

  it('does not let Escape in the inline embedding reach a host that is listening, once it cleared', () => {
    // The other side of AC11.2's propagation assertion: with a query present
    // the press IS handled, so a host dismissal must not also fire. Nothing
    // covered asserts the handled case, and D8 only works if the two differ.
    const onAncestorKeyDown = vi.fn();
    render(<InlineHost sources={threeRows()} onAncestorKeyDown={onAncestorKeyDown} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'lib' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(onAncestorKeyDown).not.toHaveBeenCalled();
  });

  it('renders the hint row outside the keyboard sequence and outside the tab order', () => {
    // D7's row sits under the list and is aria-hidden. A focusable element
    // inside an aria-hidden subtree is the accessibility defect that reads as
    // a working control.
    render(<InlineHost sources={threeRows()} />);
    const hint = hintRow(host());
    expect(hint).toBeDefined();
    expect(
      hint!.querySelectorAll('a[href], button, input, select, textarea, [tabindex]'),
    ).toHaveLength(0);
    expect(hint!.getAttribute('role')).not.toBe('option');
  });
});

/* --- determinism ------------------------------------------------------------ */

describe('determinism', () => {
  it('renders the same rows, in the same order, on a second mount in the same file', () => {
    // Module-level state — a cached ranking, an id counter, a registry
    // singleton — shows up as a second mount that differs from the first, and
    // every covered test mounts once.
    const read = (): string[] => screen.getAllByRole('option').map((row) => rowText(row));

    const first = render(<OverlayHost sources={threeRows()} />);
    openFromButton();
    const before = read();
    first.unmount();

    render(<OverlayHost sources={threeRows()} />);
    openFromButton();
    expect(read()).toEqual(before);
  });
});
