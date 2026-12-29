/**
 * Design tokens, defined once.
 *
 * Every token is one entry carrying its CSS custom-property name, its value,
 * where that value comes from, and what the token is and is not for. The four
 * views callers actually use — `tokens`, `cssVars`, `cssProperties`,
 * `cssVar()` — are derived from that entry rather than maintained beside it.
 *
 * That is the one structural change made during extraction, and it was not
 * cosmetic. The source kept those four as parallel hand-written lists, and they
 * had already disagreed: `cssVar()` returned a different CSS name from the
 * `cssVars` map for 9 of 54 tokens — every spacing stop among them, plus its
 * own documented example. `cssVar('sp4')` produced `var(--sp4)`, which is not
 * a variable anything defines, so the declaration using it was silently dropped.
 * Deriving the views makes that class of disagreement impossible to write.
 *
 * ## `origin` — where a value comes from
 *
 * Two origins here, and a third that deliberately lives outside this file:
 *
 * - `owned`   — a literal value we control. Every entry but one.
 * - `derived` — `var(--host-x, <our fallback>)`: the one hook a consumer is
 *               meant to reach in. `--fs-root` is the only one, and the
 *               fallback is what renders when nobody sets it.
 * - `local`   — declared and consumed inside a single stylesheet, `--lg-`
 *               prefixed, never global. `--lg-chat-avatar-gutter` and
 *               `--lg-chat-walker-size` are the two, and they stay in
 *               `ChatLook.css`. Dragging them in here to satisfy the origin
 *               rule is exactly what the third origin exists to prevent.
 *
 * A bare `var(--x)` naming nothing in any of the three is invalid at
 * computed-value time and is dropped, with no console message — which is how
 * `var(--bd)` sat in three surfaces rendering a transparent splitter and two
 * borders of `medium none currentcolor`.
 *
 * ## `job` and `notFor` — what a token is for, and what it is not
 *
 * Both are prose and **no gate reads them**: whether a sentence is true stays a
 * reviewer's judgement. What is mechanical is that both are present, that
 * neither restates the other, and that where a use is forbidden for a *measured*
 * reason the entry carries the number that makes the misuse a defect —
 * `--faint`'s 2.81:1 over `--bg` being the case that needs one.
 *
 * ## The type scale hangs off one root
 *
 * The six steps are `max(<floor>, calc(var(--fs-root) <offset>))`, so a host
 * that raises `--host-font-size` raises all six and a host that lowers it
 * changes nothing — the floors are the sizes the kit was drawn at. With no
 * `--host-font-size` set every step resolves to the exact absolute value it
 * held before the switch, which is what makes it a no-op rather than a restyle.
 *
 * CSS names are carried over unchanged: they are the contract with any
 * stylesheet that references them.
 */

/**
 * Where a token's value comes from.
 *
 * `local` is absent on purpose: a stylesheet-local property is not in this
 * table, and an enum member for it would invite one in.
 */
export type TokenOrigin = "owned" | "derived";

/** One token: the custom property it defines, its value, and what it is for. */
export interface TokenSpec {
  readonly css: string;
  readonly value: string;
  /** `owned` for a literal we control, `derived` for a `var(--host-x, …)` hook. */
  readonly origin: TokenOrigin;
  /** What this token is for, in a sentence. */
  readonly job: string;
  /** The jobs it may not do, with the figure that makes a misuse a defect. */
  readonly notFor: string;
}

const define = <K extends string>(specs: Record<K, TokenSpec>): Record<K, TokenSpec> => specs;

// ── Brand purple — chrome and canvas depth ────────────────────────────

const brandPurpleSpecs = define({
  purpleHeader: {
    css: "--purple-header",
    value: "#2c1d4b",
    origin: "owned",
    job: "The brand band behind a page header.",
    notFor: "Any surface that holds body text; pair it with --text only on chrome.",
  },
  purple900: {
    css: "--purple-900",
    value: "#1a1130",
    origin: "owned",
    job: "The deepest brand step, for chrome sitting under everything else.",
    notFor: "A content surface — use --bg, which is neutral and not branded.",
  },
  purple800: {
    css: "--purple-800",
    value: "#241a44",
    origin: "owned",
    job: "The brand step one above --purple-900, for a raised chrome element.",
    notFor: "A hover state on a neutral surface; that is --surface-2.",
  },
  canvasInk: {
    css: "--canvas-ink",
    value: "#141019",
    origin: "owned",
    job: "The infinite canvas behind positioned items.",
    notFor: "A pane or a card; a canvas reads as depth, a pane reads as a surface.",
  },
});

