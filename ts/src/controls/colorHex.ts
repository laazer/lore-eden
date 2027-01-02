/**
 * Hex colour text: sanitizing, normalizing, and the clipboard in both
 * directions.
 *
 * From blobert's asset editor (`utils/clipboardHex.ts`). A colour is stored as
 * **six or eight** lowercase hex digits with no `#` — eight exactly when the
 * colour is translucent, because an opaque colour has one spelling and it is
 * the short one ({@link hex8}). The clipboard carries `#rrggbb` or
 * `#rrggbbaa`, the common interchange forms.
 *
 * `normalizeHexForBuildOption` is `normalizeHex` here — "build option" is the
 * source's own noun, and a kit that names its callers' domain is one that
 * cannot be reused.
 *
 * ## Alpha is a byte
 *
 * CSS Color 4 §5.2 makes the alpha pair of an 8-digit hex a byte, so the byte
 * is the unit this module stores and {@link byteFromUnitAlpha} is the one place
 * a library float (`tinycolor(…).toRgb().a`) crosses into it. A percentage is a
 * label for a person, never a stored or transported value: `0.5` becomes `80`
 * becomes `0.50196…`, so a float round-trip is not one.
 *
 * ## One change from the source, with a test that fails against it
 *
 * Reading text that was not a hex code. The source's last resort stripped
 * *every* non-hex character from the text and accepted whatever six digits were
 * left, so a pasted `12, 34, 56` became `#123456` and `12:34:56` did too — a
 * colour nobody chose, applied without a word. Recovery now takes a `#rrggbb`
 * or `#rrggbbaa` with no further hex digit after it (`#deadbeef00` gives
 * nothing), or text that is *only* six or eight hex digits, optionally quoted.
 * A six-digit word or number inside prose — `a decade ago`, `order 123456
 * shipped` — is not a colour, and neither is anything assembled from scattered
 * digits. A whole text that *is* six or eight hex digits is one, words
 * included: `decade` and `deadbeef` are colours here and always were at six,
 * because no parser can tell them from `00ff00` without a dictionary.
 * `sanitizeHex` still strips, and so is not a recovery path: nothing here calls
 * it on text a user typed or pasted.
 */

const SIX_HEX = /^[0-9a-fA-F]{6}$/;
const EIGHT_HEX = /^[0-9a-fA-F]{8}$/;
/**
 * `#rrggbb` or `#rrggbbaa`, with no hex digit after it.
 *
 * The eight-digit branch comes first so a whole `#rrggbbaa` is preferred over
 * its own RGB prefix, and the trailing `(?![0-9a-fA-F])` is load-bearing:
 * without it `#deadbeef00` reads as a colour, which is the defect the head
 * comment above says was removed from the source. Both lengths are refused when
 * a further digit follows, so `#ff00001` and `#ff0000ff0` are nothing.
 */
const HASHED_HEX = /#([0-9a-fA-F]{8}|[0-9a-fA-F]{6})(?![0-9a-fA-F])/;
/**
 * The whole (trimmed) text is six or eight hex digits, optionally in matching
 * quotes. Eight first for the same reason as above; the backreference is what
 * refuses `"ff0000ff'`.
 */
