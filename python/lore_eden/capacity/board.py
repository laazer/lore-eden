"""The engine: who gets to start, in what order, and what happens when it cannot tell.

## One granter

``HELD`` is assigned in exactly one function, :meth:`CapacityBoard._grant`.
Two would be two places a double-booking could hide, and the ordering below
only holds if nothing else writes the status.

## The ordering, ported with the measurement that settled it

**Book capacity, then compare-and-set the row, then refund if the row was
lost.** The source project records getting this wrong in both directions: a
compare-and-set before the booking hands a lease to a claimant whose capacity
was then taken by a peer, and a booking with no compare-and-set grants the same
lease twice when two drains race. The refund on a lost compare-and-set is what
makes the booking safe to do first.

## No ability to stop a container

Nothing here can spawn a process — no ``subprocess``, no ``signal``, no
``multiprocessing``, no ``os.system``, asserted from this module's import graph.
"An expired lease is reclaimable without stopping containers" cannot mean "and
the containers keep running", because this ledger does not own them. It means
the reclaim path has no ability to stop one. What it does instead is report
whether the holder's pid was still alive and surface the ``compose_project``
the holder declared, so a host can make that check itself.

## The grant policy belongs to the domain

``HELD`` is still assigned in one function, but *how much* is granted is the
registered domain's answer (``policies.py``), not the board's. The board
dispatches, books, and keeps the line; a policy decides whether a claimant is
admitted at all and for how much.

## A wait carries an argument, not a forecast

Before any ``QUEUED`` answer is returned the board builds a
:class:`~lore_eden.capacity.outcomes.WaitWarrant` — see
:meth:`CapacityBoard._warrant_for`, where the rule is written. A claim with no
warrant is resolved now rather than parked, because nothing that will ever
happen changes its answer.

## Freshness comes from inside the record

Expiry is judged from the record's own ``expires_at`` against the injected
clock, never from a file's or a row's modification time — a backup, a ``cp -p``
or a ``touch`` moves one of those and none of them renews a lease. The clock
may step backwards, so every interval goes through the clamped ``elapsed``.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from lore_eden.capacity.ceiling import ProbeCache, resolve_ceiling, resolve_weights
from lore_eden.capacity.claims import Claim
from lore_eden.capacity.clock import has_passed, utcnow
from lore_eden.capacity.line import board_clear, queues_over
from lore_eden.capacity.memory_store import totals_over_leases
from lore_eden.capacity.outcomes import (
    BoardStatus,
    CapacityAudit,
    HolderShare,
    PoolStatus,
    ReclaimedLease,
    ReclaimResult,
    ReleaseResult,
    RenewResult,
    Reservation,
    Shortfall,
    WaitWarrant,
)
from lore_eden.capacity.policies import (
    GrantPolicy,
    GrantRequest,
    PoolFacts,
    policy_for,
)
from lore_eden.capacity.protocols import (
    CapacityLedgerStore,
    CeilingSource,
    LedgerUnavailable,
    PassRule,
    PoolCharge,
    StrictHeadOfLine,
)
from lore_eden.capacity.records import (
    DEFAULT_LEDGER_NAME,
    OCCUPYING,
    Calibration,
    CapacityResource,
    Ceiling,
    CeilingOrigin,
    ClaimOutcome,
    DenialReason,
    EndReason,
    LeaseRecord,
    LeaseStatus,
    LimitKind,
    OrderGuarantee,
    PoolRecord,
    Settlement,
    StatusChange,
    UnusableLedgerPolicy,
    charged_cpus,
    charged_memory_mb,
)
from lore_eden.capacity.settings import CapacitySettings
from lore_eden.supervision import Liveness

#: How long the booking retry waits before re-reading a pool that moved under
#: it. Named rather than slept on as a literal, so the calibration rule reaches
#: it: a magic number no rule can see is a threshold nobody has to explain.
CONTENTION_RETRY_SECONDS = 0.001

#: What a lease that can never be granted is ended with. Not a release — nobody
#: held it — and not a TTL expiry, because its clock had nothing to do with it.
WARRANTLESS_END = EndReason.ABANDONED

CALIBRATIONS = {
    "CONTENTION_RETRY_SECONDS": Calibration(
        kind=LimitKind.LATENCY,
        measurement=(
            "not measured: a yield to the scheduler between two reads of a pool "
            "that is moving, chosen as the smallest interval worth naming. The "
            "budget that bounds the retry is "
            "CapacitySettings.claim_contention_budget_seconds; this is only how "
            "often it looks"
        ),
        sample="none taken",
        guards=(
            "a spin on the store between a failed conditional update and the "
            "re-read that tells contention from a full machine"
        ),
    )
}


class CapacityBoard:
    """One board for one machine, over whatever storage the host brought."""

    def __init__(
        self,
        store: CapacityLedgerStore,
        *,
        settings: CapacitySettings | None = None,
        ceiling_source: CeilingSource | None = None,
        pass_rule: PassRule | None = None,
        clock: Callable[[], datetime] = utcnow,
        holder_liveness: Callable[[int, int | None], Liveness] | None = None,
        ledger_name: str = DEFAULT_LEDGER_NAME,
    ) -> None:
        self._store = store
        self._settings = settings or CapacitySettings()
        self._ceiling_source = ceiling_source
        self._pass_rule = pass_rule or StrictHeadOfLine()
        self._clock = clock
        #: How this board proves a holder gone. ``None`` by default: a label
        #: of "the holder is confirmed gone", produced by a probe nobody
        #: supplied, is a claim the board cannot back. A host that wants
        #: ``PID_GONE`` injects the means to prove it.
        self._holder_liveness = holder_liveness
        self._ledger_name = ledger_name
        # Held on the instance, not in a module global: two boards in one
        # process must not share one ceiling.
        self._cache = ProbeCache(self._settings.probe_ttl_seconds)

    # -- admission -------------------------------------------------------

    def reserve(self, claim: Claim) -> Reservation:
        """Grant, queue, deny, or report that the board could not be read."""
        try:
            return self._reserve(claim)
        except LedgerUnavailable as exc:
            return self._unusable(claim, exc)

    def _reserve(self, claim: Claim) -> Reservation:
        now = self._clock()
        cpus, memory_mb = resolve_weights(
            claim.footprint, cpus=claim.cpus, memory_mb=claim.memory_mb
        )
        # Deduplicated, order kept. One pool named twice in one claim has no
        # single guarded statement that can book it — the second charge is
        # guarded on a revision the first just moved — so the stores refuse the
        # call outright. Naming it twice is not a request to pay twice.
        pool_ids = list(dict.fromkeys(claim.pool_ids))
        # Before anything is read or written: one claim, one policy. Raised
        # rather than returned, because a claim straddling two domains has no
        # admission answer at all, so there is no outcome to report — the same
        # footing `ClaimTooVague` already escapes `reserve` on.
        policy = policy_for(self._settings.domains, pool_ids)
        pools = self._store.get_pools(pool_ids)
        unmeasured = [
            pool_id
            for pool_id in pool_ids
            if pools[pool_id].ceiling_source is CeilingOrigin.UNKNOWN
        ]
        if unmeasured:
            # "Nobody has measured this machine" is not "the machine is full",
            # and the two need different remediations. No audit either: a set of
            # books against a ceiling of zero reads as a full machine, which is
            # the one confusion this package forbids everywhere.
            return Reservation(
                outcome=ClaimOutcome.DENIED,
                denial_reason=DenialReason.CEILING_UNKNOWN,
                order=policy.order,
                order_reason=policy.order_reason,
                message=f"no ceiling has been established for {', '.join(unmeasured)}",
            )
        admission = policy.admit(
            GrantRequest(
                pools=tuple(
                    PoolFacts(
                        pool_id=pool_id,
                        ceiling_cpus=pools[pool_id].ceiling_cpus,
                        ceiling_memory_mb=pools[pool_id].ceiling_memory_mb,
                        ceiling_leases=pools[pool_id].ceiling_leases,
                        occupying_count=pools[pool_id].held_count,
                    )
                    for pool_id in pool_ids
                ),
                cpus=cpus,
                memory_mb=memory_mb,
                minimum_cpus=claim.minimum_cpus,
                minimum_memory_mb=claim.minimum_memory_mb,
                takes_slot=claim.takes_slot,
            )
        )
        if not admission.admitted:
            # The domain's own rule refused it, which is an answer now rather
            # than a place in a line. Audited against the books of the pool and
            # the dimension the policy named: a refusal about memory reported
            # against the cpu books reads as a machine short of something it has
            # plenty of.
            return self._refused(
                policy,
                pools=pools,
                pool_id=admission.pool_id or pool_ids[0],
                resource=admission.resource or CapacityResource.CPUS,
                asked=_asked_for(
                    admission.resource, claim, cpus=cpus, memory_mb=memory_mb
                ),
                holder_label=claim.holder_label,
                message=admission.reason,
            )
        charges = _charges(
            pool_ids,
            admission.cpus,
            admission.memory_mb,
            claim.covered_cpus,
            claim.covered_memory_mb,
            claim.takes_slot,
        )
        short = _shortfalls(pools, charges, ceiling_only=True)
        if short:
            # Larger than the whole ceiling: it can never be granted, and
            # parking it in line would block the head forever.
            return self._refused(
                policy,
                pools=pools,
                pool_id=short[0].pool_id,
                resource=short[0].resource,
                asked=short[0].needed,
                holder_label=claim.holder_label,
                shortfalls=short,
                message="the claim is larger than the whole ceiling",
            )
        self._refuse_an_unaccountable_board()
        counter = policy.counter_pool(pool_ids)
        # A domain that never queues takes no place in a line it does not have.
        place = self._store.take_position(counter) if counter else 0
        lease_id = uuid.uuid4().hex
        self._store.put_lease(
            LeaseRecord(
                lease_id=lease_id,
                status=LeaseStatus.WAITING,
                pool_ids=pool_ids,
                holder_label=claim.holder_label,
                holder_pid=claim.holder_pid,
                holder_pgid=claim.holder_pgid,
                compose_project=claim.compose_project,
                footprint=claim.footprint,
                cpus=cpus,
                memory_mb=memory_mb,
                covered_cpus=claim.covered_cpus,
                covered_memory_mb=claim.covered_memory_mb,
                minimum_cpus=claim.minimum_cpus,
                minimum_memory_mb=claim.minimum_memory_mb,
                # What the domain handed out, which under a divisible policy is
                # less than the ask. The ask stays on the record beside it.
                granted_cpus=admission.cpus,
                granted_memory_mb=admission.memory_mb,
                takes_slot=claim.takes_slot,
                position=place,
                ttl_seconds=claim.ttl_seconds or self._settings.default_ttl_seconds,
                requested_at=now,
                note=claim.note,
            )
        )
        self.drain()
        return self._answer_for(policy, lease_id, place, claim.holder_label)

    def _answer_for(
        self, policy: GrantPolicy, lease_id: str, place: int, holder_label: str
    ) -> Reservation:
        """What the claimant is told, once the line has been served.

        Three answers, and the wait is the one that has to earn itself. A claim
        still waiting with no live warrant is resolved here rather than parked:
        see :meth:`_warrant_for`. ``drain`` may already have resolved it, in
        which case the record is no longer waiting and this reports the refusal.
        """
        mine = self._store.get_lease(lease_id)
        if mine is not None and mine.status in OCCUPYING:
            return Reservation(
                outcome=ClaimOutcome.GRANTED,
                lease_id=lease_id,
                position=_reported_position(policy, place),
                order=policy.order,
                order_reason=policy.order_reason,
                expires_at=mine.expires_at,
            )
        warrant = None
        if mine is not None and mine.status is LeaseStatus.WAITING:
            # A domain that never queues has no wait to justify: there is
            # nothing to poll for, so the record goes rather than the claimant.
            warrant = self._warrant_for(mine) if policy.queues else None
            if warrant is None:
                self._abandon(mine)
        if warrant is not None:
            return Reservation(
                outcome=ClaimOutcome.QUEUED,
                lease_id=lease_id,
                position=_reported_position(policy, place),
                order=policy.order,
                order_reason=policy.order_reason,
                warrant=warrant,
                poll_after_seconds=self._settings.poll_after_seconds,
                # `None` is unknown. 0 would read as "soon", which is the one
                # answer a caller cannot act on correctly. A hint for when to
                # ask again, never the reason this claim is waiting — the
                # warrant is that.
                estimated_wait_seconds=None,
            )
        return self._refused_now(policy, mine, holder_label)

    def _refused_now(
        self, policy: GrantPolicy, lease: LeaseRecord | None, holder_label: str
    ) -> Reservation:
        """Refuse a claim whose answer cannot change, against the current books."""
        pool_ids = list(lease.pool_ids) if lease is not None else []
        pools = self._store.get_pools(pool_ids) if pool_ids else {}
        short = (
            _shortfalls(pools, _charges_for(lease)) if lease is not None and pools else ()
        )
        if not short:
            return Reservation(
                outcome=ClaimOutcome.DENIED,
                denial_reason=DenialReason.EXCEEDS_CAPACITY,
                order=policy.order,
                order_reason=policy.order_reason,
                message="the claim could not be granted and nothing running can free it",
            )
        return self._refused(
            policy,
            pools=pools,
            pool_id=short[0].pool_id,
            resource=short[0].resource,
            asked=short[0].needed,
            holder_label=holder_label,
            shortfalls=short,
            message="the claim could not be granted and nothing running can free it",
            exclude=lease.lease_id if lease is not None else "",
        )

    def _refused(
        self,
        policy: GrantPolicy,
        *,
        pools,
        pool_id: str,
        resource: CapacityResource,
        asked: float,
        holder_label: str,
        shortfalls: tuple[Shortfall, ...] = (),
        message: str = "",
        exclude: str = "",
    ) -> Reservation:
        """One refusal, with its books attached."""
        return Reservation(
            outcome=ClaimOutcome.DENIED,
            denial_reason=DenialReason.EXCEEDS_CAPACITY,
            order=policy.order,
            order_reason=policy.order_reason,
            shortfalls=shortfalls,
            audit=self._audit(
                pools[pool_id],
                resource=resource,
                asked=asked,
                holder_label=holder_label,
                exclude=exclude,
            ),
            message=message,
        )

    def _audit(
        self,
        pool: PoolRecord,
        *,
        resource: CapacityResource,
        asked: float,
        holder_label: str,
        exclude: str = "",
    ) -> CapacityAudit:
        """The refusal's arithmetic, re-derived from the records every time.

        One share per lease charging this pool, one for the measured external
        load if there is any, and exactly one for the refused claim's own ask —
        so the shares sum to the stated total and the reader can check it
        against the cap.

        Derived, never frozen. A rendered message cannot report a holder's
        settled figure once it becomes known, and the figure becoming known is
        the whole reason settling exists.

        ``exclude`` drops the refused claim's own record where one was written
        before the answer was known; it is represented by the ``REQUESTED``
        share instead, and counting it twice would make the total say the
        machine is busier than it is.
        """
        shares: list[HolderShare] = []
        for record in self._store.scan_leases().records:
            if record.status not in OCCUPYING or pool.pool_id not in record.pool_ids:
                continue
            if record.lease_id == exclude:
                continue
            shares.append(
                HolderShare(
                    lease_id=record.lease_id,
                    holder_label=record.holder_label or record.lease_id,
                    amount=_amount_of(record, resource),
                    settlement=_settlement_of(record, resource),
                )
            )
        external = pool.external_cpus if resource is CapacityResource.CPUS else 0.0
        if external:
            shares.append(
                HolderShare(
                    lease_id="",
                    holder_label="measured load no lease accounts for",
                    amount=external,
                    settlement=Settlement.EXTERNAL,
                )
            )
        shares.append(
            HolderShare(
                lease_id="",
                holder_label=holder_label or "this claim",
                amount=asked,
                settlement=Settlement.REQUESTED,
            )
        )
        return CapacityAudit(
            pool_id=pool.pool_id,
            resource=resource,
            cap=_cap_of(pool, resource),
            shares=tuple(shares),
            stated_total=sum(share.amount for share in shares),
        )

    def drain(self) -> tuple[str, ...]:
        """Serve the line, head first. The only caller of the one granter.

        The head is re-read on every pass rather than walked from one snapshot:
        a snapshot misses a claimant that arrived during this drain, which the
        source project measured as a free slot beside a waiting lease with
        nobody left to drain.

        A head that nothing can free is resolved here rather than left to block
        the line — see :meth:`_warrant_for`. This is the re-validation pass, and
        it has to be here and not only on the reserve path: on a quiet machine
        nothing new arrives to notice, which is exactly when a dead head would
        sit forever.

        A ledger holding a record nothing can parse stops the drain where it
        stands, and whatever was promoted before it was reached still stands.
        It is reported rather than raised here — a drain is not where a host
        learns the board is damaged, and the catch sites for that are the
        public entry points only.
        """
        promoted: list[str] = []
        while True:
            waiting = self._readable_line()
            if waiting is None or not waiting:
                break
            head = waiting[0]
            taken = ""
            for candidate in waiting:
                if candidate.lease_id != head.lease_id:
                    counter = head.pool_ids[0] if head.pool_ids else ""
                    pool = self._store.get_pools([counter])[counter]
                    # Strict head-of-line by default: the walk stops at the
                    # first waiter that does not fit rather than looking past
                    # it for something smaller, which is how a stream of light
                    # claims starves a heavy one forever.
                    if not self._pass_rule.may_pass(head=head, claim=candidate, pool=pool):
                        break
                if self._grant(candidate):
                    taken = candidate.lease_id
                    break
            if taken:
                promoted.append(taken)
                continue
            # Nothing was promoted. Either the head is waiting on something
            # that is genuinely running, or it is waiting on nothing — and in
            # the second case it goes, so the claimants behind it get their
            # turn. Each pass either promotes a lease or removes a waiting one,
            # so this terminates.
            if self._warrant_for(head) is None:
                self._abandon(head)
                continue
            break
        return tuple(promoted)

    def _warrant_for(self, lease: LeaseRecord) -> WaitWarrant | None:
        """Why this claim's wait could end, or ``None`` if nothing could end it.

        **The rule.** A claim may be told to wait only when there is a set of
        leases, *all of them currently occupying*, whose release would let it
        through. A ``WAITING`` lease holds no capacity, so releasing it frees
        nothing and it can never be the reason anybody waits; and measured
        external load (``PoolRecord.external_cpus``) can never appear in a
        warrant at all, because no lease holds it and no release frees it. If no
        such set exists the claim is resolved now — granted if it fits, refused
        with its books if it does not — because nothing that will ever happen
        changes the answer. A board with four cpus of measured load and no
        leases on it would otherwise hand back a place in a line that cannot
        move.

        Two shapes, and the second is the one a single sentence misses:

        * the claim is **short** — the warrant is the occupying leases charging
          the pool that is short whose combined charge covers the shortfall.
          Naming a holder too small to cover it is a promise this ledger cannot
          keep: the claimant would be woken, re-checked and parked again while
          the holder that matters runs on.
        * the claim **fits but cannot be served** — strict head-of-line is
          holding it, which is deliberate and unchanged. Its warrant is the
          occupying leases on its own pools, whose release lets the head through
          and its own turn arrive. Without this branch, "no warrant means
          resolve now" would grant a claim past a blocked head, which is the
          backfill this package explicitly does not do.

        **It is a snapshot, not a lock.** The warrant argues that progress is
        *possible*; it does not reserve the leases it names. It is re-derived on
        every reserve and every drain, and between being built and the
        claimant's next poll those holders may have gone and others arrived.
        """
        occupying = [
            record
            for record in self._store.scan_leases().records
            if record.status in OCCUPYING
        ]
        pool_ids = list(lease.pool_ids)
        if not pool_ids:
            return None
        pools = self._store.get_pools(pool_ids)
        short = _shortfalls(pools, _charges_for(lease))
        if short:
            return _warrant_covering(short[0], occupying)
        return _warrant_over(pool_ids, occupying)

    def _abandon(self, lease: LeaseRecord) -> None:
        """End a waiting lease whose wait nothing could have ended.

        Not a release: nobody held it, so no capacity goes back. The record is
        ended rather than left in the line, because a waiting record nothing
        reclaims blocks the head of the line for good.
        """
        self._store.claim_lease_status(
            lease.lease_id,
            expected_status=LeaseStatus.WAITING,
            expected_record_version=lease.record_version,
            change=StatusChange(
                to_status=LeaseStatus.RELEASED,
                released_at=self._clock(),
                end_reason=WARRANTLESS_END,
            ),
        )

    def _readable_line(self) -> tuple[LeaseRecord, ...] | None:
        """The waiting line, or ``None`` if the ledger could not be read whole.

        A record the store cannot parse may be holding capacity that appears in
        no total, so there is no safe way to serve the line past it: its own
        place in the queue is unknown, and promoting anybody could hand out the
        capacity it holds a second time.
        """
        scan = self._store.scan_leases()
        if scan.unreadable:
            return None
        return tuple(
            sorted(
                (
                    record
                    for record in scan.records
                    if record.status is LeaseStatus.WAITING
                ),
                key=lambda record: (record.position, record.lease_id),
            )
        )

    def _refuse_an_unaccountable_board(self) -> None:
        """Raise before anything is written if a record cannot be read.

        Checked *here*, ahead of taking a place in line, for two reasons. The
        capacity a wrecked record holds is in no total, so granting against
        what is left hands it out twice — and a claim that discovered the
        damage after it had queued would leave a waiting record nothing
        reclaims, blocking the head of the line for good.
        """
        damaged = self._store.scan_leases().unreadable
        if damaged:
            raise LedgerUnavailable(
                f"{len(damaged)} lease record(s) could not be read",
                ledger_name=self._ledger_name,
                unreadable=damaged[0],
            )

    def _grant(self, lease: LeaseRecord) -> bool:
        """Book, then compare-and-set, then refund if the row was lost.

        The one function that assigns ``HELD``.
        """
        now = self._clock()
        charges = _charges_for(lease)
        if not self._book(charges):
            return False
        held = self._store.claim_lease_status(
            lease.lease_id,
            expected_status=LeaseStatus.WAITING,
            expected_record_version=lease.record_version,
            change=StatusChange(
                to_status=LeaseStatus.HELD,
                granted_at=now,
                expires_at=now + timedelta(seconds=lease.ttl_seconds),
                last_renewed_at=now,
            ),
        )
        if not held:
            self._store.return_capacity(charges)
            return False
        return True

    def _book(self, charges: Sequence[PoolCharge]) -> bool:
        """Retry while the pools are moving; stop as soon as it genuinely does not fit.

        A failed conditional update means *either* "the pool moved under this
        read" *or* "it is full", and the store cannot tell which. Re-reading
        the numbers answers it directly; the revision counter cannot, because
        it moves for reasons that have nothing to do with this claim.
        """
        pool_ids = [charge.pool_id for charge in charges]
        deadline = time.monotonic() + self._settings.claim_contention_budget_seconds
        while True:
            pools = self._store.get_pools(pool_ids)
            revisions = {pool_id: pools[pool_id].revision for pool_id in pool_ids}
            if self._store.claim_capacity(charges, expected_revisions=revisions):
                return True
            if _shortfalls(self._store.get_pools(pool_ids), charges):
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(CONTENTION_RETRY_SECONDS)

    # -- the rest of the lifecycle ---------------------------------------

    def renew(
        self, lease_id: str, *, compose_project: str = "", ttl_seconds: int | None = None
    ) -> RenewResult:
        """Move the expiry, and stamp what the holder actually started.

        A lease that names its containers can be checked against Docker before
        it is reclaimed; one that names nothing has only its clock to be judged
        by. This is where the name arrives.
        """
        try:
            now = self._clock()
            lease = self._store.get_lease(lease_id)
            if lease is None:
                return RenewResult(renewed=False, missing=True)
            if lease.status not in OCCUPYING:
                return RenewResult(renewed=False)
            if ttl_seconds is not None and ttl_seconds <= 0:
                # A renewal that moves an expiry backwards is a lease somebody
                # else can take while its holder believes it still has time.
                # Declined rather than raised: a holder polling to keep its
                # lease alive should be told no, not crashed.
                return RenewResult(renewed=False)
            expires_at = now + timedelta(seconds=ttl_seconds or lease.ttl_seconds)
            moved = self._store.claim_lease_status(
                lease_id,
                expected_status=lease.status,
                expected_record_version=lease.record_version,
                change=StatusChange(
                    expires_at=expires_at,
                    last_renewed_at=now,
                    compose_project=compose_project or None,
                ),
            )
            return RenewResult(renewed=moved, expires_at=expires_at if moved else None)
        except LedgerUnavailable as exc:
            name, message = self._named(exc)
            return RenewResult(renewed=False, unusable=True, ledger_name=name, ledger_error=message)

    def settle(self, lease_id: str, *, cpus: float = 0.0, memory_mb: int = 0) -> bool:
        """Record what a holder actually spent and hand the difference back.

        Settling is not releasing: the lease stays held, and only the unspent
        remainder goes back to the pool. ``0.0`` is a legitimate figure — the
        holder cut before it spent anything — and is written as ``0.0`` rather
        than left as "not settled", which is a different fact about the machine.

        **Written whole, not as a status change.** Every store drops ``None``
        from a :class:`~lore_eden.capacity.records.StatusChange` as "leave this
        alone", so a change can never write a NULL — and these columns are
        nullable because *not settled yet* has to stay distinguishable from
        *settled at nothing*. ``put_lease`` is the path that preserves it.

        **An upward settlement is refused.** A holder does not un-spend what it
        spent, and the give-back is clamped at zero, so writing a higher figure
        would move the record while crediting nothing — the cached total and
        the sum over the records would then disagree, which is the one condition
        ``PoolStatus.reconciled`` exists to detect. Reported by returning
        ``False``; nothing is written.

        Returns whether the settlement was recorded.
        """
        if cpus < 0 or memory_mb < 0:
            raise ValueError(
                f"a settlement of {cpus} cpus and {memory_mb} MB names a negative "
                "figure, which would credit the pool capacity nobody returned"
            )
        lease = self._store.get_lease(lease_id)
        if lease is None or lease.status not in OCCUPYING:
            return False
        booked_cpus = charged_cpus(lease)
        booked_memory = charged_memory_mb(lease)
        if cpus > booked_cpus + 1e-9 or memory_mb > booked_memory:
            return False
        self._store.put_lease(
            lease.model_copy(
                update={"settled_cpus": cpus, "settled_memory_mb": memory_mb}
            )
        )
        # The difference between what the pool held for this lease and what it
        # holds now, each netted of the cover the same way the booking was, so
        # the credit cannot exceed the charge.
        self._store.return_capacity(
            _charges(
                lease.pool_ids,
                max(
                    max(booked_cpus - lease.covered_cpus, 0.0)
                    - max(cpus - lease.covered_cpus, 0.0),
                    0.0,
                ),
                max(
                    max(booked_memory - lease.covered_memory_mb, 0)
                    - max(memory_mb - lease.covered_memory_mb, 0),
                    0,
                ),
                0.0,
                0,
                # The slot is still taken: the lease is still held.
                takes_slot=False,
            )
        )
        self.drain()
        return True

    def release(
        self, lease_id: str, *, reason: EndReason = EndReason.RELEASED
    ) -> ReleaseResult:
        """End a lease, hand its capacity back, and serve whoever is next."""
        try:
            now = self._clock()
            lease = self._store.get_lease(lease_id)
            if lease is None:
                return ReleaseResult(released=False, missing=True)
            if lease.status is LeaseStatus.RELEASED:
                # Already ended. Refunding again would under-count the pool and
                # hand out capacity that does not exist.
                return ReleaseResult(released=False)
            was_occupying = lease.status in OCCUPYING
            ended = self._store.claim_lease_status(
                lease_id,
                expected_status=lease.status,
                expected_record_version=lease.record_version,
                change=StatusChange(
                    to_status=LeaseStatus.RELEASED, released_at=now, end_reason=reason
                ),
            )
            if ended and was_occupying:
                self._store.return_capacity(_charges_for(lease))
            promoted = self.drain() if ended else ()
            return ReleaseResult(released=ended, promoted=promoted)
        except LedgerUnavailable as exc:
            name, message = self._named(exc)
            return ReleaseResult(
                released=False, unusable=True, ledger_name=name, ledger_error=message
            )

    def _liveness_of(self, lease: LeaseRecord) -> Liveness:
        """What this board can prove about a lease's holder.

        Unknown, not alive and not dead, when there is nothing to prove with:
        no declared pid, or no prober injected.
        """
        if not lease.holder_pid or self._holder_liveness is None:
            return Liveness.UNKNOWN
        return self._holder_liveness(lease.holder_pid, lease.holder_pgid)

    def force_release(self, lease_id: str) -> ReleaseResult:
        """Take a lease back on an operator's say-so, and say that is what happened."""
        return self.release(lease_id, reason=EndReason.FORCE_RELEASED)

    def reclaim_expired(self) -> ReclaimResult:
        """End every lease past its own ``expires_at`` and serve the line.

        One call, with no ceiling source invoked: an expired lease is a fact
        about a record, and asking Docker about it is a host concern.
        """
        try:
            now = self._clock()
            reclaimed: list[ReclaimedLease] = []
            for lease in self._store.leases(statuses=OCCUPYING):
                if not has_passed(lease.expires_at, now):
                    continue
                # `PID_GONE` is a claim that the holder is *confirmed* gone,
                # so only a proved-dead verdict earns it. A probe that could
                # not tell, a live holder, a lease that never declared a pid
                # and a board with no prober at all are all TTL_EXPIRED.
                liveness = self._liveness_of(lease)
                reason = (
                    EndReason.PID_GONE if liveness is Liveness.DEAD else EndReason.TTL_EXPIRED
                )
                ended = self._store.claim_lease_status(
                    lease.lease_id,
                    expected_status=lease.status,
                    expected_record_version=lease.record_version,
                    change=StatusChange(
                        to_status=LeaseStatus.RELEASED, released_at=now, end_reason=reason
                    ),
                )
                if not ended:
                    continue
                self._store.return_capacity(_charges_for(lease))
                reclaimed.append(
                    ReclaimedLease(
                        lease_id=lease.lease_id,
                        holder_label=lease.holder_label,
                        holder_pid=lease.holder_pid,
                        holder_liveness=liveness,
                        compose_project=lease.compose_project,
                        end_reason=reason,
                    )
                )
            promoted = self.drain() if reclaimed else ()
            return ReclaimResult(reclaimed=tuple(reclaimed), promoted=promoted)
        except LedgerUnavailable as exc:
            name, message = self._named(exc)
            return ReclaimResult(unusable=True, ledger_name=name, ledger_error=message)

    # -- reading the board -----------------------------------------------

    def status(self) -> BoardStatus:
        """What is held, what is waiting, and what could not be read.

        The one entry point that reports an unreadable record instead of
        raising, so an operator can see a bad record without a grant being
        attempted. It also reports the discrepancy between the stored totals
        and the sum over the lease records, so a leak is visible rather than
        mysterious.

        It does not raise, and a store it could not reach at all comes back
        labelled ``unusable`` rather than as an idle machine: AC8's rule that
        "the board is down" is never reported as a fact about the hardware
        holds here too. The flag is derived per call, never latched, so a
        board whose mount returns reads healthy again at once.

        It also answers *when will I go* — ``queues`` and ``clear`` — from the
        same scan, which is why there is no second public method for it: one
        call, and a board nobody could read reports an empty queue view with
        no clear time rather than the zero seconds an idle board reports.

        **It writes nothing.** That is what makes a place in line stable
        across repeated reads, and it is why the derivation in ``line.py``
        takes the records rather than reaching for a counter.
        """
        try:
            scan = self._store.scan_leases()
            pool_ids = self._pool_ids()
            pools = self._store.get_pools(pool_ids)
            held = tuple(
                sorted(
                    (record for record in scan.records if record.status in OCCUPYING),
                    key=lambda record: (record.position, record.lease_id),
                )
            )
            waiting = tuple(
                sorted(
                    (
                        record
                        for record in scan.records
                        if record.status is LeaseStatus.WAITING
                    ),
                    key=lambda record: (record.position, record.lease_id),
                )
            )
            # The queue view, derived from the one scan already in hand and the
            # one pool read already made: the arithmetic lives in ``line.py``
            # so none of it lands in this module, and the derivation adds no
            # store call at all to the call every waiting claimant repeats.
            queues = queues_over(
                records=scan.records,
                pools=pools,
                domains=self._settings.domains,
                now=self._clock(),
            )
            return BoardStatus(
                pools=tuple(
                    _pool_status(pools[pool_id], scan.records) for pool_id in pool_ids
                ),
                held=held,
                waiting=waiting,
                queues=queues,
                unreadable=scan.unreadable,
                clear=board_clear(queues),
            )
        except LedgerUnavailable as exc:
            # Labelled, and otherwise empty. A populated-but-labelled answer
            # would show an operator ceilings that were never read off
            # anything; the emptiness is honest only because it is named.
            name, message = self._named(exc)
            return BoardStatus(unusable=True, ledger_name=name, ledger_error=message)

    def refresh_ceiling(self, pool_id: str) -> Ceiling:
        """Walk the ceiling ladder and store the answer with where it came from."""
        now = self._clock()
        pool = self._store.get_pools([pool_id])[pool_id]
        previous = Ceiling(
            cpus=pool.ceiling_cpus,
            memory_mb=pool.ceiling_memory_mb,
            leases=pool.ceiling_leases,
            source=pool.ceiling_source,
            probed_at=pool.probed_at,
            error=pool.probe_error,
        )
        ceiling = resolve_ceiling(
            settings=self._settings,
            now=now,
            source=self._ceiling_source,
            previous=previous,
            cache=self._cache,
        )
        self._store.set_ceiling(pool_id, ceiling)
        return ceiling

    def recompute_pool_totals(self, pool_id: str) -> None:
        """Repair the cached totals from the lease records, which are the truth."""
        self._store.recompute_pool_totals(pool_id)

    def _pool_ids(self) -> list[str]:
        """The registered pools, derived rather than configured twice.

        ``CapacitySettings`` names domains; which pools exist follows from them,
        so there is no second list to drift out of agreement with the first.
        """
        return [spec.pool_id for spec in self._settings.domains]

    # -- an unusable ledger ----------------------------------------------

    def _named(self, exc: LedgerUnavailable) -> tuple[str, str]:
        return (exc.ledger_name or self._ledger_name, exc.message)

    def _unusable(self, claim: Claim, exc: LedgerUnavailable) -> Reservation:
        """The third outcome, and which of its two shapes the claim declared.

        The message names the ledger and never the machine's size: "the board
        is down" reported as "the machine is full" sends the reader to buy
        hardware for a missing mount.
        """
        name, message = self._named(exc)
        if claim.on_unusable_ledger is UnusableLedgerPolicy.PROCEED_UNMETERED:
            return Reservation(
                outcome=ClaimOutcome.UNMETERED,
                ledger_name=name,
                ledger_error=message,
                message=(
                    f"{name} could not be read ({message}); starting without a "
                    "reservation, and saying so"
                ),
            )
        return Reservation(
            outcome=ClaimOutcome.LEDGER_UNREACHABLE,
            ledger_name=name,
            ledger_error=message,
            message=f"refused: {name} could not be read ({message})",
        )


