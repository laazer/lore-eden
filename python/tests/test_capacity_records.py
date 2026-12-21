"""The values, and the four claims about them that are easy to get wrong.

Nothing here touches a store. These are the properties a caller reads off a
record or an outcome, and each one is load-bearing somewhere else:

- a claim must say what to do when the board cannot be read, and the type
  system is what makes it say so;
- ``granted``, ``may_start`` and ``metered`` are three different questions, and
  a caller that knows only the first gets the conservative answer;
- freshness lives *inside* a record, so a record round-trips through JSON with
  its clock readings intact;
- a backwards clock is no time elapsed, never a negative interval.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest
from lore_eden.capacity import (
    CLASS_WEIGHTS,
    DEFAULT_LEDGER_NAME,
    DOCKER_POOL_ID,
    HOST_POOL_ID,
    OCCUPYING,
    CapacityProbe,
    CapacityResource,
    CapacitySettings,
    Ceiling,
    CeilingOrigin,
    Claim,
    ClaimOutcome,
    ClaimTooVague,
    EndReason,
    Footprint,
    LeaseRecord,
    LeaseStatus,
    PoolRecord,
    PoolStatus,
    ProbeOutcome,
    Reservation,
    Shortfall,
    StatusChange,
    UnreadableLease,
    UnusableLedgerPolicy,
    elapsed,
    has_passed,
    resolve_ceiling,
    resolve_weights,
)
from lore_eden.capacity.ceiling import MIB

NOON = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)


def a_lease(**kwargs) -> LeaseRecord:
    return LeaseRecord(
        lease_id="lease-1",
        pool_ids=[HOST_POOL_ID],
        holder_label="a suite",
        requested_at=NOON,
        **kwargs,
    )


class TestAClaimMustDeclareWhatAnUnusableLedgerMeans:
    def test_omitting_the_policy_is_a_type_error(self) -> None:
        """Not a validation error and not a default: the mechanism for "a
        declared property of the claim rather than a default" is that the
        constructor will not run without it.

        This is the exact failure the fatsearch survey identifies in both
        surveyed projects — the policy kept outside the interface, in a doc
        comment on one side and one caller's shell wrapper on the other.
        """
        with pytest.raises(TypeError):
            Claim(holder_label="x")

    def test_naming_it_either_way_constructs(self) -> None:
        for policy in UnusableLedgerPolicy:
            assert Claim(holder_label="x", on_unusable_ledger=policy).on_unusable_ledger is policy

    def test_a_claim_is_frozen_so_a_board_cannot_rewrite_the_policy(self) -> None:
        claim = Claim(holder_label="x", on_unusable_ledger=UnusableLedgerPolicy.REFUSE)

        with pytest.raises(dataclasses.FrozenInstanceError):
            claim.on_unusable_ledger = UnusableLedgerPolicy.PROCEED_UNMETERED  # type: ignore[misc]

    def test_the_seams_loregarden_needs_are_fields_rather_than_inventions(self) -> None:
        """`PassRule` and these three are the only extras this package carries
        for the host it was extracted from. A fourth found later is a finding
        against the spec, not something to add during implementation."""
        claim = Claim(
            holder_label="child",
            on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
            covered_cpus=1.0,
            covered_memory_mb=512,
            takes_slot=False,
        )

        assert (claim.covered_cpus, claim.covered_memory_mb, claim.takes_slot) == (1.0, 512, False)


class TestTheFiveOutcomesAnswerThreeDifferentQuestions:
    def test_there_are_exactly_five_and_they_are_these(self) -> None:
        assert {member.name for member in ClaimOutcome} == {
            "GRANTED",
            "QUEUED",
            "DENIED",
            "UNMETERED",
            "LEDGER_UNREACHABLE",
        }

    @pytest.mark.parametrize(
        ("outcome", "granted", "may_start", "metered"),
        [
            (ClaimOutcome.GRANTED, True, True, True),
            (ClaimOutcome.QUEUED, False, False, True),
            (ClaimOutcome.DENIED, False, False, True),
            (ClaimOutcome.UNMETERED, False, True, False),
            (ClaimOutcome.LEDGER_UNREACHABLE, False, False, True),
        ],
    )
    def test_the_three_questions_do_not_collapse_into_one(
        self, outcome, granted, may_start, metered
    ) -> None:
        """A caller that knows only ``granted`` gets the conservative answer.
        Proceeding on an unmetered machine takes saying so twice — once on the
        claim, once by reading ``may_start``."""
        answer = Reservation(outcome=outcome)

        assert (answer.granted, answer.may_start, answer.metered) == (granted, may_start, metered)

    def test_denied_and_unreachable_are_distinguishable_without_parsing_a_string(self) -> None:
        """"The board was read and it does not fit" and "the board could not be
        read" are different facts and must not share a representation."""
        assert ClaimOutcome.DENIED is not ClaimOutcome.LEDGER_UNREACHABLE

    def test_a_queued_answer_never_says_poll_again_immediately(self) -> None:
        """0 would be a spin loop, and ``estimated_wait_seconds`` of 0 would
        read as "soon" when the honest answer is "unknown"."""
        queued = Reservation(
            outcome=ClaimOutcome.QUEUED, position=4, poll_after_seconds=5, estimated_wait_seconds=None
        )

        assert queued.poll_after_seconds > 0
        assert queued.estimated_wait_seconds is None

    def test_the_default_ledger_name_cannot_be_mistaken_for_a_full_machine(self) -> None:
        """The refusal message is built from the ledger's name, so a default
        containing any of these words would report "the board is down" as "the
        machine is full" for every host that never set one."""
        for banned in ("full", "capacity", "cpus", "memory"):
            assert banned not in DEFAULT_LEDGER_NAME.lower()


