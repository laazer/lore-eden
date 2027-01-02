/**
 * The corner where toasts appear. Mount it once; push from anywhere.
 *
 * ```tsx
 * <ToastHost bottomChrome={88} />
 * ```
 *
 * The queue lives in `toastStore.ts`, outside React, so the host is a reader:
 * it renders what is there and never edits it. Mounting a second one is safe —
 * exactly one renders the queue at a time, and rendering is handed to the
 * survivor when that one unmounts — because a panel that reports its own
 * failures has to work beside an application's own root host.
 *
 * ## The cap and the dedupe are an accessibility mechanism, not tidiness
 *
 * The WAI-ARIA Alert Pattern names frequent alert interruption as a usability
 * problem in its own right: four `role="alert"` regions arriving in a second
 * interrupt a screen-reader user four times, and a repeated failure that minted
 * a new toast each time would interrupt them until it stopped. `MAX_TOASTS`
 * and the store's dedupe are what bound that, and they are the reason the host
 * needs no politeness of its own.
 *
 * ## The host is not a live region
 *
 * No `aria-live` and no `role` on the root. `role="status"` already carries an
 * implicit `aria-live="polite"` and `aria-atomic="true"`, and `role="alert"`
 * an implicit `assertive`; wrapping them in a region nests live regions, and
 * an implementation that resolves politeness outward *downgrades* a critical
 * toast. The region is the toast, which is where the role already is.
 *
 * Nor does the host ever move focus when a toast arrives — the Alert Pattern's
 * own constraint, and the reason a toast cannot take the keyboard out of a
 * half-typed form. It only moves focus when the operator dismissed something
 * from the keyboard and the control they were standing on is about to vanish.
 *
 * ## The phone break is JavaScript
 *
 * A width media query in a published kit answers a question about the browser
 * window when the thing that changed is the container, and it is a gate
 * failure here besides. The break is `useScreenSize()`, which already owns the
 * kit's one width vocabulary.
 */

