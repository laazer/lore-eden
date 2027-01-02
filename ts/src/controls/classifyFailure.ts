/**
 * The one boundary where an upstream failure becomes a classified one.
 *
 * Everything a toast decides — its tone, whether it leaves on a timer, which
 * control it offers — is read from `TOAST_ERROR_KINDS[kind]`. Nothing is read
 * from the words. A server author rewording "the branch server is restarting"
 * into "upstream is unavailable" therefore cannot change which recovery an
 * operator is offered, which is the property this module exists to hold.
 *
 * ## It is only ever called from a catch block, so it never throws
 *
 * Whatever it is handed — `undefined`, a `Symbol`, a `BigInt`, an object with
 * a null prototype, an `Error` whose `message` getter throws — it returns a
 * well-formed `ClassifiedFailure`. A throw here would replace a reported
 * failure with an unreported one, and the operator would see nothing at all.
 *
 * ## Two channels, and the one that is never dropped
 *
 * The surface gets the scrubbed detail. The **developer** gets the unscrubbed
 * string, the kind, the status and the stack, through `reportToastDiagnostic`,
 * on every single classification. Scrubbing is not discarding.
 *
 * ## It reads no clock
 *
 * A retry hint travels in the shape it arrived in — `{ seconds }` or `{ at }`.
 * Converting the http-date form to seconds would need the current time, and
 * the queue's arithmetic has to be exact under fake timers. Erasing the date
 * form instead is the same defect inverted: the source *did* tell us.
 */

import { describeError } from '../util/errors';
import { devError } from '../util/devLog';
import type { ToastTone } from './feedback';
import { reportToastDiagnostic, scrubDiagnostics } from './toastDiagnostics';
import {
  HTTP_STATUS_KINDS,
  RETRY_AFTER_HEADERS,
  TOAST_ACTION_COPY,
  TOAST_ERROR_KINDS,
  TRANSPORT_ERROR_CODES,
  type ToastActionName,
  type ToastErrorKind,
} from './toastErrorKinds';

/**
 * A remedy, as a control the toast can render.
 *
 * `run` may return a promise: the host swaps the control for a disabled
 * in-flight one until it settles, and a `void` return settles immediately.
 * Without the promise form there is no moment at which a remedy is running,
 * and the in-place control swap has no trigger.
 */
export interface ToastAction {
  label: string;
  run: () => void | Promise<unknown>;
  /** At most one per toast. */
  primary?: boolean;
  /** What the control reads while `run` is in flight. Derived when omitted. */
  pendingLabel?: string;
}

/**
 * How long until the source says it is worth trying again, in the shape the
 * source said it.
 *
 * Two wire formats, carried unconverted — see the module header.
 */
export type RetryAfterHint = { seconds: number } | { at: string };

export interface ClassifiedFailure {
  kind: ToastErrorKind;
  title: string;
  /** Scrubbed. Never carries a protocol code, a status or a stack frame. */
  detail: string;
  actions: ToastAction[];
  /**
   * Present **only** when the source actually sent a hint. Never a stand-in
   * zero, never an invented interval: absent and "try again now" are different
   * facts and the field keeps them apart.
   */
  retryAfter?: RetryAfterHint;
}

export interface ClassifyOptions {
  /** Overrides the kind's own headline — "Launch failed" rather than "The server failed". */
  title?: string;
  /**
   * The handlers this caller can actually perform.
   *
   * The kind declares which remedy it *offers*; a remedy with no handler here
   * renders no control at all. The kit has no router, no auth and no session,
   * so a Sign in button it could not honour would be a sentence wearing a
   * button's clothes.
   */
  actions?: Partial<Record<ToastActionName, (() => void | Promise<unknown>) | undefined>>;
}

/**
 * How long a toast of each tone stays, when it has no remedy to withdraw.
 *
 * The two loud tones carry no number at all: an error or a warning waits to be
 * dismissed, and a confirmation or an information notice leaves on its own.
 * `warn` held 7000 until lor-what-new-133 and that was the same failure as
 * 3000 with a longer fuse — the operator does not control when they look, and
 * a warning that has withdrawn itself is indistinguishable from one that was
 * never raised. The two calm tones keep their numbers, which is what makes
 * sticky a decision about severity rather than the table's default.
 */
const TONE_DURATION_MS: Readonly<Record<ToastTone, number | undefined>> = {
  crit: undefined,
  warn: undefined,
  neutral: 5000,
  ok: 4000,
};

/**
 * How long this toast should stay, or `undefined` for "until dismissed".
 *
 * Gated on whether the toast carries a **remedy**, not on its tone. WCAG SC
 * 2.2.1's own Understanding document uses a toast as its worked example and
 * makes the deciding test whether the same information *or the same function*
 * is available elsewhere — and a toast whose action button is the only place
 * that function exists fails it at Level A when the button is withdrawn on a
 * timer. Tone is the wrong axis: a `neutral` toast with an Undo is the same
 * timed withdrawal as a `warn` one with a Retry.
 *
 * The dismiss control is deliberately not an entry in `actions`, which is what
 * makes this rule cheap: a toast whose only control is the × still gets a
 * timer, because there is no remedy to lose.
 *
 * A retry hint keeps a toast as well, for the same reason one step along: a
 * toast reading "Try again in 2 minutes." that withdraws itself after seven
 * seconds takes the instruction away long before the moment it names, and the
 * operator is left with neither the wait nor the reason for it.
 */
export function durationFor(input: {
  tone: ToastTone;
  actions?: readonly ToastAction[];
  retryAfter?: RetryAfterHint;
}): number | undefined {
  if ((input.actions?.length ?? 0) > 0) return undefined;
  if (input.retryAfter !== undefined) return undefined;
  return TONE_DURATION_MS[input.tone];
}

