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
 * ## The host root is not a live region; two of its children are
 *
 * No `aria-live` and no `role` on the root. Underneath it sit two regions that
 * exist from the first render, before any toast does — `role="status"` /
 * `aria-live="polite"` and `role="alert"` / `aria-live="assertive"` — and each
 * entry renders inside whichever its tone selects. Three reasons it is shaped
 * this way rather than with the role on the toast:
 *
 * - A live region inserted into the document at the same moment as its content
 *   is unreliably announced. Several readers only watch regions they already
 *   know about, so the region has to be there first and the toast has to
 *   arrive into it.
 * - One region whose `aria-live` is swapped per arriving toast does not work:
 *   several readers latch politeness at insertion, so the swap silently
 *   downgrades a critical toast on exactly the readers the split exists for.
 * - The hosted toast therefore carries no role of its own (`announce={false}`).
 *   A toast keeping its role inside a region nests two live regions, and an
 *   implementation resolving politeness outward downgrades the critical one.
 *
 * Both regions carry an explicit `aria-atomic="false"`. `role="status"` and
 * `role="alert"` both imply `aria-atomic="true"`, which re-reads the whole
 * region on every arrival — with `MAX_TOASTS` of 4, a fourth failure would
 * announce all four, and every deduped repeat would re-read the stack.
 *
 * Neither region carries an accessible name. They are corner chrome rather
 * than landmarks anyone navigates to by name, and naming them would add two
 * rotor entries that are empty most of the time.
 *
 * ## A dismissed toast leaves through a ghost
 *
 * `dismissToast` removes the entry at once; the node is held for
 * {@link TOAST_EXIT_MS} with `.le-toast-host__item--leaving` on it and then
 * unmounts. The ghost takes no input — `pointer-events: none` in the sheet and
 * `inert` in the markup — so neither a second click nor a stray Enter lands on
 * something already going.
 *
 * Only a **dismissal** ghosts. An eviction is the cap making room and
 * `clearToasts()` is a reset: a host that ghosted every id which left the queue
 * would hold a fifth node in a stack capped at four, and would leak one ghost
 * per entry out of every test's `clearToasts()`.
 *
 * Under `prefers-reduced-motion: reduce` there is no ghost at all — the node
 * goes on the dismissal itself and no exit timer is armed, which is what makes
 * "removed at once" a removal rather than a shorter animation. The preference
 * is asked fresh at every dismissal, on `Dialog.tsx`'s precedent.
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
import { tokenSpecs } from '../tokens';
import { devError } from '../util/devLog';
import { classifyFailure } from './classifyFailure';
import type { RetryAfterHint, ToastAction } from './classifyFailure';
import { Toast } from './feedback';
import type { ToastTone } from './feedback';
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

/**
 * How long a dismissed toast stays mounted as a ghost, in milliseconds.
 *
 * Read off `--t-fast` rather than written beside it: vitest stubs `.css`
 * imports and a browser resolves custom properties only once a stylesheet is
 * attached, so nothing at runtime can ask the sheet how long its own exit is.
 * Deriving it from the token is what keeps the timer and the animation the
 * same length (`Dialog.tsx:61-72`, which does this for `--t-med`).
 *
 * One step faster than the entrance on purpose: the reader has already seen
 * what is going away.
 */
export const TOAST_EXIT_MS = Math.round(
  tokenSpecs.tFast.value.trim().endsWith('ms')
    ? Number.parseFloat(tokenSpecs.tFast.value)
    : Number.parseFloat(tokenSpecs.tFast.value) * 1000,
);

/** The query the exit is skipped for, asked by name so the answer means one thing. */
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

/**
 * Whether the reader has asked for less motion, asked fresh at every dismissal.
 *
 * `typeof` rather than optional chaining: jsdom ships no `matchMedia` at all,
 * and the property's absence is an environment fact rather than an untrusted
 * input. Asked at the dismissal rather than cached at import, because a reader
 * who changes the setting mid-session means it from then on (`Dialog.tsx:76-88`).
 *
 * The `try` is not belt-and-braces. This is a published kit, and a consuming
 * application's own `matchMedia` polyfill is a third shape beyond present and
 * absent: one whose media parser rejects a query it does not know, or which
 * answers with an object carrying no `matches`. Either would otherwise throw
 * out of the operator's click and take the dismissal with it — the node would
 * stay on screen with the entry already gone from the queue.
 */
