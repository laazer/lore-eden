/**
 * The toast queue, attacked by someone who has read its tests.
 *
 * `toastStore.test.ts` drives R1 and R2 as they are written, and it is the
 * right shape. This file asks the question that leaves: **what does a store
 * that passes every one of those cases and is still wrong look like?** Each
 * case below is a defect a reader can picture, not a variation on an assertion
 * already made, and each is deterministic — no clock, no random input, no
 * ordering the runner chooses.
 *
 * Seven shapes, grouped by the requirement they undercut:
 *
 * 1. **R1 — `getSnapshot()` may hand out the live array.** The existing
 *    stability case asserts the reference does not *change*; nothing asserts
 *    the caller cannot *write through* it. A consumer that sorts the snapshot
 *    for display, or reverses it to render newest-first, silently edits the
 *    real queue, and the next `getSnapshot()` returns the damage with no
 *    notification.
 * 2. **R1 — the snapshot may change with nobody told.** `useSyncExternalStore`
 *    is a contract in both directions: a reference that changes without a
 *    notification tears, and a notification with no change re-renders every
 *    consumer for nothing. Neither direction is asserted, and the second is
 *    where the no-op paths live — `dismissToast('no-such-toast')` has a case
 *    that asserts it does not throw and says nothing about whether it woke
 *    every subscriber in the application.
 * 3. **R1 — the listener Set is iterated while it is being mutated.** A
 *    subscriber that unsubscribes another during a notification, and a toast
 *    pushed *from* a subscriber, are both reachable from one host: React
 *    unsubscribes on unmount, and `InstancesPanel` pushes from a callback.
 *    Nothing in the suite notifies more than one listener at a time.
 * 4. **R2 — the dedupe key may be a concatenation.** `kind + title + detail`
 *    read literally is string addition, and `{title: 'Launch', detail:
 *    'failed'}` then collides with `{title: 'Launchfailed', detail: ''}`. A
 *    separator only moves the collision onto a payload containing the
 *    separator. Every existing dedupe case varies exactly one field, so none
 *    of them can see it.
 * 5. **R2 — the cap is only ever driven one over.** Five pushes cannot tell
 *    "drop the oldest, once per push" from "slice to four at the end", and
 *    cannot see a cap applied before the dedupe rather than after.
 * 6. **R2 — eviction and mid-queue dismissal may renumber the survivors.** The
 *    promise AC2 makes is that a toast keeps its id and its index; both cases
 *    that test it leave the queue otherwise untouched.
 * 7. **Determinism.** The same sequence of pushes must produce the same queue
 *    whatever ran before it, and an id must never come back — which an
 *    index-derived or length-derived id does the moment a full queue is
 *    dismissed from the middle.
 *
 * Nothing here changes what the store is supposed to do. Where a case is
 * stricter than an assertion already landed, the comment says which sentence
 * of the criterion it is reading.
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

const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

/**
 * What one mutation did to the snapshot, and what it told its subscribers.
 *
 * The two halves have to be read together: a change with no notification tears
 * `useSyncExternalStore`, and a notification with no change re-renders every
 * consumer for nothing. Neither is visible from an assertion that only counts
 * entries.
 */
function observe(mutate: () => void): { changed: boolean; notifications: number } {
  const before = getSnapshot();
  let notifications = 0;
  const off = subscribe(() => {
    notifications += 1;
  });
  try {
    mutate();
  } finally {
    off();
  }
  return { changed: getSnapshot() !== before, notifications };
}

beforeEach(() => {
  clearToasts();
});

// ── 1. The snapshot is handed out, so it must not be the live array ───

describe('the snapshot cannot be written through (R1, AC1 e53d4209ac4d)', () => {
  it('ignores an append made to the array a caller was handed', () => {
    // Either answer passes: a frozen array (where the append throws) or a copy
    // the store does not read back. What fails is returning the live array,
    // where a consumer sorting it for display reorders the real queue.
    pushToast(failure({ title: 'First' }));
    const snapshot = getSnapshot() as unknown as unknown[];
    try {
      snapshot.push({ id: 'forged', title: 'Forged' });
    } catch {
      // A frozen snapshot is the other acceptable implementation.
    }
    expect(getSnapshot(), 'the caller appended to the live queue').toHaveLength(1);
  });

  it('ignores a removal made to the array a caller was handed', () => {
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    const snapshot = getSnapshot() as unknown as unknown[];
    try {
      snapshot.splice(0, 1);
    } catch {
      // Frozen, as above.
    }
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['First', 'Second']);
  });

  it('ignores a reorder made to the array a caller was handed', () => {
    // The realistic one: a consumer rendering newest-first calls
    // `getSnapshot().reverse()`, which reverses in place.
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    const snapshot = getSnapshot() as unknown as unknown[];
    try {
      snapshot.reverse();
    } catch {
      // Frozen, as above.
    }
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['First', 'Second']);
  });
});

