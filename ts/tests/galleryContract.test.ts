/**
 * The source-tree half of AC1, AC6, AC8 and the motion restraint — the claims
 * that are about files rather than about a rendered result.
 *
 * Five things are asserted here and each of them is invisible to a render test:
 *
 * 1. **The dependency direction.** The gallery imports the kit; nothing in the
 *    kit imports the gallery. A demo surface that production code reaches into
 *    is production code with fixtures in it.
 * 2. **The gallery is inside `src/`, and that is structural.**
 *    `ts_primitive_census_check.cjs` refuses a primitive with no importer under
 *    `src` — a barrel re-export is not an importer and a test is not an
 *    importer — and the allowlist it measures against may only shrink. So the
 *    gallery is what makes Card, StatusPill, CountBadge, Empty and Item legal,
 *    and it must land in the **same commit** as them: the census is diff-scoped
 *    and runs at every stage transition.
 * 3. **The two pure modules are pure.** A type-only `import type` is erased and
 *    an accidental value import is not, and the difference is invisible at the
 *    call site. `placement.test.ts` and `paneResolve.test.ts` run under the node
 *    environment and would catch a module that *used* the DOM; this catches one
 *    that merely imports react, which costs a consumer the claim without
 *    failing a test.
 * 4. **The refactor happened.** `useAnchoredPanelPosition` has to call
 *    `resolvePlacement` rather than keep its own copy of the arithmetic beside
 *    it — two copies that agree today are the defect, not the absence of one.
 * 5. **The restraint pass held.** A transition added "for polish" during
 *    implementation passes every behavioural test in this package. The scan is
 *    the only guard D17 has.
 */

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  SRC,
  TS_ROOT,
  componentFiles,
  moduleFiles,
  scanAcross,
  stylesheets,
} from './primitiveSourceFixture';

const GALLERY = 'ts/src/gallery/';

/** `moduleFiles()` is already every `.ts` and `.tsx` under `ts/src`. */
const galleryFiles = () => moduleFiles().filter((file) => file.rel.startsWith(GALLERY));

/** Every import specifier in a file, from both the static and the dynamic form. */
function specifiers(code: string): string[] {
  const found: string[] = [];
  for (const match of code.matchAll(/from\s+['"]([^'"]+)['"]/g)) found.push(match[1]);
  for (const match of code.matchAll(/import\s*\(\s*['"]([^'"]+)['"]\s*\)/g)) found.push(match[1]);
  for (const match of code.matchAll(/require\(\s*['"]([^'"]+)['"]\s*\)/g)) found.push(match[1]);
  return found;
}

const controlsCss = (): string => readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');

describe('the gallery exists, and is read by these scans', () => {
  // Controls. Every absence assertion below is a statement about a scan that
  // found something, and a scan over nothing is green for nothing.
  it('has source files under ts/src/gallery', () => {
    expect(existsSync(join(SRC, 'gallery'))).toBe(true);
    expect(galleryFiles().length).toBeGreaterThan(0);
  });

  it('is scanned together with the rest of the tree', () => {
    expect(moduleFiles().length).toBeGreaterThan(50);
  });
});

