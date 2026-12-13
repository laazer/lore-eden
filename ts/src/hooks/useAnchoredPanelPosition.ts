import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";

const VIEWPORT_PADDING = 8;
const PANEL_GAP = 6;

type AnchoredPanelOptions = {
  align?: "left" | "right";
  matchWidth?: boolean;
};

/**
 * What a panel can hang off: an element, or a bare point.
 *
 * Widened rather than replaced. `ContextMenu` has two invocation routes and
 * only one of them has coordinates — a keyboard-invoked `contextmenu` carries
 * none, and anchors to the focused element's rect through the element path. A
 * point-only hook would strand that route.
 */
export type AnchoredPanelAnchor = RefObject<HTMLElement | null> | { x: number; y: number };

function isPoint(anchor: AnchoredPanelAnchor): anchor is { x: number; y: number } {
  return "x" in anchor && "y" in anchor;
}

export function useAnchoredPanelPosition(
  open: boolean,
  anchor: AnchoredPanelAnchor,
  panelRef: RefObject<HTMLElement | null>,
  options: AnchoredPanelOptions = {},
): CSSProperties | undefined {
  const { align = "right", matchWidth = false } = options;
  const [style, setStyle] = useState<CSSProperties | undefined>();

  const point = isPoint(anchor) ? anchor : null;
  const triggerRef = isPoint(anchor) ? null : anchor;
  // Depended on as primitives, not as the object. The natural call is
  // `useAnchoredPanelPosition(open, { x, y }, panelRef)` with a fresh literal
  // every render; depending on the object would make the effect's deps differ
  // every time, and set-state → render → new literal → set-state is "Maximum
  // update depth exceeded" rather than a mispositioned panel.
  const pointX = point?.x;
  const pointY = point?.y;

  useLayoutEffect(() => {
    if (!open) {
      setStyle(undefined);
      return;
    }

    const update = () => {
      const panel = panelRef.current;
      if (!panel) return;

      const panelRect = panel.getBoundingClientRect();
      const viewportWidth = window.innerWidth;
      const viewportHeight = window.innerHeight;

      let top: number;
      let left: number;
      let triggerRect: DOMRect | null = null;

      if (pointX !== undefined && pointY !== undefined) {
        // No gap. The 6px that is right below a trigger would leave the first
        // item out from under the cursor.
        top = pointY;
        if (top + panelRect.height > viewportHeight - VIEWPORT_PADDING) {
          const above = top - panelRect.height;
          // `above` has to fit as well as clear the padding: a point below the
          // viewport's own bottom edge — a stale rect after a resize, a drag
          // that left the window — produces an `above` that is positive and
          // still overruns.
          top =
            above >= VIEWPORT_PADDING && above + panelRect.height <= viewportHeight - VIEWPORT_PADDING
              ? above
              : Math.max(VIEWPORT_PADDING, viewportHeight - VIEWPORT_PADDING - panelRect.height);
        }
        if (top < VIEWPORT_PADDING) top = VIEWPORT_PADDING;

        left = pointX;
        if (left + panelRect.width > viewportWidth - VIEWPORT_PADDING) {
          const before = left - panelRect.width;
          left =
            before >= VIEWPORT_PADDING && before + panelRect.width <= viewportWidth - VIEWPORT_PADDING
              ? before
              : Math.max(VIEWPORT_PADDING, viewportWidth - VIEWPORT_PADDING - panelRect.width);
        }
        if (left < VIEWPORT_PADDING) left = VIEWPORT_PADDING;
      } else {
        const trigger = triggerRef?.current;
        if (!trigger) return;
        triggerRect = trigger.getBoundingClientRect();

        top = triggerRect.bottom + PANEL_GAP;
        if (top + panelRect.height > viewportHeight - VIEWPORT_PADDING) {
          const aboveTop = triggerRect.top - PANEL_GAP - panelRect.height;
          if (aboveTop >= VIEWPORT_PADDING) {
            top = aboveTop;
          } else {
            top = Math.max(VIEWPORT_PADDING, viewportHeight - VIEWPORT_PADDING - panelRect.height);
          }
        }

        left = align === "right" ? triggerRect.right - panelRect.width : triggerRect.left;
        if (left + panelRect.width > viewportWidth - VIEWPORT_PADDING) {
          left = viewportWidth - VIEWPORT_PADDING - panelRect.width;
        }
        if (left < VIEWPORT_PADDING) {
          left = VIEWPORT_PADDING;
        }
      }

      const nextStyle: CSSProperties = {
        position: "fixed",
        top,
        left,
        maxHeight: viewportHeight - VIEWPORT_PADDING * 2,
        overflowY: "auto",
        visibility: "visible",
      };

      // `align` and `matchWidth` describe an element the point path does not
      // have, so they are ignored there rather than approximated.
      if (matchWidth && triggerRect) {
        nextStyle.minWidth = triggerRect.width;
        nextStyle.maxWidth = triggerRect.width;
      }

      setStyle(nextStyle);
    };

    update();
    window.addEventListener("resize", update);
    // Capturing, so a scroll on an inner pane — which does not bubble — still
    // re-measures. Dragging panes is what this kit is for.
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, align, matchWidth, triggerRef, pointX, pointY, panelRef]);

  return style;
}
