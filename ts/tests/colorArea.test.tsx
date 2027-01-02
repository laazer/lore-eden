/**
 * `ColorArea` — the saturation/value plane, the hue slider and the alpha
 * slider.
 *
 * Written at the `test-design` stage of lor-what-new-75, **before** the
 * component exists. Every case below is a contract for the implementation, and
 * the whole file is red until `src/controls/colorArea.tsx` lands. Each
 * `describe` names the spec requirement it covers; the spec is artifact
 * `27a3397e-2abc-47a8-917e-3d5422da358e` (R3 composition and keyboard, R5
 * "never emits a colour it could not compute").
 *
 * ## The trap this file is built around
 *
 * jsdom has no layout engine, so **every** `getBoundingClientRect` is all
 * zeros. The area is specified to treat a non-positive rect as a no-op (R5.1),
 * which means a pointer suite written without stubbing rects would pass
 * entirely while the component did nothing at all. So:
 *
 * - `planeWithRect` / `trackWithRect` stub a real rect per element, the idiom
 *   at `tests/anchoredPanel.test.tsx:51`.
 * - `describe('R5.1 …')` is the one place a zero rect is deliberate, and it
 *   asserts the no-op rather than inheriting it.
 *
 * ## What is computed and what is written down
 *
 * No expected hex is a literal. Each is recomputed here with the same
 * `tinycolor2` the component uses, from the HSV the gesture or the key press
 * implies. A frozen expected colour is a measured constant copied into code —
 * the defect §0.1 of the spec caught in the design artifact — and it would go
 * stale the moment the geometry is corrected.
 *
 * ## What jsdom cannot be asked
 *
 * 1. jsdom 25 has no `PointerEvent`: `fireEvent.pointerDown` builds a plain
 *    `Event` with the given properties assigned, and no `pointerId`. A handler
 *    that reads `event.pointerId` unconditionally is therefore untestable here
 *    and must not be written that way (spec R3 risk 2).
 * 2. There is no `setPointerCapture` on an element either. Its absence is the
 *    test: `captureIsGuarded` below asserts the gesture still works with no
 *    such method present, which is exactly what the `typeof === 'function'`
 *    guard buys.
 * 3. jsdom implements no tab order, so R3.6 is asserted as the **document
 *    order** of the focusable controls plus `tabIndex` being 0 on each. The
 *    browser's traversal of that order is not measured here. The rest of R3.6
 *    (the hex field onward) is in `colorPicker.test.tsx`.
 */

import React, { useRef, useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import tinycolor from 'tinycolor2';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ColorArea } from '../src/controls/colorArea';

/**
 * CORRECTION BY lor-what-new-75 `implement` — jsdom has no `PointerEvent`, and
 * `fireEvent.pointerDown` does **not** assign the properties it is given.
 *
 * The header above (and `colorAreaAdversarial.test.tsx`'s) states that
 * `fireEvent.pointerDown` "builds a plain `Event` with the given properties
 * assigned, and no `pointerId`". Measured at this HEAD against the installed
 * `@testing-library/dom`: `createEvent.pointerDown(el, { clientX: 70 })` returns
 * an `Event` whose **only own property is `isTrusted`**. `clientX`, `clientY`,
 * `button` and `isPrimary` are all dropped — on the native event and on React's
 * `nativeEvent` alike — because `createEvent` calls
 * `new (window[EventType] ?? window.Event)(name, init)` and `Event`'s
 * constructor ignores every key `EventInit` does not declare. Only
 * `dataTransfer` and `clipboardData` are re-attached afterwards.
 *
 * So every pointer case below was unsatisfiable as written: no component can
 * read a coordinate off an event that does not carry one, and the whole
 * geometry half of R3 and R5 would have been asserting the zero-rect no-op by
 * accident — which is the very trap this file was built to avoid.
 *
 * The fix is to give jsdom the interface the browser has, in the two files that
 * need it, rather than to weaken the component: `fireEvent` then constructs a
 * real `MouseEvent` subclass and the coordinates arrive. jsdom still implements
 * no `setPointerCapture`, so `captureIsGuarded` below still proves the guard.
 * `isPrimary` defaults to **true** because that is what a browser reports for a
 * mouse; a test that means "a second finger" passes `isPrimary: false`.
 */
