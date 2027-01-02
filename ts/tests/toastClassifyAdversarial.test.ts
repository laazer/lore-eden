/**
 * The classification boundary, attacked by someone who has read its tests.
 *
 * `toastClassify.test.ts` drives R4, R6, R7, R8 and R9 as they are written.
 * This file asks what a classifier that passes all of it still gets wrong.
 * Seven shapes:
 *
 * 1. **R8(b) — "never throws" is driven with inputs that cannot throw.** Every
 *    value in the existing list survives `String(value)`. The ones that do not
 *    are ordinary in a browser: an object with a null prototype, a `Symbol`, a
 *    `BigInt`, a circular object, and an `Error` whose `message` is a getter
 *    that throws. A classifier is the one module in the kit that is *only ever*
 *    called from a catch block, so a throw here replaces a reported failure
 *    with an unreported one.
 * 2. **R6 — "leaves nothing printable" is driven with one fixture.** `HTTP 409`
 *    scrubs to the empty string exactly. The realistic residue is *whitespace*:
 *    `'ECONNREFUSED '` scrubs to `' '`, and a fallback keyed on `=== ''`
 *    renders a blank line under the title and loses the kind's own sentence.
 * 3. **R6 — the does-not-damage half has three fixtures and no uppercase word
 *    in any of them.** `E[A-Z]{2,}` unanchored eats `ERROR`, `EXPECTED` and
 *    `ENABLED` out of a sentence a server author wrote. See the block below
 *    for why this file asserts the table-driven reading; it is the one place
 *    here that is a *tightening* rather than a gap, and it is marked.
 * 4. **R6 — the fallback copy is never itself scrubbed.** A `fallbackDetail`
 *    reading "The server returned HTTP 500" would carry a status into the
 *    surface through the one door the scrub does not watch.
 * 5. **R7 — zero is the value the field exists to carry, and the one a falsy
 *    check eats.** `Retry-After: 0` is a legitimate header. So is the inverse
 *    defect: `parseInt('12abc')` is `12`, so a lenient parse invents an
 *    interval from a header it could not read — AC7's own prohibition.
 * 6. **R5/R8 — "offered" and "supplied" are checked in one direction.** The
 *    existing cases prove a handler that *was* supplied renders. Nothing
 *    proves a handler the kind does **not** offer stays out, which is how a
 *    Retry lands on a `retryable: false` kind without the enumerated table
 *    test ever going red.
 * 7. **R6 — the diagnostic channel has one listener in every case.** A second
 *    listener, and a listener that throws, are both what a real consumer
 *    installs.
 *
 * Every case is deterministic: no clock, no randomness, no network.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { InstancesApiError } from '../src/instances/client';
import { classifyFailure } from '../src/controls/classifyFailure';
import {
  onToastDiagnostic,
  reportToastDiagnostic,
  scrubDiagnostics,
} from '../src/controls/toastDiagnostics';
import {
  HTTP_STATUS_KINDS,
  TOAST_ERROR_KINDS,
  TRANSPORT_ERROR_CODES,
  type ToastActionName,
  type ToastErrorKind,
} from '../src/controls/toastErrorKinds';

const kindNames = (): ToastErrorKind[] => Object.keys(TOAST_ERROR_KINDS) as ToastErrorKind[];

/** The four names a kind may offer, per the test-design artifact's §2. */
const ACTION_NAMES: ToastActionName[] = ['retry', 'reload', 'sign_in', 'request_access'];

/** A handler for every name, so what is rendered is decided by the kind alone. */
function allHandlers(record: (name: ToastActionName) => void): Record<ToastActionName, () => void> {
  return {
    retry: () => record('retry'),
    reload: () => record('reload'),
    sign_in: () => record('sign_in'),
    request_access: () => record('request_access'),
  };
}

/** Every handler except the one named — the inversion D8 is silent about. */
function handlersExcept(
  excluded: ToastActionName | undefined,
  record: (name: ToastActionName) => void,
): Partial<Record<ToastActionName, () => void>> {
  const handlers: Partial<Record<ToastActionName, () => void>> = allHandlers(record);
  if (excluded !== undefined) delete handlers[excluded];
  return handlers;
}

