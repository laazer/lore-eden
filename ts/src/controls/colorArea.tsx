/**
 * The saturation/value plane, the hue rail and the alpha rail.
 *
 * Geometry ported from loremaker's `color_picker/common/{saturation,hue,alpha}`
 * — saturation is `left / width`, value is `1 − top / height`, hue is
 * `left / width × 360`, alpha is `left / width × 255`. What did **not** come
 * with it: the JSS, the `lodash/throttle` (which drops the last move of a
 * gesture, so the colour a user released on is not always the one they get),
 * the `pageX + window.pageXOffset` offsets, and the inline `<style>` tag per
 * component.
 *
 * ## Composition: a group of two sliders, not one element
 *
 * WAI-ARIA APG has no 2D-area pattern, and its own worked colour picker is
 * `role="slider"` thumbs inside a labelled `role="group"`. So the plane is a
 * group holding a saturation thumb and a brightness thumb, each separately
 * focusable with its own `aria-valuenow`/`min`/`max`/`valuetext`, over one
 * visual point that a pointer drag still moves on both axes at once. Collapsing
 * that back to one focusable element with both numbers in `aria-valuetext` is
 * the simplification to resist: a screen-reader user then has no way to move
 * one axis.
 *
 * `Escape` cancels the gesture **in flight** and restores the value it began
 * from. Once the pointer is released there is nothing to cancel, so `Escape`
 * does nothing at all — the release clears the restore point along with the
 * gesture. Both halves matter: these listeners live on `window` for the
 * component's life, so a restore point that outlived its gesture would make the
 * next `Escape` anywhere on the page revert the colour to a value the user left
 * behind long ago.
 *
 * The key table is APG's slider table verbatim, on each thumb: arrows ±1 step,
 * `PageUp`/`PageDown` ±10, `Home`/`End` to the ends. **The value axis is not
 * inverted for the keyboard** — `ArrowUp` means brighter even though the plane
 * paints value on an inverted y, because the table is about the value and not
 * about the pixels. An implementation that reuses the painting transform for
 * the keyboard makes Up darker. Modified arrows are left to the browser:
 * `Meta+ArrowLeft` is Back, and a slider that swallows it strands the keyboard
 * on the page.
 *
 * ## Two ways the ported geometry produces a value nobody computed
 *
 * Both closed here, and both instances of one rule — *the area emits only
 * values it derived from a defined measurement of a defined working state.*
 *
 * 1. **A zero-size rect.** `left / width` is then `NaN`, which becomes `NaN`
 *    saturation and the colour `#NaNNaNNaN`. jsdom reports all zeros for every
 *    element and so does a `display:none` panel in a real browser, so this is
 *    not a test artefact. A non-positive or non-finite box makes the gesture a
 *    **no-op**: nothing emitted, nothing thrown, and nothing logged, because a
 *    hidden panel is an ordinary state and not a failure to report.
 * 2. **HSV collapse.** `tinycolor('000000').toHsv()` is `{h: 0, s: 0, v: 0}`,
 *    so hue and saturation are simply not recoverable from a stored colour once
 *    the value is zero. Re-deriving HSV from the incoming hex on every render
 *    therefore turns "drag to black and back" into red. HSV is held as working
 *    state instead, re-seeded only when the incoming value is not one this
 *    component emitted — the `emitted` / `sameValue` pattern from `./color`,
 *    extended rather than re-invented.
 *
 * With no value at all the working point is hue 0, saturation 100, value 100,
 * so the first key or drag commits something visible rather than moving a
 * number inside black; the plane draws its gradients and **no point** until
 * then.
 *
 * ## Styling
 *
 * Layout is `color.css`, on tokens. The gradients are inline because they are
 * the *colour space itself* rather than the kit's palette — `color.css` is
 * asserted to contain no literal colour at all, and a hue ramp is six literal
 * colours by definition. Nothing here animates: the point following the pointer
 * is the value, not a transition.
 */

import React, { useEffect, useRef, useState } from 'react';
import tinycolor from 'tinycolor2';

import { alphaOf, hex8, rgbHexOf } from './colorHex';
import './color.css';

/** Each axis, with the range its `aria-valuemin`/`max` state. */
const SATURATION_MAX = 100;
const BRIGHTNESS_MAX = 100;
const HUE_MAX = 360;
const ALPHA_MAX = 255;

/** APG's two step sizes. `Shift` is not a modifier here; `Page*` is the coarse step. */
const STEP = 1;
const PAGE_STEP = 10;

/** Percent, for a label and for a position. */
const PERCENT = 100;

