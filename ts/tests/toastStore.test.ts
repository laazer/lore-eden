/**
 * The toast queue, with no React tree anywhere — spec R1 and R2.
 *
 * This file is `.ts` and not `.tsx` **on purpose**, and it renders nothing.
 * R1's criterion is that `pushToast()` is callable from outside React: "a fetch
 * helper reports a failure with no hook, context or provider". A test that
 * mounted a host to observe the push would prove the opposite thing — that the
 * store works *given* a tree — so the observation here is `getSnapshot()`, read
 * directly. `toastHost.test.tsx` carries the half a DOM can see.
 *
 * ## Why referential stability is asserted here and not only through a render
 *
 * `useSyncExternalStore` calls its snapshot function on **every** render — that
 * is how it detects tearing — so a `getSnapshot` that rebuilds its array each
 * call makes React re-render forever. The failure is invisible to a store test
 * and fatal to a host test, so it is asserted directly, against the idiom
 * already in the tree at `ts/src/flex/useScreenSize.ts:21,118`.
 *
 * ## The store is module-level, so every test clears it
 *
 * `clearToasts()` in `beforeEach`, not `afterEach`: a file that fails midway
 * must not leave the next file's first push looking at four stale entries.
 * The monotonic `seq` is deliberately **not** reset — no assertion here reads
 * an id's value, only that it did not change, which is the property AC2 names.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import type { ClassifiedFailure } from '../src/controls/classifyFailure';
import {
  MAX_TOASTS,
  clearToasts,
  dismissToast,
  getSnapshot,
  pushToast,
  subscribe,
} from '../src/controls/toastStore';

/** A classified failure built by hand — `classifyFailure` is R4's subject, not R2's. */
const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

beforeEach(() => {
  clearToasts();
});

// ── R1 — callable from outside React ──────────────────────────────────

describe('pushToast is callable with no React tree mounted (R1, AC1 e53d4209ac4d)', () => {
  it('enqueues a notice from a module that renders nothing', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    const snapshot = getSnapshot();
    expect(snapshot).toHaveLength(1);
    expect(snapshot[0].title).toBe('Saved');
    expect(snapshot[0].tone).toBe('ok');
  });

  it('enqueues a classified failure the same way', () => {
    pushToast(failure());
    expect(getSnapshot()).toHaveLength(1);
    expect(getSnapshot()[0].kind).toBe('server_fault');
  });

  it('starts empty, so the assertions above are not reading a seeded queue', () => {
    // The control. Every count above is "one more than nothing"; without this
    // a store that ignored `clearToasts` would pass them all.
    clearToasts();
    expect(getSnapshot()).toEqual([]);
  });

  it('returns the same snapshot reference between notifications', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    const first = getSnapshot();
    const second = getSnapshot();
    expect(second, 'getSnapshot rebuilt its array; useSyncExternalStore would loop').toBe(first);
  });

  it('returns a different snapshot reference after a push', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    const before = getSnapshot();
    pushToast({ tone: 'ok', title: 'Also saved' });
    expect(getSnapshot()).not.toBe(before);
  });

  it('notifies a plain subscriber — no hook, no context, no provider', () => {
    let notifications = 0;
    const unsubscribe = subscribe(() => {
      notifications += 1;
    });
    pushToast({ tone: 'ok', title: 'Saved' });
    expect(notifications).toBe(1);
    unsubscribe();
    pushToast({ tone: 'ok', title: 'Saved again' });
    expect(notifications, 'unsubscribe did not remove the listener').toBe(1);
  });

  it('does not typecheck a warn or crit tone without a kind (R4a, AC4 6ac879d9f0b6)', () => {
    // The type-level half of AC4, which no runtime assertion can make: a
    // warn/crit toast may only come from a classified kind, so `ToastNotice`
    // narrows `tone` to 'neutral' | 'ok'. These two lines fail
    // `npm run typecheck` the moment that narrowing is widened back.
    // @ts-expect-error a crit toast must carry a kind, not a tone and a sentence
    pushToast({ tone: 'crit', title: 'Launch failed' });
    // @ts-expect-error a warn toast must carry a kind, not a tone and a sentence
    pushToast({ tone: 'warn', title: 'Launch failed' });
    // Both calls above are rejected by the compiler and ignored at runtime by
    // the store's own narrowing; the assertion is that they ran without
    // throwing, so a reader does not read two `@ts-expect-error`s as dead code.
    expect(getSnapshot().length).toBeGreaterThanOrEqual(0);
  });
});

// ── R2 — dedupe in place, and the cap ─────────────────────────────────

