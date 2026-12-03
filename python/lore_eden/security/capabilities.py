"""Scoped, short-lived capability tokens for an executor on another machine.

:mod:`lore_eden.security.tokens` issues *subject* tokens: this user is signed
in, for fifteen minutes, here is their id. That is user authentication and it is
the wrong shape for a different problem — an executor on another machine needs
credentials scoped to **one unit of work**, for minutes, revocable, and
auditable. A build runner that needs to push one image for one build does not
need an identity; it needs a credential that cannot be spent on anything else.

So this module is a second primitive beside the first, and `TokenKind`
deliberately gains **no** third member. A `TokenKind.CAPABILITY` would make
``issue_token(subject, policy, kind=CAPABILITY)`` type-check and mint a token
with no scope and no work-unit binding — the exact configuration this module
exists to make inexpressible. A capability token therefore has its own type, its
own policy, its own error and its own entry points.

## The token

Not a JWT. Two segments, ASCII, with exactly one ``.`` between them::

    <base64url_nopad(canonical_json(payload))>.<base64url_nopad(HMAC-SHA256(key, payload_segment))>

The payload carries exactly ``v, wu, iss, sc, jti, iat, exp, ep`` — format
version, work unit, issuer, scope, token id, issued-at, expiry, key epoch — and
every one of them is signed. The signature covers the **encoded** payload
segment, the literal ASCII characters, and verification compares the **encoded**
signature text. That is not a style choice. A 32-byte HMAC encodes to 43
base64url characters whose last carries only 2 significant bits, so three
*other* strings decode to the identical bytes; and ``base64.b64decode`` discards
non-alphabet characters before its padding check, so ``decode(segment + "x")``
succeeds. A verifier that decodes and compares bytes accepts four distinct
tokens for one signature, and "one character changed is rejected" is false while
reading as true.

## The two kinds of revocation

The signing key is derived per ``(issuer, work_unit, epoch)`` from the policy
secret, so **bulk revocation is a property of the key, not a list somebody has
to consult**:

| Revocation                                  | Mechanism                              | Store read on verify? |
|---------------------------------------------|----------------------------------------|-----------------------|
| Every token for one work unit               | :func:`rotate_work_unit`               | No                    |
| Every token for one issuer                  | rotate each work unit it minted for    | No                    |
| Every token under this policy               | the host rotates ``policy.secret``     | No                    |
| Every token of this format version          | bump :data:`CAPABILITY_KEY_DOMAIN`     | No                    |
| **One** token, before its ``exp``           | :func:`revoke_capability`              | Yes                   |

Only the last row needs a record, so :class:`RevocationStore` covers only that
row. This is the answer to the paragraph :mod:`lore_eden.security.tokens` ends
on — "a JWT cannot be un-issued by the library that made it".

## Audit, by composition

Every issue, acceptance, rejection and revocation is emitted as a
:class:`CapabilityAuditEvent` to a host-supplied :data:`AuditSink`. The shape is
``Callable[[CapabilityAuditEvent], None]`` — the same subscriber shape as
:mod:`lore_eden.workflow.events` — so a host already running an ``EventBus``
passes ``bus.publish``, and one with a :class:`lore_eden.ledger.Ledger` passes a
closure over ``append``. This module imports neither: ``security`` is an
optional extra and must not drag the workflow package in. Reuse here is
composition, not import, and there is no need for a third bus.

## The clock

:func:`issue_capability` and :func:`verify_capability` both take ``now`` as a
defaulted parameter, so the whole surface is testable as pure-function calls
with no clock frozen, patched or mocked.

## What this does not protect — the stated non-scope

Published beside the API as :data:`CAPABILITY_NON_SCOPE`, each item carrying its
reason so a reviewer can falsify it rather than take it on trust. A consuming
repository renders that tuple; it may not restate this primitive as stronger.

1. A capability token constrains what the token authorises, not what the
   holder's process can do.
2. A runner that already holds host credentials gains nothing from scoping.
3. An audit event records a presentation, not a performance.
4. There is no confidentiality in transit, and no replay protection within the
   TTL.
5. The library does not see HTTP headers, and does not wire is_same_origin into
   any request path.
6. Revocation is as immediate as the host's store, and bulk revocation is as
   durable as the host's keyring.
7. An audit sink that silently discards cannot be detected unless it is the
   named DISCARDING_AUDIT_SINK.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import uuid
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

from lore_eden.security.tokens import MIN_HMAC_SECRET_BYTES
from lore_eden.timestamps import as_utc, utcnow

logger = logging.getLogger(__name__)

#: Bumped when the payload gains, loses or retypes a field. Eight keys exactly
#: (see :data:`_PAYLOAD_TYPES`) is stricter than "contains what we need", and
#: deliberately so: an unknown key in a signed payload is a forgery attempt or a
#: version skew, and both should be refused rather than ignored. The honest cost
#: is that adding a field later is a version bump.
CAPABILITY_FORMAT_VERSION = 1

#: Mixed into the root key, so a capability token can never be confused with
#: anything else HMAC'd under the same secret. Bumping it is the library-side
#: escape hatch that invalidates every token of this format at once.
CAPABILITY_KEY_DOMAIN = "lore-eden-capability-v1"

#: Past this ceiling a policy is no longer giving the "minutes, bounded by
#: policy" guarantee, so it warns. Sixty minutes is a judgment, not a derivation
#: — it is a named constant rather than a buried literal so that moving it is
#: one visible line.
MAX_DEFENSIBLE_LIFETIME = timedelta(minutes=60)

#: Leeway is a TTL extension in disguise: it widens both ends of the window. A
#: minute covers clock skew between two machines; past that the number is doing
#: something else, and the host should know it chose that.
MAX_DEFENSIBLE_LEEWAY = timedelta(seconds=60)

#: The base64url alphabet. A presented segment outside it — a ``=``, whitespace,
#: or anything non-ASCII — is not a token this library issued, and is refused
#: before it reaches a comparison that could raise on it.
_B64URL_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)

#: The eight signed keys and the type each must have. ``list`` for ``sc`` rather
#: than a sequence check: this is a JSON document, and JSON has one array type.
_PAYLOAD_TYPES: dict[str, type] = {
    "v": int,
    "wu": str,
    "iss": str,
    "sc": list,
    "jti": str,
    "iat": int,
    "exp": int,
    "ep": int,
}

#: ``iat``/``exp`` are signed integers on the wire and a forged payload can carry
#: any of them, but :class:`VerifiedCapability` hands both back as datetimes — so
#: a value outside the representable range would crash the conversion rather than
#: be rejected. ``datetime.fromtimestamp(2 ** 63, tz=utc)`` raises
#: ``OverflowError``, which is an ``ArithmeticError`` and so is in no branch of
#: the parse net. Bounded here, as a shape check, where a rejection is still
#: possible. The bounds are the full representable range and not a TTL in
#: disguise: a host that raised ``max_lifetime`` keeps its long-lived token.
_MIN_INSTANT = int(datetime(1, 1, 1, tzinfo=timezone.utc).timestamp())
_MAX_INSTANT = int(datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc).timestamp())


class CapabilityTokenError(Exception):
    """A capability token that cannot be trusted, for any reason.

    One type for every refusal, because the caller's decision is the same in
    each case and a vocabulary of exception classes would invite catching some
    of them. The *reason* is a human string on the exception and on the matching
    audit event; it is not a typed code, because the reasons are open-ended and
    grow with every check added.
    """


class CapabilityConfigurationWarning(UserWarning):
    """A policy that is weaker than this primitive's nominal guarantee.

    A ``UserWarning`` subclass so it is on by default: a warning a host has to
    opt into is one it never sees. Raised at construction, never at first use —
    the point is to name the consequence while the configuration line is still
    the thing the reader is looking at.
    """


class CapabilityAuditAction(str, Enum):
    """What happened. Exactly four things can.

    ``(str, Enum)`` rather than ``StrEnum`` — the latter is 3.11+ and this
    package installs on 3.10 — so a member compares equal to its value and a
    host's serialiser needs no special case.
    """

    ISSUED = "issued"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    REVOKED = "revoked"


@dataclass(frozen=True)
class CapabilityAuditEvent:
    """One thing that happened to one capability token.

    A rejection carries the fields that were *known* when it failed and empty
    values for the rest: a token refused as malformed has no readable ``jti``, so
    ``jti`` is ``""``, ``expires_at`` is ``None``, and ``scope`` is the single
    action that was **asked for** rather than anything the token claimed. A host
    folding these events has to tolerate that. A bulk revocation names no single
    token either, for the same reason: ``jti == ""``.

    ``reason`` is non-empty exactly for :attr:`CapabilityAuditAction.REJECTED`
    and :attr:`CapabilityAuditAction.REVOKED`.
    """

    action: CapabilityAuditAction
    at: datetime
    jti: str
    work_unit: str
    issuer: str
    scope: tuple[str, ...]
    epoch: int
    expires_at: datetime | None
    reason: str = ""


AuditSink = Callable[[CapabilityAuditEvent], None]


def _discard_audit_event(event: CapabilityAuditEvent) -> None:
    """Drop ``event`` on the floor, visibly.

    The named escape hatch for a host that genuinely does not want an audit
    trail. Naming it is what makes it reviewable: :class:`CapabilityPolicy`
    recognises this object by identity and warns, so a configuration that
    discards says so. A host's own no-op callable is indistinguishable from one
    that writes to a socket and gets no warning — non-claim 7.
    """


DISCARDING_AUDIT_SINK: AuditSink = _discard_audit_event


@runtime_checkable
class CapabilityKeyring(Protocol):
    """The current key epoch per work unit — the thing bulk revocation moves.

    A ``Protocol`` rather than a class because the real consumer is not built
    yet: ``epoch_for`` is a blocking, synchronous call made once per
    verification, and a host needing a remote or async epoch store is the case
    that changes this signature.
    """

    def epoch_for(self, work_unit: str) -> int:
        """The work unit's current epoch. ``0`` for one never seen before."""

    def rotate(self, work_unit: str) -> int:
        """Bump and return the work unit's epoch. Monotonic per work unit."""


