/**
 * A pane whose width comes from the shared resolver, and whose first measured
 * paint is already the final value.
 *
 * Two criteria live in this component, and both are about the same frame.
 *
 * ## One call, however many surfaces paint it
 *
 * A pane is often painted twice: once by the real view, and once by a pending
 * stand-in rendered while the data for it loads. The stand-in is rendered by
 * **this** component rather than by each consumer, so the two cannot disagree —
 * both resolve through `resolvePaneSize` with the same container and the same
 * saved preference, and the handover is invisible. A placeholder that painted
 * its own default is the column moving at the handover: the operator sees the
 * layout jump at the moment the data arrives, which reads as the data being at
 * fault.
 *
 * This component computes no geometry of its own. If it did, it would pass every
 * test on the day it was written and drift the first time the default formula
 * changed.
 *
 * ## A size that animates does not animate its first measured paint
 *
 * A CSS transition starts from a computed-value change between two style change
 * events, so the failure mode is rendering a default width and then setting the
 * resolved one in an effect: two events, one transition, and the operator
 * watches the pane slide in from a width nobody chose.
 *
 * So the first committed render carries `data-settling`, which the stylesheet
 * uses to kill the transition; a layout effect reads `offsetWidth` to force the
 * reflow that commits the width, then removes the marker. A *layout* effect
 * rather than a passive one: `useEffect` runs after paint, so the browser would
 * get one frame with the marker still on and the transition still dead —
 * reintroducing the same frame in the other direction.
 *
 * The marker is set from a `useState` initialiser and never put back, so every
 * size change after the first — a drag, a container resize — does animate. A
 * marker that stayed would mean the pane never animates at all, which is not
 * what this is for.
 *
 * **What this does not prove.** That no animation is visible. jsdom has no
 * layout, no compositor and no transition engine. The mechanical trace is the
 * class sequence; seeing that no pane slides is a judgment on a real browser.
 */

import { useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { Skeleton } from '../controls/display';
import { resolvePaneSize } from '../style/paneResolve';
import type { PanePreference } from '../style/paneResolve';
import './paneChrome.css';

export interface ResizablePaneProps {
  /** The space this pane and its neighbour share, in pixels. */
  container: number;
  /** What was saved for this pane. Absent is an unset pane. */
  preference?: PanePreference;
  /**
   * Render the stand-in instead of the content, at identical geometry.
   *
   * Part of this component rather than each caller's own div, so the two
   * surfaces painting one pane cannot resolve their first paint differently.
   */
  pending?: boolean;
  /** What the pending region announces while it waits. */
  pendingLabel?: string;
  children?: ReactNode;
  className?: string;
}

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export function ResizablePane({
  container,
  preference,
  pending = false,
  pendingLabel = 'Loading…',
  children,
  className,
}: ResizablePaneProps) {
  const resolved = resolvePaneSize({ container, preference });
  const paneRef = useRef<HTMLDivElement>(null);
  const [settling, setSettling] = useState(true);

  useLayoutEffect(() => {
    // Read a layout property to force the reflow that commits the resolved width
    // while the transition is still suppressed. Without the read the browser is
    // free to coalesce both style changes into one, which is the slide this
    // whole mechanism exists to remove.
    void paneRef.current?.offsetWidth;
    setSettling(false);
  }, []);

  return (
    <div
      ref={paneRef}
      data-pane=""
      data-settling={settling ? '' : undefined}
      className={classes('le-pane-resizable', className)}
      style={{ width: `${resolved.size}px` }}
    >
      {pending ? (
        // Skeleton is `aria-hidden`, so a placeholder on its own is silence
        // through every load in this kit. The REGION carries `aria-busy` and a
        // visually-hidden word; the rectangle is inside it.
        <div aria-busy="true" className="le-pane-resizable__pending">
          <span className="le-sr-only">{pendingLabel}</span>
          <Skeleton height="1.5rem" />
          <Skeleton height="1.5rem" />
          <Skeleton height="1.5rem" />
        </div>
      ) : (
        children
      )}
    </div>
  );
}