const QUOTED_HEX = /^(["'`]?)([0-9a-fA-F]{8}|[0-9a-fA-F]{6})\1$/;

/** The alpha byte of an opaque colour, and the one length it is not written at. */
const OPAQUE_BYTE = 255;

/**
 * What `<input type="color">` shows when the value is incomplete or invalid.
 * The native picker cannot be empty — it needs *some* `#rrggbb` — so this is a
 * value for that element, not a style, and it is a neutral grey rather than
 * black so that an empty value does not read as a chosen one.
 */
const NATIVE_PICKER_FALLBACK = '#6b6b6b';

/** True for exactly six hex digits, no `#`. */
export function isHex6(raw: unknown): raw is string {
  return typeof raw === 'string' && SIX_HEX.test(raw);
}

/**
 * True for exactly eight hex digits, no `#`.
 *
 * Added beside {@link isHex6} rather than widening it: callers that mean "is
 * this a whole colour" and callers that mean "is this exactly six digits" both
 * exist, and widening in place would silently change the second kind.
 */
export function isHex8(raw: unknown): raw is string {
  return typeof raw === 'string' && EIGHT_HEX.test(raw);
}

/** True for a stored colour: six digits, or eight when it carries alpha. */
export function isHexColor(raw: unknown): raw is string {
  return isHex6(raw) || isHex8(raw);
}

/**
 * The stored spelling of `rgbHex` at `alphaByte`.
 *
 * Opaque is six digits (one spelling, so two equal colours compare equal with
 * `===`), anything else is eight. Both arguments are refused rather than
 * coerced: `"34d77f" + (256).toString(16)` is `"34d77f100"`, nine digits that
 * every predicate here rejects, and the model's own writer must not be the one
 * producer of values the model cannot read.
 */
export function hex8(rgbHex: string, alphaByte: number): string {
  if (!isHex6(rgbHex)) {
    throw new RangeError(`hex8 needs six hex digits, got ${JSON.stringify(rgbHex)}`);
  }
  if (typeof alphaByte !== 'number' || !Number.isInteger(alphaByte) || alphaByte < 0 || alphaByte > OPAQUE_BYTE) {
    throw new RangeError(`hex8 needs an alpha byte 0-${OPAQUE_BYTE}, got ${String(alphaByte)}`);
  }
  const rgb = rgbHex.toLowerCase();
  if (alphaByte === OPAQUE_BYTE) return rgb;
  return rgb + alphaByte.toString(16).padStart(2, '0');
}

/**
 * The alpha byte of a stored colour, or null when it is not one.
 *
 * Null rather than a defaulted `255`: an unparseable string has no alpha, and
 * inventing one hides the caller's bug in the place it is hardest to find.
 */
export function alphaOf(raw: unknown): number | null {
  if (isHex6(raw)) return OPAQUE_BYTE;
  if (isHex8(raw)) return Number.parseInt(raw.slice(6), 16);
  return null;
}

/** The RGB half of a stored colour, lowercase, or null when it is not one. */
export function rgbHexOf(raw: unknown): string | null {
  if (isHex6(raw)) return raw.toLowerCase();
  if (isHex8(raw)) return raw.slice(0, 6).toLowerCase();
  return null;
}

/**
 * The byte a unit alpha quantizes to — the one float crossing in the model.
 *
 * Named separately so that crossing is visible at every call site rather than
 * implicit in a `+ ''`: `0.999` is the byte `255`, not `0.999` and not `254`.
 * Out-of-range input is refused, because `Math.round(1.5 * 255)` is `383` and
 * {@link hex8} would then be asked for a ninth digit.
 */
export function byteFromUnitAlpha(unitAlpha: number): number {
  if (typeof unitAlpha !== 'number' || !Number.isFinite(unitAlpha) || unitAlpha < 0 || unitAlpha > 1) {
    throw new RangeError(`byteFromUnitAlpha needs an alpha 0-1, got ${String(unitAlpha)}`);
  }
  return Math.round(unitAlpha * OPAQUE_BYTE);
}

/**
 * Format a stored colour (no `#`) for `<input type="color">`, which requires
 * `#rrggbb` and nothing else — so an eight-digit value has its alpha pair
 * **stripped** rather than handed over, since the element answers anything else
 * with black, which reads as a colour somebody chose. Falls back to a neutral
 * grey when the value is incomplete or invalid.
 */
export function hexForColorInput(raw: string): string {
  if (typeof raw !== 'string') return NATIVE_PICKER_FALLBACK;
  const h = raw.replace(/^#/, '').trim();
  const rgb = rgbHexOf(h);
  return rgb === null ? NATIVE_PICKER_FALLBACK : `#${rgb}`;
}

/**
 * Strip `#` and non-hex characters; keep at most 6 hex digits, lowercase. Only
 * a full 6-digit result is kept; partial or corrupted input clears, so the
 * caller does not persist invalid hex. Deliberately six-digit only: this is
 * what the field strips with, not what it recovers a colour with.
 */
export function sanitizeHex(raw: string): string {
  const t = raw.replace(/^#/, '').replace(/[^0-9a-fA-F]/g, '').slice(0, 6).toLowerCase();
  return t.length === 6 ? t : '';
}

/**
 * Parse text that should *be* a six-digit hex colour — `#rrggbb` or `rrggbb`,
 * surrounding whitespace allowed — into 6 lowercase digits, or null. Strict:
 * anything else in the string rejects it. Six-digit only, like
 * {@link sanitizeHex}: only {@link findHexInText} widened to eight.
 */
export function normalizeHex(raw: string): string | null {
  if (typeof raw !== 'string') return null;
  const t = raw.trim();
  const body = t.startsWith('#') ? t.slice(1) : t;
  return SIX_HEX.test(body) ? body.toLowerCase() : null;
}

/**
 * Recover a hex colour from text that *contains* one — a line of CSS, a quoted
 * JSON value, a chat message. Strict parse first, then a `#rrggbb`/`#rrggbbaa`
 * anywhere that no further hex digit follows (so `#deadbeef00` gives nothing),
 * then text that is only six or eight hex digits, optionally in quotes. Null
 * when none of those is there: this never builds a colour out of digits that
 * were not written as one.
 */
export function findHexInText(text: string): string | null {
  if (typeof text !== 'string') return null;
  const strict = normalizeHex(text);
  if (strict !== null) return strict;
  const hashed = HASHED_HEX.exec(text);
  if (hashed?.[1] !== undefined) return hashed[1].toLowerCase();
  const quoted = QUOTED_HEX.exec(text.trim());
  return quoted?.[2] !== undefined ? quoted[2].toLowerCase() : null;
}

/** Write `#rrggbb`, or `#rrggbbaa` when the colour carries alpha. Resolves false when it could not. */
export async function copyHexToClipboard(hexWithOrWithoutHash: string): Promise<boolean> {
  const body =
    typeof hexWithOrWithoutHash === 'string' ? hexWithOrWithoutHash.trim().replace(/^#/, '').toLowerCase() : '';
  if (!isHexColor(body)) return false;
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(`#${body}`);
      return true;
    }
  } catch {
    // A denied or missing clipboard is an answer, not an error: the caller is
    // told `false` and decides whether to say so.
    return false;
  }
  return false;
}

/** Read clipboard text and return a stored colour (no `#`), or null. */
export async function readHexFromClipboard(): Promise<string | null> {
  try {
    if (typeof navigator === 'undefined' || !navigator.clipboard?.readText) return null;
    return findHexInText(await navigator.clipboard.readText());
  } catch {
    // Permission denied reads as "nothing usable on the clipboard".
    return null;
  }
}
