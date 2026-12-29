/**
 * The fixture gallery: every primitive's states, each reachable from a URL.
 *
 * The signature move of this surface, and the only thing it does that is its
 * own: **every rendered state has its own address**. A defect in a primitive is
 * reported as a link rather than as a description. Everything else — the layout,
 * the navigation, the controls — is the kit's own, because an operator who has
 * learned this kit once must not relearn it per page.
 *
 * Routing is `useHashRoute`, the kit's own, with no second router. A bare URL
 * renders the INDEX rather than the first primitive: a URL that silently picks
 * one teaches nothing about what else is there.
 *
 * ## Its own five states
 *
 * Loading: none, stated out loud — every fixture is a static import and nothing
 * fetches. In flight: none; switching fixture is a `hashchange` and repaints
 * synchronously. Error: the gallery performs no I/O, so its one failure is a
 * `?fixture=` name that matches nothing — reported as the EMPTY state, not
 * dressed as an error, because nothing failed and the operator typed a name that
 * is not there. Keyboard: the index is a list of links reached by Tab, each
 * state block carries a visible heading, and inside the Tabs fixture the arrow
 * keys do what the tabs pattern says.
 *
 * That last one makes `Empty`'s first consumer the gallery itself — so if Empty
 * is wrong, the person who opened the gallery to check Empty is looking at the
 * defect.
 */

import type { ReactElement } from 'react';

import { Empty } from '../controls';
import { buildHash, useHashRoute } from '../hooks/useHashRoute';
import { GALLERY_FIXTURES } from './fixtures';
import type { GalleryFixture } from './fixtures';

/** The `?fixture=` URL for one fixture, or the index when `id` is null. */
export function fixtureHref(id: string | null): string {
  return buildHash('', id === null ? [] : [['fixture', id]]);
}

const INDEX_LINK = 'Open the fixture index';

function GalleryIndex(): ReactElement {
  return (
    <main>
      <h1>Primitive fixtures</h1>
      <p>
        Each link opens one primitive with every one of its states on a page, labelled with the
        state’s own name.
      </p>
      <ul>
        {GALLERY_FIXTURES.map((fixture) => (
          <li key={fixture.id}>
            <a href={fixtureHref(fixture.id)}>{fixture.title}</a>
          </li>
        ))}
      </ul>
    </main>
  );
}

function FixturePage({ fixture }: { fixture: GalleryFixture }): ReactElement {
  return (
    <main>
      <p>
        <a href={fixtureHref(null)}>{INDEX_LINK}</a>
      </p>
      <h1>{fixture.title}</h1>
      {fixture.states.map((state) => (
        <section key={state.name}>
          <h2>{state.name}</h2>
          {state.render()}
        </section>
      ))}
    </main>
  );
}

function UnknownFixture(): ReactElement {
  return (
    <main>
      <Empty
        title="No fixture named that"
        body="The gallery reads one parameter: ?fixture=<id>, where the id is the lower-case name of a primitive. The index lists every id there is."
        action={<a href={fixtureHref(null)}>{INDEX_LINK}</a>}
      />
    </main>
  );
}

export function Gallery(): ReactElement {
  const { route } = useHashRoute();
  const id = route.get('fixture');
  if (id === null || id === '') return <GalleryIndex />;
  const fixture = GALLERY_FIXTURES.find((entry) => entry.id === id);
  if (fixture === undefined) return <UnknownFixture />;
  return <FixturePage fixture={fixture} />;
}
