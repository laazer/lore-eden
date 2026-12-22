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

const BLOCK_COMMENT = /\/\*[\s\S]*?\*\//g;
const LINE_COMMENT = /\/\/[^\n]*/g;

/**
 * Comments blanked, newlines kept.
 *
 * Blanked rather than removed: a count that reports a line number has to be
 * able to report the line the reader will open, and deleting comment text
 * renumbers everything after the first docstring.
 */
export function stripComments(text: string): string {
  const blank = (match: string): string => match.replace(/[^\n]/g, ' ');
  return text.replace(BLOCK_COMMENT, blank).replace(LINE_COMMENT, blank);
}

function read(path: string): SourceFile {
  const text = readFileSync(path, 'utf8');
  return { path, rel: repoPath(path), text, code: stripComments(text) };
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

/** An absolute length, not a `var()`, not a keyword, not a percentage. */
const ABSOLUTE_FONT_SIZE = /font-size:\s*(\d+(?:\.\d+)?)(px|pt|pc|in|cm|mm|Q)\b/g;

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
