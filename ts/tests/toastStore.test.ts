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
 * The monotonic `seq` is deliberately **not** reset. Every case but one reads
 * only that an id did not change, which is the property AC2 names; the one that
 * needs an id's literal value (lor-what-new-133 AC5's determinism case) loads a
 * second store through `vi.resetModules()` rather than resetting this one, so
 * no other case can be made to depend on the counter's absolute position.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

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

// ── AC5 (6170cf69bfe8) — the ids, proved rather than rebuilt ───────────

/**
 * lor-what-new-133's fifth criterion asks for no code: `let seq = 0`,
 * `toast-${seq}` and removal by id are already here. Its delta is the proof.
 *
 * ## Why none of this greps the source
 *
 * The obvious assertion — "`toastStore.ts` contains no `Math.random`" — goes
 * **red on the prose that proves the point**: the module's own header at
 * `toastStore.ts:27-34` contains the words `Math.random` and `Date.now` in the
 * paragraph explaining why neither is used. A source sweep would therefore fail
 * against a correct implementation and pass against one whose header had merely
 * been deleted, which is the wrong way round. Every case below is behavioural.
 */
describe('queue ids are monotonic and deterministic (AC5 6170cf69bfe8, D8)', () => {
  /** The numeric half of an id, or NaN where the shape is wrong. */
  const numberOf = (id: string): number => Number.parseInt(id.replace(/^toast-/, ''), 10);

  it('mints every id in the toast-<digits> shape', () => {
    for (let index = 0; index < 3; index += 1) pushToast(failure({ title: `Failure ${index}` }));
    const ids = getSnapshot().map((entry) => entry.id);
    expect(ids).toHaveLength(3);
    for (const id of ids) expect(id, `${id} is not toast-<digits>`).toMatch(/^toast-\d+$/);
  });

  it('increases the id strictly across pushes, in queue order', () => {
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const numbers = getSnapshot().map((entry) => numberOf(entry.id));
    expect(numbers.every(Number.isInteger), 'an id carried no parseable number').toBe(true);
    for (let index = 1; index < numbers.length; index += 1) {
      expect(numbers[index], `id ${index} did not increase`).toBeGreaterThan(numbers[index - 1]);
    }
  });

  it('keeps counting up after a dismissal rather than resetting or reusing', () => {
    // The two failures a counter can have once something has left: restarting
    // at zero, and filling the hole the dismissal left. Either collides a new
    // toast with a reader's cursor on an id that meant something else.
    for (let index = 0; index < 3; index += 1) pushToast(failure({ title: `Failure ${index}` }));
    const spent = getSnapshot().map((entry) => numberOf(entry.id));
    for (const entry of [...getSnapshot()]) dismissToast(entry.id);
    expect(getSnapshot()).toHaveLength(0);

    pushToast(failure({ title: 'After the clearout' }));
    const next = numberOf(getSnapshot()[0].id);
    expect(next, 'the counter reset or reused a number a dismissed toast held').toBeGreaterThan(
      Math.max(...spent),
    );
  });

  it('removes the named entry and no other', () => {
    for (const title of ['First', 'Second', 'Third']) pushToast(failure({ title }));
    const [, second] = getSnapshot();
    dismissToast(second.id);
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['First', 'Third']);
    expect(getSnapshot().map((entry) => entry.id), 'a survivor was re-minted').not.toContain(
      second.id,
    );
  });

  it('yields the same ids twice for the same sequence of pushes', async () => {
    // Determinism, which is what AC5 is actually about: no clock and no
    // randomness anywhere in the minting. `seq` is module state that never
    // resets, so "the same ids" can only be asked of a module loaded afresh —
    // `vi.resetModules()` plus a dynamic import gives a second store starting
    // from the same zero. A `Date.now()`-derived or random id disagrees
    // between the two runs; a counter cannot.
    const sequence = ['First', 'Second', 'Third'];

    async function idsFromAFreshStore(): Promise<string[]> {
      vi.resetModules();
      const store = await import('../src/controls/toastStore');
      store.clearToasts();
      for (const title of sequence) store.pushToast(failure({ title }));
      return store.getSnapshot().map((entry) => entry.id);
    }

    // Sequentially, never `Promise.all`: two resets racing one another would
    // hand both runs the SAME fresh module, and the second run would then read
    // a counter the first had already spent.
    const first = await idsFromAFreshStore();
    const second = await idsFromAFreshStore();
    expect(first).toEqual(['toast-1', 'toast-2', 'toast-3']);
    expect(second, 'two identical runs minted different ids').toEqual(first);
  });

  it('control: two DIFFERENT sequences do not mint the same ids in the same slots', () => {
    // Over an implementation that returned a constant id, the case above would
    // be green. Here the second push is deduped away, so the third toast takes
    // the second slot and the ids differ from the run above at that index.
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Third' }));
    const ids = getSnapshot().map((entry) => entry.id);
    expect(ids, 'a repeat minted a new id').toHaveLength(2);
    expect(numberOf(ids[1]) - numberOf(ids[0]), 'the deduped repeat spent a number').toBe(1);
  });

  it('does not typecheck a duration passed in at the call site (AC3 c5f2b73ab9f9)', () => {
    // AC3's other half, which no runtime assertion can make: dwell is a
    // function of tone resolved in the queue, so `pushToast` accepts no
    // duration field. A call site with an override would be the raw optional
    // prop AC4 exists to remove, handed back through the door.
    // @ts-expect-error dwell comes from the tone, not from the caller
    pushToast({ tone: 'ok', title: 'Saved', duration: 1000 });
    // @ts-expect-error nor under the name the entry carries it as
    pushToast({ tone: 'ok', title: 'Saved again', durationMs: 1000 });
    // Both are rejected by the compiler and harmless at runtime; the assertion
    // is that they ran, so a reader does not read two `@ts-expect-error`s as
    // dead code.
    expect(getSnapshot().length).toBeGreaterThanOrEqual(0);
  });
});