// ── 2. The snapshot and the notification move together ────────────────

describe('every snapshot change is announced, and nothing else is (R1, AC1 e53d4209ac4d)', () => {
  it('announces a distinct push', () => {
    const { changed, notifications } = observe(() => pushToast(failure({ title: 'First' })));
    expect(changed).toBe(true);
    expect(notifications, 'the snapshot changed with nobody told; React would tear').toBe(1);
  });

  it('announces a deduped repeat, which changes the snapshot by bumping revision', () => {
    // A repeat is not a no-op: `revision` moves, so the snapshot reference
    // moves, so a notification is owed. A store that returns early on a
    // duplicate leaves React holding a snapshot it will never be told about,
    // and the next unrelated push renders a revision nobody announced.
    pushToast(failure());
    const { changed, notifications } = observe(() => pushToast(failure()));
    expect(changed, 'the repeat did not bump revision at all').toBe(true);
    expect(notifications).toBe(1);
  });

  it('says nothing when a dismissal names an id that is not queued', () => {
    // The existing case asserts this does not throw. The defect it cannot see
    // is a store that rebuilds and notifies anyway: every mounted consumer in
    // the application re-renders because a stale timer fired twice.
    pushToast(failure());
    const { changed, notifications } = observe(() => dismissToast('no-such-toast'));
    expect(changed, 'a no-op dismissal rebuilt the snapshot').toBe(false);
    expect(notifications, 'a no-op dismissal woke every subscriber').toBe(0);
  });

  it('says nothing when the queue is cleared and was already empty', () => {
    const { changed, notifications } = observe(() => clearToasts());
    expect(changed).toBe(false);
    expect(notifications).toBe(0);
  });

  it('announces a dismissal that removed something', () => {
    pushToast(failure());
    const [only] = getSnapshot();
    const { changed, notifications } = observe(() => dismissToast(only.id));
    expect(changed).toBe(true);
    expect(notifications).toBe(1);
  });

  it('announces a clear that removed something', () => {
    pushToast(failure());
    const { changed, notifications } = observe(() => clearToasts());
    expect(changed).toBe(true);
    expect(notifications).toBe(1);
  });

  it('announces the push that evicts the oldest exactly once', () => {
    // An eviction announced twice — once for the drop, once for the add —
    // renders the queue in a state it was never in: three toasts.
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const { changed, notifications } = observe(() => pushToast(failure({ title: 'Overflow' })));
    expect(changed).toBe(true);
    expect(notifications, 'the eviction and the insertion were announced separately').toBe(1);
  });
});

// ── 3. The listener Set is mutated while it is being walked ───────────

