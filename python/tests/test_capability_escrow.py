"""The secret escrow beside the capability token — the suite the spec asks for.

Spec: artifact `2b3ff42b-ad93-4090-9104-35169bedca5c` on
`lor-shared-groundwork-162`, R1-R13, with corrections C1-C4 on the ticket
description. Every test names the acceptance criterion it closes (`C1-a` and the
like) in its docstring, so a reviewer can walk the twelve criteria against this
file.

Four properties of this file are deliberate and load-bearing.

**No clock is patched, frozen or mocked.** `deposit_secret`, `redeem_secret` and
`sweep_escrow` all take `now` as a defaulted keyword parameter, as
`capabilities.py` does, so every case is a pure-function call with the instant
passed in. The two concurrency tests are the only ones that start a thread, and
neither of them reads a clock.

**The store is reached only through its own protocol.** Nothing here indexes a
dict inside `InMemoryEscrowStore`. "Is the record still there?" is asked as
`store.take(key, decide)` with a `decide` that records whether it was called at
all and returns `LEAVE`, and "is the store empty?" is asked as
`store.sweep(FAR_FUTURE)`. A test that reached into `_records` would pass against
a store that no other implementation could satisfy, which is the opposite of what
a `Protocol` is for.

**Two readings this suite had to settle, both recorded as checkpoints on the
ticket rather than decided quietly.**

*The walker treats `HeldSecret` as an opaque leaf.* Criterion 1 asks that the
sentinel be absent from a recursive walk of `Redemption`, and criterion 2 asks
that the bytes exist in exactly one object — which is the `HeldSecret` that
`Redemption.secret` points at. Taken literally together they cannot both hold: a
walker that opens every `__slots__` it meets finds the sentinel in the one place
the design puts it. So the walker stops at `HeldSecret` and records `str()` of it,
the redacted text, which is the same boundary `json.dumps(..., default=str)`
draws. The exemption is by **type identity**, not by "slots are not traversed":
:class:`_LeakySlots` is a `__slots__` class holding the sentinel as a plain `str`
and the walker must find it (:meth:`test_the_walker_opens_a_slots_class_that_is_not_a_held_secret`).

*`dataclasses.asdict` over a redeemed `Redemption` raises `TypeError`.* Measured
on CPython 3.11.15: `asdict` deep-copies every leaf that is not a dataclass, a
mapping or a sequence, and `HeldSecret.__reduce__` refuses — so the serialisation
is refused outright rather than, as criterion 2's wording expects, "leaving the
`HeldSecret` intact". That is strictly stronger (no serialisation is produced at
all, so none can leak), and it is what this suite asserts. The "leaves it intact"
reading is reachable only by letting `deepcopy` succeed, which criterion 2's own
next clause forbids. Both halves are pinned, so a later change that relaxes
`__reduce__` to get a prettier `asdict` turns the suite red at the clause that
says why.

**The mutants are declared here, not left to trust.** `_ReturnsBeforeDeleting`
(criterion 4) and `_LeakyStandIn` / `_LeakySlots` (criterion 1) are the stores and
objects this suite must reject, and each has a test asserting it *is* rejected.
A negative control is the difference between a walker that finds nothing and a
walker that walks nothing.
"""

from __future__ import annotations

import ast
import base64
import copy
import dataclasses
import inspect
import json
import pickle
import re
import threading
import warnings
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

import lore_eden.security
import pytest
from lore_eden.git import run_git
from lore_eden.security import capabilities
from lore_eden.security.capabilities import (
    CAPABILITY_NON_SCOPE,
    CapabilityAuditEvent,
    CapabilityConfigurationWarning,
    CapabilityPolicy,
    InMemoryKeyring,
    InMemoryRevocationStore,
    IssuedCapability,
    NonClaim,
    VerifiedCapability,
    issue_capability,
    rotate_work_unit,
    verify_capability,
)
from lore_eden.security.escrow import (
    ESCROW_NON_SCOPE,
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
    deposit_secret,
    redeem_secret,
    sweep_escrow,
)
from test_capability_tokens import PUBLIC_SURFACE

REPO_ROOT = Path(__file__).resolve().parents[2]
ESCROW_SOURCE = Path(inspect.getsourcefile(deposit_secret)).resolve()
CAPABILITIES_SOURCE = Path(inspect.getsourcefile(issue_capability)).resolve()
AUTHORITY_SUITE = Path(__file__).resolve().parent / "test_capability_authority.py"
SECURITY_INIT = REPO_ROOT / "python" / "lore_eden" / "security" / "__init__.py"
PYTHON_README = REPO_ROOT / "python" / "README.md"

#: 38 bytes, over `MIN_HMAC_SECRET_BYTES`. A literal rather than
#: `secrets.token_urlsafe` so a failure is reproducible from this file alone.
SECRET = "escrow-suite-signing-secret-0123456789"

#: One instant, named, passed to every call. Nothing here reads the wall clock.
T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

#: Past every expiry in this file, for "is the store empty?" asked through
#: `sweep` — the only emptiness question the protocol can answer.
FAR_FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)

WORK_UNIT = "b-91"
OTHER_WORK_UNIT = "b-92"
ISSUER = "http://127.0.0.1:8100"
ACTION = "registry:push"
OTHER_ACTION = "registry:delete"

#: The one value criterion 1 hunts for. High-entropy and single-purpose: it must
#: not be a substring of any identifier, action, issuer or message in this file,
#: or an absence assertion could pass because the walker found the wrong thing.
ESCROW_SENTINEL = "escrow-sentinel-4f3a9c1e7b0d52864ae1f9c3d70b8a25"

#: How long the probe thread is given to *fail* to finish (criterion 4). The
#: asymmetry is what makes the number safe in the direction that matters: against
#: an unlocked store the probe completes in microseconds, so `is_alive()` is False
#: and the test fails correctly; against a locked one the probe cannot finish until
#: the outer `take` returns, so it is alive however long this is. The only false
#: *pass* would need the probe thread never to be scheduled at all, which
#: `started.wait()` below rules out before the clock starts.
PROBE_BLOCKED_SECONDS = 0.25

#: Generous, and only ever reached on a failure.
PROBE_JOIN_SECONDS = 10.0

#: Criterion 3's floor. Each round is a fresh deposit and two threads.
CONTENDED_ROUNDS = 50


class RecordingCapabilitySink:
    """A capability `AuditSink` that keeps what it was handed.

    A real callable rather than a mock: every assertion in this file is about the
    events the library emitted, never about how it called a double.
    """

    def __init__(self) -> None:
        self.events: list[CapabilityAuditEvent] = []

    def __call__(self, event: CapabilityAuditEvent) -> None:
        self.events.append(event)


class RecordingEscrowSink:
    """An `EscrowAuditSink` that keeps what it was handed, and can be cleared."""

    def __init__(self) -> None:
        self.events: list[EscrowAuditEvent] = []
        self._guard = threading.Lock()

    def __call__(self, event: EscrowAuditEvent) -> None:
        with self._guard:
            self.events.append(event)

    @property
    def actions(self) -> list[EscrowAuditAction]:
        return [event.action for event in self.events]

    def of(self, action: EscrowAuditAction) -> list[EscrowAuditEvent]:
        return [event for event in self.events if event.action is action]

    def clear(self) -> None:
        self.events.clear()


@dataclasses.dataclass(frozen=True)
class Bench:
    """One host's whole configuration: both policies over one keyring.

    One keyring, deliberately: the deposit's epoch and the token's epoch have to
    come from the same place or `rotate_work_unit` would drop neither.
    """

    capability: CapabilityPolicy
    escrow: EscrowPolicy
    capability_sink: RecordingCapabilitySink
    escrow_sink: RecordingEscrowSink
    keyring: InMemoryKeyring
    store: InMemoryEscrowStore


def bench(**escrow_overrides) -> Bench:
    """A fully specified pair of policies, with configuration warnings suppressed.

    Suppressed because every test here is about the escrow, not about
    `CapabilityPolicy`'s warnings — those are asserted in
    `test_capability_tokens.py`, which constructs directly.
    """
    keyring = InMemoryKeyring()
    capability_sink = RecordingCapabilitySink()
    escrow_sink = RecordingEscrowSink()
    store = escrow_overrides.pop("store", None) or InMemoryEscrowStore()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CapabilityConfigurationWarning)
        capability_policy = CapabilityPolicy(
            secret=SECRET,
            keyring=keyring,
            audit_sink=capability_sink,
            revocation_store=InMemoryRevocationStore(),
        )
    fields = {
        "store": store,
        "keyring": keyring,
        "audit_sink": escrow_sink,
    }
    fields.update(escrow_overrides)
    return Bench(
        capability=capability_policy,
        escrow=EscrowPolicy(**fields),
        capability_sink=capability_sink,
        escrow_sink=escrow_sink,
        keyring=keyring,
        store=store,
    )


@pytest.fixture
def host() -> Bench:
    return bench()


def issue(host: Bench, **overrides) -> IssuedCapability:
    """`issue_capability` with this suite's defaults and a fixed `now`."""
    call = {
        "work_unit": WORK_UNIT,
        "scope": [ACTION],
        "issuer": ISSUER,
        "policy": host.capability,
        "now": T0,
    }
    call.update(overrides)
    return issue_capability(**call)


def verify(host: Bench, token: str, **overrides) -> VerifiedCapability:
    """`verify_capability` with this suite's defaults and a fixed `now`."""
    call = {
        "expect_work_unit": WORK_UNIT,
        "expect_scope": ACTION,
        "expect_issuer": ISSUER,
        "policy": host.capability,
        "now": T0,
    }
    call.update(overrides)
    return verify_capability(token, **call)


#: Which of `authorised`'s keyword arguments belong to which call. Split
#: explicitly because `now` belongs to **both**: a token issued at one instant
#: and verified at another is a different test from either.
_ISSUE_KEYS = frozenset({"work_unit", "scope", "issuer", "lifetime"})
_VERIFY_KEYS = frozenset({"expect_work_unit", "expect_scope", "expect_issuer"})


def authorised(host: Bench, **overrides) -> VerifiedCapability:
    """A token issued and verified in one step, for the common case.

    `scope` goes to the issue call and `expect_scope` to the verify call, so a
    test that narrows one without the other gets a rejection rather than a
    silently different token.
    """
    unknown = set(overrides) - _ISSUE_KEYS - _VERIFY_KEYS - {"now", "verify_now"}
    assert not unknown, f"authorised() does not know where to put {sorted(unknown)}"
    moment = overrides.get("now", T0)
    issued = issue(
        host,
        now=moment,
        **{key: value for key, value in overrides.items() if key in _ISSUE_KEYS},
    )
    return verify(
        host,
        issued.token,
        now=overrides.get("verify_now", moment),
        **{key: value for key, value in overrides.items() if key in _VERIFY_KEYS},
    )


def deposit(host: Bench, **overrides) -> DepositReceipt:
    """`deposit_secret` with this suite's defaults and a fixed `now`."""
    call = {
        "secret": ESCROW_SENTINEL,
        "work_unit": WORK_UNIT,
        "issuer": ISSUER,
        "required_action": ACTION,
        "policy": host.escrow,
        "now": T0,
    }
    call.update(overrides)
    return deposit_secret(**call)


def key_of(receipt: DepositReceipt) -> EscrowKey:
    """The store key for a receipt — everything in it is on the receipt."""
    return EscrowKey(
        issuer=receipt.issuer,
        work_unit=receipt.work_unit,
        epoch=receipt.epoch,
        deposit_id=receipt.deposit_id,
    )


def peek(store: EscrowStore, key: EscrowKey) -> EscrowRecord | None:
    """Is the record still there? Asked through the protocol, changing nothing.

    `decide` returning `LEAVE` makes `take` return `None` whether or not a record
    was found, so the answer is whether `decide` was *called* — which is the only
    presence question an `EscrowStore` is obliged to be able to answer.
    """
    seen: list[EscrowRecord] = []

    def decide(record: EscrowRecord) -> TakeDecision:
        seen.append(record)
        return TakeDecision.LEAVE

    store.take(key, decide)
    return seen[0] if seen else None


def assert_store_is_empty(store: EscrowStore) -> None:
    """Nothing is stored. `sweep` past every expiry returns every record there is."""
    assert store.sweep(FAR_FUTURE) == ()


