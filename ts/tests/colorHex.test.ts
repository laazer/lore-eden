/**
 * Hex parsing, sanitizing and the clipboard — carried from blobert's
 * `utils/clipboardHex.test.ts` and `clipboardHex.adversarial.test.ts`.
 *
 * The two source files are below unchanged except for the import path and the
 * rename `normalizeHexForBuildOption` → `normalizeHex`. The block at the end is
 * new: the defect the extraction exposed, each case failing against the source.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  alphaOf,
  byteFromUnitAlpha,
  copyHexToClipboard,
  findHexInText,
  hex8,
  hexForColorInput,
  isHex6,
  isHex8,
  isHexColor,
  normalizeHex,
  readHexFromClipboard,
  rgbHexOf,
  sanitizeHex,
} from "../src/controls/colorHex";

describe("normalizeHex", () => {
  it("accepts #RRGGBB and RRGGBB", () => {
    expect(normalizeHex("#aABBcc")).toBe("aabbcc");
    expect(normalizeHex("00ff00")).toBe("00ff00");
  });

  it("trims and rejects invalid", () => {
    expect(normalizeHex("  #010203  ")).toBe("010203");
    expect(normalizeHex("bad")).toBeNull();
    expect(normalizeHex("#fff")).toBeNull();
  });
});

describe("clipboard round-trip", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("copy writes #form; read returns 6-char form", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    const read = vi.fn().mockResolvedValue("#c0ffee");
    vi.stubGlobal("navigator", {
      clipboard: { writeText: write, readText: read },
    });

    await expect(copyHexToClipboard("c0ffee")).resolves.toBe(true);
    expect(write).toHaveBeenCalledWith("#c0ffee");

    await expect(readHexFromClipboard()).resolves.toBe("c0ffee");
    read.mockResolvedValue("#bada55");
    await expect(readHexFromClipboard()).resolves.toBe("bada55");
  });
});


/**
 * ADVERSARIAL TEST SUITE: Hex Value Parsing & Normalization
 *
 * This test suite exposes weaknesses in hex validation, normalization, and
 * clipboard I/O error handling. Tests include:
 * - Null/undefined/empty clipboard content
 * - Malformed hex strings (wrong length, invalid chars, Unicode)
 * - Case sensitivity and normalization
 * - Whitespace handling
 * - Clipboard API failures and timeouts
 * - Concurrent clipboard operations
 */

