/**
 * AC2 — StatusPill's closed vocabulary, and the channels that are not hue.
 *
 * "Renders skipped and errored distinctly from pass" is two claims, and only
 * one of them is a test's. That the three **differ** — in the word, in the tone,
 * and in the dot or border treatment — is mechanical and is asserted here. That
 * greyscaling a real screen actually separates them is a look judgment and is
 * an operator hold on this ticket; a green run of this file is not evidence for
 * it, and must not be reported as any.
 *
 * ## The vocabulary is read, not retyped
 *
 * Every assertion that iterates the six members iterates
 * `STATUS_PILL_STATUSES` — the exported runtime tuple the union is built from —
 * rather than a list written here. A hand-written list is a second enumeration
 * that can disagree with the first, which is the drift D16 avoids by keeping
 * the state table in the gallery. A seventh member added to the tuple appears
 * in these tests the moment it exists; a seventh member added to the union with
 * no row in the Record is a typecheck failure before that.
 *
 * ## What is pinned, and what is left to the stylesheet
 *
 * The three channels are pinned as **attributes** — `data-status`, `data-tone`
 * and `data-dot` — not as class names. A class name is the sheet's spelling and
 * asserting it proves the string is present; `controls.test.tsx` opens with that
 * lesson, learned off a source whose tests asserted classes no stylesheet
 * defined. The attributes are the component's own answer to "which state is
 * this, what does it mean, how is it drawn", and the sheet selects on them.
 *
 * The treatments themselves come from D9:
 *
 *     pass     'Pass'      tone ok        dot filled
 *     fail     'Fail'      tone crit      dot filled
 *     errored  'Errored'   tone crit      dot hollow
 *     skipped  'Skipped'   tone neutral   no dot, dashed border
 *     running  'Running'   tone info      dot filled, pulsing
 *     queued   'Queued'    tone info      dot hollow
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { STATUS_PILL_STATUSES, StatusPill } from '../src/controls';
import type { StatusPillStatus } from '../src/controls';
import { SRC } from './primitiveSourceFixture';

function pillFor(status: StatusPillStatus): HTMLElement {
  const { container } = render(<StatusPill status={status} />);
  const pill = container.querySelector<HTMLElement>('[data-status]');
  if (pill === null) {
    throw new Error(
      `StatusPill status="${status}" rendered no element carrying data-status; the ` +
        'three channels AC2 needs are read off that element',
    );
  }
  return pill;
}

const dotOf = (pill: HTMLElement): HTMLElement | null => pill.querySelector('[data-pill-dot]');

describe('the closed vocabulary', () => {
  it('is exactly the six members the criterion names', () => {
    // The control for every iteration below: a tuple that silently lost a
    // member would make five assertions green and prove nothing about the
    // sixth.
    expect([...STATUS_PILL_STATUSES].sort()).toEqual([
      'errored',
      'fail',
      'pass',
      'queued',
      'running',
      'skipped',
    ]);
  });

  it('renders every member\'s word as text — never an icon alone', () => {
    // The word is the only channel a screen reader has: the dot is aria-hidden
    // because the word already names the state, and an icon-only variant would
    // silently remove the one channel that remains.
    const expected: Record<StatusPillStatus, string> = {
      pass: 'Pass',
      fail: 'Fail',
      errored: 'Errored',
      skipped: 'Skipped',
      running: 'Running',
      queued: 'Queued',
    };
    for (const status of STATUS_PILL_STATUSES) {
      const pill = pillFor(status);
      expect(pill.textContent?.trim()).toBe(expected[status]);
    }
  });

  it('gives every member a distinct word, so no two states read the same', () => {
    const words = STATUS_PILL_STATUSES.map((status) => pillFor(status).textContent?.trim());
    expect(new Set(words).size).toBe(STATUS_PILL_STATUSES.length);
  });

  it('tones every member from this kit\'s own four names', () => {
    const tones: Record<StatusPillStatus, string> = {
      pass: 'ok',
      fail: 'crit',
      errored: 'crit',
      skipped: 'neutral',
      running: 'info',
      queued: 'info',
    };
    for (const status of STATUS_PILL_STATUSES) {
      expect(pillFor(status).dataset.tone).toBe(tones[status]);
    }
  });
});

describe('skipped and errored do not look like pass', () => {
  /**
   * Asserted against each other rather than one at a time. "Skipped renders a
   * dashed border" is true of a pill that also renders pass with a dashed
   * border; the claim AC2 makes is a *difference*, so the comparison is the
   * test.
   */
  it('differs from pass in all three channels, for each of the two', () => {
    const pass = pillFor('pass');
    for (const status of ['skipped', 'errored'] as const) {
      const other = pillFor(status);
      expect(other.textContent).not.toBe(pass.textContent);
      expect(other.dataset.dot).not.toBe(pass.dataset.dot);
      // Skipped is neutral against pass's ok; errored is crit against it.
      expect(other.dataset.tone).not.toBe(pass.dataset.tone);
    }
  });

  it('keeps skipped and errored apart from each other as well', () => {
    const skipped = pillFor('skipped');
    const errored = pillFor('errored');
    expect(skipped.textContent).not.toBe(errored.textContent);
    expect(skipped.dataset.tone).not.toBe(errored.dataset.tone);
    expect(skipped.dataset.dot).not.toBe(errored.dataset.dot);
  });

  it('draws pass filled, errored hollow, and skipped with no dot at all', () => {
    expect(pillFor('pass').dataset.dot).toBe('filled');
    expect(pillFor('errored').dataset.dot).toBe('hollow');
    expect(pillFor('skipped').dataset.dot).toBe('none');
    expect(dotOf(pillFor('skipped'))).toBeNull();
    expect(dotOf(pillFor('pass'))).not.toBeNull();
  });

  it('hides the dot from the accessibility tree, in every member that has one', () => {
    for (const status of STATUS_PILL_STATUSES) {
      const dot = dotOf(pillFor(status));
      if (dot === null) continue;
      expect(dot).toHaveAttribute('aria-hidden', 'true');
    }
  });
});

