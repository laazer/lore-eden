import { createContext, useContext } from "react";

import type { MenuCloseReason } from "../hooks/useDismissOnOutside";

/**
 * How a menu item reaches the panel that holds it.
 *
 * This lives in its own module rather than inside `OverflowMenu.tsx` because
 * both panels provide it and only one of them defines an item. `ContextMenu`
 * renders its items through a portal, so an item cannot walk the DOM to find
 * its panel, and the host passes those items in as a `menu` prop rather than
 * constructing them, so it cannot hand them a close callback either. Context is
 * the one path that crosses a portal — React provides down the element tree,
 * not the DOM tree.
 *
 * `null` outside a panel: an item rendered loose has nothing to close, which is
 * a caller error rather than a state to paper over, so `OverflowMenuItem` still
 * fires `onSelect` and closes nothing.
 */
export const MenuCloseContext = createContext<((reason: MenuCloseReason) => void) | null>(null);

/** The enclosing panel's `close`, or `null` outside one. */
export function useMenuClose(): ((reason: MenuCloseReason) => void) | null {
  return useContext(MenuCloseContext);
}
