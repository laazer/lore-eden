/**
 * `colorHex` — adversarial. Boundary, mutation, fuzz and assumption checks on
 * the alpha-carrying hex model, written at the `test-break` stage of
 * lor-what-new-75 against the contract `colorHex.test.ts` pins.
 *
 * The companion suite covers the requirements. This one covers what a
 * requirement does not say, which is where the defects are:
 *
 * 1. **Out-of-range alpha.** `colorHex.test.ts` sweeps the bytes `0..255` and
 *    stops there. `hex8(rgb, 256)` is the interesting input, because
 *    `(256).toString(16)` is `"100"` and the naive body therefore returns a
 *    **nine**-digit string that every predicate in the file calls invalid —
 *    a corrupt value, manufactured silently, in the one function the value
 *    model is built on.
 * 2. **The float crossing.** The companion pins `alphaOf(hex8(rgb, b)) === b`,
 *    which a pure string implementation satisfies without ever meeting a
 *    float. The crossing that actually happens in `ColorArea` is
 *    `tinycolor(hex).toRgb().a`, and `byteFromUnitAlpha` is the inverse. That
 *    loop is pinned here instead of assumed.
 * 3. **Type mutations.** `isHex6` takes `unknown` and every caller of the new
 *    predicates will hand them a value off a prop. `isHex8(null)` must answer,
 *    not throw.
 * 4. **The widening's blast radius.** R2.1 widens whole-text recovery from six
 *    digits to six-or-eight. That is not a free change: see the block at the
 *    end, which is the finding this stage reports.
 *
 * ## The policy-agnostic invariant
 *
 * Several of the inputs below have no specified answer — the spec never says
 * what `hex8(rgb, -1)` owes. Rather than invent one, those cases assert the
 * invariant that holds under *either* policy: **`hex8` either throws or
 * returns something `isHexColor` accepts.** It never invents a value that the
 * rest of the module cannot read. A test that demanded a specific error here
 * would be this stage legislating; this one fails only on a real defect.
 */
import { describe, expect, it } from "vitest";
import tinycolor from "tinycolor2";

import {
  alphaOf,
  byteFromUnitAlpha,
  findHexInText,
  hex8,
  hexForColorInput,
  isHex6,
  isHex8,
  isHexColor,
  normalizeHex,
  rgbHexOf,
  sanitizeHex,
} from "../src/controls/colorHex";

const BASE = "34d77f";

/** Every value a prop might carry that is not a well-formed colour string. */
const NOT_A_COLOUR: readonly unknown[] = [
  null,
  undefined,
  "",
  " ",
  "nope",
  "#34d77f",
  "34d77f8",
  "34d77",
  "gggggg",
  "34d77g",
  0,
  255,
  NaN,
  true,
  [],
  {},
  () => BASE,
];

