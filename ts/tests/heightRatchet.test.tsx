/**
 * `useHeightRatchet` — R10, the one signature move this surface claims.
 *
 * A corner-anchored item grows **once** and never shrinks within one
 * presentation, so the edge opposite the anchor does not walk up and down the
 * screen while an operator is reading.
 *
 * ## What the ratchet is actually for, and what nothing here exercises
 *
 * Not body replacement. D4 puts the text IN the dedupe key, so a changed detail
 * is a *new* toast and nothing ever changes text in place. The in-place height
 * change on this surface is the **action slot swapping** — Retry becoming the
 * disabled "Retrying…" control, or an action disappearing — and the notice
 * path. A reader who assumes this guards body replacement will not understand
 * why no test below replaces a body; that is the point, and the hook's own
 * docstring is required to say so (asserted in `toastContract.test.ts`).
 *
 * ## The measurement is stubbed one layer in, and that is a relocation
 *
 * jsdom runs no layout: `getBoundingClientRect` returns zeros for everything.
 * So the height is stubbed and the assertion is on the floor the hook returns,
 * which IS the mechanism — the ratchet is JavaScript, not CSS. What is *not*
 * asserted here is that the anchored-opposite edge then sits where the floor
 * says: that is real-browser geometry, owed by `lor-what-new-64`, and recorded
 * in `out_of_scope`. The in-tree precedents for a rect stub are
 * `tests/anchoredPanel.test.tsx:12,51`, `tests/paneContainment.test.tsx:68`
 * and `tests/menus.test.tsx:808`.
 *
 * The stub is on `Element.prototype` driven by one mutable variable rather than
 * on an element instance, because React creates the node and the hook's layout
 * effect measures it on the same commit — there is no moment between those two
 * in which a per-instance stub could be installed.
 */

import { render } from '@testing-library/react';
import type { ReactElement, RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { useHeightRatchet } from '../src/hooks/useHeightRatchet';

const ORIGINAL_RECT = Element.prototype.getBoundingClientRect;

/** The height every measured element reports, for this test. */
let measuredHeight = 0;

beforeEach(() => {
  measuredHeight = 0;
  Element.prototype.getBoundingClientRect = function getBoundingClientRect(): DOMRect {
    const rect = {
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      right: 0,
      bottom: measuredHeight,
      width: 320,
      height: measuredHeight,
    };
    return { ...rect, toJSON: () => rect } as DOMRect;
  };
});

afterEach(() => {
  Element.prototype.getBoundingClientRect = ORIGINAL_RECT;
});

/**
 * One toast's worth of the hook, reporting the floor as an attribute.
 *
 * The floor is read out of the DOM rather than out of a captured render value
 * so the assertion is on what the host would actually apply.
 */
function Probe({ id }: { id: string }): ReactElement {
  const { ref, minBlockSize } = useHeightRatchet(id);
  return (
    <div
      ref={ref as RefObject<HTMLDivElement>}
      data-testid="item"
      data-floor={minBlockSize === undefined ? '' : String(minBlockSize)}
      style={minBlockSize === undefined ? undefined : { minBlockSize }}
    />
  );
}

function floorOf(container: HTMLElement): string {
  const item = container.querySelector<HTMLElement>('[data-testid="item"]');
  expect(item, 'the probe rendered no item').toBeTruthy();
  return item!.dataset.floor ?? '';
}

describe('the floor grows once and never shrinks (R10, AC10 a2af0c3aba93)', () => {
  it('reports the measured height as the floor', () => {
    measuredHeight = 120;
    const { container } = render(<Probe id="t1" />);
    expect(floorOf(container)).toBe('120');
  });

  it('keeps the tall floor when the content becomes short', () => {
    measuredHeight = 120;
    const view = render(<Probe id="t1" />);
    expect(floorOf(view.container)).toBe('120');

    measuredHeight = 40;
    view.rerender(<Probe id="t1" />);
    expect(floorOf(view.container), 'the floor shrank; the anchored-opposite edge moved').toBe(
      '120',
    );
  });

  it('raises the floor when the content becomes taller', () => {
    // A ratchet, not a freeze: the first measurement is a floor, not a cap.
    measuredHeight = 40;
    const view = render(<Probe id="t1" />);
    expect(floorOf(view.container)).toBe('40');

    measuredHeight = 120;
    view.rerender(<Probe id="t1" />);
    expect(floorOf(view.container)).toBe('120');
  });

  it('control: the stub is what is being read, not jsdom’s zeros', () => {
    // Every assertion above would also hold of a hook that returned a constant.
    // Two different stubbed heights giving two different floors is what
    // separates "it measured" from "it made a number up".
    measuredHeight = 40;
    const low = render(<Probe id="a" />);
    measuredHeight = 200;
    const high = render(<Probe id="b" />);
    expect(floorOf(low.container)).toBe('40');
    expect(floorOf(high.container)).toBe('200');
  });

  it('writes the floor as a minBlockSize and nothing else', () => {
    measuredHeight = 120;
    const { container } = render(<Probe id="t1" />);
    const item = container.querySelector<HTMLElement>('[data-testid="item"]')!;
    expect(item.style.minBlockSize).toBe('120px');
    expect(item.style.height, 'the floor was applied as a height, which is a cap').toBe('');
    expect(item.style.transition, 'a transition on a layout property fails css_motion_check').toBe(
      '',
    );
  });
});

describe('the floor is scoped to one presentation (R10, AC10 a2af0c3aba93)', () => {
  it('releases on unmount, so a new presentation starts low', () => {
    measuredHeight = 120;
    const first = render(<Probe id="t1" />);
    expect(floorOf(first.container)).toBe('120');
    first.unmount();

    measuredHeight = 40;
    const second = render(<Probe id="t1" />);
    expect(floorOf(second.container), 'the floor outlived the toast it was measured for').toBe('40');
  });

  it('resets when the id changes under a reused element', () => {
    // React may reuse the same DOM node for the next toast in a list. The id is
    // what makes the floor belong to a *toast* rather than to a slot.
    measuredHeight = 120;
    const view = render(<Probe id="t1" />);
    expect(floorOf(view.container)).toBe('120');

    measuredHeight = 40;
    view.rerender(<Probe id="t2" />);
    expect(floorOf(view.container), 'the previous toast’s floor leaked into the next one').toBe(
      '40',
    );
  });
});

describe('the ratchet uses no ResizeObserver (R10, AC10 a2af0c3aba93)', () => {
  it('works with ResizeObserver absent from the environment', () => {
    // jsdom ships none, and the trigger is a content change the host already
    // re-renders for — so a `useLayoutEffect` reading the rect suffices. This
    // asserts the hook does not reach for one behind a guard that silently
    // stops ratcheting when it is missing.
    const original = Reflect.get(globalThis, 'ResizeObserver');
    expect(original, 'jsdom grew a ResizeObserver; this control no longer proves anything').toBe(
      undefined,
    );
    measuredHeight = 120;
    const view = render(<Probe id="t1" />);
    measuredHeight = 40;
    view.rerender(<Probe id="t1" />);
    expect(floorOf(view.container)).toBe('120');
  });
});
