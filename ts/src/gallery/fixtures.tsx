/**
 * Every primitive's applicable states, as data.
 *
 * A manifest rather than a page per primitive, because "every state is reachable
 * and labelled" is a statement about data: with pages only, a test could assert
 * the pages somebody remembered to write and nothing about the one somebody
 * forgot to route.
 *
 * **This list IS the state enumeration.** There is deliberately no second table
 * anywhere — not in a test, not in a document — because two lists of the same
 * thing is the drift the gallery exists to prevent. StatusPill's states are
 * derived from `STATUS_PILL_STATUSES` itself for the same reason: a seventh
 * member appears here the moment it exists.
 *
 * Nothing here fetches. Every fixture is a static import, so the gallery has no
 * loading state of its own and switching fixture repaints synchronously.
 */

import type { ReactNode } from 'react';

import {
  Badge,
  Button,
  Card,
  CountBadge,
  Empty,
  Item,
  Kbd,
  STATUS_PILL_STATUSES,
  Skeleton,
  StatusPill,
  TabView,
  UiColorPicker,
  uiColorPair,
} from '../controls';
import type { Tone } from '../controls';
import { ResizablePane } from '../panes';

/** One labelled state of one primitive. */
export interface GalleryState {
  /** The state's own name, rendered as the section's heading. */
  name: string;
  render: () => ReactNode;
}

export interface GalleryFixture {
  /** The `?fixture=` value. Lower case, url-safe. */
  id: string;
  /** The primitive's name, as a reader says it. */
  title: string;
  states: readonly GalleryState[];
}

/**
 * A loading state, with a voice.
 *
 * `Skeleton` is `aria-hidden`, so a loading section built out of Skeletons alone
 * is silence to a screen reader through every load in this kit. The REGION is the
 * subject: `aria-busy` on it, a visually-hidden word inside it, and the
 * rectangles within.
 */
function Loading({ children }: { children: ReactNode }): ReactNode {
  return (
    <div aria-busy="true">
      <span className="le-sr-only">Loading…</span>
      {children}
    </div>
  );
}

const TONES: readonly Tone[] = ['neutral', 'ok', 'info', 'warn', 'crit'];

const SAMPLE_TABS = [
  { key: 'overview', label: 'Overview', content: 'What this run did.' },
  { key: 'tasks', label: 'Tasks', count: { kind: 'count' as const, value: 9, total: 10 }, content: 'Nine of ten.' },
  { key: 'logs', label: 'Logs', count: { kind: 'count' as const, value: 0 }, content: 'Nothing logged yet.' },
  { key: 'raw', label: 'Raw', disabled: true, content: 'Unavailable on this run.' },
];

const cardFixture: GalleryFixture = {
  id: 'card',
  title: 'Card — the list-item surface',
  states: [
    { name: 'At rest', render: () => <Card>A run that finished on Tuesday.</Card> },
    {
      name: 'Hover (pointer only)',
      render: () => <Card onClick={() => undefined}>Hover me — the fill is --surface-2.</Card>,
    },
    {
      name: 'Selected',
      render: () => (
        <Card onClick={() => undefined} selected>
          Selected: a fill AND a 3px leading edge.
        </Card>
      ),
    },
    {
      name: 'Disabled',
      render: () => (
        <Card onClick={() => undefined} disabled>
          Disabled: announced, and it does not fire.
        </Card>
      ),
    },
    {
      name: 'Loading',
      render: () => (
        <Loading>
          <Card>
            <Skeleton height="1rem" />
            <Skeleton height="1rem" width="70%" />
            <Skeleton height="1rem" width="40%" />
          </Card>
        </Loading>
      ),
    },
  ],
};

const badgeFixture: GalleryFixture = {
  id: 'badge',
  title: 'Badge — the tinted pill (Tag, under the surveys’ name)',
  states: TONES.map((tone) => ({
    name: `Tone: ${tone}`,
    render: () => <Badge tone={tone}>{tone}</Badge>,
  })),
};

const statusPillFixture: GalleryFixture = {
  id: 'statuspill',
  title: 'StatusPill — the closed vocabulary',
  // Derived from the union, never retyped: six members, six states.
  states: STATUS_PILL_STATUSES.map((status) => ({
    name: `Status: ${status}`,
    render: () => <StatusPill status={status} />,
  })),
};

