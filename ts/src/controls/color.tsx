/**
 * A colour control: a saturation/value area, a hex field, a swatch, a gradient
 * direction selector, and the picker that puts them together.
 *
 * ## Scope: this is a CONTENT colour picker
 *
 * `ColorPicker` is for **document and content colour** — a shape fill, a
 * stroke, a gradient stop, an annotation. Nothing this kit typesets will sit on
 * the colour it returns, which is what makes a free saturation/value plane the
 * right control: the operator is choosing a colour, not a colour *and* the text
 * that has to be readable on it.
 *
 * A caller who wants a **UI accent** — a chip, a badge, a status fill, anything
 * that will carry text — uses `UiColorPicker` (`./colorPair`) instead, which
 * hands back a `{name, background, foreground, ratio}` pair and refuses one
 * that cannot be read. The separation is structural, not documentary: there is
 * no tab, mode or conversion from the pair grid into the free area, and a pair
 * cannot be built from a single colour. A free area that hands back one colour
 * leaves the component to guess the text on it, and the guess is wrong
 * somewhere in the plane by construction.
 *
 * From blobert's asset editor (`components/ColorPicker/`). Its value is a
 * discriminated union, which is what was worth taking — the mode and its data
 * are one object, so they cannot disagree.
 *
 * What changed on the way, each with a test that fails against the source:
 *
 * - **The picker has no separate mode prop.** The source took `mode` *and*
 *   `value`, and rendered a panel only when the two agreed, so pressing
 *   "Gradient" while the value was still a single colour showed an empty picker
 *   until the parent had built a gradient value itself. Here the mode is
 *   `value.type`, and switching emits a value of the new type — the one last
 *   seen in that mode, or one converted from the current colour.
 * - **Copy writes only a whole colour.** The source's copy button wrote
 *   `#${hex.toUpperCase()}` of whatever was in the field, so a half-typed `ff`
 *   went to the clipboard as `#FF` — and a whole one as upper case, unlike the
 *   `#rrggbb` its own clipboard helper writes.
 * - **Blur never invents a colour.** The source sanitized by deleting non-hex
 *   characters, so pasting `color: #ff0000` and leaving the field stored
 *   `cff000` — the `c` of "color" plus five digits — and `12, 34, 56` stored
 *   `123456`. Blur now keeps a hex only when the text is one or plainly holds
 *   one (`findHexInText`); anything else clears the field, which is how a
 *   partial value was already settled, and an empty value renders as "No
 *   colour" rather than as a colour. Blur emits only when that changes the
 *   value.
 * - **A pending paste lands on the current value.** The clipboard read is
 *   async; the picker builds the new value from the latest one when it
 *   resolves, so a direction chosen meanwhile is kept.
 * - **Mode memory follows the parent.** When the parent replaces the value
 *   (not by echoing one the picker emitted), what each mode last held is
 *   forgotten, so a tab converts from the colour on screen, not an older one.
 * - **An empty or partial value renders as empty, not black.** `#${color ||
 *   "000000"}` shows black for "nobody chose", and `#fff` of a half-typed
 *   `fff` shows white; either reads as a chosen colour.
 * - **Every label is wired.** Field labels were loose `<div>`s and the direction
 *   buttons were named "→", "↓" and "◯".
 *
 * Styling is `color.css`, on tokens only. The source's was a
 * `colorPickerStyles` object of literal hex (`#3c3c3c`, `#0e639c`), so it stayed
 * dark when the app went light. The one colour a component here sets inline is
 * the *user's*, on the swatch.
 *
 * The source's image mode is not here: it cropped atlases against that app's
 * asset service, and the uv-rect maths it used is a Blender convention.
 *
 * ## What this ticket added
 *
 * - **The area** (`./colorArea`), in single mode. Gradient mode keeps its two
 *   hex fields: two stops and one plane is a focus model nobody has designed,
 *   and no acceptance criterion reaches it.
 * - **Alpha in the value model.** A colour is six *or eight* lowercase hex
 *   digits, eight exactly when it is translucent; the alpha unit is the byte.
 * - **Caller swatches**, uncapped — a dropped swatch is a colour that silently
 *   does not exist.
 * - **An eyedropper seam.** One optional prop and no browser API: see
 *   {@link ColorPickerProps.eyedropper}.
 * - **One error row** for a paste or an eyedropper that produced no colour,
 *   whose recovery destination is the operating system's own colour dialog,
 *   because a clipboard with no colour in it means the colour lives outside
 *   this app.
 */

