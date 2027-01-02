/**
 * The five deltas lor-what-new-133 adds to lor-what-new-68's toast host.
 *
 * AC1 (40864a8b02e8) two pre-mounted severity regions, AC2 (3aae96e9aa0d)
 * tone→region routing plus `Toast.announce`, AC4 (d91575ec58ff) one resolved
 * dwell read off the entry, AC6 (9572d6fdacd4) the leaving ghost as a render,
 * AC7 (b01b722c45f1) what reduced motion does to it, and AC8 (2403ee82fcf4)'s
 * render half. AC3's table lives in `toastClassify.test.ts`, AC5's ids in
 * `toastStore.test.ts`, and the stylesheet halves of AC6/AC7/AC8 in
 * `toastContract.test.ts`.
 *
 * New file on purpose. Sibling `lor-what-new-156` edits the same five source
 * files, and lor-what-new-68's seven toast test files are rewritten only where
 * this change invalidates an assertion (AC9's census) — everything new is here.
 *
 * ## This file is RED until the implement stage lands
 *
 * It imports `TOAST_EXIT_MS` from `ToastHost`, which does not exist yet, so the
 * module fails to load and every case below fails as one. That is deliberate:
 * the constant is the contract that the exit length is derived from the token
 * rather than written twice, and a test that computed it privately would pass
 * against a host holding its own literal.
 *
 * ## What jsdom can and cannot answer here
 *
 * It can answer which element carries which attribute, which element an entry
 * renders inside, how many times a function was called, and whether a node is
 * still in the tree after a timer. It **cannot** answer whether anything was
 * said: jsdom ships no accessibility tree and no live-region queue. The two
 * listening criteria (6234864ae06f, 74681a9c00b6) are a person's, and no
 * assertion in this file may be reported as proof of an announcement.
 *
 * It also runs no layout and loads no stylesheet, so AC8's "one column, one
 * --sp-2 gap" is the stylesheet's to state (`toastContract.test.ts`) and the
 * ratchet's measurement is stubbed one layer in, on the idiom at
 * `tests/heightRatchet.test.tsx:41-64`.
 *
 * ## Determinism
 *
 * Fake timers wherever time matters, a fixed viewport, no randomness, and the
 * tone→region map is restated here rather than imported — a test that imported
 * the implementation's own mapping would agree with it by construction. The
 * enumerations run over the real 15-kind table in `toastErrorKinds.ts` rather
 * than over tones written from memory, so a future kind whose tone sends it to
 * the wrong region is caught by the table and not by this file's imagination.
 */

import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Every `durationFor` call, counted where the real function still runs.
 *
 * `vi.mock` rather than `vi.spyOn`: AC4's claim is about the *queue* calling it
 * once, and the only place that can be observed is the binding `toastStore`
 * imports. Wrapping the original keeps the resolved values real, so the same
 * case can assert the count and the milliseconds together.
 */
const durationCalls = vi.hoisted(() => ({ inputs: [] as { tone: string }[] }));

vi.mock('../src/controls/classifyFailure', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/controls/classifyFailure')>();
  return {
    ...actual,
    durationFor: (input: Parameters<typeof actual.durationFor>[0]): number | undefined => {
      durationCalls.inputs.push({ tone: input.tone });
      return actual.durationFor(input);
    },
  };
});

import type { ClassifiedFailure } from '../src/controls/classifyFailure';
import { Toast, type ToastTone } from '../src/controls/feedback';
import { TOAST_ERROR_KINDS, type ToastErrorKind } from '../src/controls/toastErrorKinds';
import { TOAST_EXIT_MS, ToastHost } from '../src/controls/ToastHost';
import { clearToasts, dismissToast, getSnapshot, pushToast } from '../src/controls/toastStore';
import { tokenSpecs } from '../src/tokens';

const POLITE = '.le-toast-host__region--polite';
const ASSERTIVE = '.le-toast-host__region--assertive';
const LEAVING = '.le-toast-host__item--leaving';

/**
 * Which region each tone belongs in, stated independently of the host.
 *
 * The severity words in the criteria are not tone names: info = neutral,
 * success = ok, warning = warn, error = crit (`feedback.tsx:16`).
 */
const REGION_FOR: Readonly<Record<ToastTone, string>> = {
  neutral: POLITE,
  ok: POLITE,
  warn: ASSERTIVE,
  crit: ASSERTIVE,
};

const ALL_TONES: readonly ToastTone[] = ['neutral', 'ok', 'warn', 'crit'];

const kindNames = (): ToastErrorKind[] => Object.keys(TOAST_ERROR_KINDS) as ToastErrorKind[];

