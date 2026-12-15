/**
 * A vertical rail of an app's top-level views, collapsible to icons.
 *
 * New: neither loregarden nor loremaker has one. Collapsed, each item shows its
 * icon over a short caption; expanded, the full label beside it. Both states
 * keep a visible word under or beside every icon, because an icon-only rail
 * makes people hover to learn what each glyph means.
 *
 * - **Where you are is said, not only drawn.** The selected item carries
 *   `aria-current="page"`; the accent bar beside it is decoration.
 * - **Arrow keys move along the rail.** The rail is one Tab stop (roving
 *   tabindex); Up/Down/Home/End move focus and Enter or Space selects, so a
 *   keyboard user does not tab through every view to reach the page.
 * - **A badge has words.** `badgeLabel` is what a screen reader hears for the
 *   badge ("1 running"), since a bare "1" beside "Render" says nothing.
 * - **Collapsed, the full label is still the accessible name.** The name is
 *   set once on the button ("Render, 1 running"), so neither the short
 *   caption nor the badge digits are read in its place.
 */

import React, { useRef, useState } from 'react';

import './shell.css';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface NavRailItem<T extends string = string> {
  id: T;
  label: string;
  /** Caption under the icon while collapsed. Defaults to `label`. */
  shortLabel?: string;
  /** Decorative; the label names the item. */
  icon: React.ReactNode;
  /** A count or dot shown on the item, e.g. jobs running. */
  badge?: React.ReactNode;
  /** What the badge means, in words. Required for a badge to be announced. */
  badgeLabel?: string;
}

export interface NavRailProps<T extends string = string> {
  items: readonly NavRailItem<T>[];
  selectedId: T;
  onSelect: (id: T) => void;
  expanded: boolean;
  onToggleExpanded: () => void;
  /** Names the landmark, e.g. "Studio". */
  label: string;
  /** Pinned to the bottom of the rail: a version, a theme switch. */
  footer?: React.ReactNode;
  className?: string;
}

/**
 * The index focus should move to for `key`, or null when the key is not a rail
 * key. Exported for testing: wrapping at the ends is the part that is easy to
 * get wrong.
 */
export function nextRailIndex(key: string, current: number, count: number): number | null {
  if (count === 0) return null;
  switch (key) {
    case 'ArrowDown':
      return (current + 1) % count;
    case 'ArrowUp':
      return (current - 1 + count) % count;
    case 'Home':
      return 0;
    case 'End':
      return count - 1;
    default:
      return null;
  }
}

export function NavRail<T extends string = string>({
  items,
  selectedId,
  onSelect,
  expanded,
  onToggleExpanded,
  label,
  footer,
  className,
}: NavRailProps<T>) {
  const selectedIndex = Math.max(
    0,
    items.findIndex((item) => item.id === selectedId),
  );
  // Which item holds the rail's single tab stop. It follows the selection until
  // the arrows move it, so Tab into the rail lands on the current view.
  const [focusIndex, setFocusIndex] = useState<number | null>(null);
  const tabIndexAt = focusIndex ?? selectedIndex;
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  // Focus leaving the rail hands the tab stop back to the selection; moving
  // between items (which blurs one and focuses the next) does not.
  const onBlur = (event: React.FocusEvent<HTMLUListElement>): void => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocusIndex(null);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLUListElement>): void => {
    const next = nextRailIndex(event.key, tabIndexAt, items.length);
    if (next === null) return;
    event.preventDefault();
    setFocusIndex(next);
    buttons.current[next]?.focus();
  };

  return (
    <nav
      className={classes('le-rail', expanded && 'is-expanded', className)}
      aria-label={label}
    >
      <ul className="le-rail-list" onKeyDown={onKeyDown} onBlur={onBlur}>
        {items.map((item, index) => {
          const selected = item.id === selectedId;
          const name =
            item.badge === undefined || item.badgeLabel === undefined
              ? item.label
              : `${item.label}, ${item.badgeLabel}`;
          return (
            <li key={item.id}>
              <button
                ref={(node) => {
                  buttons.current[index] = node;
                }}
                type="button"
                className={classes('le-rail-item', selected && 'is-selected')}
                aria-label={name}
                aria-current={selected ? 'page' : undefined}
                tabIndex={index === tabIndexAt ? 0 : -1}
                title={expanded ? undefined : item.label}
                onClick={() => {
                  setFocusIndex(null);
                  onSelect(item.id);
                }}
              >
                <span className="le-rail-icon" aria-hidden="true">
                  {item.icon}
                  {item.badge === undefined ? null : (
                    <span className="le-rail-badge">{item.badge}</span>
                  )}
                </span>
                {expanded ? (
                  <span className="le-rail-label">{item.label}</span>
                ) : (
                  <span className="le-rail-caption" aria-hidden="true">
                    {item.shortLabel ?? item.label}
                  </span>
                )}
              </button>
            </li>
          );
        })}
      </ul>
      <div className="le-rail-footer">
        <button
          type="button"
          className="le-rail-toggle"
          aria-expanded={expanded}
          aria-label={expanded ? 'Collapse navigation' : 'Expand navigation'}
          title={expanded ? 'Collapse navigation' : 'Expand navigation'}
          onClick={onToggleExpanded}
        >
          <span aria-hidden="true">{expanded ? '‹' : '›'}</span>
        </button>
        {footer}
      </div>
    </nav>
  );
}