// ── Neutral surfaces — content and hub ────────────────────────────────

const surfacesSpecs = define({
  bg: {
    css: "--bg",
    value: "#18171d",
    origin: "owned",
    job: "The page behind every neutral surface.",
    notFor: "A card or a panel, which must be distinguishable from the page under it.",
  },
  bg2: {
    css: "--bg-2",
    value: "#1d1c23",
    origin: "owned",
    job: "A recessed region of the page — a well, a gutter, a track.",
    notFor: "Anything raised; a raised thing is --surface and carries a border.",
  },
  surface: {
    css: "--surface",
    value: "#242430",
    origin: "owned",
    job: "A card, a panel or a menu raised off the page.",
    notFor: "The page itself, and not a hover state — hover is --surface-2.",
  },
  surface2: {
    css: "--surface-2",
    value: "#2b2a37",
    origin: "owned",
    job: "The hover and selected step above --surface.",
    notFor: "A resting surface; two resting levels read as a rendering mistake.",
  },
  chrome: {
    css: "--chrome",
    value: "#1c1a27",
    origin: "owned",
    job: "Application chrome — the rail, the status bar, a pane header.",
    notFor: "Content. Chrome and content differing is how a reader tells them apart.",
  },
  chrome2: {
    css: "--chrome-2",
    value: "#1c1631",
    origin: "owned",
    job: "The brand-tinted chrome step, for chrome adjacent to the brand band.",
    notFor: "A neutral region; its purple cast is visible against --chrome.",
  },
});

// ── Lines ─────────────────────────────────────────────────────────────

const linesSpecs = define({
  border: {
    css: "--border",
    value: "rgba(139,123,216,.18)",
    origin: "owned",
    job: "Every resting border, divider and separator rule.",
    notFor: "Text or an icon: at .18 alpha it is a line, not a legible mark.",
  },
  border2: {
    css: "--border-2",
    value: "rgba(139,123,216,.32)",
    origin: "owned",
    job: "The emphasised border — hover, focus-within, or a selected edge.",
    notFor: "A focus ring, which is --accent so it reads as the one focused thing.",
  },
});

// ── Accent ────────────────────────────────────────────────────────────

const accentSpecs = define({
  accent: {
    css: "--accent",
    value: "#34d77f",
    origin: "owned",
    job: "The one action a surface wants, and the focus ring.",
    notFor: "Decoration. An accent on everything marks nothing.",
  },
  accentBright: {
    css: "--accent-bright",
    value: "#4ee592",
    origin: "owned",
    job: "The hover step above --accent, and a glow's own colour.",
    notFor: "A resting action; the resting step is --accent.",
  },
  accentDeep: {
    css: "--accent-deep",
    value: "#1f9d5a",
    origin: "owned",
    job: "The pressed step below --accent, and an accent border.",
    notFor: "Text on --bg: it is the darkest accent step and the least legible.",
  },
});

// ── Status semantics ──────────────────────────────────────────────────

const statusSpecs = define({
  ok: {
    css: "--ok",
    value: "#34d77f",
    origin: "owned",
    job: "A state that succeeded, is healthy, or is running normally.",
    notFor: "An action. It shares a value with --accent and means something else.",
  },
  info: {
    css: "--info",
    value: "#4b9bff",
    origin: "owned",
    job: "A state that is neutral news — queued, pending, informational.",
    notFor: "A link, which this kit draws with --accent and an underline.",
  },
  warn: {
    css: "--warn",
    value: "#f2b342",
    origin: "owned",
    job: "A state that needs attention but has not failed.",
    notFor: "A failure. A reader who cannot tell warn from crit acts on neither.",
  },
  crit: {
    css: "--crit",
    value: "#ff5a6a",
    origin: "owned",
    job: "A state that failed, blocked, or needs a person now.",
    notFor: "Emphasis of any kind; red that means nothing devalues red that does.",
  },
});