const failure = (overrides: Partial<ClassifiedFailure> = {}): ClassifiedFailure => ({
  kind: 'server_fault',
  title: 'Launch failed',
  detail: 'The server could not start the instance',
  actions: [],
  ...overrides,
});

/** A classified failure of a given tone, taken from the real kind table. */
function kindOfTone(tone: ToastTone): ToastErrorKind {
  const found = kindNames().find((kind) => TOAST_ERROR_KINDS[kind].tone === tone);
  expect(found, `no classified kind carries tone ${tone}`).toBeTruthy();
  return found!;
}

/** Push one toast of the given tone. `warn`/`crit` may only come from a kind. */
function pushOfTone(tone: ToastTone, title: string): void {
  if (tone === 'neutral' || tone === 'ok') pushToast({ tone, title });
  else pushToast(failure({ kind: kindOfTone(tone), title }));
}

function hostRoot(container: HTMLElement): HTMLElement {
  const root = container.querySelector<HTMLElement>('.le-toast-host');
  expect(root, 'no .le-toast-host in the tree').toBeTruthy();
  return root!;
}

function region(container: HTMLElement, selector: string): HTMLElement {
  const found = hostRoot(container).querySelector<HTMLElement>(selector);
  expect(found, `no ${selector} under the host root`).toBeTruthy();
  return found!;
}

const toasts = (scope: HTMLElement): HTMLElement[] => [
  ...scope.querySelectorAll<HTMLElement>('.le-toast'),
];

const items = (scope: HTMLElement): HTMLElement[] => [
  ...scope.querySelectorAll<HTMLElement>('.le-toast-host__item'),
];

const ORIGINAL_WIDTH = window.innerWidth;

function viewport(width: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
}

/**
 * A `matchMedia` whose only answer is the reduced-motion one.
 *
 * `query === REDUCED_MOTION` rather than `query.includes(...)`: a stub that
 * matched on a substring would answer `true` to every query the host might ask,
 * and then a host that asked the wrong question would still look right
 * (`dialogAdversarial.test.tsx:40`).
 */
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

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

/** Click the × of the toast carrying this title. */
function dismissByClick(container: HTMLElement, title: string): void {
  const item = items(container).find((node) => node.textContent?.includes(title));
  expect(item, `no toast titled ${title}`).toBeTruthy();
  const close = item!.querySelector<HTMLButtonElement>('.le-toast__close');
  expect(close, `the toast titled ${title} renders no dismiss control`).toBeTruthy();
  act(() => {
    fireEvent.click(close!);
  });
}

beforeEach(() => {
  clearToasts();
  durationCalls.inputs.length = 0;
  viewport(1280);
});

afterEach(() => {
  vi.unstubAllGlobals();
  viewport(ORIGINAL_WIDTH);
});

// ── AC1 — two regions, mounted before any toast ───────────────────────

