"""A secret escrow beside the capability token, served exactly once.

:mod:`lore_eden.security.capabilities` answers one half of the executor
problem: *what may this holder do*. A narrow, signed, short-lived credential
says ``registry:push`` for one work unit and nothing else.

This module is the other half. Some work needs a secret the executor must
**use** and the agent must never **read** — a registry password, a deploy key, a
signing token the host holds broadly and the runner needs for ninety seconds.
Scoping a capability cannot help with that: the secret is not the token.

So there are two channels, and they never meet in one object:

* the **capability** says what may be done, and the agent holds it;
* the **escrow** carries the secret the doing needs, and the agent never
  observes it. :func:`deposit_secret` puts it in an :class:`EscrowStore` and
  hands the depositor a :class:`DepositReceipt` carrying a deposit id, the
  binding, the expiry and a byte length — a name and a number, never a value.

## Redemption authorises on a capability already verified

:func:`redeem_secret` takes a :class:`~lore_eden.security.capabilities.VerifiedCapability`
rather than a second redeem key. The capability module derives its signing key
per ``(issuer, work_unit, epoch)``, so a deposit keyed on the same triple is
dropped by :func:`~lore_eden.security.capabilities.rotate_work_unit` for free —
bulk revocation of deposits with no second credential to get wrong, and no
constant-time compare to write, because there is no second credential to
compare. A deposit also names a ``required_action``, and redemption is refused
unless that action is in ``verified.scope``.

## Exactly once, by the store's protocol rather than by each caller's care

:meth:`EscrowStore.take` is handed a ``decide`` callback and evaluates it
**inside one exclusive hold** on the record: read, decide, delete, return. That
shape is not decoration. The field the scope decision needs — ``required_action``
— lives on the record, so a predicate-free ``take`` would have to remove the
record before it could discover the token does not cover it, and every
out-of-scope refusal would consume somebody else's deposit. With the decision
inside the hold, "deleted exactly on success, strictly before the return" is a
property of the protocol.

## Expiry acts by sweeping; nothing here owns a clock

:func:`deposit_secret`, :func:`redeem_secret` and :func:`sweep_escrow` all take
``now`` as a defaulted keyword parameter, as ``capabilities.py`` does, so the
whole surface is testable as pure-function calls with no clock frozen, patched
or mocked. There is no timer, no alarm, no background thread and no event loop:
expiry is enforced on the two paths that touch a record, and
:func:`sweep_escrow` is the host's bulk call.

## One indistinguishable answer for every deposit-side cause

A deposit that never existed, one already redeemed and one past its expiry all
return :attr:`RedemptionOutcome.NOT_FOUND` with no secret and nothing on the
:class:`Redemption` to tell them apart — distinguishing them hands a holder an
existence oracle. The cause goes to the host's audit sink, which the host has
and the holder does not.

:attr:`RedemptionOutcome.UNAUTHORISED` is deliberately *not* folded in. A holder
told "not found" for a scope mismatch retries and escalates against a deposit
that is fine; and what the distinction reveals — that a deposit exists under an
id the host already handed it, for a work unit it already has a verified token
for — is not an oracle it could not already build.

:class:`EscrowRefusalReason` is a closed enum, where
:class:`~lore_eden.security.capabilities.CapabilityTokenError`'s ``reason`` is
an open string. The divergence is deliberate: a capability's refusal causes grow
with every check added, and the escrow's are exactly these four and are
enumerated by the library itself, so a host can count by cause.

## What this does not protect — the stated non-scope

Published beside the API as :data:`ESCROW_NON_SCOPE`, each item carrying its
reason so a reviewer can falsify it rather than take it on trust.

1. This library defines no transport, so neither a status code nor a streaming
   body limit is its to answer.
2. Single use is the store's property under the EscrowStore contract, not this
   module's.
3. An expired record that no sweep has removed is still present, and no sweep
   removes a record left under a stale key epoch.
4. InMemoryEscrowStore is not durable, and the direction it fails in is the safe
   one.
5. An audit sink that silently discards cannot be detected from here.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Protocol, runtime_checkable

from lore_eden.security.capabilities import (
    CapabilityKeyring,
    NonClaim,
    VerifiedCapability,
    validate_identifier,
)
from lore_eden.timestamps import as_utc, utcnow

logger = logging.getLogger(__name__)

#: The ceiling on a deposited secret, refused at deposit and never truncated. A
#: credential cut short is one that does not work, and the holder finds that out
#: at use rather than at deposit. This library is handed a ``str`` it already
#: holds, so there is no streaming body to stop reading — the transport half of
#: this bound is not here, and :data:`ESCROW_NON_SCOPE` says so.
MAX_SECRET_BYTES = 16 * 1024


def _refuse_an_unholdable_secret(value: object) -> str:
    """The same predicate an identifier is held to, with a value-free message.

    :func:`~lore_eden.security.capabilities.validate_identifier` ends its
    refusal with ``got {value!r}``, which is right for an opaque identifier and
    wrong for a secret: the refusal is one more serialisation, and a traceback
    is one more place the bytes can land. So this is not a fork of the
    identifier rule — it is the same predicate with the value deliberately left
    out, and that difference is the whole reason it exists.
    """
    if type(value) is not str or not value.strip():
        raise ValueError(
            "A deposited secret must be a non-empty string; its value is not named "
            "in this refusal, deliberately."
        )
    return value


class HeldSecret:
    """A secret the holder must spend and nothing may print.

    **Not a dataclass, and it must never become one.** ``dataclasses.asdict``
    recurses into a dataclass-typed field and bypasses ``__repr__`` entirely, so
    a frozen-dataclass version of this class serialises to
    ``{'secret': {'_value': '…'}}`` while ``repr()`` still reads
    ``<HeldSecret redacted>`` — a correct redaction protecting nothing. As a
    plain ``__slots__`` class, ``asdict`` leaves the object alone and
    ``json.dumps(…, default=str)`` writes the redacted text.

    ``__slots__`` is load-bearing for the same reason: with a ``__dict__``,
    ``vars(held)`` is a second way out that no redaction covers.

    ``__reduce__`` raises, so ``pickle.dumps`` and ``copy.deepcopy`` both refuse
    — a pickled secret is a serialisation nobody audited, and a deep copy is a
    second copy nothing tracks. Equality is identity only: ``held == "guess"``
    must not be an oracle, and nothing here ever compares two secrets, which is
    why no constant-time compare appears in this module.

    :meth:`reveal` is the one way out, named so ``grep -rn "\\.reveal()"``
    enumerates every place a secret leaves the wrapper.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = _refuse_an_unholdable_secret(value)

    def reveal(self) -> str:
        """The secret, verbatim — exactly the bytes that were deposited."""
        return self._value

    def __repr__(self) -> str:
        return "<HeldSecret redacted>"

    def __str__(self) -> str:
        return "<HeldSecret redacted>"

    def __reduce__(self) -> object:
        raise TypeError(
            "A HeldSecret cannot be pickled or copied: a serialised secret is one "
            "nobody audited, and a copy is one nothing tracks. Call reveal() at the "
            "point of use instead."
        )


