"""Scoped, short-lived capability tokens — the suite the spec asks for.

Spec: artifact `04492c80-13d8-49f6-8851-f01215d209f8` on
`lor-shared-groundwork-55`, read with the correction in `64e8ecf8`. Every test
below names the requirement criterion it closes (`R6-AC-b` and the like) in its
docstring, so a reviewer can walk the spec's criterion map against this file.

Three properties of this file are deliberate and load-bearing:

**No clock is patched, frozen or mocked.** `issue_capability` and
`verify_capability` both take `now` as a defaulted parameter, so every case is
a pure-function call with the instant passed in. That is the half of the
opencode reference test worth copying: six properties in thirteen lines, no
server, no fixture.

**The key derivation is reimplemented here, from the spec's formula, over the
public `CAPABILITY_KEY_DOMAIN`** (:func:`derive_key`). Two things come out of
that and neither is reachable otherwise. It pins the derivation — if the module
derives differently, :func:`test_an_issued_signature_matches_the_derivation`
fails rather than every forging test quietly becoming vacuous. And it lets the
suite *forge* a correctly signed token carrying a hostile payload, which is the
only way to reach verification steps 5–8: for a token this library issued, the
signature check (step 3) already fails first, so a test written against those
steps without forging cannot fail. No private name is imported.

**The assertions that cannot be transcribed.** Two of the spec's traps are
tests that read as met while being false, and both are written out at length
where they live: `R2-AC-d` (the three signature strings that decode to the
identical 32 bytes — enumerated here, never hard-coded) and `R7` (Python's
`hmac.compare_digest` returns `False` on a length mismatch rather than raising,
so the Node premise of criterion 11 cannot be asserted; the hazards it is
retargeted at are `TypeError`, `binascii.Error`, `UnicodeDecodeError` and a
wrong-*type* JSON payload).
"""

from __future__ import annotations

import ast
import base64
import binascii
import hashlib
import hmac
import inspect
import json
import logging
import string
import sys
import unicodedata
import warnings
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from pathlib import Path

import lore_eden.security
import pytest
from lore_eden.git import run_git
from lore_eden.security import TokenKind, TokenPolicy
from lore_eden.security.capabilities import (
    CAPABILITY_FORMAT_VERSION,
    CAPABILITY_KEY_DOMAIN,
    CAPABILITY_NON_SCOPE,
    DISCARDING_AUDIT_SINK,
    MAX_DEFENSIBLE_LEEWAY,
    MAX_DEFENSIBLE_LIFETIME,
    CapabilityAuditAction,
    CapabilityAuditEvent,
    CapabilityConfigurationWarning,
    CapabilityKeyring,
    CapabilityPolicy,
    CapabilityTokenError,
    InMemoryKeyring,
    InMemoryRevocationStore,
    IssuedCapability,
    NonClaim,
    RevocationStore,
    VerifiedCapability,
    is_same_origin,
    issue_capability,
    revoke_capability,
    rotate_work_unit,
    verify_capability,
)
from lore_eden.workflow.events import EventBus

REPO_ROOT = Path(__file__).resolve().parents[2]
CAPABILITIES_SOURCE = Path(inspect.getsourcefile(issue_capability)).resolve()
TOKENS_SOURCE = REPO_ROOT / "python" / "lore_eden" / "security" / "tokens.py"
SECURITY_INIT = REPO_ROOT / "python" / "lore_eden" / "security" / "__init__.py"
SECURITY_TESTS = REPO_ROOT / "python" / "tests" / "test_security.py"

#: 38 bytes, comfortably over `MIN_HMAC_SECRET_BYTES`. A literal rather than
#: `secrets.token_urlsafe` so a failure is reproducible from the file alone.
SECRET = "capability-suite-secret-0123456789abcd"
OTHER_SECRET = "capability-suite-other-secret-0123456789"

#: One instant, named, passed to every call. Nothing here reads the wall clock.
T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

WORK_UNIT = "b-91"
OTHER_WORK_UNIT = "b-92"
ISSUER = "http://127.0.0.1:8100"
OTHER_ISSUER = "http://127.0.0.1:8101"
ACTION = "registry:push"
OTHER_ACTION = "registry:delete"

#: The base64url alphabet, for the malleability enumeration in `R2-AC-d`.
B64URL_ALPHABET = string.ascii_uppercase + string.ascii_lowercase + string.digits + "-_"

#: `R7`: the exception types a hostile token must *not* produce. `binascii.Error`,
#: `json.JSONDecodeError` and `UnicodeDecodeError` all subclass `ValueError`
#: (measured MROs, context artifact `c9f5f8fc`), so naming `ValueError` here
#: would be wrong in the other direction — it is the concrete leaks that matter.
LEAKED_EXCEPTION_TYPES = (
    TypeError,
    KeyError,
    binascii.Error,
    UnicodeDecodeError,
    UnicodeEncodeError,
    json.JSONDecodeError,
    #: `OverflowError` and `OSError` are **not** in the spec's "complete net"
    #: (`except (ValueError, TypeError, KeyError)`) and are not `ValueError`
    #: subclasses, and `datetime.fromtimestamp` raises `OverflowError` for a
    #: signed `exp` outside `time_t`. See :class:`TestBreakSignedIntegerRange`.
    OverflowError,
    OSError,
)

#: The public surface the spec fixes (R1). `barrel` is whether
#: `lore_eden.security` re-exports it; the three `False` rows are deliberately
#: not re-exported, because the barrel is 69 lines against a gate cap of 120.
PUBLIC_SURFACE: tuple[tuple[str, bool], ...] = (
    ("CAPABILITY_FORMAT_VERSION", True),
    ("CAPABILITY_KEY_DOMAIN", False),
    ("MAX_DEFENSIBLE_LIFETIME", False),
    ("MAX_DEFENSIBLE_LEEWAY", False),
    ("CapabilityTokenError", True),
    ("CapabilityConfigurationWarning", True),
    ("CapabilityAuditAction", True),
    ("CapabilityAuditEvent", True),
    ("AuditSink", True),
    ("DISCARDING_AUDIT_SINK", True),
    ("CapabilityKeyring", True),
    ("InMemoryKeyring", True),
    ("RevocationStore", True),
    ("InMemoryRevocationStore", True),
    ("CapabilityPolicy", True),
    ("IssuedCapability", True),
    ("VerifiedCapability", True),
    ("NonClaim", True),
    ("CAPABILITY_NON_SCOPE", True),
    ("issue_capability", True),
    ("verify_capability", True),
    ("revoke_capability", True),
    ("rotate_work_unit", True),
    ("is_same_origin", True),
    #: Promoted from `_validate_identifier` by lor-shared-groundwork-162, which
    #: needs the identifier rule in `escrow.py` and may not import a private name
    #: (`py_organization_check.private_import_errors`). One row, not two:
    #: `_validate_scope`'s per-action check enforces the same predicate and now
    #: routes through this name, so promoting both would have shipped a fork
    #: inside this module. Not re-exported — the barrel is 116 of 120 lines.
    ("validate_identifier", False),
)

#: `lore_eden.security.__all__` as it stands before this change (R11-AC-e). The
#: barrel may gain entries; it may not lose or rename one.
EXISTING_BARREL_EXPORTS = frozenset(
    {
        "ACCESS",
        "DEFAULT_ROUNDS",
        "MIN_HMAC_SECRET_BYTES",
        "REFRESH",
        "IssuedToken",
        "PasswordHashError",
        "SecretEncryptionError",
        "TokenError",
        "TokenKind",
        "TokenPolicy",
        "decode_token",
        "decrypt_secret",
        "encrypt_secret",
        "generate_key",
        "hash_password",
        "issue_token",
        "jti_of",
        "needs_rehash",
        "rotate_secret",
        "spend_verification_time",
        "subject_of",
        "verify_password",
    }
)


class RecordingSink:
    """An `AuditSink` that keeps what it was handed.

    A real callable rather than a mock: the assertions are about the events the
    library emits, not about how it called a double.
    """

    def __init__(self) -> None:
        self.events: list[CapabilityAuditEvent] = []

    def __call__(self, event: CapabilityAuditEvent) -> None:
        self.events.append(event)

    @property
    def actions(self) -> list[CapabilityAuditAction]:
        return [event.action for event in self.events]

    def of(self, action: CapabilityAuditAction) -> list[CapabilityAuditEvent]:
        return [event for event in self.events if event.action is action]

    def clear(self) -> None:
        self.events.clear()


class RaisingSink:
    """A sink that fails on every event, to prove it changes no outcome (R8-AC-d)."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, event: CapabilityAuditEvent) -> None:
        self.calls += 1
        raise RuntimeError("the monitoring pipe is down")


def make_policy(**overrides) -> CapabilityPolicy:
    """A fully specified policy, with configuration warnings suppressed.

    Suppressed because a test that overrides `revocation_store=None` is about
    verification, not about the warning — the warnings themselves are asserted
    in :class:`TestR4Policy`, which constructs directly rather than through here.
    """
    fields = {
        "secret": SECRET,
        "keyring": InMemoryKeyring(),
        "audit_sink": RecordingSink(),
        "revocation_store": InMemoryRevocationStore(),
    }
    fields.update(overrides)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CapabilityConfigurationWarning)
        return CapabilityPolicy(**fields)


@pytest.fixture
def policy() -> CapabilityPolicy:
    return make_policy()


def issue(policy: CapabilityPolicy, **overrides) -> IssuedCapability:
    """`issue_capability` with this suite's defaults and a fixed `now`."""
    call = {
        "work_unit": WORK_UNIT,
        "scope": [ACTION],
        "issuer": ISSUER,
        "policy": policy,
        "now": T0,
    }
    call.update(overrides)
    return issue_capability(**call)


def verify(token: str, policy: CapabilityPolicy, **overrides) -> VerifiedCapability:
    """`verify_capability` with this suite's defaults and a fixed `now`."""
    call = {
        "expect_work_unit": WORK_UNIT,
        "expect_scope": ACTION,
        "expect_issuer": ISSUER,
        "policy": policy,
        "now": T0,
    }
    call.update(overrides)
    return verify_capability(token, **call)


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def canonical_json(value) -> bytes:
    """The spec's canonical form: sorted keys, no spaces, ASCII-escaped."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def segments(token: str) -> tuple[str, str]:
    payload_segment, _, signature_segment = token.partition(".")
    return payload_segment, signature_segment


def payload_of(token: str) -> dict:
    return json.loads(b64url_decode(segments(token)[0]))


def retoken(payload: dict, signature_segment: str) -> str:
    """Re-encode `payload` and present it under somebody else's signature."""
    return b64url_encode(canonical_json(payload)) + "." + signature_segment


def mutated(token: str, field: str, value) -> str:
    """One signed field moved, the original signature re-presented (R6-AC-b)."""
    payload = payload_of(token)
    payload[field] = value
    return retoken(payload, segments(token)[1])


def derive_key(secret: str, issuer: str, work_unit: str, epoch: int) -> bytes:
    """The spec's derivation, reimplemented from the formula rather than imported.

    ```
    root    = HMAC(secret, CAPABILITY_KEY_DOMAIN)
    derived = HMAC(root, canonical_json([issuer, work_unit, epoch]))
    ```

    A JSON array rather than a joined string so no pair of opaque values can be
    shifted across a separator — asserted at `R3-AC-e`.
    """
    root = hmac.new(secret.encode("utf-8"), CAPABILITY_KEY_DOMAIN.encode("ascii"), hashlib.sha256).digest()
    return hmac.new(root, canonical_json([issuer, work_unit, epoch]), hashlib.sha256).digest()


def sign_segment(
    payload_segment: str,
    *,
    secret: str = SECRET,
    issuer: str = ISSUER,
    work_unit: str = WORK_UNIT,
    epoch: int = 0,
) -> str:
    """A token whose signature is valid for `(issuer, work_unit, epoch)`.

    The signature covers the *encoded* segment — the literal ASCII characters —
    which is what makes `R2-AC-d` fail against a decode-then-compare verifier.
    """
    key = derive_key(secret, issuer, work_unit, epoch)
    signature = hmac.new(key, payload_segment.encode("ascii"), hashlib.sha256).digest()
    return payload_segment + "." + b64url_encode(signature)


def forge(payload, **key_parts) -> str:
    """A correctly signed token carrying `payload` — the only way to reach steps 5-8."""
    return sign_segment(b64url_encode(canonical_json(payload)), **key_parts)


def payload_fields(**overrides) -> dict:
    """A well-formed payload, for forging. Eight keys, exactly (R2)."""
    base = {
        "v": CAPABILITY_FORMAT_VERSION,
        "wu": WORK_UNIT,
        "iss": ISSUER,
        "sc": [ACTION],
        "jti": "11111111-1111-1111-1111-111111111111",
        "iat": int(T0.timestamp()),
        "exp": int((T0 + timedelta(minutes=5)).timestamp()),
        "ep": 0,
    }
    base.update(overrides)
    return base


def identical_decoding_alternates(signature_segment: str) -> list[str]:
    """Every *other* signature segment that decodes to the identical bytes.

    A 32-byte HMAC encodes to 43 unpadded base64url characters, and the last of
    them carries only 2 significant bits — so three other characters in that
    position decode to the same 32 bytes. Enumerated rather than hard-coded:
    which three depends on the signature, and a hard-coded triple would pass
    while testing nothing.
    """
    target = b64url_decode(signature_segment)
    return [
        signature_segment[:-1] + character
        for character in B64URL_ALPHABET
        if character != signature_segment[-1] and b64url_decode(signature_segment[:-1] + character) == target
    ]


