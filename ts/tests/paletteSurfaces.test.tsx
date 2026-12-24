/**
 * The palette's sub-action strip, its five states, and the one piece of CSS it
 * is allowed to declare: spec 9f37e12b, R9 and R12 (D1–D13).
 *
 * Split out of `commandPalette.test.tsx`, which holds the interaction core
 * (R2, R3, R4–R8, R10, R11); the shared hosts and DOM helpers are in
 * `paletteFixture.tsx`. The same two rules apply here: roles over class names
 * except where an element has no role (the skeleton rows, the tag ceiling), and
 * assertions that fail for the right reason — AC9.1's two strips differ in NAME
 * and not merely in count, which is the case the spec's risk register names.
 *
 * The last describe reads the SOURCE stylesheet, never a rendered style. jsdom
 * computes no layout and resolves no custom properties, so whether the panel
 * actually stops sliding is visual-lane hold H1; what is assertable here is that
 * the override exists, carries its waiver with a reason, and that shell.css grew
 * nothing else the chrome gate forbids.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  CommandSource,
  PaletteRunContext,
  PaletteSubAction,
  PaletteSubject,
} from '../src/shell';
import {
  InlineHost,
  OverlayHost,
  ShortcutRegistry,
  accessibleName,
  activeOption,
  entry,
  hintRow,
  host,
  openFromButton,
  source,
  threeRows,
} from './paletteFixture';
import { REPO_ROOT } from './primitiveSourceFixture';

const FOCUSABLE = 'a[href], area[href], button, input, select, textarea, iframe, [tabindex]';

afterEach(() => {
  vi.useRealTimers();
});

/* --- R9: sub-actions derived from the subject ------------------------------ */