# ---- arithmetic ---------------------------------------------------------


def _charges(
    pool_ids: Sequence[str],
    cpus: float,
    memory_mb: int,
    covered_cpus: float,
    covered_memory_mb: int,
    takes_slot: bool,
) -> tuple[PoolCharge, ...]:
    # Clamped at zero. The price less what the claim's own children already
    # booked is the charge, and a cover larger than the price would make that
    # charge negative — a booking that increases the free total. `Claim`
    # refuses a negative price and a negative cover; this is the one case those
    # two checks cannot see, because a footprint's price is not resolved until
    # here.
    return tuple(
        PoolCharge(
            pool_id=pool_id,
            cpus=max(cpus - covered_cpus, 0.0),
            memory_mb=max(memory_mb - covered_memory_mb, 0),
            count=1 if takes_slot else 0,
            load_gate=True,
        )
        for pool_id in pool_ids
    )


def _charges_for(lease: LeaseRecord) -> tuple[PoolCharge, ...]:
    """What this record costs its pools: settled, else granted, else the request.

    The ladder lives in ``records.charged_cpus`` so that the booking here and
    the reconciliation in ``totals_over_leases`` read the same number. A board
    charging the ask where the repair sums the share would make every pool of a
    divisible domain permanently un-reconcilable.
    """
    return _charges(
        lease.pool_ids,
        charged_cpus(lease),
        charged_memory_mb(lease),
        lease.covered_cpus,
        lease.covered_memory_mb,
        lease.takes_slot,
    )


