/**
 * The closed vocabulary of failures a toast can report, and the one place an
 * upstream vocabulary is translated into it.
 *
 * A toast that is handed a *sentence* can only ever show it. A toast handed a
 * *class* can decide the tone, the duration and the remedy from the class, and
 * none of those three can be changed by a server author rewording a message.
 * That is the whole argument for this file: `ToastErrorKind` is closed, every
 * member declares what it is and whether retrying it can work, and
 * `classifyFailure` is the only module allowed to read the translation tables
 * below. Nothing else in the kit pattern-matches an error string.
 *
 * ## Two failures that look the same and need opposite remedies are two members
 *
 * `auth_expired` against `permission_denied`, and `conflict` against
 * `validation_rejected`. Each pair reads alike in a log and needs the opposite
 * thing from the operator, so each is a separate member with `retryable`
 * written on the declaration and a `recoverability` sentence saying why. The
 * flag is not decoration: it is what the enumerated test in
 * `tests/toastClassify.test.ts` walks to prove no member that cannot be
 * retried is ever handed a Retry button.
 *
 * ## Where one upstream status collapses two kinds, the table takes the
 * non-retryable member
 *
 * `python/lore_eden/instances/failures.py:43-51` puts `NOT_MANAGED` (not
 * retryable) and `LIVENESS_UNKNOWN` (retryable) **both on 409**, and
 * `router.py:38-40` throws away the `error_kind` and `retryable` that
 * `tools.py:97-106` sends. A status table therefore cannot be *correct* about
 * 409, only *safe*: a Retry button that provably cannot work for one of the two
 * teaches the operator the control is a lie, and costs a round trip each time
 * they believe it. So 409 is `conflict`, `retryable: false`, offering Reload.
 * The correct fix is for the Python router to carry the kind on the wire; that
 * is a separate ticket, and this comment is where the next reader finds it.
 */

import type { ToastTone } from './feedback';

/**
 * Every failure this kit knows how to report. Fifteen members, closed.
 *
 * Adding one is a deliberate edit to this union and to the table below, which
 * is the point: a sixteenth kind cannot arrive by a string slipping through.
 */
export type ToastErrorKind =
  | 'auth_expired'
  | 'auth_invalid'
  | 'permission_denied'
  | 'rate_limited'
  | 'quota_exhausted'
  | 'network_unreachable'
  | 'server_unreachable'
  | 'timed_out'
  | 'conflict'
  | 'validation_rejected'
  | 'not_found'
  | 'server_fault'
  | 'cancelled'
  | 'unsupported_client'
  | 'unknown';

/**
 * The remedies a kind may offer.
 *
 * A name rather than a handler: the kit has no router, no auth and no session,
 * so it can *offer* Sign in and it cannot *perform* it. The consumer supplies
 * the handler, and a remedy with no handler renders no control at all (D8).
 */
export type ToastActionName = 'retry' | 'reload' | 'sign_in' | 'request_access';

export interface ToastKindSpec {
  /** Decides the toast's urgency, and therefore its ARIA role and its timer. */
  tone: ToastTone;
  /**
   * Whether repeating the *same request unchanged* can succeed.
   *
   * Reload and Sign in are not retries — they change something first — so a
   * kind may be `retryable: false` and still offer one of them.
   */
  retryable: boolean;
  /** Why it is or is not recoverable, in words. Read by a person, not a branch. */
  recoverability: string;
  /** The headline. Never carries a status, a code or a stack frame. */
  title: string;
  /** Shown when the upstream message scrubs down to nothing printable. */
  fallbackDetail: string;
  /** The one remedy this kind offers, if any. At most one. */
  action?: ToastActionName;
}

/**
 * Every kind, with its tone, its recoverability and its one offered remedy.
 *
 * `unknown` is terminal and its copy is fixed by the design artifact: it is
 * what an operator sees when the app genuinely cannot tell, and pretending
 * otherwise there would be the one lie this table exists to prevent.
 */