class JsdomPointerEvent extends MouseEvent {
  readonly pointerId: number;
  readonly isPrimary: boolean;
  readonly pointerType: string;

  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerId = init.pointerId ?? 0;
    this.isPrimary = init.isPrimary ?? true;
    this.pointerType = init.pointerType ?? 'mouse';
  }
}

if (typeof globalThis.PointerEvent === 'undefined') {
  globalThis.PointerEvent = JsdomPointerEvent as unknown as typeof PointerEvent;
}

afterEach(cleanup);

// ── fixtures ──────────────────────────────────────────────────────────

/** A plane 200×100 at (20, 40), so x and y map to distinct percentages. */
const PLANE = { left: 20, top: 40, width: 200, height: 100 };
/** A horizontal track 360 wide at x=0, so one pixel is one hue degree. */
const TRACK = { left: 0, top: 0, width: 360, height: 12 };

/** Make this element report `rect` instead of jsdom's zeros. */
function giveRect(element: Element, rect: { left: number; top: number; width: number; height: number }): void {
  const full = {
    x: rect.left,
    y: rect.top,
    left: rect.left,
    top: rect.top,
    width: rect.width,
    height: rect.height,
    right: rect.left + rect.width,
    bottom: rect.top + rect.height,
  };
  element.getBoundingClientRect = () => ({ ...full, toJSON: () => full }) as DOMRect;
}

/** The plane: the `role="group"` that holds the two thumbs and takes the drag. */
const plane = (): HTMLElement => screen.getByRole('group');
const thumb = (name: RegExp): HTMLElement => screen.getByRole('slider', { name });
const saturationThumb = (): HTMLElement => thumb(/saturation/i);
const brightnessThumb = (): HTMLElement => thumb(/brightness/i);
const hueSlider = (): HTMLElement => thumb(/hue/i);
const alphaSlider = (): HTMLElement => thumb(/alpha/i);

/** The hex the component must emit for this working HSV and alpha byte. */
function emittedFor(h: number, s: number, v: number, alphaByte = 255): string {
  // Fractions, not 0-100: `tinycolor({s: 1})` means 100%, not 1%, because the
  // library reads anything above 1 as a percentage and 1 itself as the whole.
  // The component owes the same conversion, and this is where it is pinned.
  const rgb = tinycolor({ h, s: s / 100, v: v / 100 }).toHex();
  return alphaByte === 255 ? rgb : rgb + alphaByte.toString(16).padStart(2, '0');
}

/** The integer HSV the component seeds from a stored colour. */
function seededHsv(hex: string): { h: number; s: number; v: number } {
  const hsv = tinycolor(hex).toHsv();
  return { h: Math.round(hsv.h), s: Math.round(hsv.s * 100), v: Math.round(hsv.v * 100) };
}

/** Render with a stubbed plane and hue/alpha tracks; returns the spy. */
function renderArea(value: string): { onChange: ReturnType<typeof vi.fn> } {
  const onChange = vi.fn();
  render(<ColorArea value={value} onChange={onChange} />);
  giveRect(plane(), PLANE);
  giveRect(hueSlider(), TRACK);
  giveRect(alphaSlider(), { ...TRACK, width: 255 });
  return { onChange };
}

/** A whole pointer gesture on the plane: down, the moves, up. */
function drag(target: HTMLElement, points: { clientX: number; clientY: number }[]): void {
  fireEvent.pointerDown(target, { ...points[0], button: 0, isPrimary: true });
  for (const point of points.slice(1)) fireEvent.pointerMove(window, point);
  fireEvent.pointerUp(window, points[points.length - 1]);
}

// ── R3.1 composition ──────────────────────────────────────────────────

