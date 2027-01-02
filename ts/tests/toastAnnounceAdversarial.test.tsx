/**
 * lor-what-new-133's five deltas, attacked by someone who has read their tests.
 *
 * `toastAnnounce.test.tsx` drives AC1, AC2, AC4, AC6, AC7 and AC8's render half
 * as they are written. This file is the defects that survive it. Measured
 * against the worktree before the implement stage: **16 of that file's 51 cases
 * are green right now**, against a host with no regions, no `announce` prop, no
 * `durationMs` and no ghost at all. Six shapes.
 *
 * 1. **AC6 and AC7 are stated as prohibitions, and a host that implements
 *    nothing obeys every one of them.** "An eviction is not ghosted", "clearing
 *    ghosts nothing", "no leaving class under reduce", "no exit timer under
 *    reduce", "no ghost survives the host" — all five are green today because
 *    there is no ghost to see. Each is rewritten here with its positive control
 *    *inside the same case*, so the measurement cannot be the absence of the
 *    feature.
 * 2. **The keyboard's focus hand-off is resolved across two disagreeing
 *    orders.** `ToastHost.tsx:278-290` takes the index from `getSnapshot()` and
 *    the candidate list from `querySelectorAll('.le-toast__close')`. Both
 *    deltas break the agreement those two lines rest on: a ghost puts a close
 *    control in the DOM that is in no snapshot, and the two regions group the
 *    column by severity so the DOM order is no longer the queue order. The
 *    out-of-scope note calls those lines "unchanged"; they cannot be.
 * 3. **The exit is assumed to be one timer.** Every existing case dismisses
 *    once, or twice in the same tick. Two dismissals a half-exit apart are
 *    where a deadline stored on the host rather than per id shows itself.
 * 4. **`matchMedia` is stubbed as well-formed or absent, never broken.** AC7
 *    asks for a guard; jsdom's absence exercises only one half of it. A
 *    consuming application's own polyfill that throws, or returns an object
 *    with no `matches`, is the shape that reaches a published kit.
 * 5. **One host.** Mounting two is an explicitly supported shape
 *    (`ToastHost.tsx:8-12`) and AC1's "exactly two aria-live attributes in the
 *    whole tree" is asserted with one mounted.
 * 6. **Equal specificity is decided by source order.** `.le-toast-host__item`
 *    and `.le-toast-host__item--leaving` are one class each, so a leaving rule
 *    written above the base rule loses `pointer-events` and `animation` to it
 *    and the ghost replays the entrance while still catching the pointer —
 *    with every text assertion in `toastContract.test.ts` green.
 *
 * ## What this file may not be read as proving
 *
 * Nothing here is evidence that anything was *announced*. jsdom ships no
 * accessibility tree and no live-region queue; criteria 6234864ae06f and
 * 74681a9c00b6 are a person's to close by listening.
 *
 * ## One assertion reaches past its criterion, deliberately
 *
 * `a ghost contributes nothing the keyboard can reach` extends AC6's
 * second-click clause — written as `pointer-events: none`, which is the pointer
 * alone — to the keyboard, because `pointer-events` does not stop `Enter` and a
 * control that takes focus 40ms before it unmounts drops focus to `<body>`. The
 * mechanism is left open: `inert`, `disabled`, `tabindex="-1"` or rendering no
 * control all pass.
 *
 * Every case is deterministic: fake timers wherever time matters, a fixed
 * viewport, no randomness, and the enumerations run over the real 15-row
 * `TOAST_ERROR_KINDS` table rather than over tones written from memory.
 */

import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ClassifiedFailure } from '../src/controls/classifyFailure';
import { durationFor } from '../src/controls/classifyFailure';
import { Toast, type ToastTone } from '../src/controls/feedback';
import { TOAST_ERROR_KINDS, type ToastErrorKind } from '../src/controls/toastErrorKinds';
import { TOAST_EXIT_MS, ToastHost } from '../src/controls/ToastHost';
import { MAX_TOASTS, clearToasts, getSnapshot, pushToast } from '../src/controls/toastStore';
import { stylesheets } from './primitiveSourceFixture';

const LEAVING = '.le-toast-host__item--leaving';
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

const ALL_TONES: readonly ToastTone[] = ['neutral', 'ok', 'warn', 'crit'];

const kindNames = (): ToastErrorKind[] => Object.keys(TOAST_ERROR_KINDS) as ToastErrorKind[];

const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

function kindOfTone(tone: ToastTone): ToastErrorKind {
  const found = kindNames().find((kind) => TOAST_ERROR_KINDS[kind].tone === tone);
  expect(found, `no classified kind carries tone ${tone}`).toBeTruthy();
  return found!;
}

function pushOfTone(tone: ToastTone, title: string): void {
  if (tone === 'neutral' || tone === 'ok') pushToast({ tone, title });
  else pushToast(failure({ kind: kindOfTone(tone), title }));
}

/** A sticky toast: `crit` carries no dwell, so the only timer it can arm is the exit. */
const sticky = (title: string): void => {
  pushToast(failure({ kind: kindOfTone('crit'), title }));
};

const toasts = (scope: HTMLElement): HTMLElement[] => [
  ...scope.querySelectorAll<HTMLElement>('.le-toast'),
];

