/**
 * Classification, the scrub, the two channels and the retry hint — R4, R6, R7,
 * R8, R9.
 *
 * The half of this ticket that is not a port. loregarden's store hands a toast
 * a *sentence*; nine of the twelve criteria are about handing it a *class*, and
 * every assertion below is about the class surviving a reworded sentence.
 *
 * ## Two tests here enumerate rather than list
 *
 * Spec §3. `every table value is a ToastErrorKind` (R8a) and `no kind with
 * retryable: false offers Retry` (R9a) walk `TOAST_ERROR_KINDS` and the
 * normalization tables themselves. A hand-copied list of the fifteen members
 * rots the moment the table grows and then asserts nothing — and the defect
 * both criteria exist to stop is a *future* member collapsed into a neighbour,
 * not the two already separated. The fifteen are pinned once, by name, in
 * `the closed union` below; nothing else restates them.
 *
 * ## The retry hint is tested from a synthetic error, never from the client
 *
 * `ts/src/instances/client.ts:45-59`'s `failure()` reads the body and discards
 * the response's headers entirely, so `Retry-After` is unreachable through the
 * only fetch client in the tree. Testing it through the client would therefore
 * pin the *absence* as if it were the behaviour. The fixtures below carry their
 * own `headers`, which is the shape `classifyFailure` reads.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { InstancesApiError } from '../src/instances/client';
import { classifyFailure, durationFor } from '../src/controls/classifyFailure';
import {
  onToastDiagnostic,
  reportToastDiagnostic,
  scrubDiagnostics,
} from '../src/controls/toastDiagnostics';
import {
  HTTP_STATUS_KINDS,
  RETRY_AFTER_HEADERS,
  TOAST_ERROR_KINDS,
  TRANSPORT_ERROR_CODES,
  type ToastErrorKind,
} from '../src/controls/toastErrorKinds';

/** The runtime view of the union — the table's own keys, not a second list. */
const kindNames = (): ToastErrorKind[] => Object.keys(TOAST_ERROR_KINDS) as ToastErrorKind[];

/**
 * A thrown value carrying the headers a real response would have had.
 *
 * `InstancesApiError` has no `headers` field and `failure()` never populates
 * one, so this is deliberately a *synthetic* source: it models a caller that
 * could read the header, which is the only condition under which AC7's field
 * is ever set.
 */
function withHeaders(error: Error, headers: Record<string, string>): Error {
  return Object.assign(error, { headers: new Headers(headers) });
}

afterEach(() => {
  vi.restoreAllMocks();
});

// ── R8 / §1 — the closed union and the one normalization boundary ─────

describe('the closed union (R8, AC8 0feb47ee739b)', () => {
  /**
   * The fifteen, fixed by the spec's §1 and restated here exactly once.
   *
   * This is the census every enumerating test below walks, so it is the one
   * place a member may be added or removed, and doing so is a visible edit to
   * a named list rather than a silent widening.
   */
  const FIFTEEN: ToastErrorKind[] = [
    'auth_expired',
    'auth_invalid',
    'permission_denied',
    'rate_limited',
    'quota_exhausted',
    'network_unreachable',
    'server_unreachable',
    'timed_out',
    'conflict',
    'validation_rejected',
    'not_found',
    'server_fault',
    'cancelled',
    'unsupported_client',
    'unknown',
  ];

  it('declares exactly those fifteen members and no others', () => {
    expect(kindNames().sort()).toEqual([...FIFTEEN].sort());
  });

  it('gives every member a tone, a retryable flag and a fallback detail', () => {
    const incomplete = kindNames().filter((kind) => {
      const spec = TOAST_ERROR_KINDS[kind];
      return (
        typeof spec.tone !== 'string' ||
        typeof spec.retryable !== 'boolean' ||
        typeof spec.fallbackDetail !== 'string' ||
        spec.fallbackDetail.trim() === ''
      );
    });
    expect(incomplete).toEqual([]);
  });

  it('gives the terminal kind D9’s copy verbatim', () => {
    expect(TOAST_ERROR_KINDS.unknown.title).toBe('Something went wrong');
    expect(TOAST_ERROR_KINDS.unknown.fallbackDetail).toBe(
      'The app could not tell what failed. The details are in the developer console.',
    );
  });
});

