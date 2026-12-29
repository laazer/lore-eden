/**
 * The Dialog shell as source and stylesheet — R3, R4, R6, R7, R9, R10.
 *
 * Half of this ticket's requirements are statements no render can answer.
 * jsdom has no CSS engine and vitest stubs `.css` imports, so the scrim, the
 * elevation, the 88vh cap and both transitions exist at runtime only as text
 * in a file — and the prop list that makes "unconditional" mean anything is a
 * property of the *type*, not of any one render. Those are asserted here.
 * `dialog.test.tsx` carries everything a DOM can see.
 *
 * ## What a text assertion buys, and what it does not
 *
 * It buys that a declaration does not silently disappear. It does not buy that
 * a 200-row body scrolls, that the blur renders, or that the light scrim reads
 * as a scrim: that needs `lor-what-new-64`, which does not exist, and is the
 * reason R11 and R12 are a person's look rather than a test. A later stage
 * must not report an assertion from this file as proof of an appearance.
 *
 * ## Why the prop list is parsed from source rather than probed
 *
 * R4's guarantee is that the boolean *does not exist* — not that it defaults to
 * true. A render cannot see an absent prop, and a type-level assertion fails
 * only under `npm run typecheck`, which is a second command. So both: the
 * interface is parsed out of `Dialog.tsx` and compared member for member here,
 * and the type-level checks below fail the typecheck as well. Adding
 * `trapFocus?: boolean` later is then a red test rather than a review question.
 */

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { EXIT_MS } from '../src/controls/Dialog';
import type { ConfirmDialogProps } from '../src/controls/ConfirmDialog';
import type { DialogProps } from '../src/controls/Dialog';
import { cssProperties, lightCssProperties, lightTokenValues, tokenSpecs } from '../src/tokens';
import { tokenStyleSheet } from '../src/theme/ThemeProvider';
import { REPO_ROOT, componentFiles, moduleFiles, stylesheets } from './primitiveSourceFixture';

const CONTROLS_DIR = join(REPO_ROOT, 'ts', 'src', 'controls');

function sourceFile(rel: string) {
  const found = [...componentFiles(), ...moduleFiles()].find((file) => file.rel === rel);
  expect(found, `${rel} does not exist`).toBeTruthy();
  return found!;
}

function sheet(rel: string) {
  const found = stylesheets().find((file) => file.rel === rel);
  expect(found, `${rel} does not exist`).toBeTruthy();
  return found!;
}

/**
 * The members of one exported interface, parsed from comment-stripped source.
 *
 * Deliberately a parse of the declaration rather than a probe of a value: an
 * optional prop that nothing passes is invisible to `Object.keys` on any
 * rendered props object, and the whole of R4 is about what the type permits.
 * Nested object types would defeat the brace counting below; neither interface
 * here has one, and a member that introduced one would fail this parse loudly
 * rather than being silently dropped.
 */
