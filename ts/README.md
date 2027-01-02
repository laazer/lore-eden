# lore-eden (ts)

The UI kit: design tokens and theming, responsive breakpoints and window layout,
a pane/canvas layout system, and chat.

```bash
cd ts && npm install
```

## Public surface

`@lore-eden/ui` is consumed through **subpath exports**, one per area, so that a
consumer importing the pane system does not also download the chat. The list
lives in [`src/surface.ts`](src/surface.ts), and the `exports` map in
`package.json`, this table, and the tests that enforce both are derived from it.
Adding a directory under `src/` without classifying it there is a test failure.

Each subpath is tiered, and the tier is a statement about what importing it
costs you:

- a **primitive** takes no data dependency and performs no I/O. It renders,
  computes or holds state, and you can use it without owning a server.
- an **adapter** is public, but knows a wire format or an endpoint. It ships
  because applications want it, not because it is foundational. A test asserts
  that no primitive's build output reaches an adapter's, so the tier is
  enforced rather than conventional.
- an **internal** directory is the package's own plumbing. Exporting it would
  turn every helper inside it into something a consumer can pin, so it has no
  subpath at all.

**That is the admission rule for this shared location, and it has exactly one
home.** The sentences above are the prose; [`src/surface.ts`](src/surface.ts) is
the single enumeration that decides which directory is which, and the layering
gate reads its tiers from that file rather than restating them. There is no
second manifest — `.lore-eden-gates.json` carries no shared-versus-feature
directory list, and a test asserts it never gains one. A gate list that existed
in four places had already drifted once in this repository; a tier list is the
same mistake one layer over.

| Subpath | Tier | What it is |
| --- | --- | --- |
| `./tokens` | primitive | The token table, and the derived `vars` / `cssProperties` / `cssVar` views. |
| `./theme` | primitive | `ThemeProvider` and `useTheme` — modes, resolved values, spacing, breakpoints. |
| `./style` | primitive | The CSS-value layer: colour maths, length and shadow helpers. |
| `./flex` | primitive | Flex and stack primitives. |
| `./layout` | primitive | Breakpoints and the window-layout store. |
| `./panes` | primitive | The pane system: containers, headers, sizing, the pane registry. |
| `./surfaces` | primitive | The canvas surface the pane system is laid out on. |
| `./chat` | primitive | Chat primitives: composer, message list, thinking stream. |
| `./controls` | primitive | Form controls, small display pieces, feedback, tabs. |
| `./menus` | primitive | Context, overflow and search menus. |
| `./media` | primitive | File drop zone, gallery, video player. |
| `./shell` | primitive | App shell: nav rail, status bar, command palette. |
| `./nav` | primitive | Routing and checkpoint helpers. |
| `./hooks` | primitive | Small React hooks with no dependency on the rest of the kit. |
| `./observable` | primitive | A minimal observable, and the React bindings for it. |
| `./collections` | primitive | Collection helpers used by the list-shaped components. |
| `./query` | primitive | Async-result state: loading, data, error, as one value. |
| `./sockets` | adapter | Reconnecting WebSocket and event-stream transport. |
| `./instances` | adapter | `InstancesPanel` and its fetch client for the instances API router. |

The root `.` is **not** a barrel over the package: it resolves to `./tokens`
plus `./theme` and nothing else. Every other area is reached by its own
subpath. `src/util/` is internal — the package's own ids, errors and
formatting helpers — and has no subpath.

### The primitives are owned, not wrapped and not rented

Every primitive in here is **editable source in this repository**. There is no
facade over a third-party primitive set and no opaque dependency underneath one:
a primitive layer is strategic to own, so it is owned.

What is *not* strategic to author is unstyled behaviour — a focus trap, an
outside-dismiss, anchored positioning, a menu's keyboard model. Those live once,
in [`src/hooks/`](src/hooks), and a component that renders a dismissible overlay
**reaches them** rather than wiring its own `keydown`, `focus` or outside-click.
A test enumerates every `.tsx` that renders one and asserts it, in both
directions: an overlay reaching no shared hook is a finding, and so is one that
reaches a hook and wires a document listener beside it.

### Tokens: one value, one origin, one job

Every custom property under `src/` has a declared origin. `owned` is a literal
value in [`src/tokens/specs.ts`](src/tokens/specs.ts); `derived` is
`var(--host-x, <our fallback>)`, the hook a consumer may set — `--fs-root` is the
only one; `local` is declared and consumed inside a single stylesheet, `--lg-`
prefixed and never global. A bare `var()` naming none of the three is invalid at
computed-value time and is dropped with no console message, so a test matches
every reference to an origin.

Each entry also states its `job` and the jobs it may not do, and where a use is
forbidden for a measured reason it carries the number — `--faint` is 2.81:1 over
`--bg`, which is what makes "not for text that carries meaning" a fact rather
than a preference. No gate reads that prose: whether a sentence is *true* stays
a reviewer's judgement.

The six type steps hang off `--fs-root`, each flooring at the size it was drawn
at. A host that raises `--host-font-size` raises all six; a host that lowers it
changes nothing. `--fs-micro` at 10px is the floor for anything functional, and
no stylesheet here declares a size below it.

### The zero-importer allowlist

`gates/lore_eden_gates/primitive_census_allowlist.json`, in this repository
rather than in the published package, records every primitive this package publishes that nothing inside it imports,
measured at the commit that introduced the list. It exists because a primitive
nobody imports is not a primitive, it is a file — and the reason this one is not
empty is written in the record: **no product app exists in this repository
yet**, so a component published for an application to mount has nowhere to be
mounted.

