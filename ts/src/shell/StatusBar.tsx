/**
 * A strip of always-visible vitals along the bottom of an app.
 *
 * New: neither loregarden nor loremaker has one. It is for state worth a
 * glance from every view (a job's progress, a GPU's temperature) so that state
 * does not need a panel of its own on each page.
 *
 * - **Not a live region.** Vitals that refresh every few seconds would
 *   interrupt a screen reader constantly. The bar is a labelled landmark the
 *   user visits; anything urgent belongs in a toast or an alert instead.
 * - **Tone is in words too.** An item's tone colours its dot, and `toneLabel`
 *   says it ("hot") for anyone who cannot separate the colours.
 * - **An item that does something is a button**, one that only reports is
 *   text, so Tab stops only where Enter does something.
 */

import React from 'react';

import { StatusDot, type Tone } from '../controls/display';
import './shell.css';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface StatusBarProps {
  /** Names the landmark, e.g. "Box status". */
  label: string;
  children: React.ReactNode;
  className?: string;
}

export function StatusBar({ label, children, className }: StatusBarProps) {
  return (
    <footer className={classes('le-statusbar', className)} aria-label={label}>
      <ul className="le-statusbar-list">{children}</ul>
    </footer>
  );
}

export interface StatusBarItemProps {
  /** What the value is, e.g. "VRAM". */
  label: string;
  /** The reading, e.g. "11.2 / 12 GB". */
  children: React.ReactNode;
  tone?: Tone;
  /** The tone in words, e.g. "hot". Shown beside the value when set. */
  toneLabel?: string;
  /** Makes the item a button, e.g. to open the view with the detail. */
  onClick?: () => void;
  /** Pushes this and every later item to the far end. */
  end?: boolean;
  className?: string;
}

export function StatusBarItem({
  label,
  children,
  tone,
  toneLabel,
  onClick,
  end = false,
  className,
}: StatusBarItemProps) {
  const body = (
    <>
      {tone === undefined ? null : <StatusDot tone={tone} />}
      <span className="le-statusbar-label">{label}</span>
      <span className="le-statusbar-value">{children}</span>
      {toneLabel === undefined ? null : (
        <span className={classes('le-statusbar-tone', tone && `is-${tone}`)}>{toneLabel}</span>
      )}
    </>
  );
  return (
    <li className={classes('le-statusbar-item', end && 'is-end', className)}>
      {onClick === undefined ? (
        <span className="le-statusbar-cell">{body}</span>
      ) : (
        <button type="button" className="le-statusbar-cell is-action" onClick={onClick}>
          {body}
        </button>
      )}
    </li>
  );
}
