/**
 * `Dialog` and `ConfirmDialog`, as behaviour — R1, R2, R3, R4, R5, R9, R10.
 *
 * The rendered half of the Dialog shell's specification (artifact `370b3e8e`).
 * The source-and-stylesheet half is `dialogContract.test.ts`, and the server
 * render is `dialogServer.test.tsx`; neither can be asserted here, because
 * jsdom has no CSS engine and this file runs in a DOM.
 *
 * ## Why the presses land on `document`
 *
 * Both hooks listen on `document`, deliberately — `useDialogFocusTrap.ts:227`
 * and `useDialogDismiss.ts:77` — because a portalled subtree's React events do
 * not bubble through the DOM tree the panel is now in. A test that dispatched
 * Escape on the panel would pass vacuously, or not at all. Every key press
 * below is therefore `fireEvent.keyDown(document, …)`.
 *
 * ## Why the trap assertions read `tabbableWithin`
 *
 * jsdom reports every element at zero size, so "focusable" here can only mean
 * "matches the hook's own filter" — the hook says so itself at
 * `useDialogFocusTrap.ts:138-142`. Importing the hook's function rather than
 * restating a selector is what keeps the test asking the same question the
 * implementation answers; a second hand-written selector would drift, and the
 * drift would read as a passing trap.
 *
 * ## Why `matchMedia` is stubbed rather than assumed
 *
 * `window.matchMedia` is **undefined** in this jsdom (measured: jsdom 25 under
 * vitest 2.1.9 reports `typeof window.matchMedia === 'undefined'`). R9's exit
 * hold is skipped under `prefers-reduced-motion: reduce`, read through
 * `matchMedia` because vitest stubs `.css` imports and no stylesheet exists at
 * runtime for a media query to apply to. So the shell has to survive the
 * property being absent — asserted directly in the control below — and the
 * reduced-motion case installs a stub rather than hoping for one.
 */

import { useState } from 'react';
import type { ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmDialog, Dialog } from '../src/controls';
import { EXIT_MS } from '../src/controls/Dialog';
import { tabbableWithin } from '../src/hooks/useDialogFocusTrap';

function Harness({
  onConfirm = vi.fn(),
  busy = false,
  reasonLabel,
}: {
  onConfirm?: (reason: string) => void;
  busy?: boolean;
  reasonLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      <button type="button">Behind</button>
      <ConfirmDialog
        open={open}
        title="Discredit this learning?"
        confirmLabel="Discredit"
        confirmConsequence="Withdraws the learning from every future briefing; the record stays readable."
        reasonLabel={reasonLabel}
        busy={busy}
        onCancel={() => setOpen(false)}
        onConfirm={onConfirm}
      />
    </>
  );
}

const open = () => fireEvent.click(screen.getByRole('button', { name: 'Open' }));