/** A property read that survives a hostile object, because the caller is a catch block. */
function readProperty(source: unknown, key: string): unknown {
  if (source === null || (typeof source !== 'object' && typeof source !== 'function')) {
    return undefined;
  }
  try {
    return (source as Record<string, unknown>)[key];
  } catch (error) {
    // A getter that throws is worth saying out loud — but not worth losing the
    // whole report over, which is what re-throwing here would cost.
    devError(`[toast] could not read \`${key}\` off a thrown value`, true, error);
    return undefined;
  }
}

/** `describeError`, which reads `.message` and can therefore meet a throwing getter. */
function readMessage(error: unknown): string {
  try {
    return describeError(error, '');
  } catch (failure) {
    devError('[toast] a thrown value refused to describe itself', true, failure);
    return '';
  }
}

/** Exactly `<delay-seconds>`: a lenient parse would invent 12 out of `12abc`. */
const DELAY_SECONDS = /^\d+$/;

/** RFC 9110's preferred IMF-fixdate. Matched rather than parsed, so no clock is read. */
const HTTP_DATE = /^[A-Za-z]{3}, \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT$/;

function parseRetryAfter(value: string): RetryAfterHint | undefined {
  const trimmed = value.trim();
  if (DELAY_SECONDS.test(trimmed)) {
    const seconds = Number(trimmed);
    return Number.isSafeInteger(seconds) ? { seconds } : undefined;
  }
  if (HTTP_DATE.test(trimmed)) return { at: trimmed };
  return undefined;
}

function readRetryAfter(error: unknown): RetryAfterHint | undefined {
  const headers = readProperty(error, 'headers');
  const get = readProperty(headers, 'get');
  if (typeof get !== 'function') return undefined;
  for (const name of RETRY_AFTER_HEADERS) {
    let raw: unknown;
    try {
      raw = (get as (header: string) => unknown).call(headers, name);
    } catch (failure) {
      // silent-ok: a header the transport refuses to hand over means there is
      // no retry hint, which is a fact the surface already renders correctly
      // by showing nothing. Telling the operator that a header read failed
      // would put a diagnostic in front of them for a sentence they would
      // never have seen anyway; the developer channel gets it instead.
      devError(`[toast] reading the \`${name}\` header failed`, true, failure);
      continue;
    }
    if (typeof raw !== 'string') continue;
    const hint = parseRetryAfter(raw);
    if (hint !== undefined) return hint;
  }
  return undefined;
}

/**
 * Which kind this failure is, from its structure first and its words last.
 *
 * The status is read off the field the client puts it on, never parsed out of
 * a message: `instances/client.ts:45-59` puts the server's person-written
 * sentence in `.message` and the status on `.status`, so a classifier reading
 * the message would meet "Port 8080 is already in use" and find nothing.
 *
 * The message is consulted only for the browser's own fetch rejection, whose
 * `TypeError: Failed to fetch` carries no code and no distinguishing name —
 * and only against tokens this kit declared, never against a pattern.
 */
function resolveKind(error: unknown, message: string): ToastErrorKind {
  const status = readProperty(error, 'status');
  if (typeof status === 'number') {
    const byStatus = HTTP_STATUS_KINDS[status];
    if (byStatus !== undefined) return byStatus;
  }
  for (const key of ['code', 'name']) {
    const value = readProperty(error, key);
    if (typeof value !== 'string') continue;
    const byToken = TRANSPORT_ERROR_CODES[value];
    if (byToken !== undefined) return byToken;
  }
  for (const [token, kind] of Object.entries(TRANSPORT_ERROR_CODES)) {
    if (message.includes(token)) return kind;
  }
  return 'unknown';
}

/**
 * Turn anything that was thrown into a failure a toast can render.
 *
 * The error is left exactly as it was found: a classifier that normalised in
 * place would edit an object the caller may still log, re-throw or compare.
 */
export function classifyFailure(error: unknown, options?: ClassifyOptions): ClassifiedFailure {
  const raw = readMessage(error);
  const kind = resolveKind(error, raw);
  const spec = TOAST_ERROR_KINDS[kind];

  const status = readProperty(error, 'status');
  const stack = readProperty(error, 'stack');
  reportToastDiagnostic({
    kind,
    // The developer channel is the one place the unscrubbed text survives.
    message: raw === '' ? `${spec.title} (the thrown value carried no readable message)` : raw,
    status: typeof status === 'number' ? status : undefined,
    stack: typeof stack === 'string' ? stack : undefined,
  });

  // Whitespace, not just the empty string: `'ECONNREFUSED '` scrubs to a single
  // space, which is truthy, and a `=== ''` check would render a blank line
  // where the kind's own sentence — the only explanation left — belongs.
  const scrubbed = scrubDiagnostics(raw).trim();
  const detail = scrubbed === '' ? spec.fallbackDetail : scrubbed;

  const offered = spec.action;
  const handler = offered === undefined ? undefined : options?.actions?.[offered];
  const actions: ToastAction[] =
    offered === undefined || handler === undefined
      ? []
      : [
          {
            label: TOAST_ACTION_COPY[offered].label,
            pendingLabel: TOAST_ACTION_COPY[offered].pendingLabel,
            run: handler,
            primary: true,
          },
        ];

  const classified: ClassifiedFailure = {
    kind,
    title: options?.title ?? spec.title,
    detail,
    actions,
  };
  // Assigned rather than spread with `undefined`, so an absent hint leaves the
  // key absent: `'retryAfter' in failure` is the assertion, and a key holding
  // `undefined` would pass a truthiness check and fail that one.
  const hint = readRetryAfter(error);
  if (hint !== undefined) classified.retryAfter = hint;
  return classified;
}
