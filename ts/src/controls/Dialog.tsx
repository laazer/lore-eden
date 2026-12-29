/**
 * The dialog every modal surface in this kit is built out of.
 *
 * Forty-odd hand-written modals across loregarden, blobert and loremaker each
 * re-invented the same five lines and got a different subset of them right.
 * This is the shell, so none of them has to: **the chrome is already yours.**
 *
 * What the shell renders, and a consumer therefore never writes again:
 *
 * - **The backdrop.** One scrim, `var(--scrim-tint)` over the page with
 *   `var(--scrim-backdrop)` behind it, with a light value that differs. Eleven
 *   overlays in blobert carry ten distinct black-alpha scrims between them;
 *   this is the one.
 * - **The elevation.** The panel's `var(--sh-float)`, the same lift a menu and
 *   a tooltip get, so a dialog does not read as a card that failed to close.
 * - **The pop-in.** Entering on `var(--t-slow)`, leaving on `var(--t-med)`,
 *   both as `scale(.97)` plus opacity and never a translate — the panel is
 *   centred by `transform`, so a translate would fight the centring. An exit
 *   runs one step faster than its entrance: the reader has already seen what is
 *   going away.
 *
 * A consumer stylesheet writes layout and nothing else, and says so in its own
 * header. `dialog.css` is where all three live; `ts/README.md` says the same.
 *
 * ## Five things no prop turns off
 *
 * `role="dialog"`, `aria-modal="true"`, `aria-labelledby` from the title, the
 * focus trap and Escape are unconditional — not defaulted to on, but absent
 * from `DialogProps` entirely, so their absence is not expressible. The one
 * configurable dismissal is `dismissOnBackdropClick`, and `onDismiss` is
 * required: the shell never closes itself, it asks.
 *
 * ## The exit costs the operator nothing
 *
 * At the instant `open` goes false the live panel unmounts — which is what
 * restores focus to the opener, because `useDialogFocusTrap` does that in its
 * cleanup — and what remains for `EXIT_MS` is a ghost: `aria-hidden`, `inert`,
 * `pointer-events: none`, no `role`, no trap and no Escape handler. The
 * accessibility tree, the keyboard and the pointer are all done with it before
 * the first exit frame renders. Under `prefers-reduced-motion: reduce` there is
 * no ghost at all.
 *
 * ## A backdrop press is read where the button went down
 *
 * Not where the click landed. Selecting the text of a message, or the contents
 * of a reason field, routinely lifts the pointer outside a 480px panel — and
 * dismissing there discards what the operator typed, with no undo.
 */

import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';

import { useBackgroundLock } from '../hooks/useBackgroundLock';
import { useDialogDismiss } from '../hooks/useDialogDismiss';
import { useDialogFocusTrap } from '../hooks/useDialogFocusTrap';
import { tokenSpecs } from '../tokens';
import './dialog.css';

/**
 * How long the closing panel stays mounted, in milliseconds.
 *
 * Read off `--t-med` rather than written beside it: vitest stubs `.css` imports
 * and a browser resolves custom properties only once a stylesheet is attached,
 * so nothing at runtime can ask the sheet how long its own exit is. Deriving it
 * from the token is what keeps the timer and the animation the same length.
 */
export const EXIT_MS = Math.round(
  tokenSpecs.tMed.value.trim().endsWith('ms')
    ? Number.parseFloat(tokenSpecs.tMed.value)
    : Number.parseFloat(tokenSpecs.tMed.value) * 1000,
);

/** The query the exit is skipped for, asked by name so the answer means one thing. */
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

/**
 * Whether the reader has asked for less motion, asked fresh at every close.
 *
 * `typeof` rather than optional chaining: jsdom ships no `matchMedia` at all,
 * and the property's absence is an environment fact rather than an untrusted
 * input. Asked at close rather than cached at import, because a reader who
 * changes the setting mid-session means it from then on.
 */
function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia(REDUCED_MOTION).matches;
}