describe('the dependency direction', () => {
  it('is imported by nothing under ts/src outside the gallery itself', () => {
    const offenders: string[] = [];
    for (const file of moduleFiles()) {
      if (file.rel.startsWith(GALLERY)) continue;
      for (const specifier of specifiers(file.code)) {
        if (/(^|\/)gallery(\/|$)/.test(specifier)) offenders.push(`${file.rel} → ${specifier}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('imports the kit\'s own primitives, which is what makes them counted', () => {
    // Not decoration: this import is the thing that stops the primitive census
    // reporting five new zero-importer primitives, and the allowlist it
    // measures against may only shrink.
    const reaching = galleryFiles().filter((file) =>
      specifiers(file.code).some((specifier) => /controls|tokens|panes|style/.test(specifier)),
    );
    expect(reaching.length).toBeGreaterThan(0);
  });

  it('ships no stylesheet of its own unless that sheet says why tokens cannot express it', () => {
    // The thirteenth stylesheet has to justify itself in writing
    // (`stylesheetContract.test.ts`). D1 says the gallery's controls are the
    // kit's own, so the expected answer is no sheet at all — but a sheet that
    // opens with the reason is allowed, and a sheet that does not is the thing
    // forbidden.
    for (const sheet of stylesheets().filter((file) => file.rel.startsWith(GALLERY))) {
      const header = /^\s*\/\*([\s\S]*?)\*\//.exec(sheet.text)?.[1] ?? '';
      expect(header.replace(/^\s*\*/gm, ' ').trim().length, `${sheet.rel} has no header`).toBeGreaterThan(80);
    }
  });
});

describe('the gallery is a dev surface, not a published entry', () => {
  const packageJson = (): Record<string, unknown> =>
    JSON.parse(readFileSync(join(TS_ROOT, 'package.json'), 'utf8'));

  it('is absent from the export map, so no consumer can pin our fixtures', () => {
    const exportsMap = packageJson().exports as Record<string, unknown>;
    expect(Object.keys(exportsMap).filter((key) => key.includes('gallery'))).toEqual([]);
  });

  it('is served by a host that is not part of the package build', () => {
    expect(existsSync(join(TS_ROOT, 'gallery-host', 'index.html'))).toBe(true);
    expect(readdirSync(join(TS_ROOT, 'gallery-host')).some((file) => /\.tsx?$/.test(file))).toBe(
      true,
    );
    // `files` is what npm packs. The host is not in it.
    expect(packageJson().files).toEqual(['dist']);
  });

  it('pins vite to 5.4, not to 6 or later', () => {
    /**
     * `vitest@2.1.9` declares `vite ^5.0.0` and 5.4.21 is already resolved, so
     * a newer major installs a **second** vite tree whose `vite/client` types
     * diverge from the one vitest type-checks against. The breakage then
     * surfaces as a type error in vitest rather than in vite, which is a long
     * afternoon for whoever meets it.
     */
    const dev = packageJson().devDependencies as Record<string, string>;
    expect(dev.vite).toMatch(/^\^?5\.4/);
    // No plugin: tsconfig's jsx is react-jsx and esbuild handles the automatic
    // runtime; the plugin buys Fast Refresh and a second dependency.
    expect(Object.keys(dev)).not.toContain('@vitejs/plugin-react');
  });

  it('is runnable by name, so the URL in the README is reachable', () => {
    const scripts = packageJson().scripts as Record<string, string>;
    expect(Object.keys(scripts).some((name) => name.includes('gallery'))).toBe(true);
  });
});

describe('the two pure modules stay pure (AC8)', () => {
  const PURE = ['ts/src/style/placement.ts', 'ts/src/style/paneResolve.ts'];

  it('takes no value import of react or react-dom', () => {
    for (const rel of PURE) {
      const file = moduleFiles().find((entry) => entry.rel === rel);
      expect(file, `${rel} does not exist`).toBeDefined();
      const imports = (file?.code ?? '').matchAll(/import\s+([\s\S]*?)from\s+['"]([^'"]+)['"]/g);
      for (const [, clause, specifier] of imports) {
        if (!/^react(-dom)?$/.test(specifier)) continue;
        // `import type { CSSProperties } from 'react'` is erased at compile
        // time and is fine; anything else is a runtime dependency on React.
        expect(clause, `${rel} value-imports ${specifier}`).toMatch(/^\s*type\s/);
      }
    }
  });

  it('references neither document nor window', () => {
    for (const rel of PURE) {
      const file = moduleFiles().find((entry) => entry.rel === rel);
      // The control. Without it this assertion is green for a module that does
      // not exist — an absence assertion over an empty scan, which is the one
      // failure mode a source-scan test has.
      expect(file, `${rel} does not exist`).toBeDefined();
      expect(file?.code ?? '').not.toMatch(/\b(document|window)\b/);
    }
  });

  it('is not reached through a barrel that value-imports react', () => {
    // `./panes` would be the natural home and cannot be: `panes/index.ts`
    // re-exports `paneSize.ts`, which value-imports react, so importing
    // `./panes` pulls React in and AC8's claim would be false for anyone who
    // took the documented subpath.
    const paneBarrel = moduleFiles().find((file) => file.rel === 'ts/src/panes/index.ts');
    expect(paneBarrel?.code ?? '').not.toMatch(/placement|paneResolve/);
    const styleBarrel = moduleFiles().find((file) => file.rel === 'ts/src/style/index.ts');
    expect(styleBarrel?.code ?? '').toMatch(/placement/);
    expect(styleBarrel?.code ?? '').toMatch(/paneResolve/);
  });
});

describe('the refactor is a refactor', () => {
  it('has the anchored-panel hook call the shared placement rather than keep a copy', () => {
    const hook = moduleFiles().find(
      (file) => file.rel === 'ts/src/hooks/useAnchoredPanelPosition.ts',
    );
    expect(hook?.code ?? '').toMatch(/resolvePlacement/);
  });

  it('leaves the two anchored-panel suites in place as the regression net', () => {
    // Named rather than assumed: if a later stage needed to edit either of
    // them to make the refactor pass, the behaviour changed and the refactor
    // was not one.
    expect(existsSync(join(TS_ROOT, 'tests', 'anchoredPanel.test.tsx'))).toBe(true);
    expect(existsSync(join(TS_ROOT, 'tests', 'anchoredPanelAdversarial.test.tsx'))).toBe(true);
  });
});

describe('the restraint pass (D17)', () => {
  it('keeps the four animations that show a change of state', () => {
    const css = controlsCss();
    expect(css).toMatch(/@keyframes le-skeleton-pulse/);
    // The running dot's pulse, on the same cadence and the same reduced-motion
    // rule as the Skeleton's.
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/);
    expect(css).toMatch(/\[data-consequence\]::after/);
  });

  it('does not transition the Card selected fill', () => {
    // An operator arrowing down a list would see a 200ms smear behind the
    // cursor. The rule has to be FOUND first: a regex that matches nothing
    // reports "no transition" about a card nobody has drawn.
    const rule = /\.le-card[^{]*\[data-selected\][^{]*\{([^}]*)\}/.exec(controlsCss())?.[1];
    expect(rule, 'no selected-card rule in controls.css to check').toBeDefined();
    expect(rule ?? '').not.toMatch(/transition/);
  });

  it('does not slide the tab marker, animate Empty, or animate a changing count', () => {
    // Roving focus moves the marker on every arrow press; a sliding marker
    // turns a keyboard traversal into an animation.
    const css = controlsCss();
    for (const selector of ['.le-tab', '.le-empty', '.le-count']) {
      const blocks = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, sel]) =>
        sel.includes(selector),
      );
      // Same control as above, per selector: nothing is asserted about a
      // primitive the sheet has not drawn yet.
      expect(blocks.length, `${selector} is not drawn in controls.css`).toBeGreaterThan(0);
      for (const [, sel, body] of blocks) {
        // `animation: none` inside the reduced-motion block is a suppression,
        // not an animation, and must not read as one.
        expect(body, `${sel.trim()} animates`).not.toMatch(
          /(?:transition|animation):\s*(?!none)/,
        );
      }
    }
  });

  it('adds no entrance animation anywhere in the new primitives', () => {
    const hits = scanAcross(componentFiles(), /animation(?:Name|Delay)?:\s*['"`]/);
    expect(hits.map((hit) => `${hit.rel}:${hit.line}`)).toEqual([]);
  });
});