class InMemoryKeyring:
    """Epochs in a dict. For tests and for a single-process host.

    **Not durable, and the failure mode is the dangerous direction.** A host
    whose process restarts loses every epoch it had rotated, so every work unit
    returns to ``0`` — and every token that bulk revocation killed verifies
    again. Nothing here can detect that. A host that needs durable bulk
    revocation supplies a keyring backed by something that survives a restart;
    that is why :class:`CapabilityPolicy` gives ``keyring`` no default.
    """

    def __init__(self) -> None:
        self._epochs: dict[str, int] = {}

    def epoch_for(self, work_unit: str) -> int:
        return self._epochs.get(work_unit, 0)

    def rotate(self, work_unit: str) -> int:
        self._epochs[work_unit] = self._epochs.get(work_unit, 0) + 1
        return self._epochs[work_unit]


@runtime_checkable
class RevocationStore(Protocol):
    """Per-token revocation — and *only* per-token.

    Bulk revocation is the derived key's job (:func:`rotate_work_unit`), so this
    store answers exactly one question and is read exactly once per
    verification. Immediacy is therefore the store's property, not this
    library's: nothing is cached here, and a store that caches breaks the
    "effective immediately" guarantee in a way this module cannot see.
    """

    def is_revoked(self, jti: str) -> bool:
        """Whether this one token has been revoked."""

    def revoke(self, jti: str, expires_at: datetime) -> None:
        """Record this one token as revoked.

        ``expires_at`` is passed so a store can expire its own rows; this
        library never reads it back.
        """


