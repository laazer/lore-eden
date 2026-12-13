/**
 * Adversarial cover for `SearchMenu` — stage `test-break`.
 *
 * `searchMenu.test.tsx` proves R7.1-R7.12 once each. This file goes after the
 * boundaries beside them: the cap's off-by-one, the asynchrony the happy-path
 * ordering test does not reach, the two constraints R7 states in prose and gives
 * no numbered criterion (`scrollIntoView?.()` and per-instance option ids), and
 * the query strings an operator actually types.
 *
 * The 200ms threshold is driven with `vi.useFakeTimers()` throughout, as R7.7
 * requires: a real-timer test here is flaky in both directions.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { SearchMenu, type SearchMenuOption } from '../src/menus';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

type SearchFn = (query: string) => SearchMenuOption[] | Promise<SearchMenuOption[]>;

function searchOptions(count: number, prefix = 'Item'): SearchMenuOption[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `option-${index}`,
    label: `${prefix} ${index + 1}`,
  }));
}

function mountSearch(search: SearchFn, onPick: (option: SearchMenuOption) => void = vi.fn()) {
  const view = render(<SearchMenu label="Find a file" search={search} onPick={onPick} />);
  const input = screen.getByRole('combobox');
  input.focus();
  return { ...view, input, onPick };
}

function typeQuery(input: HTMLElement, value: string): void {
  fireEvent.change(input, { target: { value } });
}

/** The option the input's `aria-activedescendant` points at. */
function activeOption(input: HTMLElement): HTMLElement | null {
  const id = input.getAttribute('aria-activedescendant');
  return id ? document.getElementById(id) : null;
}

function optionLabels(): string[] {
  return screen.queryAllByRole('option').map((option) => option.textContent ?? '');
}

describe('R7 SearchMenu — the cap, at its edges', () => {
  it('shows no count row at exactly the cap', () => {
    // R7.6 runs 60. Fifty is `total > MAX_RESULTS` versus `total >= MAX_RESULTS`,
    // and the wrong one renders `0 more — keep typing to narrow.` — a row that
    // tells the operator nothing is missing while taking a slot in the list.
    const { input } = mountSearch(() => searchOptions(50));

    typeQuery(input, 'it');

    expect(screen.getAllByRole('option')).toHaveLength(50);
    expect(screen.queryByText(/more — keep typing to narrow\./)).not.toBeInTheDocument();
  });

  it('says "1 more" for the first result past the cap', () => {
    // The other side of the same comparison, and the singular the format string
    // has to produce: `n = total - 50` with `total = 51` is exactly 1, and
    // `${n} more` is the specified wording — not "1 more results".
    const { input } = mountSearch(() => searchOptions(51));

    typeQuery(input, 'it');

    expect(screen.getAllByRole('option')).toHaveLength(50);
    expect(screen.getByText('1 more — keep typing to narrow.')).toBeInTheDocument();
  });

  it('renders the first fifty, not an arbitrary fifty', () => {
    // "the list renders the first 50" is an ordering claim. A `filter` applied
    // after a `slice` taken from the wrong end, or a sort introduced for the
    // cap, would still render fifty rows and the right count.
    const { input } = mountSearch(() => searchOptions(60));

    typeQuery(input, 'it');

    const labels = optionLabels();
    expect(labels[0]).toBe('Item 1');
    expect(labels[49]).toBe('Item 50');
    expect(labels).not.toContain('Item 51');
  });

  it('keeps the count row out of the arrow ring', () => {
    // The spec: the count row "is not reachable by arrow keys". With the ring
    // sized from the rendered rows rather than from the capped options, `End`
    // points `aria-activedescendant` at a row that is not an option — which a
    // screen reader reads as the selection, and `Enter` then picks nothing.
    const { input } = mountSearch(() => searchOptions(60));
    typeQuery(input, 'it');

    fireEvent.keyDown(input, { key: 'End' });

    const active = activeOption(input);
    expect(active).toBe(screen.getAllByRole('option')[49]);
    expect(active).toHaveTextContent('Item 50');
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(activeOption(input)).toBe(screen.getAllByRole('option')[0]);
  });

  it('picks the fiftieth option, the last one the cap leaves pickable', () => {
    // The boundary on the other contract: `onPick` must receive the option, and
    // an implementation indexing `onPick` into the *uncapped* array hands back
    // whatever sits at index 49 of a differently-ordered list.
    const onPick = vi.fn();
    const { input } = mountSearch(() => searchOptions(60), onPick);
    typeQuery(input, 'it');
    fireEvent.keyDown(input, { key: 'End' });

    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ label: 'Item 50' }));
  });
});