/** One error per table row, so the enumeration drives real classification. */
function errorsByKind(): { label: string; error: unknown; kind: ToastErrorKind }[] {
  return [
    ...Object.entries(HTTP_STATUS_KINDS).map(([status, kind]) => ({
      label: `HTTP ${status}`,
      error: new InstancesApiError(Number(status), 'The request did not succeed'),
      kind,
    })),
    ...Object.entries(TRANSPORT_ERROR_CODES).map(([code, kind]) => ({
      label: `transport ${code}`,
      error: Object.assign(new Error('The request did not succeed'), { code }),
      kind,
    })),
  ];
}

function withHeaders(error: Error, headers: Record<string, string>): Error {
  return Object.assign(error, { headers: new Headers(headers) });
}

afterEach(() => {
  vi.restoreAllMocks();
});

// ── 1. The inputs that actually break a String(value) ─────────────────

describe('classifyFailure never throws, on the values that can make it (R8b, AC8 0feb47ee739b)', () => {
  const circular: Record<string, unknown> = { name: 'circular' };
  circular.self = circular;

  const hostile: { label: string; value: unknown }[] = [
    // `String(Object.create(null))` throws: no `toString`, no `Symbol.toPrimitive`.
    { label: 'an object with a null prototype', value: Object.create(null) as unknown },
    // `String(sym)` is the one special case that survives; a template
    // literal, `sym + ''` and `JSON.stringify` do not, and a `describeError`
    // that interpolates throws TypeError here.
    { label: 'a Symbol', value: Symbol('nope') },
    { label: 'a BigInt', value: BigInt(42) },
    { label: 'a circular object', value: circular },
    {
      label: 'an object whose toString throws',
      value: {
        toString() {
          throw new Error('toString exploded');
        },
      },
    },
    {
      label: 'an Error whose message getter throws',
      value: Object.defineProperty(new Error('placeholder'), 'message', {
        get() {
          throw new Error('message exploded');
        },
      }),
    },
    { label: 'a frozen Error', value: Object.freeze(new Error('frozen')) },
    { label: 'a function', value: function boom() {} },
    { label: 'a Promise', value: Promise.resolve('not an error') },
    { label: 'NaN', value: Number.NaN },
  ];

  for (const { label, value } of hostile) {
    it(`returns a well-formed failure for ${label}`, () => {
      // The classifier is the one module in the kit called only from a catch
      // block. A throw here replaces a reported failure with an unreported
      // one, and the operator sees nothing at all.
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
      let classified: ReturnType<typeof classifyFailure> | undefined;
      expect(() => {
        classified = classifyFailure(value);
      }, `classifyFailure threw on ${label}`).not.toThrow();
      expect(kindNames()).toContain(classified!.kind);
      expect(typeof classified!.title).toBe('string');
      expect(classified!.title.trim(), 'the title is blank').not.toBe('');
      expect(classified!.detail.trim(), 'the detail is blank').not.toBe('');
      expect(Array.isArray(classified!.actions)).toBe(true);
      consoleError.mockRestore();
    });
  }

  it('leaves the error it was handed exactly as it found it', () => {
    // A classifier that normalises in place edits an object the caller may
    // still log, re-throw or compare. Asserted on the own keys and the
    // message, which is what a reporter reads next.
    const error = Object.assign(new InstancesApiError(409, 'Port 8080 is already in use'), {
      headers: new Headers({ 'Retry-After': '120' }),
    });
    const keysBefore = Object.keys(error).sort();
    const messageBefore = error.message;
    classifyFailure(error);
    expect(Object.keys(error).sort()).toEqual(keysBefore);
    expect(error.message, 'the classifier scrubbed the caller’s own error in place').toBe(
      messageBefore,
    );
  });

  it('classifies the same error identically however many times it is asked', () => {
    const error = new InstancesApiError(503, 'The branch server is restarting');
    const first = classifyFailure(error);
    const second = classifyFailure(error);
    expect({ kind: second.kind, title: second.title, detail: second.detail }).toEqual({
      kind: first.kind,
      title: first.title,
      detail: first.detail,
    });
  });
});

// ── 2. The scrub leaves whitespace, not only the empty string ─────────