describe('the host pre-mounts two severity regions (AC1 40864a8b02e8, D1/D3/D4)', () => {
  it('renders both regions on the first render with an empty queue', () => {
    // The whole point of the criterion: a live region inserted into the DOM at
    // the same moment as its content is unreliably announced, so the regions
    // have to exist before the first toast does.
    expect(getSnapshot(), 'the queue was not empty; this case proves nothing').toHaveLength(0);
    const { container } = render(<ToastHost />);
    expect(container.querySelector(POLITE), 'no polite region on an empty host').toBeTruthy();
    expect(container.querySelector(ASSERTIVE), 'no assertive region on an empty host').toBeTruthy();
  });

  it('gives the polite region role=status, aria-live=polite and aria-atomic=false', () => {
    const { container } = render(<ToastHost />);
    const polite = region(container, POLITE);
    expect(polite.getAttribute('role')).toBe('status');
    expect(polite.getAttribute('aria-live')).toBe('polite');
    // D3: role=status carries an IMPLICIT aria-atomic=true, which re-reads the
    // whole region on every arrival and on every deduped repeat. With
    // MAX_TOASTS=4 a fourth failure would announce all four.
    expect(polite.getAttribute('aria-atomic')).toBe('false');
  });

  it('gives the assertive region role=alert, aria-live=assertive and aria-atomic=false', () => {
    const { container } = render(<ToastHost />);
    const assertive = region(container, ASSERTIVE);
    expect(assertive.getAttribute('role')).toBe('alert');
    expect(assertive.getAttribute('aria-live')).toBe('assertive');
    expect(assertive.getAttribute('aria-atomic')).toBe('false');
  });

  it('carries the shared region class on both, so the sheet has one selector to style', () => {
    const { container } = render(<ToastHost />);
    for (const selector of [POLITE, ASSERTIVE]) {
      expect(
        region(container, selector).classList.contains('le-toast-host__region'),
        `${selector} does not carry the shared .le-toast-host__region class`,
      ).toBe(true);
    }
  });

  it('keeps both regions mounted while the queue is empty, and renders no words in them', () => {
    // D4: no "No notifications" placeholder, no heading, no count. A reporting
    // surface with permanent chrome announcing nothing is the state it is
    // defined not to have.
    const { container } = render(<ToastHost />);
    for (const selector of [POLITE, ASSERTIVE]) {
      const node = region(container, selector);
      expect(node.textContent, `${selector} renders a placeholder`).toBe('');
      expect(node.children, `${selector} renders chrome of its own`).toHaveLength(0);
    }
  });

  it('keeps both regions mounted across a toast arriving and leaving again', () => {
    const { container } = render(<ToastHost />);
    const before = [region(container, POLITE), region(container, ASSERTIVE)];
    act(() => {
      pushToast({ tone: 'ok', title: 'Saved' });
    });
    act(() => {
      dismissToast(getSnapshot()[0].id);
    });
    // Identity, not presence: a region torn down and rebuilt between toasts is
    // exactly the unreliably-announced region the criterion forbids.
    expect(region(container, POLITE), 'the polite region was remounted').toBe(before[0]);
    expect(region(container, ASSERTIVE), 'the assertive region was remounted').toBe(before[1]);
  });

  it('leaves the host root with no role, no aria-live and no aria-atomic', () => {
    // The guard that the regions went to CHILDREN rather than onto the root.
    // `toastHost.test.tsx:145-156` asserts the same thing and stays green
    // unmodified; this is its scoped restatement, so a failure names this file.
    pushToast(failure());
    const { container } = render(<ToastHost />);
    const root = hostRoot(container);
    expect(root.getAttribute('role')).toBeNull();
    expect(root.getAttribute('aria-live')).toBeNull();
    expect(root.getAttribute('aria-atomic')).toBeNull();
  });

  it('puts exactly two aria-live attributes in the whole tree, and they are the regions', () => {
    // The sweep that `toastHostAdversarial.test.tsx:389-396` used to run as
    // "no [aria-live] anywhere". It becomes a sweep over the two regions rather
    // than being deleted: a third live region, or one on a wrapper, nests just
    // as badly as one on the root did.
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    const live = [...container.querySelectorAll<HTMLElement>('[aria-live]')];
    expect(live.map((node) => node.getAttribute('aria-live'))).toEqual(['polite', 'assertive']);
    expect(live[0]).toBe(region(container, POLITE));
    expect(live[1]).toBe(region(container, ASSERTIVE));
  });
});

// ── AC2 — routing by tone, and the toast's own silence ────────────────

describe('each entry renders in the region its tone selects (AC2 3aae96e9aa0d, D1)', () => {
  it('routes a toast of every tone into the region its tone names', () => {
    const wrong: string[] = [];
    for (const tone of ALL_TONES) {
      clearToasts();
      pushOfTone(tone, `Toast ${tone}`);
      const view = render(<ToastHost />);
      const expected = REGION_FOR[tone];
      const other = expected === POLITE ? ASSERTIVE : POLITE;
      if (toasts(region(view.container, expected)).length !== 1) {
        wrong.push(`${tone} did not render in ${expected}`);
      }
      if (toasts(region(view.container, other)).length !== 0) {
        wrong.push(`${tone} also rendered in ${other}`);
      }
      view.unmount();
    }
    expect(wrong).toEqual([]);
  });

  it('routes every classified kind by the tone its own table declares', () => {
    // Enumerated over the real 15-kind table, not over two sample kinds: the
    // defect this catches is a FUTURE kind whose tone makes it assertive and
    // whose entry lands in the polite region.
    const wrong: string[] = [];
    for (const kind of kindNames()) {
      clearToasts();
      const expected = REGION_FOR[TOAST_ERROR_KINDS[kind].tone];
      pushToast(failure({ kind, title: `Failure ${kind}` }));
      const view = render(<ToastHost />);
      if (toasts(region(view.container, expected)).length !== 1) {
        wrong.push(`${kind} (${TOAST_ERROR_KINDS[kind].tone}) missed ${expected}`);
      }
      view.unmount();
    }
    expect(wrong).toEqual([]);
  });

  it('control: the kind table declares both a polite tone and an assertive one', () => {
    // Over a table where every kind were crit, the enumeration above would be
    // green having exercised one branch.
    const regions = new Set(kindNames().map((kind) => REGION_FOR[TOAST_ERROR_KINDS[kind].tone]));
    expect([...regions].sort()).toEqual([ASSERTIVE, POLITE].sort());
  });

  it('puts both regions to work at once when the queue holds both severities', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    expect(toasts(region(container, POLITE)).map((node) => node.textContent)).toHaveLength(1);
    expect(toasts(region(container, ASSERTIVE))).toHaveLength(1);
    expect(toasts(container), 'a toast rendered twice, or outside both regions').toHaveLength(2);
  });

  it('gives the hosted toast no role and no aria-live of its own', () => {
    // The outer region wins, so the inner role goes (D2). A toast keeping its
    // role inside a region nests live regions — the defect lor-what-new-68's
    // own header argues from at `ToastHost.tsx:23-29`.
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    const offenders = toasts(container)
      .filter((node) => node.getAttribute('role') !== null || node.getAttribute('aria-live') !== null)
      .map((node) => `${node.textContent}: role=${node.getAttribute('role')}`);
    expect(offenders, 'a hosted toast announces itself inside a live region').toEqual([]);
  });

  it('nests no live region inside either region', () => {
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    for (const selector of [POLITE, ASSERTIVE]) {
      const node = region(container, selector);
      expect(
        [...node.querySelectorAll('[aria-live], [role="status"], [role="alert"]')].map(
          (child) => child.className,
        ),
        `${selector} contains a nested live region`,
      ).toEqual([]);
    }
  });
});

