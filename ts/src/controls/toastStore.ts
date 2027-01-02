/**
 * The toast queue, which is a module and not a React tree.
 *
 * A fetch helper that has just caught a failure has no hook, no context and no
 * provider — and asking it to acquire one is how reporting gets skipped. So
 * the queue is an array and a `Set` of listeners behind `subscribe` /
 * `getSnapshot`, `pushToast` works with nothing mounted, and React reads it
 * through `useSyncExternalStore`. A host mounted a minute later renders what
 * was pushed before it existed.
 *
 * ## `getSnapshot` returns the same reference until something changes
 *
 * `useSyncExternalStore` calls the snapshot function on **every** render —
 * that is how it detects tearing — so a snapshot rebuilt per call re-renders
 * forever. The idiom is already in this tree at `flex/useScreenSize.ts:21,118`.
 * The snapshot is also frozen: a consumer that reverses it to render
 * newest-first would otherwise reorder the real queue, with nobody told.
 *
 * ## The key is a key, not a concatenation
 *
 * `kind + title + detail` read literally is string addition, and then
 * `{title: 'Launch', detail: 'failed'}` collides with `{title: 'Launchfailed',
 * detail: ''}`. A separator only moves the collision onto a payload containing
 * the separator, and a detail carrying a colon or a space is the common case.
 * So the key is JSON, which escapes.
 *
 * ## No clock, and no randomness
 *
 * Ids come from one monotonic counter. A clock-derived id collides when two
 * pushes land inside one millisecond, and under fake timers it collides every
 * time; `Math.random` makes the queue's arithmetic unreproducible. `revision`
 * is a per-toast count rather than a draw from the same counter, so the same
 * sequence of pushes produces the same queue twice — which a global counter,
 * being global, could not.
 *
 * ## The dwell is resolved here, once
 *
 * `entryFor` asks `durationFor` and writes the answer onto the entry as
 * `durationMs`. The host reads it and resolves nothing: two readers of one
 * rule are two readers free to disagree, and a call site that could pass a
 * duration of its own would be an override of a decision the tone owns. There
 * is no `duration` field on `ToastInput` for that reason.
 */

import { useSyncExternalStore } from 'react';

import { devError } from '../util/devLog';
import { durationFor } from './classifyFailure';
import type { ClassifiedFailure, RetryAfterHint, ToastAction } from './classifyFailure';
import type { ToastTone } from './feedback';
import { TOAST_ERROR_KINDS, type ToastErrorKind } from './toastErrorKinds';

/**
 * How many toasts are visible at once, oldest evicted first.
 *
 * Four, and it is an accessibility number rather than a tidiness one: the
 * WAI-ARIA Alert Pattern names frequent interruption as a usability problem in
 * its own right. Four because the measured consumer has four distinct failure
 * paths, so a burst of four is reachable and three would silently eat one; and
 * not six, because six sticky toasts full-width on a phone is most of a screen.
 */
export const MAX_TOASTS = 4;

/**
 * Something worth saying that is not a failure.
 *
 * `tone` is narrowed to the two calm tones on purpose: a `warn` or `crit`
 * toast may only come from a classified kind, so that the recovery offered is
 * decided by a class and never by a sentence. The narrowing is the type-level
 * half of that promise, and widening it back is a compile error in the tests.
 */
export interface ToastNotice {
  tone?: 'neutral' | 'ok';
  title: string;
  message?: string;
}

export type ToastInput = ToastNotice | ClassifiedFailure;

export interface ToastEntry {
  id: string;
  /** Bumped when an identical toast is pushed again. The id and index do not move. */
  revision: number;
  tone: ToastTone;
  title: string;
  /** A classified failure's kind; absent on a notice. */
  kind?: ToastErrorKind;
  /** A classified failure's scrubbed sentence. */
  detail?: string;
  /** A notice's supporting line. */
  message?: string;
  actions: ToastAction[];
  retryAfter?: RetryAfterHint;
  /**
   * How long this toast stays, in milliseconds. Absent means until dismissed.
   *
   * Resolved once, here, by `durationFor` — and absent rather than `0`, which
   * would read as "leave immediately". The host used to resolve it per render,
   * which left two readers of one rule free to disagree: the dismissal timer
   * and anything else that wanted to know. There is one value now and it is on
   * the entry, so every consumer reads the same number.
   */
  durationMs?: number;
}

const isFailure = (input: ToastInput): input is ClassifiedFailure =>
  typeof (input as ClassifiedFailure).kind === 'string';

/**
 * What makes two toasts the same toast.
 *
 * The text is **in** the key, which is what settles re-announcement without an
 * ARIA attribute: a repeat changes no rendered text, so the implicit
 * `aria-atomic` has nothing to say again, and a changed detail is a new toast
 * rather than a replacement under the reader's cursor. `actions` and
 * `retryAfter` are **out** of it — in the key, every retry-carrying repeat
 * would mint a new toast and the cap would be defeated by the one payload most
 * likely to repeat.
 */