def _reported_position(policy: GrantPolicy, place: int) -> int:
    """The place in line, where there is a line to have a place in.

    Non-zero only under ``FIFO``. The rule is about the **domain's order**, not
    about the outcome: a granted reservation from a ``RACE`` domain reports zero
    too, because the number would be a place in a line that decides nothing.
    The stored ``LeaseRecord.position`` is untouched — it still backs the FIFO
    line and the ``(position, lease_id)`` sort.
    """
    return place if policy.order is OrderGuarantee.FIFO else 0


def _amount_of(record: LeaseRecord, resource: CapacityResource) -> float:
    """What one record is charged, in one dimension, net of its cover."""
    if resource is CapacityResource.CPUS:
        return max(charged_cpus(record) - record.covered_cpus, 0.0)
    if resource is CapacityResource.MEMORY_MB:
        return float(max(charged_memory_mb(record) - record.covered_memory_mb, 0))
    return 1.0 if record.takes_slot else 0.0


def _settlement_of(record: LeaseRecord, resource: CapacityResource) -> Settlement:
    """Whether this share is booked or reported, read per dimension.

    ``is not None``, never truthiness: ``0.0`` is a settled figure — the holder
    cut before it spent anything — and an ``if record.settled_cpus:`` here would
    read it back as merely reserved at the granted figure, which is the books
    silently disagreeing with the machine.

    A slot is never settled: it is taken whole for as long as the lease is held.
    """
    if resource is CapacityResource.CPUS:
        return (
            Settlement.SETTLED if record.settled_cpus is not None else Settlement.RESERVED
        )
    if resource is CapacityResource.MEMORY_MB:
        return (
            Settlement.SETTLED
            if record.settled_memory_mb is not None
            else Settlement.RESERVED
        )
    return Settlement.RESERVED


