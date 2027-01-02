/**
 * AC1 and AC6 — the fixture gallery: every primitive's applicable states,
 * reachable from a URL and labelled with the state's own name.
 *
 * ## The gallery IS the state enumeration
 *
 * D16 settles the per-primitive state table and puts it **in the gallery**, so
 * there is no second list that can disagree with it. This file therefore
 * asserts the *properties* of that enumeration rather than restating it: every
 * fixture has at least one state, every state renders a heading carrying its
 * own name, no two states in a fixture share a name. A copy of D16's table
 * written here would be the drift it exists to prevent.
 *
 * Two exceptions, both deliberate. The **fixture set** is checked against the
 * nine primitives the ticket's own title names plus Button — that is the
 * ticket's enumeration, not a second state table. And StatusPill's states are
 * checked against `STATUS_PILL_STATUSES`, which is the union itself, so the
 * check is derived rather than restated.
 *
 * ## The manifest this suite pins
 *
 *     export interface GalleryState { name: string; render: () => ReactNode }
 *     export interface GalleryFixture {
 *       id: string;            // the ?fixture= value, lower-case
 *       title: string;         // the primitive's name, as a reader says it
 *       states: readonly GalleryState[];
 *     }
 *     export const GALLERY_FIXTURES: readonly GalleryFixture[]
 *     export function Gallery(): ReactElement
 *
 * A manifest rather than a page per primitive, because "every state is reachable
 * and labelled" is a statement about data: with pages only, this file could
 * assert the pages it knew to look for and nothing about the one somebody
 * forgot to route.
 *
 * ## Routing
 *
 * Through the kit's own `useHashRoute` — no second router. The URL shape is the
 * hook's: `#/<segment>?fixture=<id>`. No `fixture` renders the index (a bare URL
 * that silently picks one primitive teaches nothing about what else is there),
 * and a name matching nothing renders **Empty**, not an error — the gallery
 * performs no I/O, so a bad parameter is the only failure it has.
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { GALLERY_FIXTURES, Gallery } from '../src/gallery';
import type { GalleryFixture } from '../src/gallery';
import { STATUS_PILL_STATUSES } from '../src/controls';

/**
 * The nine the ticket's title names, plus Button, which D16's table includes.
 *
 * `uicolorpicker` added by lor-what-new-75: `ts_primitive_census_check.cjs`
 * refuses a primitive with no importer under `src`, and the allowlist it grades
 * against may only shrink — so a newly published component earns its place by
 * being mounted here, which `galleryContract.test.ts` records as what makes
 * Card, StatusPill, CountBadge, Empty and Item legal. The content picker is not
 * here: it owns a pointer gesture and a clipboard, which a static fixture page
 * does not exercise.
 */
const EXPECTED_FIXTURES = [
  'badge',
  'button',
  'card',
  'countbadge',
  'empty',
  'item',
  'kbd',
  'skeleton',
  'statuspill',
  'tabview',
  'uicolorpicker',
];

function openFixture(id?: string): void {
  window.location.hash = id === undefined ? '#/' : `#/?fixture=${id}`;
}

function renderAt(id?: string) {
  openFixture(id);
  return render(<Gallery />);
}

const fixture = (id: string): GalleryFixture => {
  const found = GALLERY_FIXTURES.find((entry) => entry.id === id);
  if (found === undefined) throw new Error(`no gallery fixture with id "${id}"`);
  return found;
};

afterEach(() => {
  window.location.hash = '';
});

describe('the manifest', () => {
  it('covers every primitive this ticket ships or touches', () => {
    expect(GALLERY_FIXTURES.map((entry) => entry.id).sort()).toEqual(EXPECTED_FIXTURES);
  });

  it('gives every fixture a url-safe id and a title a reader would say', () => {
    for (const entry of GALLERY_FIXTURES) {
      expect(entry.id).toMatch(/^[a-z0-9-]+$/);
      expect(entry.title.trim()).not.toBe('');
    }
    expect(new Set(GALLERY_FIXTURES.map((entry) => entry.id)).size).toBe(GALLERY_FIXTURES.length);
  });

  it('gives every fixture at least one named state, with no two the same', () => {
    // The control for every rendering assertion below: a fixture with no states
    // would make the "every state is labelled" loop vacuously green.
    for (const entry of GALLERY_FIXTURES) {
      expect(entry.states.length).toBeGreaterThan(0);
      const names = entry.states.map((state) => state.name);
      expect(names.every((name) => name.trim() !== '')).toBe(true);
      expect(new Set(names).size).toBe(names.length);
    }
  });

  it('enumerates StatusPill by its union, not by hand', () => {
    // Six members, six states. Derived from the union so a seventh member
    // appears here the moment it exists.
    expect(fixture('statuspill').states.length).toBe(STATUS_PILL_STATUSES.length);
  });

  it('gives CountBadge the two states that are easy to leave out', () => {
    // Zero, which must render rather than hide, and a four-digit value, which is
    // where `min-width: 2ch` and `tabular-nums` are visible at all.
    const names = fixture('countbadge').states.map((state) => state.name.toLowerCase());
    expect(names.some((name) => name.includes('zero'))).toBe(true);
    expect(names.some((name) => /four|1234|wide/.test(name))).toBe(true);
  });
});