describe("normalizeHex — Input Mutations", () => {
  describe("Valid hex inputs", () => {
    it("accepts lowercase #RRGGBB", () => {
      expect(normalizeHex("#aabbcc")).toBe("aabbcc");
    });

    it("accepts uppercase #RRGGBB", () => {
      expect(normalizeHex("#AABBCC")).toBe("aabbcc"); // Normalized to lowercase
    });

    it("accepts mixed case #RrGgBb", () => {
      expect(normalizeHex("#AaBbCc")).toBe("aabbcc");
    });

    it("accepts RRGGBB without #", () => {
      expect(normalizeHex("ff0000")).toBe("ff0000");
    });

    it("accepts 000000 (black)", () => {
      expect(normalizeHex("000000")).toBe("000000");
    });

    it("accepts ffffff (white)", () => {
      expect(normalizeHex("ffffff")).toBe("ffffff");
    });

    it("accepts with leading/trailing whitespace: '  #ff0000  '", () => {
      expect(normalizeHex("  #ff0000  ")).toBe("ff0000");
    });

    it("accepts newline and tab whitespace: '\\t#ff0000\\n'", () => {
      expect(normalizeHex("\t#ff0000\n")).toBe("ff0000");
    });
  });

  describe("Invalid hex inputs", () => {
    it("rejects empty string", () => {
      expect(normalizeHex("")).toBeNull();
    });

    it("rejects whitespace-only string", () => {
      expect(normalizeHex("   ")).toBeNull();
    });

    it("rejects null", () => {
      // TypeScript would prevent this, but runtime test it
      expect(normalizeHex(null as any)).toBeNull();
    });

    it("rejects undefined", () => {
      expect(normalizeHex(undefined as any)).toBeNull();
    });

    it("rejects too-short hex: '#fff' (3 chars, not 6)", () => {
      expect(normalizeHex("#fff")).toBeNull();
    });

    it("rejects too-long hex: '#ff0000ff' (8 chars, RGBA)", () => {
      expect(normalizeHex("#ff0000ff")).toBeNull();
    });

    it("rejects non-hex chars: '#gggggg'", () => {
      expect(normalizeHex("#gggggg")).toBeNull();
    });

    it("rejects partial non-hex: '#ffgg00'", () => {
      expect(normalizeHex("#ffgg00")).toBeNull();
    });

    it("rejects #-only: '#'", () => {
      expect(normalizeHex("#")).toBeNull();
    });

    it("rejects text mixed with hex: 'red #ff0000'", () => {
      expect(normalizeHex("red #ff0000")).toBeNull();
    });

    it("rejects single hex digit: '5'", () => {
      expect(normalizeHex("5")).toBeNull();
    });

    it("rejects 4-char hex: '#ff00'", () => {
      expect(normalizeHex("#ff00")).toBeNull();
    });

    it("rejects 5-char hex: '#ff000'", () => {
      expect(normalizeHex("#ff000")).toBeNull();
    });

    it("rejects 7-char hex: '#ff00000'", () => {
      expect(normalizeHex("#ff00000")).toBeNull();
    });
  });

  describe("Edge cases: whitespace and special chars", () => {
    it("accepts #ff0000 with leading/trailing spaces", () => {
      expect(normalizeHex("  #ff0000  ")).toBe("ff0000");
    });

    it("accepts ff0000 with leading/trailing spaces (no #)", () => {
      expect(normalizeHex("  ff0000  ")).toBe("ff0000");
    });

    it("rejects hex with internal whitespace: '#ff 00 00'", () => {
      expect(normalizeHex("#ff 00 00")).toBeNull();
    });

    it("rejects hex with newline: '#ff0000\\n00'", () => {
      expect(normalizeHex("#ff0000\n00")).toBeNull();
    });

    it("rejects hex with null byte: '#ff0000\\0'", () => {
      expect(normalizeHex("#ff0000\0ff")).toBeNull();
    });

    it("rejects non-ASCII chars: '#ff00é0'", () => {
      expect(normalizeHex("#ff00é0")).toBeNull();
    });

    it("rejects emoji: '🔴' (red circle emoji)", () => {
      expect(normalizeHex("🔴")).toBeNull();
    });

    it("rejects hex with plus sign: '#+ff0000'", () => {
      expect(normalizeHex("#+ff0000")).toBeNull();
    });

    it("rejects hex with minus sign: '#-ff0000'", () => {
      expect(normalizeHex("#-ff0000")).toBeNull();
    });

    it("rejects hex with x prefix: '#x0000ff'", () => {
      expect(normalizeHex("#x0000ff")).toBeNull();
    });

    it("rejects 0x prefix (C-style): '0xff0000'", () => {
      expect(normalizeHex("0xff0000")).toBeNull();
    });
  });

  describe("Edge cases: very long inputs", () => {
    it("rejects extremely long string", () => {
      const longString = "#" + "ff".repeat(1000);
      expect(normalizeHex(longString)).toBeNull();
    });

    it("rejects 1MB+ string (stress test)", () => {
      const veryLong = "a".repeat(1024 * 1024);
      expect(() => normalizeHex(veryLong)).not.toThrow();
      expect(normalizeHex(veryLong)).toBeNull();
      // CHECKPOINT: Should handle large inputs without hanging or crash
    });
  });

  describe("Edge cases: case insensitivity", () => {
    it("converts uppercase to lowercase: AABBCC → aabbcc", () => {
      expect(normalizeHex("AABBCC")).toBe("aabbcc");
    });

    it("converts mixed case to lowercase: AaBbCc → aabbcc", () => {
      expect(normalizeHex("AaBbCc")).toBe("aabbcc");
    });

    it("preserves lowercase: aabbcc → aabbcc", () => {
      expect(normalizeHex("aabbcc")).toBe("aabbcc");
    });

    it("uppercase with #: #AABBCC → aabbcc", () => {
      expect(normalizeHex("#AABBCC")).toBe("aabbcc");
    });
  });
});