def _cap_of(pool: PoolRecord, resource: CapacityResource) -> float:
    if resource is CapacityResource.CPUS:
        return pool.ceiling_cpus
    if resource is CapacityResource.MEMORY_MB:
        return float(pool.ceiling_memory_mb)
    return float(pool.ceiling_leases)


def _asked_for(
    resource: CapacityResource | None, claim: Claim, *, cpus: float, memory_mb: int
) -> float:
    """The refused claim's own ask in the audited dimension, net of its cover."""
    if resource is CapacityResource.MEMORY_MB:
        return float(max(memory_mb - claim.covered_memory_mb, 0))
    if resource is CapacityResource.SLOTS:
        return 1.0 if claim.takes_slot else 0.0
    return max(cpus - claim.covered_cpus, 0.0)


def _warrant_covering(
    shortfall: Shortfall, occupying: Sequence[LeaseRecord]
) -> WaitWarrant | None:
    """The occupying leases whose release covers this shortfall, largest first.

    Largest first so the warrant is the smallest set that makes the argument.
    Only leases charging the pool that is short are eligible: a lease occupying
    another pool frees nothing here when it ends, so naming it is the same empty
    promise as naming one that is too small.
    """
    wanted = max(shortfall.needed - shortfall.free, 0.0)
    candidates = sorted(
        (
            (record.lease_id, _amount_of(record, shortfall.resource))
            for record in occupying
            if shortfall.pool_id in record.pool_ids
        ),
        key=lambda item: (-item[1], item[0]),
    )
    named: list[str] = []
    covered = 0.0
    for lease_id, amount in candidates:
        if covered >= wanted - 1e-9:
            break
        if amount <= 0:
            continue
        named.append(lease_id)
        covered += amount
    if not named or covered < wanted - 1e-9:
        return None
    return WaitWarrant(
        lease_ids=tuple(named),
        resource=shortfall.resource,
        covers=covered,
        pool_id=shortfall.pool_id,
    )