The list **may only shrink**. The census gate fails when a new zero-importer
primitive appears without a consumer, and fails when the list grows — adding a
name instead of adding a consumer is the move it exists to refuse. Nothing is
deleted to satisfy it: an entry on the list is clean.

Stylesheets ship beside the JavaScript rather than inside it, so no consumer
configures a CSS transform. Import `@lore-eden/ui/styles.css` for everything,
or one `@lore-eden/ui/<area>.css` for an area you use.

### What you receive

Every subpath above is published three ways, so neither a bundler nor Jest's
default CommonJS runtime needs configuring for it: `dist/<area>.js` (ESM),
`dist/<area>.cjs` (CommonJS) and TypeScript declarations for both — `.d.ts`
for `import` and `.d.cts` for `require`, nested under a `types` condition that
precedes both runtime conditions in the `exports` map. The two declarations are
not a formality: `"type": "module"` makes a `.d.ts` here an ES-module
declaration, so a consumer compiling with `module: node16` and CommonJS output
needs the `.d.cts` or it cannot `require` the package at all. Areas whose
components import a
stylesheet also publish `dist/<area>.css`, and `dist/styles.css` aggregates
every one of them. The tarball carries `dist/` and nothing else: no
TypeScript source, and nothing under `src/`.

**No sourcemaps ship, and that is a decision rather than an oversight.** A map
carries the source it maps verbatim in `sourcesContent`, so shipping maps
would ship the whole of `src/` inside a tarball that otherwise does not carry
it. Nothing here debugs `dist/` — every test in this package imports `src` by
relative path — so a map would buy an installed consumer only the ability to
read our annotated source, which is a disclosure nobody chose. The reason is
written beside `sourcemap: false` in [`tsup.config.ts`](tsup.config.ts), and a
test over `npm pack --dry-run --json` fails if the setting is flipped.

```ts
import { tokens } from '@lore-eden/ui/tokens';
import { ContainerPane } from '@lore-eden/ui/panes';
import '@lore-eden/ui/styles.css';
```

The build-output tests read `dist/`. The suite builds it first whenever it is
missing or older than `src/`, so no separate build step is needed:

```bash
cd ts && npm test
```

## Tokens

Every token is defined once, as an entry carrying both its CSS custom-property
name and its value. The views callers use are derived from that entry:

```ts
import { tokens, vars, cssProperties, cssVar } from '@lore-eden/ui';

tokens.accent      // "#34d77f"          raw value
vars.accent        // "var(--accent)"    reference — follows the active theme
cssProperties      // { "--accent": … }  for injecting into a rule
cssVar('accent')   // "var(--accent)"    reference, for a token chosen at runtime
```

Prefer a **reference** when styling a component. A raw value is frozen at the
moment it was read; a reference resolves wherever it is used, so it follows the
theme without the component knowing there is one.

Category groupings (`colors`, `typography`, `spacing`, `radius`, `shadows`,
`motion`) carry values and are derived from the same table.

### Why one table

The source kept four hand-written lists that had to agree — the category
objects, the `var()` map, the injectable properties, and a `cssVar()` helper
that recomputed the name — and they had already drifted:

- `cssVar()` returned a different CSS name from the `cssVars` map for **9 of 54
  tokens**, every spacing stop among them, plus its own documented example.
  `cssVar('sp4')` produced `var(--sp4)`, which nothing defines, so any
  declaration using it was silently dropped.
- The theme object's colour list had lost `chrome2`, which existed everywhere
  else.

CSS names and values are carried over unchanged — they are the contract with any
stylesheet that references them. Only the duplication went.

## Theming

```tsx
import { ThemeProvider, useTheme } from '@lore-eden/ui';

<ThemeProvider mode="light">
  <App />
</ThemeProvider>
```

The provider does two things: injects the tokens as custom properties (a `:root`
block and a `:root[data-theme="light"]` block), and publishes the mode on a
context.

**Dark is the default.** Light is a sparse set of overrides on top of it, so a
token added to the table is inherited by light automatically rather than
silently going missing.

```tsx
const theme = useTheme();
theme.mode          // "light"
theme.values.bg     // the light value — resolved for the active mode
theme.vars.bg       // "var(--bg)"
theme.spacing(2)    // "8px"
theme.breakpoints.down('md')  // "@media (max-width: 959px)"
```

`useTheme()` follows the mode. In the source it was a singleton built from the
dark values that never learned the mode existed, so anything styled from a raw
theme value stayed dark in light mode while `var()` references switched — half a
component would change and half would not, which reads as a styling mistake
rather than a missing wire.

Outside a provider the hook returns the dark theme rather than throwing, so a
component rendered alone in a test or a story still has values.

### Scoped accent

```tsx
<ThemeProvider accentOverride="#ff0099">
  <Canvas />
</ThemeProvider>
```

Applies to a wrapper element, not `:root`, so one region carries its own accent
without disturbing the page.

## Tests

```bash
cd ts && npm test
```

They assert on the **resolved** custom properties in a real DOM, not on the
stylesheet string the provider injected — a stylesheet that is present but not
applying is exactly the failure a string assertion misses.


## Arrangements

Two ways to place panes, sharing one pane implementation.

**A split grid** — nested resizable splits, where a pane's size is a grow factor
rather than a stored pixel count. **A free canvas** — items placed anywhere, with
pan, zoom, and a z-order.

```tsx
import { FlexGridSurface, CanvasSurface } from '@lore-eden/ui/surfaces';
import { readGridTree } from '@lore-eden/ui/layout';

<FlexGridSurface
  tree={readGridTree(layout)}
  containers={layout.containers}
  edit={queue.edit}
  pickPrimitive={pick}
/>
```