describe('Toast.announce defaults to true, so the standalone component is unchanged (AC2 3aae96e9aa0d, D2)', () => {
  it('keeps today’s role on a standalone toast with the prop omitted', () => {
    // `alert` interrupts and `status` waits for a pause. This is the published
    // behaviour every existing consumer already depends on; inverting the
    // default would silence every standalone toast in the wild.
    for (const [tone, role] of [
      ['neutral', 'status'],
      ['ok', 'status'],
      ['warn', 'alert'],
      ['crit', 'alert'],
    ] as const) {
      const { container, unmount } = render(<Toast tone={tone} title={`Toast ${tone}`} />);
      const toast = container.querySelector<HTMLElement>('.le-toast');
      expect(toast, `no .le-toast rendered for ${tone}`).toBeTruthy();
      expect(toast!.getAttribute('role'), `standalone ${tone} lost its role`).toBe(role);
      // Today's Toast sets no aria-live at all — the role's implicit politeness
      // is the whole mechanism. "Byte-for-byte" includes not gaining one.
      expect(toast!.getAttribute('aria-live'), `standalone ${tone} gained an aria-live`).toBeNull();
      unmount();
    }
  });

  it('renders the same role for announce={true} as for the prop omitted', () => {
    for (const tone of ALL_TONES) {
      const omitted = render(<Toast tone={tone} title="Same" />);
      const explicit = render(<Toast tone={tone} title="Same" announce />);
      expect(
        explicit.container.querySelector('.le-toast')!.getAttribute('role'),
        `announce={true} disagrees with the default on ${tone}`,
      ).toBe(omitted.container.querySelector('.le-toast')!.getAttribute('role'));
      omitted.unmount();
      explicit.unmount();
    }
  });

  it('renders no role and no aria-live at all with announce={false}', () => {
    // Not aria-live="off": an explicit off inside a live region is read
    // inconsistently, and a missing role is unambiguous (D2).
    for (const tone of ALL_TONES) {
      const { container, unmount } = render(
        <Toast tone={tone} title={`Toast ${tone}`} announce={false} />,
      );
      const toast = container.querySelector<HTMLElement>('.le-toast')!;
      expect(toast.getAttribute('role'), `announce={false} left a role on ${tone}`).toBeNull();
      expect(toast.getAttribute('aria-live'), `announce={false} left an aria-live on ${tone}`).toBeNull();
      unmount();
    }
  });

  it('changes nothing else about the toast when announce is false', () => {
    // The prop gates the announcement and nothing more: the same text, the same
    // tone class and the same dismiss control.
    const announced = render(<Toast tone="crit" title="Launch failed" detail="No instance" onDismiss={() => undefined} />);
    const silent = render(
      <Toast tone="crit" title="Launch failed" detail="No instance" announce={false} onDismiss={() => undefined} />,
    );
    const a = announced.container.querySelector<HTMLElement>('.le-toast')!;
    const b = silent.container.querySelector<HTMLElement>('.le-toast')!;
    expect(b.className).toBe(a.className);
    expect(b.textContent).toBe(a.textContent);
    expect(b.querySelectorAll('.le-toast__close')).toHaveLength(
      a.querySelectorAll('.le-toast__close').length,
    );
    announced.unmount();
    silent.unmount();
  });
});

// ── AC4 — one resolved dwell, read off the entry ──────────────────────

