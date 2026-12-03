"""When will I go: the read-side line, as pure functions over records.

``board.py`` answers *may I go?*. This module answers *when?* from the same
single lease scan the board already takes, and it is pure: no store, no clock,
no mutation. Nothing here may write — a derivation reaching for
``take_position`` to learn where a line starts would move the arrival counter
on every poll, so the next claimant's ticket jumps by the number of times
anybody looked.

## The projection walks the line; it does not divide

``depth × mean_hold / slots`` is the obvious formula and it is wrong here. This
is a two-dimensional weighted ledger — a charge carries cpus *and* memory *and*
a slot — so three small releases can unblock a small waiter while never
unblocking a large one. :func:`queues_over` therefore walks the line the way
``CapacityBoard.drain`` does: each holder's release hands its charge back at its
own predicted horizon, each waiter starts at the first moment its whole charge
fits, and a promoted waiter then becomes a holder with a horizon of its own.

**A holder with no prediction makes every waiter behind it unknown rather than
being skipped.** Skipping it would quietly predict a queue that cannot move.

## The history counts clean releases only

``end_reason in CLEAN_RELEASES`` — ``RELEASED`` and ``RUN_COMPLETED``.
``TTL_EXPIRED`` and ``ABANDONED`` record the moment a reaper *noticed*, not the
moment the work finished, and ``PID_GONE`` and ``FORCE_RELEASED`` are a third
party noticing by the same argument. Folded in, they teach the estimator that
every claim lasts exactly one TTL — and the no-history case still reports
absent, so the defect is invisible unless a test asserts on a populated
estimate. The source project measured it in production.

Three further shapes no ``end_reason`` filter excludes are thrown out by
:func:`hold_history`: a hold with no ``granted_at``, one with no
``released_at``, and one whose release precedes or equals its grant. A
*negative* hold is the one that matters — folded into a mean it drags every
estimate on the board down, so a caller is told its turn comes sooner than it
does.

## The mean, not the median

A wait is a sum of holds and the sum's expected value is the sum of the means.
Medians summed down a line of eight fall short eight times — loregarden's
back-test over 1375 estimates.

## Grouped by counter pool before it is ranked

A place in line comes from ``store.take_position``, which is **per counter
pool**: two counters contribute two independent monotonic sequences, so sorting
every waiting record into one flat tuple weaves two lines together. Grouping
has to precede ranking, and the board's flat ``waiting`` tuple is not the
input. The reported rank is 1-based within its own queue and bears no relation
to the stored arrival ticket, which comes off a counter that never resets.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime

from lore_eden.capacity.clock import as_utc
from lore_eden.capacity.outcomes import QueuePlace, QueueStatus, WaitEstimate
from lore_eden.capacity.policies import DomainSpec, GrantPolicy, MixedPolicyClaim, policy_for
from lore_eden.capacity.records import (
    OCCUPYING,
    Calibration,
    EndReason,
    Footprint,
    LeaseRecord,
    LeaseStatus,
    LimitKind,
    OrderGuarantee,
    PoolRecord,
    WaitBasis,
    charged_cpus,
    charged_memory_mb,
)

#: How many of a footprint's most recent clean holds the mean is taken over.
#: Latest-N rather than a time window on purpose: a suite that took twenty
#: minutes a fortnight ago takes forty-five now, and a window keeps quoting the
#: twenty while an N drops it as soon as five newer runs exist.
RECENT_HOLDS = 10

#: Below this many clean holds of a footprint there is no prediction and the
#: estimate falls to a TTL bound, or to an admitted absence. One sample is a
#: coincidence, not a mean.
ENOUGH_HOLDS = 3

CALIBRATIONS = {
    "RECENT_HOLDS": Calibration(
        kind=LimitKind.LATENCY,
        measurement=(
            "ported from loregarden, never measured here. This package has no "
            "production ledger to replay, so the figure is carried with its "
            "shape — latest-N rather than a time window — and not re-derived"
        ),
        sample=(
            "none taken here; loregarden chose it against its own hold history "
            "and this package has none to back-test against"
        ),
        guards=(
            "a mean that keeps quoting a suite's duration from before it grew, "
            "which is what a time window does once a project's runs lengthen"
        ),
    ),
    "ENOUGH_HOLDS": Calibration(
        kind=LimitKind.POLICY,
        measurement=(
            "ported from loregarden, never measured here. The floor below which "
            "a mean is one run's luck rather than a prediction; no sample in "
            "this package was used to pick it"
        ),
        sample="none taken here; loregarden's figure, carried unchanged",
        guards=(
            "a single hold presented as a forecast, which is how the first run "
            "of a new footprint sets every estimate behind it"
        ),
    ),
}

#: The two reasons a hold ended because the work finished. Every other reason
#: is somebody else noticing: a reaper, an operator, a liveness probe.
CLEAN_RELEASES = frozenset({EndReason.RELEASED, EndReason.RUN_COMPLETED})

#: Weakest wins. A chain is no stronger than its weakest link, so one
#: TTL-predicted holder anywhere in it makes the whole chain a bound.
#: ``EMPTY_LINE`` never meets another basis — it is reached only where there is
#: no line — and sits at the strong end so it can never drag one down.
_WEAKNESS = {
    WaitBasis.EMPTY_LINE: 0,
    WaitBasis.OBSERVED_LEASE_DURATIONS: 1,
    WaitBasis.TTL_BOUND: 2,
    WaitBasis.RACE_ORDER: 3,
    WaitBasis.NO_HISTORY: 4,
}

#: Against binary representation, not against arithmetic error: a charge summed
#: back and subtracted again lands a hair either side of the figure it started
#: at, and a waiter that fits exactly must not be told it does not.
_EPSILON = 1e-9


def hold_history(
    records: Sequence[LeaseRecord],
) -> dict[Footprint, tuple[float, ...]]:
    """Each footprint's most recent clean hold durations, longest-ago last.

    Keyed by footprint and **not widened**: a chain mixing a footprint with a
    history and one without is the only arrangement in which a wait genuinely
    mixes two bases, and borrowing a ``SERVICE`` mean to predict a ``STACK``
    hold would quietly erase it.

    Read off the records the caller already holds. ``status()`` scans every
    record including released ones, so this costs no store call at all; a
    ``leases(statuses=(RELEASED,))`` here would be a second full read on the
    one call every waiting claimant makes repeatedly.
    """
    found: dict[Footprint, list[tuple[datetime, str, float]]] = {}
    for record in records:
        if record.end_reason not in CLEAN_RELEASES:
            continue
        if record.granted_at is None or record.released_at is None:
            continue
        released = as_utc(record.released_at)
        seconds = (released - as_utc(record.granted_at)).total_seconds()
        if seconds <= 0:
            # A hold that ended before or at the instant it was granted. No
            # clock produces one; a clock that stepped backwards between the
            # grant and the release does, and so does a record written by
            # another version of this package.
            continue
        found.setdefault(record.footprint, []).append(
            (released, record.lease_id, seconds)
        )
    return {
        footprint: tuple(
            seconds
            for _, _, seconds in sorted(holds, key=lambda hold: hold[:2], reverse=True)[
                :RECENT_HOLDS
            ]
        )
        for footprint, holds in found.items()
    }


def mean_hold(
    history: Mapping[Footprint, tuple[float, ...]], footprint: Footprint
) -> float | None:
    """The plain mean of this footprint's recent clean holds, or ``None``.

    ``None`` below :data:`ENOUGH_HOLDS` samples rather than a mean of one.
    """
    holds = history.get(footprint, ())
    if len(holds) < ENOUGH_HOLDS:
        return None
    return sum(holds) / len(holds)


def queues_over(
    *,
    records: Sequence[LeaseRecord],
    pools: Mapping[str, PoolRecord],
    domains: Sequence[DomainSpec],
    now: datetime,
) -> tuple[QueueStatus, ...]:
    """One :class:`QueueStatus` per counter pool that has somebody waiting.

    No zero-depth placeholder for a counter with nothing waiting: an empty line
    is read off ``queues == ()`` and off ``BoardStatus.clear``, which is what
    keeps "nobody is waiting" and "there is a line here of length nothing" from
    being two spellings of one answer.

    The tuple is ordered by counter pool id — an order the board decides, so
    two boards carrying the same two lines report them the same way round
    whatever order their stores hand the rows back in. Iterating a grouping
    keyed in row order would make ``queues[0]`` mean whichever line the store
    happened to mention first.
    """
    waiting = [record for record in records if record.status is LeaseStatus.WAITING]
    if not waiting:
        return ()
    occupying = [record for record in records if record.status in OCCUPYING]
    history = hold_history(records)
    lines: dict[str, list[LeaseRecord]] = {}
    promises: dict[str, list[GrantPolicy | None]] = {}
    for record in waiting:
        policy = _policy_of(domains, record)
        counter = _counter_of(policy, record)
        lines.setdefault(counter, []).append(record)
        promises.setdefault(counter, []).append(policy)
    return tuple(
        _line_of(
            counter,
            lines[counter],
            promises[counter],
            occupying=occupying,
            pools=pools,
            history=history,
            now=now,
        )
        for counter in sorted(lines)
    )


def board_clear(queues: Sequence[QueueStatus]) -> WaitEstimate:
    """When the whole machine's lines have drained: the latest of them.

    The latest, never the nearest. A board reporting the nearest tells a caller
    the machine is free at a moment one of its lines is still being served.

    ``EMPTY_LINE`` exactly when there is no line. A board that could not be
    read reports neither of these — it never reaches here, and its answer is
    ``BoardStatus.clear``'s own default, an admitted absence.
    """
    if not queues:
        return WaitEstimate(0.0, WaitBasis.EMPTY_LINE)
    basis = weakest(queue.clear.basis for queue in queues)
    if any(queue.clear.seconds is None for queue in queues):
        return WaitEstimate(None, basis)
    return WaitEstimate(
        max(float(queue.clear.seconds or 0.0) for queue in queues), basis
    )


def weakest(bases: Iterable[WaitBasis]) -> WaitBasis:
    """The weakest of several bases, which is what a chain of them is worth."""
    found = sorted(bases, key=lambda basis: _WEAKNESS[basis], reverse=True)
    return found[0] if found else WaitBasis.NO_HISTORY


# ---- grouping ------------------------------------------------------------


def _policy_of(
    domains: Sequence[DomainSpec], record: LeaseRecord
) -> GrantPolicy | None:
    """The policy governing this stored record, or ``None`` if it straddles two.

    ``None`` rather than a raise: ``status()`` is the one entry point that
    never raises, and a record naming two differently governed pools is
    exactly the kind of damage an operator reads the board to find. A line
    holding one is reported with its order degraded rather than not at all.
    """
    try:
        return policy_for(domains, list(record.pool_ids))
    except MixedPolicyClaim:
        return None


def _counter_of(policy: GrantPolicy | None, record: LeaseRecord) -> str:
    """Which counter handed out this record's place in line."""
    if policy is not None:
        counter = policy.counter_pool(list(record.pool_ids))
        if counter:
            return counter
    return record.pool_ids[0] if record.pool_ids else ""