Both are **controlled**: they take the layout and hand back edits. They do no
routing, hold no cache and know nothing about your backend — the versions this
came from read the view id from the router and their writes from a data-layer
hook, which is what made them impossible to reuse.

### Panes

A pane's contents are a *primitive*: a component registered against an id, which
a container stores. Arrangement code never names one, so adding a pane type is a
registration and no change to either surface.

```tsx
const notes = definePrimitive({
  id: 'notes',
  displayName: 'Notes',
  containerKind: 'panel',
  settingsFields: [{ kind: 'string', key: 'title', label: 'Title', default: 'Untitled' }],
  parseSettings: (s) => ({ title: String(s.title ?? 'Untitled') }),
  Component: ({ settings }) => <Notes {...settings} />,
});

new PrimitiveRegistry().register(notes);
```

Ids are resolved through a `Map`, never a plain-object lookup — a stored id is
text a user influenced, and `settings['__proto__']` on an object reaches
`Object.prototype`. Registering one id twice is refused rather than silently
replacing the first.

### Sizing by tier

A primitive is told how much room it has, as a **tier** rather than a pixel
count:

```tsx
const { tier, width, height } = usePaneSize();  // 'compact' | 'regular' | 'wide'
```

Exact numbers are published too — a chart or a virtualiser needs them — but the
layout decision is a tier, so the thresholds are chosen once instead of being
scattered as magic numbers through every pane.

Height counts. A pane 900px wide and 90px tall is `compact`: the constraint felt
there is vertical, and a primitive consulting only width would lay a comfortable
three-column card into a letterbox.

Before the first measurement the tier is `regular`, not `compact` — guessing
compact flashes every pane's dense layout on mount, and `regular` is the layout
most primitives are already written for, so the first frame looks like the steady
state. Where `ResizeObserver` does not exist the tier simply stays `regular`.

The tier is also a `data-pane-tier` attribute, so a pane can answer the easy
cases in its own stylesheet without re-rendering on every drag frame.

### Persisting

The surfaces do not persist; the host does. What the host should not have to
re-derive is the *ordering*, so that is here:

```ts
const queue = createLayoutQueue({
  read: () => cache.current,
  write: (layout) => api.save(layout),
  onWritten: (stored) => { cache.current = stored; cancelInFlightReads(); },
});
```

Four properties, each of which was a bug first:

- **The base is the newest layout, not one captured at click time.** The edit is
  a function called when the queue reaches it. A body composed at pointer-down
  reverts whatever the in-flight write was saving, and a backend that replaces
  the layout wholesale accepts it happily.
- **Writes to one layout are serialized.** Two edits against the same base both
  save, and the second discards the first.
- **A write carries its own identity.** One queue per layout, so a write issued
  against one view that lands after you opened another cannot write into it.
- **A stale read must not land on top of a write.** The queue cannot cancel the
  host's reads, so it announces each landed write through `onWritten` — cancel
  there. The revert is otherwise invisible: every layout involved is valid, and
  it is the *next* edit, composing from the reverted cache, that does the damage.

Pan and zoom are a separate path on purpose: they fire continuously while a
content edit may be in flight, and queueing them behind it makes the canvas feel
stuck.

### Slots

Three things the host supplies, because they are its decisions and not this
package's: the primitive **picker**, a pane's **settings editor**, and which
primitives the **registry** offers. Omit the settings slot and the settings
control does not appear — a button that opens nothing is a control that lies.


## Chat

A transcript and a composer, with three seams where the source had one product
hardcoded.

```tsx
<ChatMessages
  messages={messages}
  isThinking={session.isBusy}
  activeTurnId={session.activeTurnId}
  partRegistry={parts}
  renderAvatar={({ activity }) => <MyAvatar state={activity} />}
/>
<ChatComposer value={draft} onChange={setDraft} onSubmit={send} onStop={stop} />
```

### Streaming is a transport

Reasoning arrives while a turn runs, and every host does it differently — a
websocket, SSE, a poll, a generator in a test. Supply one:

```tsx
<ThinkingTransportContext.Provider value={{ subscribe: (turnId, onFrame) => … }}>
```

Frames are **whole transcripts, not deltas**, which is what lets a transport mix
a socket with a catch-up poll without the two agreeing on ordering. With no
transport the transcript renders settled messages and no live stream — a working
chat, not a broken one.

### Parts are a registry

A message can carry structured content beyond its text. The source had twenty
such parts, each a card for one of its own nouns; none of that travels, because
the parts *are* the product.

```tsx
new ChatPartRegistry()
  .register('diff', DiffCard)
  .setFallback(UnknownPartCard);
```

An unknown kind falls back rather than throwing: a transcript outlives the build
that wrote it, and a message naming a part this build dropped must still be
readable. Set a fallback — rendering nothing makes a message look like it said
less than it did.

One part shape ships: `{ kind: 'text', content }`. A transcript has to know what
a message *says* to preview it or fall back to it.

### The avatar is a slot

`renderAvatar` is told what the assistant is doing (`idle | thinking |
answering`). Omit it and the transcript is text, which reads perfectly well.

### The composer

Fully controlled — it holds no draft. `/` and `@` menus are driven through a
`ComposerCommands` binding carrying only what the menu needs; the source's
carried twenty-odd members, most of them one app's composer features. Those go
above the input through `renderAbove` instead.

The command path is consulted **before** the send gate, deliberately: a command
like "stop" has to work at exactly the moment an ordinary send is refused.


## Responding to the window

Two sizing systems ship, and they answer different questions. Picking the wrong
one gives you a component that ignores the constraint actually applying to it.

| | Measures | Stops | Use it for |
|---|---|---|---|
| `useScreenSize()` | the **window** | 6 (`xs`…`x2`) | page-level layout — chrome, columns, whether a sidebar exists |
| `usePaneSize()` | a **container** | 3 (`compact`/`regular`/`wide`) | a pane's own contents |