@dataclass(frozen=True)
class EscrowKey:
    """The store's key: the capability triple, plus the deposit's own id.

    The triple is the one the signing key is derived from, which is what makes
    :func:`~lore_eden.security.capabilities.rotate_work_unit` drop every deposit
    for a work unit without reaching into anybody's store.
    """

    issuer: str
    work_unit: str
    epoch: int
    deposit_id: str


@dataclass(frozen=True)
class EscrowRecord:
    """What the store holds. It never crosses to a holder.

    ``secret`` is a :class:`HeldSecret` and not a ``str`` even here: a record
    that never leaves the side channel can still reach a log line, a traceback
    or a host's own debugger.

    Frozen, so a host's own store cannot rewrite ``required_action`` on a record
    under the hold — which is the field the scope check reads.
    """

    key: EscrowKey
    secret: HeldSecret
    required_action: str
    byte_len: int
    deposited_at: datetime
    expires_at: datetime


class TakeDecision(str, Enum):
    """What ``decide`` tells :meth:`EscrowStore.take` to do with the record.

    ``(str, Enum)`` rather than ``StrEnum`` — the latter is 3.11+ and this
    package installs on 3.10 — so a member compares equal to its value.
    """

    TAKE = "take"
    LEAVE = "leave"
    DISCARD = "discard"