describe("hex8 — the alpha byte is a byte, and nothing else gets in (boundary)", () => {
  it.each([
    ["one past the top", 256],
    ["far past the top", 4096],
    ["one below the bottom", -1],
    ["far below the bottom", -4096],
    ["a fraction", 1.5],
    ["a fraction near the top", 254.5],
    ["NaN", NaN],
    ["Infinity", Number.POSITIVE_INFINITY],
    ["-Infinity", Number.NEGATIVE_INFINITY],
    ["negative zero", -0],
    ["the largest safe integer", Number.MAX_SAFE_INTEGER],
  ])("never manufactures an unreadable value from %s", (_what, byte) => {
    // THE DEFECT THIS CATCHES. `"34d77f" + (256).toString(16).padStart(2,'0')`
    // is `"34d77f100"` — nine digits, which `isHexColor` rejects and
    // `alphaOf` reads as null. The model's own writer would be the only
    // producer of values the model cannot read.
    //
    // Either policy is defensible: refuse loudly, or clamp to the byte range.
    // What is not defensible is a ninth digit. So this asserts the invariant
    // both policies share and legislates neither.
    let produced: string | null = null;
    try {
      produced = hex8(BASE, byte as number);
    } catch {
      return; // Refusing is a correct answer.
    }
    if (produced === null) return;
    expect(isHexColor(produced)).toBe(true);
    expect(produced).toMatch(/^[0-9a-f]{6}(?:[0-9a-f]{2})?$/);
    expect(alphaOf(produced)).not.toBeNull();
  });

  it("does not silently widen the rgb half either", () => {
    // The same invariant from the other argument: a caller handing `hex8` a
    // value that is not six digits must not get a string back that looks like
    // a colour of some other length.
    for (const rgb of ["34d77f8", "#34d77f", "34d77", "", "NOPE12"]) {
      let produced: string | null = null;
      try {
        produced = hex8(rgb, 128);
      } catch {
        continue;
      }
      if (produced === null) continue;
      expect(isHexColor(produced)).toBe(true);
    }
  });

  it("is lowercase whatever case it was handed", () => {
    // The model is lowercase so that two equal colours compare equal with
    // `===`; an uppercase digit from a caller is the way that breaks.
    const produced = hex8("34D77F", 128);
    expect(produced).toBe(produced.toLowerCase());
    expect(rgbHexOf(produced)).toBe(BASE);
  });

  it("pads a byte below 16 to two digits, not one", () => {
    // `(5).toString(16)` is `"5"`. Without the pad this is seven digits and
    // every predicate in the file rejects it.
    for (const byte of [0, 1, 5, 15]) {
      const produced = hex8(BASE, byte);
      expect(produced).toHaveLength(8);
      expect(alphaOf(produced)).toBe(byte);
    }
  });
});

describe("byteFromUnitAlpha — the one float crossing in the model", () => {
  it("round-trips every byte through the library, not just through the string", () => {
    // The companion suite pins `alphaOf(hex8(rgb, b)) === b`, which a pure
    // string implementation satisfies without ever touching a float. The
    // crossing `ColorArea` actually performs is this one: the component holds
    // HSV, asks tinycolor for `rgb.a`, and must land back on the byte it
    // started from. Re-measured here over the whole domain.
    const wrong: { byte: number; viaLibrary: number }[] = [];
    for (let byte = 0; byte <= 255; byte += 1) {
      const stored = hex8(BASE, byte);
      const unit = tinycolor(stored).toRgb().a;
      const back = byteFromUnitAlpha(unit);
      if (back !== byte) wrong.push({ byte, viaLibrary: back });
    }
    expect(wrong).toEqual([]);
  });

  it.each([
    ["above the unit range", 1.5],
    ["far above", 255],
    ["below the unit range", -0.1],
    ["far below", -255],
    ["NaN", NaN],
    ["Infinity", Number.POSITIVE_INFINITY],
    ["-Infinity", Number.NEGATIVE_INFINITY],
  ])("never answers outside 0-255 for %s", (_what, unit) => {
    // `Math.round(1.5 * 255)` is 383, which `hex8` then writes as `"17f"` —
    // the nine-digit defect above, reached from the other end. Whether the
    // answer is a clamp or a throw is unspecified; that it is a byte is not.
    let byte: number | null = null;
    try {
      byte = byteFromUnitAlpha(unit);
    } catch {
      return;
    }
    if (byte === null) return;
    expect(Number.isInteger(byte)).toBe(true);
    expect(byte).toBeGreaterThanOrEqual(0);
    expect(byte).toBeLessThanOrEqual(255);
  });

  it("is monotonic across the unit interval", () => {
    // A quantization written with `Math.floor` and an off-by-one correction
    // can go backwards at a step boundary. Cheap to rule out.
    let previous = -1;
    for (let i = 0; i <= 1000; i += 1) {
      const byte = byteFromUnitAlpha(i / 1000);
      expect(byte).toBeGreaterThanOrEqual(previous);
      previous = byte;
    }
    expect(previous).toBe(255);
  });

  it("pins the two ends exactly, so a rounding mode cannot drift them", () => {
    expect(byteFromUnitAlpha(0)).toBe(0);
    expect(byteFromUnitAlpha(1)).toBe(255);
    // Just inside each end must NOT reach the end: an implementation that
    // rounded to 0 or 255 too eagerly would make a nearly-invisible colour
    // read as absent and a nearly-opaque one as opaque.
    expect(byteFromUnitAlpha(1 / 255)).toBe(1);
    expect(byteFromUnitAlpha(254 / 255)).toBe(254);
  });
});