function interfaceMembers(code: string, name: string): Map<string, { optional: boolean }> {
  const start = code.search(new RegExp(`export\\s+interface\\s+${name}\\s*\\{`));
  expect(start, `no \`export interface ${name}\` in the file`).toBeGreaterThanOrEqual(0);
  const openedAt = code.indexOf('{', start);
  let depth = 0;
  let closedAt = -1;
  for (let index = openedAt; index < code.length; index += 1) {
    if (code[index] === '{') depth += 1;
    if (code[index] === '}') {
      depth -= 1;
      if (depth === 0) {
        closedAt = index;
        break;
      }
    }
  }
  expect(closedAt, `\`${name}\` is not closed`).toBeGreaterThan(openedAt);
  const body = code.slice(openedAt + 1, closedAt);
  const members = new Map<string, { optional: boolean }>();
  for (const match of body.matchAll(/(?:^|[;\n])\s*([A-Za-z_$][\w$'"-]*)\s*(\??)\s*:/g)) {
    members.set(match[1], { optional: match[2] === '?' });
  }
  return members;
}

// ── R3 — ConfirmDialog rebuilt, with no API change ────────────────────

describe('ConfirmDialog is reimplemented on Dialog with no API change (R3)', () => {
  /**
   * The ten members `dialog.tsx:27-43` declared at fd026c2, plus the two
   * lor-extract-lore-56 adds.
   *
   * R3's "no API change" was a claim about the rebuild, and it held. AC3 of
   * lor-extract-lore-56 makes `consequence` a REQUIRED prop of `Button`, and
   * ConfirmDialog renders two of them — so the sentence has to arrive from
   * somewhere. `confirmConsequence` is required because it is the one sentence
   * only the caller knows: a default would put the same words under every
   * destructive action in the product. `cancelConsequence` is optional because
   * for this dialog cancelling genuinely is the same answer every time.
   *
   * This test is updated rather than worked around: the alternative was for
   * ConfirmDialog to fabricate a sentence on the caller's behalf, which is the
   * outcome AC3 exists to prevent.
   */
  const CONFIRM_MEMBERS: Record<string, boolean> = {
    open: false,
    title: false,
    description: true,
    confirmLabel: false,
    confirmConsequence: false,
    cancelLabel: true,
    cancelConsequence: true,
    reasonLabel: true,
    danger: true,
    busy: true,
    onCancel: false,
    onConfirm: false,
  };

  it('declares ConfirmDialogProps member for member, with the same optionality (3a)', () => {
    const members = interfaceMembers(
      sourceFile('ts/src/controls/ConfirmDialog.tsx').code,
      'ConfirmDialogProps',
    );
    expect([...members.keys()].sort()).toEqual(Object.keys(CONFIRM_MEMBERS).sort());
    for (const [name, optional] of Object.entries(CONFIRM_MEMBERS)) {
      expect(members.get(name)?.optional, `${name} changed optionality`).toBe(optional);
    }
  });

  it('keeps ConfirmDialogProps assignable from exactly those members (3a, type level)', () => {
    // The typecheck half. `satisfies` would accept a subset; a full literal
    // with every member present is what catches a member that was removed, and
    // excess-property checking is what catches one that was added.
    const props: ConfirmDialogProps = {
      open: true,
      title: 'Discredit this learning?',
      description: 'It leaves every future briefing.',
      confirmLabel: 'Discredit',
      confirmConsequence: 'It leaves every future briefing; the record stays readable.',
      cancelLabel: 'Cancel',
      cancelConsequence: 'Closes this dialog; nothing is changed.',
      reasonLabel: 'Reason',
      danger: true,
      busy: false,
      onCancel: () => undefined,
      onConfirm: (reason: string) => void reason,
    };
    expect(Object.keys(props).sort()).toEqual(Object.keys(CONFIRM_MEMBERS).sort());
  });

  it('builds ConfirmDialog on Dialog rather than on the hooks directly (3a)', () => {
    const confirm = sourceFile('ts/src/controls/ConfirmDialog.tsx').code;
    expect(confirm, 'ConfirmDialog does not render <Dialog>').toMatch(/<Dialog\b/);
    expect(
      confirm,
      'ConfirmDialog still reaches the hooks itself; the shell owns them now',
    ).not.toMatch(/useDialogFocusTrap\s*(?:<[^>]*>)?\s*\(/);
    expect(confirm).not.toMatch(/useDialogDismiss\s*(?:<[^>]*>)?\s*\(/);
  });

  it('passes a no-op rather than undefined while busy (3d, the mechanism)', () => {
    // `useDialogDismiss.ts:54` is `Boolean(onDismiss)`, so `undefined`
    // registers nothing and the press falls through to the dialog beneath.
    // `dialog.test.tsx` asserts the behaviour; this asserts the spelling that
    // produces it, because the behaviour has exactly one correct cause.
    const confirm = sourceFile('ts/src/controls/ConfirmDialog.tsx').code;
    expect(confirm).toMatch(/dismissOnBackdropClick=\{(?:false|!?\w)/);
    expect(
      confirm,
      'ConfirmDialog still hands `undefined` to a dismissal prop, which registers nothing',
    ).not.toMatch(/onDismiss=\{[^}]*\bundefined\b/);
  });

  it('leaves InstanceRow importing the symbol from the barrel (3c)', () => {
    const row = sourceFile('ts/src/instances/InstanceRow.tsx').code;
    expect(row).toMatch(/import\s*\{[^}]*\bConfirmDialog\b[^}]*\}\s*from\s*['"]\.\.\/controls['"]/);
    const barrel = sourceFile('ts/src/controls/index.ts').code;
    expect(barrel).toMatch(/\.\/ConfirmDialog/);
    expect(barrel).toMatch(/\.\/Dialog/);
  });

  it('gives Dialog a consumer outside its own file and outside the barrel (3e)', () => {
    // `ts_primitive_census_check.cjs:300-310` finds a consumer only outside the
    // defining file, outside barrels and outside the tests. A `Dialog` defined
    // beside its only consumer has zero importers, and the allowlist may only
    // shrink — which is why the file layout is forced rather than chosen.
    const consumers = moduleFiles().filter(
      (file) =>
        file.rel !== 'ts/src/controls/Dialog.tsx' &&
        !/\/index\.tsx?$/.test(file.rel) &&
        /\bDialog\b/.test(file.code),
    );
    expect(consumers.map((file) => file.rel)).toContain('ts/src/controls/ConfirmDialog.tsx');

    const record = JSON.parse(
      readFileSync(
        join(REPO_ROOT, 'gates/lore_eden_gates/primitive_census_allowlist.json'),
        'utf8',
      ),
    ) as { primitives?: string[] };
    expect(record.primitives ?? [], 'the allowlist may only shrink').not.toContain('Dialog');
  });

  it('renames dialog.tsx rather than adding Dialog.tsx beside it (3f)', () => {
    // Read from the directory listing, not with `existsSync`: on a
    // case-insensitive checkout — the macOS default — `existsSync('dialog.tsx')`
    // is true for `Dialog.tsx`, so the one trap this guards is the one it
    // would not see.
    const entries = readdirSync(CONTROLS_DIR);
    expect(entries).toContain('Dialog.tsx');
    expect(entries).toContain('ConfirmDialog.tsx');
    expect(entries, 'dialog.tsx and Dialog.tsx are one path on macOS').not.toContain('dialog.tsx');
  });
});

// ── R4 — the unconditional five, made unconditional by the type ───────

describe('the unconditional five are unconditional because no prop expresses their absence (R4)', () => {
  /** The nine rows of R4's table, and nothing else. */
  const DIALOG_MEMBERS: Record<string, boolean> = {
    open: false,
    title: false,
    onDismiss: false,
    subtitle: true,
    children: true,
    footer: true,
    closeLabel: true,
    wide: true,
    dismissOnBackdropClick: true,
  };

  /** The props whose existence would make one of the five conditional. */
  const FORBIDDEN = [
    'trapFocus',
    'dismissOnEscape',
    'restoreFocus',
    'role',
    'aria-label',
    'ariaLabel',
    'labelledBy',
    'modal',
  ];

  it('declares exactly the nine members, and an unexpected one fails (4a)', () => {
    const members = interfaceMembers(sourceFile('ts/src/controls/Dialog.tsx').code, 'DialogProps');
    expect([...members.keys()].sort()).toEqual(Object.keys(DIALOG_MEMBERS).sort());
  });

  it('requires open, title and onDismiss, and makes the other six optional (4b)', () => {
    const members = interfaceMembers(sourceFile('ts/src/controls/Dialog.tsx').code, 'DialogProps');
    for (const [name, optional] of Object.entries(DIALOG_MEMBERS)) {
      expect(members.get(name)?.optional, `${name} has the wrong optionality`).toBe(optional);
    }
    expect(members.get('onDismiss')?.optional, 'onDismiss is optional').toBe(false);
  });

  it('declares none of the props that would turn one of the five off (4a)', () => {
    const members = interfaceMembers(sourceFile('ts/src/controls/Dialog.tsx').code, 'DialogProps');
    const present = FORBIDDEN.filter((name) => members.has(name));
    expect(present, 'DialogProps declares a prop that expresses the absence of a guarantee')
      .toEqual([]);
  });

  it('requires onDismiss at the type level too (4b, typecheck)', () => {
    const props: DialogProps = { open: true, title: 'Withdraw', onDismiss: () => undefined };
    expect(Object.keys(props).sort()).toEqual(['onDismiss', 'open', 'title']);
  });

  it('renders role, aria-modal and both hook calls on every path (4d)', () => {
    // `overlayHookReach.test.ts` grades any `.tsx` carrying `aria-modal=`, so
    // `Dialog.tsx` cannot avoid being graded. These assertions are the ones
    // that say the file is *in* that corpus rather than merely clean of it.
    const code = sourceFile('ts/src/controls/Dialog.tsx').code;
    expect(code).toMatch(/aria-modal=/);
    expect(code, 'the shell imports the trap without calling it').toMatch(
      /useDialogFocusTrap\s*(?:<[^>]*>)?\s*\(/,
    );
    expect(code).toMatch(/useDialogDismiss\s*(?:<[^>]*>)?\s*\(/);
    expect(code, 'the restore must stay inside useDialogFocusTrap').not.toMatch(
      /\bactiveElement\b/,
    );
    expect(code, 'a page-level dismissal listener belongs in a hook').not.toMatch(
      /\b(?:document|window)\s*\.\s*addEventListener/,
    );
  });
});

// ── R6 — the shell owns the chrome, and its doc comment says so ───────

describe('the shell renders the chrome and names it in writing (R6)', () => {
  const DIALOG_CSS = 'ts/src/controls/dialog.css';

  it('declares the scrim, the elevation, the entrance and the exit (6a)', () => {
    const code = sheet(DIALOG_CSS).code;
    expect(code, 'no scrim tint').toMatch(/background:\s*var\(\s*--scrim-tint\s*\)/);
    expect(code, 'no blur').toMatch(/backdrop-filter:\s*var\(\s*--scrim-backdrop\s*\)/);
    expect(code, 'no elevation').toMatch(/box-shadow:\s*var\(\s*--sh-float\s*\)/);
    expect(code, 'no entrance duration').toMatch(/var\(\s*--t-slow\s*\)/);
    expect(code, 'no exit duration').toMatch(/var\(\s*--t-med\s*\)/);
  });

  it('names in the doc comment the same three things the stylesheet declares (6b)', () => {
    // The only guard against a doc comment that lies. The enumeration *is* the
    // mechanism AC7 asks for — a consumer author reading what is already
    // theirs before writing the file — and a comment naming a duration the
    // sheet does not use teaches the wrong number.
    const file = sourceFile('ts/src/controls/Dialog.tsx');
    const header = file.text.match(/^\s*\/\*\*([\s\S]*?)\*\//);
    expect(header, 'Dialog.tsx opens with no doc comment').toBeTruthy();
    const comment = header![1];
    expect(comment, 'the enumeration does not name the backdrop').toMatch(/backdrop/i);
    expect(comment, 'the enumeration does not name the elevation').toMatch(/elevation/i);
    expect(comment, 'the enumeration does not name the pop-in').toMatch(/pop-in/i);
    expect(comment).toMatch(/var\(--t-slow\)|var\(\s*--t-slow\s*\)/);
    expect(comment).toMatch(/var\(--t-med\)|var\(\s*--t-med\s*\)/);
    expect(comment).toMatch(/scale\(\s*\.?0?\.?97\s*\)/);

    // And the two cannot drift: everything the comment names as a value is a
    // value the sheet declares.
    const css = sheet(DIALOG_CSS).code;
    for (const token of ['--t-slow', '--t-med']) {
      expect(css, `the comment names ${token} and the stylesheet does not use it`).toContain(token);
    }
    expect(css).toMatch(/scale\(\s*\.?0?\.?97\s*\)/);
  });

  it('keeps 220ms out of both the comment and the sheet (6b, 6e)', () => {
    // AC7's quoted "220ms pop-in" is the FORM of the enumeration, not the
    // number: `css_motion_check.cjs:228-233` fails any literal duration at or
    // under 400ms once `--t-fast` exists, and `specs.ts:508-512` puts a modal
    // entering at --t-slow and leaving at --t-med. Writing 220ms would make
    // the comment contradict the sheet beside it, which is the defect AC7
    // exists to prevent, one level up.
    expect(sourceFile('ts/src/controls/Dialog.tsx').text).not.toMatch(/\b220\s*ms\b/);
    expect(sheet(DIALOG_CSS).code).not.toMatch(/\b220ms\b/);
  });

  it('carries its own prefers-reduced-motion block (6d)', () => {
    // Mandatory, not polite: there is no `ts/src/index.css`, so
    // `css_motion_check.cjs:156-163` finds no global policy and rule 3 fails
    // the commit that adds motion without one.
    expect(existsSync(join(REPO_ROOT, 'ts', 'src', 'index.css'))).toBe(false);
    expect(sheet(DIALOG_CSS).code).toMatch(/@media[^{]*prefers-reduced-motion/i);
  });

  it('hardcodes no duration anywhere in the sheet (6e)', () => {
    const literals = [
      ...sheet(DIALOG_CSS).code.matchAll(
        /(?:transition|animation)(?:-duration|-delay)?\s*:[^;}]*?(\d*\.?\d+m?s)\b/g,
      ),
    ].map((match) => match[1]);
    expect(literals, 'every duration in dialog.css must be a var(--t-*)').toEqual([]);
  });

  it('documents the Dialog section and the consumer-header convention in the README (6c)', () => {
    const readme = readFileSync(join(REPO_ROOT, 'ts', 'README.md'), 'utf8');
    const section = readme.match(/^#{2,3} Dialog\b[\s\S]*?(?=^#{2,3} |\Z)/m);
    expect(section, 'ts/README.md carries no Dialog section').toBeTruthy();
    const body = section![0];
    expect(body, 'the README does not repeat the enumeration').toMatch(/--t-slow/);
    expect(body).toMatch(/--t-med/);
    expect(body).toMatch(/--scrim-tint/);
    expect(body, 'the README does not state the one-line consumer-header convention').toMatch(
      /header/i,
    );
  });
});

// ── R7 — the scrim's material is two exported custom properties ───────

describe('the scrim is two exported custom properties (R7)', () => {
  const DIALOG_CSS = 'ts/src/controls/dialog.css';

  it('adds scrimTint and scrimBackdrop, and the table counts them (7a)', () => {
    // 60 when R7 landed; 81 once lor-extract-lore-56's AC4 added its
    // twenty-one. The count itself is `tokens.test.ts`'s claim, and keeping a
    // second copy of it here is what made this assertion fail for a reason that
    // has nothing to do with the scrim — so the count moves with it and the two
    // named members below are what this test is actually about.
    expect(Object.keys(tokenSpecs).length).toBe(81);
    expect(tokenSpecs.scrimTint.css).toBe('--scrim-tint');
    expect(tokenSpecs.scrimBackdrop.css).toBe('--scrim-backdrop');
  });

  it('gives each a job and a notFor that do not restate each other (7a)', () => {
    // `tokenOrigins.test.ts:197-240` grades presence and distinctness for the
    // whole table; these two are named so a new entry cannot land with the
    // prose pasted across from its neighbour.
    for (const key of ['scrimTint', 'scrimBackdrop'] as const) {
      const spec = tokenSpecs[key];
      expect(spec.origin).toBe('owned');
      expect(spec.job.trim().split(/\s+/).length, `${key}.job is not a sentence`)
        .toBeGreaterThanOrEqual(3);
      expect(spec.notFor.trim().split(/\s+/).length, `${key}.notFor is not a sentence`)
        .toBeGreaterThanOrEqual(3);
      expect(spec.job.trim()).not.toBe(spec.notFor.trim());
    }
    expect(tokenSpecs.scrimTint.job.trim()).not.toBe(tokenSpecs.scrimBackdrop.job.trim());
    expect(tokenSpecs.scrimTint.notFor.trim()).not.toBe(tokenSpecs.scrimBackdrop.notFor.trim());
  });

  it('overrides the tint in light and deliberately inherits the blur (7b)', () => {
    expect(lightTokenValues.scrimTint).toBeTruthy();
    expect(lightTokenValues.scrimTint).not.toBe(tokenSpecs.scrimTint.value);
    expect(
      lightTokenValues.scrimBackdrop,
      '--scrim-backdrop carries no colour, so a light value would be a theme decision nobody made',
    ).toBeUndefined();
    expect(
      tokenSpecs.scrimBackdrop.notFor,
      'the deliberate inheritance is not recorded in the token’s own notFor',
    ).toMatch(/light|mode|both/i);
  });

  it('publishes both at :root and the tint at the light block (7c)', () => {
    // Read from the injected text, not `getComputedStyle`: jsdom has no CSS
    // engine, so a computed read is vacuous and green for a missing property.
    expect(cssProperties['--scrim-tint']).toBe(tokenSpecs.scrimTint.value);
    expect(cssProperties['--scrim-backdrop']).toBe(tokenSpecs.scrimBackdrop.value);
    expect(lightCssProperties['--scrim-tint']).toBe(lightTokenValues.scrimTint);

    // Sliced on the selectors as they are written rather than on the bare
    // words: `tokenStyleSheet()` opens with a note about `color-scheme` whose
    // own prose names `data-theme`, so a slice ending at the first mention of
    // it ends before the sheet begins and is empty for every token there is.
    const injected = tokenStyleSheet();
    const darkAt = injected.indexOf(':root {');
    const lightAt = injected.indexOf(':root[');
    expect(darkAt, 'the injected sheet declares no :root block').toBeGreaterThanOrEqual(0);
    expect(lightAt, 'the injected sheet declares no light block').toBeGreaterThan(darkAt);
    const dark = injected.slice(darkAt, lightAt);
    expect(dark).toContain('--scrim-tint');
    expect(dark).toContain('--scrim-backdrop');
    expect(injected.slice(lightAt)).toContain('--scrim-tint');
  });

  it('declares the sheet as var() with no colour literal and no absolute font-size (7d)', () => {
    const code = sheet(DIALOG_CSS).code;
    expect(code).toMatch(/background:\s*var\(\s*--scrim-tint\s*\)/);
    expect(code).toMatch(/backdrop-filter:\s*var\(\s*--scrim-backdrop\s*\)/);
    expect([...code.matchAll(/\brgba?\(/g)].length, 'dialog.css mints a colour').toBe(0);
    expect([...code.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].length, 'dialog.css mints a hex').toBe(0);
    expect(
      [...code.matchAll(/font-size:\s*[+]?(?:\d+(?:\.\d+)?|\.\d+)(?:px|pt|pc|in|cm|mm|Q)\b/gi)]
        .length,
      'stylesheetContract.test.ts:163-171 fails any count above zero',
    ).toBe(0);
  });

  it('resolves every var() in the sheet to a token or a documented --lg- local (7e)', () => {
    const owned = new Set(Object.keys(cssProperties));
    const unresolved = [...sheet(DIALOG_CSS).code.matchAll(/var\(\s*(--[\w-]+)\s*(,)?/g)]
      .filter((match) => !match[2])
      .map((match) => match[1])
      .filter((name) => !owned.has(name) && !name.startsWith('--lg-'));
    expect([...new Set(unresolved)]).toEqual([]);
  });

  it('removes rgba(0, 0, 0, 0.45) from ts/src entirely (7f)', () => {
    const offenders = stylesheets()
      .flatMap((file) =>
        file.code
          .split('\n')
          .map((text, index) => ({ rel: file.rel, line: index + 1, text }))
          .filter((row) => /rgba\(\s*0\s*,\s*0\s*,\s*0\s*,\s*\.?0?\.?45\s*\)/.test(row.text)),
      )
      .map((row) => `${row.rel}:${row.line}: ${row.text.trim()}`);
    expect(offenders).toEqual([]);
  });

  it('records the color-mix exception in the README rather than a fresh rgba (7g)', () => {
    const readme = readFileSync(join(REPO_ROOT, 'ts', 'README.md'), 'utf8');
    expect(readme, 'the README does not say what a heavier sheet writes instead').toMatch(
      /color-mix\([^)]*var\(\s*--scrim-tint/,
    );
  });
});

// ── R9 — the exit's constant cannot drift from its token ──────────────

describe('the exit constant is pinned to the token (R9)', () => {
  it('equals tokenSpecs.tMed in milliseconds (9e)', () => {
    // A TypeScript constant, not a computed-style read: vitest stubs `.css`
    // imports, so no stylesheet exists in jsdom and nothing at runtime can
    // read `--t-med`. This is what keeps the two from drifting anyway.
    const raw = tokenSpecs.tMed.value.trim();
    const ms = raw.endsWith('ms') ? Number.parseFloat(raw) : Number.parseFloat(raw) * 1000;
    expect(Number.isFinite(ms), `--t-med is unparseable: ${raw}`).toBe(true);
    expect(EXIT_MS).toBe(ms);
    expect(EXIT_MS).toBe(200);
  });

  it('turns the ghost off for the pointer in the stylesheet (9b)', () => {
    // The ghost identifies itself by `inert` — it is one of the two attributes
    // R9 requires on it — so the selector needs no attribute invented for it.
    const rules = sheet('ts/src/controls/dialog.css')
      .code.split('}')
      .filter((block) => /pointer-events:\s*none/.test(block));
    expect(rules.length, 'dialog.css sets pointer-events: none nowhere').toBeGreaterThan(0);
    expect(
      rules.some((block) => /\[inert\]|aria-hidden/.test(block.split('{')[0] ?? '')),
      'pointer-events: none is not keyed on the ghost; a live dialog takes no clicks either way',
    ).toBe(true);
  });
});

// ── R10 — the panel is reachable at any content height ────────────────

describe('the panel is capped and its body scrolls (R10)', () => {
  const DIALOG_CSS = 'ts/src/controls/dialog.css';

  it('caps the panel at 88vh and lays it out as a flex column (10c)', () => {
    const code = sheet(DIALOG_CSS).code;
    expect(code, 'no 88vh cap: a taller body overflows off both edges of a fixed element')
      .toMatch(/max-height:\s*88vh/);
    expect(code).toMatch(/display:\s*flex/);
    expect(code).toMatch(/flex-direction:\s*column/);
  });

  it('gives the body overflow: auto and min-height: 0 in one rule (10c)', () => {
    // `min-height: 0` without `overflow: auto` scrolls nothing, and
    // `overflow: auto` without it never shrinks inside a flex column. They are
    // one fix and a sheet carrying only one of them does not work.
    const blocks = sheet(DIALOG_CSS).code.split('}');
    const scrolling = blocks.filter(
      (block) => /overflow:\s*auto/.test(block) && /min-height:\s*0/.test(block),
    );
    expect(scrolling.length, 'no rule carries both overflow: auto and min-height: 0')
      .toBeGreaterThan(0);
  });

  it('switches the max width through one data-wide override (10d)', () => {
    const code = sheet(DIALOG_CSS).code;
    expect(code, 'the default panel is not min(480px, …)').toMatch(
      /min\(\s*480px\s*,\s*calc\(\s*100vw\s*-\s*2\s*\*\s*var\(\s*--sp-4\s*\)\s*\)\s*\)/,
    );
    expect(code, 'wide is not min(720px, …) — 720 is where 16 of loregarden’s 27 panels sit')
      .toMatch(/min\(\s*720px\s*,\s*calc\(\s*100vw\s*-\s*2\s*\*\s*var\(\s*--sp-4\s*\)\s*\)\s*\)/);
    expect(code, 'the wide width is not keyed on data-wide').toMatch(/\[data-wide\]/);
    expect(code, 'plan v3’s 760px matches nothing that ships').not.toMatch(/\b760px\b/);
  });

  it('animates scale and opacity, never a translate on the centred panel (10e)', () => {
    // A translate on a panel centred by `transform: translate(-50%, -50%)`
    // fights the centring, which is why loregarden has to reach for the
    // individual `translate` property to work around its own `transform`.
    const code = sheet(DIALOG_CSS).code;
    expect(code).toMatch(/scale\(\s*\.?0?\.?97\s*\)/);
    expect(code).toMatch(/opacity/);
    const animated = code
      .split('}')
      .filter((block) => /transition:|@keyframes|animation:/.test(block));
    const translating = animated.filter((block) => /\btranslate\s*:/.test(block));
    expect(
      translating,
      'the entrance declares a `translate`, which fights translate(-50%, -50%)',
    ).toEqual([]);
  });
});