function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try {
    return window.matchMedia(REDUCED_MOTION)?.matches === true;
  } catch (error) {
    // The operator asked for a dismissal, and they get one: a broken
    // `matchMedia` is a defect in the host application's polyfill and the
    // worst it may cost is the animation policy, never the dismissal. Reported
    // on the developer channel, which is the reader who can fix it; a toast
    // about it would be a toast about the toast system.
    devError('[toast] matchMedia threw; treating the exit as motion-allowed', true, error);
    return false;
  }
}

/**
 * The two live regions, in render order, each with the politeness it announces
 * at and the tones it is the home of.
 *
 * Data rather than two pieces of JSX: the routing, the attributes and the class
 * names are then one table a reader can check against the criterion, and the
 * region a tone selects cannot drift from the politeness that tone needs.
 */
const REGIONS = [
  { name: 'polite', role: 'status', live: 'polite' },
  { name: 'assertive', role: 'alert', live: 'assertive' },
] as const;

type RegionName = (typeof REGIONS)[number]['name'];

/**
 * Which region a tone announces from.
 *
 * The same two branches the role on the toast element used to carry: a warning
 * or an error earns the interruption, a confirmation or an information notice
 * waits for a pause.
 */
const regionFor = (tone: ToastTone): RegionName =>
  tone === 'crit' || tone === 'warn' ? 'assertive' : 'polite';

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
  /**
   * Whether this node is a ghost — already out of the queue, fading out, and
   * about to unmount.
   */
  leaving: boolean;
  onDismiss(id: string): void;
  onKeyboardDismiss(id: string): void;
}

