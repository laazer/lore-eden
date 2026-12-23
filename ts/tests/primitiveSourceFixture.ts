/**
 * Shared readers for the primitive-layer contract tests (lor-what-new-110).
 *
 * Six of this ticket's criteria are statements about the *source tree* rather
 * than about a rendered result: which stylesheets carry a header, which
 * `var(--…)` references resolve, which `.tsx` reaches a shared hook. Each of
 * those is a scan, and a scan written per test file is the tree read six times.
 * So the tree is read once here, memoised per vitest module, and every test
 * below asks this file.
 *
 * ## Comments are stripped before anything is counted
 *
 * This is not hygiene, it is a measured trap. `ts/src/tokens/specs.ts:13`
 * contains the sentence "`cssVar('sp4')` produced `var(--sp4)`, which is not a
 * variable anything defines" — prose about a bug that was fixed. A naive scan
 * for `var(--…)` finds `--sp4`, which no token declares, and AC8's test fails
 * on a docstring. {@link varReferences} therefore reads comment-stripped text,
 * and {@link uncommentedVarReferenceNames} is the control that proves the
 * stripper did not simply blank the file.
 *
 * ## Every scan publishes its own size
 *
 * An absence assertion over an empty scan is green for nothing, and a suite of
 * them is green all at once. Each reader here is paired with a control
 * assertion in the test file that uses it; the counts those controls check are
 * floors measured at c531dee51fd1, never equalities, so a sibling adding a
 * stylesheet does not turn a control red.
 */

import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { memo } from './surfaceFixture';

export const TS_ROOT = resolve(__dirname, '..');
export const REPO_ROOT = resolve(TS_ROOT, '..');
export const SRC = join(TS_ROOT, 'src');
export const HOOKS_DIR = join(SRC, 'hooks');

function filesUnder(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    return statSync(full).isDirectory() ? filesUnder(full) : [full];
  });
}

/** A path as this repository writes it — `ts/src/panes/paneChrome.css`. */
export function repoPath(absolute: string): string {
  return relative(REPO_ROOT, absolute).split(sep).join('/');
}

export interface SourceFile {
  /** Absolute path, for reading. */
  path: string;
  /** Repo-relative, POSIX-separated — what a failure message should print. */
  rel: string;
  /** The file exactly as written, comments included. */
  text: string;
  /**
   * The same text with every `/* … *\/` and `//` comment replaced by spaces,
   * newlines preserved so line numbers still line up. What every count reads.
   */
  code: string;
}

/**
 * How a file spells a comment. CSS and TypeScript do not agree, and treating
 * them as if they did is a silent false pass in both directions.
 *
 * - **CSS has no line comment.** `//` is not a comment in any CSS grammar, so
 *   blanking from it to end of line deletes real declarations. The payload in
 *   `background: url(https://example.com/x.svg); color: var(--text);` is
 *   everything after `//`, and a scan that never sees `var(--text)` reports a
 *   reference that resolves as a file that declares nothing — AC8 green for a
 *   stylesheet nobody read.
 * - **TypeScript has strings.** `const sep = '//';` is not a comment and
 *   `const glob = '/*.css';` is not a comment opener, but a regex stripper
 *   blanks from the first to end of line and from the second to the next `*\/`
 *   — which may be three hundred lines down, taking every `var(--…)`,
 *   `font-size` and `role="dialog"` between them with it.
 *
 * Neither mis-strip is live at c531dee51fd1 and both are one commit away: eight
 * stylesheets already write `font: inherit` and every `.tsx` is free to hold a
 * URL. Both fail *towards green*, which is why the scanner is a scanner.
 */
export type Dialect = 'ts' | 'css';

/** The dialect a path is read as. `.css` is CSS; everything else is TS-like. */
export function dialectOf(path: string): Dialect {
  return path.endsWith('.css') ? 'css' : 'ts';
}

