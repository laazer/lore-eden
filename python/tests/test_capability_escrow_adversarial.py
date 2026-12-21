"""The escrow cases a green `test_capability_escrow.py` would have survived.

Every test here was written against a **surviving mutant**. A throwaway
reference implementation of `escrow.py` was built from spec artifact
`2b3ff42b-ad93-4090-9104-35169bedca5c`, driven green against
`test_capability_escrow.py`, and then broken 66 ways. Forty-two mutants died.
The twenty-four that lived are each killed by a test below, and the mutant is
named in that test's docstring — so a reviewer can re-break the implementation
and watch the right test turn red, rather than taking the coverage on trust.

A second file rather than more of the first for one measured reason:
`tests/test_capability_escrow.py` is 2450 lines of `MAX_TEST_FILE_LINES = 2500`
(`gates/lore_eden_gates/py_organization_check.py:82`). The first file is the
twelve criteria walked one class per criterion; this one is organised the other
way, by the gap, with each class naming the criterion the gap makes false.

**The shapes of gap this found, which is the part worth reading.**

*A constant asserted only through itself.* Every ceiling test in the first suite
compares against `MAX_SECRET_BYTES`, so the suite is green with the ceiling set
to 64 bytes — the one value criterion 5 actually names, `16 * 1024`, was the only
thing unchecked. Written here with the literal.

*A guarantee stated in a docstring and nowhere else.* `EscrowPolicy.__post_init__`
could validate nothing; `EscrowPolicy` could carry a `secret` field, which is the
exact premise criterion 1 cites when it excludes the policy from its
serialisation set. Both passed 171 tests.

*A field exempted for a reason the exemption does not check.* Criterion 1 lets
`byte_len` through because it is a length, and the walker steps over
`HeldSecret` because the bytes have to live somewhere. Neither exemption
re-checks its premise: `byte_len` could count characters, and `HeldSecret` could
drop `__slots__` and hand its value out through `__dict__`.

*A value that is never compared to the value that went in.* The deposited secret
could be silently `.strip()`ped — on the way in or on the way out — and nothing
noticed, because the one sentinel the suite deposits has no surrounding
whitespace. A secret is bytes, and a PEM block ends in a newline.

*The lock that was only tested on one method.* Criterion 4's probe proves `take`
holds its hold. `put` and `sweep` were never contended, and an unlocked `sweep`
racing a redemption serves one deposit twice.
"""

from __future__ import annotations

import dataclasses
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from lore_eden.security.capabilities import (
    CapabilityAuditEvent,
    InMemoryKeyring,
    rotate_work_unit,
)
from lore_eden.security.escrow import (
    MAX_SECRET_BYTES,
    DepositReceipt,
    EscrowAuditAction,
    EscrowAuditEvent,
    EscrowKey,
    EscrowPolicy,
    EscrowRecord,
    EscrowRefusalReason,
    EscrowStore,
    HeldSecret,
    InMemoryEscrowStore,
    Redemption,
    RedemptionOutcome,
    TakeDecision,
    redeem_secret,
    sweep_escrow,
)
from test_capability_escrow import (
    ACTION,
    CONTENDED_ROUNDS,
    ESCROW_SENTINEL,
    FAR_FUTURE,
    OTHER_ACTION,
    PROBE_BLOCKED_SECONDS,
    PROBE_JOIN_SECONDS,
    T0,
    WORK_UNIT,
    Bench,
    RecordingEscrowSink,
    _CountingStore,
    assert_store_is_empty,
    authorised,
    bench,
    deposit,
    key_of,
    peek,
)

#: An instant with microseconds on it, and the whole second it truncates to is
#: `T0` — so every "did this get rounded?" assertion can be written against the
#: constant the rest of the suite already uses.
RAGGED = T0 + timedelta(microseconds=499_000)

#: Multibyte on purpose: `len()` and `len(encode("utf-8"))` differ, which is the
#: only way to tell a byte count from a character count.
MULTIBYTE_SECRET = "ménagerie-π-" + "é" * 24

#: Secrets whose surrounding whitespace is **significant**. A PEM block ends in a
#: newline and a token pasted from a shell may carry one; `strip()` quietly
#: hands the holder a different credential from the one the host deposited.
RAGGED_EDGED_SECRETS = (
    pytest.param(" leading-space-matters", id="leading-space"),
    pytest.param("trailing-space-matters ", id="trailing-space"),
    pytest.param("-----BEGIN KEY-----\nabcdef\n-----END KEY-----\n", id="pem-block"),
    pytest.param("\ttab-wrapped\t", id="tabs"),
    pytest.param("inner space and\nnewline", id="inner-whitespace"),
)

#: The fields `EscrowPolicy` is fixed at (spec R3). Named exhaustively rather
#: than as a floor: criterion 1 excludes the policy from its serialisation set on
#: the stated ground that the policy *holds no secret*, and a floor-shaped
#: assertion would let a `secret` field be added underneath that reason.
POLICY_FIELDS = (
    "store",
    "keyring",
    "audit_sink",
    "default_lifetime",
    "max_lifetime",
)


@pytest.fixture
def host() -> Bench:
    """One host's pair of policies. Defined here rather than imported.

    Importing a fixture from another module binds it in this one too, but
    pyflakes reads the import as unused and the `tests/*` ignore list does not
    cover `F401`. One line is cheaper than a waiver.
    """
    return bench()


def escrow_policy(**overrides) -> EscrowPolicy:
    """An `EscrowPolicy` built directly, so a collaborator can be left out.

    `bench()` substitutes a real store for a missing one, which is right for
    every test about the escrow and wrong for the tests about configuring it.
    """
    fields = {
        "store": InMemoryEscrowStore(),
        "keyring": InMemoryKeyring(),
        "audit_sink": RecordingEscrowSink(),
    }
    fields.update(overrides)
    return EscrowPolicy(**fields)


class _RefusingPut:
    """A store whose `put` refuses. The store-side half of "nothing is stored".

    A duplicate key cannot be provoked through `deposit_secret` — the library
    generates a fresh `uuid4` every time, which is the point of R3 — so the only
    honest way to reach the failing-`put` path is a store that fails it.
    """

    def __init__(self) -> None:
        self.puts = 0

    def put(self, key: EscrowKey, record: EscrowRecord) -> None:
        self.puts += 1
        raise ValueError("this store refuses every put, deliberately.")

    def take(self, key: EscrowKey, decide) -> EscrowRecord | None:
        return None

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        return ()


class _NoTake:
    """`put` and `sweep` but no `take` — what the protocol check must reject."""

    def put(self, key: EscrowKey, record: EscrowRecord) -> None: ...

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        return ()