def _promise_of(promises: Sequence[GrantPolicy | None]) -> tuple[OrderGuarantee, str]:
    """What one line promises about its order, and why.

    A queue is keyed by counter pool and an order is promised by a *domain*,
    and those are not the same key: a ``FifoQueue`` may be registered against
    another pool's counter, so one line can hold a claimant whose order is
    promised and one whose order is a race. The honest answer for that line is
    the weaker promise — calling it first-come would invent a place for a
    claimant that was never offered one.
    """
    known = [policy for policy in promises if policy is not None]
    if len(known) != len(promises):
        return (
            OrderGuarantee.RACE,
            "this line holds a claim naming pools that two domains govern, so "
            "nothing here promises the order it will be served in",
        )
    orders = {policy.order for policy in known}
    if len(orders) == 1:
        return (known[0].order, known[0].order_reason)
    return (
        OrderGuarantee.RACE,
        "this counter serves claimants of more than one domain and they do not "
        "promise the same order, so the line is only as strong as the weakest "
        "of them: "
        + "; ".join(sorted({policy.order_reason for policy in known})),
    )


def _line_of(
    counter: str,
    waiters: Sequence[LeaseRecord],
    promises: Sequence[GrantPolicy | None],
    *,
    occupying: Sequence[LeaseRecord],
    pools: Mapping[str, PoolRecord],
    history: Mapping[Footprint, tuple[float, ...]],
    now: datetime,
) -> QueueStatus:
    """One counter pool's line: ranked, walked, and told what it is worth."""
    order, reason = _promise_of(promises)
    # Ranked off the records' own arrival tickets, never off the order the
    # store scanned in: ``scan_leases`` promises no order at all.
    ranked = sorted(waiters, key=lambda record: (record.position, record.lease_id))
    if order is not OrderGuarantee.FIFO:
        # No place and no wait is invented. Walking a line whose order is a
        # race would produce a number with no meaning, and the depth is still
        # a fact about the board: a race domain knows how many are waiting.
        absent = WaitEstimate(None, WaitBasis.RACE_ORDER)
        return QueueStatus(
            counter_pool_id=counter,
            depth=len(ranked),
            order=order,
            order_reason=reason,
            clear=absent,
            places=tuple(
                QueuePlace(lease_id=record.lease_id, place=0, wait=absent)
                for record in ranked
            ),
        )
    waits = _walk(ranked, occupying=occupying, pools=pools, history=history, now=now)
    places = tuple(
        QueuePlace(lease_id=record.lease_id, place=place, wait=wait)
        for place, (record, wait) in enumerate(zip(ranked, waits, strict=True), start=1)
    )
    return QueueStatus(
        counter_pool_id=counter,
        depth=len(ranked),
        order=order,
        order_reason=reason,
        clear=_clear_of(waits),
        places=places,
    )


