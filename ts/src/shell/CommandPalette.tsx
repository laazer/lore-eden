/**
 * A searchable list of an app's commands, opened with Mod+K.
 *
 * New: neither loregarden nor loremaker has one (loregarden's composer menu
 * completes `/` and `@` inside an input; it is not an app-wide palette). Built
 * on this kit's dialog contract: focus moves in on open and back to the opener
 * on close (`useDialogFocusTrap`), and Escape closes (`useDialogDismiss`).
 *
 * - **A combobox, announced as one.** The input keeps focus the whole time and
 *   points at the highlighted row with `aria-activedescendant`, so arrowing
 *   reads each command without moving focus out of the search.
 * - **Unavailable commands stay listed, with the reason.** Hiding "Cancel the
 *   running job" while nothing runs makes people think the command is missing;
 *   it is shown disabled with `disabledReason`, and skipped by the arrows.
 * - **Ranked, not just filtered, but grouped in the order the host declared.**
 *   `rankEntries` puts "Library" above "Calibrate" for "lib"; `groupRanked`
 *   keeps the group holding the most common action first whatever scored best.
 * - **Two embeddings, and no default.** `embedding` is a required discriminant:
 *   an inline search box must not inherit the overlay's focus trap and
 *   `aria-modal` by omission, which is the whole point of taking it as a
 *   parameter.
 * - **The command runs after the palette has closed** and handed focus back, so
 *   a command that moves focus (to a form field, say) is not undone by the
 *   palette restoring focus to its opener.
 * - **A row's keys come from the registry, not the row.** `PaletteEntry` has no
 *   `shortcut` field; the hint is `useShortcutKeys(entry.id)`, so a rebind needs
 *   no second edit. See `./shortcuts`.
 *
 * The sub-action strip is the `<li role="presentation">` immediately after the
 * active row rather than content inside it: the listbox content model gives an
 * option name-from-content only, so a focusable `<button>` inside one is invalid
 * — and it is the likeliest way a palette reports both "every control is named"
 * and "the keyboard drives it" while one of them is false.
 *
 * `dialog.css` is imported here, not only in `shell.css`: the panel's scrim and
 * elevation are the shared `<Dialog>` shell's, declared in another area's sheet,
 * and a consumer importing `@lore-eden/ui/shell` alone would otherwise get an
 * unstyled palette. `shell.css` carries this palette's layout and nothing else.
 */

import React, { useCallback, useId, useMemo, useState } from 'react';

import { Kbd, Skeleton } from '../controls/display';
import { useDialogDismiss } from '../hooks/useDialogDismiss';
import { useDialogFocusTrap } from '../hooks/useDialogFocusTrap';
import { useEventListener } from '../hooks/useEventListener';
import {
  collectEntries,
  groupRanked,
  rankEntries,
  shortenPath,
  sourcesInScope,
  type CommandSource,
  type PaletteEntry,
  type PaletteGroup,
  type PaletteRenderGroup,
  type PaletteRunContext,
  type PaletteSubAction,
  type PaletteSubject,
} from './paletteCatalog';
import { useShortcutKeys } from './shortcuts';
import '../controls/dialog.css';
import './shell.css';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

/** True for Cmd+K on a Mac and Ctrl+K elsewhere, with no other modifier. */
export function isPaletteHotkey(event: Pick<
  KeyboardEvent,
  'key' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'
>): boolean {
  return (
    event.key.toLowerCase() === 'k' &&
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey
  );
}

/** Calls `onHotkey` on Mod+K anywhere in the page. */
export function useCommandPaletteHotkey(onHotkey: () => void): void {
  useEventListener<KeyboardEvent>('keydown', (event) => {
    if (!isPaletteHotkey(event)) return;
    // The browser's own Cmd+K (focus the search bar, in some) loses to the app.
    event.preventDefault();
    onHotkey();
  });
}

