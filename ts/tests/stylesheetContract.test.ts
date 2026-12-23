/**
 * The stylesheet half of the primitive layer: AC2, AC4, AC10 and AC12.
 *
 * Twelve stylesheets, 3,010 lines, against one token file of 57 entries. That
 * ratio is the measured shape of this kit at c531dee51fd1 and it is not the
 * reference's (1,099 `.tsx` against essentially one sheet). This file does not
 * argue the ratio down — it pins the four properties the criteria name so the
 * thirteenth stylesheet has to justify itself in writing, and so the 43
 * absolute `font-size` literals can only fall.
 *
 * AC2  every stylesheet opens with a header stating why tokens cannot express it
 * AC4  the burn-down count of absolute `font-size` literals, measured and recorded
 * AC10 container queries, not viewport queries, for a primitive's own layout
 * AC12 10px is the functional floor, and nothing declares below it
 *
 * The gate halves of AC2 and AC10 live in `gates/tests/`: this file asserts the
 * tree complies, those assert the gate would catch a tree that did not. Both
 * are needed. A clean tree proves nothing about a detector, and a working
 * detector proves nothing about this tree.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  REPO_ROOT,
  fontSizeLiterals,
  fontSizeLiteralsByFile,
  stylesheets,
} from './primitiveSourceFixture';

/**
 * The gate's own record of the burn-down, read rather than restated.
 *
 * AC4's figure is 43 *at the commit that records it*. Hard-coding 43 here would
 * make this file fail the moment a later ticket converts a literal — which is
 * the direction the ratchet exists to allow. So the assertion is that the
 * measured count equals the recorded one and that the recorded one never rose.
 */
const RECORD_PATH = 'gates/lore_eden_gates/primitive_census_allowlist.json';

/** The count measured on the clean worktree at c531dee51fd1, by this file's own scan. */
const CEILING_AT_C531DEE = 43;

/**
 * Per-stylesheet split, and the one file AC12 is allowed to move.
 *
 * At c531dee51fd1 this read `paneChrome.css: 14`. It is **11** here, and the
 * three that went are the three AC12 names by line — `paneChrome.css:101`
 * `.pane-empty-eyebrow`, `:132` `.primitive-picker-legend`, `:199`
 * `.primitive-option-category`, all 9.5px mono and all now
 * `font-size: var(--fs-micro)`.
 *
 * AC4 ("this ticket converts none of them") and AC12 ("the three live
 * declarations below the floor are raised to `var(--fs-micro)`") cannot both be
 * true of `paneChrome.css`, because the three sub-floor declarations ARE three
 * of its fourteen literals. Raising them is the thing AC12 asks for, so AC4's
 * per-file figure for that one file moves with them and the other three files
 * are unchanged — which is still the whole of what this assertion is for: it
 * says which file moved, and no file moved that AC12 did not name.
 */
const SPLIT_AT_C531DEE: Record<string, number> = {
  'ts/src/chat/ChatLook.css': 11,
  'ts/src/chat/ComposerCommands.css': 14,
  'ts/src/chat/LiveThinkingStream.css': 4,
  // 14 at c531dee, less AC12's three 9.5px declarations.
  'ts/src/panes/paneChrome.css': 11,
};

interface CensusRecord {
  /** ISO date the allowlist was measured. */
  measured_at?: string;
  /** Zero-importer primitives, by name. */
  primitives?: string[];
  /** The burn-down: absolute `font-size` literals in stylesheets under ts/src. */
  font_size_literals?: number;
}

function censusRecord(): CensusRecord {
  const file = join(REPO_ROOT, RECORD_PATH);
  try {
    return JSON.parse(readFileSync(file, 'utf8')) as CensusRecord;
  } catch (error) {
    throw new Error(
      `${RECORD_PATH} could not be read as JSON (${String(error)}). It is the one place ` +
        "the allowlist and the burn-down are recorded; without it the census gate has " +
        'nothing to ratchet against.',
    );
  }
}

