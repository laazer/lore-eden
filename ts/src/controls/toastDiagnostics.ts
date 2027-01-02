/**
 * What the operator is shown, and what the developer is told, are two
 * different strings — and only one of them is allowed to be thrown away.
 *
 * `scrubDiagnostics` takes a protocol code, an HTTP status or a stack frame
 * out of the sentence that reaches the surface: an operator cannot act on
 * `ECONNREFUSED`, and a status in a toast is noise standing where an
 * explanation should be. `reportToastDiagnostic` carries the **unscrubbed**
 * string, with the kind, the status and the stack beside it, to `devError` and
 * to every listener a consumer registered. Scrubbing is not discarding; losing
 * the raw text would make the surface tidier and the failure unfixable.
 *
 * ## The scrub is anchored, and it removes codes this kit declared
 *
 * Measured on this platform: 36 `detail=` strings in loregarden's API, mean
 * 39.8 characters, longest 76, and **none of the 36 contains a three-digit
 * number**. So an unanchored `\d{3}` would have caught nothing real and risked
 * every sentence, and the patterns below are anchored to the forms a protocol
 * actually produces — a trailing `(409)`, a leading `HTTP 409`, a string that
 * is nothing but a status.
 *
 * The same argument rules out `E[A-Z]{2,}` for transport codes, which is what
 * a first pass reaches for: it matches `ERROR`, `EXPECTED`, `ENABLED` and
 * `EDITOR`, every one of them a word a server author writes for a person. The
 * scrub removes the codes `TRANSPORT_CODE_PATTERN` was built from instead —
 * one declared vocabulary rather than two, which is what the normalization
 * boundary asks for anyway. The asymmetry decides it: letting one bare status
 * through is cosmetic and visible, while eating a word out of the only
 * sentence explaining a failure is silent and unrecoverable.
 */

import { devError } from '../util/devLog';
import { describeError } from '../util/errors';
import { TRANSPORT_CODE_PATTERN, type ToastErrorKind } from './toastErrorKinds';

export interface ToastDiagnostic {
  kind: ToastErrorKind;
  /** The message exactly as it arrived, before any scrub. */
  message: string;
  status?: number;
  stack?: string;
}

export type ToastDiagnosticListener = (entry: ToastDiagnostic) => void;

/** `at run (/a/b.ts:3:9)` — a frame has no reading an operator can act on. */
const STACK_FRAME = /\s*\bat\s+[^\s(]*\s*\([^)]*:\d+:\d+\)/g;

/** A trailing parenthesised status: `Request failed (409)`. */
const TRAILING_STATUS = /\s*\(\d{3}\)\s*$/;

/** A leading protocol-prefixed status: `HTTP 409: conflict`. */
const LEADING_STATUS = /^HTTP\s+\d{3}\b[\s:-]*/i;

/** A string that is nothing but a status, which leaves nothing printable. */
const BARE_STATUS = /^\s*\d{3}\s*$/;

/**
 * The sentence with its diagnostics taken out, or `''` if that is all it was.
 *
 * Idempotent: a consumer re-classifying its own failure, or a retry path
 * re-reporting the same message, must get the same answer the second time. A
 * scrub that kept chewing would eat a word on the second call only, which is
 * the hardest kind of defect to reproduce.
 */
export function scrubDiagnostics(text: string): string {
  if (typeof text !== 'string') return '';
  let out = text.replace(STACK_FRAME, ' ').replace(TRANSPORT_CODE_PATTERN, ' ');
  // Collapsed before the anchored passes run, or a code removed from the end
  // leaves whitespace standing between `$` and the status it was anchored to.
  out = out.replace(/\s+/g, ' ').trim();
  out = out.replace(LEADING_STATUS, '');
  out = out.replace(TRAILING_STATUS, '');
  out = out.replace(BARE_STATUS, '');
  return out.trim();
}

const listeners = new Set<ToastDiagnosticListener>();

/**
 * Listen to every failure the kit classifies, unscrubbed.
 *
 * The kit depends on no reporting service and must not: a consumer forwards
 * these to its own. Returns an unsubscribe that is safe to call twice.
 */
export function onToastDiagnostic(listener: ToastDiagnosticListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Hand one diagnostic to `devError` and to every registered listener.
 *
 * A listener that throws does not take the rest of the fan-out with it, and
 * does not surface as `pushToast` throwing inside a fetch helper that has no
 * idea it is talking to a store. The throw is reported rather than swallowed:
 * losing the fan-out silently would lose the only record of the original
 * failure, which is the one thing this channel exists to prevent.
 */
export function reportToastDiagnostic(entry: ToastDiagnostic): void {
  devError(`[toast] ${entry.kind}: ${entry.message}`, true, entry);
  for (const listener of [...listeners]) {
    if (!listeners.has(listener)) continue;
    try {
      listener(entry);
    } catch (error) {
      devError('[toast] a diagnostic listener threw', true, describeError(error), error);
    }
  }
}
