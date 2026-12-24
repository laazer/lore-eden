/**
 * The command palette's interaction core: spec 9f37e12b, R2, R3, R4, R5, R6,
 * R7, R8 and R10 — what the keyboard does, what gets focus, what is named, and
 * what the row renders. The sub-action strip (R9), the five states (R12) and
 * D9's stylesheet live in `paletteSurfaces.test.tsx`; the pure catalog in
 * `paletteCatalog.test.ts`; the registry in `shortcutRegistry.test.tsx`.
 *
 * Three rules this file holds itself to, each from the spec's risk register:
 *
 * - **Roles, not class names** (AC10.5). A class-name assertion makes criterion
 *   10 green for a palette no screen reader can use. The only class names below
 *   are for elements that have no role to query by — the path line, the
 *   shortcut hint, the backdrop — and each says so where it appears.
 * - **Enumerate, don't list** (AC2.1). The accessible-name assertion queries
 *   every interactive element the palette rendered, so an element nobody thought
 *   of fails it too.
 * - **Make the test fail for the right reason.** The rebind happens after mount
 *   (R-A3), the group-order query matches one group (R-A2), the trim query is
 *   whitespace (R-A4), and the alias is a substring of nothing displayed (R-A5).
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  isPaletteHotkey,
  type CommandSource,
  type PaletteGroup,
  type PaletteRunContext,
  type PaletteSubAction,
  type PaletteSubject,
} from '../src/shell';
import {
  GROUPS,
  InlineHost,
  OverlayHost,
  ShortcutRegistry,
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

describe('keyboard drive (R10, criterion 10)', () => {
  it('AC10.1/AC10.2 opens on Mod+K, wraps with the arrows, runs on Enter and dismisses — by roles', () => {
    vi.useFakeTimers();
    const sources = threeRows();
    render(<OverlayHost sources={sources} />);

    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    const input = screen.getByRole('combobox');
    expect(input).toHaveFocus();

    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(3);
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    expect(input.getAttribute('aria-activedescendant')).toBe(options[0].id);

    // ArrowUp from the first row wraps to the last.
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe(options[2].id);
    expect(options[2]).toHaveAttribute('aria-selected', 'true');

    // ArrowDown from the last wraps back to the first.
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe(options[0].id);

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.queryByRole('listbox')).toBeNull();
    act(() => {
      vi.runAllTimers();
    });
    expect(sources[0].entries[0].run).toHaveBeenCalledOnce();

    // And the other way out of the palette: open again, dismiss with Escape.
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();
  });

  it('AC10.2 keeps focus in the input the whole time: arrowing never moves it', () => {
    render(<OverlayHost sources={threeRows()} />);
    const input = openFromButton();
    for (const key of ['ArrowDown', 'ArrowDown', 'ArrowUp']) {
      fireEvent.keyDown(input, { key });
      expect(input).toHaveFocus();
    }
  });

  it('AC10.3 skips a disabled row and never leaves aria-activedescendant on it', () => {
    const sources = [
      source('nav', [
        entry('home', 'Home'),
        entry('cancel', 'Cancel the running job', { disabledReason: 'Nothing is running' }),
        entry('library', 'Library'),
      ]),
    ];
    render(<OverlayHost sources={sources} />);
    const input = openFromButton();
    const disabled = screen.getByRole('option', { name: /Cancel the running job/ });
    expect(disabled).toHaveAttribute('aria-disabled', 'true');
    expect(rowText(disabled)).toContain('Nothing is running');

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(activeOption(input)).toBe(screen.getByRole('option', { name: /Library/ }));
    // And wrapping the other way skips it too.
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).not.toBe(disabled.id);
  });

  it('does nothing when Enter lands on a row that cannot run', () => {
    const sources = [
      source('nav', [entry('cancel', 'Cancel', { disabledReason: 'Nothing is running' })]),
    ];
    render(<OverlayHost sources={sources} />);
    const input = openFromButton();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    expect(sources[0].entries[0].run).not.toHaveBeenCalled();
  });

  it('AC10.4/AC12.13 closes BEFORE it runs, asserted as an order and not as two facts', () => {
    vi.useFakeTimers();
    const order: string[] = [];
    const run = vi.fn(() => order.push('run'));
    const sources = [source('nav', [{ id: 'home', title: 'Home', groupId: 'go', run }])];
    render(<OverlayHost sources={sources} onClose={() => order.push('close')} />);
    const input = openFromButton();
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(order).toEqual(['close']);
    expect(screen.queryByRole('listbox'), 'the palette must be gone before the command runs (D13)')
      .toBeNull();
    act(() => {
      vi.runAllTimers();
    });
    expect(order).toEqual(['close', 'run']);
  });

  it('starts the highlight on the best match and moves it as the query changes', () => {
    render(
      <OverlayHost
        sources={[source('nav', [entry('cal', 'Calibrate'), entry('lib', 'Library')])]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'lib' } });
    const options = screen.getAllByRole('option');
    expect(rowText(options[0])).toContain('Library');
    expect(activeOption(input)).toBe(options[0]);
  });
});

describe('isPaletteHotkey', () => {
  const key = (over: Partial<KeyboardEvent>) =>
    ({ key: 'k', metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...over }) as KeyboardEvent;

  it('takes Cmd+K or Ctrl+K and nothing with more modifiers', () => {
    expect(isPaletteHotkey(key({ metaKey: true }))).toBe(true);
    expect(isPaletteHotkey(key({ ctrlKey: true, key: 'K' }))).toBe(true);
    expect(isPaletteHotkey(key({}))).toBe(false);
    expect(isPaletteHotkey(key({ metaKey: true, shiftKey: true }))).toBe(false);
    expect(isPaletteHotkey(key({ ctrlKey: true, key: 'j' }))).toBe(false);
  });
});

/* --- R3: focus return ----------------------------------------------------- */