import React, { useEffect, useId, useRef, useState } from 'react';

import { ColorArea } from './colorArea';
import {
  alphaOf,
  copyHexToClipboard,
  findHexInText,
  hexForColorInput,
  isHexColor,
  readHexFromClipboard,
} from './colorHex';
import { Field } from './display';
import { Button, TextInput } from './inputs';
import './color.css';

export type GradientDirection = 'horizontal' | 'vertical' | 'radial';

/**
 * A colour is six **or eight** lowercase hex digits with no `#`, e.g.
 * `"34d77f"` or `"34d77f80"`. Eight exactly when it is translucent: opaque has
 * one spelling, so two equal colours compare equal with `===`.
 */
export type ColorPickerValue =
  | { type: 'single'; color: string }
  | { type: 'gradient'; colorA: string; colorB: string; direction: GradientDirection };

export type ColorPickerMode = ColorPickerValue['type'];

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

/** Text for a field; a malformed value renders as empty rather than crashing. */
const asText = (raw: unknown): string => (typeof raw === 'string' ? raw : '');

/** The alpha byte of an opaque colour. */
const OPAQUE_ALPHA = 255;

/**
 * The one sentence for "whatever that was, it was not a colour".
 *
 * A paste and an eyedropper fail the same way and recover the same way, so they
 * say the same thing; two wordings for one state is how a reader learns to
 * ignore both.
 */
const NOT_A_COLOUR = "That wasn't a colour — type one, or pick it from your system.";

// ── ColorSwatch ───────────────────────────────────────────────────────

export interface ColorSwatchProps {
  /** Six or eight hex digits, no `#`. Anything else renders as an empty swatch. */
  color: string;
  label?: string;
  disabled?: boolean;
  onClick?: () => void;
}

export function ColorSwatch({ color, label, disabled = false, onClick }: ColorSwatchProps): React.ReactElement {
  const valid = isHexColor(color);
  const name = valid ? `#${color.toLowerCase()}` : 'No colour';
  // A translucent colour is drawn over the checkerboard, or it reads as an
  // opaque one — which is the same defect as rendering empty as black.
  const translucent = valid && (alphaOf(color) ?? OPAQUE_ALPHA) < OPAQUE_ALPHA;
  const chip = (
    <span
      role="img"
      aria-label={name}
      className={classes(
        'le-color-swatch',
        !valid && 'le-color-swatch--empty',
        translucent && 'le-color-swatch--alpha',
        disabled && 'le-color-swatch--disabled',
      )}
      style={valid ? { backgroundColor: `#${color.toLowerCase()}` } : undefined}
    />
  );
  const labelled = (
    <>
      {label !== undefined && <span className="le-color-label">{label}</span>}
      {chip}
    </>
  );

  if (onClick !== undefined && !disabled) {
    return (
      <Button
        variant="ghost"
        size="sm"
        className="le-color-swatch-btn"
        consequence="Selects this colour; the previous one is replaced and nothing else changes."
        onClick={onClick}
      >
        {labelled}
      </Button>
    );
  }
  return <span className="le-color-swatch-row">{labelled}</span>;
}

// ── HexInput ──────────────────────────────────────────────────────────

export interface HexInputProps {
  /** Six or eight hex digits, no `#`; partial while the user types. */
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  label?: string;
  /** Show Copy and Paste. On by default. */
  clipboard?: boolean;
  /** Told whether a copy reached the clipboard, so a host can say so. */
  onCopy?: (ok: boolean) => void;
  /**
   * An eyedropper, if the host has one. **A seam, not a feature**: this package
   * references no `window.EyeDropper` and no other browser API, and the control
   * is rendered only when the prop is supplied. The adapter a caller writes owes
   * exactly two conversions, because the platform API resolves to an object and
   * *rejects* on cancel rather than resolving to null:
   *
   * ```ts
   * const eyedropper = () =>
   *   new (window as { EyeDropper: new () => { open(): Promise<{ sRGBHex: string }> } })
   *     .EyeDropper()
   *     .open()
   *     .then((result) => result.sRGBHex)
   *     .catch(() => null);
   * ```
   *
   * Resolve with a hex in any spelling this module can read, or `null` when the
   * person cancelled; either a `null` or a rejection raises the error row.
   */
  eyedropper?: () => Promise<string | null>;
}

