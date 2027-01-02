/**
 * `ToastHost` as a DOM — R2's render half, R3, R5, R7's copy, R11 and R12(a).
 *
 * Everything here is something a jsdom tree can actually answer. The three
 * criteria written as *measurements* (AC10's anchored-opposite edge, AC11's
 * bounding box, AC12's computed opacity) are observed one layer in — a stubbed
 * rect in `heightRatchet.test.tsx`, same-element/same-index below, and the
 * stylesheet as subject in `toastContract.test.ts`. jsdom loads no stylesheet
 * and runs no layout, so the geometry itself is a real-browser check and is
 * owed by `lor-what-new-64`. **A later stage must not report an assertion from
 * this file as proof of an appearance.**
 *
 * ## The store is module-level, so the host is not the only thing being reset
 *
 * `clearToasts()` before each case. Without it the cap (4) silently truncates
 * the next case's fixtures and the failure reads as a render bug.
 *
 * ## Why the phone break is driven by `window.innerWidth` and a resize event
 *
 * `useScreenSize` caches per boundary crossing and drops its cache when the
 * last subscriber leaves (`ts/src/flex/useScreenSize.ts:88-99`), so the width
 * must be set *before* the render that reads it, and changed with a dispatched
 * `resize` inside `act`. That is the idiom at `tests/flex.test.tsx:34-46`.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ClassifiedFailure } from '../src/controls/classifyFailure';
import { ToastHost } from '../src/controls/ToastHost';
import { clearToasts, getSnapshot, pushToast } from '../src/controls/toastStore';
import { tokenSpecs } from '../src/tokens';

const ORIGINAL_WIDTH = window.innerWidth;

/**
 * How long the leaving ghost is held, derived the same way the host derives it.
 *
 * Derived here rather than imported from `ToastHost` on purpose: AC1 requires
 * `toastHost.test.tsx:145-156` to stay green, and a named import of a constant
 * the host has not grown yet fails the whole module at load, taking that case
 * with it. The assertion that the host's own constant equals this number — the
 * one that catches a host holding a literal — lives in `toastAnnounce.test.tsx`
 * and `toastContract.test.ts`.
 */
const TOAST_EXIT_MS = Math.round(
  tokenSpecs.tFast.value.trim().endsWith('ms')
    ? Number.parseFloat(tokenSpecs.tFast.value)
    : Number.parseFloat(tokenSpecs.tFast.value) * 1000,
);

/** Set the viewport before a render; `resizeTo` changes it after one. */
function viewport(width: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
}

function resizeTo(width: number): void {
  act(() => {
    viewport(width);
    window.dispatchEvent(new Event('resize'));
  });
}

const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

/** The host's root, asserted to exist so every later query reads a real node. */
function hostRoot(container: HTMLElement): HTMLElement {
  const root = container.querySelector<HTMLElement>('.le-toast-host');
  expect(root, 'no .le-toast-host in the tree').toBeTruthy();
  return root!;
}

beforeEach(() => {
  clearToasts();
  viewport(1280);
});

afterEach(() => {
  viewport(ORIGINAL_WIDTH);
});

// ── R1's second half — a tree that mounts later renders what was pushed ─

describe('a tree that mounts after the push still renders it (R1, AC1 e53d4209ac4d)', () => {
  it('renders a toast enqueued before the host existed', () => {
    pushToast(failure({ title: 'Launch failed' }));
    render(<ToastHost />);
    expect(screen.getByText('Launch failed')).toBeInTheDocument();
  });

  it('renders nothing but an empty container when the queue is empty (D9, empty state)', () => {
    const { container } = render(<ToastHost />);
    const root = hostRoot(container);
    expect(root.textContent).toBe('');
    expect(root.querySelectorAll('.le-toast')).toHaveLength(0);
  });

  it('stays mounted while empty rather than unmounting the container', () => {
    // D3: the host stays mounted for layout and for the ratchet. If it
    // unmounted, the assertion above would pass by the container being absent.
    const { container } = render(<ToastHost />);
    expect(container.querySelector('.le-toast-host')).toBeTruthy();
  });
});

// ── R2's render half — a repeat remounts no DOM node ──────────────────