def _warrant_over(
    pool_ids: Sequence[str], occupying: Sequence[LeaseRecord]
) -> WaitWarrant | None:
    """The warrant for a claim that fits but is held behind the head of the line.

    It has no shortfall of its own, so there is nothing to cover; what has to
    happen is that the leases ahead of it end and the head gets through. Those
    leases are the argument. With none of them, nothing is going to change and
    the claim is resolved instead.
    """
    wanted = set(pool_ids)
    named = tuple(
        record.lease_id for record in occupying if wanted & set(record.pool_ids)
    )
    if not named:
        return None
    charges = {record.lease_id: record for record in occupying}
    return WaitWarrant(
        lease_ids=named,
        resource=CapacityResource.CPUS,
        covers=sum(
            _amount_of(charges[lease_id], CapacityResource.CPUS) for lease_id in named
        ),
        pool_id=pool_ids[0],
    )


def _shortfalls(pools, charges: Sequence[PoolCharge], *, ceiling_only: bool = False):
    """Which dimension of which pool falls short, and by how much.

    With ``ceiling_only`` the booked total is ignored, which answers the
    different question "could this ever be granted on an empty board?".
    """
    found = []
    for charge in charges:
        pool = pools[charge.pool_id]
        booked_cpus = 0.0 if ceiling_only else pool.held_cpus + pool.external_cpus
        booked_memory = 0 if ceiling_only else pool.held_memory_mb
        booked_count = 0 if ceiling_only else pool.held_count
        if booked_cpus + charge.cpus > pool.ceiling_cpus:
            found.append(
                Shortfall(
                    charge.pool_id,
                    CapacityResource.CPUS,
                    needed=charge.cpus,
                    free=max(pool.ceiling_cpus - booked_cpus, 0.0),
                )
            )
        if booked_memory + charge.memory_mb > pool.ceiling_memory_mb:
            found.append(
                Shortfall(
                    charge.pool_id,
                    CapacityResource.MEMORY_MB,
                    needed=float(charge.memory_mb),
                    free=float(max(pool.ceiling_memory_mb - booked_memory, 0)),
                )
            )
        if booked_count + charge.count > pool.ceiling_leases:
            found.append(
                Shortfall(
                    charge.pool_id,
                    CapacityResource.SLOTS,
                    needed=float(charge.count),
                    free=float(max(pool.ceiling_leases - booked_count, 0)),
                )
            )
    return tuple(found)


def _pool_status(pool: PoolRecord, records: Sequence[LeaseRecord]) -> PoolStatus:
    cpus, memory_mb, count = totals_over_leases(records, pool.pool_id)
    return PoolStatus(
        pool_id=pool.pool_id,
        held_cpus=pool.held_cpus,
        held_memory_mb=pool.held_memory_mb,
        held_count=pool.held_count,
        lease_cpus=cpus,
        lease_memory_mb=memory_mb,
        lease_count=count,
        ceiling_cpus=pool.ceiling_cpus,
        ceiling_memory_mb=pool.ceiling_memory_mb,
        ceiling_leases=pool.ceiling_leases,
        ceiling_source=pool.ceiling_source,
        # The sum over the records, beside the ceiling and never divided by
        # it. ``held_count`` is the cache; a leak must not be what a caller is
        # told is in use.
        slots_in_use=count,
    )