describe('the fallback fires on anything unprintable, not only on "" (R6, AC6 39a7c1bec7d6)', () => {
  const RESIDUE = [
    'ECONNREFUSED ',
    ' 409 ',
    'at run (/a/b.ts:3:9)',
    'HTTP 503',
    '   ',
    '',
    'ENOTFOUND ETIMEDOUT',
  ];

  for (const text of RESIDUE) {
    it(`scrubs ${JSON.stringify(text)} to nothing printable`, () => {
      expect(scrubDiagnostics(text).trim()).toBe('');
    });

    it(`falls back to the kind’s own sentence rather than rendering ${JSON.stringify(text)}`, () => {
      // The defect a `=== ''` check cannot see: `'ECONNREFUSED '` scrubs to a
      // single space, which is truthy, so the detail line renders blank and
      // the kind's sentence — the only remaining explanation — is dropped.
      const classified = classifyFailure(new InstancesApiError(500, text));
      expect(classified.detail.trim(), 'a blank detail reached the surface').not.toBe('');
      expect(classified.detail).toBe(TOAST_ERROR_KINDS[classified.kind].fallbackDetail);
    });
  }

  it('never returns a detail with leading or trailing whitespace', () => {
    for (const text of ['Request failed (409)', 'HTTP 409: conflict', 'Port 8080 is in use']) {
      const classified = classifyFailure(new InstancesApiError(409, text));
      expect(classified.detail, `${JSON.stringify(text)} left ragged whitespace`).toBe(
        classified.detail.trim(),
      );
    }
  });

  it('is idempotent, so a detail scrubbed twice is the detail scrubbed once', () => {
    // A second pass is reachable: a consumer re-classifying its own
    // `ClassifiedFailure`, or a retry path that re-reports the same message.
    // A scrub that keeps chewing eats a word on the second call only, which is
    // the hardest kind of defect to reproduce.
    const corpus = [
      'Request failed (409)',
      'HTTP 409: conflict',
      'Port 8080 is already in use',
      'Worktree 404 not found',
      'Timed out after 503 seconds',
      'connect ECONNREFUSED 127.0.0.1:8101',
      'Boom at run (/a/b.ts:3:9)',
      '409',
    ];
    for (const text of corpus) {
      const once = scrubDiagnostics(text);
      expect(scrubDiagnostics(once), `${JSON.stringify(text)} is not idempotent`).toBe(once);
    }
  });
});

// ── 3. The does-not-damage half, widened to uppercase words ───────────

/**
 * **A tightening, not a gap — the one place this file asks for more than D7.**
 *
 * D7 ratified `E[A-Z]{2,}` *unanchored* on the grounds that a transport code
 * "has no innocent reading". That is true of a code and false of the pattern:
 * it matches every all-caps word beginning with E, and `ERROR`, `EXPECTED` and
 * `ENABLED` all appear in sentences a server author writes for a person.
 * D7's own argument is that the asymmetry is total — "letting one bare status
 * through is cosmetic and visible; eating a word out of the only sentence
 * explaining a failure is silent and unrecoverable" — and that argument points
 * here.
 *
 * The implementation this asks for is one line, and it is the one AC8 already
 * wants: scrub the codes the declared `TRANSPORT_ERROR_CODES` table names,
 * rather than a pattern shaped like them. That keeps one vocabulary boundary
 * (AC8) instead of two, and the fixtures below are then derived from the table
 * rather than copied beside it.
 *
 * An implementer who keeps the unanchored pattern deletes this block and says
 * so; nothing else in this file depends on it.
 */