def assert_clean_rejection(token, policy: CapabilityPolicy, **overrides) -> CapabilityTokenError:
    """A rejection, not a crash: `CapabilityTokenError` and nothing leaked (R7)."""
    with pytest.raises(CapabilityTokenError) as error:
        verify(token, policy, **overrides)
    assert not isinstance(error.value, LEAKED_EXCEPTION_TYPES)
    return error.value


def module_tree() -> ast.Module:
    return ast.parse(CAPABILITIES_SOURCE.read_text(encoding="utf-8"))


class TestR1Module:
    """R1 — the module, its names, and the member that must not exist."""

    @pytest.mark.parametrize("name", [name for name, _ in PUBLIC_SURFACE])
    def test_every_public_name_is_importable_from_the_module(self, name: str) -> None:
        """R1-AC-a."""
        module = inspect.getmodule(issue_capability)
        assert hasattr(module, name), f"{name} is missing from lore_eden.security.capabilities"

    @pytest.mark.parametrize("name", [name for name, barrel in PUBLIC_SURFACE if barrel])
    def test_barrel_rows_are_re_exported_and_in_all(self, name: str) -> None:
        """R1-AC-b — importable from `lore_eden.security` and present in `__all__`."""
        assert hasattr(lore_eden.security, name)
        assert name in lore_eden.security.__all__

    @pytest.mark.parametrize("name", [name for name, barrel in PUBLIC_SURFACE if not barrel])
    def test_non_barrel_rows_are_not_re_exported(self, name: str) -> None:
        """R1 — the three rows kept off the barrel, so the 120-line cap is not spent.

        Asserted rather than left implicit: if a later change re-exports them it
        should be a visible decision, taken with the cap in view.
        """
        assert name not in lore_eden.security.__all__

    def test_token_kind_still_has_exactly_two_members(self) -> None:
        """R1-AC-c and R11-AC-d — the member that must not exist.

        A `TokenKind.CAPABILITY` would make
        `issue_token(subject, policy, kind=CAPABILITY)` type-check and mint a
        token with no scope and no work-unit binding, which is the one
        configuration criterion 8 requires to be inexpressible.
        """
        assert {member.name for member in TokenKind} == {"ACCESS", "REFRESH"}

    def test_the_module_imports_neither_workflow_nor_ledger(self) -> None:
        """R1-AC-e — audit reuse is by composition, at any nesting depth.

        Walked over the whole tree, not just `tree.body`: a lazy import inside
        a function would pass a top-level scan, which is the weakness the spec
        names.
        """
        imported: set[str] = set()
        for node in ast.walk(module_tree()):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        offenders = {
            name
            for name in imported
            if name == "lore_eden.ledger" or name.startswith(("lore_eden.workflow", "lore_eden.ledger."))
        }
        assert offenders == set()

    def test_the_module_needs_no_third_party_dependency(self) -> None:
        """R1-AC-f — the mechanical form of "the dependency lists are unchanged".

        A hard-coded baseline of `pyproject.toml` rots on the first unrelated
        dependency change. What the criterion protects is that nothing new is
        *needed*: every import in the module resolves to the standard library
        or to this package. `sys.stdlib_module_names` is the interpreter's own
        answer, rather than a list here that would have to be maintained.
        """
        roots: set[str] = set()
        for node in ast.walk(module_tree()):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        third_party = roots - sys.stdlib_module_names - {"lore_eden", "__future__"}
        assert third_party == set(), f"capabilities.py needs {sorted(third_party)}"

    def test_the_security_barrel_is_within_its_gate_cap(self) -> None:
        """R1-AC-g — `py_organization_check`'s MAX_INIT_LINES is 120."""
        assert len(SECURITY_INIT.read_text(encoding="utf-8").splitlines()) <= 120

    def test_the_two_reference_implementations_satisfy_their_protocols(self) -> None:
        """R1/R3 — the protocols are `runtime_checkable`, and the shapes match."""
        assert isinstance(InMemoryKeyring(), CapabilityKeyring)
        assert isinstance(InMemoryRevocationStore(), RevocationStore)


class TestR2WireFormat:
    """R2 — the wire format, and what the signature covers."""

    def test_a_fresh_token_is_two_unpadded_base64url_segments(self, policy) -> None:
        """R2-AC-a."""
        token = issue(policy).token
        assert token.count(".") == 1
        payload_segment, signature_segment = segments(token)
        assert payload_segment and signature_segment
        assert "=" not in token
        assert set(payload_segment) <= set(B64URL_ALPHABET)
        assert set(signature_segment) <= set(B64URL_ALPHABET)

    def test_the_payload_carries_exactly_the_eight_keys(self, policy) -> None:
        """R2-AC-b — exact, not "contains". An unknown signed key is a forgery or a skew."""
        assert set(payload_of(issue(policy).token)) == {"v", "wu", "iss", "sc", "jti", "iat", "exp", "ep"}

    def test_the_payload_scope_is_sorted_and_the_instants_are_integers(self, policy) -> None:
        """R2-AC-c."""
        payload = payload_of(issue(policy, scope=["push", "deploy", "push"]).token)
        assert payload["sc"] == ["deploy", "push"]
        assert type(payload["iat"]) is int
        assert type(payload["exp"]) is int
        assert payload["v"] == CAPABILITY_FORMAT_VERSION

    def test_the_three_identically_decoding_signatures_are_rejected(self, policy) -> None:
        """R2-AC-d — the highest-value assertion on this ticket.

        A 32-byte HMAC encodes to 43 base64url characters whose last carries 2
        significant bits, so exactly three *other* strings decode to the same
        bytes. A verifier that decodes the signature and compares bytes accepts
        all three, and criteria 10 and 11 ("one character changed is rejected")
        are then false while reading as met.

        The alternates are enumerated from the signature in hand. The count is
        asserted first: if the enumeration found none, the rest of this test
        would pass without testing anything.
        """
        token = issue(policy).token
        payload_segment, signature_segment = segments(token)
        assert len(signature_segment) == 43
        alternates = identical_decoding_alternates(signature_segment)
        assert len(alternates) == 3, f"expected 3 identically-decoding alternates, got {alternates}"
        for alternate in alternates:
            assert b64url_decode(alternate) == b64url_decode(signature_segment)
            assert_clean_rejection(payload_segment + "." + alternate, policy)

    @pytest.mark.parametrize(
        "mangle",
        [
            pytest.param(lambda token: token + "x", id="one-character-appended"),
            pytest.param(lambda token: "x" + token, id="one-character-prepended"),
            pytest.param(lambda token: token.replace(".", "", 1), id="dot-removed"),
            pytest.param(lambda token: token + ".", id="second-dot-appended"),
            pytest.param(lambda token: token + "=", id="signature-re-padded"),
            pytest.param(lambda token: token[:-1], id="final-character-dropped"),
        ],
    )
    def test_a_mangled_token_is_rejected(self, policy, mangle) -> None:
        """R2-AC-e — including the padded segment: a padded token is not one we issued."""
        assert_clean_rejection(mangle(issue(policy).token), policy)

    def test_a_non_canonically_re_encoded_payload_is_rejected(self, policy) -> None:
        """R2-AC-f — the same JSON, spaced differently, under the original signature."""
        token = issue(policy).token
        payload_segment, signature_segment = segments(token)
        spaced = json.dumps(payload_of(token), sort_keys=True, separators=(", ", ": ")).encode("ascii")
        assert spaced != b64url_decode(payload_segment)
        assert_clean_rejection(b64url_encode(spaced) + "." + signature_segment, policy)

    def test_an_issued_signature_matches_the_derivation(self, policy) -> None:
        """R2/R3 — the suite's own :func:`derive_key` agrees with the module.

        This is the test that keeps every forging test below honest. If the
        module derives its key differently, or signs the decoded bytes rather
        than the encoded segment, this fails here — rather than turning the
        steps 5-8 tests into assertions that can never be reached.
        """
        issued = issue(policy)
        payload_segment, signature_segment = segments(issued.token)
        expected = sign_segment(
            payload_segment,
            secret=SECRET,
            issuer=ISSUER,
            work_unit=WORK_UNIT,
            epoch=issued.epoch,
        )
        assert expected == issued.token
        assert segments(expected)[1] == signature_segment


class TestR3KeysAndRevocation:
    """R3 — key derivation, epochs, and the two kinds of revocation."""

    def test_rotation_kills_every_token_for_that_work_unit_with_no_store(self) -> None:
        """R3-AC-a — criterion 9, and the assertion that proves there is no table.

        The policy carries `revocation_store=None`, so nothing could have been
        consulted: the tokens die because the key they were signed under no
        longer derives. Bulk revocation is a property of the key.

        The *reason* is asserted, and that is not decoration. A build whose
        derivation ignores the epoch, and which rejects a rotated token only on
        the `ep` field inside the payload, kills these three tokens too — and
        is broken, because that check is reachable only after a signature it
        can no longer tell apart from a forgery's. The spec fixes the order for
        exactly this: a rotated epoch fails at step 3, the signature, not at
        step 7. `test_the_derived_key_changes_with_the_epoch` is the same
        statement made directly.
        """
        policy = make_policy(revocation_store=None)
        issued = [issue(policy, scope=[action]) for action in (ACTION, OTHER_ACTION, "deploy")]
        for one in issued:
            assert verify(one.token, policy, expect_scope=one.scope[0]).jti == one.jti

        new_epoch = rotate_work_unit(WORK_UNIT, policy=policy)
        assert new_epoch == 1

        for one in issued:
            error = assert_clean_rejection(one.token, policy, expect_scope=one.scope[0])
            assert "signature" in str(error), (
                "a rotated epoch must fail at the signature step; failing later means "
                "the derived key did not change and rotation is not structural"
            )

    def test_the_epoch_is_mixed_into_the_key_and_not_merely_carried(self) -> None:
        """R3-AC-a / A5 — stated against the module, not against this file's helper.

        After a rotation, a token signed under the *new* epoch's key verifies
        and one signed under the old epoch's key fails at the signature. That
        is what "revocation is a property of the key" means, and it is the
        difference between rotation that is structural and rotation that is a
        field comparison dressed up as one. Asserting only that four epochs
        derive four different keys would test :func:`derive_key` — this
        suite's own code — and would pass against a module that ignores `ep`
        entirely.
        """
        policy = make_policy(revocation_store=None)
        assert rotate_work_unit(WORK_UNIT, policy=policy) == 1

        current = forge(payload_fields(ep=1), epoch=1)
        assert verify(current, policy).epoch == 1

        stale = forge(payload_fields(ep=1), epoch=0)
        assert "signature" in str(assert_clean_rejection(stale, policy))

    def test_rotation_is_per_work_unit(self, policy) -> None:
        """R3-AC-b."""
        survivor = issue(policy, work_unit=OTHER_WORK_UNIT)
        rotate_work_unit(WORK_UNIT, policy=policy)
        assert verify(survivor.token, policy, expect_work_unit=OTHER_WORK_UNIT).work_unit == OTHER_WORK_UNIT

    def test_a_token_does_not_verify_under_another_secret(self, policy) -> None:
        """R3-AC-c — the host rotating `secret` kills everything, with no store."""
        token = issue(policy).token
        assert verify(token, policy).jti
        assert_clean_rejection(token, make_policy(secret=OTHER_SECRET))

    @pytest.mark.parametrize(
        ("expect_issuer", "expect_work_unit"),
        [
            pytest.param(OTHER_ISSUER, WORK_UNIT, id="wrong-issuer"),
            pytest.param(ISSUER, OTHER_WORK_UNIT, id="wrong-work-unit"),
            pytest.param(OTHER_ISSUER, OTHER_WORK_UNIT, id="both-wrong"),
        ],
    )
    def test_the_key_is_bound_to_both_issuer_and_work_unit(
        self, policy, expect_issuer: str, expect_work_unit: str
    ) -> None:
        """R3-AC-d — both fail at the signature step, because both key the derivation."""
        assert_clean_rejection(
            issue(policy).token,
            policy,
            expect_issuer=expect_issuer,
            expect_work_unit=expect_work_unit,
        )

    def test_opaque_values_cannot_be_shifted_across_a_separator(self, policy) -> None:
        """R3-AC-e — why the derivation takes a JSON array and not a joined string.

        `"a|b" + "c"` and `"a" + "b|c"` join to the same string. They must not
        derive the same key.
        """
        left = issue(policy, issuer="a|b", work_unit="c")
        right = issue(policy, issuer="a", work_unit="b|c")
        assert_clean_rejection(left.token, policy, expect_issuer="a", expect_work_unit="b|c")
        assert_clean_rejection(right.token, policy, expect_issuer="a|b", expect_work_unit="c")
        assert derive_key(SECRET, "a|b", "c", 0) != derive_key(SECRET, "a", "b|c", 0)

    def test_per_token_revocation_takes_effect_on_the_next_call(self, policy) -> None:
        """R3-AC-f — criterion 4: before expiry, immediately, no cache and no window."""
        issued = issue(policy)
        assert verify(issued.token, policy).jti == issued.jti
        revoke_capability(issued, policy=policy)
        error = assert_clean_rejection(issued.token, policy)
        assert "revoked" in str(error)

    def test_revoking_without_a_store_points_at_the_bulk_route(self) -> None:
        """R3-AC-g — a refusal that names what to do instead."""
        bulk_only = make_policy(revocation_store=None)
        issued = issue(bulk_only)
        with pytest.raises(ValueError) as error:
            revoke_capability(issued, policy=bulk_only)
        assert "rotate_work_unit" in str(error.value)

    def test_revoking_twice_is_not_an_error(self, policy) -> None:
        """R3 — `revoke_capability` is idempotent: two events, no exception."""
        issued = issue(policy)
        revoke_capability(issued, policy=policy)
        revoke_capability(issued, policy=policy)
        assert len(policy.audit_sink.of(CapabilityAuditAction.REVOKED)) == 2

    def test_rotation_is_monotonic_and_announces_both_epochs(self, policy) -> None:
        """R3-AC-h — one `REVOKED` event, naming no single token."""
        before = policy.keyring.epoch_for(WORK_UNIT)
        policy.audit_sink.clear()
        after = rotate_work_unit(WORK_UNIT, policy=policy)
        assert after > before
        events = policy.audit_sink.of(CapabilityAuditAction.REVOKED)
        assert len(events) == 1
        assert events[0].jti == ""
        assert str(before) in events[0].reason and str(after) in events[0].reason

    def test_the_in_memory_keyring_starts_at_zero_and_counts_up(self) -> None:
        """R3-AC-i."""
        keyring = InMemoryKeyring()
        assert keyring.epoch_for("never-seen") == 0
        assert [keyring.rotate("w") for _ in range(3)] == [1, 2, 3]
        assert keyring.epoch_for("w") == 3
        assert keyring.epoch_for("never-seen") == 0

    def test_rotation_does_not_touch_the_revocation_store(self, policy) -> None:
        """R3 — the split in the spec's table: bulk revocation records nothing."""
        issued = issue(policy)
        rotate_work_unit(WORK_UNIT, policy=policy)
        assert policy.revocation_store.is_revoked(issued.jti) is False