describe('sub-actions come from the entry’s subject (R9, criterion 9)', () => {
  const sources = (): CommandSource[] => [
    source('nav', [
      entry('coll', 'Weekly drops', { subject: { kind: 'collection', id: 'c1' } }),
      entry('table', 'Print queue', { subject: { kind: 'table', id: 't1' } }),
      entry('plain', 'About this app'),
    ]),
  ];

  const resolver = (subject: PaletteSubject): PaletteSubAction[] =>
    subject.kind === 'collection'
      ? [
          { id: 'open', label: 'Open', run: vi.fn() },
          { id: 'rename', label: 'Rename', run: vi.fn() },
          { id: 'duplicate', label: 'Duplicate', run: vi.fn() },
        ]
      : [
          { id: 'open', label: 'Open', run: vi.fn() },
          { id: 'export', label: 'Export CSV', run: vi.fn() },
        ];

  const stripNames = (): string[] =>
    within(screen.getByRole('toolbar'))
      .getAllByRole('button')
      .map((button) => accessibleName(button));

  it('AC9.1 offers DIFFERENT NAMES, not merely different counts, for two subject kinds', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();

    const collection = stripNames();
    expect(collection).toEqual(['Open', 'Rename', 'Duplicate']);

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    const table = stripNames();
    expect(table).toEqual(['Open', 'Export CSV']);

    // The guard against "they differ only because the counts differ": there is
    // a name in each set that is in neither the other set nor a prefix of it.
    expect(collection.filter((name) => !table.includes(name))).toContain('Rename');
    expect(table.filter((name) => !collection.includes(name))).toContain('Export CSV');
  });

  it('AC9.2 renders exactly one strip, on the active row, at any moment', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(1);
    expect(accessibleName(screen.getByRole('toolbar'))).toContain('Weekly drops');

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(1);
    expect(accessibleName(screen.getByRole('toolbar'))).toContain('Print queue');
  });

  it('AC9.2 renders no strip for an entry with no subject', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(accessibleName(activeOption(input)!)).toContain('About this app');
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(0);
  });

  it('AC9.2 renders no strip at all when the palette was given no resolver', () => {
    render(<OverlayHost sources={sources()} />);
    openFromButton();
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(0);
  });

  it('AC9.3 puts no focusable element inside any role=option element (S1)', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    openFromButton();
    const offenders = Array.from(host().querySelectorAll('[role="option"]')).flatMap((option) =>
      Array.from(option.querySelectorAll(FOCUSABLE)).map(
        (element) => `${element.tagName.toLowerCase()} inside ${accessibleName(option)}`,
      ),
    );
    // The listbox content model permits name-from-content only. This is the
    // assertion that keeps criteria 9 and 10 from both reading green while one
    // is false (spec S1, plan risk register).
    expect(offenders).toEqual([]);
  });

  it('AC9.3 keeps the strip inside the listbox, as a presentation row after the active option', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    openFromButton();
    const toolbar = screen.getByRole('toolbar');
    const strip = toolbar.closest('li');
    expect(strip, 'the strip must be a row of the listbox, not a sibling of the <ul>').toBeTruthy();
    expect(strip).toHaveAttribute('role', 'presentation');
    expect(strip!.parentElement).toBe(screen.getByRole('listbox'));
    expect(strip!.previousElementSibling).toBe(
      screen.getByRole('option', { name: /Weekly drops/ }),
    );
  });

  it('AC9.4 leaves the strip out of the arrow sequence: ArrowDown reaches the next OPTION', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(accessibleName(activeOption(input)!)).toContain('Print queue');
    expect(activeOption(input)).toHaveAttribute('role', 'option');
  });

  it('AC9.4 keeps the strip in the document tab order, after the input', () => {
    // jsdom does not move focus on a Tab keydown and this package has no
    // user-event, so "Tab lands on the first button" is asserted as the two
    // facts that make it true: the buttons are natively focusable with no
    // tabindex override, and they follow the input in document order.
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();
    const buttons = within(screen.getByRole('toolbar')).getAllByRole('button');
    for (const button of buttons) {
      expect(button.tagName).toBe('BUTTON');
      expect(button).not.toHaveAttribute('tabindex');
      expect(button).not.toBeDisabled();
      expect(input.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it('ArrowRight and ArrowLeft bind nothing (D6, overruling the plan’s drill-in)', () => {
    render(<OverlayHost sources={sources()} subActionsFor={resolver} />);
    const input = openFromButton();
    const before = input.getAttribute('aria-activedescendant');
    fireEvent.keyDown(input, { key: 'ArrowRight' });
    fireEvent.keyDown(input, { key: 'ArrowLeft' });
    expect(input.getAttribute('aria-activedescendant')).toBe(before);
    expect(host().querySelectorAll('[role="toolbar"]')).toHaveLength(1);
  });

  it('hands a sub-action the same run context the row’s own run gets', () => {
    const seen: PaletteRunContext[] = [];
    const resolveOne = (): PaletteSubAction[] => [
      { id: 'open', label: 'Open', run: (ctx) => seen.push(ctx) },
    ];
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('coll', 'Weekly drops', { subject: { kind: 'collection', id: 'c1' } })]),
        ]}
        subActionsFor={resolveOne}
      />,
    );
    openFromButton();
    fireEvent.click(within(screen.getByRole('toolbar')).getByRole('button', { name: 'Open' }));
    expect(seen).toEqual([{ openTarget: 'overlay' }]);
  });

  it('passes the resolver the subject AND the entry, so it can read both', () => {
    const calls: Array<[PaletteSubject, string]> = [];
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('coll', 'Weekly drops', { subject: { kind: 'collection', id: 'c1' } })]),
        ]}
        subActionsFor={(subject, forEntry) => {
          calls.push([subject, forEntry.id]);
          return [{ id: 'open', label: 'Open', run: vi.fn() }];
        }}
      />,
    );
    openFromButton();
    expect(calls[0][0]).toEqual({ kind: 'collection', id: 'c1' });
    expect(calls[0][1]).toBe('nav:coll');
  });
});

/* --- R12: the five states and the design decisions -------------------------- */