describe("alphaOf and rgbHexOf — type and structure mutations", () => {
  it.each(NOT_A_COLOUR.map((value) => [`${typeof value} ${String(value)}`, value] as const))(
    "answers null rather than throwing for %s",
    (_label, value) => {
      // Every caller reads these off a prop. A throw here is a blank panel in
      // a consumer; a default of 255 is the defensive normalization this
      // repository has a gate for. Null is the answer, and it must be reached
      // without an exception.
      expect(() => alphaOf(value as string)).not.toThrow();
      expect(() => rgbHexOf(value as string)).not.toThrow();
      expect(alphaOf(value as string)).toBeNull();
      expect(rgbHexOf(value as string)).toBeNull();
    },
  );

  it("does not accept a # prefix, because the model does not store one", () => {
    // `#34d77f80` is the clipboard's spelling, not the model's. Accepting it
    // here would let a `#`-prefixed value into state, where `===` against a
    // stored colour silently fails.
    expect(alphaOf("#34d77f80")).toBeNull();
    expect(rgbHexOf("#34d77f80")).toBeNull();
  });

  it("does not read a 4-digit shorthand as a colour", () => {
    // `#f008` is valid CSS with alpha 0.53, and `tinycolor` parses it. The
    // model is 6-or-8 only, so a shorthand must not come back as a colour
    // with an alpha nobody can round-trip.
    expect(alphaOf("f008")).toBeNull();
    expect(alphaOf("abcd")).toBeNull();
    expect(isHexColor("f008")).toBe(false);
  });
});

describe("the predicates answer for any input, and disagree with each other only where they should", () => {
  it.each(NOT_A_COLOUR.map((value) => [`${typeof value} ${String(value)}`, value] as const))(
    "isHex8 and isHexColor answer false for %s without throwing",
    (_label, value) => {
      expect(() => isHex8(value)).not.toThrow();
      expect(() => isHexColor(value)).not.toThrow();
      expect(isHex8(value)).toBe(false);
      expect(isHexColor(value)).toBe(false);
    },
  );

  it("isHexColor is exactly isHex6 or isHex8, over a generated domain", () => {
    // The three predicates are one definition written three times, which is
    // how they drift. This is the relation asserted directly, over every
    // length from 0 to 12 in three alphabets.
    const alphabets = ["0123456789abcdef", "0123456789ABCDEF", "0123456789abcdefg"];
    for (const alphabet of alphabets) {
      for (let length = 0; length <= 12; length += 1) {
        const candidate = Array.from({ length }, (_, i) => alphabet[i % alphabet.length]).join("");
        expect(isHexColor(candidate)).toBe(isHex6(candidate) || isHex8(candidate));
      }
    }
  });

  it("accepts uppercase, because the clipboard and the hex field both produce it", () => {
    // `isHex6`'s own regex is case-insensitive today (`SIX_HEX`), so the new
    // predicates agreeing with it is the contract. If an implementation makes
    // `isHex8` lowercase-only, the field's own blur handler stops recognising
    // what a user typed.
    expect(isHex6("34D77F")).toBe(true);
    expect(isHex8("34D77F80")).toBe(true);
    expect(isHexColor("34D77F80")).toBe(true);
  });

  it("rejects whitespace rather than trimming it", () => {
    // `normalizeHex` trims; the predicates do not, and that division is the
    // reason `normalizeHex` exists. A predicate that trimmed would make
    // `" 34d77f "` a stored value.
    expect(isHex6(" 34d77f")).toBe(false);
    expect(isHex8("34d77f80 ")).toBe(false);
    expect(isHexColor("34d7 7f")).toBe(false);
  });
});