describe('Escape returns focus to the opener (R3, criterion 3)', () => {
  it('AC3.1 puts focus back on the button the palette was opened from', () => {
    render(<OverlayHost sources={threeRows()} />);
    const opener = screen.getByRole('button', { name: 'Open commands' });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('combobox')).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('AC3.2 calls onClose exactly once for one Escape', () => {
    const onClose = vi.fn();
    render(<OverlayHost sources={threeRows()} onClose={onClose} />);
    openFromButton();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('hands focus back before the command runs, so a command that moves focus wins', () => {
    vi.useFakeTimers();
    let focusedWhenRun: Element | null = null;
    const run = vi.fn(() => {
      focusedWhenRun = document.activeElement;
    });
    render(
      <OverlayHost sources={[source('nav', [{ id: 'home', title: 'Home', groupId: 'go', run }])]} />,
    );
    const opener = screen.getByRole('button', { name: 'Open commands' });
    opener.focus();
    fireEvent.click(opener);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    act(() => {
      vi.runAllTimers();
    });
    expect(focusedWhenRun).toBe(opener);
  });
});

/* --- R2: every interactive element is named ------------------------------- */

describe('every interactive element carries an accessible name (R2, criterion 2)', () => {
  /** The palette with one of everything criterion 2 names. */
  const everything = (): CommandSource[] => [
    source('nav', [
      ...Array.from({ length: 12 }, (_, i) =>
        entry(`go-${i}`, `Go to place ${i}`, { subject: { kind: 'collection', id: `c${i}` } }),
      ),
      entry('cancel', 'Cancel the running job', {
        groupId: 'run',
        disabledReason: 'Nothing is running',
      }),
    ]),
    source('tickets', [], { error: 'HTTP 503', onRetry: vi.fn() }),
  ];

  const subActions = (subject: PaletteSubject): PaletteSubAction[] =>
    subject.kind === 'collection'
      ? [
          { id: 'open', label: 'Open', run: vi.fn() },
          { id: 'rename', label: 'Rename', run: vi.fn() },
        ]
      : [];

  it('AC2.1 ENUMERATES the rendered interactive elements and finds every one named', () => {
    render(<OverlayHost sources={everything()} subActionsFor={subActions} />);
    openFromButton();
    const scope = host();

    const found = interactiveElements(scope);
    // The enumeration must have found the five kinds criterion 2 lists, or it
    // is green over an empty set: rows, a disabled row, a Show-more row, the
    // active row's sub-action buttons, and a failed source's Retry.
    expect(found.length, 'nothing interactive was enumerated').toBeGreaterThanOrEqual(9);
    expect(scope.querySelectorAll('[role="option"]').length).toBeGreaterThanOrEqual(6);
    expect(within(scope).getByRole('button', { name: /Retry/ })).toBeInTheDocument();
    expect(within(scope).getByRole('toolbar')).toBeInTheDocument();

    const unnamed = found
      .filter((element) => accessibleName(element) === '')
      .map((element) => `${element.tagName.toLowerCase()}[role=${element.getAttribute('role')}]`);
    expect(unnamed).toEqual([]);
  });

  it('AC2.2 names the Show-more row with its exact count and group', () => {
    render(
      <OverlayHost
        sources={[
          source(
            'nav',
            Array.from({ length: 12 }, (_, i) => entry(`go-${i}`, `Go to place ${i}`)),
          ),
        ]}
        groups={[{ id: 'go', title: 'Go to', collapseAfter: 5 }]}
      />,
    );
    openFromButton();
    const showMore = screen.getByRole('option', { name: /Show 7 more/ });
    expect(accessibleName(showMore)).toBe('Show 7 more in Go to');
  });

  it('names a Show-more row of one in the singular', () => {
    render(
      <OverlayHost
        sources={[
          source(
            'nav',
            Array.from({ length: 6 }, (_, i) => entry(`go-${i}`, `Go to place ${i}`)),
          ),
        ]}
        groups={[{ id: 'go', title: 'Go to', collapseAfter: 5 }]}
      />,
    );
    openFromButton();
    expect(accessibleName(screen.getByRole('option', { name: /Show 1 more/ }))).toBe(
      'Show 1 more in Go to',
    );
  });

  it('leaves the keyboard hint row out of the interactive class entirely (D7)', () => {
    render(<OverlayHost sources={threeRows()} />);
    openFromButton();
    const hint = hintRow(host());
    expect(hint, 'D7 requires a persistent keyboard hint row').toBeDefined();
    expect(hint).toHaveAttribute('aria-hidden', 'true');
    expect(interactiveElements(host())).not.toContain(hint);
  });
});

/* --- R4 rendered half: an alias that is displayed nowhere ------------------ */

describe('an alias finds a row whose displayed text does not contain it (R4, criterion 4)', () => {
  it('AC4.1 finds "Cancel the running job" by "abort", and the row shows no "abort"', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('cancel', 'Cancel the running job', {
              groupId: 'run',
              description: 'Stops the active render',
              aliases: ['abort'],
            }),
            entry('home', 'Home'),
          ]),
        ]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'abort' } });

    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(1);
    const row = options[0];
    expect(rowText(row)).toContain('Cancel the running job');
    // The whole point: the matched word appears in none of the rendered text,
    // so the match cannot be a substring of anything on screen (R-A5).
    expect(rowText(row).toLowerCase()).not.toContain('abort');
  });
});