describe('a pill is a label, not a live region', () => {
  it('writes no role and no aria-live, for any member', () => {
    // Forty of these in a list, each announcing itself, is a list nobody can
    // hear through. A surface whose pill changes under the operator's eye puts
    // the live region around the row.
    for (const status of STATUS_PILL_STATUSES) {
      const pill = pillFor(status);
      expect(pill).not.toHaveAttribute('role');
      expect(pill).not.toHaveAttribute('aria-live');
    }
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('the running pulse', () => {
  it('marks only the running member as pulsing', () => {
    for (const status of STATUS_PILL_STATUSES) {
      const dot = dotOf(pillFor(status));
      if (status === 'running') {
        expect(dot).toHaveAttribute('data-pulse', 'true');
      } else if (dot !== null) {
        expect(dot).not.toHaveAttribute('data-pulse');
      }
    }
  });

  it('stops the moment the member leaves running', () => {
    const { container, rerender } = render(<StatusPill status="running" />);
    expect(container.querySelector('[data-pulse]')).not.toBeNull();
    rerender(<StatusPill status="pass" />);
    expect(container.querySelector('[data-pulse]')).toBeNull();
  });

  it('is suppressed under prefers-reduced-motion by the same rule the Skeleton uses', () => {
    // Asserted against the sheet, because jsdom applies no media query from an
    // imported stylesheet. The rule already exists at controls.css:277 and
    // suppresses motion wholesale; the pulsing dot has to be inside it, or a
    // reader who asked for less motion gets less of the ones somebody
    // remembered.
    const sheet = readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');
    const reduced = sheet.slice(sheet.indexOf('@media (prefers-reduced-motion: reduce)'));
    expect(reduced).not.toBe('');
    const block = reduced.slice(0, reduced.indexOf('\n}\n') + 3);
    expect(block).toMatch(/data-pulse|le-pill__dot/);
  });
});

describe('the states ARE the enumeration', () => {
  it('takes no selected, disabled or empty prop', () => {
    // running is this primitive's loading state and errored is its error state
    // (D9). A `disabled` StatusPill would be a state about the control rather
    // than about the subject, and this primitive has no control.
    //
    function disabledPill() {
      // @ts-expect-error — `disabled` is not part of StatusPillProps.
      return <StatusPill status="pass" disabled />;
    }
    expect(disabledPill).toBeTypeOf('function');
  });
});
