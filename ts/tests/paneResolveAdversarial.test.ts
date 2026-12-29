// @vitest-environment node
/**
 * AC8/AC9 adversarially — the saved preferences and container sizes
 * `paneResolve.test.ts` does not send.
 *
 * Its three container sizes are the ones a person has a window at. These are the
 * ones a persisted store and a `ResizeObserver` actually produce:
 *
 *   1. **`{size: 0, customized: true}`.** A pane the operator dragged shut. Every
 *      `preference.size || defaultSize` implementation returns the default for
 *      it, and the contract suite cannot see that: its floor test passes
 *      `size: 1`, which is truthy, so `||` and a real `customized` check are
 *      indistinguishable there. This is the single most likely defect in the
 *      module and it has exactly one test — this one.
 *   2. **A container of 0.** The first `ResizeObserver` report, before layout.
 *      A resolver that divides by it or subtracts a floor from it returns `NaN`
 *      or a negative width, and `size + remainder === container` is the only
 *      assertion that catches either.
 *   3. **The boundaries.** A saved size exactly at the resolved `min` and
 *      exactly at the resolved `max` must come back unchanged. `Math.min`
 *      against `<` is the off-by-one, and it costs the operator the one drag
 *      position they are most likely to have chosen — all the way open.
 *   4. **Monotonicity across a sweep.** The contract suite reads the default at
 *      three containers and asserts they differ and rise. A formula that rises
 *      at those three and dips between them — a floor, a `%` somewhere, a
 *      piecewise table — passes that and makes the pane shrink as the operator
 *      widens the window.
 *
 * Node environment and a by-path import, for the reason `paneResolve.test.ts`
 * gives: AC8's claim is about the module, not about what else the barrel
 * re-exports.
 */

import { describe, expect, it } from 'vitest';

import { resolvePaneSize } from '../src/style/paneResolve';
import type { PanePreference } from '../src/style/paneResolve';

const ORDINARY = 1280;

/** Every resolved answer owes these, at every container, for every preference. */
function expectCoherent(resolved: ReturnType<typeof resolvePaneSize>, container: number): void {
  const where = `container ${container} -> ${JSON.stringify(resolved)}`;
  for (const [name, value] of Object.entries(resolved)) {
    expect(Number.isFinite(value), `${name} is not finite: ${where}`).toBe(true);
  }
  expect(resolved.size, where).toBeGreaterThanOrEqual(0);
  expect(resolved.remainder, where).toBeGreaterThanOrEqual(0);
  expect(resolved.size + resolved.remainder, where).toBe(container);
  expect(resolved.size, where).toBeLessThanOrEqual(container);
}

describe('a size of zero that the operator chose', () => {
  it('is a choice, not an absence: it resolves to the floor, never to the default', () => {
    /**
     * `{size: 0, customized: true}` is a pane dragged shut. The defect this
     * catches is `preference.size || defaultSize`, which reads 0 as "nothing
     * saved" and silently reopens the pane at the default — and which passes
     * every other test in both suites, because every other saved size is truthy.
     */
    const resolved = resolvePaneSize({ container: ORDINARY, preference: { size: 0, customized: true } });
    expect(resolved.size).toBe(resolved.min);
    expect(resolved.size).not.toBe(resolved.defaultSize);
  });

  it('is not the same answer as a size of zero nobody chose', () => {
    // The pair. If these two agree, `customized` is not being read at all, and
    // the whole reason the preference is a record rather than a number is gone.
    const chosen = resolvePaneSize({ container: ORDINARY, preference: { size: 0, customized: true } });
    const unset = resolvePaneSize({ container: ORDINARY, preference: { size: 0, customized: false } });
    expect(chosen.size).not.toBe(unset.size);
  });

  it('resolves a negative saved size to the floor as well', () => {
    // A corrupted store, or a drag handler that subtracted past zero. The floor
    // is the answer; a negative width is not one.
    const resolved = resolvePaneSize({
      container: ORDINARY,
      preference: { size: -400, customized: true },
    });
    expect(resolved.size).toBe(resolved.min);
  });
});