describe('design decisions D1–D13 (R12, criterion 12)', () => {
  it('AC12.1 (D1) names the overlay by its aria-label and renders no heading', () => {
    render(<OverlayHost sources={threeRows()} label="Commands" />);
    openFromButton();
    const dialog = screen.getByRole('dialog', { name: 'Commands' });
    expect(dialog.querySelectorAll('h1, h2, h3, h4, h5, h6')).toHaveLength(0);
    expect(dialog).toHaveAttribute('aria-label', 'Commands');
    expect(screen.getByRole('combobox')).toHaveAttribute('aria-label', 'Commands');
  });

  it('AC12.2 (D2) renders one listbox and at most three tags on a row', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(
      <OverlayHost
        sources={[
          source('nav', [
            entry('home', 'Home', { path: ['workspace', 'home'], description: 'The dashboard' }),
          ]),
        ]}
        registry={registry}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'home' } });
    expect(screen.getAllByRole('listbox')).toHaveLength(1);

    const row = screen.getByRole('option', { name: /Home/ });
    // No role on a tag, so the classes are the only handle; the claim is a
    // layout ceiling (D2), not an accessibility one.
    const tags = row.querySelectorAll('.le-palette-path, .le-palette-tag, .le-palette-keys');
    expect(tags.length).toBeLessThanOrEqual(3);
    expect(tags.length).toBeGreaterThan(0);
  });

  it('AC12.7 (D7) renders the hint row with the overlay copy, aria-hidden', () => {
    render(<OverlayHost sources={threeRows()} />);
    openFromButton();
    const hint = hintRow(host());
    expect(hint).toBeDefined();
    expect(hint).toHaveAttribute('aria-hidden', 'true');
    expect((hint!.textContent ?? '').replace(/\s+/g, ' ').trim()).toBe('↑↓ move · ↵ run · esc close');
  });

  it('AC12.7 (D7, D8) renders the inline copy inline: “open” and “clear”, not “run” and “close”', () => {
    render(<InlineHost sources={threeRows()} />);
    const hint = hintRow(host());
    expect(hint).toBeDefined();
    expect((hint!.textContent ?? '').replace(/\s+/g, ' ').trim()).toBe('↑↓ move · ↵ open · esc clear');
  });

  it('AC12.10 (D10) renders a pending source as its name plus three skeleton rows, everything else live', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('home', 'Home'), entry('library', 'Library')]),
          source('Tickets', [], { pending: true }),
        ]}
      />,
    );
    const input = openFromButton();
    // textContent, not getByText: the source name may sit in a heading that
    // wraps a span, and getByText would see both and throw on the ambiguity.
    expect(host().textContent).toContain('Tickets');
    // Skeleton renders an aria-hidden div with no role, so the class is the
    // only handle it has.
    expect(host().querySelectorAll('.le-skeleton')).toHaveLength(3);
    expect(host().textContent).not.toContain('Searching');
    expect(host().querySelectorAll('[role="progressbar"]')).toHaveLength(0);

    // The loaded rows are still the whole arrow sequence.
    expect(screen.getAllByRole('option')).toHaveLength(2);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(activeOption(input)).toBe(screen.getByRole('option', { name: /Home/ }));
    fireEvent.change(input, { target: { value: 'lib' } });
    expect((input as HTMLInputElement).value).toBe('lib');
  });

  it('AC12.11 (D11) renders a failed source as a notice with Retry, and nothing to dismiss it with', () => {
    const onRetry = vi.fn();
    const otherRetry = vi.fn();
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('home', 'Home')]),
          source('Tickets', [], { error: 'HTTP 503', onRetry }),
          source('Search', [], { error: 'HTTP 500', onRetry: otherRetry }),
        ]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'home' } });

    expect(host().textContent).toContain('Couldn’t load Tickets.');
    const retry = within(host()).getByRole('button', { name: 'Retry loading Tickets' });

    // No close control anywhere in the notice (D11: dismissing it leaves a
    // palette that looks complete and is not).
    const notice = retry.closest('li') ?? retry.parentElement!;
    expect(
      within(notice as HTMLElement)
        .getAllByRole('button')
        .map((button) => accessibleName(button)),
    ).toEqual(['Retry loading Tickets']);

    fireEvent.click(retry);
    expect(onRetry).toHaveBeenCalledOnce();
    expect(otherRetry).not.toHaveBeenCalled();
    // The query the operator typed survives the retry.
    expect((input as HTMLInputElement).value).toBe('home');
  });

  it('AC12.11 (D11) keeps the notice row out of the arrow sequence', () => {
    render(
      <OverlayHost
        sources={[
          source('nav', [entry('home', 'Home'), entry('library', 'Library')]),
          source('Tickets', [], { error: 'HTTP 503', onRetry: vi.fn() }),
        ]}
      />,
    );
    const input = openFromButton();
    const reachable = new Set<string>();
    for (let i = 0; i < 4; i += 1) {
      fireEvent.keyDown(input, { key: 'ArrowDown' });
      reachable.add(accessibleName(activeOption(input)!));
    }
    expect(Array.from(reachable).sort()).toEqual(['Home', 'Library']);
  });

  it('AC12.11 (D11) suppresses the empty state when every source failed or is pending', () => {
    render(
      <OverlayHost
        sources={[
          source('Tickets', [], { error: 'HTTP 503', onRetry: vi.fn() }),
          source('Search', [], { pending: true }),
        ]}
      />,
    );
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'git' } });
    // The palette must not say "no command matches" for commands it could not
    // look at.
    expect(screen.queryByText(/No command matches/)).toBeNull();
    expect(host().textContent).toContain('Couldn’t load Tickets.');
  });

  it('AC12.12 (D12) says what is missing and how to get a result, as a status, with no empty list box', () => {
    render(<OverlayHost sources={threeRows()} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'git' } });
    expect(screen.getByRole('status')).toHaveTextContent(
      'No command matches “git”. Clear the query to see every command.',
    );
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(screen.queryAllByRole('option')).toHaveLength(0);
  });

  it('AC12.12 (D12) reaches the empty state only once a source has loaded', () => {
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} />);
    const input = openFromButton();
    fireEvent.change(input, { target: { value: 'git' } });
    expect(screen.getByRole('status')).toBeInTheDocument();
  });
});

