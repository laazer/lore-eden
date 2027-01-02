/**
 * `ToastHost` as a DOM, attacked by someone who has read its tests.
 *
 * `toastHost.test.tsx` drives R3, R5, R11 and R12(a) as they are written.
 * This file is the defects that survive it. Eight shapes:
 *
 * 1. **D2 is unit-tested and never driven through the host.** `durationFor`
 *    has four cases in `toastClassify.test.ts`; nothing asserts the host
 *    *uses* it. A host that passes `duration` straight from a tone table, or
 *    omits it entirely, passes every existing case — and the first is the
 *    WCAG SC 2.2.1 failure D2 exists to prevent, while the second makes every
 *    `ok` notice permanent.
 * 2. **A timer may be keyed on a position rather than on a toast.** With two
 *    toasts of the same duration pushed a second apart, an index-keyed
 *    timeout dismisses the wrong one and then the wrong one again.
 * 3. **React keys may be indices.** AC2's promise that a repeat remounts
 *    nothing is tested with one toast in the queue, where index 0 and the id
 *    agree. An eviction is where they stop agreeing, and index keys remount
 *    every survivor — taking the text out from under a pointer mid-selection,
 *    which is the harm AC2 names.
 * 4. **The duplicate-mount guard is a module-level latch.** Nothing mounts a
 *    host under `StrictMode`, whose double-invoked effects make a counting
 *    guard believe two hosts exist and render none; and nothing unmounts
 *    *every* host, which is where a latch that is never released leaves an
 *    application with no toasts for the rest of its session.
 * 5. **Roles are checked on two tones of four.** Enumerating the table is what
 *    catches a future kind whose tone makes it an `alert` and whose toast says
 *    `status`.
 * 6. **A remedy may throw synchronously.** Every in-flight case uses a promise.
 *    An `onClick` that throws synchronously in React 18 unmounts the whole
 *    tree through the nearest error boundary — the toast, the host, and the
 *    page's own state with it.
 * 7. **The in-flight control may never come back.** D9 says the original toast
 *    stays when the remedy fails; it does not say the control is usable again,
 *    and a control stuck on the disabled "Retrying…" label makes the remedy
 *    single-shot with no way to see that it is.
 * 8. **Zero is a value.** `bottomChrome={0}` is a consumer saying it has no
 *    bottom chrome, and a falsy check turns that into 88px of dead inset.
 *
 * Every case is deterministic: fake timers where time matters, fixed widths,
 * no randomness.
 */

import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ClassifiedFailure } from '../src/controls/classifyFailure';
import { durationFor } from '../src/controls/classifyFailure';
import { TOAST_ERROR_KINDS, type ToastErrorKind } from '../src/controls/toastErrorKinds';
import { ToastHost } from '../src/controls/ToastHost';
import { MAX_TOASTS, clearToasts, getSnapshot, pushToast } from '../src/controls/toastStore';
import { tokenSpecs } from '../src/tokens';

const ORIGINAL_WIDTH = window.innerWidth;

/**
 * How long the leaving ghost is held — lor-what-new-133 AC6 (9572d6fdacd4).
 *
 * Every "the toast is gone" assertion below now has two halves: the entry left
 * the queue, and the node left the tree one exit later. Derived from the token
 * rather than imported from `ToastHost`, so this file still loads before the
 * host grows its constant; the assertion that the host's own number equals this
 * one lives in `toastAnnounce.test.tsx`.
 */
const TOAST_EXIT_MS = Math.round(
  tokenSpecs.tFast.value.trim().endsWith('ms')
    ? Number.parseFloat(tokenSpecs.tFast.value)
    : Number.parseFloat(tokenSpecs.tFast.value) * 1000,
);

/** Run the exit out, so a node that is only a ghost has unmounted. */
function flushExit(): void {
  act(() => {
    vi.advanceTimersByTime(TOAST_EXIT_MS);
  });
}

function viewport(width: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
}

const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

const kindNames = (): ToastErrorKind[] => Object.keys(TOAST_ERROR_KINDS) as ToastErrorKind[];