describe('the boundaries of the clamp', () => {
  it('paints a saved size that sits exactly on the floor', () => {
    const { min } = resolvePaneSize({ container: ORDINARY });
    const resolved = resolvePaneSize({ container: ORDINARY, preference: { size: min, customized: true } });
    expect(resolved.size).toBe(min);
  });

  it('paints a saved size that sits exactly on the ceiling', () => {
    // All the way open is the position an operator is most likely to have
    // chosen, so an exclusive `<` against the ceiling loses the commonest saved
    // value and replaces it with one pixel less, every reload, forever.
    const { max } = resolvePaneSize({ container: ORDINARY });
    const resolved = resolvePaneSize({ container: ORDINARY, preference: { size: max, customized: true } });
    expect(resolved.size).toBe(max);
  });

  it('clamps a size no window could hold rather than returning it or NaN', () => {
    const resolved = resolvePaneSize({
      container: ORDINARY,
      preference: { size: Number.MAX_SAFE_INTEGER, customized: true },
    });
    expect(resolved.size).toBe(resolved.max);
    expectCoherent(resolved, ORDINARY);
  });

  it('is a fixed point: re-saving what it painted paints the same thing', () => {
    // What a splitter drag actually does — resolve, paint, persist, resolve. A
    // clamp that is not idempotent walks the pane a few pixels on every reload.
    const first = resolvePaneSize({ container: 900, preference: { size: 10_000, customized: true } });
    const second = resolvePaneSize({
      container: 900,
      preference: { size: first.size, customized: true },
    });
    expect(second.size).toBe(first.size);
  });
});

describe('the container sizes layout actually reports', () => {
  it('answers coherently for a container of 0, which is the first observation', () => {
    /**
     * A `ResizeObserver` reports 0 before the element has been laid out, and a
     * resolver that assumes a usable container returns `NaN` (a division), a
     * negative remainder (a floor subtracted from nothing) or a size larger than
     * the container. None of the three is visible without asking.
     */
    expectCoherent(resolvePaneSize({ container: 0 }), 0);
    expectCoherent(resolvePaneSize({ container: 0, preference: { size: 420, customized: true } }), 0);
  });

  it('answers coherently for a container too narrow to hold two floors', () => {
    const { min } = resolvePaneSize({ container: ORDINARY });
    const cramped = Math.max(1, Math.floor(min * 1.5));
    expectCoherent(resolvePaneSize({ container: cramped }), cramped);
    expectCoherent(
      resolvePaneSize({ container: cramped, preference: { size: min, customized: true } }),
      cramped,
    );
  });

  it('answers coherently for the fractional container a zoomed browser reports', () => {
    // 1280 / 1.1 is not an integer, and neither is any container at a non-100%
    // zoom. The two halves must still add up to it exactly, whatever rounding
    // the implementation chooses, or the layout has a sub-pixel seam that grows
    // every time the pane is re-resolved.
    const fractional = 1280 / 1.1;
    expectCoherent(resolvePaneSize({ container: fractional }), fractional);
  });
});

describe('the default and the ceiling across a whole sweep, not three samples', () => {
  const sweep = Array.from({ length: 60 }, (_, i) => 200 + i * 40);

  it('never shrinks the default as the container grows', () => {
    let previous = -Infinity;
    for (const container of sweep) {
      const { defaultSize } = resolvePaneSize({ container });
      expect(defaultSize, `default dipped at container ${container}`).toBeGreaterThanOrEqual(previous);
      previous = defaultSize;
    }
  });

  it('never shrinks the ceiling as the container grows', () => {
    let previous = -Infinity;
    for (const container of sweep) {
      const { max } = resolvePaneSize({ container });
      expect(max, `ceiling dipped at container ${container}`).toBeGreaterThanOrEqual(previous);
      previous = max;
    }
  });

  it('keeps the default inside its own bounds at every container', () => {
    // A default computed by one formula and bounds by another agree at the
    // sizes the author checked and disagree elsewhere — and the disagreement is
    // invisible, because the default is then silently clamped on paint.
    for (const container of sweep) {
      const resolved = resolvePaneSize({ container });
      const where = `container ${container}`;
      expect(resolved.defaultSize, where).toBeGreaterThanOrEqual(resolved.min);
      expect(resolved.defaultSize, where).toBeLessThanOrEqual(resolved.max);
      expect(resolved.size, where).toBe(resolved.defaultSize);
      expectCoherent(resolved, container);
    }
  });
});

describe('a seeded sweep of saved preferences', () => {
  it('holds the invariants for every combination of container and saved size', () => {
    // Seeded, not random: index 212 is the same input on every machine, so a
    // failure here is a reproduction rather than a rumour.
    let seed = 0x9e3779b9;
    const next = (bound: number): number => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return (seed >>> 8) % bound;
    };

    for (let i = 0; i < 300; i += 1) {
      const container = next(3000);
      const preference: PanePreference = {
        size: next(4000) - 500,
        customized: next(2) === 1,
      };
      const resolved = resolvePaneSize({ container, preference });
      expectCoherent(resolved, container);
      if (!preference.customized) {
        expect(resolved.size, `index ${i} ignored customized:false`).toBe(resolved.defaultSize);
      }
    }
  });
});