const countBadgeFixture: GalleryFixture = {
  id: 'countbadge',
  title: 'CountBadge — the number on a tab',
  states: [
    { name: 'An ordinary count', render: () => <CountBadge count={9} /> },
    // Zero renders as 0, dimmed. Hiding it makes "no items" and "no counter"
    // the same picture.
    { name: 'Zero, rendered rather than hidden', render: () => <CountBadge count={0} /> },
    // Where `min-inline-size: 2ch` and `tabular-nums` are visible at all.
    { name: 'Four digits, where the width reservation shows', render: () => <CountBadge count={1234} /> },
  ],
};

const kbdFixture: GalleryFixture = {
  id: 'kbd',
  title: 'Kbd — the keyboard chip',
  states: [
    { name: 'A single key', render: () => <Kbd>/</Kbd> },
    {
      name: 'A chord, which is the other width it must hold',
      render: () => (
        <>
          <Kbd>Cmd</Kbd> <Kbd>K</Kbd>
        </>
      ),
    },
  ],
};

const tabViewFixture: GalleryFixture = {
  id: 'tabview',
  title: 'TabView — the strip, with counts',
  states: [
    { name: 'A strip with a count and a ratio', render: () => <TabView tabs={SAMPLE_TABS} /> },
    {
      name: 'A strip of one',
      render: () => <TabView tabs={[{ key: 'only', label: 'Only', content: 'One tab.' }]} />,
    },
    {
      name: 'No tabs at all',
      render: () => (
        <TabView tabs={[]}>
          <Empty
            title="No tabs"
            body="A strip with nothing selectable renders its panel content instead."
          />
        </TabView>
      ),
    },
    {
      name: 'A count that is pending',
      render: () => (
        <Loading>
          <TabView
            tabs={[{ key: 'tasks', label: 'Tasks', count: { kind: 'pending' }, content: 'Counting.' }]}
          />
        </Loading>
      ),
    },
  ],
};

const emptyFixture: GalleryFixture = {
  id: 'empty',
  title: 'Empty — the empty state as a primitive',
  states: [
    {
      name: 'With an action',
      render: () => (
        <Empty
          eyebrow="Runs"
          title="No runs yet"
          body="A run appears here the first time a ticket enters a stage."
          action={
            <Button consequence="Opens the backlog; nothing is created and nothing is started.">
              Open the backlog
            </Button>
          }
        />
      ),
    },
    {
      name: 'Without one',
      render: () => (
        <Empty
          title="No archived runs"
          body="Runs are archived after ninety days. Nothing here needs doing."
        />
      ),
    },
  ],
};

const itemFixture: GalleryFixture = {
  id: 'item',
  title: 'Item — the list row',
  states: [
    {
      name: 'At rest',
      render: () => (
        <ul>
          <Item
            title="lor-extract-lore-56"
            href="#/?fixture=item"
            identity={<Badge>lore-eden</Badge>}
            badges={
              <>
                <StatusPill status="pass" />
                <Badge tone="info">feature</Badge>
              </>
            }
          />
        </ul>
      ),
    },
    {
      name: 'Selected',
      render: () => (
        <ul>
          <Item title="The row the operator is on" href="#/?fixture=item" selected />
        </ul>
      ),
    },
    {
      name: 'Disabled',
      render: () => (
        <ul>
          <Item title="A row whose action is off" onClick={() => undefined} disabled />
        </ul>
      ),
    },
    {
      name: 'Loading',
      render: () => (
        <Loading>
          <ul>
            <Item title={<Skeleton height="1rem" width="18ch" />} badges={<Skeleton height="1rem" width="8ch" />} />
          </ul>
        </Loading>
      ),
    },
  ],
};

const skeletonFixture: GalleryFixture = {
  id: 'skeleton',
  title: 'Skeleton — the placeholder',
  states: [
    { name: 'One bar', render: () => <Skeleton height="1rem" /> },
    {
      name: 'The three-row list form, which is the shape consumers copy',
      render: () => (
        <Loading>
          <Skeleton height="1rem" />
          <Skeleton height="1rem" width="70%" />
          <Skeleton height="1rem" width="40%" />
        </Loading>
      ),
    },
    {
      // ResizablePane's stand-in IS the three-row form, at the width the shared
      // resolver resolved — which is the point of AC10: the real view and this
      // placeholder paint identical geometry, so nothing moves at the handover.
      name: 'A pane’s pending stand-in, at the resolved width',
      render: () => <ResizablePane container={960} preference={{ size: 320, customized: true }} pending />,
    },
  ],
};

