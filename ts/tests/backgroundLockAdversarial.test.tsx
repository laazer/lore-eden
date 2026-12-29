/**
 * AC12 adversarially — the lifecycles `backgroundLock.test.tsx` does not drive.
 *
 * It proves the refcount against two holders mounted and unmounted. A refcount
 * is bookkeeping, and bookkeeping fails at the edges of the lifecycle rather
 * than in the middle of it:
 *
 *   1. **StrictMode.** React 18 and 19 mount, unmount and remount every effect
 *      in development. A hook that increments on mount and decrements on
 *      cleanup survives it; one that increments in a `useMemo`, on a render, or
 *      without a matching cleanup leaks a count that is never given back — and
 *      the page behind the last closed dialog stays locked, with nothing on
 *      screen to blame. Every consumer of this kit develops under StrictMode, so
 *      this is the common case, not the exotic one.
 *   2. **The prop flipping rather than the component unmounting.** `Dialog`'s
 *      own test rerenders with `open={false}`, but the hook's tests only
 *      unmount. `locked: true -> false -> true` on one instance is what a
 *      confirm dialog does twice a minute, and an acquire keyed on mount
 *      releases on the first `false` and never re-acquires.
 *   3. **Two holders that measure differently.** The measurement is per-call.
 *      The second dialog to open on a macOS host measures 0 while the first
 *      measured 15, and a lock that writes on every acquire clears the
 *      compensation the first one needs — the page jumps sideways as the second
 *      dialog appears, which reads as the dialog being at fault.
 *   4. **Re-locking after a full release.** The saved `overflow` and the saved
 *      scroll offset must be read again, not remembered from the first cycle. A
 *      value cached at module scope restores the first dialog's background to
 *      every later page.
 *
 * What this file does NOT prove, exactly as the contract suite says: the
 * no-gutter clause on a real host. jsdom has no layout. That is an operator hold.
 */

import { StrictMode } from 'react';
import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useBackgroundLock } from '../src/hooks';

function Holder({
  locked,
  measure,
}: {
  locked: boolean;
  measure?: () => number;
}): null {
  useBackgroundLock(locked, { measureScrollbar: measure });
  return null;
}

const root = (): HTMLElement => document.documentElement;
const scrollbarVar = (): string => root().style.getPropertyValue('--le-scrollbar-size');
const isLocked = (): boolean => root().style.overflow === 'hidden';

let originalOverflow = '';

beforeEach(() => {
  originalOverflow = root().style.overflow;
});

afterEach(() => {
  root().style.overflow = originalOverflow;
  root().style.removeProperty('--le-scrollbar-size');
  root().style.removeProperty('padding-right');
});

describe('StrictMode, which is how every consumer develops', () => {
  it('gives the count back after a double-invoked mount', () => {
    /**
     * StrictMode mounts the effect, runs its cleanup, and mounts it again. A
     * correctly paired acquire/release comes out of that at one and unlocks on
     * unmount; an acquire with no cleanup comes out at two and never unlocks.
     * The leak is invisible until the operator closes the last dialog and finds
     * the page frozen, with no dialog left to blame it on.
     */
    const view = render(
      <StrictMode>
        <Holder locked />
      </StrictMode>,
    );
    expect(isLocked()).toBe(true);
    view.unmount();
    expect(isLocked(), 'the lock survived the unmount, so StrictMode leaked a count').toBe(false);
    expect(scrollbarVar()).toBe('');
  });

  it('leaves the page unlocked after two StrictMode holders come and go', () => {
    const a = render(
      <StrictMode>
        <Holder locked measure={() => 15} />
      </StrictMode>,
    );
    const b = render(
      <StrictMode>
        <Holder locked measure={() => 15} />
      </StrictMode>,
    );
    a.unmount();
    expect(isLocked(), 'one holder left, so the lock must still be held').toBe(true);
    b.unmount();
    expect(isLocked()).toBe(false);
    expect(root().style.paddingRight).toBe('');
  });
});

describe('the prop flipping, rather than the component unmounting', () => {
  it('releases on false and takes the lock again on the next true', () => {
    // What a confirm dialog does: it stays mounted and toggles. An acquire keyed
    // on mount alone locks once and then never again, and the second
    // confirmation scrolls the page behind itself.
    const view = render(<Holder locked={false} measure={() => 15} />);
    expect(isLocked()).toBe(false);

    view.rerender(<Holder locked measure={() => 15} />);
    expect(isLocked()).toBe(true);
    expect(scrollbarVar()).toBe('15px');

    view.rerender(<Holder locked={false} measure={() => 15} />);
    expect(isLocked()).toBe(false);
    expect(scrollbarVar()).toBe('');

    view.rerender(<Holder locked measure={() => 15} />);
    expect(isLocked(), 'the lock did not come back on the second open').toBe(true);
    expect(scrollbarVar()).toBe('15px');
  });

  it('does not double-count a rerender that changes nothing', () => {
    // Three renders with `locked` unchanged must be one acquire. A hook whose
    // effect has no dependency array acquires on every render and comes out of
    // the unmount with a count of two.
    const view = render(<Holder locked />);
    view.rerender(<Holder locked />);
    view.rerender(<Holder locked />);
    view.unmount();
    expect(isLocked(), 'a rerender added a count that the unmount could not give back').toBe(false);
  });
});