class TestARecordCarriesItsOwnFreshness:
    def test_the_four_clock_fields_and_the_version_are_fields_on_the_record(self) -> None:
        """Freshness is judged from inside the record. Nothing may read a
        file's mtime or a row's ``updated_at``."""
        for name in ("expires_at", "granted_at", "last_renewed_at", "record_version"):
            assert name in LeaseRecord.model_fields

    def test_a_record_round_trips_through_json_with_its_instants_intact(self) -> None:
        """The file store writes exactly this, whole, through a temp file and
        ``os.replace``."""
        original = a_lease(
            status=LeaseStatus.HELD,
            granted_at=NOON,
            expires_at=NOON + timedelta(minutes=15),
            last_renewed_at=NOON,
            record_version=7,
            end_reason=None,
            compose_project="my-stack",
        )

        restored = LeaseRecord.model_validate_json(original.model_dump_json())

        assert restored == original
        assert restored.expires_at == NOON + timedelta(minutes=15)

    def test_a_lease_surfaces_the_holder_identity_a_host_needs_to_check_itself(self) -> None:
        """The reclaim path deliberately cannot ask Docker whether a holder's
        containers are still up. It makes that check *possible* instead, by
        carrying what the holder declared."""
        lease = a_lease(holder_pid=4321, holder_pgid=4321, compose_project="loremaker-e2e")

        assert (lease.holder_pid, lease.holder_pgid) == (4321, 4321)
        assert lease.compose_project == "loremaker-e2e"

    def test_an_orphaned_lease_still_counts_against_the_ceiling(self) -> None:
        """Its containers are confirmed to still be running, so the machine
        really is that busy. Freeing it would over-book a loaded box."""
        assert set(OCCUPYING) == {LeaseStatus.HELD, LeaseStatus.ORPHANED}

    def test_a_status_change_can_leave_the_status_alone(self) -> None:
        """What makes a renewal possible without naming ``HELD`` — which is
        what keeps ``HELD`` written in exactly one function of the board."""
        change = StatusChange(last_renewed_at=NOON)

        assert change.to_status is None

    def test_an_unreadable_record_is_a_value_rather_than_only_an_exception(self) -> None:
        item = UnreadableLease(path="/tmp/leases/abc.json", error="Expecting value")

        assert item.path.endswith("abc.json")
        assert item.error