A pane 300px wide in a 4K window is cramped whatever the breakpoint says — only
the container measurement knows that. Equally, an app bar's height is a property
of the window, not of any one pane. Both are right; they are not alternatives.

### Per-size values

Any value can be given per breakpoint:

```tsx
const width = useFlexValue({ xs: '100%', md: '50%', xl: 320 });
```

Resolution searches **outward** from the active size — nearest defined in either
direction, narrower preferred at a tie — then `base`, then your fallback. Most
systems only cascade down, which leaves a value set for `xl` simply absent at
`xs`; searching outward means a partial config always resolves to something its
author actually wrote.

`base` is not a breakpoint. It is the value that applies at every size, and it
sits outside the size map so the outward search cannot reach it as a neighbour.

### Measured once per boundary, not per render

`useScreenSize` reads `window.innerWidth` when a resize **crosses a breakpoint**,
not on every render and not on every resize event. Reading layout in a render
path forces the browser to flush pending style work to answer it, and dragging a
window edge fires hundreds of events that change nobody's answer.

`screenSizeNow()` exists for imperative callers outside React, named so the live
read is obvious.

## Window layout

The regions an application reserves, and what stacks above what.

```tsx
const bar = useRegion('appBar');
<header style={regionStyle(bar)}>…</header>
```

A region is **named**, so a component asks where it belongs rather than deriving
a position, and its size can differ per breakpoint — the right-hand toolbar takes
33% of a narrow window and 35% of a wide one without anyone writing a media
query.

### The z-index ladder

```ts
LAYERS.notification  // 20000
LAYERS.appBar        // 18000
LAYERS.toolbar       // 14000
LAYERS.body          // 1
```

A named rung instead of a number at the call site. The alternative is what every
codebase without one accumulates: `z-index: 9999` beside `z-index: 10000` beside
`z-index: 999999`, each written by someone who could not see the others. The
thousand-wide gaps are deliberate — room to slot something in without
renumbering, and renumbering is the change that quietly reorders things nobody
was watching.

**This is not the canvas's z-order.** `layout/canvas` has a *free* stack a user
drags and reorders. This ladder is *fixed* application chrome that nothing
reorders at runtime.

**And "flex" here is not `FlexGridSurface`.** That surface's flex is the CSS grow
factor in a split grid; the flex here is breakpoints.

### Hidden is not zero-sized

A hidden region renders `display: none`; a zero-height one still holds an empty
box open. Collapsing the two leaves a gap with no visible cause.

## CSS values as data

`style/` turns the strings you would otherwise concatenate into values you can
compute with: lengths that know their unit, rectangles, structured border props,
anchoring, and colour.

```ts
import { styleUnit, makeBorderStyles, EasyColor, marginFromAnchor } from '@lore-eden/ui/style';

styleUnit('10%').mult(3).asString;              // '30%'
styleUnit('10px').plusU(styleUnit('5%'));       // throws UnitMismatchError
makeBorderStyles({ style: 'solid', weight: 2, topLeft: { radius: 4 } });
// { borderStyle: 'solid', borderWidth: '2px', borderTopLeftRadius: '4px' }
EasyColor.contrastingHex('#1e1e1e');            // '#ffffff'
marginFromAnchor('left');                       // left, vertically centred
```

### The unit check is the point

Adding a `%` to a `px` is a question with no answer. `plusU`/`minusU` throw
`UnitMismatchError` rather than pick one, because a layout that silently picks
one is wrong in a way nobody can see.

Scaling by a plain number — `mult`, `div` — always means something, so those
take numbers. There is no `multU`/`divU`: 100px × 2px is 200px², and a method
that returns it labelled `px` is lying.

### Parsing is a regex, not a search for unit names

Searching a string for `"em"` finds it inside `"2rem"`. That is how the source
parsed `2rem` as `NaN`, and why `rem` and `vw` could not be added to the list
without breaking `em` and `vh`. One regex has neither problem.

### Absent and unparseable are different

`unitNumber()` is `0`; `unitNumber('nonsense')` is `NaN`. "Nobody set this" and
"somebody set this to nonsense" want different reactions from the caller.

### Colour wraps tinycolor2, immutably

`EasyColor` is a thin wrapper over `tinycolor2` — ~15KB that already knows
every CSS colour format. Writing the conversions by hand instead landed two
silent off-by-ones against it, one of which turns on `Math.round(-25.5)` being
`-25` rather than `-26`. That is what a colour library is for.

`brighter` adds to each RGB channel and `darken` reduces HSL lightness — the
two are not inverses. The asymmetry is the library's, and it is what the
source's palette was tuned against.

The wrapper adds two things. It is **immutable**: `tinycolor2`'s `brighten` and
`darken` mutate the receiver and return it, so under a fluent API two callers
holding one colour change it under each other, and `darkenHex` leaves its input
darkened. And a colour it cannot parse is an **error**, not black — the library
answers an invalid colour with a valid-looking black, so a mistyped colour name
renders as though somebody chose it.

### Border properties come from a table

`borderTopLeftRadius` and `border-left-width` are spelled out, per side and per
corner, rather than assembled from fragments. An assembled name can be one no
browser knows — and React drops an unknown style property without a word, so
the failure is a border that quietly does not appear.

## Primitives

Pieces with no dependency on the rest of the kit, extracted because nothing in a
standard library or a common package does quite what they do.

### Observable — change channels, not events

A subscriber names the *kinds* of change it cares about and is called **once**
per emission, however many of those kinds the emission touched:

```ts
const off = doc.observeChangeTypes(render, ['title', 'body']);
```