// ── The status triad ──────────────────────────────────────────────────
//
// A tinted pill is three values from one family: the word in `--<status>`, a
// soft fill under it, and a border around it. The fill mixes into `var(--bg)`
// rather than into `transparent` so it is OPAQUE — the text/fill ratio is then
// a fixed measured number instead of a function of whichever surface the pill
// landed on. Mixed into transparent, dark crit on a `--surface` card measures
// 4.35:1 and dark info 4.51:1, both at or under AA's 4.5:1 line for the 11.5px
// `--fs-label` a chip is drawn at.
//
// 12% rather than 14%: at 14% the deepened light crit lands on 4.50:1, inside
// rounding of the threshold. At 12% every pair clears 5.0:1.
//
// `origin` is `owned` for all eight. A `color-mix()` over our own token is a
// literal we control; `derived` is reserved for the `var(--host-x, …)` hook a
// consumer is meant to reach into.

// Written out rather than built by a helper: `css_organization_check.py` reads
// this table with a `css: "--x", value: "…"` regex to know which custom
// properties exist, so a computed value makes the token invisible to the gate
// and every `var()` naming it reads as undefined.
const statusTriadSpecs = define({
  okSoft: {
    css: "--ok-soft",
    value: "color-mix(in srgb, var(--ok) 12%, var(--bg))",
    origin: "owned",
    job: "The fill behind a chip or pill that reports success, with --ok as its text.",
    notFor:
      "Carrying the meaning on its own: the fill against --bg is under the 3:1 a " +
      "non-text indicator needs, and the pair only measures 5.07:1 because the word is --ok.",
  },
  okBorder: {
    css: "--ok-border",
    value: "color-mix(in srgb, var(--ok) 38%, var(--bg))",
    origin: "owned",
    job: "The outline around an --ok-soft chip, so every tone has one silhouette.",
    notFor: "A focus ring, which is --accent-bright at 2px and must not be tone-dependent.",
  },
  infoSoft: {
    css: "--info-soft",
    value: "color-mix(in srgb, var(--info) 12%, var(--bg))",
    origin: "owned",
    job: "The fill behind a chip reporting neutral news — queued, pending, running.",
    notFor:
      "A surface a reader reads a paragraph on: the --info pair measures 5.02:1, " +
      "which is a chip's ratio and not a page's.",
  },
  infoBorder: {
    css: "--info-border",
    value: "color-mix(in srgb, var(--info) 38%, var(--bg))",
    origin: "owned",
    job: "The outline around an --info-soft chip.",
    notFor: "A divider between rows, which is --border and carries no state.",
  },
  warnSoft: {
    css: "--warn-soft",
    value: "color-mix(in srgb, var(--warn) 12%, var(--bg))",
    origin: "owned",
    job: "The fill behind a chip that needs attention but has not failed.",
    notFor:
      "A chip whose text is --text rather than --warn: the measured 5.05:1 is the " +
      "pair, and swapping the text throws the number away.",
  },
  warnBorder: {
    css: "--warn-border",
    value: "color-mix(in srgb, var(--warn) 38%, var(--bg))",
    origin: "owned",
    job: "The outline around a --warn-soft chip.",
    notFor: "A warning's own glyph or rule, which needs the full --warn to read.",
  },
  critSoft: {
    css: "--crit-soft",
    value: "color-mix(in srgb, var(--crit) 12%, var(--bg))",
    origin: "owned",
    job: "The fill behind a chip reporting a failure or a block.",
    notFor:
      "A banner a person is meant to act on from across the room: at 5.02:1 with " +
      "--crit text it is a chip, and a chip is not an alarm.",
  },
  critBorder: {
    css: "--crit-border",
    value: "color-mix(in srgb, var(--crit) 38%, var(--bg))",
    origin: "owned",
    job: "The outline around a --crit-soft chip.",
    notFor: "An input's invalid border, which is the full --crit so it reads at a glance.",
  },
});

