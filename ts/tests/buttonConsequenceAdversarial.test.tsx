/**
 * AC3/AC5 adversarially — the consequence sentences and compositions
 * `buttonConsequence.test.tsx` does not send.
 *
 * That file proves the mechanism: a description, not a name; a hidden span, not
 * a `title`; one id per button. These are the four ways the mechanism is right
 * and the result is still wrong:
 *
 *   1. **The two channels diverging.** The sentence reaches the operator twice —
 *      through `aria-describedby` and through `attr(data-consequence)`. Nothing
 *      in the contract suite compares the two, so a component that truncates one
 *      of them, or writes the label into one and the consequence into the other,
 *      passes it. The sighted operator and the screen-reader operator then read
 *      different promises about what the button is about to do.
 *   2. **The empty sentence.** `consequence: string` with no `?` is satisfied by
 *      `''`, which is the loophole R10's required prop has exactly as `body: ''`
 *      is Empty's. A described-by pointing at an empty span is worse than no
 *      description: a screen reader announces the button and then a silence that
 *      the operator cannot tell from a dropped announcement.
 *   3. **Composition with `Field`.** `Field` wires its hint by cloning the child
 *      with `aria-describedby` (`display.tsx:63`) — it is a caller that sets the
 *      attribute without knowing Button already uses it. `inputs.tsx:60` records
 *      this exact failure for `aria-invalid`: "written as a bare attribute after
 *      the spread, the component's own value silently overwrote one a parent had
 *      set … both halves correct alone." The contract suite passes
 *      `aria-describedby` by hand, which is the same shape but not the same
 *      caller; this drives the kit's own composition.
 *   4. **The sentence CSS has to carry.** A consequence is prose, and prose
 *      contains quotes, parentheses and apostrophes — the Frame form the spec
 *      quotes has parentheses in it. `attr()` reads the attribute verbatim, so
 *      nothing need be escaped; a component that escapes or strips anyway
 *      shows the operator mangled copy, and only an awkward sentence reveals it.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Button, Field } from '../src/controls';

/** The Frame form the spec quotes, with every character prose actually has. */
const AWKWARD =
  'Remove the worktree (un-merged work stays on its branch) — "detached" heads included; it won\'t re-clone.';

const describedText = (button: HTMLElement): string => {
  const ids = (button.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean);
  return ids
    .map((id) => document.getElementById(id)?.textContent?.trim() ?? '')
    .filter((text) => text !== '')
    .join(' ');
};

describe('the two channels say the same thing', () => {
  it('carries the sentence verbatim in both, for a sentence with real punctuation', () => {
    render(<Button consequence={AWKWARD}>Remove</Button>);
    const button = screen.getByRole('button', { name: 'Remove' });
    expect(button).toHaveAttribute('data-consequence', AWKWARD);
    expect(describedText(button)).toBe(AWKWARD);
  });

  it('does not let the label leak into either channel', () => {
    // A migration that filled the 17 call sites with the label text satisfies
    // the compiler and empties the prop of meaning. The compiler cannot catch
    // it and neither can a reviewer at every later call site; this catches the
    // component doing it on the caller's behalf, which is the version that
    // would be everywhere at once.
    const sentence = 'Deletes the branch; the pull request stays open.';
    render(<Button consequence={sentence}>Delete</Button>);
    const button = screen.getByRole('button', { name: 'Delete' });
    // Both channels must be present before "not the label" means anything: an
    // absent attribute is also not the label.
    expect(button).toHaveAttribute('data-consequence', sentence);
    expect(describedText(button)).toBe(sentence);
  });

  it('keeps the accessible name to the label even when the consequence is long', () => {
    // The whole reason `title` was ruled out, re-asserted against the channel
    // that replaced it: a description element that is inside the button rather
    // than beside it becomes part of the name computation, which is the same
    // regression by a different route.
    render(
      <Button aria-label="Remove worktree" consequence={AWKWARD}>
        <span aria-hidden="true">x</span>
      </Button>,
    );
    const button = screen.getByRole('button', { name: 'Remove worktree' });
    // The description has to be there for the name assertion to be about
    // anything: a Button writing neither channel also has the right name.
    expect(button).toHaveAttribute('aria-describedby');
    expect(describedText(button)).toBe(AWKWARD);
    expect(button).toHaveAccessibleName('Remove worktree');
    expect(button.textContent ?? '').not.toContain('un-merged work');
  });
});