const items = (scope: HTMLElement): HTMLElement[] => [
  ...scope.querySelectorAll<HTMLElement>('.le-toast-host__item'),
];

const ghosts = (scope: HTMLElement): HTMLElement[] => [
  ...scope.querySelectorAll<HTMLElement>(LEAVING),
];

const closes = (scope: HTMLElement): HTMLButtonElement[] => [
  ...scope.querySelectorAll<HTMLButtonElement>('.le-toast__close'),
];

/** The item whose text carries this title, ghost or not. */
function itemTitled(scope: HTMLElement, title: string): HTMLElement {
  const found = items(scope).filter((node) => node.textContent?.includes(title));
  expect(found, `expected exactly one item titled ${title}`).toHaveLength(1);
  return found[0];
}

function closeOf(scope: HTMLElement, title: string): HTMLButtonElement {
  const close = itemTitled(scope, title).querySelector<HTMLButtonElement>('.le-toast__close');
  expect(close, `the toast titled ${title} renders no dismiss control`).toBeTruthy();
  return close!;
}

function dismissByClick(scope: HTMLElement, title: string): void {
  const close = closeOf(scope, title);
  act(() => {
    fireEvent.click(close);
  });
}

function escapeOn(node: HTMLElement): void {
  act(() => {
    fireEvent.keyDown(node, { key: 'Escape' });
  });
}

const advance = (ms: number): void => {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
};

/**
 * A `matchMedia` whose only answer is the reduced-motion one.
 *
 * `query === REDUCED_MOTION` rather than a substring test: a stub answering
 * `true` to everything would make a host that asked the wrong question look
 * right (`dialogAdversarial.test.tsx:40`).
 */