// ── Text ──────────────────────────────────────────────────────────────

const textSpecs = define({
  text: {
    css: "--text",
    value: "#ece9f7",
    origin: "owned",
    job: "Body text and anything a reader is meant to read.",
    notFor: "A border or a divider — it is 14.90:1 on --bg and reads as a bar.",
  },
  dim: {
    css: "--dim",
    value: "rgba(236,233,247,.56)",
    origin: "owned",
    job: "Secondary text: a caption, a timestamp, a supporting line.",
    notFor: "A long passage; at 5.42:1 on --bg it clears AA and still tires.",
  },
  faint: {
    css: "--faint",
    value: "rgba(236,233,247,.34)",
    origin: "owned",
    job: "A hint, a placeholder, or a disabled label nobody has to read.",
    notFor: "Text that carries meaning: it is 2.81:1 on --bg, under AA's 4.5:1 and under the 3:1 even large text needs.",
  },
  onAccent: {
    css: "--on-accent",
    value: "#0a0712",
    origin: "owned",
    job: "Text and icons drawn on an --accent fill.",
    notFor: "Anything on --bg; it is near-black and vanishes there.",
  },
});

// ── Typography ────────────────────────────────────────────────────────
//
// `--fs-root` is the only derived token in the table: it is the host's hook,
// and every step is computed from it. Each step floors at the absolute value it
// held before the switch, so a host that sets nothing renders byte-identically
// and a host that lowers the root changes nothing at all.
//
//   --fs-root     var(--host-font-size, 13.5px)
//   --fs-display  floor 34    offset +20.5
//   --fs-h1       floor 22    offset  +8.5
//   --fs-h2       floor 16    offset  +2.5
//   --fs-body     floor 13.5  offset     0
//   --fs-label    floor 11.5  offset  -2
//   --fs-micro    floor 10    offset  -3.5

const typographySpecs = define({
  fontUi: {
    css: "--font-ui",
    value: "'IBM Plex Sans', system-ui, sans-serif",
    origin: "owned",
    job: "Every interface string: labels, body copy, buttons, menus.",
    notFor: "A number a reader compares down a column; that is --font-mono.",
  },
  fontMono: {
    css: "--font-mono",
    value: "'JetBrains Mono', ui-monospace, monospace",
    origin: "owned",
    job: "Identifiers, shas, paths, logs and aligned figures.",
    notFor: "Prose. A monospaced sentence reads as output, not as writing.",
  },
  fontDisplay: {
    css: "--font-display",
    value: "'Fredoka', 'Sora', sans-serif",
    origin: "owned",
    job: "The product wordmark and a single display heading.",
    notFor: "Anything repeated; it is a voice, not a text face.",
  },
  fsRoot: {
    css: "--fs-root",
    value: "var(--host-font-size, 13.5px)",
    origin: "derived",
    job: "The one size a consumer may set, which every step is computed from.",
    notFor: "A declaration of its own — read a step, never the root directly.",
  },
  fsDisplay: {
    css: "--fs-display",
    value: "max(34px, calc(var(--fs-root) + 20.5px))",
    origin: "owned",
    job: "One display string per view — a wordmark or a landing title.",
    notFor: "A section heading, which is --fs-h1 and has no call sites to spare.",
  },
  fsH1: {
    css: "--fs-h1",
    value: "max(22px, calc(var(--fs-root) + 8.5px))",
    origin: "owned",
    job: "The title of a view or a dialog.",
    notFor: "A pane header: a pane is a region of a view, not a view.",
  },
  fsH2: {
    css: "--fs-h2",
    value: "max(16px, calc(var(--fs-root) + 2.5px))",
    origin: "owned",
    job: "A section heading inside a view, and a pane title.",
    notFor: "Emphasised body text, which is --fs-body at --fw-semi.",
  },
  fsBody: {
    css: "--fs-body",
    value: "max(13.5px, calc(var(--fs-root)))",
    origin: "owned",
    job: "Body text, control labels, menu rows — the default size.",
    notFor: "A dense table of figures, where --fs-label is the intended step.",
  },
  fsLabel: {
    css: "--fs-label",
    value: "max(11.5px, calc(var(--fs-root) - 2px))",
    origin: "owned",
    job: "A field label, a chip, a compact control, a table cell.",
    notFor: "A paragraph; below --fs-body a line of prose stops being read.",
  },
  fsMicro: {
    css: "--fs-micro",
    value: "max(10px, calc(var(--fs-root) - 3.5px))",
    origin: "owned",
    job: "The floor for anything functional: an eyebrow, a legend, a category.",
    notFor: "Anything below it — 10px is the smallest size this kit draws, so a declaration under it is a defect rather than a tighter variant.",
  },
  fwReg: {
    css: "--fw-reg",
    value: "400",
    origin: "owned",
    job: "The resting weight of all body text.",
    notFor: "A heading, which needs --fw-semi to separate from the text under it.",
  },
  fwMed: {
    css: "--fw-med",
    value: "500",
    origin: "owned",
    job: "A control label and a table header — one step of emphasis.",
    notFor: "A whole paragraph; emphasis everywhere is emphasis nowhere.",
  },
  fwSemi: {
    css: "--fw-semi",
    value: "600",
    origin: "owned",
    job: "Headings, and the one word in a row that carries it.",
    notFor: "Body copy at --fs-micro, where the weight closes the counters.",
  },
  fwBold: {
    css: "--fw-bold",
    value: "700",
    origin: "owned",
    job: "A numeric readout or a status word that has to be seen first.",
    notFor: "A heading — this kit's headings are --fw-semi, and both is shouting.",
  },
});