describe('the listener set survives being mutated during a notification (R1, AC1 e53d4209ac4d)', () => {
  it('does not lose a listener when another unsubscribes mid-notification', () => {
    // Reachable from one host: React unsubscribes on unmount, and an unmount
    // caused by a toast arriving (a panel that hides itself on failure) is
    // exactly this shape.
    const seen: string[] = [];
    let offSecond = (): void => undefined;
    const offFirst = subscribe(() => {
      seen.push('first');
      offSecond();
    });
    offSecond = subscribe(() => {
      seen.push('second');
    });
    const offThird = subscribe(() => {
      seen.push('third');
    });
    try {
      expect(() => pushToast(failure())).not.toThrow();
    } finally {
      offFirst();
      offSecond();
      offThird();
    }
    expect(seen, 'a listener was skipped because another unsubscribed first').toContain('third');
  });

  it('does not call a listener that unsubscribed itself during the same notification', () => {
    let calls = 0;
    let off = (): void => undefined;
    off = subscribe(() => {
      calls += 1;
      off();
    });
    try {
      pushToast(failure({ title: 'First' }));
      pushToast(failure({ title: 'Second' }));
    } finally {
      off();
    }
    expect(calls, 'a listener kept being called after it unsubscribed itself').toBe(1);
  });

  it('terminates when a listener pushes a toast of its own', () => {
    // `InstancesPanel` pushes from a callback, and a consumer reporting a
    // follow-on failure from its subscriber is ordinary. The guard below is
    // the test's, not the store's: a correct store recurses exactly once here,
    // and a store that notifies before it has finished writing leaves the
    // second toast out of the array it was computing.
    let pushed = false;
    const off = subscribe(() => {
      if (pushed) return;
      pushed = true;
      pushToast(failure({ title: 'Follow-on' }));
    });
    try {
      pushToast(failure({ title: 'First' }));
    } finally {
      off();
    }
    expect(
      getSnapshot()
        .map((entry) => entry.title)
        .sort(),
    ).toEqual(['First', 'Follow-on']);
  });

  it('keeps notifying the other listeners when one of them throws', () => {
    // A consumer's listener throwing must not take the queue's other
    // subscribers down with it, and must not surface as `pushToast` throwing
    // inside a fetch helper that has no idea it is talking to a store. The
    // failure is reported rather than swallowed — `ts_no_silent_failures_check`
    // asks exactly that of a catch in this tree.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    let reached = false;
    const offThrower = subscribe(() => {
      throw new Error('listener exploded');
    });
    const offQuiet = subscribe(() => {
      reached = true;
    });
    try {
      expect(() => pushToast(failure())).not.toThrow();
    } finally {
      offThrower();
      offQuiet();
    }
    expect(reached, 'one listener throwing stopped the rest of the fan-out').toBe(true);
    expect(consoleError, 'the thrown listener error was swallowed silently').toHaveBeenCalled();
  });

  it('unsubscribes idempotently', () => {
    let calls = 0;
    const off = subscribe(() => {
      calls += 1;
    });
    off();
    expect(() => off()).not.toThrow();
    pushToast(failure());
    expect(calls).toBe(0);
  });
});

// ── 4. The dedupe key is a key, not a concatenation ───────────────────

describe('the dedupe key cannot be forged by moving text between fields (R2, AC2 9b33ca312877)', () => {
  it('keeps two failures apart when their fields concatenate to the same string', () => {
    // Every existing dedupe case varies exactly one field, so none of them can
    // see this: here both fields differ and the sum does not.
    pushToast(failure({ title: 'Launch', detail: 'failed' }));
    pushToast(failure({ title: 'Launchfailed', detail: '' }));
    expect(getSnapshot(), 'the key is a concatenation with no separator').toHaveLength(2);
  });

  it('keeps two notices apart when their fields concatenate to the same string', () => {
    pushToast({ tone: 'ok', title: 'Saved', message: 'one file' });
    pushToast({ tone: 'ok', title: 'Savedone', message: ' file' });
    expect(getSnapshot()).toHaveLength(2);
  });

  for (const separator of ['|', ':', ' ', '::']) {
    it(`keeps two failures apart when the payload contains ${JSON.stringify(separator)}`, () => {
      // A separator does not fix the collision above, it moves it onto any
      // payload containing the separator — and a detail carrying a colon or a
      // space is the common case, not an exotic one.
      clearToasts();
      pushToast(failure({ title: `a${separator}b`, detail: 'c' }));
      pushToast(failure({ title: 'a', detail: `b${separator}c` }));
      expect(getSnapshot(), 'the separator appears in the payload').toHaveLength(2);
    });
  }

  it('dedupes a repeat whose text happens to contain a separator', () => {
    // The control for the cases above: a key that escapes its separator must
    // still match a genuine repeat, or the fix for the collision has broken
    // the dedupe it was protecting.
    pushToast(failure({ title: 'a|b', detail: 'c: d e' }));
    pushToast(failure({ title: 'a|b', detail: 'c: d e' }));
    expect(getSnapshot()).toHaveLength(1);
  });

  it('keys the empty string as a value rather than as a missing field', () => {
    pushToast(failure({ title: '', detail: 'Something' }));
    pushToast(failure({ title: 'Something', detail: '' }));
    expect(getSnapshot()).toHaveLength(2);
  });
});

// ── 5. The cap, driven further than one over ──────────────────────────