export const TOAST_ERROR_KINDS: Readonly<Record<ToastErrorKind, ToastKindSpec>> = {
  auth_expired: {
    tone: 'warn',
    retryable: true,
    recoverability: 'Recoverable: the grant lapsed, and signing in again restores it.',
    title: 'Your session expired',
    fallbackDetail: 'Sign in again and this will work.',
    action: 'sign_in',
  },
  auth_invalid: {
    tone: 'crit',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the credentials sent were refused, and sending them again sends the same refused credentials.',
    title: 'Those credentials were refused',
    fallbackDetail: 'The server did not accept the credentials this app sent.',
    action: 'sign_in',
  },
  permission_denied: {
    tone: 'crit',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the account lacks the grant, and repeating the request cannot earn it.',
    title: 'You do not have access to that',
    fallbackDetail: 'The account signed in here lacks the permission this action needs.',
    action: 'request_access',
  },
  rate_limited: {
    tone: 'warn',
    retryable: true,
    recoverability: 'Recoverable: the same request succeeds once the window has passed.',
    title: 'Too many requests',
    fallbackDetail: 'The server is asking this app to slow down.',
    action: 'retry',
  },
  quota_exhausted: {
    tone: 'crit',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the allowance is spent, and waiting a moment does not refill it.',
    title: 'The quota for this is used up',
    fallbackDetail: 'The allowance on this account has run out.',
    action: 'request_access',
  },
  network_unreachable: {
    tone: 'crit',
    retryable: true,
    recoverability: 'Recoverable: this device could not reach the network, and that can change.',
    title: 'No connection',
    fallbackDetail: 'This device could not reach the network.',
    action: 'retry',
  },
  server_unreachable: {
    tone: 'crit',
    retryable: true,
    recoverability: 'Recoverable: the server was not answering, and a restarting server comes back.',
    title: 'The server did not answer',
    fallbackDetail: 'The server could not be reached. It may be restarting.',
    action: 'retry',
  },
  timed_out: {
    tone: 'warn',
    retryable: true,
    recoverability: 'Recoverable: the request ran out of time, and the next one may not.',
    title: 'That took too long',
    fallbackDetail: 'The request ran out of time before the server answered.',
    action: 'retry',
  },
  conflict: {
    tone: 'warn',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the state this action assumed has moved, so the same request unchanged fails the same way. Reloading and redoing the edit fixes it.',
    title: 'Something changed underneath',
    fallbackDetail: 'The state this action assumed is no longer the state on the server.',
    action: 'reload',
  },
  validation_rejected: {
    tone: 'warn',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the payload has to change, and only the person who wrote it can change it.',
    title: 'The server rejected that',
    fallbackDetail: 'The values sent with this request were not accepted.',
  },
  not_found: {
    tone: 'warn',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: the thing is not there, and asking again does not create it.',
    title: 'That is not there',
    fallbackDetail: 'Whatever this action pointed at no longer exists.',
    action: 'reload',
  },
  server_fault: {
    tone: 'crit',
    retryable: true,
    recoverability:
      'Recoverable: the server failed on its own side, and the same request may well succeed next time.',
    title: 'The server failed',
    fallbackDetail: 'The server could not complete the request.',
    action: 'retry',
  },
  cancelled: {
    tone: 'neutral',
    retryable: true,
    recoverability: 'Recoverable: nothing went wrong, the request was simply stopped early.',
    title: 'That was cancelled',
    fallbackDetail: 'The request stopped before it finished.',
    action: 'retry',
  },
  unsupported_client: {
    tone: 'crit',
    retryable: false,
    recoverability:
      'NOT recoverable by retrying: this build speaks a version the server does not, and repeating the request sends the same version.',
    title: 'This app is out of date',
    fallbackDetail: 'The server is speaking a version this app does not know.',
    action: 'reload',
  },
  unknown: {
    tone: 'crit',
    retryable: false,
    recoverability:
      'Unknown: nothing could be established about this failure, so offering a remedy would be a guess.',
    title: 'Something went wrong',
    fallbackDetail: 'The app could not tell what failed. The details are in the developer console.',
  },
};

/** What each remedy's control says, at rest and while it is running. */
export const TOAST_ACTION_COPY: Readonly<
  Record<ToastActionName, { label: string; pendingLabel: string }>
> = {
  retry: { label: 'Retry', pendingLabel: 'Retrying…' },
  reload: { label: 'Reload', pendingLabel: 'Reloading…' },
  sign_in: { label: 'Sign in', pendingLabel: 'Signing in…' },
  request_access: { label: 'Request access', pendingLabel: 'Requesting access…' },
};