// ── Spacing — 4px base grid, 7 stops ──────────────────────────────────

const spacingSpecs = define({
  sp1: {
    css: "--sp-1",
    value: "4px",
    origin: "owned",
    job: "The gap between a label and the thing it labels.",
    notFor: "Padding inside a control, which needs --sp-2 to stay tappable.",
  },
  sp2: {
    css: "--sp-2",
    value: "8px",
    origin: "owned",
    job: "Padding inside a compact control, and the gap between siblings.",
    notFor: "The gap between two sections, which reads as one section at 8px.",
  },
  sp3: {
    css: "--sp-3",
    value: "12px",
    origin: "owned",
    job: "Padding inside a card or a pane body.",
    notFor: "A row gap inside a dense list; that is --sp-1 or --sp-2.",
  },
  sp4: {
    css: "--sp-4",
    value: "16px",
    origin: "owned",
    job: "The gap between two groups inside one surface.",
    notFor: "Padding inside a compact control, which it swallows entirely.",
  },
  sp5: {
    css: "--sp-5",
    value: "24px",
    origin: "owned",
    job: "The gap between two sections of a view.",
    notFor: "Anything inside a pane, where it costs a row of content.",
  },
  sp6: {
    css: "--sp-6",
    value: "32px",
    origin: "owned",
    job: "The outer margin of a full-width view.",
    notFor: "A pane, which can be 340px wide and has none to give.",
  },
  sp7: {
    css: "--sp-7",
    value: "48px",
    origin: "owned",
    job: "The vertical space around an empty state or a landing block.",
    notFor: "Any repeated element; at 48px a list becomes a scroll.",
  },
});

// ── Radius ────────────────────────────────────────────────────────────

const radiusSpecs = define({
  rSm: {
    css: "--r-sm",
    value: "6px",
    origin: "owned",
    job: "A chip, a tag, an inline badge.",
    notFor: "A dialog, where a small radius reads as an unstyled box.",
  },
  rMd: {
    css: "--r-md",
    value: "10px",
    origin: "owned",
    job: "Buttons, inputs and menu panels — the default radius.",
    notFor: "A pill control; a half-rounded pill reads as a rendering bug.",
  },
  rLg: {
    css: "--r-lg",
    value: "14px",
    origin: "owned",
    job: "A card, a pane shell, a surface that holds other surfaces.",
    notFor: "An input inside that card, which would echo the container's curve.",
  },
  rXl: {
    css: "--r-xl",
    value: "18px",
    origin: "owned",
    job: "A dialog or a sheet — the largest rounded container.",
    notFor: "Anything nested, where the curve no longer reads as the same shape.",
  },
  rPill: {
    css: "--r-pill",
    value: "999px",
    origin: "owned",
    job: "A toggle, a segmented control, a status pill.",
    notFor: "A rectangle taller than it is wide, which becomes a lozenge.",
  },
});