@runtime_checkable
class EscrowStore(Protocol):
    """The side channel: where the secret is, and the only thing that holds it.

    **The contract, binding on every implementation:** :meth:`take` acquires one
    exclusive hold on the record for the whole of *read → ``decide`` → delete →
    return*, and calls ``decide`` with that hold held. On
    :attr:`TakeDecision.TAKE` and :attr:`TakeDecision.DISCARD` the record is
    removed **before** :meth:`take` returns; on ``TAKE`` the removed record is
    the return value, and on ``LEAVE`` and ``DISCARD`` the return value is
    ``None``. No concurrent :meth:`take` on the same key may observe the record
    between ``decide`` returning ``TAKE`` and this :meth:`take` returning. A
    ``decide`` that raises consumes nothing, and the hold is released.

    Exactly-once is therefore as true as that hold, and no truer. A store whose
    :meth:`take` is not atomic, or that logs the record, or that caches it,
    breaks the guarantee in a way nothing here can see — the same shape
    :class:`~lore_eden.security.capabilities.RevocationStore`'s docstring
    already uses for immediacy.
    """

    def put(self, key: EscrowKey, record: EscrowRecord) -> None:
        """Store ``record`` under ``key``, refusing to overwrite an existing one.

        A silently replaced deposit is a secret lost with nothing to say so, so
        a collision raises ``ValueError``.
        """

    def take(
        self, key: EscrowKey, decide: Callable[[EscrowRecord], TakeDecision]
    ) -> EscrowRecord | None:
        """Decide and delete under one hold. See this class's contract above."""

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        """Remove and return every record whose ``expires_at <= now``.

        It does **not** remove records under stale key epochs: a store cannot
        know the live epoch set without enumerating work units, and one that
        guessed would delete live deposits.
        """


class InMemoryEscrowStore:
    """Records in a dict behind one lock. For tests and a single-process host.

    **Not durable, and the direction it fails in is the safe one.** A restart
    forgets every deposit, so a secret is *lost* rather than served — the
    opposite of :class:`~lore_eden.security.capabilities.InMemoryKeyring`, whose
    restart silently un-revokes in bulk. A reader skimming both must not
    conflate them.

    One ``threading.Lock`` guards all three methods, rather than a bare
    ``dict.pop`` in :meth:`take`. ``dict.pop`` is a single atomic bytecode under
    CPython's GIL, so a two-thread test passes against no lock at all — green
    for the wrong reason here, and wrong against any store with real I/O, which
    is the class of store the protocol exists to describe.
    """

    def __init__(self) -> None:
        self._records: dict[EscrowKey, EscrowRecord] = {}
        self._guard = threading.Lock()

    def put(self, key: EscrowKey, record: EscrowRecord) -> None:
        with self._guard:
            if key in self._records:
                raise ValueError(
                    f"A deposit already exists under {key.deposit_id} for work unit "
                    f"{key.work_unit}; refusing to overwrite it, because the secret it "
                    "holds would be lost with nothing to say so."
                )
            self._records[key] = record

    def take(
        self, key: EscrowKey, decide: Callable[[EscrowRecord], TakeDecision]
    ) -> EscrowRecord | None:
        with self._guard:
            record = self._records.get(key)
            if record is None:
                return None
            decision = decide(record)
            if decision is TakeDecision.LEAVE:
                return None
            del self._records[key]
            return record if decision is TakeDecision.TAKE else None

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        with self._guard:
            expired = tuple(
                record for record in self._records.values() if record.expires_at <= now
            )
            for record in expired:
                self._records.pop(record.key, None)
            return expired