@dataclasses.dataclass(frozen=True)
class _LeakyStandIn:
    """The mandatory negative control for criterion 1.

    A frozen dataclass holding the secret the way the real types must not: as a
    plain `str`. Both of criterion 1's paths must **find** the sentinel in this,
    or they are not searching and every absence assertion in this file is vacuous.
    """

    label: str
    secret: str


class _LeakySlots:
    """A `__slots__` class that is not a `HeldSecret`, holding the sentinel plainly.

    This is what keeps the walker's `HeldSecret` exemption honest. The exemption
    is by type identity; if it were "slots are not traversed" this object would
    hide a secret from the walker, and criterion 1 would be satisfied by a walker
    that cannot see into the very shape `HeldSecret` uses.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value


class _ReturnsBeforeDeleting:
    """The store criterion 4 must reject: it hands the record back, *then* deletes.

    The delete still happens — just not before the return. Written to defer it to
    the next `put` or `sweep` rather than to race it, so the window is wide and
    the defect is deterministic: a real store with this bug loses the race
    sometimes, and this one loses it always. That is what makes the invariant
    check's rejection a fact rather than a flake.
    """

    def __init__(self) -> None:
        self._records: dict[EscrowKey, EscrowRecord] = {}
        self._pending: list[EscrowKey] = []

    def _apply_pending(self) -> None:
        for key in self._pending:
            self._records.pop(key, None)
        self._pending.clear()

    def put(self, key: EscrowKey, record: EscrowRecord) -> None:
        self._apply_pending()
        self._records[key] = record

    def take(self, key: EscrowKey, decide) -> EscrowRecord | None:
        record = self._records.get(key)
        if record is None:
            return None
        decision = decide(record)
        if decision is TakeDecision.LEAVE:
            return None
        # The whole defect: the removal is queued behind the return.
        self._pending.append(key)
        return record if decision is TakeDecision.TAKE else None

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        self._apply_pending()
        expired = [record for record in self._records.values() if record.expires_at <= now]
        for record in expired:
            self._records.pop(record.key, None)
        return tuple(expired)


class _CountingStore:
    """A store that counts the `take` calls reaching it, and delegates the rest.

    For "no store read at all" (criterion 7), which is an assertion about a call
    that must not happen and so cannot be made from the store's contents.
    """

    def __init__(self, inner: EscrowStore) -> None:
        self.inner = inner
        self.takes = 0

    def put(self, key: EscrowKey, record: EscrowRecord) -> None:
        self.inner.put(key, record)

    def take(self, key: EscrowKey, decide) -> EscrowRecord | None:
        self.takes += 1
        return self.inner.take(key, decide)

    def sweep(self, now: datetime) -> tuple[EscrowRecord, ...]:
        return self.inner.sweep(now)


def serves_at_most_once(store: EscrowStore) -> int:
    """How many secrets this store lets out of **one** deposit. The invariant check.

    Two sequential redemptions of one deposit, counted by how many came back with
    a secret. A store honouring the protocol's contract answers 1; one that
    returns the record before deleting it answers 2, which is the defect with a
    number on it. Sequential and so deterministic — the concurrent form is
    criterion 3's job, and it cannot tell these two stores apart on CPython.
    """
    host = bench(store=store)
    receipt = deposit(host)
    served = 0
    for _ in range(2):
        redemption = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        if redemption.secret is not None:
            served += 1
    return served


def b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def json_text(value: object) -> str:
    """Criterion 1's path (a): `dataclasses.asdict` then `json.dumps(default=str)`.

    The exact path the context stage proved leaks a dataclass `HeldSecret`
    (`{"secret": {"_value": "..."}}`), so it is the path that has to be run rather
    than a tidier one.
    """
    return json.dumps(dataclasses.asdict(value), default=str, sort_keys=True)


#: Values the walker stops at without looking inside them. A number, a flag and
#: an instant carry no text of their own, and walking a `datetime` would add a
#: noise leaf to every comparison.
WALKER_TERMINAL_TYPES = (int, float, bool, datetime, timedelta)


def terminal_text(value: object) -> list[str] | None:
    """The text a terminal value contributes, or `None` if it is not terminal.

    `HeldSecret` is the one **declared boundary** — see this module's docstring.
    It contributes `str()` of itself, the redacted text, which is exactly what
    `json.dumps(..., default=str)` would write. The exemption is by type
    identity, and `_LeakySlots` asserts it cannot widen into "slots are not
    traversed".

    `bytes` leaves are decoded with `surrogateescape` rather than skipped: a
    secret that reached a `bytes` field would otherwise be invisible to a text
    search.
    """
    if type(value) is str:
        return [value]
    if type(value) is bytes:
        return [value.decode("utf-8", "surrogateescape")]
    if type(value) is HeldSecret:
        return [str(value)]
    if value is None or type(value) in WALKER_TERMINAL_TYPES:
        return []
    return None


def attribute_values(value: object) -> list[object]:
    """Everything held in `__slots__` — the whole MRO's — and in `__dict__`.

    Both, because a class may have either or neither, and the shape this suite
    cares most about (a `__slots__` class holding one private field) has no
    `__dict__` at all.
    """
    found: list[object] = []
    for klass in type(value).__mro__:
        for slot in getattr(klass, "__slots__", ()):
            if hasattr(value, slot):
                found.append(getattr(value, slot))
    found.extend(getattr(value, "__dict__", {}).values())
    return found


def members_of(value: object) -> list[object]:
    """Everything reachable one step from a non-terminal value."""
    if isinstance(value, Enum):
        return [value.value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return [getattr(value, field.name) for field in dataclasses.fields(value)]
    if isinstance(value, Mapping):
        return [part for item in value.items() for part in item]
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return attribute_values(value)


def string_leaves(value: object, seen: set[int] | None = None) -> list[str]:
    """Criterion 1's path (b): every `str`/`bytes` leaf reachable from `value`.

    Through dataclass fields, mappings, sequences, `__dict__` and `__slots__`, so
    an object that happens to defeat `asdict` is still covered. `seen` guards a
    cycle rather than a repeated value: the same string reached twice is still a
    leaf worth reporting the first time.

    Split across four functions because the complexity gate (`C901`, max 10)
    counts the branches, not because any of them is useful alone.
    """
    seen = set() if seen is None else seen
    terminal = terminal_text(value)
    if terminal is not None:
        return terminal
    if id(value) in seen:
        return []
    seen.add(id(value))
    leaves: list[str] = []
    for member in members_of(value):
        leaves.extend(string_leaves(member, seen))
    return leaves


def walker_finds(value: object, needle: str) -> bool:
    return any(needle in leaf for leaf in string_leaves(value))


def escrow_tree() -> ast.Module:
    return ast.parse(ESCROW_SOURCE.read_text(encoding="utf-8"))


def capabilities_tree() -> ast.Module:
    return ast.parse(CAPABILITIES_SOURCE.read_text(encoding="utf-8"))


def function_named(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} is not defined in the module under test")


def imported_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """(modules imported, names imported from them), at any nesting depth.

    Walked over the whole tree rather than `tree.body`: a lazy import inside a
    function passes a top-level scan, which is the weakness
    `test_capability_tokens.py` already names.
    """
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module)
            names.update(alias.name for alias in node.names)
    return modules, names


def branch_base() -> str | None:
    """The commit this branch started from, or `None` if it cannot be resolved.

    The same resolution `test_capability_authority.py:_branch_base` uses, and for
    the same reason: a worktree's local `main` is routinely hundreds of commits
    behind, so a merge base makes every file this ticket builds on read as added.
    Reimplemented rather than imported — importing a private name from another
    suite would couple the two files' internals.
    """
    found = run_git(["log", "--format=%H%x09%s", "-200", "HEAD"], cwd=REPO_ROOT)
    if found.returncode != 0:
        return None
    for line in found.stdout.splitlines():
        sha, _, subject = line.partition("\t")
        if subject.startswith("Land "):
            return sha
    return None


class TestCriterion1TheSentinelAppearsNowhere:
    """Criterion 1 — a deposited secret's bytes appear in no agent-observable state.

    The set is enumerated by R9 rather than discovered, because this library has
    no agent-observable state *type*: it hands a host values. What is in the set,
    and what is excluded with its reason, is the first thing a reviewer should
    dispute.

    **Excluded, each for a stated reason:**

    `CapabilityPolicy` — host-side configuration, never handed to an agent, and it
    holds the *signing* secret as a plain `str` (`capabilities.py:389`). Walking it
    would fail this criterion on the policy's own secret, which is a different
    secret and a different criterion.

    `EscrowPolicy` — host-side configuration. It holds no secret at all, and it is
    still not something an agent observes.

    `EscrowStore` / `InMemoryEscrowStore` / `EscrowRecord` / `EscrowKey` — **the
    side channel itself**. The whole claim is that the secret lives here and
    nowhere else; asserting its absence from the channel would be asserting the
    primitive does not work.

    `HeldSecret.reveal()` — the one sanctioned way out, and the negative control
    below asserts it returns exactly the sentinel.
    """

    @pytest.fixture
    def run(self, host: Bench) -> dict:
        """One full deposit → issue → verify → redeem, with everything it emitted."""
        receipt = deposit(host)
        issued = issue(host)
        verified = verify(host, issued.token)
        redemption = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        assert redemption.outcome is RedemptionOutcome.REDEEMED
        return {
            "receipt": receipt,
            "issued": issued,
            "verified": verified,
            "redemption": redemption,
            "capability_events": list(host.capability_sink.events),
            "escrow_events": list(host.escrow_sink.events),
        }

    def test_the_token_string_and_every_decoded_segment_are_clean(self, run: dict) -> None:
        """C1-a — the token, and a base64url decode of each `.`-separated segment.

        The decode is the half a test written only against the token string would
        miss: a leak into the signed payload arrives base64-encoded, so the
        verbatim sentinel is not in the token text while being in the token.
        """
        token = run["issued"].token
        assert ESCROW_SENTINEL not in token
        segments = token.split(".")
        assert len(segments) == 2, "the format is two segments; this test decodes each"
        for segment in segments:
            decoded = b64url_decode(segment)
            assert ESCROW_SENTINEL.encode("utf-8") not in decoded
            assert ESCROW_SENTINEL not in decoded.decode("utf-8", "surrogateescape")

    @pytest.mark.parametrize(
        "name",
        ["issued", "verified", "receipt", "redemption"],
        ids=["IssuedCapability", "VerifiedCapability", "DepositReceipt", "Redemption"],
    )
    def test_the_walker_finds_no_sentinel_in_the_handed_over_objects(
        self, run: dict, name: str
    ) -> None:
        """C1-b — path (b), the recursive walker, over each object a holder gets."""
        assert not walker_finds(run[name], ESCROW_SENTINEL)

    @pytest.mark.parametrize(
        "name",
        ["issued", "verified", "receipt"],
        ids=["IssuedCapability", "VerifiedCapability", "DepositReceipt"],
    )
    def test_asdict_and_json_dumps_find_no_sentinel(self, run: dict, name: str) -> None:
        """C1-c — path (a), over the dataclasses that carry no `HeldSecret`.

        `Redemption` is the one object this path cannot be run over, and the next
        test is why.
        """
        assert ESCROW_SENTINEL not in json_text(run[name])

    def test_asdict_over_a_redeemed_redemption_refuses_rather_than_serialising(
        self, run: dict
    ) -> None:
        """C1-c, C2-d — the serialisation is refused outright, not redacted.

        `dataclasses.asdict` deep-copies every leaf that is not a dataclass, a
        mapping or a sequence, and `HeldSecret.__reduce__` raises — so no dict is
        produced at all. Criterion 2's wording expects `asdict` to "leave the
        `HeldSecret` intact"; that reading needs `deepcopy` to succeed, which
        criterion 2's own next clause forbids. Refusal is the stronger of the two
        and it is what this suite pins. See this module's docstring.
        """
        with pytest.raises(TypeError):
            dataclasses.asdict(run["redemption"])
        # And the refusal itself says nothing about the value.
        with pytest.raises(TypeError) as error:
            dataclasses.asdict(run["redemption"])
        assert ESCROW_SENTINEL not in str(error.value)

    def test_asdict_over_a_refused_redemption_runs_and_is_clean(self, host: Bench) -> None:
        """C1-c — the `Redemption` with no secret goes down path (a) in full."""
        refused = redeem_secret(authorised(host), "no-such-deposit", policy=host.escrow, now=T0)
        assert refused.secret is None
        assert ESCROW_SENTINEL not in json_text(refused)

    def test_every_capability_audit_event_is_clean_on_both_paths(self, run: dict) -> None:
        """C1-d — every `CapabilityAuditEvent` the run emitted."""
        assert run["capability_events"], "the run emitted no capability events to check"
        for event in run["capability_events"]:
            assert ESCROW_SENTINEL not in json_text(event)
            assert not walker_finds(event, ESCROW_SENTINEL)

    def test_every_escrow_audit_event_is_clean_on_both_paths(self, run: dict) -> None:
        """C1-e — every `EscrowAuditEvent` the run emitted, DEPOSITED included.

        The `DEPOSITED` event is the one with the best excuse to carry the value —
        it is the only event emitted by the call that was *handed* the secret — so
        it is the one worth naming.
        """
        actions = [event.action for event in run["escrow_events"]]
        assert EscrowAuditAction.DEPOSITED in actions
        assert EscrowAuditAction.REDEEMED in actions
        for event in run["escrow_events"]:
            assert ESCROW_SENTINEL not in json_text(event)
            assert not walker_finds(event, ESCROW_SENTINEL)

    def test_repr_and_str_of_every_object_in_the_set_are_clean(self, run: dict) -> None:
        """C1-f — `repr()` and `str()` of each. A repr is somewhere."""
        subjects = [run["issued"], run["verified"], run["receipt"], run["redemption"]]
        subjects.extend(run["capability_events"])
        subjects.extend(run["escrow_events"])
        for subject in subjects:
            assert ESCROW_SENTINEL not in repr(subject)
            assert ESCROW_SENTINEL not in str(subject)
            assert ESCROW_SENTINEL not in f"{subject}"

    def test_the_negative_control_finds_the_sentinel_on_both_paths(self) -> None:
        """C1-g — the mandatory control: a walker that walks nothing passes vacuously.

        The same two paths over a deliberately leaky frozen dataclass **must**
        find the sentinel. Without this test, deleting the body of
        `string_leaves` would leave criterion 1 green.
        """
        leaky = _LeakyStandIn(label="the control", secret=ESCROW_SENTINEL)
        assert ESCROW_SENTINEL in json_text(leaky)
        assert walker_finds(leaky, ESCROW_SENTINEL)
        assert HeldSecret(ESCROW_SENTINEL).reveal() == ESCROW_SENTINEL

    def test_the_negative_control_is_found_when_nested_the_way_a_record_nests(self) -> None:
        """C1-g — the control inside a dataclass, a mapping and a sequence.

        The real objects nest: a `Redemption` holds its secret one field down, and
        an audit event's fields sit inside tuples. A walker that found a top-level
        field and nothing else would pass the test above.
        """
        leaky = _LeakyStandIn(label="nested", secret=ESCROW_SENTINEL)
        assert walker_finds({"a": [("b", leaky)]}, ESCROW_SENTINEL)
        assert walker_finds(frozenset({ESCROW_SENTINEL}), ESCROW_SENTINEL)

    def test_the_walker_opens_a_slots_class_that_is_not_a_held_secret(self) -> None:
        """C1-g — the `HeldSecret` exemption is by type identity, not by shape.

        If the walker skipped `__slots__` in general, the one shape the design
        actually uses to hold a secret would be the one shape the walker cannot
        see into, and criterion 1 would be green for the wrong reason.
        """
        assert walker_finds(_LeakySlots(ESCROW_SENTINEL), ESCROW_SENTINEL)
        assert not walker_finds(HeldSecret(ESCROW_SENTINEL), ESCROW_SENTINEL)
        assert string_leaves(HeldSecret(ESCROW_SENTINEL)) == ["<HeldSecret redacted>"]

    def test_the_sentinel_is_not_a_substring_of_anything_else_this_suite_uses(self) -> None:
        """C1 — the sentinel is single-purpose, so a hit is never a false one."""
        for value in (SECRET, WORK_UNIT, OTHER_WORK_UNIT, ISSUER, ACTION, OTHER_ACTION):
            assert ESCROW_SENTINEL not in value
            assert value not in ESCROW_SENTINEL


class TestCriterion2TheBytesLiveInExactlyOneObject:
    """Criterion 2 — one object holds the bytes, and it can neither print nor serialise them."""

    def test_held_secret_is_not_a_dataclass_and_must_never_become_one(self) -> None:
        """C2-a — the trap the context stage measured.

        `dataclasses.asdict` recurses into a dataclass-typed field and bypasses
        `__repr__` entirely, so a frozen-dataclass `HeldSecret` serialises to
        `{'secret': {'_value': '<the secret>'}}` while `repr()` still reads
        `<HeldSecret redacted>` — a correct redaction that protects nothing. This
        is asserted rather than left to a comment because a tidy-up that gave
        every neighbour's decorator to `HeldSecret` would be the easiest
        regression in this ticket.
        """
        assert not dataclasses.is_dataclass(HeldSecret)
        assert not dataclasses.is_dataclass(HeldSecret(ESCROW_SENTINEL))

    def test_repr_and_str_both_redact(self) -> None:
        """C2-b — both, and `format` with them, since `f"{held}"` reaches `__str__`."""
        held = HeldSecret(ESCROW_SENTINEL)
        assert ESCROW_SENTINEL not in repr(held)
        assert ESCROW_SENTINEL not in str(held)
        assert ESCROW_SENTINEL not in f"{held}"
        assert ESCROW_SENTINEL not in format(held, "")
        assert "redacted" in repr(held)

    def test_pickle_and_deepcopy_both_raise_type_error(self) -> None:
        """C2-c — a pickled secret is a serialisation nobody audited.

        A deep copy is a second copy nothing tracks, and `copy.deepcopy` reaches
        `__reduce__` through `__reduce_ex__`, so one refusal covers both. Copying
        the *containing* `Redemption` is refused for the same reason.
        """
        held = HeldSecret(ESCROW_SENTINEL)
        with pytest.raises(TypeError):
            pickle.dumps(held)
        with pytest.raises(TypeError):
            copy.deepcopy(held)
        with pytest.raises(TypeError):
            copy.copy(held)
        with pytest.raises(TypeError):
            copy.deepcopy(Redemption(RedemptionOutcome.REDEEMED, "d-1", held))

    def test_no_refusal_message_from_held_secret_echoes_the_value(self) -> None:
        """C2 — the refusals are the other serialisation path. None of them talks."""
        held = HeldSecret(ESCROW_SENTINEL)
        for call in (lambda: pickle.dumps(held), lambda: copy.deepcopy(held)):
            with pytest.raises(TypeError) as error:
                call()
            assert ESCROW_SENTINEL not in str(error.value)

    def test_held_secret_defines_no_value_comparing_equality(self) -> None:
        """C2-e — `held == "guess"` must not be an oracle.

        Identity equality only, which is why no constant-time compare is needed:
        nothing in this module ever compares two secrets.
        """
        assert HeldSecret.__eq__ is object.__eq__
        held = HeldSecret(ESCROW_SENTINEL)
        assert held != HeldSecret(ESCROW_SENTINEL)
        assert held == held
        assert held != ESCROW_SENTINEL

    def test_reveal_is_the_only_path_that_returns_the_value(self) -> None:
        """C2-f — one named way out, so `grep -rn "\\.reveal()"` enumerates every use."""
        held = HeldSecret(ESCROW_SENTINEL)
        assert held.reveal() == ESCROW_SENTINEL
        returning = [
            name
            for name in dir(held)
            if not name.startswith("__") and callable(getattr(held, name, None))
        ]
        assert returning == ["reveal"]

    def test_the_escrow_record_holds_a_held_secret_and_not_a_string(self, host: Bench) -> None:
        """C2-g — the record never reaches a holder, and still cannot print.

        If a later change stored a plain `str` here, criterion 1 would still pass
        — the public types would be clean — and the guarantee would have degraded
        to "the types we test are clean". So the field's runtime type is asserted.
        """
        receipt = deposit(host)
        record = peek(host.store, key_of(receipt))
        assert record is not None
        assert type(record.secret) is HeldSecret
        assert record.secret.reveal() == ESCROW_SENTINEL
        assert ESCROW_SENTINEL not in repr(record)
        assert not walker_finds(record, ESCROW_SENTINEL)

    def test_the_redeemed_secret_is_a_held_secret_carrying_the_value(self, host: Bench) -> None:
        """C2 — the holder gets the value, through `reveal` and nothing else."""
        receipt = deposit(host)
        redemption = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert type(redemption.secret) is HeldSecret
        assert redemption.secret.reveal() == ESCROW_SENTINEL

    @pytest.mark.parametrize(
        "value",
        [None, 0, b"bytes-are-not-a-str", ["a"], "", "   ", "\t\n"],
        ids=["none", "int", "bytes", "list", "empty", "spaces", "whitespace"],
    )
    def test_held_secret_refuses_a_value_it_could_not_hold(self, value: object) -> None:
        """C2, C5 — the same predicate `validate_identifier` enforces, value-free."""
        with pytest.raises(ValueError) as error:
            HeldSecret(value)
        assert repr(value) not in str(error.value)


class TestCriterion3TwoRedemptionsOneSuccess:
    """Criterion 3 — two redemptions, unordered, yield one success and one not-found.

    The shape is `tests/test_capacity_two_hosts.py:210-262` copied in full: a
    `threading.Barrier`, a lock-guarded results list, and a `failures` list so a
    worker's exception is **reported rather than swallowed**. Conserved
    quantities only. Which thread won is never asserted — that was asserted once
    in the precedent and it flaked on a loaded machine.
    """

    @staticmethod
    def contended_round(host: Bench) -> tuple[list[Redemption], list[BaseException]]:
        """One fresh deposit, two threads released together, everything they returned."""
        receipt = deposit(host)
        host.escrow_sink.clear()
        results: list[Redemption] = []
        failures: list[BaseException] = []
        guard = threading.Lock()
        barrier = threading.Barrier(2)

        def worker() -> None:
            try:
                verified = authorised(host)
                barrier.wait(timeout=60)
                answer = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
                with guard:
                    results.append(answer)
            except BaseException as exc:  # noqa: BLE001 - reported, not swallowed
                with guard:
                    failures.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)
        assert not any(thread.is_alive() for thread in threads)
        return results, failures

    def test_fifty_rounds_each_serve_the_secret_exactly_once(self, host: Bench) -> None:
        """C3-a/b/c — one `redeemed`, one `not_found`, one secret, over 50 rounds.

        Repeated over a fresh deposit because a single lucky interleaving proves
        nothing. Each round asserts only conserved quantities: the multiset of
        outcomes, how many secrets came out, and that the one that did is the
        deposited one.
        """
        for round_number in range(CONTENDED_ROUNDS):
            results, failures = self.contended_round(host)
            assert not failures, f"round {round_number}: a raise, not an answer: {failures}"
            assert len(results) == 2
            assert sorted(answer.outcome.value for answer in results) == [
                "not_found",
                "redeemed",
            ], f"round {round_number}: {[answer.outcome for answer in results]}"
            served = [answer for answer in results if answer.secret is not None]
            assert len(served) == 1, f"round {round_number}: {len(served)} secrets came out"
            assert served[0].secret.reveal() == ESCROW_SENTINEL
            assert served[0].outcome is RedemptionOutcome.REDEEMED

    def test_a_contended_round_emits_exactly_one_redeemed_and_one_refusal(
        self, host: Bench
    ) -> None:
        """C3-d — exactly two escrow events, and the refusal's reason is the deposit's.

        The refused thread must be told what every other missing deposit is told:
        `NO_SUCH_DEPOSIT`. A distinguishable "somebody else got there first" is an
        oracle, and it is also not true from where the library stands — by the
        time it looked, there was no deposit.
        """
        results, failures = self.contended_round(host)
        assert not failures
        assert len(results) == 2
        redeemed = host.escrow_sink.of(EscrowAuditAction.REDEEMED)
        refused = host.escrow_sink.of(EscrowAuditAction.REFUSED)
        assert len(host.escrow_sink.events) == 2, host.escrow_sink.actions
        assert len(redeemed) == 1
        assert len(refused) == 1
        assert refused[0].reason is EscrowRefusalReason.NO_SUCH_DEPOSIT
        assert redeemed[0].deposit_id == refused[0].deposit_id

    def test_the_two_thread_shape_alone_cannot_tell_the_stores_apart(self) -> None:
        """C3/C4 — why criterion 3 is not the ordering proof, asserted rather than said.

        `dict.pop` is a single atomic bytecode under CPython's GIL, so the two
        threads above come out right against a store holding no lock at all. The
        invariant check is what separates a correct store from
        `_ReturnsBeforeDeleting`, and criterion 4's probe is what proves the
        ordering. This test exists so that a reader who deletes the lock sees a
        failure that names the reason rather than a suite that stays green.
        """
        assert serves_at_most_once(InMemoryEscrowStore()) == 1
        assert serves_at_most_once(_ReturnsBeforeDeleting()) == 2


class TestCriterion4TheDeleteHappensInsideTheHold:
    """Criterion 4 — the delete is on success, strictly before the return, without timing."""

    def test_a_probe_launched_inside_decide_is_still_blocked_on_the_hold(self) -> None:
        """C4-a — read then decide then delete then return is not interleavable.

        A second thread calls `take` on the same key from *inside* the first
        `decide`. It must be found still alive — blocked on the store's hold —
        which is a positive assertion about blocking rather than a sleep. The
        probe signals that it has started before the clock starts, so the only
        false pass this could have (the probe never scheduled) is ruled out.
        """
        store = InMemoryEscrowStore()
        host = bench(store=store)
        receipt = deposit(host)
        key = key_of(receipt)
        started = threading.Event()
        answer: dict[str, object] = {}
        probes: list[threading.Thread] = []

        def probe() -> None:
            started.set()
            answer["taken"] = store.take(key, lambda record: TakeDecision.TAKE)

        def decide(record: EscrowRecord) -> TakeDecision:
            thread = threading.Thread(target=probe)
            probes.append(thread)
            thread.start()
            assert started.wait(timeout=PROBE_JOIN_SECONDS), "the probe thread never ran"
            thread.join(timeout=PROBE_BLOCKED_SECONDS)
            assert thread.is_alive(), (
                "the probe completed while the first take still held the record: "
                "read, decide, delete and return are interleavable, so two "
                "redemptions can both be served"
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
        assert "taken" in answer, "the probe never returned from take"
        assert answer["taken"] is None, (
            "the probe was handed the record after the first take returned it: "
            "the delete happened after the return, not before it"
        )

    def test_the_invariant_check_rejects_a_store_that_returns_before_deleting(self) -> None:
        """C4-b — the mutant is declared here and asserted to be rejected.

        `serves_at_most_once` is the invariant check. Against the reference store
        it answers 1; against `_ReturnsBeforeDeleting` it answers 2, which is two
        secrets out of one deposit. Asserted both ways so the check cannot be the
        kind that passes everything.
        """
        assert serves_at_most_once(InMemoryEscrowStore()) == 1
        assert serves_at_most_once(_ReturnsBeforeDeleting()) == 2

    def test_a_second_sequential_redemption_is_not_found(self, host: Bench) -> None:
        """C4 — the delete is real, in the plainest form: spend it twice."""
        receipt = deposit(host)
        first = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        second = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert first.outcome is RedemptionOutcome.REDEEMED
        assert second.outcome is RedemptionOutcome.NOT_FOUND
        assert second.secret is None
        assert peek(host.store, key_of(receipt)) is None

    def test_an_out_of_scope_refusal_leaves_the_deposit_redeemable(self, host: Bench) -> None:
        """C4-c — a refusal must not consume somebody else's deposit.

        This is the defect correction C2 exists to make unreachable: a
        predicate-free `take` has to delete the record before it can read
        `required_action` off it, so every out-of-scope refusal would spend a
        deposit that was fine. The record stays, and a correctly scoped token
        then spends it.
        """
        receipt = deposit(host)
        wrong_scope = authorised(host, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION)
        refused = redeem_secret(wrong_scope, receipt.deposit_id, policy=host.escrow, now=T0)

        assert refused.outcome is RedemptionOutcome.UNAUTHORISED
        assert refused.secret is None
        assert peek(host.store, key_of(receipt)) is not None

        later = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert later.outcome is RedemptionOutcome.REDEEMED
        assert later.secret.reveal() == ESCROW_SENTINEL

    def test_many_out_of_scope_refusals_still_leave_one_redemption(self, host: Bench) -> None:
        """C4-c — the leak is cumulative, so the refusal count is too."""
        receipt = deposit(host)
        wrong_scope = authorised(host, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION)
        for _ in range(5):
            answer = redeem_secret(wrong_scope, receipt.deposit_id, policy=host.escrow, now=T0)
            assert answer.outcome is RedemptionOutcome.UNAUTHORISED
        spent = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert spent.outcome is RedemptionOutcome.REDEEMED

    def test_the_decide_callback_runs_before_the_record_is_removed(self, host: Bench) -> None:
        """C4-a — `decide` is handed the record, which it could not be after a delete.

        The protocol's contract in one assertion: the callback sees the whole
        record — including `required_action`, the field the scope decision needs —
        and the record is gone afterwards only if it said `TAKE`.
        """
        receipt = deposit(host)
        key = key_of(receipt)
        seen: list[EscrowRecord] = []

        def decide(record: EscrowRecord) -> TakeDecision:
            seen.append(record)
            return TakeDecision.LEAVE

        assert host.store.take(key, decide) is None
        assert len(seen) == 1
        assert seen[0].required_action == ACTION
        assert peek(host.store, key) is not None

        assert host.store.take(key, lambda record: TakeDecision.TAKE) is not None
        assert peek(host.store, key) is None

    def test_a_decide_that_raises_does_not_consume_the_deposit(self, host: Bench) -> None:
        """C4-b — the delete is on success, so a `decide` that blew up is not one.

        Found by mutation, and worth the test on its own merits. A `take` written
        as *delete first, decide second, put it back if the decision was LEAVE* is
        observationally identical to the correct order under one hold — except
        here: the restore never runs, and a host whose `decide` raised has lost a
        secret it was never told about. The hold must also be released, or the next
        `take` would block forever rather than fail.
        """
        receipt = deposit(host)
        key = key_of(receipt)

        def decide(record: EscrowRecord) -> TakeDecision:
            raise RuntimeError("the host's decision function blew up")

        with pytest.raises(RuntimeError):
            host.store.take(key, decide)

        assert peek(host.store, key) is not None, "the deposit was consumed by a crash"
        taken = host.store.take(key, lambda record: TakeDecision.TAKE)
        assert taken is not None
        assert taken.secret.reveal() == ESCROW_SENTINEL

    def test_a_discard_decision_removes_the_record_and_returns_nothing(self, host: Bench) -> None:
        """C4 — the third decision: gone, and not handed back."""
        receipt = deposit(host)
        key = key_of(receipt)
        assert host.store.take(key, lambda record: TakeDecision.DISCARD) is None
        assert peek(host.store, key) is None

    def test_decide_is_not_called_when_there_is_no_record(self, host: Bench) -> None:
        """C4 — which is how `redeem_secret` tells never-existed from refused."""
        called: list[EscrowRecord] = []

        def decide(record: EscrowRecord) -> TakeDecision:
            called.append(record)
            return TakeDecision.TAKE

        missing = EscrowKey(issuer=ISSUER, work_unit=WORK_UNIT, epoch=0, deposit_id="d-nothing")
        assert host.store.take(missing, decide) is None
        assert called == []


class TestCriterion5ADepositOutsideItsBoundsIsRefused:
    """Criterion 5 — refused, nothing stored, nothing emitted, nothing echoed."""

    def test_a_secret_over_the_byte_ceiling_is_refused_not_truncated(self, host: Bench) -> None:
        """C5-a — the message names the actual length and the constant, not the value.

        `MAX_SECRET_BYTES` is a value-in refusal: this library is handed a `str` it
        already holds, so there is no streaming body to stop reading. That half of
        the prior art is in `ESCROW_NON_SCOPE` non-claim 1.
        """
        oversized = ESCROW_SENTINEL * (MAX_SECRET_BYTES // len(ESCROW_SENTINEL) + 2)
        length = len(oversized.encode("utf-8"))
        assert length > MAX_SECRET_BYTES

        with pytest.raises(ValueError) as error:
            deposit(host, secret=oversized)
        message = str(error.value)
        assert str(length) in message, message
        assert "MAX_SECRET_BYTES" in message or str(MAX_SECRET_BYTES) in message, message
        assert "truncat" in message, f"the refusal must say refused, not truncated: {message}"
        assert ESCROW_SENTINEL not in message
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    def test_a_secret_of_exactly_the_ceiling_is_accepted(self, host: Bench) -> None:
        """C5-a — the boundary is `>`, not `>=`: the constant is a ceiling, not a limit below it."""
        at_the_line = "x" * MAX_SECRET_BYTES
        receipt = deposit(host, secret=at_the_line)
        assert receipt.byte_len == MAX_SECRET_BYTES

    def test_the_ceiling_is_measured_in_bytes_and_not_characters(self, host: Bench) -> None:
        """C5-a — `len(secret)` and `len(secret.encode("utf-8"))` differ outside ASCII.

        A two-byte character counted as one would let a secret twice the ceiling
        through, which is the bug the criterion's own wording
        (`len(secret.encode("utf-8"))`) is written to exclude.
        """
        multibyte = "é" * MAX_SECRET_BYTES
        assert len(multibyte) == MAX_SECRET_BYTES
        assert len(multibyte.encode("utf-8")) > MAX_SECRET_BYTES
        with pytest.raises(ValueError):
            deposit(host, secret=multibyte)
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    @pytest.mark.parametrize(
        "secret",
        [None, 0, b"bytes-are-not-a-str", ["a"], "", "   "],
        ids=["none", "int", "bytes", "list", "empty", "spaces"],
    )
    def test_a_secret_that_is_not_a_non_empty_string_is_refused(
        self, host: Bench, secret: object
    ) -> None:
        """C5-b — the same predicate as an identifier, with a value-free message."""
        with pytest.raises(ValueError):
            deposit(host, secret=secret)
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    def test_a_lifetime_over_the_policy_maximum_is_refused_not_clamped(
        self, host: Bench
    ) -> None:
        """C5-c — a silent clamp hides that the caller asked for a day.

        `_validate_lifetime`'s argument in `capabilities.py`, applied here: the
        bound is the policy's, and a host that configured five minutes never finds
        out somebody wanted twenty-four hours.
        """
        with pytest.raises(ValueError) as error:
            deposit(host, lifetime=timedelta(hours=24))
        assert "max_lifetime" in str(error.value)
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    @pytest.mark.parametrize(
        "lifetime",
        [timedelta(0), timedelta(seconds=-1)],
        ids=["zero", "negative"],
    )
    def test_a_non_positive_lifetime_is_refused(self, host: Bench, lifetime: timedelta) -> None:
        """C5-c — a deposit that is already expired is not a deposit."""
        with pytest.raises(ValueError):
            deposit(host, lifetime=lifetime)
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    @pytest.mark.parametrize(
        "field", ["work_unit", "issuer", "required_action"], ids=["work-unit", "issuer", "action"]
    )
    @pytest.mark.parametrize("value", [None, "", "  ", 0], ids=["none", "empty", "spaces", "int"])
    def test_an_identifier_that_is_not_one_is_refused(
        self, host: Bench, field: str, value: object
    ) -> None:
        """C5 — every identifier goes through the one promoted rule (criterion 10)."""
        with pytest.raises(ValueError) as error:
            deposit(host, **{field: value})
        assert field in str(error.value)
        assert_store_is_empty(host.store)
        assert host.escrow_sink.events == []

    def test_no_refusal_message_escrow_produces_contains_the_sentinel(
        self, host: Bench
    ) -> None:
        """C5-d — swept across every refusal path, including the oversized one.

        The hazard is concrete: an implementer reaching for
        `validate_identifier("secret", secret)` gets a message ending
        `got '<the secret>'`, which is correct for an opaque identifier and wrong
        for a secret. This is the test that catches it.
        """
        oversized = ESCROW_SENTINEL * (MAX_SECRET_BYTES // len(ESCROW_SENTINEL) + 2)
        refusals = [
            lambda: deposit(host, secret=oversized),
            lambda: deposit(host, lifetime=timedelta(days=1)),
            lambda: deposit(host, secret=" "),
            lambda: deposit(host, secret=None),
            lambda: HeldSecret(""),
            lambda: redeem_secret(authorised(host), "", policy=host.escrow, now=T0),
        ]
        for call in refusals:
            with pytest.raises(ValueError) as error:
                call()
            assert ESCROW_SENTINEL not in str(error.value), str(error.value)

    def test_a_deposit_id_is_generated_here_and_not_accepted_from_a_caller(self) -> None:
        """C5 — a caller-supplied id can be guessed or collided.

        `jti` is generated the same way (`capabilities.py:702`). Asserted on the
        signature so the parameter cannot be added back without this failing, and
        every parameter is keyword-only for `issue_capability`'s stated reason.
        """
        parameters = inspect.signature(deposit_secret).parameters
        assert "deposit_id" not in parameters
        for name, parameter in parameters.items():
            assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, name

    def test_two_deposits_of_the_same_secret_get_different_ids(self, host: Bench) -> None:
        """C5 — and so do not collide in the store."""
        first = deposit(host)
        second = deposit(host)
        assert first.deposit_id != second.deposit_id
        assert peek(host.store, key_of(first)) is not None
        assert peek(host.store, key_of(second)) is not None

    def test_the_store_refuses_to_overwrite_an_existing_key(self, host: Bench) -> None:
        """C5 — a silently overwritten deposit is a secret lost with nothing to say so."""
        receipt = deposit(host)
        key = key_of(receipt)
        record = peek(host.store, key)
        assert record is not None
        with pytest.raises(ValueError):
            host.store.put(key, record)

    def test_the_receipt_carries_a_length_and_a_name_and_no_secret(self, host: Bench) -> None:
        """C5 — what the depositor keeps and may hand on."""
        receipt = deposit(host)
        assert receipt.byte_len == len(ESCROW_SENTINEL.encode("utf-8"))
        assert receipt.required_action == ACTION
        assert receipt.work_unit == WORK_UNIT
        assert receipt.issuer == ISSUER
        assert receipt.expires_at == receipt.deposited_at + timedelta(minutes=5)
        assert {field.name for field in dataclasses.fields(DepositReceipt)} == {
            "deposit_id",
            "work_unit",
            "issuer",
            "required_action",
            "epoch",
            "byte_len",
            "deposited_at",
            "expires_at",
        }


class TestCriterion6ADepositDoesNotSurviveARotation:
    """Criterion 6 — `rotate_work_unit` drops every deposit for the work unit.

    This is the whole reason redemption authorises on a `VerifiedCapability`
    rather than on a second redeem key. The signing key is derived per
    `(issuer, work_unit, epoch)`, so a deposit keyed on the same triple is
    invalidated by a rotation for free — the prior art's derived-scope cleanup,
    expressed as the mechanism this repo already had.
    """

    def test_a_fresh_token_after_a_rotation_cannot_redeem_an_earlier_deposit(
        self, host: Bench
    ) -> None:
        """C6-a — the new token is valid, the old deposit is unreachable."""
        receipt = deposit(host)
        assert receipt.epoch == 0

        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)
        host.escrow_sink.clear()

        verified = authorised(host)
        assert verified.epoch == 1, "the token must be minted under the new epoch"

        answer = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
        assert answer.outcome is RedemptionOutcome.NOT_FOUND
        assert answer.secret is None
        assert len(host.escrow_sink.events) == 1
        refused = host.escrow_sink.events[0]
        assert refused.action is EscrowAuditAction.REFUSED
        assert refused.reason is EscrowRefusalReason.NO_SUCH_DEPOSIT

    def test_the_rotation_leaves_the_record_in_the_store_until_a_sweep(
        self, host: Bench
    ) -> None:
        """C6-b — a rotation is not a delete. Nothing in this module reaches into a store.

        Stated in `ESCROW_NON_SCOPE` non-claim 3: an unredeemable record is still
        a record, and it goes when it expires rather than when the epoch moves.
        """
        receipt = deposit(host)
        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)
        redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)

        assert peek(host.store, key_of(receipt)) is not None, "no sweep ran, so it is still here"

        host.escrow_sink.clear()
        assert sweep_escrow(host.escrow, now=receipt.expires_at) == 1
        assert peek(host.store, key_of(receipt)) is None
        assert host.escrow_sink.actions == [EscrowAuditAction.SWEPT]

    def test_a_record_planted_under_a_stale_epoch_is_never_served(self, host: Bench) -> None:
        """C6-c — the key carries the epoch, so a stale record is unreachable by key.

        Planted directly through the store rather than through `deposit_secret`,
        because `deposit_secret` reads the live epoch and so cannot create this
        state. A host whose store survived a rotation can.
        """
        receipt = deposit(host)
        record = peek(host.store, key_of(receipt))
        assert record is not None
        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)

        verified = authorised(host)
        for _ in range(3):
            answer = redeem_secret(verified, receipt.deposit_id, policy=host.escrow, now=T0)
            assert answer.outcome is RedemptionOutcome.NOT_FOUND
            assert answer.secret is None
        assert peek(host.store, key_of(receipt)) is not None

    def test_a_sweep_does_not_remove_a_stale_epoch_record_before_its_expiry(
        self, host: Bench
    ) -> None:
        """C6-c — `ESCROW_NON_SCOPE` non-claim 3's second half, asserted.

        A sweep that guessed the live epoch set would delete live deposits, so it
        guesses nothing: a stale record goes at its expiry like any other.
        """
        receipt = deposit(host)
        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)
        assert sweep_escrow(host.escrow, now=T0) == 0
        assert peek(host.store, key_of(receipt)) is not None
        assert sweep_escrow(host.escrow, now=receipt.expires_at) == 1

    def test_a_deposit_made_after_the_rotation_redeems(self, host: Bench) -> None:
        """C6 — rotation drops the deposits that existed, not the mechanism."""
        rotate_work_unit(WORK_UNIT, policy=host.capability, now=T0)
        receipt = deposit(host)
        assert receipt.epoch == 1
        answer = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert answer.outcome is RedemptionOutcome.REDEEMED
        assert answer.secret.reveal() == ESCROW_SENTINEL

    def test_rotating_another_work_unit_leaves_this_deposit_alone(self, host: Bench) -> None:
        """C6 — the binding is per work unit, which is what makes it a binding."""
        receipt = deposit(host)
        rotate_work_unit(OTHER_WORK_UNIT, policy=host.capability, now=T0)
        answer = redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        assert answer.outcome is RedemptionOutcome.REDEEMED

    def test_a_token_for_another_work_unit_cannot_redeem_this_deposit(self, host: Bench) -> None:
        """C6 — the key is the triple, not the deposit id alone."""
        receipt = deposit(host)
        other = authorised(
            host,
            work_unit=OTHER_WORK_UNIT,
            expect_work_unit=OTHER_WORK_UNIT,
        )
        answer = redeem_secret(other, receipt.deposit_id, policy=host.escrow, now=T0)
        assert answer.outcome is RedemptionOutcome.NOT_FOUND
        assert peek(host.store, key_of(receipt)) is not None


class TestCriterion7OneIndistinguishableAnswer:
    """Criterion 7 — three causes, one answer, and the cause only in the host's audit trail.

    D2: distinguishing never-existed from already-redeemed from expired hands a
    holder an existence oracle. `UNAUTHORISED` is deliberately *not* folded in —
    a holder told `NOT_FOUND` for a scope mismatch retries and escalates against
    a deposit that is fine, and what it learns (that a deposit exists under an id
    the host handed it, for a work unit it already has a token for) is not an
    oracle it could not already build.
    """

    #: The expired case is read at this instant, with a token *issued* here so it
    #: is still live. A token minted at `T0` would have expired too, and step 2 of
    #: `redeem_secret` would answer `TOKEN_EXPIRED` before the deposit was ever
    #: looked at — the right answer to a different question.
    LATER = T0 + timedelta(minutes=2)

    @classmethod
    def three_causes(cls, host: Bench) -> dict[str, tuple[str, Redemption]]:
        """A deposit that never existed, one already redeemed, and one past expiry."""
        spent = deposit(host)
        redeem_secret(authorised(host), spent.deposit_id, policy=host.escrow, now=T0)
        stale = deposit(host, lifetime=timedelta(minutes=1))
        assert stale.expires_at < cls.LATER
        live_token = authorised(host, now=cls.LATER)
        assert live_token.expires_at > cls.LATER
        host.escrow_sink.clear()
        return {
            "never": (
                "d-never-existed",
                redeem_secret(
                    authorised(host), "d-never-existed", policy=host.escrow, now=T0
                ),
            ),
            "spent": (
                spent.deposit_id,
                redeem_secret(
                    authorised(host), spent.deposit_id, policy=host.escrow, now=T0
                ),
            ),
            "expired": (
                stale.deposit_id,
                redeem_secret(
                    live_token, stale.deposit_id, policy=host.escrow, now=cls.LATER
                ),
            ),
        }

    def test_all_three_causes_answer_not_found_with_no_secret(self, host: Bench) -> None:
        """C7-a — one outcome, no secret, for every deposit-side cause."""
        for label, (_, answer) in self.three_causes(host).items():
            assert answer.outcome is RedemptionOutcome.NOT_FOUND, label
            assert answer.secret is None, label

    def test_no_field_on_the_redemption_distinguishes_the_three(self, host: Bench) -> None:
        """C7-a — the returned object is identical but for the id the caller passed in.

        Compared field by field rather than by eyeball, so a field added later
        that happened to carry the cause makes this fail — which is the point.

        `deposit_id` is **pinned to the value the caller passed in** rather than
        excluded from the comparison. Excluding it was this test's own bug, caught
        by mutation: a `deposit_id` of `f"{deposit_id}/{reason.value}"` differs
        between the three causes and survives any comparison that drops the field.
        """
        shapes = {}
        for label, (asked, answer) in self.three_causes(host).items():
            assert answer.deposit_id == asked, label
            shapes[label] = {
                key: value
                for key, value in dataclasses.asdict(answer).items()
                if key != "deposit_id"
            }
        rendered = {
            json.dumps(shape, default=str, sort_keys=True) for shape in shapes.values()
        }
        assert len(rendered) == 1, shapes

    def test_the_deposit_id_on_the_answer_is_the_one_that_was_asked_about(
        self, host: Bench
    ) -> None:
        """C7-a — the one field that varies carries the question, never the answer.

        `redeem_secret` is handed a `deposit_id` and hands it back. A library that
        decorated it — with a cause, a status, anything — would be distinguishing
        the three causes through the field this suite's shape comparison has to
        leave out.
        """
        receipt = deposit(host)
        asked = [receipt.deposit_id, "d-never-existed", receipt.deposit_id]
        answers = [
            redeem_secret(authorised(host), deposit_id, policy=host.escrow, now=T0)
            for deposit_id in asked
        ]
        assert [answer.deposit_id for answer in answers] == asked

    def test_the_audit_event_carries_the_cause_where_the_library_can_tell(
        self, host: Bench
    ) -> None:
        """C7-b — `DEPOSIT_EXPIRED` where it looked at a record, `NO_SUCH_DEPOSIT` otherwise.

        Never-existed and already-redeemed are genuinely the same thing from here:
        in both the store had nothing under the key. Separating them is recoverable
        only by correlating the host's own `DEPOSITED` and `REDEEMED` events on
        `deposit_id` — which the host has and the holder does not.
        """
        self.three_causes(host)
        reasons = [event.reason for event in host.escrow_sink.of(EscrowAuditAction.REFUSED)]
        assert reasons.count(EscrowRefusalReason.NO_SUCH_DEPOSIT) == 2
        assert reasons.count(EscrowRefusalReason.DEPOSIT_EXPIRED) == 1

    def test_the_host_can_separate_never_existed_from_already_redeemed(
        self, host: Bench
    ) -> None:
        """C7-e — the correlation the criterion names, demonstrated once.

        Not a property of `Redemption`: a property of the audit trail, which is
        the host's. `DEPOSITED` without `REDEEMED` for an id means it was never
        spent; neither event for an id means it never existed.
        """
        spent = deposit(host)
        redeem_secret(authorised(host), spent.deposit_id, policy=host.escrow, now=T0)
        redeem_secret(authorised(host), spent.deposit_id, policy=host.escrow, now=T0)
        redeem_secret(authorised(host), "d-never-existed", policy=host.escrow, now=T0)

        deposited = {event.deposit_id for event in host.escrow_sink.of(EscrowAuditAction.DEPOSITED)}
        redeemed = {event.deposit_id for event in host.escrow_sink.of(EscrowAuditAction.REDEEMED)}
        assert spent.deposit_id in deposited and spent.deposit_id in redeemed
        assert "d-never-existed" not in deposited

    def test_a_stale_verified_capability_is_unauthorised_with_no_store_read(self) -> None:
        """C7-c — verification happening earlier is not authority holding forever.

        A `VerifiedCapability` is an object a holder can keep. The expiry check is
        step 2 of `redeem_secret`, before the key is built, so the store is not
        touched at all — asserted by counting the `take` calls that reached it,
        because "a call that must not happen" cannot be read off the store's
        contents.
        """
        counting = _CountingStore(InMemoryEscrowStore())
        host = bench(store=counting)
        receipt = deposit(host)
        verified = authorised(host)
        host.escrow_sink.clear()
        reads_before = counting.takes

        answer = redeem_secret(
            verified, receipt.deposit_id, policy=host.escrow, now=verified.expires_at
        )

        assert answer.outcome is RedemptionOutcome.UNAUTHORISED
        assert answer.secret is None
        assert counting.takes == reads_before, "the store was read for an expired token"
        assert len(host.escrow_sink.events) == 1
        assert host.escrow_sink.events[0].reason is EscrowRefusalReason.TOKEN_EXPIRED
        assert peek(counting, key_of(receipt)) is not None

    def test_a_scope_miss_is_unauthorised_and_out_of_scope(self, host: Bench) -> None:
        """C7-d — the other `UNAUTHORISED`, and the record survives it (criterion 4)."""
        receipt = deposit(host)
        host.escrow_sink.clear()
        wrong_scope = authorised(host, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION)

        answer = redeem_secret(wrong_scope, receipt.deposit_id, policy=host.escrow, now=T0)

        assert answer.outcome is RedemptionOutcome.UNAUTHORISED
        assert answer.secret is None
        assert len(host.escrow_sink.events) == 1
        assert host.escrow_sink.events[0].reason is EscrowRefusalReason.OUT_OF_SCOPE
        assert peek(host.store, key_of(receipt)) is not None

    def test_a_token_whose_scope_covers_the_action_among_others_redeems(
        self, host: Bench
    ) -> None:
        """C7-d — membership, not equality: a wider scope still covers the action."""
        receipt = deposit(host)
        wide = authorised(host, scope=[ACTION, OTHER_ACTION])
        answer = redeem_secret(wide, receipt.deposit_id, policy=host.escrow, now=T0)
        assert answer.outcome is RedemptionOutcome.REDEEMED

    @pytest.mark.parametrize(
        "case",
        ["redeemed", "never", "spent", "expired", "token-expired", "out-of-scope"],
    )
    def test_exactly_one_audit_event_is_emitted_per_call(self, host: Bench, case: str) -> None:
        """C7-f — one event per `redeem_secret`, on every path through it.

        Two events for one call double-counts in a host's metrics; none leaves a
        refusal unrecorded. The paths are enumerated rather than sampled because
        the count is the kind of thing that is right on the path the author ran.
        """
        receipt = deposit(host)
        verified = authorised(host)
        deposit_id = receipt.deposit_id
        moment = T0
        if case == "never":
            deposit_id = "d-never-existed"
        elif case == "spent":
            redeem_secret(verified, deposit_id, policy=host.escrow, now=T0)
        elif case == "expired":
            moment = receipt.expires_at
            verified = authorised(host, lifetime=timedelta(minutes=5), now=moment)
        elif case == "token-expired":
            moment = verified.expires_at
        elif case == "out-of-scope":
            verified = authorised(host, scope=[OTHER_ACTION], expect_scope=OTHER_ACTION)

        host.escrow_sink.clear()
        redeem_secret(verified, deposit_id, policy=host.escrow, now=moment)
        assert len(host.escrow_sink.events) == 1, host.escrow_sink.actions

    def test_the_outcome_set_is_exactly_three_members(self) -> None:
        """C7, C3 — correction C3's closed sets, asserted so a fourth is a decision."""
        assert {member.value for member in RedemptionOutcome} == {
            "redeemed",
            "not_found",
            "unauthorised",
        }
        assert {member.value for member in EscrowRefusalReason} == {
            "no_such_deposit",
            "deposit_expired",
            "out_of_scope",
            "token_expired",
        }
        assert {member.value for member in EscrowAuditAction} == {
            "deposited",
            "redeemed",
            "refused",
            "swept",
        }
        assert {member.value for member in TakeDecision} == {"take", "leave", "discard"}

    def test_a_refusal_event_carries_empty_values_for_what_it_could_not_know(
        self, host: Bench
    ) -> None:
        """C7-b — the shape `CapabilityAuditEvent` already uses for a rejection.

        A `NO_SUCH_DEPOSIT` refusal read no record, so it knows no
        `required_action`, no expiry and no length. Empty rather than invented.
        """
        host.escrow_sink.clear()
        redeem_secret(authorised(host), "d-never-existed", policy=host.escrow, now=T0)
        event = host.escrow_sink.events[0]
        assert event.required_action == ""
        assert event.expires_at is None
        assert event.byte_len == 0
        assert event.jti != "", "the redeeming token is known, and is what a host correlates on"

    def test_a_reason_is_set_exactly_for_a_refusal(self, host: Bench) -> None:
        """C7 — `reason` is non-None exactly for `REFUSED`."""
        receipt = deposit(host)
        redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        redeem_secret(authorised(host), receipt.deposit_id, policy=host.escrow, now=T0)
        sweep_escrow(host.escrow, now=FAR_FUTURE)
        assert host.escrow_sink.events, "nothing was emitted to check"
        for event in host.escrow_sink.events:
            if event.action is EscrowAuditAction.REFUSED:
                assert type(event.reason) is EscrowRefusalReason
            else:
                assert event.reason is None, event.action