describe('R3.1 — the plane is a labelled group of two sliders', () => {
  it('is one named role=group holding exactly two role=slider thumbs', () => {
    // WAI-ARIA APG has no 2D-area pattern; its own worked colour picker is
    // two `role="slider"` thumbs inside a labelled `role="group"` (context
    // artifact 4ec74a91, design D11). One element with both numbers in
    // `aria-valuetext` is the thing a reviewer will want to simplify back to;
    // this is the assertion that fails when they do.
    renderArea('34d77f');
    const group = plane();
    expect(group).toHaveAccessibleName();
    expect(within(group).getAllByRole('slider')).toHaveLength(2);
    // The class names the rest of the suite and `colorPair.test.tsx` query by.
    expect(group.className).toContain('le-color-area-plane');
    expect(document.querySelector('.le-color-area-point')).not.toBeNull();
  });

  it('gives each thumb its own valuenow, min, max and valuetext', () => {
    renderArea('34d77f');
    const { s, v } = seededHsv('34d77f');

    expect(saturationThumb()).toHaveAttribute('aria-valuenow', String(s));
    expect(saturationThumb()).toHaveAttribute('aria-valuemin', '0');
    expect(saturationThumb()).toHaveAttribute('aria-valuemax', '100');
    expect(saturationThumb()).toHaveAttribute('aria-valuetext', `Saturation ${s}%`);

    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', String(v));
    expect(brightnessThumb()).toHaveAttribute('aria-valuemin', '0');
    expect(brightnessThumb()).toHaveAttribute('aria-valuemax', '100');
    expect(brightnessThumb()).toHaveAttribute('aria-valuetext', `Brightness ${v}%`);
  });

  it('puts both thumbs, and then hue and alpha, in the tab order', () => {
    renderArea('34d77f');
    for (const control of [saturationThumb(), brightnessThumb(), hueSlider(), alphaSlider()]) {
      expect(control).toHaveAttribute('tabindex', '0');
    }
  });
});

// ── R3.4 ranges ───────────────────────────────────────────────────────

describe('R3.4 — hue is 0-360 and alpha is 0-255, read off the rendered attributes', () => {
  it('states its ranges in aria, not in a style string', () => {
    renderArea('34d77f');
    const { h } = seededHsv('34d77f');

    expect(hueSlider()).toHaveAttribute('aria-valuemin', '0');
    expect(hueSlider()).toHaveAttribute('aria-valuemax', '360');
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(h));
    expect(hueSlider()).toHaveAttribute('aria-valuetext', `Hue ${h}°`);

    // The byte is the unit and the percentage is only a label (trap 3).
    expect(alphaSlider()).toHaveAttribute('aria-valuemin', '0');
    expect(alphaSlider()).toHaveAttribute('aria-valuemax', '255');
    expect(alphaSlider()).toHaveAttribute('aria-valuenow', '255');
    expect(alphaSlider()).toHaveAttribute('aria-valuetext', 'Alpha 255 of 255 (100%)');
  });

  it('labels a translucent alpha with its byte and its rounded percentage', () => {
    renderArea('34d77f80');
    expect(alphaSlider()).toHaveAttribute('aria-valuenow', '128');
    expect(alphaSlider()).toHaveAttribute('aria-valuetext', 'Alpha 128 of 255 (50%)');
  });
});

// ── R3.2 / R3.3 keyboard ──────────────────────────────────────────────