function ToastHostItem({
  entry,
  leaving,
  onDismiss,
  onKeyboardDismiss,
}: ToastHostItemProps): React.ReactElement {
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
      // The id in the markup so the keyboard hand-off can resolve its index and
      // its candidate list in the SAME order — over the live items, in DOM
      // order — rather than taking the index from the queue and the list from
      // the document. With a ghost in the tree and two regions grouping the
      // column by severity, those two orders no longer agree, and focus handed
      // to `closes[at + 1]` lands on a node that is about to unmount.
      data-toast-id={entry.id}
      className={leaving ? 'le-toast-host__item le-toast-host__item--leaving' : 'le-toast-host__item'}
      // `pointer-events: none` stops a click and does not stop Enter, and a
      // control that takes focus one exit step before it unmounts drops focus
      // to <body>. `inert` takes the whole ghost out of the tab order and out
      // of the accessibility tree at once, which is the same statement the
      // sheet makes for the pointer.
      inert={leaving}
      style={minBlockSize === undefined ? undefined : { minBlockSize }}
    >
      <Toast
        tone={entry.tone}
        title={entry.title}
        detail={detailFor(entry)}
        // The one resolution, read off the entry the queue published — the host
        // resolves nothing. A ghost is given none at all: its entry is already
        // out of the queue, and re-arming a dismissal timer on something that
        // is already leaving is a callback with nothing left to dismiss.
        duration={leaving ? undefined : entry.durationMs}
        // The hosted toast announces nothing itself: it is already inside one
        // of the host's two live regions, and a role here would nest two.
        announce={false}
        onDismiss={() => onDismiss(entry.id)}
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

  /**
   * The toasts that have left the queue and are still on screen.
   *
   * Local to the host rather than in the store: a ghost is a render of
   * something that is no longer queued, and putting it back in the queue would
   * make it count against `MAX_TOASTS`, take part in the dedupe, and reach
   * every other consumer of the snapshot as a live toast. Held as the entries
   * themselves because the queue no longer has them to look up.
   */
  const [leaving, setLeaving] = useState<ToastEntry[]>([]);
  /** Every pending exit timer, so an unmount leaves none firing into nothing. */
  const exits = useRef<Set<number>>(new Set());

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

  useEffect(() => {
    const pending = exits.current;
    return () => {
      // A host can unmount mid-fade — a route change, or the leading host
      // handing rendering to a survivor. Its ghosts go with it, so their timers
      // have nothing left to remove.
      for (const timer of pending) clearTimeout(timer);
      pending.clear();
    };
  }, []);

  /**
   * Dismiss one toast, through the ghost step unless motion is suppressed.
   *
   * The entry is read out of the queue first and kept: the ghost has to render
   * the same toast for one more step, and by then the queue no longer holds it.
   * An id that is in no queue is a second click on something already going, and
   * does nothing at all.
   */
  const dismiss = useCallback((id: string): void => {
    const entry = getSnapshot().find((queued) => queued.id === id);
    if (entry === undefined) return;
    dismissToast(id);
    if (prefersReducedMotion()) return;
    setLeaving((held) => [...held, entry]);
    const timer = window.setTimeout(() => {
      exits.current.delete(timer);
      setLeaving((held) => held.filter((ghost) => ghost.id !== id));
    }, TOAST_EXIT_MS);
    // One deadline per id rather than one per host: two dismissals half an exit
    // apart would otherwise either drop the first ghost early or carry it past
    // its own exit.
    exits.current.add(timer);
  }, []);

  const onKeyboardDismiss = useCallback(
    (id: string): void => {
      // The index and the candidate list are both resolved over the LIVE items
      // in DOM order. Taking the index from the queue and the list from the
      // document is what the host used to do, and two deltas broke the
      // agreement those two orders rested on: a ghost puts a dismiss control in
      // the tree that is in no snapshot, and the two regions group the column
      // by severity so the DOM order is no longer the arrival order.
      const root = rootRef.current;
      const live = root
        ? [
            ...root.querySelectorAll<HTMLElement>(
              '.le-toast-host__item:not(.le-toast-host__item--leaving)',
            ),
          ]
        : [];
      const at = live.findIndex((node) => node.dataset.toastId === id);
      // Escape out of a ghost. Its id is in no queue, so there is nothing to
      // dismiss — and nothing to hand focus away from either: a fallback to the
      // origin here would pull the operator off the toast they were reading.
      if (at < 0) return;
      const next = live[at + 1]?.querySelector<HTMLElement>('.le-toast__close') ?? undefined;
      dismiss(id);
      if (next !== undefined) next.focus();
      else origin.current?.focus();
    },
    [dismiss],
  );

  const style: React.CSSProperties = { zIndex: LAYERS.notification };
  if (bottomChrome !== undefined) {
    (style as Record<string, string | number>)['--le-toast-bottom-chrome'] = `${bottomChrome}px`;
  }

  const phone = SCREEN_SIZES.indexOf(size) <= SCREEN_SIZES.indexOf('sm');
  const classes = ['le-toast-host', phone && 'le-toast-host--phone', className]
    .filter(Boolean)
    .join(' ');

  // The live queue first, then the ghosts: a node that is on its way out sits
  // below the stack it is leaving rather than holding the place it had.
  const rendered: { entry: ToastEntry; leaving: boolean }[] = leading
    ? [
        ...entries.map((entry) => ({ entry, leaving: false })),
        ...leaving.map((entry) => ({ entry, leaving: true })),
      ]
    : [];

  return (
    <div ref={rootRef} className={classes} style={style}>
      {REGIONS.map((region) => (
        // ux-ok: the two regions are fixed chrome rather than a list with an
        // empty case — they are always exactly these two, whatever the queue
        // holds. What each renders inside it is waived below.
        <div
          key={region.name}
          className={`le-toast-host__region le-toast-host__region--${region.name}`}
          role={region.role}
          aria-live={region.live}
          // Explicit, against the `true` both roles imply: atomic re-reads the
          // whole region on every arrival, so a fourth failure would announce
          // all four and every deduped repeat would re-read the stack.
          aria-atomic="false"
        >
          {/* ux-ok: an empty region renders nothing at all, deliberately — no
              "No notifications" placeholder, no heading, no count. The host is
              a reporting surface, and permanent chrome announcing nothing is
              the state it is defined not to have. Nor can empty be mistaken
              for a failed load, which is what this rule guards: a failure on
              this surface *is* a toast, so the two states cannot look alike.
              The regions themselves stay mounted while empty, because a live
              region inserted into the document with its content is unreliably
              announced. */}
          {rendered
            .filter((item) => regionFor(item.entry.tone) === region.name)
            .map((item) => (
              <ToastHostItem
                key={item.entry.id}
                entry={item.entry}
                leaving={item.leaving}
                onDismiss={dismiss}
                onKeyboardDismiss={onKeyboardDismiss}
              />
            ))}
        </div>
      ))}
    </div>
  );
}