def redeem(host: Bench, receipt: DepositReceipt, **overrides) -> Redemption:
    """`redeem_secret` with a freshly authorised token and this suite's `now`."""
    verified = overrides.pop("verified", None) or authorised(
        host, **{key: overrides.pop(key) for key in ("scope", "expect_scope") if key in overrides}
    )
    return redeem_secret(
        verified,
        overrides.pop("deposit_id", receipt.deposit_id),
        policy=host.escrow,
        now=overrides.pop("now", T0),
    )


class TestTheCeilingIsTheValueTheCriterionNames:
    """Criterion 5 — `MAX_SECRET_BYTES` (16 * 1024), refused not truncated.

    Mutants that survived: `MAX_SECRET_BYTES = 32 * 1024` and
    `MAX_SECRET_BYTES = 64`. Every ceiling assertion in the first suite is
    written against the constant, so it moves with it; and this suite's sentinel
    is 48 bytes, so even a 64-byte ceiling leaves every deposit in the file
    working. The criterion names a number, so a test has to.
    """

    def test_the_ceiling_is_sixteen_kibibytes(self) -> None:
        """The literal, not the constant — the constant cannot check itself."""
        assert MAX_SECRET_BYTES == 16 * 1024

    def test_a_secret_of_exactly_sixteen_kibibytes_is_accepted(self, host: Bench) -> None:
        """The boundary from below, measured against the literal."""
        receipt = deposit(host, secret="a" * (16 * 1024))
        assert receipt.byte_len == 16 * 1024

    def test_a_secret_one_byte_past_sixteen_kibibytes_is_refused(self, host: Bench) -> None:
        """And nothing is stored and nothing is audited, as R4 requires."""
        with pytest.raises(ValueError, match="refused, not truncated"):
            deposit(host, secret="a" * (16 * 1024 + 1))
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []


class TestEveryClockReadingPathTruncatesToTheSecond:
    """Criterion 8 / spec R6 step 1 — whole seconds, as `_whole_seconds` does.

    Mutants that survived: dropping the truncation in `deposit_secret`, in
    `redeem_secret` and in `sweep_escrow` — all three, independently.

    Nothing *behavioural* distinguishes them, which is why they survived: every
    `expires_at` this library writes already lands on a whole second, so for any
    fractional moment inside the expiring second `expires_at <= moment` answers
    the same either way. What changes is the **recorded** instant, and the
    reason `capabilities._whole_seconds` exists is that a host folding these
    events cannot correlate a deposit stamped at `.499` with a redemption
    stamped at `.501` — and a comparison against a host's own non-truncated
    clock then decides an expiry a second early or late depending on where in
    the second the call landed, which is the intermittency nobody can reproduce.
    """

    def test_a_deposit_stamps_the_receipt_on_the_whole_second(self, host: Bench) -> None:
        receipt = deposit(host, now=RAGGED)
        assert receipt.deposited_at == T0
        assert receipt.deposited_at.microsecond == 0
        assert receipt.expires_at.microsecond == 0

    def test_a_deposit_stamps_its_audit_event_on_the_whole_second(self, host: Bench) -> None:
        deposit(host, now=RAGGED)
        (event,) = host.escrow_sink.of(EscrowAuditAction.DEPOSITED)
        assert event.at == T0

    def test_a_redemption_stamps_its_audit_event_on_the_whole_second(self, host: Bench) -> None:
        receipt = deposit(host)
        host.escrow_sink.clear()
        redeem(host, receipt, now=RAGGED)
        (event,) = host.escrow_sink.of(EscrowAuditAction.REDEEMED)
        assert event.at == T0

    def test_a_refusal_stamps_its_audit_event_on_the_whole_second(self, host: Bench) -> None:
        """The refusal path reads the clock before anything else, so it too."""
        receipt = deposit(host)
        host.escrow_sink.clear()
        redeem(host, receipt, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION, now=RAGGED)
        (event,) = host.escrow_sink.of(EscrowAuditAction.REFUSED)
        assert event.at == T0

    def test_a_sweep_stamps_its_audit_event_on_the_whole_second(self, host: Bench) -> None:
        deposit(host, lifetime=timedelta(minutes=1))
        ragged_future = T0 + timedelta(minutes=2, microseconds=499_000)
        assert sweep_escrow(host.escrow, now=ragged_future) == 1
        (event,) = host.escrow_sink.of(EscrowAuditAction.SWEPT)
        assert event.at == T0 + timedelta(minutes=2)


class TestThePolicyRefusesAWeakConfigurationAtConfigurationTime:
    """Criterion 5 / spec R3 — the policy validates its own collaborators.

    Mutants that survived: `__post_init__` replaced with `return`, and a
    `secret: str = "..."` field added to `EscrowPolicy`.

    The second is the worse of the two. Criterion 1 excludes `EscrowPolicy` from
    its serialisation set, and the reason it writes down is that the policy holds
    no secret — unlike `CapabilityPolicy`, which holds the signing key as a plain
    `str` at `capabilities.py:389`. An exclusion carries its premise; if the
    premise can change without a test noticing, the exclusion is a hole in
    criterion 1 the size of whatever gets added.
    """

    @pytest.mark.parametrize("missing", ["store", "keyring", "audit_sink"])
    def test_a_missing_collaborator_is_refused(self, missing: str) -> None:
        """None of the three has a default, because each default is the unsafe one."""
        with pytest.raises(ValueError, match=missing.split("_")[0]):
            escrow_policy(**{missing: None})

    def test_a_default_lifetime_over_the_ceiling_is_refused(self) -> None:
        """A default that could never be deposited is a configuration, not a bound."""
        with pytest.raises(ValueError, match="max_lifetime"):
            escrow_policy(
                default_lifetime=timedelta(minutes=10), max_lifetime=timedelta(minutes=5)
            )

    @pytest.mark.parametrize(
        "window",
        [
            pytest.param({"default_lifetime": timedelta(0)}, id="zero-default"),
            pytest.param({"default_lifetime": timedelta(seconds=-1)}, id="negative-default"),
            pytest.param(
                {"default_lifetime": timedelta(0), "max_lifetime": timedelta(0)}, id="zero-max"
            ),
            pytest.param(
                {
                    "default_lifetime": timedelta(seconds=-2),
                    "max_lifetime": timedelta(seconds=-1),
                },
                id="negative-max",
            ),
        ],
    )
    def test_a_non_positive_window_is_refused(self, window: dict) -> None:
        with pytest.raises(ValueError, match="positive"):
            escrow_policy(**window)

    def test_the_policy_carries_exactly_the_five_fields_the_spec_fixes(self) -> None:
        """Exhaustive, not a floor — see this class's docstring.

        A sixth field is not forbidden because five is a magic number; it is
        forbidden because criterion 1's written reason for excluding this object
        is a claim about what it contains.
        """
        assert tuple(field.name for field in dataclasses.fields(EscrowPolicy)) == POLICY_FIELDS

    def test_no_policy_field_is_named_or_typed_like_a_secret(self) -> None:
        for field in dataclasses.fields(EscrowPolicy):
            assert "secret" not in field.name
            assert "secret" not in str(field.type).lower()