/**
 * The colour space itself, as three gradients.
 *
 * Inline rather than in `color.css` because `color.css` is asserted to hold no
 * literal colour — every value in it is a token — and these are not the kit's
 * palette. A hue ramp is six literal hues by definition, and the plane's
 * overlays are white and black by definition; a token for either would be a
 * token nobody could re-theme.
 */
const HUE_RAMP =
  'linear-gradient(to right, #ff0000, #ffff00, #00ff00, #00ffff, #0000ff, #ff00ff, #ff0000)';
const SATURATION_RAMP = 'linear-gradient(to right, #ffffff, rgba(255, 255, 255, 0))';
const BRIGHTNESS_RAMP = 'linear-gradient(to top, #000000, rgba(0, 0, 0, 0))';

interface Hsva {
  /** 0–360 */
  readonly h: number;
  /** 0–100 */
  readonly s: number;
  /** 0–100 */
  readonly v: number;
  /** The alpha **byte**, 0–255. The percentage is a label, never the unit. */
  readonly a: number;
}

/** The working point with no value at all: full red, so the first press shows. */
const UNSEEDED: Hsva = { h: 0, s: SATURATION_MAX, v: BRIGHTNESS_MAX, a: ALPHA_MAX };

const clamp = (n: number, max: number): number => Math.min(Math.max(Math.round(n), 0), max);

/** The working HSV a stored colour implies, or the unseeded point. */
function seedFrom(value: string): Hsva {
  const rgb = rgbHexOf(value);
  const alpha = alphaOf(value);
  if (rgb === null || alpha === null) return UNSEEDED;
  const hsv = tinycolor(rgb).toHsv();
  return {
    h: clamp(hsv.h, HUE_MAX),
    s: clamp(hsv.s * PERCENT, SATURATION_MAX),
    v: clamp(hsv.v * PERCENT, BRIGHTNESS_MAX),
    a: alpha,
  };
}

/** The stored colour a working point means. Six digits when opaque. */
function storedFrom(point: Hsva): string {
  // Fractions, not 0-100: `tinycolor({s: 1})` means 100%, because the library
  // reads anything above 1 as a percentage and 1 itself as the whole.
  const rgb = tinycolor({ h: point.h, s: point.s / PERCENT, v: point.v / PERCENT }).toHex();
  return hex8(rgb, point.a);
}

const samePoint = (a: Hsva, b: Hsva): boolean =>
  a.h === b.h && a.s === b.s && a.v === b.v && a.a === b.a;

/** A box a position can actually be measured against. */
interface Box {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

function measurableBox(element: HTMLElement | null): Box | null {
  if (element === null) return null;
  const rect = element.getBoundingClientRect();
  const usable =
    Number.isFinite(rect.left) &&
    Number.isFinite(rect.top) &&
    Number.isFinite(rect.width) &&
    Number.isFinite(rect.height) &&
    rect.width > 0 &&
    rect.height > 0;
  return usable ? { left: rect.left, top: rect.top, width: rect.width, height: rect.height } : null;
}

/** Which surface a gesture is on. */
type Axis = 'plane' | 'hue' | 'alpha';

export interface ColorAreaProps {
  /** Six or eight lowercase hex digits, no `#`. Anything else is unseeded. */
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

export function ColorArea({ value, onChange, disabled = false }: ColorAreaProps): React.ReactElement {
  const [point, setPoint] = useState<Hsva>(() => seedFrom(value));
  /** The last value this component emitted, so a parent's echo does not re-seed. */
  const emitted = useRef<string | null>(null);
  /** The value the effect has already reacted to. */
  const seen = useRef(value);
  /** The gesture in flight, and the value it began from (for `Escape`). */
  const drag = useRef<{ axis: Axis; element: HTMLElement } | null>(null);
  const gestureStart = useRef<string | null>(null);
  const latest = useRef({ onChange, point });
  latest.current = { onChange, point };

  const planeRef = useRef<HTMLDivElement>(null);
  const hueRef = useRef<HTMLSpanElement>(null);
  const alphaRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (seen.current === value) return;
    seen.current = value;
    // A value the area did not emit came from the parent, and describes
    // something other than what the user is holding.
    if (value !== emitted.current) {
      setPoint(seedFrom(value));
      return;
    }
    // The echo is matched, so the guard is spent. It answers for exactly one
    // arrival: left standing, it would also call a *later* arrival of the same
    // colour an echo, so a parent restoring a colour the area emitted earlier
    // — an undo, a preset re-applied — would keep the working point of the
    // colour the user left while the stored colour is the restored one, and
    // the next arrow press would commit from that stale point.
    emitted.current = null;
  }, [value]);

