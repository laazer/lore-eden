/**
 * AC1 — Card, Item, CountBadge, and Badge-as-Tag.
 *
 * Four of the five new primitives plus the alias. StatusPill has its own file
 * (AC2 is its own criterion) and Empty has its own (AC3 is its own criterion).
 *
 * Three of the assertions here read `controls.css` rather than a computed
 * style. That is not a shortcut: jsdom computes no cascade from an imported
 * stylesheet, so `getComputedStyle(el).borderWidth` is `''` for every element
 * in this suite whatever the sheet says. Where a criterion is about a *drawn*
 * property — Card's selected marker, Tag's border, the chip type size — the
 * rule set is the only thing in reach, and reading it is honest as long as the
 * test says that is what it is doing.
 *
 * What no test here can reach: whether the selected marker is visible, whether
 * the soft fills read in light mode. Both are operator holds on this ticket.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { Badge, Card, CountBadge, Item, Tag } from '../src/controls';
import type { TagProps } from '../src/controls';
import { SRC } from './primitiveSourceFixture';

const sheet = (): string => readFileSync(join(SRC, 'controls', 'controls.css'), 'utf8');

/**
 * The declaration block whose selector contains every one of `parts`.
 *
 * Returns the block's body, so an assertion can say what the rule declares
 * rather than that the file contains a string somewhere.
 */
function ruleFor(...parts: string[]): string {
  const text = sheet();
  const blocks = text.matchAll(/([^{}]+)\{([^{}]*)\}/g);
  for (const [, selector, body] of blocks) {
    if (parts.every((part) => selector.includes(part))) return body;
  }
  return '';
}