/**
 * Comments blanked, everything else kept, newlines preserved.
 *
 * Blanked rather than removed: a count that reports a line number has to report
 * the line the reader will open, and deleting comment text renumbers everything
 * after the first docstring.
 *
 * A single left-to-right pass with three states — code, string, comment — so a
 * comment marker inside a string is text and a string quote inside a comment is
 * not a string. Template literals are treated as one string: an interpolation
 * holding a comment is not a thing this tree does, and reading `${…}` as code
 * would mean tracking brace depth for no measured gain.
 */
export function stripComments(text: string, dialect: Dialect = 'ts'): string {
  const out: string[] = [];
  const keep = (from: number, to: number): void => {
    out.push(text.slice(from, to));
  };
  const blank = (from: number, to: number): void => {
    out.push(text.slice(from, to).replace(/[^\n]/g, ' '));
  };
  let index = 0;
  let mark = 0;
  while (index < text.length) {
    const char = text[index];
    if (char === '/' && text[index + 1] === '*') {
      keep(mark, index);
      const close = text.indexOf('*/', index + 2);
      const end = close === -1 ? text.length : close + 2;
      blank(index, end);
      index = end;
      mark = index;
      continue;
    }
    if (dialect === 'ts' && char === '/' && text[index + 1] === '/') {
      keep(mark, index);
      const newline = text.indexOf('\n', index);
      const end = newline === -1 ? text.length : newline;
      blank(index, end);
      index = end;
      mark = index;
      continue;
    }
    if (char === '"' || char === "'" || char === '`') {
      // Skipped, not blanked: a string is code. `role="dialog"` and
      // `font-family: "Mono"` both have to survive the pass.
      index += 1;
      while (index < text.length) {
        if (text[index] === '\\') {
          index += 2;
          continue;
        }
        if (text[index] === char) {
          index += 1;
          break;
        }
        // An unterminated single-quoted string is a CSS apostrophe in prose,
        // not a string. Stop at the newline rather than swallowing the file.
        if (text[index] === '\n' && char !== '`') break;
        index += 1;
      }
      continue;
    }
    index += 1;
  }
  keep(mark, text.length);
  return out.join('');
}

function read(path: string): SourceFile {
  const text = readFileSync(path, 'utf8');
  return { path, rel: repoPath(path), text, code: stripComments(text, dialectOf(path)) };
}

/** Every `.css` under `ts/src`, sorted by path. Twelve at c531dee51fd1. */
export const stylesheets = memo((): SourceFile[] =>
  filesUnder(SRC)
    .filter((file) => file.endsWith('.css'))
    .sort()
    .map(read),
);

/** Every `.tsx` under `ts/src`, sorted by path. */
export const componentFiles = memo((): SourceFile[] =>
  filesUnder(SRC)
    .filter((file) => file.endsWith('.tsx'))
    .sort()
    .map(read),
);

/** Every `.ts` and `.tsx` under `ts/src`, sorted by path. */
export const moduleFiles = memo((): SourceFile[] =>
  filesUnder(SRC)
    .filter((file) => file.endsWith('.ts') || file.endsWith('.tsx'))
    .sort()
    .map(read),
);

/** Every file under `ts/src` whatever its suffix — for whole-tree absence checks. */
export const allSourceFiles = memo((): SourceFile[] => filesUnder(SRC).sort().map(read));

// ── Custom-property references (AC8) ──────────────────────────────────