describe('ConfirmDialog', () => {
  it('takes focus on open, holds it, and gives it back on close', () => {
    render(<Harness />);
    const opener = screen.getByRole('button', { name: 'Open' });
    opener.focus();
    open();
    const dialog = screen.getByRole('dialog', { name: 'Discredit this learning?' });
    expect(dialog.contains(document.activeElement)).toBe(true);

    const confirm = screen.getByRole('button', { name: 'Discredit' });
    confirm.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }));

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('will not confirm until a non-blank reason is given, and passes it trimmed', () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} reasonLabel="Reason" />);
    open();
    const confirm = screen.getByRole('button', { name: 'Discredit' });
    expect(confirm).toBeDisabled();

    fireEvent.change(screen.getByRole('textbox', { name: 'Reason' }), { target: { value: '   ' } });
    expect(confirm).toBeDisabled();

    fireEvent.change(screen.getByRole('textbox', { name: 'Reason' }), {
      target: { value: '  wrong since 3.45 ' },
    });
    fireEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith('wrong since 3.45');
  });

  it('while busy, nothing dismisses it and nothing fires twice', () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} busy />);
    open();
    expect(screen.getByRole('button', { name: 'Discredit' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('asks for no reason when given no reason label', () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    open();
    expect(screen.queryByRole('textbox')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Discredit' }));
    expect(onConfirm).toHaveBeenCalledWith('');
  });
});

// ── The shell ─────────────────────────────────────────────────────────
//
// Everything below drives `Dialog` itself. The four cases above are R3's 3b,
// and their assertions are unchanged — which is the whole of what "no API
// change" can mean inside a suite.

/**
 * The shell's two chrome nodes, by the classes the plan moves out of
 * `controls.css` into `dialog.css`.
 *
 * Named rather than found by role: the backdrop carries `role="presentation"`
 * precisely so assistive technology does not meet it, so there is no role to
 * query it by; and the panel is wanted here in both its live and its ghost
 * state — the ghost has no `role="dialog"` at all (R9), which is the property
 * being asserted and therefore cannot also be the handle.
 */
const BACKDROP = '.le-dialog-backdrop';
const PANEL = '.le-dialog';

const backdrop = () => document.querySelector<HTMLElement>(BACKDROP);
const panel = () => document.querySelector<HTMLElement>(PANEL);
const chromeNodes = () => [...document.querySelectorAll<HTMLElement>(`${BACKDROP}, ${PANEL}`)];

function requireBackdrop(): HTMLElement {
  const found = backdrop();
  expect(found, `no ${BACKDROP} in the document; the shell renders no scrim`).toBeTruthy();
  return found!;
}

function requirePanel(): HTMLElement {
  const found = panel();
  expect(found, `no ${PANEL} in the document; the shell renders no panel`).toBeTruthy();
  return found!;
}

interface ShellHarnessProps {
  dismissOnBackdropClick?: boolean;
  wide?: boolean;
  closeLabel?: string;
  subtitle?: ReactNode;
  footer?: ReactNode;
  children?: ReactNode;
  onDismiss?: () => void;
  /** Whether the dialog is up before anything is clicked. */
  startOpen?: boolean;
}

/**
 * A dialog with an opener outside it, which is what R1's 1d needs: focus
 * restore is only observable against an element that is neither `<body>` nor
 * inside the panel.
 */
function ShellHarness({
  dismissOnBackdropClick,
  wide,
  closeLabel,
  subtitle,
  footer,
  children,
  onDismiss,
  startOpen = false,
}: ShellHarnessProps) {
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
        subtitle={subtitle}
        footer={footer}
        closeLabel={closeLabel}
        wide={wide}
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

describe('Dialog — dismissal and restore (R1)', () => {
  it('calls onDismiss on Escape even with dismissOnBackdropClick false (1a)', () => {
    // The prop does not reach Escape. AC5 enumerates five unconditional things
    // and the backdrop click is not among them, which is the reading the spec
    // settled and this is the assertion that holds it.
    const onDismiss = vi.fn();
    render(<ShellHarness startOpen dismissOnBackdropClick={false} onDismiss={onDismiss} />);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('ignores a backdrop press with dismissOnBackdropClick false (1b)', () => {
    const onDismiss = vi.fn();
    render(<ShellHarness startOpen dismissOnBackdropClick={false} onDismiss={onDismiss} />);
    fireEvent.click(requireBackdrop());
    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('dismisses on the backdrop by default and never on the panel (1c)', () => {
    const onDismiss = vi.fn();
    render(<ShellHarness startOpen onDismiss={onDismiss} />);

    fireEvent.click(requirePanel());
    expect(onDismiss, 'a press on the panel is a press inside the dialog').not.toHaveBeenCalled();

    fireEvent.click(requireBackdrop());
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('puts focus back on the opener, not on <body>, at close (1d)', () => {
    // The naive implementation keeps the trap attached until the exit finishes
    // and defers this by EXIT_MS. No timer is advanced here on purpose: R9 is
    // what makes "already restored" true, and this is what sees it.
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    const opener = screen.getByRole('button', { name: 'Open' });
    opener.focus();
    openShell();
    expect(requirePanel().contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
    expect(document.activeElement).not.toBe(document.body);
  });

  it('hands Escape to the innermost dialog only (1e)', () => {
    const outer = vi.fn();
    const inner = vi.fn();
    render(
      <>
        <Dialog open title="Underneath" onDismiss={outer}>
          <button type="button">Under</button>
        </Dialog>
        <Dialog open title="On top" onDismiss={inner}>
          <button type="button">Over</button>
        </Dialog>
      </>,
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
  });
});

describe('Dialog — the title is the accessible name (R2)', () => {
  it('resolves the dialog by its title through aria-labelledby (2a)', () => {
    render(<ShellHarness startOpen />);
    const found = screen.getByRole('dialog', { name: 'Withdraw this learning' });
    const labelledBy = found.getAttribute('aria-labelledby');
    expect(labelledBy, 'the panel carries no aria-labelledby').toBeTruthy();
    const heading = document.getElementById(labelledBy!);
    expect(heading, `no element carries id ${labelledBy}`).toBeTruthy();
    expect(heading!.tagName).toBe('H2');
    expect(heading!.textContent).toBe('Withdraw this learning');
  });

  it('carries no aria-label, so the name cannot differ from the text on screen (2b)', () => {
    render(<ShellHarness startOpen />);
    expect(requirePanel().hasAttribute('aria-label')).toBe(false);
  });

  it('renders a close button only when closeLabel is given (2c)', () => {
    const { unmount } = render(<ShellHarness startOpen />);
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    expect(
      tabbableWithin(requirePanel()),
      'a dialog with no children, no footer and no closeLabel renders no buttons of its own',
    ).toEqual([]);
    unmount();

    render(<ShellHarness startOpen closeLabel="Close" />);
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
  });

  it('gives every button inside the panel an accessible name (2d)', () => {
    render(
      <ShellHarness
        startOpen
        closeLabel="Close"
        footer={
          <>
            <button type="button">Cancel</button>
            <button type="button">Withdraw</button>
          </>
        }
      />,
    );
    const buttons = [...requirePanel().querySelectorAll('button')];
    expect(buttons.length).toBeGreaterThanOrEqual(3);
    const nameless = buttons.filter(
      (button) => !(button.textContent || button.getAttribute('aria-label') || '').trim(),
    );
    expect(nameless.map((button) => button.outerHTML)).toEqual([]);
  });

  it('puts the close button LAST in the tab order, not first (2e)', () => {
    // D7, and the one a reviewer may read as backwards. Escape already serves
    // the keyboard unconditionally, so the close button exists for the pointer,
    // and a dialog whose first Tab stop is "Close" buries what the operator
    // came for. Document order is the tab order; no positive tabindex exists.
    render(
      <ShellHarness
        startOpen
        closeLabel="Close"
        footer={
          <>
            <button type="button">Cancel</button>
            <button type="button">Withdraw</button>
          </>
        }
      />,
    );
    const order = tabbableWithin(requirePanel());
    const close = screen.getByRole('button', { name: 'Close' });
    expect(order.length).toBeGreaterThanOrEqual(3);
    expect(order[order.length - 1]).toBe(close);
    expect(order[0]).not.toBe(close);
  });

  it('describes the dialog by its subtitle, and only when one is given (2f)', () => {
    const { unmount } = render(<ShellHarness startOpen />);
    expect(requirePanel().hasAttribute('aria-describedby')).toBe(false);
    unmount();

    render(<ShellHarness startOpen subtitle="It leaves every future briefing." />);
    const describedBy = requirePanel().getAttribute('aria-describedby');
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy!)?.textContent).toBe(
      'It leaves every future briefing.',
    );
  });
});

describe('Dialog — the unconditional five (R4)', () => {
  /** Every combination of the optional props, as a table rather than eight copies. */
  const COMBINATIONS: ShellHarnessProps[] = [
    {},
    { closeLabel: 'Close' },
    { wide: true },
    { dismissOnBackdropClick: false },
    { children: <p>Body copy.</p> },
    { footer: <button type="button">Withdraw</button> },
    { closeLabel: 'Close', wide: true, dismissOnBackdropClick: false },
    {
      closeLabel: 'Close',
      wide: true,
      dismissOnBackdropClick: false,
      subtitle: 'Subtitle',
      children: <p>Body copy.</p>,
      footer: <button type="button">Withdraw</button>,
    },
  ];

  it.each(COMBINATIONS.map((props, index) => [index, props] as const))(
    'carries role, aria-modal and the title as its name for combination %i (4c)',
    (_index, props) => {
      render(<ShellHarness startOpen {...props} />);
      const found = screen.getByRole('dialog', { name: 'Withdraw this learning' });
      expect(found.getAttribute('role')).toBe('dialog');
      expect(found.getAttribute('aria-modal')).toBe('true');
      const heading = document.getElementById(found.getAttribute('aria-labelledby') ?? '');
      expect(heading?.textContent).toBe('Withdraw this learning');
    },
  );

  it('moves focus to the first tabbable element on open (4e)', () => {
    render(
      <ShellHarness
        footer={
          <>
            <button type="button">Cancel</button>
            <button type="button">Withdraw</button>
          </>
        }
      >
        <input aria-label="Reason" />
      </ShellHarness>,
    );
    openShell();
    const order = tabbableWithin(requirePanel());
    expect(order.length).toBeGreaterThan(1);
    expect(document.activeElement).toBe(order[0]);
  });

  it('lets something inside choose better, through autoFocus (4e)', () => {
    render(
      <ShellHarness footer={<button type="button">Withdraw</button>}>
        <input aria-label="First" />
        <input aria-label="Reason" autoFocus />
      </ShellHarness>,
    );
    openShell();
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Reason' }));
  });
});

describe('Dialog — the trap holds at both edges (R5)', () => {
  /** A dialog with three tab stops, so first and last are distinguishable. */
  function trapped() {
    render(
      <ShellHarness
        startOpen
        footer={
          <>
            <button type="button">Cancel</button>
            <button type="button">Withdraw</button>
          </>
        }
      >
        <input aria-label="Reason" />
      </ShellHarness>,
    );
    const found = requirePanel();
    const order = tabbableWithin(found);
    expect(order.length, 'the harness renders other than three tab stops').toBe(3);
    return { panel: found, order };
  }

  it('wraps forward off the last tabbable element (5a)', () => {
    const { panel: found, order } = trapped();
    order[order.length - 1].focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(found.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(order[0]);
  });

  it('wraps backward off the first tabbable element (5b)', () => {
    // The symmetric branch at useDialogFocusTrap.ts:203-211, which no landed
    // test executed. One Tab inferred to cover both directions is 5e's defect.
    const { panel: found, order } = trapped();
    order[0].focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(found.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(order[order.length - 1]);
  });

  it('pulls focus back when it reaches the page behind by any route (5c)', () => {
    const { panel: found } = trapped();
    const behind = screen.getByRole('button', { name: 'Behind' });
    behind.focus();
    expect(found.contains(document.activeElement)).toBe(false);

    fireEvent.keyDown(document, { key: 'Tab' });
    expect(found.contains(document.activeElement)).toBe(true);
  });

  it('holds focus on the panel itself when nothing inside is tabbable (5d)', () => {
    // The case ConfirmDialog never reaches, because it always has a button. A
    // message with only a close affordance — omitted — is a real shape, and
    // without this Tab walks out into the page the scrim is covering.
    render(
      <ShellHarness startOpen>
        <p>Nothing here takes a tab stop.</p>
      </ShellHarness>,
    );
    const found = requirePanel();
    expect(tabbableWithin(found)).toEqual([]);
    expect(found.getAttribute('tabindex')).toBe('-1');
    expect(document.activeElement).toBe(found);

    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(found);
    expect(document.activeElement).not.toBe(screen.getByRole('button', { name: 'Behind' }));
  });
});

describe('Dialog — the exit costs the operator nothing (R9)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** An open dialog with an opener that is not `<body>`, then closed from outside. */
  function openThenClose() {
    render(<ShellHarness footer={<button type="button">Withdraw</button>} />);
    const opener = screen.getByRole('button', { name: 'Open' });
    opener.focus();
    openShell();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    closeShell();
    return opener;
  }

  it('is out of the accessibility tree and off the keyboard at the instant of close (9a)', () => {
    const opener = openThenClose();
    // No timer advanced: everything asserted here is synchronous at close, and
    // a test that advanced first could not tell "synchronous" from "eventually".
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('marks both remaining nodes aria-hidden and inert (9b)', () => {
    openThenClose();
    const ghosts = chromeNodes();
    expect(ghosts.length, 'the exit renders no ghost at all').toBe(2);
    for (const node of ghosts) {
      expect(node.getAttribute('aria-hidden'), node.className).toBe('true');
      expect(node.hasAttribute('inert'), `${node.className} is not inert`).toBe(true);
    }
  });

  it('lets an Escape press through to whatever is beneath (9c)', () => {
    // The assertion that proves the ghost is a ghost rather than a 200ms dead
    // zone where the operator's Escape goes nowhere.
    const beneath = vi.fn();
    function Stacked() {
      const [innerOpen, setInnerOpen] = useState(true);
      return (
        <>
          <Dialog open title="Underneath" onDismiss={beneath}>
            <button type="button">Under</button>
          </Dialog>
          <Dialog
            open={innerOpen}
            title="On top"
            onDismiss={() => {
              setInnerOpen(false);
            }}
          >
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
    expect(screen.getByRole('dialog', { name: 'Underneath' })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(beneath).toHaveBeenCalledTimes(1);
  });

  it('unmounts both nodes after EXIT_MS (9d)', () => {
    openThenClose();
    expect(chromeNodes().length).toBe(2);
    act(() => {
      vi.advanceTimersByTime(EXIT_MS);
    });
    expect(chromeNodes().map((node) => node.className)).toEqual([]);
  });

  it('holds the exit even where matchMedia does not exist (9f, control)', () => {
    // jsdom 25 under vitest 2.1.9 ships no `window.matchMedia`. The shell has
    // to read the preference without assuming the property, or every case above
    // throws on close — so this is the control that says the stub below tests
    // reduced motion rather than the absence of an API.
    expect(typeof window.matchMedia).toBe('undefined');
    openThenClose();
    expect(chromeNodes().length).toBe(2);
  });

  it('skips the hold entirely under prefers-reduced-motion (9f)', () => {
    const matchMedia = vi.fn((query: string) => ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));
    vi.stubGlobal('matchMedia', matchMedia);
    try {
      openThenClose();
      // No timer advance at all: a reader who asked for less motion gets the
      // panel removed, not a shorter animation.
      expect(chromeNodes().map((node) => node.className)).toEqual([]);
      expect(matchMedia).toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('Dialog — the panel is reachable (R10)', () => {
  it('portals both nodes to document.body (10a)', () => {
    const { container } = render(<ShellHarness startOpen />);
    expect(
      container.querySelector(PANEL),
      'the panel renders in place rather than through a portal',
    ).toBeNull();
    expect(container.querySelector(BACKDROP)).toBeNull();
    expect(requirePanel().parentElement).toBe(document.body);
    expect(requireBackdrop().parentElement).toBe(document.body);
  });

  it('renders data-wide only when wide is given (10d)', () => {
    const { unmount } = render(<ShellHarness startOpen />);
    expect(requirePanel().hasAttribute('data-wide')).toBe(false);
    unmount();

    render(<ShellHarness startOpen wide />);
    expect(requirePanel().hasAttribute('data-wide')).toBe(true);
  });
});

describe('ConfirmDialog rebuilt on Dialog (R3)', () => {
  it('claims the Escape press while busy instead of letting it fall through (3d)', () => {
    // The one behaviour that changes, and the only test that can see it. Today
    // `ConfirmDialog` passes `undefined` while busy, which registers nothing
    // (`useDialogDismiss.ts:54` is `Boolean(onDismiss)`), so the press reaches
    // the dialog stacked beneath it. After the rebuild it passes a no-op and
    // `dismissOnBackdropClick={false}`, so the press stops here.
    const beneath = vi.fn();
    const onCancel = vi.fn();
    const onConfirm = vi.fn();
    render(
      <>
        <Dialog open title="Underneath" onDismiss={beneath}>
          <button type="button">Under</button>
        </Dialog>
        <ConfirmDialog
          open
          busy
          title="Discredit this learning?"
          confirmLabel="Discredit"
          confirmConsequence="Withdraws the learning from every future briefing; the record stays readable."
          onCancel={onCancel}
          onConfirm={onConfirm}
        />
      </>,
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onCancel, 'a busy dialog does not close').not.toHaveBeenCalled();
    expect(beneath, 'the press fell through to the dialog beneath').not.toHaveBeenCalled();
    expect(screen.getByRole('dialog', { name: 'Discredit this learning?' })).toBeInTheDocument();
  });

  it('ignores a backdrop press while busy (3d)', () => {
    const onCancel = vi.fn();
    render(
      <ConfirmDialog
        open
        busy
        title="Discredit this learning?"
        confirmLabel="Discredit"
        confirmConsequence="Withdraws the learning from every future briefing; the record stays readable."
        onCancel={onCancel}
        onConfirm={vi.fn()}
      />,
    );
    fireEvent.click(requireBackdrop());
    expect(onCancel).not.toHaveBeenCalled();
  });
});