// ── Role-named radii ──────────────────────────────────────────────────
//
// Aliases, not new geometry. Each name is the role the scale's own `job` field
// already describes: `--r-lg` says "a card, a pane shell" and `--r-md` says
// "buttons, inputs and menu panels — the default radius", which is what
// `.le-btn` and `.le-input` already draw with. The role name lets a consumer
// ask "what radius is a card" without having to know which rung that is.
//
// `instances.css` draws its list row at `--r-md` rather than `--r-lg`. The role
// name makes that visible; correcting it is a visual change this table does not
// make.

const roleRadiusSpecs = define({
  radiusCard: {
    css: "--radius-card",
    value: "var(--r-lg)",
    origin: "owned",
    job: "The radius of a card, an Item row, or any list-item surface.",
    notFor: "A control inside that card, which echoes the container's curve.",
  },
  radiusControl: {
    css: "--radius-control",
    value: "var(--r-md)",
    origin: "owned",
    job: "The radius of a button, an input, a select or a menu panel.",
    notFor: "A pill, whose whole shape is the radius and which takes --r-pill.",
  },
});

// ── The sidebar namespace ─────────────────────────────────────────────
//
// Eight members, every one a value `src/shell/NavRail.tsx` and `shell.css`
// already hardcode. Nothing here is invented, which is why this is decidable
// rather than a guess. The namespace exists so a consumer can restyle its rail
// without overriding `--chrome` application-wide, which is the only thing it
// can do today.

const sidebarSpecs = define({
  sidebarBg: {
    css: "--sidebar-bg",
    value: "var(--chrome)",
    origin: "owned",
    job: "The rail's own background, behind every nav row.",
    notFor: "The page beside the rail, which is --bg and must read as content.",
  },
  sidebarBorder: {
    css: "--sidebar-border",
    value: "var(--border)",
    origin: "owned",
    job: "The rule separating the rail from the page it sits beside.",
    notFor: "A divider between nav rows; the rail separates by spacing, not rules.",
  },
  sidebarItemFg: {
    css: "--sidebar-item-fg",
    value: "var(--dim)",
    origin: "owned",
    job: "The label colour of a nav row that is not the current one.",
    notFor: "A row the operator is on, which takes --sidebar-item-fg-active.",
  },
  sidebarItemFgActive: {
    css: "--sidebar-item-fg-active",
    value: "var(--text)",
    origin: "owned",
    job: "The label colour of the nav row the operator is currently on.",
    notFor: "Every row at once, which would leave the selection unreadable.",
  },
  sidebarItemHover: {
    css: "--sidebar-item-hover",
    value: "var(--chrome-2)",
    origin: "owned",
    job: "The fill a nav row takes under the pointer.",
    notFor: "The selected row's fill, which the marker reinforces rather than replaces.",
  },
  sidebarMarker: {
    css: "--sidebar-marker",
    value: "var(--accent)",
    origin: "owned",
    job: "The leading-edge bar marking the nav row the operator is on.",
    notFor: "A hover indication; a marker that moves with the pointer means nothing.",
  },
  sidebarWidth: {
    css: "--sidebar-width",
    value: "200px",
    origin: "owned",
    job: "The rail's width once it is expanded and showing labels.",
    notFor: "A content pane, which is sized by resolvePaneSize and by its container.",
  },
  sidebarWidthCollapsed: {
    css: "--sidebar-width-collapsed",
    value: "72px",
    origin: "owned",
    job: "The rail's width while it shows icons alone.",
    notFor: "A hidden rail: at this width the rail is still there and still reachable.",
  },
});

// ── Shadows ───────────────────────────────────────────────────────────