function hostRoot(container: HTMLElement): HTMLElement {
  const root = container.querySelector<HTMLElement>('.le-toast-host');
  expect(root, 'no .le-toast-host in the tree').toBeTruthy();
  return root!;
}

const toasts = (container: HTMLElement): HTMLElement[] => [
  ...container.querySelectorAll<HTMLElement>('.le-toast'),
];

beforeEach(() => {
  clearToasts();
  viewport(1280);
});

afterEach(() => {
  viewport(ORIGINAL_WIDTH);
});

// ── 1. The host honours durationFor, for every kind ───────────────────

describe('the host withdraws a toast exactly when durationFor says (D2, AC5 4bfaf8ac753e)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** A long advance for the sticky cases — ten minutes of nothing happening. */
  const FOREVER = 600_000;

  it('expires every kind that carries no remedy at its own duration, and no sooner', () => {
    // Enumerated over the table rather than over two sample kinds: the defect
    // this exists to stop is a *future* kind whose tone makes it sticky and
    // whose toast is given a timer anyway, or the reverse.
    const early: string[] = [];
    const late: string[] = [];
    for (const kind of kindNames()) {
      clearToasts();
      const expected = durationFor({ tone: TOAST_ERROR_KINDS[kind].tone, actions: [] });
      pushToast(failure({ kind, title: `Failure ${kind}` }));
      const view = render(<ToastHost />);

      if (expected === undefined) {
        act(() => {
          vi.advanceTimersByTime(FOREVER);
        });
        if (toasts(view.container).length === 0) early.push(`${kind} (sticky) left on a timer`);
      } else {
        act(() => {
          vi.advanceTimersByTime(expected - 1);
        });
        if (toasts(view.container).length === 0) early.push(`${kind} left before ${expected}ms`);
        act(() => {
          vi.advanceTimersByTime(2);
        });
        // The dismissal is the QUEUE losing the entry. The node outlives it by
        // one exit step (AC6), so counting nodes two milliseconds after the
        // deadline would read a correct host as a late one.
        if (getSnapshot().length !== 0) late.push(`${kind} outstayed ${expected}ms`);
        flushExit();
        if (toasts(view.container).length !== 0) late.push(`${kind} never unmounted its ghost`);
      }
      view.unmount();
    }
    expect(early).toEqual([]);
    expect(late).toEqual([]);
  });

  it('never expires a toast that carries a remedy, whatever its tone', () => {
    // D2's whole argument: withdrawing the only control for a remedy on a
    // timer is a Level A failure of WCAG SC 2.2.1, and tone is the wrong axis.
    const offenders: string[] = [];
    for (const kind of kindNames()) {
      clearToasts();
      pushToast(
        failure({ kind, title: `Failure ${kind}`, actions: [{ label: 'Retry', run: () => undefined }] }),
      );
      const view = render(<ToastHost />);
      act(() => {
        vi.advanceTimersByTime(FOREVER);
      });
      if (toasts(view.container).length === 0) offenders.push(kind);
      view.unmount();
    }
    expect(offenders, 'a toast carrying a remedy was withdrawn on a timer').toEqual([]);
  });

  it('expires an ok notice and a neutral notice at their own durations', () => {
    // The notice path, which no existing render case takes through a timer.
    for (const [tone, duration] of [
      ['ok', 4000],
      ['neutral', 5000],
    ] as const) {
      clearToasts();
      pushToast({ tone, title: `Saved ${tone}` });
      const view = render(<ToastHost />);
      act(() => {
        vi.advanceTimersByTime(duration - 1);
      });
      expect(toasts(view.container), `the ${tone} notice left early`).toHaveLength(1);
      act(() => {
        vi.advanceTimersByTime(2);
      });
      expect(getSnapshot(), `the ${tone} notice outstayed ${duration}ms`).toHaveLength(0);
      flushExit();
      expect(toasts(view.container), `the ${tone} notice left a ghost behind`).toHaveLength(0);
      view.unmount();
    }
  });

  it('times each toast from its own arrival, not from the queue’s', () => {
    // An index-keyed or queue-keyed timeout dismisses the wrong toast: here
    // the second arrives a second late, so at t=4000 the first is due and the
    // second has a second left.
    pushToast({ tone: 'ok', title: 'First' });
    render(<ToastHost />);
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    act(() => {
      pushToast({ tone: 'ok', title: 'Second' });
    });

    act(() => {
      vi.advanceTimersByTime(3001);
    });
    // Read off the queue rather than the DOM: at t=4001 the first toast has
    // been dismissed and its node is a ghost for one more exit step (AC6), so
    // `queryByText` still finds it and would read a correct host as a late one.
    expect(
      getSnapshot().map((entry) => entry.title),
      'the first toast outstayed its duration, or its timer took the second one',
    ).toEqual(['Second']);
    expect(screen.getByText('Second')).toBeInTheDocument();
    flushExit();
    expect(screen.queryByText('First'), 'the first toast’s ghost never unmounted').toBeNull();

    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(getSnapshot(), 'the second toast outstayed its own duration').toHaveLength(0);
    flushExit();
    expect(screen.queryByText('Second')).toBeNull();
  });

  it('does not let a dismissed toast’s timer reach the one that replaced it', () => {
    // Manual dismissal at t=1000, a new toast at t=1000: an uncancelled timer
    // fires at t=4000 and takes a toast that is three seconds young.
    pushToast({ tone: 'ok', title: 'First' });
    const view = render(<ToastHost />);
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    fireEvent.click(view.container.querySelector<HTMLButtonElement>('.le-toast__close')!);
    act(() => {
      pushToast({ tone: 'ok', title: 'Second' });
    });
    act(() => {
      vi.advanceTimersByTime(3001);
    });
    expect(screen.getByText('Second'), 'a dismissed toast’s timer killed its successor').toBeInTheDocument();
  });

  it('does not restart a sticky toast’s life by deduping it', () => {
    // A repeat bumps `revision`, which changes the snapshot. A host that keys
    // its timer on the entry object restarts the countdown on every repeat,
    // and a failure repeating faster than its duration never leaves at all.
    //
    // The repeat is pushed BEFORE each advance, not after. With the push last,
    // the final one lands at t=4500 — by which time the toast has correctly
    // already gone — and appends a new one, which the store is documented to
    // do (`re-pushing a dismissed payload appends it`, in
    // `toastStoreAdversarial.test.ts`). The assertion would then be red for a
    // host that is right. Pushed first, the repeats land at 0, 1500 and 3000
    // and the clock still reaches 4500, so a host that restarts the countdown
    // on a repeat is holding a toast due at 7000 and fails exactly as intended.
    pushToast({ tone: 'ok', title: 'Saved' });
    const view = render(<ToastHost />);
    for (let tick = 0; tick < 3; tick += 1) {
      act(() => {
        pushToast({ tone: 'ok', title: 'Saved' });
      });
      act(() => {
        vi.advanceTimersByTime(1500);
      });
    }
    expect(getSnapshot(), 'a repeat extended the toast past its duration').toHaveLength(0);
    flushExit();
    expect(toasts(view.container), 'the expired toast never unmounted its ghost').toHaveLength(0);
  });
});