export interface CommandPaletteCommonProps {
  /** The registered providers of entries, merged and namespaced by source. */
  sources: readonly CommandSource[];
  /** Group headings, in the order they render at every query. */
  groups: readonly PaletteGroup[];
  /** Which scopes are in play; a scoped source contributes nothing without one. */
  activeScopes?: readonly string[];
  /** The actions offered on the active row, derived from its subject. */
  subActionsFor?: (subject: PaletteSubject, entry: PaletteEntry) => readonly PaletteSubAction[];
  /** Names the palette. */
  label?: string;
  placeholder?: string;
}

/**
 * The two embeddings, as a discriminated union.
 *
 * A union rather than an optional prop with a default: the compiler, not a
 * runtime check, is what refuses an inline palette given an `onClose` — and
 * refuses a call site that names no embedding at all.
 */
export type CommandPaletteProps =
  | (CommandPaletteCommonProps & { embedding: 'overlay'; open: boolean; onClose: () => void })
  | (CommandPaletteCommonProps & { embedding: 'inline' });

export function CommandPalette(props: CommandPaletteProps) {
  const overlay = props.embedding === 'overlay';
  const open = props.embedding === 'overlay' ? props.open : true;
  const onClose = props.embedding === 'overlay' ? props.onClose : null;
  // Called in both arms, with null inline: a no-op left registered would
  // swallow the dismissal of a dialog underneath the page's own search box.
  useDialogDismiss(overlay && open ? onClose : null);
  if (!open) return null;
  const { sources, groups, activeScopes, subActionsFor, label, placeholder } = props;
  return (
    <PaletteBody
      overlay={overlay}
      onClose={onClose}
      sources={sources}
      groups={groups}
      activeScopes={activeScopes}
      subActionsFor={subActionsFor}
      label={label ?? 'Commands'}
      placeholder={placeholder ?? 'Type a command'}
    />
  );
}

interface PaletteBodyProps extends Omit<CommandPaletteCommonProps, 'label' | 'placeholder'> {
  overlay: boolean;
  onClose: (() => void) | null;
  label: string;
  placeholder: string;
}

/** One rendered line of the list, in DOM order. */
type PaletteRow =
  | { kind: 'heading'; key: string; title: string }
  | { kind: 'entry'; key: string; entry: PaletteEntry }
  | { kind: 'more'; key: string; groupId: string; groupTitle: string; hidden: number; reveal: string }
  | { kind: 'loading'; key: string; sourceTitle: string }
  | { kind: 'failed'; key: string; sourceTitle: string; onRetry?: () => void };

/** The arrows land on entry rows that can run, and on the "show more" row. */
const isSelectable = (row: PaletteRow): boolean =>
  (row.kind === 'entry' && row.entry.disabledReason === undefined) || row.kind === 'more';

/** The key the highlight is remembered by, which is not a list index. */
const keyOf = (row: PaletteRow): string => row.key;

/** The human name the loading and failure copy uses. */
const sourceName = (source: CommandSource): string =>
  source.title === '' ? source.id : source.title;

/**
 * The flat list of lines, from the grouped rows and the sources that are still
 * loading or have failed.
 *
 * A pending or failed source renders its own name and keeps its place in the
 * list, because a source that silently contributed nothing would read as *that
 * command does not exist*, which is the mistake the disabled-with-reason row
 * already refuses.
 */
function buildRows(
  trimmed: readonly PaletteRenderGroup[],
  full: readonly PaletteRenderGroup[],
  live: readonly CommandSource[],
): PaletteRow[] {
  const rows: PaletteRow[] = [];
  trimmed.forEach((group, index) => {
    rows.push({ kind: 'heading', key: `heading:${group.group.id}`, title: group.group.title });
    for (const entry of group.rows) rows.push({ kind: 'entry', key: entry.id, entry });
    if (group.hiddenCount === 0) return;
    rows.push({
      kind: 'more',
      key: `more:${group.group.id}`,
      groupId: group.group.id,
      groupTitle: group.group.title,
      hidden: group.hiddenCount,
      // The row the highlight moves to when this group expands: the first one
      // that was hidden, so Enter reveals rows and leaves the operator looking
      // at the first of them rather than back at the top of the group.
      reveal: full[index]?.rows[group.rows.length]?.id ?? '',
    });
  });
  for (const source of live) {
    const sourceTitle = sourceName(source);
    // Failure wins over pending: a host that sets `error` on a retry without
    // clearing `pending` would otherwise render three skeletons under a notice
    // saying the load failed, and both states would read as satisfied.
    if (source.error !== undefined) {
      rows.push({ kind: 'failed', key: `failed:${source.id}`, sourceTitle, onRetry: source.onRetry });
    } else if (source.pending === true) {
      rows.push({ kind: 'loading', key: `loading:${source.id}`, sourceTitle });
    }
  }
  return rows;
}