describe('a deduped repeat remounts no DOM node (R2, AC2 9b33ca312877)', () => {
  it('keeps the same element across a repeat', () => {
    pushToast(failure());
    const { container } = render(<ToastHost />);
    const before = container.querySelector('.le-toast');
    expect(before).toBeTruthy();

    act(() => {
      pushToast(failure());
    });

    const after = container.querySelector('.le-toast');
    expect(after, 'the toast element was replaced; a repeat must keep its id').toBe(before);
    expect(container.querySelectorAll('.le-toast')).toHaveLength(1);
  });

  it('changes no rendered text across a repeat', () => {
    // D4's whole point: because the text is in the dedupe key, a repeat cannot
    // change text in place, so the implicit `aria-atomic=true` has nothing to
    // re-announce in full.
    pushToast(failure());
    const { container } = render(<ToastHost />);
    const text = hostRoot(container).textContent;
    act(() => {
      pushToast(failure());
    });
    expect(hostRoot(container).textContent).toBe(text);
  });

  it('renders at most four toasts', () => {
    for (let index = 0; index < 6; index += 1) pushToast(failure({ title: `Failure ${index}` }));
    const { container } = render(<ToastHost />);
    expect(container.querySelectorAll('.le-toast')).toHaveLength(4);
  });
});

// ── R3 — announcement, roles, focus ───────────────────────────────────

