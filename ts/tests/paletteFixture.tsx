/**
 * Shared fixtures and DOM helpers for the command palette's rendered suites.
 *
 * A fixture module rather than a copy in each file, for the same reason
 * `primitiveSourceFixture.ts` and `surfaceFixture.ts` are: the palette's
 * assertions are split across `commandPalette.test.tsx` (the interaction core)
 * and `paletteSurfaces.test.tsx` (the sub-action strip, the five states and
 * D9's sheet), and two copies of `OverlayHost` would drift.
 *
 * `accessibleName` below is the one thing here worth reading twice: it is NOT a
 * full accname implementation. It resolves aria-labelledby, then aria-label,
 * then name-from-content with `aria-hidden` subtrees removed, which is enough
 * to tell a named element from an unnamed one — the whole of criterion 2. The
 * kit has no axe-core and this ticket is not where one is adopted.
 */

import { useState, type ReactNode } from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { vi } from 'vitest';

import {
  CommandPalette,
  ShortcutRegistry,
  ShortcutRegistryProvider,
  useCommandPaletteHotkey,
  type CommandSource,
  type PaletteEntry,
  type PaletteGroup,
  type PaletteSubAction,
  type PaletteSubject,
} from '../src/shell';


export const GROUPS: PaletteGroup[] = [
  { id: 'go', title: 'Go to' },
  { id: 'run', title: 'Run' },
  { id: 'admin', title: 'Admin' },
];

export const entry = (id: string, title: string, extra: Partial<PaletteEntry> = {}): PaletteEntry => ({
  id,
  title,
  groupId: 'go',
  run: vi.fn(),
  ...extra,
});

export const source = (
  id: string,
  entries: readonly PaletteEntry[],
  extra: Partial<CommandSource> = {},
): CommandSource => ({ id, title: id, entries, ...extra });

/** One unscoped source of three plain 'Go to' rows, none disabled. */
export const threeRows = (): CommandSource[] => [
  source('nav', [
    entry('home', 'Home'),
    entry('library', 'Library'),
    entry('render', 'Render queue'),
  ]),
];

export interface HostProps {
  sources: readonly CommandSource[];
  groups?: readonly PaletteGroup[];
  activeScopes?: readonly string[];
  subActionsFor?: (subject: PaletteSubject, entry: PaletteEntry) => readonly PaletteSubAction[];
  label?: string;
  placeholder?: string;
  registry?: ShortcutRegistry;
  onClose?: () => void;
}

/** Wraps children in a provider only when one was asked for (AC8.2 needs none). */
export function MaybeRegistry({
  registry,
  children,
}: {
  registry?: ShortcutRegistry;
  children: ReactNode;
}) {
  if (registry === undefined) return <>{children}</>;
  return <ShortcutRegistryProvider registry={registry}>{children}</ShortcutRegistryProvider>;
}

/** A page with a named opener and the palette as an overlay. */
export function OverlayHost({ registry, onClose, ...rest }: HostProps) {
  const [open, setOpen] = useState(false);
  useCommandPaletteHotkey(() => setOpen(true));
  const close = (): void => {
    setOpen(false);
    onClose?.();
  };
  return (
    <MaybeRegistry registry={registry}>
      <button type="button" onClick={() => setOpen(true)}>
        Open commands
      </button>
      <div data-testid="palette-host">
        <CommandPalette
          embedding="overlay"
          open={open}
          onClose={close}
          groups={GROUPS}
          {...rest}
        />
      </div>
    </MaybeRegistry>
  );
}

/** The same palette embedded in a page, with an ancestor that watches keydown. */
export function InlineHost({
  registry,
  onAncestorKeyDown,
  onClose: _unusedInline,
  ...rest
}: HostProps & { onAncestorKeyDown?: (event: KeyboardEvent | { key: string }) => void }) {
  return (
    <MaybeRegistry registry={registry}>
      <div onKeyDown={onAncestorKeyDown} data-testid="ancestor">
        <div data-testid="palette-host">
          <CommandPalette embedding="inline" groups={GROUPS} {...rest} />
        </div>
      </div>
    </MaybeRegistry>
  );
}

/* --- helpers ------------------------------------------------------------- */

export const host = (): HTMLElement => screen.getByTestId('palette-host');

/** Opens the overlay from its named button, the way an operator would. */
export function openFromButton(): HTMLElement {
  fireEvent.click(screen.getByRole('button', { name: 'Open commands' }));
  return screen.getByRole('combobox');
}

/**
 * The computed accessible name, to the depth jsdom can honestly give:
 * aria-labelledby, then aria-label, then name-from-content with aria-hidden
 * subtrees removed. Not a full accname implementation — it is enough to tell a
 * named element from an unnamed one, which is what criterion 2 asks.
 */
export function accessibleName(element: Element): string {
  const normalise = (text: string): string => text.replace(/\s+/g, ' ').trim();
  const labelledBy = element.getAttribute('aria-labelledby');
  if (labelledBy !== null && labelledBy.trim() !== '') {
    return normalise(
      labelledBy
        .split(/\s+/)
        .map((id) => element.ownerDocument.getElementById(id)?.textContent ?? '')
        .join(' '),
    );
  }
  const label = element.getAttribute('aria-label');
  if (label !== null) return normalise(label);
  const clone = element.cloneNode(true) as Element;
  for (const hidden of Array.from(clone.querySelectorAll('[aria-hidden="true"]'))) {
    hidden.remove();
  }
  return normalise(clone.textContent ?? '');
}

/** The rendered text of a row, aria-hidden decoration included. */
export const rowText = (element: Element): string => (element.textContent ?? '').replace(/\s+/g, ' ').trim();

export const FOCUSABLE = 'a[href], area[href], button, input, select, textarea, iframe, [tabindex]';

/** Every element inside the palette that carries an interactive role. */
export function interactiveElements(scope: HTMLElement): HTMLElement[] {
  return Array.from(
    scope.querySelectorAll<HTMLElement>(
      '[role="option"], [role="button"], button, [role="tab"], [role="menuitem"], [role="link"], a[href]',
    ),
  );
}

/** The keyboard hint row (D7): aria-hidden, so no role to query it by. */
export function hintRow(scope: HTMLElement): HTMLElement | undefined {
  return Array.from(scope.querySelectorAll<HTMLElement>('[aria-hidden="true"]')).find((element) =>
    (element.textContent ?? '').includes('↑↓'),
  );
}

export const activeOption = (input: HTMLElement): HTMLElement | null => {
  const id = input.getAttribute('aria-activedescendant');
  return id === null ? null : document.getElementById(id);
};


export { ShortcutRegistry, ShortcutRegistryProvider };
