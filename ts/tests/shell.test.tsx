import { useState } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  CommandPalette,
  NavRail,
  StatusBar,
  StatusBarItem,
  commandScore,
  isPaletteHotkey,
  nextRailIndex,
  rankCommands,
  useCommandPaletteHotkey,
  type NavRailItem,
  type PaletteCommand,
} from '../src/shell';

const views: NavRailItem<'render' | 'library' | 'box'>[] = [
  { id: 'render', label: 'Render', shortLabel: 'RNDR', icon: '◆', badge: 1, badgeLabel: '1 running' },
  { id: 'library', label: 'Library', icon: '▤' },
  { id: 'box', label: 'Box', icon: '♥' },
];

type View = 'render' | 'library' | 'box';

function Rail({
  initial = 'render',
  expanded = false,
  onSelect = vi.fn(),
}: {
  initial?: View;
  expanded?: boolean;
  onSelect?: (id: View) => void;
}) {
  const [selected, setSelected] = useState<View>(initial);
  const [open, setOpen] = useState(expanded);
  return (
    <NavRail
      items={views}
      selectedId={selected}
      onSelect={(id) => {
        onSelect(id);
        setSelected(id);
      }}
      expanded={open}
      onToggleExpanded={() => setOpen((v) => !v)}
      label="Studio"
    />
  );
}

describe('nextRailIndex', () => {
  it('wraps at both ends and ignores other keys', () => {
    expect(nextRailIndex('ArrowDown', 2, 3)).toBe(0);
    expect(nextRailIndex('ArrowUp', 0, 3)).toBe(2);
    expect(nextRailIndex('Home', 2, 3)).toBe(0);
    expect(nextRailIndex('End', 0, 3)).toBe(2);
    expect(nextRailIndex('Tab', 0, 3)).toBeNull();
    expect(nextRailIndex('ArrowDown', 0, 0)).toBeNull();
  });
});

