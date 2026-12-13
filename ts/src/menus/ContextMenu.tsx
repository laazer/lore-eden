import { useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useAnchoredPanelPosition } from "../hooks/useAnchoredPanelPosition";
import { useMenuPanel } from "../hooks/useMenuPanel";
import { MenuCloseContext } from "./menuClose";
import "./menus.css";

/**
 * A `role="menu"` panel opened by right-click and by the keyboard menu key.
 *
 * No prior instance to port: `onContextMenu` has zero hits across all three
 * source repos, so every behaviour here is specified rather than copied.
 *
 * ## One listener, two routes
 *
 * Browsers dispatch `contextmenu` for the pointer *and* for the menu key and
 * Shift+F10, so there is one handler and no second `keydown` listener — a
 * component watching both would open twice on one press. It `preventDefault`s
 * on either route, or the browser's own menu paints over ours.
 *
 * The two routes need different anchors and are told apart by the coordinates:
 * a pointer invocation anchors the panel's top-left to `clientX`/`clientY` with
 * **no gap**, because the 6px that is right below a trigger would leave the
 * first item out from under the cursor. A keyboard invocation has no usable
 * coordinates and anchors to the region's own rect at its bottom-left, through
 * the element path. The predicate is `clientX !== 0 || clientY !== 0`: the one
 * case it misreads is a right-click on the viewport's top-left pixel, where the
 * two anchors land within 6px of each other.
 *
 * ## Why this one portals and the other two do not
 *
 * The panel is `position: fixed` rendered in place, so an `overflow: hidden`
 * ancestor clips it — and a canvas context menu's ancestors clip, which is the
 * whole target. Portalling to `document.body` is the only reason the dismissal
 * root is the panel itself: a portalled panel is not a DOM descendant of this
 * component, so a `contains` check against the in-flow region would read the
 * first press *inside* the menu as outside.
 */
export function ContextMenu({
  label,
  menu,
  children,
}: {
  label: string;
  /** The items. Anything carrying `role="menuitem"` descendants. */
  menu: ReactNode;
  /** The region that owns the right-click. */
  children: ReactNode;
}) {
  const regionRef = useRef<HTMLDivElement>(null);
  const [point, setPoint] = useState<{ x: number; y: number } | null>(null);
  const { open, close, openMenu, panelProps, panelRef } = useMenuPanel({ dismissOnTab: true });
  // The widened anchor, both kinds through one hook. `point ?? regionRef` is the
  // whole of the two-route difference.
  const panelStyle = useAnchoredPanelPosition(open, point ?? regionRef, panelRef, {
    align: "left",
  });

  const onContextMenu = (event: ReactMouseEvent<HTMLDivElement>) => {
    event.preventDefault();
    const fromPointer = event.clientX !== 0 || event.clientY !== 0;
    setPoint(fromPointer ? { x: event.clientX, y: event.clientY } : null);
    // A keyboard invocation has no cursor to read the panel beside, so it takes
    // focus the way a keyboard-opened `OverflowMenu` does. A right-click leaves
    // focus where the pointer left it.
    openMenu(fromPointer ? null : "first");
  };

  return (
    <div ref={regionRef} className="context-menu-region" onContextMenu={onContextMenu}>
      {children}
      {open
        ? createPortal(
            // The same close context `OverflowMenu` provides, so the one
            // menu-item primitive the kit ships works in either panel: an item
            // selected here closes this menu and hands focus back to whatever
            // held it when the right-click landed. Inside the portal, because
            // the items are what the portal renders.
            <MenuCloseContext.Provider value={close}>
              <div
                {...panelProps}
                className="overflow-menu-panel overflow-menu-panel--anchored context-menu-panel"
                style={panelStyle ?? { position: "fixed", visibility: "hidden" }}
                aria-label={label}
              >
                {menu}
              </div>
            </MenuCloseContext.Provider>,
            document.body,
          )
        : null}
    </div>
  );
}