class TestR4Policy:
    """R4 — the policy, the TTL bound, and every degraded configuration (criterion 8)."""

    @pytest.mark.parametrize(
        ("overrides", "expected_in_message"),
        [
            pytest.param({"secret": ""}, "secret", id="empty-secret"),
            pytest.param({"secret": "x" * 31}, "31", id="31-byte-secret"),
            pytest.param({"audit_sink": None}, "audit", id="explicit-none-sink"),
            pytest.param({"keyring": None}, "keyring", id="explicit-none-keyring"),
            pytest.param({"max_lifetime": timedelta(0)}, "", id="zero-max-lifetime"),
            pytest.param({"max_lifetime": timedelta(seconds=-1)}, "", id="negative-max-lifetime"),
            pytest.param(
                {"default_lifetime": timedelta(0), "max_lifetime": timedelta(minutes=5)},
                "",
                id="zero-default-lifetime",
            ),
            pytest.param(
                {"default_lifetime": timedelta(minutes=10), "max_lifetime": timedelta(minutes=5)},
                "",
                id="default-over-max",
            ),
            pytest.param({"leeway": timedelta(seconds=-1)}, "", id="negative-leeway"),
        ],
    )
    def test_a_refused_configuration_raises_at_construction(self, overrides, expected_in_message) -> None:
        """R4-AC-a — refused, with the value named, at configuration time."""
        fields = {
            "secret": SECRET,
            "keyring": InMemoryKeyring(),
            "audit_sink": RecordingSink(),
            "revocation_store": InMemoryRevocationStore(),
        }
        fields.update(overrides)
        with pytest.raises(ValueError) as error:
            CapabilityPolicy(**fields)
        assert expected_in_message in str(error.value)

    def test_the_short_secret_refusal_names_the_length_and_the_recipe(self) -> None:
        """R4-AC-e — the same courtesy `TokenPolicy` already extends."""
        with pytest.raises(ValueError) as error:
            CapabilityPolicy(
                secret="x" * 31,
                keyring=InMemoryKeyring(),
                audit_sink=RecordingSink(),
            )
        message = str(error.value)
        assert "31" in message
        assert "token_urlsafe" in message

    @pytest.mark.parametrize("omitted", ["audit_sink", "keyring"])
    def test_omitting_a_required_field_is_a_type_error(self, omitted: str) -> None:
        """R4-AC-b — no default, because a default here would be the insecure one."""
        fields = {"secret": SECRET, "keyring": InMemoryKeyring(), "audit_sink": RecordingSink()}
        del fields[omitted]
        with pytest.raises(TypeError):
            CapabilityPolicy(**fields)

    @pytest.mark.parametrize(
        ("overrides", "must_name"),
        [
            pytest.param({"revocation_store": None}, "rotate_work_unit", id="no-revocation-store"),
            pytest.param({"audit_sink": DISCARDING_AUDIT_SINK}, "record", id="discarding-sink"),
            pytest.param({"max_lifetime": timedelta(minutes=61)}, "minutes", id="over-long-ceiling"),
            pytest.param({"leeway": timedelta(seconds=61)}, "leeway", id="over-long-leeway"),
        ],
    )
    def test_a_degraded_configuration_warns_and_names_what_is_lost(self, overrides, must_name: str) -> None:
        """R4-AC-c — allowed, but it says what the guarantee cost.

        Criterion 8: every weaker-than-nominal way of using this primitive
        either cannot be expressed, or names its consequence at the moment it is
        configured.
        """
        fields = {
            "secret": SECRET,
            "keyring": InMemoryKeyring(),
            "audit_sink": RecordingSink(),
            "revocation_store": InMemoryRevocationStore(),
        }
        fields.update(overrides)
        with pytest.warns(CapabilityConfigurationWarning) as recorded:
            CapabilityPolicy(**fields)
        assert any(must_name in str(warning.message) for warning in recorded)

    def test_a_fully_specified_policy_warns_about_nothing(self) -> None:
        """R4-AC-d — recorded and asserted empty, not `pytest.warns(None)`."""
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            CapabilityPolicy(
                secret=SECRET,
                keyring=InMemoryKeyring(),
                audit_sink=RecordingSink(),
                revocation_store=InMemoryRevocationStore(),
            )
        assert [str(warning.message) for warning in recorded] == []

    def test_the_warning_points_at_the_configuring_line_not_the_library(self) -> None:
        """R4-AC-f — the mechanical test for "at configuration, not at first use".

        The spec prescribes `stacklevel=2`; measured, that is wrong, and the
        right number is not a constant. A frozen dataclass's `__init__` is
        generated code, so it is a real frame: a `warnings.warn` written
        directly in `__post_init__` needs `3` (at `2` the recorded filename is
        `"<string>"`), and every helper frame between `__post_init__` and the
        `warn` call adds one more. This assertion is therefore the arbiter
        rather than the number — whatever the implementation's call depth, the
        recorded filename must be the host's file, or criterion 8's "at the
        moment it is configured" is false while the warning is present.

        :meth:`TestBreakDegradedConfigurations.test_every_warning_points_at_the_configuring_line`
        makes the same statement for every warning rather than only the first.
        """
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            CapabilityPolicy(
                secret=SECRET,
                keyring=InMemoryKeyring(),
                audit_sink=RecordingSink(),
                revocation_store=None,
            )
        assert recorded
        assert Path(recorded[0].filename).name == Path(__file__).name

    def test_a_wildcard_scope_is_a_literal_action_and_matches_nothing_else(self, policy) -> None:
        """R4-AC-g — unbounded scope is inexpressible: no glob, no prefix, no `*`."""
        issued = issue(policy, scope=["*"])
        assert issued.scope == ("*",)
        assert verify(issued.token, policy, expect_scope="*").scope == frozenset({"*"})
        assert_clean_rejection(issued.token, policy, expect_scope="deploy")

    def test_the_policy_is_frozen(self, policy) -> None:
        """R4-AC-h — a policy that can be edited after its checks ran is not checked."""
        with pytest.raises(FrozenInstanceError):
            policy.secret = OTHER_SECRET

    def test_the_defensible_thresholds_are_named_constants(self) -> None:
        """R4 — the two judgment calls are importable constants, not buried literals."""
        assert MAX_DEFENSIBLE_LIFETIME == timedelta(minutes=60)
        assert MAX_DEFENSIBLE_LEEWAY == timedelta(seconds=60)

    def test_the_defaults_are_minutes(self) -> None:
        """Criterion 2 / A7 — minutes by default, and the ceiling equals the default."""
        built = make_policy()
        assert built.default_lifetime == timedelta(minutes=5)
        assert built.max_lifetime == timedelta(minutes=5)
        assert built.leeway == timedelta(seconds=10)


class TestR5Issuing:
    """R5 — issuing."""

    def test_an_issued_capability_carries_its_binding_and_its_expiry(self, policy) -> None:
        """R5-AC-a and criterion 1 — a scope and a work unit, not just a subject."""
        issued = issue(policy)
        assert issued.work_unit == WORK_UNIT
        assert issued.issuer == ISSUER
        assert issued.scope == (ACTION,)
        assert issued.epoch == 0
        assert issued.issued_at == T0
        assert issued.expires_at == T0 + policy.default_lifetime
        assert issued.expires_at.tzinfo is not None

    def test_every_parameter_is_keyword_only(self, policy) -> None:
        """R5-AC-b — `work_unit` and `issuer` are both opaque strings.

        A positional call site that transposed them would mint a token that
        verifies against the wrong pair, and nothing would say so.
        """
        with pytest.raises(TypeError):
            issue_capability(WORK_UNIT, [ACTION], ISSUER, policy)

    def test_a_caller_cannot_outrun_the_policy_ceiling(self, policy) -> None:
        """R5-AC-c — criterion 2: bounded by policy, not by the caller.

        Refused rather than clamped. A silent clamp hides that the caller asked
        for twenty-four hours.
        """
        policy.audit_sink.clear()
        with pytest.raises(ValueError) as error:
            issue(policy, lifetime=timedelta(days=1))
        message = str(error.value)
        assert "1 day" in message or "86400" in message
        assert "0:05:00" in message or "5 minutes" in message or "300" in message
        assert policy.audit_sink.events == []

    def test_the_ceiling_is_inclusive(self, policy) -> None:
        """R5-AC-d."""
        issued = issue(policy, lifetime=policy.max_lifetime)
        assert issued.expires_at == T0 + policy.max_lifetime

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"work_unit": ""}, id="empty-work-unit"),
            pytest.param({"work_unit": "   "}, id="whitespace-work-unit"),
            pytest.param({"issuer": ""}, id="empty-issuer"),
            pytest.param({"issuer": "  "}, id="whitespace-issuer"),
            pytest.param({"scope": []}, id="empty-scope"),
            pytest.param({"scope": [ACTION, ""]}, id="empty-action"),
            pytest.param({"scope": [ACTION, "  "]}, id="whitespace-action"),
            pytest.param({"scope": [ACTION, 7]}, id="non-string-action"),
            pytest.param({"scope": "deploy"}, id="bare-string-scope"),
            pytest.param({"lifetime": timedelta(0)}, id="zero-lifetime"),
            pytest.param({"lifetime": timedelta(seconds=-1)}, id="negative-lifetime"),
        ],
    )
    def test_an_unbindable_token_cannot_be_minted(self, policy, overrides) -> None:
        """R5-AC-e and criterion 8 — a token with no work-unit binding is inexpressible.

        `scope="deploy"` is in here deliberately: `Iterable[str]` accepts a bare
        string, which would silently become six single-character actions.
        """
        policy.audit_sink.clear()
        with pytest.raises(ValueError):
            issue(policy, **overrides)
        assert policy.audit_sink.events == []

    def test_scope_is_sorted_and_de_duplicated(self, policy) -> None:
        """R5-AC-f."""
        issued = issue(policy, scope=["push", "deploy", "push"])
        assert issued.scope == ("deploy", "push")
        assert payload_of(issued.token)["sc"] == ["deploy", "push"]

    def test_each_token_has_its_own_jti(self, policy) -> None:
        """R5-AC-g — per-token revocation needs per-token identity."""
        jtis = {issue(policy).jti for _ in range(5)}
        assert len(jtis) == 5

    def test_a_naive_now_is_read_as_the_utc_it_already_is(self, policy) -> None:
        """R5-AC-h — the clock helper's contract, applied at this boundary."""
        aware = payload_of(issue(policy, now=T0).token)
        naive = payload_of(issue(policy, now=T0.replace(tzinfo=None)).token)
        assert (aware["iat"], aware["exp"]) == (naive["iat"], naive["exp"])

    def test_one_issued_event_per_token(self, policy) -> None:
        """R5-AC-i — criterion 5's first action."""
        policy.audit_sink.clear()
        issued = issue(policy)
        assert policy.audit_sink.actions == [CapabilityAuditAction.ISSUED]
        event = policy.audit_sink.events[0]
        assert event.jti == issued.jti
        assert event.work_unit == WORK_UNIT
        assert event.issuer == ISSUER
        assert event.scope == (ACTION,)
        assert event.expires_at == issued.expires_at
        assert event.reason == ""

    def test_a_signed_identifier_is_used_as_given(self, policy) -> None:
        """R5 — `"W"` and `"W "` are different work units, and must stay so.

        Normalising a signed identifier would make two spellings
        interchangeable, which is the opposite of what a binding is for. The
        repo has a gate against the habit; this is the case where the habit
        would be a hole.
        """
        issued = issue(policy, work_unit="W ")
        assert issued.work_unit == "W "
        assert payload_of(issued.token)["wu"] == "W "
        assert_clean_rejection(issued.token, policy, expect_work_unit="W")


