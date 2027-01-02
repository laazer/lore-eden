/**
 * Feedback: a spinner and a toast.
 *
 * From loremaker's `liquid-glass/feedback`. The dismissal behaviour is the
 * substance — a toast that stays until dismissed and one that leaves on a timer
 * are different components, and the source folded both into one with a prop.
 */

import React, { forwardRef, useEffect, useRef } from 'react';

import './controls.css';
// `.le-toast*` split out of `controls.css` when that sheet passed its 600-line
// cap; see `feedback.css`'s header for why it is not in `toast.css`.
import './feedback.css';

export type ToastTone = 'neutral' | 'ok' | 'warn' | 'crit';
export type DismissReason = 'timeout' | 'explicit';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface SpinnerProps extends React.HTMLAttributes<HTMLSpanElement> {
  /** Announced to a screen reader. Empty makes the spinner decorative. */
  label?: string;
}

export const Spinner = forwardRef<HTMLSpanElement, SpinnerProps>(function Spinner(
  { label = 'Loading', className, ...rest },
  ref,
) {
  return (
    <span
      {...rest}
      ref={ref}
      role={label ? 'status' : undefined}
      aria-label={label || undefined}
      aria-hidden={label ? undefined : true}
      className={classes('le-spinner', className)}
    />
  );
});

export interface ToastProps {
  /**
   * The headline, shown above {@link ToastProps.detail}.
   *
   * A classified failure says what failed in the title and why in the detail,
   * so the two are separate slots rather than one sentence a caller has to
   * join: only the title is loud enough to read at a glance.
   */
  title?: React.ReactNode;
  /** The supporting line. Never clamped — see `feedback.css`. */
  detail?: React.ReactNode;
  /** A toast with nothing to say in two parts. */
  message?: React.ReactNode;
  /**
   * The remedy's own control, rendered in the same end-aligned slot as the
   * dismiss control so neither collapses back against the text when the other
   * is absent.
   */
  actions?: React.ReactNode;
  tone?: ToastTone;
  /**
   * Whether the toast announces itself.
   *
   * Default `true`, which is the standalone component's existing behaviour:
   * the tone picks `role="alert"` or `role="status"` and the role's implicit
   * politeness is the whole mechanism. `false` renders no role and no
   * `aria-live` at all — for a host that has already put the toast inside a
   * live region of its own, where a role here would nest two of them and an
   * implementation resolving politeness outward would downgrade a critical
   * toast. Not `aria-live="off"`: an explicit off inside a live region is read
   * inconsistently, and a missing role is unambiguous.
   */
  announce?: boolean;
  /** Milliseconds until it dismisses itself. Omit to make it stay. */
  duration?: number;
  onDismiss?: (reason: DismissReason) => void;
  closeLabel?: string;
  className?: string;
  /** For a host that answers Escape on behalf of the toast focus is inside. */
  onKeyDown?: React.KeyboardEventHandler<HTMLDivElement>;
}

export function Toast({
  title,
  detail,
  message,
  actions,
  tone = 'neutral',
  announce = true,
  duration,
  onDismiss,
  closeLabel = 'Dismiss',
  className,
  onKeyDown,
}: ToastProps): React.ReactElement {
  // Held in a ref so the timer depends on the duration alone. Taking the
  // callback as a dependency restarts the countdown whenever the parent
  // re-renders with a fresh arrow, and a toast whose parent renders often
  // never dismisses itself.
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;

  useEffect(() => {
    if (duration === undefined) return;
    const timer = setTimeout(() => dismiss.current?.('timeout'), duration);
    return () => clearTimeout(timer);
  }, [duration]);

  return (
    <div
      // `alert` interrupts; `status` waits for a pause. A warning that needs
      // acting on earns the interruption, and a confirmation does not. Omitted
      // outright when the toast does not announce — see {@link
      // ToastProps.announce}.
      role={announce ? (tone === 'crit' || tone === 'warn' ? 'alert' : 'status') : undefined}
      className={classes('le-toast', tone !== 'neutral' && `le-toast--${tone}`, className)}
      onKeyDown={onKeyDown}
    >
      <div className="le-toast__body">
        {title !== undefined && <span className="le-toast__title">{title}</span>}
        {detail !== undefined && <span className="le-toast__detail">{detail}</span>}
        {message !== undefined && <span>{message}</span>}
      </div>
      {actions}
      {onDismiss !== undefined && (
        <button
          type="button"
          className="le-toast__close"
          aria-label={closeLabel}
          onClick={() => dismiss.current?.('explicit')}
        >
          ×
        </button>
      )}
    </div>
  );
}