describe('the empty sentence', () => {
  it('never leaves a description pointing at nothing', () => {
    /**
     * `consequence=""` type-checks. What must not follow is an
     * `aria-describedby` resolving to an empty span: announced as the button,
     * then a pause the operator reads as a dropped word. Either the attribute is
     * not written, or it resolves to text — both are defensible, and this
     * asserts the one answer that is not.
     */
    render(<Button consequence="">Save</Button>);
    const button = screen.getByRole('button', { name: 'Save' });
    const ids = (button.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean);
    for (const id of ids) {
      expect(document.getElementById(id)?.textContent?.trim(), `${id} is empty`).not.toBe('');
    }
  });

  it('does not draw a tooltip with nothing in it', () => {
    // `.le-btn[data-consequence]::after` selects on presence, so an empty
    // attribute draws an empty box on hover: a visual artefact with no content
    // and no way for the operator to know it is not a loading state.
    const { container } = render(<Button consequence="">Save</Button>);
    const written = container.querySelector('[data-consequence]')?.getAttribute('data-consequence');
    expect(written === null || written === undefined || written !== '').toBe(true);
  });
});

describe('composition with the kit\'s own Field', () => {
  it('keeps both the hint and the consequence when Field wires a described-by', () => {
    /**
     * `Field` clones its child with `aria-describedby` set to its own message
     * id. If Button writes its attribute as a bare prop after the spread, the
     * hint is lost; if it writes the caller's and drops its own, the consequence
     * is. `inputs.tsx:60` names this failure in the kit's own words — both
     * halves correct alone.
     */
    render(
      <Field label="Worktree" hint="The branch is left alone.">
        <Button consequence="Removes the worktree; un-merged work stays on its branch.">
          Remove
        </Button>
      </Field>,
    );
    // Located by role alone, not by name. `Field` renders a `<label for>` and a
    // `<button>` is labelable, so the field's label becomes the button's
    // accessible name — which is `Field`'s own documented behaviour and predates
    // this ticket. The claim here is about the two DESCRIPTIONS surviving the
    // composition, and that is what is asserted below.
    const button = screen.getByRole('button');
    const text = describedText(button);
    expect(text).toContain('The branch is left alone.');
    expect(text).toContain('un-merged work stays on its branch');
  });
});

describe('two buttons with the same sentence', () => {
  it('describe themselves separately rather than sharing one span', () => {
    // Identical copy is the normal case for a repeated row action ("Stop this
    // instance"), and a component that derives its id from the sentence rather
    // than from `useId` produces duplicate ids across a list of forty — which is
    // invalid, and which makes `getElementById` return whichever came first.
    const { container } = render(
      <div>
        <Button consequence="Stops the instance; its port is released.">Stop</Button>
        <Button consequence="Stops the instance; its port is released.">Stop</Button>
      </div>,
    );
    const [first, second] = Array.from(container.querySelectorAll('button'));
    expect(first.getAttribute('aria-describedby')).not.toBe(second.getAttribute('aria-describedby'));

    const spans = container.querySelectorAll('[id]');
    const ids = Array.from(spans).map((el) => el.id);
    expect(new Set(ids).size, 'duplicate ids in one tree').toBe(ids.length);
  });

  it('still describes a button that is disabled', () => {
    // Why the action is unavailable is precisely what an operator needs from a
    // disabled control, and a describedby written only on the enabled branch is
    // a one-line way to lose it.
    render(
      <Button disabled consequence="Cannot remove a worktree with un-merged work.">
        Remove
      </Button>,
    );
    const button = screen.getByRole('button', { name: 'Remove' });
    expect(describedText(button)).toContain('un-merged work');
  });
});

describe('the hidden span is hidden, not removed', () => {
  it('stays inside the accessibility tree while being out of the picture', () => {
    // The pair of failures `.le-sr-only` sits between: `display: none` and
    // `visibility: hidden` remove the element from the tree, so the description
    // is announced by nothing; `aria-hidden` on it does the same. A clip-path
    // utility is the one that hides without silencing.
    render(<Button consequence={AWKWARD}>Remove</Button>);
    const button = screen.getByRole('button', { name: 'Remove' });
    const id = (button.getAttribute('aria-describedby') ?? '').split(/\s+/)[0];
    const span = document.getElementById(id);
    expect(span).not.toBeNull();
    expect(span).not.toHaveAttribute('aria-hidden');
    expect(span?.textContent?.trim()).toBe(AWKWARD);
    // Not `hidden`, and not the two inline declarations that would silence it;
    // the sheet's own clip-path rule is asserted by the contract suite.
    expect(span).not.toHaveAttribute('hidden');
    expect((span as HTMLElement).style.display).not.toBe('none');
    expect((span as HTMLElement).style.visibility).not.toBe('hidden');
  });
});