describe("the six-digit helpers are untouched by the widening (regression)", () => {
  it("normalizeHex and sanitizeHex stay six-digit only", () => {
    // R2 widens `findHexInText` and nothing else. `normalizeHex` is what the
    // hex field commits on blur and `sanitizeHex` is what it strips with; if
    // the widening leaks into either, an 8-digit value takes a different path
    // into state than the one the suite tests.
    expect(normalizeHex("34d77f80")).toBeNull();
    expect(normalizeHex("#34d77f80")).toBeNull();
    expect(sanitizeHex("34d77f80")).toBe("34d77f");
  });

  it("hexForColorInput never hands the native element something it cannot show", () => {
    // `<input type="color">` takes `#rrggbb` only. Anything else makes it
    // fall back to black, which reads as a colour somebody chose.
    const inputs = [...NOT_A_COLOUR, "34d77f80", "34D77F80", BASE, "#34d77f"];
    for (const value of inputs) {
      const out = hexForColorInput(value as string);
      expect(out).toMatch(/^#[0-9a-f]{6}$/);
    }
  });
});

describe("findHexInText — the widening moved exactly one thing (mutation matrix)", () => {
  it.each([
    ["a hashed run of 7", "#ff00001"],
    ["a hashed run of 9", "#ff0000ff0"],
    ["a hashed run of 10", "#deadbeef00"],
    ["a hashed run of 11", "#ff0000ff000"],
    ["a hashed run of 12", "#ff0000ff0000"],
    ["a bare run of 7", "ff00001"],
    ["a bare run of 9", "ff0000ff0"],
    ["a bare run of 10", "ff0000ff00"],
    ["a bare run of 12", "ff0000ff0000"],
    ["an 8-run inside prose", "ff0000ff and more words"],
    ["an 8-run after prose", "order ff0000ff shipped"],
    ["an 8-digit number in prose", "order 12345678 shipped"],
    ["two runs joined by a dot", "1.ff0000ff"],
    ["an unmatched quote round an 8-run", "\"ff0000ff'"],
  ])("refuses %s", (_what, text) => {
    // The lookahead cases, extended past the companion's 7/9/11 to the even
    // lengths and to the BARE (unhashed) runs, which take a different branch.
    // A widening written as `{6}(?:[0-9a-fA-F]{2})?` on the bare branch with
    // no anchor turns every one of these into a colour.
    expect(findHexInText(text)).toBeNull();
  });

  it.each([
    ["the first of two hashed colours", "#ff0000 then #00ff00", "ff0000"],
    ["an 8-digit first", "#ff000080 then #00ff00", "ff000080"],
    ["a 6-digit first, 8-digit second", "#ff0000 then #00ff0080", "ff0000"],
    ["a refused run before a good one", "#ff00001 or #00ff00", "00ff00"],
    ["a 10-run before a good one", "#deadbeef00 or #00ff0080", "00ff0080"],
  ])("takes %s", (_what, text, expected) => {
    // Which match wins is the part a rewritten regex reorders silently.
    expect(findHexInText(text)).toBe(expected);
  });

  it("answers for any input at all, without throwing", () => {
    for (const value of NOT_A_COLOUR) {
      expect(() => findHexInText(value as string)).not.toThrow();
    }
  });

  it("does not backtrack catastrophically on a long run of hex digits", () => {
    // The widened pattern gains an optional group in front of a lookahead,
    // which is the shape that backtracks. 50k digits is the adversarial
    // input: a catastrophic pattern does not return and the test dies on the
    // suite timeout rather than on an assertion, which is the signal wanted.
    // No elapsed-time threshold is asserted — that is what makes a
    // performance test flaky on a loaded runner.
    const long = "a".repeat(50_000);
    expect(findHexInText(long)).toBeNull();
    expect(findHexInText("#" + long)).toBeNull();
    expect(findHexInText(long + " #ff0000")).toBe("ff0000");
  });

  it("is deterministic — the same text answers the same way every time", () => {
    // `HASHED_HEX` is a module-level regex. If it is ever given the `g` flag,
    // `lastIndex` persists between calls and the second answer differs from
    // the first for no reason the caller can see.
    for (const text of ["#ff0000", "#ff000080", "color: #00ff00;", "nothing here"]) {
      const answers = Array.from({ length: 5 }, () => findHexInText(text));
      expect(new Set(answers).size).toBe(1);
    }
  });
});

/**
 * ## THE FINDING THIS STAGE REPORTS
 *
 * `colorHex.test.ts` asserts `findHexInText("decade") === null` (spec R2.3,
 * "the cases the widening must not move"), on the stated ground that this is
 * how the function "behaves today". **It is not.** Measured against the
 * unmodified module at `2d01f80`:
 *
 *     findHexInText("decade")  →  "decade"
 *     findHexInText("facade")  →  "facade"
 *     findHexInText("abcdef")  →  "abcdef"
 *
 * `normalizeHex` is the first branch of `findHexInText`, it accepts any
 * whole text that is six hex digits, and `decade` is six hex digits. The
 * premise in R2.3's parenthetical is simply wrong.
 *
 * That matters because the assertion is **unsatisfiable alongside its own
 * file**: `colorHex.test.ts:266` requires `readHexFromClipboard()` to answer
 * `"00ff00"` for the clipboard text `00ff00`, which reaches
 * `findHexInText("00ff00")`. `decade` and `00ff00` are the same input to any
 * parser — six hex digits, whole text, no delimiter. Distinguishing them needs
 * a dictionary. An implementer driving the suite green has to break whole-text
 * recovery, which is the hex field's own typed-entry path.
 *
 * R2.3's *rule* — the widening moves one case and no other — is right, and is
 * what the block below pins. Its parenthetical was the slip. The assertion in
 * `colorHex.test.ts` is corrected to the measured value, with the same note.
 */
describe("a word that is spelled in hex digits is a colour, and always was (R2.3, corrected)", () => {
  it.each(["decade", "facade", "abcdef", "dedede", "beaded", "cabbed"])(
    "recovers %s from whole text, because six hex digits is what a colour is",
    (word) => {
      // Not a new behaviour and not this ticket's doing: measured against the
      // unmodified module before any source edit. The head comment's example
      // of a non-colour is `a decade ago` — the PROSE case, which is still
      // null below — and that distinction is the real rule.
      expect(findHexInText(word)).toBe(word);
    },
  );

  it("trims the whole-text case, as normalizeHex always has", () => {
    // Surrounding whitespace is allowed on the whole-text branch and nothing
    // else is; `"decade "` is the same colour and `"a decade ago"` is not one.
    expect(findHexInText("  decade  ")).toBe("decade");
  });

  it("the prose guard is what does the work, and it is intact", () => {
    expect(findHexInText("a decade ago")).toBeNull();
    expect(findHexInText("one facade")).toBeNull();
    expect(findHexInText("order 123456 shipped")).toBeNull();
    expect(findHexInText("12, 34, 56")).toBeNull();
  });

  it("and the widening extends the same rule to eight, words included", () => {
    // THE CONSEQUENCE NOTHING UPSTREAM WRITES DOWN. R2.1 requires
    // `findHexInText("ff0000ff") === "ff0000ff"`, which can only be the
    // whole-text branch widened to six-or-eight. `deadbeef` and `cafebabe`
    // are eight hex digits, so they become colours in the same edit — they
    // answer `null` today. There is no parser that takes `ff0000ff` and
    // refuses `deadbeef`, so this is a consequence to accept knowingly, not a
    // defect to fix. The hashed 10-digit case stays refused, which is the
    // guard that actually matters.
    expect(findHexInText("deadbeef")).toBe("deadbeef");
    expect(findHexInText("cafebabe")).toBe("cafebabe");
    expect(findHexInText("#deadbeef00")).toBeNull();
    expect(findHexInText("deadbeef is a word")).toBeNull();
  });
});