function stubMatchMedia(reduce: boolean): ReturnType<typeof vi.fn> {
  const matchMedia = vi.fn((query: string) => ({
    matches: reduce && query === REDUCED_MOTION,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
  vi.stubGlobal('matchMedia', matchMedia);
  return matchMedia;
}

const ORIGINAL_WIDTH = window.innerWidth;

function viewport(width: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
}

beforeEach(() => {
  clearToasts();
  viewport(1280);
});

afterEach(() => {
  vi.unstubAllGlobals();
  viewport(ORIGINAL_WIDTH);
});

// ── 0. The constant itself ────────────────────────────────────────────

describe('the exit constant is a number before anything is timed against it', () => {
  it('resolves TOAST_EXIT_MS to a real number rather than to undefined', () => {
    // `toastAnnounce.test.tsx`'s header says importing a name `ToastHost` does
    // not export makes that module fail to load. It does not: vite-node's SSR
    // transform rewrites an ESM import into a property read, so a missing
    // export arrives as `undefined` and no error. Measured on this worktree,
    // 16 of that file's 51 cases are green with the export absent.
    //
    // That matters beyond tidiness. `advanceTimersByTime(TOAST_EXIT_MS)` with
    // `undefined` advances nothing, and `expect(x).toBe(TOAST_EXIT_MS)` passes
    // against any host whose own value is also undefined. This case is the one
    // place the constant's existence is asserted on its own, so no case
    // downstream can compare undefined to undefined and read as green.
    expect(typeof TOAST_EXIT_MS, 'ToastHost exports no TOAST_EXIT_MS').toBe('number');
    expect(Number.isFinite(TOAST_EXIT_MS)).toBe(true);
    expect(TOAST_EXIT_MS).toBeGreaterThan(0);
  });
});

// ── 0b. What two permanent roles cost every other surface ─────────────

describe('the pre-mounted regions are two permanent role matches in the document', () => {
  it('contributes exactly two role-carrying elements with an empty queue', () => {
    // Not a style note — a measured consequence. `InstancesPanel` mounts a host
    // by default (`InstancesPanel.tsx:200`), and AC1's regions carry
    // `role="alert"` and `role="status"` from the first render, empty. Against
    // the reference implementation of this ticket that broke three assertions
    // in `tests/instances.test.tsx` (:157 and two more), each of the shape
    // `screen.findByRole('alert')` — which now resolves to an always-empty
    // region instead of the panel's own message. None of the three is in the
    // design artifact's `tests_this_invalidates` census, nor in the seven the
    // test-design stage added to it.
    //
    // This case states the cost so the next surface to mount a host finds it
    // written down: a document-scoped role query anywhere near a ToastHost has
    // to be scoped with `within(...)`, and any consumer that reads this file
    // as permission to delete such an assertion has read it backwards — AC9
    // says rewritten, not removed.
    const { container } = render(<ToastHost />);
    expect(getSnapshot(), 'the queue is not empty, so this counts toasts too').toHaveLength(0);
    const roled = [...container.querySelectorAll<HTMLElement>('[role]')];
    expect(
      roled.map((node) => node.getAttribute('role')),
      'an empty host contributes something other than the two severity regions',
    ).toEqual(['status', 'alert']);
    // And they really are empty: the cost is two role matches, not two
    // announcements, which is the half a reader would otherwise hear.
    for (const node of roled) {
      expect(node.textContent, 'a pre-mounted region renders words').toBe('');
      expect(node.children, 'a pre-mounted region renders chrome').toHaveLength(0);
    }
  });
});

// ── 1. The prohibitions, each with its control in the same case ───────

describe('AC6/AC7 prohibitions are measurements, not the absence of a ghost', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('ghosts a dismissal and not an eviction, in one host, in one case', () => {
    // `toastAnnounce.test.tsx:696` asserts the eviction half alone, and a host
    // that ghosts nothing at all passes it. Both halves here, against the same
    // mounted host, so "an eviction was not ghosted" can only be read beside
    // "a dismissal was".
    stubMatchMedia(false);
    for (let index = 0; index < MAX_TOASTS; index += 1) sticky(`Failure ${index}`);
    const { container } = render(<ToastHost />);
    expect(toasts(container)).toHaveLength(MAX_TOASTS);

    act(() => {
      sticky('Overflow');
    });
    expect(ghosts(container), 'an eviction was ghosted').toHaveLength(0);
    expect(container.textContent, 'the evicted toast is still on screen').not.toContain('Failure 0');
    expect(toasts(container), 'the evicted node was held past the cap').toHaveLength(MAX_TOASTS);

    // The control: the very same host, one dismissal later, DOES hold a ghost.
    dismissByClick(container, 'Failure 1');
    expect(
      ghosts(container),
      'no dismissal is ghosted either, so the eviction assertion above measured nothing',
    ).toHaveLength(1);
  });

  it('ghosts a dismissal and not a clearToasts, in one host, in one case', () => {
    stubMatchMedia(false);
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);

    act(() => {
      clearToasts();
    });
    expect(ghosts(container), 'clearing the queue left ghosts').toHaveLength(0);
    expect(toasts(container), 'a cleared queue left nodes on screen').toHaveLength(0);

    act(() => {
      sticky('After the clearout');
    });
    dismissByClick(container, 'After the clearout');
    expect(
      ghosts(container),
      'no dismissal is ghosted either, so the clear assertion above measured nothing',
    ).toHaveLength(1);
  });

  it('skips the leave under reduce and runs it with motion allowed, in one case', () => {
    // The two arms are separate cases in `toastAnnounce.test.tsx` (:772, :796),
    // and the reduce arm alone is satisfied by a host with no leave at all.
    // The same scenario twice, the preference the only variable.
    const ran: Record<string, { leaving: number; heldAfterDismissal: number }> = {};
    for (const reduce of [true, false]) {
      clearToasts();
      stubMatchMedia(reduce);
      sticky('Launch failed');
      const { container, unmount } = render(<ToastHost />);
      dismissByClick(container, 'Launch failed');
      ran[String(reduce)] = {
        leaving: ghosts(container).length,
        heldAfterDismissal: toasts(container).length,
      };
      advance(TOAST_EXIT_MS * 2);
      expect(toasts(container), `a node outlived the exit at reduce=${reduce}`).toHaveLength(0);
      unmount();
    }
    expect(ran.true, 'the leave ran under prefers-reduced-motion').toEqual({
      leaving: 0,
      heldAfterDismissal: 0,
    });
    expect(
      ran.false,
      'the leave did not run with motion allowed either, so "skipped under reduce" measured nothing',
    ).toEqual({ leaving: 1, heldAfterDismissal: 1 });
  });

  it('arms no exit timer under reduce and exactly one with motion allowed, in one case', () => {
    const armed: Record<string, number> = {};
    for (const reduce of [true, false]) {
      clearToasts();
      stubMatchMedia(reduce);
      sticky('Launch failed');
      const { container, unmount } = render(<ToastHost />);
      expect(vi.getTimerCount(), 'a sticky toast armed a timer before any dismissal').toBe(0);
      dismissByClick(container, 'Launch failed');
      armed[String(reduce)] = vi.getTimerCount();
      advance(TOAST_EXIT_MS * 2);
      unmount();
    }
    expect(armed.true, 'an exit timer was armed under reduce').toBe(0);
    expect(
      armed.false,
      'no exit timer is armed in either branch, so "none under reduce" measured nothing',
    ).toBe(1);
  });

  it('holds durationMs on a timed tone and omits it on a sticky one, in one snapshot', () => {
    // `toastAnnounce.test.tsx:510` asserts `hasOwnProperty('durationMs') ===
    // false` on a crit entry, which is green against an entry that has no such
    // field in any case. Both tones in the same queue, read from the same
    // snapshot, so absence is a decision and not a missing feature.
    pushToast({ tone: 'ok', title: 'Saved' });
    sticky('Launch failed');
    const [timed, stickyEntry] = getSnapshot();
    expect(timed.title).toBe('Saved');
    expect(
      Object.prototype.hasOwnProperty.call(timed, 'durationMs'),
      'no entry carries durationMs at all, so the absence on a sticky entry proves nothing',
    ).toBe(true);
    expect(timed.durationMs).toBe(4000);
    expect(
      Object.prototype.hasOwnProperty.call(stickyEntry, 'durationMs'),
      'a sticky toast was given a dwell',
    ).toBe(false);
  });
});

// ── 2. The focus hand-off, across two orders that no longer agree ─────

describe('keyboard dismissal resolves focus across the ghost and the regions', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    stubMatchMedia(false);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** A tree with something outside the host for focus to have come from. */
  function mount(): { container: HTMLElement; launch: HTMLButtonElement } {
    const { container } = render(
      <div>
        <button type="button">Launch</button>
        <ToastHost />
      </div>,
    );
    const launch = container.querySelector<HTMLButtonElement>('button')!;
    act(() => launch.focus());
    return { container, launch };
  }

  it('moves focus past a ghost to the next LIVE dismiss control', () => {
    // Every toast here carries the same tone, so the regions put the DOM in the
    // queue's own order and the ghost is the only variable.
    //
    // `ToastHost.tsx:281-285` takes `at` from `getSnapshot()` — live entries —
    // and indexes `querySelectorAll('.le-toast__close')`, which now also holds
    // the ghost's. With one ghost ahead of it, `closes[at + 1]` is the control
    // of the toast being dismissed: focus stays on a node that unmounts an
    // exit later and then falls to <body>. The index and the list have to be
    // resolved in the same order, over the live items only.
    const { container } = mount();
    act(() => {
      for (const title of ['First', 'Second', 'Third']) sticky(title);
    });
    dismissByClick(container, 'First');
    expect(ghosts(container), 'the dismissal did not ghost, so this case is not yet loaded').toHaveLength(1);

    const third = closeOf(container, 'Third');
    const second = closeOf(container, 'Second');
    act(() => second.focus());
    escapeOn(second);
    expect(
      document.activeElement,
      'focus stayed on the control that is about to unmount, or skipped the survivor',
    ).toBe(third);
  });

  it('returns focus to where it came from when only a ghost is left standing', () => {
    // The ghost is in the DOM and in no queue. A candidate list that counts it
    // finds a "next" control where there is none, and hands focus to a node
    // that unmounts 120ms later — after which focus is on <body> and the
    // operator's place is gone. `toastHost.test.tsx:275-289` asserts the
    // fallback with no ghost in the tree, which is the case where the two
    // orders still agree.
    const { container, launch } = mount();
    act(() => {
      sticky('First');
      sticky('Second');
    });
    dismissByClick(container, 'First');
    // Without this the case is green against a host with no ghost at all: the
    // candidate list then holds one control, `closes[1]` is undefined, and the
    // origin fallback fires for the right answer by the wrong route.
    expect(ghosts(container), 'the dismissal did not ghost, so this case is not yet loaded').toHaveLength(
      1,
    );
    const second = closeOf(container, 'Second');
    act(() => second.focus());
    escapeOn(second);
    expect(getSnapshot(), 'Escape dismissed nothing').toHaveLength(0);
    expect(
      document.activeElement,
      'focus was handed to the ghost of a toast instead of back to its origin',
    ).toBe(launch);
  });

  it('never leaves focus on the control of the toast it just dismissed', () => {
    // The severity grouping, not the ghost: the column is ordered by region and
    // the queue is ordered by arrival, so for an interleaved queue the DOM
    // order and the snapshot order disagree from the first render. Asserted as
    // the invariant the hand-off exists for rather than as a named successor,
    // because which control is "next" under two regions is the implementer's
    // to settle (ui-design assumption 3) and this is true under either answer.
    const { container, launch } = mount();
    act(() => {
      pushToast({ tone: 'ok', title: 'Calm one' });
      sticky('Loud one');
      pushToast({ tone: 'neutral', title: 'Calm two' });
    });
    expect(getSnapshot().map((entry) => entry.title)).toEqual(['Calm one', 'Loud one', 'Calm two']);
    // The disagreement this case is about only exists once the column is
    // grouped by severity: over a single flat stack the DOM order IS the queue
    // order and `closes[at + 1]` is right by accident.
    expect(
      container.querySelectorAll('.le-toast-host__region--polite, .le-toast-host__region--assertive'),
      'the host renders no severity regions, so this case is not yet loaded',
    ).toHaveLength(2);

    for (const title of ['Loud one', 'Calm one']) {
      const own = closeOf(container, title);
      act(() => own.focus());
      escapeOn(own);
      expect(
        document.activeElement,
        `focus stayed on the dismissed toast's own control (${title})`,
      ).not.toBe(own);
      const live = closes(container).filter((node) => ghosts(container).every((g) => !g.contains(node)));
      expect(
        live.includes(document.activeElement as HTMLButtonElement) ||
          document.activeElement === launch,
        `focus went nowhere a keyboard can use after dismissing ${title}`,
      ).toBe(true);
      advance(TOAST_EXIT_MS);
    }
  });

  it('takes no focus and dismisses nothing when Escape reaches a ghost', () => {
    // A ghost still answers `onKeyDown`, and its id is in no snapshot. At
    // `ToastHost.tsx:281` that makes `at` === -1, `next` undefined, and the
    // fallback fires `origin.focus()` — so a stray Escape on something already
    // going pulls the operator out of the toast they were actually reading.
    const { container } = mount();
    act(() => {
      sticky('First');
      sticky('Second');
    });
    dismissByClick(container, 'First');
    const ghostClose = closeOf(container, 'First');
    const second = closeOf(container, 'Second');
    act(() => second.focus());
    escapeOn(ghostClose);
    expect(getSnapshot(), 'Escape on a ghost dismissed a live toast').toHaveLength(1);
    expect(
      document.activeElement,
      'Escape on a ghost moved focus off the toast the operator was standing on',
    ).toBe(second);
  });

  it('contributes nothing the keyboard can reach from a ghost', () => {
    // AC6's second-click clause written for the pointer: `pointer-events: none`
    // stops a click and does not stop `Enter`. A focusable control that
    // unmounts 120ms after it takes focus drops focus to <body>. Mechanism
    // left open — `inert`, `disabled`, `tabindex="-1"` or no control at all.
    const { container } = mount();
    act(() => {
      sticky('First');
      sticky('Second');
    });
    dismissByClick(container, 'First');
    const ghost = ghosts(container)[0];
    expect(ghost, 'the dismissal did not ghost, so this case is not yet loaded').toBeTruthy();
    const reachable = [...ghost.querySelectorAll<HTMLElement>('button, [href], [tabindex]')].filter(
      (node) =>
        node.getAttribute('tabindex') !== '-1' &&
        !node.hasAttribute('disabled') &&
        node.closest('[inert]') === null &&
        node.getAttribute('aria-hidden') !== 'true',
    );
    expect(
      reachable.map((node) => node.className),
      'a toast already going is still in the tab order',
    ).toEqual([]);
  });
});