class EscrowAuditAction(str, Enum):
    """What happened to a deposit. Exactly four things can."""

    DEPOSITED = "deposited"
    REDEEMED = "redeemed"
    REFUSED = "refused"
    SWEPT = "swept"


class EscrowRefusalReason(str, Enum):
    """Why a redemption was refused — closed, and the library enumerates it.

    Four causes, and the library itself knows which applies, so a host can count
    by cause. The holder is told less than this on purpose: ``NO_SUCH_DEPOSIT``
    and ``DEPOSIT_EXPIRED`` both answer ``NOT_FOUND``.
    """

    NO_SUCH_DEPOSIT = "no_such_deposit"
    DEPOSIT_EXPIRED = "deposit_expired"
    OUT_OF_SCOPE = "out_of_scope"
    TOKEN_EXPIRED = "token_expired"


@dataclass(frozen=True)
class EscrowAuditEvent:
    """One thing that happened to one deposit. Names, ids, counts and lengths.

    No field here can hold a secret: ``byte_len`` is a length and
    ``required_action`` is a name. A refusal carries the fields that were
    **known** when it failed and empty values for the rest, exactly as
    :class:`~lore_eden.security.capabilities.CapabilityAuditEvent` does — a
    ``NO_SUCH_DEPOSIT`` refusal read no record, so it knows no
    ``required_action``, no expiry and no length.

    ``reason`` is non-``None`` exactly for :attr:`EscrowAuditAction.REFUSED`.
    ``jti`` names the redeeming token and is ``""`` for a deposit and a sweep,
    neither of which is a presentation.
    """

    action: EscrowAuditAction
    at: datetime
    deposit_id: str
    work_unit: str
    issuer: str
    required_action: str
    epoch: int
    expires_at: datetime | None
    byte_len: int = 0
    jti: str = ""
    reason: EscrowRefusalReason | None = None


EscrowAuditSink = Callable[[EscrowAuditEvent], None]


def _emit(policy: EscrowPolicy, event: EscrowAuditEvent) -> None:
    """Hand ``event`` to the host's sink, and survive a sink that fails.

    The one broad handler in this module, and it is load-bearing for the same
    reason ``capabilities._emit`` is: an unwrapped sink call turns a monitoring
    outage into a security outage, with the refusal raising out of the sink
    instead of out of the check. Logged with its traceback rather than
    swallowed.
    """
    try:
        policy.audit_sink(event)
    except Exception:
        logger.exception("escrow audit sink %r failed handling %r", policy.audit_sink, event)


def _refuse_a_missing_collaborator(store: object, keyring: object, sink: object) -> None:
    """None of the three has a default, because each default is the unsafe one."""
    if store is None:
        raise ValueError(
            "A store is required: it is the side channel, and a default one would be "
            "a shared mutable global holding every host's secrets."
        )
    if keyring is None:
        raise ValueError(
            "A keyring is required, and it must be the one the CapabilityPolicy reads: "
            "a deposit's epoch and a token's epoch have to come from the same place or "
            "rotate_work_unit would drop neither."
        )
    if sink is None:
        raise ValueError(
            "An audit sink is required: a deposited secret with no audit trail cannot "
            "be told apart from one that never existed."
        )


def _refuse_an_impossible_window(default_lifetime: timedelta, max_lifetime: timedelta) -> None:
    """A non-positive lifetime makes dead deposits; a default past the ceiling is unusable."""
    if max_lifetime <= timedelta(0):
        raise ValueError(f"max_lifetime must be positive; this one is {max_lifetime}.")
    if default_lifetime <= timedelta(0):
        raise ValueError(f"default_lifetime must be positive; this one is {default_lifetime}.")
    if default_lifetime > max_lifetime:
        raise ValueError(
            f"default_lifetime {default_lifetime} is over max_lifetime {max_lifetime}, "
            "so the default could never be deposited."
        )