describe('upstream vocabularies are normalized at one boundary (R8, AC8 0feb47ee739b)', () => {
  it('control: the tables are not empty, so the totality assertion has rows to walk', () => {
    expect(Object.keys(HTTP_STATUS_KINDS).length).toBeGreaterThan(0);
    expect(Object.keys(TRANSPORT_ERROR_CODES).length).toBeGreaterThan(0);
    expect(RETRY_AFTER_HEADERS.length).toBeGreaterThan(0);
  });

  it('resolves every table value to a member of the union (8a)', () => {
    const members = new Set<string>(kindNames());
    const strays = [
      ...Object.entries(HTTP_STATUS_KINDS).map(([key, kind]) => [`HTTP_STATUS_KINDS[${key}]`, kind]),
      ...Object.entries(TRANSPORT_ERROR_CODES).map(([key, kind]) => [
        `TRANSPORT_ERROR_CODES[${key}]`,
        kind,
      ]),
    ].filter(([, kind]) => !members.has(kind as string));
    expect(strays).toEqual([]);
  });

  it('maps every status the instances router emits', () => {
    // `python/lore_eden/instances/failures.py:43-51` emits exactly these five;
    // a status the kit's only transport can produce and the table cannot name
    // falls to `unknown` and loses its remedy.
    for (const status of [404, 409, 422, 500, 503]) {
      expect(HTTP_STATUS_KINDS[status], `HTTP ${status} is unmapped`).toBeDefined();
    }
  });

  it('maps both transport vocabularies, because the kit runs in a browser and in Node', () => {
    for (const code of ['ENOTFOUND', 'ECONNREFUSED', 'ETIMEDOUT']) {
      expect(TRANSPORT_ERROR_CODES[code], `libuv ${code} is unmapped`).toBeDefined();
    }
    for (const code of ['AbortError', 'TimeoutError']) {
      expect(TRANSPORT_ERROR_CODES[code], `the browser's ${code} is unmapped`).toBeDefined();
    }
  });

  it('classifies the browser’s own fetch rejection, which carries no code at all', () => {
    // `TypeError: Failed to fetch` has no `.code`; it is identified by its
    // message, which is why the browser half of the table exists.
    const classified = classifyFailure(new TypeError('Failed to fetch'));
    expect(classified.kind).toBe('network_unreachable');
  });

  it('resolves an unmatched code to unknown rather than throwing (8b)', () => {
    const classified = classifyFailure(Object.assign(new Error('nope'), { code: 'EWHATEVER' }));
    expect(classified.kind).toBe('unknown');
  });

  it('never throws, whatever it is fed (8b)', () => {
    const inputs: unknown[] = [undefined, null, '', 'a string', {}, 42, [], new Error('x')];
    for (const input of inputs) {
      const classified = classifyFailure(input);
      expect(kindNames(), `classifyFailure(${String(input)}) returned a stray kind`).toContain(
        classified.kind,
      );
      expect(typeof classified.title).toBe('string');
      expect(typeof classified.detail).toBe('string');
      expect(Array.isArray(classified.actions)).toBe(true);
    }
  });

  it('reads the status structurally from InstancesApiError, never out of its message', () => {
    // `client.ts:45-59` puts the server's person-written detail in `.message`
    // and the status on `.status`. A classifier that parsed the message would
    // read "Port 8080 is already in use" and find nothing.
    const classified = classifyFailure(new InstancesApiError(409, 'Port 8080 is already in use'));
    expect(classified.kind).toBe('conflict');
    expect(classified.detail).toBe('Port 8080 is already in use');
  });
});

// ── R9 — look-alikes stay apart ───────────────────────────────────────