/** Which asynchronous control is in flight. Only that one control is disabled. */
type PendingAction = 'paste' | 'eyedropper' | null;

export function HexInput({
  value,
  onChange,
  disabled = false,
  label,
  clipboard = true,
  onCopy,
  eyedropper,
}: HexInputProps): React.ReactElement {
  const text = asText(value);
  // The clipboard read is async: a paste calls whichever `onChange` is current
  // when it resolves, not the one captured when Paste was pressed.
  const latestOnChange = useRef(onChange);
  latestOnChange.current = onChange;
  const [pending, setPending] = useState<PendingAction>(null);
  const [failed, setFailed] = useState(false);
  // The error row's recovery destination is the operating system's own colour
  // dialog, which is this element: a clipboard or an eyedropper that produced
  // no colour means the colour lives outside this app.
  const nativeRef = useRef<HTMLInputElement>(null);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>): void => {
    // Partial input is allowed while typing; blur is where it is settled.
    onChange(e.target.value.replace(/^#/, '').toLowerCase());
  };
  const handleBlur = (e: React.FocusEvent<HTMLInputElement>): void => {
    // A hex the text is, or plainly holds; otherwise empty — never digits
    // gathered from text that was not a colour.
    const settled = findHexInText(e.target.value) ?? '';
    if (settled !== text) onChange(settled);
  };
  const copy = async (): Promise<void> => {
    const ok = await copyHexToClipboard(text);
    onCopy?.(ok);
  };
  /** A resolved colour lands on the latest value; anything else is the row. */
  const settle = (hex: string | null): void => {
    if (hex !== null) {
      setFailed(false);
      latestOnChange.current(hex);
      return;
    }
    setFailed(true);
  };
  const paste = async (): Promise<void> => {
    setPending('paste');
    try {
      settle(await readHexFromClipboard());
    } finally {
      setPending(null);
    }
  };
  const pick = async (): Promise<void> => {
    if (eyedropper === undefined) return;
    setPending('eyedropper');
    try {
      const picked = await eyedropper();
      // A rejection and a `null` are the same answer to the operator, and both
      // reach the row below rather than a console nobody is reading.
      settle(picked === null ? null : findHexInText(picked));
    } catch {
      setFailed(true);
    } finally {
      setPending(null);
    }
  };

  const field = (
    <TextInput
      className="le-color-hex"
      placeholder="RRGGBB"
      value={text}
      onChange={handleChange}
      onBlur={handleBlur}
      disabled={disabled}
      spellCheck={false}
      aria-label={label === undefined ? 'Hex colour' : undefined}
    />
  );

  return (
    <>
      <div className="le-color-row">
        <input
          ref={nativeRef}
          type="color"
          className="le-color-native"
          value={hexForColorInput(text)}
          onChange={(e) => onChange(e.target.value.replace(/^#/, '').toLowerCase())}
          disabled={disabled}
          title={label === undefined ? 'Pick color' : `${label} picker`}
        />
        {label !== undefined ? (
          <Field label={label} className="le-color-field">
            {field}
          </Field>
        ) : (
          field
        )}
        {clipboard && (
          <span className="le-color-actions">
            <Button
              variant="ghost"
              size="sm"
              title="Copy hex to clipboard"
              consequence="Copies the hex to the clipboard; whatever was on it is replaced."
              disabled={disabled || !isHexColor(text)}
              onClick={() => void copy()}
            >
              Copy
            </Button>
            <Button
              variant="ghost"
              size="sm"
              title="Paste hex from clipboard"
              consequence="Replaces the colour with the clipboard's hex; the current value is lost."
              disabled={disabled || pending === 'paste'}
              onClick={() => void paste()}
            >
              {pending === 'paste' ? 'Pasting…' : 'Paste'}
            </Button>
            {eyedropper !== undefined && (
              <Button
                variant="ghost"
                size="sm"
                title="Eyedrop a colour from the screen"
                consequence="Takes the colour under the cursor; the current value is lost."
                disabled={disabled || pending === 'eyedropper'}
                onClick={() => void pick()}
              >
                {pending === 'eyedropper' ? 'Picking…' : 'Eyedrop'}
              </Button>
            )}
          </span>
        )}
      </div>
      {failed && (
        <div role="alert" className="le-color-error">
          <span>{NOT_A_COLOUR}</span>
          <Button
            variant="ghost"
            size="sm"
            consequence="Opens the operating system's colour dialog; nothing changes until you choose there."
            onClick={() => nativeRef.current?.click()}
          >
            Pick from system
          </Button>
          <Button
            variant="ghost"
            size="sm"
            consequence="Hides this message; the colour and the draft are untouched."
            onClick={() => setFailed(false)}
          >
            Dismiss
          </Button>
        </div>
      )}
    </>
  );
}

// ── DirectionSelector ─────────────────────────────────────────────────

const DIRECTIONS: readonly { value: GradientDirection; name: string; glyph: string }[] = [
  { value: 'horizontal', name: 'Horizontal', glyph: '→' },
  { value: 'vertical', name: 'Vertical', glyph: '↓' },
  { value: 'radial', name: 'Radial', glyph: '◯' },
];

export interface DirectionSelectorProps {
  direction: GradientDirection;
  onChange: (direction: GradientDirection) => void;
  disabled?: boolean;
}

export function DirectionSelector({ direction, onChange, disabled = false }: DirectionSelectorProps): React.ReactElement {
  return (
    <div className="le-color-row">
      <span className="le-color-label">Direction</span>
      <div className="le-color-segments" role="group" aria-label="Gradient direction">
        {DIRECTIONS.map((d) => (
          <Button
            key={d.value}
            variant="ghost"
            size="sm"
            disabled={disabled}
            aria-pressed={direction === d.value}
            aria-label={d.name}
            consequence={`Runs the gradient ${d.name.toLowerCase()}; the stops keep their colours.`}
            onClick={() => onChange(d.value)}
          >
            <span aria-hidden="true">{d.glyph}</span>
          </Button>
        ))}
      </div>
    </div>
  );
}

// ── ColorPicker ───────────────────────────────────────────────────────

const MODE_LABELS: Record<ColorPickerMode, string> = { single: 'Color', gradient: 'Gradient' };
const ALL_MODES: readonly ColorPickerMode[] = ['single', 'gradient'];

type Remembered = { [M in ColorPickerMode]?: Extract<ColorPickerValue, { type: M }> };

/** A value of `target`, carrying the current colour across where it can. */
/** Same mode and same data — a parent's echo of an emitted value, even if copied. */
function sameValue(a: ColorPickerValue | null, b: ColorPickerValue): boolean {
  if (a === null || a.type !== b.type) return false;
  if (a.type === 'single' && b.type === 'single') return a.color === b.color;
  if (a.type === 'gradient' && b.type === 'gradient') {
    return a.colorA === b.colorA && a.colorB === b.colorB && a.direction === b.direction;
  }
  return false;
}

function convert(value: ColorPickerValue, target: ColorPickerMode): ColorPickerValue {
  const base = value.type === 'gradient' ? asText(value.colorA) : value.type === 'single' ? asText(value.color) : '';
  if (target === 'single') return { type: 'single', color: base };
  return { type: 'gradient', colorA: base, colorB: base, direction: 'horizontal' };
}

/** A caller-supplied content colour, named for the person choosing it. */
export interface ColorSwatchOption {
  readonly name: string;
  /** Six or eight hex digits, no `#`. A partial value is not rendered. */
  readonly color: string;
}

export interface ColorPickerProps {
  value: ColorPickerValue;
  onChange: (value: ColorPickerValue) => void;
  /**
   * Colours offered as a row of swatches — usually a host's own palette.
   * **Uncapped**: `CARDS_AT_MOST` is a layout rule for summaries of equal
   * weight, and a dropped swatch is a colour that silently does not exist.
   * Content colour, so no contrast rule applies; for swatches that will carry
   * text, use `UiColorPicker`.
   */
  swatches?: readonly ColorSwatchOption[];
  /** See {@link HexInputProps.eyedropper}. A seam; no browser API is referenced. */
  eyedropper?: () => Promise<string | null>;
  /**
   * Modes offered as tabs. With one, the tabs are hidden. The picker always
   * shows `value.type`: a value whose mode is not listed renders in that mode,
   * with no tab for it (and with one listed mode, no tabs at all).
   */
  modes?: readonly ColorPickerMode[];
  disabled?: boolean;
  label?: string;
  onCopy?: (ok: boolean) => void;
}

export function ColorPicker({
  value,
  onChange,
  modes = ALL_MODES,
  disabled = false,
  label,
  onCopy,
  swatches,
  eyedropper,
}: ColorPickerProps): React.ReactElement {
  // What each mode last held, so Color → Gradient → Color returns the colour
  // the user left rather than one converted back from the gradient.
  const remembered = useRef<Remembered>({});
  const emitted = useRef<ColorPickerValue | null>(null);
  // Handlers read the value and callback of the latest render, so a paste that
  // resolves after a direction change builds on that change.
  const latest = useRef({ value, onChange });
  latest.current = { value, onChange };
  const labelId = useId();

  useEffect(() => {
    // A value the picker did not emit came from the parent; what the modes
    // held before it no longer describes what is on screen.
    if (!sameValue(emitted.current, value)) {
      remembered.current = {};
      return;
    }
    // The echo is matched, so the guard is spent — the same rule as
    // `colorArea.tsx`'s. One emit answers for one arrival; left standing, the
    // guard would also call a parent *re-applying* that value (a preset, an
    // undo) an echo, and the other mode would keep a colour the value on
    // screen no longer came from.
    emitted.current = null;
  }, [value]);

  const emit = (next: ColorPickerValue): void => {
    emitted.current = next;
    latest.current.onChange(next);
  };

  const switchTo = (target: ColorPickerMode): void => {
    const current = latest.current.value;
    if (target === current.type) return;
    if (current.type === 'single') remembered.current.single = current;
    else if (current.type === 'gradient') remembered.current.gradient = current;
    emit(remembered.current[target] ?? convert(current, target));
  };

  const updateGradient = (patch: Partial<Extract<ColorPickerValue, { type: 'gradient' }>>): void => {
    const current = latest.current.value;
    // A paste that resolves after the user switched to single mode has no
    // gradient left to land on.
    if (current.type !== 'gradient') return;
    emit({
      type: 'gradient',
      colorA: patch.colorA ?? current.colorA,
      colorB: patch.colorB ?? current.colorB,
      direction: patch.direction ?? current.direction,
    });
  };

  return (
    <div className="le-color-picker" role="group" aria-labelledby={label !== undefined ? labelId : undefined}>
      {label !== undefined && (
        <span id={labelId} className="le-color-label">
          {label}
        </span>
      )}
      {modes.length > 1 && (
        <div className="le-color-segments" role="group" aria-label="Color picker mode">
          {modes.map((m) => (
            <Button
              key={m}
              variant="ghost"
              size="sm"
              disabled={disabled}
              aria-pressed={value.type === m}
              consequence={
                m === 'single'
                  ? 'Switches to a single colour; the gradient stops are remembered.'
                  : 'Switches to a gradient; the single colour becomes its first stop.'
              }
              onClick={() => switchTo(m)}
            >
              {MODE_LABELS[m]}
            </Button>
          ))}
        </div>
      )}
      {value.type === 'single' && (
        <>
          <ColorArea
            value={asText(value.color)}
            onChange={(color) => {
              if (latest.current.value.type === 'single') emit({ type: 'single', color });
            }}
            disabled={disabled}
          />
          <ColorSwatch color={asText(value.color)} disabled={disabled} />
          <HexInput
            label="Color"
            value={value.color}
            onChange={(color) => {
              if (latest.current.value.type === 'single') emit({ type: 'single', color });
            }}
            disabled={disabled}
            onCopy={onCopy}
            eyedropper={eyedropper}
          />
          {swatches !== undefined && swatches.length > 0 && (
            <div className="le-color-swatches">
              {swatches.map((swatch, index) => (
                <ColorSwatch
                  key={`${swatch.name}:${swatch.color}:${String(index)}`}
                  label={swatch.name}
                  color={swatch.color}
                  disabled={disabled}
                  onClick={() => {
                    if (latest.current.value.type === 'single') {
                      emit({ type: 'single', color: swatch.color });
                    }
                  }}
                />
              ))}
            </div>
          )}
        </>
      )}
      {value.type === 'gradient' && (
        <>
          <HexInput
            label="From Color"
            value={value.colorA}
            onChange={(colorA) => updateGradient({ colorA })}
            disabled={disabled}
            onCopy={onCopy}
          />
          <HexInput
            label="To Color"
            value={value.colorB}
            onChange={(colorB) => updateGradient({ colorB })}
            disabled={disabled}
            onCopy={onCopy}
          />
          <DirectionSelector
            direction={value.direction}
            onChange={(direction) => updateGradient({ direction })}
            disabled={disabled}
          />
        </>
      )}
    </div>
  );
}
