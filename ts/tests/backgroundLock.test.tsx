/**
 * AC12 — the dialog primitive owns the background lock: refcounted,
 * order-independent, keyed on the document, with the removed scrollbar's size
 * exposed to CSS and **nothing at all** written when there is none.
 *
 * This is the criterion where a green suite most easily means nothing, so the
 * measurement is read through an injectable seam and every test below says
 * which branch it is driving.
 *
 * ## The measured environment fact this file is built around
 *
 * In this suite's jsdom, `window.innerWidth` is 1024 and
 * `document.documentElement.clientWidth` is **0**. The reference formula —
 * `Math.max(0, innerWidth - documentElement.clientWidth)` — therefore evaluates
 * to **1024**, and the `Math.max(0, …)` clamp does not catch it because 1024 is
 * already positive. A lock that measures inline writes
 * `--le-scrollbar-size: 1024px` in every test in this package, and a test that
 * asserted "the property carries the measurement" would pass on that number:
 * positive, plausible, and three orders of magnitude wrong. The first test here
 * is the control that pins the fact, so the seam is not taken on trust.
 *
 * On macOS with overlay scrollbars the real answer is **0**, so the zero branch
 * is the common case on the machine this kit is developed on — which is why
 * both branches are driven explicitly and neither is inferred from the other.
 *
 * ## What this file does NOT prove
 *
 * AC12's no-gutter clause on a real host. jsdom has no layout and no
 * compositor; whether a backdrop stays centred, and whether a host whose root
 * never had a scrollbar gains a gutter, is visible only by opening a dialog in
 * the gallery host on a machine with classic scrollbars and again with overlay
 * ones. That is an operator hold on this ticket, and a green run of this file
 * must not be reported as evidence for it.
 */

import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Dialog } from '../src/controls';
import { useBackgroundLock } from '../src/hooks';

/** A component that holds the lock for as long as it says it is locked. */
function Locker({
  locked,
  measure,
  doc,
}: {
  locked: boolean;
  measure?: () => number;
  doc?: Document;
}): null {
  useBackgroundLock(locked, { measureScrollbar: measure, doc });
  return null;
}

const root = (): HTMLElement => document.documentElement;
const scrollbarVar = (target: HTMLElement = root()): string =>
  target.style.getPropertyValue('--le-scrollbar-size');

let originalOverflow = '';

beforeEach(() => {
  originalOverflow = root().style.overflow;
});

afterEach(() => {
  // The lock's own cleanup is what is under test; this is the belt for a test
  // that fails mid-way and would otherwise leave the next file's document
  // locked.
  root().style.overflow = originalOverflow;
  root().style.removeProperty('--le-scrollbar-size');
  root().style.removeProperty('padding-right');
});

describe('the environment fact the seam exists for', () => {
  it('reports a document width of 0 against an innerWidth of 1024', () => {
    expect(document.documentElement.clientWidth).toBe(0);
    expect(window.innerWidth).toBe(1024);
  });
});

describe('one lock per document, refcounted', () => {
  it('holds while either of two overlapping dialogs still wants it, released A then B', () => {
    const a = render(<Locker locked />);
    expect(root().style.overflow).toBe('hidden');

    const b = render(<Locker locked />);
    expect(root().style.overflow).toBe('hidden');

    a.unmount();
    // The failure this orders against: a boolean instead of a count, so the
    // first dialog to close unlocks the page behind the second one that is
    // still open.
    expect(root().style.overflow).toBe('hidden');

    b.unmount();
    expect(root().style.overflow).not.toBe('hidden');
  });

  it('holds just the same when they are released in the other order, B then A', () => {
    // Order independence is the whole of "released in any order". Asserting one
    // order proves a counter that happens to be decremented; asserting both
    // proves it is a counter.
    const a = render(<Locker locked />);
    const b = render(<Locker locked />);
    b.unmount();
    expect(root().style.overflow).toBe('hidden');
    a.unmount();
    expect(root().style.overflow).not.toBe('hidden');
  });

  it('releases exactly once, leaving the page as it found it', () => {
    root().style.overflow = 'scroll';
    const view = render(<Locker locked />);
    view.unmount();
    expect(root().style.overflow).toBe('scroll');
  });

  it('writes nothing while it is not locked', () => {
    render(<Locker locked={false} measure={() => 15} />);
    expect(root().style.overflow).not.toBe('hidden');
    expect(scrollbarVar()).toBe('');
  });
});