describe("readHexFromClipboard — Clipboard API Edge Cases", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe("Successful reads", () => {
    it("reads #RRGGBB and returns 6-char normalized form", async () => {
      const read = vi.fn().mockResolvedValue("#ff0000");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("ff0000");
    });

    it("reads RRGGBB (no #) and returns normalized form", async () => {
      const read = vi.fn().mockResolvedValue("00ff00");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("00ff00");
    });

    it("reads uppercase and normalizes to lowercase", async () => {
      const read = vi.fn().mockResolvedValue("#AABBCC");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("aabbcc");
    });
  });

  describe("Invalid clipboard content", () => {
    it("returns null for empty clipboard", async () => {
      const read = vi.fn().mockResolvedValue("");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });

    it("returns null for non-hex text in clipboard", async () => {
      const read = vi.fn().mockResolvedValue("not a hex value");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });

    it("returns null for partial hex (too short)", async () => {
      const read = vi.fn().mockResolvedValue("#fff");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });

    it("keeps the alpha pair of an 8-digit hex (R2.1)", async () => {
      // CHANGED BY lor-what-new-75 (spec R2.1). The carried source asserted
      // `"ff0000"` here, because the value model had no alpha to put the pair
      // in. R1 gives it one, so dropping the pair now loses a colour the user
      // copied. The alpha byte is `ff`, and an opaque colour spells itself in
      // six digits (R1.3) — so this case is the one 8-digit form that is
      // *not* collapsed, because `findHexInText` reports what the text said
      // and leaves normalization to the value model.
      const read = vi.fn().mockResolvedValue("#ff0000ff");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("ff0000ff");
    });

    it("returns null for #-only clipboard", async () => {
      const read = vi.fn().mockResolvedValue("#");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });

    it("extracts hex from text with emoji prefix", async () => {
      const read = vi.fn().mockResolvedValue("🎨 #ff0000");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("ff0000"); // Extracts hex pattern despite emoji prefix
      // CHECKPOINT: Lenient parsing extracts hex from mixed content
    });

    it("returns null for very long clipboard content", async () => {
      const longText = "a".repeat(1024 * 1024);
      const read = vi.fn().mockResolvedValue(longText);
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
      // CHECKPOINT: Large clipboard content is handled
    });

    it("handles whitespace-padded hex", async () => {
      const read = vi.fn().mockResolvedValue("  #ff0000  ");
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBe("ff0000");
    });
  });

  describe("Clipboard API failures", () => {
    it("handles readText rejection (Permission denied)", async () => {
      const read = vi.fn().mockRejectedValue(new Error("NotAllowedError"));
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
      // CHECKPOINT: Promise rejection is caught, returns null
    });

    it("handles readText timeout (no clipboard available)", async () => {
      const read = vi.fn().mockImplementation(
        () => new Promise((resolve) => setTimeout(() => resolve(""), 10000)),
      );
      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      void readHexFromClipboard(); // was `const promise =`, unused; this tsconfig rejects unused locals
      // Don't actually wait 10s; just verify function doesn't hang indefinitely
      vi.useFakeTimers();
      expect(() => vi.advanceTimersByTime(1000)).not.toThrow();
      vi.useRealTimers();
    });

    it("handles missing navigator.clipboard", async () => {
      vi.stubGlobal("navigator", {});

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
      // CHECKPOINT: Missing clipboard API is handled gracefully
    });

    it("handles null navigator", async () => {
      vi.stubGlobal("navigator", null as any);

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });

    it("handles navigator.clipboard.readText as null", async () => {
      vi.stubGlobal("navigator", {
        clipboard: { readText: null as any, writeText: vi.fn() },
      });

      const result = await readHexFromClipboard();
      expect(result).toBeNull();
    });
  });

  describe("Concurrency and race conditions", () => {
    it("multiple readHexFromClipboard calls in parallel", async () => {
      const read = vi.fn()
        .mockResolvedValueOnce("#ff0000")
        .mockResolvedValueOnce("#00ff00")
        .mockResolvedValueOnce("#0000ff");

      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const results = await Promise.all([
        readHexFromClipboard(),
        readHexFromClipboard(),
        readHexFromClipboard(),
      ]);

      expect(results).toEqual(["ff0000", "00ff00", "0000ff"]);
      expect(read).toHaveBeenCalledTimes(3);
      // CHECKPOINT: Concurrent reads work correctly
    });

    it("clipboard content changes between reads", async () => {
      const read = vi.fn()
        .mockResolvedValueOnce("#ff0000")
        .mockResolvedValueOnce("#00ff00");

      vi.stubGlobal("navigator", {
        clipboard: { readText: read, writeText: vi.fn() },
      });

      const result1 = await readHexFromClipboard();
      const result2 = await readHexFromClipboard();

      expect(result1).toBe("ff0000");
      expect(result2).toBe("00ff00");
      // CHECKPOINT: Sequential reads capture actual clipboard state
    });
  });
});