describe('R7 SearchMenu — asynchrony the ordering test does not reach', () => {
  it('ignores a rejection that belongs to a superseded query', async () => {
    // R7.12 drops a stale *resolve*. A stale *reject* is the same race through
    // the other branch, and it is the worse failure: the operator sees `Could
    // not search.` over results that arrived fine. A per-query guard on the
    // resolve path only — the obvious implementation — passes R7.12 and fails
    // this.
    let rejectOlder: (error: Error) => void = () => undefined;
    const older = new Promise<SearchMenuOption[]>((_, reject) => {
      rejectOlder = reject;
    });
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(older)
      .mockReturnValueOnce(Promise.resolve(searchOptions(2, 'Newer')));
    const { input } = mountSearch(search);

    typeQuery(input, 'it');
    typeQuery(input, 'ite');

    // Awaited rather than chained with `.then`. React's `act` returns a thenable
    // of its own, and a `.then` hung off it resolves before the work inside
    // settles — the assertions then run in a later test's DOM, where they throw
    // an uncaught "found multiple elements" rather than failing this one.
    await act(async () => {
      rejectOlder(new Error('the older query failed'));
      await older.catch(() => undefined);
    });

    expect(screen.queryByText('Could not search.')).not.toBeInTheDocument();
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('does not update state for a search that resolves after unmount', async () => {
    // A menu dismissed while its search is outstanding is the common case —
    // Escape, an outside click, a route change. React 19 logs no warning for a
    // post-unmount `setState`, so the only way this fails loudly is a spy on
    // console.error plus an assertion that nothing was re-rendered into a
    // detached tree.
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    let settle: (options: SearchMenuOption[]) => void = () => undefined;
    const pending = new Promise<SearchMenuOption[]>((resolve) => {
      settle = resolve;
    });
    const { input, unmount } = mountSearch(() => pending);
    typeQuery(input, 'it');

    unmount();

    await act(async () => {
      settle(searchOptions(3));
      await pending;
    });

    expect(errors).not.toHaveBeenCalled();
    // `queryAllByRole`, not `queryByRole`: the singular form throws on multiple
    // matches instead of reporting them, so it turns a real regression here
    // into an uncaught exception attributed to whatever ran next.
    expect(screen.queryAllByRole('option')).toHaveLength(0);
  });

  it('never flashes the loading row for a synchronous search', () => {
    // R7's own words: "A `search` that returns an array synchronously never
    // reaches the loading state", and the reason the 200ms threshold exists at
    // all — a local filter over ~14 commands must not flash a row on every
    // keystroke. R7.7 proves the row *appears* for a pending promise; nothing
    // proves it stays away for a resolved one, so a timer started before the
    // call and cleared only in a `.then()` fires here.
    vi.useFakeTimers();
    const { input } = mountSearch(() => searchOptions(3));

    for (const query of ['i', 'it', 'ite', 'item']) typeQuery(input, query);
    act(() => {
      vi.advanceTimersByTime(1000);
    });

    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
    expect(screen.getAllByRole('option')).toHaveLength(3);
  });

  it('keeps no loading row once a slow search has resolved', async () => {
    // The timer's other end. A `setTimeout` that is started per keystroke and
    // never cleared paints `Searching…` 200ms after the results arrived — the
    // state the suite cannot see, because R7.7's promise never resolves.
    //
    // The resolve has to be awaited, not merely fired. A synchronous `act` does
    // not drain the microtask queue — `.then` callbacks wait for the test's own
    // task to finish — so resolving and then advancing the clock in one
    // synchronous body runs the 200ms timer *before* the resolution it is
    // supposed to have been cancelled by. That ordering is unreachable in a
    // browser and no implementation can satisfy it; the first draft of this
    // test asserted it anyway.
    vi.useFakeTimers();
    let settle: (options: SearchMenuOption[]) => void = () => undefined;
    const { input } = mountSearch(
      () =>
        new Promise<SearchMenuOption[]>((resolve) => {
          settle = resolve;
        }),
    );
    typeQuery(input, 'it');

    await act(async () => {
      settle(searchOptions(2));
    });
    act(() => {
      vi.advanceTimersByTime(1000);
    });

    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('asks the host for the query that is in the box, once per change', () => {
    // Nothing asserts what `search` is called *with* except through R7.9's
    // retry. A handler reading the previous render's state — the classic stale
    // closure over a controlled input — searches one keystroke behind, and every
    // existing test types a single value where behind and current are the same.
    const search = vi.fn<SearchFn>(() => []);
    const { input } = mountSearch(search);

    typeQuery(input, 'w');
    typeQuery(input, 'wi');
    typeQuery(input, 'wid');

    expect(search.mock.calls.map(([query]) => query)).toEqual(['w', 'wi', 'wid']);
  });
});

describe('R7 SearchMenu — the states, recovered from', () => {
  it('clears the error when the next query succeeds', () => {
    // R7.9 stops at the retry call. An error held in state and never cleared
    // leaves `Could not search.` above a list of fresh results — two states on
    // screen at once, which the four-state table does not permit.
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(Promise.reject(new Error('no')))
      .mockReturnValueOnce(Promise.resolve(searchOptions(2)));
    const { input } = mountSearch(search);

    typeQuery(input, 'widget');

    return screen
      .findByText('Could not search.')
      .then(() => {
        typeQuery(input, 'widgets');
        return screen.findAllByRole('option');
      })
      .then((options) => {
        expect(options).toHaveLength(2);
        expect(screen.queryByText('Could not search.')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
      });
  });

  it('clears the empty row when the next query matches', () => {
    // The same recovery through the empty branch. `No matches for “widget”`
    // surviving beside results is the identical defect and the identical cause,
    // and the empty state is the one an operator passes through most often.
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(Promise.resolve([]))
      .mockReturnValueOnce(Promise.resolve(searchOptions(1)));
    const { input } = mountSearch(search);

    typeQuery(input, 'widget');

    return screen
      .findByText('No matches for “widget”')
      .then(() => {
        typeQuery(input, 'item');
        return screen.findAllByRole('option');
      })
      .then(() => {
        expect(screen.queryByText(/^No matches for/)).not.toBeInTheDocument();
      });
  });

  it('quotes the query it was given, whatever is in it', () => {
    // The empty row interpolates operator input. A query of `"<b>&` must come
    // back inside the specified curly quotes as itself — React escapes it, so
    // the risk is not injection but a template that trims, lowercases or
    // re-quotes, which makes the row disagree with the box above it.
    const { input } = mountSearch(() => []);
    const query = 'a "<b> & c”';

    typeQuery(input, query);

    expect(screen.getByText(`No matches for “${query}”`)).toBeInTheDocument();
    expect(input).toHaveValue(query);
  });

  it('points aria-activedescendant at nothing while the list is a loading row', () => {
    // The loading row is non-selectable. With an `activeIndex` left over from
    // the previous query and no option to match it, `aria-activedescendant`
    // either dangles at a removed id — which a screen reader reads as nothing at
    // all — or points at the `Searching…` row.
    vi.useFakeTimers();
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(searchOptions(3))
      .mockReturnValueOnce(new Promise<SearchMenuOption[]>(() => undefined));
    const { input } = mountSearch(search);
    typeQuery(input, 'it');
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(activeOption(input)).not.toBeNull();

    typeQuery(input, 'zz');
    act(() => {
      vi.advanceTimersByTime(200);
    });

    expect(screen.getByText('Searching…')).toBeInTheDocument();
    const dangling = input.getAttribute('aria-activedescendant');
    expect(dangling === null || dangling === '').toBe(true);
  });

  it('does not pick anything on Enter with no active option', () => {
    // `activeIndex` starts at -1 and returns there whenever the results change.
    // `options[activeIndex]` is then `undefined`, and an unguarded `onPick` hands
    // the host `undefined` — a crash in the consumer, blamed on the consumer.
    const onPick = vi.fn();
    const { input } = mountSearch(() => searchOptions(3), onPick);
    typeQuery(input, 'it');

    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onPick).not.toHaveBeenCalled();
  });

  it('agrees with itself about whether it is expanded', () => {
    // `aria-expanded` is asserted true once, with a list on screen. Whether it
    // is ever false is not, and a hardcoded `aria-expanded="true"` passes R7.1 —
    // announcing an open listbox to a screen reader over an empty box. The
    // assertion is the invariant rather than a state the spec does not fix:
    // the attribute and the listbox's presence say the same thing.
    const { input } = mountSearch(() => searchOptions(2));

    for (const query of ['', 'it', '']) {
      typeQuery(input, query);
      const expanded = input.getAttribute('aria-expanded');
      expect(expanded).toBe(String(screen.queryByRole('listbox') !== null));
    }
  });
});

describe('R7 SearchMenu — the two prose constraints with no criterion', () => {
  it('scrolls the active option into view without requiring the method to exist', () => {
    // R7 spells this `scrollIntoView?.()` and gives it no numbered criterion, so
    // no test reads it. jsdom implements no `scrollIntoView`, which cuts both
    // ways: an unguarded call throws here (so the arrow tests fail loudly), and a
    // call dropped altogether is invisible in every environment. Both halves are
    // asserted — absent is survivable, present is used.
    const { input } = mountSearch(() => searchOptions(3));
    typeQuery(input, 'it');
    expect(Element.prototype.scrollIntoView).toBeUndefined();

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    const active = activeOption(input);
    expect(active).not.toBeNull();

    const scrollIntoView = vi.fn();
    Object.defineProperty(Element.prototype, 'scrollIntoView', {
      value: scrollIntoView,
      configurable: true,
      writable: true,
    });
    try {
      fireEvent.keyDown(input, { key: 'ArrowDown' });
      expect(scrollIntoView).toHaveBeenCalled();
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it('gives two mounted instances disjoint option ids', () => {
    // R7's own risk entry: "the option `id`s must be unique per instance or two
    // mounted `SearchMenu`s collide. Derive them from React's `useId`." A
    // module-level counter or an id derived from the option's own `id` field —
    // both plausible, both passing every single-instance test — makes
    // `document.getElementById` resolve the *other* menu's row, so
    // `aria-activedescendant` points into a widget the operator is not using.
    render(
      <div>
        <SearchMenu label="First" search={() => searchOptions(3)} onPick={vi.fn()} />
        <SearchMenu label="Second" search={() => searchOptions(3)} onPick={vi.fn()} />
      </div>,
    );
    const [first, second] = screen.getAllByRole('combobox');

    typeQuery(first, 'it');
    typeQuery(second, 'it');

    const ids = screen.getAllByRole('option').map((option) => option.id);
    expect(ids.filter(Boolean)).toHaveLength(6);
    expect(new Set(ids).size).toBe(6);
    const listboxes = screen.getAllByRole('listbox');
    expect(listboxes[0].id).not.toBe(listboxes[1].id);
  });

  it('keeps each instance pointing at its own active option', () => {
    // The consequence of the collision above, asserted at the behaviour rather
    // than at the ids: arrowing in the second menu must leave the first's
    // `aria-activedescendant` alone, and must resolve to a row inside the
    // second's own listbox.
    render(
      <div>
        <SearchMenu label="First" search={() => searchOptions(3)} onPick={vi.fn()} />
        <SearchMenu label="Second" search={() => searchOptions(3)} onPick={vi.fn()} />
      </div>,
    );
    const [first, second] = screen.getAllByRole('combobox');
    typeQuery(first, 'it');
    typeQuery(second, 'it');

    fireEvent.keyDown(second, { key: 'ArrowDown' });

    expect(first.getAttribute('aria-activedescendant')).toBeNull();
    const active = activeOption(second);
    expect(active).not.toBeNull();
    expect(screen.getAllByRole('listbox')[1].contains(active)).toBe(true);
  });
});