describe('two failures that look the same but need opposite remedies stay apart (R9, AC9 08183c09b7a4)', () => {
  it('never offers Retry on a kind declared not retryable (9a, enumerated)', () => {
    const offenders = kindNames()
      .filter((kind) => !TOAST_ERROR_KINDS[kind].retryable)
      .filter((kind) => TOAST_ERROR_KINDS[kind].action === 'retry')
      .map((kind) => `${kind}: retryable false, offers retry`);
    expect(offenders).toEqual([]);
  });

  it('control: some kind IS declared not retryable, so the filter above is not empty', () => {
    // Over a table where every member is retryable the assertion above is
    // green for nothing.
    expect(kindNames().filter((kind) => !TOAST_ERROR_KINDS[kind].retryable).length).toBeGreaterThan(
      0,
    );
  });

  it('keeps auth_expired and permission_denied as distinct members of opposite recoverability', () => {
    expect(TOAST_ERROR_KINDS.auth_expired.retryable).toBe(true);
    expect(TOAST_ERROR_KINDS.permission_denied.retryable).toBe(false);
    expect(TOAST_ERROR_KINDS.auth_expired.action).toBe('sign_in');
    expect(TOAST_ERROR_KINDS.permission_denied.action).toBe('request_access');
  });

  it('keeps conflict and validation_rejected apart, and gives neither a Retry', () => {
    expect(TOAST_ERROR_KINDS.conflict.action).toBe('reload');
    expect(TOAST_ERROR_KINDS.conflict.retryable).toBe(false);
    expect(TOAST_ERROR_KINDS.validation_rejected.retryable).toBe(false);
    expect(TOAST_ERROR_KINDS.validation_rejected.action).toBeUndefined();
  });

  it('takes the non-retryable member where one status collapses two (9b, D6)', () => {
    // `failures.py:43-51` puts NOT_MANAGED (not retryable) and
    // LIVENESS_UNKNOWN (retryable) both on 409, and `router.py:38-40` discards
    // the error_kind that `tools.py:97-106` sends. So 409 cannot be correct,
    // only safe: a Retry button that provably cannot work for one of the two
    // is worse than no button.
    expect(HTTP_STATUS_KINDS[409]).toBe('conflict');
    expect(TOAST_ERROR_KINDS.conflict.retryable).toBe(false);
    expect(TOAST_ERROR_KINDS.conflict.action).not.toBe('retry');
  });

  it('writes the recoverability of every member in words, not only as a flag', () => {
    // AC9 requires a doc comment saying WHY beside each declaration. The
    // comment is in the source; what is checkable from here is that each
    // member carries a prose `recoverability` the table itself declares.
    const silent = kindNames().filter(
      (kind) => (TOAST_ERROR_KINDS[kind].recoverability ?? '').trim().length < 10,
    );
    expect(silent).toEqual([]);
  });
});

// ── R4 — a class, not a sentence ──────────────────────────────────────

describe('a reworded message cannot change which recovery is offered (R4b, AC4 6ac879d9f0b6)', () => {
  const retry = () => undefined;

  it('resolves tone, duration and action from the kind, not from the words', () => {
    const first = classifyFailure(new InstancesApiError(503, 'The branch server is restarting'), {
      title: 'Launch failed',
      actions: { retry },
    });
    const second = classifyFailure(
      new InstancesApiError(503, 'Upstream is unavailable; try later please'),
      { title: 'Could not stop api', actions: { retry } },
    );

    expect(first.kind).toBe(second.kind);
    const firstSpec = TOAST_ERROR_KINDS[first.kind];
    const secondSpec = TOAST_ERROR_KINDS[second.kind];
    expect(firstSpec.tone).toBe(secondSpec.tone);
    expect(durationFor({ tone: firstSpec.tone, actions: first.actions })).toBe(
      durationFor({ tone: secondSpec.tone, actions: second.actions }),
    );
    expect(first.actions.map((action) => action.label)).toEqual(
      second.actions.map((action) => action.label),
    );
  });

  it('control: the two fixtures really do carry different words', () => {
    // Without this the assertion above would pass over two identical inputs.
    expect('The branch server is restarting').not.toBe('Upstream is unavailable; try later please');
  });

  it('does not read a kind out of a message that names one', () => {
    // A server that writes the word "conflict" into a 503's detail must not
    // move the toast onto the conflict kind.
    const classified = classifyFailure(new InstancesApiError(503, 'A conflict is not the problem'));
    expect(classified.kind).toBe(HTTP_STATUS_KINDS[503]);
    expect(classified.kind).not.toBe('conflict');
  });
});