export interface DialogProps {
  /** Whether the dialog is showing. The consumer owns it; the shell never sets it. */
  open: boolean;
  /** The heading, and the dialog's accessible name. There is no way to differ. */
  title: string;
  /** What Escape and a backdrop press ask for. Required: the shell only asks. */
  onDismiss: () => void;
  /** A sentence under the title, wired to `aria-describedby`. */
  subtitle?: ReactNode;
  /** The dialog's content. */
  children?: ReactNode;
  /** Actions, laid out along the bottom. The primary one goes last. */
  footer?: ReactNode;
  /**
   * Label for a close button in the header's corner. Omit for no close button;
   * there is no way to render one without an accessible name, and it is the
   * LAST tab stop rather than the first — Escape already serves the keyboard,
   * so the button is for the pointer and must not bury what the operator came
   * for.
   */
  closeLabel?: string;
  /** Widens the panel from 480px to 720px. Opt-in. */
  wide?: boolean;
  /** Whether a press that began on the backdrop dismisses. Default true. */
  dismissOnBackdropClick?: boolean;
}

/** The chrome both branches render, so the ghost is the panel the operator saw. */
interface ChromeProps {
  title: string;
  subtitle?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  closeLabel?: string;
  titleId: string;
  subtitleId: string;
  onClose: () => void;
}

function DialogChrome({
  title,
  subtitle,
  children,
  footer,
  closeLabel,
  titleId,
  subtitleId,
  onClose,
}: ChromeProps) {
  return (
    <>
      <div className="le-dialog__head">
        <h2 id={titleId} className="le-dialog-title">
          {title}
        </h2>
        {subtitle !== undefined && subtitle !== null ? (
          <p id={subtitleId} className="le-dialog__subtitle">
            {subtitle}
          </p>
        ) : null}
      </div>
      {children !== undefined && children !== null ? (
        <div className="le-dialog__body">{children}</div>
      ) : null}
      {footer !== undefined && footer !== null ? (
        <div className="le-dialog__footer">{footer}</div>
      ) : null}
      {/* After the footer in DOM order, and placed in the header's corner by the
          stylesheet: document order is the tab order, and no positive tabindex
          exists anywhere in this component or its sheet. */}
      {closeLabel !== undefined ? (
        <button type="button" className="le-dialog__close" onClick={onClose}>
          {closeLabel}
        </button>
      ) : null}
    </>
  );
}

/**
 * The open dialog: the trap, the Escape handler, and the only `role="dialog"`.
 *
 * Its own component rather than a branch inside {@link Dialog} for two reasons
 * that both matter. `useDialogFocusTrap` reads `document.activeElement` during
 * render, so a server render of a closed dialog would throw if the hook were
 * called unconditionally one level up; and unmounting this component is what
 * runs the trap's cleanup, which is what puts focus back on the opener — the
 * restore has to happen at close, not at the end of the exit.
 */
function LiveDialog({
  title,
  subtitle,
  children,
  footer,
  closeLabel,
  wide,
  dismissOnBackdropClick,
  onDismiss,
  titleId,
  subtitleId,
}: Required<Pick<DialogProps, 'title' | 'onDismiss'>> &
  Omit<DialogProps, 'open' | 'title' | 'onDismiss'> & {
    titleId: string;
    subtitleId: string;
  }) {
  const panelRef = useDialogFocusTrap<HTMLDivElement>();
  useDialogDismiss(onDismiss);

  /**
   * Whether the gesture in progress began on the backdrop.
   *
   * A click whose press began inside the panel is a drag out of it — a text
   * selection that ran past the edge — and dismissing there throws away what
   * the operator was doing. A click with no press before it (which is every
   * synthetic one, and every `click` a keyboard produces on the scrim) counts
   * as a press on the backdrop, because nothing says otherwise.
   */
  const pressBeganInside = useRef(false);

  const onBackdropClick = () => {
    const inside = pressBeganInside.current;
    pressBeganInside.current = false;
    if (inside || dismissOnBackdropClick === false) return;
    onDismiss();
  };

  return (
    <>
      <div
        className="le-dialog-backdrop"
        role="presentation"
        onMouseDown={() => {
          pressBeganInside.current = false;
        }}
        onClick={onBackdropClick}
      />
      <div
        ref={panelRef}
        className="le-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={subtitle !== undefined && subtitle !== null ? subtitleId : undefined}
        data-wide={wide ? '' : undefined}
        onMouseDown={() => {
          pressBeganInside.current = true;
        }}
      >
        <DialogChrome
          title={title}
          subtitle={subtitle}
          footer={footer}
          closeLabel={closeLabel}
          titleId={titleId}
          subtitleId={subtitleId}
          onClose={onDismiss}
        >
          {children}
        </DialogChrome>
      </div>
    </>
  );
}

