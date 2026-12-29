/**
 * AC1/AC2/AC3 adversarially — the five new primitives against this kit's own
 * conventions, and the prop combinations the contract suites render one at a
 * time.
 *
 * `displayPrimitives.test.tsx` renders each primitive in the states D16 lists.
 * Everything below is a defect that survives all of it:
 *
 *   1. **A `className` that replaces instead of merging.** Every shipped control
 *      in this kit composes through the same `classes()` helper
 *      (`inputs.tsx:24`, `display.tsx:15`), and the one whose `className`
 *      overwrites its own base class renders unstyled at exactly the call sites
 *      that pass one. `expect(el.className).toContain('le-card')` on a render
 *      with no `className` passes on that component, which is why the contract
 *      suite cannot see it.
 *   2. **A ref that is not forwarded.** `inputs.tsx`'s own header states the
 *      rule and the reason: "A component library that does not is one a caller
 *      cannot focus, measure, or scroll to, and the omission only surfaces once
 *      somebody needs it." A new primitive that breaks the rule breaks it
 *      silently; `ref` is simply ignored.
 *   3. **A falsy slot rendered as a slot.** `action={canOpen && <Button/>}` is
 *      how a conditional action is written, and `{action !== undefined && …}`
 *      renders an empty action row for it. The contract suite passes no
 *      `action` at all, which takes the other branch.
 *   4. **A falsy body treated as no body.** `body={0}` and `body={count}` where
 *      the count is zero: `{body && …}` drops them. AC3 makes `body` required,
 *      and a required prop that renders nothing for a legal value is the same
 *      defect the criterion exists to prevent, arriving from the other side.
 *   5. **`aria-disabled` without the behaviour.** `aria-disabled` tells a screen
 *      reader; it stops nothing. Item's contract test asserts the attribute and
 *      not the behaviour, and a `<button>` with `aria-disabled` and a live
 *      `onClick` fires on every mouse click — which is worse than no disabled
 *      state, because the operator was told it was off.
 *   6. **An `<a>` that cannot be disabled at all.** `disabled` is not an anchor
 *      attribute. A disabled link Card must stop being a link or stop being
 *      focusable; there is no third answer, and the contract suite only
 *      disables the button form.
 *
 * None of these assertions invents a requirement: each is either this kit's own
 * stated convention or the behavioural half of an attribute the contract suite
 * already pins.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import {
  Badge,
  Card,
  CountBadge,
  Empty,
  Item,
  STATUS_PILL_STATUSES,
  StatusPill,
  Tag,
} from '../src/controls';
import type { StatusPillStatus } from '../src/controls';

const CALLER_CLASS = 'consumer-owns-this';

/** What the caller's own class must never cost the component. */
function expectMerged(el: Element | null, base: string): void {
  expect(el, `nothing rendered for ${base}`).not.toBeNull();
  const names = (el as Element).className;
  expect(names, `${base} lost its own class`).toContain(base);
  expect(names, `${base} dropped the caller's class`).toContain(CALLER_CLASS);
}

describe("a caller's className is merged, never substituted", () => {
  it('keeps Card, Item, CountBadge and Empty on their own base classes', () => {
    const cases: [string, HTMLElement][] = [
      ['le-card', render(<Card className={CALLER_CLASS}>c</Card>).container],
      [
        'le-item',
        render(
          <ul>
            <Item className={CALLER_CLASS} title="t" />
          </ul>,
        ).container,
      ],
      ['le-count', render(<CountBadge className={CALLER_CLASS} count={3} />).container],
      ['le-empty', render(<Empty className={CALLER_CLASS} title="t" body="b" />).container],
    ];
    for (const [base, container] of cases) {
      expectMerged(container.querySelector(`.${base}`) ?? container.firstElementChild, base);
    }
  });

  it('keeps StatusPill on its own, for every member of the vocabulary', () => {
    // Per member, because a per-status class built by string concatenation is
    // the natural place for the caller's class to be dropped or doubled.
    for (const status of STATUS_PILL_STATUSES) {
      const { container } = render(<StatusPill status={status} className={CALLER_CLASS} />);
      const pill = container.querySelector<HTMLElement>('[data-status]');
      expect(pill?.className, status).toContain(CALLER_CLASS);
      expect(pill?.className, status).toContain('le-pill');
    }
  });

  it('keeps Badge on its own, now that its tone classes have changed', () => {
    const { container } = render(
      <Badge tone="info" className={CALLER_CLASS}>
        queued
      </Badge>,
    );
    expectMerged(container.firstElementChild, 'le-tag');
    expect(container.firstElementChild?.className).toContain('le-tag--info');
  });
});