  const emit = (next: Hsva): void => {
    const stored = storedFrom(next);
    emitted.current = stored;
    setPoint(next);
    latest.current.onChange(stored);
  };

  /** Emit only when something moved: a held-down arrow at an end is not a change. */
  const commit = (next: Hsva): void => {
    if (samePoint(next, latest.current.point)) return;
    emit(next);
  };

  const positionFor = (axis: Axis, box: Box, clientX: number, clientY: number): Hsva => {
    const current = latest.current.point;
    if (axis === 'plane') {
      return {
        ...current,
        s: clamp(((clientX - box.left) / box.width) * SATURATION_MAX, SATURATION_MAX),
        v: clamp((1 - (clientY - box.top) / box.height) * BRIGHTNESS_MAX, BRIGHTNESS_MAX),
      };
    }
    const across = (clientX - box.left) / box.width;
    if (axis === 'hue') return { ...current, h: clamp(across * HUE_MAX, HUE_MAX) };
    return { ...current, a: clamp(across * ALPHA_MAX, ALPHA_MAX) };
  };

  const apply = (axis: Axis, element: HTMLElement | null, clientX: number, clientY: number): boolean => {
    const box = measurableBox(element);
    // A box with no size is a hidden panel, not a failure: nothing is emitted,
    // nothing thrown, and nothing logged.
    if (box === null) return false;
    commit(positionFor(axis, box, clientX, clientY));
    return true;
  };