const shadowsSpecs = define({
  shCard: {
    css: "--sh-card",
    value: "0 4px 16px -4px rgba(0,0,0,.5)",
    origin: "owned",
    job: "A card or a pane lifted one step off the page.",
    notFor: "A floating panel, which needs --sh-float to read as above the page.",
  },
  shFloat: {
    css: "--sh-float",
    value: "0 20px 54px -14px rgba(0,0,0,.66)",
    origin: "owned",
    job: "A menu, a dialog or a tooltip floating over the page.",
    notFor: "A resting card, where it reads as a panel that failed to close.",
  },
  glowAccent: {
    css: "--glow-accent",
    value: "0 0 18px -2px var(--accent)",
    origin: "owned",
    job: "The one element the operator is being pointed at right now.",
    notFor: "A focus ring; a glow is a state, a ring is where the keyboard is.",
  },
});

// ── Named elevation surfaces ──────────────────────────────────────────
//
// Three role names over values the kit already draws, so a consumer asking
// "what colour is a menu" does not have to know that a menu is `--surface`
// wearing `--sh-float`. A numbered scale (`--elevation-0..3`) was rejected: a
// number invites a fourth level nobody has drawn, and this kit has three.
//
// `--surface-floating` and `--surface-raised` resolve to the same value on
// purpose. The elevation IS the shadow; the surface colour is shared, and
// saying so in two names is more honest than inventing a fourth paint to make
// the scale look graduated.

const elevationSpecs = define({
  surfaceSunken: {
    css: "--surface-sunken",
    value: "var(--bg-2)",
    origin: "owned",
    job: "A well below the page: an input's field, a code block, a track.",
    notFor: "A panel laid over the page, which reads as raised rather than cut in.",
  },
  surfaceRaised: {
    css: "--surface-raised",
    value: "var(--surface)",
    origin: "owned",
    job: "A card or a pane sitting on the page, with --sh-card under it.",
    notFor: "A menu or a dialog, which float and take --surface-floating.",
  },
  surfaceFloating: {
    css: "--surface-floating",
    value: "var(--surface)",
    origin: "owned",
    job: "A menu, a tooltip or a dialog panel, lifted by --sh-float.",
    notFor: "A card in a list, which is raised rather than floating over anything.",
  },
});

// ── Motion ────────────────────────────────────────────────────────────
//
// Motion explains a change of state; it never decorates. Durations by job:
//   --t-fast  hover, press, tooltip
//   --t-med   toggle, dropdown, toast entering
//   --t-slow  modal or panel entering (an operator UI goes no slower)
// An exit runs one step faster than its entrance (a modal leaves at --t-med,
// a toast at --t-fast): the reader has already seen what is going away.
// A list staggers by --t-stagger per item and finishes within about 500ms.
// Animate transform and opacity only, never a layout property. Under
// `prefers-reduced-motion: reduce`, slides and springs become a short fade or
// a held frame and loops stop.

const motionSpecs = define({
  easeOut: {
    css: "--ease-out",
    value: "cubic-bezier(.4, 0, .2, 1)",
    origin: "owned",
    job: "Anything entering or changing: it decelerates into its resting place.",
    notFor: "A loop, where a decelerating curve reads as a stutter.",
  },
  easeSpring: {
    css: "--ease-spring",
    value: "cubic-bezier(.34, 1.12, .4, 1)",
    origin: "owned",
    job: "One overshoot, on a thing the operator just created or toggled.",
    notFor: "Anything that moves often; the overshoot is noise on the fifth view.",
  },
  tFast: {
    css: "--t-fast",
    value: ".12s",
    origin: "owned",
    job: "Hover, press and tooltip — a response to the pointer being there.",
    notFor: "A panel entering, which at .12s reads as a flash rather than a move.",
  },
  tMed: {
    css: "--t-med",
    value: ".2s",
    origin: "owned",
    job: "A toggle, a dropdown, a toast entering, a modal leaving.",
    notFor: "A hover, where a fifth of a second lags behind the pointer.",
  },
  tSlow: {
    css: "--t-slow",
    value: ".3s",
    origin: "owned",
    job: "A modal or a panel entering — the slowest this operator UI moves.",
    notFor: "Anything leaving; an exit runs one step faster than its entrance.",
  },
  tStagger: {
    css: "--t-stagger",
    value: ".04s",
    origin: "owned",
    job: "The delay added per item so a list arrives in order.",
    notFor: "A list past a dozen rows, where the total passes about 500ms.",
  },
});