describe('every state is reachable and labelled', () => {
  it('renders a heading carrying each state\'s own name, on every fixture page', () => {
    /**
     * AC1's mechanical half, over the whole manifest rather than over the
     * fixtures somebody remembered. A state in the manifest that the page does
     * not render — the usual way a state goes missing, by being added to the
     * list and not to the switch — fails here naming the fixture and the state.
     */
    for (const entry of GALLERY_FIXTURES) {
      const view = renderAt(entry.id);
      for (const state of entry.states) {
        expect(
          screen.queryByRole('heading', { name: state.name }),
          `${entry.id}: no heading for the state "${state.name}"`,
        ).not.toBeNull();
      }
      view.unmount();
    }
  });

  it('renders the fixture\'s own title as the page heading', () => {
    renderAt('card');
    expect(screen.getByRole('heading', { name: fixture('card').title })).toBeInTheDocument();
  });

  it('announces every loading state rather than showing a silent rectangle', () => {
    // Skeleton is aria-hidden, so a loading section built out of Skeletons
    // alone is silence to a screen reader through every load in this kit. The
    // region is the subject: aria-busy on it, a visually-hidden word inside it.
    for (const entry of GALLERY_FIXTURES) {
      const loading = entry.states.filter((state) => /loading|pending/i.test(state.name));
      if (loading.length === 0) continue;
      const view = renderAt(entry.id);
      for (const state of loading) {
        const heading = screen.getByRole('heading', { name: state.name });
        const section = heading.closest('section');
        expect(section, `${entry.id}: the "${state.name}" state is not in a section`).not.toBeNull();
        const busy = section?.querySelector('[aria-busy="true"]');
        expect(busy, `${entry.id}: the "${state.name}" state has no aria-busy region`).not.toBeNull();
        expect(within(busy as HTMLElement).getByText(/loading/i)).toBeInTheDocument();
      }
      view.unmount();
    }
  });
});

describe('the index', () => {
  it('is what a bare URL renders', () => {
    // Not the first primitive. A URL that silently picks one teaches nothing
    // about what else is there.
    renderAt();
    for (const entry of GALLERY_FIXTURES) {
      expect(screen.getByRole('link', { name: entry.title })).toBeInTheDocument();
    }
  });

  it('links each fixture to its own ?fixture= URL', () => {
    renderAt();
    for (const entry of GALLERY_FIXTURES) {
      const link = screen.getByRole('link', { name: entry.title });
      expect(link.getAttribute('href')).toContain(`fixture=${entry.id}`);
    }
  });
});

describe('the one failure the gallery has', () => {
  it('reports an unknown fixture as Empty, with a body and a way back', () => {
    /**
     * Reported as the EMPTY state, not dressed as an error: the gallery
     * performs no I/O and nothing failed — the operator typed a name that is
     * not there. This is also Empty's first consumer, so a defect in Empty is
     * visible to the person who opened the gallery to check Empty.
     */
    renderAt('nosuchthing');
    expect(screen.getByText('No fixture named that')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the fixture index' })).toBeInTheDocument();
    // A body that says what the parameter is, rather than a generic line that
    // would read the same on any empty list in the product.
    expect(document.body.textContent).toMatch(/\?fixture=/);
  });

  it('is not an error state, and is not announced as one', () => {
    renderAt('nosuchthing');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('switching fixture is a hashchange', () => {
  it('repaints on the event, with no fetch and nothing in flight', () => {
    // D18: every fixture is a static import, so there is no loading state for
    // the gallery itself and the switch is synchronous.
    renderAt('card');
    expect(screen.getByRole('heading', { name: fixture('card').title })).toBeInTheDocument();

    act(() => {
      window.location.hash = '#/?fixture=empty';
      fireEvent(window, new HashChangeEvent('hashchange'));
    });

    expect(screen.getByRole('heading', { name: fixture('empty').title })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: fixture('card').title })).toBeNull();
  });
});

describe('AC6 — what a consumer would otherwise build for itself', () => {
  it('exports the nine primitives from the kit', async () => {
    // lg-frontend-quality-536's cut-over is a change to the loregarden
    // repository and is tracked there; what this ticket can prove is that
    // everything it would consume is exported here.
    const controls = await import('../src/controls');
    for (const name of [
      'Card',
      'Badge',
      'Tag',
      'StatusPill',
      'CountBadge',
      'Kbd',
      'TabView',
      'Empty',
      'Item',
      'Skeleton',
    ]) {
      expect(controls, `@lore-eden/ui/controls does not export ${name}`).toHaveProperty(name);
    }
  });

  it('exports the arithmetic, not only the components', async () => {
    const style = await import('../src/style');
    expect(typeof style.resolvePlacement).toBe('function');
    expect(typeof style.resolvePaneSize).toBe('function');
  });

  it('exports the status triads as tokens a consumer can reach', async () => {
    const { cssProperties } = await import('../src/tokens');
    for (const status of ['ok', 'info', 'warn', 'crit']) {
      expect(cssProperties[`--${status}-soft`]).toBeDefined();
      expect(cssProperties[`--${status}-border`]).toBeDefined();
    }
  });
});