@dataclass(frozen=True)
class EscrowPolicy:
    """The collaborators and the bounds, supplied by the host.

    **There is no secret field, and there must never be one.** The escrow signs
    and verifies nothing, so it needs no key — and the enumerated
    "the secret appears nowhere" search excludes this object on the written
    ground that it holds no secret. A field added here would make that exclusion
    a hole the size of whatever was added.

    Everything is checked in ``__post_init__``, so a weak configuration is named
    at **configuration** time rather than at first use — the same argument
    :class:`~lore_eden.security.capabilities.CapabilityPolicy` makes.
    ``store``, ``keyring`` and ``audit_sink`` have no defaults, because the
    default for each would be the insecure one.
    """

    store: EscrowStore
    keyring: CapabilityKeyring
    audit_sink: EscrowAuditSink
    default_lifetime: timedelta = timedelta(minutes=5)
    max_lifetime: timedelta = timedelta(minutes=5)

    def __post_init__(self) -> None:
        _refuse_a_missing_collaborator(self.store, self.keyring, self.audit_sink)
        _refuse_an_impossible_window(self.default_lifetime, self.max_lifetime)


@dataclass(frozen=True)
class DepositReceipt:
    """What the depositor keeps and may hand on. A length and a name, no value.

    ``byte_len`` crosses to a holder because it is a length of the secret and
    not a fact about its content; ``required_action`` is the name of the action
    a token must carry to spend it.
    """

    deposit_id: str
    work_unit: str
    issuer: str
    required_action: str
    epoch: int
    byte_len: int
    deposited_at: datetime
    expires_at: datetime


class RedemptionOutcome(str, Enum):
    """What a redemption did. Three answers, and the middle one covers three causes.

    ``NOT_FOUND`` is returned for a deposit that never existed, one already
    redeemed and one past its expiry alike. ``UNAUTHORISED`` is a scope miss or
    a stale :class:`~lore_eden.security.capabilities.VerifiedCapability`, and
    both leave the record where it is.
    """

    REDEEMED = "redeemed"
    NOT_FOUND = "not_found"
    UNAUTHORISED = "unauthorised"


@dataclass(frozen=True)
class Redemption:
    """The answer to one :func:`redeem_secret` call.

    ``secret`` is non-``None`` exactly for :attr:`RedemptionOutcome.REDEEMED`.
    ``deposit_id`` is the id that was **asked about**, handed straight back: it
    carries the question and never the answer, so the three ``NOT_FOUND`` causes
    stay indistinguishable through it.
    """

    outcome: RedemptionOutcome
    deposit_id: str
    secret: HeldSecret | None = None


def _instant(now: datetime | None) -> datetime:
    """``utcnow()`` when unset, a naive value read as the UTC it already is, whole seconds.

    Truncated for ``capabilities._whole_seconds``' reason: a host folding these
    events cannot correlate a deposit stamped at ``.499`` with a redemption
    stamped at ``.501``, and a comparison against its own untruncated clock then
    decides an expiry a second early or late depending on where in the second
    the call landed.
    """
    moment = utcnow() if now is None else as_utc(now)
    return datetime.fromtimestamp(int(moment.timestamp()), tz=timezone.utc)


def _bounded_lifetime(lifetime: timedelta | None, policy: EscrowPolicy) -> timedelta:
    """Bounded by the policy, not by the caller, and refused rather than clamped.

    A silent clamp hides that the caller asked for twenty-four hours, and the
    host that configured five minutes never finds out anyone wanted past it.
    """
    wanted = policy.default_lifetime if lifetime is None else lifetime
    if wanted <= timedelta(0):
        raise ValueError(f"lifetime must be positive; got {wanted}.")
    if wanted > policy.max_lifetime:
        raise ValueError(
            f"A lifetime of {wanted} is over this policy's max_lifetime of "
            f"{policy.max_lifetime}. The bound is the policy's, not the caller's; raise "
            "max_lifetime deliberately if a longer deposit is wanted."
        )
    return wanted


