/**
 * The Dialog shell, attacked by someone who has read its tests.
 *
 * `dialog.test.tsx` drives the twelve requirements as they are written, and it
 * is the right shape. This file asks the question that leaves: **what does an
 * implementation that passes every one of those cases and is still wrong look
 * like?** Each case below is a defect a reader can picture, not a variation on
 * an assertion already made, and each is deterministic — no clock, no random
 * input, no ordering the runner chooses.
 *
 * Seven shapes, grouped by the requirement they undercut:
 *
 * 1. **R1 — the dismissal is keyed on a click, not on where the press began.**
 *    `fireEvent.click(backdrop)` cannot tell a press *on* the scrim from a
 *    text-selection drag that started in the panel and finished on it. The
 *    second is the one that costs something: `ConfirmDialog`'s reason field is
 *    a textbox, and selecting the text in it with a mouse routinely ends with
 *    the pointer outside a 480px panel. AC1 says "a backdrop press", and a
 *    press begins where the button goes down.
 * 2. **R2 — two open dialogs can share one heading id.** `aria-labelledby`
 *    resolving through `document.getElementById` takes the *first* match, so a
 *    hardcoded `id="le-dialog-title"` names the nested dialog after the one
 *    underneath it. R1's 1e and R9's 9c both render two dialogs and neither
 *    asks what they are called.
 * 3. **R2 — document order is not tab order.** `tabbableWithin` returns
 *    document order; a browser serves every positive `tabindex` first. 2e's
 *    "the close button is LAST" is therefore a claim about the shell's own
 *    markup, and nothing asserts the shell writes no positive tabindex.
 * 4. **R5 — the trap's filters are not exercised.** 5d covers a dialog with
 *    nothing tabbable in it; the shipped shape is a dialog whose controls are
 *    all `disabled` — `InstanceRow.tsx:169` while the write is in flight — and
 *    a wrap computed from the unfiltered list lands on a disabled button or
 *    walks out. Nested Tab ownership (`trapStack[last] !== container`) has no
 *    case at all.
 * 5. **R9 — the exit is a state machine and only one of its paths is driven.**
 *    Reopening inside the 200ms window is the operator double-click, and a
 *    `setTimeout` not cancelled on reopen unmounts the *live* dialog 200ms
 *    later. 9d advances exactly `EXIT_MS` and so cannot see a hold that ends
 *    early either.
 * 6. **R9 — a `matchMedia` stub whose `matches` is `query.includes(...)` says
 *    yes to every spelling.** It is true for `(prefers-reduced-motion:
 *    no-preference)` as well as for `reduce`, so a shell querying the wrong
 *    string, or reading the answer inverted, passes 9f.
 * 7. **Both hook stacks are module-level.** A shell that leaks an entry —
 *    unmounted mid-exit is where it would — leaves a phantom innermost dialog
 *    on top of the stack, and every dialog in every later test in the process
 *    silently stops answering Escape. Nothing in the suite would say so.
 *
 * Nothing here changes what the shell is supposed to do. Where a case is
 * stricter than an assertion already landed, the comment says which sentence of
 * the criterion it is reading.
 */

import { useState } from 'react';
import type { ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmDialog, Dialog } from '../src/controls';
import { EXIT_MS } from '../src/controls/Dialog';
import { tabbableWithin } from '../src/hooks/useDialogFocusTrap';

const BACKDROP = '.le-dialog-backdrop';
const PANEL = '.le-dialog';

const backdrops = () => [...document.querySelectorAll<HTMLElement>(BACKDROP)];
const panels = () => [...document.querySelectorAll<HTMLElement>(PANEL)];
const chromeNodes = () => [...document.querySelectorAll<HTMLElement>(`${BACKDROP}, ${PANEL}`)];

function requireOne(found: HTMLElement[], what: string): HTMLElement {
  expect(found.length, `expected exactly one ${what}, found ${found.length}`).toBe(1);
  return found[0];
}

const theBackdrop = () => requireOne(backdrops(), BACKDROP);
const thePanel = () => requireOne(panels(), PANEL);

interface HarnessProps {
  dismissOnBackdropClick?: boolean;
  closeLabel?: string;
  footer?: ReactNode;
  children?: ReactNode;
  onDismiss?: () => void;
  startOpen?: boolean;
}