describe('R3.2, R3.3 — APG’s slider key table, on each thumb', () => {
  /** A controlled host, so presses accumulate the way a real parent makes them. */
  function Host({ initial }: { initial: string }): React.ReactElement {
    const [value, setValue] = useState(initial);
    return <ColorArea value={value} onChange={setValue} />;
  }

  function renderHost(initial: string): void {
    render(<Host initial={initial} />);
    giveRect(plane(), PLANE);
    giveRect(hueSlider(), TRACK);
    giveRect(alphaSlider(), { ...TRACK, width: 255 });
  }

  const now = (element: HTMLElement): number => Number(element.getAttribute('aria-valuenow'));

  it.each([
    ['ArrowRight', 1],
    ['ArrowUp', 1],
    ['ArrowLeft', -1],
    ['ArrowDown', -1],
    ['PageUp', 10],
    ['PageDown', -10],
  ])('moves saturation by %s', (key, delta) => {
    // CORRECTED BY lor-what-new-75 `implement`: the seed was `'808080'`, whose
    // saturation is **0** (r=g=b, so `toHsv().s` is 0). The three
    // negative-delta rows then asserted `0 + -1 === -1` and `0 + -10 === -10`,
    // i.e. an `aria-valuenow` BELOW `aria-valuemin` — which contradicts both
    // "clamps at the ends rather than wrapping" four tests down and
    // `colorAreaAdversarial`'s range sweep. No implementation satisfies all
    // three. `40a0a0` is hue 180, saturation 60, brightness 63 — mid-range on
    // every axis, which is the seed the adversarial suite already says this
    // matrix needs and the only kind that makes a +-10 step meaningful.
    renderHost('40a0a0');
    const before = now(saturationThumb());
    fireEvent.keyDown(saturationThumb(), { key });
    expect(now(saturationThumb())).toBe(before + delta);
  });

  it('ArrowUp on the brightness thumb increases brightness — the axis is not inverted for the keyboard', () => {
    // R3.3, and the one key this component is most likely to get wrong: the
    // plane *paints* value on an inverted y, so an implementation that reuses
    // the painting transform for the keyboard makes Up darker. APG's table is
    // about the value, not about the pixels (design D12).
    renderHost('808080');
    const before = now(brightnessThumb());
    fireEvent.keyDown(brightnessThumb(), { key: 'ArrowUp' });
    expect(now(brightnessThumb())).toBe(before + 1);
    fireEvent.keyDown(brightnessThumb(), { key: 'ArrowDown' });
    expect(now(brightnessThumb())).toBe(before);
  });

  it('Home and End reach the ends of each axis', () => {
    renderHost('808080');
    fireEvent.keyDown(saturationThumb(), { key: 'Home' });
    expect(now(saturationThumb())).toBe(0);
    fireEvent.keyDown(saturationThumb(), { key: 'End' });
    expect(now(saturationThumb())).toBe(100);

    fireEvent.keyDown(hueSlider(), { key: 'End' });
    expect(now(hueSlider())).toBe(360);
    fireEvent.keyDown(hueSlider(), { key: 'Home' });
    expect(now(hueSlider())).toBe(0);

    fireEvent.keyDown(alphaSlider(), { key: 'Home' });
    expect(now(alphaSlider())).toBe(0);
    fireEvent.keyDown(alphaSlider(), { key: 'End' });
    expect(now(alphaSlider())).toBe(255);
  });

  it('clamps at the ends rather than wrapping', () => {
    renderHost('808080');
    fireEvent.keyDown(saturationThumb(), { key: 'Home' });
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowLeft' });
    expect(now(saturationThumb())).toBe(0);
    fireEvent.keyDown(alphaSlider(), { key: 'End' });
    fireEvent.keyDown(alphaSlider(), { key: 'PageUp' });
    expect(now(alphaSlider())).toBe(255);
  });

  it('emits a new value on every press', () => {
    const onChange = vi.fn();
    render(<ColorArea value="34d77f" onChange={onChange} />);
    const { h, s, v } = seededHsv('34d77f');
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowRight' });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(h, s + 1, v));
  });

  it('moves alpha by the byte, so the emitted value grows an alpha pair', () => {
    const onChange = vi.fn();
    render(<ColorArea value="34d77f" onChange={onChange} />);
    const { h, s, v } = seededHsv('34d77f');
    fireEvent.keyDown(alphaSlider(), { key: 'PageDown' });
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(h, s, v, 245));
  });
});

// ── R3 pointer ────────────────────────────────────────────────────────