/* --- R5 rendered half: declared group order -------------------------------- */

describe('group order is declared, not scored (R5, criterion 5)', () => {
  const sources = (): CommandSource[] => [
    source('nav', [
      entry('go-home', 'Home base', { groupId: 'go' }),
      entry('run-render', 'Render now', { groupId: 'run' }),
      entry('admin-purge', 'Purge the cache', { groupId: 'admin', aliases: ['zeta'] }),
    ]),
  ];

  const headings = (): string[] =>
    Array.from(host().querySelectorAll('[role="presentation"]'))
      .map((element) => (element.textContent ?? '').trim())
      .filter((text) => GROUPS.some((group) => group.title === text));

  it('AC5.1 renders the declared order with an empty query', () => {
    render(<OverlayHost sources={sources()} />);
    openFromButton();
    expect(headings()).toEqual(['Go to', 'Run', 'Admin']);
  });

  it('AC5.1 omits the groups with no match rather than reordering — one group only', () => {
    // Query B: matches in 'admin' ALONE. Two match sets that both hit every
    // group would pass vacuously (R-A2).
    render(<OverlayHost sources={sources()} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'zeta' } });
    expect(headings()).toEqual(['Admin']);
    expect(screen.getAllByRole('option')).toHaveLength(1);
  });

  it('AC5.1 keeps Go to above Admin even when the best-scoring row is in Admin', () => {
    // Query C: 'Purge the cache' is a title-prefix match (tier 0) and
    // 'Home base' matches only through the loosest tiers, yet the group order
    // does not move.
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('go-home', 'Home base', { groupId: 'go', aliases: ['purge-adjacent'] }),
            entry('admin-purge', 'Purge the cache', { groupId: 'admin' }),
          ]),
        ]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'purge' } });
    expect(headings()).toEqual(['Go to', 'Admin']);
  });
});

