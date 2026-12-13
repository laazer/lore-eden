/**
 * Adversarial cover for `useAnchoredPanelPosition` — stage `test-break`.
 *
 * `anchoredPanel.test.tsx` measures the style the hook settles on for one open
 * panel. Everything below is what happens around that: the re-measure the hook
 * is specified to keep, the listeners behind it, the anchor changing kind under
 * one mounted hook, and the identity of the anchor value itself — which is the
 * one place where widening a `RefObject` parameter to accept an object literal
 * can hang the page rather than mispositioning a panel.
 *
 * The element-path tests here pass against the hook as it stands today. That is
 * the point: with the point path landing in the same `useLayoutEffect`, they are
 * the regression net for behaviour that currently has none.
 *
 * Both stubs, as R4.1 requires — jsdom reports all-zero rects and defaults
 * `innerHeight` to 768, so a test that stubs only one proves nothing. The idiom
 * is `tests/flex.test.tsx:34-46`.
 */

import { useRef, type CSSProperties, type RefObject } from 'react';
import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useAnchoredPanelPosition } from '../src/hooks/useAnchoredPanelPosition';

const VIEWPORT_PADDING = 8;
const PANEL_GAP = 6;

const ORIGINAL_WIDTH = window.innerWidth;
const ORIGINAL_HEIGHT = window.innerHeight;

type Anchor = RefObject<HTMLElement | null> | { x: number; y: number };
type Options = { align?: 'left' | 'right'; matchWidth?: boolean };

function viewport(width: number, height: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
  Object.defineProperty(window, 'innerHeight', { value: height, configurable: true });
}