class InMemoryRevocationStore:
    """Revoked token ids in a dict. For tests and for a single-process host.

    Not durable: a restart forgets every revocation, which un-revokes each of
    them. A host that revokes tokens it cares about supplies a store that
    survives its own process.
    """

    def __init__(self) -> None:
        self._revoked: dict[str, datetime] = {}

    def is_revoked(self, jti: str) -> bool:
        return jti in self._revoked

    def revoke(self, jti: str, expires_at: datetime) -> None:
        self._revoked[jti] = expires_at


def _refuse_a_weak_secret(secret: str) -> None:
    """A library shipping a signing key ships a forgery kit."""
    if type(secret) is not str or not secret:
        raise ValueError("A capability signing secret is required; there is no default.")
    length = len(secret.encode("utf-8"))
    if length < MIN_HMAC_SECRET_BYTES:
        raise ValueError(
            f"A capability secret must be at least {MIN_HMAC_SECRET_BYTES} bytes; "
            f"this one is {length}. Generate one with: python -c "
            '"import secrets; print(secrets.token_urlsafe(32))"'
        )


def _refuse_a_missing_collaborator(keyring: object, audit_sink: object) -> None:
    """Neither has a default, and an explicit ``None`` is not a configuration."""
    if keyring is None:
        raise ValueError(
            "A keyring is required: without one there is no bulk revocation, and a "
            "default keyring would be a shared mutable global."
        )
    if audit_sink is None:
        raise ValueError(
            "An audit sink is required: a capability token with no audit trail is not "
            "one. Pass DISCARDING_AUDIT_SINK deliberately if you mean it."
        )


def _refuse_an_impossible_window(
    default_lifetime: timedelta, max_lifetime: timedelta, leeway: timedelta
) -> None:
    """A non-positive TTL mints dead tokens; negative skew rejects live ones."""
    if max_lifetime <= timedelta(0):
        raise ValueError(f"max_lifetime must be positive; this one is {max_lifetime}.")
    if default_lifetime <= timedelta(0):
        raise ValueError(f"default_lifetime must be positive; this one is {default_lifetime}.")
    if default_lifetime > max_lifetime:
        raise ValueError(
            f"default_lifetime {default_lifetime} is over max_lifetime {max_lifetime}, "
            "so the default could never be issued."
        )
    if leeway < timedelta(0):
        raise ValueError(f"leeway cannot be negative; this one is {leeway}.")


@dataclass(frozen=True)
class CapabilityPolicy:
    """The secret, the collaborators and the bounds, supplied by the host.

    Everything is validated in ``__post_init__``, so every refusal and every
    warning lands at **configuration** time rather than at first use: the point
    of naming a weak configuration is to name it while the line that wrote it is
    what the reader is looking at.

    ``secret``, ``keyring`` and ``audit_sink`` have no defaults, because the
    default for each of them would be the insecure one. Two configurations are
    allowed but warned about — no revocation store (bulk revocation only) and the
    named discarding sink — and two more warn when they outrun
    :data:`MAX_DEFENSIBLE_LIFETIME` and :data:`MAX_DEFENSIBLE_LEEWAY`.

    ``default_lifetime`` equals ``max_lifetime`` on purpose: a host that wants
    longer than five minutes raises the ceiling deliberately rather than
    drifting past it.
    """

    secret: str
    keyring: CapabilityKeyring
    audit_sink: AuditSink
    revocation_store: RevocationStore | None = None
    default_lifetime: timedelta = timedelta(minutes=5)
    max_lifetime: timedelta = timedelta(minutes=5)
    leeway: timedelta = timedelta(seconds=10)

    def __post_init__(self) -> None:
        _refuse_a_weak_secret(self.secret)
        _refuse_a_missing_collaborator(self.keyring, self.audit_sink)
        _refuse_an_impossible_window(self.default_lifetime, self.max_lifetime, self.leeway)
        # `stacklevel=3`, not 2: a frozen dataclass's `__init__` is generated
        # code and so is a real frame between the host's line and this one. At 2
        # the recorded filename is "<string>" and the host never learns which of
        # its own configuration lines is the weak one — which would make "at the
        # moment it is configured" false while the warning is present. Warned
        # inline rather than through a helper for the same reason: every helper
        # frame under here would add one more.
        if self.revocation_store is None:
            warnings.warn(
                "No revocation store: a single token cannot be revoked before its expiry. "
                "Only rotate_work_unit remains, which kills every token for a work unit "
                "at once.",
                CapabilityConfigurationWarning,
                stacklevel=3,
            )
        if self.audit_sink is DISCARDING_AUDIT_SINK:
            warnings.warn(
                "Audit events are discarded: issue, acceptance, rejection and revocation "
                "will not be recorded anywhere, and no host can reconstruct what was "
                "presented.",
                CapabilityConfigurationWarning,
                stacklevel=3,
            )
        if self.max_lifetime > MAX_DEFENSIBLE_LIFETIME:
            warnings.warn(
                f"max_lifetime {self.max_lifetime} is over {MAX_DEFENSIBLE_LIFETIME}: this "
                "policy no longer gives the short-lived guarantee of a capability token, "
                "which is a credential that lasts minutes.",
                CapabilityConfigurationWarning,
                stacklevel=3,
            )
        if self.leeway > MAX_DEFENSIBLE_LEEWAY:
            warnings.warn(
                f"A leeway of {self.leeway} extends the usable life of every token by that "
                "much at each end, so the effective window is wider than any lifetime "
                "configured here.",
                CapabilityConfigurationWarning,
                stacklevel=3,
            )