describe('durationFor is called once per push, from the queue (AC4 d91575ec58ff, D6)', () => {
  it('control: the wrapper actually intercepts the call the store makes', () => {
    // Over a build where `vi.mock` did not take, every count below would be
    // zero and "called exactly once" would read as green at nought.
    pushToast({ tone: 'ok', title: 'Saved' });
    expect(durationCalls.inputs.length, 'nothing called durationFor at all').toBeGreaterThan(0);
  });

  it('records exactly one call per push, across a full host render', () => {
    // A host that resolved the dwell per render would count 2, 3 or more here
    // — that is the disagreement AC4 exists to make impossible, and the reason
    // the resolution moved into `entryFor`.
    const view = render(<ToastHost />);
    act(() => {
      pushToast({ tone: 'ok', title: 'Saved' });
    });
    expect(durationCalls.inputs).toHaveLength(1);
    view.rerender(<ToastHost />);
    view.rerender(<ToastHost className="le-extra" />);
    expect(durationCalls.inputs, 'the host re-resolved the dwell on a re-render').toHaveLength(1);
  });

  it('records one call per push and no more when the queue fills', () => {
    // The rerenders matter: four pushes into a host that resolves per render
    // also reach four calls on the first commit, so a count taken there alone
    // would be green against exactly the host this criterion replaces.
    const view = render(<ToastHost />);
    act(() => {
      for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    });
    view.rerender(<ToastHost />);
    view.rerender(<ToastHost className="le-extra" />);
    expect(durationCalls.inputs).toHaveLength(ALL_TONES.length);
    expect(durationCalls.inputs.map((input) => input.tone)).toEqual([...ALL_TONES]);
  });

  it('records one further call when a deduped repeat replaces an entry', () => {
    // A repeat builds a new entry object, so it resolves once more — and once
    // only. Asserted because "exactly once per pushed toast" must not become
    // "never again after the first", which would leave a repeat carrying the
    // previous resolution.
    render(<ToastHost />);
    act(() => {
      pushToast({ tone: 'ok', title: 'Saved' });
    });
    act(() => {
      pushToast({ tone: 'ok', title: 'Saved' });
    });
    expect(durationCalls.inputs).toHaveLength(2);
    expect(getSnapshot(), 'the repeat was not deduped').toHaveLength(1);
  });

  it('writes the resolved milliseconds onto the entry, per tone', () => {
    // AC3's table, read where AC4 says it must be readable. `crit` and `warn`
    // carry no field at all — absent means "until dismissed", which is not the
    // same statement as 0.
    for (const [tone, expected] of [
      ['ok', 4000],
      ['neutral', 5000],
      ['warn', undefined],
      ['crit', undefined],
    ] as const) {
      clearToasts();
      pushOfTone(tone, `Toast ${tone}`);
      expect(getSnapshot()[0].durationMs, `${tone} resolved the wrong dwell`).toBe(expected);
    }
  });

  it('leaves durationMs absent rather than zero on a sticky toast', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const entry = getSnapshot()[0];
    expect(Object.prototype.hasOwnProperty.call(entry, 'durationMs')).toBe(false);
  });

  it('writes no dwell onto a toast whose remedy would be withdrawn with it', () => {
    // The existing remedy gates are unchanged: actions, or a retryAfter hint,
    // make any tone sticky. WCAG SC 2.2.1 at Level A.
    clearToasts();
    pushToast({ tone: 'ok', title: 'Saved' });
    expect(getSnapshot()[0].durationMs).toBe(4000);
    clearToasts();
    pushToast(failure({ kind: kindOfTone('neutral'), title: 'Cancelled', actions: [{ label: 'Undo', run: () => undefined }] }));
    expect(getSnapshot()[0].durationMs, 'a toast carrying a remedy was given a dwell').toBe(undefined);
    clearToasts();
    pushToast(failure({ kind: kindOfTone('neutral'), title: 'Cancelled', retryAfter: { seconds: 30 } }));
    expect(getSnapshot()[0].durationMs, 'a toast carrying a retry hint was given a dwell').toBe(
      undefined,
    );
  });

  it('freezes the entry carrying the resolved dwell, so no consumer can edit it', () => {
    pushToast({ tone: 'ok', title: 'Saved' });
    expect(Object.isFrozen(getSnapshot())).toBe(true);
  });

  it('dismisses on the entry’s own value, with the host resolving nothing', () => {
    vi.useFakeTimers();
    try {
      pushToast({ tone: 'ok', title: 'Saved' });
      const due = getSnapshot()[0].durationMs;
      expect(due, 'the ok notice carries no dwell to time from').toBe(4000);
      const { container } = render(<ToastHost />);
      const calls = durationCalls.inputs.length;
      act(() => {
        vi.advanceTimersByTime(due! - 1);
      });
      expect(toasts(container), 'the toast left before its own durationMs').toHaveLength(1);
      act(() => {
        vi.advanceTimersByTime(2);
      });
      expect(getSnapshot(), 'the toast outstayed its own durationMs').toHaveLength(0);
      expect(
        durationCalls.inputs.length,
        'the host resolved the dwell again to arm its timer',
      ).toBe(calls);
    } finally {
      vi.useRealTimers();
    }
  });
});