class TestABackwardsClockIsNoTimeElapsed:
    def test_a_forward_interval_is_itself(self) -> None:
        assert elapsed(NOON, NOON + timedelta(minutes=5)) == timedelta(minutes=5)

    def test_a_backwards_step_is_zero_rather_than_negative(self) -> None:
        """``time.monotonic()`` is not an option: it is process-local and
        cannot be stored in a record or compared across hosts. So the clock can
        step backwards, and without the clamp every waiter believes its turn has
        come — the one arithmetic error that turns a fair queue into a
        stampede."""
        assert elapsed(NOON, NOON - timedelta(hours=1)) == timedelta(0)

    def test_the_same_instant_is_zero(self) -> None:
        assert elapsed(NOON, NOON) == timedelta(0)

    def test_a_naive_instant_is_read_as_the_utc_it_already_is(self) -> None:
        assert elapsed(NOON.replace(tzinfo=None), NOON + timedelta(minutes=1)) == timedelta(minutes=1)

    def test_an_expiry_in_the_future_has_not_passed(self) -> None:
        assert has_passed(NOON + timedelta(minutes=1), NOON) is False
        assert has_passed(NOON - timedelta(minutes=1), NOON) is True

    def test_a_lease_with_no_expiry_has_not_expired(self) -> None:
        assert has_passed(None, NOON) is False


class TestPricingRefusesHalfAPrice:
    def test_explicit_weights_win_over_the_named_size(self) -> None:
        assert resolve_weights(Footprint.HEAVY, cpus=0.25, memory_mb=64) == (0.25, 64)

    @pytest.mark.parametrize(("cpus", "memory_mb"), [(1.0, 0), (0.0, 512)])
    def test_half_a_price_is_as_much_of_an_error_as_none(self, cpus, memory_mb) -> None:
        """A silent default under-books the machine on exactly the claims whose
        caller did not think about size — the ones most likely to be large."""
        with pytest.raises(ClaimTooVague):
            resolve_weights(Footprint.CUSTOM, cpus=cpus, memory_mb=memory_mb)

    def test_a_footprint_with_no_weights_is_refused_by_name(self) -> None:
        with pytest.raises(ClaimTooVague) as caught:
            resolve_weights(Footprint.NONE)

        assert "none" in str(caught.value)

    @pytest.mark.parametrize("footprint", sorted(CLASS_WEIGHTS, key=lambda f: f.value))
    def test_every_named_size_resolves(self, footprint) -> None:
        cpus, memory_mb = resolve_weights(footprint)

        assert cpus > 0 and memory_mb > 0


class TestWhatStatusReportsAboutALeak:
    def test_a_pool_whose_totals_match_its_leases_is_reconciled(self) -> None:
        status = _pool_status(held=(2.0, 2048, 2), leases=(2.0, 2048, 2))

        assert status.reconciled is True
        assert status.discrepancy_cpus == 0

    def test_an_over_counting_pool_shows_the_discrepancy_rather_than_hiding_it(self) -> None:
        """If a host never reconciles, a leak persists and capacity slowly
        disappears. Reporting it is what makes not reconciling an informed
        choice rather than a mystery."""
        status = _pool_status(held=(3.0, 3072, 3), leases=(2.0, 2048, 2))

        assert status.reconciled is False
        assert (status.discrepancy_cpus, status.discrepancy_memory_mb, status.discrepancy_count) == (
            1.0,
            1024,
            1,
        )

    def test_a_shortfall_says_which_dimension_fell_short(self) -> None:
        short = Shortfall(HOST_POOL_ID, CapacityResource.MEMORY_MB, needed=4096.0, free=1024.0)

        assert short.resource is CapacityResource.MEMORY_MB
        assert short.needed > short.free


class TestTheCeilingValue:
    def test_an_unknown_ceiling_is_not_a_known_one(self) -> None:
        unknown = Ceiling(cpus=0.0, memory_mb=0, leases=0, source=CeilingOrigin.UNKNOWN)

        assert unknown.known is False

    @pytest.mark.parametrize(
        "origin", [CeilingOrigin.PROBE, CeilingOrigin.STALE_PROBE, CeilingOrigin.CONFIG_OVERRIDE]
    )
    def test_every_other_source_is_usable(self, origin) -> None:
        assert Ceiling(cpus=1.0, memory_mb=1, leases=1, source=origin).known is True

    def test_a_pool_starts_unmeasured_rather_than_unbounded(self) -> None:
        """Zero is not "no limit". A fresh pool row must refuse admission."""
        fresh = PoolRecord(pool_id=DOCKER_POOL_ID)

        assert fresh.ceiling_source is CeilingOrigin.UNKNOWN
        assert (fresh.ceiling_cpus, fresh.ceiling_memory_mb, fresh.ceiling_leases) == (0.0, 0, 0)
        assert fresh.next_position == 1

    def test_an_end_reason_tells_a_release_from_a_reclaim(self) -> None:
        """"It was reclaimed" and "the holder gave it back" look identical in a
        row and mean opposite things to whoever is reading the board."""
        assert EndReason.RELEASED is not EndReason.TTL_EXPIRED
        assert {"RELEASED", "TTL_EXPIRED", "PID_GONE", "FORCE_RELEASED"} <= {
            member.name for member in EndReason
        }


