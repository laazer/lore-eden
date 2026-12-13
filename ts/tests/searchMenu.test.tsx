/**
 * `SearchMenu` — requirement R7 of the spec artifact.
 *
 * Split out of `menus.test.tsx`, which the spec named for the components and
 * their hooks: the two files together ran to 1,365 lines and
 * `ts_organization_check.cjs` caps a source file at 1,200. SearchMenu is the
 * self-contained half — a combobox rather than a menu, sharing only
 * `nextMenuIndex` with the other two — so it is the clean cut. Noted in the
 * stage report as a deviation from the two file names the spec pinned.
 *
 * It is a COMBOBOX, not a menu. loremaker's SearchPopperMenu puts a textbox
 * inside a `role="menu"`, which that role does not permit; its layout is worth
 * copying and its markup is not.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi, afterEach } from 'vitest';

import { SearchMenu, type SearchMenuOption } from '../src/menus';

afterEach(() => {
  vi.useRealTimers();
});

// ---------------------------------------------------------------------------
// R7 — `SearchMenu`, a combobox
// ---------------------------------------------------------------------------

function searchOptions(count: number, prefix = 'Item'): SearchMenuOption[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `option-${index}`,
    label: `${prefix} ${index + 1}`,
  }));
}

function deferred<T>() {
  let settle!: (value: T) => void;
  const promise = new Promise<T>((resolve) => {
    settle = resolve;
  });
  return { promise, resolve: settle };
}

type SearchFn = (query: string) => SearchMenuOption[] | Promise<SearchMenuOption[]>;

function renderSearch(search: SearchFn, onPick: (option: SearchMenuOption) => void = vi.fn()) {
  render(<SearchMenu label="Find a file" search={search} onPick={onPick} />);
  const input = screen.getByRole('combobox');
  input.focus();
  return { input, onPick };
}

function typeQuery(input: HTMLElement, value: string): void {
  fireEvent.change(input, { target: { value } });
}

/** The option the input's `aria-activedescendant` points at. */
function activeOption(input: HTMLElement): HTMLElement | null {
  const id = input.getAttribute('aria-activedescendant');
  return id ? document.getElementById(id) : null;
}

describe('R7 SearchMenu — a combobox, not a menu', () => {
  it('wires the input, the list and the options the way the combobox pattern says', () => {
    // R7.1. loremaker's SearchPopperMenu puts a textbox inside a role="menu",
    // which that role does not permit — copy its layout and nothing else.
    const { input } = renderSearch(() => searchOptions(3));

    typeQuery(input, 'it');

    const list = screen.getByRole('listbox');
    expect(input).toHaveAttribute('aria-expanded', 'true');
    expect(input.getAttribute('aria-controls')).toBe(list.id);
    expect(list.id).not.toBe('');
    const rendered = screen.getAllByRole('option');
    expect(rendered).toHaveLength(3);
    for (const option of rendered) expect(option).toHaveAttribute('aria-selected');
  });

  it('renders no menu role anywhere in its subtree', () => {
    // R7.2.
    const { input } = renderSearch(() => searchOptions(3));

    typeQuery(input, 'it');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.queryAllByRole('menuitem')).toHaveLength(0);
  });

  it('moves the active option without moving focus off the input', () => {
    // R7.3. The input keeps focus throughout, which is also why Tab stays an
    // ordinary forward move here (R7.11) and a dismissal in the other two.
    const { input } = renderSearch(() => searchOptions(3));
    typeQuery(input, 'it');

    fireEvent.keyDown(input, { key: 'ArrowDown' });

    expect(document.activeElement).toBe(input);
    const active = activeOption(input);
    expect(active).toBe(screen.getAllByRole('option')[0]);
    expect(active).toHaveAttribute('aria-selected', 'true');
  });

  it.each([
    { presses: ['ArrowDown', 'ArrowUp'], expected: 2 },
    { presses: ['ArrowDown', 'Home'], expected: 0 },
    { presses: ['End'], expected: 2 },
  ])('$presses leaves option $expected active', ({ presses, expected }) => {
    // R7.4, the same wrap as R2.2 because it is the same function: both keyboard
    // models go through `nextMenuIndex`, so they cannot drift apart.
    const { input } = renderSearch(() => searchOptions(3));
    typeQuery(input, 'it');

    for (const key of presses) fireEvent.keyDown(input, { key });

    expect(activeOption(input)).toBe(screen.getAllByRole('option')[expected]);
  });

  it('picks the active option on Enter', () => {
    // R7.5.
    const onPick = vi.fn();
    const { input } = renderSearch(() => searchOptions(3), onPick);
    typeQuery(input, 'it');
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });

    fireEvent.keyDown(input, { key: 'Enter' });

    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ label: 'Item 2' }));
  });

  it('caps the list at fifty and says how many it left out', () => {
    // R7.6. Never silent truncation: the realistic feeds are 4,635 tracked
    // files and 3,951 tickets, where an unbounded list makes arrow navigation
    // useless and a silently cut one makes it wrong.
    const { input } = renderSearch(() => searchOptions(60));

    typeQuery(input, 'it');

    expect(screen.getAllByRole('option')).toHaveLength(50);
    const countRow = screen.getByText('10 more — keep typing to narrow.');
    expect(countRow.closest('[role="option"]')).toBeNull();
  });

  it('does not intercept Tab', () => {
    // R7.11. The APG combobox pattern keeps its input in the page tab sequence;
    // Tab is an ordinary forward move, not a command the widget claims.
    const { input } = renderSearch(() => searchOptions(3));
    typeQuery(input, 'it');

    const notPrevented = fireEvent.keyDown(input, { key: 'Tab' });

    expect(notPrevented).toBe(true);
    expect(screen.getByRole('listbox')).toBeInTheDocument();
  });
});