/* --- AC12.9: the stylesheet half of D9 -------------------------------------- */

describe('D9’s single motion override, read from the source sheet (R12, AC12.9)', () => {
  // A SOURCE claim, not a rendered one: jsdom computes no layout and resolves
  // no custom properties, so whether the panel actually stops sliding is
  // visual-lane hold H1. What is assertable here is that the override exists,
  // that it carries its waiver with a reason, and that shell.css grew nothing
  // else the chrome gate forbids.
  const SHEET = join(REPO_ROOT, 'ts/src/shell/shell.css');
  const sheet = (): string => readFileSync(SHEET, 'utf8');
  const DIALOG_SELECTOR = /\.[-\w]*(?:dialog|modal|overlay|sheet)[-\w]*/i;
  const WAIVER = 'css-org: allow-dialog-chrome';

  /** Selector/body pairs, with the comment that precedes each block. */
  function blocks(text: string): Array<{ selector: string; body: string; raw: string }> {
    const stripped = text.replace(/\/\*[\s\S]*?\*\//g, (match) => ' '.repeat(match.length));
    const raw = text.split('}');
    return stripped
      .split('}')
      .map((block, index) => {
        const brace = block.indexOf('{');
        if (brace === -1) return null;
        return {
          selector: block.slice(0, brace).trim(),
          body: block.slice(brace + 1),
          raw: raw[index] ?? '',
        };
      })
      .filter((block): block is { selector: string; body: string; raw: string } => block !== null);
  }

  it('declares the le-palette-in animation on the panel rule', () => {
    const panel = blocks(sheet()).find((block) => /\.le-dialog\.le-palette\b/.test(block.selector));
    expect(panel, 'the palette panel rule is gone from shell.css').toBeTruthy();
    expect(panel!.body).toMatch(/animation:\s*le-palette-in\s+var\(--t-slow\)\s+var\(--ease-out\)/);
  });

  it('carries the chrome waiver with a written reason, not a bare token', () => {
    const panel = blocks(sheet()).find((block) => /\.le-dialog\.le-palette\b/.test(block.selector));
    expect(panel!.raw).toContain(WAIVER);
    // A reason in parentheses after the token: the claim a reviewer checks.
    expect(panel!.raw).toMatch(/css-org: allow-dialog-chrome\s*\([^)]{20,}\)/);
  });

  it('defines the keyframe it names, on the panel’s own axis', () => {
    const text = sheet();
    expect(text).toMatch(/@keyframes\s+le-palette-in\s*\{/);
    const frame = text.slice(text.indexOf('@keyframes le-palette-in'));
    expect(frame).toMatch(/opacity:\s*0/);
    // translateX, NOT translate(-50%, -50%): correcting the inherited keyframe
    // is the whole reason this override exists (D9).
    expect(frame).toMatch(/transform:\s*translateX\(-50%\)\s*scale\(\.?0?\.?97\)/);
    expect(frame.slice(0, frame.indexOf('}') + 1)).not.toMatch(/translate\(\s*-50%\s*,/);
  });

  it('adds no backdrop-filter and no second animation on a dialog selector', () => {
    const text = sheet();
    expect(text).not.toMatch(/backdrop-filter\s*:/i);
    const animated = blocks(text)
      .filter((block) => DIALOG_SELECTOR.test(block.selector))
      .filter((block) => /\banimation(?:-name)?\s*:\s*(?!none)/i.test(block.body))
      .filter((block) => !block.raw.includes(WAIVER))
      .map((block) => block.selector);
    expect(animated).toEqual([]);
  });

  it('paints no full-viewport background: the scrim stays the chrome owner’s', () => {
    const offenders = blocks(sheet())
      .filter((block) => /position:\s*fixed/.test(block.body) && /inset:\s*0/.test(block.body))
      .filter((block) => /background(?:-color)?\s*:\s*(?!transparent|none)[^;}]+/i.test(block.body))
      .map((block) => block.selector);
    expect(offenders).toEqual([]);
    expect(sheet()).not.toMatch(/rgba\(\s*0\s*,\s*0\s*,\s*0\s*,/);
  });

  it('keeps the header pointing at controls/dialog.css (css_organization_check rule 4)', () => {
    // Unscoped by tree: shell.css passes rule 4 only because its header names
    // the owner. A rewrite that drops the pointer fails a gate that has nothing
    // to do with the palette (R-A9).
    const header = sheet().match(/^\s*\/\*([\s\S]*?)\*\//);
    expect(header).toBeTruthy();
    expect(header![1]).toContain('controls/dialog.css');
  });
});