function ShellHarness({
  dismissOnBackdropClick,
  closeLabel,
  footer,
  children,
  onDismiss,
  startOpen = false,
}: HarnessProps) {
  const [isOpen, setOpen] = useState(startOpen);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      <button type="button" onClick={() => setOpen(false)}>
        Close from outside
      </button>
      <button type="button">Behind</button>
      <Dialog
        open={isOpen}
        title="Withdraw this learning"
        footer={footer}
        closeLabel={closeLabel}
        dismissOnBackdropClick={dismissOnBackdropClick}
        onDismiss={
          onDismiss ??
          (() => {
            setOpen(false);
          })
        }
      >
        {children}
      </Dialog>
    </>
  );
}

const openShell = () => fireEvent.click(screen.getByRole('button', { name: 'Open' }));
const closeShell = () =>
  fireEvent.click(screen.getByRole('button', { name: 'Close from outside' }));

// ── R1 — a press begins where the button goes down ────────────────────

describe('the backdrop dismissal is a press, not any click that lands on the scrim (R1)', () => {
  it('control: a press that begins and ends on the backdrop still dismisses', () => {
    // Without this the two cases below are green for a shell whose backdrop
    // dismisses nothing at all, which is 1b's behaviour and not 1c's.
    const onDismiss = vi.fn();
    render(<ShellHarness startOpen onDismiss={onDismiss} />);
    const scrim = theBackdrop();
    fireEvent.mouseDown(scrim);
    fireEvent.mouseUp(scrim);
    fireEvent.click(scrim);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('does not dismiss when the gesture began inside the panel (1b, 1c)', () => {
    // The drag-out. A reader selecting the text of a message, or the contents
    // of `ConfirmDialog`'s reason field, lifts the button wherever the pointer
    // ended up — and a 480px panel is narrow enough that this is ordinary, not
    // adversarial. Dismissing there discards what they typed.
    //
    // `fireEvent.click(panel)` cannot see it: the panel and the scrim are
    // siblings, so the implementation that fails this is the one that puts the
    // handler on a node containing both and asks `event.target`, and `target`
    // on the lifted press is the scrim.
    const onDismiss = vi.fn();
    render(
      <ShellHarness startOpen onDismiss={onDismiss}>
        <p>Select me.</p>
      </ShellHarness>,
    );
    fireEvent.mouseDown(thePanel());
    fireEvent.mouseUp(theBackdrop());
    fireEvent.click(theBackdrop());
    expect(
      onDismiss,
      'a press that began inside the panel dismissed the dialog; the shell reads the ' +
        'click target rather than where the press started',
    ).not.toHaveBeenCalled();
  });

  it('does not dismiss when the gesture began on a control inside the panel (1b, 1c)', () => {
    const onDismiss = vi.fn();
    render(
      <ShellHarness startOpen onDismiss={onDismiss} footer={<button type="button">Withdraw</button>} />,
    );
    fireEvent.mouseDown(screen.getByRole('button', { name: 'Withdraw' }));
    fireEvent.mouseUp(theBackdrop());
    fireEvent.click(theBackdrop());
    expect(onDismiss).not.toHaveBeenCalled();
  });
});

describe('Escape yields to a control that has already claimed it (R1)', () => {
  it('does not dismiss when something inside called preventDefault', () => {
    // `useDialogDismiss.ts:64` returns on `defaultPrevented` and its header
    // explains why — a combobox closing its own popup, Monaco dismissing a
    // suggestion widget — and no landed test executes that branch. A shell that
    // reached for the capture phase, or added a listener of its own, would
    // steal the press and close the dialog out from under the control.
    const onDismiss = vi.fn();
    render(
      <ShellHarness startOpen onDismiss={onDismiss}>
        <input
          aria-label="Reason"
          onKeyDown={(event) => {
            if (event.key === 'Escape') event.preventDefault();
          }}
        />
      </ShellHarness>,
    );
    const field = screen.getByRole('textbox', { name: 'Reason' });
    field.focus();
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(
      onDismiss,
      'the shell closed on an Escape a control inside it had already claimed',
    ).not.toHaveBeenCalled();
  });
});

// ── R2 — the accessible name, under nesting and under a tab order ─────

describe('two open dialogs are named separately (R2)', () => {
  it('gives each panel its own heading id', () => {
    // `aria-labelledby` is resolved through `document.getElementById`, which
    // returns the FIRST element with that id. A hardcoded
    // `id="le-dialog-title"` therefore names the nested dialog after the one
    // underneath it — in a screen reader, not in any assertion 1e makes.
    render(
      <>
        <Dialog open title="Underneath" onDismiss={() => undefined}>
          <button type="button">Under</button>
        </Dialog>
        <Dialog open title="On top" onDismiss={() => undefined}>
          <button type="button">Over</button>
        </Dialog>
      </>,
    );
    const found = panels();
    expect(found.length).toBe(2);
    const ids = found.map((node) => node.getAttribute('aria-labelledby'));
    expect(ids.every(Boolean), 'a panel carries no aria-labelledby').toBe(true);
    expect(new Set(ids).size, `both dialogs point at the same heading id: ${ids[0]}`).toBe(2);

    // And the names resolve the way the ids say they do. `getByRole` throws on
    // more than one match, so a shared id fails here twice over.
    expect(screen.getByRole('dialog', { name: 'Underneath' })).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'On top' })).toBeInTheDocument();
  });
});