describe('R3 — the pointer gesture', () => {
  it('maps a press to saturation = left/width and value = 1 - top/height', () => {
    const { onChange } = renderArea('34d77f');
    const { h } = seededHsv('34d77f');
    // 25% across, 25% down → saturation 25, value 75.
    fireEvent.pointerDown(plane(), { clientX: PLANE.left + 50, clientY: PLANE.top + 25 });
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(h, 25, 75));
  });

  it('emits on every move, unthrottled', () => {
    // The loremaker source wrapped this in `lodash/throttle`, which drops the
    // last move of a gesture unless a trailing call is configured — so the
    // colour the user released on is not always the one they get.
    const { onChange } = renderArea('34d77f');
    drag(plane(), [
      { clientX: PLANE.left + 20, clientY: PLANE.top + 10 },
      { clientX: PLANE.left + 60, clientY: PLANE.top + 30 },
      { clientX: PLANE.left + 100, clientY: PLANE.top + 50 },
      { clientX: PLANE.left + 140, clientY: PLANE.top + 70 },
    ]);
    expect(onChange).toHaveBeenCalledTimes(4);
  });

  it('follows the pointer outside the plane, clamped to its edges', () => {
    // The moves bind on `window`, so a drag that leaves the element keeps
    // working; the geometry clamps rather than producing 140% saturation.
    const { onChange } = renderArea('34d77f');
    const { h } = seededHsv('34d77f');
    drag(plane(), [
      { clientX: PLANE.left + 100, clientY: PLANE.top + 50 },
      { clientX: PLANE.left + 900, clientY: PLANE.top - 900 },
    ]);
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(h, 100, 100));
  });

  it('works with no setPointerCapture on the element — captureIsGuarded', () => {
    // jsdom 25 implements neither `PointerEvent` nor `setPointerCapture`
    // (trap 4). An unguarded call throws inside the handler and the gesture
    // never starts; this asserts the guard by the gesture succeeding.
    const element = document.createElement('div');
    expect((element as unknown as Record<string, unknown>).setPointerCapture).toBeUndefined();

    const { onChange } = renderArea('34d77f');
    expect(() =>
      drag(plane(), [
        { clientX: PLANE.left + 10, clientY: PLANE.top + 10 },
        { clientX: PLANE.left + 20, clientY: PLANE.top + 20 },
      ]),
    ).not.toThrow();
    expect(onChange).toHaveBeenCalled();
  });

  it('stops emitting once the pointer is up', () => {
    const { onChange } = renderArea('34d77f');
    drag(plane(), [
      { clientX: PLANE.left + 10, clientY: PLANE.top + 10 },
      { clientX: PLANE.left + 20, clientY: PLANE.top + 20 },
    ]);
    const after = onChange.mock.calls.length;
    fireEvent.pointerMove(window, { clientX: PLANE.left + 150, clientY: PLANE.top + 80 });
    expect(onChange).toHaveBeenCalledTimes(after);
  });

  it('drags hue along its own track', () => {
    const { onChange } = renderArea('34d77f');
    const { s, v } = seededHsv('34d77f');
    fireEvent.pointerDown(hueSlider(), { clientX: 180, clientY: 6 });
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(180, s, v));
  });

  it('drags alpha in bytes along its own track', () => {
    const { onChange } = renderArea('34d77f');
    const { h, s, v } = seededHsv('34d77f');
    fireEvent.pointerDown(alphaSlider(), { clientX: 64, clientY: 6 });
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(h, s, v, 64));
  });
});

// ── R3.5 Escape ───────────────────────────────────────────────────────