import React, { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { SCREEN_SIZES } from '../flex/breakpoints';
import { LAYERS } from '../flex/layers';
import { useScreenSize } from '../flex/useScreenSize';
import { useHeightRatchet } from '../hooks/useHeightRatchet';
import { classifyFailure, durationFor } from './classifyFailure';
import type { RetryAfterHint, ToastAction } from './classifyFailure';
import { Toast } from './feedback';
import { pendingLabelFor } from './toastErrorKinds';
import { dismissToast, getSnapshot, pushToast, useToasts } from './toastStore';
import type { ToastEntry } from './toastStore';

import './toast.css';

export interface ToastHostProps {
  /**
   * How tall the consumer's own bottom chrome is, in pixels.
   *
   * Set inline as `--le-toast-bottom-chrome` rather than added to the token
   * table: only the application knows how tall its own tab bar is, and a token
   * would be one number pretending to answer for all of them. Zero is a
   * value — a consumer with no bottom chrome says so — and is not the absence
   * of one.
   */
  bottomChrome?: number;
  className?: string;
}

// --- one host renders, however many are mounted ----------------------------

/**
 * Every mounted host, oldest first. The first one renders.
 *
 * A counter would be the obvious shape and is wrong: `StrictMode` mounts,
 * unmounts and remounts every effect, so a count sees two hosts where there is
 * one and renders none — in development only, which is where it is least
 * likely to be noticed. A list keyed by identity survives that, and releases
 * what it takes, so an application whose last host unmounts on a route change
 * gets toasts back when the next one mounts.
 */
const hosts: object[] = [];
const hostListeners = new Set<() => void>();

function notifyHosts(): void {
  for (const listener of [...hostListeners]) {
    if (hostListeners.has(listener)) listener();
  }
}

function registerHost(token: object, onChange: () => void): () => void {
  hostListeners.add(onChange);
  hosts.push(token);
  notifyHosts();
  return () => {
    hostListeners.delete(onChange);
    const at = hosts.indexOf(token);
    if (at >= 0) hosts.splice(at, 1);
    notifyHosts();
  };
}

const isLeadingHost = (token: object): boolean => hosts[0] === token;

// --- copy -------------------------------------------------------------------

/** Above this many seconds the hint reads in whole minutes. */
const HINT_MINUTES_ABOVE_SECONDS = 90;
const SECONDS_PER_MINUTE = 60;

/**
 * The retry hint as a static sentence, or nothing at all.
 *
 * Nothing rather than "try again later" filler: the field is absent precisely
 * when the source did not say, and inventing a reassurance there is the defect
 * the field's shape exists to prevent. Static rather than a countdown, too — a
 * ticking number is ambient motion in a sticky corner-anchored alert, and a
 * countdown implies a toast that leaves when it reaches zero, which this one
 * does not. The http-date form carries no seconds and renders no sentence
 * rather than a number derived from a clock.
 */
function retryHintCopy(hint: RetryAfterHint | undefined): string | undefined {
  if (hint === undefined || !('seconds' in hint)) return undefined;
  const seconds = hint.seconds;
  if (!Number.isFinite(seconds) || seconds < 0) return undefined;
  if (seconds <= HINT_MINUTES_ABOVE_SECONDS) return `Try again in ${seconds} seconds.`;
  return `Try again in ${Math.ceil(seconds / SECONDS_PER_MINUTE)} minutes.`;
}

function detailFor(entry: ToastEntry): string | undefined {
  const body = entry.detail ?? entry.message;
  const hint = retryHintCopy(entry.retryAfter);
  if (hint === undefined) return body;
  return body === undefined || body === '' ? hint : `${body} ${hint}`;
}

// --- one toast ---------------------------------------------------------------

interface ToastHostItemProps {
  entry: ToastEntry;
  onKeyboardDismiss(id: string): void;
}

function ToastHostItem({ entry, onKeyboardDismiss }: ToastHostItemProps): React.ReactElement {
  const { ref, minBlockSize } = useHeightRatchet(entry.id);
  // Which action is running, by index. Held here rather than in the store so a
  // deduped repeat — which replaces the entry object — cannot re-enable a
  // retry that is still in flight.
  const [pending, setPending] = useState<number | null>(null);
  const mounted = useRef(true);
  useEffect(
    () => () => {
      mounted.current = false;
    },
    [],
  );

  const settle = (): void => {
    if (mounted.current) setPending(null);
  };

  /*
   * A remedy that fails becomes a toast of its own, beside the original.
   *
   * The original stays: the remedy failing is not evidence the first failure
   * went away. And the control comes back either way, because a remedy left
   * on its disabled "Retrying…" label is single-shot with nothing on screen
   * saying the retry has finished failing.
   */
  const runAction = (index: number, action: ToastAction): void => {
    if (pending !== null) return;
    setPending(index);
    let result: void | Promise<unknown>;
    try {
      result = action.run();
    } catch (error) {
      // A synchronous throw out of an `onClick` reaches the nearest error
      // boundary and unmounts the tree — the toast, the host, and the page's
      // own state with it. Caught here, reported as its own toast, and the
      // surface survives.
      pushToast(classifyFailure(error));
      settle();
      return;
    }
    Promise.resolve(result).then(settle, (error: unknown) => {
      pushToast(classifyFailure(error));
      settle();
    });
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    onKeyboardDismiss(entry.id);
  };

  // At most one primary, whatever the caller built: one surface, one primary
  // control, or the eye has nowhere to land first.
  const primaryAt = entry.actions.findIndex((action) => action.primary === true);

  return (
    <div
      ref={ref as React.RefObject<HTMLDivElement>}
      className="le-toast-host__item"
      style={minBlockSize === undefined ? undefined : { minBlockSize }}
    >
      <Toast
        tone={entry.tone}
        title={entry.title}
        detail={detailFor(entry)}
        duration={durationFor({
          tone: entry.tone,
          actions: entry.actions,
          retryAfter: entry.retryAfter,
        })}
        onDismiss={() => dismissToast(entry.id)}
        onKeyDown={handleKeyDown}
        // ux-ok: zero actions is D8's own rule, not an unhandled empty case —
        // the kit renders no control it has no handler for, and a disabled
        // placeholder would be the sentence-wearing-a-button it exists to stop.
        actions={entry.actions.map((action, index) => (
          <button
            // Index as the key, deliberately: the actions of one toast are a
            // fixed list for that toast's lifetime, and keying the swap by
            // position is what keeps the replacement in the same slot element
            // at the same child index.
            key={index}
            type="button"
            className={
              index === primaryAt ? 'le-toast__action le-toast__action--primary' : 'le-toast__action'
            }
            disabled={pending === index}
            onClick={() => runAction(index, action)}
          >
            {pending === index
              ? (action.pendingLabel ?? pendingLabelFor(action.label))
              : action.label}
          </button>
        ))}
      />
    </div>
  );
}

// --- the host ----------------------------------------------------------------

export function ToastHost({ bottomChrome, className }: ToastHostProps): React.ReactElement {
  const entries = useToasts();
  const size = useScreenSize();
  const rootRef = useRef<HTMLDivElement | null>(null);
  /** Where focus was before it entered the host, so dismissal can give it back. */
  const origin = useRef<HTMLElement | null>(null);

  const tokenRef = useRef<object | null>(null);
  if (tokenRef.current === null) tokenRef.current = {};
  const token = tokenRef.current;
  const subscribeHost = useCallback(
    (onChange: () => void) => registerHost(token, onChange),
    [token],
  );
  const leading = useSyncExternalStore(
    subscribeHost,
    () => isLeadingHost(token),
    () => false,
  );

  useEffect(() => {
    // Tracked from the document rather than from the host's own `relatedTarget`
    // so it works wherever focus came from, including a programmatic `focus()`.
    const remember = (event: FocusEvent): void => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (rootRef.current !== null && rootRef.current.contains(target)) return;
      origin.current = target;
    };
    document.addEventListener('focusin', remember);
    return () => document.removeEventListener('focusin', remember);
  }, []);

  const onKeyboardDismiss = useCallback((id: string): void => {
    // Resolved before the dismissal, while the dismissed toast is still in the
    // queue: afterwards there is no "next" to find relative to it.
    const at = getSnapshot().findIndex((entry) => entry.id === id);
    const closes = rootRef.current
      ? [...rootRef.current.querySelectorAll<HTMLElement>('.le-toast__close')]
      : [];
    const next = at >= 0 ? closes[at + 1] : undefined;
    dismissToast(id);
    if (next !== undefined) next.focus();
    else origin.current?.focus();
  }, []);

  const style: React.CSSProperties = { zIndex: LAYERS.notification };
  if (bottomChrome !== undefined) {
    (style as Record<string, string | number>)['--le-toast-bottom-chrome'] = `${bottomChrome}px`;
  }

  const phone = SCREEN_SIZES.indexOf(size) <= SCREEN_SIZES.indexOf('sm');
  const classes = ['le-toast-host', phone && 'le-toast-host--phone', className]
    .filter(Boolean)
    .join(' ');

  return (
    <div ref={rootRef} className={classes} style={style}>
      {leading &&
        entries.map((entry) => (
          // ux-ok: an empty queue renders an empty container, deliberately —
          // there is no "No notifications" placeholder to write. The host is a
          // reporting surface, and permanent chrome announcing nothing is the
          // state it is defined not to have. Nor can empty be mistaken for
          // failed here, which is what this rule guards: a failure on this
          // surface *is* a toast, so the two states cannot look alike.
          <ToastHostItem key={entry.id} entry={entry} onKeyboardDismiss={onKeyboardDismiss} />
        ))}
    </div>
  );
}