class TestTheEpochComesOffTheTokenAndNotTheKeyring:
    """Criterion 6 / spec R6 step 4 — `verified.epoch`, read once, by whom it was.

    Mutant that survived: `epoch=policy.keyring.epoch_for(verified.work_unit)`
    in place of `epoch=verified.epoch`.

    Criterion 6's own tests cannot tell these apart: they rotate and *then*
    issue, so the token's epoch and the keyring's agree. The difference appears
    only for a `VerifiedCapability` the holder was already carrying when the
    rotation happened — which is the whole reason the spec fixes the epoch as
    the token's. `verify_capability` already checked that epoch against the
    keyring; reading it again opens a window between the check and the use, and
    makes the escrow refuse a credential the capability layer accepted.

    This cuts the way the spec chose, which is the narrower way: rotation drops
    *deposits made under the old epoch* (criterion 6, still green), and it does
    not retroactively unauthorise a token already verified against them.
    """

    def test_a_capability_verified_before_a_rotation_still_redeems_its_own_deposit(
        self, host: Bench
    ) -> None:
        receipt = deposit(host)
        verified = authorised(host)
        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)
        redemption = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        assert redemption.outcome is RedemptionOutcome.REDEEMED
        assert redemption.secret is not None
        assert redemption.secret.reveal() == ESCROW_SENTINEL

    def test_the_key_a_redemption_builds_is_the_one_the_deposit_was_stored_under(
        self, host: Bench
    ) -> None:
        """Stated as the key, so a reader sees which four values it is made of."""
        receipt = deposit(host)
        verified = authorised(host)
        assert key_of(receipt) == EscrowKey(
            issuer=verified.issuer,
            work_unit=verified.work_unit,
            epoch=verified.epoch,
            deposit_id=receipt.deposit_id,
        )


class TestTheAuditTrailCanBeCorrelated:
    """Criterion 7 / spec R7 — the events carry the ids a host folds them by.

    Mutants that survived: `jti=""` on the `REDEEMED` event, and `at` on the
    `DEPOSITED` event drifting thirty seconds from the receipt's
    `deposited_at`.

    Criterion 7 counts the events and pins the refusal reasons, and criterion 1
    proves none of them carries the secret. Nothing asked whether the host can
    tell *which token* spent a deposit, or whether the trail and the receipt
    agree about when it happened — and those two are the only reasons the trail
    exists. Criterion 7's own escape hatch depends on it: "never-existed versus
    already-redeemed is recoverable only by correlating the host's own
    DEPOSITED/REDEEMED events on `deposit_id`".
    """

    def test_the_redeemed_event_names_the_token_that_spent_the_deposit(
        self, host: Bench
    ) -> None:
        receipt = deposit(host)
        verified = authorised(host)
        host.escrow_sink.clear()
        redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        (event,) = host.escrow_sink.of(EscrowAuditAction.REDEEMED)
        assert event.jti == verified.jti
        assert event.jti != ""

    @pytest.mark.parametrize(
        "case",
        [
            pytest.param("out-of-scope", id="out-of-scope"),
            pytest.param("token-expired", id="token-expired"),
            pytest.param("no-such-deposit", id="no-such-deposit"),
        ],
    )
    def test_every_refusal_that_had_a_token_names_it(self, host: Bench, case: str) -> None:
        """A refusal a host cannot attribute to a presenter is not an audit trail."""
        receipt = deposit(host)
        if case == "out-of-scope":
            verified = authorised(host, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION)
            moment = T0
        elif case == "token-expired":
            verified = authorised(host, lifetime=timedelta(minutes=1))
            moment = T0 + timedelta(minutes=2)
        else:
            verified = authorised(host)
            moment = T0
        host.escrow_sink.clear()
        asked = receipt.deposit_id if case != "no-such-deposit" else str(uuid.uuid4())
        redeem_secret(verified, asked, policy=host.escrow, now=moment)
        (event,) = host.escrow_sink.of(EscrowAuditAction.REFUSED)
        assert event.jti == verified.jti
        assert event.reason is not None

    def test_the_deposited_and_swept_events_name_no_token(self, host: Bench) -> None:
        """Neither is a presentation, so neither has a `jti` to name — R7."""
        deposit(host, lifetime=timedelta(minutes=1))
        sweep_escrow(host.escrow, now=T0 + timedelta(minutes=2))
        for action in (EscrowAuditAction.DEPOSITED, EscrowAuditAction.SWEPT):
            (event,) = host.escrow_sink.of(action)
            assert event.jti == ""

    def test_the_deposited_event_and_the_receipt_agree_about_when(self, host: Bench) -> None:
        receipt = deposit(host)
        (event,) = host.escrow_sink.of(EscrowAuditAction.DEPOSITED)
        assert event.at == receipt.deposited_at
        assert event.expires_at == receipt.expires_at
        assert event.deposit_id == receipt.deposit_id

    def test_the_swept_event_and_the_receipt_agree_about_what_went(self, host: Bench) -> None:
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        sweep_escrow(host.escrow, now=T0 + timedelta(minutes=2))
        (event,) = host.escrow_sink.of(EscrowAuditAction.SWEPT)
        assert event.deposit_id == receipt.deposit_id
        assert event.expires_at == receipt.expires_at
        assert event.work_unit == receipt.work_unit
        assert event.epoch == receipt.epoch


class TestALengthIsMeasuredInBytesEverywhereItAppears:
    """Criteria 1 and 5 — `byte_len` is a length, and it is a length in bytes.

    Mutant that survived: `byte_len = len(secret)` on the record, the receipt and
    every event, with the ceiling still checked against the encoded length.

    Criterion 1 permits `byte_len` to cross to the holder *because it is a
    length and not a value* — and criterion 5 has a test that the ceiling is
    measured in bytes rather than characters, which pins the refusal and not the
    number that gets reported. For a multibyte secret the two differ, and a
    character count is a different fact about the secret than the one the
    exemption was granted for.
    """

    def test_the_two_lengths_this_class_distinguishes_really_do_differ(self) -> None:
        """The control. Without it the three tests below could both be vacuous."""
        assert len(MULTIBYTE_SECRET) != len(MULTIBYTE_SECRET.encode("utf-8"))

    def test_the_receipt_reports_the_utf_eight_byte_length(self, host: Bench) -> None:
        receipt = deposit(host, secret=MULTIBYTE_SECRET)
        assert receipt.byte_len == len(MULTIBYTE_SECRET.encode("utf-8"))

    def test_the_record_holds_the_utf_eight_byte_length(self, host: Bench) -> None:
        receipt = deposit(host, secret=MULTIBYTE_SECRET)
        record = peek(host.store, key_of(receipt))
        assert record is not None
        assert record.byte_len == len(MULTIBYTE_SECRET.encode("utf-8"))

    @pytest.mark.parametrize(
        "action",
        [
            pytest.param(EscrowAuditAction.DEPOSITED, id="deposited"),
            pytest.param(EscrowAuditAction.REDEEMED, id="redeemed"),
        ],
    )
    def test_every_event_that_reports_a_length_reports_bytes(
        self, host: Bench, action: EscrowAuditAction
    ) -> None:
        receipt = deposit(host, secret=MULTIBYTE_SECRET)
        redeem(host, receipt)
        (event,) = host.escrow_sink.of(action)
        assert event.byte_len == len(MULTIBYTE_SECRET.encode("utf-8"))