/**
 * The closing dialog: the same panel, with nothing of it left reachable.
 *
 * No `role`, no trap, no Escape handler, `aria-hidden` and `inert` on both
 * nodes. Everything an operator or a screen reader can reach completed when the
 * live branch above unmounted; this is the 200ms of animation and nothing else.
 */
function GhostDialog({
  title,
  subtitle,
  children,
  footer,
  closeLabel,
  wide,
  titleId,
  subtitleId,
}: Omit<DialogProps, 'open' | 'onDismiss' | 'dismissOnBackdropClick'> & {
  titleId: string;
  subtitleId: string;
}) {
  return (
    <>
      <div className="le-dialog-backdrop" aria-hidden="true" inert />
      <div className="le-dialog" aria-hidden="true" inert data-wide={wide ? '' : undefined}>
        <DialogChrome
          title={title}
          subtitle={subtitle}
          footer={footer}
          closeLabel={closeLabel}
          titleId={titleId}
          subtitleId={subtitleId}
          onClose={() => undefined}
        >
          {children}
        </DialogChrome>
      </div>
    </>
  );
}

export function Dialog({
  open,
  title,
  onDismiss,
  subtitle,
  children,
  footer,
  closeLabel,
  wide = false,
  dismissOnBackdropClick = true,
}: DialogProps) {
  // `useId` rather than a constant: `aria-labelledby` is resolved through
  // `getElementById`, which returns the FIRST match, so two stacked dialogs
  // sharing a hardcoded id would name the inner one after the outer.
  const id = useId();
  const titleId = `${id}-title`;
  const subtitleId = `${id}-subtitle`;

  // Keyed on `open`, not on being mounted: the ghost panel outlives the close by
  // EXIT_MS and the page behind it is already the operator's again. Released by
  // the effect's own cleanup, so a dialog torn down by an error boundary while
  // open does not leave the background locked with nothing on screen to blame.
  useBackgroundLock(open);

  // A portal touches `document` during render. Rendering nothing until the
  // first effect has run is what lets a server render this at all.
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    setMounted(true);
  }, []);

  // Derived during render rather than in an effect: an effect would commit one
  // frame with the dialog gone and the ghost not yet there, which the reader
  // sees as a blink before the animation they asked for.
  const [wasOpen, setWasOpen] = useState(open);
  const [closing, setClosing] = useState(false);
  if (wasOpen !== open) {
    setWasOpen(open);
    setClosing(!open && wasOpen);
  }

  useEffect(() => {
    if (!closing) return;
    if (prefersReducedMotion()) {
      setClosing(false);
      return;
    }
    const timer = setTimeout(() => setClosing(false), EXIT_MS);
    // Cancelled on reopen and on unmount, which are the two ways the window is
    // interrupted: a timer left running from the first close would unmount the
    // dialog that had been reopened, EXIT_MS after it came back.
    return () => clearTimeout(timer);
  }, [closing]);

  if (!mounted || (!open && !closing)) return null;

  return createPortal(
    open ? (
      <LiveDialog
        key="live"
        title={title}
        subtitle={subtitle}
        footer={footer}
        closeLabel={closeLabel}
        wide={wide}
        dismissOnBackdropClick={dismissOnBackdropClick}
        onDismiss={onDismiss}
        titleId={titleId}
        subtitleId={subtitleId}
      >
        {children}
      </LiveDialog>
    ) : (
      <GhostDialog
        key="ghost"
        title={title}
        subtitle={subtitle}
        footer={footer}
        closeLabel={closeLabel}
        wide={wide}
        titleId={titleId}
        subtitleId={subtitleId}
      >
        {children}
      </GhostDialog>
    ),
    document.body,
  );
}
