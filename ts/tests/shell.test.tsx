/**
 * The navigation rail and status bar.
 *
 * The command palette's suites used to live here too. They moved out with
 * lor-what-new-65, which replaced `PaletteCommand`/`commands` with the
 * `paletteCatalog.ts` model: the pure functions are now in
 * `paletteCatalog.test.ts`, the rendered palette in `commandPalette.test.tsx`,
 * and the registry in `shortcutRegistry.test.tsx`. Nothing was dropped — the
 * five component cases and the three pure-function cases are all in those
 * files, against the new API.
 */

import { useState } from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import {
  NavRail,
  StatusBar,
  StatusBarItem,
  nextRailIndex,
  type NavRailItem,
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