def _clear_of(waits: Sequence[WaitEstimate]) -> WaitEstimate:
    """When this line has drained: the moment its last waiter starts.

    The identity AC2 names, and it is checkable rather than commented. A line
    holding one member it cannot predict reports no clear time at all: the
    maximum over the numbers that happen to be there is the moment its *second
    to last* member starts, which is not a bound, is not declared as anything
    but a forecast, and is wrong in the one direction a caller acts on.
    """
    basis = weakest(wait.basis for wait in waits)
    if not waits or any(wait.seconds is None for wait in waits):
        return WaitEstimate(None, basis)
    return WaitEstimate(max(float(wait.seconds or 0.0) for wait in waits), basis)


# ---- the walk ------------------------------------------------------------


def _walk(
    ranked: Sequence[LeaseRecord],
    *,
    occupying: Sequence[LeaseRecord],
    pools: Mapping[str, PoolRecord],
    history: Mapping[Footprint, tuple[float, ...]],
    now: datetime,
) -> tuple[WaitEstimate, ...]:
    """Serve this line against predicted releases, and report when each starts.

    The same shape as ``drain``, run forward over horizons instead of over the
    books: every holder hands its charge back at its own predicted moment,
    each waiter starts at the first moment its whole charge fits, and a waiter
    that starts becomes a holder with a horizon of its own — which is why a
    line of three behind two holders is served at *t*, *t* and *2t* rather
    than all at *t*.

    Strict head of line, as the board itself serves: the walk never looks past
    a waiter that does not fit for something smaller behind it.
    """
    wanted = {pool_id for record in ranked for pool_id in record.pool_ids}
    free = {
        pool_id: _free_of(pools[pool_id], occupying)
        for pool_id in wanted
        if pool_id in pools
    }
    # Only the holders that could free something this line needs. A holder on
    # an unrelated pool hands its charge back where nobody in this line is
    # waiting for it, and letting it advance the clock would report a line
    # moving at a moment nothing about it changed.
    horizons = [
        _horizon_of(record, history=history, now=now)
        for record in occupying
        if wanted & set(record.pool_ids)
    ]
    found: list[WaitEstimate] = []
    basis = WaitBasis.OBSERVED_LEASE_DURATIONS
    moment = 0.0
    stalled = False
    for record in ranked:
        while not stalled and not _fits(record, free):
            index = _earliest(horizons)
            if index is None or horizons[index][0] is None:
                # Nothing left that is going to happen, or the next thing to
                # happen has no predicted moment. Either way this claim and
                # every claim behind it is unknown — skipping the holder would
                # quietly predict a queue that cannot move.
                stalled = True
                break
            at, holder_basis, holder = horizons.pop(index)
            moment = max(moment, float(at or 0.0))
            basis = weakest((basis, holder_basis))
            _settle(free, holder, sign=1.0)
        if stalled:
            found.append(WaitEstimate(None, WaitBasis.NO_HISTORY))
            continue
        found.append(WaitEstimate(float(moment), basis))
        _settle(free, record, sign=-1.0)
        # It is a holder now, and the claim behind it waits on this too. A
        # waiting record carries no ``expires_at``, so its own horizon is its
        # footprint's history or nothing at all.
        own, own_basis, _ = _horizon_of(record, history=history, now=now)
        horizons.append(
            (None if own is None else moment + own, own_basis, record)
        )
    return tuple(found)