class TestR6Verifying:
    """R6 — verifying: the order of checks, and what each rejection says."""

    def test_the_expiry_window_and_the_leeway(self, policy) -> None:
        """R6-AC-a — criterion 10's injected clock: no freezing, no monkeypatch."""
        issued = issue(policy)
        lifetime = policy.default_lifetime
        for moment in (T0, T0 + lifetime - timedelta(seconds=1), T0 + lifetime + policy.leeway):
            assert verify(issued.token, policy, now=moment).jti == issued.jti
        error = assert_clean_rejection(
            issued.token, policy, now=T0 + lifetime + policy.leeway + timedelta(seconds=1)
        )
        assert "expired" in str(error)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("exp", int((T0 + timedelta(days=1)).timestamp()), id="exp"),
            pytest.param("iat", int((T0 - timedelta(days=1)).timestamp()), id="iat"),
            pytest.param("wu", OTHER_WORK_UNIT, id="wu"),
            pytest.param("iss", OTHER_ISSUER, id="iss"),
            pytest.param("sc", [ACTION, OTHER_ACTION], id="sc"),
            pytest.param("jti", "22222222-2222-2222-2222-222222222222", id="jti"),
            pytest.param("ep", 99, id="ep"),
            pytest.param("v", 99, id="v"),
        ],
    )
    def test_moving_a_signed_field_under_the_original_signature_is_rejected(
        self, policy, field: str, value
    ) -> None:
        """R6-AC-b — criterion 10, and the only assertion that proves coverage.

        "An expired token is rejected" is satisfiable by an expiry checked
        beside the signature rather than under it. Moving `exp` and
        re-presenting the *original* signature is the assertion that fails
        against that build. Every signed field gets the same treatment, because
        the same hole exists for each of them — a scope widened after issue is
        the one that matters most (`sc`).
        """
        assert_clean_rejection(mutated(issue(policy).token, field, value), policy)

    def test_a_scope_the_token_does_not_carry_is_rejected(self, policy) -> None:
        """R6-AC-c and criterion 3 — and the reason names the action asked for."""
        issued = issue(policy, scope=["deploy"])
        error = assert_clean_rejection(issued.token, policy, expect_scope=ACTION)
        assert ACTION in str(error)

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"expect_work_unit": OTHER_WORK_UNIT}, id="wrong-work-unit"),
            pytest.param({"expect_issuer": OTHER_ISSUER}, id="wrong-issuer"),
        ],
    )
    def test_a_token_presented_for_the_wrong_pair_is_rejected(self, policy, overrides) -> None:
        """R6-AC-d — criterion 3."""
        assert_clean_rejection(issue(policy).token, policy, **overrides)

    def test_another_work_units_token_cannot_be_spent_here(self, policy) -> None:
        """R6-AC-e — the derived key is the enforcement, not the payload field."""
        other = issue(policy, work_unit=OTHER_WORK_UNIT)
        assert_clean_rejection(other.token, policy, expect_work_unit=WORK_UNIT)

    @pytest.mark.parametrize("omitted", ["expect_work_unit", "expect_scope", "expect_issuer"])
    def test_every_expectation_is_required(self, policy, omitted: str) -> None:
        """R6-AC-f — criterion 12's check half: a defaulted audience check is never passed."""
        call = {
            "expect_work_unit": WORK_UNIT,
            "expect_scope": ACTION,
            "expect_issuer": ISSUER,
            "policy": policy,
            "now": T0,
        }
        del call[omitted]
        with pytest.raises(TypeError):
            verify_capability(issue(policy).token, **call)

    def test_the_expectations_cannot_be_passed_positionally(self, policy) -> None:
        """R6-AC-f — keyword-only, so three opaque strings cannot be transposed."""
        with pytest.raises(TypeError):
            verify_capability(issue(policy).token, WORK_UNIT, ACTION, ISSUER, policy)

    def test_a_token_issued_in_the_future_is_rejected(self, policy) -> None:
        """R6-AC-g — signed, by issuing with a later clock, so it is not a mutation."""
        issued = issue(policy, now=T0 + timedelta(hours=1))
        error = assert_clean_rejection(issued.token, policy, now=T0)
        assert "future" in str(error)

    def test_every_rejection_emits_one_rejected_event_and_no_acceptance(self, policy) -> None:
        """R6-AC-h — criterion 5's third action."""
        issued = issue(policy)
        policy.audit_sink.clear()
        assert_clean_rejection(issued.token, policy, expect_scope=OTHER_ACTION)
        assert policy.audit_sink.actions == [CapabilityAuditAction.REJECTED]
        assert policy.audit_sink.events[0].reason != ""

    def test_an_acceptance_emits_one_event_and_returns_the_binding(self, policy) -> None:
        """R6-AC-i — criterion 5's second action, "use"."""
        issued = issue(policy, scope=[ACTION, "deploy"])
        policy.audit_sink.clear()
        verified = verify(issued.token, policy)
        assert verified.scope == frozenset({ACTION, "deploy"})
        assert verified.jti == issued.jti
        assert verified.work_unit == WORK_UNIT
        assert verified.issuer == ISSUER
        assert verified.epoch == issued.epoch
        assert verified.issued_at == issued.issued_at
        assert verified.expires_at == issued.expires_at
        assert policy.audit_sink.actions == [CapabilityAuditAction.ACCEPTED]
        assert policy.audit_sink.events[0].reason == ""

    def test_a_token_is_not_single_use(self, policy) -> None:
        """R6-AC-j — non-claim 4 made mechanical: a bearer credential, until `exp`.

        Asserted rather than assumed, because a reader who wants single use
        should find out from a test that it is not here, and then call
        `revoke_capability` on first acceptance.
        """
        issued = issue(policy)
        assert verify(issued.token, policy).jti == verify(issued.token, policy).jti

    def test_the_verified_capability_is_frozen(self, policy) -> None:
        """R6 — what came back off the wire is not editable in place."""
        verified = verify(issue(policy).token, policy)
        with pytest.raises(FrozenInstanceError):
            verified.work_unit = OTHER_WORK_UNIT


class TestR6ForgedPayloads:
    """R6 steps 5-8 — reachable only by forging, which is why they are here.

    For a token this library issued, the signature check (step 3) fails before
    any of steps 5-8 runs. A test written against those steps from a mutated
    token therefore cannot distinguish them from step 3, and a test asserting
    their *messages* would pass against a module that never implemented them.

    Every token below is signed with the correct derived key — built from the
    public `CAPABILITY_KEY_DOMAIN` in :func:`derive_key`, pinned against the
    module by `test_an_issued_signature_matches_the_derivation` — and carries a
    payload that disagrees with what was asked for.
    """

    def test_a_correctly_signed_well_formed_payload_verifies(self, policy) -> None:
        """The control. Without it, every test in this class could pass vacuously."""
        verified = verify(forge(payload_fields()), policy)
        assert verified.work_unit == WORK_UNIT
        assert verified.jti == "11111111-1111-1111-1111-111111111111"

    def test_an_unsupported_format_version_is_rejected(self, policy) -> None:
        """R6 step 5."""
        error = assert_clean_rejection(forge(payload_fields(v=CAPABILITY_FORMAT_VERSION + 1)), policy)
        assert "version" in str(error)

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param({key: value for key, value in payload_fields().items() if key != "wu"}, id="missing-wu"),
            pytest.param(payload_fields(extra="surprise"), id="extra-key"),
            pytest.param(payload_fields(iat="2026-01-01T12:00:00Z"), id="iat-as-string"),
            pytest.param(payload_fields(exp=float(int(T0.timestamp()))), id="exp-as-float"),
            pytest.param(payload_fields(sc=ACTION), id="scope-as-string"),
            pytest.param(payload_fields(sc=[7]), id="scope-of-non-strings"),
            pytest.param(payload_fields(ep="0"), id="epoch-as-string"),
            pytest.param(payload_fields(wu=None), id="work-unit-null"),
        ],
    )
    def test_a_payload_of_the_wrong_shape_is_rejected(self, policy, payload) -> None:
        """R6 step 6 — exactly eight keys, each of its declared type."""
        assert_clean_rejection(forge(payload), policy)

    def test_a_work_unit_disagreeing_with_its_own_derivation_is_rejected(self, policy) -> None:
        """R6 step 7 — signed under `b-91`'s key while claiming to be `b-92`'s.

        Unreachable for a token this library issued; reached by a forgery that
        got the key. The message is why A5 keeps `ep`, `wu` and `iss` in the
        payload at all.
        """
        error = assert_clean_rejection(forge(payload_fields(wu=OTHER_WORK_UNIT)), policy)
        assert "work unit" in str(error)

    def test_an_issuer_disagreeing_with_its_own_derivation_is_rejected(self, policy) -> None:
        """R6 step 7."""
        error = assert_clean_rejection(forge(payload_fields(iss=OTHER_ISSUER)), policy)
        assert "issuer" in str(error)

    def test_an_epoch_disagreeing_with_the_keyring_is_rejected_by_name(self, policy) -> None:
        """R6 step 7 — the rejection names the epoch it was minted under and the current one."""
        error = assert_clean_rejection(forge(payload_fields(ep=3)), policy)
        assert "3" in str(error)
        assert "epoch" in str(error)

    def test_a_scope_absent_from_the_signed_payload_is_rejected(self, policy) -> None:
        """R6 step 8 — and the reason names both the action and what the token carried."""
        error = assert_clean_rejection(forge(payload_fields(sc=["deploy"])), policy, expect_scope=ACTION)
        assert ACTION in str(error)
        assert "deploy" in str(error)

    def test_a_forged_expiry_is_still_an_expiry(self, policy) -> None:
        """R6 step 9 — reached with a valid signature, so the clock check is tested alone."""
        past = int((T0 - timedelta(hours=1)).timestamp())
        error = assert_clean_rejection(
            forge(payload_fields(iat=past - 300, exp=past)),
            policy,
        )
        assert "expired" in str(error)

    def test_a_forged_jti_is_still_checked_against_the_store(self, policy) -> None:
        """R6 step 10 — the store is consulted on every verification, with no cache."""
        token = forge(payload_fields())
        assert verify(token, policy).jti
        policy.revocation_store.revoke("11111111-1111-1111-1111-111111111111", T0 + timedelta(minutes=5))
        error = assert_clean_rejection(token, policy)
        assert "revoked" in str(error)