`render` runs once when a change reports both. An emitter that fanned out per
channel would call it twice and leave the caller to dedupe — which is the work
this does. `'any'` hears everything, and subscribing returns its own
unsubscribe, so an inline arrow can be removed later.

`ObservableDict` makes each key its own channel, so a component can watch one
field without waking on every other write.

### The checkpoint stack is not browser history

Browser history is where you *came from*. A user who wandered through six
settings screens wants one gesture back to the document they were editing, not
six presses. Checkpoints are pushed deliberately, and `jump` skips any that
resolve to where you already are — two paths can be the same place (`/` and
`/home`), and returning to one you are standing on reads as a broken button.

It takes a `NavAdapter` — `{ currentPath, navigate }` — rather than calling a
router. The source called react-router v5's `useHistory`, removed in v6; a
shared library cannot pin its consumers to a router, let alone a superseded
major of one.

```tsx
const adapter = { currentPath: useLocation().pathname, navigate: useNavigate() };
<CheckpointProvider adapter={adapter}>…</CheckpointProvider>
```

### LruOrderedSetCache remembers two orders

Insertion order is what you read back; recency decides who gets evicted. A plain
LRU gives you eviction but shuffles the display, and an insertion-ordered set
gives you a stable display and no eviction policy. Open tabs and recent files
want both.

### Queried is a union, not a bag of booleans

After `if (result.isSuccess)` the data exists; before it there is nothing to
read. No optional chaining, no non-null assertion, no branch you forgot.
`fromQueryLike` adapts react-query, TanStack Query, SWR or a hand-rolled fetch
hook, because it reads only the flags they all agree on — nothing here imports a
query library.

### TabView keeps your place

The reconciliation is the point. Tabs are identified by key, so closing an
earlier tab does not slide the selection onto a different document, and adding
one selects it. `reconcileSelection` is exported and tested without a DOM.

### Hooks

`usePrevious`, `useEventListener`, `useThrottle`, `useMousePosition`,
`useHashRoute`, `usePersistedState`.

`useEventListener` keeps the handler in a ref, so passing an inline arrow — what
callers actually do — does not detach and reattach every render. `useThrottle`
is leading-edge and cancels on unmount. `useMousePosition` coalesces to one
update per animation frame; a mouse fires `mousemove` faster than React can
render, and a frame is the finest granularity anything visual can use.

### Route state in the hash

`useHashRoute()` returns `{ route, navigate }` over `location.hash` in the shape
`#/<segment>?<query>`; no router dependency, and the document path is never
touched. It is the only module in the kit that reads `window.location`: the
component that owns the route calls it and passes state down as props.

```tsx
const { route, navigate } = useHashRoute();
const ability = route.get('ability');            // decoded, or null
navigate(buildHash('abilities', [['ability', 'fire & ice']]));
```

`buildHash` encodes with `encodeURIComponent` rather than
`URLSearchParams.toString()`, which writes a space as `+` that the read side
would keep as a literal plus; values with spaces and reserved characters round
trip. Malformed percent-encoding reads as absent (`null`, or an empty segment),
never a `URIError`. `hashchange` re-renders consumers on Back and Forward, and
navigating to the current hash — compared in the browser's normalized form, so
`x y` and `x%20y` are the same — pushes no history entry. The source wrote the
segment unencoded, so `my section` read back as `my%20section` and `a?b` as the
segment `a`; each `/`-separated piece is now encoded.

### State that survives a reload

`usePersistedState(key, default, { serialize?, parse? })` is `useState` mirrored
to `localStorage`, JSON by default. A private window, a blocked or missing
store, a quota error or a value that will not parse all give the default, and
the state keeps working in memory. Only a set writes, so changing a default
still reaches users who never touched the setting; changing `key` reads the new
key rather than copying the old value over it — both differ from the source.
`usePersistedBoolean(key, default)` keeps the source's `"1"` / `"0"` encoding for
cut-over.

### Errors

`describeError(value)` narrows an unknown thrown value to a message, and
`asError(value)` to an `Error`. One helper rather than an `instanceof Error`
ternary at each call site, each copy free to disagree about what a thrown
non-`Error` should say. The organization gate enforces it.

## Controls

Buttons, inputs, a select, a switch, a checkbox, a field wrapper, tags, keycaps,
status dots, skeletons, a spinner, a toast and a colour picker.

```tsx
import { Field, TextInput, Button, Toast } from '@lore-eden/ui/controls';

<Field label="Email" error={problem}>
  <TextInput />
</Field>
<Button variant="primary" onClick={save}>Save</Button>
<Toast message="Saved" tone="ok" duration={4000} onDismiss={hide} />
```

### Dialog

`Dialog` is the shell every modal surface here is built out of, `ConfirmDialog`
included. The point of it is that **the chrome is already yours**: a consumer
writes layout and nothing else.

Three things the shell renders, which a consumer stylesheet must not:

- **The backdrop** — one scrim, `var(--scrim-tint)` over the page with
  `var(--scrim-backdrop)` behind it, and a light value that differs.
- **The elevation** — the panel's `var(--sh-float)`, the same lift a menu or a
  tooltip gets.
- **The pop-in** — entering on `var(--t-slow)`, leaving on `var(--t-med)`, both
  as `scale(.97)` plus opacity and never a translate, because the panel is
  centred by `transform`.

```tsx
<Dialog
  open={editing}
  title="Rename this pane"
  subtitle="Everyone sharing the board sees the new name."
  closeLabel="Close"
  wide
  footer={<><Button variant="ghost" onClick={close}>Cancel</Button><Button variant="primary" onClick={save}>Rename</Button></>}
  onDismiss={close}
>
  <TextInput value={name} onChange={rename} />
</Dialog>
```