// ── 3. The exit deadline belongs to an id, not to the host ────────────

describe('each ghost keeps its own exit deadline', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    stubMatchMedia(false);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('expires two staggered ghosts at their own times, not together', () => {
    // `toastAnnounce.test.tsx:665` dismisses both in the same tick, where one
    // shared deadline and two independent ones are indistinguishable. Half an
    // exit apart, a host holding a single `leavingUntil` either drops the first
    // ghost early or carries it past its own exit.
    const half = Math.floor(TOAST_EXIT_MS / 2);
    expect(half, 'the exit is too short to stagger a dismissal inside').toBeGreaterThan(0);
    sticky('First');
    sticky('Second');
    const { container } = render(<ToastHost />);

    dismissByClick(container, 'First');
    advance(half);
    dismissByClick(container, 'Second');
    expect(ghosts(container), 'the second dismissal did not ghost').toHaveLength(2);

    advance(TOAST_EXIT_MS - half);
    expect(
      items(container).map((node) => node.textContent?.includes('Second')),
      'the first ghost outstayed its exit, or the second left with it',
    ).toEqual([true]);

    advance(half);
    expect(toasts(container), 'the second ghost outstayed its own exit').toHaveLength(0);
  });

  it('does not cancel a pending exit when a new toast arrives behind it', () => {
    // A leaving set rebuilt from the entries on every store change drops the
    // id that is no longer in the queue — and with it the node, abruptly, or
    // its timer, leaving the ghost on screen for good.
    sticky('Going');
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Going');
    act(() => {
      sticky('Arriving');
    });
    expect(ghosts(container), 'the arrival took the ghost with it').toHaveLength(1);
    advance(TOAST_EXIT_MS);
    expect(ghosts(container), 'the arrival cancelled the ghost’s own exit timer').toHaveLength(0);
    expect(getSnapshot(), 'the ghost’s timer dismissed the arrival').toHaveLength(1);
    expect(toasts(container)).toHaveLength(1);
  });

  it('lets the ghosts of a full stack stand beside a full stack of arrivals', () => {
    // The cap bounds the QUEUE. Four ghosts plus four arrivals is eight nodes
    // in a stack whose cap is four, which is correct and is the one moment the
    // DOM count and `MAX_TOASTS` disagree — a host that reconciled them by
    // evicting would drop either a live toast or a ghost mid-fade.
    for (let index = 0; index < MAX_TOASTS; index += 1) sticky(`Old ${index}`);
    const { container } = render(<ToastHost />);
    for (let index = 0; index < MAX_TOASTS; index += 1) dismissByClick(container, `Old ${index}`);
    expect(getSnapshot(), 'the dismissals did not empty the queue').toHaveLength(0);
    expect(ghosts(container), 'not every dismissal ghosted').toHaveLength(MAX_TOASTS);

    act(() => {
      for (let index = 0; index < MAX_TOASTS; index += 1) sticky(`New ${index}`);
    });
    expect(getSnapshot(), 'the ghosts took slots in the queue').toHaveLength(MAX_TOASTS);
    expect(
      items(container).filter((node) => !node.classList.contains('le-toast-host__item--leaving')),
      'a live toast was evicted to make room for a ghost',
    ).toHaveLength(MAX_TOASTS);

    advance(TOAST_EXIT_MS);
    expect(ghosts(container)).toHaveLength(0);
    expect(
      items(container).map((node) => node.textContent?.slice(0, 5)),
      'the stack did not settle to the live queue',
    ).toEqual(['New 0', 'New 1', 'New 2', 'New 3']);
  });
});