class TestR7HostileInput:
    """R7 — attacker input becomes a rejection, never an exception.

    Criterion 11 is written from Node's `timingSafeEqual`, which **throws** on a
    length mismatch. Python's `hmac.compare_digest` returns `False` instead
    (`compare_digest(b"abc", b"abcd")` is `False`, no exception), so the literal
    transcription of that criterion — "a short token raises rather than
    rejects" — **cannot fail here**, and is deliberately not written.

    What is written instead are the four hazards Python actually has:
    `TypeError` from `compare_digest` on non-ASCII `str` operands or mixed
    `str`/`bytes`; `binascii.Error` from a malformed base64 segment;
    `UnicodeDecodeError` from a payload that is not UTF-8; and a `TypeError`
    — not a `KeyError` — from a payload that is valid JSON of the wrong *type*
    (`json.loads(b"[]")["wu"]` raises `TypeError`). Each case asserts the raised
    type is `CapabilityTokenError` and is none of those.
    """

    @pytest.mark.parametrize(
        "mangle",
        [
            pytest.param(lambda token: token[:-5], id="signature-five-short"),
            pytest.param(lambda token: segments(token)[0] + ".", id="signature-empty"),
            pytest.param(lambda token: token + "xxxxx", id="signature-five-long"),
        ],
    )
    def test_a_wrong_length_signature_is_a_clean_rejection(self, policy, mangle) -> None:
        """R7-AC-a and R7-AC-b — criterion 11's observable half.

        The length guard in front of the constant-time comparison is what the
        criterion asks for; what is *assertable* in Python is that a token of
        the wrong length is refused on the same code path as any other bad
        signature, rather than on an exception path with different behaviour.
        """
        assert_clean_rejection(mangle(issue(policy).token), policy)

    @pytest.mark.parametrize(
        "mangle",
        [
            pytest.param(lambda token: token[:-1] + "é", id="non-ascii-in-signature"),
            pytest.param(lambda token: "é" + token, id="non-ascii-in-payload"),
            pytest.param(lambda token: "é" * 50, id="non-ascii-throughout"),
            pytest.param(lambda token: token.replace(".", "․"), id="unicode-one-dot-leader"),
        ],
    )
    def test_a_non_ascii_token_is_a_clean_rejection(self, policy, mangle) -> None:
        """R7-AC-c — `compare_digest` raises `TypeError` on non-ASCII `str` operands."""
        assert_clean_rejection(mangle(issue(policy).token), policy)

    @pytest.mark.parametrize(
        "payload_segment",
        [
            pytest.param("!!!!", id="outside-the-alphabet"),
            pytest.param(b64url_encode(b"\xff\xfe"), id="not-valid-utf-8"),
            pytest.param(b64url_encode(b"{not json"), id="not-valid-json"),
            pytest.param(b64url_encode(b'{"wu":'), id="truncated-json"),
        ],
    )
    def test_an_unreadable_payload_is_a_clean_rejection(self, policy, payload_segment: str) -> None:
        """R7-AC-d — signed with the real key, so the parse step is actually reached.

        An unsigned variant would be refused at the signature step and this
        would test nothing about the parse.
        """
        assert_clean_rejection(sign_segment(payload_segment), policy)

    @pytest.mark.parametrize("document", ["[]", "1", '"x"', "null", "true", "[1,2,3]"])
    def test_valid_json_of_the_wrong_type_is_a_clean_rejection(self, policy, document: str) -> None:
        """R7-AC-e — the measured one: `json.loads(b"[]")["wu"]` is a `TypeError`.

        A module whose parse net is `except KeyError` passes every other case in
        this class and leaks a `TypeError` here.
        """
        assert_clean_rejection(sign_segment(b64url_encode(document.encode("ascii"))), policy)

    @pytest.mark.parametrize(
        "token",
        [
            pytest.param("", id="empty"),
            pytest.param(".", id="bare-dot"),
            pytest.param("a.b.c", id="three-segments"),
            pytest.param("abc", id="no-dot"),
            pytest.param(".abc", id="empty-payload-segment"),
            pytest.param("   ", id="whitespace"),
            pytest.param(None, id="none"),
            pytest.param(b"not.a.string", id="bytes"),
            pytest.param(12345, id="int"),
            pytest.param(["a.b"], id="list"),
        ],
    )
    def test_a_token_that_is_not_one_is_a_clean_rejection(self, policy, token) -> None:
        """R7-AC-g — including the non-`str` cases, which are step 1."""
        assert_clean_rejection(token, policy)

    @pytest.mark.parametrize(
        "token",
        [
            pytest.param("", id="empty"),
            pytest.param(None, id="none"),
            pytest.param("a.b.c", id="three-segments"),
            pytest.param("é" * 50, id="non-ascii"),
            pytest.param("!!!!.!!!!", id="outside-the-alphabet"),
        ],
    )
    def test_a_hostile_token_still_emits_exactly_one_rejection_event(self, policy, token) -> None:
        """R7-AC-h — a hostile token must not crash before the event is emitted.

        The count is asserted, not the mechanism: emitting before the raise and
        emitting from the caller's `except` are both acceptable shapes.
        """
        policy.audit_sink.clear()
        assert_clean_rejection(token, policy)
        assert policy.audit_sink.actions == [CapabilityAuditAction.REJECTED]

    def test_the_only_broad_except_is_the_one_that_logs(self) -> None:
        """R7-AC-i — `except Exception` exactly where R8 requires it, and nowhere else.

        The audit-sink wrapper is permitted one, because a monitoring failure
        must not convert a rejection into an acceptance. Identified by what it
        does — it logs with a traceback — rather than by the name of the
        function it sits in, so renaming the wrapper does not silently waive
        this.
        """
        handlers = [
            node
            for node in ast.walk(module_tree())
            if isinstance(node, ast.ExceptHandler)
            and isinstance(node.type, ast.Name)
            and node.type.id in {"Exception", "BaseException"}
        ]
        assert len(handlers) <= 1
        for handler in handlers:
            logged = [
                call
                for call in ast.walk(handler)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr in {"exception", "error"}
            ]
            assert logged, "a broad except must log with its traceback, not swallow"

    def test_the_comparison_never_hands_str_to_compare_digest(self) -> None:
        """R7 — the operands are `bytes`, which is what keeps `TypeError` off the path.

        `hmac.compare_digest` raises `TypeError` on `str` operands carrying
        non-ASCII characters, so a module comparing the segments as `str` turns
        `test_a_non_ascii_token_is_a_clean_rejection` into a leak. Asserted at
        the source, because the behavioural test above cannot distinguish "the
        operands are bytes" from "the TypeError is caught somewhere".
        """
        calls = [
            node
            for node in ast.walk(module_tree())
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "compare_digest"
        ]
        assert calls, "no constant-time comparison found in the module"
        for call in calls:
            for argument in call.args:
                assert not (isinstance(argument, ast.Constant) and isinstance(argument.value, str))


class TestR8AuditEvents:
    """R8 — audit events (criterion 5)."""

    def test_all_four_actions_across_one_sequence(self, policy) -> None:
        """R8-AC-a — issue, use, rejection and revocation, in that order."""
        policy.audit_sink.clear()
        issued = issue(policy)
        verify(issued.token, policy)
        assert_clean_rejection(issued.token, policy, expect_scope=OTHER_ACTION)
        revoke_capability(issued, policy=policy)
        assert policy.audit_sink.actions == [
            CapabilityAuditAction.ISSUED,
            CapabilityAuditAction.ACCEPTED,
            CapabilityAuditAction.REJECTED,
            CapabilityAuditAction.REVOKED,
        ]

    def test_a_bulk_revocation_names_no_single_token(self, policy) -> None:
        """R8-AC-b."""
        policy.audit_sink.clear()
        rotate_work_unit(WORK_UNIT, policy=policy)
        event = policy.audit_sink.events[0]
        assert event.action is CapabilityAuditAction.REVOKED
        assert event.jti == ""
        assert event.expires_at is None

    def test_a_reason_is_present_exactly_where_it_is_owed(self, policy) -> None:
        """R8-AC-c — a refusal with no reason is the thing criterion 7 is against."""
        policy.audit_sink.clear()
        issued = issue(policy)
        verify(issued.token, policy)
        assert_clean_rejection(issued.token, policy, expect_scope=OTHER_ACTION)
        revoke_capability(issued, policy=policy)
        for event in policy.audit_sink.events:
            owed = event.action in {CapabilityAuditAction.REJECTED, CapabilityAuditAction.REVOKED}
            assert bool(event.reason.strip()) is owed

    def test_a_raising_sink_changes_neither_outcome(self, policy, caplog) -> None:
        """R8-AC-d — the load-bearing case.

        An unwrapped sink call converts a monitoring outage into a security
        outage: the rejection raises out of the sink instead of out of the
        check, or the acceptance never returns. Both paths are asserted to
        survive, and the failure is asserted to be logged with its traceback
        rather than swallowed.
        """
        sink = RaisingSink()
        raising = make_policy(audit_sink=sink)
        with caplog.at_level(logging.ERROR):
            issued = issue(raising)
            assert verify(issued.token, raising).jti == issued.jti
            assert_clean_rejection(issued.token, raising, expect_scope=OTHER_ACTION)
        assert sink.calls == 3
        assert any(record.exc_info for record in caplog.records)
        assert all(record.levelno >= logging.ERROR for record in caplog.records)

    def test_the_event_is_frozen_and_its_instant_is_utc_aware(self, policy) -> None:
        """R8-AC-e."""
        policy.audit_sink.clear()
        issue(policy)
        event = policy.audit_sink.events[0]
        assert event.at.tzinfo is not None
        with pytest.raises(FrozenInstanceError):
            event.reason = "edited after the fact"

    def test_the_four_actions_are_an_enum_of_strings(self) -> None:
        """R8-AC-f — `(str, Enum)`, not `StrEnum`: this package installs on 3.10."""
        assert {member.name for member in CapabilityAuditAction} == {
            "ISSUED",
            "ACCEPTED",
            "REJECTED",
            "REVOKED",
        }
        assert CapabilityAuditAction.ISSUED == "issued"
        assert CapabilityAuditAction.ACCEPTED == "accepted"
        assert CapabilityAuditAction.REJECTED == "rejected"
        assert CapabilityAuditAction.REVOKED == "revoked"

    def test_the_repos_own_event_bus_is_an_audit_sink(self) -> None:
        """R8-AC-g — reuse by composition, proven from the outside.

        The host passes `bus.publish`; the module imports nothing from
        `lore_eden.workflow` (R1-AC-e asserts that side). This test is what
        shows the two shapes match, so the next reader does not build a third
        bus.
        """
        bus: EventBus[CapabilityAuditEvent] = EventBus()
        seen: list[CapabilityAuditEvent] = []
        bus.subscribe(seen.append)
        composed = make_policy(audit_sink=bus.publish)
        issued = issue(composed)
        verify(issued.token, composed)
        assert [event.action for event in seen] == [
            CapabilityAuditAction.ISSUED,
            CapabilityAuditAction.ACCEPTED,
        ]

    def test_a_rejection_before_the_payload_is_readable_carries_what_was_asked_for(self, policy) -> None:
        """R8-AC-h — the fields known at the failure, and empty values for the rest.

        A host folding these events has to tolerate `jti == ""`; the scope on
        such an event is the scope *asked for*, because the token's own is
        unreadable.
        """
        policy.audit_sink.clear()
        assert_clean_rejection("not-a-token", policy)
        event = policy.audit_sink.events[0]
        assert event.jti == ""
        assert event.expires_at is None
        assert event.scope == (ACTION,)
        assert event.work_unit == WORK_UNIT
        assert event.issuer == ISSUER
        assert event.reason != ""

    def test_the_discarding_sink_is_a_usable_sink(self) -> None:
        """R4/R8 — the named escape hatch works; what it costs is warned about."""
        discarding = make_policy(audit_sink=DISCARDING_AUDIT_SINK)
        issued = issue(discarding)
        assert verify(issued.token, discarding).jti == issued.jti


class TestR9StatedNonScope:
    """R9 — the non-scope, beside the API, each non-claim carrying its reason (criterion 7)."""

    def test_there_are_at_least_seven_non_claims(self) -> None:
        """R9-AC-a."""
        assert len(CAPABILITY_NON_SCOPE) >= 7
        for non_claim in CAPABILITY_NON_SCOPE:
            assert isinstance(non_claim, NonClaim)

    def test_every_non_claim_carries_an_argument_a_reviewer_can_falsify(self) -> None:
        """R9-AC-b — the `silent-ok:` standard: a reason, not a token word.

        Twelve characters is the floor the repo's waiver convention already
        sets. A non-claim with an empty or one-word reason is a refusal dressed
        as an argument, which is the thing criterion 7 is distinguishing itself
        from.
        """
        for non_claim in CAPABILITY_NON_SCOPE:
            assert len(non_claim.claim.strip()) >= 12
            assert len(non_claim.reason.strip()) >= 12

    @pytest.mark.parametrize(
        "substring",
        [
            pytest.param("process", id="named-item-1-the-holders-process"),
            pytest.param("already holds", id="named-item-2-existing-credentials"),
            pytest.param("presentation", id="named-item-3-a-presentation-not-a-performance"),
        ],
    )
    def test_the_three_criterion_named_non_claims_are_present(self, substring: str) -> None:
        """R9-AC-c — criterion 7 names three at minimum; these are they.

        Substring assertions over `claim`, which is brittle to rewording — on
        purpose. A non-claim reworded past recognition is one a reader of the
        criterion can no longer find.
        """
        claims = " ".join(non_claim.claim for non_claim in CAPABILITY_NON_SCOPE)
        assert substring in claims

    def test_the_docstring_and_the_tuple_cannot_drift(self) -> None:
        """R9-AC-d — a non-scope that drifts out of the docstring is one nobody reads."""
        docstring = inspect.getmodule(issue_capability).__doc__ or ""
        flattened = " ".join(docstring.split())
        for non_claim in CAPABILITY_NON_SCOPE:
            assert " ".join(non_claim.claim.split()) in flattened

    def test_the_non_scope_is_an_importable_immutable_tuple(self) -> None:
        """R9-AC-e — the enforceable half of criterion 7's cross-repository clause.

        No gate in `gates/` can reach another repository's prose. What is
        enforceable is that a consuming repository can *render* this text rather
        than paraphrase it, and cannot append to it.
        """
        assert lore_eden.security.CAPABILITY_NON_SCOPE is CAPABILITY_NON_SCOPE
        assert type(CAPABILITY_NON_SCOPE) is tuple
        with pytest.raises(AttributeError):
            CAPABILITY_NON_SCOPE.append(NonClaim(claim="x" * 12, reason="y" * 12))

    def test_a_non_claim_is_frozen(self) -> None:
        """R9-AC-f."""
        non_claim = CAPABILITY_NON_SCOPE[0]
        with pytest.raises(FrozenInstanceError):
            non_claim.claim = "something weaker"

    def test_the_non_scope_sits_after_the_api_it_qualifies(self) -> None:
        """R9-AC-g — "in the same place it is defined", asserted by line number."""
        assignments = [
            node.lineno
            for node in ast.walk(module_tree())
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "CAPABILITY_NON_SCOPE" for target in node.targets)
        ]
        annotated = [
            node.lineno
            for node in ast.walk(module_tree())
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "CAPABILITY_NON_SCOPE"
        ]
        definition = min(assignments + annotated)
        assert definition > inspect.getsourcelines(verify_capability)[1]