describe('auto-dismiss is gated on the remedy, not on the tone (R5c, D2)', () => {
  it('returns no duration for a neutral toast that carries an action', () => {
    // The tone-independent half of D2, and the assertion D2 names as its own
    // falsifier: a toast with an Undo button withdrawn on a timer removes the
    // only control for that remedy, which WCAG SC 2.2.1 fails at Level A. The
    // gate is the remedy and not the tone, which is why a `neutral` toast —
    // the calmest tone that still has a timer — is the case that shows it.
    expect(durationFor({ tone: 'neutral', actions: [{ label: 'Undo', run: () => undefined }] })).toBe(
      undefined,
    );
  });

  it('returns no duration for a crit toast that carries nothing', () => {
    expect(durationFor({ tone: 'crit', actions: [] })).toBe(undefined);
  });

  it('returns the tone table for a toast with no remedy to withdraw', () => {
    // lor-what-new-133 AC3 (c5f2b73ab9f9): `warn` moves from 7000 to
    // undefined. An error or a warning does not auto-dismiss; a success or an
    // information notice does. 7000ms was the same failure as 3000ms with a
    // longer fuse — the operator does not control when they look, and the
    // prior art this criterion answers (alexandrie's 30 error notifications
    // vanishing with no history surface) is that failure at speed. Still an
    // assertion about the table, not a deletion: the two timed tones keep
    // their own numbers, which is what makes the two sticky ones a decision.
    expect(durationFor({ tone: 'crit', actions: [] })).toBe(undefined);
    expect(durationFor({ tone: 'warn', actions: [] })).toBe(undefined);
    expect(durationFor({ tone: 'neutral', actions: [] })).toBe(5000);
    expect(durationFor({ tone: 'ok', actions: [] })).toBe(4000);
  });

  it('keeps the two calm tones timed, so sticky is a choice and not a default', () => {
    // The control for the case above. Over a table where every tone resolved
    // to undefined, "warn is undefined" would be green having proved nothing
    // about severity — and every `ok` notice would be permanent.
    const resolved = (['crit', 'warn', 'neutral', 'ok'] as const).map((tone) =>
      durationFor({ tone, actions: [] }),
    );
    expect(resolved.filter((ms) => ms === undefined)).toHaveLength(2);
    expect(resolved.filter((ms) => typeof ms === 'number')).toHaveLength(2);
  });

  it('treats a missing actions array as no remedy, not as a remedy', () => {
    expect(durationFor({ tone: 'ok' })).toBe(4000);
  });

  it('keeps the retry hint sticky at a tone that is otherwise timed', () => {
    // The other remedy gate, which AC3 requires unchanged. A toast reading
    // "Try again in 2 minutes." that withdraws itself first takes the
    // instruction away long before the moment it names.
    expect(durationFor({ tone: 'neutral', actions: [], retryAfter: { seconds: 120 } })).toBe(
      undefined,
    );
    expect(durationFor({ tone: 'ok', actions: [], retryAfter: { at: 'Wed, 21 Oct 2026 07:28:00 GMT' } })).toBe(
      undefined,
    );
  });
});

// ── R6 — the scrub, both halves, and the channel that is never dropped ─