class TestCriterion8ExpiryActsBySweeping:
    """Criterion 8 — `sweep_escrow` is the only bulk expiry, and nothing owns a clock.

    The prior art re-arms a Durable Object storage alarm set to the earliest
    expiry. Nothing in this library owns a clock thread, a timer or an event loop,
    and adding one would break the pure-function testability `capabilities.py` was
    built for — D7.
    """

    def test_a_sweep_removes_exactly_the_expired_records_and_returns_the_count(
        self, host: Bench
    ) -> None:
        """C8-a — exactly: the unexpired one is still redeemable afterwards."""
        short = deposit(host, lifetime=timedelta(minutes=1))
        long = deposit(host, lifetime=timedelta(minutes=5))
        host.escrow_sink.clear()

        removed = sweep_escrow(host.escrow, now=T0 + timedelta(minutes=2))

        assert removed == 1
        assert peek(host.store, key_of(short)) is None
        assert peek(host.store, key_of(long)) is not None
        answer = redeem_secret(
            authorised(host, now=T0 + timedelta(minutes=2)),
            long.deposit_id,
            policy=host.escrow,
            now=T0 + timedelta(minutes=2),
        )
        assert answer.outcome is RedemptionOutcome.REDEEMED

    def test_the_boundary_is_expires_at_or_earlier(self, host: Bench) -> None:
        """C8-a — `expires_at <= now`, so a record expiring exactly now goes."""
        receipt = deposit(host)
        assert sweep_escrow(host.escrow, now=receipt.expires_at - timedelta(seconds=1)) == 0
        assert sweep_escrow(host.escrow, now=receipt.expires_at) == 1

    def test_a_sweep_emits_one_event_per_removed_record_naming_its_id(
        self, host: Bench
    ) -> None:
        """C8-b — a single bulk event with no id is not auditable."""
        receipts = [deposit(host) for _ in range(3)]
        host.escrow_sink.clear()

        assert sweep_escrow(host.escrow, now=FAR_FUTURE) == 3

        swept = host.escrow_sink.of(EscrowAuditAction.SWEPT)
        assert len(swept) == 3
        assert len(host.escrow_sink.events) == 3
        assert {event.deposit_id for event in swept} == {r.deposit_id for r in receipts}

    def test_a_sweep_with_nothing_to_do_returns_zero_and_emits_nothing(
        self, host: Bench
    ) -> None:
        """C8-b — an empty sweep is not an event."""
        deposit(host)
        host.escrow_sink.clear()
        assert sweep_escrow(host.escrow, now=T0) == 0
        assert host.escrow_sink.events == []

    def test_a_sweep_returns_a_count_and_never_a_record_or_a_secret(
        self, host: Bench
    ) -> None:
        """C8-b — the bulk call is the one with no business holding a secret."""
        deposit(host)
        removed = sweep_escrow(host.escrow, now=FAR_FUTURE)
        assert type(removed) is int
        assert removed == 1
        assert not walker_finds(removed, ESCROW_SENTINEL)
        for event in host.escrow_sink.events:
            assert not walker_finds(event, ESCROW_SENTINEL)

    def test_an_expired_record_is_discarded_by_the_redemption_that_touched_it(
        self, host: Bench
    ) -> None:
        """C8 — the other half of R6 step 5: it can never be spent, so it is not left.

        A `DISCARD` rather than a `LEAVE`: an expired record is litter, and the one
        call that already holds the lock is the cheapest place to drop it. The
        bulk sweep is for the records nobody comes back for.
        """
        receipt = deposit(host)
        answer = redeem_secret(
            authorised(host, now=receipt.expires_at),
            receipt.deposit_id,
            policy=host.escrow,
            now=receipt.expires_at,
        )
        assert answer.outcome is RedemptionOutcome.NOT_FOUND
        assert peek(host.store, key_of(receipt)) is None
        assert sweep_escrow(host.escrow, now=FAR_FUTURE) == 0

    def test_the_module_imports_no_scheduler_no_signal_and_no_event_loop(self) -> None:
        """C8-c — walked over the whole AST, so a lazy import inside a function is caught.

        `asyncio`, `sched`, `signal` and `concurrent.futures` are the four ways a
        Python module acquires a clock of its own. None of them is here.
        """
        modules, _ = imported_names(escrow_tree())
        forbidden = {"asyncio", "sched", "signal", "concurrent.futures", "concurrent"}
        offenders = {
            name
            for name in modules
            if name in forbidden or name.startswith(("asyncio.", "sched.", "concurrent."))
        }
        assert offenders == set()

    def test_threading_is_used_only_for_a_lock(self) -> None:
        """C8-c — a `Lock` is mutual exclusion; a `Thread` or a `Timer` is a clock.

        Checked on both spellings: `threading.X` attribute access and
        `from threading import X`.
        """
        tree = escrow_tree()
        attributes = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "threading"
        }
        assert attributes <= {"Lock"}, attributes
        from_threading = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "threading"
            for alias in node.names
        }
        assert from_threading <= {"Lock"}, from_threading

    def test_every_clock_reading_entry_point_takes_now(self) -> None:
        """C8 — `now` is a defaulted parameter everywhere, as in `capabilities.py`.

        This is what lets the whole suite above run with no clock patched, frozen
        or mocked, which is the half of the design worth protecting with a test.
        """
        for entry in (deposit_secret, redeem_secret, sweep_escrow):
            parameter = inspect.signature(entry).parameters.get("now")
            assert parameter is not None, entry.__name__
            assert parameter.default is None, entry.__name__
            assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, entry.__name__