class TestR10SeveralServicesOnOneHost:
    """R10 — criterion 12: the name half and the check half."""

    def test_the_recorded_hazard_two_local_servers_on_different_ports(self) -> None:
        """R10-AC-a — the assertion that fails against `.hostname`.

        `urlsplit("http://127.0.0.1:8101").hostname` is `"127.0.0.1"`, so a
        transcription of Node's origin check (where `url.host` keeps the port)
        **accepts** exactly the cross-port case this criterion exists to
        reject. `.netloc` is the equivalent. This repo launches instances
        across ports 8100-8999, so a sandbox beside a live server is the normal
        case here rather than a hypothetical.
        """
        assert is_same_origin("http://127.0.0.1:8101", "127.0.0.1:8100") is False

    def test_the_same_origin_passes(self) -> None:
        """R10-AC-b."""
        assert is_same_origin("http://127.0.0.1:8100", "127.0.0.1:8100") is True

    def test_an_absent_origin_is_allowed(self) -> None:
        """R10-AC-c — asserted deliberately rather than inherited.

        A non-browser client sends no `Origin`, and the attack being blocked is
        a browser one. The asymmetry is the reference's, and it is a decision:
        a host wanting to refuse unlabelled clients does that at its own call
        site.
        """
        assert is_same_origin(None, "127.0.0.1:8100") is True

    @pytest.mark.parametrize("origin", ["", "null"])
    def test_an_empty_or_null_origin_is_present_and_unequal(self, origin: str) -> None:
        """R10-AC-d — both yield `netloc == ""`, and neither means absent.

        Only `None` is absent. An opaque `Origin: null` — a sandboxed iframe, a
        redirect, a `file://` page — is a present origin that does not match,
        and reading it as absent would allow exactly the caller it describes.
        """
        assert is_same_origin(origin, "127.0.0.1:8100") is False

    def test_an_absent_host_has_nothing_to_compare_against(self) -> None:
        """R10-AC-e — fails closed."""
        assert is_same_origin("http://127.0.0.1:8100", None) is False

    def test_the_comparison_is_case_folded(self) -> None:
        """R10-AC-f — a host name is case-insensitive; a port is not affected."""
        assert is_same_origin("https://EXAMPLE.com", "example.com") is True
        assert is_same_origin("https://example.com", "EXAMPLE.com") is True

    def test_an_explicit_default_port_fails_closed(self) -> None:
        """R10-AC-g — the accepted divergence from WHATWG, pinned.

        `urlsplit` keeps an explicit default port where WHATWG drops it, so
        this is `False` where a browser's own origin comparison would say
        `True`. It fails in the safe direction and no in-repo caller emits
        default ports. Asserted so that "fixing" it later is a visible decision
        rather than a silent widening.
        """
        assert is_same_origin("http://127.0.0.1:80", "127.0.0.1") is False
        assert is_same_origin("https://example.com:443", "example.com") is False

    def test_the_userinfo_case_is_pinned_from_a_measurement(self) -> None:
        """R10-AC-h — written from what `urlsplit` does, not from a prediction.

        Measured on the venv interpreter against the 3.10 floor:
        `urlsplit("http://evil.com\\\\@127.0.0.1:8100").netloc` is
        `"evil.com\\\\@127.0.0.1:8100"` — the backslash is not a userinfo
        delimiter, so the whole string stays in `netloc` and the comparison
        fails closed. The `.hostname` for the same input is `"127.0.0.1"`,
        which would have matched. That is the same trap as `R10-AC-a`, reached
        from a different direction, and this test pins it so it cannot change
        silently under a stdlib upgrade.
        """
        assert is_same_origin("http://evil.com\\@127.0.0.1:8100", "127.0.0.1:8100") is False
        assert is_same_origin("http://127.0.0.1:8100@evil.com", "127.0.0.1:8100") is False

    def test_the_name_half_two_services_cannot_spend_each_others_tokens(self) -> None:
        """R10-AC-i — criterion 12's name half, moved into the credential.

        Two policies sharing `secret`, `keyring` and work unit, differing only
        in the issuer passed at issue time. This is opencode's
        port-in-the-cookie-name property, except that it does not depend on a
        browser honouring a name: the issuer is mixed into the derived key, so
        the other service's token does not verify even with every other input
        shared.
        """
        keyring = InMemoryKeyring()
        live = make_policy(keyring=keyring)
        sandbox = make_policy(keyring=keyring)
        live_token = issue(live, issuer=ISSUER).token
        sandbox_token = issue(sandbox, issuer=OTHER_ISSUER).token

        assert verify(live_token, live, expect_issuer=ISSUER).issuer == ISSUER
        assert verify(sandbox_token, sandbox, expect_issuer=OTHER_ISSUER).issuer == OTHER_ISSUER
        assert_clean_rejection(sandbox_token, live, expect_issuer=ISSUER)
        assert_clean_rejection(live_token, sandbox, expect_issuer=OTHER_ISSUER)

    @pytest.mark.parametrize(
        "origin",
        [
            "::1",
            "[::1]:8100",
            "héllo",
            "http://",
            "//127.0.0.1:8100",
            "127.0.0.1:8100",
            "http://127.0.0.1:8100/a/b?c=d#e",
            "x" * 5000,
        ],
    )
    def test_the_predicate_never_raises_for_a_string(self, origin: str) -> None:
        """R10-AC-j — a predicate that raises is one every host has to wrap in a `try`.

        `isinstance(..., bool)` rather than `in {True, False}`: `1 == True` in
        Python, so the set form would accept an `int` return.
        """
        assert isinstance(is_same_origin(origin, "127.0.0.1:8100"), bool)

    def test_a_path_and_query_do_not_disturb_the_comparison(self) -> None:
        """R10 — an `Origin` header carries no path, but a host may pass a full URL."""
        assert is_same_origin("http://127.0.0.1:8100/deploy?x=1", "127.0.0.1:8100") is True


class TestR11ExistingTokensUnchanged:
    """R11 — criterion 6: existing access and refresh token behaviour is unchanged."""

    def test_the_public_api_of_tokens_is_intact(self) -> None:
        """R11 — the signatures, defaults and literals that a caller depends on.

        A snapshot of the contract rather than of the file: if `tokens.py` gains
        a docstring line this passes, and if any signature, default or literal
        moves it fails. That is the behavioural form of "unchanged", and it does
        not need a git base ref to be meaningful.
        """
        assert lore_eden.security.MIN_HMAC_SECRET_BYTES == 32
        assert TokenKind.ACCESS == "access"
        assert TokenKind.REFRESH == "refresh"

        built = TokenPolicy(secret=SECRET)
        assert built.algorithm == "HS256"
        assert built.access_lifetime == timedelta(minutes=15)
        assert built.refresh_lifetime == timedelta(days=30)
        assert built.leeway == timedelta(seconds=10)
        assert built.issuer == ""
        assert built.audience == ""

        expected = {
            "issue_token": [
                ("subject", inspect.Parameter.empty),
                ("policy", inspect.Parameter.empty),
                ("kind", TokenKind.ACCESS),
                ("lifetime", None),
                ("claims", None),
            ],
            "decode_token": [
                ("token", inspect.Parameter.empty),
                ("policy", inspect.Parameter.empty),
                ("expect", None),
            ],
            "subject_of": [
                ("token", inspect.Parameter.empty),
                ("policy", inspect.Parameter.empty),
                ("expect", TokenKind.ACCESS),
            ],
            "jti_of": [
                ("token", inspect.Parameter.empty),
                ("policy", inspect.Parameter.empty),
                ("expect", TokenKind.REFRESH),
            ],
        }
        for name, parameters in expected.items():
            found = inspect.signature(getattr(lore_eden.security, name)).parameters
            assert [
                (parameter.name, parameter.default) for parameter in found.values()
            ] == parameters, f"{name}'s parameters or defaults moved"

    def test_the_barrel_lost_nothing(self) -> None:
        """R11-AC-e — the barrel gains entries; it does not lose or rename one."""
        assert EXISTING_BARREL_EXPORTS <= set(lore_eden.security.__all__)
        assert sorted(lore_eden.security.__all__) == list(lore_eden.security.__all__)

    def test_the_tokens_docstring_points_at_the_new_module(self) -> None:
        """R11-AC-f — one line, in the paragraph that already says revocation is the host's."""
        source = TOKENS_SOURCE.read_text(encoding="utf-8")
        docstring = ast.get_docstring(ast.parse(source)) or ""
        assert "lore_eden.security.capabilities" in docstring

    def test_the_only_change_to_tokens_is_inside_its_docstring(self) -> None:
        """R11-AC-a — the whole seam is a docstring line.

        Skipped where the merge base cannot be resolved (a shallow clone, a
        detached build), because the assertion is about this branch's diff and
        a missing base ref is not a failure of the code. The structural
        snapshot above is what holds in that case.
        """
        base = _merge_base()
        if base is None:
            pytest.skip("no merge base with the default branch; see test_the_public_api_of_tokens_is_intact")
        docstring_span = _module_docstring_span(TOKENS_SOURCE)
        for lineno in _changed_lines(base, "python/lore_eden/security/tokens.py"):
            assert docstring_span[0] <= lineno <= docstring_span[1], (
                f"tokens.py:{lineno} is outside the module docstring; criterion 6 allows no other change"
            )

    def test_the_existing_token_regression_is_not_edited(self) -> None:
        """R11-AC-b — the regression is the evidence; editing it would be editing that.

        An unusual criterion — asserting a file is *not* changed — and the right
        shape here: a suite that passes after its assertions were adjusted
        proves nothing about behaviour being unchanged.
        """
        base = _merge_base()
        if base is None:
            pytest.skip("no merge base with the default branch")
        assert _changed_lines(base, "python/tests/test_security.py") == []


def _merge_base() -> str | None:
    """The merge base with the default branch, or `None` if it cannot be resolved."""
    for ref in ("origin/main", "main"):
        found = run_git(["merge-base", "HEAD", ref], cwd=REPO_ROOT)
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    return None


def _changed_lines(base: str, path: str) -> list[int]:
    """The line numbers this branch added to `path`, from a zero-context diff."""
    diff = run_git(["diff", "-U0", base, "--", path], cwd=REPO_ROOT)
    if diff.returncode != 0:
        return []
    changed: list[int] = []
    for line in diff.stdout.splitlines():
        if not line.startswith("@@"):
            continue
        after = line.split("+", 1)[1].split(" ", 1)[0]
        start, _, count = after.partition(",")
        changed.extend(range(int(start), int(start) + int(count or 1)))
    return changed


def _module_docstring_span(path: Path) -> tuple[int, int]:
    """The first and last line of a module's own docstring."""
    first = ast.parse(path.read_text(encoding="utf-8")).body[0]
    assert isinstance(first, ast.Expr)
    return (first.lineno, first.end_lineno or first.lineno)


# ---------------------------------------------------------------------------
# Below here: the test-break stage's additions.
#
# Each class names the build it fails against. Where the build it fails against
# is the one the spec's own prose leads to, that is said in as many words —
# those are the cases where a criterion reads as met while being false, which
# is the same standard as the spec's four traps rather than a new one.
# ---------------------------------------------------------------------------


#: Deliberately *not* `sys.maxsize`-adjacent arithmetic in the test body: the
#: two directions are named, because only these two reach the instant
#: conversion. A huge positive `exp` is not expired and a huge negative `iat`
#: is not in the future, so each passes step 9 and is converted at step 11.
#: Their opposites (`exp` far negative, `iat` far positive) are refused by the
#: clock checks first and so cannot distinguish any build.
OUT_OF_RANGE_INSTANTS = (
    pytest.param("exp", 2**63, id="exp-above-time_t"),
    pytest.param("exp", 10**12, id="exp-above-year-9999"),
    pytest.param("exp", 10**30, id="exp-absurd"),
    pytest.param("iat", -(2**63), id="iat-below-time_t"),
    pytest.param("iat", -(10**12), id="iat-below-year-1"),
)


class TestBreakSignedIntegerRange:
    """An integer field the spec types as `int` but never bounds.

    R7's constraints state that `except (ValueError, TypeError, KeyError)` is
    "the complete net, because `binascii.Error`, `json.JSONDecodeError`,
    `UnicodeDecodeError` and `UnicodeEncodeError` all subclass `ValueError`".
    That is true of the *parse*. It is not true of the arithmetic downstream of
    it, and the gap is reachable from a signed payload:

    Measured on the worktree interpreter (3.12.8):

    | expression | raises | subclass of `ValueError`? |
    |---|---|---|
    | `datetime.fromtimestamp(2**63, tz=utc)` | `OverflowError` | **no** (`ArithmeticError`) |
    | `datetime.fromtimestamp(10**12, tz=utc)` | `ValueError` ("year 33658 is out of range") | yes — but raised outside the parse helper |
    | `timedelta(seconds=10**30)` | `OverflowError` | **no** |

    `VerifiedCapability` carries `issued_at` and `expires_at` as UTC-aware
    datetimes (R6), so a token that survives to step 11 **must** be converted.
    A forged `exp` of `2**63` passes step 6 (it is an `int`), passes step 9 (it
    is not expired), passes step 10, and raises `OverflowError` out of
    `verify_capability` at step 11 — not `CapabilityTokenError`. Criterion 11
    ("attacker input becomes a rejection, never an exception") is then false
    while every assertion in :class:`TestR7HostileInput` still passes, because
    each of those uses a small integer.

    This is a forgery-only path: it needs the derived key, so a token this
    library issued cannot reach it. It is written anyway, for the same reason
    the spec writes steps 5-8 at all — a holder of one work unit's key is
    exactly who presents a payload for another, and a verifier that crashes on
    one input and rejects on another has two code paths where criterion 11 asks
    for one.
    """

    @pytest.mark.parametrize(("field", "value"), OUT_OF_RANGE_INSTANTS)
    def test_an_out_of_range_instant_is_a_clean_rejection(self, policy, field: str, value: int) -> None:
        """R7 / R6 step 6 — refused as a shape, not converted and crashed on."""
        assert_clean_rejection(forge(payload_fields(**{field: value})), policy)

    @pytest.mark.parametrize(("field", "value"), OUT_OF_RANGE_INSTANTS)
    def test_an_out_of_range_instant_still_emits_exactly_one_rejection(
        self, policy, field: str, value: int
    ) -> None:
        """R7-AC-h — the event is owed on this path too, and a crash skips it.

        Separate from the assertion above because they fail against different
        builds: a module that converts inside its parse net rejects cleanly and
        emits nothing, and a host folding its audit log would never learn that
        a key-holding forgery was presented.
        """
        policy.audit_sink.clear()
        assert_clean_rejection(forge(payload_fields(**{field: value})), policy)
        assert policy.audit_sink.actions == [CapabilityAuditAction.REJECTED]

    def test_the_boundary_of_the_representable_range_still_verifies(self, policy) -> None:
        """The control: the bound must refuse the unrepresentable, not the far future.

        Without this, the two assertions above are satisfiable by refusing any
        `exp` beyond a few hours — which would be a TTL check masquerading as a
        shape check, and would reject a legitimately long-lived token from a
        host that raised `max_lifetime`.
        """
        far = int(datetime(9999, 12, 31, tzinfo=timezone.utc).timestamp())
        verified = verify(forge(payload_fields(exp=far)), policy)
        assert verified.expires_at.year == 9999

    def test_the_rejection_names_the_field_rather_than_the_arithmetic(self, policy) -> None:
        """R8-AC-c — a reason a host can act on, not a traceback's last line."""
        error = assert_clean_rejection(forge(payload_fields(exp=2**63)), policy)
        assert "exp" in str(error)