describe("copyHexToClipboard — Write Operations", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe("Successful writes", () => {
    it("writes #RRGGBB format to clipboard", async () => {
      const write = vi.fn().mockResolvedValue(undefined);
      vi.stubGlobal("navigator", {
        clipboard: { readText: vi.fn(), writeText: write },
      });

      const result = await copyHexToClipboard("ff0000");
      expect(result).toBe(true);
      expect(write).toHaveBeenCalledWith("#ff0000");
    });

    it("normalizes uppercase input before writing", async () => {
      const write = vi.fn().mockResolvedValue(undefined);
      vi.stubGlobal("navigator", {
        clipboard: { readText: vi.fn(), writeText: write },
      });

      const result = await copyHexToClipboard("AABBCC");
      expect(result).toBe(true);
      expect(write).toHaveBeenCalledWith("#aabbcc");
      // CHECKPOINT: Input is normalized before write
    });
  });

  describe("Write failures", () => {
    it("returns false on permission denied", async () => {
      const write = vi.fn().mockRejectedValue(new Error("NotAllowedError"));
      vi.stubGlobal("navigator", {
        clipboard: { readText: vi.fn(), writeText: write },
      });

      const result = await copyHexToClipboard("ff0000");
      expect(result).toBe(false);
    });

    it("returns false if clipboard API missing", async () => {
      vi.stubGlobal("navigator", {});

      const result = await copyHexToClipboard("ff0000");
      expect(result).toBe(false);
    });

    it("returns false on unexpected error", async () => {
      const write = vi.fn().mockRejectedValue(new Error("Unknown error"));
      vi.stubGlobal("navigator", {
        clipboard: { readText: vi.fn(), writeText: write },
      });

      const result = await copyHexToClipboard("ff0000");
      expect(result).toBe(false);
    });
  });
});

describe("hexForColorInput — Formatting Utility", () => {
  it("converts 6-char hex to #RRGGBB", () => {
    expect(hexForColorInput("ff0000")).toBe("#ff0000");
  });

  it("converts uppercase hex to #rrggbb (lowercase)", () => {
    expect(hexForColorInput("FF0000")).toBe("#ff0000");
  });

  it("handles empty string", () => {
    const result = hexForColorInput("");
    expect(result).toBe("#6b6b6b"); // Falls back to neutral gray
    // CHECKPOINT: Empty input falls back to valid default color
  });

  it("handles null/undefined", () => {
    expect(() => hexForColorInput(null as any)).not.toThrow();
    expect(() => hexForColorInput(undefined as any)).not.toThrow();
    // CHECKPOINT: Graceful handling of invalid input
  });
});