// ── AC6 — the leaving ghost ───────────────────────────────────────────

describe('a dismissed toast leaves through a ghost step (AC6 9572d6fdacd4, D9)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    stubMatchMedia(false);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('derives the exit from --t-fast rather than restating it', () => {
    const raw = tokenSpecs.tFast.value.trim();
    const ms = Math.round(raw.endsWith('ms') ? Number.parseFloat(raw) : Number.parseFloat(raw) * 1000);
    expect(TOAST_EXIT_MS).toBe(ms);
    expect(TOAST_EXIT_MS).toBe(120);
    // The exit runs one step faster than the entrance: --t-fast out against
    // --t-med in. The reader has already seen what is going away.
    expect(TOAST_EXIT_MS).toBeLessThan(200);
  });

  it('keeps the node in the tree after dismissToast has removed the entry', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    expect(getSnapshot(), 'the queue still holds the dismissed entry').toHaveLength(0);
    expect(toasts(container), 'the node unmounted on the dismissal, with no ghost step').toHaveLength(
      1,
    );
  });

  it('marks the leaving node, and only that one', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'First' }));
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Second' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'First');
    const leaving = [...container.querySelectorAll<HTMLElement>(LEAVING)];
    expect(leaving).toHaveLength(1);
    expect(leaving[0].textContent).toContain('First');
    expect(leaving[0].textContent, 'the survivor was marked leaving too').not.toContain('Second');
  });

  it('leaves the ghost in the region its tone chose, so it fades where it stood', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    expect(region(container, ASSERTIVE).querySelector(LEAVING)).toBeTruthy();
    expect(region(container, POLITE).querySelector(LEAVING)).toBeNull();
  });

  it('unmounts the node after TOAST_EXIT_MS, and not a tick before', () => {
    // A hold of zero and a hold of the whole exit both pass an assertion that
    // advances exactly TOAST_EXIT_MS, so the tick before is the one that
    // distinguishes them (`dialogAdversarial.test.tsx:379-393`).
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS - 1);
    });
    expect(toasts(container), 'the ghost was gone before the exit finished').toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(toasts(container), 'the ghost outstayed the exit').toHaveLength(0);
    expect(container.querySelectorAll(LEAVING)).toHaveLength(0);
  });

  it('ghosts a toast that left on its own timer too, not only a clicked one', () => {
    // The timeout path reaches `dismissToast` by another route; a ghost wired
    // only into the click handler would unmount this one abruptly.
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(getSnapshot()).toHaveLength(0);
    expect(container.querySelectorAll(LEAVING), 'a timed dismissal skipped the ghost').toHaveLength(
      1,
    );
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });
    expect(toasts(container)).toHaveLength(0);
  });

  it('survives a second click on a ghost that is already going', () => {
    // The ghost is pointer-events: none in the sheet, which jsdom does not
    // enforce — so the handler itself must not throw or revive the entry when
    // the click lands anyway.
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    dismissByClick(container, 'Launch failed');
    expect(getSnapshot()).toHaveLength(0);
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });
    expect(toasts(container), 'a second click on the ghost kept it alive').toHaveLength(0);
  });

  it('holds one ghost per dismissed id when two leave at once', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'First' }));
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Second' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'First');
    dismissByClick(container, 'Second');
    expect(container.querySelectorAll(LEAVING)).toHaveLength(2);
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });
    expect(toasts(container)).toHaveLength(0);
  });

  it('does not resurrect a ghost when the same payload is pushed again', () => {
    // A re-push mints a new id (the dismissed key left the key list), so the
    // ghost and the arrival are two different nodes — and the ghost's own
    // timer must not take the new one with it.
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    act(() => {
      pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    });
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });
    expect(getSnapshot(), 'the ghost’s timer dismissed its successor').toHaveLength(1);
    expect(toasts(container)).toHaveLength(1);
    expect(container.querySelectorAll(LEAVING)).toHaveLength(0);
  });

  it('ghosts a DISMISSAL only — an eviction unmounts at once', () => {
    // AC6 says "a dismissed toast". An eviction is the cap making room, not the
    // operator letting something go, and a host that ghosted every id which
    // left the queue would hold a fifth node in a stack capped at four — and
    // would break lor-what-new-68's landed guarantee that the survivors of an
    // eviction are not remounted (`toastHostAdversarial.test.tsx:291-312`),
    // because the ghost would sit at index 0 where the oldest survivor belongs.
    for (let index = 0; index < 4; index += 1) {
      pushToast(failure({ kind: kindOfTone('crit'), title: `Failure ${index}` }));
    }
    const { container } = render(<ToastHost />);
    expect(toasts(container)).toHaveLength(4);
    act(() => {
      pushToast(failure({ kind: kindOfTone('crit'), title: 'Overflow' }));
    });
    expect(container.querySelectorAll(LEAVING), 'an eviction was ghosted').toHaveLength(0);
    expect(toasts(container), 'the evicted toast was held past the cap').toHaveLength(4);
    expect(container.textContent, 'the evicted toast is still on screen').not.toContain('Failure 0');
  });

  it('ghosts nothing when the queue is cleared', () => {
    // `clearToasts()` runs in the `beforeEach` of every toast test file. A
    // ghost per cleared entry would leak four nodes into the next case and the
    // failure would read as a render bug in whatever ran next.
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    act(() => {
      clearToasts();
    });
    expect(container.querySelectorAll(LEAVING), 'clearing the queue left ghosts').toHaveLength(0);
    expect(toasts(container)).toHaveLength(0);
  });

  it('unmounts every ghost with the host, leaving no timer to fire into nothing', () => {
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container, unmount } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    unmount();
    // Nothing to assert in the DOM; the assertion is that advancing past the
    // exit does not throw out of a setState on an unmounted tree.
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS * 2);
    });
    expect(getSnapshot()).toHaveLength(0);
  });
});

