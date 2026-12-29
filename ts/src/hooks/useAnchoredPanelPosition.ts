import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";

import { clampIntoBounds, resolvePlacement } from "../style/placement";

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

      const bounds = {
        width: viewportWidth,
        height: viewportHeight,
        padding: VIEWPORT_PADDING,
      };
      const element = { width: panelRect.width, height: panelRect.height };

      let top: number;
      let left: number;
      let triggerRect: DOMRect | null = null;

      if (pointX !== undefined && pointY !== undefined) {
        // A point is a zero-size anchor with no gap: the 6px that is right below
        // a trigger would leave the first item out from under the cursor.
        //
        // The two axes are resolved INDEPENDENTLY, which is what this path has
        // always done — a menu at the bottom-right corner flips up and left, and
        // each decision is made on its own axis. So each call is given the real
        // extent on the axis it decides and a zero extent pinned at the padding
        // on the other, rather than one call whose fit test would let a
        // horizontal overflow suppress the vertical flip.
        const vertical = resolvePlacement({
          anchor: { x: bounds.padding, y: pointY, width: 0, height: 0 },
          element: { width: 0, height: element.height },
          gap: 0,
          bounds,
          side: "bottom",
        });
        const horizontal = resolvePlacement({
          anchor: { x: pointX, y: bounds.padding, width: 0, height: 0 },
          element: { width: element.width, height: 0 },
          gap: 0,
          bounds,
          side: "right",
        });
        top = vertical.top;
        left = horizontal.left;
      } else {
        const trigger = triggerRef?.current;
        if (!trigger) return;
        triggerRect = trigger.getBoundingClientRect();

        // Axis-isolated, exactly as the point path is and for the same reason:
        // this path flips vertically and NEVER horizontally, so the vertical
        // decision must be made on the vertical extent alone. One call carrying
        // the real width would let a panel wider than its trigger's room
        // suppress a legitimate flip, and the panel would be clamped onto the
        // bottom edge instead of opening upwards.
        //
        // The anchor's height is read as `bottom - top` rather than as `height`:
        // the bottom edge is what this path has always hung off.
        const vertical = resolvePlacement({
          anchor: {
            x: bounds.padding,
            y: triggerRect.top,
            width: 0,
            height: triggerRect.bottom - triggerRect.top,
          },
          element: { width: 0, height: element.height },
          gap: PANEL_GAP,
          bounds,
          side: "bottom",
        });
        top = vertical.top;

        // The horizontal answer is a clamp and not a placement: `align` picks
        // the edge, and an overflow pulls the panel back inside rather than
        // moving it to the other side of the trigger.
        const desiredLeft =
          align === "right" ? triggerRect.right - panelRect.width : triggerRect.left;
        left = clampIntoBounds({ top: 0, left: desiredLeft }, element, bounds).left;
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