describe('toasts are announced, and the host is not a live region (R3, AC3 6b484b808d1f)', () => {
  it('announces a warn or crit toast from the assertive region and the rest from the polite one', () => {
    // Rewritten by lor-what-new-133 AC2 (3aae96e9aa0d), not deleted: the
    // urgency each tone announces at is still the assertion, and it still has
    // exactly two branches. What moved is WHERE the urgency lives. The role
    // used to sit on the toast element itself, which meant the live region was
    // created at the same moment as its content — unreliably announced — and
    // meant a hosted toast inside any container region nested two of them. The
    // role now sits on one of two pre-mounted sibling regions and the hosted
    // toast carries none, so the tone picks a region instead of an attribute.
    // Settled on operator question a2c45c14. The full routing table, over all
    // four tones and all fifteen classified kinds, is in `toastAnnounce.test.tsx`.
    pushToast(failure({ kind: 'server_fault', title: 'Launch failed' }));
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);

    // `server_fault` is a crit kind; the notice is `ok`.
    const loud = screen.getByText('Launch failed').closest('.le-toast-host__region');
    const calm = screen.getByText('Saved').closest('.le-toast-host__region');
    expect(loud, 'the crit toast renders in no region at all').toBeTruthy();
    expect(calm, 'the ok notice renders in no region at all').toBeTruthy();
    expect(loud).toHaveAttribute('role', 'alert');
    expect(loud).toHaveAttribute('aria-live', 'assertive');
    expect(calm).toHaveAttribute('role', 'status');
    expect(calm).toHaveAttribute('aria-live', 'polite');
    expect(loud, 'both toasts landed in one region; the tone chose nothing').not.toBe(calm);

    // And the toast elements themselves announce nothing, so the two regions
    // are the only live regions in the tree.
    for (const toast of container.querySelectorAll('.le-toast')) {
      expect(toast.getAttribute('role'), 'a hosted toast still announces itself').toBeNull();
    }
  });

  it('gives the host root no aria-live and no role', () => {
    // `role=status` already carries an implicit `aria-live=polite` and
    // `aria-atomic=true`, so a host region nests N live regions inside one —
    // and an implementation that resolves politeness from the outer region
    // DOWNGRADES a crit toast's assertive announcement.
    pushToast(failure());
    const { container } = render(<ToastHost />);
    const root = hostRoot(container);
    expect(root.getAttribute('aria-live')).toBeNull();
    expect(root.getAttribute('role')).toBeNull();
    expect(root.getAttribute('aria-atomic')).toBeNull();
  });

  it('never moves focus when a toast arrives', () => {
    // WAI-ARIA APG, Alert Pattern: an alert "must not affect keyboard focus".
    // A toast that stole focus would take the keyboard out of a half-typed
    // launch form.
    const { container } = render(
      <div>
        <button type="button">Launch</button>
        <ToastHost />
      </div>,
    );
    const launch = container.querySelector('button')!;
    act(() => launch.focus());
    expect(document.activeElement).toBe(launch);

    act(() => {
      pushToast(failure());
    });
    expect(document.activeElement, 'the arriving toast took focus').toBe(launch);
  });

  it('dismisses the toast focus is inside when Escape is pressed', () => {
    // Rewritten by lor-what-new-133 AC6 (9572d6fdacd4): the dismissal now
    // leaves through a ghost step, so the node outlives `dismissToast` by
    // `TOAST_EXIT_MS` and "gone" is two observations rather than one. The
    // queue is the statement about the dismissal; the DOM is the statement
    // about the exit. Counting nodes alone would now read a correct host as
    // broken, and loosening this to "the entry left the queue" would stop
    // asserting that the node ever goes away.
    vi.useFakeTimers();
    try {
      pushToast(failure());
      const { container } = render(<ToastHost />);
      const close = container.querySelector<HTMLButtonElement>('.le-toast__close')!;
      act(() => close.focus());
      fireEvent.keyDown(close, { key: 'Escape' });
      expect(getSnapshot(), 'Escape did not dismiss the toast').toHaveLength(0);
      act(() => {
        vi.advanceTimersByTime(TOAST_EXIT_MS);
      });
      expect(container.querySelectorAll('.le-toast')).toHaveLength(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not swallow Escape when focus is elsewhere', () => {
    // The host must not hijack the application's Escape: a dialog behind it
    // would stop closing.
    pushToast(failure());
    const { container } = render(
      <div>
        <button type="button">Launch</button>
        <ToastHost />
      </div>,
    );
    const launch = container.querySelector('button')!;
    act(() => launch.focus());
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    launch.dispatchEvent(event);
    expect(container.querySelectorAll('.le-toast'), 'Escape outside the host dismissed a toast').toHaveLength(
      1,
    );
    expect(event.defaultPrevented, 'the host called preventDefault on somebody else’s Escape').toBe(
      false,
    );
  });

  it('moves focus to the next toast’s dismiss control on keyboard dismissal', () => {
    pushToast(failure({ title: 'First' }));
    pushToast(failure({ title: 'Second' }));
    const { container } = render(<ToastHost />);
    const [first, second] = [...container.querySelectorAll<HTMLButtonElement>('.le-toast__close')];
    act(() => first.focus());
    fireEvent.keyDown(first, { key: 'Escape' });
    expect(document.activeElement).toBe(second);
  });

  it('returns focus to where it was before focus entered the host, when no toast is left', () => {
    pushToast(failure());
    const { container } = render(
      <div>
        <button type="button">Launch</button>
        <ToastHost />
      </div>,
    );
    const launch = container.querySelector<HTMLButtonElement>('button')!;
    act(() => launch.focus());
    const close = container.querySelector<HTMLButtonElement>('.le-toast__close')!;
    act(() => close.focus());
    fireEvent.keyDown(close, { key: 'Escape' });
    expect(document.activeElement).toBe(launch);
  });

  it('traps nothing — Tab is not intercepted', () => {
    // A toast is not a dialog, and trapping focus in a transient alert is how
    // an operator loses their place. Asserted as the absence of a handler that
    // cancels the event rather than by simulating browser focus movement,
    // which jsdom does not do for Tab.
    pushToast(failure());
    const { container } = render(<ToastHost />);
    const close = container.querySelector<HTMLButtonElement>('.le-toast__close')!;
    act(() => close.focus());
    const event = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    close.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
  });
});

// ── R5 — structured actions, and no action without a handler ──────────

describe('the remedy travels as a structured action (R5, AC5 4bfaf8ac753e)', () => {
  it('renders the action’s own control and calls its handler', () => {
    const run = vi.fn();
    pushToast(failure({ kind: 'server_fault', actions: [{ label: 'Retry', run }] }));
    render(<ToastHost />);
    const button = screen.getByRole('button', { name: 'Retry' });
    expect(button).toHaveClass('le-toast__action');
    fireEvent.click(button);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('renders no button at all when no handler was supplied — absent, not disabled', () => {
    // D8. A control that fixes nothing inverts AC5: it is a sentence telling
    // the user to go and find it, wearing a button's clothes. The kit has no
    // router, no auth and no session, so `auth_expired` → Sign in has no
    // destination it can reach; the consumer owns it.
    pushToast(failure({ kind: 'auth_expired', actions: [] }));
    const { container } = render(<ToastHost />);
    expect(container.querySelectorAll('.le-toast__action')).toHaveLength(0);
    expect(container.querySelectorAll('.le-toast__action[disabled]')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: 'Sign in' })).toBeNull();
  });

  it('renders exactly one control, not one per offered action', () => {
    pushToast(
      failure({ kind: 'server_fault', actions: [{ label: 'Retry', run: () => undefined }] }),
    );
    const { container } = render(<ToastHost />);
    expect(container.querySelectorAll('.le-toast__action')).toHaveLength(1);
  });

  it('renders at most one primary action per toast (5b)', () => {
    // The enumerated half of 5b is in `toastClassify.test.ts`: the kit's own
    // tables offer one action per kind, so it cannot produce two. This is the
    // render-level guard for a consumer-built pair.
    pushToast(
      failure({
        actions: [
          { label: 'Retry', run: () => undefined, primary: true },
          { label: 'Reload', run: () => undefined, primary: true },
        ],
      }),
    );
    const { container } = render(<ToastHost />);
    expect(
      container.querySelectorAll('.le-toast__action--primary').length,
      'two primary actions rendered; one surface, one primary',
    ).toBeLessThanOrEqual(1);
  });

  it('keeps the dismiss control out of the actions list', () => {
    // The distinction that makes D2 cheap: a toast whose only control is the ×
    // is still eligible for a timer, so the rule withholds a timer exactly
    // when there is a remedy to lose.
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    expect(container.querySelectorAll('.le-toast__close')).toHaveLength(1);
    expect(container.querySelectorAll('.le-toast__action')).toHaveLength(0);
  });
});

// ── R11 — a replacement keeps the same slot, index and class ──────────

describe('a control that replaces another keeps its position (R11, AC11 46989eff99ac)', () => {
  /** A `run` that never settles, so the in-flight state is observable. */
  const neverSettles = () => new Promise<void>(() => undefined);

  it('renders the replacement into the same slot, at the same index, with the same class', () => {
    pushToast(failure({ actions: [{ label: 'Retry', run: neverSettles, primary: true }] }));
    const { container } = render(<ToastHost />);
    const before = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    const slot = before.parentElement!;
    const index = [...slot.children].indexOf(before);
    const className = before.className;

    fireEvent.click(before);

    const after = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    expect(after.parentElement, 'the replacement moved to a different slot element').toBe(slot);
    expect([...slot.children].indexOf(after), 'the replacement moved to a different index').toBe(
      index,
    );
    expect(after.className, 'the replacement carries a different class').toBe(className);
  });

  it('disables the in-flight control rather than only relabelling it', async () => {
    // Disabled, not merely re-labelled: that is what stops a second click, and
    // `aria-disabled` alone would not.
    pushToast(failure({ actions: [{ label: 'Retry', run: neverSettles }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    await waitFor(() => {
      expect(container.querySelector<HTMLButtonElement>('.le-toast__action')!).toBeDisabled();
    });
    expect(container.querySelector('.le-toast__action')!.textContent).toBe('Retrying…');
  });

  it('runs the handler once however many times it is clicked', () => {
    const run = vi.fn(neverSettles);
    pushToast(failure({ actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);
    const button = container.querySelector<HTMLButtonElement>('.le-toast__action')!;
    fireEvent.click(button);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('leaves the dismiss control enabled while a retry is in flight', () => {
    // D9, and the reason R11's risk note exists: a test that disabled the
    // whole footer would pass the criterion above while breaking this one. An
    // operator must be able to walk away from a retry they regret.
    pushToast(failure({ actions: [{ label: 'Retry', run: neverSettles }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    expect(container.querySelector<HTMLButtonElement>('.le-toast__close')!).toBeEnabled();
  });

  it('keeps the original toast when the remedy itself fails (D9, error state)', async () => {
    // The remedy failing is not evidence the first failure went away.
    const run = vi.fn(() => Promise.reject(new Error('still broken')));
    pushToast(failure({ title: 'Launch failed', actions: [{ label: 'Retry', run }] }));
    const { container } = render(<ToastHost />);
    fireEvent.click(container.querySelector<HTMLButtonElement>('.le-toast__action')!);
    await waitFor(() => expect(run).toHaveBeenCalled());
    await waitFor(() => {
      expect(screen.getByText('Launch failed')).toBeInTheDocument();
    });
    expect(container.querySelectorAll('.le-toast').length).toBeGreaterThanOrEqual(1);
  });
});

// ── R7's copy half — the hint, and nothing when it is absent ──────────

describe('the retry hint renders as static copy (R7d, AC7 30b914b5175a)', () => {
  it('rounds up to the minute above ninety seconds', () => {
    pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds: 120 } }));
    render(<ToastHost />);
    expect(screen.getByText(/Try again in 2 minutes\./)).toBeInTheDocument();
  });

  it('states seconds at or below ninety', () => {
    pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds: 30 } }));
    render(<ToastHost />);
    expect(screen.getByText(/Try again in 30 seconds\./)).toBeInTheDocument();
  });

  it('renders nothing when the hint is absent — no "try again later" filler', () => {
    pushToast(failure({ kind: 'rate_limited' }));
    const { container } = render(<ToastHost />);
    expect(hostRoot(container).textContent).not.toMatch(/Try again/i);
  });

  it('does not tick — the copy is static', () => {
    // A countdown implies a toast that leaves when it reaches zero, which D2
    // has decided it does not, and a ticking number is ambient motion in a
    // sticky corner-anchored alert.
    vi.useFakeTimers();
    try {
      pushToast(failure({ kind: 'rate_limited', retryAfter: { seconds: 120 } }));
      const { container } = render(<ToastHost />);
      const text = hostRoot(container).textContent;
      act(() => {
        vi.advanceTimersByTime(60_000);
      });
      expect(hostRoot(container).textContent).toBe(text);
    } finally {
      vi.useRealTimers();
    }
  });
});

// ── R12(a) — the phone break is a class, read in TS ───────────────────

describe('the phone break is a class off useScreenSize, never a media query (R12a, AC12 1e73f295de09)', () => {
  it('carries le-toast-host--phone below the break', () => {
    viewport(500);
    const { container } = render(<ToastHost />);
    expect(hostRoot(container)).toHaveClass('le-toast-host--phone');
  });

  it('does not carry it above the break', () => {
    viewport(1280);
    const { container } = render(<ToastHost />);
    expect(hostRoot(container)).not.toHaveClass('le-toast-host--phone');
  });

  it('flips at 768, which is SCREEN_SIZE_MAX_WIDTH.sm', () => {
    // `SCREEN_SIZE_MAX_WIDTH` states UPPER bounds, so 768 is inside `sm` and
    // 769 is the first width that is not a phone. Asserted at both sides of
    // the boundary rather than at one, because an off-by-one here is a class
    // that never appears on the widest phone there is.
    viewport(768);
    const { container } = render(<ToastHost />);
    expect(hostRoot(container)).toHaveClass('le-toast-host--phone');
    resizeTo(769);
    expect(hostRoot(container)).not.toHaveClass('le-toast-host--phone');
  });

  it('follows a resize that crosses the break', () => {
    viewport(1280);
    const { container } = render(<ToastHost />);
    expect(hostRoot(container)).not.toHaveClass('le-toast-host--phone');
    resizeTo(420);
    expect(hostRoot(container)).toHaveClass('le-toast-host--phone');
  });

  it('sets the bottom-chrome custom property from the prop, inline', () => {
    // `var(--le-toast-bottom-chrome, 88px)` rather than a new entry in
    // `tokens/specs.ts`: only the consumer knows how tall its own bottom
    // chrome is, and three siblings claim that file.
    const { container } = render(<ToastHost bottomChrome={120} />);
    expect(hostRoot(container).style.getPropertyValue('--le-toast-bottom-chrome')).toBe('120px');
  });

  it('sets no bottom-chrome property when the prop is absent, leaving the CSS fallback', () => {
    const { container } = render(<ToastHost />);
    expect(hostRoot(container).style.getPropertyValue('--le-toast-bottom-chrome')).toBe('');
  });

  it('takes its stacking order from LAYERS.notification, applied inline', () => {
    const { container } = render(<ToastHost />);
    expect(hostRoot(container).style.zIndex).toBe('20000');
  });
});

// ── The duplicate-mount guard ─────────────────────────────────────────

describe('a second host does not double every toast (D12)', () => {
  it('renders the queue once when two hosts are mounted', () => {
    // `InstancesPanel` defaults `toastHost` to true so a panel used standalone
    // reports its failures with nothing wired; the guard is what makes an
    // application's own root host safe beside it.
    pushToast(failure());
    const { container } = render(
      <div>
        <ToastHost />
        <ToastHost />
      </div>,
    );
    expect(container.querySelectorAll('.le-toast')).toHaveLength(1);
  });

  it('keeps rendering after the first host unmounts', () => {
    pushToast(failure());
    const first = render(<ToastHost />);
    const second = render(<ToastHost />);
    first.unmount();
    expect(getSnapshot()).toHaveLength(1);
    expect(second.container.querySelectorAll('.le-toast')).toHaveLength(1);
  });
});