afterEach(() => {
  viewport(ORIGINAL_WIDTH, ORIGINAL_HEIGHT);
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

/** An attached element reporting the rect it was given, not jsdom's zeros. */
function elementWithRect(rect: Partial<DOMRect>): HTMLElement {
  const element = document.createElement('div');
  document.body.appendChild(element);
  const full = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, ...rect };
  element.getBoundingClientRect = () => ({ ...full, toJSON: () => full }) as DOMRect;
  return element;
}

function refTo(element: HTMLElement | null): RefObject<HTMLElement | null> {
  return { current: element };
}

/** A trigger 30px tall whose bottom edge sits 30px below `top`. */
function triggerAt({ top, left, width }: { top: number; left: number; width: number }) {
  return refTo(
    elementWithRect({ top, bottom: top + 30, left, right: left + width, width, height: 30 }),
  );
}

function openPanel(anchor: Anchor, panel: Partial<DOMRect>, options?: Options) {
  const panelRef = refTo(elementWithRect(panel));
  return renderHook(() => useAnchoredPanelPosition(true, anchor, panelRef, options));
}

function styleOf(result: { current: CSSProperties | undefined }): CSSProperties {
  if (!result.current) throw new Error('the hook produced no style for an open panel');
  return result.current;
}

describe('the anchor value itself', () => {
  it('does not re-render forever when the point is an inline object literal', () => {
    // The widening's real hazard, and it is not a mispositioned panel. The hook
    // sets state from a `useLayoutEffect` whose dependency array names the
    // anchor; `ContextMenu` stores the pointer coordinates and the natural
    // call is `useAnchoredPanelPosition(open, { x, y }, panelRef)`. A fresh
    // object every render makes the effect's deps differ every time, so
    // set-state → render → new literal → set-state, and React throws "Maximum
    // update depth exceeded". Every test in `anchoredPanel.test.tsx` passes a
    // value hoisted outside the component, so none of them can see it. The fix
    // is to depend on `x` and `y` rather than on the object — which is why this
    // asserts a render count rather than a style.
    const renders = { count: 0 };
    function Panel() {
      renders.count += 1;
      const panelRef = useRef<HTMLDivElement>(null);
      const style = useAnchoredPanelPosition(true, { x: 100, y: 200 }, panelRef);
      return (
        <div ref={panelRef} style={style} data-testid="panel">
          panel
        </div>
      );
    }

    render(<Panel />);

    expect(screen.getByTestId('panel')).toBeInTheDocument();
    expect(renders.count).toBeLessThan(10);
  });

  it('does not re-render forever for an element anchor either', () => {
    // The same loop is reachable on the path that exists today if the widening
    // normalises the anchor into a new object before the dependency array sees
    // it — `useMemo`-less `toPoint(anchor)` is the obvious shape. This is the
    // guard that the fix for the test above is not itself the regression.
    const renders = { count: 0 };
    function Panel() {
      renders.count += 1;
      const triggerRef = useRef<HTMLButtonElement>(null);
      const panelRef = useRef<HTMLDivElement>(null);
      const style = useAnchoredPanelPosition(true, triggerRef, panelRef);
      return (
        <div>
          <button type="button" ref={triggerRef}>
            Open
          </button>
          <div ref={panelRef} style={style} data-testid="panel">
            panel
          </div>
        </div>
      );
    }

    render(<Panel />);

    expect(screen.getByTestId('panel')).toBeInTheDocument();
    expect(renders.count).toBeLessThan(10);
  });

  it('repositions when one mounted hook changes anchor kind', () => {
    // ContextMenu's two invocation routes are a point and an element, and the
    // component is mounted across both: a right-click after a Shift+F10, or the
    // reverse. A hook that reads the anchor's kind once — at the first open, or
    // from a `useRef` set on mount — leaves the second route at the first
    // route's coordinates, and both single-kind test suites pass.
    const trigger = triggerAt({ top: 100, left: 300, width: 60 });
    const panelRef = refTo(elementWithRect({ width: 120, height: 80 }));
    const view = renderHook(
      ({ anchor }: { anchor: Anchor }) =>
        useAnchoredPanelPosition(true, anchor, panelRef),
      { initialProps: { anchor: trigger as Anchor } },
    );
    expect(styleOf(view.result).top).toBe(130 + PANEL_GAP);

    view.rerender({ anchor: { x: 40, y: 50 } });

    expect(styleOf(view.result).top).toBe(50);
    expect(styleOf(view.result).left).toBe(40);
  });

  it('produces no style when the panel has not mounted yet', () => {
    // `panelRef.current` is null for the render in which the panel first
    // appears, for both anchors. The hook returns early there, and the caller
    // paints its `visibility: hidden` fallback; an implementation that measures
    // a null panel as a zero-sized one instead anchors a full-height menu to the
    // top-left of the viewport for one frame.
    const element = openPanel(triggerAt({ top: 40, left: 100, width: 60 }), {});
    const withNullPanel = renderHook(() =>
      useAnchoredPanelPosition(true, { x: 10, y: 20 }, refTo(null)),
    );

    expect(element.result.current).toBeDefined();
    expect(withNullPanel.result.current).toBeUndefined();
  });

  it('produces no style for an element anchor that has not mounted yet', () => {
    const panelRef = refTo(elementWithRect({ width: 120, height: 80 }));

    const { result } = renderHook(() => useAnchoredPanelPosition(true, refTo(null), panelRef));

    expect(result.current).toBeUndefined();
  });
});

describe('the re-measure the hook is specified to keep', () => {
  it('re-measures on resize, element path', () => {
    // R4 says the hook "keeps its `resize` + capturing `scroll` re-measure", and
    // nothing asserts it. A panel positioned once and never again hangs off the
    // edge the moment a pane is dragged — and dragging panes is what this kit is
    // for. The flip is the visible half: the same trigger is below the panel at
    // 768 and above it at 300.
    const view = openPanel(triggerAt({ top: 250, left: 100, width: 60 }), {
      width: 120,
      height: 100,
    });
    expect(styleOf(view.result).top).toBe(280 + PANEL_GAP);

    act(() => {
      viewport(400, 300);
      window.dispatchEvent(new Event('resize'));
    });

    expect(styleOf(view.result).top).toBe(250 - PANEL_GAP - 100);
  });

  it('re-measures on resize, point path', () => {
    // The point path has its own clamp, so "carried into the kit rather than
    // replaced" has to include the re-measure: a point branch that computes
    // once, outside the effect's update closure, never re-clamps.
    const view = openPanel({ x: 100, y: 250 }, { width: 120, height: 100 });
    expect(styleOf(view.result).top).toBe(250);

    act(() => {
      viewport(400, 300);
      window.dispatchEvent(new Event('resize'));
    });

    expect(Number(styleOf(view.result).top) + 100).toBeLessThanOrEqual(300 - VIEWPORT_PADDING);
  });

  it('re-measures on a scroll anywhere, including inside a pane', () => {
    // The listener is registered with `capture: true` precisely so a scroll on
    // an inner pane — which does not bubble — still reaches it. Re-registering
    // it without the third argument is a one-character regression that no
    // positioning assertion can see, so the event is dispatched on a child.
    const inner = document.createElement('div');
    document.body.appendChild(inner);
    const view = openPanel(triggerAt({ top: 250, left: 100, width: 60 }), {
      width: 120,
      height: 100,
    });
    expect(styleOf(view.result).top).toBe(280 + PANEL_GAP);

    act(() => {
      viewport(400, 300);
      inner.dispatchEvent(new Event('scroll', { bubbles: false }));
    });

    expect(styleOf(view.result).top).toBe(250 - PANEL_GAP - 100);
  });

  it('removes its resize and scroll listeners when the panel closes', () => {
    // The hook's own teardown, which only `open` going false exercises — and
    // which every call site hits on every close. Fifteen OverflowMenus opened
    // and closed over a session is fifteen leaked re-measure handlers, each
    // holding its component's refs alive.
    const add = vi.spyOn(window, 'addEventListener');
    const remove = vi.spyOn(window, 'removeEventListener');
    const panelRef = refTo(elementWithRect({ width: 120, height: 80 }));
    const anchor = triggerAt({ top: 40, left: 100, width: 60 });
    const view = renderHook(
      ({ open }: { open: boolean }) => useAnchoredPanelPosition(open, anchor, panelRef),
      { initialProps: { open: true } },
    );

    view.rerender({ open: false });

    for (const name of ['resize', 'scroll']) {
      const added = add.mock.calls.filter(([event]) => event === name);
      const removed = remove.mock.calls.filter(([event]) => event === name);
      expect(added.length, `no ${name} listener was registered`).toBeGreaterThan(0);
      expect(removed.length).toBe(added.length);
    }
    expect(view.result.current).toBeUndefined();
  });
});

describe('the style both paths are specified to share', () => {
  it('caps the panel height to the viewport less both paddings, element path', () => {
    // `maxHeight` and `overflowY` are part of "the element path, unchanged" and
    // no test reads either. Without them a menu taller than the viewport is
    // clamped to the top padding and runs off the bottom with no way to scroll
    // it — which is the 4,635-row case this kit has to survive.
    viewport(400, 600);

    const style = styleOf(openPanel(triggerAt({ top: 40, left: 100, width: 60 }), {
      width: 120,
      height: 80,
    }).result);

    expect(style.maxHeight).toBe(600 - VIEWPORT_PADDING * 2);
    expect(style.overflowY).toBe('auto');
  });

  it('caps the panel height on the point path as well', () => {
    // The point path is a second branch writing the same style object. A branch
    // that returns `{ position, top, left, visibility }` and nothing else passes
    // R4.3, R4.4 and R4.6 together, and drops the scroll affordance for the one
    // menu that opens over a canvas of arbitrary size.
    viewport(400, 600);

    const style = styleOf(openPanel({ x: 100, y: 200 }, { width: 120, height: 80 }).result);

    expect(style.maxHeight).toBe(600 - VIEWPORT_PADDING * 2);
    expect(style.overflowY).toBe('auto');
  });

  it('clamps a point at the viewport origin up to the padding', () => {
    // `{ x: 0, y: 0 }` is the predicate's own boundary — the coordinate pair
    // ContextMenu reads as "no coordinates" — and it is also the point whose
    // unclamped placement sits flush in the corner. Whichever branch handles it,
    // the result has to respect the same 8px the element path does.
    const style = styleOf(openPanel({ x: 0, y: 0 }, { width: 120, height: 80 }).result);

    expect(style.top).toBe(VIEWPORT_PADDING);
    expect(style.left).toBe(VIEWPORT_PADDING);
  });

  it('clamps a point outside the viewport back inside it', () => {
    // Negative coordinates arrive from a drag that left the window and from a
    // synthetic event a host dispatched; coordinates past the far edge arrive
    // from a stale rect after a resize. `Math.max` on one axis only is the
    // half-fix, so both axes are asserted at both ends.
    viewport(400, 300);

    const low = styleOf(openPanel({ x: -50, y: -70 }, { width: 120, height: 80 }).result);
    const high = styleOf(openPanel({ x: 900, y: 900 }, { width: 120, height: 80 }).result);

    expect(low.top).toBe(VIEWPORT_PADDING);
    expect(low.left).toBe(VIEWPORT_PADDING);
    expect(Number(high.top) + 80).toBeLessThanOrEqual(300 - VIEWPORT_PADDING);
    expect(Number(high.left) + 120).toBeLessThanOrEqual(400 - VIEWPORT_PADDING);
  });

  it('aligns an element anchor left when asked and there is room', () => {
    // `align: 'left'` is covered only by its clamp, where the answer is the
    // padding whatever the alignment did. With room, left-aligned means the
    // trigger's own left edge — and `align` being ignored outright reads as a
    // right-aligned panel, which for a 220px trigger is 160px off.
    viewport(800, 768);

    const style = styleOf(
      openPanel(triggerAt({ top: 40, left: 200, width: 220 }), { width: 60, height: 80 }, {
        align: 'left',
      }).result,
    );

    expect(style.left).toBe(200);
  });

  it('defaults an element anchor to right alignment', () => {
    // The default is `'right'`, meaning the panel's right edge meets the
    // trigger's. Passing nothing must not read as `'left'`: the fifteen call
    // sites all rely on the default, and the difference is only visible when the
    // panel and the trigger are different widths and both have room.
    viewport(800, 768);

    const style = styleOf(
      openPanel(triggerAt({ top: 40, left: 200, width: 220 }), { width: 60, height: 80 }).result,
    );

    expect(style.left).toBe(420 - 60);
  });
});