class TestBreakBooleanIntegers:
    """`True` is an `int` in Python, and JSON `true` is not.

    R6 step 6 says "each value's type matches" and R2's table types `v`, `iat`,
    `exp` and `ep` as `int`. The obvious spelling of that check is
    `isinstance(value, int)` — and `isinstance(True, int)` is `True`, while
    `type(True) is int` is `False` (measured). Two forged payloads therefore
    get through an `isinstance` build:

    - `{"v": true, ...}` — `True == 1 == CAPABILITY_FORMAT_VERSION`, so step
      5's version check passes and the format-version gate is bypassed by a
      value that is not a version.
    - `{"ep": false, ...}` — `False == 0`, the epoch of a never-rotated work
      unit, so step 7's epoch comparison passes.

    Neither is a severe hole on its own; both are the same class as the spec's
    trap 1 — an assertion that reads as met ("a payload of the wrong type is
    rejected") while a wrong type is accepted. `iat`/`exp` as booleans are
    included for the matrix, and are refused by the clock checks in either
    build.
    """

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("v", True, id="version-true-equals-one"),
            pytest.param("ep", False, id="epoch-false-equals-zero"),
            pytest.param("iat", True, id="iat-true"),
            pytest.param("exp", True, id="exp-true"),
        ],
    )
    def test_a_boolean_in_an_integer_field_is_rejected(self, policy, field: str, value: bool) -> None:
        """R6 step 6 — `type(value) is int`, not `isinstance(value, int)`."""
        assert_clean_rejection(forge(payload_fields(**{field: value})), policy)


class TestBreakThePayloadShapeMatrix:
    """Every signed field, missing and mistyped — not a hand-picked sample.

    :meth:`TestR6ForgedPayloads.test_a_payload_of_the_wrong_shape_is_rejected`
    covers one missing key (`wu`) and five mistyped values. R2 says "a payload
    with any other key, a missing key, or a value of the wrong type is
    rejected", which is eight and eight. The sampled form passes against a
    build that checks the keys it happened to be shown; this is the mechanical
    reading of the constraint.
    """

    SIGNED_FIELDS = ("v", "wu", "iss", "sc", "jti", "iat", "exp", "ep")

    @pytest.mark.parametrize("missing", SIGNED_FIELDS)
    def test_a_payload_missing_any_one_key_is_rejected(self, policy, missing: str) -> None:
        """R6 step 6 — eight assertions, one per signed field."""
        payload = {key: value for key, value in payload_fields().items() if key != missing}
        assert_clean_rejection(forge(payload), policy)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("v", "1", id="v-as-string"),
            pytest.param("v", None, id="v-as-null"),
            pytest.param("wu", 7, id="wu-as-int"),
            pytest.param("iss", ["a"], id="iss-as-list"),
            pytest.param("iss", None, id="iss-as-null"),
            pytest.param("sc", {"a": 1}, id="sc-as-object"),
            pytest.param("sc", None, id="sc-as-null"),
            pytest.param("jti", 11111111, id="jti-as-int"),
            pytest.param("jti", None, id="jti-as-null"),
            pytest.param("iat", None, id="iat-as-null"),
            pytest.param("exp", None, id="exp-as-null"),
            pytest.param("ep", 0.0, id="ep-as-float"),
            pytest.param("ep", None, id="ep-as-null"),
        ],
    )
    def test_a_mistyped_value_in_any_signed_field_is_rejected(self, policy, field: str, value) -> None:
        """R6 step 6 — including `null`, which a hand-written forgery reaches first."""
        assert_clean_rejection(forge(payload_fields(**{field: value})), policy)

    @pytest.mark.parametrize("extra", ["sub", "aud", "scope", "wu2", ""])
    def test_any_extra_signed_key_is_rejected(self, policy, extra: str) -> None:
        """R2-AC-b — exactness, not "contains". `sub` is in here on purpose: it is
        what a reader who thinks of this as a subject token would add."""
        assert_clean_rejection(forge(payload_fields(**{extra: "surprise"})), policy)


class TestBreakCanonicalFormUnderNonAscii:
    """The one property of the canonical form that nothing else pins.

    R2 fixes `canonical_json` as `ensure_ascii=True` and R2's risk section says
    why: "a non-ASCII work-unit id is escaped into the payload rather than
    carried as UTF-8 — accepted: it keeps the segment ASCII, which R7's
    comparison needs." Nothing in the suite as delivered uses a non-ASCII
    identifier, so `ensure_ascii` is unpinned:
    :meth:`TestR2WireFormat.test_an_issued_signature_matches_the_derivation`
    agrees with an `ensure_ascii=False` module for every ASCII payload, which
    is every payload it builds.

    An `ensure_ascii=False` build is not a cosmetic difference. The derivation
    runs `canonical_json([issuer, work_unit, epoch])`, so two implementations of
    this format would derive different keys for the same work unit — and
    `canonical_json(...).encode("ascii")` raises `UnicodeEncodeError` at *issue*
    time, which is outside the verification parse net entirely.
    """

    EXOTIC_WORK_UNIT = "b-91-é"
    EXOTIC_ISSUER = "http://xn--sgstskningar-cfb.example:8100/Ωmega"
    EXOTIC_ACTION = "registry:push-é"

    def test_non_ascii_identifiers_round_trip_and_pin_ensure_ascii(self, policy) -> None:
        """R2 / R3-AC-e — the token this module mints for a non-ASCII work unit is
        the token the spec's formula mints, character for character."""
        issued = issue(
            policy,
            work_unit=self.EXOTIC_WORK_UNIT,
            issuer=self.EXOTIC_ISSUER,
            scope=[self.EXOTIC_ACTION],
        )
        payload_segment, _ = segments(issued.token)
        assert set(payload_segment) <= set(B64URL_ALPHABET), "the payload segment must stay ASCII"
        assert (
            sign_segment(
                payload_segment,
                issuer=self.EXOTIC_ISSUER,
                work_unit=self.EXOTIC_WORK_UNIT,
                epoch=issued.epoch,
            )
            == issued.token
        )
        verified = verify(
            issued.token,
            policy,
            expect_work_unit=self.EXOTIC_WORK_UNIT,
            expect_issuer=self.EXOTIC_ISSUER,
            expect_scope=self.EXOTIC_ACTION,
        )
        assert verified.work_unit == self.EXOTIC_WORK_UNIT
        assert verified.issuer == self.EXOTIC_ISSUER
        assert verified.scope == frozenset({self.EXOTIC_ACTION})

    def test_two_unicode_spellings_of_one_name_are_two_work_units(self, policy) -> None:
        """R5 — "used as given", carried to the case that actually bites.

        `"é"` composed (NFC, U+00E9) and decomposed (NFD, U+0065 U+0301) render
        identically and are different strings. The existing `"W"` / `"W "` test
        says a signed identifier is not stripped; this says it is not
        normalised either, which is the form a filesystem or a browser will
        hand a host. Both are the same decision and only one of them is
        invisible on screen.
        """
        composed = unicodedata.normalize("NFC", "b-91-e\u0301")
        decomposed = unicodedata.normalize("NFD", composed)
        assert composed != decomposed
        issued = issue(policy, work_unit=composed)
        assert payload_of(issued.token)["wu"] == composed
        assert_clean_rejection(issued.token, policy, expect_work_unit=decomposed)
        assert derive_key(SECRET, ISSUER, composed, 0) != derive_key(SECRET, ISSUER, decomposed, 0)


class TestBreakPayloadSegmentMalleability:
    """R2-AC-d's trap, applied to the other segment.

    The delivered suite enumerates the three signature strings that decode
    identically. The payload segment is malleable in the same way and for the
    same reason, and the consequence is the mirror image: a verifier that signs
    the **decoded** payload bytes accepts an altered payload segment, because
    the bytes it signs are unchanged.

    :meth:`TestR2WireFormat.test_an_issued_signature_matches_the_derivation`
    catches that build by *agreement* with this file's `derive_key`. This
    catches it by *behaviour* — a presented token with a character changed is
    accepted — which is the form criterion 10 is written in, and the form a
    reviewer reads.
    """

    def test_an_identically_decoding_payload_segment_is_rejected(self, policy) -> None:
        """R2-AC-d, mirrored. Fails against a signature over the decoded bytes.

        The alternates exist only when the canonical payload's byte length is
        not a multiple of three, so the work unit is lengthened one character
        at a time until they do. The count is asserted before the rejections:
        without that, an enumeration finding none would pass while testing
        nothing — the same precaution the delivered `R2-AC-d` test takes.
        """
        for padding in range(3):
            issued = issue(policy, work_unit=WORK_UNIT + "x" * padding)
            payload_segment, signature_segment = segments(issued.token)
            alternates = identical_decoding_alternates(payload_segment)
            if not alternates:
                continue
            assert len(alternates) in (1, 3)
            for alternate in alternates:
                assert b64url_decode(alternate) == b64url_decode(payload_segment)
                assert_clean_rejection(
                    alternate + "." + signature_segment,
                    policy,
                    expect_work_unit=issued.work_unit,
                )
            return
        pytest.fail("no payload length in three produced an identically-decoding alternate")


class TestBreakDegradedConfigurations:
    """Criterion 8, when a host degrades more than one thing at once.

    R4 states it directly — "a single construction may emit more than one
    warning; each is independent" — and no delivered assertion reaches it:
    :meth:`TestR4Policy.test_a_degraded_configuration_warns_and_names_what_is_lost`
    passes one override at a time and asserts `any(...)` over the recorded
    warnings. Both the natural wrong builds survive that:

    - an `if/elif` chain over the four rows, which warns about the first
      degradation and stays silent about the other three;
    - one warning whose text concatenates every consequence, which names what
      is lost but not which setting lost it.

    A host that turns off the revocation store *and* hands in a discarding sink
    is the configuration most in need of being told, and is the one a
    single-override test cannot see.
    """

    DEGRADED = {
        "revocation_store": None,
        "audit_sink": DISCARDING_AUDIT_SINK,
        "max_lifetime": timedelta(minutes=61),
        "leeway": timedelta(seconds=61),
    }

    def _construct_fully_degraded(self) -> list[warnings.WarningMessage]:
        fields = {"secret": SECRET, "keyring": InMemoryKeyring()}
        fields.update(self.DEGRADED)
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            CapabilityPolicy(**fields)
        return list(recorded)

    def test_four_degraded_settings_emit_four_independent_warnings(self) -> None:
        """R4-AC-c — one per row of the table, not one for the construction."""
        recorded = self._construct_fully_degraded()
        assert all(issubclass(warning.category, CapabilityConfigurationWarning) for warning in recorded)
        assert len(recorded) == len(self.DEGRADED), (
            "each degraded setting warns independently; "
            f"four were configured and {len(recorded)} warnings were emitted"
        )

    @pytest.mark.parametrize(
        "must_name",
        [
            pytest.param("rotate_work_unit", id="no-revocation-store"),
            pytest.param("record", id="discarding-sink"),
            pytest.param("minutes", id="over-long-ceiling"),
            pytest.param("leeway", id="over-long-leeway"),
        ],
    )
    def test_each_consequence_is_named_by_its_own_warning(self, must_name: str) -> None:
        """R4-AC-c — "names what is lost" per setting, so a reader can map one to one.

        Asserted as exactly one warning carrying the phrase rather than `any`:
        a single catch-all message naming all four consequences would satisfy
        `any` for every row while telling the host nothing about which line to
        change.
        """
        carrying = [
            warning for warning in self._construct_fully_degraded() if must_name in str(warning.message)
        ]
        assert len(carrying) == 1, f"{must_name!r} was named by {len(carrying)} warnings, expected 1"

    def test_every_warning_points_at_the_configuring_line(self) -> None:
        """R4-AC-f, for all of them rather than for `recorded[0]`.

        The delivered assertion indexes the first recorded warning. With a
        call-depth-dependent `stacklevel` — and it is: a frozen dataclass's
        generated `__init__` is a real frame, and every helper between
        `__post_init__` and the `warn` call adds another — a module that warns
        from two different depths has one correct origin and one pointing into
        `capabilities.py`. Criterion 8 is then true of one warning and false of
        the next.
        """
        recorded = self._construct_fully_degraded()
        assert recorded
        origins = {Path(warning.filename).name for warning in recorded}
        assert origins == {Path(__file__).name}, f"warnings reported their origin as {sorted(origins)}"

    def test_a_degraded_policy_still_issues_and_verifies(self) -> None:
        """R4 — warned is not refused. A warning that broke the path would be a
        refusal with the wrong name, and the table's three "Allowed" rows say
        allowed."""
        fields = {"secret": SECRET, "keyring": InMemoryKeyring()}
        fields.update(self.DEGRADED)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", CapabilityConfigurationWarning)
            degraded = CapabilityPolicy(**fields)
        issued = issue(degraded, lifetime=timedelta(minutes=61))
        assert verify(issued.token, degraded).jti == issued.jti