def _pool_status(*, held, leases) -> PoolStatus:
    return PoolStatus(
        pool_id=HOST_POOL_ID,
        held_cpus=held[0],
        held_memory_mb=held[1],
        held_count=held[2],
        lease_cpus=leases[0],
        lease_memory_mb=leases[1],
        lease_count=leases[2],
        ceiling_cpus=8.0,
        ceiling_memory_mb=8192,
        ceiling_leases=4,
        ceiling_source=CeilingOrigin.CONFIG_OVERRIDE,
    )


# ---- AC10: the ceiling says per dimension where its number came from ----

#: The four rungs of ``resolve_ceiling``'s ladder, each reached through the
#: ladder itself rather than hand-built, so the table below is asserted against
#: the ceilings a board actually produces.
def _rung(name: str) -> Ceiling:
    settings = CapacitySettings(
        ceiling_cpus=2.0 if name == "config" else 0.0,
        ceiling_memory_mb=2048 if name == "config" else 0,
        max_leases=4,
        headroom=1.0,
    )
    good = _ProbeSource(CapacityProbe(outcome=ProbeOutcome.OK, ncpu=1, mem_total_bytes=MIB * 1024))
    bad = _ProbeSource(
        CapacityProbe(outcome=ProbeOutcome.DAEMON_UNREACHABLE, error="the daemon is not there")
    )
    if name == "config":
        return resolve_ceiling(settings=settings, now=NOON, source=good)
    if name == "probe":
        return resolve_ceiling(settings=settings, now=NOON, source=good)
    if name == "stale":
        earlier = resolve_ceiling(settings=settings, now=NOON, source=good)
        return resolve_ceiling(settings=settings, now=NOON, source=bad, previous=earlier)
    return resolve_ceiling(settings=settings, now=NOON, source=bad)


class _ProbeSource:
    def __init__(self, probe: CapacityProbe) -> None:
        self._probe = probe

    def probe(self) -> CapacityProbe:
        return self._probe


#: One cell per rung per resource. The ``PROBE``/``SLOTS`` cell is the only one
#: that differs from ``Ceiling.source``, and it is the whole of the defect AC10
#: names: ``derived_ceiling`` reads ``cpus``/``memory_mb`` off the probe while
#: ``leases`` comes from ``CapacitySettings.max_leases``.
ORIGIN_TABLE = {
    ("config", CapacityResource.CPUS): CeilingOrigin.CONFIG_OVERRIDE,
    ("config", CapacityResource.MEMORY_MB): CeilingOrigin.CONFIG_OVERRIDE,
    ("config", CapacityResource.SLOTS): CeilingOrigin.CONFIG_OVERRIDE,
    ("probe", CapacityResource.CPUS): CeilingOrigin.PROBE,
    ("probe", CapacityResource.MEMORY_MB): CeilingOrigin.PROBE,
    ("probe", CapacityResource.SLOTS): CeilingOrigin.CONFIG_OVERRIDE,
    ("stale", CapacityResource.CPUS): CeilingOrigin.STALE_PROBE,
    ("stale", CapacityResource.MEMORY_MB): CeilingOrigin.STALE_PROBE,
    ("stale", CapacityResource.SLOTS): CeilingOrigin.STALE_PROBE,
    ("unknown", CapacityResource.CPUS): CeilingOrigin.UNKNOWN,
    ("unknown", CapacityResource.MEMORY_MB): CeilingOrigin.UNKNOWN,
    ("unknown", CapacityResource.SLOTS): CeilingOrigin.UNKNOWN,
}