describe('scrubDiagnostics fires on the anchored forms (R6, AC6 39a7c1bec7d6)', () => {
  it('removes a trailing parenthesised status', () => {
    expect(scrubDiagnostics('Request failed (409)')).toBe('Request failed');
  });

  it('removes a leading protocol-prefixed status', () => {
    expect(scrubDiagnostics('HTTP 409: conflict')).toBe('conflict');
  });

  it('empties a string that is nothing but a status', () => {
    expect(scrubDiagnostics('409')).toBe('');
  });

  it('removes a transport code from anywhere in the sentence', () => {
    expect(scrubDiagnostics('connect ECONNREFUSED 127.0.0.1:8101')).not.toMatch(/ECONNREFUSED/);
  });

  it('removes a stack frame', () => {
    expect(scrubDiagnostics('Boom at run (/a/b.ts:3:9)')).not.toMatch(/\/a\/b\.ts/);
  });
});

describe('scrubDiagnostics does not damage a sentence a person wrote (R6, AC6 39a7c1bec7d6)', () => {
  // D7's does-not-damage half, and the half a hurried implementation omits:
  // without it the test proves only that the scrub fires. Measured argument —
  // 36 `detail=` strings in loregarden's API, mean 39.8 chars, max 76, and
  // NONE of the 36 contains a three-digit number. An unanchored `\d{3}` would
  // have caught nothing real and risked every sentence. The asymmetry is
  // total: a bare status slipping through is cosmetic and visible; eating a
  // word out of the only sentence explaining a failure is silent.
  const VERBATIM = [
    'Port 8080 is already in use',
    'Worktree 404 not found',
    'Timed out after 503 seconds',
  ];

  for (const text of VERBATIM) {
    it(`returns ${JSON.stringify(text)} unchanged`, () => {
      expect(scrubDiagnostics(text)).toBe(text);
    });
  }
});

describe('the detail falls back when the scrub leaves nothing printable (R6, AC6 39a7c1bec7d6)', () => {
  it('uses the kind’s fallbackDetail rather than an empty line', () => {
    const classified = classifyFailure(new InstancesApiError(409, 'HTTP 409'));
    expect(classified.detail).toBe(TOAST_ERROR_KINDS[classified.kind].fallbackDetail);
    expect(classified.detail.trim()).not.toBe('');
  });

  it('carries no protocol code, HTTP status or stack frame in title or detail', () => {
    const classified = classifyFailure(
      new InstancesApiError(500, 'Request failed (500) at run (/a/b.ts:3:9) ECONNRESET'),
    );
    for (const text of [classified.title, classified.detail]) {
      expect(text).not.toMatch(/\(\d{3}\)/);
      expect(text).not.toMatch(/E[A-Z]{2,}/);
      expect(text).not.toMatch(/\.ts:\d+:\d+/);
    }
  });
});

describe('the diagnostics are not discarded (R6, AC6 39a7c1bec7d6)', () => {
  it('hands a registered listener the raw, unscrubbed text verbatim', () => {
    const raw = 'Request failed (409) at run (/a/b.ts:3:9)';
    const seen: string[] = [];
    const off = onToastDiagnostic((entry) => seen.push(entry.message));
    try {
      reportToastDiagnostic({ kind: 'conflict', message: raw, status: 409 });
    } finally {
      off();
    }
    expect(seen).toEqual([raw]);
  });

  it('fans out to devError as well as to the listener', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const off = onToastDiagnostic(() => undefined);
    try {
      reportToastDiagnostic({ kind: 'unknown', message: 'Boom' });
    } finally {
      off();
    }
    expect(consoleError).toHaveBeenCalled();
  });

  it('stops delivering once the listener unregisters', () => {
    const seen: string[] = [];
    const off = onToastDiagnostic((entry) => seen.push(entry.message));
    off();
    reportToastDiagnostic({ kind: 'unknown', message: 'Boom' });
    expect(seen).toEqual([]);
  });

  it('reports every classification, so a swallowed kind cannot happen silently', () => {
    const seen: { kind: string; message: string }[] = [];
    const off = onToastDiagnostic((entry) => seen.push({ kind: entry.kind, message: entry.message }));
    try {
      classifyFailure(new InstancesApiError(409, 'Request failed (409)'));
    } finally {
      off();
    }
    expect(seen).toHaveLength(1);
    expect(seen[0].kind).toBe('conflict');
    expect(seen[0].message, 'the channel got the scrubbed text, not the raw one').toBe(
      'Request failed (409)',
    );
  });

  it('carries the status and the stack beside the message', () => {
    const seen: { status?: number; stack?: string }[] = [];
    const off = onToastDiagnostic((entry) => seen.push({ status: entry.status, stack: entry.stack }));
    try {
      classifyFailure(new InstancesApiError(500, 'Request failed (500)'));
    } finally {
      off();
    }
    expect(seen[0].status).toBe(500);
    expect(typeof seen[0].stack).toBe('string');
  });
});