Five things no prop turns off, because no prop for them exists: `role="dialog"`,
`aria-modal="true"`, `aria-labelledby` from `title`, the focus trap and Escape.
`onDismiss` is required — the shell never closes itself, it asks — and
`dismissOnBackdropClick` (default `true`) is the one dismissal you can switch
off. A backdrop press is read where the button went down, not where the click
landed, so a text selection dragged out of the panel does not discard what was
typed. The exit is a 200ms ghost: `aria-hidden`, `inert` and
`pointer-events: none`, with focus already back on the opener before its first
frame, and no ghost at all under `prefers-reduced-motion: reduce`.

#### The one-line consumer header

A stylesheet that styles a dialog panel opens with a header saying what it owns
and what the shell supplies. A pointer counts, and one line is enough:

```css
/* Layout only — the scrim material comes from the shared <Dialog> backdrop. See dialog.css. */
```

The gate behind it is `css_organization_check.py`'s four dialog-chrome rules,
which refuse a consumer's own `backdrop-filter`, a full-viewport background, an
`animation` on a dialog selector, and a dialog-panel sheet with no such header.
`ts/src/controls/dialog.css` is exempt from the first three by the
`css-org: dialog-chrome-owner` marker in its own header, never by its filename.

An overlay that genuinely needs a heavier sheet tints the shared value rather
than minting a second one:

```css
background: color-mix(in srgb, black 20%, var(--scrim-tint));
```

Never a fresh `rgba()`. Ten distinct black-alpha scrims across eleven overlays
is the measured cost of the other habit.

### A confirm step

`ConfirmDialog` is the confirm-before-it-changes-what-others-see step, with an
optional required reason. It holds focus while open and returns it to the opener
on close (`useDialogFocusTrap`), closes on Escape — only the innermost dialog's
(`useDialogDismiss`) — and while `busy` disables every control and ignores both
Escape and the backdrop, so one click is one action. Both hooks are exported for
dialogs of your own.

```tsx
<ConfirmDialog
  open={confirming}
  title="Discredit this learning?"
  reasonLabel="Reason (stored with the change)"
  confirmLabel="Discredit"
  danger
  busy={saving}
  onCancel={close}
  onConfirm={(reason) => save(reason)}
/>
```

### The source had no styling

This is the one extraction where the plan's premise turned out to be wrong. The
components were surveyed as "real, tested, Storybook-documented", and their
behaviour is — but they emit BEM-ish class names and **thirty of the thirty-four
have no definition in any stylesheet in that application.** They render as
unstyled browser defaults.

Their tests pass because they assert the class *string*:

```tsx
expect(btn).toHaveClass('btn--primary');   // a class nothing defines
```

So the behaviour came across and `controls.css` is new, written against the
tokens in `tokens/` — which is what makes these follow the theme without any
component reading a value. The tests here assert behaviour and accessibility;
none of them asserts a class name.

### What the components actually guarantee

- **`Button` defaults its type to `button`.** HTML defaults it to `submit`, so a
  button inside a form that omits it submits the form — a bug that presents as a
  routing problem.
- **`Field` wires its three parts together.** The control gets an id, the label
  points at it, and the hint is referenced by `aria-describedby`, so the guidance
  is read as part of the field. The source rendered the same three elements with
  none of those attributes.
- **`Switch` is `role="switch"`**, so a screen reader says "on/off" rather than
  "checked".
- **`Checkbox` links its label without needing an id**, by wrapping. The source
  required one and silently produced an unlinked label without it.
- **`StatusDot` is decoration unless given a label.** A bare coloured dot says
  nothing to anything that does not render colour.
- **`Toast` interrupts only for a problem** — `role="alert"` for warnings and
  failures, `role="status"` otherwise — and its timer does not restart when its
  parent re-renders.
- **Focus is restyled, never removed.** `outline: none` with no replacement is
  the commonest way a component library becomes unusable by keyboard.
- **Everything forwards a ref**, including `Checkbox`, which keeps one of its own
  for the indeterminate write.

### Colour

Two pickers, separated by **what the colour is for**, and the separation is a
type rather than a paragraph.

- **`ColorPicker` — content colour.** A saturation/value area, hue and alpha
  rails, a hex field, a swatch, caller swatches and a gradient direction
  selector. For a shape fill, a stroke, a gradient stop, an annotation: a colour
  nothing this kit typesets will sit on. From blobert's asset editor; the area's
  geometry from loremaker's `color_picker`.
- **`UiColorPicker` — UI colour.** A grid of measured `{name, background,
  foreground, ratio}` pairs. For a chip, a badge, a status fill — anything that
  will carry text.

A free area hands back one colour and leaves the component to guess the text on
it, and the guess is wrong somewhere in the plane by construction. So UI colour
is chosen from pairs instead, and there is **no tab, mode or conversion** from
the pair grid into the free area: a `UiColorPair` cannot be built out of a
background alone.

```tsx
import { ColorPicker, type ColorPickerValue } from '@lore-eden/ui/controls';

const [fill, setFill] = useState<ColorPickerValue>({ type: 'single', color: '34d77f' });
<ColorPicker label="Fill" value={fill} onChange={setFill} />
```

**The value is a discriminated union, and the mode is its tag.**

```ts
{ type: 'single', color }
{ type: 'gradient', colorA, colorB, direction }   // 'horizontal' | 'vertical' | 'radial'
```

