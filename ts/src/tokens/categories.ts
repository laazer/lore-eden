/**
 * Category views — values only, in the groupings the tokens were authored in.
 *
 * Derived from the table rather than restated, so a token cannot exist in the
 * CSS variables and be missing from its category. It could before: `chrome2`
 * was a real token that the extracted theme object's colour list had dropped.
 */

import { tokenSpecs } from './specs';
import type { TokenKey, TokenSpec } from './specs';

const valuesOf = <K extends string>(specs: Record<K, TokenSpec>): Record<K, string> =>
  Object.fromEntries(
    Object.entries<TokenSpec>(specs).map(([key, spec]) => [key, spec.value]),
  ) as Record<K, string>;

const pick = <K extends TokenKey>(...keys: K[]): Record<K, TokenSpec> =>
  Object.fromEntries(keys.map((key) => [key, tokenSpecs[key]])) as Record<K, TokenSpec>;

// Category views. Values only, matching the shape these had before extraction.

export const brandPurple = valuesOf(
  pick('purpleHeader', 'purple900', 'purple800', 'canvasInk'),
);
// The three role names join the paints they alias: `--surface-raised` is
// `--surface` under another name, so a reader asking this view "what surfaces
// are there" gets both the paint and the role in one answer.
export const surfaces = valuesOf(
  pick(
    'bg', 'bg2', 'surface', 'surface2', 'chrome', 'chrome2',
    'surfaceSunken', 'surfaceRaised', 'surfaceFloating',
  ),
);
export const lines = valuesOf(pick('border', 'border2'));
export const accent = valuesOf(pick('accent', 'accentBright', 'accentDeep'));
// The four states, plus the triad each of them is drawn as: the word in
// `--<status>`, a soft fill under it and a border around it. The triad members
// join this view rather than forming a ninth, because they are the same four
// states said three ways.
export const status = valuesOf(
  pick(
    'ok', 'info', 'warn', 'crit',
    'okSoft', 'okBorder', 'infoSoft', 'infoBorder',
    'warnSoft', 'warnBorder', 'critSoft', 'critBorder',
  ),
);
export const text = valuesOf(pick('text', 'dim', 'faint', 'onAccent'));

export const colors = {
  ...brandPurple,
  ...surfaces,
  ...lines,
  ...accent,
  ...status,
  ...text,
};

export const typography = valuesOf(
  pick(
    'fontUi', 'fontMono', 'fontDisplay',
    'fsRoot', 'fsDisplay', 'fsH1', 'fsH2', 'fsBody', 'fsLabel', 'fsMicro',
    'fwReg', 'fwMed', 'fwSemi', 'fwBold',
  ),
);
export const spacing = valuesOf(pick('sp1', 'sp2', 'sp3', 'sp4', 'sp5', 'sp6', 'sp7'));
export const radius = valuesOf(
  pick('rSm', 'rMd', 'rLg', 'rXl', 'rPill', 'radiusCard', 'radiusControl'),
);
export const shadows = valuesOf(pick('shCard', 'shFloat', 'glowAccent'));
export const motion = valuesOf(pick('easeOut', 'easeSpring', 'tFast', 'tMed', 'tSlow', 'tStagger'));

/**
 * The scrim's material: the sheet between a modal surface and the page.
 *
 * Its own view because a blur is not a colour, a spacing, a radius, a shadow, a
 * typography value or a motion value, and the union of these views has to equal
 * the whole table.
 */
export const overlay = valuesOf(pick('scrimTint', 'scrimBackdrop'));

/**
 * The navigation rail's own namespace.
 *
 * Its own view for the same reason `overlay` is: `--sidebar-width` is a width
 * and `--sidebar-bg` is a colour, so the eight members share no home in any
 * existing view — and a namespace split across four of them is not a namespace.
 * A consumer restyling its rail reads this one object.
 */
export const sidebar = valuesOf(
  pick(
    'sidebarBg',
    'sidebarBorder',
    'sidebarItemFg',
    'sidebarItemFgActive',
    'sidebarItemHover',
    'sidebarMarker',
    'sidebarWidth',
    'sidebarWidthCollapsed',
  ),
);