const buttonFixture: GalleryFixture = {
  id: 'button',
  title: 'Button — every action, with its consequence',
  states: [
    {
      name: 'Primary',
      render: () => (
        <Button consequence="Writes the draft; the previous version is kept in history.">Save</Button>
      ),
    },
    {
      name: 'Ghost',
      render: () => (
        <Button variant="ghost" consequence="Re-reads the registry; nothing is started or stopped.">
          Refresh
        </Button>
      ),
    },
    {
      name: 'Danger',
      render: () => (
        <Button
          variant="danger"
          consequence="Remove the worktree (un-merged work stays on its branch)."
        >
          Remove the worktree
        </Button>
      ),
    },
    {
      name: 'Disabled',
      render: () => (
        <Button disabled consequence="Cannot remove a worktree while its branch has un-merged work.">
          Remove the worktree
        </Button>
      ),
    },
    {
      // No `busy` prop: it is not in this ticket's criteria. The pattern is
      // disabled, plus a `.le-spinner` child, plus the caller's own aria-busy.
      name: 'Loading, which is the existing pattern rather than a prop',
      render: () => (
        <Loading>
          <Button disabled consequence="Stops the run; the container keeps its logs.">
            <span className="le-spinner" aria-hidden="true" /> Stopping…
          </Button>
        </Loading>
      ),
    },
  ],
};

/**
 * The UI colour pair grid — the half of the colour control that is NOT a free
 * plane.
 *
 * Here because the gallery is this repository's only place to mount a component
 * the kit publishes, and because the states worth looking at are the two a
 * reviewer cannot get from a test: a grid of measured pairs, each showing its
 * foreground as `Aa` on its own background with the ratio in its accessible
 * name, and the **refusal row** — a caller's swatch that cannot be read is
 * counted and named rather than silently dropped.
 *
 * The content picker (`ColorPicker`) is deliberately absent: it owns a pointer
 * gesture and a clipboard, neither of which a static fixture page exercises, and
 * the separation between the two is the point this page makes.
 */
const uiColorPickerFixture: GalleryFixture = {
  id: 'uicolorpicker',
  title: 'UI colour pairs',
  states: [
    {
      name: 'The default set, computed from the token table',
      render: () => <UiColorPicker onChange={() => undefined} />,
    },
    {
      name: 'Caller swatches, uncapped',
      render: () => (
        <UiColorPicker
          onChange={() => undefined}
          swatches={[
            uiColorPair('Ink on paper', '#000000', '#ffffff'),
            { name: 'Paper on ink', background: '#ffffff', foreground: '#000000' },
          ]}
        />
      ),
    },
    {
      // The state a console warning would have hidden: two of the three cannot
      // be read, so the grid renders one and says so above it.
      name: 'A refused swatch, counted and named',
      render: () => (
        <UiColorPicker
          onChange={() => undefined}
          swatches={[
            { name: 'Readable', background: '#000000', foreground: '#ffffff' },
            { name: 'Too close', background: '#777777', foreground: '#808080' },
            { name: 'Invisible', background: '#000000', foreground: 'rgba(255, 255, 255, 0)' },
          ]}
        />
      ),
    },
    {
      name: 'Nothing clears the floor',
      render: () => (
        <UiColorPicker
          onChange={() => undefined}
          swatches={[{ name: 'Too close', background: '#777777', foreground: '#808080' }]}
        />
      ),
    },
  ],
};

/** Every fixture, in the order the index lists them. */
export const GALLERY_FIXTURES: readonly GalleryFixture[] = [
  cardFixture,
  itemFixture,
  badgeFixture,
  statusPillFixture,
  countBadgeFixture,
  kbdFixture,
  tabViewFixture,
  emptyFixture,
  skeletonFixture,
  buttonFixture,
  uiColorPickerFixture,
];