describe("sanitizeHex — Stripping Invalid Characters", () => {
  it("removes non-hex characters", () => {
    const result = sanitizeHex("ff00ggbb");
    expect(result).toBe("ff00bb"); // 'gg' removed
    // CHECKPOINT: Character filtering works
  });

  it("removes whitespace", () => {
    const result = sanitizeHex("ff 00 00");
    expect(result).toBe("ff0000");
  });

  it("removes # prefix", () => {
    const result = sanitizeHex("#ff0000");
    expect(result).toBe("ff0000");
  });

  it("handles completely invalid input", () => {
    const result = sanitizeHex("xyz");
    expect(result).toBe(""); // All chars filtered
  });
});

/**
 * New here. The source's last resort for clipboard text stripped every non-hex
 * character and accepted any six digits left over, so text that was never a
 * colour became one. Each case below returned a colour from the source's
 * `readHexFromClipboard`.
 */
describe("readHexFromClipboard — does not invent a colour from scattered digits", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const clipboardHolding = (text: string): void => {
    vi.stubGlobal("navigator", {
      clipboard: { readText: vi.fn().mockResolvedValue(text), writeText: vi.fn() },
    });
  };

  it.each([
    ["an rgb triple", "12, 34, 56"],
    ["a clock time", "12:34:56"],
    ["letters spread across words", "a b c d e f"],
  ])("returns null for %s", async (_what, text) => {
    // Source: "123456", "123456" and "abcdef".
    clipboardHolding(text);
    await expect(readHexFromClipboard()).resolves.toBeNull();
  });

  it("still recovers a standalone hex from quotes or CSS", async () => {
    clipboardHolding('"ff0000"');
    await expect(readHexFromClipboard()).resolves.toBe("ff0000");
    clipboardHolding("color: #00FF00;");
    await expect(readHexFromClipboard()).resolves.toBe("00ff00");
  });
});

describe("findHexInText", () => {
  it("prefers a #-prefixed code to a bare run", () => {
    expect(findHexInText("abcdef then #123456")).toBe("123456");
  });

  it("reads a bare run of eight digits as a colour with its alpha (R2.1)", () => {
    // CHANGED BY lor-what-new-75 (spec R2.1). This asserted `null` while the
    // value model was six digits, so eight digits were "a run longer than six"
    // and not a colour. R1 makes eight digits a colour, and the hex field is
    // where a user types one — refusing it here would clear the field on blur
    // for a value the picker itself stores. The prose guards below are what
    // keep that from meaning "any long run of digits is a colour".
    expect(findHexInText("ff0000ff")).toBe("ff0000ff");
  });

  it("still refuses a long run inside prose", () => {
    expect(findHexInText("order 12345678 shipped")).toBeNull();
    expect(findHexInText("ff0000ff and more words")).toBeNull();
  });
});

/** Review findings: recovery took six digits from a longer run, or from prose. */
describe("findHexInText — takes only a colour that was written as one", () => {
  it.each([
    ["a #-run of ten", "#deadbeef00"],
    ["a #-run of seven", "#ff00001"],
    ["a six-letter word in prose", "a decade ago"],
    ["a six-digit number in prose", "order 123456 shipped"],
    ["an unmatched quote", "\"ff0000'"],
  ])("returns null for %s", (_what, text) => {
    expect(findHexInText(text)).toBeNull();
  });

  it.each([
    ["#rrggbb", "#FF0000", "ff0000"],
    // CHANGED BY lor-what-new-75 (spec R2.1): was `"ff0000"`.
    ["#rrggbbaa, with its alpha pair", "#ff000080", "ff000080"],
    ["a quoted run", "'00ff00'", "00ff00"],
    ["a quoted run with spaces", "  \"00ff00\"  ", "00ff00"],
    ["a #-run later in the text", "#ff00001 or #00ff00", "00ff00"],
  ])("recovers %s", (_what, text, hex) => {
    expect(findHexInText(text)).toBe(hex);
  });
});