class TestTheSecretComesBackByteIdenticalFromExactlyOneObject:
    """Criterion 2 — the bytes live in one object, and `.reveal()` is the one way out.

    Mutants that survived: `HeldSecret(secret.strip())` on the way in,
    `self._value.strip()` on the way out, `__slots__` deleted, and a
    memoising `HeldSecret` factory so two deposits of one value share an
    instance.

    Three distinct gaps with one cause: criterion 2 is written about the
    *wrapper's* behaviour, and never compares what came out with what went in.
    The suite's one sentinel has no surrounding whitespace, so a `strip()`
    anywhere is invisible; the walker steps over `HeldSecret` by type identity,
    so a `__dict__` on it is invisible; and "exactly one object" was asserted of
    the type, never counted across deposits.

    The `strip()` pair is the one that would reach production. A secret is bytes
    the holder must present verbatim — a PEM block ends in a newline, and a
    token pasted out of a shell may carry one. Silently handing back a different
    credential from the one deposited is a failure with no error attached to it.
    """

    def test_held_secret_keeps_its_value_in_a_slot_and_not_in_a_dict(self) -> None:
        """`__slots__` is load-bearing, not tidiness.

        Criterion 2 says `.reveal()` is the only path that returns the value,
        and criterion 1's walker steps over `HeldSecret` by type identity so it
        cannot see inside it. With a `__dict__`, `vars(redemption.secret)` is a
        second path out that both of those tests are blind to.
        """
        assert HeldSecret.__slots__ == ("_value",)
        held = HeldSecret(ESCROW_SENTINEL)
        assert not hasattr(held, "__dict__")

    def test_a_held_secret_takes_no_attribute_it_was_not_declared_with(self) -> None:
        held = HeldSecret(ESCROW_SENTINEL)
        with pytest.raises(AttributeError):
            held.extra = "anything"

    @pytest.mark.parametrize("secret", RAGGED_EDGED_SECRETS)
    def test_a_secret_is_served_exactly_as_it_was_deposited(self, secret: str) -> None:
        """Byte-identical, including the whitespace the host meant to deposit."""
        host = bench()
        receipt = deposit(host, secret=secret)
        assert receipt.byte_len == len(secret.encode("utf-8"))
        redemption = redeem(host, receipt)
        assert redemption.secret is not None
        assert redemption.secret.reveal() == secret

    @pytest.mark.parametrize("secret", RAGGED_EDGED_SECRETS)
    def test_the_record_holds_the_secret_unmodified_too(self, secret: str) -> None:
        """The way in, separately from the way out — the mutants were separate."""
        host = bench()
        receipt = deposit(host, secret=secret)
        record = peek(host.store, key_of(receipt))
        assert record is not None
        assert record.secret.reveal() == secret

    def test_two_deposits_of_one_value_do_not_share_one_held_secret(
        self, host: Bench
    ) -> None:
        """"Exactly one object" is a count across deposits, not a property of the type.

        A memoising wrapper would alias two live deposits onto one instance and
        keep every secret it ever saw in a module-level table — past expiry, past
        `sweep_escrow` and past `rotate_work_unit`.
        """
        first = deposit(host)
        second = deposit(host)
        assert first.deposit_id != second.deposit_id
        one = redeem(host, first)
        two = redeem(host, second)
        assert one.secret is not None
        assert two.secret is not None
        assert one.secret is not two.secret
        assert one.secret.reveal() == two.secret.reveal() == ESCROW_SENTINEL


class TestTheStoreIsReachedThroughTheProtocolExactlyOnce:
    """Criterion 4 / spec R5, R6 and criterion 9's non-claim 2.

    Mutants that survived: `@runtime_checkable` removed from `EscrowStore`, and a
    second `policy.store.take(...)` added before the real one.

    The second is the interesting one. `ESCROW_NON_SCOPE`'s non-claim 2 rests
    exactly-once on "`redeem_secret` calls `take` once and caches nothing", and
    criterion 9 tests that every reason is falsifiable — but not that this one is
    *true*. Two reads mean a window between them on any store that is not a
    process-local dict, which is the class of store the protocol exists to
    describe. The first suite counts `take` calls only to prove it is **zero**
    for an expired token; counting it on the paths that do read was the gap.
    """

    def test_the_store_protocol_is_runtime_checkable(self) -> None:
        assert isinstance(InMemoryEscrowStore(), EscrowStore)

    def test_an_object_missing_take_is_not_an_escrow_store(self) -> None:
        """The negative control: a protocol nothing fails is not a check."""
        assert not isinstance(_NoTake(), EscrowStore)

    @pytest.mark.parametrize(
        "case",
        [
            pytest.param("redeemed", id="redeemed"),
            pytest.param("out-of-scope", id="out-of-scope"),
            pytest.param("deposit-expired", id="deposit-expired"),
            pytest.param("no-such-deposit", id="no-such-deposit"),
        ],
    )
    def test_one_redemption_reads_the_store_exactly_once(self, case: str) -> None:
        counting = _CountingStore(InMemoryEscrowStore())
        host = bench(store=counting)
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        narrowed = {"scope": [OTHER_ACTION], "expect_scope": OTHER_ACTION}
        verified = authorised(host, **(narrowed if case == "out-of-scope" else {}))
        asked = str(uuid.uuid4()) if case == "no-such-deposit" else receipt.deposit_id
        moment = T0 + timedelta(minutes=2) if case == "deposit-expired" else T0
        if case == "deposit-expired":
            verified = authorised(host, lifetime=timedelta(minutes=5), now=moment)
        counting.takes = 0
        redeem_secret(verified, asked, policy=host.escrow, now=moment)
        assert counting.takes == 1

    def test_an_expired_token_reads_the_store_not_at_all(self) -> None:
        """Criterion 7's zero, restated here so the one above has its pair."""
        counting = _CountingStore(InMemoryEscrowStore())
        host = bench(store=counting)
        receipt = deposit(host)
        verified = authorised(host, lifetime=timedelta(minutes=1))
        counting.takes = 0
        redemption = redeem_secret(
            verified, receipt.deposit_id, policy=host.escrow, now=T0 + timedelta(minutes=2)
        )
        assert counting.takes == 0
        assert redemption.outcome is RedemptionOutcome.UNAUTHORISED