class TestTheCeilingSaysPerDimensionWhereItsNumberCameFrom:
    """AC10. One ``source`` field describes three numbers with two different
    provenances, which is why a probed one-cpu machine and a board capped at
    one slot by configuration were previously indistinguishable.

    All four rungs, because ``resolve_ceiling`` is reached on four paths and a
    test that exercises only two leaves half the table unasserted — and the two
    it would skip are the two the plan stage's own checkpoint got wrong.
    """

    @pytest.mark.parametrize(
        ("rung", "resource"), sorted(ORIGIN_TABLE, key=lambda key: (key[0], key[1].value))
    )
    def test_every_cell_of_the_four_by_three_table(
        self, rung: str, resource: CapacityResource
    ) -> None:
        ceiling = _rung(rung)

        assert ceiling.origin_of(resource) is ORIGIN_TABLE[(rung, resource)]

    def test_the_probe_rung_is_the_one_cell_that_differs_from_the_single_source(
        self,
    ) -> None:
        """Stated as its own case so the defect is named rather than buried in
        a parametrised sweep: on every other cell ``origin_of`` agrees with
        ``source``, and on this one it must not."""
        probed = _rung("probe")

        assert probed.source is CeilingOrigin.PROBE
        assert probed.origin_of(CapacityResource.CPUS) is probed.source
        assert probed.origin_of(CapacityResource.MEMORY_MB) is probed.source
        assert probed.origin_of(CapacityResource.SLOTS) is not probed.source

    def test_the_unknown_rung_claims_nothing_for_an_operator(self) -> None:
        """``leases`` is ``0`` there as a documented fail-closed sentinel.
        Reporting it operator-set would say somebody chose zero slots, and
        would contradict ``known``, already ``False``."""
        unmeasured = _rung("unknown")

        assert unmeasured.known is False
        assert unmeasured.leases == 0
        assert unmeasured.origin_of(CapacityResource.SLOTS) is CeilingOrigin.UNKNOWN
        assert unmeasured.origin_of(CapacityResource.SLOTS).operator_set is False

    def test_the_stale_rung_does_not_claim_the_current_settings(self) -> None:
        """Every number on that rung is read back from ``previous``, so a
        ``CONFIG_OVERRIDE`` on its slot count would assert today's settings
        where the number is an earlier settings read."""
        stale = _rung("stale")

        assert stale.probed_at == NOON
        assert stale.error != ""
        assert stale.origin_of(CapacityResource.SLOTS) is CeilingOrigin.STALE_PROBE

    @pytest.mark.parametrize(
        ("origin", "discovered", "operator_set"),
        [
            (CeilingOrigin.PROBE, True, False),
            (CeilingOrigin.STALE_PROBE, True, False),
            (CeilingOrigin.CONFIG_OVERRIDE, False, True),
            (CeilingOrigin.UNKNOWN, False, False),
        ],
    )
    def test_discovered_and_operator_set_are_a_pair_and_not_a_boolean(
        self, origin: CeilingOrigin, discovered: bool, operator_set: bool
    ) -> None:
        """A consumer must be able to see *neither*, which one boolean cannot
        express: ``not discovered`` does not imply an operator chose it."""
        assert origin.discovered is discovered
        assert origin.operator_set is operator_set
        assert not (origin.discovered and origin.operator_set)

    def test_a_probed_machine_and_a_configured_cap_are_told_apart(self) -> None:
        """The pair AC10 names, read through ``PoolStatus.origin_of`` — the
        same answer off the reported value rather than off the ceiling."""
        probed = _pool_status_with(CeilingOrigin.PROBE)
        configured = _pool_status_with(CeilingOrigin.CONFIG_OVERRIDE)

        assert probed.origin_of(CapacityResource.CPUS) is CeilingOrigin.PROBE
        assert probed.origin_of(CapacityResource.CPUS).discovered is True
        assert configured.origin_of(CapacityResource.CPUS) is CeilingOrigin.CONFIG_OVERRIDE
        assert configured.origin_of(CapacityResource.CPUS).operator_set is True
        # And on the probed board the slot count is still the operator's.
        assert probed.origin_of(CapacityResource.SLOTS).operator_set is True


def _pool_status_with(origin: CeilingOrigin) -> PoolStatus:
    return PoolStatus(
        pool_id=HOST_POOL_ID,
        held_cpus=1.0,
        held_memory_mb=1024,
        held_count=1,
        lease_cpus=1.0,
        lease_memory_mb=1024,
        lease_count=1,
        ceiling_cpus=1.0,
        ceiling_memory_mb=1024,
        ceiling_leases=1,
        ceiling_source=origin,
        slots_in_use=1,
    )