describe('NavRail', () => {
  it('is a named landmark that says which view is current', () => {
    render(<Rail initial="library" />);
    const nav = screen.getByRole('navigation', { name: 'Studio' });
    const current = within(nav).getByRole('button', { current: 'page' });
    expect(current).toHaveAccessibleName('Library');
  });

  it('keeps the full label as the name while collapsed, and reads the badge in words', () => {
    render(<Rail />);
    const render_ = screen.getByRole('button', { name: /^Render/ });
    expect(render_).toHaveAccessibleName('Render, 1 running');
    // The caption is drawn but is not the name.
    expect(within(render_).getByText('RNDR')).toHaveAttribute('aria-hidden', 'true');
  });

  it('is one tab stop, moved by the arrow keys, and selects on click', () => {
    const onSelect = vi.fn();
    render(<Rail onSelect={onSelect} />);
    const [first, second, third] = screen
      .getAllByRole('button')
      .filter((b) => b.classList.contains('le-rail-item'));
    expect([first, second, third].map((b) => b.tabIndex)).toEqual([0, -1, -1]);

    first.focus();
    fireEvent.keyDown(first, { key: 'ArrowUp' });
    expect(third).toHaveFocus();
    expect(third.tabIndex).toBe(0);

    fireEvent.click(second);
    expect(onSelect).toHaveBeenCalledWith('library');
    expect(second).toHaveAttribute('aria-current', 'page');
  });

  it('toggles between collapsed and expanded, saying which it is', () => {
    render(<Rail />);
    const toggle = screen.getByRole('button', { name: 'Expand navigation' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.getByRole('button', { name: 'Collapse navigation' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('Library')).toHaveClass('le-rail-label');
  });
});

describe('StatusBar', () => {
  it('is a labelled landmark, not a live region', () => {
    render(
      <StatusBar label="Box status">
        <StatusBarItem label="GPU">71 °C</StatusBarItem>
      </StatusBar>,
    );
    const bar = screen.getByRole('contentinfo', { name: 'Box status' });
    expect(bar).not.toHaveAttribute('aria-live');
    expect(bar).not.toHaveAttribute('role', 'status');
  });

  it('says a tone in words, and only items that act are buttons', () => {
    const onClick = vi.fn();
    render(
      <StatusBar label="Box status">
        <StatusBarItem label="GPU" tone="crit" toneLabel="hot" onClick={onClick}>
          94 °C
        </StatusBarItem>
        <StatusBarItem label="RAM">20 / 47 GB</StatusBarItem>
      </StatusBar>,
    );
    const gpu = screen.getByRole('button');
    expect(gpu).toHaveTextContent('GPU94 °Chot');
    fireEvent.click(gpu);
    expect(onClick).toHaveBeenCalledOnce();
    expect(screen.getByText('20 / 47 GB').closest('button')).toBeNull();
  });
});

const cmd = (id: string, label: string, extra: Partial<PaletteCommand> = {}): PaletteCommand => ({
  id,
  label,
  run: vi.fn(),
  ...extra,
});

describe('commandScore and rankCommands', () => {
  const library = cmd('lib', 'Go to Library', { group: 'Go to' });
  const calibrate = cmd('cal', 'Calibrate');
  const cancel = cmd('cancel', 'Cancel the running job', { keywords: ['stop', 'abort'] });
  const fresh = cmd('new', 'New render');

  it('prefers a label start, then a word start, then a substring, keyword, letters in order', () => {
    expect(commandScore('new', fresh)).toBe(0);
    expect(commandScore('lib', library)).toBe(1);
    expect(commandScore('lib', calibrate)).toBe(2);
    expect(commandScore('abort', cancel)).toBe(3);
    expect(commandScore('nwr', fresh)).toBe(4);
    expect(commandScore('zzz', fresh)).toBeNull();
  });

  it('puts "Library" above "Calibrate" for "lib", and keeps the given order on ties', () => {
    expect(rankCommands('lib', [calibrate, library]).map((c) => c.id)).toEqual(['lib', 'cal']);
    expect(rankCommands('', [calibrate, library, fresh]).map((c) => c.id)).toEqual([
      'cal',
      'lib',
      'new',
    ]);
    expect(rankCommands('   ', [cancel])).toEqual([cancel]);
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

function Palette({ commands }: { commands: PaletteCommand[] }) {
  const [open, setOpen] = useState(false);
  useCommandPaletteHotkey(() => setOpen((v) => !v));
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open palette
      </button>
      <CommandPalette open={open} onClose={() => setOpen(false)} commands={commands} />
    </>
  );
}

describe('CommandPalette', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  const commands = () => [
    cmd('render', 'Go to Render', { group: 'Go to' }),
    cmd('library', 'Go to Library', { group: 'Go to' }),
    cmd('cancel', 'Cancel the running job', {
      group: 'Render',
      disabledReason: 'Nothing is running',
    }),
    cmd('newest', 'Open the newest video', { group: 'Library', shortcut: ['G', 'L'] }),
  ];

  it('opens on Mod+K as a modal combobox with grouped options', () => {
    render(<Palette commands={commands()} />);
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    const dialog = screen.getByRole('dialog', { name: 'Commands' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    const input = within(dialog).getByRole('combobox');
    expect(input).toHaveFocus();
    expect(within(dialog).getByText('Go to')).toHaveClass('le-palette-group');
    // The highlight starts on the first command and the input points at it.
    const first = within(dialog).getByRole('option', { name: /Go to Render/ });
    expect(first).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', first.id);
  });

  it('lists an unavailable command with its reason, and the arrows skip it', () => {
    render(<Palette commands={commands()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open palette' }));
    const input = screen.getByRole('combobox');
    const cancel = screen.getByRole('option', { name: /Cancel the running job/ });
    expect(cancel).toHaveAttribute('aria-disabled', 'true');
    expect(cancel).toHaveTextContent('Nothing is running');

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getByRole('option', { name: /Open the newest video/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('ranks as you type, says when nothing matches, and closes on Escape', () => {
    render(<Palette commands={commands()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open palette' }));
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'lib' } });
    const options = screen.getAllByRole('option');
    expect(options[0]).toHaveTextContent('Go to Library');
    expect(options[0]).toHaveAttribute('aria-selected', 'true');
    // Ranked results carry their group as a tag rather than under headings.
    expect(screen.queryByText('Go to', { selector: '.le-palette-group' })).toBeNull();

    fireEvent.change(input, { target: { value: 'qqq' } });
    expect(screen.getByRole('status')).toHaveTextContent('No command matches “qqq”.');

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('runs a command only after closing and returning focus to the opener', () => {
    vi.useFakeTimers();
    const list = commands();
    let focusedWhenRun: Element | null = null;
    list[1].run = vi.fn(() => {
      focusedWhenRun = document.activeElement;
    });
    render(<Palette commands={list} />);
    const opener = screen.getByRole('button', { name: 'Open palette' });
    opener.focus();
    fireEvent.click(opener);
    const input = screen.getByRole('combobox');
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(list[1].run).not.toHaveBeenCalled();
    act(() => {
      vi.runAllTimers();
    });
    expect(list[1].run).toHaveBeenCalledOnce();
    expect(focusedWhenRun).toBe(opener);
  });

  it('does nothing when Enter lands on an unavailable command', () => {
    const list = [cmd('cancel', 'Cancel', { disabledReason: 'Nothing is running' })];
    render(<Palette commands={list} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open palette' }));
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(list[0].run).not.toHaveBeenCalled();
  });
});