describe('document order is the tab order because the shell writes no positive tabindex (R2)', () => {
  const COMBINATIONS: HarnessProps[] = [
    { startOpen: true },
    { startOpen: true, closeLabel: 'Close' },
    { startOpen: true, closeLabel: 'Close', footer: <button type="button">Withdraw</button> },
  ];

  it.each(COMBINATIONS.map((props, index) => [index, props] as const))(
    'renders no tabindex above zero for combination %i (2e)',
    (_index, props) => {
      // 2e asserts the close button is last in `tabbableWithin`, which is
      // document order. A browser serves `tabindex="1"` before every element at
      // 0, so the one way 2e can be green and wrong is a positive tabindex in
      // the shell's own markup. The panel's own `-1` is the trap's focus target
      // and is not a tab stop.
      render(<ShellHarness {...props} />);
      const found = thePanel();
      const positive = [found, ...found.querySelectorAll<HTMLElement>('[tabindex]')].filter(
        (node) => node.tabIndex > 0,
      );
      expect(
        positive.map((node) => `${node.tagName.toLowerCase()}[tabindex=${node.tabIndex}]`),
        'a positive tabindex makes the browser tab order differ from document order, which ' +
          'is the order 2e measures',
      ).toEqual([]);
    },
  );
});

// ── R5 — the trap's own filters, and the contest between two traps ────