describe('the scrub does not eat an uppercase word out of a sentence (R6, AC6 39a7c1bec7d6)', () => {
  const INNOCENT = [
    'ERROR while reading the worktree',
    'EXPECTED the branch to be clean',
    'The preview is ENABLED for this branch',
    'Set EDITOR before running this again',
  ];

  it('control: none of these words is a code the table declares', () => {
    // Over a corpus that did contain a declared code, the assertion below
    // would be asking the scrub to leave a code in place.
    const declared = Object.keys(TRANSPORT_ERROR_CODES);
    const collisions = INNOCENT.filter((text) =>
      declared.some((code) => text.includes(code)),
    );
    expect(collisions).toEqual([]);
  });

  it('returns a sentence containing an uppercase word verbatim', () => {
    for (const text of INNOCENT) {
      expect(scrubDiagnostics(text), 'the unanchored E[A-Z]{2,} ate a word').toBe(text);
    }
  });

  it('still removes every transport code the table declares', () => {
    // The other direction, enumerated from the table so a code added later is
    // covered without editing this file.
    for (const code of Object.keys(TRANSPORT_ERROR_CODES)) {
      if (!/^E[A-Z_]+$/.test(code)) continue;
      const scrubbed = scrubDiagnostics(`connect ${code} 127.0.0.1:8101`);
      expect(scrubbed, `${code} survived the scrub`).not.toMatch(new RegExp(code));
    }
  });
});

describe('the fallback copy carries no diagnostics of its own (R6, AC6 39a7c1bec7d6)', () => {
  it('leaves every declared fallbackDetail unchanged when scrubbed', () => {
    // The door the scrub does not watch: a `fallbackDetail` reading "The
    // server returned HTTP 500" puts a status on the surface by the back way,
    // and the detail test only ever scrubs the upstream message.
    const offenders = kindNames().filter(
      (kind) =>
        scrubDiagnostics(TOAST_ERROR_KINDS[kind].fallbackDetail) !==
        TOAST_ERROR_KINDS[kind].fallbackDetail,
    );
    expect(offenders, 'a kind’s own fallback copy carries a status or a code').toEqual([]);
  });

  it('leaves every declared title unchanged when scrubbed', () => {
    const offenders = kindNames().filter((kind) => {
      const title = TOAST_ERROR_KINDS[kind].title;
      return typeof title === 'string' && scrubDiagnostics(title) !== title;
    });
    expect(offenders).toEqual([]);
  });

  it('never puts a status in the title of a classified failure', () => {
    for (const { label, error } of errorsByKind()) {
      const classified = classifyFailure(error);
      expect(classified.title, `${label} leaked a status into the title`).not.toMatch(/\d{3}/);
    }
  });
});

// ── 4. The retry hint, at its boundaries ──────────────────────────────