// ── Overlay ───────────────────────────────────────────────────────────
//
// The material a modal surface is laid over, and nothing else. A seventh
// category because a scrim is neither a colour the page is painted in nor a
// shadow a panel casts: it is the sheet BETWEEN them, and `--scrim-backdrop`
// is a whole `backdrop-filter` value rather than any colour at all. Both are
// consumed by `controls/dialog.css`, the one sheet that owns dialog chrome, so
// a deliberate exception tints the shared value with `color-mix()` instead of
// minting a second scrim.

const overlaySpecs = define({
  scrimTint: {
    css: "--scrim-tint",
    value: "rgba(10, 8, 18, .62)",
    origin: "owned",
    job: "The sheet laid over the page while a modal surface is up, in both modes.",
    notFor: "A panel's own surface; a scrim is what separates one from the page beneath.",
  },
  scrimBackdrop: {
    css: "--scrim-backdrop",
    value: "blur(2px)",
    origin: "owned",
    job: "The whole `backdrop-filter` value a scrim applies to what shows through it.",
    notFor:
      "A light-mode override: it carries no colour, so 2px of separation reads the " +
      "same in either mode and the inheritance is deliberate rather than forgotten.",
  },
});

// ── The whole table ────────────────────────────────────────────────────────

export const tokenSpecs = {
  ...brandPurpleSpecs,
  ...surfacesSpecs,
  ...linesSpecs,
  ...accentSpecs,
  ...statusSpecs,
  ...statusTriadSpecs,
  ...textSpecs,
  ...typographySpecs,
  ...spacingSpecs,
  ...radiusSpecs,
  ...roleRadiusSpecs,
  ...shadowsSpecs,
  ...elevationSpecs,
  ...sidebarSpecs,
  ...motionSpecs,
  ...overlaySpecs,
} as const;

export type TokenKey = keyof typeof tokenSpecs;

/**
 * Light-mode overrides, keyed by token. Only tokens that differ from the dark
 * default appear — everything else is inherited, so a token added to the dark
 * table does not silently go missing in light.
 *
 * Values only: a theme block overrides what a token *is*, never what it is for.
 * `job`, `notFor` and `origin` are properties of the token itself and are the
 * same in both modes, which is why this stays a `Partial` of values rather than
 * a second table.
 */
export const lightTokenValues: Partial<Record<TokenKey, string>> = {
  purpleHeader: "#ece7f9",
  purple900: "#d7ccf0",
  purple800: "#e4dcf6",
  bg: "#f6f5fb",
  bg2: "#eeecf6",
  surface: "#ffffff",
  surface2: "#fbfaff",
  chrome: "#ede9f8",
  chrome2: "#e0dbf2",
  border: "rgba(100,80,180,.14)",
  border2: "rgba(100,80,180,.26)",
  accent: "#149a59",
  accentBright: "#18b066",
  accentDeep: "#0d7040",
  // The four status hues deepen in light mode, and --info gains an override it
  // has never had. As a chip — `--<status>` text on a `--<status>-soft` fill —
  // the shipped values measure 2.27:1 (ok), 2.29:1 (info), 2.65:1 (warn) and
  // 3.24:1 (crit) against the 4.5:1 that 11.5px text needs. Deepened, the four
  // pairs measure 5.07:1, 5.02:1, 5.05:1 and 5.02:1.
  ok: "#0f6b3e",
  info: "#0058c6",
  warn: "#83540c",
  crit: "#b51b2d",
  text: "#1d1830",
  dim: "rgba(29,24,48,.62)",
  faint: "rgba(29,24,48,.40)",
  onAccent: "#ffffff",
  shCard: "0 4px 16px -4px rgba(40,30,80,.12)",
  shFloat: "0 20px 54px -14px rgba(40,30,80,.18)",
  glowAccent: "0 0 18px -2px color-mix(in srgb, var(--accent) 50%, transparent)",
  // Lighter and cooler than the dark sheet: over a white page the dark tint
  // reads as a lights-out rather than as a surface above the page.
  scrimTint: "rgba(40, 30, 80, .32)",
};