`{ type: 'single', colorA }` does not typecheck. There is no separate `mode`
prop: the source took one beside the value and rendered a panel only when they
agreed, so pressing "Gradient" showed an empty picker until the parent built a
gradient itself. Here a tab emits a value of its mode — the one last seen there,
or one converted from the current colour; when the parent replaces the value
itself, that memory is dropped. `modes={['single']}` offers one mode and hides
the tabs. `modes` chooses the tabs, not the value: a value whose `type` is not
listed still renders in its own mode, with no tab for it. The area renders in
**single** mode: two gradient stops and one plane is a focus model nobody has
designed, so a stop still takes its hex by hand.

A colour is **six or eight** lowercase hex digits with no `#` — eight exactly
when it is translucent, so an opaque colour has one spelling and two equal
colours compare equal with `===`. **Alpha's unit is the byte**: the rail is
`min=0 max=255 step=1`, `hex8(rgb, byte)` writes it and `alphaOf` reads it back
unchanged for all 256 of them. A percentage is a label, never a stored value —
`0.5` becomes `80` becomes `0.50196…`, so a float round-trip is not one, and
`byteFromUnitAlpha` is the single place a library float crosses into the model.

`HexInput` lets a partial value through while the user types and settles it on
blur — to the hex the text is or plainly holds, or else to empty, which renders
as "No colour" — emitting only when that changes the value. A paste lands on the
value current when the clipboard answers, not the one from when Paste was
pressed. `ColorSwatch`, `DirectionSelector`, `HexInput` and `ColorArea` are
exported for rows of your own.

**The area's keyboard** is WAI-ARIA APG's slider table, on a labelled
`role="group"` holding two `role="slider"` thumbs — APG has no 2D-area pattern,
and its own worked colour picker is shaped this way. Arrows move one step,
`PageUp`/`PageDown` ten, `Home`/`End` reach the ends, and **`ArrowUp` means
brighter** even though the plane paints value on an inverted y. A modified arrow
is left to the browser, so `Meta+ArrowLeft` is still Back. `Escape` cancels a
drag and otherwise does nothing.

**Hex text helpers** — `normalizeHex` (strict, six digits), `findHexInText`
(recover one from CSS, JSON or a chat line), `sanitizeHex`, `hexForColorInput`
(strips alpha, because `<input type="color">` takes `#rrggbb` only),
`isHex6`/`isHex8`/`isHexColor`, `hex8`/`alphaOf`/`rgbHexOf`/`byteFromUnitAlpha`,
`copyHexToClipboard` and `readHexFromClipboard`. The source's paste path
stripped every non-hex character and kept whatever six were left, so a pasted
`12, 34, 56` became `#123456`. Recovery — on paste and on blur alike — now takes
only a `#rrggbb` or `#rrggbbaa` with no hex digit after it, or text that is
nothing but six or eight hex digits, optionally quoted: `rgb(12, 34, 56)`,
`#deadbeef00` and "a decade ago" give none. A whole text that *is* six or eight
hex digits is a colour, words included — `decade` and `deadbeef` both are, and
always were at six, because no parser tells them from `00ff00` without a
dictionary.

#### The UI pair, and the floor it has to clear

```tsx
import { UiColorPicker, defaultUiColorPairs, uiColorPair } from '@lore-eden/ui/controls';
import { UI_PAIR_CONTRAST_FLOOR, contrastRatio } from '@lore-eden/ui/style';

<UiColorPicker onChange={setAccent} />                       // the computed default set
<UiColorPicker onChange={setAccent} swatches={mine} minRatio={7} />
```

`uiColorPair(name, background, foreground, minRatio?)` is the **only** way to
get a `UiColorPair`: a module-private `unique symbol` brands the type, so an
object literal cannot satisfy it and a `ratio` cannot arrive without having been
measured. `UI_PAIR_CONTRAST_FLOOR` is **4.5** — WCAG 2.2 SC 1.4.3, AA, normal
text. Not 7:1: that is SC 1.4.6 (AAA), which this kit does not claim and which
this palette's light mode could not meet, topping out at 6.65:1. A call site
wanting AAA passes `minRatio={7}` and accepts a smaller set. The floor can be
raised and never lowered: `ratio < NaN` is `false`, so a malformed `minRatio` is
refused rather than quietly turning the floor off.

The constructor **throws**, with the cause named, because one absent value
cannot tell an alpha refusal from a contrast one:

- `ColorPairValueError` — the member is not a colour. `tinycolor` answers an
  unparseable colour with a valid-looking black, and `readability('garbage',
  '#ffffff')` is therefore **21** — so without this refusal the most broken
  input a caller can supply produces the most reassuring number the type can
  carry.
- `ColorPairAlphaError` — the member is translucent. `readability` cannot see
  alpha either: `rgba(255,255,255,0)` on black also measures **21**, and an
  invisible foreground would clear any floor. Every spelling is caught, because
  the check reads the parsed alpha rather than the string — including
  `rgba(0, 0, 0, 50%)`, which the library itself reads as opaque.
- `ColorPairContrastError` — below the floor, carrying the ratio it measured.

`contrastRatio(a, b)` lives once, in `style/color.ts`, and delegates to
`tinycolor.readability`: it is a policy wrapper, not a second implementation of
the formula. `contrastingColor()` (YIQ, black-or-white) answers a different
question and is untouched.

`defaultUiColorPairs(theme)` is `uiColorPairsFromTokens(resolveTokens(theme))`
and **nothing is written down**: the six accent and status fills are paired with
whichever of `--on-accent`/`--text` measures higher in that theme, and kept only
when that clears the floor. The same token takes a different foreground per
theme. A frozen table of "6 dark, 5 light" is how this ticket's own design
artifact came to carry a `--crit` value that was never in this repository, so
the set is derived on every call and a token value that moves takes it with it.

