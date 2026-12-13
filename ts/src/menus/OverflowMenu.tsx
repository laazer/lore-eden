import { createContext, useContext, useRef, type ReactNode } from "react";

import { useAnchoredPanelPosition } from "../hooks/useAnchoredPanelPosition";
import { useMenuPanel } from "../hooks/useMenuPanel";
import type { MenuCloseReason } from "../hooks/useDismissOnOutside";
import "./menus.css";

/**
 * The `⋯` menu, moved here from `components/` and rewired onto the kit's hooks.
 *
 * What it gained in the move is everything the hooks own: a roving arrow ring,
 * Escape on the panel, dismissal on an outside `pointerdown`, on a window blur
 * and on Tab, and focus return that carries a reason. The version this syncs
 * from has the outside press and Escape and nothing else, so this ends ahead of
 * it rather than level with it.
 *
 * Renders in place, no portal. The fifteen call sites all sit in flow and work;
 * portalling them would move fifteen working panels out of their stacking
 * context for no gain. Only `ContextMenu` portals, and only because a canvas
 * ancestor clips.
 */

const MenuCloseContext = createContext<((reason: MenuCloseReason) => void) | null>(null);

export function OverflowMenu({
  label,
  align = "right",
  disabled = false,
  children,
}: {
  label: string;
  align?: "left" | "right";
  disabled?: boolean;
  children: ReactNode;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  // The root rather than the panel: the trigger lives inside it, so the
  // `pointerdown` that precedes a click on the trigger is not read as outside.
  // Were it, that press would dismiss and the click behind it would reopen.
  const { open, close, triggerProps, triggerRef, panelProps, panelRef } = useMenuPanel({
    dismissOnTab: true,
    rootRef,
  });
  const panelStyle = useAnchoredPanelPosition(open, triggerRef, panelRef, { align });

  return (
    <div className="overflow-menu" ref={rootRef}>
      <button
        {...triggerProps}
        type="button"
        className="btn-secondary btn-compact overflow-menu-trigger"
        aria-label={label}
        disabled={disabled}
      >
        ⋯
      </button>
      {open ? (
        <MenuCloseContext.Provider value={close}>
          <div
            {...panelProps}
            className={`overflow-menu-panel overflow-menu-panel--${align} overflow-menu-panel--anchored`}
            // Hidden until measured: an unpositioned first paint lands in the
            // corner of the screen and jumps.
            style={panelStyle ?? { position: "fixed", visibility: "hidden" }}
            aria-label={label}
          >
            {children}
          </div>
        </MenuCloseContext.Provider>
      ) : null}
    </div>
  );
}

export function OverflowMenuSection({ title }: { title: string }) {
  return <div className="overflow-menu-section">{title}</div>;
}

export function OverflowMenuItem({
  children,
  onSelect,
  disabled = false,
  title,
  danger = false,
}: {
  children: ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  title?: string;
  danger?: boolean;
}) {
  const close = useContext(MenuCloseContext);
  return (
    <button
      type="button"
      role="menuitem"
      className={`overflow-menu-item${danger ? " overflow-menu-item--danger" : ""}`}
      // `aria-disabled` and a `-1` tab stop, not the `disabled` attribute. A
      // `<button disabled>` is unfocusable and `.focus()` on it is a silent
      // no-op, which makes the roving ring skip a slot — and APG keeps a
      // disabled menu item focusable so an operator can read why it is off. The
      // `disabled` prop name is unchanged; only the markup moved.
      aria-disabled={disabled ? "true" : undefined}
      tabIndex={disabled ? -1 : undefined}
      title={title}
      onClick={() => {
        // Still guarded, and now reachable from the keyboard as well as the
        // mouse, because the item is focusable.
        if (disabled) return;
        // Fire-and-forget, and the close is synchronous: a second activation is
        // impossible because the panel is already gone, and a slow action's
        // feedback belongs to the surface that invoked it, not to a menu that
        // has closed.
        onSelect();
        close?.("select");
      }}
    >
      {children}
    </button>
  );
}