// ── AC7 — reduced motion skips the leave outright ─────────────────────

describe('reduced motion removes the node on the dismissal itself (AC7 b01b722c45f1, D9)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('control: this jsdom ships no matchMedia, and the host dismisses anyway', () => {
    // jsdom 25 under vitest 2.1.8 reports `typeof window.matchMedia ===
    // 'undefined'` (`dialog.test.tsx:28-29`). Without this control, every
    // stubbed case below would be testing the absence of an API rather than
    // the preference — and a host that reached for `window.matchMedia(...)`
    // unguarded would throw on every dismissal in this environment.
    expect(typeof window.matchMedia).toBe('undefined');
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    // No preference to read means no preference, so the ghost runs.
    expect(container.querySelectorAll(LEAVING)).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });
    expect(toasts(container)).toHaveLength(0);
  });

  it('never applies the leaving class under prefers-reduced-motion', () => {
    stubMatchMedia(true);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    // No timer advance at all: a reader who asked for less motion gets the
    // node removed, not a shorter animation and not a held empty frame.
    expect(container.querySelectorAll(LEAVING), 'the ghost ran under reduce').toHaveLength(0);
    expect(toasts(container), 'the node was held past the dismissal under reduce').toHaveLength(0);
  });

  it('arms no exit timer under prefers-reduced-motion', () => {
    // The half the class assertion cannot see: a host that removed the node at
    // once and still armed a 120ms timeout leaves a pending callback per
    // dismissal. A crit toast carries no dwell, so the only timer that could
    // exist here is the exit one.
    stubMatchMedia(true);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    expect(vi.getTimerCount(), 'a sticky toast armed a timer before any dismissal').toBe(0);
    dismissByClick(container, 'Launch failed');
    expect(vi.getTimerCount(), 'the exit timer was armed under reduce').toBe(0);
  });

  it('arms exactly one exit timer when motion is allowed', () => {
    // The opposite arm of the case above, so "no timer" is a measurement and
    // not the reading a host that arms none in either branch would also give.
    stubMatchMedia(false);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    expect(vi.getTimerCount()).toBe(0);
    dismissByClick(container, 'Launch failed');
    expect(vi.getTimerCount(), 'no exit timer was armed with motion allowed').toBe(1);
  });

  it('asks matchMedia for the reduced-motion query by name', () => {
    const matchMedia = stubMatchMedia(true);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'Launch failed');
    expect(matchMedia).toHaveBeenCalled();
    expect(matchMedia.mock.calls.map((call) => call[0])).toContain(REDUCED_MOTION);
  });

  it('asks again at every dismissal rather than caching the answer at import', () => {
    // A reader who changes the setting mid-session means it from then on
    // (`Dialog.tsx:76-82`). Two dismissals, the preference flipped between
    // them: a host that read the query once at module load answers the same
    // way twice, and one of the two answers is wrong.
    stubMatchMedia(false);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'First' }));
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Second' }));
    const { container } = render(<ToastHost />);
    dismissByClick(container, 'First');
    expect(container.querySelectorAll(LEAVING), 'the first dismissal skipped the ghost').toHaveLength(
      1,
    );
    act(() => {
      vi.advanceTimersByTime(TOAST_EXIT_MS);
    });

    stubMatchMedia(true);
    dismissByClick(container, 'Second');
    expect(
      container.querySelectorAll(LEAVING),
      'the host cached the preference from the first dismissal',
    ).toHaveLength(0);
    expect(toasts(container)).toHaveLength(0);
  });

  it('keeps the entrance the host already had, whatever the preference', () => {
    // AC7's last clause: the enter transition keeps the suppression it already
    // has. The class that carries it is unconditional in the markup and the
    // suppression lives in the sheet's own reduced-motion block — asserted in
    // `toastContract.test.ts`, not here, because jsdom loads no stylesheet.
    stubMatchMedia(true);
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Launch failed' }));
    const { container } = render(<ToastHost />);
    expect(items(container)).toHaveLength(1);
    expect(items(container)[0].classList.contains('le-toast-host__item')).toBe(true);
  });
});