describe('the retry hint is read, not guessed (R7, AC7 30b914b5175a)', () => {
  it('carries a zero the source actually sent', () => {
    // `Retry-After: 0` is a legitimate header meaning "now". It is also
    // exactly the value a falsy guard drops — and AC7's prohibition on "a
    // stand-in 0" is about inventing one, not about erasing a real one.
    const classified = classifyFailure(
      withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': '0' }),
    );
    expect(classified.retryAfter, 'a real zero was read as absent').toEqual({ seconds: 0 });
    expect('retryAfter' in classified).toBe(true);
  });

  const UNREADABLE: { header: string; why: string }[] = [
    { header: '12abc', why: 'parseInt would invent 12 from a header it could not read' },
    { header: '1e3', why: 'an exponent is not delay-seconds' },
    { header: '-5', why: 'a negative delay is not a delay' },
    { header: '', why: 'an empty header value is not a hint' },
    { header: 'soon', why: 'neither wire format' },
    { header: 'NaN', why: 'Number() would yield NaN and a lenient check would store it' },
  ];

  for (const { header, why } of UNREADABLE) {
    it(`leaves the key absent for Retry-After: ${JSON.stringify(header)} — ${why}`, () => {
      const classified = classifyFailure(
        withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': header }),
      );
      expect('retryAfter' in classified, `${JSON.stringify(header)} was stored`).toBe(false);
      expect(JSON.stringify(classified)).not.toMatch(/retryAfter/);
    });
  }

  it('carries a large delay without clamping or overflowing it', () => {
    const classified = classifyFailure(
      withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': '2147483648' }),
    );
    expect(classified.retryAfter).toEqual({ seconds: 2147483648 });
  });

  it('never carries both wire forms at once', () => {
    for (const header of ['120', 'Wed, 24 Dec 2026 10:00:00 GMT']) {
      const classified = classifyFailure(
        withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': header }),
      );
      const hint = classified.retryAfter as Record<string, unknown>;
      const keys = Object.keys(hint).sort();
      expect(keys.length, `${header} produced ${JSON.stringify(hint)}`).toBe(1);
    }
  });

  it('reads no clock on the delay-seconds path either', () => {
    // The existing case pins the clock only on the http-date path, which is
    // where the temptation is. A `Date.now()` on the seconds path — to store
    // an absolute deadline — is the same defect arriving from the other side,
    // and it makes the queue inexact under fake timers.
    //
    // The console is mocked first, and has to be: `classifyFailure` reports
    // every classification to the developer channel, and vitest timestamps
    // each intercepted `console.error` with its own `Date.now`. Without this
    // the spy counts the runner's reads as the classifier's.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const now = vi.spyOn(Date, 'now');
    classifyFailure(withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': '120' }));
    const clockReads = now.mock.calls.length;
    now.mockRestore();
    consoleError.mockRestore();
    expect(clockReads, 'classifyFailure read the clock on the delay-seconds path').toBe(0);
  });

  it('sets no hint on a failure whose source carries no headers at all', () => {
    for (const { label, error } of errorsByKind()) {
      const classified = classifyFailure(error);
      expect('retryAfter' in classified, `${label} invented a retry hint`).toBe(false);
    }
  });
});

// ── 5. Offered against supplied, in both directions ───────────────────

describe('the kit renders only the action its kind offers (R5/D8, AC5 4bfaf8ac753e)', () => {
  it('control: the four action names cover every action the table declares', () => {
    const declared = kindNames()
      .map((kind) => TOAST_ERROR_KINDS[kind].action)
      .filter((action): action is ToastActionName => action !== undefined);
    const strays = declared.filter((action) => !ACTION_NAMES.includes(action));
    expect(strays, 'a kind offers an action name nothing can supply a handler for').toEqual([]);
    expect(declared.length, 'no kind offers any action; the cases below prove nothing')
      .toBeGreaterThan(0);
  });

  it('ignores every handler the kind did not ask for', () => {
    // The inversion the existing suite cannot see. A classifier that renders
    // whatever the caller supplied puts a Retry on `permission_denied` the
    // moment one consumer passes a retry handler for its other call sites —
    // and the enumerated table test stays green, because the table is right.
    const called: ToastActionName[] = [];
    for (const { label, error, kind } of errorsByKind()) {
      const offered = TOAST_ERROR_KINDS[kind].action;
      const classified = classifyFailure(error, {
        title: 'Launch failed',
        actions: handlersExcept(offered, (name) => called.push(name)),
      });
      expect(classified.actions, `${label} rendered an action it was not offered`).toHaveLength(0);
    }
    expect(called, 'a handler ran during classification').toEqual([]);
  });

  it('renders exactly the offered action when its handler is supplied', () => {
    for (const { label, error, kind } of errorsByKind()) {
      const offered = TOAST_ERROR_KINDS[kind].action;
      const called: ToastActionName[] = [];
      const classified = classifyFailure(error, {
        title: 'Launch failed',
        actions: allHandlers((name) => called.push(name)),
      });
      expect(classified.actions, `${label} did not render its offered action`).toHaveLength(
        offered === undefined ? 0 : 1,
      );
      if (offered === undefined) continue;
      classified.actions[0].run();
      expect(called, `${label} wired the wrong handler`).toEqual([offered]);
    }
  });

  it('never offers more than one action, and never more than one primary', () => {
    for (const { label, error } of errorsByKind()) {
      const classified = classifyFailure(error, {
        title: 'Launch failed',
        actions: allHandlers(() => undefined),
      });
      expect(classified.actions.length, `${label} offered several actions`).toBeLessThanOrEqual(1);
      expect(
        classified.actions.filter((action) => action.primary === true).length,
        `${label} offered two primary actions`,
      ).toBeLessThanOrEqual(1);
    }
  });

  it('never wires a retry handler onto a kind declared not retryable', () => {
    // AC9 at the instance level: the enumerated table test asserts the
    // *declaration*, and this asserts what `classifyFailure` actually builds
    // when a caller supplies every handler it has.
    const offenders: string[] = [];
    for (const { label, error, kind } of errorsByKind()) {
      if (TOAST_ERROR_KINDS[kind].retryable) continue;
      const called: ToastActionName[] = [];
      const classified = classifyFailure(error, {
        title: 'Launch failed',
        actions: allHandlers((name) => called.push(name)),
      });
      for (const action of classified.actions) action.run();
      if (called.includes('retry')) offenders.push(`${label} (${kind})`);
    }
    expect(offenders, 'a non-retryable kind was given a Retry').toEqual([]);
  });

  it('tolerates an actions map with no entries, and one with every entry undefined', () => {
    const empty = classifyFailure(new InstancesApiError(401, 'Session expired'), { actions: {} });
    expect(empty.actions).toEqual([]);
    const undefinedHandlers = classifyFailure(new InstancesApiError(401, 'Session expired'), {
      actions: { sign_in: undefined },
    });
    expect(undefinedHandlers.actions, 'an undefined handler rendered a dead button').toEqual([]);
  });
});

// ── 6. The developer channel, with more than one consumer ─────────────

describe('the developer channel fans out to every listener (R6, AC6 39a7c1bec7d6)', () => {
  it('delivers to two listeners, in registration order', () => {
    const seen: string[] = [];
    const offFirst = onToastDiagnostic(() => seen.push('first'));
    const offSecond = onToastDiagnostic(() => seen.push('second'));
    try {
      reportToastDiagnostic({ kind: 'unknown', message: 'Boom' });
    } finally {
      offFirst();
      offSecond();
    }
    expect(seen).toEqual(['first', 'second']);
  });

  it('keeps delivering when one listener throws, and reports that it did', () => {
    // A consumer forwarding to its own reporting service is the stated use,
    // and a reporting service that is down throws. Losing the rest of the
    // fan-out would lose the only record of the original failure.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    let reached = false;
    const offThrower = onToastDiagnostic(() => {
      throw new Error('reporter is down');
    });
    const offQuiet = onToastDiagnostic(() => {
      reached = true;
    });
    try {
      expect(() =>
        reportToastDiagnostic({ kind: 'unknown', message: 'Boom' }),
      ).not.toThrow();
    } finally {
      offThrower();
      offQuiet();
    }
    expect(reached, 'one listener throwing stopped the fan-out').toBe(true);
    expect(consoleError).toHaveBeenCalled();
  });

  it('does not let a listener throwing break the classification that reported it', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const off = onToastDiagnostic(() => {
      throw new Error('reporter is down');
    });
    try {
      const classified = classifyFailure(new InstancesApiError(409, 'Port 8080 is already in use'));
      expect(classified.kind).toBe('conflict');
    } finally {
      off();
    }
    expect(consoleError).toHaveBeenCalled();
  });

  it('unregisters idempotently and leaves the other listeners alone', () => {
    const seen: string[] = [];
    const offFirst = onToastDiagnostic(() => seen.push('first'));
    const offSecond = onToastDiagnostic(() => seen.push('second'));
    offFirst();
    offFirst();
    try {
      reportToastDiagnostic({ kind: 'unknown', message: 'Boom' });
    } finally {
      offSecond();
    }
    expect(seen).toEqual(['second']);
  });

  it('reports a message for a thrown value that has none', () => {
    // The channel is the one place the raw text must survive. For a thrown
    // string or object there is no `.message`, and a channel that forwards
    // `undefined` hands the developer nothing at all.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const seen: string[] = [];
    const off = onToastDiagnostic((entry) => seen.push(entry.message));
    try {
      classifyFailure('the worktree is locked');
    } finally {
      off();
    }
    consoleError.mockRestore();
    expect(seen).toHaveLength(1);
    expect(seen[0]).toContain('the worktree is locked');
  });

  it('registers no listener of its own that outlives a classification', () => {
    // A module-level channel is shared process-wide; a classifier that
    // subscribed per call would grow one listener per failure and deliver
    // every later diagnostic N times.
    const seen: string[] = [];
    for (let index = 0; index < 5; index += 1) {
      classifyFailure(new InstancesApiError(500, 'Request failed'));
    }
    const off = onToastDiagnostic((entry) => seen.push(entry.message));
    try {
      reportToastDiagnostic({ kind: 'unknown', message: 'Boom' });
    } finally {
      off();
    }
    expect(seen).toHaveLength(1);
  });
});