// ── R7 — a number nobody told us is absent, not defaulted ─────────────

describe('an absent retry hint is absent, not defaulted (R7, AC7 30b914b5175a)', () => {
  it('leaves the key off entirely when the source sent no header (7a)', () => {
    const classified = classifyFailure(new InstancesApiError(429, 'Slow down'));
    expect(classified.retryAfter).toBeUndefined();
    expect('retryAfter' in classified, 'the key is present with an undefined value').toBe(false);
  });

  it('never invents a zero or an interval', () => {
    const classified = classifyFailure(new InstancesApiError(429, 'Slow down'));
    expect(JSON.stringify(classified)).not.toMatch(/retryAfter/);
  });

  it('carries the delay-seconds form through unconverted (7b)', () => {
    const classified = classifyFailure(
      withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': '120' }),
    );
    expect(classified.retryAfter).toEqual({ seconds: 120 });
  });

  it('carries the http-date form through without reading a clock (7c)', () => {
    // The erasure direction is the subtle one: dropping the date form
    // satisfies a naive reading of "only when the source told us" while being
    // exactly the defect inverted. Converting it to seconds needs the current
    // time, which the store forbids — so `Date.now` must not be called.
    const header = 'Wed, 24 Dec 2026 10:00:00 GMT';
    // The call count is captured on the line after the call rather than
    // asserted later: vitest's own reporting reads `Date.now`, so a spy left
    // live across an `expect` would count calls this test did not cause.
    //
    // The console is silenced for the same reason, and it is not optional:
    // `classifyFailure` reports every classification to the developer channel,
    // vitest timestamps each intercepted `console.error` with `Date.now`, and
    // the spy below cannot tell that read from one the classifier made. Mocked
    // here, the count is the classifier's alone — which is the thing the
    // assertion is about.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const now = vi.spyOn(Date, 'now');
    const classified = classifyFailure(
      withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': header }),
    );
    const clockReads = now.mock.calls.length;
    now.mockRestore();
    consoleError.mockRestore();
    expect(clockReads, 'classifyFailure read the clock to convert an http-date').toBe(0);

    const hint = classified.retryAfter;
    expect(hint, 'the date form was erased').toBeDefined();
    expect(hint).not.toHaveProperty('seconds');
    expect(hint).toHaveProperty('at');
    // Either the header verbatim or its ISO spelling; both are unconverted,
    // and pinning one would pin a spelling the spec left open.
    const at = (hint as { at: string }).at;
    expect(new Date(at).getTime()).toBe(new Date(header).getTime());
  });

  it('reads the hint under every name RETRY_AFTER_HEADERS declares', () => {
    for (const name of RETRY_AFTER_HEADERS) {
      const classified = classifyFailure(
        withHeaders(new InstancesApiError(429, 'Slow down'), { [name]: '30' }),
      );
      expect(classified.retryAfter, `${name} was not read`).toEqual({ seconds: 30 });
    }
  });

  it('ignores a header it cannot parse rather than setting a stand-in', () => {
    const classified = classifyFailure(
      withHeaders(new InstancesApiError(429, 'Slow down'), { 'Retry-After': 'soon' }),
    );
    expect('retryAfter' in classified).toBe(false);
  });
});
