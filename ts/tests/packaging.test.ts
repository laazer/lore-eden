import { existsSync, mkdtempSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { beforeAll, describe, expect, it } from 'vitest';

import {
  DIST,
  REPO_ROOT,
  TS_ROOT,
  carriesSourcesContent,
  distJavaScript,
  distSourcemaps,
  packListing,
  requireFreshDist,
  tsupConfigText,
} from './surfaceFixture';

/**
 * The artifact a consumer installs, and the two things that prove it.
 *
 * AC7  ts/scripts/consumer-smoke.sh — packs, installs outside this checkout, imports
 * AC8  `npm pack --dry-run --json` lists the build and no source
 * AC9  CI builds before testing, and a ui-package job runs the smoke script
 * AC12 what the tarball discloses beyond the emitted JavaScript, pinned
 *
 * `npm pack` costs over a second, so it runs once in a `beforeAll` and every
 * assertion reads the cached listing. The hook fails — it does not skip —
 * when there is no build to pack.
 */

const SMOKE = join(TS_ROOT, 'scripts', 'consumer-smoke.sh');
const CI = join(REPO_ROOT, '.github', 'workflows', 'ci.yml');
const REUSABLE = join(REPO_ROOT, '.github', 'workflows', 'reusable-node.yml');

// `npm pack` costs over a second; it runs once for the whole file and every
// assertion below reads the cached listing. The failure is stored rather than
// thrown so each test FAILS with it — a hook that throws marks its tests
// skipped, and a skipped packaging test is the green-for-nothing outcome AC8
// and AC4's fail-never-skip rule both exist to prevent.
let packed: string[] = [];
let packFailure: Error | null = null;

beforeAll(() => {
  try {
    requireFreshDist();
    packed = packListing();
  } catch (error) {
    packFailure = error instanceof Error ? error : new Error(String(error));
  }
}, 60_000);

const listing = (): string[] => {
  if (packFailure) throw packFailure;
  return packed;
};

describe('the packed tarball (AC8)', () => {
  it('control: the pack listing is non-empty', () => {
    // Every "the tarball contains no X" assertion below is a statement about
    // this listing. An empty one makes them all true at once.
    expect(listing().length).toBeGreaterThanOrEqual(4);
  });

  it('ships the emitted JavaScript, CommonJS, declarations and the aggregate stylesheet', () => {
    const missing = [
      ['an ESM bundle', listing().some((path) => /^dist\/.+\.(js|mjs)$/.test(path))],
      ['a CommonJS bundle', listing().some((path) => /^dist\/.+\.cjs$/.test(path))],
      ['a declaration file', listing().some((path) => path.endsWith('.d.ts'))],
      ['dist/styles.css', listing().includes('dist/styles.css')],
    ]
      .filter(([, present]) => !present)
      .map(([what]) => what);
    expect(missing).toEqual([]);
  });

  it('ships nothing from src/', () => {
    expect(listing().filter((path) => path.startsWith('src/'))).toEqual([]);
  });

  it('ships no TypeScript source, only declarations', () => {
    // `files: ["dist"]` alone does not stop a build that emits .ts into dist.
    const sources = listing().filter((path) => path.endsWith('.ts') && !path.endsWith('.d.ts'));
    expect(sources).toEqual([]);
  });
});

describe('the throwaway-consumer script (AC7)', () => {
  const script = (): string => {
    if (!existsSync(SMOKE)) {
      throw new Error(
        'ts/scripts/consumer-smoke.sh does not exist. AC7 asks for a script ' +
          'that packs the package, installs the tarball under `mktemp -d` ' +
          'outside this checkout, and imports it from there.',
      );
    }
    return readFileSync(SMOKE, 'utf8');
  };

  it('control: the script exists and is more than a stub', () => {
    // Every substring assertion below is a claim about this text.
    expect(script().split('\n').length).toBeGreaterThanOrEqual(20);
  });

  it('is executable', () => {
    expect(Boolean(statSync(SMOKE).mode & 0o111)).toBe(true);
  });

  it('runs under set -euo pipefail', () => {
    // Without `-e`, every import below it can fail and the script still
    // exits 0 — which is the one way a smoke test lies.
    expect(script()).toMatch(/set -euo pipefail/);
  });

  it('packs the package and installs the tarball under mktemp -d', () => {
    const text = script();
    expect(text).toMatch(/npm pack/);
    expect(text).toMatch(/mktemp -d/);
    expect(text).toMatch(/npm (install|i)\b/);
  });

  it('imports the three named subpaths as ESM and requires them as CommonJS', () => {
    const text = script();
    for (const subpath of ['@lore-eden/ui/panes', '@lore-eden/ui/chat', '@lore-eden/ui/tokens']) {
      expect(text, `consumer-smoke.sh exercises ${subpath}`).toContain(subpath);
    }
    expect(text).toMatch(/require\(/);
    expect(text).toMatch(/\bimport\b/);
    expect(text).toContain('@lore-eden/ui/styles.css');
  });

  it('asserts the installed tree contains no TypeScript source', () => {
    expect(script()).toMatch(/\*\.ts/);
  });
});

describe('CI builds the package and proves it (AC9)', () => {
  const ci = (): string => readFileSync(CI, 'utf8');

  it('control: ci.yml is read and still defines the ui-tests job', () => {
    // Without this, every "ci.yml contains X" assertion below would be a
    // claim about a file this test failed to find.
    expect(ci()).toMatch(/^ {2}ui-tests:$/m);
    expect(ci()).toContain('reusable-node.yml');
  });

  it('builds before running the ui tests, through the caller test input', () => {
    // reusable-node.yml is consumed by other repositories; the build goes in
    // the caller's `test` input, not in the reusable workflow.
    const uiTests = ci().slice(ci().search(/^ {2}ui-tests:$/m));
    const job = uiTests.slice(0, uiTests.search(/\n {2}[a-z][a-z0-9-]*:\n/));
    expect(job).toMatch(/test:\s*.*npm run build/);
  });

  it('gains a ui-package job that builds, packs and runs the smoke script', () => {
    expect(ci()).toMatch(/^ {2}ui-package:$/m);
    const uiPackage = ci().slice(ci().search(/^ {2}ui-package:$/m));
    const job = uiPackage.slice(0, uiPackage.search(/\n {2}[a-z][a-z0-9-]*:\n/) + 1 || undefined);
    expect(job).toMatch(/npm run build/);
    expect(job).toMatch(/npm pack/);
    expect(job).toContain('consumer-smoke.sh');
  });

  it('leaves reusable-node.yml a typecheck-and-test workflow', () => {
    // Other repositories consume it. A build step added there is a change to
    // their contract, made from this repository without their knowledge.
    const reusable = readFileSync(REUSABLE, 'utf8');
    expect(reusable).not.toContain('consumer-smoke.sh');
    expect(reusable).not.toMatch(/npm run build/);
  });

  it('runs both jobs with no consuming application checked out', () => {
    // AC4's CI half, already true at this commit and easy to lose: neither
    // job may check out or install another repository to run.
    const text = ci();
    const uiSection = text.slice(text.search(/^ {2}ui-tests:$/m));
    const upTo = uiSection.slice(0, uiSection.search(/^ {2}self-check:$/m) + 1 || undefined);
    expect(upTo).not.toMatch(/repository:\s*\S/);
  });
});

/**
 * What the tarball discloses beyond the emitted JavaScript (AC12).
 *
 * A sourcemap is a `.map`, and its `sources` are paths inside the archive's
 * own `dist/` — so the two guards this ticket already built both stay green
 * while the whole of `ts/src` ships: the pack-listing assertion looks for a
 * file under `src/`, and the smoke script looks for a `.ts` file in the
 * installed tree. Neither sees 16,495 characters of `sourcesContent` carried
 * verbatim inside `dist/hooks.js.map`.
 *
 * S8 decided the answer: `sourcemap: false`. The expectations below are
 * written as that answer, **not** derived from the setting — a test that reads
 * `tsup.config.ts` and expects whatever it finds pins nothing, which is the
 * one thing AC12 says out loud. Flipping the setting must turn these red.
 */
describe('what the tarball discloses (AC12)', () => {
  it('control: the pack listing holds the emitted JavaScript it is being asked about', () => {
    // "No map is packed" is a statement about this listing. An empty or
    // JavaScript-less listing makes it true for the wrong reason, and would
    // make it stay true after someone turned maps back on.
    expect(listing().some((path) => /^dist\/.+\.js$/.test(path))).toBe(true);
    expect(listing().length).toBeGreaterThanOrEqual(20);
  });

  it('control: the .map recogniser finds a sourcemap when one is there', () => {
    // The absence assertion below is only as good as the predicate it uses.
    // Applied to a listing that does contain maps, the same predicate must
    // find exactly them — otherwise "0 maps packed" measures nothing.
    const synthetic = ['dist/hooks.js.map', 'dist/chat.css.map', 'dist/hooks.js', 'dist/chat.css'];
    expect(synthetic.filter(isSourcemap)).toEqual(['dist/hooks.js.map', 'dist/chat.css.map']);
  });

  it('control: the sourcesContent reader tells the two kinds of map apart', () => {
    // `carriesSourcesContent` returning a constant would make the disclosure
    // assertion below vacuous in either direction. Fed one map of each kind,
    // it must disagree with itself.
    const dir = mkdtempSync(join(tmpdir(), 'lore-eden-ui-map-'));
    const withContent = join(dir, 'with.js.map');
    const withoutContent = join(dir, 'without.js.map');
    writeFileSync(
      withContent,
      JSON.stringify({ version: 3, sources: ['../src/hooks/index.ts'], sourcesContent: ['export const a = 1;\n'], mappings: '' }),
    );
    writeFileSync(
      withoutContent,
      JSON.stringify({ version: 3, sources: ['../src/hooks/index.ts'], mappings: '' }),
    );
    expect(carriesSourcesContent(withContent)).toBe(true);
    expect(carriesSourcesContent(withoutContent)).toBe(false);
  });

  it('packs exactly zero sourcemaps — the count S8 decided, not the count the build happens to emit', () => {
    // The pinned number. `sourcemap: false`, because nothing in this
    // repository debugs `dist/` (all 32 test files import `src` by relative
    // path), so maps buy an installed consumer only the ability to read our
    // annotated source — a disclosure nobody chose — at 2.75 MB across 80
    // files. Turning them on must fail here and record the new answer, not
    // slip through a test that agrees with whatever the config says.
    expect(listing().filter(isSourcemap)).toEqual([]);
  });

  it('packs no map that carries its source verbatim', () => {
    // The second half of the pin, and the half that still bites if someone
    // later ships maps deliberately: a map whose `sources` are paths the
    // tarball does not carry discloses nothing, a map with `sourcesContent`
    // discloses everything it maps. Vacuous while the count above is zero —
    // which is why the count is asserted separately rather than instead.
    const disclosing = listing()
      .filter(isSourcemap)
      .filter((path) => carriesSourcesContent(join(DIST, basename(path))));
    expect(disclosing).toEqual([]);
  });

  it('inlines no sourcemap into the emitted JavaScript, where a zero .map count cannot see it', () => {
    // Weakness this exposes, and the sharpest one: `sourcemap: 'inline'`
    // packs **zero** `*.map` files and carries the whole of `ts/src` anyway,
    // base64-encoded in a `//# sourceMappingURL=data:` comment at the foot of
    // every emitted module. Counting maps — which is what AC12 asks for — is
    // green for that build, so the count is paired with this.
    //
    // Unlike the assertions above, this one passes at the commit that
    // introduced it: the build emits external maps today, not inline ones. It
    // is here for the mutant, and it was proved against it — flipping the
    // setting to 'inline' turns it red while every count assertion stays green.
    const inlined = distJavaScript().filter((file) =>
      INLINE_SOURCEMAP.test(readFileSync(file, 'utf8')),
    );
    expect(inlined.map((file) => basename(file))).toEqual([]);
  });

  it('control: the inline-sourcemap probe recognises one when it is there', () => {
    // Without this, the assertion above is a regular expression nobody has
    // seen match anything, over files nobody has confirmed were read.
    expect(distJavaScript().length).toBeGreaterThanOrEqual(20);
    expect(INLINE_SOURCEMAP.test('//# sourceMappingURL=data:application/json;base64,eyJ2ZXJ=')).toBe(
      true,
    );
    expect(INLINE_SOURCEMAP.test('//# sourceMappingURL=hooks.js.map')).toBe(false);
  });

  it('emits no sourcemap into dist either, so the pin is the setting and not an ignore rule', () => {
    // Weakness this exposes: the pack-listing assertions above are satisfied
    // by leaving `sourcemap: true` and excluding `*.map` from `files`. The
    // tarball would then be clean while every build wrote 80 maps that any
    // later `files` edit re-exposes. S8 turned the setting off; this is that.
    expect(distSourcemaps().map((file) => basename(file))).toEqual([]);
  });
});

describe('the sourcemap setting is a recorded decision (AC12)', () => {
  const SOURCEMAP = /^([ \t]*)sourcemap:\s*([^,\n]+),?[ \t]*$/m;

  const settingLine = (): RegExpMatchArray => {
    const match = tsupConfigText().match(SOURCEMAP);
    if (!match) {
      throw new Error(
        'ts/tsup.config.ts states no `sourcemap:` setting. AC12 requires the ' +
          'setting to be present and decided, not left to the tool default — ' +
          'an absent line is the default by another spelling.',
      );
    }
    return match;
  };

  it('control: the config is read and still declares the settings it is asked about', () => {
    // Every claim below is about this text. A renamed or moved config would
    // otherwise make them assertions about an empty string.
    expect(tsupConfigText()).toContain('defineConfig');
    expect(tsupConfigText()).toMatch(/^\s*dts:/m);
  });

  it('sets sourcemap: false', () => {
    expect(settingLine()[2].trim()).toBe('false');
  });

  it('records the reason beside the setting rather than leaving it bare', () => {
    // Weakness this exposes: `sourcemap: false` with no comment satisfies the
    // assertion above while being indistinguishable from a value someone
    // flipped to make a test pass. AC12 asks for a decision, so the lines
    // immediately above the setting must say what was decided and why.
    const text = tsupConfigText();
    const lines = text.slice(0, text.indexOf(settingLine()[0])).split('\n');
    // The slice ends at the start of the setting's own line, so the last
    // segment is always empty. One blank line is that artifact; a second is a
    // real blank line, and a comment across one is not beside anything.
    if (lines[lines.length - 1] === '') lines.pop();
    const beside: string[] = [];
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      const line = lines[i].trim();
      if (line === '') break;
      if (!line.startsWith('//') && !line.startsWith('*') && !line.startsWith('/*')) break;
      beside.unshift(line.replace(/^(\/\/|\*|\/\*+)\s?/, ''));
    }
    const reason = beside.join(' ');
    expect(reason.length, 'a comment sits directly above the sourcemap setting').toBeGreaterThanOrEqual(80);
    // The substance of the decision, not merely the presence of prose: what a
    // map would disclose is the thing S8 weighed.
    expect(reason).toMatch(/sourcesContent/);
  });
});

/** A map carried inside the module itself rather than beside it. */
const INLINE_SOURCEMAP = /sourceMappingURL=data:/;

/** `dist/hooks.js.map` and `dist/chat.css.map` alike; `dist/hooks.js` is not one. */
function isSourcemap(path: string): boolean {
  return path.endsWith('.map');
}