// ── AC8 — the regions are layout-transparent ──────────────────────────

describe('the two regions do not break the single stack (AC8 2403ee82fcf4)', () => {
  const ORIGINAL_RECT = Element.prototype.getBoundingClientRect;
  let measuredHeight = 0;

  beforeEach(() => {
    measuredHeight = 0;
    // jsdom runs no layout, so the ratchet's measurement is stubbed on the
    // prototype — React creates the node and the hook measures it on the same
    // commit, so there is no moment for a per-instance stub
    // (`heightRatchet.test.tsx:29-32`).
    Element.prototype.getBoundingClientRect = function getBoundingClientRect(): DOMRect {
      const rect = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: measuredHeight, width: 320, height: measuredHeight };
      return { ...rect, toJSON: () => rect } as DOMRect;
    };
  });

  afterEach(() => {
    Element.prototype.getBoundingClientRect = ORIGINAL_RECT;
  });

  it('puts every item under the host root, one level below a region', () => {
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    const all = items(container);
    expect(all).toHaveLength(ALL_TONES.length);
    for (const item of all) {
      const parent = item.parentElement;
      expect(parent, 'an item has no parent').toBeTruthy();
      expect(
        parent!.classList.contains('le-toast-host__region'),
        'an item is not a direct child of a region; the stack has a third wrapper in it',
      ).toBe(true);
      expect(parent!.parentElement).toBe(hostRoot(container));
    }
  });

  it('holds each region’s own entries oldest-first', () => {
    // Ordering across the two regions groups by severity; within a region it is
    // the order the queue already holds (ui-design assumption 3).
    pushToast({ tone: 'ok', title: 'Calm one' });
    pushToast(failure({ kind: kindOfTone('crit'), title: 'Loud one' }));
    pushToast({ tone: 'neutral', title: 'Calm two' });
    pushToast(failure({ kind: kindOfTone('warn'), title: 'Loud two' }));
    const { container } = render(<ToastHost />);
    expect(
      items(region(container, POLITE)).map((node) => node.textContent?.slice(0, 8)),
    ).toEqual(['Calm one', 'Calm two']);
    expect(
      items(region(container, ASSERTIVE)).map((node) => node.textContent?.slice(0, 8)),
    ).toEqual(['Loud one', 'Loud two']);
  });

  it('applies the ratchet’s measured floor to each item across both regions', () => {
    // The floor is per item and per id. A region that wrapped the items in
    // something the hook's ref no longer reaches would leave every floor unset,
    // and the anchored-opposite edge would walk back down the screen.
    measuredHeight = 96;
    for (const tone of ALL_TONES) pushOfTone(tone, `Toast ${tone}`);
    const { container } = render(<ToastHost />);
    const floors = items(container).map((node) => node.style.minBlockSize);
    expect(floors, 'an item lost its ratcheted floor').toEqual(Array(ALL_TONES.length).fill('96px'));
  });

  it('renders the regions as the only chrome between the root and the items', () => {
    // The host root's direct children are the two regions and nothing else, so
    // the sheet's single `gap: var(--sp-2)` has one level to reach through.
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    expect([...hostRoot(container).children].map((node) => node.className)).toEqual([
      region(container, POLITE).className,
      region(container, ASSERTIVE).className,
    ]);
  });

  it('keeps the phone class on the root, where the stretch rule is keyed', () => {
    // `.le-toast-host--phone` has to keep reaching the items through the new
    // wrapper; the selector is the sheet's to state and is asserted in
    // `toastContract.test.ts`. What this case pins is that the class did not
    // move onto the regions, which would put it below the rule's subject.
    viewport(420);
    pushToast({ tone: 'ok', title: 'Saved' });
    const { container } = render(<ToastHost />);
    const root = hostRoot(container);
    expect(root.classList.contains('le-toast-host--phone')).toBe(true);
    for (const selector of [POLITE, ASSERTIVE]) {
      expect(
        region(container, selector).classList.contains('le-toast-host--phone'),
        'the phone class was duplicated onto a region',
      ).toBe(false);
    }
  });
});
