/**
 * AC10 and AC11 — the pane that resolves its first paint through the shared
 * call, and does not animate its way into it.
 *
 * `ResizablePane` is the second caller AC10 needs. Without it that criterion is
 * unfalsifiable: a pure function trivially returns the same output for the same
 * input, so "two surfaces agree" tested against one function called twice is
 * green for nothing. The test below imports **both** callers — the resolver
 * directly, as a consumer's real view would, and the component, as the
 * optimistic stand-in does — and compares what each paints.
 *
 * The defect the reference's OPEND-3207 names is the column moving at the
 * handover: the pending placeholder painted one width, the real view painted
 * another, and the operator saw the layout jump at the moment the data arrived.
 * Identical geometry across the handover is the fix, and the pending stand-in
 * is part of this component rather than each caller's own div for exactly that
 * reason.
 *
 * ## What AC11 actually asks for
 *
 * Not "suppress the animation" — "make the first measured paint the final
 * value". A CSS transition starts from a computed-value change between two
 * style change events, so the failure mode is rendering a default width and
 * then setting the resolved one in an effect: two events, one transition, and
 * the operator watches the pane slide in from a width nobody chose. The
 * mechanism therefore belongs to the primitive and not to each caller's memory,
 * which is the whole of the criterion.
 *
 * ## What this file does NOT prove
 *
 * That no animation is visible. jsdom has no layout, no compositor and no
 * transition engine; `getBoundingClientRect()` returns zeros and no
 * `transitionstart` event is ever dispatched. What is asserted is the class
 * **sequence** — settling in the first committed render, gone in a later
 * effect — which is the mechanical trace of the mechanism. Seeing that no pane
 * slides is an operator's judgment on the gallery host, and a green run here is
 * not evidence for it.
 */

import { useLayoutEffect } from 'react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ResizablePane } from '../src/panes';
import { resolvePaneSize } from '../src/style';
import type { PanePreference } from '../src/style';
import { SRC } from './primitiveSourceFixture';

const CONTAINER = 1280;
const CHOSEN: PanePreference = { size: 420, customized: true };
const UNSET: PanePreference = { size: 0, customized: false };

const pane = (): HTMLElement => {
  const el = document.querySelector<HTMLElement>('[data-pane]');
  if (el === null) throw new Error('ResizablePane rendered no element carrying data-pane');
  return el;
};

describe('AC10 — one call, however many surfaces paint it', () => {
  it('paints the size the resolver resolves, for a chosen preference', () => {
    const expected = resolvePaneSize({ container: CONTAINER, preference: CHOSEN });
    render(
      <ResizablePane container={CONTAINER} preference={CHOSEN}>
        content
      </ResizablePane>,
    );
    // Whether the size is painted as `width`, `flex-basis` or a custom property
    // the sheet reads is the implementer's; that the painted number is the
    // resolver's is the criterion.
    expect(pane().style.cssText).toContain(`${expected.size}px`);
  });

  it('paints identical geometry for the real view and its pending stand-in', () => {
    /**
     * The two callers, at the same container and the same saved preference. A
     * one-caller version of this test passes under the defect — which is why
     * the pending stand-in is rendered by the same component rather than by the
     * consumer, and why this assertion compares two renders rather than two
     * calls.
     */
    const real = render(
      <ResizablePane container={CONTAINER} preference={CHOSEN}>
        the real view
      </ResizablePane>,
    );
    const realWidth = pane().style.cssText;
    real.unmount();

    render(
      <ResizablePane container={CONTAINER} preference={CHOSEN} pending>
        the real view
      </ResizablePane>,
    );
    expect(pane().style.cssText).toBe(realWidth);
  });

  it('agrees with the resolver at every container size, unset as well as chosen', () => {
    for (const container of [720, 1280, 2560]) {
      for (const preference of [UNSET, CHOSEN]) {
        const expected = resolvePaneSize({ container, preference });
        const view = render(
          <ResizablePane container={container} preference={preference}>
            content
          </ResizablePane>,
        );
        expect(pane().style.cssText).toContain(`${expected.size}px`);
        view.unmount();
      }
    }
  });

  it('does not compute its own first paint', () => {
    // The scan is what stops the next person inlining the arithmetic "just for
    // the initial width". A component that painted its own number would pass
    // every assertion above on the day it was written and drift the first time
    // the default formula changed.
    const source = readFileSync(join(SRC, 'panes', 'ResizablePane.tsx'), 'utf8');
    expect(source).toMatch(/resolvePaneSize/);
  });

  it('announces the pending stand-in rather than showing a silent rectangle', () => {
    // Skeleton is aria-hidden, so a placeholder on its own is silence. The
    // region carries aria-busy and a visually-hidden word; the rectangle is
    // inside it.
    render(
      <ResizablePane container={CONTAINER} preference={CHOSEN} pending>
        content
      </ResizablePane>,
    );
    const busy = document.querySelector('[aria-busy="true"]');
    expect(busy).not.toBeNull();
    expect(busy?.textContent).toMatch(/loading/i);
  });
});

describe('AC11 — the first measured paint is the final value', () => {
  it('carries the settling marker in the first committed render and drops it after', () => {
    /**
     * The probe is a child, deliberately. React runs a child's layout effects
     * **before** its parent's, so a child reading the DOM in `useLayoutEffect`
     * sees the tree exactly as the first commit left it — with the marker still
     * on — while the parent's own layout effect, which removes it, has not run.
     * That ordering is the only window in which the first-paint state is
     * observable without a browser.
     */
    const seen: string[] = [];
    function Probe(): null {
      useLayoutEffect(() => {
        seen.push(
          document.querySelector('[data-pane]')?.hasAttribute('data-settling') === true
            ? 'settling'
            : 'settled',
        );
      }, []);
      return null;
    }

    render(
      <ResizablePane container={CONTAINER} preference={CHOSEN}>
        <Probe />
      </ResizablePane>,
    );

    expect(seen).toEqual(['settling']);
    // Removed in a later effect, so the transition is live for every size change
    // after the first. A marker that stayed would mean the pane never animates
    // a drag either, which is not what AC11 asks for.
    expect(pane().hasAttribute('data-settling')).toBe(false);
  });

  it('removes the marker in a layout effect, not in a passive one', () => {
    // `useEffect` runs after paint, so the browser gets one frame with the
    // marker still on and the transition still dead — which reintroduces
    // exactly the frame this mechanism exists to remove, in the other
    // direction. Asserted against the source because the difference is one
    // frame and jsdom paints none.
    const source = readFileSync(join(SRC, 'panes', 'ResizablePane.tsx'), 'utf8');
    expect(source).toMatch(/useLayoutEffect/);
  });

  it('is what the stylesheet suppresses the transition from', () => {
    const sheet = readFileSync(join(SRC, 'panes', 'paneChrome.css'), 'utf8');
    const rule = /\[data-settling\][^{]*\{([^}]*)\}/.exec(sheet)?.[1] ?? '';
    expect(rule).not.toBe('');
    expect(rule).toMatch(/transition:\s*none/);
  });

  it('does not animate a size that merely re-rendered', () => {
    // Re-rendering with the same preference must not put the marker back: that
    // would make every unrelated parent render kill the drag animation.
    const view = render(
      <ResizablePane container={CONTAINER} preference={CHOSEN}>
        content
      </ResizablePane>,
    );
    view.rerender(
      <ResizablePane container={CONTAINER} preference={CHOSEN}>
        content again
      </ResizablePane>,
    );
    expect(pane().hasAttribute('data-settling')).toBe(false);
    expect(screen.getByText('content again')).toBeInTheDocument();
  });
});