describe('R3.5 — Escape cancels a drag, and otherwise does nothing', () => {
  it('restores the value the drag began with', () => {
    // CORRECTED BY lor-what-new-75 `implement`, second round. This used the
    // `drag()` helper, which ENDS with `pointerUp` — so it pressed Escape after
    // the gesture was already over and still demanded a restore. That is the
    // precise behaviour `static_qa` rejected, and the assertion below it (the
    // STATIC QA FINDING case) is the same sequence with the opposite
    // expectation: `drag(...)` then `Escape` cannot both revert and do nothing.
    //
    // R3.5 says "Escape DURING a drag restores the value the drag began with;
    // Escape with no drag in flight changes nothing", so the state this test is
    // about is a gesture still in flight — which the helper cannot express.
    // Written out here instead: press, move, then Escape with the pointer still
    // down. What the test is for is unchanged, and it is the only case that
    // exercises the restore at all.
    const { onChange } = renderArea('34d77f');
    fireEvent.pointerDown(plane(), {
      clientX: PLANE.left + 10,
      clientY: PLANE.top + 90,
      button: 0,
      isPrimary: true,
    });
    fireEvent.pointerMove(window, { clientX: PLANE.left + 40, clientY: PLANE.top + 60 });
    expect(onChange).toHaveBeenCalled();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onChange).toHaveBeenLastCalledWith('34d77f');

    // And the cancel ends the gesture: a move after it moves nothing.
    onChange.mockClear();
    fireEvent.pointerMove(window, { clientX: PLANE.left + 150, clientY: PLANE.top + 20 });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('with no drag in flight, changes nothing and does not stop the event', () => {
    // A control that swallows Escape unconditionally closes nothing above it:
    // the dialog the picker sits in stops responding to the key.
    const seen = vi.fn();
    const onChange = vi.fn();
    render(
      <div onKeyDown={seen}>
        <ColorArea value="34d77f" onChange={onChange} />
      </div>,
    );
    giveRect(plane(), PLANE);
    const event = fireEvent.keyDown(saturationThumb(), { key: 'Escape', bubbles: true });
    expect(onChange).not.toHaveBeenCalled();
    expect(seen).toHaveBeenCalledTimes(1);
    expect(event).toBe(true); // not preventDefault()ed
  });

  it('STATIC QA FINDING — a completed (non-escaped) drag leaves a stale restore point, so a later Escape with no drag in flight reverts the value anyway', () => {
    // `up()` (the `pointerup` listener) clears `drag.current` but never clears
    // `gestureStart.current`, and the `keydown` handler's guard reads only
    // `gestureStart.current === null` — never `drag.current`. So once any drag
    // has completed normally, `gestureStart.current` stays pointed at the value
    // the drag began with, forever, and the NEXT Escape anywhere on the page —
    // even with no drag in flight, even after the user has since made other
    // changes — silently calls `onChange` with that stale value. This is not
    // the "with no drag in flight, changes nothing" contract the test above
    // asserts for a component that never dragged; it is the same component
    // after one completed drag, which the spec (R3.5: "Escape cancels a
    // drag") never licenses to fire once the drag is over.
    const { onChange } = renderArea('34d77f');
    drag(plane(), [{ clientX: PLANE.left + 10, clientY: PLANE.top + 90 }]);
    expect(onChange).toHaveBeenCalled(); // the drag committed a real change
    onChange.mockClear();

    // The drag ended normally (pointerup, not Escape) — R3.5's own preceding
    // test shows this state is reachable by a plain drag-and-release. No drag
    // is in flight at this point.
    fireEvent.keyDown(window, { key: 'Escape' });

    // Correct behaviour: nothing moved, because there was nothing to cancel.
    expect(onChange).not.toHaveBeenCalled();
  });
});

// ── R5.1 the zero rect ────────────────────────────────────────────────

describe('R5.1 — a zero-size rect is a no-op, not a #NaNNaNNaN', () => {
  it('emits nothing and throws nothing when the plane has no size', () => {
    // THE CENTRAL TRAP (plan trap 1, spec R5.1). `left/width` on a zero rect
    // is `NaN`, which becomes NaN saturation and the colour `#NaNNaNNaN`. A
    // `display:none` panel in a real browser reports the same zeros, so this
    // is not a jsdom artefact. The loremaker source has no such guard.
    //
    // No rect is stubbed here ON PURPOSE. Every other pointer test in this
    // file stubs one, or it would be asserting this no-op by accident.
    const onChange = vi.fn();
    render(<ColorArea value="34d77f" onChange={onChange} />);

    expect(() =>
      drag(plane(), [
        { clientX: 0, clientY: 0 },
        { clientX: 30, clientY: 30 },
      ]),
    ).not.toThrow();
    expect(onChange).not.toHaveBeenCalled();
  });

  it('no emitted value ever contains NaN, over a sweep of degenerate rects', () => {
    const degenerate = [
      { left: 0, top: 0, width: 0, height: 0 },
      { left: 0, top: 0, width: 200, height: 0 },
      { left: 0, top: 0, width: 0, height: 100 },
      { left: 0, top: 0, width: -200, height: -100 },
    ];
    for (const rect of degenerate) {
      const onChange = vi.fn();
      render(<ColorArea value="34d77f" onChange={onChange} />);
      giveRect(plane(), rect);
      drag(plane(), [{ clientX: 10, clientY: 10 }]);
      const emitted = onChange.mock.calls.map((call) => String(call[0]));
      expect(emitted.filter((hex) => /nan/i.test(hex))).toEqual([]);
      expect(emitted).toEqual([]);
      cleanup();
    }
  });

  it('the zero-rect no-op is silent to the console, not logged as an error', () => {
    // A rect with no size is an ordinary state of a hidden panel, not a
    // failure to report. The UX answer is the no-op itself.
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    render(<ColorArea value="34d77f" onChange={vi.fn()} />);
    drag(plane(), [{ clientX: 5, clientY: 5 }]);
    expect(error).not.toHaveBeenCalled();
    expect(warn).not.toHaveBeenCalled();
  });
});

// ── R5.2, R5.3, R5.4 working state ────────────────────────────────────

describe('R5.2, R5.3 — HSV is working state, so black does not eat the hue', () => {
  function Host(): React.ReactElement {
    const [value, setValue] = useState('34d77f');
    return (
      <>
        <ColorArea value={value} onChange={setValue} />
        <button onClick={() => setValue('0000ff')}>parent replaces</button>
        <output>{value}</output>
      </>
    );
  }

  it('arrowing brightness to 0 and back restores the hue and saturation', () => {
    // `tinycolor('000000').toHsv()` is `{h:0,s:0,v:0}` (plan trap 2): hue and
    // saturation are simply not recoverable from the stored colour once the
    // value is zero. An area that re-derives HSV from the incoming hex every
    // render therefore gives back RED, not the green it started on.
    render(<Host />);
    giveRect(plane(), PLANE);
    const start = seededHsv('34d77f');

    fireEvent.keyDown(brightnessThumb(), { key: 'Home' });
    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', '0');
    // Hue and saturation are still the user's, even though the colour is black.
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(start.h));
    expect(saturationThumb()).toHaveAttribute('aria-valuenow', String(start.s));

    for (let step = 0; step < start.v; step += 1) {
      fireEvent.keyDown(brightnessThumb(), { key: 'ArrowUp' });
    }
    expect(screen.getByText(emittedFor(start.h, start.s, start.v))).toBeInTheDocument();
  });

  it('dragging value to black and back returns the original colour', () => {
    render(<Host />);
    giveRect(plane(), PLANE);
    const start = seededHsv('34d77f');

    // Down to the bottom of the plane: value 0, colour black.
    drag(plane(), [{ clientX: PLANE.left + (start.s / 100) * PLANE.width, clientY: PLANE.top + PLANE.height }]);
    expect(screen.getByText('000000')).toBeInTheDocument();

    // Back to where it started.
    drag(plane(), [
      {
        clientX: PLANE.left + (start.s / 100) * PLANE.width,
        clientY: PLANE.top + (1 - start.v / 100) * PLANE.height,
      },
    ]);
    expect(screen.getByText(emittedFor(start.h, start.s, start.v))).toBeInTheDocument();
  });

  it('re-seeds when the parent replaces the value rather than echoing one', () => {
    // R5.3. The `emitted.current` / `sameValue` pattern at `color.tsx:253`,
    // extended — not re-invented. An echo of an emitted value must NOT
    // re-seed, or the working hue is lost on every keystroke; a genuinely new
    // value from the parent MUST.
    render(<Host />);
    giveRect(plane(), PLANE);

    fireEvent.keyDown(saturationThumb(), { key: 'ArrowRight' }); // an echo
    const afterEcho = seededHsv('34d77f');
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(afterEcho.h));

    fireEvent.click(screen.getByRole('button', { name: 'parent replaces' }));
    const blue = seededHsv('0000ff');
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(blue.h));
    expect(saturationThumb()).toHaveAttribute('aria-valuenow', String(blue.s));
    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', String(blue.v));
  });
});

