/**
 * The toast surface as source and stylesheet — R2's prohibitions, R8(c), R10's
 * required comment, R11's alignment and the whole of R12(b) and R12(c).
 *
 * Half of what this ticket promises is a statement no render can answer. jsdom
 * loads no stylesheet and runs no layout, so "the surface is solid", "the
 * insets are safe-area aware" and "the file keys no width media query" exist at
 * runtime only as text in a file. Those are asserted here, with the stylesheet
 * as the subject — the precedent is `tests/colorPicker.test.tsx:417-435`, and
 * the sibling of this file is `tests/dialogContract.test.ts`, written for the
 * same reason one ticket earlier.
 *
 * ## What a text assertion buys, and what it does not
 *
 * It buys that a declaration cannot silently disappear. It does **not** buy
 * that the computed background is opaque, that the corner sits clear of a
 * notch, or that the stack reads as foreground: that is `lor-what-new-64`'s
 * real-browser check and is named in `out_of_scope`. A later stage must not
 * report an assertion from this file as proof of an appearance.
 *
 * ## Three prohibitions here are gate failures, not style opinions
 *
 * A width or height media query anywhere under `ts/src` fails
 * `ts/tests/stylesheetContract.test.ts:188-220` and
 * `gates/lore_eden_gates/css_organization_check.py:100-107`. One absolute
 * `font-size` literal in a file outside `SPLIT_AT_C531DEE` fails
 * `stylesheetContract.test.ts:164-172`. A transition on a layout property fails
 * `gates/lore_eden_gates/css_motion_check.cjs:41-42`. Each is restated here
 * scoped to `toast.css`, so the failure names this ticket's file rather than
 * arriving as a whole-tree contract going red.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { LAYERS } from '../src/flex/layers';
import { SCREEN_SIZE_MAX_WIDTH } from '../src/flex/breakpoints';
import { lightTokenValues, tokenSpecs } from '../src/tokens';
import {
  REPO_ROOT,
  moduleFiles,
  stylesheets,
  type SourceFile,
} from './primitiveSourceFixture';

const TOAST_CSS = 'ts/src/controls/toast.css';
/** The toast primitive's own skin, split out of `controls.css` at its 600-line cap. */
const FEEDBACK_CSS = 'ts/src/controls/feedback.css';

function sheet(rel: string): SourceFile {
  const found = stylesheets().find((file) => file.rel === rel);
  expect(found, `${rel} does not exist`).toBeTruthy();
  return found!;
}

function sourceModule(rel: string): SourceFile {
  const found = moduleFiles().find((file) => file.rel === rel);
  expect(found, `${rel} does not exist`).toBeTruthy();
  return found!;
}

/** The declaration block of one selector, comment-stripped. */
function block(code: string, selector: string): string {
  const at = code.indexOf(selector);
  expect(at, `no \`${selector}\` rule in the sheet`).toBeGreaterThanOrEqual(0);
  const open = code.indexOf('{', at);
  const close = code.indexOf('}', open);
  expect(close, `\`${selector}\` is not closed`).toBeGreaterThan(open);
  return code.slice(open + 1, close);
}

// ── R12(b) — the surface is solid ─────────────────────────────────────