class TestNothingIsAuditedWhenNothingWasStored:
    """Criterion 5 / spec R4 — on any refusal, nothing stored and no event.

    Mutant that survived: the `DEPOSITED` event emitted *before*
    `policy.store.put`. Criterion 5's refusals are all value-side — an oversized
    secret, a bad identifier, an impossible lifetime — and every one of them
    returns before either line. The store's own refusal is the path where the
    order of those two lines is observable, and it is the path a host with a real
    store will actually hit: a full disk, a lost connection, a key collision.

    An audit trail that records a deposit which does not exist is worse than
    one that records nothing: criterion 7 hands the host "correlate your own
    DEPOSITED and REDEEMED events" as the only way to tell never-existed from
    already-redeemed, and this breaks exactly that.
    """

    def test_a_deposit_whose_store_refuses_the_put_emits_no_audit_event(self) -> None:
        refusing = _RefusingPut()
        host = bench(store=refusing)
        with pytest.raises(ValueError, match="refuses every put"):
            deposit(host)
        assert refusing.puts == 1
        assert host.escrow_sink.events == []

    def test_the_refusal_from_the_store_does_not_echo_the_secret(self) -> None:
        """The store sees the record, so its own message is in scope for criterion 1."""
        host = bench(store=_RefusingPut())
        with pytest.raises(ValueError) as raised:
            deposit(host)
        assert ESCROW_SENTINEL not in str(raised.value)

    def test_a_put_that_would_overwrite_is_refused_without_an_event(
        self, host: Bench
    ) -> None:
        """Put directly, because `deposit_secret` cannot be made to collide."""
        receipt = deposit(host)
        record = peek(host.store, key_of(receipt))
        assert record is not None
        host.escrow_sink.clear()
        with pytest.raises(ValueError):
            host.store.put(key_of(receipt), record)
        assert host.escrow_sink.events == []


class TestADepositIdIsNotGuessable:
    """Criterion 5 / spec R3 — `str(uuid.uuid4())`, generated here.

    Mutant that survived: a module-level counter, `f"deposit-{n}"`. It passes
    "two deposits of the same secret get different ids" — they do — and it passes
    the signature test, because the caller still cannot supply one. What it loses
    is the reason R3 gives for generating the id at all: "a caller-supplied id
    can be guessed or collided". A sequential id is guessable by anyone who has
    seen one, and `UNAUTHORISED` is deliberately distinguished from `NOT_FOUND`
    (spec R6), so a holder who can guess ids can enumerate which deposits exist
    for a work unit it holds a token for.
    """

    def test_a_deposit_id_is_a_version_four_uuid(self, host: Bench) -> None:
        for _ in range(8):
            parsed = uuid.UUID(deposit(host).deposit_id)
            assert parsed.version == 4

    def test_two_hundred_deposit_ids_are_all_distinct(self, host: Bench) -> None:
        """Collision, not just inequality of a pair."""
        ids = {deposit(host).deposit_id for _ in range(200)}
        assert len(ids) == 200

    def test_no_deposit_id_is_a_prefix_or_a_successor_of_another(self, host: Bench) -> None:
        """What "guessable" means, written as an assertion rather than a hope."""
        ids = [deposit(host).deposit_id for _ in range(16)]
        for one in ids:
            for other in ids:
                if one is not other:
                    assert not one.startswith(other)
        assert len({len(one) for one in ids}) == 1


class TestWhatCrossesToTheHolderIsNotEditableInPlace:
    """Criteria 1 and 7 — the handed-over shapes are frozen.

    Mutants that survived: `@dataclass` in place of `@dataclass(frozen=True)` on
    `EscrowRecord`, `Redemption`, `DepositReceipt` and `EscrowAuditEvent` —
    every one of the four, independently.

    `VerifiedCapability`'s docstring already makes the argument this pins:
    "what came off the wire is not editable in place by whatever the host hands
    it to next". A mutable `Redemption` lets anything downstream rewrite
    `outcome` to `REDEEMED`; a mutable `EscrowAuditEvent` lets a sink's consumer
    rewrite the trail criterion 7 tells the host to correlate; and a mutable
    `EscrowRecord` lets a host's own store rewrite `required_action` on a record
    under the hold, which is the scope check criterion 4 relies on.
    """

    @pytest.mark.parametrize(
        ("builder", "field"),
        [
            pytest.param(
                lambda host: redeem(host, deposit(host)), "outcome", id="redemption-outcome"
            ),
            pytest.param(lambda host: deposit(host), "expires_at", id="receipt-expires-at"),
            pytest.param(
                lambda host: peek(host.store, key_of(deposit(host))),
                "required_action",
                id="record-required-action",
            ),
            pytest.param(
                lambda host: (deposit(host), host.escrow_sink.events[0])[1],
                "reason",
                id="audit-event-reason",
            ),
        ],
    )
    def test_the_object_refuses_an_attribute_assignment(
        self, host: Bench, builder, field: str
    ) -> None:
        subject = builder(host)
        assert subject is not None
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(subject, field, "rewritten")

    @pytest.mark.parametrize(
        "shape",
        [
            pytest.param(EscrowRecord, id="record"),
            pytest.param(Redemption, id="redemption"),
            pytest.param(DepositReceipt, id="receipt"),
            pytest.param(EscrowAuditEvent, id="audit-event"),
            pytest.param(EscrowKey, id="key"),
        ],
    )
    def test_the_shape_is_declared_frozen(self, shape: type) -> None:
        """Stated of the class as well, so a shape with no instance here is covered."""
        assert dataclasses.is_dataclass(shape)
        assert shape.__dataclass_params__.frozen