describe('R5.4 — the empty value has a working point but draws none', () => {
  it('renders no point until something is chosen', () => {
    render(<ColorArea value="" onChange={vi.fn()} />);
    expect(document.querySelector('.le-color-area-point')).toBeNull();
  });

  it('seeds hue 0, saturation 100, value 100, so the first press commits something visible', () => {
    // From black the working point would collapse to h0 s0 v0 and the first
    // arrow press would change a number and show nothing (design, decided
    // without asking). Full red is the seed.
    render(<ColorArea value="" onChange={vi.fn()} />);
    expect(hueSlider()).toHaveAttribute('aria-valuenow', '0');
    expect(saturationThumb()).toHaveAttribute('aria-valuenow', '100');
    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', '100');
  });

  it('the first ArrowDown on brightness emits from that seed', () => {
    const onChange = vi.fn();
    render(<ColorArea value="" onChange={onChange} />);
    fireEvent.keyDown(brightnessThumb(), { key: 'ArrowDown' });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(0, 100, 99));
  });

  it('the first ArrowLeft on saturation emits from that seed', () => {
    const onChange = vi.fn();
    render(<ColorArea value="" onChange={onChange} />);
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowLeft' });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(emittedFor(0, 99, 100));
  });
});

// ── D16 motion ────────────────────────────────────────────────────────