  useEffect(() => {
    const move = (event: PointerEvent): void => {
      const gesture = drag.current;
      if (gesture === null) return;
      apply(gesture.axis, gesture.element, event.clientX, event.clientY);
    };
    const up = (): void => {
      // BOTH refs, together. `drag` is "a gesture is in flight" and
      // `gestureStart` is "what to put back if it is cancelled", and a release
      // ends the gesture — so leaving the restore point set outlives the only
      // thing that could ever use it.
      drag.current = null;
      gestureStart.current = null;
    };
    const key = (event: KeyboardEvent): void => {
      // Gated on the DRAG, not on the restore point. A release already cleared
      // both, but the guard has to read the condition R3.5 states — "during a
      // drag" — rather than a value that merely happens to be set while one is:
      // with no gesture in flight there is nothing to cancel, and these
      // listeners are on `window`, so any Escape anywhere on the page reaches
      // here. The event is never consumed: a picker that swallows Escape stops
      // the dialog around it from closing.
      if (event.key !== 'Escape' || drag.current === null) return;
      const restore = gestureStart.current;
      drag.current = null;
      gestureStart.current = null;
      if (restore === null) return;
      emitted.current = restore;
      setPoint(seedFrom(restore));
      latest.current.onChange(restore);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
    window.addEventListener('keydown', key);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      window.removeEventListener('keydown', key);
      // Same invariant as `up()`: the two refs are one state and are cleared
      // together, so no later reader can find a restore point with no gesture.
      drag.current = null;
      gestureStart.current = null;
    };
    // The handlers read refs, so they are bound once for the component's life
    // rather than re-bound per render; a listener added per `pointerdown`
    // stacks when a `pointerup` is lost to the window blurring mid-drag.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const startGesture = (
    axis: Axis,
    element: HTMLElement | null,
    event: React.PointerEvent<HTMLElement>,
  ): void => {
    if (disabled) return;
    // `button` and `isPrimary` are undefined under jsdom's event shim, which is
    // why these read as "not the secondary button" rather than "is button 0".
    if (event.button) return;
    if (event.isPrimary === false) return;
    if (!apply(axis, element, event.clientX, event.clientY)) return;
    drag.current = { axis, element: element as HTMLElement };
    gestureStart.current = value;
    const target = event.currentTarget;
    // jsdom 25 implements neither `PointerEvent` nor `setPointerCapture`.
    if (typeof target.setPointerCapture === 'function' && typeof event.pointerId === 'number') {
      target.setPointerCapture(event.pointerId);
    }
  };

  const stepFor = (event: React.KeyboardEvent, max: number, current: number): number | null => {
    if (event.ctrlKey || event.metaKey || event.altKey) return null;
    if (event.key === 'ArrowRight' || event.key === 'ArrowUp') return Math.min(current + STEP, max);
    if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') return Math.max(current - STEP, 0);
    if (event.key === 'PageUp') return Math.min(current + PAGE_STEP, max);
    if (event.key === 'PageDown') return Math.max(current - PAGE_STEP, 0);
    if (event.key === 'Home') return 0;
    if (event.key === 'End') return max;
    return null;
  };

  const keyHandler =
    (max: number, read: (p: Hsva) => number, write: (p: Hsva, n: number) => Hsva) =>
    (event: React.KeyboardEvent<HTMLElement>): void => {
      if (disabled) return;
      const next = stepFor(event, max, read(latest.current.point));
      if (next === null) return;
      event.preventDefault();
      commit(write(latest.current.point, next));
    };

  const hueHex = tinycolor({ h: point.h, s: 1, v: 1 }).toHexString();
  const solidHex = tinycolor({ h: point.h, s: point.s / PERCENT, v: point.v / PERCENT }).toHexString();
  const hasPoint = rgbHexOf(value) !== null;
  const alphaPercent = Math.round((point.a / ALPHA_MAX) * PERCENT);

  const thumb = (
    name: string,
    now: number,
    max: number,
    text: string,
    handler: (event: React.KeyboardEvent<HTMLElement>) => void,
    extra: React.CSSProperties,
  ): React.ReactElement => (
    <span
      role="slider"
      aria-label={name}
      aria-valuenow={now}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuetext={text}
      aria-disabled={disabled || undefined}
      tabIndex={0}
      className="le-color-area-thumb"
      style={extra}
      onKeyDown={handler}
    />
  );

  return (
    <div className={`le-color-area${disabled ? ' le-color-area--disabled' : ''}`}>
      <div
        ref={planeRef}
        role="group"
        aria-label="Saturation and brightness"
        className="le-color-area-plane"
        style={{ backgroundColor: hueHex }}
        onPointerDown={(event) => startGesture('plane', planeRef.current, event)}
      >
        <span
          className="le-color-area-overlay"
          aria-hidden="true"
          style={{ backgroundImage: SATURATION_RAMP }}
        />
        <span
          className="le-color-area-overlay"
          aria-hidden="true"
          style={{ backgroundImage: BRIGHTNESS_RAMP }}
        />
        {hasPoint && (
          <span
            className="le-color-area-point"
            aria-hidden="true"
            style={{ left: `${point.s}%`, top: `${BRIGHTNESS_MAX - point.v}%` }}
          />
        )}
        {thumb(
          'Saturation',
          point.s,
          SATURATION_MAX,
          `Saturation ${point.s}%`,
          keyHandler(SATURATION_MAX, (p) => p.s, (p, n) => ({ ...p, s: n })),
          { left: `${point.s}%` },
        )}
        {thumb(
          'Brightness',
          point.v,
          BRIGHTNESS_MAX,
          `Brightness ${point.v}%`,
          keyHandler(BRIGHTNESS_MAX, (p) => p.v, (p, n) => ({ ...p, v: n })),
          { top: `${BRIGHTNESS_MAX - point.v}%` },
        )}
      </div>
      <span
        ref={hueRef}
        role="slider"
        aria-label="Hue"
        aria-valuenow={point.h}
        aria-valuemin={0}
        aria-valuemax={HUE_MAX}
        aria-valuetext={`Hue ${point.h}°`}
        aria-disabled={disabled || undefined}
        tabIndex={0}
        className="le-color-area-rail le-color-area-hue"
        style={{ backgroundImage: HUE_RAMP }}
        onPointerDown={(event) => startGesture('hue', hueRef.current, event)}
        onKeyDown={keyHandler(HUE_MAX, (p) => p.h, (p, n) => ({ ...p, h: n }))}
      >
        <span
          className="le-color-area-knob"
          aria-hidden="true"
          style={{ left: `${(point.h / HUE_MAX) * PERCENT}%` }}
        />
      </span>
      <span
        ref={alphaRef}
        role="slider"
        aria-label="Alpha"
        aria-valuenow={point.a}
        aria-valuemin={0}
        aria-valuemax={ALPHA_MAX}
        aria-valuetext={`Alpha ${point.a} of ${ALPHA_MAX} (${alphaPercent}%)`}
        aria-disabled={disabled || undefined}
        tabIndex={0}
        className="le-color-area-rail le-color-area-alpha"
        onPointerDown={(event) => startGesture('alpha', alphaRef.current, event)}
        onKeyDown={keyHandler(ALPHA_MAX, (p) => p.a, (p, n) => ({ ...p, a: n }))}
      >
        <span
          className="le-color-area-alpha-ramp"
          aria-hidden="true"
          style={{ backgroundImage: `linear-gradient(to right, transparent, ${solidHex})` }}
        />
        <span
          className="le-color-area-knob"
          aria-hidden="true"
          style={{ left: `${(point.a / ALPHA_MAX) * PERCENT}%` }}
        />
      </span>
    </div>
  );
}