describe('identical toasts dedupe in place (R2, AC2 9b33ca312877)', () => {
  it('leaves one entry, with the same id and the same index, on a repeat', () => {
    pushToast(failure());
    const [first] = getSnapshot();
    pushToast(failure());
    const after = getSnapshot();
    expect(after).toHaveLength(1);
    expect(after[0].id, 'a repeat minted a new id; the DOM node would remount').toBe(first.id);
    expect(after.indexOf(after[0]), 'a repeat moved to the end of the queue').toBe(0);
  });

  it('bumps revision and changes nothing else on a repeat', () => {
    pushToast(failure());
    const [first] = getSnapshot();
    pushToast(failure());
    const [again] = getSnapshot();
    expect(again.revision).toBeGreaterThan(first.revision);
    expect(again.title).toBe(first.title);
    expect(again.detail).toBe(first.detail);
  });

  it('keeps a repeat at its own index rather than at the end', () => {
    // The index assertion above is index 0, which a "move to the end" bug also
    // satisfies when there is one entry. This is the case that separates them.
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    pushToast(failure({ title: 'First' }));
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['First', 'Second']);
  });

  it('treats a different detail as a different toast, never an in-place replacement', () => {
    // D4: the text is IN the key, so a changed detail is a new toast. This is
    // what makes the implicit `aria-atomic=true` harmless — a deduped repeat
    // changes no rendered text, so there is nothing to re-announce in full.
    pushToast(failure({ detail: 'Port 8080 is already in use' }));
    pushToast(failure({ detail: 'Port 8081 is already in use' }));
    const snapshot = getSnapshot();
    expect(snapshot).toHaveLength(2);
    expect(snapshot.map((entry) => entry.detail)).toEqual([
      'Port 8080 is already in use',
      'Port 8081 is already in use',
    ]);
  });

  it('treats a different kind with the same words as a different toast', () => {
    pushToast(failure({ kind: 'conflict' }));
    pushToast(failure({ kind: 'server_fault' }));
    expect(getSnapshot()).toHaveLength(2);
  });

  it('dedupes two pushes that differ only in their actions', () => {
    // `actions` is OUT of the key (AC2). In it, every retry-carrying repeat
    // would mint a new toast and the cap would be defeated by the one payload
    // most likely to repeat.
    pushToast(failure({ actions: [{ label: 'Retry', run: () => undefined }] }));
    pushToast(failure({ actions: [{ label: 'Retry', run: () => undefined, primary: true }] }));
    expect(getSnapshot()).toHaveLength(1);
  });

  it('dedupes two pushes that differ only in their retry hint', () => {
    // `retryAfter` is out of the key for the same reason.
    pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds: 30 } }));
    pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds: 120 } }));
    expect(getSnapshot()).toHaveLength(1);
  });

  it('keys a notice on tone, title and message', () => {
    pushToast({ tone: 'ok', title: 'Saved', message: 'One file' });
    pushToast({ tone: 'ok', title: 'Saved', message: 'One file' });
    expect(getSnapshot()).toHaveLength(1);
    pushToast({ tone: 'ok', title: 'Saved', message: 'Two files' });
    expect(getSnapshot()).toHaveLength(2);
    pushToast({ tone: 'neutral', title: 'Saved', message: 'One file' });
    expect(getSnapshot()).toHaveLength(3);
  });

  it('never collides a notice with a failure that reads the same', () => {
    // A notice is keyed on tone and a failure on kind; without the
    // discriminator in the key, a `neutral` notice and an `unknown` failure
    // with the same two strings would dedupe into one.
    pushToast({ tone: 'neutral', title: 'Launch failed', message: 'nope' });
    pushToast(failure({ kind: 'unknown', title: 'Launch failed', detail: 'nope' }));
    expect(getSnapshot()).toHaveLength(2);
  });
});

describe('at most MAX_TOASTS are visible (R2, AC2 9b33ca312877)', () => {
  it('fixes the cap at four', () => {
    // §0.3 of the spec: four, because the measured consumer has four distinct
    // failure paths, so a burst of four is reachable and three would silently
    // eat one.
    expect(MAX_TOASTS).toBe(4);
  });

  it('holds four distinct pushes', () => {
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    expect(getSnapshot()).toHaveLength(MAX_TOASTS);
  });

  it('evicts the oldest on the fifth distinct push', () => {
    for (let index = 0; index < MAX_TOASTS + 1; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const titles = getSnapshot().map((entry) => entry.title);
    expect(titles).toHaveLength(MAX_TOASTS);
    expect(titles, 'the oldest was kept, or the newest was dropped').toEqual([
      'Failure 1',
      'Failure 2',
      'Failure 3',
      'Failure 4',
    ]);
  });

  it('does not evict when the fifth push is a repeat of one already queued', () => {
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    pushToast(failure({ title: 'Failure 0' }));
    expect(getSnapshot().map((entry) => entry.title)).toEqual([
      'Failure 0',
      'Failure 1',
      'Failure 2',
      'Failure 3',
    ]);
  });
});

describe('ids and revisions come from one monotonic seq (R2, AC2 9b33ca312877)', () => {
  it('mints a distinct id per distinct toast', () => {
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    const [first, second] = getSnapshot();
    expect(first.id).not.toBe(second.id);
  });

  it('mints ids that do not change when the clock is frozen', () => {
    // The point of the seq rather than `Date.now()`: two pushes inside one
    // millisecond, or under fake timers, must not collide. Frozen time is the
    // condition a clock-derived id fails under, so it is the condition asserted.
    const now = Date.now;
    Date.now = () => 1_700_000_000_000;
    try {
      pushToast(failure({ title: 'First' }));
      pushToast(failure({ title: 'Second' }));
    } finally {
      Date.now = now;
    }
    const ids = getSnapshot().map((entry) => entry.id);
    expect(new Set(ids).size, 'two ids collided with the clock frozen').toBe(2);
  });

  it('never reuses an id a dismissed toast held', () => {
    pushToast(failure({ title: 'First' }));
    const [first] = getSnapshot();
    dismissToast(first.id);
    expect(getSnapshot()).toHaveLength(0);
    pushToast(failure({ title: 'Second' }));
    expect(getSnapshot()[0].id).not.toBe(first.id);
  });

  it('dismissToast ignores an id that is not queued rather than throwing', () => {
    pushToast(failure({ title: 'First' }));
    expect(() => dismissToast('no-such-toast')).not.toThrow();
    expect(getSnapshot()).toHaveLength(1);
  });
});