// ── 4. matchMedia, broken rather than absent ──────────────────────────

describe('a broken matchMedia does not take the dismissal with it', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /**
   * The outcome asserted for every malformed stub: the entry leaves the queue,
   * nothing throws, and the node is gone once an exit has run. Which branch a
   * host takes on a broken API is its own call — what it may not do is throw
   * out of the operator's click, or strand the node on screen for good.
   */
  function survivesDismissal(label: string, consulted?: ReturnType<typeof vi.fn>): void {
    clearToasts();
    sticky('Launch failed');
    const { container, unmount } = render(<ToastHost />);
    expect(() => dismissByClick(container, 'Launch failed')).not.toThrow();
    expect(getSnapshot(), `${label}: the dismissal did not reach the queue`).toHaveLength(0);
    advance(TOAST_EXIT_MS * 2);
    expect(toasts(container), `${label}: the node was stranded on screen`).toHaveLength(0);
    // Without this every case here is green against a host that never asks the
    // preference: nothing throws because nothing is called.
    if (consulted !== undefined) {
      expect(consulted, `${label}: the host never asked the reduced-motion question`).toHaveBeenCalled();
    }
    unmount();
  }

  it('survives a matchMedia that throws', () => {
    // A guard of `typeof window.matchMedia === 'function'` answers the absence
    // this environment has and not this one, which is what a consuming
    // application's own polyfill looks like when its media parser rejects a
    // query it does not know.
    const matchMedia = vi.fn(() => {
      throw new TypeError('not implemented');
    });
    vi.stubGlobal('matchMedia', matchMedia);
    survivesDismissal('a throwing matchMedia', matchMedia);
  });

  it('survives a matchMedia returning an object with no matches field', () => {
    const matchMedia = vi.fn((query: string) => ({ media: query }));
    vi.stubGlobal('matchMedia', matchMedia);
    survivesDismissal('a matchMedia with no matches', matchMedia);
  });

  it('survives a matchMedia returning null', () => {
    const matchMedia = vi.fn(() => null);
    vi.stubGlobal('matchMedia', matchMedia);
    survivesDismissal('a matchMedia returning null', matchMedia);
  });

  it('survives a matchMedia that is not a function at all', () => {
    // A polyfill assigned as an object rather than a function, which an
    // unguarded `window.matchMedia(...)` calls and a `typeof` guard catches.
    vi.stubGlobal('matchMedia', { matches: false });
    survivesDismissal('a matchMedia that is not callable');
  });
});