describe('the scroll position', () => {
  it('is restored exactly, including a non-zero offset', () => {
    // jsdom has no layout, so the preservation mechanism itself — a negative
    // `top`, a saved offset, anything else — is not observable. What IS
    // observable is that the exact offset is put back, so that is what is
    // asserted, and the mechanism is the implementer's.
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    Object.defineProperty(window, 'scrollY', { value: 137, writable: true, configurable: true });

    const view = render(<Locker locked />);
    view.unmount();

    expect(scrollTo).toHaveBeenCalledWith(0, 137);
  });
});

describe('the scrollbar measurement, both branches', () => {
  it('exposes a positive measurement to CSS and compensates for it', () => {
    render(<Locker locked measure={() => 15} />);
    expect(scrollbarVar()).toBe('15px');
    // The compensation is what stops the page jumping sideways as the scrollbar
    // goes; the custom property is what lets a backdrop stay centred while
    // painting across the whole viewport.
    expect(root().style.paddingRight).toBe('15px');
  });

  it('writes NOTHING when the measurement is 0 — not "0px", and not a zero padding', () => {
    /**
     * The no-gutter clause's mechanical half. A host whose root never had a
     * scrollbar — every macOS machine with overlay scrollbars — must come out
     * of this with no property and no padding at all: `0px` is a declaration a
     * consumer stylesheet can inherit, read and compute against, and a
     * zero-width padding is still a padding somebody will later "tidy".
     */
    render(<Locker locked measure={() => 0} />);
    expect(scrollbarVar()).toBe('');
    expect(root().style.paddingRight).toBe('');
    expect(root().getAttribute('style') ?? '').not.toContain('--le-scrollbar-size');
  });

  it('takes the measurement from the seam rather than measuring inline', () => {
    // If the hook measured the document itself, this would be 1024px — see this
    // file's header. The seam is the only reason the two branches above are
    // assertable at all.
    render(<Locker locked measure={() => 7} />);
    expect(scrollbarVar()).toBe('7px');
    expect(scrollbarVar()).not.toBe('1024px');
  });

  it('removes the property and the padding on release', () => {
    const view = render(<Locker locked measure={() => 15} />);
    view.unmount();
    expect(scrollbarVar()).toBe('');
    expect(root().style.paddingRight).toBe('');
  });
});

describe('the lock belongs to a document, not to the module', () => {
  it('locks the document it was given and leaves the other alone', () => {
    /**
     * A refcount stored on the module breaks "one lock per document" in a
     * multi-document host — an iframe, a popout window — in the quietest
     * possible way: the second document's dialog decrements the first
     * document's count, and the page behind an open dialog scrolls again.
     */
    const other = document.implementation.createHTMLDocument('popout');
    const view = render(<Locker locked doc={other} />);
    expect(other.documentElement.style.overflow).toBe('hidden');
    expect(root().style.overflow).not.toBe('hidden');
    view.unmount();
    expect(other.documentElement.style.overflow).not.toBe('hidden');
  });
});

describe('the Dialog owns it, so no consumer has to', () => {
  it('locks while it is open and releases when it closes', () => {
    // loregarden's ModalShell writes nothing to the background today, so this
    // is an addition to the shared primitive rather than a port — and the
    // reason it belongs in the primitive is that forty hand-written modals got
    // forty different subsets of it right.
    const view = render(
      <Dialog open title="Remove the worktree" onDismiss={() => undefined}>
        body
      </Dialog>,
    );
    expect(root().style.overflow).toBe('hidden');

    view.rerender(
      <Dialog open={false} title="Remove the worktree" onDismiss={() => undefined}>
        body
      </Dialog>,
    );
    expect(root().style.overflow).not.toBe('hidden');
  });

  it('does not leave the page locked when it unmounts while open', () => {
    // The error-boundary unwind: a dialog that is torn down rather than closed.
    // A lock released only in the close handler leaves the background locked
    // with no dialog on screen and no way to get it back.
    const view = render(
      <Dialog open title="Remove the worktree" onDismiss={() => undefined}>
        body
      </Dialog>,
    );
    view.unmount();
    expect(root().style.overflow).not.toBe('hidden');
  });
});