def _measure_secret(secret: str) -> int:
    """The secret's length in **bytes**, refusing one over the ceiling.

    Bytes rather than characters: a two-byte character counted as one would let
    a secret twice the ceiling through. The message names the length and the
    constant and never the value.
    """
    length = len(secret.encode("utf-8"))
    if length > MAX_SECRET_BYTES:
        raise ValueError(
            f"A deposited secret must be at most MAX_SECRET_BYTES ({MAX_SECRET_BYTES}) "
            f"bytes; this one is {length}. It is refused, not truncated: a credential "
            "cut short is one that does not work, and the holder would find that out "
            "at use."
        )
    return length


def deposit_secret(
    *,
    secret: str,
    work_unit: str,
    issuer: str,
    required_action: str,
    policy: EscrowPolicy,
    lifetime: timedelta | None = None,
    now: datetime | None = None,
) -> DepositReceipt:
    """Put ``secret`` in the store, bound to one work unit, issuer and action.

    Every parameter is keyword-only, for :func:`issue_capability`'s stated
    reason: ``work_unit`` and ``issuer`` are both opaque strings, and a
    positional call site that transposed them would bind the wrong pair with
    nothing to say so.

    The deposit id is generated here, as ``jti`` is, because a caller-supplied
    id can be guessed or collided — and
    :attr:`RedemptionOutcome.UNAUTHORISED` is distinguishable from
    ``NOT_FOUND``, so a holder who could guess ids could enumerate which
    deposits exist for a work unit it holds a token for.

    Emits exactly one :attr:`EscrowAuditAction.DEPOSITED` event on success, and
    none at all on any refusal — including a refusal from the store itself,
    which is why the event comes after the write rather than before it.

    :raises ValueError: for a secret that is not a non-empty string or is over
        :data:`MAX_SECRET_BYTES`, an identifier that is not one, or a lifetime
        outside the policy's window.
    """
    bound_work_unit = validate_identifier("work_unit", work_unit)
    bound_issuer = validate_identifier("issuer", issuer)
    bound_action = validate_identifier("required_action", required_action)
    held = HeldSecret(secret)
    byte_len = _measure_secret(held.reveal())
    window = _bounded_lifetime(lifetime, policy)

    moment = _instant(now)
    expires_at = moment + timedelta(seconds=int(window.total_seconds()))
    key = EscrowKey(
        issuer=bound_issuer,
        work_unit=bound_work_unit,
        epoch=policy.keyring.epoch_for(bound_work_unit),
        deposit_id=str(uuid.uuid4()),
    )
    policy.store.put(
        key,
        EscrowRecord(
            key=key,
            secret=held,
            required_action=bound_action,
            byte_len=byte_len,
            deposited_at=moment,
            expires_at=expires_at,
        ),
    )
    receipt = DepositReceipt(
        deposit_id=key.deposit_id,
        work_unit=key.work_unit,
        issuer=key.issuer,
        required_action=bound_action,
        epoch=key.epoch,
        byte_len=byte_len,
        deposited_at=moment,
        expires_at=expires_at,
    )
    _emit(
        policy,
        EscrowAuditEvent(
            action=EscrowAuditAction.DEPOSITED,
            at=moment,
            deposit_id=receipt.deposit_id,
            work_unit=receipt.work_unit,
            issuer=receipt.issuer,
            required_action=receipt.required_action,
            epoch=receipt.epoch,
            expires_at=receipt.expires_at,
            byte_len=receipt.byte_len,
        ),
    )
    return receipt