// ── 5. Two hosts ──────────────────────────────────────────────────────

describe('two mounted hosts do not multiply what announces', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    stubMatchMedia(false);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('leaves every region but the rendering host’s empty, and nests none', () => {
    // Mounting a second host is an explicitly supported shape
    // (`ToastHost.tsx:8-12`) and AC1's tree-wide sweep is asserted with one
    // mounted. The count of regions across two hosts is the implementer's to
    // settle; what cannot vary is that nothing announces twice, that no toast
    // renders outside a live region, and that no live region sits inside
    // another — the defect the whole two-region design exists to avoid.
    pushToast({ tone: 'ok', title: 'Saved' });
    sticky('Launch failed');
    const { container } = render(
      <div>
        <ToastHost />
        <ToastHost />
      </div>,
    );
    const live = [...container.querySelectorAll<HTMLElement>('[aria-live]')];
    expect(live.length, 'the host pre-mounts no live region').toBeGreaterThanOrEqual(2);
    for (const region of live) {
      expect(
        [...region.querySelectorAll('[aria-live], [role="status"], [role="alert"]')].map(
          (node) => node.className,
        ),
        'a live region is nested inside a live region',
      ).toEqual([]);
    }
    for (const toast of toasts(container)) {
      expect(
        toast.closest('[aria-live]'),
        'a toast renders outside every live region, so nothing would announce it',
      ).toBeTruthy();
    }
    const occupied = live.filter((region) => toasts(region).length > 0);
    expect(
      occupied.map((region) => region.className),
      'the same queue is rendered under more than one host, so every toast announces twice',
    ).toEqual([
      'le-toast-host__region le-toast-host__region--polite',
      'le-toast-host__region le-toast-host__region--assertive',
    ]);
  });

  it('hands rendering on without carrying a ghost across', () => {
    // The leading host unmounts mid-fade. Its ghost is local state and goes
    // with it; the survivor takes over the live queue, and must not inherit a
    // node for an entry that is in no queue nor fire a timer into a tree that
    // is gone.
    sticky('Going');
    sticky('Staying');
    const first = render(<ToastHost />);
    const second = render(<ToastHost />);
    dismissByClick(first.container, 'Going');
    expect(ghosts(first.container), 'the dismissal did not ghost').toHaveLength(1);
    first.unmount();
    advance(TOAST_EXIT_MS * 2);
    expect(ghosts(second.container), 'the surviving host inherited a ghost').toHaveLength(0);
    expect(
      toasts(second.container).map((node) => node.textContent?.includes('Staying')),
      'the surviving host did not take over the live queue',
    ).toEqual([true]);
    second.unmount();
  });
});

// ── 6. The dwell is the queue's, provable with no React in the room ───