/* --- R6: the path line ----------------------------------------------------- */

describe('the path disambiguates two same-named rows (R6, criterion 6)', () => {
  it('AC6.1 renders two "Settings" rows whose TEXT differs', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('a', 'Settings', { path: ['workspace', 'lore-eden', 'settings'] }),
            entry('b', 'Settings', { path: ['workspace', 'tinkercg', 'settings'] }),
          ]),
        ]}
      />,
    );
    openFromButton();
    const [first, second] = screen.getAllByRole('option', { name: /Settings/ });
    // textContent, not an attribute: an implementation that set a title or a
    // data- attribute while rendering nothing would otherwise pass.
    expect(rowText(first)).not.toBe(rowText(second));
    expect(rowText(first)).toContain('lore-eden');
    expect(rowText(second)).toContain('tinkercg');
  });

  it('AC6.1 shortens a long path in the row rather than letting CSS cut it', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('a', 'Settings', { path: ['org', 'workspace', 'lore-eden', 'ui', 'settings'] }),
          ]),
        ]}
      />,
    );
    openFromButton();
    const row = screen.getByRole('option', { name: /Settings/ });
    expect(rowText(row)).toContain('… / lore-eden / ui / settings');
    expect(rowText(row)).not.toContain('org /');
  });

  it('AC6.3 lets a disabled row’s reason replace the description but never the path (S3)', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('a', 'Settings', {
              path: ['workspace', 'lore-eden', 'settings'],
              description: 'Workspace preferences',
              disabledReason: 'You are not an owner',
            }),
          ]),
        ]}
      />,
    );
    openFromButton();
    const row = screen.getByRole('option', { name: /Settings/ });
    expect(rowText(row)).toContain('workspace / lore-eden / settings');
    expect(rowText(row)).toContain('You are not an owner');
    expect(rowText(row)).not.toContain('Workspace preferences');
  });

  it('joins the path and the detail with the middle dot, in that order', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('a', 'Settings', { path: ['ui', 'settings'], description: 'Preferences' }),
          ]),
        ]}
      />,
    );
    openFromButton();
    expect(rowText(screen.getByRole('option', { name: /Settings/ }))).toContain(
      'ui / settings · Preferences',
    );
  });

  it('renders no second line at all for an entry with neither a path nor a description', () => {
    render(<OverlayHost sources={[source('nav', [entry('a', 'Home')])]} />);
    openFromButton();
    const row = screen.getByRole('option', { name: /Home/ });
    expect(row.querySelector('.le-palette-path')).toBeNull();
  });
});

/* --- R7: trimming ---------------------------------------------------------- */