describe('R7 SearchMenu — the four states, in these words', () => {
  it('shows one Searching row once a search has been outstanding 200ms', () => {
    // R7.7. The threshold is the point: a local filter over ~14 commands
    // resolves immediately and must not flash a row on every keystroke.
    vi.useFakeTimers();
    const { input } = renderSearch(() => new Promise<SearchMenuOption[]>(() => undefined));

    typeQuery(input, 'wid');
    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(199);
    });
    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(1);
    });

    const row = screen.getByText('Searching…');
    expect(row.closest('[role="option"]')).toBeNull();
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(input).toHaveValue('wid');
  });

  it('keeps the query when nothing matched', async () => {
    // R7.8. Kept so it can be edited rather than retyped — the query is the
    // operator's work, and clearing it is the thing that makes a search box
    // tiring to use.
    const { input } = renderSearch(() => Promise.resolve([]));

    typeQuery(input, 'widget');

    expect(await screen.findByText('No matches for “widget”')).toBeInTheDocument();
    expect(input).toHaveValue('widget');
  });

  it('offers a retry that re-runs the same query, with the query and focus kept', async () => {
    // R7.9. Retry against the same function and the same words: a failed search
    // that makes the operator retype is a second failure.
    const search = vi.fn<SearchFn>(() => Promise.reject(new Error('the host said no')));
    const { input } = renderSearch(search);

    typeQuery(input, 'widget');
    expect(await screen.findByText('Could not search.')).toBeInTheDocument();
    expect(search).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }), { detail: 1 });

    expect(search).toHaveBeenCalledTimes(2);
    expect(search.mock.calls.at(-1)?.[0]).toBe('widget');
    expect(input).toHaveValue('widget');
    expect(document.activeElement).toBe(input);
  });

  it('keeps the previous results on screen while a newer query is outstanding', () => {
    // R7.10, and the pair that separates the hint strip from the loading row:
    // R7.7 asserts the row with *no* options beside it, this one asserts the
    // hint with the previous options still there. One element reused for both
    // cannot satisfy them at once — the list would be blanked mid-type.
    vi.useFakeTimers();
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(searchOptions(3))
      .mockReturnValueOnce(new Promise<SearchMenuOption[]>(() => undefined));
    const { input } = renderSearch(search);

    typeQuery(input, 'it');
    expect(screen.getAllByRole('option')).toHaveLength(3);
    typeQuery(input, 'ite');
    act(() => {
      vi.advanceTimersByTime(200);
    });

    expect(screen.getAllByRole('option')).toHaveLength(3);
    expect(screen.getByText('Searching…')).toBeInTheDocument();
  });

  it('drops a late reply for a query that has been superseded', async () => {
    // R7.12. Two searches in flight resolve in whatever order the host decides;
    // the older one arriving last must not overwrite the newer results.
    const older = deferred<SearchMenuOption[]>();
    const newer = deferred<SearchMenuOption[]>();
    const search = vi
      .fn<SearchFn>()
      .mockReturnValueOnce(older.promise)
      .mockReturnValueOnce(newer.promise);
    const { input } = renderSearch(search);

    typeQuery(input, 'it');
    typeQuery(input, 'ite');
    await act(async () => {
      newer.resolve(searchOptions(1, 'Newer'));
    });
    await act(async () => {
      older.resolve(searchOptions(1, 'Older'));
    });

    expect(screen.getAllByRole('option')).toHaveLength(1);
    expect(screen.getByRole('option')).toHaveTextContent('Newer 1');
  });
});