describe('two holders that measure differently', () => {
  it('does not let a later zero measurement clear the compensation the first needs', () => {
    /**
     * Per-call measurement, two calls, different answers. On a host with classic
     * scrollbars the first dialog measures 15 and removes the scrollbar; the
     * second dialog, measuring the already-locked document, measures 0. A lock
     * that writes on every acquire replaces `15px` with nothing, and the page
     * shifts sideways at the moment the second dialog opens.
     */
    const first = render(<Holder locked measure={() => 15} />);
    expect(scrollbarVar()).toBe('15px');

    const second = render(<Holder locked measure={() => 0} />);
    expect(scrollbarVar(), 'the second holder cleared the first holder\'s measurement').toBe('15px');
    expect(root().style.paddingRight).toBe('15px');

    second.unmount();
    expect(scrollbarVar(), 'releasing the second holder unwrote the first holder\'s state').toBe(
      '15px',
    );

    first.unmount();
    expect(scrollbarVar()).toBe('');
    expect(root().style.paddingRight).toBe('');
  });

  it('writes nothing when the first holder measured zero, whatever a later one says', () => {
    // The mirror, and the common case on macOS: the host has no scrollbar to
    // remove, so no property is written. A second holder measuring 15 against
    // an already-locked document is measuring an artefact of the lock.
    const first = render(<Holder locked measure={() => 0} />);
    expect(scrollbarVar()).toBe('');

    const second = render(<Holder locked measure={() => 15} />);
    expect(scrollbarVar(), 'a second holder introduced a gutter on a host that had none').toBe('');

    second.unmount();
    first.unmount();
    expect(root().getAttribute('style') ?? '').not.toContain('--le-scrollbar-size');
  });
});

describe('three holders, released in an order nobody designed for', () => {
  it('holds until the last one goes, whichever order they go in', () => {
    const views = [
      render(<Holder locked />),
      render(<Holder locked />),
      render(<Holder locked />),
    ];
    // Middle, last, first: the order a stack of dialogs closed by their
    // backdrops actually produces.
    views[1].unmount();
    expect(isLocked()).toBe(true);
    views[2].unmount();
    expect(isLocked()).toBe(true);
    views[0].unmount();
    expect(isLocked()).toBe(false);
  });
});

describe('re-locking a page that has moved on', () => {
  it('restores the overflow the page had this time, not the one it had last time', () => {
    /**
     * The saved value must be read at each first acquire. Cached at module
     * scope, the first dialog's background is restored to every page that comes
     * after it — a host that set `overflow: clip` for a canvas view gets
     * `scroll` back from a dialog it opened an hour earlier.
     */
    root().style.overflow = 'scroll';
    render(<Holder locked />).unmount();
    expect(root().style.overflow).toBe('scroll');

    root().style.overflow = 'auto';
    render(<Holder locked />).unmount();
    expect(root().style.overflow, 'the restore used a value cached from the first cycle').toBe(
      'auto',
    );
  });

  it('restores the scroll offset the page had at this lock, not at the previous one', () => {
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    const setScrollY = (value: number): void => {
      Object.defineProperty(window, 'scrollY', { value, writable: true, configurable: true });
    };

    setScrollY(137);
    render(<Holder locked />).unmount();
    expect(scrollTo).toHaveBeenLastCalledWith(0, 137);

    setScrollY(42);
    render(<Holder locked />).unmount();
    expect(scrollTo, 'the second lock restored the first lock\'s offset').toHaveBeenLastCalledWith(
      0,
      42,
    );
    scrollTo.mockRestore();
  });

  it('captures the offset at the first acquire, not at the second', () => {
    // Two overlapping dialogs: the page cannot scroll while locked, so an offset
    // read at the second acquire is read from a document whose scroll was
    // already pinned — and the operator is returned to the top of a list they
    // were halfway down.
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    Object.defineProperty(window, 'scrollY', { value: 900, writable: true, configurable: true });

    const a = render(<Holder locked />);
    Object.defineProperty(window, 'scrollY', { value: 0, writable: true, configurable: true });
    const b = render(<Holder locked />);

    b.unmount();
    a.unmount();
    expect(scrollTo).toHaveBeenLastCalledWith(0, 900);
    scrollTo.mockRestore();
  });
});