describe('the trap holds a dialog whose controls are all turned off (R5)', () => {
  it('keeps focus on a busy ConfirmDialog instead of letting Tab walk out (5d)', () => {
    // The shipped shape, not a hypothetical: `InstanceRow.tsx:169` fronts a
    // write, and while it is in flight both buttons are `disabled`. 5d covers a
    // dialog with no controls at all; this is the dialog whose controls exist
    // and are all filtered out by `isDisabled`, which is the same empty list
    // reached by a different route — and the route a wrap computed from
    // `querySelectorAll` rather than from `tabbableWithin` gets wrong.
    render(
      <>
        <button type="button">Behind</button>
        <ConfirmDialog
          open
          busy
          title="Discredit this learning?"
          confirmLabel="Discredit"
          confirmConsequence="Withdraws the learning from every future briefing; the record stays readable."
          onCancel={() => undefined}
          onConfirm={() => undefined}
        />
      </>,
    );
    const found = thePanel();
    expect(tabbableWithin(found), 'the busy dialog still offers a tab stop').toEqual([]);
    expect(found.getAttribute('tabindex')).toBe('-1');

    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(found);
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(
      document.activeElement,
      'Shift+Tab out of a busy dialog reached the page the scrim is covering',
    ).toBe(found);
  });

  it('wraps past a disabled trailing control rather than onto it (5a)', () => {
    render(
      <ShellHarness
        startOpen
        footer={
          <>
            <button type="button">Cancel</button>
            <button type="button" disabled>
              Withdraw
            </button>
          </>
        }
      >
        <input aria-label="Reason" />
      </ShellHarness>,
    );
    const found = thePanel();
    const order = tabbableWithin(found);
    expect(order.length, 'the disabled button is still counted as a tab stop').toBe(2);

    order[order.length - 1].focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(found.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(order[0]);
    expect(document.activeElement).not.toBe(screen.getByRole('button', { name: 'Withdraw' }));
  });
});

describe('only the innermost trap steers Tab (R5)', () => {
  it('never moves focus into the dialog underneath', () => {
    // `useDialogFocusTrap.ts:176` returns unless this container is the top of
    // `trapStack`, and no landed case has two traps mounted at once — 1e and 9c
    // both contest Escape, which is the *other* stack. A shell that attached
    // the trap to the backdrop, or that mounted its two branches in the wrong
    // order, pulls focus out of the dialog the operator is working in.
    render(
      <>
        <Dialog open title="Underneath" onDismiss={() => undefined}>
          <button type="button">Under</button>
        </Dialog>
        <Dialog open title="On top" onDismiss={() => undefined}>
          <button type="button">Over one</button>
          <button type="button">Over two</button>
        </Dialog>
      </>,
    );
    const [outer, inner] = panels();
    const order = tabbableWithin(inner);
    expect(order.length).toBe(2);

    order[order.length - 1].focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(inner.contains(document.activeElement), 'Tab left the innermost dialog').toBe(true);
    expect(outer.contains(document.activeElement)).toBe(false);

    order[0].focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(inner.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(order[order.length - 1]);
  });
});

// ── R9 — the exit as a state machine ──────────────────────────────────

describe('the exit window survives being interrupted (R9)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('holds the ghost for the whole of EXIT_MS and not a tick less (9d, 9e)', () => {
    // 9d advances exactly `EXIT_MS`, so a hold of zero and a hold of `EXIT_MS`
    // are the same observation to it, and 9e pins the exported constant to the
    // token rather than the timer to the constant. The 200ms the sheet spends
    // animating has to be the 200ms the nodes are mounted for, or the exit
    // renders half an animation and cuts.
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    openShell();
    closeShell();
    act(() => {
      vi.advanceTimersByTime(EXIT_MS - 1);
    });
    expect(
      chromeNodes().length,
      'the nodes were gone before EXIT_MS; the timer is not the exported constant',
    ).toBe(2);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(chromeNodes().map((node) => node.className)).toEqual([]);
  });

  it('reopening inside the exit window leaves exactly one live dialog (9a, 9d)', () => {
    // The operator double-click, and the defect the two-branch render invites:
    // a `setTimeout(unmount, EXIT_MS)` from the first close that nobody
    // cancelled fires 200ms after the *reopen* and takes the live dialog with
    // it. Every assertion 9a-9f makes is about one close in isolation.
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    openShell();
    closeShell();
    expect(chromeNodes().length, 'no ghost to interrupt').toBe(2);

    openShell();
    expect(
      screen.getAllByRole('dialog').length,
      'the ghost and the reopened dialog are both in the accessibility tree',
    ).toBe(1);

    act(() => {
      vi.advanceTimersByTime(EXIT_MS * 3);
    });
    expect(
      screen.queryByRole('dialog'),
      'the stale exit timer unmounted the dialog that had been reopened',
    ).not.toBeNull();
    expect(chromeNodes().length, 'the ghost outlived the exit it was scheduled by').toBe(2);
  });

  it('leaves the ghost with no tab stop in it (9b)', () => {
    // 9b asserts `inert` and `aria-hidden` as attributes. This is the
    // consequence they exist for: for 200ms the closing panel's buttons are
    // still in the document, and a Tab that lands on one puts the operator on a
    // control that is about to vanish.
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    openShell();
    closeShell();
    const ghost = requireOne(panels(), `the ghost ${PANEL}`);
    expect(ghost.querySelectorAll('button').length, 'the ghost renders no footer at all').toBe(1);
    expect(
      tabbableWithin(ghost),
      'the closing panel still offers a tab stop; `inert` is on the wrong node',
    ).toEqual([]);
  });

  it('hands Escape back to the dialog beneath once the ghost is gone (9c)', () => {
    // 9c asserts the fall-through *while* the ghost is mounted. This is the
    // instant after, which is where a leaked `dismissStack` entry shows up: the
    // outer dialog answers once and then never again.
    const beneath = vi.fn();
    function Stacked() {
      const [innerOpen, setInnerOpen] = useState(true);
      return (
        <>
          <Dialog open title="Underneath" onDismiss={beneath}>
            <button type="button">Under</button>
          </Dialog>
          <Dialog open={innerOpen} title="On top" onDismiss={() => setInnerOpen(false)}>
            <button type="button">Over</button>
          </Dialog>
          <button type="button" onClick={() => setInnerOpen(false)}>
            Close inner
          </button>
        </>
      );
    }
    render(<Stacked />);
    fireEvent.click(screen.getByRole('button', { name: 'Close inner' }));
    act(() => {
      vi.advanceTimersByTime(EXIT_MS);
    });

    fireEvent.keyDown(document, { key: 'Escape' });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(beneath, 'the dialog beneath answered the first press and then went deaf').toHaveBeenCalledTimes(2);
  });
});