class TestASweepAndARedemptionNeverBothServeOneRecord:
    """Criterion 3 — exactly one success, when the contender is a sweep.

    Mutant that survived: `InMemoryEscrowStore.sweep` with its `with
    self._guard:` removed. Criterion 4's probe proves `take` holds one exclusive
    hold for read → decide → delete → return, and criterion 3 contends `take`
    against `take`. Nothing contended `take` against `sweep`, and an unlocked
    sweep reads the record, loses the lock race, and still returns it as swept —
    so the deposit is both served to a holder and reported removed, which is the
    same deposit counted twice.

    D2 of the plan names this case explicitly ("this also keeps AC2's exactly
    one success and one not-found literally true when a sweep races a
    redemption") and nothing tested it.

    One-sided by construction: a store honouring the contract always conserves
    the record exactly once, so this test cannot fail falsely. A broken store
    loses the race only sometimes, which is what the repeats are for.
    """

    def _contend(self, host: Bench) -> tuple[int, int]:
        """One round: redeem and sweep released together. Returns (served, swept)."""
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        verified = authorised(host)
        barrier = threading.Barrier(2)
        guard = threading.Lock()
        served: list[int] = []
        swept: list[int] = []
        failures: list[BaseException] = []

        def redeeming() -> None:
            try:
                barrier.wait(timeout=60)
                redemption = redeem_secret(
                    verified, receipt.deposit_id, policy=host.escrow, now=T0
                )
                with guard:
                    served.append(1 if redemption.secret is not None else 0)
            except BaseException as raised:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(raised)

        def sweeping() -> None:
            try:
                barrier.wait(timeout=60)
                with guard:
                    swept.append(sweep_escrow(host.escrow, now=FAR_FUTURE))
            except BaseException as raised:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(raised)

        threads = [threading.Thread(target=redeeming), threading.Thread(target=sweeping)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)
        assert not any(thread.is_alive() for thread in threads)
        assert not failures, failures
        return sum(served), sum(swept)

    def test_a_sweep_launched_inside_the_hold_is_found_still_blocked(self) -> None:
        """The deterministic half, in criterion 4's own shape.

        Fifty barrier rounds cannot reliably lose a two-bytecode race, so the
        proof is the one criterion 4 already uses for `take` against `take`: the
        contender is launched from *inside* `decide`, where a store honouring
        the contract cannot let it through. An unlocked `sweep` completes in
        microseconds and reports the record removed while the outer `take` is
        still about to return it — the same record, counted twice.
        """
        store = InMemoryEscrowStore()
        host = bench(store=store)
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        key = key_of(receipt)
        started = threading.Event()
        answer: dict[str, object] = {}
        probes: list[threading.Thread] = []

        def probe() -> None:
            started.set()
            answer["swept"] = store.sweep(FAR_FUTURE)

        def decide(record: EscrowRecord) -> TakeDecision:
            thread = threading.Thread(target=probe)
            probes.append(thread)
            thread.start()
            assert started.wait(timeout=PROBE_JOIN_SECONDS), "the probe thread never ran"
            thread.join(timeout=PROBE_BLOCKED_SECONDS)
            assert thread.is_alive(), (
                "a sweep completed while a take still held the record: the same "
                "deposit is both served to a holder and reported swept"
            )
            return TakeDecision.TAKE

        try:
            taken = store.take(key, decide)
            assert taken is not None
            assert taken.secret.reveal() == ESCROW_SENTINEL
        finally:
            for thread in probes:
                thread.join(timeout=PROBE_JOIN_SECONDS)

        assert probes and not probes[0].is_alive()
        assert answer["swept"] == (), (
            "the sweep was handed the record after the take returned it: the "
            "delete had not happened when the record was served"
        )

    def test_fifty_rounds_each_account_for_the_record_exactly_once(self) -> None:
        """And the public entry point, contended the ordinary way.

        Weaker than the probe above — the window is narrow — and here because it
        exercises `sweep_escrow` rather than the store's `sweep`, which is what a
        host actually calls. One-sided: a store honouring the contract conserves
        the record exactly once, so this cannot fail falsely.
        """
        for round_number in range(CONTENDED_ROUNDS):
            host = bench()
            served, swept = self._contend(host)
            assert served + swept == 1, (round_number, served, swept)

    def test_the_two_outcomes_are_both_reachable_so_the_test_is_not_one_sided(self) -> None:
        """Ordered explicitly, so "exactly one" is proven of each order in turn."""
        for first in ("redeem", "sweep"):
            host = bench()
            receipt = deposit(host, lifetime=timedelta(minutes=1))
            verified = authorised(host)
            if first == "redeem":
                redemption = redeem_secret(
                    verified, receipt.deposit_id, policy=host.escrow, now=T0
                )
                assert redemption.secret is not None
                assert sweep_escrow(host.escrow, now=FAR_FUTURE) == 0
            else:
                assert sweep_escrow(host.escrow, now=FAR_FUTURE) == 1
                redemption = redeem_secret(
                    verified, receipt.deposit_id, policy=host.escrow, now=T0
                )
                assert redemption.secret is None
                assert redemption.outcome is RedemptionOutcome.NOT_FOUND

    def test_a_swept_record_is_reported_as_not_found_with_no_such_deposit(
        self, host: Bench
    ) -> None:
        """The reason a swept deposit gets, which D2 collapses with never-existed."""
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        sweep_escrow(host.escrow, now=FAR_FUTURE)
        host.escrow_sink.clear()
        redemption = redeem(host, receipt)
        assert redemption.outcome is RedemptionOutcome.NOT_FOUND
        (event,) = host.escrow_sink.of(EscrowAuditAction.REFUSED)
        assert event.reason is EscrowRefusalReason.NO_SUCH_DEPOSIT


class TestTwoDepositsUnderOneKeyLeaveOneSecret:
    """Criterion 5 / spec R3 — `put` refuses to overwrite, under contention too.

    Mutant that survived: `InMemoryEscrowStore.put` with its `with self._guard:`
    removed. The check and the write are two statements, so two unlocked threads
    can both pass the check and the second silently replaces the first — "a
    deposit lost with nothing to say so", which is the exact harm R3 cites.

    One-sided, like the sweep race above: a locked `put` always refuses the
    second, so this never fails falsely. It is a weaker catcher than the sweep
    test because the window is two bytecodes wide, which the repeats are for;
    it is here because the invariant is worth stating even where the race is
    hard to lose.
    """

    def test_a_put_launched_inside_the_hold_is_found_still_blocked(self) -> None:
        """Criterion 4's shape again, pointed at `put`.

        A `put` of the key a `take` is currently holding must not get through.
        An unlocked `put` either refuses (the record it is about to overwrite is
        still visible) or replaces the record the `take` is about to delete and
        return — and in the second case the deposit the host just made is gone
        with nothing to say so, which is the harm R3 cites. Either way it
        completes, and the assertion is that it cannot.
        """
        store = InMemoryEscrowStore()
        host = bench(store=store)
        receipt = deposit(host)
        key = key_of(receipt)
        original = peek(store, key)
        assert original is not None
        replacement = dataclasses.replace(original, secret=HeldSecret("a-different-secret"))
        started = threading.Event()
        raised: list[BaseException] = []
        probes: list[threading.Thread] = []

        def probe() -> None:
            started.set()
            try:
                store.put(key, replacement)
            except BaseException as error:  # noqa: BLE001 - reported, not swallowed
                raised.append(error)

        def decide(record: EscrowRecord) -> TakeDecision:
            thread = threading.Thread(target=probe)
            probes.append(thread)
            thread.start()
            assert started.wait(timeout=PROBE_JOIN_SECONDS), "the probe thread never ran"
            thread.join(timeout=PROBE_BLOCKED_SECONDS)
            assert thread.is_alive(), (
                "a put completed while a take held the same key: the record being "
                "returned can be replaced underneath it, losing a deposit silently"
            )
            return TakeDecision.TAKE

        try:
            taken = store.take(key, decide)
            assert taken is not None
            assert taken.secret.reveal() == ESCROW_SENTINEL
        finally:
            for thread in probes:
                thread.join(timeout=PROBE_JOIN_SECONDS)

        assert not raised, raised
        stored = peek(store, key)
        assert stored is not None
        assert stored.secret.reveal() == "a-different-secret"

    @staticmethod
    def _one_contended_round(key: EscrowKey, records: tuple[EscrowRecord, EscrowRecord]) -> None:
        """One round, in its own frame so no closure binds a loop variable."""
        store = InMemoryEscrowStore()
        barrier = threading.Barrier(2)
        guard = threading.Lock()
        accepted: list[EscrowRecord] = []
        refused: list[ValueError] = []
        failures: list[BaseException] = []

        def putting(record: EscrowRecord) -> None:
            try:
                barrier.wait(timeout=60)
                store.put(key, record)
                with guard:
                    accepted.append(record)
            except ValueError as error:
                with guard:
                    refused.append(error)
            except BaseException as error:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(error)

        threads = [threading.Thread(target=putting, args=(record,)) for record in records]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)
        assert not any(thread.is_alive() for thread in threads)
        assert not failures, failures
        assert len(accepted) == 1, (len(accepted), len(refused))
        assert len(refused) == 1
        stored = peek(store, key)
        assert stored is not None
        assert stored.secret.reveal() == accepted[0].secret.reveal()

    def test_contended_puts_of_one_key_accept_exactly_one(self, host: Bench) -> None:
        """The ordinary contention, for the invariant rather than for the lock.

        Weaker than the probe above and kept for the same reason the barrier
        round in the previous class is: it is the shape a host's own two threads
        will actually take. One-sided — a locked `put` always refuses the second.
        """
        receipt = deposit(host)
        key = key_of(receipt)
        original = peek(host.store, key)
        assert original is not None
        replacement = dataclasses.replace(original, secret=HeldSecret("a-different-secret"))
        for _ in range(CONTENDED_ROUNDS):
            self._one_contended_round(key, (original, replacement))