/**
 * What a control should read while its handler is running.
 *
 * A consumer that hand-builds an action may say so itself with
 * `ToastAction.pendingLabel`; this is the fallback, and it recognises the
 * kit's own four labels so a hand-built `Retry` still reads `Retrying…` rather
 * than something clumsier derived by suffixing.
 */
export function pendingLabelFor(label: string): string {
  for (const copy of Object.values(TOAST_ACTION_COPY)) {
    if (copy.label === label) return copy.pendingLabel;
  }
  return `${label}…`;
}

/**
 * The HTTP statuses this kit knows, and what each one means here.
 *
 * Exactly the statuses the instances router can emit (404, 409, 422, 500, 503 —
 * `python/lore_eden/instances/failures.py:43-51`) plus the four an authenticated
 * fetch client meets anywhere. A status that is not here resolves to `unknown`
 * rather than throwing: an unmapped status is a gap in this table, not a
 * failure of the app.
 */
export const HTTP_STATUS_KINDS: Readonly<Record<number, ToastErrorKind>> = {
  401: 'auth_expired',
  403: 'permission_denied',
  404: 'not_found',
  // Pessimistic by decision, not by oversight — see the file header.
  409: 'conflict',
  410: 'unsupported_client',
  422: 'validation_rejected',
  429: 'rate_limited',
  500: 'server_fault',
  502: 'server_unreachable',
  503: 'server_unreachable',
  504: 'timed_out',
};

/**
 * Transport-level failures, in both vocabularies the kit actually meets.
 *
 * Node and libuv raise an errno on `error.code`; a browser raises a `TypeError`
 * whose only distinguishing mark is the message `Failed to fetch`, or a
 * `DOMException` whose `name` is `AbortError` or `TimeoutError`. Both halves
 * are here because this kit is published for both, and a table with one half
 * silently resolves every failure on the other platform to `unknown`.
 */
export const TRANSPORT_ERROR_CODES: Readonly<Record<string, ToastErrorKind>> = {
  'ENOTFOUND': 'network_unreachable',
  'EAI_AGAIN': 'network_unreachable',
  'ENETUNREACH': 'network_unreachable',
  'EHOSTUNREACH': 'network_unreachable',
  'ECONNREFUSED': 'server_unreachable',
  'ECONNRESET': 'server_unreachable',
  'EPIPE': 'server_unreachable',
  'ETIMEDOUT': 'timed_out',
  'Failed to fetch': 'network_unreachable',
  'NetworkError': 'network_unreachable',
  'AbortError': 'cancelled',
  'TimeoutError': 'timed_out',
  'QuotaExceededError': 'quota_exhausted',
};

/**
 * The declared codes that are bare errno tokens, as one pattern.
 *
 * Derived from the table above rather than written beside it, so the scrub and
 * the classifier share one vocabulary instead of two that can drift. Only the
 * `E…` tokens are included: an errno has no innocent reading in a sentence a
 * person wrote, while `Failed to fetch` and `AbortError` are words, and a
 * pattern shaped like an errno — `E[A-Z]{2,}` — eats `ERROR`, `EXPECTED`,
 * `ENABLED` and `EDITOR` out of the only sentence explaining a failure.
 */
export const TRANSPORT_CODE_PATTERN = new RegExp(
  `\\b(?:${Object.keys(TRANSPORT_ERROR_CODES)
    .filter((code) => /^E[A-Z_]+$/.test(code))
    .join('|')})\\b`,
  'g',
);

/*
 * The header names a retry hint can arrive under.
 *
 * A caveat worth more than the table: `Retry-After` is **not** CORS-safelisted.
 * The default exposed set is exactly Cache-Control, Content-Language,
 * Content-Length, Content-Type, Expires, Last-Modified and Pragma, so
 * `response.headers.get(…)` returns null cross-origin unless the server sends
 * `Access-Control-Expose-Headers`. Without this note the first person to debug
 * a missing hint looks at the parser rather than at the server.
 */
export const RETRY_AFTER_HEADERS: readonly string[] = ['Retry-After', 'X-Retry-After'];
