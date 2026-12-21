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
 * - **Ranked, not just filtered.** A label that starts with the query beats one
 *   that merely contains it, which beats a keyword match, which beats letters
 *   in order (`rankCommands`), so "lib" puts "Library" above "Calibrate".
 * - **The command runs after the palette has closed** and handed focus back, so
 *   a command that moves focus (to a form field, say) is not undone by the
 *   palette restoring focus to its opener.
 */

import React, { useEffect, useId, useMemo, useState } from 'react';

import { Kbd } from '../controls/display';
import { useDialogDismiss } from '../hooks/useDialogDismiss';
import { useDialogFocusTrap } from '../hooks/useDialogFocusTrap';
import { useEventListener } from '../hooks/useEventListener';
import './shell.css';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface PaletteCommand {
  id: string;
  label: string;
  /** Heading the command is listed under, e.g. "Go to". */
  group?: string;
  /** A second line, e.g. what the command will act on. */
  detail?: string;
  /** Other words that should find it, e.g. ["stop", "abort"] for Cancel. */
  keywords?: readonly string[];
  /** Keys shown beside it, e.g. ["G", "L"]. Display only. */
  shortcut?: readonly string[];
  /** Set when the command cannot run now; says why. */
  disabledReason?: string;
  run: () => void;
}

/** How well `command` matches `query`: lower is better, null is no match. */
export function commandScore(query: string, command: PaletteCommand): number | null {
  const q = query.trim().toLowerCase();
  if (q === '') return 0;
  const label = command.label.toLowerCase();
  if (label.startsWith(q)) return 0;
  if (label.split(/[\s/·-]+/).some((word) => word.startsWith(q))) return 1;
  if (label.includes(q)) return 2;
  const extra = [command.group, command.detail, ...(command.keywords ?? [])]
    .filter((text): text is string => text !== undefined)
    .map((text) => text.toLowerCase());
  if (extra.some((text) => text.includes(q))) return 3;
  // Letters in order ("nwr" finds "New render"), the loosest match.
  let at = 0;
  for (const char of label) {
    if (char === q[at]) at += 1;
    if (at === q.length) return 4;
  }
  return null;
}

/**
 * The commands matching `query`, best first; ties keep their given order, so an
 * empty query lists everything exactly as the host arranged it.
 */
export function rankCommands(
  query: string,
  commands: readonly PaletteCommand[],
): PaletteCommand[] {
  return commands
    .map((command, index) => ({ command, index, score: commandScore(query, command) }))
    .filter((entry): entry is { command: PaletteCommand; index: number; score: number } =>
      entry.score !== null,
    )
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map((entry) => entry.command);
}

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

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  commands: readonly PaletteCommand[];
  /** Names the dialog. */
  label?: string;
  placeholder?: string;
}

export function CommandPalette({
  open,
  onClose,
  commands,
  label = 'Commands',
  placeholder = 'Type a command',
}: CommandPaletteProps) {
  useDialogDismiss(open ? onClose : null);
  if (!open) return null;
  return (
    <PaletteBody onClose={onClose} commands={commands} label={label} placeholder={placeholder} />
  );
}

/** Mounted only while open, so the query and highlight start fresh each time. */
function PaletteBody({
  onClose,
  commands,
  label,
  placeholder,
}: Required<Omit<CommandPaletteProps, 'open'>>) {
  const [query, setQuery] = useState('');
  const ranked = useMemo(() => rankCommands(query, commands), [query, commands]);
  const enabled = useMemo(
    () => ranked.flatMap((command, index) => (command.disabledReason === undefined ? [index] : [])),
    [ranked],
  );
  const [active, setActive] = useState(0);
  const dialogRef = useDialogFocusTrap<HTMLDivElement>();
  const listId = useId();
  const optionId = (index: number): string => `${listId}-${index}`;

  // A new query starts the highlight on the best enabled match.
  useEffect(() => {
    setActive(enabled[0] ?? -1);
  }, [enabled]);

  const run = (command: PaletteCommand): void => {
    if (command.disabledReason !== undefined) return;
    onClose();
    // After the close commits and focus has gone back to the opener.
    window.setTimeout(command.run, 0);
  };

  const move = (step: 1 | -1): void => {
    if (enabled.length === 0) return;
    const at = enabled.indexOf(active);
    const next = at === -1 ? 0 : (at + step + enabled.length) % enabled.length;
    setActive(enabled[next]);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      move(event.key === 'ArrowDown' ? 1 : -1);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const command = ranked[active];
      if (command !== undefined) run(command);
    }
  };

  // Group headings only for the unfiltered list: once ranked, the best match
  // leads wherever its group is, and headings would scatter it.
  const grouped = query.trim() === '';

  return (
    <>
      <div className="le-dialog-backdrop" onClick={onClose} role="presentation" />
      <div
        ref={dialogRef}
        className="le-dialog le-palette"
        role="dialog"
        aria-modal="true"
        aria-label={label}
      >
        <input
          className="le-input le-palette-input"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? optionId(active) : undefined}
          aria-label={label}
          placeholder={placeholder}
          value={query}
          autoFocus
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <ul id={listId} className="le-palette-list" role="listbox" aria-label={label}>
          {ranked.map((command, index) => {
            const heading =
              grouped && command.group !== undefined && command.group !== ranked[index - 1]?.group
                ? command.group
                : null;
            const disabled = command.disabledReason !== undefined;
            return (
              <React.Fragment key={command.id}>
                {heading === null ? null : (
                  <li className="le-palette-group" role="presentation">
                    {heading}
                  </li>
                )}
                <li
                  id={optionId(index)}
                  role="option"
                  aria-selected={index === active}
                  aria-disabled={disabled || undefined}
                  className={classes(
                    'le-palette-option',
                    index === active && 'is-active',
                    disabled && 'is-disabled',
                  )}
                  // Mouse down, not click: keep focus in the input.
                  onMouseDown={(event) => {
                    event.preventDefault();
                    run(command);
                  }}
                  onMouseEnter={() => {
                    if (!disabled) setActive(index);
                  }}
                >
                  <span className="le-palette-text">
                    <span className="le-palette-label">{command.label}</span>
                    {disabled ? (
                      <span className="le-palette-detail">{command.disabledReason}</span>
                    ) : command.detail === undefined ? null : (
                      <span className="le-palette-detail">{command.detail}</span>
                    )}
                  </span>
                  {grouped || command.group === undefined ? null : (
                    <span className="le-palette-tag">{command.group}</span>
                  )}
                  {command.shortcut === undefined ? null : (
                    <span className="le-palette-keys" aria-hidden="true">
                      {command.shortcut.map((key) => (
                        <Kbd key={key}>{key}</Kbd>
                      ))}
                    </span>
                  )}
                </li>
              </React.Fragment>
            );
          })}
        </ul>
        {ranked.length === 0 ? (
          <p className="le-palette-empty" role="status">
            No command matches “{query.trim()}”.
          </p>
        ) : null}
      </div>
    </>
  );
}