class TestCriterion9TheStatedNonScope:
    """Criterion 9 — `ESCROW_NON_SCOPE`, beside the API it qualifies.

    The same standard `CAPABILITY_NON_SCOPE` is held to: every claim carries a
    falsifiable reason, and a reviewer who disagrees has something to disagree
    with rather than a refusal dressed as an argument.
    """

    def test_there_are_at_least_five_non_claims(self) -> None:
        """C9-a."""
        assert len(ESCROW_NON_SCOPE) >= 5
        for non_claim in ESCROW_NON_SCOPE:
            assert type(non_claim) is NonClaim

    def test_the_non_claim_type_is_the_capability_module_s_own(self) -> None:
        """C9-b — one declaration, not two. The identity, not just the shape.

        A second `NonClaim` declared in `escrow.py` would type-check, render the
        same and drift the moment either grew a field — and a consuming
        repository rendering "the non-claims" would have two types to handle.
        """
        from lore_eden.security import escrow

        assert escrow.NonClaim is capabilities.NonClaim

    def test_the_non_scope_is_an_immutable_tuple(self) -> None:
        """C9-c — a consuming repository renders it and cannot append to it."""
        assert type(ESCROW_NON_SCOPE) is tuple
        with pytest.raises(AttributeError):
            ESCROW_NON_SCOPE.append(NonClaim(claim="x" * 12, reason="y" * 12))
        with pytest.raises(dataclasses.FrozenInstanceError):
            ESCROW_NON_SCOPE[0].claim = "something weaker"

    def test_every_claim_and_reason_clears_the_twelve_character_floor(self) -> None:
        """C9-d — the repo's `silent-ok:` standard: a reason, not a token word."""
        for non_claim in ESCROW_NON_SCOPE:
            assert len(non_claim.claim.strip()) >= 12, non_claim
            assert len(non_claim.reason.strip()) >= 12, non_claim

    def test_the_docstring_and_the_tuple_cannot_drift(self) -> None:
        """C9-e — a non-scope that drifts out of the docstring is one nobody reads.

        The pattern `test_capability_tokens.py:1510` already uses, whitespace
        flattened so a claim may be wrapped differently in prose than in code.
        """
        from lore_eden.security import escrow

        flattened = " ".join((escrow.__doc__ or "").split())
        for non_claim in ESCROW_NON_SCOPE:
            assert " ".join(non_claim.claim.split()) in flattened, non_claim.claim

    @pytest.mark.parametrize(
        "needle",
        [
            pytest.param("transport", id="1-no-transport"),
            pytest.param("Single use", id="2-single-use-is-the-stores"),
            pytest.param("sweep", id="3-an-unswept-record-remains"),
            pytest.param("durable", id="4-in-memory-is-not-durable"),
            pytest.param("discards", id="5-a-discarding-sink-is-undetectable"),
        ],
    )
    def test_the_five_criterion_named_non_claims_are_present(self, needle: str) -> None:
        """C9-f — criterion 9 names five; these are they.

        Substring assertions over `claim`, which is brittle to rewording — on
        purpose, as in `test_capability_tokens.py`. A non-claim reworded past
        recognition is one a reader of the criterion can no longer find.
        """
        claims = " ".join(non_claim.claim for non_claim in ESCROW_NON_SCOPE)
        assert needle in claims, claims

    @pytest.mark.parametrize(
        ("claim_needle", "reason_needle"),
        [
            pytest.param("transport", "413", id="1-names-the-status-code-it-does-not-answer"),
            pytest.param("Single use", "atomic", id="2-names-how-a-store-breaks-it"),
            pytest.param("sweep", "epoch", id="3-names-the-stale-epoch-half"),
            pytest.param("durable", "InMemoryKeyring", id="4-names-the-opposite-case"),
            pytest.param("discards", "no-op", id="5-names-what-cannot-be-told-apart"),
        ],
    )
    def test_each_named_non_claim_s_reason_is_falsifiable_rather_than_a_gesture(
        self, claim_needle: str, reason_needle: str
    ) -> None:
        """C9-f — the reason has to name the mechanism, not restate the claim.

        Non-claim 4 is the one worth spelling out: `InMemoryEscrowStore` losing
        its deposits on a restart loses a secret rather than serving one, which is
        the *opposite* direction from `InMemoryKeyring`, whose restart silently
        un-revokes in bulk. A reader skimming both must not conflate them, so the
        reason has to name the other case.
        """
        matching = [
            non_claim for non_claim in ESCROW_NON_SCOPE if claim_needle in non_claim.claim
        ]
        assert len(matching) == 1, f"{claim_needle} matches {len(matching)} non-claims"
        assert reason_needle in matching[0].reason, matching[0].reason

    def test_the_non_scope_sits_after_the_api_it_qualifies(self) -> None:
        """C9 — "beside the API", asserted by line number as R9-AC-g already does."""
        tree = escrow_tree()
        definitions = [
            node.lineno
            for node in ast.walk(tree)
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "ESCROW_NON_SCOPE"
                    for target in node.targets
                )
            )
            or (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "ESCROW_NON_SCOPE"
            )
        ]
        assert definitions, "ESCROW_NON_SCOPE is not assigned at module level"
        assert min(definitions) > function_named(tree, "redeem_secret").lineno

    def test_the_non_scope_is_not_re_exported_from_the_barrel(self) -> None:
        """C9/C10 — published beside its API, which is not the barrel. D4."""
        assert "ESCROW_NON_SCOPE" not in lore_eden.security.__all__
        assert not hasattr(lore_eden.security, "ESCROW_NON_SCOPE")