describe('trimming cannot be mistaken for absence (R7, criterion 7)', () => {
  const twelve = (): CommandSource[] => [
    source(
      'nav',
      Array.from({ length: 12 }, (_, i) => entry(`go-${i}`, `Place ${i}`)),
    ),
  ];
  const groups: PaletteGroup[] = [{ id: 'go', title: 'Go to', collapseAfter: 5 }];

  it('AC7.1 shows five rows and one Show-more row while the query is empty', () => {
    render(<OverlayHost sources={twelve()} groups={groups} />);
    openFromButton();
    expect(screen.getAllByRole('option')).toHaveLength(6);
    expect(screen.getByRole('option', { name: 'Show 7 more in Go to' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  });

  it('AC7.2 renders every match and no Show-more row once a query is present', () => {
    render(<OverlayHost sources={twelve()} groups={groups} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'place' } });
    expect(screen.getAllByRole('option')).toHaveLength(12);
    expect(screen.queryByRole('option', { name: /Show \d+ more/ })).toBeNull();
  });

  it('AC7.3 treats a whitespace-only query as empty, and hides no match a real query would show', () => {
    render(<OverlayHost sources={twelve()} groups={groups} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: '   ' } });
    // Still trimmed — whitespace is an empty query (R-A4) ...
    expect(screen.getAllByRole('option')).toHaveLength(6);
    // ... and the rows it shows are the first five, not a filtered subset.
    const shown = screen
      .getAllByRole('option')
      .slice(0, 5)
      .map((row) => rowText(row));
    expect(shown.every((text, i) => text.includes(`Place ${i}`))).toBe(true);
  });

  it('AC7.4 expands that group in place on Enter and leaves the highlight on the sixth row', () => {
    render(<OverlayHost sources={twelve()} groups={groups} />);
    const input = openFromButton();
    for (let i = 0; i < 5; i += 1) fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(accessibleName(activeOption(input)!)).toBe('Show 7 more in Go to');

    fireEvent.keyDown(input, { key: 'Enter' });
    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(12);
    expect(screen.queryByRole('option', { name: /Show \d+ more/ })).toBeNull();
    expect(input.getAttribute('aria-activedescendant')).toBe(options[5].id);
    expect(rowText(options[5])).toContain('Place 5');
  });

  it('AC7.4 runs no command when Enter expands a group', () => {
    const sources = twelve();
    render(<OverlayHost sources={sources} groups={groups} />);
    const input = openFromButton();
    for (let i = 0; i < 5; i += 1) fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });
    for (const row of sources[0].entries) expect(row.run).not.toHaveBeenCalled();
  });

  it('trims each group on its own, so a second group is not capped by the first', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [
            ...Array.from({ length: 7 }, (_, i) => entry(`go-${i}`, `Place ${i}`, { groupId: 'go' })),
            ...Array.from({ length: 7 }, (_, i) => entry(`run-${i}`, `Task ${i}`, { groupId: 'run' })),
          ]),
        ]}
        groups={[
          { id: 'go', title: 'Go to', collapseAfter: 5 },
          { id: 'run', title: 'Run', collapseAfter: 5 },
        ]}
      />,
    );
    openFromButton();
    expect(screen.getByRole('option', { name: 'Show 2 more in Go to' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Show 2 more in Run' })).toBeInTheDocument();
  });
});

/* --- R8 rendered half: the hint comes from the registry -------------------- */

describe('the row reads its shortcut hint from the registry (R8, criterion 8)', () => {
  it('AC8.1 updates the SAME rendered row when the binding changes after mount', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} registry={registry} />);
    openFromButton();
    const row = screen.getByRole('option', { name: /Home/ });
    expect(rowText(row)).toContain('G');
    expect(Array.from(row.querySelectorAll('kbd')).map((k) => k.textContent)).toEqual(['G', 'H']);

    act(() => {
      registry.bind('nav:home', ['G', 'O']);
    });
    expect(Array.from(row.querySelectorAll('kbd')).map((k) => k.textContent)).toEqual(['G', 'O']);
  });

  it('AC8.1 drops the hint when the binding is removed after mount', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} registry={registry} />);
    openFromButton();
    act(() => {
      registry.unbind('nav:home');
    });
    expect(screen.getByRole('option', { name: /Home/ }).querySelectorAll('kbd')).toHaveLength(0);
  });

  it('AC8.2 renders every row and throws nothing with no provider', () => {
    expect(() => {
      render(<OverlayHost sources={threeRows()} />);
      openFromButton();
    }).not.toThrow();
    expect(screen.getAllByRole('option')).toHaveLength(3);
    expect(host().querySelectorAll('kbd')).toHaveLength(0);
  });

  it('keys the hint by the NAMESPACED id, so two sources do not share one binding', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:new', ['G', 'N']);
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('new', 'New from nav')]),
          source('run', [entry('new', 'New from run')]),
        ]}
        registry={registry}
      />,
    );
    openFromButton();
    expect(
      Array.from(screen.getByRole('option', { name: /New from nav/ }).querySelectorAll('kbd')),
    ).toHaveLength(2);
    expect(
      screen.getByRole('option', { name: /New from run/ }).querySelectorAll('kbd'),
    ).toHaveLength(0);
  });

  it('keeps the hint out of the accessible name: it is decoration beside a named option', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} registry={registry} />);
    openFromButton();
    const keys = screen.getByRole('option', { name: /Home/ }).querySelector('.le-palette-keys');
    expect(keys, 'the hint has no role of its own, so the class is the only handle').toBeTruthy();
    expect(keys).toHaveAttribute('aria-hidden', 'true');
  });
});