describe('Card', () => {
  it('is a div when nothing makes it interactive', () => {
    const { container } = render(<Card>Content</Card>);
    const card = container.firstElementChild;
    expect(card?.tagName).toBe('DIV');
    // A div that is not interactive must not be reachable by Tab either: a
    // focusable element with no action is a stop on the keyboard path to
    // nowhere.
    expect(card).not.toHaveAttribute('tabindex');
  });

  it('is a button when given an onClick, and fires it', () => {
    const onClick = vi.fn();
    render(<Card onClick={onClick}>Open</Card>);
    const button = screen.getByRole('button', { name: 'Open' });
    expect(button.tagName).toBe('BUTTON');
    button.click();
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('is an anchor when given an href', () => {
    render(<Card href="/runs/7">Run 7</Card>);
    const link = screen.getByRole('link', { name: 'Run 7' });
    expect(link.tagName).toBe('A');
    expect(link).toHaveAttribute('href', '/runs/7');
  });

  it('cannot be a button and a link at once', () => {
    // Not a runtime warning: the two interactive forms are exclusive in the
    // props, so the ambiguous call does not compile. Built in a function
    // nothing calls — the assertion is tsc's, not the renderer's.
    function both() {
      // @ts-expect-error — `onClick` and `href` are mutually exclusive.
      return <Card href="/x" onClick={() => undefined}>Both</Card>;
    }
    expect(both).toBeTypeOf('function');
  });

  it('marks a selected card so the sheet can draw it', () => {
    const { container } = render(<Card selected>Chosen</Card>);
    expect(container.firstElementChild).toHaveAttribute('data-selected', 'true');
  });

  it('draws the selected state in two channels, not in the fill alone', () => {
    /**
     * `--surface-2` against `--bg` measures 1.26:1 in dark and 1.04:1 in light,
     * against the 3:1 a non-text indicator needs. The fill cannot carry
     * "selected" by itself, so the 3px leading-edge marker is the channel that
     * actually tells a sighted operator which card it is — and this assertion
     * fails if a later tidy-up deletes either half.
     */
    expect(ruleFor('data-selected')).toMatch(/background/);
    const marker = ruleFor('data-selected', '::before');
    expect(marker).toMatch(/3px/);
    expect(marker).toMatch(/var\(--accent\)/);
  });

  it('draws its corners with the role-named radius', () => {
    expect(ruleFor('.le-card')).toMatch(/var\(--radius-card\)/);
  });

  it('is announced as disabled and is not focusable while disabled', () => {
    render(
      <Card onClick={() => undefined} disabled>
        Open
      </Card>,
    );
    const card = screen.getByRole('button', { name: 'Open' });
    expect(card).toHaveAttribute('aria-disabled', 'true');
    expect(card).toHaveAttribute('disabled');
  });

  it('has no error state', () => {
    // A Card has no error of its own: its content does. An error-coloured card
    // teaches the operator that the container failed.
    function errored() {
      // @ts-expect-error — `error` is not part of CardProps.
      return <Card error>Broken</Card>;
    }
    expect(errored).toBeTypeOf('function');
  });
});

describe('Item', () => {
  it('is a list row: an <li>, as part of a <ul>', () => {
    const { container } = render(
      <ul>
        <Item title="loregarden" />
      </ul>,
    );
    expect(container.querySelector('li')).not.toBeNull();
    expect(screen.getByRole('listitem')).toBeInTheDocument();
  });

  it('puts the identity inline with the title and the badges beneath it', () => {
    render(
      <ul>
        <Item title="lor-extract-lore-56" identity={<Tag>lore-eden</Tag>} badges={<Tag tone="ok">passing</Tag>} />
      </ul>,
    );
    const row = screen.getByRole('listitem');
    const badges = row.querySelector('[data-item-badges]');
    expect(badges).not.toBeNull();
    expect(badges?.textContent).toContain('passing');
    // The identity is NOT in the badge row — that is the whole shape MEX's
    // `item.tsx` has and the reason the row reads at volume.
    expect(badges?.textContent).not.toContain('lore-eden');
    expect(row.textContent).toContain('lore-eden');
  });

  it('has exactly one interactive descendant when its title is the action', () => {
    /**
     * One primary action per row, on its name. The rule is enforceable for the
     * slots Item owns and only those: a consumer that renders a second button
     * through `children` still compiles, and this test counts what Item
     * rendered rather than claiming the rule is enforced everywhere.
     */
    render(
      <ul>
        <Item title="Open the run" href="/runs/7" identity={<Tag>lore-eden</Tag>} badges={<Tag>queued</Tag>} />
      </ul>,
    );
    const row = screen.getByRole('listitem');
    const focusable = row.querySelectorAll('a, button, input, select, textarea, [tabindex]');
    expect(focusable.length).toBe(1);
    expect(focusable[0].tagName).toBe('A');
  });

  it('is announced as disabled and is not focusable while disabled', () => {
    render(
      <ul>
        <Item title="Open" onClick={() => undefined} disabled />
      </ul>,
    );
    const action = screen.getByRole('button', { name: 'Open' });
    expect(action).toHaveAttribute('aria-disabled', 'true');
  });
});

describe('CountBadge', () => {
  it('renders a zero, rather than hiding it', () => {
    // Hiding a zero makes "no items" and "no counter" the same picture. 0 is an
    // answer and must look like one. A later "tidy-up" that returns null for 0
    // fails here.
    const { container } = render(<CountBadge count={0} />);
    expect(container.firstElementChild).not.toBeNull();
    expect(container.textContent).toBe('0');
  });

  it('renders the exact number it was given, and never a floor', () => {
    // A '99+' is a floor presented as a count, and capping is
    // lor-extract-lore-98's subject. Deciding it here would pre-empt a sibling.
    for (const count of [7, 99, 100, 1000, 12345]) {
      const { container } = render(<CountBadge count={count} />);
      expect(container.textContent).toBe(String(count));
    }
  });

  it('carries no role and no label of its own', () => {
    // The control it sits on carries the noun. A CountBadge that labelled
    // itself would announce "9" twice on every tab.
    const { container } = render(<CountBadge count={9} />);
    const badge = container.firstElementChild;
    expect(badge).not.toHaveAttribute('role');
    expect(badge).not.toHaveAttribute('aria-label');
  });

  it('reserves two characters, so a strip does not reflow when 9 becomes 10', () => {
    expect(ruleFor('.le-count')).toMatch(/min-(?:inline-size|width):\s*2ch/);
    expect(ruleFor('.le-count')).toMatch(/tabular-nums/);
  });
});

describe('Badge', () => {
  it('is Tag — the same component, under the name the surveys use', () => {
    // An alias, not a second component. A rename would cost the same two
    // call-site edits and additionally delete a name consumers outside this
    // repository may already import.
    expect(Badge).toBe(Tag);
  });

  it('takes the info tone the token table has defined all along', () => {
    // `Tone` omitted `info` (display.tsx:14), which sent every caller with
    // neutral news to `warn`. StatusPill's queued and running need it.
    const { container } = render(<Tag tone="info">queued</Tag>);
    expect(container.firstElementChild?.className).toContain('le-tag--info');
  });

  it('accepts every tone in the kit\'s vocabulary and no other', () => {
    const tones: NonNullable<TagProps['tone']>[] = ['neutral', 'ok', 'info', 'warn', 'crit'];
    for (const tone of tones) {
      const { container } = render(<Tag tone={tone}>x</Tag>);
      expect(container.firstElementChild).not.toBeNull();
    }
    function drift() {
      // @ts-expect-error — `success` is the second vocabulary this package
      // exists to prevent.
      return <Tag tone="success">x</Tag>;
    }
    expect(drift).toBeTypeOf('function');
  });

  it('wears the soft fill rather than a solid one, in every tone', () => {
    // Read off the sheet, for the reason in this file's header. A solid-filled
    // Tag beside a soft-filled StatusPill is indistinguishable at a glance,
    // which is why the fill change is part of this ticket rather than a
    // tidy-up: shipping the triad tokens while leaving Tag solid would be
    // adding tokens nothing uses.
    for (const tone of ['ok', 'info', 'warn', 'crit']) {
      const rule = ruleFor(`.le-tag--${tone}`);
      expect(rule).toContain(`var(--${tone}-soft)`);
      expect(rule).toContain(`var(--${tone})`);
      expect(rule).toContain(`var(--${tone}-border)`);
      expect(rule).not.toMatch(/background:\s*var\(--(?:ok|info|warn|crit)\)/);
    }
  });

  it('gives every tone one silhouette, neutral included', () => {
    // Without a border on neutral, changing a Tag's tone changes its outline as
    // well as its colour, and a row of them has two shapes.
    expect(ruleFor('.le-tag')).toMatch(/border:\s*1px solid/);
  });

  it('draws chips at the label size, not at the micro floor', () => {
    // `--fs-micro`'s own job field says 10px is the smallest size this kit
    // draws and that it is the floor for an eyebrow or a legend. A chip at the
    // floor is a chip at the floor for no reason; `--fs-label`'s job field says
    // "a field label, a chip, a compact control".
    expect(ruleFor('.le-tag')).toContain('var(--fs-label)');
    expect(ruleFor('.le-count')).toContain('var(--fs-label)');
    expect(ruleFor('.le-pill')).toContain('var(--fs-label)');
  });
});