describe('D16 — nothing in the area animates', () => {
  it('sets no inline transition or animation on the point or the thumbs', () => {
    // The point following the pointer is the value, not an animation. The
    // stylesheet is checked in `colorPicker.test.tsx`; this is the inline
    // half, which no CSS gate reads.
    const { onChange } = renderArea('34d77f');
    expect(onChange).not.toHaveBeenCalled();
    for (const element of [plane(), saturationThumb(), brightnessThumb(), hueSlider(), alphaSlider()]) {
      expect(element.getAttribute('style') ?? '').not.toMatch(/transition|animation/i);
    }
  });
});

// ── criterion 12 / finding lor-findings-triage-255 ────────────────────

describe('criterion 12 — the echo guard is consumed once (colorArea.tsx site)', () => {
  /**
   * `emitted.current` answers "did the value I am being handed come back from
   * the parent because I just emitted it?". That question is asked about ONE
   * arrival. Leaving the ref set after the echo has been matched makes it
   * answer "yes" for every later arrival of the same colour too, so a parent
   * restoring a colour the area emitted earlier — an undo, a preset re-applied
   * — reads as a stale echo and does not re-seed. The thumbs then keep the
   * working point of the colour the user left, while the stored colour is the
   * restored one, and the next arrow press commits from the stale point.
   *
   * The sibling guard, `sameValue(emitted.current, value)` in `color.tsx`, has
   * the same defect and is pinned in `colorPicker.test.tsx` under the same
   * criterion.
   */
  function Host(): React.ReactElement {
    const [value, setValue] = useState('34d77f');
    const firstEmit = useRef<string | null>(null);
    return (
      <>
        <ColorArea
          value={value}
          onChange={(next) => {
            if (firstEmit.current === null) firstEmit.current = next;
            setValue(next);
          }}
        />
        <button onClick={() => setValue('0000ff')}>parent replaces</button>
        <button onClick={() => setValue(firstEmit.current ?? '')}>parent restores</button>
        <output>{value}</output>
      </>
    );
  }

  it('re-seeds when the parent restores a colour the area emitted earlier', () => {
    render(<Host />);
    giveRect(plane(), PLANE);
    const start = seededHsv('34d77f');

    // One emit, then its echo: the guard's one legitimate use.
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowRight' });
    const restored = emittedFor(start.h, start.s + 1, start.v);
    expect(screen.getByText(restored)).toBeInTheDocument();
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(start.h));

    // The parent replaces it — the area re-seeds (R5.3, already covered).
    fireEvent.click(screen.getByRole('button', { name: 'parent replaces' }));
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(seededHsv('0000ff').h));

    // The parent now puts the earlier colour back. That is a replacement, not
    // an echo: the echo it matched was consumed two steps ago.
    fireEvent.click(screen.getByRole('button', { name: 'parent restores' }));
    expect(screen.getByText(restored)).toBeInTheDocument();
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(start.h));
    expect(saturationThumb()).toHaveAttribute('aria-valuenow', String(start.s + 1));
    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', String(start.v));
  });

  it('the immediate echo of an emitted value still does not re-seed', () => {
    // The other half of the contract: consuming the guard must not turn the
    // echo itself into a re-seed, or the working hue is lost on every
    // keystroke (plan trap 2 — `tinycolor('000000').toHsv()` collapses hue).
    render(<Host />);
    giveRect(plane(), PLANE);
    const start = seededHsv('34d77f');

    fireEvent.keyDown(brightnessThumb(), { key: 'Home' });
    expect(brightnessThumb()).toHaveAttribute('aria-valuenow', '0');
    expect(screen.getByText('000000')).toBeInTheDocument();
    // Black echoed back would re-derive hue 0, saturation 0.
    expect(hueSlider()).toHaveAttribute('aria-valuenow', String(start.h));
    expect(saturationThumb()).toHaveAttribute('aria-valuenow', String(start.s));
  });
});