describe('every new primitive forwards its ref and spreads what it was given', () => {
  it('forwards a ref, which is the rule inputs.tsx states and the reason it gives', () => {
    // Callback refs rather than `createRef`, so this file pins the forwarding
    // and not the element type each primitive chose to forward it to.
    const seen: Record<string, Element | null> = {};
    render(<Card ref={(el) => { seen.card = el; }}>c</Card>);
    render(<StatusPill ref={(el) => { seen.pill = el; }} status="pass" />);
    render(<CountBadge ref={(el) => { seen.count = el; }} count={1} />);
    render(<Empty ref={(el) => { seen.empty = el; }} title="t" body="b" />);

    for (const name of ['card', 'pill', 'count', 'empty']) {
      expect(seen[name], `${name} dropped its ref`).not.toBeUndefined();
      expect(seen[name], `${name} dropped its ref`).not.toBeNull();
    }
  });

  it('passes an id and a data attribute through to the element', () => {
    // The `{...rest}` spread every other control in this kit has. Without it a
    // consumer cannot label, target or test the primitive from outside.
    const { container } = render(<Card id="card-7" data-testid="card">c</Card>);
    const card = container.firstElementChild;
    expect(card).toHaveAttribute('id', 'card-7');
    expect(card).toHaveAttribute('data-testid', 'card');
  });
});

describe('a disabled row is disabled to the mouse as well as to the reader', () => {
  it('does not fire an Item action that it has announced as disabled', () => {
    /**
     * `aria-disabled` announces; it does not prevent. The contract suite
     * asserts the attribute, which a component sets in one line while leaving
     * `onClick` wired — so the operator is told the action is off and it
     * happens anyway. Of the two halves, this is the one that loses work.
     */
    const onClick = vi.fn();
    render(
      <ul>
        <Item title="Remove the worktree" onClick={onClick} disabled />
      </ul>,
    );
    screen.getByRole('button', { name: 'Remove the worktree' }).click();
    expect(onClick).not.toHaveBeenCalled();
  });

  it('does not fire a disabled Card either', () => {
    const onClick = vi.fn();
    render(
      <Card onClick={onClick} disabled>
        Open
      </Card>,
    );
    screen.getByRole('button', { name: 'Open' }).click();
    expect(onClick).not.toHaveBeenCalled();
  });

  it('stops a disabled link Card being a link, since an anchor cannot be disabled', () => {
    // `disabled` is not an attribute of `<a>`; a browser ignores it entirely. A
    // disabled link must lose its href or lose its tab stop — this asserts that
    // one of the two happened, because either is a defensible answer and
    // neither-of-the-two is a link that says it is off and navigates anyway.
    const { container } = render(
      <Card href="/runs/7" disabled>
        Run 7
      </Card>,
    );
    const card = container.firstElementChild as HTMLElement;
    expect(card).toHaveAttribute('aria-disabled', 'true');
    const stillReachable = card.hasAttribute('href') && card.getAttribute('tabindex') !== '-1';
    expect(stillReachable, 'a disabled link Card is still in the tab order and still navigates').toBe(
      false,
    );
  });

  it('keeps both selected channels on a card that is selected and disabled at once', () => {
    // The combination the state table lists as two rows and the component
    // renders as one element. A `disabled` branch that returns before the
    // selected markup loses the only indication of which row the operator was on.
    const { container } = render(
      <Card onClick={() => undefined} selected disabled>
        Chosen
      </Card>,
    );
    const card = container.firstElementChild;
    expect(card).toHaveAttribute('data-selected', 'true');
    expect(card).toHaveAttribute('aria-disabled', 'true');
  });
});

