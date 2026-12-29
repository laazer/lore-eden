/**
 * A confirm step for an action that changes what other people — or agents —
 * will see, optionally requiring a reason.
 *
 * Extracted from loregarden's `DiscreditConfirmModal`, the confirm step before
 * a learning is withdrawn from every future agent briefing. What generalises is
 * the contract, not the copy:
 *
 * - **Keyboard first.** Focus moves in on open, stays in while open and goes
 *   back to the opener on close; Escape closes, and only the innermost dialog's
 *   Escape. All of that is `<Dialog>`'s now — this file reaches neither hook,
 *   and there is no prop that would turn any of it off.
 * - **One click, one action.** While `busy`, every control is disabled and
 *   neither Escape nor the backdrop dismisses — a second press cannot fire the
 *   action twice, and a dismissal cannot orphan a write that is in flight. It
 *   is spelled as a no-op `onDismiss` plus `dismissOnBackdropClick={false}`
 *   rather than as an absent handler: an absent one registers nothing, so the
 *   Escape press would fall through to whatever dialog is stacked beneath.
 * - **A required reason is required.** Whitespace does not count; the confirm
 *   button stays disabled and the form does not submit until one is given. The
 *   trimmed reason is what `onConfirm` receives.
 */

import React, { useState } from 'react';

import { Dialog } from './Dialog';
import { Button } from './inputs';
import './controls.css';

export interface ConfirmDialogProps {
  /** Whether the dialog is showing. */
  open: boolean;
  title: string;
  /** What will happen, in a sentence or two. */
  description?: React.ReactNode;
  confirmLabel: string;
  /**
   * What confirming does AND what it leaves behind, for the confirm button's
   * `consequence`. Required, because it is the one sentence only the caller
   * knows: a generic default here would put the same words under every
   * destructive action in the product.
   */
  confirmConsequence: string;
  cancelLabel?: string;
  /**
   * What cancelling does. Defaulted, because for this dialog it genuinely is
   * the same answer every time — the dialog closes and nothing is changed —
   * and a caller whose cancel does something else overrides it.
   */
  cancelConsequence?: string;
  /** Label for the reason field. Omit for a dialog that asks for none. */
  reasonLabel?: string;
  /** Styles the confirm button as destructive. */
  danger?: boolean;
  busy?: boolean;
  onCancel: () => void;
  /** Receives the trimmed reason, or "" when no reason is asked for. */
  onConfirm: (reason: string) => void;
}

/**
 * What a busy dialog asks for when Escape is pressed: nothing, out loud.
 *
 * Module-level so its identity is stable across renders, and a function rather
 * than `undefined` because `useDialogDismiss` registers nothing for a falsy
 * handler — and a dialog that registers nothing lets the press through to the
 * one underneath it.
 */
const SWALLOW = () => undefined;

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  confirmConsequence,
  cancelLabel = 'Cancel',
  cancelConsequence = 'Closes this dialog; nothing is changed.',
  reasonLabel,
  danger = false,
  busy = false,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const [reason, setReason] = useState('');

  const trimmed = reason.trim();
  const blocked = busy || (reasonLabel !== undefined && trimmed === '');

  return (
    <Dialog
      open={open}
      title={title}
      onDismiss={busy ? SWALLOW : onCancel}
      dismissOnBackdropClick={!busy}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!blocked) onConfirm(reasonLabel === undefined ? '' : trimmed);
        }}
      >
        {description ? <div className="le-dialog-body">{description}</div> : null}
        {reasonLabel !== undefined ? (
          <label className="le-dialog-reason">
            <span>{reasonLabel}</span>
            <textarea
              value={reason}
              rows={3}
              required
              disabled={busy}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
        ) : null}
        <div className="le-dialog-actions">
          <Button
            variant="ghost"
            disabled={busy}
            consequence={cancelConsequence}
            onClick={onCancel}
          >
            {cancelLabel}
          </Button>
          <Button
            type="submit"
            variant={danger ? 'danger' : 'primary'}
            disabled={blocked}
            consequence={confirmConsequence}
          >
            {confirmLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