describe('the cap holds under a burst, not only one over (R2, AC2 9b33ca312877)', () => {
  it('keeps exactly the last four of fifty distinct pushes', () => {
    for (let index = 0; index < 50; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    expect(getSnapshot().map((entry) => entry.title)).toEqual([
      'Failure 46',
      'Failure 47',
      'Failure 48',
      'Failure 49',
    ]);
  });

  it('applies the cap after the dedupe, not before it', () => {
    // Four distinct, then a repeat of the newest. A cap applied before the
    // dedupe evicts `Failure 0` to make room for a toast never added.
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    pushToast(failure({ title: `Failure ${MAX_TOASTS - 1}` }));
    expect(getSnapshot().map((entry) => entry.title)).toEqual([
      'Failure 0',
      'Failure 1',
      'Failure 2',
      'Failure 3',
    ]);
  });

  it('leaves the survivors of an eviction holding their own ids and order', () => {
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const before = getSnapshot()
      .slice(1)
      .map((entry) => ({ id: entry.id, title: entry.title }));
    pushToast(failure({ title: 'Overflow' }));
    const after = getSnapshot()
      .slice(0, MAX_TOASTS - 1)
      .map((entry) => ({ id: entry.id, title: entry.title }));
    expect(after, 'the eviction renumbered the toasts that stayed').toEqual(before);
  });

  it('never exceeds the cap however the pushes are interleaved with repeats', () => {
    for (let round = 0; round < 10; round += 1) {
      pushToast(failure({ title: `Failure ${round}` }));
      pushToast(failure({ title: `Failure ${round}` }));
      pushToast({ tone: 'ok', title: `Saved ${round}` });
      expect(getSnapshot().length, `the cap broke on round ${round}`).toBeLessThanOrEqual(
        MAX_TOASTS,
      );
    }
  });
});

// ── 6. A dismissal in the middle of the queue ─────────────────────────

describe('a mid-queue dismissal disturbs nothing else (R2, AC2 9b33ca312877)', () => {
  it('removes only the named toast and leaves the rest in order with their ids', () => {
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const before = getSnapshot();
    const target = before[1];
    const expected = [before[0], before[2], before[3]].map((entry) => ({
      id: entry.id,
      title: entry.title,
      revision: entry.revision,
    }));

    dismissToast(target.id);

    expect(
      getSnapshot().map((entry) => ({
        id: entry.id,
        title: entry.title,
        revision: entry.revision,
      })),
      'dismissing the second toast disturbed the others',
    ).toEqual(expected);
  });

  it('dismisses by id and not by position, when two toasts read alike but for their kind', () => {
    pushToast(failure({ kind: 'conflict', title: 'Same', detail: 'Same' }));
    pushToast(failure({ kind: 'server_fault', title: 'Same', detail: 'Same' }));
    const [, second] = getSnapshot();
    dismissToast(second.id);
    expect(getSnapshot()).toHaveLength(1);
    expect(getSnapshot()[0].kind).toBe('conflict');
  });

  it('re-pushing a dismissed payload appends it rather than restoring its place', () => {
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    const [first] = getSnapshot();
    dismissToast(first.id);
    pushToast(failure({ title: 'First' }));
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['Second', 'First']);
    expect(getSnapshot()[1].id, 'a dismissed toast id came back').not.toBe(first.id);
  });
});

// ── 7. Determinism, and ids that never come back ──────────────────────

describe('the queue is a function of its pushes alone (R2, AC2 9b33ca312877)', () => {
  it('produces the same queue twice from the same sequence', () => {
    const run = (): string[] => {
      clearToasts();
      pushToast(failure({ title: 'First' }));
      pushToast({ tone: 'ok', title: 'Saved' });
      pushToast(failure({ title: 'First' }));
      pushToast(failure({ title: 'Second' }));
      return getSnapshot().map((entry) => `${entry.title}#${entry.revision}`);
    };
    expect(run()).toEqual(run());
  });

  it('never reuses an id after a dismissal from a full queue', () => {
    // Where an index-derived or length-derived id collides: the queue is at
    // the cap, one is dismissed from the middle, and the next push lands on
    // the freed slot.
    const seen = new Set<string>();
    let minted = 0;
    for (let round = 0; round < 20; round += 1) {
      pushToast(failure({ title: `Failure ${round}` }));
      const newest = getSnapshot()[getSnapshot().length - 1];
      minted += 1;
      seen.add(newest.id);
      if (getSnapshot().length === MAX_TOASTS) dismissToast(getSnapshot()[1].id);
    }
    expect(seen.size, 'two different toasts shared an id').toBe(minted);
  });

  it('mints a thousand ids without colliding', () => {
    const ids = new Set<string>();
    for (let index = 0; index < 1000; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
      ids.add(getSnapshot()[getSnapshot().length - 1].id);
    }
    expect(ids.size).toBe(1000);
  });
});