#: `CAPABILITY_NON_SCOPE`'s claim text as it stands before this ticket, flattened.
#: Criterion 11 amends two *reasons* and no claim, and the drift pin
#: (`test_capability_tokens.py:1510`) reads `claim` only — so a reason-only edit
#: stays green there and a claim edit must be visible here.
FROZEN_CAPABILITY_CLAIMS = (
    "A capability token constrains what the token authorises, not what the holder's "
    "process can do.",
    "A runner that already holds host credentials gains nothing from scoping.",
    "An audit event records a presentation, not a performance.",
    "There is no confidentiality in transit, and no replay protection within the TTL.",
    "The library does not see HTTP headers, and does not wire is_same_origin into any "
    "request path.",
    "Revocation is as immediate as the host's store, and bulk revocation is as durable as "
    "the host's keyring.",
    "An audit sink that silently discards cannot be detected unless it is the named "
    "DISCARDING_AUDIT_SINK.",
)


class TestCriterion11TheAmendedCapabilityNonScope:
    """Criterion 11 — two reasons amended, every claim untouched.

    The reasons are amended because this module changes what is true. Non-claim 2
    said the broad secret never reaching the runner was a property of the
    deployment rather than of this module; `deposit_secret`/`redeem_secret` make
    it a property of this module. Non-claim 4 offered `revoke_capability` on first
    acceptance as the single-use answer; the real single-use primitive is
    `redeem_secret`, and a *token* remains a bearer credential spendable any
    number of times within its TTL.
    """

    @staticmethod
    def non_claim_containing(needle: str) -> NonClaim:
        matching = [
            non_claim for non_claim in CAPABILITY_NON_SCOPE if needle in non_claim.claim
        ]
        assert len(matching) == 1, f"{needle} matches {len(matching)} non-claims"
        return matching[0]

    def test_every_claim_string_is_unchanged(self) -> None:
        """C11-c — the claims are frozen here, so amending one is a visible decision.

        Not an equality over the whole tuple: the floor is seven and the tuple may
        grow. What must hold is that each of the seven that exists today is still
        there, word for word.
        """
        present = {" ".join(non_claim.claim.split()) for non_claim in CAPABILITY_NON_SCOPE}
        for claim in FROZEN_CAPABILITY_CLAIMS:
            assert " ".join(claim.split()) in present, claim

    def test_there_are_still_at_least_seven_non_claims(self) -> None:
        """C11-e — nothing is removed; `test_there_are_at_least_seven_non_claims` holds."""
        assert len(CAPABILITY_NON_SCOPE) >= 7

    def test_non_claim_two_no_longer_disowns_the_guarantee(self) -> None:
        """C11-a — the sentence that is no longer true, and the names that make it so.

        "which is a property of the deployment rather than of this module" was
        correct when the only thing here was a token. It is the clause that must
        go, and the two function names are what replace it.
        """
        non_claim = self.non_claim_containing("already holds")
        assert "rather than of this module" not in non_claim.reason
        assert "deposit_secret" in non_claim.reason
        assert "redeem_secret" in non_claim.reason

    def test_non_claim_four_names_the_real_single_use_primitive(self) -> None:
        """C11-b — `revoke_capability` on first acceptance is no longer the only answer.

        D1: the prior art this continues is literally `storage.delete(key)` before
        the response with a test asserting `[200, 404]`. That is the escrow's
        vocabulary, not a token's — a spent token would be "revoked", not
        "not found". So the non-claim keeps saying a token is a bearer credential
        and now names where single use actually lives.
        """
        non_claim = self.non_claim_containing("confidentiality in transit")
        assert "redeem_secret" in non_claim.reason
        assert "single use, if wanted, is a revoke_capability" not in non_claim.reason

    @pytest.mark.parametrize(
        "substring",
        [
            pytest.param("process", id="named-item-1-the-holders-process"),
            pytest.param("already holds", id="named-item-2-existing-credentials"),
            pytest.param("presentation", id="named-item-3-a-presentation-not-a-performance"),
        ],
    )
    def test_the_three_substrings_the_older_suite_pins_are_still_present(
        self, substring: str
    ) -> None:
        """C11-d — `test_capability_tokens.py:1491-1498` pins these, and one is in non-claim 2.

        "already holds" is inside the very non-claim being amended, which is why
        the amendment is to the reason and not to the claim.
        """
        claims = " ".join(non_claim.claim for non_claim in CAPABILITY_NON_SCOPE)
        assert substring in claims

    def test_the_docstring_to_tuple_drift_pin_is_still_green(self) -> None:
        """C11-d — asserted here too, because this ticket is the one that would break it.

        A duplicate of `test_capability_tokens.py:1510` on purpose: that file is
        the one whose pin a reason-only edit is *assumed* to leave alone, and an
        assumption worth stating is worth asserting from the change that relies
        on it.
        """
        flattened = " ".join((capabilities.__doc__ or "").split())
        for non_claim in CAPABILITY_NON_SCOPE:
            assert " ".join(non_claim.claim.split()) in flattened, non_claim.claim

    def test_no_amended_reason_mentions_a_name_that_does_not_exist(self) -> None:
        """C11 — a reason naming a function is a reference, so it has to resolve."""
        from lore_eden.security import escrow

        for name in ("deposit_secret", "redeem_secret"):
            assert hasattr(escrow, name)