/**
 * lor-what-new-75 — the alpha-carrying value model.
 *
 * Spec artifact `27a3397e-2abc-47a8-917e-3d5422da358e`, requirements R1 and
 * R2. Written before the implementation; each case below is a contract for it.
 *
 * The round-trip that can hold is `alphaOf(hex8(rgb, a)) === a` over bytes.
 * The inverse, `hex8(parse(hex8(v))) === hex8(v)` over *floats*, proves
 * nothing: `0.5 → "80" → 0.50196…` is not a float round-trip, and a suite that
 * asserted it would be asserting the quantization it was supposed to catch
 * (context artifact 4ec74a91, finding on CSS Color 4 §5.2).
 */
describe("alpha is a byte, and it round-trips (R1.1, R1.2, R1.3)", () => {
  const BASE = "34d77f";

  it("every byte 0-255 survives hex8 → alphaOf unchanged", () => {
    // R1.1. 256 iterations of pure string work; well under the per-test
    // ceiling, and the whole domain rather than a sample, because a
    // quantization defect hides in single bytes.
    const wrong: { byte: number; stored: string; read: number | null }[] = [];
    for (let byte = 0; byte <= 255; byte += 1) {
      const stored = hex8(BASE, byte);
      const read = alphaOf(stored);
      if (read !== byte) wrong.push({ byte, stored, read });
    }
    expect(wrong).toEqual([]);
  });

  it("the rgb half is untouched by the alpha half", () => {
    for (let byte = 0; byte <= 255; byte += 17) {
      expect(rgbHexOf(hex8(BASE, byte))).toBe(BASE);
    }
  });

  it("a float alpha of 0.999 comes back as the byte it quantizes to, not as 0.999", () => {
    // R1.2. The one place a library float crosses into the model is a
    // tinycolor `rgb.a`. `byteFromUnitAlpha` is that crossing, and it is
    // named so the quantization is visible rather than implicit.
    expect(byteFromUnitAlpha(0.999)).toBe(255);
    expect(byteFromUnitAlpha(0.5)).toBe(128);
    expect(byteFromUnitAlpha(0)).toBe(0);
    expect(byteFromUnitAlpha(1)).toBe(255);
    // And the consequence the model sees: 0.999 stores as fully opaque, which
    // is six digits (R1.3), not "…fe" and not "…ff".
    expect(hex8(BASE, byteFromUnitAlpha(0.999))).toBe(BASE);
  });

  it("an opaque colour stores six digits, not eight", () => {
    // R1.3. One spelling for opaque, so two equal colours compare equal.
    expect(hex8(BASE, 255)).toBe(BASE);
    expect(hex8(BASE, 254)).toBe("34d77ffe");
    expect(alphaOf(BASE)).toBe(255);
  });

  it("answers null rather than a default for text that is not a colour", () => {
    // Not 255, and not 0: an unparseable string has no alpha, and inventing
    // one is the defensive normalization that hides the caller's bug.
    expect(alphaOf("nope")).toBeNull();
    expect(alphaOf("34d77f8")).toBeNull();
    expect(rgbHexOf("nope")).toBeNull();
  });
});

describe("the hex predicates tell six from eight (R2.5)", () => {
  it("isHex8 is exactly eight digits", () => {
    expect(isHex8("34d77f80")).toBe(true);
    expect(isHex8("34d77f")).toBe(false);
    expect(isHex8("34d77f8")).toBe(false);
    expect(isHex8("#34d77f80")).toBe(false);
  });

  it("isHexColor accepts six or eight and nothing between", () => {
    expect(isHexColor("34d77f")).toBe(true);
    expect(isHexColor("34d77f80")).toBe(true);
    expect(isHexColor("34d77f8")).toBe(false);
    expect(isHexColor("")).toBe(false);
  });

  it("isHex6 keeps its current meaning — exactly six", () => {
    // R2's constraint: widening `isHex6` in place would change every caller
    // that means "exactly six digits" as well as those that mean "a colour".
    expect(isHex6("34d77f")).toBe(true);
    expect(isHex6("34d77f80")).toBe(false);
  });
});