describe('the resolved dwell belongs to the queue and not to a render', () => {
  it('carries the dwell on every entry with no host mounted at all', () => {
    // The cleanest statement of AC4 that can be made: if the resolution lives
    // in `entryFor`, a push with nothing rendered anywhere already carries it.
    // A host resolving per render answers this with `undefined` on every row.
    const wrong: string[] = [];
    for (const kind of kindNames()) {
      clearToasts();
      pushToast(failure({ kind, title: `Failure ${kind}` }));
      const entry = getSnapshot()[0];
      const expected = durationFor({ tone: entry.tone, actions: entry.actions });
      if (entry.durationMs !== expected) {
        wrong.push(`${kind} (${entry.tone}): durationMs=${entry.durationMs}, expected ${expected}`);
      }
    }
    expect(wrong, 'an entry disagrees with durationFor’s own answer').toEqual([]);
  });

  it('keeps the remedy gates on every kind, not only on the four tones', () => {
    // The mutation matrix AC4's per-tone case does not run: each real kind
    // crossed with the two gates that make any tone sticky. A store that wrote
    // the tone table straight onto the entry rather than calling `durationFor`
    // passes the tone case and fails every row here.
    const wrong: string[] = [];
    const variants = [
      { label: 'with an action', patch: { actions: [{ label: 'Undo', run: () => undefined }] } },
      { label: 'with a retry hint', patch: { retryAfter: { seconds: 30 } as const } },
    ];
    for (const kind of kindNames()) {
      for (const variant of variants) {
        clearToasts();
        pushToast(failure({ kind, title: `Failure ${kind}`, ...variant.patch }));
        const entry = getSnapshot()[0];
        if (entry.durationMs !== undefined) {
          wrong.push(`${kind} ${variant.label}: durationMs=${entry.durationMs}, expected undefined`);
        }
      }
    }
    expect(wrong, 'a toast whose remedy would be withdrawn with it was given a dwell').toEqual([]);
    // The control, read off an ENTRY rather than off `durationFor`: the same
    // kinds ungated carry a number. Without it the sweep above is green over a
    // queue that writes no `durationMs` on anything, which is the state of this
    // worktree before the implement stage.
    const ungated = kindNames().filter(
      (kind) => durationFor({ tone: TOAST_ERROR_KINDS[kind].tone, actions: [] }) !== undefined,
    );
    expect(ungated.length, 'no classified kind is timed, so the gates prove nothing').toBeGreaterThan(
      0,
    );
    for (const kind of ungated) {
      clearToasts();
      pushToast(failure({ kind, title: `Failure ${kind}` }));
      expect(
        getSnapshot()[0].durationMs,
        `${kind} carries no dwell ungated either, so its gated rows proved nothing`,
      ).toBe(durationFor({ tone: TOAST_ERROR_KINDS[kind].tone, actions: [] }));
    }
  });

  it('does not re-resolve or replace the entry when a host mounts over it', () => {
    // The entry the queue published and the entry the host renders are the
    // same object: one resolution, one value, no second reader to disagree.
    pushToast({ tone: 'ok', title: 'Saved' });
    const before = getSnapshot()[0];
    const { unmount } = render(<ToastHost />);
    const after = getSnapshot()[0];
    expect(after, 'mounting a host rebuilt the queue’s entry').toBe(before);
    expect(after.durationMs).toBe(4000);
    unmount();
    expect(getSnapshot()[0], 'unmounting a host rebuilt the queue’s entry').toBe(before);
  });
});

// ── 7. The announce prop leaks nothing ────────────────────────────────

describe('announce gates the announcement and nothing else', () => {
  it('leaves no other live-region attribute behind at announce={false}', () => {
    // "No role and no aria-live" is the criterion's wording. `aria-atomic`,
    // `aria-relevant` and `aria-busy` on a silent toast are the same statement
    // by another attribute, and a host setting `aria-atomic` on the region and
    // on the toast re-reads the stack on every arrival (D3).
    for (const tone of ALL_TONES) {
      const { container, unmount } = render(
        <Toast tone={tone} title={`Toast ${tone}`} announce={false} />,
      );
      const toast = container.querySelector<HTMLElement>('.le-toast')!;
      const announcing = toast
        .getAttributeNames()
        .filter((name) => /^(?:role|aria-live|aria-atomic|aria-relevant|aria-busy)$/.test(name));
      expect(announcing, `announce={false} left an announcing attribute on ${tone}`).toEqual([]);
      unmount();
    }
  });

  it('renders no announce attribute into the DOM at either value', () => {
    // `announce` is not an HTML attribute. A `{...rest}` spread would put it
    // there, and React 18 lowercases unknown props onto the element rather than
    // dropping them — so the prop would ship as markup on every hosted toast.
    for (const value of [true, false]) {
      const { container, unmount } = render(
        <Toast tone="crit" title="Launch failed" announce={value} />,
      );
      const toast = container.querySelector<HTMLElement>('.le-toast')!;
      expect(
        toast.getAttributeNames().filter((name) => name.toLowerCase() === 'announce'),
        `announce={${value}} reached the DOM as an attribute`,
      ).toEqual([]);
      unmount();
    }
  });

  it('keeps the dismiss control’s own accessible name when nothing announces', () => {
    // The toast stops announcing; its controls do not stop being controls. An
    // implementation that reached for `aria-hidden` on the whole toast instead
    // of dropping the role takes the close button out of the tree with it.
    const { container } = render(
      <Toast tone="crit" title="Launch failed" announce={false} onDismiss={() => undefined} />,
    );
    const toast = container.querySelector<HTMLElement>('.le-toast')!;
    expect(toast.getAttribute('role'), 'announce={false} is not wired, so this case is not yet loaded').toBeNull();
    expect(toast.getAttribute('aria-hidden'), 'the silent toast was hidden outright').toBeNull();
    const close = container.querySelector<HTMLButtonElement>('.le-toast__close')!;
    expect(close.getAttribute('aria-label')).toBe('Dismiss');
  });
});