`UiColorPicker` builds every swatch input through that constructor — a finished
pair included, because a runtime cast gets past a compile-time brand and the
grid puts the ratio on screen as a measurement. Supplied swatches are
**uncapped**: a dropped swatch is a colour that silently does not exist. A
refusal is **counted and named** in a row above the grid — `2 of 8 swatches
dropped: below the 4.5:1 contrast floor.` — never a `console.warn` alone and
never an empty panel, and the surviving pairs still render. That row has no
dismiss and no retry on purpose: a sub-floor swatch is a defect in the caller's
code rather than a transient condition, so dismissing it would read as "all
clear" over an illegible palette and there is nowhere to send a person.

- **Styling is tokens only**, in `color.css`, over the kit's own `Button`,
  `TextInput` and `Field`. The source's was an object of literal hex, so it
  stayed dark in a light app. The gradients that *are* the colour space — the
  hue ramp, the plane's overlays, the alpha ramp — are set inline, because they
  are not the kit's palette and no token could hold them.
- **Empty renders as empty.** A swatch for `""` or a half-typed `fff` is a dashed
  outline, not black or white — either reads as a chosen colour. A translucent
  colour is drawn over a checkerboard, or it reads as an opaque one.
- **Nothing animates.** The point follows the pointer because it *is* the value,
  not because it is a transition.
- **Copy writes only a whole colour.** `onCopy(ok)` tells the host whether it
  reached the clipboard.
- **The eyedropper is a seam.** `eyedropper?: () => Promise<string | null>`
  renders its control only when supplied; this package references no
  `window.EyeDropper`. The adapter a caller writes owes two conversions — unwrap
  `.sRGBHex`, and turn a rejection into `null`, since the platform API rejects on
  cancel rather than resolving — and the prop's doc comment shows it.
- **One error row.** A paste or an eyedropper that produced no colour raises one
  inline row, never a bare `console.error`, and its recovery destination is the
  operating system's own colour dialog: a clipboard with no colour in it means
  the colour lives outside this app.
- **No image mode.** The source's cropped atlases against its own asset service;
  one here would take its source through a prop.

## Long-lived sockets

`chat/thinking.ts` defines a `ThinkingTransport` and ships nothing behind it,
which is right — a websocket URL belongs to a host. But every host filling that
seam needs reconnection with backoff and would write it, so `sockets/` offers
one. The chat components do not import it; a host with its own transport never
touches it.

```tsx
<ThinkingTransportContext.Provider
  value={createWebSocketThinkingTransport({
    url: (turnId) => `wss://host/turns/${turnId}/thinking`,
  })}
>
```

`ReconnectingSocket` owns only the lifecycle — opening, backing off, and the
difference between a drop and a close we asked for. Framing and meaning stay
with the caller, because those are the parts that actually differ between a
queue feed and a chat turn, and folding them in would trade one duplication for
a switch statement. `JsonSocket` is the no-subclass version.

Three details worth keeping:

- **Three states, not four.** An earlier client had an `error` that behaved
  identically to `closed` for every consumer, and an `error` that never cleared
  was how a dashboard got stuck.
- **`closed`, not `connecting`, through the backoff.** A caller showing a
  spinner through the wait shows nothing useful, and one that can fall back to
  polling must be told to start now rather than after the retry also fails.
- **A close we asked for is not reported as a drop.** Handlers are dropped
  before `close()`, or the caller reconnects — or starts polling — on its way
  out of the page.

The backoff resets when a connection *opens*, not when data arrives: a socket
nobody talks on would otherwise creep to the ceiling across quiet reconnects.

### Server-sent streams

A long-running command that writes progress and then finishes once is the
`EventSource` shape, and `openEventStream` is its wiring. The caller supplies
the URL and its own event names, split into **progress** events and
**terminal** ones; nothing about any host's paths or payloads is built in.

```ts
const dispose = openEventStream<{ log: { line: string } }, { done: { file: string }; error: { message: string } }>({
  url: `/api/run/stream?${params}`,
  progress: { log: (data) => append(typeof data === 'string' ? data : data.line) },
  terminal: { done: (data) => finished(data), error: (data) => failed(data) },
  onTransportError: () => failed('Connection lost'),
});
```

A payload that is a JSON object is parsed; anything else — text that is not
JSON, or JSON that is not an object (`42`, `true`, `null`, `[1]`) — reaches the
handler as its raw text rather than throwing. The declared payload type is a
declaration, not a check, so a handler sees `T | string`.

- **A terminal event fires exactly once and closes the stream.** A browser
  checks `readyState` before dispatching each queued event and before
  reporting a reconnect, so once closed it delivers neither a queued `log` nor
  the transport error for the server ending the connection it just finished
  on — a run that succeeded is not reported as failed. Disposing closes the
  stream the same way.
- **Listeners also check a `settled` flag after finish or dispose.** This is
  defence in depth, not a fix for browser behaviour: it covers polyfills and
  fakes that keep dispatching after `close()`, and handlers that re-enter.
- **A server event named `error` is not the transport's `error`.** The browser
  dispatches its transport error under that name too, with no data. The source
  parsed it as the server's event, so every dropped connection read as
  "Stream error" and its own "Connection lost" branch never ran.
- **Closed before the terminal handler runs**, so a handler that throws cannot
  leave the browser reconnecting to a stream that already finished.

It is deliberately **not** built on `ReconnectingSocket` and shares no policy
type with it. `ReconnectPolicy` is a client-side backoff; `EventSource`
reconnects by itself after a delay the *server* sets with `retry:`, so a shared
policy would be a setting this could accept and not honour. A dropped
connection is terminal by default, because a finishing stream whose server does
not resume from `Last-Event-ID` replays or restarts on reconnect; pass
`reconnect: true` to let the browser retry, and `onTransportError` then runs
only once it gives up.
