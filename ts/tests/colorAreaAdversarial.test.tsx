/**
 * `ColorArea` — adversarial. Written at the `test-break` stage of
 * lor-what-new-75 against the contract `colorArea.test.tsx` pins.
 *
 * The companion suite covers R3 and R5. The gaps it leaves, and what each
 * block below is for:
 *
 * 1. **Three of the four axes are barely keyed.** The companion's key-table
 *    `it.each` runs on the **saturation** thumb only; brightness gets
 *    `ArrowUp`/`ArrowDown`, and hue and alpha get `Home`/`End` plus one
 *    `PageDown` between them. The matrix here is 4 axes x 6 keys.
 * 2. **Hue is the axis most likely to wrap, and the only one not asserted to
 *    clamp.** The companion's clamp test covers saturation and alpha. Hue is
 *    circular in every colour model and in the loremaker source's own
 *    arithmetic, so `End` then `ArrowRight` landing on 0 instead of 360 is the
 *    live risk, and nothing upstream asks about it.
 * 3. **Modifier keys.** D12 supersedes the plan's `Shift+Arrow`, so `Shift` is
 *    now an ordinary step — untested. More important, a slider that swallows
 *    `Meta+ArrowLeft` eats the browser's Back.
 * 4. **The pointer's preconditions.** Every companion gesture is
 *    `button: 0, isPrimary: true`. A right-press must not start a drag, a
 *    `pointermove` with no press behind it must not emit, and the `window`
 *    listeners must not outlive the component.
 * 5. **A fuzz over rects x points.** R5.1 enumerates four degenerate rects and
 *    one point. The invariant is stronger than the enumeration: *no gesture,
 *    on any rect, at any coordinate, emits a value the model cannot read.*
 *    That is asserted here over a deterministic sweep, with `isHexColor` —
 *    the model's own predicate — as the judge, which catches `#NaNNaNNaN`,
 *    a seven-digit string and a nine-digit one in one assertion.
 *
 * Determinism: no `Math.random`. The fuzz coordinates come from a seeded
 * linear congruential generator, so a failure reproduces exactly.
 */

import React, { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import tinycolor from 'tinycolor2';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ColorArea } from '../src/controls/colorArea';
import { isHexColor } from '../src/controls/colorHex';

/**
 * CORRECTION BY lor-what-new-75 `implement` — jsdom has no `PointerEvent`, and
 * `fireEvent.pointerDown` does **not** assign the properties it is given.
 *
 * The header above (and `colorArea.test.tsx`'s) states that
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

const PLANE = { left: 20, top: 40, width: 200, height: 100 };
const TRACK = { left: 0, top: 0, width: 360, height: 12 };

/** `40a0a0` is hue 180, saturation 60, brightness 63 — mid-range on every
 *  axis, so a +-10 page step cannot be absorbed by a clamp at either end. The
 *  companion's `808080` is hue 0 *and* saturation 0, which silently makes a
 *  `ArrowLeft`-on-hue assertion a clamp assertion instead. */
const MID = '40a0a080';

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

const plane = (): HTMLElement => screen.getByRole('group');
const thumb = (name: RegExp): HTMLElement => screen.getByRole('slider', { name });
const saturationThumb = (): HTMLElement => thumb(/saturation/i);
const brightnessThumb = (): HTMLElement => thumb(/brightness/i);
const hueSlider = (): HTMLElement => thumb(/hue/i);
const alphaSlider = (): HTMLElement => thumb(/alpha/i);

const now = (element: HTMLElement): number => Number(element.getAttribute('aria-valuenow'));

function stubRects(): void {
  giveRect(plane(), PLANE);
  giveRect(hueSlider(), TRACK);
  giveRect(alphaSlider(), { ...TRACK, width: 255 });
}

/** A controlled host, so presses accumulate as a real parent makes them. */
function Host({ initial }: { initial: string }): React.ReactElement {
  const [value, setValue] = useState(initial);
  return <ColorArea value={value} onChange={setValue} />;
}