#: Criterion 10's one new `PUBLIC_SURFACE` row. C1 amends D8 here: the two
#: private validators enforce the *same* predicate with two message spellings
#: (`capabilities.py:625` and `:644`), so promoting both would ship the fork D8
#: exists to prevent, inside `capabilities.py`. `validate_action_name` is not
#: created.
PROMOTED_ROW = ("validate_identifier", False)

#: The escrow's own public names, for the barrel assertions. None of these may
#: reach `lore_eden.security.__all__` — D4, measured: the barrel is 116 lines of
#: `MAX_INIT_LINES = 120`.
ESCROW_PUBLIC_NAMES = (
    "MAX_SECRET_BYTES",
    "HeldSecret",
    "EscrowKey",
    "EscrowRecord",
    "DepositReceipt",
    "EscrowPolicy",
    "EscrowStore",
    "InMemoryEscrowStore",
    "TakeDecision",
    "EscrowAuditAction",
    "EscrowAuditEvent",
    "EscrowAuditSink",
    "EscrowRefusalReason",
    "Redemption",
    "RedemptionOutcome",
    "ESCROW_NON_SCOPE",
    "deposit_secret",
    "redeem_secret",
    "sweep_escrow",
)


class TestCriterion10OneIdentifierRuleAndNothingNewInTheBarrel:
    """Criterion 10 — the rule lives in one place, and the barrel is untouched."""

    def test_validate_identifier_is_public_and_the_private_name_is_gone(self) -> None:
        """C10-a — promoted, not copied. The old name must not survive beside it.

        A module keeping both is the fork with an extra step: the next caller
        picks one at random and the two drift at the first message change.
        """
        assert callable(capabilities.validate_identifier)
        assert not hasattr(capabilities, "_validate_identifier")
        assert not hasattr(capabilities, "validate_action_name")

    def test_the_promoted_validator_still_behaves_as_the_private_one_did(self) -> None:
        """C10-a — same predicate, same message, used exactly as given.

        Not stripped, not case-folded, not normalised: these values are *signed*,
        and normalising a signed identifier is what makes two spellings
        interchangeable.
        """
        assert capabilities.validate_identifier("work_unit", "W ") == "W "
        with pytest.raises(ValueError) as error:
            capabilities.validate_identifier("work_unit", "  ")
        assert str(error.value) == "work_unit must be a non-empty string; got '  '."

    def test_the_scope_check_routes_through_the_promoted_name(self, host: Bench) -> None:
        """C10-b — `_validate_scope` reproduces today's message verbatim.

        The behavioural half: this exact string is what `_validate_scope` raised
        before the promotion, so routing it through `validate_identifier("every
        scope action", action)` is a refactor and not a change. No test in this
        repo asserted the message before, which is why it is asserted here.
        """
        with pytest.raises(ValueError) as error:
            issue(host, scope=[""])
        assert str(error.value) == "every scope action must be a non-empty string; got ''."

    def test_the_scope_check_calls_the_promoted_name_rather_than_repeating_it(self) -> None:
        """C10-b — the structural half, so an inlined copy with the same message fails.

        The message assertion above passes against a `_validate_scope` that still
        carries its own `raise ValueError(...)`. This is the assertion that does
        not.
        """
        scope_check = function_named(capabilities_tree(), "_validate_scope")
        called = {
            node.func.id
            for node in ast.walk(scope_check)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "validate_identifier" in called, called

    def test_no_call_site_of_the_private_name_is_left_behind(self) -> None:
        """C10-c — every call site migrated, read off the source rather than trusted."""
        source = CAPABILITIES_SOURCE.read_text(encoding="utf-8")
        assert "_validate_identifier" not in source

    def test_the_escrow_defines_no_validator_of_its_own(self) -> None:
        """C10-d — the identifier rule exists in exactly one place.

        Asserted as "no function whose name contains `valid`", which is wider than
        "no function called `validate_identifier`" on purpose: the fork this
        forbids would be called `_check_identifier` or `_valid_name`, not the
        thing it was copied from.
        """
        defined = {
            node.name
            for node in ast.walk(escrow_tree())
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        offenders = {name for name in defined if "valid" in name.lower()}
        assert offenders == set(), offenders

    def test_the_escrow_imports_the_promoted_name_from_capabilities(self) -> None:
        """C10-d — and so has the rule rather than a copy of it."""
        modules, names = imported_names(escrow_tree())
        assert "lore_eden.security.capabilities" in modules
        assert "validate_identifier" in names

    def test_the_escrow_imports_no_private_symbol(self) -> None:
        """C10-d — `py_organization_check.private_import_errors` fails a module that does.

        Which is what makes C1's promotion mandatory rather than stylistic:
        importing `_validate_identifier` is not an available alternative to
        promoting it.
        """
        _, names = imported_names(escrow_tree())
        private = {
            name for name in names if name.startswith("_") and not name.startswith("__")
        }
        assert private == set(), private

    def test_the_public_surface_gains_exactly_the_one_row(self) -> None:
        """C10-e — one row, `barrel=False`.

        Imported from `test_capability_tokens.py` rather than restated, so the two
        files cannot disagree about what the surface is. The three parametrized
        tests at that file's `:393`, `:399` and `:405` then cover the new name
        with no further edit — which is the whole reason the row goes there.
        """
        assert PROMOTED_ROW in PUBLIC_SURFACE
        promoted = [row for row in PUBLIC_SURFACE if row[0] == PROMOTED_ROW[0]]
        assert len(promoted) == 1
        assert ("validate_action_name", False) not in PUBLIC_SURFACE
        assert ("validate_action_name", True) not in PUBLIC_SURFACE

    def test_the_barrel_is_byte_identical_to_its_state_at_the_branch_base(self) -> None:
        """C10-f — not edited, not even its module docstring. D4.

        116 lines of `MAX_INIT_LINES = 120`. Four lines of headroom is not room
        for a docstring bullet plus nineteen exports, so the description goes in
        `python/README.md` — the precedent `authority.py` already set.
        """
        base = branch_base()
        if base is None:
            pytest.skip("no landed ancestor commit to diff this branch against")
        relative = "python/lore_eden/security/__init__.py"
        diff = run_git(["diff", "--stat", base, "--", relative], cwd=REPO_ROOT)
        assert diff.returncode == 0
        assert diff.stdout.strip() == "", f"{relative} is modified by this branch"

    def test_the_barrel_is_within_its_gate_cap(self) -> None:
        """C10-f — asserted here too, because this change is the one that would blow it."""
        assert len(SECURITY_INIT.read_text(encoding="utf-8").splitlines()) <= 120

    @pytest.mark.parametrize("name", ESCROW_PUBLIC_NAMES)
    def test_no_escrow_name_reaches_the_barrel(self, name: str) -> None:
        """C10-f — asserted per name, so a failure says which one leaked."""
        assert name not in lore_eden.security.__all__
        assert not hasattr(lore_eden.security, name)

    def test_the_escrow_module_is_within_the_file_line_cap(self) -> None:
        """C10 — `MAX_FILE_LINES = 1500`."""
        assert len(ESCROW_SOURCE.read_text(encoding="utf-8").splitlines()) <= 1500

    def test_this_suite_is_within_the_test_file_line_cap(self) -> None:
        """C10 — `MAX_TEST_FILE_LINES = 2500`; this suite is in its own file for that reason.

        `test_capability_tokens.py` was 2461 lines of 2500 when this ticket
        started, which is why criterion 10's new row is the only thing added
        there.
        """
        assert len(Path(__file__).read_text(encoding="utf-8").splitlines()) <= 2500

    @staticmethod
    def security_section() -> str:
        """The `## Security` section of `python/README.md`, up to the next `## `."""
        text = PYTHON_README.read_text(encoding="utf-8")
        start = text.index("\n## Security\n")
        rest = text[start + 1 :]
        end = rest.find("\n## ", 1)
        return rest if end == -1 else rest[:end]

    @pytest.fixture
    def escrow_subsection(self) -> str:
        """The body of the one `###` subsection the escrow's description lives in.

        Scoped to the subsection rather than to the whole `## Security` section on
        purpose: the words criterion 10 asks for include "barrel", which the
        authority subsection already carries, so a section-wide search would pass
        against a README this ticket never touched.
        """
        section = self.security_section()
        headings = list(re.finditer(r"^### (.+)$", section, flags=re.MULTILINE))
        matching = [
            index
            for index, heading in enumerate(headings)
            if any(
                word in heading.group(1).lower() for word in ("escrow", "secret", "deposit")
            )
        ]
        assert matching, [heading.group(1) for heading in headings]
        chosen = headings[matching[-1]]
        end = (
            headings[matching[-1] + 1].start()
            if matching[-1] + 1 < len(headings)
            else len(section)
        )
        return section[chosen.start() : end]

    def test_the_readme_security_section_gains_a_subsection_for_the_escrow(self) -> None:
        """C10-g — the description lands where `authority.py`'s already does.

        A subsection under `## Security`, found by heading rather than by line
        number so an unrelated insertion above it does not fail this.
        """
        headings = re.findall(r"^### (.+)$", self.security_section(), flags=re.MULTILINE)
        matching = [
            heading
            for heading in headings
            if any(word in heading.lower() for word in ("escrow", "secret", "deposit"))
        ]
        assert matching, headings

    @pytest.mark.parametrize(
        "needle",
        [
            pytest.param("deposit_secret", id="the-depositors-entry-point"),
            pytest.param("redeem_secret", id="the-holders-entry-point"),
            pytest.param("rotate_work_unit", id="rotation-drops-every-deposit"),
            pytest.param("EscrowStore", id="exactly-once-is-the-stores-property"),
            pytest.param("barrel", id="imported-from-their-own-module"),
        ],
    )
    def test_the_readme_subsection_carries_what_the_criterion_asks_for(
        self, escrow_subsection: str, needle: str
    ) -> None:
        """C10-g — the two-channel shape, the rotation property, and the barrel sentence.

        The barrel sentence is the one the authority section already carries
        verbatim (`README.md:1261-1263`): these names are imported from their own
        module, not from the `lore_eden.security` barrel, because the barrel is
        four lines under its gate cap and a test pins its contents.
        """
        assert needle in escrow_subsection, needle


class TestCriterion12TheNarrowedPin:
    """Criterion 12 — the pin stops claiming the two files this ticket amends.

    `test_the_pinned_files_are_unchanged_by_this_branch` encodes
    lor-shared-groundwork-53's own R11-AC-a/c — "this feature composes beside the
    token rather than changing it" — and `_branch_base()` is relative to whatever
    HEAD it runs on. It was never a claim about every later branch. This ticket
    amends `capabilities.py` (the promotion, and two non-claim reasons) and
    `test_capability_tokens.py` (one `PUBLIC_SURFACE` row) deliberately, so the
    pin is narrowed rather than dodged: forking the validators into `escrow.py` to
    keep it green is the exact fork C1/D8 exists to prevent.
    """

    @staticmethod
    def pinned_paths() -> list[str]:
        """The parametrize list of the pin, read out of the other suite's source.

        Read rather than imported: a `parametrize` list is a decorator argument,
        and importing the module would give the collected test rather than the
        list. The AST is where the list actually is.
        """
        tree = ast.parse(AUTHORITY_SUITE.read_text(encoding="utf-8"))
        pin = function_named(tree, "test_the_pinned_files_are_unchanged_by_this_branch")
        paths: list[str] = []
        for decorator in pin.decorator_list:
            for argument in getattr(decorator, "args", []):
                if isinstance(argument, (ast.List, ast.Tuple)):
                    paths.extend(
                        element.value
                        for element in argument.elts
                        if isinstance(element, ast.Constant) and type(element.value) is str
                    )
        return paths

    def test_the_pin_keeps_the_two_files_this_ticket_does_not_touch(self) -> None:
        """C12-a — the barrel and the MCP protocol handler stay pinned.

        The barrel's pin is load-bearing for criterion 10 (D4), and
        `protocol.py` already turns every raise into `isError: true`, so changing
        it would be the wrong change by MCP's own categorisation.
        """
        paths = self.pinned_paths()
        assert "python/lore_eden/security/__init__.py" in paths
        assert "python/lore_eden/mcp/protocol.py" in paths

    @pytest.mark.parametrize(
        "relative",
        [
            "python/lore_eden/security/capabilities.py",
            "python/tests/test_capability_tokens.py",
        ],
    )
    def test_the_pin_drops_the_two_files_this_ticket_amends(self, relative: str) -> None:
        """C12-a — dropped, because this ticket edits both and says why."""
        assert relative not in self.pinned_paths()

    def test_the_pin_still_pins_exactly_two_files(self) -> None:
        """C12-a — narrowed, not emptied. A pin over nothing is a deleted test."""
        assert len(self.pinned_paths()) == 2

    def test_the_pin_s_docstring_records_which_ticket_amended_it_and_why(self) -> None:
        """C12-b — a weakened assertion with no reason beside it reads as an accident.

        This is the one edit in the ticket that *removes* coverage, which is why
        it is a criterion of its own: a reviewer should judge it directly rather
        than find it in a diff.
        """
        tree = ast.parse(AUTHORITY_SUITE.read_text(encoding="utf-8"))
        pin = function_named(tree, "test_the_pinned_files_are_unchanged_by_this_branch")
        docstring = ast.get_docstring(pin) or ""
        assert "lor-shared-groundwork-162" in docstring, docstring
        assert "capabilities.py" in docstring, docstring

    @pytest.mark.parametrize(
        "relative",
        [
            "python/lore_eden/security/__init__.py",
            "python/lore_eden/mcp/protocol.py",
        ],
    )
    def test_the_two_kept_files_are_genuinely_unchanged_by_this_branch(
        self, relative: str
    ) -> None:
        """C12-c — "the test is green on a working tree carrying this ticket's edits".

        The same `git diff --stat` the pin itself runs, against the same base, so
        this suite fails for the same reason the pin would rather than leaving
        "it is green" to be checked by hand.
        """
        base = branch_base()
        if base is None:
            pytest.skip("no landed ancestor commit to diff this branch against")
        diff = run_git(["diff", "--stat", base, "--", relative], cwd=REPO_ROOT)
        assert diff.returncode == 0
        assert diff.stdout.strip() == "", f"{relative} is modified by this branch"