@dataclass(frozen=True)
class IssuedCapability:
    """A minted token and the binding it carries, for the host that minted it.

    ``token`` is opaque: nothing outside this module may parse it. The remaining
    fields are what the issuer already knows, returned so it does not have to
    decode its own credential to log or revoke it.
    """

    token: str
    jti: str
    work_unit: str
    issuer: str
    scope: tuple[str, ...]
    epoch: int
    expires_at: datetime
    issued_at: datetime


@dataclass(frozen=True)
class VerifiedCapability:
    """What a presented token turned out to authorise.

    Frozen, and ``scope`` is a ``frozenset``: what came off the wire is not
    editable in place by whatever the host hands it to next.
    """

    jti: str
    work_unit: str
    issuer: str
    scope: frozenset[str]
    epoch: int
    issued_at: datetime
    expires_at: datetime


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _canonical_json(value: object) -> bytes:
    """Sorted keys, no spaces, ASCII-escaped.

    ``ensure_ascii=True`` keeps the payload segment ASCII whatever a work-unit id
    contains, which is what lets the signature comparison work on ASCII bytes.
    Canonical form is not what verification depends on — the signature covers the
    segment as presented — but it is what makes two issuers of this format mint
    the same token for the same payload, and the derivation depends on it.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def _derive_key(secret: str, issuer: str, work_unit: str, epoch: int) -> bytes:
    """The signing key for one ``(issuer, work_unit, epoch)``.

    Two stages: the secret is first bound to this format's domain, then to the
    triple. Rotating the epoch therefore changes the key, which is what makes
    bulk revocation structural — no store is consulted, and a rotated token
    fails at the signature rather than at a field comparison.

    A JSON array rather than a joined string so no pair of opaque values can be
    shifted across a separator: issuer ``"a|b"`` with work unit ``"c"`` must not
    derive the key of issuer ``"a"`` with work unit ``"b|c"``.
    """
    root = hmac.new(
        secret.encode("utf-8"), CAPABILITY_KEY_DOMAIN.encode("ascii"), hashlib.sha256
    ).digest()
    return hmac.new(root, _canonical_json([issuer, work_unit, epoch]), hashlib.sha256).digest()


def _sign(key: bytes, payload_segment: str) -> str:
    """The signature segment for ``payload_segment``, as encoded text.

    Signed over the **encoded** segment, not over the JSON it decodes to. Three
    other 43-character strings decode to any given 32-byte HMAC, and
    ``b64decode`` drops non-alphabet characters before checking padding, so a
    verifier that compares decoded bytes accepts tokens it did not issue.
    """
    return _b64url_encode(hmac.new(key, payload_segment.encode("ascii"), hashlib.sha256).digest())


def _signature_matches(presented: str, expected: str) -> bool:
    """Constant-time, and guarded by its length precondition.

    Both operands are ``bytes``: ``hmac.compare_digest`` raises ``TypeError`` on
    ``str`` operands carrying non-ASCII characters, which would turn an
    attacker's input into an exception path instead of a rejection.

    The length guard is kept even though Python does not need it —
    ``compare_digest(b"abc", b"abcd")`` returns ``False`` rather than raising,
    unlike Node's ``timingSafeEqual``, which throws. It stays because
    ``compare_digest`` documents the precondition it protects: "If a and b are of
    different lengths, or if an error occurs, a timing attack could theoretically
    reveal information about the types and lengths of a and b — but not their
    values". A capability token's length is public, so the guard costs nothing
    and it tells a reader arriving from the Node original that the case is
    handled.
    """
    actual = presented.encode("ascii")
    wanted = expected.encode("ascii")
    return len(actual) == len(wanted) and hmac.compare_digest(actual, wanted)


def _emit(policy: CapabilityPolicy, event: CapabilityAuditEvent) -> None:
    """Hand ``event`` to the host's sink, and survive a sink that fails.

    The one broad handler in this module, and it is load-bearing. An unwrapped
    sink call converts a monitoring outage into a security outage: the rejection
    raises out of the sink instead of out of the check, or the acceptance never
    returns. Logged with its traceback rather than swallowed — a sink that has
    silently stopped working is indistinguishable from one with nothing to do.
    """
    try:
        policy.audit_sink(event)
    except Exception:
        logger.exception("capability audit sink %r failed handling %r", policy.audit_sink, event)


@dataclass
class _Rejector:
    """The rejection path: one audit event, then one exception.

    Mutable and carried through verification so that each check can raise with
    the fields known at that point, and so that exactly one ``REJECTED`` event is
    emitted however early the failure is. ``__call__`` *returns* the exception
    for the caller to raise, which keeps the raise at the failing line.
    """

    policy: CapabilityPolicy
    at: datetime
    work_unit: str
    issuer: str
    scope: str
    epoch: int
    jti: str = ""
    expires_at: datetime | None = None

    def __call__(self, reason: str) -> CapabilityTokenError:
        _emit(
            self.policy,
            CapabilityAuditEvent(
                action=CapabilityAuditAction.REJECTED,
                at=self.at,
                jti=self.jti,
                work_unit=self.work_unit,
                issuer=self.issuer,
                scope=(self.scope,),
                epoch=self.epoch,
                expires_at=self.expires_at,
                reason=reason,
            ),
        )
        return CapabilityTokenError(reason)


def _resolve_instant(now: datetime | None) -> datetime:
    """``utcnow()`` when unset, and a naive value read as the UTC it already is."""
    return utcnow() if now is None else as_utc(now)


def _whole_seconds(moment: datetime) -> int:
    """Whole seconds since the epoch.

    Both ends of the window are compared at this resolution, so the microseconds
    a real clock carries cannot decide an acceptance — a token expiring a second
    early or late depending on when in the second it was presented is an
    intermittency nobody can reproduce.
    """
    return int(moment.timestamp())


def validate_identifier(name: str, value: object) -> str:
    """An opaque, non-empty string, used exactly as given.

    Not stripped, not case-folded, not normalised. ``"W"`` and ``"W "`` are
    different work units, and so are the composed and decomposed spellings of an
    accented one: these values are *signed*, and normalising a signed identifier
    is what makes two spellings interchangeable.
    """
    if type(value) is not str or not value.strip():
        raise ValueError(f"{name} must be a non-empty string; got {value!r}.")
    return value


def _validate_scope(scope: Iterable[str]) -> tuple[str, ...]:
    """Sorted, de-duplicated, non-empty concrete actions.

    A bare ``str`` is refused even though it is an ``Iterable[str]``: ``"deploy"``
    would otherwise become six single-character actions and nothing would say so.
    There is no wildcard, no ``*`` and no prefix matching — an unbounded scope is
    inexpressible rather than discouraged, and ``"*"`` is the literal action
    ``"*"``.
    """
    if type(scope) is str:
        raise ValueError("scope must be a collection of actions, not a single string.")
    given = list(scope)
    for action in given:
        validate_identifier("every scope action", action)
    if not given:
        raise ValueError("scope must name at least one action; a token with no scope is not one.")
    return tuple(sorted(set(given)))


def _validate_lifetime(lifetime: timedelta | None, policy: CapabilityPolicy) -> timedelta:
    """Bounded by the policy, not by the caller.

    Refused rather than clamped: a silent clamp hides that the caller asked for
    twenty-four hours, and the host that configured the ceiling never finds out
    anyone wanted past it.
    """
    wanted = policy.default_lifetime if lifetime is None else lifetime
    if wanted <= timedelta(0):
        raise ValueError(f"lifetime must be positive; got {wanted}.")
    if wanted > policy.max_lifetime:
        raise ValueError(
            f"A lifetime of {wanted} is over this policy's max_lifetime of "
            f"{policy.max_lifetime}. The bound is the policy's, not the caller's; raise "
            "max_lifetime deliberately if a longer token is wanted."
        )
    return wanted


def issue_capability(
    *,
    work_unit: str,
    scope: Iterable[str],
    issuer: str,
    policy: CapabilityPolicy,
    lifetime: timedelta | None = None,
    now: datetime | None = None,
) -> IssuedCapability:
    """Mint a token spendable only on ``scope``, only for ``work_unit``.

    Every parameter is keyword-only. ``work_unit`` and ``issuer`` are both opaque
    strings, and a positional call site that transposed them would mint a token
    that verifies against the wrong pair with nothing to say so.

    ``issuer`` is the identity of the service handing the credential out, and it
    is mixed into the signing key as well as being signed in the payload — which
    is what stops two local services on one host from spending each other's
    tokens even when they share a secret, a keyring and a work unit. A server in
    this repo should pass :func:`lore_eden.instances.ports.instance_url`; nothing
    about its shape is validated here.

    Emits exactly one :attr:`CapabilityAuditAction.ISSUED` event on success, and
    none at all on any refusal.
    """
    bound_work_unit = validate_identifier("work_unit", work_unit)
    bound_issuer = validate_identifier("issuer", issuer)
    actions = _validate_scope(scope)
    window = _validate_lifetime(lifetime, policy)

    issued_second = _whole_seconds(_resolve_instant(now))
    expires_second = issued_second + int(window.total_seconds())
    epoch = policy.keyring.epoch_for(bound_work_unit)
    jti = str(uuid.uuid4())

    payload_segment = _b64url_encode(
        _canonical_json(
            {
                "v": CAPABILITY_FORMAT_VERSION,
                "wu": bound_work_unit,
                "iss": bound_issuer,
                "sc": list(actions),
                "jti": jti,
                "iat": issued_second,
                "exp": expires_second,
                "ep": epoch,
            }
        )
    )
    key = _derive_key(policy.secret, bound_issuer, bound_work_unit, epoch)
    issued = IssuedCapability(
        token=payload_segment + "." + _sign(key, payload_segment),
        jti=jti,
        work_unit=bound_work_unit,
        issuer=bound_issuer,
        scope=actions,
        epoch=epoch,
        expires_at=datetime.fromtimestamp(expires_second, tz=timezone.utc),
        issued_at=datetime.fromtimestamp(issued_second, tz=timezone.utc),
    )
    _emit(
        policy,
        CapabilityAuditEvent(
            action=CapabilityAuditAction.ISSUED,
            at=issued.issued_at,
            jti=issued.jti,
            work_unit=issued.work_unit,
            issuer=issued.issuer,
            scope=issued.scope,
            epoch=issued.epoch,
            expires_at=issued.expires_at,
        ),
    )
    return issued


def _split_segments(token: object, reject: _Rejector) -> tuple[str, str]:
    """Steps 1 and 2: it is a string, and it is two base64url segments.

    The alphabet check is what keeps every later step on the rejection path
    rather than on an exception path: a segment restricted to ``[A-Za-z0-9_-]``
    cannot carry a ``=``, whitespace or a non-ASCII character into the signature
    comparison or the base64 decode.
    """
    if type(token) is not str:
        raise reject("not a string")
    if token.count(".") != 1:
        raise reject("malformed token")
    payload_segment, _, signature_segment = token.partition(".")
    if not payload_segment or not signature_segment:
        raise reject("malformed token")
    if not set(payload_segment) <= _B64URL_CHARS or not set(signature_segment) <= _B64URL_CHARS:
        raise reject("malformed token")
    return payload_segment, signature_segment


def _parse_payload(payload_segment: str, reject: _Rejector) -> dict:
    """Step 4: decode and parse, with every parse hazard becoming a rejection.

    ``binascii.Error``, ``json.JSONDecodeError``, ``UnicodeDecodeError`` and
    ``UnicodeEncodeError`` all subclass ``ValueError``, so this clause is the
    whole net for the parse. ``TypeError`` is in it for the document that is
    valid JSON of the wrong *type* — ``json.loads(b"[]")["wu"]`` raises
    ``TypeError``, not ``KeyError`` — and the explicit ``dict`` check below
    catches the same case before anything subscripts it.
    """
    try:
        payload = json.loads(_b64url_decode(payload_segment))
    except (ValueError, TypeError, KeyError) as exc:
        raise reject("unreadable payload") from exc
    if type(payload) is not dict:
        raise reject("unreadable payload")
    return payload


def _check_shape(payload: dict, reject: _Rejector) -> None:
    """Step 6: exactly the eight signed keys, each of its declared type.

    ``type(value) is int`` and not ``isinstance(value, int)``: ``True`` is an
    ``int`` in Python and JSON ``true`` is not, so an ``isinstance`` check accepts
    ``{"v": true}`` — which equals ``1`` and so passes the version gate — and
    ``{"ep": false}``, which equals the epoch of a never-rotated work unit.
    """
    if set(payload) != set(_PAYLOAD_TYPES):
        raise reject("unexpected payload shape")
    for key, wanted in _PAYLOAD_TYPES.items():
        if type(payload[key]) is not wanted:
            raise reject(f"unexpected payload shape: {key} is not {wanted.__name__}")
    if not payload["sc"] or any(type(action) is not str for action in payload["sc"]):
        raise reject("unexpected payload shape: sc is not a non-empty list of actions")
    for key in ("iat", "exp"):
        if not _MIN_INSTANT <= payload[key] <= _MAX_INSTANT:
            raise reject(f"unexpected payload shape: {key} is outside the representable range")


def _check_claims(payload: dict, reject: _Rejector, work_unit: str, issuer: str, epoch: int) -> None:
    """Step 7: the payload agrees with what its own key was derived from.

    Unreachable for a token this library issued — the signature check has
    already failed — and reached only by a forgery that got the key. Kept
    because that forgery is exactly the holder of one work unit's key presenting
    a payload for another, and because a rejection that names the disagreement
    is the reason these fields are in the payload at all.
    """
    if payload["wu"] != work_unit:
        raise reject("work unit mismatch")
    if payload["iss"] != issuer:
        raise reject("issuer mismatch")
    if payload["ep"] != epoch:
        raise reject(f"minted under epoch {payload['ep']}, current epoch is {epoch}")


def _check_clock(payload: dict, reject: _Rejector, now_second: int, leeway_second: int) -> None:
    """Step 9: both ends of the window, with the leeway applied to each.

    Two machines are never in perfect agreement, so a token rejected a second
    early is an intermittent failure nobody can reproduce. The cost is that the
    effective life of a token is its lifetime plus the leeway at each end, which
    is why an over-long leeway warns at configuration.
    """
    if payload["exp"] + leeway_second < now_second:
        raise reject("expired")
    if payload["iat"] - leeway_second > now_second:
        raise reject("issued in the future")


def verify_capability(
    token: str,
    *,
    expect_work_unit: str,
    expect_scope: str,
    expect_issuer: str,
    policy: CapabilityPolicy,
    now: datetime | None = None,
) -> VerifiedCapability:
    """Decide whether ``token`` authorises ``expect_scope`` here, now.

    The three expectations are keyword-only and **undefaulted**. A defaulted
    audience check is the check that is never passed, and these are three opaque
    strings a positional call could transpose. ``expect_scope`` is the single
    action the caller is about to perform, not a set: the caller knows which one
    operation it is authorising, and asking for a set invites handing the token's
    own scope back in as the expectation.

    The order of checks is fixed, because the rejection reason depends on it. The
    signature is checked third, before anything in the payload is trusted, and it
    is where a wrong work unit, a wrong issuer, a rotated epoch, a mutated expiry
    and a widened scope all fail — the key is derived from the expectations, not
    read out of the token.

    Every failure raises :class:`CapabilityTokenError` after emitting exactly one
    :attr:`CapabilityAuditAction.REJECTED` event, and every success emits exactly
    one :attr:`CapabilityAuditAction.ACCEPTED` event. Attacker input becomes a
    rejection, never an exception.

    A token is a bearer credential and is **not** single-use: it verifies as many
    times as it is presented until ``exp`` or revocation. A host that wants
    single use calls :func:`revoke_capability` on first acceptance.
    """
    at = _resolve_instant(now)
    epoch = policy.keyring.epoch_for(expect_work_unit)
    reject = _Rejector(
        policy=policy,
        at=at,
        work_unit=expect_work_unit,
        issuer=expect_issuer,
        scope=expect_scope,
        epoch=epoch,
    )

    payload_segment, signature_segment = _split_segments(token, reject)
    key = _derive_key(policy.secret, expect_issuer, expect_work_unit, epoch)
    if not _signature_matches(signature_segment, _sign(key, payload_segment)):
        raise reject("signature mismatch")

    payload = _parse_payload(payload_segment, reject)
    if payload.get("v") != CAPABILITY_FORMAT_VERSION:
        raise reject(f"unsupported format version {payload.get('v')!r}")
    _check_shape(payload, reject)
    reject.jti = payload["jti"]
    _check_claims(payload, reject, expect_work_unit, expect_issuer, epoch)
    if expect_scope not in payload["sc"]:
        raise reject(f"scope {expect_scope!r} not in {sorted(payload['sc'])}")
    _check_clock(payload, reject, _whole_seconds(at), int(policy.leeway.total_seconds()))
    if policy.revocation_store is not None and policy.revocation_store.is_revoked(payload["jti"]):
        raise reject("revoked")

    verified = VerifiedCapability(
        jti=payload["jti"],
        work_unit=payload["wu"],
        issuer=payload["iss"],
        scope=frozenset(payload["sc"]),
        epoch=payload["ep"],
        issued_at=datetime.fromtimestamp(payload["iat"], tz=timezone.utc),
        expires_at=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
    )
    _emit(
        policy,
        CapabilityAuditEvent(
            action=CapabilityAuditAction.ACCEPTED,
            at=at,
            jti=verified.jti,
            work_unit=verified.work_unit,
            issuer=verified.issuer,
            scope=tuple(sorted(verified.scope)),
            epoch=verified.epoch,
            expires_at=verified.expires_at,
        ),
    )
    return verified


def revoke_capability(
    issued: IssuedCapability, *, policy: CapabilityPolicy, now: datetime | None = None
) -> None:
    """Revoke this **one** token before its expiry, effective on the next call.

    Per-token revocation is the one thing a derived key cannot give, so it is the
    one thing the store is for. Nothing is cached here: the store is read on every
    verification, which makes immediacy the store's property rather than this
    library's.

    Idempotent — revoking twice emits two events and is not an error. Takes the
    :class:`IssuedCapability` rather than a bare ``jti`` because the host that
    minted the token has the object, and because the store is handed the expiry
    so it can age its own rows out.
    """
    if policy.revocation_store is None:
        raise ValueError(
            "This policy has no revocation store, so it can revoke only in bulk: call "
            "rotate_work_unit(work_unit, policy=policy) to kill every token for a work "
            "unit, or configure a revocation_store to revoke one."
        )
    policy.revocation_store.revoke(issued.jti, issued.expires_at)
    _emit(
        policy,
        CapabilityAuditEvent(
            action=CapabilityAuditAction.REVOKED,
            at=_resolve_instant(now),
            jti=issued.jti,
            work_unit=issued.work_unit,
            issuer=issued.issuer,
            scope=issued.scope,
            epoch=issued.epoch,
            expires_at=issued.expires_at,
            reason="revoked by host",
        ),
    )


def rotate_work_unit(
    work_unit: str, *, policy: CapabilityPolicy, now: datetime | None = None
) -> int:
    """Kill every outstanding token for ``work_unit`` at once, consulting no store.

    The epoch is mixed into the derived key, so bumping it means every token
    already minted for this work unit fails at the signature step. That is what
    "revocation is a property of the key" buys: no table, no cache and no window,
    and it works on a policy with no revocation store at all.

    The revocation store is deliberately untouched — the two routes are separate
    in both directions. One :attr:`CapabilityAuditAction.REVOKED` event is
    emitted, naming no single token, because a bulk revocation does not know
    which tokens it killed.
    """
    previous = policy.keyring.epoch_for(work_unit)
    current = policy.keyring.rotate(work_unit)
    _emit(
        policy,
        CapabilityAuditEvent(
            action=CapabilityAuditAction.REVOKED,
            at=_resolve_instant(now),
            jti="",
            work_unit=work_unit,
            issuer="",
            scope=(),
            epoch=current,
            expires_at=None,
            reason=f"epoch rotated: {previous} -> {current}",
        ),
    )
    return current


def is_same_origin(origin: str | None, host: str | None) -> bool:
    """Whether a browser's ``Origin`` names the same host:port as ``Host``.

    Supplied for a host that mounts capability tokens on HTTP; this library wires
    it into no request path (non-claim 5), and a host that never calls it gets no
    origin check.

    ``.netloc`` and **not** ``.hostname``: ``urlsplit`` drops the port from
    ``.hostname``, so ``urlsplit("http://127.0.0.1:8101").hostname`` is
    ``"127.0.0.1"`` and a comparison written that way *accepts* the cross-port
    case this predicate exists to reject. ``.netloc`` is the equivalent of Node's
    ``url.host``. This repo launches instances across ports 8100-8999, so a
    sandbox server beside a live one is the normal arrangement here rather than a
    hypothetical: without the port, the sandbox spends the live server's
    credential.

    ``origin is None`` returns ``True``, because a non-browser client sends no
    ``Origin`` and the attack being blocked is a browser one. The asymmetry is
    deliberate; a host that wants to refuse unlabelled clients does that at its
    own call site. ``""`` and ``"null"`` are *present* origins that do not match,
    not absent ones — an opaque ``Origin: null`` is a sandboxed iframe or a
    ``file://`` page, which is exactly the caller reading it as absent would
    admit. ``host is None`` returns ``False``: there is nothing to compare
    against.

    Known divergence from WHATWG, accepted: ``urlsplit`` keeps an explicit
    default port where a browser drops it, so ``("http://127.0.0.1:80",
    "127.0.0.1")`` is ``False``. It fails closed on a format difference, which is
    the safe direction, and no caller in this repo emits default ports.
    """
    return (
        True
        if origin is None
        else host is not None and urlsplit(origin).netloc.casefold() == host.casefold()
    )


@dataclass(frozen=True)
class NonClaim:
    """Something this primitive does **not** do, and the argument for why not.

    Two fields rather than one so the reason sits in a named place instead of
    being carried by convention — the same shape as this repo's
    ``silent-ok: <reason>`` waiver, where a refusal without an argument is not
    accepted either. Each ``reason`` is meant to be falsifiable: a reviewer who
    disagrees has something to disagree with.
    """

    claim: str
    reason: str


#: What a capability token does not protect, published beside the API that
#: defines it rather than in a document somebody has to find. Six of this
#: ticket's criteria say what the token does; none says what it does not, and a
#: shared library's security primitive is read by implementers in other
#: repositories who will infer a boundary from its name.
#:
#: Importable on purpose: a consuming repository renders this tuple rather than
#: paraphrasing it, which is the enforceable half of "a consuming repository's
#: docs may not restate the primitive as stronger than that text". No gate can
#: reach another repository's prose; making the text the artifact can.
CAPABILITY_NON_SCOPE: tuple[NonClaim, ...] = (
    NonClaim(
        claim=(
            "A capability token constrains what the token authorises, not what the "
            "holder's process can do."
        ),
        reason=(
            "This library signs and verifies bytes. It has no visibility into the runner's "
            "filesystem, network, environment or process table, and nothing here is a "
            "sandbox. A runner that needs isolation gets it from a container or a VM, not "
            "from this."
        ),
    ),
    NonClaim(
        claim="A runner that already holds host credentials gains nothing from scoping.",
        reason=(
            "The token narrows what this token can be spent on; it cannot narrow a secret "
            "the runner obtained another way. The benefit is that the broad secret never "
            "reaches the runner, and lore_eden.security.escrow is where this library now "
            "provides it: deposit_secret puts the secret on a channel the holder's agent "
            "never observes, and redeem_secret serves it exactly once against a token "
            "already verified. A runner that obtained host credentials some other way is "
            "still outside what either primitive can narrow."
        ),
    ),
    NonClaim(
        claim="An audit event records a presentation, not a performance.",
        reason=(
            "ACCEPTED means a valid token was presented for a scope at an instant. Whether "
            "the work performed was the work authorised is unobservable from here; a host "
            "that wants that correlates its own execution record against the jti."
        ),
    ),
    NonClaim(
        claim="There is no confidentiality in transit, and no replay protection within the TTL.",
        reason=(
            "The token is a bearer credential: anyone holding the bytes can spend it, any "
            "number of times, until exp or revocation. TLS is the transport's job. Single "
            "use is not a property a token can be given — the real single-use primitive "
            "is escrow.redeem_secret, which deletes the deposit inside the store's hold "
            "and answers not-found to the second attempt. A host may still call "
            "revoke_capability on first acceptance, but that revokes a credential rather "
            "than spending one, and every presentation before the store write succeeds."
        ),
    ),
    NonClaim(
        claim=(
            "The library does not see HTTP headers, and does not wire is_same_origin into "
            "any request path."
        ),
        reason=(
            "It defines no transport. The predicate is supplied and tested; mounting it on "
            "a request is the host's, and a host that does not call it gets no origin "
            "check."
        ),
    ),
    NonClaim(
        claim=(
            "Revocation is as immediate as the host's store, and bulk revocation is as "
            "durable as the host's keyring."
        ),
        reason=(
            "is_revoked is called on every verification with no caching here, so immediacy "
            "is the store's property; and InMemoryKeyring loses its epochs on process "
            "restart, which silently un-revokes in bulk. A host needing durable bulk "
            "revocation supplies a durable keyring."
        ),
    ),
    NonClaim(
        claim=(
            "An audit sink that silently discards cannot be detected unless it is the named "
            "DISCARDING_AUDIT_SINK."
        ),
        reason=(
            "A host's own no-op callable is indistinguishable from one that writes to a "
            "socket. The named sentinel warns at configuration so a reviewer reading the "
            "config can see it; an unnamed no-op is invisible to this library."
        ),
    ),
)