class TestTheCapabilitySurfaceIsUnchangedByTheEscrow:
    """Criterion 11 — the escrow amends two reasons and no behaviour.

    Not a surviving mutant: a check that the composition this ticket builds has
    not quietly changed what the capability layer does. The escrow reads a
    `VerifiedCapability` and a keyring and writes to neither, so a redemption
    must emit no capability audit event at all — and a reader of criterion 7's
    "exactly one audit event per call" could reasonably implement one that
    emitted a capability event too.
    """

    def test_a_redemption_emits_no_capability_audit_event(self, host: Bench) -> None:
        receipt = deposit(host)
        verified = authorised(host)
        before = len(host.capability_sink.events)
        redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        assert len(host.capability_sink.events) == before

    def test_a_deposit_emits_no_capability_audit_event(self, host: Bench) -> None:
        deposit(host)
        assert host.capability_sink.events == []

    def test_a_deposit_does_not_rotate_or_otherwise_touch_the_keyring(
        self, host: Bench
    ) -> None:
        """`epoch_for` is a read; the escrow has no business bumping it."""
        before = host.keyring.epoch_for(WORK_UNIT)
        deposit(host)
        deposit(host)
        assert host.keyring.epoch_for(WORK_UNIT) == before

    def test_an_escrow_audit_event_is_not_a_capability_audit_event(self) -> None:
        """Two sinks, two shapes. A host wiring one into the other gets a type error."""
        assert EscrowAuditEvent is not CapabilityAuditEvent
        escrow_fields = {field.name for field in dataclasses.fields(EscrowAuditEvent)}
        capability_fields = {field.name for field in dataclasses.fields(CapabilityAuditEvent)}
        assert escrow_fields != capability_fields


class TestTheDecisionVocabularyIsClosed:
    """Criterion 7 / spec R5, R7 — four enums, fixed member sets.

    Criterion 7 pins `RedemptionOutcome` to exactly three members, and the first
    suite catches an added member on `EscrowRefusalReason` and
    `EscrowAuditAction` only because all three are checked inside that one test.
    Stated per enum here so a failure names which vocabulary opened, and extended
    to `TakeDecision`, which the spec fixes at three and nothing checks.
    """

    @pytest.mark.parametrize(
        ("vocabulary", "members"),
        [
            pytest.param(
                RedemptionOutcome, ("redeemed", "not_found", "unauthorised"), id="outcome"
            ),
            pytest.param(
                EscrowRefusalReason,
                ("no_such_deposit", "deposit_expired", "out_of_scope", "token_expired"),
                id="refusal-reason",
            ),
            pytest.param(
                EscrowAuditAction, ("deposited", "redeemed", "refused", "swept"), id="action"
            ),
            pytest.param(TakeDecision, ("take", "leave", "discard"), id="take-decision"),
        ],
    )
    def test_the_member_set_is_exactly_what_the_spec_fixes(
        self, vocabulary: type, members: tuple[str, ...]
    ) -> None:
        assert tuple(member.value for member in vocabulary) == members

    @pytest.mark.parametrize(
        "vocabulary",
        [
            pytest.param(RedemptionOutcome, id="outcome"),
            pytest.param(EscrowRefusalReason, id="refusal-reason"),
            pytest.param(EscrowAuditAction, id="action"),
            pytest.param(TakeDecision, id="take-decision"),
        ],
    )
    def test_each_member_compares_equal_to_its_own_string(self, vocabulary: type) -> None:
        """`(str, Enum)` and not `StrEnum`, which is 3.11+ — `capabilities.py:186`."""
        for member in vocabulary:
            assert member == member.value
            assert isinstance(member, str)


class TestTheAbsenceAssertionsHoldForSecretsOtherThanTheSentinel:
    """Criterion 1 — the absence was proven of one value; here it is two more.

    Criterion 1 deposits a single high-entropy sentinel. That is the right
    choice for a substring hunt, and it leaves the property untested for a
    secret shaped differently: one with whitespace that a `strip()` would alter
    (so the *stripped* form must be absent too, or a leak through a normalising
    path reads as clean) and one whose bytes are multibyte.
    """

    @pytest.mark.parametrize("secret", RAGGED_EDGED_SECRETS)
    def test_a_ragged_secret_is_absent_from_the_receipt_and_the_redemption(
        self, secret: str
    ) -> None:
        host = bench()
        receipt = deposit(host, secret=secret)
        redemption = redeem(host, receipt)
        stripped = secret.strip()
        for subject in (receipt, redemption, *host.escrow_sink.events):
            rendered = repr(subject) + str(subject)
            assert secret not in rendered
            assert stripped not in rendered

    def test_a_multibyte_secret_is_absent_from_every_rendering(self, host: Bench) -> None:
        receipt = deposit(host, secret=MULTIBYTE_SECRET)
        redemption = redeem(host, receipt)
        for subject in (receipt, redemption, *host.escrow_sink.events):
            assert MULTIBYTE_SECRET not in repr(subject) + str(subject)

    def test_the_control_proves_the_renderings_are_not_empty(self, host: Bench) -> None:
        """Without this the two tests above pass against a `repr` returning `""`."""
        receipt = deposit(host, secret=MULTIBYTE_SECRET)
        assert receipt.deposit_id in repr(receipt)
        assert str(receipt.byte_len) in repr(receipt)