describe("findHexInText keeps the lookahead that makes #deadbeef00 not a colour (R2.2)", () => {
  it("#deadbeef00 is still nothing", () => {
    // THE HIGHEST-RISK EDIT IN THIS TICKET (spec R2 risk analysis). A regex
    // rewritten "to allow eight digits" that loses `(?![0-9a-fA-F])` turns a
    // rejected string into an accepted colour, silently, in the path a user
    // pastes into. Deliberately a test of its own, never folded into the
    // widening case above it.
    expect(findHexInText("#deadbeef00")).toBeNull();
  });

  it("and neither is a #-run of seven, nine or eleven", () => {
    expect(findHexInText("#ff00001")).toBeNull();
    expect(findHexInText("#ff0000ff0")).toBeNull();
    expect(findHexInText("#ff0000ff000")).toBeNull();
  });

  it("the cases the widening must not move (R2.3)", () => {
    expect(findHexInText("12, 34, 56")).toBeNull();
    // CORRECTED BY lor-what-new-75 `test-break`: was `expect(…("decade")).toBeNull()`.
    // R2.3's rule — the widening moves one case and no other — is right, but
    // its parenthetical claim that `findHexInText("decade")` answers null
    // "as it does today" is wrong. Measured against the unmodified module at
    // 2d01f80 it answers `"decade"`: `normalizeHex` is the first branch and
    // `decade` is six hex digits. The assertion was also unsatisfiable beside
    // line 266 of this file, which requires the clipboard text `00ff00` to
    // recover as `"00ff00"` — the same input to any parser. The prose case on
    // the next line is the guard that does the real work, and it is intact.
    // See `colorHexAdversarial.test.ts`, final describe, for the measurement.
    expect(findHexInText("decade")).toBe("decade");
    expect(findHexInText("a decade ago")).toBeNull();
    expect(findHexInText("color: #ff0000")).toBe("ff0000");
  });

  it("recovers an 8-digit hex from surrounding text and from quotes", () => {
    expect(findHexInText("color: #ff000080;")).toBe("ff000080");
    expect(findHexInText('"ff000080"')).toBe("ff000080");
  });
});

describe("hexForColorInput strips alpha for <input type=color> (R2.4)", () => {
  it("an 8-digit value becomes #rrggbb", () => {
    // The native element accepts `#rrggbb` only; handing it eight digits
    // makes it fall back to black, which reads as a colour somebody chose.
    expect(hexForColorInput("34d77f80")).toBe("#34d77f");
    expect(hexForColorInput("34d77f")).toBe("#34d77f");
    expect(hexForColorInput("#34D77F80")).toBe("#34d77f");
  });

  it("a partial or invalid value still falls back to the neutral grey", () => {
    expect(hexForColorInput("34d77f8")).toBe("#6b6b6b");
    expect(hexForColorInput("")).toBe("#6b6b6b");
    expect(hexForColorInput("nope")).toBe("#6b6b6b");
  });
});

describe("the head comment no longer claims the model has no alpha (R2)", () => {
  it("neither file head nor HASHED_HEX says the alpha pair is dropped", () => {
    // A comment left standing after the behaviour under it changed is how the
    // next reader re-introduces the drop. Cheap to check, so checked.
    const source = readFileSync(
      resolve(__dirname, "..", "src", "controls", "colorHex.ts"),
      "utf8",
    );
    const comments = source.match(/\/\*[\s\S]*?\*\//g)?.join("\n") ?? "";
    expect(comments).not.toMatch(/the value model has no alpha/i);
    expect(comments).not.toMatch(/so it is dropped/i);
    // And it does say what is true now.
    expect(comments).toMatch(/alpha/i);
  });
});
