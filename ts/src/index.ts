/**
 * The root entry of `@lore-eden/ui`: design tokens, and the provider that makes
 * them available to a React tree as both CSS custom properties and resolved
 * values.
 *
 * This is deliberately not a barrel over the package. Every other area has its
 * own subpath — `@lore-eden/ui/panes`, `@lore-eden/ui/chat`, and so on, listed
 * in `src/surface.ts` — so that importing one area does not make a consumer pay
 * for the rest. A root barrel re-exporting everything would leave that cheap
 * wrong option sitting beside the right one.
 */

export * from './tokens';
export * from './theme';