class TestTheHeldSecretIsTheOnlyThingHoldingTheValue:
    """Criterion 2 — counted across the handed-over set, not asserted of the type.

    A restatement with teeth: after a redemption exactly one object in the set
    criterion 1 enumerates is a `HeldSecret`, and the store has given the secret
    up rather than kept a copy. Criterion 2 proves the wrapper redacts; this
    counts the wrappers.
    """

    def test_exactly_one_object_reveals_the_secret_after_a_redemption(
        self, host: Bench
    ) -> None:
        receipt = deposit(host)
        redemption = redeem(host, receipt)
        holders = [
            subject
            for subject in (receipt, redemption, redemption.secret, *host.escrow_sink.events)
            if type(subject) is HeldSecret
        ]
        assert len(holders) == 1
        assert holders[0] is redemption.secret
        assert holders[0].reveal() == ESCROW_SENTINEL

    def test_the_store_is_empty_of_the_secret_once_it_has_been_served(
        self, host: Bench
    ) -> None:
        """The side channel gives the secret up; it does not keep a copy."""
        receipt = deposit(host)
        redeem(host, receipt)
        assert peek(host.store, key_of(receipt)) is None
        assert_store_is_empty(host.store)

    def test_a_second_deposit_after_a_sweep_does_not_see_the_first_secret(
        self, host: Bench
    ) -> None:
        """A swept record is gone from the store, not merely unreachable by key."""
        first = deposit(host, lifetime=timedelta(minutes=1))
        assert sweep_escrow(host.escrow, now=FAR_FUTURE) == 1
        assert peek(host.store, key_of(first)) is None
        second = deposit(host, secret="a-second-and-different-secret")
        redemption = redeem(host, second)
        assert redemption.secret is not None
        assert redemption.secret.reveal() == "a-second-and-different-secret"


class TestTheExpiryBoundaryIsTheSameOnEveryPath:
    """Criteria 7 and 8 — `expires_at <= now`, on all three paths that compare it.

    The first suite pins each boundary once, in the criterion that owns it.
    Stated together here because the three comparisons live in three functions
    and an implementer fixing one has no reason to look at the others: the
    token's expiry in `redeem_secret`, the record's inside `decide`, and the
    sweep's inside the store.
    """

    def test_a_deposit_is_refused_exactly_at_its_expiry(self, host: Bench) -> None:
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        verified = authorised(host, lifetime=timedelta(minutes=5))
        redemption = redeem_secret(
            verified, receipt.deposit_id, policy=host.escrow, now=receipt.expires_at
        )
        assert redemption.outcome is RedemptionOutcome.NOT_FOUND

    def test_a_deposit_is_served_one_second_before_its_expiry(self, host: Bench) -> None:
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        verified = authorised(host, lifetime=timedelta(minutes=5))
        redemption = redeem_secret(
            verified,
            receipt.deposit_id,
            policy=host.escrow,
            now=receipt.expires_at - timedelta(seconds=1),
        )
        assert redemption.outcome is RedemptionOutcome.REDEEMED

    def test_a_token_is_refused_exactly_at_its_expiry(self, host: Bench) -> None:
        receipt = deposit(host)
        verified = authorised(host, lifetime=timedelta(minutes=1))
        redemption = redeem_secret(
            verified, receipt.deposit_id, policy=host.escrow, now=verified.expires_at
        )
        assert redemption.outcome is RedemptionOutcome.UNAUTHORISED

    def test_a_sweep_removes_a_record_exactly_at_its_expiry(self, host: Bench) -> None:
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        assert sweep_escrow(host.escrow, now=receipt.expires_at) == 1

    def test_a_sweep_leaves_a_record_one_second_before_its_expiry(self, host: Bench) -> None:
        receipt = deposit(host, lifetime=timedelta(minutes=1))
        assert sweep_escrow(host.escrow, now=receipt.expires_at - timedelta(seconds=1)) == 0
        assert peek(host.store, key_of(receipt)) is not None

    def test_a_naive_instant_is_read_as_the_utc_it_already_is(self, host: Bench) -> None:
        """`as_utc` is the repo's convention; a naive `now` must not crash or drift."""
        receipt = deposit(host, now=datetime(2026, 1, 1, 12, 0, 0))
        assert receipt.deposited_at == T0
        assert receipt.deposited_at.tzinfo is timezone.utc


class TestAnActionNameIsMatchedWholeAndNotByPrefix:
    """Criterion 7 — the scope check is membership, with no prefix and no wildcard.

    `_validate_scope`'s docstring says there is no wildcard and no prefix
    matching, and `"*"` is the literal action `"*"`. The escrow's scope check is
    a separate `in` against `verified.scope`, and nothing tested that the
    property carries over to it — a `startswith` there would hand a token scoped
    to `registry:` every deposit under it, which is the unbounded scope
    `_validate_scope` exists to make inexpressible.
    """

    @pytest.mark.parametrize(
        ("scoped_to", "required"),
        [
            pytest.param("registry:push", "registry:push:force", id="required-extends-scope"),
            pytest.param("registry:push:force", "registry:push", id="scope-extends-required"),
            pytest.param("*", "registry:push", id="star-is-not-a-wildcard"),
            pytest.param("registry:push", "REGISTRY:PUSH", id="case-is-significant"),
            pytest.param("registry:push", "registry:push ", id="trailing-space-differs"),
        ],
    )
    def test_a_near_miss_is_out_of_scope(self, scoped_to: str, required: str) -> None:
        host = bench()
        receipt = deposit(host, required_action=required)
        verified = authorised(host, scope=[scoped_to], expect_scope=scoped_to)
        redemption = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        assert redemption.outcome is RedemptionOutcome.UNAUTHORISED
        assert redemption.secret is None
        (event,) = host.escrow_sink.of(EscrowAuditAction.REFUSED)
        assert event.reason is EscrowRefusalReason.OUT_OF_SCOPE
        assert peek(host.store, key_of(receipt)) is not None

    def test_the_exact_action_redeems_so_the_near_misses_are_not_vacuous(self) -> None:
        host = bench()
        receipt = deposit(host, required_action=ACTION)
        redemption = redeem(host, receipt)
        assert redemption.outcome is RedemptionOutcome.REDEEMED