def _horizon_of(
    record: LeaseRecord,
    *,
    history: Mapping[Footprint, tuple[float, ...]],
    now: datetime,
) -> tuple[float | None, WaitBasis, LeaseRecord]:
    """When this holder is expected to free its charge, and what that is worth.

    History first, then the TTL, then an admitted absence. The TTL rung exists
    because ``expires_at`` is already on the record: the alternative to a
    declared upper bound is not "no answer", it is discarding an answer we
    hold — and a board that has granted leases but released none would
    otherwise have nothing at all to say at the one moment a caller most wants
    a number. It is reported as a **bound**, never as a forecast.

    A horizon already in the past is ``0.0``, not negative: an expired lease is
    collected by ``reclaim_expired`` and by nothing else, so a holder past its
    own ``expires_at`` is a state the board has to answer for.
    """
    predicted = mean_hold(history, record.footprint)
    if predicted is not None:
        return (predicted, WaitBasis.OBSERVED_LEASE_DURATIONS, record)
    if record.expires_at is not None:
        remaining = (as_utc(record.expires_at) - now).total_seconds()
        return (max(remaining, 0.0), WaitBasis.TTL_BOUND, record)
    return (None, WaitBasis.NO_HISTORY, record)


def _earliest(
    horizons: Sequence[tuple[float | None, WaitBasis, LeaseRecord]],
) -> int | None:
    """The index of the next thing to happen, preferring one with a moment.

    An unpredictable holder is reached only once every predicted release has
    been taken, so a line that one of them blocks still reports every waiter
    the predicted releases are enough to serve.
    """
    numbered = [
        index for index, horizon in enumerate(horizons) if horizon[0] is not None
    ]
    if numbered:
        return min(
            numbered,
            key=lambda index: (horizons[index][0], horizons[index][2].lease_id),
        )
    return 0 if horizons else None