describe('the reduced-motion read asks for the right preference (R9)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  /** A stub that answers one exact query true and every other false. */
  function stubMatchMedia(trueFor: string) {
    const calls: string[] = [];
    const matchMedia = vi.fn((query: string) => {
      calls.push(query);
      return {
        matches: query.replace(/\s+/g, '') === trueFor.replace(/\s+/g, ''),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      };
    });
    vi.stubGlobal('matchMedia', matchMedia);
    return calls;
  }

  function openThenClose() {
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    openShell();
    closeShell();
  }

  it('queries prefers-reduced-motion: reduce by name (9f)', () => {
    // 9f's stub answers `matches: query.includes('prefers-reduced-motion')`,
    // which is true for every spelling of the feature. So it cannot tell
    // `(prefers-reduced-motion: reduce)` from `(prefers-reduced-motion)` or
    // from `no-preference`, and the first of those three is the only one whose
    // `matches` means what the shell acts on.
    const calls = stubMatchMedia('(prefers-reduced-motion: reduce)');
    openThenClose();
    expect(
      calls.filter((query) => /prefers-reduced-motion\s*:\s*reduce/.test(query)),
      `the shell asked for ${JSON.stringify(calls)} rather than for reduce by name`,
    ).not.toEqual([]);
  });

  it('holds the exit when only no-preference matches (9f)', () => {
    // The inversion. Under this stub the reader has asked for motion, so the
    // hold stands — and a shell that queried `no-preference` and read its
    // `matches` as "reduce", or that inverted the test, skips the exit here and
    // passes 9f, where both spellings answer true.
    stubMatchMedia('(prefers-reduced-motion: no-preference)');
    openThenClose();
    expect(
      chromeNodes().length,
      'the exit was skipped for a reader who asked for motion, not for less of it',
    ).toBe(2);
    act(() => {
      vi.advanceTimersByTime(EXIT_MS);
    });
    expect(chromeNodes().length).toBe(0);
  });

  it('reads the preference at close rather than once at module load (9f)', () => {
    // A shell that evaluated `matchMedia` at import time, or memoised it on
    // first mount, answers every later close with the preference as it was
    // then. Both cases above install their stub before the first render and so
    // cannot see it; this one changes the answer between two closes in one
    // mounted tree.
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    openShell();
    closeShell();
    act(() => {
      vi.advanceTimersByTime(EXIT_MS);
    });
    expect(chromeNodes().length).toBe(0);

    stubMatchMedia('(prefers-reduced-motion: reduce)');
    openShell();
    closeShell();
    expect(
      chromeNodes().length,
      'the second close still held the exit; the preference was read once and cached',
    ).toBe(0);
  });
});

// ── Both hook stacks are module-level, and a leak is silent ───────────

describe('an interrupted dialog leaves neither stack dirty', () => {
  it('still answers Escape after a dialog was unmounted mid-exit', () => {
    // `trapStack` and `dismissStack` live at module scope, shared by every
    // dialog in the process. A shell that pushed anything of its own, or whose
    // ghost branch kept the dismisser registered past unmount, leaves a phantom
    // innermost dialog on top — and from then on every dialog in this file, and
    // in every file after it, is silently deaf. Unmounting while the ghost is
    // still mounted is where that would happen, because it is the one path
    // where a timer is pending and a cleanup has to beat it.
    vi.useFakeTimers();
    try {
      for (let round = 0; round < 3; round += 1) {
        const mounted = render(
          <ShellHarness startOpen onDismiss={() => undefined} footer={<button type="button">Withdraw</button>} />,
        );
        closeShell();
        mounted.unmount();
      }
      act(() => {
        vi.advanceTimersByTime(EXIT_MS * 3);
      });
    } finally {
      vi.useRealTimers();
    }
    expect(chromeNodes(), 'a ghost outlived the tree it was rendered in').toEqual([]);

    const onDismiss = vi.fn();
    render(
      <Dialog open title="Fresh" onDismiss={onDismiss}>
        <button type="button">Fresh control</button>
      </Dialog>,
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(
      onDismiss,
      'a dialog mounted after three interrupted exits does not own its own Escape press',
    ).toHaveBeenCalledTimes(1);
  });
});
