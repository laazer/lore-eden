/**
 * AC3, first half — Empty requires a body and an action slot, not only a title.
 *
 * The enforcement is the **type**. A runtime check would make `body` optional in
 * practice: the caller compiles, ships, and discovers at render time that the
 * primitive refused — which is a worse outcome than the title-only empty state
 * this criterion exists to stop. So `body` is required with no default, a
 * title-only `Empty` does not compile, and the two assertions that prove it are
 * `@ts-expect-error` lines rather than `expect(() => render()).toThrow()`.
 *
 * `tsc --noEmit` over `src` AND `tests` is therefore part of this criterion's
 * proof, not a separate hygiene step: a `@ts-expect-error` on a line that
 * compiles is itself a typecheck failure, so these two assertions fail in both
 * directions.
 *
 * ## The one thing a type cannot carry
 *
 * `body: React.ReactNode` admits the empty string, and `<Empty title="x"
 * body="" />` satisfies every assertion here. That is accepted rather than
 * patched: narrowing the type to exclude `''` would exclude every legitimate
 * node as well, and a runtime check would reopen the hole above. The copy
 * standard — "would deleting this body lose information" — is a reviewer's, and
 * the gallery's own unknown-fixture state is the worked example of a body that
 * passes it.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Button, Empty } from '../src/controls';
import { SRC } from './primitiveSourceFixture';

describe('the required body', () => {
  it('does not compile without one', () => {
    // Type-level only, built inside a function nothing calls: the assertion is
    // `tsc --noEmit`'s. A runtime check would make `body` optional in practice,
    // which is the outcome this criterion rules out.
    function titleOnly() {
      // @ts-expect-error — `body` is required; a title-only Empty is the state
      // this primitive exists to replace.
      return <Empty title="No runs yet" />;
    }
    expect(titleOnly).toBeTypeOf('function');
  });

  it('does not compile with an optional-looking undefined either', () => {
    function undefinedBody() {
      // @ts-expect-error — `undefined` is not a body.
      return <Empty title="No runs yet" body={undefined} />;
    }
    expect(undefinedBody).toBeTypeOf('function');
  });

  it('renders the title and the body it was given', () => {
    render(
      <Empty
        title="No runs yet"
        body="A run appears here the first time a ticket enters a stage."
      />,
    );
    expect(screen.getByText('No runs yet')).toBeInTheDocument();
    expect(
      screen.getByText('A run appears here the first time a ticket enters a stage.'),
    ).toBeInTheDocument();
  });
});

describe('the action slot', () => {
  it('renders an action when there is one for the operator to take', () => {
    render(
      <Empty
        title="No tickets ready"
        body="A ticket becomes ready once its dependencies land."
        action={<Button consequence="Opens the backlog; nothing is created.">Open the backlog</Button>}
      />,
    );
    expect(screen.getByRole('button', { name: 'Open the backlog' })).toBeInTheDocument();
  });

  it('renders nothing where the action would be when there is none', () => {
    // The second of Empty's two states. Some emptinesses have no action the
    // operator can take, and a button that does nothing is worse than none.
    const { container } = render(
      <Empty title="No archived runs" body="Runs are archived after ninety days." />,
    );
    expect(container.querySelector('button')).toBeNull();
    expect(container.querySelector('a')).toBeNull();
    expect(container.querySelector('[data-empty-action]')).toBeNull();
  });
});

describe('what Empty says to a screen reader', () => {
  it('writes no role by default', () => {
    // A list that is empty on first paint is content, not news. Forty empty
    // states wrapped in live regions is the outcome a default role produces.
    const { container } = render(<Empty title="Nothing" body="Why there is nothing." />);
    expect(container.firstElementChild).not.toHaveAttribute('role');
  });

  it('passes role="status" through for a list that re-queries as the operator types', () => {
    // `.le-palette-empty` is the one of the four hand-rolled empty states that
    // should have it, and the pass-through is deliberate rather than
    // forgotten — the README says so, or a consumer wraps everything.
    render(<Empty role="status" title="No matches" body="Try a shorter query." />);
    expect(screen.getByRole('status')).toBeInTheDocument();
  });

  it('renders the eyebrow as text when given one, and omits it otherwise', () => {
    const { container, rerender } = render(
      <Empty eyebrow="Runs" title="None yet" body="They appear here." />,
    );
    expect(container.textContent).toContain('Runs');
    rerender(<Empty title="None yet" body="They appear here." />);
    expect(container.textContent).not.toContain('Runs');
  });
});

describe('the shape it adopts', () => {
  it('caps the body at the measure .pane-empty-hint already uses', () => {
    // 34ch is the existing number and consistency beats a fresh one. Read off
    // the sheet because jsdom computes no cascade from an imported stylesheet.
    const sheet = readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');
    const body = /\.le-empty__body[^{]*\{([^}]*)\}/.exec(sheet);
    expect(body).not.toBeNull();
    expect(body?.[1]).toMatch(/34ch/);
  });

  it('ships no default title and no default copy', () => {
    /**
     * A generic "Nothing here" is exactly the copy this primitive exists to
     * stop, and a default is how one arrives: the first caller in a hurry takes
     * it, and then every empty list in the product reads the same.
     *
     * Asserted against the source because a default is invisible at the call
     * site — the component renders, and the test that renders it passes.
     */
    const source = readFileSync(join(SRC, 'controls', 'display.tsx'), 'utf8');
    const signature = /function Empty\(([^)]*)\)/s.exec(source)?.[1] ?? '';
    expect(signature).not.toBe('');
    expect(signature).not.toMatch(/\btitle\s*=/);
    expect(signature).not.toMatch(/\bbody\s*=/);
  });
});