def _free_of(pool: PoolRecord, occupying: Sequence[LeaseRecord]) -> list[float]:
    """What is free on this pool right now: cpus, mebibytes, slots.

    Summed over the records rather than read off the cached totals, which is
    the same choice ``PoolStatus.slots_in_use`` makes and for the same reason —
    a cache that has leaked must not be what a caller is told is in use. The
    charge is read through ``charged_cpus``/``charged_memory_mb`` so this and
    the board's own booking cannot disagree about what a record costs.

    Measured external load is subtracted and never handed back: no lease holds
    it, so no release frees it.
    """
    free = [
        pool.ceiling_cpus - pool.external_cpus,
        float(pool.ceiling_memory_mb),
        float(pool.ceiling_leases),
    ]
    for record in occupying:
        if pool.pool_id not in record.pool_ids:
            continue
        taken = _charge_of(record)
        free = [have - cost for have, cost in zip(free, taken, strict=True)]
    return free


def _charge_of(record: LeaseRecord) -> tuple[float, float, float]:
    """What one record costs each pool it names, net of its own cover."""
    return (
        max(charged_cpus(record) - record.covered_cpus, 0.0),
        float(max(charged_memory_mb(record) - record.covered_memory_mb, 0)),
        1.0 if record.takes_slot else 0.0,
    )


def _fits(record: LeaseRecord, free: Mapping[str, list[float]]) -> bool:
    """Whether this claim's whole charge fits every pool it names, right now.

    A pool with no ceiling in hand is treated as unconstrained rather than as
    full: this is a report, and refusing to answer for a pool nobody
    registered would report a line as unpredictable for a reason that has
    nothing to do with the line.
    """
    taken = _charge_of(record)
    for pool_id in record.pool_ids:
        have = free.get(pool_id)
        if have is None:
            continue
        if any(cost - room > _EPSILON for room, cost in zip(have, taken, strict=True)):
            return False
    return True


def _settle(
    free: dict[str, list[float]], record: LeaseRecord, *, sign: float
) -> None:
    """Hand this record's charge back (``sign=1``) or take it (``sign=-1``)."""
    taken = _charge_of(record)
    for pool_id in record.pool_ids:
        have = free.get(pool_id)
        if have is None:
            continue
        free[pool_id] = [room + sign * cost for room, cost in zip(have, taken, strict=True)]