/** A row's keys, read from the registry so a rebind reaches the rendered row. */
function RowKeys({ commandId }: { commandId: string }) {
  const keys = useShortcutKeys(commandId);
  if (keys === undefined || keys.length === 0) return null;
  return (
    <span className="le-palette-keys" aria-hidden="true">
      {keys.map((key, index) => (
        // The index, because a chord can repeat a token: keying by the token
        // itself drops the second G of "G G" and renders a one-key hint.
        <Kbd key={index}>{key}</Kbd>
      ))}
    </span>
  );
}

/** Mounted only while open, so the query and highlight start fresh each time. */
function PaletteBody({
  overlay,
  onClose,
  sources,
  groups,
  activeScopes,
  subActionsFor,
  label,
  placeholder,
}: PaletteBodyProps) {
  const [query, setQuery] = useState('');
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<readonly string[]>([]);
  const listId = useId();
  const openTarget: PaletteRunContext['openTarget'] = overlay ? 'overlay' : 'in-place';

  const groupTitleOf = useCallback(
    (groupId: string): string | undefined => groups.find((group) => group.id === groupId)?.title,
    [groups],
  );

  const live = useMemo(() => sourcesInScope(sources, activeScopes), [sources, activeScopes]);
  const ranked = useMemo(
    () => rankEntries(query, collectEntries(sources, activeScopes), groupTitleOf),
    [query, sources, activeScopes, groupTitleOf],
  );

  // Trimming is the empty-query state only. A whitespace-only query is an empty
  // query here — the alternative hides matches a real query would show.
  const trimming = query.trim() === '';
  const rows = useMemo(() => {
    const full = groupRanked(ranked, groups);
    const trimmed = trimming
      ? groupRanked(ranked, groups, { trim: true }).map((group, index) =>
          expanded.includes(group.group.id) ? full[index] : group,
        )
      : full;
    return buildRows(trimmed, full, live);
  }, [ranked, groups, trimming, expanded, live]);

  const selectable = useMemo(
    () => rows.flatMap((row, index) => (isSelectable(row) ? [index] : [])),
    [rows],
  );
  // Resolved from the key rather than kept as an index: the list is recomputed
  // on every keystroke, and an index into the previous one points at a row the
  // query just removed.
  const activeAt = (() => {
    const found = selectable.find((index) => keyOf(rows[index]) === activeKey);
    return found ?? selectable[0] ?? -1;
  })();
  const activeRow = activeAt === -1 ? undefined : rows[activeAt];
  const optionId = (index: number): string => `${listId}-row-${index}`;

  const activeEntry = activeRow?.kind === 'entry' ? activeRow.entry : undefined;
  const subject = activeEntry?.subject;
  // Resolved for the active row alone: a host's resolver may do real work, and
  // resolving all fifty-nine rows up front would charge every keystroke for it.
  const subActions =
    subject === undefined || subActionsFor === undefined || activeEntry === undefined
      ? []
      : subActionsFor(subject, activeEntry);

  const run = (entry: PaletteEntry): void => {
    if (entry.disabledReason !== undefined) return;
    onClose?.();
    // After the close commits and focus has gone back to the opener. Not
    // "simplified" to run-then-close: a command that moves focus would be undone
    // by the palette restoring focus to its opener afterwards.
    window.setTimeout(() => entry.run({ openTarget }), 0);
  };

  const expand = (groupId: string, reveal: string): void => {
    setExpanded((before) => [...before, groupId]);
    setActiveKey(reveal);
  };

  const activate = (row: PaletteRow): void => {
    if (row.kind === 'entry') run(row.entry);
    else if (row.kind === 'more') expand(row.groupId, row.reveal);
  };

  const move = (step: 1 | -1): void => {
    if (selectable.length === 0) return;
    const at = selectable.indexOf(activeAt);
    const next = at === -1 ? 0 : (at + step + selectable.length) % selectable.length;
    setActiveKey(keyOf(rows[selectable[next]]));
  };

  const changeQuery = (next: string): void => {
    setQuery(next);
    // The highlight returns to the best match: keeping it would leave it on
    // whichever row the old list had at that position.
    setActiveKey(null);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      move(event.key === 'ArrowDown' ? 1 : -1);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (activeRow !== undefined) activate(activeRow);
    } else if (!overlay && event.key === 'Escape' && query !== '') {
      // Inline, the first Escape clears the query and the palette stays put.
      // With nothing to clear it does nothing and does not stop propagating, so
      // it cannot eat the host page's own dismissal. The overlay's Escape is
      // `useDialogDismiss`'s, which is why there is no branch for it here.
      event.preventDefault();
      event.stopPropagation();
      changeQuery('');
    }
  };

  const anyLoaded = live.some((source) => source.pending !== true && source.error === undefined);
  // Suppressed while every source is pending or failed: the palette must not
  // report "no command matches" for commands it could not look at.
  const showEmpty = rows.length === 0 && anyLoaded;

  const body = (
    <>
      <input
        className="le-input le-palette-input"
        role="combobox"
        aria-expanded="true"
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={activeAt === -1 ? undefined : optionId(activeAt)}
        aria-label={label}
        placeholder={placeholder}
        value={query}
        autoFocus
        onChange={(event) => changeQuery(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {rows.length === 0 ? null : (
        <ul id={listId} className="le-palette-list" role="listbox" aria-label={label}>
          {rows.map((row, index) => (
            <React.Fragment key={row.key}>
              <PaletteLine
                row={row}
                id={optionId(index)}
                active={index === activeAt}
                onPick={() => activate(row)}
                onHover={() => setActiveKey(keyOf(row))}
              />
              {index === activeAt && subActions.length > 0 && activeEntry !== undefined ? (
                <SubActionStrip
                  title={activeEntry.title}
                  actions={subActions}
                  openTarget={openTarget}
                />
              ) : null}
            </React.Fragment>
          ))}
        </ul>
      )}
      {showEmpty ? (
        <p className="le-palette-empty" role="status">
          {`No command matches “${query.trim()}”. Clear the query to see every command.`}
        </p>
      ) : null}
      <p className="le-palette-hint" aria-hidden="true">
        {overlay ? '↑↓ move · ↵ run · esc close' : '↑↓ move · ↵ open · esc clear'}
      </p>
    </>
  );

  if (!overlay) {
    return <div className="le-palette le-palette-inline">{body}</div>;
  }
  return (
    <PaletteOverlay label={label} onClose={onClose}>
      {body}
    </PaletteOverlay>
  );
}

interface PaletteOverlayProps {
  label: string;
  onClose: (() => void) | null;
  children: React.ReactNode;
}

/**
 * The overlay's own chrome: the scrim, the modal panel, and the focus trap.
 *
 * A component rather than a branch inside `PaletteBody`, because
 * `useDialogFocusTrap` reads `document.activeElement` during render to remember
 * the opener. Called from the shared body it would reach for a DOM the INLINE
 * embedding may not have — a page-embedded search box is exactly the thing a
 * host server-renders, and it would crash there while every jsdom test passed.
 */
function PaletteOverlay({ label, onClose, children }: PaletteOverlayProps) {
  const dialogRef = useDialogFocusTrap<HTMLDivElement>();
  return (
    <>
      <div className="le-dialog-backdrop" onClick={() => onClose?.()} role="presentation" />
      <div
        ref={dialogRef}
        className="le-dialog le-palette"
        role="dialog"
        aria-modal="true"
        aria-label={label}
      >
        {children}
      </div>
    </>
  );
}

interface PaletteLineProps {
  row: PaletteRow;
  id: string;
  active: boolean;
  onPick: () => void;
  onHover: () => void;
}

/** One line of the list: a heading, a row, the trim affordance, or a notice. */
function PaletteLine({ row, id, active, onPick, onHover }: PaletteLineProps) {
  if (row.kind === 'heading') {
    return (
      <li className="le-palette-group" role="presentation">
        {row.title}
      </li>
    );
  }
  if (row.kind === 'loading') {
    return (
      <>
        <li className="le-palette-group" role="presentation">
          {row.sourceTitle}
        </li>
        <li className="le-palette-skeletons" role="presentation">
          <Skeleton height="2rem" />
          <Skeleton height="2rem" />
          <Skeleton height="2rem" />
        </li>
      </>
    );
  }
  if (row.kind === 'failed') {
    return (
      <li className="le-palette-notice" role="presentation">
        <span>{`Couldn’t load ${row.sourceTitle}.`}</span>
        {/* No dismiss control, deliberately: hiding the notice leaves a palette
            that looks complete and is not. */}
        {row.onRetry === undefined ? null : (
          <button
            type="button"
            className="le-btn le-palette-retry"
            aria-label={`Retry loading ${row.sourceTitle}`}
            onClick={row.onRetry}
          >
            Retry
          </button>
        )}
      </li>
    );
  }
  if (row.kind === 'more') {
    return (
      <li
        id={id}
        role="option"
        aria-selected={active}
        aria-expanded="false"
        aria-label={`Show ${row.hidden} more in ${row.groupTitle}`}
        className={classes('le-palette-option', 'le-palette-more', active && 'is-active')}
        onMouseDown={(event) => {
          event.preventDefault();
          onPick();
        }}
        onMouseEnter={onHover}
      >
        {`Show ${row.hidden} more`}
      </li>
    );
  }

  const { entry } = row;
  const disabled = entry.disabledReason !== undefined;
  // The reason replaces the description and never the path: a disabled row is
  // still a row someone has to tell from its same-named sibling.
  const second = [shortenPath(entry.path), entry.disabledReason ?? entry.description ?? '']
    .filter((part) => part !== '')
    .join(' · ');
  return (
    <li
      id={id}
      role="option"
      aria-selected={active}
      aria-disabled={disabled || undefined}
      className={classes(
        'le-palette-option',
        active && 'is-active',
        disabled && 'is-disabled',
      )}
      // Mouse down, not click: keep focus in the input.
      onMouseDown={(event) => {
        event.preventDefault();
        onPick();
      }}
      onMouseEnter={() => {
        if (!disabled) onHover();
      }}
    >
      <span className="le-palette-text">
        <span className="le-palette-label">{entry.title}</span>
        {second === '' ? null : <span className="le-palette-path">{second}</span>}
      </span>
      <RowKeys commandId={entry.id} />
    </li>
  );
}

interface SubActionStripProps {
  title: string;
  actions: readonly PaletteSubAction[];
  openTarget: PaletteRunContext['openTarget'];
}

/**
 * The active row's actions, as the presentation row immediately after it.
 *
 * One level out of the option, not inside it: an option owns name-from-content
 * only, so a focusable button inside one is invalid. Out of the arrow sequence
 * too — Tab reaches the strip, the arrows stay on the rows.
 */
function SubActionStrip({ title, actions, openTarget }: SubActionStripProps) {
  return (
    <li className="le-palette-actions" role="presentation">
      <div role="toolbar" aria-label={`Actions for ${title}`} className="le-palette-toolbar">
        {actions.map((action) => (
          <button
            key={action.id}
            type="button"
            className="le-btn le-palette-action"
            onClick={() => action.run({ openTarget })}
          >
            {action.label}
          </button>
        ))}
      </div>
    </li>
  );
}