def _redemption_event(
    *,
    action: EscrowAuditAction,
    at: datetime,
    verified: VerifiedCapability,
    deposit_id: str,
    record: EscrowRecord | None,
    reason: EscrowRefusalReason | None,
) -> EscrowAuditEvent:
    """One event shape for every path through :func:`redeem_secret`.

    A refusal that read no record knows no ``required_action``, no expiry and no
    length, so those are empty rather than invented. ``jti`` is always known: a
    refusal a host cannot attribute to a presenter is not an audit trail.
    """
    return EscrowAuditEvent(
        action=action,
        at=at,
        deposit_id=deposit_id,
        work_unit=verified.work_unit,
        issuer=verified.issuer,
        required_action="" if record is None else record.required_action,
        epoch=verified.epoch,
        expires_at=None if record is None else record.expires_at,
        byte_len=0 if record is None else record.byte_len,
        jti=verified.jti,
        reason=reason,
    )


def redeem_secret(
    verified: VerifiedCapability,
    deposit_id: str,
    *,
    policy: EscrowPolicy,
    now: datetime | None = None,
) -> Redemption:
    """Spend a deposit once, on the authority of a token already verified.

    The order is fixed, and the two "expired" checks are deliberately separate:
    one is the holder's credential and the other is the host's deposit.

    1. An expired ``verified`` is :attr:`RedemptionOutcome.UNAUTHORISED` with
       reason :attr:`EscrowRefusalReason.TOKEN_EXPIRED`, and **the store is not
       read at all**. A :class:`VerifiedCapability` is an object a holder can
       keep; verification happening earlier is not authority holding forever.
    2. The key is the capability triple plus ``deposit_id``. The epoch comes off
       the token, which ``verify_capability`` has already checked against the
       keyring — so there is no second keyring read and no window between the
       check and the use.
    3. One :meth:`EscrowStore.take`, whose ``decide`` discards an expired record
       (it can never be spent, so leaving it is only litter), **leaves** a
       record whose ``required_action`` is outside ``verified.scope`` so a
       correctly scoped token can still spend it, and otherwise takes it.

    Exactly one audit event is emitted per call, and this function never raises
    on a refusal — it returns a :class:`Redemption`.

    :raises ValueError: for a ``deposit_id`` that is not a non-empty string.
    """
    moment = _instant(now)
    if verified.expires_at <= moment:
        _emit(
            policy,
            _redemption_event(
                action=EscrowAuditAction.REFUSED,
                at=moment,
                verified=verified,
                deposit_id=deposit_id,
                record=None,
                reason=EscrowRefusalReason.TOKEN_EXPIRED,
            ),
        )
        return Redemption(RedemptionOutcome.UNAUTHORISED, deposit_id)

    bound_id = validate_identifier("deposit_id", deposit_id)
    key = EscrowKey(
        issuer=verified.issuer,
        work_unit=verified.work_unit,
        epoch=verified.epoch,
        deposit_id=bound_id,
    )
    seen: list[EscrowRecord] = []
    refusals: list[EscrowRefusalReason] = []

    def decide(record: EscrowRecord) -> TakeDecision:
        seen.append(record)
        if record.expires_at <= moment:
            refusals.append(EscrowRefusalReason.DEPOSIT_EXPIRED)
            return TakeDecision.DISCARD
        if record.required_action not in verified.scope:
            refusals.append(EscrowRefusalReason.OUT_OF_SCOPE)
            return TakeDecision.LEAVE
        return TakeDecision.TAKE

    taken = policy.store.take(key, decide)
    if taken is not None:
        _emit(
            policy,
            _redemption_event(
                action=EscrowAuditAction.REDEEMED,
                at=moment,
                verified=verified,
                deposit_id=bound_id,
                record=taken,
                reason=None,
            ),
        )
        return Redemption(RedemptionOutcome.REDEEMED, bound_id, taken.secret)

    reason = refusals[0] if refusals else EscrowRefusalReason.NO_SUCH_DEPOSIT
    _emit(
        policy,
        _redemption_event(
            action=EscrowAuditAction.REFUSED,
            at=moment,
            verified=verified,
            deposit_id=bound_id,
            record=seen[0] if seen else None,
            reason=reason,
        ),
    )
    if reason is EscrowRefusalReason.OUT_OF_SCOPE:
        return Redemption(RedemptionOutcome.UNAUTHORISED, bound_id)
    return Redemption(RedemptionOutcome.NOT_FOUND, bound_id)


