// @vitest-environment node
/**
 * AC8 second half, AC9 and the resolver half of AC10 — the pane resolver.
 *
 * Node environment for the same reason as `placement.test.ts`: AC8 asks for
 * arithmetic importable without React or a DOM, and the only proof is importing
 * it where neither exists. Imported by file path rather than through
 * `../src/style`, so this file's verdict is about `paneResolve.ts` and not
 * about whatever else the barrel re-exports.
 *
 * ## The shape this suite pins, and why it is not a number
 *
 * The saved preference is `{ size, customized }`, never a bare number. A bare
 * number cannot tell "the operator dragged the splitter to 320" from "the
 * default happened to be 320 on the window it was first painted on" — so an
 * unset pane freezes at the default of that first window and stops tracking the
 * container forever. That is AC9's whole subject, and it is why `customized`
 * is in the type rather than in a comment.
 *
 *     resolvePaneSize({ container, preference? }) =>
 *       { size, remainder, min, max, defaultSize }
 *
 * `size` is what to paint; `remainder` is what is left for the pane beside it;
 * `min`/`max` are the resolved bounds at this container; `defaultSize` is what
 * an unset pane takes here. All five come back together because a caller that
 * had to combine them would be re-deriving the geometry AC8 forbids re-deriving.
 *
 * ## What is asserted, and what is deliberately not
 *
 * No criterion names the default formula — a fraction of the container, a fixed
 * figure with a floor, anything else. What AC9 requires is that it is a
 * **function of the container**, so that is what is asserted: three container
 * sizes, three different defaults. The formula itself belongs in the module
 * header, and the last test here asserts the header says something about the
 * first paint rather than leaving the invariant to this file.
 *
 * The ceiling is asserted as two properties rather than one number: the maximum
 * reaches at least the equal split at a large container (so the 1:1 layout is
 * reachable), and it never reaches the container itself (so the pane cannot
 * swallow the window at any size). A single hard-coded ceiling would pin the
 * implementer's arithmetic instead of the criterion's.
 */

import { readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';
import { describe, expect, it } from 'vitest';

import { resolvePaneSize } from '../src/style/paneResolve';
import type { PanePreference } from '../src/style/paneResolve';

/** An ordinary laptop window, a narrow one, and a 5K display. */
const NARROW = 720;
const ORDINARY = 1280;
const LARGE = 2560;

const unset: PanePreference = { size: 0, customized: false };

describe('an unset pane takes the computed default at every container size', () => {
  it('returns the default rather than the stored number', () => {
    // The stored 320 is what some earlier window happened to paint. With
    // `customized: false` it carries no authority and must be ignored.
    const resolved = resolvePaneSize({ container: ORDINARY, preference: { size: 320, customized: false } });
    expect(resolved.size).toBe(resolved.defaultSize);
    expect(resolved.size).not.toBe(320);
  });

  it('is the same answer as passing no preference at all', () => {
    expect(resolvePaneSize({ container: ORDINARY, preference: unset })).toEqual(
      resolvePaneSize({ container: ORDINARY }),
    );
  });

  it('tracks the container: three container sizes, three different defaults', () => {
    // This is AC9's "an unset pane takes the computed default at every
    // container size". A frozen default passes every other test in this file.
    const defaults = [NARROW, ORDINARY, LARGE].map(
      (container) => resolvePaneSize({ container, preference: unset }).defaultSize,
    );
    expect(new Set(defaults).size).toBe(3);
    expect(defaults[0]).toBeLessThan(defaults[1]);
    expect(defaults[1]).toBeLessThan(defaults[2]);
  });
});

describe('a chosen size is the operator\'s, and survives', () => {
  it('is painted as given when it sits inside the resolved bounds', () => {
    const chosen: PanePreference = { size: 420, customized: true };
    const resolved = resolvePaneSize({ container: ORDINARY, preference: chosen });
    expect(resolved.min).toBeLessThanOrEqual(420);
    expect(resolved.max).toBeGreaterThanOrEqual(420);
    expect(resolved.size).toBe(420);
  });

  it('is clamped, not discarded, when the container shrinks under it', () => {
    // The failure this orders against: a resolver that clamps BEFORE reading
    // `customized` loses the choice on a small window and silently restores the
    // default on a large one. Clamped here, the choice is still customized, so
    // widening the window gives it back.
    const chosen: PanePreference = { size: 900, customized: true };
    const narrow = resolvePaneSize({ container: NARROW, preference: chosen });
    expect(narrow.size).toBe(narrow.max);
    expect(narrow.size).toBeLessThan(900);

    const large = resolvePaneSize({ container: LARGE, preference: chosen });
    expect(large.size).toBe(900);
  });

  it('is raised to the floor when it is smaller than the pane can usefully be', () => {
    const resolved = resolvePaneSize({ container: ORDINARY, preference: { size: 1, customized: true } });
    expect(resolved.size).toBe(resolved.min);
    expect(resolved.min).toBeGreaterThan(0);
  });
});

describe('the ceiling is derived from the container', () => {
  it('reaches at least the equal split on a large window, so the 1:1 layout is reachable', () => {
    const resolved = resolvePaneSize({ container: LARGE, preference: unset });
    expect(resolved.max).toBeGreaterThanOrEqual(LARGE / 2);
  });

  it('widens with the container rather than standing still', () => {
    const ordinary = resolvePaneSize({ container: ORDINARY, preference: unset }).max;
    const large = resolvePaneSize({ container: LARGE, preference: unset }).max;
    expect(large).toBeGreaterThan(ordinary);
  });

  it('never lets the pane swallow the window: the other pane keeps at least the floor', () => {
    // The ordinary-window ceiling, stated as the property rather than as a
    // figure: whatever the maximum is, the pane beside it still has room to be
    // a pane. Asserted at all three container sizes, because a ceiling that
    // holds only on the window the author had open is not a ceiling.
    for (const container of [NARROW, ORDINARY, LARGE]) {
      const resolved = resolvePaneSize({ container, preference: unset });
      expect(resolved.max).toBeLessThanOrEqual(container - resolved.min);
      expect(resolved.size + resolved.remainder).toBe(container);
      expect(resolved.remainder).toBeGreaterThanOrEqual(resolved.min);
    }
  });
});

describe('purity', () => {
  it('returns the same answer for the same input, called twice', () => {
    const input = { container: ORDINARY, preference: { size: 420, customized: true } };
    expect(resolvePaneSize(input)).toEqual(resolvePaneSize(input));
  });

  it('does not mutate the preference it was given', () => {
    const preference: PanePreference = { size: 900, customized: true };
    resolvePaneSize({ container: NARROW, preference });
    expect(preference).toEqual({ size: 900, customized: true });
  });

  it('runs at all in an environment with no window and no document', () => {
    expect(typeof document).toBe('undefined');
    expect(typeof window).toBe('undefined');
  });
});

describe('the invariant is in the module, not only in a test', () => {
  /**
   * AC10 asks for the one-call rule to be *stated* in `paneResolve.ts`. A rule
   * that lives only in a test file is a rule the next person writing a second
   * surface never reads — they open the module, not the suite.
   *
   * The wording is the implementer's; what is pinned is that the header talks
   * about the first paint, which is the thing the rule is about.
   */
  it('says in its header what every surface painting the pane owes', () => {
    const file = resolvePath(__dirname, '..', 'src', 'style', 'paneResolve.ts');
    const header = readFileSync(file, 'utf8').split('\n').slice(0, 80).join('\n');
    expect(header).toMatch(/first paint/i);
  });

  it('is reachable from the package barrel as well as by path', async () => {
    // AC8 says a consumer imports it, and `./style` is the subpath they write.
    // Dynamic rather than top-level: the barrel re-exports six more modules, and
    // one of them taking a value import of react must fail THIS assertion rather
    // than this file's collection — which would read as a defect in the resolver.
    const barrel = await import('../src/style');
    expect(typeof barrel.resolvePaneSize).toBe('function');
    expect(typeof barrel.resolvePlacement).toBe('function');
  });
});