/* --- R11: the two embeddings ----------------------------------------------- */

/* --- R11: the two embeddings ----------------------------------------------- */

describe('the embedding is a parameter, not a default (R11, criterion 11)', () => {
  it('AC11.1 overlay: a modal dialog over a backdrop, Escape closes, and run gets openTarget overlay', () => {
    vi.useFakeTimers();
    const seen: PaletteRunContext[] = [];
    render(
      <OverlayHost
        sources={[
          source('nav', [{ id: 'home', title: 'Home', groupId: 'go', run: (ctx) => seen.push(ctx) }]),
        ]}
      />,
    );
    const input = openFromButton();
    const dialog = screen.getByRole('dialog', { name: 'Commands' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(host().querySelector('.le-dialog-backdrop')).toBeTruthy();

    fireEvent.keyDown(input, { key: 'Enter' });
    act(() => {
      vi.runAllTimers();
    });
    expect(seen).toEqual([{ openTarget: 'overlay' }]);
  });

  it('AC11.2 inline: no dialog, no backdrop, and run gets openTarget in-place with the palette still up', () => {
    const seen: PaletteRunContext[] = [];
    vi.useFakeTimers();
    render(
      <InlineHost
        sources={[
          source('nav', [{ id: 'home', title: 'Home', groupId: 'go', run: (ctx) => seen.push(ctx) }]),
        ]}
      />,
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(host().querySelector('.le-dialog-backdrop')).toBeNull();
    const input = screen.getByRole('combobox');

    fireEvent.keyDown(input, { key: 'Enter' });
    act(() => {
      vi.runAllTimers();
    });
    expect(seen).toEqual([{ openTarget: 'in-place' }]);
    expect(screen.getByRole('listbox'), 'the inline palette stays mounted after a pick').toBeInTheDocument();
  });

  it('AC11.2 inline: Escape with a query clears it and keeps focus in the input', () => {
    render(<InlineHost sources={threeRows()} />);
    const input = screen.getByRole('combobox') as HTMLInputElement;
    input.focus();
    fireEvent.change(input, { target: { value: 'set' } });
    expect(input.value).toBe('set');

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.value).toBe('');
    expect(input).toHaveFocus();
    expect(screen.getByRole('listbox')).toBeInTheDocument();
  });

  it('AC11.2 inline: Escape on an empty query does nothing and does NOT stop propagating', () => {
    const onAncestorKeyDown = vi.fn();
    render(<InlineHost sources={threeRows()} onAncestorKeyDown={onAncestorKeyDown} />);
    const input = screen.getByRole('combobox') as HTMLInputElement;
    fireEvent.keyDown(input, { key: 'Escape' });
    // The host page's own dismissal must still see the press (D8).
    // A palette that called stopPropagation would mean this handler never ran
    // at all, so being called IS the assertion (D8).
    expect(onAncestorKeyDown).toHaveBeenCalledOnce();
    expect(input.value).toBe('');
    expect(screen.getByRole('listbox')).toBeInTheDocument();
  });

  it('AC11.1 renders nothing at all while the overlay is closed', () => {
    render(<OverlayHost sources={threeRows()} />);
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(host().querySelector('.le-dialog-backdrop')).toBeNull();
  });

  it('gives the inline embedding the same rows, roles and keyboard drive as the overlay', () => {
    render(<InlineHost sources={threeRows()} />);
    const input = screen.getByRole('combobox');
    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(3);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe(options[1].id);
  });
});