// ── 2. React keys are ids, which an eviction is what proves ───────────

describe('a toast keeps its DOM node through an eviction (R2, AC2 9b33ca312877)', () => {
  it('remounts none of the survivors when the fifth distinct toast arrives', () => {
    // With one toast in the queue, index 0 and the id agree, so the existing
    // "same element across a repeat" case cannot see an index key. An
    // eviction is where they stop agreeing: every survivor shifts down one
    // index, and index keys remount all of them.
    for (let index = 0; index < MAX_TOASTS; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const { container } = render(<ToastHost />);
    const before = toasts(container).slice(1);

    act(() => {
      pushToast(failure({ title: 'Overflow' }));
    });

    const after = toasts(container).slice(0, MAX_TOASTS - 1);
    expect(after.length).toBe(before.length);
    for (let index = 0; index < before.length; index += 1) {
      expect(after[index], `survivor ${index} was remounted by the eviction`).toBe(before[index]);
    }
  });

  it('remounts none of the survivors when one in the middle is dismissed', () => {
    // Fake timers for this case alone: the dismissed node is a ghost for one
    // exit step (AC6) and the survivors can only be counted once it has gone,
    // which is not something to spend 120ms of real wall clock on.
    vi.useFakeTimers();
    for (let index = 0; index < 3; index += 1) {
      pushToast(failure({ title: `Failure ${index}` }));
    }
    const { container } = render(<ToastHost />);
    const [first, , third] = toasts(container);

    act(() => {
      fireEvent.click(toasts(container)[1].querySelector<HTMLButtonElement>('.le-toast__close')!);
    });
    // The dismissed node is a ghost for one exit step (AC6), so the survivors
    // are counted once it has gone. Fake timers for this case alone, because
    // the identity assertion is the point and a real 120ms wait is not.
    expect(getSnapshot(), 'the middle toast was not dismissed').toHaveLength(2);
    flushExit();

    const after = toasts(container);
    expect(after).toHaveLength(2);
    expect(after[0], 'the ghost step remounted the toast before it').toBe(first);
    expect(after[1], 'dismissing the middle toast remounted the one after it').toBe(third);
    vi.useRealTimers();
  });

  it('keeps the in-flight control in place when an identical failure repeats', () => {
    // The repeat carries the same payload, so a host that rebuilds its action
    // list from the incoming payload resets the pending state — and the
    // operator's retry silently becomes clickable again mid-flight.
    const run = vi.fn(() => new Promise<void>(() => undefined));
    pushToast(failure({ actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    const inFlight = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    expect(inFlight).toBeDisabled();

    act(() => {
      pushToast(failure({ actions: [{ label: 'Retry', run }] }));
    });

    const after = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    expect(after, 'the repeat remounted the action control').toBe(inFlight);
    expect(after, 'the repeat re-enabled a retry that is still in flight').toBeDisabled();
    expect(run).toHaveBeenCalledTimes(1);
  });
});

// ── 3. The duplicate-mount guard, released and re-entered ─────────────

describe('the duplicate-mount guard releases what it takes (D12)', () => {
  it('renders the queue under StrictMode, whose effects run twice', () => {
    // React 18's StrictMode mounts, unmounts and remounts every effect in
    // development. A guard that counts mounts sees two hosts where there is
    // one, and renders nothing at all — in development only, which is where
    // it is least likely to be noticed and most likely to be blamed on the
    // store.
    pushToast(failure());
    const { container } = render(
      <StrictMode>
        <ToastHost />
      </StrictMode>,
    );
    expect(toasts(container), 'StrictMode’s double mount defeated the guard').toHaveLength(1);
  });

  it('renders again after every host has unmounted', () => {
    // A latch that is never released leaves an application with no toasts for
    // the rest of its session: a route change that unmounts the panel and
    // mounts it again is enough.
    pushToast(failure());
    const first = render(<ToastHost />);
    const second = render(<ToastHost />);
    first.unmount();
    second.unmount();

    const third = render(<ToastHost />);
    expect(toasts(third.container), 'the guard was never released').toHaveLength(1);
  });

  it('hands rendering to the survivor when the rendering host unmounts', () => {
    pushToast(failure());
    const first = render(<ToastHost />);
    const second = render(<ToastHost />);
    const rendering = toasts(first.container).length === 1 ? first : second;
    const other = rendering === first ? second : first;

    rendering.unmount();

    expect(toasts(other.container), 'the surviving host never took over').toHaveLength(1);
    other.unmount();
  });

  it('renders the queue once no matter how many hosts are mounted', () => {
    pushToast(failure());
    const views = [render(<ToastHost />), render(<ToastHost />), render(<ToastHost />)];
    const rendered = views.reduce((total, view) => total + toasts(view.container).length, 0);
    expect(rendered).toBe(1);
    for (const view of views) view.unmount();
  });
});

// ── 4. Roles, enumerated over the table ───────────────────────────────

describe('every kind announces at the urgency its tone declares (R3, AC3 6b484b808d1f)', () => {
  it('renders exactly the warn and crit kinds in the region that interrupts', () => {
    // Rewritten by lor-what-new-133 AC2 (3aae96e9aa0d), not deleted: still one
    // assertion per kind over the whole table, still the same two branches, and
    // still the defect it was written for — a FUTURE kind whose tone makes it
    // an interruption and whose markup says otherwise. What changed is that the
    // urgency now lives on one of two pre-mounted sibling regions rather than
    // on the toast element, because a region created with its content is
    // unreliably announced and a toast keeping its role inside one nests two.
    const wrong: string[] = [];
    for (const kind of kindNames()) {
      clearToasts();
      const tone = TOAST_ERROR_KINDS[kind].tone;
      const expected = tone === 'warn' || tone === 'crit' ? 'alert' : 'status';
      pushToast(failure({ kind, title: `Failure ${kind}` }));
      const view = render(<ToastHost />);
      const region = toasts(view.container)[0]?.closest('.le-toast-host__region');
      const role = region?.getAttribute('role');
      if (role !== expected) wrong.push(`${kind} (${tone}): region role=${role}, expected ${expected}`);
      const live = region?.getAttribute('aria-live');
      const politeness = expected === 'alert' ? 'assertive' : 'polite';
      if (live !== politeness) wrong.push(`${kind} (${tone}): aria-live=${live}, expected ${politeness}`);
      view.unmount();
    }
    expect(wrong).toEqual([]);
  });

  it('control: the table declares both an alert tone and a polite one', () => {
    // Over a table where every kind were crit, the enumeration above would be
    // green for one branch.
    const tones = new Set(kindNames().map((kind) => TOAST_ERROR_KINDS[kind].tone));
    expect([...tones].some((tone) => tone === 'warn' || tone === 'crit')).toBe(true);
    expect([...tones].some((tone) => tone !== 'warn' && tone !== 'crit')).toBe(true);
  });

  it('puts the live-region attribute on the two regions and nowhere else', () => {
    // The blanket sweep this used to run — "no `[aria-live]` anywhere under the
    // host" — became false the moment AC1 put two of them there on purpose.
    // It is narrowed rather than removed, because what it was actually guarding
    // is still live: a THIRD live region, or one on a wrapper between a region
    // and its toast, nests them exactly as badly as one on the root did. The
    // sweep is now over the two regions the criterion names.
    pushToast(failure());
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    const live = [...container.querySelectorAll<HTMLElement>('[aria-live]')];
    expect(
      live.map((node) => node.className),
      'a live region appeared somewhere other than the two the host pre-mounts',
    ).toEqual(['le-toast-host__region le-toast-host__region--polite', 'le-toast-host__region le-toast-host__region--assertive']);
    // And nothing inside either of them announces on its own account.
    for (const region of live) {
      expect(
        [...region.querySelectorAll('[aria-live], [role="status"], [role="alert"]')].map(
          (node) => node.className,
        ),
        'a live region is nested inside a live region',
      ).toEqual([]);
    }
  });

  it('dismisses the toast focus is inside when Escape comes from its action', () => {
    // The existing case presses Escape on the dismiss control. The action
    // button is the other focusable thing in a toast, and a handler bound to
    // the close button alone leaves Escape dead exactly where an operator who
    // has just read a remedy is standing.
    pushToast(failure({ actions: [{ label: 'Retry', run: () => undefined }] }));
    const { container } = render(<ToastHost />);
    const action = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    act(() => action.focus());
    fireEvent.keyDown(action, { key: 'Escape' });
    // The queue is the statement about the dismissal; the node leaves one exit
    // step later (AC6) and this case has no fake timers, so the DOM half is
    // asserted where the exit is driven — `toastAnnounce.test.tsx`.
    expect(getSnapshot(), 'Escape from the action button dismissed nothing').toHaveLength(0);
  });
});

// ── 5. A remedy that throws, and one that never comes back ────────────

describe('a remedy failing does not take the surface with it (D9, AC5 4bfaf8ac753e)', () => {
  it('survives a handler that throws synchronously', () => {
    // Every in-flight case in the suite uses a promise. A synchronous throw
    // out of an `onClick` in React 18 propagates to the nearest error boundary
    // and unmounts the tree — the toast, the host, and the page's own state.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const run = vi.fn(() => {
      throw new Error('the remedy exploded');
    });
    pushToast(failure({ title: 'Launch failed', actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);

    expect(() =>
      fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!),
    ).not.toThrow();

    expect(run).toHaveBeenCalledTimes(1);
    expect(hostRoot(container), 'the host unmounted itself').toBeTruthy();
    expect(screen.getByText('Launch failed'), 'the toast went with the remedy').toBeInTheDocument();
    consoleError.mockRestore();
  });

  it('keeps reporting after a handler has thrown', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    pushToast(
      failure({
        title: 'Launch failed',
        actions: [
          {
            label: 'Retry',
            run: () => {
              throw new Error('the remedy exploded');
            },
          },
        ],
      }),
    );
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);

    act(() => {
      pushToast(failure({ title: 'Stop failed' }));
    });
    expect(screen.getByText('Stop failed'), 'the tree stopped rendering new toasts').toBeInTheDocument();
    consoleError.mockRestore();
  });

  it('gives the control back when the remedy rejects', async () => {
    // D9 says the original toast stays when the remedy fails. A control left
    // on the disabled "Retrying…" label makes that remedy single-shot, with
    // nothing on screen saying the retry has finished failing.
    const run = vi.fn(() => Promise.reject(new Error('still broken')));
    pushToast(failure({ title: 'Launch failed', actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);

    await waitFor(() => {
      expect(container.querySelector<HTMLButtonElement>('.le-toast__action')!).toBeEnabled();
    });
    expect(container.querySelector('.le-toast__action')!.textContent).toBe('Retry');

    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    expect(run, 'the remedy could not be attempted a second time').toHaveBeenCalledTimes(2);
  });

  it('gives the control back when a synchronous remedy returns', async () => {
    // `run: () => void` is the documented signature; only the promise form is
    // driven anywhere. A host that waits for a `.then` that never comes
    // leaves a `void` handler's control disabled for the life of the toast.
    const run = vi.fn(() => undefined);
    pushToast(failure({ title: 'Launch failed', actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);

    await waitFor(() => {
      expect(container.querySelector<HTMLButtonElement>('.le-toast__action')!).toBeEnabled();
    });
  });
});

// ── 6. Zero, and the text the host is handed ──────────────────────────

describe('the host treats zero as a value (R12, AC12 1e73f295de09)', () => {
  it('sets the bottom-chrome property to 0px when the consumer says zero', () => {
    // A consumer with no bottom chrome says so with `0`. A falsy check turns
    // that into the 88px fallback, and the stack floats clear of a corner
    // with nothing in it.
    const { container } = render(<ToastHost bottomChrome={0} />);
    expect(
      hostRoot(container).style.getPropertyValue('--le-toast-bottom-chrome'),
      'bottomChrome={0} fell through to the 88px fallback',
    ).toBe('0px');
  });

  it('keeps the phone class correct at the far ends of the range', () => {
    for (const [width, phone] of [
      [1, true],
      [320, true],
      [767, true],
      [768, true],
      [769, false],
      [10_000, false],
    ] as const) {
      clearToasts();
      viewport(width);
      const view = render(<ToastHost />);
      expect(
        hostRoot(view.container).classList.contains('le-toast-host--phone'),
        `at ${width}px the phone class was wrong`,
      ).toBe(phone);
      view.unmount();
    }
  });
});

describe('the host renders the text it is given as text (R3, AC3 6b484b808d1f)', () => {
  it('renders markup in a detail as characters, not as elements', () => {
    // `detail` is an upstream string. The kit renders markdown elsewhere
    // (`react-markdown` is a dependency), so "it is only a toast" is not a
    // reason this cannot happen — and a server-authored sentence is not a
    // trusted template.
    const markup = '<img src=x onerror="document.title=1"> & <b>bold</b>';
    pushToast(failure({ title: 'Launch failed', detail: markup }));
    const { container } = render(<ToastHost />);
    expect(container.querySelector('img'), 'markup in a detail became an element').toBeNull();
    expect(container.querySelector('b')).toBeNull();
    expect(hostRoot(container).textContent).toContain(markup);
  });

  it('renders a long detail whole, with no clamp and no truncation (D11)', () => {
    // D11 measured the worst case at 76 characters and chose not to clamp. The
    // failure mode is a host that clamps in JS — `detail.slice(0, 120)` — which
    // no stylesheet assertion can see.
    const long = 'The server could not start the instance. '.repeat(50).trim();
    pushToast(failure({ detail: long }));
    const { container } = render(<ToastHost />);
    expect(hostRoot(container).textContent).toContain(long);
  });

  it('renders a notice with no message as a title and nothing else', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    expect(hostRoot(container).textContent).toContain('Saved');
    expect(
      container.querySelectorAll('.le-toast__detail'),
      'an empty detail element rendered under the title',
    ).toHaveLength(0);
  });

  it('leaves the store untouched by rendering', () => {
    // The host is a reader. A host that normalises entries as it renders —
    // trimming a title, defaulting an action list — edits a queue a module
    // outside React is still pushing to.
    pushToast(failure({ title: '  Launch failed  ' }));
    const before = JSON.stringify(getSnapshot().map((entry) => entry.title));
    render(<ToastHost />);
    expect(JSON.stringify(getSnapshot().map((entry) => entry.title))).toBe(before);
  });
});

// ── 7. The retry-hint copy, at its boundary ───────────────────────────

describe('the retry hint rounds at ninety seconds (R7d, AC7 30b914b5175a)', () => {
  const copyFor = (seconds: number): string => {
    clearToasts();
    pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds } }));
    const view = render(<ToastHost />);
    const text = hostRoot(view.container).textContent ?? '';
    view.unmount();
    return text;
  };

  it('states seconds at ninety and minutes at ninety-one', () => {
    // "above 90 seconds, rounded up to the minute; at or below, seconds" —
    // the two cases already driven are 30 and 120, neither of which is near
    // the boundary the sentence turns on.
    expect(copyFor(90)).toContain('Try again in 90 seconds.');
    expect(copyFor(91)).toContain('Try again in 2 minutes.');
  });

  it('rounds up rather than down above the boundary', () => {
    expect(copyFor(121)).toContain('Try again in 3 minutes.');
    expect(copyFor(180)).toContain('Try again in 3 minutes.');
  });

  it('renders no arithmetic wreckage for a zero the source actually sent', () => {
    // `{ seconds: 0 }` is a real header value meaning "now". The wording is
    // the design's to choose; what it may not be is the output of a division
    // nobody guarded. This asserts the wreckage, not the copy.
    const text = copyFor(0);
    expect(text, 'a zero-second hint rendered a broken number').not.toMatch(
      /NaN|Infinity|undefined|-\d/,
    );
  });

  it('renders no arithmetic wreckage for the http-date form either', () => {
    // D5 carries the date form unconverted, so the host meets a hint with no
    // `seconds` at all. The copy rule is written in seconds; a host that
    // reaches for `retryAfter.seconds` regardless renders "Try again in NaN
    // minutes." — and the host test's three cases all carry the seconds form.
    clearToasts();
    pushToast(failure({ kind: 'rate_limited', retryAfter: { at: '2026-12-24T10:00:00.000Z' } }));
    const view = render(<ToastHost />);
    const text = hostRoot(view.container).textContent ?? '';
    expect(text, 'the date form rendered as a broken number').not.toMatch(
      /NaN|Infinity|undefined|Invalid Date/,
    );
    view.unmount();
  });
});