// ── 8. Equal specificity is settled by source order ───────────────────

describe('the leaving rule outranks the rule it overrides (AC6 9572d6fdacd4)', () => {
  const TOAST_CSS = 'ts/src/controls/toast.css';

  const code = (): string => {
    const found = stylesheets().find((file) => file.rel === TOAST_CSS);
    expect(found, `${TOAST_CSS} does not exist`).toBeTruthy();
    return found!.code;
  };

  it('writes the leaving rule after the base item rule it contradicts', () => {
    // `.le-toast-host__item` and `.le-toast-host__item--leaving` are one class
    // each, so the cascade decides on source order alone. The base rule sets
    // `pointer-events: auto` (`toast.css:60`) and `animation: le-toast-in`; a
    // leaving rule written above it loses both, and the ghost catches the
    // pointer while replaying the entrance — with every text assertion in
    // `toastContract.test.ts` green, because each only asks that the
    // declaration exists somewhere in its own block.
    const sheet = code();
    const base = sheet.search(/\.le-toast-host__item\s*\{/);
    const leaving = sheet.indexOf('.le-toast-host__item--leaving');
    expect(base, 'no base .le-toast-host__item rule').toBeGreaterThanOrEqual(0);
    expect(leaving, 'no .le-toast-host__item--leaving rule').toBeGreaterThanOrEqual(0);
    expect(
      leaving,
      'the leaving rule is written above the base rule of equal specificity, so the base wins',
    ).toBeGreaterThan(base);
  });

  it('states the ghost’s own pointer-events and animation rather than inheriting them', () => {
    // Inheritance does not carry either property past a descendant that
    // re-states it: `.le-toast-host__item` takes its input back from the
    // container's `pointer-events: none`, so the ghost has to take it away
    // again on the item itself and not on an ancestor.
    const sheet = code();
    const open = sheet.indexOf('{', sheet.indexOf('.le-toast-host__item--leaving'));
    const block = sheet.slice(open + 1, sheet.indexOf('}', open));
    expect(block, 'the ghost does not take its own input back').toMatch(
      /pointer-events\s*:\s*none/,
    );
    expect(block, 'the ghost does not run the leave animation').toMatch(/le-toast-out/);
  });

  it('keeps the leaving rule out of the reduced-motion block', () => {
    // Under reduce the node is removed on the dismissal and the class is never
    // applied, so the sheet has nothing to suppress — but a leaving rule
    // written INSIDE the media block would exist only for readers who asked for
    // less motion, which is the policy exactly inverted.
    const sheet = code();
    const media = sheet.search(/@media[^{]*prefers-reduced-motion[^{]*\{/i);
    const leaving = sheet.indexOf('.le-toast-host__item--leaving');
    expect(media, 'the sheet carries no reduced-motion block').toBeGreaterThanOrEqual(0);
    // `indexOf` answers -1 for a rule that is not there, and -1 is not greater
    // than anything, so without this the whole case skips itself into green.
    expect(leaving, 'no .le-toast-host__item--leaving rule').toBeGreaterThanOrEqual(0);
    if (leaving > media) {
      // Everything after the media query's own closing brace is outside it.
      const depth = [...sheet.slice(media, leaving)].reduce(
        (open, char) => open + (char === '{' ? 1 : char === '}' ? -1 : 0),
        0,
      );
      expect(depth, 'the leaving rule is nested inside the reduced-motion block').toBe(0);
    }
  });
});

// ── 9. Determinism ───────────────────────────────────────────────────

describe('the routing is a function of tone and of nothing else', () => {
  it('sends every tone to the same region twice in a row', () => {
    // Determinism over the thing a region split could plausibly make
    // order-dependent: a host that routed by arrival, or by which region it
    // happened to render first, answers differently on the second pass.
    const runs = [0, 1].map(() => {
      const answers: Record<string, string | null> = {};
      for (const tone of ALL_TONES) {
        clearToasts();
        pushOfTone(tone, `Toast ${tone}`);
        const { container, unmount } = render(<ToastHost />);
        const toast = toasts(container)[0];
        answers[tone] = toast?.closest('.le-toast-host__region')?.className ?? null;
        unmount();
      }
      return answers;
    });
    expect(runs[1], 'the same tone routed to a different region on the second pass').toEqual(
      runs[0],
    );
    expect(runs[0].neutral, 'no tone routed anywhere at all').toBeTruthy();
    expect(runs[0].neutral, 'a calm tone did not route politely').toContain('--polite');
    expect(runs[0].crit, 'a loud tone did not route assertively').toContain('--assertive');
    expect(
      runs[0].neutral === runs[0].crit,
      'both severities landed in the same region, so the split is not a split',
    ).toBe(false);
  });
});