describe('the host’s surface is solid (R12b, AC12 1e73f295de09)', () => {
  it('paints the toast with var(--surface) and nothing translucent', () => {
    // A toast is a foreground object that has to be noticed; the glass material
    // is for always-present chrome that should recede.
    const code = sheet(TOAST_CSS).code;
    expect(code).not.toMatch(/\brgba?\s*\(/i);
    expect(code).not.toMatch(/\bhsla?\s*\(/i);
    expect(code).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });

  it('declares no backdrop-filter, in either spelling', () => {
    // The vendor-prefixed spelling counts: it is the one a consumer copies,
    // and `css_organization_check.py` grades both.
    expect(sheet(TOAST_CSS).code).not.toMatch(/(?:-webkit-)?backdrop-filter/i);
  });

  it('declares no opacity below one on the resting toast', () => {
    const resting = block(sheet(TOAST_CSS).code, '.le-toast-host');
    expect(resting).not.toMatch(/opacity\s*:\s*0?\.\d/);
  });

  it('keeps --surface opaque in both themes, so var(--surface) resolves solid', () => {
    // The declaration above is only solid if the token is. `#242430` dark and
    // `#ffffff` light — six hex digits, no alpha channel in either.
    expect(tokenSpecs.surface.value).toMatch(/^#[0-9a-fA-F]{6}$/);
    expect(lightTokenValues.surface).toMatch(/^#[0-9a-fA-F]{6}$/);
  });
});

// ── R12(b) — safe-area insets and the named phone break ───────────────

describe('the insets are safe-area aware (R12b, AC12 1e73f295de09)', () => {
  it('floors the right inset at the safe area', () => {
    const code = sheet(TOAST_CSS).code;
    expect(code).toMatch(/right:\s*max\(\s*var\(--sp-4\)\s*,\s*env\(safe-area-inset-right\)/);
  });

  it('floors the bottom inset at the safe area', () => {
    const code = sheet(TOAST_CSS).code;
    expect(code).toMatch(/bottom:\s*max\(\s*var\(--sp-4\)\s*,\s*env\(safe-area-inset-bottom\)/);
  });

  it('gives the phone class a bottom inset floored at the consumer’s chrome height', () => {
    // `var(--le-toast-bottom-chrome, 88px)` rather than a new token: only the
    // consumer knows how tall its own bottom chrome is, and three siblings
    // claim `tokens/specs.ts`.
    const phone = block(sheet(TOAST_CSS).code, '.le-toast-host--phone');
    expect(phone).toMatch(/var\(\s*--le-toast-bottom-chrome\s*,\s*88px\s*\)/);
    expect(phone, 'the phone bottom inset dropped the safe area').toMatch(/safe-area-inset-bottom/);
  });

  it('takes the stack full width in the phone class', () => {
    const phone = block(sheet(TOAST_CSS).code, '.le-toast-host--phone');
    expect(phone).toMatch(/left:|inline-size:|width:/);
  });

  it('adds no new entry to tokens/specs.ts for the bottom chrome', () => {
    // Out of scope entry 13, and three siblings claim that file.
    const names = Object.values(tokenSpecs).map((spec) => spec.css);
    expect(names.filter((name) => name.startsWith('--le-toast'))).toEqual([]);
  });
});

// ── R12(c) — no width query, no absolute font-size ────────────────────

describe('toast.css keys nothing on the viewport’s size (R12c, AC12 1e73f295de09)', () => {
  /** Same detector as `stylesheetContract.test.ts:101-102`, scoped to one file. */
  const VIEWPORT_SIZE_QUERY =
    /@media[^{]*\(\s*(?:min-|max-)?(?:width|height|device-width|device-height|aspect-ratio)\s*[:<>=]/i;

  it('contains no width or height media query', () => {
    expect(VIEWPORT_SIZE_QUERY.test(sheet(TOAST_CSS).code)).toBe(false);
  });

  it('contains no @container width query either', () => {
    // Not a way round it: `stylesheetContract.test.ts:188-220` pins the
    // container-width set to exactly [340, 720], and the host is
    // `position: fixed` with no sized container above it.
    expect(sheet(TOAST_CSS).code).not.toMatch(/@container[^{]*\(\s*(?:min|max)-width/i);
  });

  it('carries its own prefers-reduced-motion block', () => {
    // There is no `ts/src/index.css`, so a kit stylesheet carrying motion that
    // states no reduced-motion policy states none at all — `dialog.css:155-157`
    // says exactly this. A reader-preference query is not a width query.
    const code = sheet(TOAST_CSS).code;
    expect(code).toMatch(/@media[^{]*prefers-reduced-motion/i);
    expect(VIEWPORT_SIZE_QUERY.test('@media (prefers-reduced-motion: reduce) {')).toBe(false);
  });

  it('declares no absolute font-size literal', () => {
    // `stylesheetContract.test.ts:164-172` fails any sheet outside
    // SPLIT_AT_C531DEE with a non-zero count, so this must be zero rather than
    // merely no net new ones.
    expect(sheet(TOAST_CSS).code).not.toMatch(/font-size\s*:\s*\d/);
    expect(sheet(TOAST_CSS).code).toMatch(/font-size\s*:\s*var\(--fs-/);
  });

  it('opens with a header stating why tokens cannot express it', () => {
    // The same property `stylesheetContract.test.ts:111-130` asserts over the
    // whole tree, restated for this file so the failure names it.
    const text = sheet(TOAST_CSS).text;
    expect(/^\s*\/\*/.test(text), 'the sheet does not open with a block comment').toBe(true);
    const prose = (text.match(/^\s*\/\*([\s\S]*?)\*\//)?.[1] ?? '').replace(/^\s*\*/gm, ' ').trim();
    expect(prose.split(/\s+/).filter(Boolean).length).toBeGreaterThanOrEqual(10);
  });
});

describe('motion stays on opacity and transform (R12, D13)', () => {
  it('animates nothing on a layout property', () => {
    // `css_motion_check.cjs:41-42` fails a transition on height, min-height,
    // inset, bottom or gap — a gate failure, not a style opinion.
    const code = sheet(TOAST_CSS).code;
    const transitions = [...code.matchAll(/transition(?:-property)?\s*:\s*([^;}]+)/gi)].map(
      (match) => match[1],
    );
    const offenders = transitions.filter((value) =>
      /\b(?:height|min-height|block-size|min-block-size|inset|top|right|bottom|left|gap|width)\b/i.test(
        value,
      ),
    );
    expect(offenders).toEqual([]);
  });

  it('makes a leaving toast take no input', () => {
    // Dialog's ghost pattern (`Dialog.tsx:33-48`), for the same reason: a
    // second click must not land on something already going.
    //
    // Tightened by lor-what-new-133 AC6 (9572d6fdacd4) from "the sheet
    // contains any `pointer-events: none`" to the leaving selector's own
    // block. The loose form was already satisfied by the CONTAINER rule at
    // `.le-toast-host` — the stack passing the pointer through to the page
    // beneath — so it went green against a sheet with no ghost in it at all,
    // which is the whole of what it claimed to prove.
    const leaving = block(sheet(TOAST_CSS).code, '.le-toast-host__item--leaving');
    expect(leaving, 'the leaving ghost still catches the pointer').toMatch(
      /pointer-events\s*:\s*none/,
    );
  });

  it('runs the leave on --t-fast with --ease-out, one step faster than the entrance', () => {
    // lor-what-new-133 AC6. `css_motion_check.cjs:228-233` fails a literal
    // duration, and the sheet's own comment at `toast.css:60-66` already
    // promised this ratio before there was a leave transition to carry it.
    const leaving = block(sheet(TOAST_CSS).code, '.le-toast-host__item--leaving');
    expect(leaving, 'the leaving class runs no le-toast-out animation').toMatch(/le-toast-out/);
    expect(leaving, 'the exit duration is not var(--t-fast)').toMatch(/var\(\s*--t-fast\s*\)/);
    expect(leaving, 'the exit easing is not var(--ease-out)').toMatch(/var\(\s*--ease-out\s*\)/);
    expect(leaving, 'a duration literal stands beside the token').not.toMatch(/\b\d+m?s\b/);
    // The entrance is the slower of the two, and keeps the token it had.
    expect(block(sheet(TOAST_CSS).code, '.le-toast-host__item {')).toMatch(
      /le-toast-in\s+var\(\s*--t-med\s*\)/,
    );
  });

  it('declares the le-toast-out keyframe, moving opacity and transform only', () => {
    const code = sheet(TOAST_CSS).code;
    const at = code.indexOf('@keyframes le-toast-out');
    expect(at, 'there is no le-toast-out keyframe in the sheet').toBeGreaterThanOrEqual(0);
    const body = code.slice(at, code.indexOf('@', at + 1) === -1 ? undefined : code.indexOf('@', at + 1));
    const properties = [...body.matchAll(/([a-z-]+)\s*:/g)].map((match) => match[1]);
    expect(properties.length, 'the keyframe declares nothing').toBeGreaterThan(0);
    expect(
      properties.filter((name) => name !== 'opacity' && name !== 'transform'),
      'the leave animates something other than opacity and transform',
    ).toEqual([]);
    // A layout property here is a gate failure rather than a style opinion:
    // it animates off the compositor and drags a relayout through every frame.
    expect(body).not.toMatch(
      /\b(?:height|min-height|block-size|min-block-size|inset|top|right|bottom|left|gap|width|margin|padding)\s*:/i,
    );
    expect(body, 'the leave does not fade out').toMatch(/opacity\s*:\s*0\b/);
  });

  it('keeps the reduced-motion block covering the item, entrance and leave alike', () => {
    // AC7's last clause: the entrance keeps the suppression it already has, and
    // the suppression is wholesale rather than per-animation — "a reader who
    // asked for less motion did not mean less of the ones somebody
    // remembered". The JS path (no exit timer armed) is what actually satisfies
    // the criterion; this is the belt beside those braces, and it is asserted
    // here because jsdom loads no stylesheet.
    const code = sheet(TOAST_CSS).code;
    const at = code.search(/@media[^{]*prefers-reduced-motion[^{]*\{/i);
    expect(at, 'the sheet carries no reduced-motion block').toBeGreaterThanOrEqual(0);
    const body = code.slice(at);
    expect(body).toMatch(/\.le-toast-host__item/);
    expect(body, 'the reduced-motion block suppresses no animation').toMatch(
      /animation\s*:\s*none/,
    );
  });

  it('keeps the two regions out of the stack’s layout', () => {
    // AC8 (2403ee82fcf4). Two wrappers now sit between `.le-toast-host` and
    // `.le-toast-host__item`, where the items used to be direct flex children
    // sharing one `gap: var(--sp-2)`. The mechanism is the implementer's call;
    // what the sheet has to state is that the region contributes no box of its
    // own — `display: contents`, or a flex column that passes the parent's gap
    // through. jsdom runs no layout, so this is a text assertion and the
    // geometry is owed by `lor-what-new-64`'s real-browser check.
    // The BASE class's own rule, by its exact selector: `block()` matches on
    // `indexOf`, and `.le-toast-host__region` is a prefix of both modifier
    // selectors, so asking for it without the brace would read whichever rule
    // happens to be written first.
    const region = block(sheet(TOAST_CSS).code, '.le-toast-host__region {');
    expect(region).toMatch(/display\s*:\s*(?:contents|flex)/);
    if (/display\s*:\s*flex/.test(region)) {
      expect(region, 'a flex pass-through region does not re-state the stack’s gap').toMatch(
        /gap\s*:\s*var\(\s*--sp-2\s*\)/,
      );
      expect(region, 'a flex pass-through region is not a column').toMatch(
        /flex-direction\s*:\s*column/,
      );
    }
    expect(region, 'the region paints a surface of its own').not.toMatch(/background|border|padding/);
  });

  it('keys the phone stretch rule so it still reaches the items through a region', () => {
    // `.le-toast-host--phone { align-items: stretch }` reaches the items only
    // while they are its flex items. Under `display: contents` they still are;
    // under a flex pass-through they are the REGION's items, and the rule has
    // to be restated one level down or every toast on a phone shrinks to its
    // content width.
    const code = sheet(TOAST_CSS).code;
    const phone = block(code, '.le-toast-host--phone');
    expect(phone).toMatch(/align-items\s*:\s*stretch/);
    const region = block(code, '.le-toast-host__region {');
    if (/display\s*:\s*flex/.test(region)) {
      expect(
        code,
        'a flex pass-through region swallows the phone stretch rule; restate it on the region',
      ).toMatch(/\.le-toast-host--phone\s+\.le-toast-host__region[^{]*\{[^}]*align-items\s*:\s*stretch/);
    }
  });

  it('declares no spinner, pulse or stagger keyframes', () => {
    const names = [...sheet(TOAST_CSS).code.matchAll(/@keyframes\s+([\w-]+)/g)].map(
      (match) => match[1],
    );
    expect(names.filter((name) => /spin|pulse|stagger|bounce/i.test(name))).toEqual([]);
  });
});

// ── R11's stylesheet half — the slot's alignment ──────────────────────

describe('the action sits in the same end-aligned slot as the close control (R11, AC11 46989eff99ac)', () => {
  it('gives .le-toast__action and .le-toast__close the same margin-inline-start: auto', () => {
    // `.le-toast__close` already carries it (`feedback.css:102-103`); without
    // the same rule on the action, whichever is absent lets the other collapse
    // back against the message and the primary action jumps across the footer.
    const code = sheet(FEEDBACK_CSS).code;
    for (const selector of ['.le-toast__action', '.le-toast__close']) {
      expect(block(code, selector), `${selector} is not end-aligned`).toMatch(
        /margin-inline-start\s*:\s*auto/,
      );
    }
  });

  it('declares the title and detail classes the host renders', () => {
    const code = sheet(FEEDBACK_CSS).code;
    expect(code).toMatch(/\.le-toast__title\b/);
    expect(code).toMatch(/\.le-toast__detail\b/);
  });

  it('keeps the detail unclamped (D11)', () => {
    // Measured worst case 76 characters, mean 39.8, n=36 — about two lines.
    // Clamping trades hiding part of the only sentence explaining a failure
    // against a layout nicety the measurement says would almost never fire.
    const detail = block(sheet(FEEDBACK_CSS).code, '.le-toast__detail');
    expect(detail).not.toMatch(/line-clamp|text-overflow\s*:\s*ellipsis/);
  });
});

// ── R8(c) — one normalization boundary, enforced over the tree ────────

describe('no module outside toastErrorKinds.ts pattern-matches an error string (R8c, AC8 0feb47ee739b)', () => {
  /** A literal transport code, which is the thing only the table may name. */
  const TRANSPORT_CODE_LITERAL = /['"`](?:E[A-Z]{2,}|EAI_AGAIN|Failed to fetch|AbortError|TimeoutError)['"`]/;

  it('control: toastErrorKinds.ts itself matches the detector', () => {
    // Over a tree where nothing matches, the absence assertion below is green
    // for a detector nobody has seen fire.
    expect(TRANSPORT_CODE_LITERAL.test(sourceModule('ts/src/controls/toastErrorKinds.ts').code)).toBe(
      true,
    );
  });

  it('names a transport code in no other module under ts/src', () => {
    const offenders = moduleFiles()
      .filter((file) => file.rel !== 'ts/src/controls/toastErrorKinds.ts')
      .filter((file) => TRANSPORT_CODE_LITERAL.test(file.code))
      .map((file) => file.rel);
    expect(offenders).toEqual([]);
  });

  it('imports the tables only into classifyFailure.ts', () => {
    const importers = moduleFiles()
      .filter((file) => /\bHTTP_STATUS_KINDS|TRANSPORT_ERROR_CODES|RETRY_AFTER_HEADERS\b/.test(file.code))
      .map((file) => file.rel)
      .filter(
        (rel) => rel !== 'ts/src/controls/toastErrorKinds.ts' && rel !== 'ts/src/controls/index.ts',
      );
    expect(importers).toEqual(['ts/src/controls/classifyFailure.ts']);
  });

  it('records the CORS caveat beside RETRY_AFTER_HEADERS', () => {
    // `Retry-After` is not CORS-safelisted, so `headers.get('Retry-After')`
    // returns null cross-origin unless the server sends
    // `Access-Control-Expose-Headers`. Without the note the first person
    // debugging a missing hint looks in the wrong place.
    const text = sourceModule('ts/src/controls/toastErrorKinds.ts').text;
    const at = text.indexOf('RETRY_AFTER_HEADERS');
    expect(at).toBeGreaterThanOrEqual(0);
    expect(text.slice(Math.max(0, at - 1200), at)).toMatch(/CORS|Access-Control-Expose-Headers/i);
  });
});

// ── R7 — the withdrawn name must not come back ────────────────────────

describe('plan D-B’s retryAfterSeconds is withdrawn (R7, AC7 30b914b5175a)', () => {
  it('appears nowhere under ts/src', () => {
    // D5 replaces it with the union. The implementer reading plan v2 alone
    // would write this name, which is why its absence is a test and not a note.
    const offenders = moduleFiles()
      .filter((file) => /retryAfterSeconds/.test(file.code))
      .map((file) => file.rel);
    expect(offenders).toEqual([]);
  });
});

// ── R2 — the queue's arithmetic is exact, which means no clock ─────────

/**
 * Reading the current time, or inventing a number.
 *
 * `new Date(value)` with an argument is deliberately NOT here: parsing an
 * http-date the source sent is not reading a clock, and D5 requires that form
 * to survive. `new Date()` with none is.
 */
const CLOCK_OR_RANDOM = /Date\.now|new Date\(\s*\)|Math\.random|performance\.now/;

describe('the store reads no clock and no randomness (R2, AC2 9b33ca312877)', () => {
  it('calls neither Date.now nor Math.random in toastStore.ts', () => {
    const code = sourceModule('ts/src/controls/toastStore.ts').code;
    expect(code).not.toMatch(CLOCK_OR_RANDOM);
  });

  it('calls neither in classifyFailure.ts', () => {
    // D5's reason for carrying the http-date form unconverted: converting it
    // needs the current time, and the one module whose totality tests matter
    // most must not grow a clock.
    const code = sourceModule('ts/src/controls/classifyFailure.ts').code;
    expect(code).not.toMatch(CLOCK_OR_RANDOM);
  });
});

// ── R10 — the comment the criterion requires ──────────────────────────

describe('useHeightRatchet names both rejected alternatives (R10, AC10 a2af0c3aba93)', () => {
  const ratchet = (): string => sourceModule('ts/src/hooks/useHeightRatchet.ts').text;

  it('names reserving the tallest height, and why it was rejected', () => {
    expect(ratchet()).toMatch(/tallest/i);
    expect(ratchet()).toMatch(/dead space|padd/i);
  });

  it('names animating the height, and the gate that fails it', () => {
    expect(ratchet()).toMatch(/css_motion_check/);
    expect(ratchet()).toMatch(/layout property/i);
  });

  it('says what the ratchet is actually for, so nobody looks for a body-replacement test', () => {
    // D4: the dedupe key holds the text, so a changed detail is a new toast and
    // nothing changes text in place. The in-place height change is the action
    // slot swapping and the notice path.
    expect(ratchet()).toMatch(/action slot|Retrying/i);
  });

  it('reaches for no ResizeObserver', () => {
    expect(sourceModule('ts/src/hooks/useHeightRatchet.ts').code).not.toMatch(/ResizeObserver/);
  });
});

describe('the host says why the cap is an accessibility mechanism (D10)', () => {
  it('names frequent interruption rather than tidiness', () => {
    // The WAI-ARIA APG Alert Pattern names frequent alert interruption as a
    // usability problem in its own right, so the cap and the dedupe are an
    // accessibility mechanism. Plan A3 reads as inherited without this.
    const text = sourceModule('ts/src/controls/ToastHost.tsx').text;
    expect(text).toMatch(/interrupt/i);
  });

  it('takes its z-index from LAYERS.notification rather than a literal', () => {
    const code = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(code).toMatch(/LAYERS\.notification/);
    expect(code, 'the layer number is hard-coded beside the token').not.toMatch(/20_?000/);
    expect(LAYERS.notification).toBe(20_000);
  });

  it('reads the phone break from useScreenSize, not from a number of its own', () => {
    const code = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(code).toMatch(/useScreenSize/);
    expect(code, 'the host restated 768 rather than reading the breakpoint table').not.toMatch(
      /\b768\b/,
    );
    expect(SCREEN_SIZE_MAX_WIDTH.sm).toBe(768);
  });
});

// ── AC7's source half — the exit length and the preference ────────────

describe('the exit is derived, not restated (AC7 b01b722c45f1, D9)', () => {
  /** What `--t-fast` is worth in milliseconds, by the Dialog derivation. */
  const T_FAST_MS = Math.round(
    tokenSpecs.tFast.value.trim().endsWith('ms')
      ? Number.parseFloat(tokenSpecs.tFast.value)
      : Number.parseFloat(tokenSpecs.tFast.value) * 1000,
  );

  it('keeps --t-fast worth 120ms, which is what the exit is asked to be', () => {
    expect(tokenSpecs.tFast.value.trim()).toBe('.12s');
    expect(T_FAST_MS).toBe(120);
  });

  it('reads the exit length off tokenSpecs rather than writing the number twice', () => {
    // Vitest stubs `.css` imports and a browser resolves custom properties only
    // once a stylesheet is attached, so nothing at runtime can ask the sheet
    // how long its own exit is. Deriving it from the token is what keeps the
    // timer and the animation the same length (`Dialog.tsx:61-72`).
    const code = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(code, 'the host does not read tokenSpecs.tFast').toMatch(/tokenSpecs\.tFast/);
    expect(code, 'the exit length is hard-coded beside the token').not.toMatch(/\b120\b/);
  });

  it('asks matchMedia fresh and guards for its absence', () => {
    // jsdom ships no `window.matchMedia` at all, so an unguarded call throws on
    // every dismissal in this environment; and a reader who changes the setting
    // mid-session means it from then on, so the answer cannot be cached at
    // import. Both are `Dialog.tsx:76-88`'s shape, and `typeof` rather than
    // optional chaining because the property's absence is an environment fact
    // and not an untrusted input.
    const code = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(code).toMatch(/matchMedia/);
    expect(code, 'the host does not guard for a missing matchMedia').toMatch(
      /typeof\s+window\.matchMedia/,
    );
    expect(code, 'the reduced-motion query is not asked by name').toMatch(
      /\(prefers-reduced-motion:\s*reduce\)/,
    );
  });

  it('resolves no dwell of its own any more (AC4 d91575ec58ff)', () => {
    // The host used to call `durationFor` per render. After D6 the queue owns
    // the one resolution and the host reads `entry.durationMs`; an import left
    // behind is the second reader AC4 exists to remove.
    const code = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(code, 'the host still resolves the dwell itself').not.toMatch(/durationFor/);
    expect(code).toMatch(/durationMs/);
  });

  it('resolves the dwell in the queue, exactly where AC4 names', () => {
    const code = sourceModule('ts/src/controls/toastStore.ts').code;
    expect(code, 'the queue does not resolve the dwell').toMatch(/durationFor/);
    expect(code, 'ToastEntry gained no durationMs field').toMatch(/durationMs/);
  });

  it('keeps TONE_DURATION_MS as the one table, with warn unset (AC3 c5f2b73ab9f9)', () => {
    // The table is not exported, so the values themselves are asserted through
    // `durationFor` in `toastClassify.test.ts`. What is asserted here is that
    // there is still exactly ONE table and the host did not grow a second.
    const classify = sourceModule('ts/src/controls/classifyFailure.ts').code;
    expect(classify).toMatch(/TONE_DURATION_MS/);
    expect(classify, 'warn kept a duration literal').not.toMatch(/warn\s*:\s*7000/);
    const host = sourceModule('ts/src/controls/ToastHost.tsx').code;
    expect(host, 'the host carries a tone table of its own').not.toMatch(/TONE_DURATION_MS/);
  });
});

// ── Packaging — where this lands, and what it does not touch ──────────

describe('the work lands in the existing controls area (plan 2A.1)', () => {
  it('exports the new modules from controls/index.ts', () => {
    const code = sourceModule('ts/src/controls/index.ts').code;
    for (const name of ['toastStore', 'toastErrorKinds', 'toastDiagnostics', 'classifyFailure', 'ToastHost']) {
      expect(code, `controls/index.ts does not export ./${name}`).toMatch(
        new RegExp(`['"]\\./${name}['"]`),
      );
    }
  });

  it('exports the new hook from hooks/index.ts', () => {
    expect(sourceModule('ts/src/hooks/index.ts').code).toMatch(/['"]\.\/useHeightRatchet['"]/);
  });

  it('creates no new directory under src/, so surface.ts needs no new entry', () => {
    // `ts/src/index.ts` is deliberately not a barrel and
    // `tests/surfaceContract.test.ts:54-113` fails an unclassified src/
    // directory. Four siblings claim index.ts, surface.ts, package.json and
    // README.md, so the code follows Dialog's precedent inside controls/.
    const newArea = moduleFiles().filter((file) => file.rel.startsWith('ts/src/toast/'));
    expect(newArea.map((file) => file.rel)).toEqual([]);
  });

  it('leaves Toast with a consumer, so the census gate has something to point at', () => {
    // `ts_primitive_census_check.cjs:304-320` fails a Capitalized `.tsx` export
    // with no non-barrel, non-test consumer under `ts/src`, and its allowlist
    // may only shrink (`:333-340`). `InstancesPanel` adopting the toast path is
    // the answer, and `Toast` leaves the allowlist in the same commit.
    const allowlist = JSON.parse(
      readFileSync(join(REPO_ROOT, 'gates/lore_eden_gates/primitive_census_allowlist.json'), 'utf8'),
    ) as { primitives: string[] };
    expect(allowlist.primitives, 'Toast still has no consumer').not.toContain('Toast');
    expect(allowlist.primitives, 'the allowlist may only shrink').not.toContain('ToastHost');
  });

  it('mounts the host and classifies from InstancesPanel', () => {
    const code = sourceModule('ts/src/instances/InstancesPanel.tsx').code;
    expect(code).toMatch(/ToastHost/);
    expect(code).toMatch(/classifyFailure|pushToast/);
  });

  it('keeps InstancesPanelProps.onError, called beside the toast rather than instead of it', () => {
    // A published prop; its removal is its own decision (out of scope 11).
    expect(sourceModule('ts/src/instances/InstancesPanel.tsx').code).toMatch(/onError/);
  });

  it('leaves the load error inline (D12)', () => {
    // A listing that will not load is a standing condition, not an event, and
    // a dismissible toast for it would let the operator dismiss the only
    // explanation for an empty pane.
    expect(sourceModule('ts/src/instances/InstancesPanel.tsx').code).toMatch(/le-instances__error/);
  });
});