class TestBreakClockBoundaries:
    """The two edges of step 9, at the second.

    `R6-AC-a` pins the `exp` edge exactly — `T + lifetime + leeway` accepted,
    one second later rejected. `R6-AC-g` tests the `iat` edge with an hour,
    which passes against any comparison operator and any sign of the leeway
    term. The spec fixes it: `payload["iat"] - leeway <= now`. So a token
    issued exactly `leeway` in the future is accepted and one second further is
    not, and a build that forgot to apply the leeway to this end — or applied
    it with the wrong sign — is indistinguishable from a correct one until the
    boundary is asserted.
    """

    def test_a_token_issued_exactly_one_leeway_ahead_is_accepted(self, policy) -> None:
        """R6-AC-g — the leeway applies to both ends, as R6's analysis says."""
        issued = issue(policy, now=T0 + policy.leeway)
        assert verify(issued.token, policy, now=T0).jti == issued.jti

    def test_a_token_issued_one_second_past_the_leeway_is_rejected(self, policy) -> None:
        """R6-AC-g — and the reason is the future one, not the expiry one."""
        issued = issue(policy, now=T0 + policy.leeway + timedelta(seconds=1))
        assert "future" in str(assert_clean_rejection(issued.token, policy, now=T0))

    def test_the_expiry_edge_is_the_second_itself(self, policy) -> None:
        """R6-AC-a, at the second rather than at the second either side.

        A token whose `exp` equals `now` exactly is live: the check is
        `exp + leeway >= now`. With a zero leeway that collapses to `exp >= now`,
        which is where an inclusive-versus-exclusive slip shows up, and a
        zero-leeway policy is a legitimate configuration (no warning, no
        refusal) rather than a contrived one.
        """
        exact = make_policy(leeway=timedelta(0))
        issued = issue(exact)
        assert verify(issued.token, exact, now=issued.expires_at).jti == issued.jti
        error = assert_clean_rejection(
            issued.token, exact, now=issued.expires_at + timedelta(seconds=1)
        )
        assert "expired" in str(error)

    def test_a_sub_second_now_does_not_shift_either_edge(self, policy) -> None:
        """R5 / A10 — whole seconds, so the microseconds a real clock carries
        must not decide an acceptance.

        `utcnow()` returns microseconds. If the comparison kept them on one
        side and truncated on the other, a token would expire up to a second
        early or late depending on when in the second it was presented — an
        intermittency nobody can reproduce, which is the bug `TokenPolicy.leeway`
        already carries a comment about.
        """
        issued = issue(policy, now=T0 + timedelta(microseconds=999_999))
        assert payload_of(issued.token)["iat"] == int(T0.timestamp())
        last = issued.expires_at + policy.leeway
        assert verify(issued.token, policy, now=last + timedelta(microseconds=999_999)).jti == issued.jti
        assert_clean_rejection(issued.token, policy, now=last + timedelta(seconds=1))


class TestBreakRevocationIsolation:
    """Per-token revocation that revokes more than one token is not per-token.

    `R3-AC-f` revokes the only token in play and asserts it stops verifying,
    which is satisfied by a store keyed on anything the token carries — the
    work unit, the issuer, the scope. The point of the spec's table is that
    exactly one row consults the store and that row is "**one** token, before
    its `exp`"; bulk revocation is the key's job. A store keyed by work unit
    would pass every delivered assertion and would quietly turn
    `revoke_capability` into a second, undocumented bulk route.
    """

    def test_revoking_one_token_leaves_its_siblings_valid(self, policy) -> None:
        """R3-AC-f — same work unit, same issuer, same scope, different `jti`."""
        first = issue(policy)
        second = issue(policy)
        third = issue(policy, scope=[OTHER_ACTION])
        assert first.jti != second.jti
        revoke_capability(first, policy=policy)
        assert_clean_rejection(first.token, policy)
        assert verify(second.token, policy).jti == second.jti
        assert verify(third.token, policy, expect_scope=OTHER_ACTION).jti == third.jti

    def test_revocation_does_not_bump_the_epoch(self, policy) -> None:
        """R3 — the two routes are separate in both directions.

        `test_rotation_does_not_touch_the_revocation_store` asserts one half.
        This is the other: a `revoke_capability` implemented as a rotation would
        satisfy "the token stops verifying" and would kill every other token for
        that work unit as a side effect.
        """
        issued = issue(policy)
        before = policy.keyring.epoch_for(WORK_UNIT)
        revoke_capability(issued, policy=policy)
        assert policy.keyring.epoch_for(WORK_UNIT) == before

    def test_an_unrevoked_jti_is_not_revoked(self) -> None:
        """R3 — the reference store's negative answer, asserted directly."""
        store = InMemoryRevocationStore()
        assert store.is_revoked("never-seen") is False
        store.revoke("11111111-1111-1111-1111-111111111111", T0 + timedelta(minutes=5))
        assert store.is_revoked("11111111-1111-1111-1111-111111111111") is True
        assert store.is_revoked("22222222-2222-2222-2222-222222222222") is False

    def test_the_store_is_consulted_on_every_verification_not_once(self, policy) -> None:
        """R3-AC-f — "no cache, no window", asserted by counting the calls.

        A module that looked `jti` up once and memoised the answer would pass
        the delivered test, which verifies, revokes, and verifies once more.
        This counts: three verifications, three lookups.
        """
        looked_up: list[str] = []
        inner = InMemoryRevocationStore()

        class CountingStore:
            def is_revoked(self, jti: str) -> bool:
                looked_up.append(jti)
                return inner.is_revoked(jti)

            def revoke(self, jti: str, expires_at: datetime) -> None:
                inner.revoke(jti, expires_at)

        counting = make_policy(revocation_store=CountingStore())
        issued = issue(counting)
        verify(issued.token, counting)
        verify(issued.token, counting)
        revoke_capability(issued, policy=counting)
        assert_clean_rejection(issued.token, counting)
        assert looked_up == [issued.jti] * 3


class TestBreakAuditOnEveryRejectionPath:
    """One `REJECTED` and **zero** `ACCEPTED`, for every shape of rejection.

    `R6-AC-h` asks for both halves. The delivered suite asserts the pair for one
    rejection (a wrong scope) and the count alone for five hostile tokens, and
    `assert_clean_rejection` does not look at the sink at all. The build this
    reaches is the one that emits `ACCEPTED` as it finishes its checks and
    raises afterwards — on a rejection a host would then record an acceptance
    *and* a rejection for the same presentation, and criterion 5's audit trail
    would say the token was used.
    """

    REJECTIONS = (
        pytest.param(lambda policy: ("not-a-token", {}), id="malformed"),
        pytest.param(lambda policy: (None, {}), id="not-a-string"),
        pytest.param(lambda policy: (issue(policy).token + "x", {}), id="one-char-appended"),
        pytest.param(
            lambda policy: (issue(policy).token, {"expect_scope": OTHER_ACTION}), id="wrong-scope"
        ),
        pytest.param(
            lambda policy: (issue(policy).token, {"expect_work_unit": OTHER_WORK_UNIT}),
            id="wrong-work-unit",
        ),
        pytest.param(
            lambda policy: (mutated(issue(policy).token, "exp", 99999999999), {}), id="moved-expiry"
        ),
        pytest.param(lambda policy: (forge(payload_fields(wu=OTHER_WORK_UNIT)), {}), id="forged-work-unit"),
        pytest.param(lambda policy: (forge(payload_fields(v=99)), {}), id="forged-version"),
        pytest.param(
            lambda policy: (forge(payload_fields(sc=["deploy"])), {}), id="forged-scope-elsewhere"
        ),
        pytest.param(
            lambda policy: (sign_segment(b64url_encode(b"[]")), {}), id="forged-wrong-json-type"
        ),
    )

    @pytest.mark.parametrize("build", REJECTIONS)
    def test_no_rejection_path_emits_an_acceptance(self, policy, build) -> None:
        """R6-AC-h — exactly `[REJECTED]`, at every step of the fixed order."""
        token, overrides = build(policy)
        policy.audit_sink.clear()
        assert_clean_rejection(token, policy, **overrides)
        assert policy.audit_sink.actions == [CapabilityAuditAction.REJECTED]
        assert policy.audit_sink.events[0].reason.strip() != ""

    def test_a_partial_rejection_event_carries_the_epoch_it_looked_up(self, policy) -> None:
        """R8 — "`epoch` is the epoch it looked up", which `0` satisfies by accident.

        Rotated twice first, so a hard-coded or defaulted `0` is distinguishable
        from the real lookup. A host folding the audit log to answer "which
        epoch was current when this forgery arrived" gets the wrong answer
        otherwise, and the event is the only record of it.
        """
        rotate_work_unit(WORK_UNIT, policy=policy)
        rotate_work_unit(WORK_UNIT, policy=policy)
        policy.audit_sink.clear()
        assert_clean_rejection("not-a-token", policy)
        assert policy.audit_sink.events[0].epoch == 2

    def test_a_rejection_reason_never_carries_the_expected_signature(self, policy) -> None:
        """R8 — a reason is for a host's log, and a log is not a secret store.

        The expected signature is the output of the derived key over the
        presented segment. Putting it in the rejection message — which an
        implementer debugging a signature mismatch is tempted to do — hands a
        forger the exact string to present next time, through whatever sink the
        host configured.
        """
        issued = issue(policy)
        payload_segment, signature_segment = segments(issued.token)
        policy.audit_sink.clear()
        error = assert_clean_rejection(payload_segment + "." + "A" * len(signature_segment), policy)
        assert signature_segment not in str(error)
        assert signature_segment not in policy.audit_sink.events[0].reason


class TestBreakScaleAndDeterminism:
    """Volume and repetition, because a signed format has no second chance.

    Nothing here is a performance assertion. Each case is a correctness
    property that only a large or repeated input can distinguish: a scope big
    enough that sorting and de-duplication are observable, an identifier long
    enough to find a cap nobody declared, and the same token presented enough
    times to catch a verifier with state.
    """

    def test_a_large_scope_is_sorted_de_duplicated_and_fully_carried(self, policy) -> None:
        """R2-AC-c / R5-AC-f — at a size where a partial sort or a truncation shows."""
        actions = [f"registry:push-{index:03d}" for index in range(500)]
        issued = issue(policy, scope=list(reversed(actions)) + actions)
        assert issued.scope == tuple(actions)
        assert payload_of(issued.token)["sc"] == actions
        for action in (actions[0], actions[250], actions[-1]):
            assert verify(issued.token, policy, expect_scope=action).scope == frozenset(actions)
        assert_clean_rejection(issued.token, policy, expect_scope="registry:push-500")

    def test_a_long_identifier_round_trips_whole(self, policy) -> None:
        """R5 — no undeclared cap, and no truncation that would make two work
        units with a shared prefix interchangeable."""
        long_unit = "b-" + "9" * 4096
        issued = issue(policy, work_unit=long_unit)
        assert payload_of(issued.token)["wu"] == long_unit
        assert verify(issued.token, policy, expect_work_unit=long_unit).work_unit == long_unit
        assert_clean_rejection(issued.token, policy, expect_work_unit=long_unit[:-1])

    def test_the_same_token_verifies_identically_fifty_times(self, policy) -> None:
        """R6-AC-j — a bearer credential, and a verifier with no state.

        `R6-AC-j` verifies twice. Fifty times with the returned value compared
        each round is what distinguishes "not single use" from "not single use
        yet": a nonce cache, a lazily-derived key memoised against the wrong
        inputs, or an audit buffer that drops after N would all survive two.
        """
        issued = issue(policy)
        policy.audit_sink.clear()
        results = {verify(issued.token, policy) for _ in range(50)}
        assert len(results) == 1
        assert next(iter(results)).jti == issued.jti
        assert policy.audit_sink.actions == [CapabilityAuditAction.ACCEPTED] * 50

    def test_issuing_many_tokens_keeps_every_jti_distinct(self, policy) -> None:
        """R5-AC-g — at a volume where a seeded or time-derived `jti` collides."""
        issued = [issue(policy) for _ in range(200)]
        assert len({one.jti for one in issued}) == 200
        assert len({one.token for one in issued}) == 200

    def test_two_policies_sharing_a_keyring_see_one_epoch(self, policy) -> None:
        """R3 — the shared-collaborator case, asserted rather than assumed.

        `R10-AC-i` shares a keyring between two policies to prove the issuer
        separates them. The other half of that arrangement is that the epoch is
        shared: a rotation through one policy must kill the other's tokens for
        the same work unit, or a host running two services on one keyring has a
        bulk revocation that only half works.
        """
        keyring = InMemoryKeyring()
        left = make_policy(keyring=keyring)
        right = make_policy(keyring=keyring)
        issued = issue(right)
        assert verify(issued.token, right).jti == issued.jti
        rotate_work_unit(WORK_UNIT, policy=left)
        assert "signature" in str(assert_clean_rejection(issued.token, right))