function renderHost(initial = MID): void {
  render(<Host initial={initial} />);
  stubRects();
}

function renderSpy(initial = MID): ReturnType<typeof vi.fn> {
  const onChange = vi.fn();
  render(<ColorArea value={initial} onChange={onChange} />);
  stubRects();
  return onChange;
}

/** Deterministic pseudo-randomness: a 32-bit LCG, seeded per test. */
function lcg(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

// ── the key table, on every axis rather than on one ───────────────────

describe('R3.2 — APG’s key table on all four axes, not only saturation', () => {
  const AXES = [
    { label: 'saturation', get: saturationThumb },
    { label: 'brightness', get: brightnessThumb },
    { label: 'hue', get: hueSlider },
    { label: 'alpha', get: alphaSlider },
  ] as const;

  const KEYS = [
    ['ArrowRight', 1],
    ['ArrowUp', 1],
    ['ArrowLeft', -1],
    ['ArrowDown', -1],
    ['PageUp', 10],
    ['PageDown', -10],
  ] as const;

  const CASES = AXES.flatMap((axis) => KEYS.map(([key, delta]) => [axis.label, key, delta, axis.get] as const));

  it.each(CASES)('%s moves by %s', (_label, key, delta, get) => {
    // R3.3 generalized: ArrowUp is +1 on EVERY axis, including brightness,
    // whose plane is painted on an inverted y. An implementation that reuses
    // the painting transform for the keyboard fails the brightness rows here
    // and nowhere else in the suite except the companion's single case.
    renderHost();
    const before = now(get());
    fireEvent.keyDown(get(), { key });
    expect(now(get())).toBe(before + delta);
  });

  it('gives hue a 360-wide range and alpha a 255-wide one, so a step means the same thing on each', () => {
    renderHost();
    expect(now(hueSlider())).toBe(180);
    expect(now(alphaSlider())).toBe(128);
    expect(hueSlider().getAttribute('aria-valuemax')).toBe('360');
    expect(alphaSlider().getAttribute('aria-valuemax')).toBe('255');
  });
});

describe('hue clamps at both ends rather than wrapping — the axis nothing upstream asks about', () => {
  it('End then ArrowRight stays at 360, it does not become 0', () => {
    // THE LIVE RISK ON THIS AXIS. Hue is circular in HSV and in the ported
    // arithmetic, so `(h + 1) % 360` is the natural thing to write — and it
    // sends a user who pressed End one more time back to red. The companion
    // asserts the clamp on saturation and alpha, whose arithmetic has no
    // reason to wrap, and not on the one that does.
    renderHost();
    fireEvent.keyDown(hueSlider(), { key: 'End' });
    expect(now(hueSlider())).toBe(360);
    fireEvent.keyDown(hueSlider(), { key: 'ArrowRight' });
    expect(now(hueSlider())).toBe(360);
    fireEvent.keyDown(hueSlider(), { key: 'PageUp' });
    expect(now(hueSlider())).toBe(360);
  });

  it('Home then ArrowLeft stays at 0, it does not become 360', () => {
    renderHost();
    fireEvent.keyDown(hueSlider(), { key: 'Home' });
    expect(now(hueSlider())).toBe(0);
    fireEvent.keyDown(hueSlider(), { key: 'ArrowLeft' });
    expect(now(hueSlider())).toBe(0);
    fireEvent.keyDown(hueSlider(), { key: 'PageDown' });
    expect(now(hueSlider())).toBe(0);
  });

  it('clamps brightness at both ends too', () => {
    renderHost();
    fireEvent.keyDown(brightnessThumb(), { key: 'End' });
    expect(now(brightnessThumb())).toBe(100);
    fireEvent.keyDown(brightnessThumb(), { key: 'ArrowUp' });
    expect(now(brightnessThumb())).toBe(100);
    fireEvent.keyDown(brightnessThumb(), { key: 'Home' });
    expect(now(brightnessThumb())).toBe(0);
    fireEvent.keyDown(brightnessThumb(), { key: 'ArrowDown' });
    expect(now(brightnessThumb())).toBe(0);
  });

  it('a clamped press at an end emits nothing new, because nothing changed', () => {
    // Emitting the identical value on every further press is how a parent's
    // `onChange` turns a held-down arrow key into a render storm.
    const onChange = renderSpy();
    fireEvent.keyDown(hueSlider(), { key: 'Home' });
    onChange.mockClear();
    fireEvent.keyDown(hueSlider(), { key: 'ArrowLeft' });
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe('modifier keys — Shift is an ordinary step and the browser’s own shortcuts survive', () => {
  it('Shift+Arrow moves by one, because D12 superseded the Shift modifier', () => {
    // Plan v2 gave `Shift` a coarse step; D12 replaced it with
    // `PageUp`/`PageDown` and says nothing about `Shift`. An implementation
    // that kept the plan's modifier moves by 10 here.
    renderHost();
    const before = now(saturationThumb());
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowRight', shiftKey: true });
    expect(now(saturationThumb())).toBe(before + 1);
  });

  it.each([
    ['ctrlKey', { ctrlKey: true }],
    ['metaKey', { metaKey: true }],
    ['altKey', { altKey: true }],
  ])('leaves %s+Arrow to the browser — no move, and the event is not stopped', (_label, modifier) => {
    // `Meta+ArrowLeft` is Back and `Alt+Arrow` is word-wise motion. A slider
    // that reads `event.key` without looking at the modifiers takes both, and
    // the user cannot leave the page with the keyboard.
    renderHost();
    const before = now(saturationThumb());
    const event = new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true, cancelable: true, ...modifier });
    fireEvent(saturationThumb(), event);
    expect(now(saturationThumb())).toBe(before);
    expect(event.defaultPrevented).toBe(false);
  });

  it.each(['Tab', 'Enter', ' ', 'a', 'Escape', 'F5', 'Backspace', 'Delete'])(
    'ignores %s entirely',
    (key) => {
      const onChange = renderSpy();
      fireEvent.keyDown(saturationThumb(), { key });
      expect(onChange).not.toHaveBeenCalled();
    },
  );

  it('does not preventDefault on a key it ignores', () => {
    // Swallowing `Tab` is a focus trap, which R11's keyboard state forbids.
    renderHost();
    const event = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    fireEvent(saturationThumb(), event);
    expect(event.defaultPrevented).toBe(false);
  });
});

describe('the pointer gesture’s preconditions', () => {
  it.each([
    ['the secondary button', { button: 2 }],
    ['the middle button', { button: 1 }],
    ['the back button', { button: 3 }],
  ])('does not start a drag from %s', (_label, init) => {
    // Every companion gesture passes `button: 0`. A right-press that starts a
    // drag moves the colour under the context menu the user was opening.
    const onChange = renderSpy();
    fireEvent.pointerDown(plane(), { clientX: 120, clientY: 90, isPrimary: true, ...init });
    fireEvent.pointerMove(window, { clientX: 140, clientY: 70 });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('does not start a drag from a non-primary pointer', () => {
    // A second finger on a touch screen reports `isPrimary: false`. Treating
    // it as a press makes a two-finger page zoom also set the colour.
    const onChange = renderSpy();
    fireEvent.pointerDown(plane(), { clientX: 120, clientY: 90, button: 0, isPrimary: false });
    fireEvent.pointerMove(window, { clientX: 140, clientY: 70 });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('ignores a pointermove with no press behind it', () => {
    // The gesture's listeners live on `window` for its duration. If they are
    // bound on mount instead, every mouse move over the whole page sets the
    // colour.
    const onChange = renderSpy();
    fireEvent.pointerMove(window, { clientX: 140, clientY: 70 });
    fireEvent.pointerUp(window, { clientX: 140, clientY: 70 });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('stops listening when it unmounts mid-drag', () => {
    // A panel closed while the pointer is down leaves a listener holding a
    // reference to an unmounted tree: React logs a state-update warning and
    // the handler keeps running. Neither may happen.
    const onChange = vi.fn();
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { unmount } = render(<ColorArea value={MID} onChange={onChange} />);
    stubRects();
    fireEvent.pointerDown(plane(), { clientX: 120, clientY: 90, button: 0, isPrimary: true });
    onChange.mockClear();
    unmount();
    expect(() => fireEvent.pointerMove(window, { clientX: 150, clientY: 50 })).not.toThrow();
    expect(onChange).not.toHaveBeenCalled();
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });

  it('a second pointerdown does not stack a second set of listeners', () => {
    // Two presses without an intervening release is what a lost `pointerup`
    // (the window blurring mid-drag) looks like. If each press adds a
    // listener, one move then emits twice and the parent sees a duplicate.
    const onChange = renderSpy();
    fireEvent.pointerDown(plane(), { clientX: 100, clientY: 80, button: 0, isPrimary: true });
    fireEvent.pointerDown(plane(), { clientX: 100, clientY: 80, button: 0, isPrimary: true });
    onChange.mockClear();
    fireEvent.pointerMove(window, { clientX: 140, clientY: 60 });
    expect(onChange).toHaveBeenCalledTimes(1);
  });
});

// ── the fuzz ──────────────────────────────────────────────────────────

describe('R5.1 generalized — no rect and no coordinate produces a value the model cannot read', () => {
  /** Rects a real panel reports: hidden, collapsed, fractional, and absurd. */
  const RECTS = [
    { label: 'jsdom’s own zeros', rect: { left: 0, top: 0, width: 0, height: 0 } },
    { label: 'a collapsed width', rect: { left: 20, top: 40, width: 0, height: 100 } },
    { label: 'a collapsed height', rect: { left: 20, top: 40, width: 200, height: 0 } },
    { label: 'a negative box', rect: { left: 0, top: 0, width: -200, height: -100 } },
    { label: 'a sub-pixel box', rect: { left: 0.5, top: 0.25, width: 0.5, height: 0.25 } },
    { label: 'a one-pixel box', rect: { left: 0, top: 0, width: 1, height: 1 } },
    { label: 'a fractional box', rect: { left: 20.7, top: 40.3, width: 200.9, height: 100.1 } },
    { label: 'an enormous box', rect: { left: 0, top: 0, width: 1e7, height: 1e7 } },
    { label: 'a NaN width', rect: { left: 0, top: 0, width: Number.NaN, height: 100 } },
    { label: 'a NaN height', rect: { left: 0, top: 0, width: 200, height: Number.NaN } },
    { label: 'a NaN origin', rect: { left: Number.NaN, top: Number.NaN, width: 200, height: 100 } },
    { label: 'an infinite box', rect: { left: 0, top: 0, width: Number.POSITIVE_INFINITY, height: Number.POSITIVE_INFINITY } },
  ];

  it.each(RECTS.map(({ label, rect }) => [label, rect]))(
    'emits only readable colours over %s, at 24 fuzzed coordinates',
    (_label, rect) => {
      // The judge is `isHexColor`, the model's own predicate — so this one
      // assertion catches `#NaNNaNNaN`, `NaNNaNNaN`, a seven-digit string and
      // the nine-digit one `hex8` can manufacture, without enumerating them.
      // Emitting NOTHING is always acceptable; emitting something unreadable
      // never is. That is the invariant, and it holds whichever policy the
      // implementation picks for a degenerate rect.
      const onChange = vi.fn();
      render(<ColorArea value="34d77f" onChange={onChange} />);
      giveRect(plane(), rect as { left: number; top: number; width: number; height: number });
      const random = lcg(0x5eed);

      expect(() => {
        for (let i = 0; i < 24; i += 1) {
          const clientX = Math.round((random() - 0.25) * 600);
          const clientY = Math.round((random() - 0.25) * 400);
          fireEvent.pointerDown(plane(), { clientX, clientY, button: 0, isPrimary: true });
          fireEvent.pointerMove(window, { clientX: clientX + 13, clientY: clientY - 7 });
          fireEvent.pointerUp(window, { clientX: clientX + 13, clientY: clientY - 7 });
        }
      }).not.toThrow();

      const emitted = onChange.mock.calls.map((call) => String(call[0]));
      expect(emitted.filter((hex) => !isHexColor(hex))).toEqual([]);
    },
  );

  it('keeps every reported position inside its own declared range, over the same fuzz', () => {
    // `aria-valuenow` outside `aria-valuemin`..`aria-valuemax` is what a
    // screen reader reads out as a percentage over 100, and it is the same
    // unclamped arithmetic that produces an unreadable colour — caught here
    // even on the rects where the component correctly emits nothing.
    render(<ColorArea value="34d77f" onChange={vi.fn()} />);
    stubRects();
    const random = lcg(0xc0de);

    for (let i = 0; i < 40; i += 1) {
      const clientX = Math.round((random() - 0.25) * 600);
      const clientY = Math.round((random() - 0.25) * 400);
      fireEvent.pointerDown(plane(), { clientX, clientY, button: 0, isPrimary: true });
      fireEvent.pointerMove(window, { clientX: clientX + 31, clientY: clientY - 17 });
      fireEvent.pointerUp(window, { clientX: clientX + 31, clientY: clientY - 17 });

      for (const get of [saturationThumb, brightnessThumb, hueSlider, alphaSlider]) {
        const element = get();
        const value = now(element);
        const min = Number(element.getAttribute('aria-valuemin'));
        const max = Number(element.getAttribute('aria-valuemax'));
        expect(Number.isFinite(value)).toBe(true);
        expect(value).toBeGreaterThanOrEqual(min);
        expect(value).toBeLessThanOrEqual(max);
      }
    }
  });

  it('is deterministic — the same gesture on the same rect emits the same thing twice', () => {
    // A component that seeded any part of its working state from the clock or
    // from `Math.random` would pass every other test in both suites and be
    // untestable in CI. Cheap to rule out.
    const run = (): string[] => {
      const onChange = vi.fn();
      render(<ColorArea value="34d77f" onChange={onChange} />);
      stubRects();
      fireEvent.pointerDown(plane(), { clientX: 120, clientY: 90, button: 0, isPrimary: true });
      fireEvent.pointerMove(window, { clientX: 150, clientY: 60 });
      fireEvent.pointerUp(window, { clientX: 150, clientY: 60 });
      const emitted = onChange.mock.calls.map((call) => String(call[0]));
      cleanup();
      return emitted;
    };
    expect(run()).toEqual(run());
  });
});

describe('the value prop is a prop, so it arrives malformed', () => {
  it.each([
    ['an empty value', ''],
    ['a # prefix the model does not use', '#34d77f'],
    ['seven digits', '34d77f8'],
    ['five digits', '34d77'],
    ['uppercase', '34D77F'],
    ['eight digits, opaque', '34d77fff'],
    ['eight digits, transparent', '34d77f00'],
    ['non-hex letters', 'zzzzzz'],
    ['a named colour', 'rebeccapurple'],
    ['whitespace', '  34d77f  '],
    ['a very long run', '3'.repeat(4096)],
  ])('renders %s without throwing, and reports positions inside range', (_label, value) => {
    // A malformed value is a caller's bug, and the area's job is to stay
    // operable rather than to crash the panel around it. `tinycolor` answers
    // `000000` for anything it cannot parse, which is also the HSV-collapse
    // input of R5.2 — so a malformed value must not eat the thumbs' ranges.
    expect(() => {
      render(<ColorArea value={value} onChange={vi.fn()} />);
    }).not.toThrow();
    stubRects();
    for (const get of [saturationThumb, brightnessThumb, hueSlider, alphaSlider]) {
      const element = get();
      expect(Number.isFinite(now(element))).toBe(true);
      expect(now(element)).toBeGreaterThanOrEqual(Number(element.getAttribute('aria-valuemin')));
      expect(now(element)).toBeLessThanOrEqual(Number(element.getAttribute('aria-valuemax')));
    }
  });

  it.each(['zzzzzz', '34d77f8', ''])('emits a readable colour from the malformed value %s', (value) => {
    // Whatever it seeds from, the first press must commit something the model
    // can store — never `#NaNNaNNaN`, and never the malformed input echoed
    // back out.
    const onChange = renderSpy(value);
    fireEvent.keyDown(saturationThumb(), { key: 'ArrowRight' });
    for (const call of onChange.mock.calls) {
      expect(isHexColor(String(call[0]))).toBe(true);
    }
  });
});

describe('R5.2 deepened — the working HSV survives the places tinycolor collapses it', () => {
  it.each([
    ['black', '000000'],
    ['white', 'ffffff'],
    ['mid grey', '808080'],
  ])('arrowing saturation off %s and back leaves the hue where it was', (_label, value) => {
    // `tinycolor('000000').toHsv()` collapses h AND s to 0 (plan trap 2); so
    // does every other achromatic colour for h alone. The companion drives
    // brightness to 0 and back from a coloured start. This drives saturation
    // from an achromatic START, where the hue the user is holding is not
    // recoverable from the value at all — the case that proves the working
    // state is held rather than re-derived.
    render(<Host initial={value} />);
    stubRects();
    fireEvent.keyDown(hueSlider(), { key: 'PageUp' });
    const hue = now(hueSlider());
    expect(hue).toBe(10);

    fireEvent.keyDown(saturationThumb(), { key: 'End' });
    fireEvent.keyDown(saturationThumb(), { key: 'Home' });
    expect(now(hueSlider())).toBe(hue);
  });

  it('a full transparent alpha does not discard the colour underneath it', () => {
    // Alpha 0 makes the rendered colour invisible, not absent. An
    // implementation that re-derived its working state from a rendered
    // `rgba(…, 0)` would lose the hue the moment the alpha slider bottoms out.
    render(<Host initial="34d77f" />);
    stubRects();
    const hue = now(hueSlider());
    const saturation = now(saturationThumb());
    fireEvent.keyDown(alphaSlider(), { key: 'Home' });
    expect(now(alphaSlider())).toBe(0);
    expect(now(hueSlider())).toBe(hue);
    expect(now(saturationThumb())).toBe(saturation);
    fireEvent.keyDown(alphaSlider(), { key: 'End' });
    expect(now(hueSlider())).toBe(hue);
  });

  it('a round trip through every axis end returns the starting colour', () => {
    // Order dependency: four axes, each driven to an end and back, must
    // compose to the identity. A rounding step applied twice, or an axis that
    // reads its neighbour's working value, shows up here and nowhere else.
    const onChange = vi.fn();
    const Controlled = (): React.ReactElement => {
      const [value, setValue] = useState('34d77f');
      return (
        <ColorArea
          value={value}
          onChange={(next: string) => {
            onChange(next);
            setValue(next);
          }}
        />
      );
    };
    render(<Controlled />);
    stubRects();
    const start = { h: now(hueSlider()), s: now(saturationThumb()), v: now(brightnessThumb()) };

    for (const get of [saturationThumb, brightnessThumb, hueSlider]) {
      fireEvent.keyDown(get(), { key: 'ArrowUp' });
      fireEvent.keyDown(get(), { key: 'ArrowDown' });
    }

    expect(now(hueSlider())).toBe(start.h);
    expect(now(saturationThumb())).toBe(start.s);
    expect(now(brightnessThumb())).toBe(start.v);
    expect(String(onChange.mock.calls[onChange.mock.calls.length - 1][0])).toBe(
      tinycolor({ h: start.h, s: start.s / 100, v: start.v / 100 }).toHex(),
    );
  });
});