function keyOf(input: ToastInput): string {
  return isFailure(input)
    ? JSON.stringify(['failure', input.kind, input.title, input.detail])
    : JSON.stringify(['notice', input.tone ?? 'neutral', input.title, input.message]);
}

let seq = 0;
let keys: string[] = [];
let entries: ToastEntry[] = [];
const EMPTY: readonly ToastEntry[] = Object.freeze([]);
let snapshot: readonly ToastEntry[] = EMPTY;
const listeners = new Set<() => void>();

function publish(): void {
  snapshot = Object.freeze([...entries]);
  for (const listener of [...listeners]) {
    // A listener removed by an earlier listener in this same fan-out must not
    // still be called: React unsubscribes on unmount, and an unmount caused by
    // a toast arriving is an ordinary shape.
    if (!listeners.has(listener)) continue;
    try {
      listener();
    } catch (error) {
      // silent-ok: this is a defect in the *consumer's* subscriber, not a
      // failure of anything the operator asked for — the toast they are owed
      // is already in the queue and the other subscribers still render it.
      // Pushing a toast from here would be a toast about the toast system,
      // and a listener that throws on every notification would make it a
      // loop. The developer channel is the right reader.
      devError('[toast] a store listener threw', true, error);
    }
  }
}

/**
 * Write the resolved dwell onto an entry, or leave the field off entirely.
 *
 * Off rather than `undefined`-valued: `'durationMs' in entry` is then the same
 * question as "does this toast leave on its own", and a consumer cannot read
 * an explicit `undefined` as a dwell of nothing.
 */
function withDwell(entry: ToastEntry): ToastEntry {
  const ms = durationFor({
    tone: entry.tone,
    actions: entry.actions,
    retryAfter: entry.retryAfter,
  });
  if (ms !== undefined) entry.durationMs = ms;
  return entry;
}

function entryFor(input: ToastInput, id: string, revision: number): ToastEntry {
  if (isFailure(input)) {
    const entry: ToastEntry = {
      id,
      revision,
      tone: TOAST_ERROR_KINDS[input.kind].tone,
      title: input.title,
      kind: input.kind,
      detail: input.detail,
      actions: input.actions,
    };
    if (input.retryAfter !== undefined) entry.retryAfter = input.retryAfter;
    return withDwell(entry);
  }
  return withDwell({
    id,
    revision,
    // The store's own narrowing, so a tone the compiler already refused cannot
    // arrive at the surface through an untyped caller either.
    tone: input.tone === 'ok' ? 'ok' : 'neutral',
    title: input.title,
    message: input.message,
    actions: [],
  });
}

/**
 * Enqueue a toast from anywhere — a module, a fetch helper, a callback.
 *
 * A repeat of something already queued keeps its id, keeps its place, and
 * bumps its revision. Everything else is appended, and the oldest leaves when
 * the queue is full.
 */
export function pushToast(input: ToastInput): void {
  const key = keyOf(input);
  const at = keys.indexOf(key);
  if (at >= 0) {
    const existing = entries[at];
    const next = [...entries];
    next[at] = entryFor(input, existing.id, existing.revision + 1);
    entries = next;
    publish();
    return;
  }

  seq += 1;
  const nextKeys = [...keys, key];
  const nextEntries = [...entries, entryFor(input, `toast-${seq}`, 0)];
  // Capped **after** the dedupe: capping first would evict the oldest to make
  // room for a toast that was never added.
  const overflow = Math.max(0, nextEntries.length - MAX_TOASTS);
  keys = nextKeys.slice(overflow);
  entries = nextEntries.slice(overflow);
  // One notification for the eviction and the insertion together: announced
  // separately, React would render the queue in a state it was never in.
  publish();
}

/** Remove one toast by id. An id that is not queued changes nothing and tells nobody. */
export function dismissToast(id: string): void {
  const at = entries.findIndex((entry) => entry.id === id);
  if (at < 0) return;
  keys = [...keys.slice(0, at), ...keys.slice(at + 1)];
  entries = [...entries.slice(0, at), ...entries.slice(at + 1)];
  publish();
}

/** Empty the queue. Already empty changes nothing and tells nobody. */
export function clearToasts(): void {
  if (entries.length === 0) return;
  keys = [];
  entries = [];
  publish();
}

/** The queue as it stands. The same reference until something changes. */
export function getSnapshot(): readonly ToastEntry[] {
  return snapshot;
}

/** Server renders have no queue; the host renders its empty container. */
function getServerSnapshot(): readonly ToastEntry[] {
  return EMPTY;
}

export function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

/** The queue, for a React tree. */
export function useToasts(): readonly ToastEntry[] {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