describe("Empty's slots, given the values a conditional expression produces", () => {
  it('renders no action row for an action that evaluated to false', () => {
    /**
     * `action={canOpen && <Button … />}` is how a conditional action is
     * written, and `false` is what it yields. A slot test written against
     * `undefined` takes the same branch as "no action at all" and misses this
     * one entirely — the operator gets an empty action row with its margin, and
     * the empty state reads as though its button failed to load.
     */
    for (const action of [false, null, undefined] as const) {
      const { container } = render(
        <Empty title="No archived runs" body="Runs are archived after ninety days." action={action} />,
      );
      expect(container.querySelector('[data-empty-action]'), String(action)).toBeNull();
      expect(container.querySelector('button'), String(action)).toBeNull();
    }
  });

  it('renders a body of 0, which is a body and not an absence', () => {
    // `{body && …}` drops `0` and `''` alike. AC3 made `body` required; a
    // required prop whose legal value renders nothing is that criterion failing
    // from the other direction, and the caller sees a title-only empty state.
    const { container } = render(<Empty title="Remaining" body={0} />);
    expect(container.textContent).toContain('0');
  });

  it('renders an eyebrow of 0 for the same reason', () => {
    const { container } = render(<Empty eyebrow={0} title="Remaining" body="b" />);
    expect(container.textContent).toContain('0');
  });
});

describe('StatusPill against the data a server actually sends', () => {
  it('renders identically every time it is asked, with no per-render identifier', () => {
    // Determinism, and the thing that breaks it: an id from `Math.random()` or
    // a counter, which makes the markup differ between two renders of the same
    // state and every snapshot of it a false positive.
    const once = render(<StatusPill status="running" />).container.innerHTML;
    const twice = render(<StatusPill status="running" />).container.innerHTML;
    expect(twice).toBe(once);
  });

  it('does not render a silent, wordless pill for a status outside the vocabulary', () => {
    /**
     * The union is closed at compile time; the value is not. A run record
     * deserialised from JSON carries whatever the producer wrote — `cancelled`,
     * `timed_out`, `""` — and a total `Record` lookup returns `undefined` for
     * it. The failure to prevent is the quiet one: a pill with a shape, a
     * radius and no word, which reads to a sighted operator as a state and to a
     * screen reader as nothing at all.
     *
     * Throwing is an acceptable answer and so is a visible fallback. Rendering
     * an empty pill is not, which is what this asserts and nothing more.
     */
    // The control first, outside the try: a StatusPill that cannot render at
    // all would otherwise be caught by the same `catch` and read as the loud
    // failure this test accepts.
    expect(render(<StatusPill status="pass" />).container.textContent?.trim()).toBe('Pass');

    for (const bogus of ['cancelled', '', 'PASS']) {
      let text: string | null = null;
      try {
        const { container } = render(<StatusPill status={bogus as StatusPillStatus} />);
        text = container.textContent;
      } catch {
        // A loud failure is a correct answer here: the kit's own
        // no-silent-failures rule prefers it to a blank pill.
        continue;
      }
      expect(text?.trim(), `status "${bogus}" rendered a wordless pill`).not.toBe('');
    }
  });
});

describe('a count that changes', () => {
  it('shows the new number rather than the one it first mounted with', () => {
    // A `useMemo` or a `useState` initialiser over `count` renders the first
    // value forever, and a tab strip whose counts never move is a strip nobody
    // notices is stale.
    const { container, rerender } = render(<CountBadge count={9} />);
    rerender(<CountBadge count={10} />);
    expect(container.textContent).toBe('10');
  });

  it('keeps Tag and Badge the same component after the tone change', () => {
    // Re-asserted here because the alias is the thing a later refactor breaks
    // first: a second component named Badge is what out_of_scope forbids, and
    // it compiles.
    expect(Badge).toBe(Tag);
  });
});