def sweep_escrow(policy: EscrowPolicy, *, now: datetime | None = None) -> int:
    """Remove every expired record, and return how many went.

    The host's bulk call, and the only one. Nothing here owns a clock: a timer
    or an alarm would break the pure-function testability this surface was built
    for, so the two paths that touch a record enforce expiry themselves and this
    is for the records nobody comes back for.

    One :attr:`EscrowAuditAction.SWEPT` event per removed record, each naming
    its own ``deposit_id`` — a single bulk event with no id is not auditable.
    Returns a count, and never a record or a secret: the bulk call is the one
    with no business holding one.
    """
    moment = _instant(now)
    removed = policy.store.sweep(moment)
    for record in removed:
        _emit(
            policy,
            EscrowAuditEvent(
                action=EscrowAuditAction.SWEPT,
                at=moment,
                deposit_id=record.key.deposit_id,
                work_unit=record.key.work_unit,
                issuer=record.key.issuer,
                required_action=record.required_action,
                epoch=record.key.epoch,
                expires_at=record.expires_at,
                byte_len=record.byte_len,
            ),
        )
    return len(removed)


#: What the escrow does not protect, published beside the API that defines it
#: rather than in a document somebody has to find, and reusing
#: :class:`~lore_eden.security.capabilities.NonClaim` rather than declaring a
#: second one — a consuming repository renders both tuples and should not have
#: two types to handle.
ESCROW_NON_SCOPE: tuple[NonClaim, ...] = (
    NonClaim(
        claim=(
            "This library defines no transport, so neither a status code nor a "
            "streaming body limit is its to answer."
        ),
        reason=(
            "MAX_SECRET_BYTES is a value-in refusal: deposit_secret is handed a str the "
            "host already holds, so there is no request body to stop reading. Answering "
            "413 before buffering the rest of an upload, and still answering 413 when a "
            "cancel is rejected, are properties of a transport that does not exist here "
            "— as CAPABILITY_NON_SCOPE already says of is_same_origin."
        ),
    ),
    NonClaim(
        claim=(
            "Single use is the store's property under the EscrowStore contract, not "
            "this module's."
        ),
        reason=(
            "redeem_secret calls take exactly once and caches nothing, so exactly-once "
            "is as true as the store's hold and no truer. A store whose take is not "
            "atomic, or that logs the record, or that caches it, serves one deposit "
            "twice and nothing here can see that happen."
        ),
    ),
    NonClaim(
        claim=(
            "An expired record that no sweep has removed is still present, and no "
            "sweep removes a record left under a stale key epoch."
        ),
        reason=(
            "Expiry refuses a redemption; it does not reach into a host's durable "
            "storage on its own, so until sweep_escrow runs an expired record is still "
            "on disk — refused, but there. Nor can any sweep drop a stale-epoch record: "
            "a store cannot know the live epoch set without enumerating work units, and "
            "one that guessed would delete live deposits."
        ),
    ),
    NonClaim(
        claim=(
            "InMemoryEscrowStore is not durable, and the direction it fails in is the "
            "safe one."
        ),
        reason=(
            "A restart forgets every deposit, so a secret is lost rather than served. "
            "That is the opposite direction from InMemoryKeyring, whose restart loses "
            "its epochs and so silently un-revokes in bulk; a reader skimming the two "
            "must not conflate them. A host needing deposits to survive its own process "
            "supplies a store that does."
        ),
    ),
    NonClaim(
        claim="An audit sink that silently discards cannot be detected from here.",
        reason=(
            "This module names no sentinel sink and gives audit_sink no default, so "
            "there is nothing to warn about at configuration time: a host's own no-op "
            "callable is indistinguishable from one that writes to a socket. The cost "
            "is concrete: telling a never-existed deposit from an already-redeemed one "
            "is only recoverable by correlating DEPOSITED against REDEEMED on a "
            "deposit_id, and a sink that drops them silently has nothing to correlate."
        ),
    ),
)