const VAR_REFERENCE = /var\(\s*(--[A-Za-z0-9_-]+)\s*(,)?/g;
/**
 * A custom-property *declaration*, which a BEM modifier selector is not.
 *
 * The lookbehind is the whole rule. `.le-btn--primary:hover` matches
 * `(--[A-Za-z0-9_-]+)\s*:` perfectly — and so do `.le-btn--ghost:`,
 * `.le-btn--sm:`, `.lg-chat-composer-send--stop:` and
 * `.lg-chat-reply--streaming:`, five selectors in three stylesheets that a
 * naive scan reports as five global custom properties with no `--lg-` prefix.
 * A declaration's `--` is preceded by `{`, `;` or whitespace; a modifier's is
 * preceded by the block it modifies.
 *
 * Note that `css_organization_check.py`'s `_DECL_RE` has the naive form. There
 * it only makes the undefined-token rule *more* lenient (a wider `local` set),
 * so it is not a live defect — but it is the same regex and it is wrong for the
 * same reason.
 */
const PROPERTY_DECLARATION = /(?<![A-Za-z0-9_-])(--[A-Za-z0-9_-]+)\s*:/g;

export interface VarReference {
  /** The custom property named, e.g. `--border`. */
  name: string;
  /** Repo-relative file it is referenced from. */
  rel: string;
  /** 1-based line within that file. */
  line: number;
  /** True when written as `var(--x, fallback)` — the derived-token form. */
  hasFallback: boolean;
}

function scanVarReferences(files: SourceFile[], source: (f: SourceFile) => string): VarReference[] {
  const found: VarReference[] = [];
  for (const file of files) {
    source(file)
      .split('\n')
      .forEach((text, index) => {
        for (const match of text.matchAll(VAR_REFERENCE)) {
          found.push({
            name: match[1],
            rel: file.rel,
            line: index + 1,
            hasFallback: Boolean(match[2]),
          });
        }
      });
  }
  return found;
}

/**
 * Every `var(--…)` reference under `ts/src`, comments stripped.
 *
 * Both `.css` and `.ts`/`.tsx`: three of the four unresolved references at
 * c531dee are inline `style={{ … }}` props in a `.tsx`, not stylesheet
 * declarations, so a scan of stylesheets alone finds none of them.
 */
export const varReferences = memo((): VarReference[] =>
  scanVarReferences([...stylesheets(), ...moduleFiles()], (file) => file.code),
);

/**
 * The same scan with comments left in — the control for the stripper.
 *
 * At c531dee this finds `--sp4` and the stripped scan does not, because
 * `specs.ts` discusses it in prose. If the two ever agree, either the prose
 * changed or {@link stripComments} stopped stripping, and the AC8 test says so
 * rather than quietly widening.
 */
export const uncommentedVarReferenceNames = memo((): string[] => [
  ...new Set(
    scanVarReferences([...stylesheets(), ...moduleFiles()], (file) => file.text).map((r) => r.name),
  ),
]);

/** Custom properties a given stylesheet declares itself, e.g. `--lg-chat-walker-size`. */
export function declaredIn(file: SourceFile): Set<string> {
  return new Set([...file.code.matchAll(PROPERTY_DECLARATION)].map((m) => m[1]));
}

/** Every custom property declared anywhere under `ts/src`, with the files declaring it. */
export const localDeclarations = memo((): Map<string, string[]> => {
  const byName = new Map<string, string[]>();
  for (const file of [...stylesheets(), ...moduleFiles()]) {
    for (const name of declaredIn(file)) {
      byName.set(name, [...(byName.get(name) ?? []), file.rel]);
    }
  }
  return byName;
});

// ── font-size literals (AC4, AC12) ────────────────────────────────────

/**
 * An absolute length, not a `var()`, not a keyword, not a percentage.
 *
 * Three spellings the obvious form misses, each of which lands *below* AC12's
 * floor while reading as nothing:
 *
 * - `font-size: .5px` — CSS allows a leading dot, and `\d+(?:\.\d+)?` requires
 *   a digit before it. Half a pixel would have passed the floor assertion.
 * - `font-size: 9.5PX` — units are ASCII case-insensitive in CSS.
 * - `font-size: +9px` — a signed length is a length.
 *
 * None is live at c531dee51fd1, and all three are one keystroke from a literal
 * the burn-down already counts, in files three siblings are editing.
 */
export const ABSOLUTE_FONT_SIZE =
  /font-size:\s*[+]?(\d+(?:\.\d+)?|\.\d+)(px|pt|pc|in|cm|mm|Q)\b/gi;

/**
 * An absolute size inside the `font:` shorthand, which sets `font-size` too.
 *
 * `font: 9px/1.2 ui-monospace` declares a 9px font size and the `font-size:`
 * scan above cannot see it — so a declaration below AC12's 10px floor can land
 * without failing AC12 *and* without raising AC4's burn-down. This is not a
 * hypothetical spelling: eight declarations under `ts/src` already use the
 * shorthand (`font: inherit`, in ComposerCommands, shell, controls and media),
 * so it is live idiom here and the next author reaching for it has a clean path
 * past both criteria.
 *
 * `inherit`, `initial`, `unset` and the system keywords carry no length and are
 * not matched — the capture requires a unit.
 */
export const FONT_SHORTHAND_SIZE =
  /(?<![-\w])font:\s*[^;{}]*?(?<![-\w.])[+]?(\d+(?:\.\d+)?|\.\d+)(px|pt|pc|in|cm|mm|Q)\b/gi;

export interface FontSizeLiteral {
  rel: string;
  line: number;
  /** The number as written — `9.5` from `font-size: 9.5px`. */
  value: number;
  unit: string;
}

/**
 * Absolute `font-size` literals in stylesheets under `ts/src`.
 *
 * Stylesheets only, deliberately. AC4's recorded figure of 43 is a count of
 * declarations in `.css`; inline `fontSize: 12.5` in a `.tsx` is a different
 * population with a different fix, and folding it in would make the burn-down
 * number stop matching the thing the gate ratchets.
 */
export const fontSizeLiterals = memo((): FontSizeLiteral[] => {
  const found: FontSizeLiteral[] = [];
  for (const file of stylesheets()) {
    file.code.split('\n').forEach((text, index) => {
      for (const match of text.matchAll(ABSOLUTE_FONT_SIZE)) {
        found.push({
          rel: file.rel,
          line: index + 1,
          value: Number(match[1]),
          unit: match[2],
        });
      }
    });
  }
  return found;
});

/**
 * Absolute sizes written through the `font:` shorthand, in stylesheets under
 * `ts/src`.
 *
 * Reported separately from {@link fontSizeLiterals} rather than folded in: AC4's
 * recorded 43 is a count of `font-size:` declarations measured at c531dee, and
 * widening the population the record ratchets would make the measured number
 * stop matching the recorded one on arrival. The shorthand is a *floor*
 * question (AC12), not a burn-down question.
 */
export const fontShorthandSizes = memo((): FontSizeLiteral[] => {
  const found: FontSizeLiteral[] = [];
  for (const file of stylesheets()) {
    file.code.split('\n').forEach((text, index) => {
      for (const match of text.matchAll(FONT_SHORTHAND_SIZE)) {
        found.push({ rel: file.rel, line: index + 1, value: Number(match[1]), unit: match[2] });
      }
    });
  }
  return found;
});

/** Literal count per stylesheet, keyed by repo-relative path. Zeroes included. */
export function fontSizeLiteralsByFile(): Record<string, number> {
  const counts: Record<string, number> = Object.fromEntries(
    stylesheets().map((file) => [file.rel, 0]),
  );
  for (const literal of fontSizeLiterals()) counts[literal.rel] += 1;
  return counts;
}

// ── The census (AC3) ──────────────────────────────────────────────────

/**
 * An exported Capitalized symbol defined in a `.tsx`.
 *
 * `export const X`, `export function X`, `export class X`. Not
 * `export type`/`export interface` (a type is not a primitive), not
 * `export * from` and not `export { X }` — a re-export defines nothing, which
 * is the whole reason a barrel does not count as an importer below.
 */
const EXPORTED_SYMBOL = /^export\s+(?:const|function|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)/gm;

const SCREAMING_CASE = /^[A-Z0-9_]+$/;

/**
 * The census's definition of "primitive", as spec fixed it:
 *
 *   an exported Capitalized symbol defined in a `.tsx` under `ts/src`,
 *   excluding SCREAMING_CASE constants and `*Props` types.
 *
 * The exclusions are the definition, not tidying. Counting module constants is
 * what produced the figure 27 that plan v6 records: `ANY`, `BORDER`, `COMPACT`,
 * `EMPTY`, `HOME`, `ICON`, `LAYER`, `MAX`, `MIN`, `PANE`, `RECT`, `SCREEN`,
 * `XY`, `ZOOM` and more, not one of which is a primitive.
 */
export function isPrimitiveName(name: string): boolean {
  if (!/^[A-Z]/.test(name)) return false;
  if (SCREAMING_CASE.test(name)) return false;
  if (name.endsWith('Props')) return false;
  return true;
}

export interface Primitive {
  name: string;
  /** Repo-relative `.tsx` that defines it. */
  definedIn: string;
}

export const primitives = memo((): Primitive[] => {
  const found: Primitive[] = [];
  for (const file of componentFiles()) {
    for (const match of file.code.matchAll(EXPORTED_SYMBOL)) {
      if (isPrimitiveName(match[1])) found.push({ name: match[1], definedIn: file.rel });
    }
  }
  return found.sort((a, b) => a.name.localeCompare(b.name) || a.definedIn.localeCompare(b.definedIn));
});

/** A barrel: an area's own `index.ts`, whose job is to re-export. */
export function isBarrel(rel: string): boolean {
  return rel.endsWith('/index.ts');
}

/**
 * Files under `ts/src` that name a primitive, excluding the file defining it.
 *
 * Barrels are reported separately rather than filtered here, because whether a
 * re-export counts as an importer is the one thing AC3's definition leaves
 * open, and the census test asserts the answer rather than inheriting it. At
 * c531dee, counting barrels gives 15 zero-importer primitives and excluding
 * them gives 25 — so the choice moves the allowlist by ten entries, and ten
 * primitives reachable only through a barrel are exactly the problem this
 * census exists to make visible.
 */
export function importersOf(name: string): { barrels: string[]; modules: string[] } {
  const word = new RegExp(`\\b${name}\\b`);
  const barrels: string[] = [];
  const modules: string[] = [];
  const definers = new Set(
    primitives().filter((p) => p.name === name).map((p) => p.definedIn),
  );
  for (const file of moduleFiles()) {
    if (definers.has(file.rel)) continue;
    if (!word.test(file.code)) continue;
    (isBarrel(file.rel) ? barrels : modules).push(file.rel);
  }
  return { barrels, modules };
}

// ── Shared behaviour hooks (AC1) ──────────────────────────────────────

/**
 * The hooks AC1 calls "the underlying primitives" — our own, not Radix's.
 *
 * Read off the directory rather than listed, so a hook added to
 * `ts/src/hooks/` is in the vocabulary the moment it exists. The operator
 * withdrew adopting Radix verbatim; these 947 lines are what a dismissible
 * overlay is required to reach instead.
 */
export const sharedHookNames = memo((): string[] =>
  existsSync(HOOKS_DIR)
    ? readdirSync(HOOKS_DIR)
        .filter((entry) => /^use[A-Z][A-Za-z0-9]*\.ts$/.test(entry))
        .map((entry) => entry.replace(/\.ts$/, ''))
        .sort()
    : [],
);

/**
 * The hooks that implement dismissal, focus and positioning specifically.
 *
 * A subset of {@link sharedHookNames}: `usePrevious` and `useThrottle` are
 * shared hooks too, but reaching one of them is not evidence a dialog's Escape
 * key is wired. Named here so AC1's assertion is about the behaviour, not about
 * importing anything at all from `../hooks/`.
 */
export const OVERLAY_BEHAVIOUR_HOOKS = [
  'useAnchoredPanelPosition',
  'useDialogDismiss',
  'useDialogFocusTrap',
  'useDismissOnOutside',
  'useMenuKeyboard',
  'useMenuPanel',
] as const;

/**
 * A rendered surface that floats over the page and can be dismissed.
 *
 * Three markers, any one of which is enough, because the kit spells an overlay
 * three ways: an ARIA role that only an overlay carries, a portal, or an
 * explicitly fixed panel. `role="listbox"` is in the set because
 * `ComposerCommandMenu` and `SearchMenu` are anchored panels wearing it — the
 * ARIA review there chose combobox+listbox over menu+menuitem, and a detector
 * keyed on `menu` alone would miss both.
 */
export const OVERLAY_MARKERS = [
  /role=["'](?:dialog|alertdialog|menu|listbox|tooltip)["']/,
  /createPortal\s*\(/,
  /position:\s*["']fixed["']/,
  // `aria-modal` is the fourth, and it is the one that closes the hole the
  // other three leave: a dialog written `role={DIALOG_ROLE}` or `role={role}`
  // matches no literal-role pattern, and a classifier that does not match a
  // file exempts it from every assertion in this suite silently. Both real
  // dialogs here (`controls/dialog.tsx`, `shell/CommandPalette.tsx`) carry it,
  // so it costs nothing and it is the attribute a modal cannot omit.
  /aria-modal=/,
] as const;

/**
 * Hand-wired dismissal: a listener attached to `document` or `window` for an
 * event that closes something, or a focus-restore the component performs itself.
 *
 * Anchored on the receiver, not the event name. `element.addEventListener` on
 * the component's own node is how a canvas listens for `wheel`; it is
 * `document.addEventListener('mousedown', …)` that is a reimplemented
 * {@link useDismissOnOutside}.
 */

/**
 * A page-level listener target.
 *
 * `document.addEventListener` is the spelling an author reaches for first, and
 * it is three keystrokes from four that mean exactly the same thing and match
 * no pattern anchored on the bare word: `document.body`,
 * `document.documentElement`, `window.document` and
 * `ref.current.ownerDocument.defaultView`. A detector that catches one spelling
 * of a reimplementation and not its synonyms is a style rule, not a contract.
 */
const PAGE_TARGET =
  String.raw`\b(?:document|window|ownerDocument)` +
  String.raw`(?:\s*\.\s*(?:body|documentElement|defaultView|ownerDocument|document))*`;

/** A key event that can carry a dismissal. `keyup` closes just as well as `keydown`. */
const KEY_EVENT = String.raw`["'](?:keydown|keyup)["']`;

export const RAW_WIRING_PATTERNS: ReadonlyArray<{ pattern: RegExp; instead: string }> = [
  {
    pattern: new RegExp(`${PAGE_TARGET}\\s*\\.\\s*addEventListener\\s*\\(\\s*${KEY_EVENT}`),
    instead: 'useDialogDismiss (Escape) or useMenuKeyboard (arrows, Tab, typeahead)',
  },
  {
    pattern: new RegExp(
      `${PAGE_TARGET}\\s*\\.\\s*addEventListener\\s*\\(\\s*` +
        String.raw`["'](?:mousedown|pointerdown|mouseup|pointerup|click|focusin)["']`,
    ),
    instead: 'useDismissOnOutside',
  },
  {
    // `document.activeElement` is one of four ways to read the same thing:
    // `getRootNode().activeElement` inside a shadow root, a destructured
    // `const { activeElement } = document`, and `ownerDocument.activeElement`
    // are the others. No `.tsx` under `ts/src` names it at all — every read
    // lives in `hooks/useDialogFocusTrap.ts` and `hooks/useMenuPanel.ts`, which
    // is the point — so the bare word is the right anchor and costs nothing.
    pattern: /\bactiveElement\b/,
    instead: 'useDialogFocusTrap, which remembers and restores the opener',
  },
  {
    pattern: /\bgetBoundingClientRect\s*\(\s*\)[\s\S]{0,400}?\b(?:innerHeight|innerWidth)\b/,
    instead: 'useAnchoredPanelPosition, which already flips and clamps on both axes',
  },
  {
    // The generic hook is exempt for the hotkey that OPENS the palette
    // (`CommandPalette.tsx:103`), and that exemption is a clean path straight
    // through this criterion: `useEventListener('keydown', e => e.key ===
    // 'Escape' && onClose())` is `useDialogDismiss` rewritten, through a hook
    // the detector waves past. The discriminator is the handler, not the hook —
    // an opener tests a chord, a dismissal tests Escape — so the pattern asks
    // whether Escape is handled within the callback rather than whether
    // `useEventListener` was used. Every `Escape` in a `.tsx` here is prose in
    // a stripped docstring, so this fires on code only.
    pattern:
      /useEventListener\s*(?:<[^>]*>)?\s*\(\s*["'](?:keydown|keyup)["'][\s\S]{0,300}?\bEscape\b/,
    instead: 'useDialogDismiss, which also refuses to fire for anything but the innermost overlay',
  },
];

export interface OverlayFinding {
  rel: string;
  reason: string;
}

/** True when this text renders something an overlay-shaped marker identifies. */
export function looksLikeOverlay(code: string): boolean {
  return OVERLAY_MARKERS.some((marker) => marker.test(code));
}

/**
 * The shared behaviour hooks this text *calls*, by name.
 *
 * A call, not a mention. The word test this started as is cleared by an unused
 * import, by a type position (`ReturnType<typeof useMenuPanel>`), and by the
 * string `'useDialogDismiss'` — three ways to satisfy "reaches the shared hook"
 * while reaching nothing, and an unused import is what a author leaves behind
 * when they replace the hook's behaviour with their own and forget the import
 * line. AC1's word is *reaches*, so the pattern requires the parenthesis.
 */
export function hooksReached(code: string): string[] {
  return OVERLAY_BEHAVIOUR_HOOKS.filter((hook) =>
    new RegExp(`\\b${hook}\\s*(?:<[^>]*>)?\\s*\\(`).test(code),
  );
}

/**
 * Every way one file breaks AC1.
 *
 * Two independent findings, so a component that reaches a hook *and* wires its
 * own listener beside it is still caught — which is the realistic regression,
 * not a wholesale reimplementation.
 */
export function overlayFindings(rel: string, source: string): OverlayFinding[] {
  const code = stripComments(source);
  if (!looksLikeOverlay(code)) return [];
  const findings: OverlayFinding[] = [];
  if (hooksReached(code).length === 0) {
    findings.push({
      rel,
      reason:
        'renders a dismissible overlay and reaches none of the shared behaviour hooks in ' +
        `ts/src/hooks/ (${OVERLAY_BEHAVIOUR_HOOKS.join(', ')})`,
    });
  }
  for (const { pattern, instead } of RAW_WIRING_PATTERNS) {
    if (pattern.test(code)) {
      findings.push({ rel, reason: `wires ${pattern.source} by hand; reach ${instead}` });
    }
  }
  return findings;
}

// ── Whole-file scanning (AC10) ────────────────────────────────────────

export interface Hit {
  rel: string;
  /** 1-based line the match *starts* on. */
  line: number;
  /** The matched text, whitespace collapsed, for the failure message. */
  text: string;
}

/**
 * Match a pattern against each file's whole comment-stripped text, not line by
 * line.
 *
 * A line-at-a-time scan cannot see a construct that spans lines, and CSS
 * at-rules wrap as soon as they get long:
 *
 *     @media screen and (orientation: landscape) and
 *       (min-width: 720px) {
 *
 * is a viewport query that no `@media[^{]*\(\s*min-width` applied per line will
 * ever match — `@media` is on one line and `(min-width:` is on the next. The
 * prelude is defined as everything up to the `{`, so the scan has to be.
 */
export function scanAcross(files: SourceFile[], pattern: RegExp): Hit[] {
  const flags = pattern.flags.includes('g') ? pattern.flags : `${pattern.flags}g`;
  const hits: Hit[] = [];
  for (const file of files) {
    for (const match of file.code.matchAll(new RegExp(pattern.source, flags))) {
      const line = file.code.slice(0, match.index ?? 0).split('\n').length;
      hits.push({ rel: file.rel, line, text: match[0].replace(/\s+/g, ' ').trim() });
    }
  }
  return hits;
}
