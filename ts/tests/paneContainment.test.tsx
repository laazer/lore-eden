/**
 * AC10, the rendered half — containment does not move an anchored panel.
 *
 * ## What this file can prove, and what it cannot
 *
 * `container-type: inline-size` applies **style and inline-size containment**
 * plus an independent formatting context. It does **not** apply layout
 * containment (CSS Contain 2 / CSS Conditional 5), so a `position: fixed`
 * descendant still positions against the viewport rather than against the new
 * containment context. That is the risk worth testing: if containment had
 * applied layout containment, every menu, context menu and command palette in
 * the kit would start positioning against the pane shell the moment the
 * declaration landed, and nothing in `ts/tests` reads a rendered coordinate.
 *
 * `useAnchoredPanelPosition` is where that would show up, and its positions are
 * pure arithmetic over two rects and the viewport. So this file pins those
 * numbers against the same stubbed rects the existing
 * `tests/anchoredPanel.test.tsx` uses: if the containment change alters the
 * hook's inputs or its output, these are the assertions that go red.
 *
 * **The `offsetWidth` half of AC10 is not proven here, and no test in this
 * repository can prove it.** jsdom has no layout engine — `offsetWidth` is 0
 * for every element and `getBoundingClientRect` returns zeros — which
 * `tests/anchoredPanel.test.tsx:12` already states as this suite's standing
 * condition. "The shell's `offsetWidth` is unchanged by a wider-than-shell
 * child" is a real browser's observation; asserting `0 === 0` under jsdom would
 * be a green test for a property nobody measured, which is worse than an absent
 * one. The declaration-level half — `container-type: inline-size` on the pane
 * shell, `@container` at 340 and 720 — is asserted in
 * `tests/stylesheetContract.test.ts`, and the containment observation is
 * recorded as an open claim on the ticket for a stage with a browser.
 */

import { renderHook } from '@testing-library/react';
import type { RefObject } from 'react';
import { afterEach, describe, expect, it } from 'vitest';

import { useAnchoredPanelPosition } from '../src/hooks/useAnchoredPanelPosition';

/** The hook's own constants, restated so the expectations read as arithmetic. */
const VIEWPORT_PADDING = 8;
const PANEL_GAP = 6;

const ORIGINAL_WIDTH = window.innerWidth;
const ORIGINAL_HEIGHT = window.innerHeight;

function viewport(width: number, height: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
  Object.defineProperty(window, 'innerHeight', { value: height, configurable: true });
}

afterEach(() => {
  viewport(ORIGINAL_WIDTH, ORIGINAL_HEIGHT);
  document.body.innerHTML = '';
});

/**
 * An attached element reporting the rect it was given rather than jsdom's zeros.
 *
 * The idiom is `tests/anchoredPanel.test.tsx:46-53`, reused deliberately: if
 * the two files stubbed differently, a disagreement between them would read as
 * a behaviour change rather than as a fixture difference.
 */
function elementWithRect(rect: Partial<DOMRect>): HTMLElement {
  const element = document.createElement('div');
  document.body.appendChild(element);
  const full = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect };
  element.getBoundingClientRect = () => ({ ...full, toJSON: () => full }) as DOMRect;
  return element;
}

function refTo(element: HTMLElement): RefObject<HTMLElement | null> {
  return { current: element };
}

/**
 * A trigger inside a shell narrower than the panel it opens.
 *
 * This is the configuration containment would break if it applied layout
 * containment: the panel (260px) is wider than the shell it is nested in
 * (200px), so a panel positioned against the containment context would be
 * clamped to the shell and a panel positioned against the viewport would not.
 */
function narrowShellCase() {
  const trigger = elementWithRect({ top: 100, bottom: 120, left: 40, right: 240, width: 200 });
  const panel = elementWithRect({ width: 260, height: 180 });
  // Refs built ONCE, outside any render callback. A fresh `{ current: … }`
  // literal per render changes the effect's deps every time, and
  // set-state → render → new literal → set-state is "Maximum update depth
  // exceeded" rather than a mispositioned panel — the trap
  // `useAnchoredPanelPosition`'s own docstring describes for the point anchor.
  return { trigger, panel, triggerRef: refTo(trigger), panelRef: refTo(panel) };
}

describe('an anchored panel positions against the viewport, not the pane shell (AC10)', () => {
  it('control: the stubbed rects are what the hook reads', () => {
    // Without this, every coordinate below could be jsdom's zeros agreeing with
    // an expectation that happens to be zero too.
    const { trigger, panel } = narrowShellCase();
    expect(trigger.getBoundingClientRect().bottom).toBe(120);
    expect(panel.getBoundingClientRect().width).toBe(260);
  });

  it('places the panel below the trigger at the viewport gap, unclamped by the narrow shell', () => {
    viewport(1280, 800);
    const { triggerRef, panelRef } = narrowShellCase();
    const { result } = renderHook(() =>
      useAnchoredPanelPosition(true, triggerRef, panelRef, { align: 'right' }),
    );
    expect(result.current).toMatchObject({
      position: 'fixed',
      top: 120 + PANEL_GAP,
      // align: 'right' → trigger.right - panel.width = 240 - 260 = -20, which
      // the hook clamps to the viewport padding. A panel clamped to the SHELL
      // instead would sit at 40, the shell's own left edge.
      left: VIEWPORT_PADDING,
    });
  });

  it('clamps to the viewport’s height, not to the shell’s', () => {
    // 800px viewport, trigger near the bottom: the panel flips above. A panel
    // measuring itself against a 200px-tall containment context would have
    // flipped at a completely different threshold.
    viewport(1280, 300);
    const triggerRef = refTo(
      elementWithRect({ top: 200, bottom: 220, left: 40, right: 240, width: 200 }),
    );
    const panelRef = refTo(elementWithRect({ width: 260, height: 180 }));
    const { result } = renderHook(() =>
      useAnchoredPanelPosition(true, triggerRef, panelRef, {}),
    );
    // 220 + 6 + 180 = 406 > 300 - 8, so it flips: 200 - 6 - 180 = 14 ≥ 8.
    expect(result.current).toMatchObject({ top: 14 });
  });

  it('sizes maxHeight from the viewport, which is what containment does not change', () => {
    viewport(1280, 800);
    const { triggerRef, panelRef } = narrowShellCase();
    const { result } = renderHook(() =>
      useAnchoredPanelPosition(true, triggerRef, panelRef, {}),
    );
    expect(result.current).toMatchObject({ maxHeight: 800 - VIEWPORT_PADDING * 2 });
  });

  it('positions a point-anchored panel against the viewport too', () => {
    // `ContextMenu` portals to `document.body` and anchors to a bare point, so
    // it leaves the pane shell's subtree entirely. Pinned because it is the one
    // overlay whose position could not be affected by containment — and a test
    // suite that only covered the affectable path would not show that contrast.
    viewport(1280, 800);
    const panelRef = refTo(elementWithRect({ width: 260, height: 180 }));
    const { result } = renderHook(() =>
      useAnchoredPanelPosition(true, { x: 400, y: 300 }, panelRef, {}),
    );
    expect(result.current).toMatchObject({ position: 'fixed', top: 300, left: 400 });
  });
});