/** The declared floor, below which a size stops being functional. AC12. */
const FUNCTIONAL_FLOOR_PX = 10;

/** `paneSize.ts`'s own thresholds — the same numbers, not a second vocabulary. AC10. */
const COMPACT_WIDTH = 340;
const WIDE_WIDTH = 720;

/** A media query keyed on the viewport's size rather than on the reader's preference. */
const VIEWPORT_SIZE_QUERY =
  /@media[^{]*\(\s*(?:min-|max-)?(?:width|height|device-width|device-height|aspect-ratio)\s*[:<>=]/i;

describe('every stylesheet says why it exists (AC2)', () => {
  it('control: the scan finds at least twelve stylesheets under ts/src', () => {
    const found = stylesheets().map((file) => file.rel);
    expect(found.length, `found ${found.length}: ${found.join(', ')}`).toBeGreaterThanOrEqual(12);
  });

  it('opens each one with a block comment before any rule', () => {
    const missing = stylesheets()
      .filter((file) => !/^\s*\/\*/.test(file.text))
      .map((file) => file.rel);
    expect(missing).toEqual([]);
  });

  it('states a reason in that header, not just a filename', () => {
    // The gate checks the same property, and its test plants a reasonless
    // sheet. Here the question is only whether this tree's twelve comply: a
    // header has to carry a sentence, so a header reading `/* paneChrome */`
    // fails exactly as a missing one does.
    const thin: string[] = [];
    for (const file of stylesheets()) {
      const header = file.text.match(/^\s*\/\*([\s\S]*?)\*\//);
      const prose = (header?.[1] ?? '').replace(/^\s*\*/gm, ' ').trim();
      // Ten words is the cheapest check that distinguishes a sentence from a
      // label without grading the writing, which AC11 says stays a reviewer's job.
      if (prose.split(/\s+/).filter(Boolean).length < 10) thin.push(`${file.rel}: "${prose}"`);
    }
    expect(thin).toEqual([]);
  });
});

describe('the font-size burn-down can only fall (AC4)', () => {
  it('control: the scan finds absolute font-size literals to count', () => {
    // Over an empty scan "the count did not rise" is green forever, and the
    // ratchet would be recording zero against a tree that has 43.
    expect(fontSizeLiterals().length).toBeGreaterThan(0);
  });

  it('records the measured count in the census gate’s own record', () => {
    const recorded = censusRecord().font_size_literals;
    expect(
      recorded,
      `${RECORD_PATH} declares no font_size_literals; the gate cannot ratchet a number ` +
        'it does not hold',
    ).toBeTypeOf('number');
    expect(fontSizeLiterals().length).toBe(recorded);
  });

  it('never records more than the 43 measured at c531dee51fd1', () => {
    // The ratchet's direction, asserted against a fixed historical figure
    // rather than against itself. Comparing the record to the record is green
    // for any value at all.
    expect(censusRecord().font_size_literals!).toBeLessThanOrEqual(CEILING_AT_C531DEE);
  });

  it('leaves the literals where they are — this ticket converts none of them', () => {
    // Out of scope entry 4: the 43 live in four stylesheets three siblings
    // claim, and converting them is a restyle. If this ticket's diff reduced
    // the count, it did the thing it said it would not, and the per-file split
    // says which file moved.
    const counts = fontSizeLiteralsByFile();
    for (const [rel, expected] of Object.entries(SPLIT_AT_C531DEE)) {
      expect(counts[rel], `${rel} changed: AC4 records the count, it does not convert it`).toBe(
        expected,
      );
    }
    const unexpected = Object.entries(counts)
      .filter(([rel, n]) => n > 0 && !(rel in SPLIT_AT_C531DEE))
      .map(([rel, n]) => `${rel}: ${n}`);
    expect(unexpected).toEqual([]);
  });
});

describe('a primitive is sized by its container, not the viewport (AC10)', () => {
  it('control: the scan finds the eight prefers-reduced-motion blocks', () => {
    // Every assertion below is "no viewport query", and the tree does have
    // `@media` blocks. Without this control a scan that found no `@media` at
    // all would make them all green.
    const readerPreference = stylesheets().flatMap((file) =>
      [...file.code.matchAll(/@media[^{]*prefers-reduced-motion/gi)].map(() => file.rel),
    );
    expect(readerPreference.length).toBeGreaterThanOrEqual(8);
  });

  it('declares container-type: inline-size on the pane shell', () => {
    const paneChrome = stylesheets().find((file) => file.rel.endsWith('panes/paneChrome.css'));
    expect(paneChrome, 'ts/src/panes/paneChrome.css is gone').toBeTruthy();
    expect(paneChrome!.code).toMatch(/container-type:\s*inline-size/);
  });

  it('writes component breakpoints as @container at paneSize.ts’s own 340px and 720px', () => {
    // Not a second width vocabulary. `paneSize.ts` chose 340 and 720 once, the
    // ResizeObserver tier mechanism stays beside this, and two sets of numbers
    // for one decision is what `flexSize()` was cleaned of.
    const containerQueries = stylesheets().flatMap((file) =>
      [...file.code.matchAll(/@container[^{]*\(\s*(?:min|max)-width\s*:\s*(\d+)px/gi)].map(
        (match) => Number(match[1]),
      ),
    );
    expect(containerQueries.length, 'no @container query anywhere under ts/src').toBeGreaterThan(0);
    expect([...new Set(containerQueries)].sort((a, b) => a - b)).toEqual([
      COMPACT_WIDTH,
      WIDE_WIDTH,
    ]);
  });

  it('keys no media query on a width or a height', () => {
    const offenders = stylesheets()
      .flatMap((file) =>
        file.code
          .split('\n')
          .map((line, index) => ({ file: file.rel, line: index + 1, text: line }))
          .filter((row) => VIEWPORT_SIZE_QUERY.test(row.text)),
      )
      .map((row) => `${row.file}:${row.line}: ${row.text.trim()}`);
    expect(offenders).toEqual([]);
  });

  it('control: the width-query detector matches a width query when given one', () => {
    // The tree supplies no violation, so without this the assertion above is a
    // regex nobody has seen fire.
    expect(VIEWPORT_SIZE_QUERY.test('@media (min-width: 720px) {')).toBe(true);
    expect(VIEWPORT_SIZE_QUERY.test('@media screen and (max-height: 400px) {')).toBe(true);
    expect(VIEWPORT_SIZE_QUERY.test('@media (prefers-reduced-motion: reduce) {')).toBe(false);
    expect(VIEWPORT_SIZE_QUERY.test('@container (min-width: 340px) {')).toBe(false);
  });
});

describe('10px is the floor for anything functional (AC12)', () => {
  it('control: the scan reads font-size declarations from these stylesheets', () => {
    expect(fontSizeLiterals().length).toBeGreaterThan(0);
  });

  it('declares no font-size below 10px anywhere under ts/src', () => {
    const below = fontSizeLiterals()
      .filter((literal) => literal.unit === 'px' && literal.value < FUNCTIONAL_FLOOR_PX)
      .map((literal) => `${literal.rel}:${literal.line}: ${literal.value}px`);
    expect(below).toEqual([]);
  });

  it('raises the three sub-floor declarations to var(--fs-micro)', () => {
    // paneChrome.css:101 .pane-empty-eyebrow, :132 .primitive-picker-legend,
    // :199 .primitive-option-category — all 9.5px mono at c531dee. Asserted as
    // a count of references rather than by line number, because the three lines
    // move the moment the header AC2 requires is added above them.
    const paneChrome = stylesheets().find((file) => file.rel.endsWith('panes/paneChrome.css'));
    expect(paneChrome).toBeTruthy();
    const micro = [...paneChrome!.code.matchAll(/font-size:\s*var\(\s*--fs-micro\s*\)/g)];
    expect(
      micro.length,
      'the three 9.5px declarations should now read `font-size: var(--fs-micro)`',
    ).toBeGreaterThanOrEqual(3);
  });

  it('does not raise the floor to 11px', () => {
    // Out of scope entry 6. The description's 11 and AlysisCode's 11 both
    // predate specs.ts:93, and raising it would move 15 `--fs-micro` call sites
    // as well as these three — a restyle nobody asked for.
    const specs = readFileSync(join(REPO_ROOT, 'ts/src/tokens/specs.ts'), 'utf8');
    expect(specs).toMatch(/--fs-micro/);
    expect(specs).not.toMatch(/fsMicro[\s\S]{0,200}?["']11px["']/);
  });
});

// ── Dialog chrome: the in-repo half of R8's four gate rules ───────────
//
// `gates/tests/test_css_dialog_chrome_gate.py` proves the *detector* fires, by
// planting consumer-shaped sheets. It cannot prove anything about this tree:
// every `.css` here is the kit's own, and after lor-what-new-67 the only sheet
// with dialog chrome in it is the shell's. So this block is the other half —
// the tree complies — and R8's fixtures are the half that says the rule works.
// A clean tree proves nothing about a detector, and a working detector proves
// nothing about this tree.

/** The shell's own sheet, which legitimately does all three of the prohibited things. */
const DIALOG_SHELL = 'ts/src/controls/dialog.css';

/** The marker a sheet declares to say it OWNS the dialog chrome, rather than copying it. */
const OWNER_MARKER = 'css-org: dialog-chrome-owner';

/**
 * The per-line waiver, spelled as the gate's own markers are.
 *
 * Rule 2's false-positive surface is the widest of the four and this tree
 * already supplies one: `ts/src/controls/meter.css:68-78` is
 * `position: absolute; inset: 0; background: var(--accent)` — a meter fill
 * inside its own relatively-positioned track, which covers a 6px bar and not a
 * viewport. The spec names the waiver as the intended answer for exactly this
 * shape (R8 §3), so the scan below honours it rather than pretending the rule
 * has no cost. The alternative — narrowing rule 2 to `position: fixed`, which
 * is what all 11 of blobert's overlays actually use — is a decision for the
 * implementer and is recorded in the handoff, not taken here.
 */
const CHROME_WAIVER = 'css-org: allow-dialog-chrome';

/** A selector a dialog panel wears: the rules are scoped by what a selector names. */
const DIALOG_SELECTOR = /\.[-\w]*(?:dialog|modal|overlay|sheet)[-\w]*/i;

/** A block that covers the whole viewport: fixed or absolute, with every offset at zero. */
const FULL_VIEWPORT =
  /position:\s*(?:fixed|absolute)[\s\S]*?inset:\s*0(?:px)?\b|inset:\s*0(?:px)?[\s\S]*?position:\s*(?:fixed|absolute)/i;

interface CssBlock {
  rel: string;
  selector: string;
  /** The block's declarations, comments stripped — what a rule reads. */
  body: string;
  /** The same block as written, so a waiver comment inside it is visible. */
  raw: string;
}

function blocksOf(file: { rel: string; code: string; text: string }): CssBlock[] {
  // Split on `}` rather than parsed: every stylesheet here is flat rules and
  // `@media` wrappers, and a parser would be a second CSS grammar to maintain
  // beside the gate's own. A nested block yields its inner rule, which is the
  // granularity all three prohibitions are stated at anyway.
  const raw = file.text.split('}');
  return file.code
    .split('}')
    .map((block, index) => {
      const brace = block.indexOf('{');
      if (brace === -1) return null;
      return {
        rel: file.rel,
        selector: block.slice(0, brace).trim(),
        body: block.slice(brace + 1),
        raw: raw[index] ?? '',
      };
    })
    .filter((block): block is CssBlock => block !== null);
}

/** Whether this block, or the line after it, carries the per-line waiver. */
const waived = (block: CssBlock): boolean => block.raw.includes(CHROME_WAIVER);

/** Whether this sheet declares itself the owner of the dialog chrome, in its header. */
function declaresOwnership(file: { text: string }): boolean {
  const header = file.text.match(/^\s*\/\*([\s\S]*?)\*\//);
  return (header?.[1] ?? '').includes(OWNER_MARKER);
}

describe('only the shell owns the dialog chrome (R6’s 6f)', () => {
  it('control: the scan finds the shell’s own sheet, which does all three', () => {
    // Every assertion below is "no sheet but the shell's does X". Over a tree
    // with no shell sheet at all they are green for nothing, and the gate rules
    // would be exempting a file that does not exist.
    const shell = stylesheets().find((file) => file.rel === DIALOG_SHELL);
    expect(shell, `${DIALOG_SHELL} is gone; R6 and R7 both live in it`).toBeTruthy();
    expect(shell!.code, 'the shell declares no blur, so rule 1 has no legitimate subject')
      .toMatch(/backdrop-filter/);
    expect(
      declaresOwnership(shell!),
      `the shell claims its exemption by filename rather than by the \`${OWNER_MARKER}\` marker ` +
        'in its header, so renaming a consumer’s sheet to dialog.css would buy it the same pass',
    ).toBe(true);
  });

  it('declares backdrop-filter in no stylesheet but the owner', () => {
    const offenders = stylesheets()
      .filter((file) => !declaresOwnership(file))
      .flatMap((file) =>
        file.code
          .split('\n')
          .map((text, index) => ({ rel: file.rel, line: index + 1, text }))
          .filter(
            (row) => /backdrop-filter\s*:/i.test(row.text) && !file.text.split('\n')[row.line - 1]?.includes(CHROME_WAIVER),
          ),
      )
      .map((row) => `${row.rel}:${row.line}: ${row.text.trim()}`);
    expect(offenders).toEqual([]);
  });

  it('paints no full-viewport background outside the owner', () => {
    // The literal `rgba(0, 0, 0, .45)` at controls.css:312-316 is this rule's
    // one real in-repo subject, and R7's 7f is what deletes it.
    const offenders = stylesheets()
      .filter((file) => !declaresOwnership(file))
      .flatMap(blocksOf)
      .filter((block) => !waived(block))
      .filter((block) => FULL_VIEWPORT.test(block.body))
      .filter((block) => /background(?:-color)?\s*:\s*(?!transparent|none)[^;}]+/i.test(block.body))
      .map((block) => `${block.rel}: ${block.selector}`);
    expect(offenders).toEqual([]);
  });

  it('animates no dialog panel outside the owner', () => {
    const offenders = stylesheets()
      .filter((file) => !declaresOwnership(file))
      .flatMap(blocksOf)
      .filter((block) => !waived(block))
      .filter((block) => DIALOG_SELECTOR.test(block.selector))
      .filter((block) => /\banimation(?:-name)?\s*:\s*(?!none)[^;}]+/i.test(block.body))
      .map((block) => `${block.rel}: ${block.selector}`);
    expect(offenders).toEqual([]);
  });

  it('control: each detector fires on text written to violate', () => {
    // The tree supplies no violation once the criterion is met, so without
    // these three the assertions above are regexes nobody has seen work.
    const planted = {
      rel: 'planted.css',
      code: '.foo-modal-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.5); ' +
        'backdrop-filter: blur(2px); }\n.foo-modal-panel { animation: pop 220ms ease; }\n',
      text: '/* planted */\n',
    };
    expect(declaresOwnership(planted)).toBe(false);
    expect(/backdrop-filter\s*:/i.test(planted.code)).toBe(true);
    const blocks = blocksOf(planted);
    expect(blocks.some((b) => FULL_VIEWPORT.test(b.body))).toBe(true);
    expect(
      blocks.some(
        (b) => DIALOG_SELECTOR.test(b.selector) && /\banimation\s*:\s*(?!none)/i.test(b.body),
      ),
    ).toBe(true);
    expect(DIALOG_SELECTOR.test('.sidebar'), 'the selector scope matches a non-dialog').toBe(false);
  });
});
