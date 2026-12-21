"""Authority-classified capability scope — the policy level.

Spec: artifact `2d3b94ae-d67f-4eef-8200-f4cdb9dfdeee` on
`lor-shared-groundwork-153`, requirements R1–R6, R11 and R12. Every test below
names the criterion it closes (`R4-AC-b` and the like) in its docstring, so a
reviewer can walk the spec's criterion map against this file. The surfaces —
the MCP tools, the CLI, the persisted store — are in
`test_guarded_settings_surfaces.py`; nothing here touches a file or a server.

Four properties of this file are deliberate and load-bearing.

**Every `Refusal` is obtained from `decide`, never constructed by hand.** A
refusal is a value the policy produces, and a test that built one itself would
pass against a `decide` that never produced that shape. The renderer tests
(R5) therefore also pin that each of the six `RefusalReason` members is
*reachable*, which a hand-built `Refusal` would not.

**Both restriction senses are asserted both ways.** R4-AC-a and R4-AC-b are
four outcomes, not two. A build that hard-codes `proposed < current` as
tightening satisfies AC2's own one-setting wording and is wrong for a rate
brake; `test_a_rate_brake_tightens_upward` is the assertion that fails it
(R12-AC-b).

**No test asserts on a module's own source text** (R12-AC-h). The one
source-derived assertion is R1-AC-c's import list, taken from the module's AST
— the same property `test_capability_tokens.py`'s R1-AC-f asserts — rather than
a substring search for a forbidden call, which is unfalsifiable in a module
whose own vocabulary is environment-shaped.

**The `TestR4DirectionGateAdversarial` and `TestR6StaleValuesAdversarial`
classes are the test-break stage's** (`run_378365`). The suite above has one
test per row of R4's decision table and none for the order *between* rows,
which is where a cheap-check-first bug lives; those classes are the order, the
falsy edges and the hostile stored key.

**The catalogue is test data, declared here** (R2-AC-c). `allow_private`,
`plain_host_pace_ms` and `batch_parallel` are fatsearch's names, used as test
data where their provenance is the point. D3 says the catalogue is host-
supplied, so no shipped module carries them.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import os
import sys
from enum import Enum
from pathlib import Path

import lore_eden.security
import pytest
from lore_eden.git import run_git
from lore_eden.security import authority as authority_module
from lore_eden.security.authority import (
    Authority,
    AuthorityPolicy,
    CapabilityRule,
    Decision,
    Refusal,
    RefusalReason,
    Restriction,
    StaleValue,
    Surface,
    removal_command,
    removal_is_permitted,
    render_refusal,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The store a policy-level test composes a removal command against (UI7). A
#: fixed path rather than `tmp_path`: nothing in this module touches a file, and
#: a pinned command string must not change with the directory pytest picked.
STORE = Path("/srv/lore-eden/guarded-settings.json")


def removal_line(name: str, *, store: Path = STORE) -> str:
    """The runnable removal command UI7 pins, segment for segment.

    Written out here rather than imported from `authority`, so a module that
    changed its own builder could not change this expectation with it. The
    global `--store` sits ahead of the `config` group because that is the only
    ordering `__main__._parser` accepts, and the store segment is bare
    `str(store)` with no quoting (addendum P1).
    """
    return f"python -m lore_eden.security --store {store} config unset {name}"

#: The test catalogue (R2-AC-c), declared identically by both new test modules.
#: One capability of each authority class, and one of each restriction sense,
#: because AC1 needs three outcomes and AC2 needs four.
CATALOGUE: tuple[CapabilityRule, ...] = (
    CapabilityRule(
        "allow_private",
        authority=Authority.ENVIRONMENT_ONLY,
        env_var="LORE_EDEN_ALLOW_PRIVATE",
    ),
    CapabilityRule("telemetry_level", authority=Authority.OPERATOR_ONLY),
    CapabilityRule("batch_parallel", authority=Authority.PARAMETER),
    CapabilityRule(
        "request_timeout_s",
        authority=Authority.PARAMETER,
        restriction=Restriction.LOWER_IS_TIGHTER,
    ),
    CapabilityRule(
        "plain_host_pace_ms",
        authority=Authority.PARAMETER,
        restriction=Restriction.HIGHER_IS_TIGHTER,
    ),
    CapabilityRule(
        "footprint_memory_mb",
        authority=Authority.PARAMETER,
        restriction=Restriction.LOWER_IS_TIGHTER,
    ),
)

#: What R2-AC-c asserts the catalogue's shape to be, so an edit that drops a
#: class — the `HIGHER_IS_TIGHTER` row above all — is visible as a failure here
#: rather than as a silently narrowed suite.
CATALOGUE_SHAPE: tuple[tuple[str, Authority, Restriction | None, str], ...] = (
    ("allow_private", Authority.ENVIRONMENT_ONLY, None, "LORE_EDEN_ALLOW_PRIVATE"),
    ("telemetry_level", Authority.OPERATOR_ONLY, None, ""),
    ("batch_parallel", Authority.PARAMETER, None, ""),
    ("request_timeout_s", Authority.PARAMETER, Restriction.LOWER_IS_TIGHTER, ""),
    ("plain_host_pace_ms", Authority.PARAMETER, Restriction.HIGHER_IS_TIGHTER, ""),
    ("footprint_memory_mb", Authority.PARAMETER, Restriction.LOWER_IS_TIGHTER, ""),
)


@pytest.fixture
def policy() -> AuthorityPolicy:
    """One policy instance — AC1's and AC2's "one session", at the policy level."""
    return AuthorityPolicy(CATALOGUE)


class TestR1Vocabularies:
    """R1 — the four vocabularies, their members and their values."""

    def test_surface_has_exactly_three_members_with_these_values(self) -> None:
        """R1-AC-a/b — the three writers AC1 distinguishes, and no fourth."""
        assert {member.name: member.value for member in Surface} == {
            "ENVIRONMENT": "environment",
            "OPERATOR": "operator",
            "TOKEN": "token",
        }

    def test_authority_has_exactly_three_members_with_these_values(self) -> None:
        """R1-AC-a/b — AC1's three classes, in AC1's own order."""
        assert {member.name: member.value for member in Authority} == {
            "ENVIRONMENT_ONLY": "environment_only",
            "OPERATOR_ONLY": "operator_only",
            "PARAMETER": "parameter",
        }
        assert [member.name for member in Authority] == [
            "ENVIRONMENT_ONLY",
            "OPERATOR_ONLY",
            "PARAMETER",
        ]

    def test_restriction_has_exactly_two_members_with_these_values(self) -> None:
        """R1-AC-a/b — and the values are contract: R5 splits them for "which is tighter"."""
        assert {member.name: member.value for member in Restriction} == {
            "LOWER_IS_TIGHTER": "lower_is_tighter",
            "HIGHER_IS_TIGHTER": "higher_is_tighter",
        }
        assert Restriction.HIGHER_IS_TIGHTER.value.split("_")[0] == "higher"

    def test_refusal_reason_has_exactly_six_members_with_these_values(self) -> None:
        """R1-AC-a/b — a seventh reason added without a spec change fails here."""
        assert {member.name: member.value for member in RefusalReason} == {
            "UNCLASSIFIED": "unclassified",
            "ENVIRONMENT_ONLY": "environment_only",
            "OPERATOR_ONLY": "operator_only",
            "LOOSENS": "loosens",
            "NO_CURRENT_VALUE": "no_current_value",
            "NOT_A_NUMBER": "not_a_number",
        }

    def test_every_vocabulary_is_a_string_enum(self) -> None:
        """R1-AC-a — `(str, Enum)`, so a member is usable where its value is."""
        for vocabulary in (Surface, Authority, Restriction, RefusalReason):
            assert issubclass(vocabulary, str)
            assert issubclass(vocabulary, Enum)

    def test_authority_module_imports_only_the_standard_library(self) -> None:
        """R1-AC-c — the import list comes from the module's AST, not from a list here.

        `sys.stdlib_module_names` is the interpreter's own answer, the same
        property `test_capability_tokens.py`'s R1-AC-f asserts of
        `capabilities.py`. A policy that reached for a third-party package would
        stop being a value-in, value-out module. `lore_eden` itself is allowed
        for the same reason it is there: R5 requires `lore_eden.dot_line.Dot`
        rather than an f-string, and that is a sibling module, not a dependency.
        """
        source = inspect.getsourcefile(authority_module)
        assert source is not None
        tree = ast.parse(Path(source).read_text(encoding="utf-8"))
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        third_party = roots - sys.stdlib_module_names - {"lore_eden", "__future__"}
        assert third_party == set(), f"authority.py needs {sorted(third_party)}"


class TestR2RuleAndPolicyConstruction:
    """R2 — `CapabilityRule.__post_init__` and `AuthorityPolicy.__init__` refusals."""

    def test_a_blank_name_is_refused_and_the_message_names_the_field(self) -> None:
        """R2-AC-a (1 of 5) — the house guard, `type(value) is not str or not value.strip()`."""
        with pytest.raises(ValueError, match="name"):
            CapabilityRule("   ", authority=Authority.PARAMETER)
        with pytest.raises(ValueError, match="name"):
            CapabilityRule(7, authority=Authority.PARAMETER)

    def test_an_environment_only_rule_with_no_env_var_is_refused(self) -> None:
        """R2-AC-a (2 of 5) — such a rule names no legitimate channel at all.

        Its refusal (R5) could not say what may write it, so the rule is
        refused at construction rather than rendering `only  … may set it`.
        """
        with pytest.raises(ValueError, match="env_var"):
            CapabilityRule("nameless_fence", authority=Authority.ENVIRONMENT_ONLY)

    def test_an_env_var_on_a_rule_that_is_not_environment_only_is_refused(self) -> None:
        """R2-AC-a (3 of 5) — an env var on a parameter reads as gated and is not."""
        with pytest.raises(ValueError, match="env_var"):
            CapabilityRule(
                "batch_parallel", authority=Authority.PARAMETER, env_var="LORE_EDEN_BATCH"
            )

    def test_a_restriction_on_an_environment_only_rule_is_refused(self) -> None:
        """R2-AC-a (4 of 5) — the direction gate is reachable only for `PARAMETER` (R4)."""
        with pytest.raises(ValueError, match="restriction"):
            CapabilityRule(
                "allow_private",
                authority=Authority.ENVIRONMENT_ONLY,
                env_var="LORE_EDEN_ALLOW_PRIVATE",
                restriction=Restriction.LOWER_IS_TIGHTER,
            )

    def test_a_restriction_on_an_operator_only_rule_is_refused(self) -> None:
        """R2-AC-a (5 of 5) — same reason, the other unreachable class."""
        with pytest.raises(ValueError, match="restriction"):
            CapabilityRule(
                "telemetry_level",
                authority=Authority.OPERATOR_ONLY,
                restriction=Restriction.LOWER_IS_TIGHTER,
            )

    def test_a_duplicate_name_is_refused_rather_than_last_wins(self) -> None:
        """R2-AC-b — a silently replaced rule governs a capability by a line nobody wrote."""
        rule = CapabilityRule("batch_parallel", authority=Authority.PARAMETER)
        with pytest.raises(ValueError, match="batch_parallel"):
            AuthorityPolicy((rule, rule))

    def test_rule_for_an_unknown_name_is_none(self, policy: AuthorityPolicy) -> None:
        """R2-AC-b — the lookup answers "not classified" rather than raising."""
        assert policy.rule_for("never_declared") is None
        assert policy.rule_for("allow_private") is not None

    def test_the_catalogue_carries_one_rule_of_every_class_and_both_senses(
        self, policy: AuthorityPolicy
    ) -> None:
        """R2-AC-c — the shape, so a later edit that drops a class fails here."""
        shape = tuple(
            (rule.name, rule.authority, rule.restriction, rule.env_var) for rule in CATALOGUE
        )
        assert shape == CATALOGUE_SHAPE
        assert policy.names() == tuple(sorted(name for name, _a, _r, _e in CATALOGUE_SHAPE))

    def test_a_capability_rule_is_frozen(self) -> None:
        """R2 — the catalogue is a frozen value a host declares, not a mutable table."""
        rule = CapabilityRule("batch_parallel", authority=Authority.PARAMETER)
        with pytest.raises(dataclasses.FrozenInstanceError):
            rule.name = "something_else"


class TestR3AuthorityGate:
    """R3 — `decide()`'s fixed check order and the authority gate."""

    def test_an_unclassified_name_is_refused_on_every_surface(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-a — an unclassified capability is not an ordinary one."""
        for surface in Surface:
            decision = policy.decide("never_declared", via=surface, proposed=1)
            assert decision.permitted is False
            assert decision.refusal is not None
            assert decision.refusal.reason is RefusalReason.UNCLASSIFIED
            assert decision.refusal.authority is None

    def test_an_environment_only_capability_is_refused_to_the_operator_too(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-b, R12-AC-a — the assertion that distinguishes environment-only.

        A build that implements only the token check passes AC1's other two
        clauses and fails here: "refused on every in-process surface including a
        local CLI" means the `OPERATOR` row too.
        """
        for surface in (Surface.OPERATOR, Surface.TOKEN):
            decision = policy.decide("allow_private", via=surface, proposed=True)
            assert decision.permitted is False
            assert decision.refusal is not None
            assert decision.refusal.reason is RefusalReason.ENVIRONMENT_ONLY
            assert decision.refusal.authority is Authority.ENVIRONMENT_ONLY

        assert policy.decide("allow_private", via=Surface.ENVIRONMENT, proposed=True).permitted

    def test_an_operator_only_capability_is_refused_to_the_token_alone(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-c — AC1's second class: a human may exercise it, a token may not."""
        refused = policy.decide("telemetry_level", via=Surface.TOKEN, proposed="debug")
        assert refused.permitted is False
        assert refused.refusal is not None
        assert refused.refusal.reason is RefusalReason.OPERATOR_ONLY

        assert policy.decide("telemetry_level", via=Surface.OPERATOR, proposed="debug").permitted
        assert policy.decide(
            "telemetry_level", via=Surface.ENVIRONMENT, proposed="debug"
        ).permitted

    def test_an_ordinary_parameter_is_accepted_from_both_surfaces(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-d — AC1's third clause, "the third is still accepted".

        The clause that stops this layer being read as "the tool surface is
        read-only". The posture is per-capability, not per-surface.
        """
        assert policy.decide("batch_parallel", via=Surface.OPERATOR, proposed=4).permitted
        assert policy.decide("batch_parallel", via=Surface.TOKEN, proposed=4).permitted

    def test_all_three_authority_classes_decide_in_one_session(
        self, policy: AuthorityPolicy
    ) -> None:
        """AC1 — all three exercised against one `AuthorityPolicy`, third still accepted."""
        outcomes = {
            name: policy.decide(name, via=Surface.TOKEN, proposed=1).permitted
            for name in ("allow_private", "telemetry_level", "batch_parallel")
        }
        assert outcomes == {
            "allow_private": False,
            "telemetry_level": False,
            "batch_parallel": True,
        }

    def test_the_unknown_name_check_runs_before_the_direction_gate(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-e — the check order is observable, and asserted.

        A name unknown to the catalogue, passed with a loosening `proposed`,
        refuses with `UNCLASSIFIED` and not with `LOOSENS`. A suite with one
        test per table row is blind to the order; this is the test for it.
        """
        decision = policy.decide("never_declared", via=Surface.TOKEN, proposed=9999, current=1)
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.UNCLASSIFIED

    def test_the_authority_gate_runs_before_the_direction_gate(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-e — the same order question one row further down the table.

        `telemetry_level` is `OPERATOR_ONLY`, so a token write refuses for the
        authority reason whatever the numbers say.
        """
        decision = policy.decide("telemetry_level", via=Surface.TOKEN, proposed=9999, current=1)
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.OPERATOR_ONLY

    def test_a_refusal_is_present_exactly_when_the_decision_is_not_permitted(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3-AC-f — `refusal is None` if and only if `permitted is True`."""
        permitted = policy.decide("batch_parallel", via=Surface.TOKEN, proposed=4)
        refused = policy.decide("allow_private", via=Surface.TOKEN, proposed=True)
        assert (permitted.permitted, permitted.refusal) == (True, None)
        assert refused.permitted is False
        assert refused.refusal is not None

    def test_decide_raises_nothing_for_a_hostile_argument(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3 — every bad input becomes a refused `Decision`; construction is the only raiser."""
        for name in (None, 7, "", "   ", object()):
            decision = policy.decide(name, via=Surface.TOKEN, proposed=object())
            assert decision.permitted is False
            assert decision.refusal is not None
            assert decision.refusal.reason is RefusalReason.UNCLASSIFIED


class TestR4DirectionGate:
    """R4 — the direction gate: four outcomes across two senses, and its guards."""

    def test_a_timeout_tightens_downward(self, policy: AuthorityPolicy) -> None:
        """R4-AC-a — `LOWER_IS_TIGHTER`: lowering permitted, raising refused."""
        assert policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=5, current=30
        ).permitted

        loosened = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed=120, current=30)
        assert loosened.permitted is False
        assert loosened.refusal is not None
        assert loosened.refusal.reason is RefusalReason.LOOSENS

    def test_a_rate_brake_tightens_upward(self, policy: AuthorityPolicy) -> None:
        """R4-AC-b, R12-AC-b — the branch a `proposed < current` build fails.

        AC2's own wording ("both outcomes") is satisfied by a build that
        hard-codes lowering as tightening. Raising a minimum pace is tightening;
        dropping it to 0 removes the brake. Four outcomes with R4-AC-a, not two.
        """
        assert policy.decide(
            "plain_host_pace_ms", via=Surface.TOKEN, proposed=60000, current=500
        ).permitted

        loosened = policy.decide("plain_host_pace_ms", via=Surface.TOKEN, proposed=0, current=500)
        assert loosened.permitted is False
        assert loosened.refusal is not None
        assert loosened.refusal.reason is RefusalReason.LOOSENS

    def test_a_footprint_tightens_downward(self, policy: AuthorityPolicy) -> None:
        """R4-AC-g — AC2's third named example, asserted rather than assumed.

        A footprint in this repo's vocabulary is a booking against a pool, so
        booking less is tightening.
        """
        assert policy.decide(
            "footprint_memory_mb", via=Surface.TOKEN, proposed=256, current=1024
        ).permitted

        loosened = policy.decide(
            "footprint_memory_mb", via=Surface.TOKEN, proposed=4096, current=1024
        )
        assert loosened.permitted is False
        assert loosened.refusal is not None
        assert loosened.refusal.reason is RefusalReason.LOOSENS

    def test_a_proposal_equal_to_the_current_value_is_permitted_in_both_senses(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-c — a no-op narrows nothing and loosens nothing.

        UI6's "a repeated identical `set` is a permitted no-op" rests on this
        rule; if the rule changed, UI6 would break with it.
        """
        assert policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=30, current=30
        ).permitted
        assert policy.decide(
            "plain_host_pace_ms", via=Surface.TOKEN, proposed=500, current=500
        ).permitted

    def test_a_string_proposal_is_refused_rather_than_coerced(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-d — a build that coerced would have *permitted* this, since 5 < 30."""
        decision = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed="5", current=30)
        assert decision.permitted is False
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.NOT_A_NUMBER

    def test_a_non_numeric_current_value_is_refused(self, policy: AuthorityPolicy) -> None:
        """R4 — the guard covers `current` as well, so a stored string is no baseline."""
        decision = policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=5, current="thirty"
        )
        assert decision.permitted is False
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.NOT_A_NUMBER

    def test_a_boolean_proposal_is_not_a_number(self, policy: AuthorityPolicy) -> None:
        """R4-AC-e — `True < 30` is true in Python; an `isinstance(p, int)` build permits it."""
        decision = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed=True, current=30)
        assert decision.permitted is False
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.NOT_A_NUMBER

    def test_a_float_proposal_is_a_number(self, policy: AuthorityPolicy) -> None:
        """R4 — `int` and `float` both compare; a rule does not declare which it takes."""
        assert policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=2.5, current=30
        ).permitted

    def test_a_token_write_with_no_current_value_is_refused(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-f, S3 — a first write chooses the baseline rather than tightening one.

        The operator surface never reaches the direction gate, so an operator
        setting the first value is unaffected — which is the remedy the refusal
        names (R5).
        """
        refused = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed=5)
        assert refused.permitted is False
        assert refused.refusal is not None
        assert refused.refusal.reason is RefusalReason.NO_CURRENT_VALUE

        assert policy.decide("request_timeout_s", via=Surface.OPERATOR, proposed=5).permitted

    def test_the_direction_gate_is_reached_only_from_the_token_surface(
        self, policy: AuthorityPolicy
    ) -> None:
        """R3 step 4 / R4 — an operator may loosen; that is what operator authority is."""
        assert policy.decide(
            "request_timeout_s", via=Surface.OPERATOR, proposed=120, current=30
        ).permitted
        assert policy.decide(
            "plain_host_pace_ms", via=Surface.OPERATOR, proposed=0, current=500
        ).permitted

    def test_an_ungated_parameter_takes_any_value_from_a_token(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4 — a rule with no `restriction` falls back to the authority gate alone."""
        assert policy.decide(
            "batch_parallel", via=Surface.TOKEN, proposed="whatever", current=4
        ).permitted

    def test_both_direction_senses_decide_in_one_session(self, policy: AuthorityPolicy) -> None:
        """AC2 — four outcomes against both capabilities, one `AuthorityPolicy`."""
        outcomes = {
            ("request_timeout_s", 5): policy.decide(
                "request_timeout_s", via=Surface.TOKEN, proposed=5, current=30
            ).permitted,
            ("request_timeout_s", 120): policy.decide(
                "request_timeout_s", via=Surface.TOKEN, proposed=120, current=30
            ).permitted,
            ("plain_host_pace_ms", 60000): policy.decide(
                "plain_host_pace_ms", via=Surface.TOKEN, proposed=60000, current=500
            ).permitted,
            ("plain_host_pace_ms", 0): policy.decide(
                "plain_host_pace_ms", via=Surface.TOKEN, proposed=0, current=500
            ).permitted,
        }
        assert outcomes == {
            ("request_timeout_s", 5): True,
            ("request_timeout_s", 120): False,
            ("plain_host_pace_ms", 60000): True,
            ("plain_host_pace_ms", 0): False,
        }


def _refusal_for(
    policy: AuthorityPolicy, name: str, *, via: Surface, proposed: object, **current: object
) -> Refusal:
    """The `Refusal` `decide` produces, asserted to exist.

    Every renderer test goes through here rather than constructing a `Refusal`,
    so a reason that `decide` cannot actually produce fails the test that
    renders it.
    """
    decision = policy.decide(name, via=via, proposed=proposed, **current)
    assert decision.permitted is False
    assert decision.refusal is not None
    return decision.refusal


class TestR5Renderer:
    """R5 / UI4 — one renderer, and the exact strings it produces."""

    def test_an_environment_only_refusal_renders_exactly_this(
        self, policy: AuthorityPolicy
    ) -> None:
        """R5-AC-a — the whole string, not a substring.

        It names the capability, the surface attempted from, the authority
        class and the one channel that may write it — UI4's four requirements.
        """
        refusal = _refusal_for(policy, "allow_private", via=Surface.TOKEN, proposed=True)
        assert render_refusal(refusal) == (
            "refused · allow_private · from token · environment_only · "
            "only LORE_EDEN_ALLOW_PRIVATE in the hosting process's environment may set it"
        )

    def test_a_direction_refusal_renders_exactly_this(self, policy: AuthorityPolicy) -> None:
        """R5-AC-b — the current number, the proposed number and which way is tighter."""
        refusal = _refusal_for(
            policy, "plain_host_pace_ms", via=Surface.TOKEN, proposed=0, current=500
        )
        assert render_refusal(refusal) == (
            "refused · plain_host_pace_ms · from token · parameter · "
            "current=500 · proposed=0 · higher is tighter"
        )

    def test_an_operator_only_refusal_names_the_cli_as_the_one_channel(
        self, policy: AuthorityPolicy
    ) -> None:
        """R5 — UI4's "an operator running the CLI" clause, for the other class."""
        refusal = _refusal_for(policy, "telemetry_level", via=Surface.TOKEN, proposed="debug")
        assert render_refusal(refusal) == (
            "refused · telemetry_level · from token · operator_only · "
            "only an operator running python -m lore_eden.security config may set it"
        )

    def test_a_remedy_is_the_final_segment_and_a_blank_one_adds_no_separator(self) -> None:
        """R5-AC-c — `Dot`'s drop-empties property, asserted on output not trusted."""
        remedied = AuthorityPolicy(
            (
                CapabilityRule(
                    "allow_private",
                    authority=Authority.ENVIRONMENT_ONLY,
                    env_var="LORE_EDEN_ALLOW_PRIVATE",
                    remedy="set it in the host's env, never from a tool call",
                ),
            )
        )
        bare = AuthorityPolicy(
            (
                CapabilityRule(
                    "allow_private",
                    authority=Authority.ENVIRONMENT_ONLY,
                    env_var="LORE_EDEN_ALLOW_PRIVATE",
                ),
            )
        )
        with_remedy = render_refusal(
            _refusal_for(remedied, "allow_private", via=Surface.TOKEN, proposed=True)
        )
        without_remedy = render_refusal(
            _refusal_for(bare, "allow_private", via=Surface.TOKEN, proposed=True)
        )

        assert with_remedy == (
            without_remedy + " · set it in the host's env, never from a tool call"
        )
        assert not without_remedy.endswith("·")
        assert not without_remedy.endswith(" ")

    def test_every_refusal_reason_renders_without_a_none(self, policy: AuthorityPolicy) -> None:
        """R5-AC-d — and every reason is reachable from `decide`.

        A reason added without a channel clause would render as
        `refused · x · None`, or leave a reason no call can produce. Both fail
        here.
        """
        refusals = (
            _refusal_for(policy, "never_declared", via=Surface.TOKEN, proposed=1),
            _refusal_for(policy, "allow_private", via=Surface.TOKEN, proposed=True),
            _refusal_for(policy, "telemetry_level", via=Surface.TOKEN, proposed="debug"),
            _refusal_for(
                policy, "request_timeout_s", via=Surface.TOKEN, proposed=120, current=30
            ),
            _refusal_for(policy, "request_timeout_s", via=Surface.TOKEN, proposed=5),
            _refusal_for(policy, "request_timeout_s", via=Surface.TOKEN, proposed="5", current=30),
        )

        assert {refusal.reason for refusal in refusals} == set(RefusalReason)
        for refusal in refusals:
            rendered = render_refusal(refusal)
            assert rendered != ""
            assert "None" not in rendered
            assert refusal.capability in rendered or refusal.reason is RefusalReason.UNCLASSIFIED

    def test_a_not_a_number_refusal_names_the_value_it_got(
        self, policy: AuthorityPolicy
    ) -> None:
        """R5 — the `NOT_A_NUMBER` clause carries `repr(proposed)`, so `"5"` is visible."""
        refusal = _refusal_for(policy, "request_timeout_s", via=Surface.TOKEN, proposed="5", current=30)
        assert render_refusal(refusal) == (
            "refused · request_timeout_s · from token · parameter · "
            "a direction-gated capability takes a number; got '5'"
        )


class TestR6StaleValuesAndTheRemovalAsymmetry:
    """R6 / AC5 — what an older vocabulary leaves behind, and what removes it."""

    def test_removal_is_permitted_for_every_name(self) -> None:
        """R6-AC-a — removal only ever narrows authority, so no surface refuses it."""
        assert removal_is_permitted("batch_parallel") is True
        assert removal_is_permitted("allow_private") is True
        assert removal_is_permitted("never_declared") is True
        assert removal_is_permitted.__doc__

    def test_stale_values_reports_the_environment_only_and_the_unknown_name(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-b — two entries, sorted by name, and the ordinary parameter absent."""
        stale = policy.stale_values(
            {"allow_private": True, "batch_parallel": 4, "legacy_fence": 1},
            via=Surface.TOKEN,
            store=STORE,
        )
        assert [entry.name for entry in stale] == ["allow_private", "legacy_fence"]
        assert stale[0].authority is Authority.ENVIRONMENT_ONLY
        assert stale[1].authority is None

    def test_staleness_is_per_holder(self, policy: AuthorityPolicy) -> None:
        """R6-AC-c — the same mapping, two surfaces, two answers.

        That is what "no longer permits for that holder" in AC5 means, and it is
        why the CLI's `report` legitimately lists fewer lines than MCP's.
        """
        stored = {"telemetry_level": "debug"}
        assert [
            entry.name for entry in policy.stale_values(stored, via=Surface.TOKEN, store=STORE)
        ] == ["telemetry_level"]
        assert policy.stale_values(stored, via=Surface.OPERATOR, store=STORE) == ()

    def test_a_value_a_token_could_not_now_lower_is_not_stale(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-d — a direction refusal is not staleness.

        A build that treated every refusal as staleness would report this and
        then drop a legitimate setting from the effective mapping (R7-AC-a).
        """
        assert (
            policy.stale_values({"request_timeout_s": 30}, via=Surface.TOKEN, store=STORE) == ()
        )

    def test_ignored_grants_names_the_withdrawn_action_in_a_tokens_scope(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-e — the token-side half of AC5, over a `VerifiedCapability.scope`."""
        ignored = policy.ignored_grants(
            frozenset({"allow_private", "batch_parallel"}), via=Surface.TOKEN
        )
        assert [entry.name for entry in ignored] == ["allow_private"]
        assert ignored[0].authority is Authority.ENVIRONMENT_ONLY
        # UI7 supersedes R6-AC-e: a signed scope is not reachable by any
        # `config unset`, so a withdrawn grant carries no command (addendum P2).
        assert ignored[0].removal_command == ""

    def test_ignored_grants_is_per_holder_too(self, policy: AuthorityPolicy) -> None:
        """R6 — an `OPERATOR_ONLY` grant is withdrawn from a token and not from an operator."""
        scope = frozenset({"telemetry_level", "batch_parallel"})
        assert [
            entry.name for entry in policy.ignored_grants(scope, via=Surface.TOKEN)
        ] == ["telemetry_level"]
        assert policy.ignored_grants(scope, via=Surface.OPERATOR) == ()

    def test_the_removal_command_is_exactly_this(self, policy: AuthorityPolicy) -> None:
        """R6-AC-f as UI7 amends it — the command an operator pastes, asserted whole.

        The literal R6-AC-f pinned omitted `--store`, which is required on the
        top-level parser, so the line it pinned exited 2 in the hands of the
        person following it (`lor-shared-groundwork-185`). UI7 supersedes it.
        """
        stale = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=STORE)
        assert stale[0].removal_command == (
            f"python -m lore_eden.security --store {STORE} config unset allow_private"
        )

    def test_a_stale_value_is_frozen(self, policy: AuthorityPolicy) -> None:
        """R6 — a reported line is a value, not a mutable record the surface edits."""
        stale = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=STORE)
        with pytest.raises(dataclasses.FrozenInstanceError):
            stale[0].name = "something_else"


class TestR12WrongBuildsAtThePolicyLevel:
    """R12 — the conformant-looking wrong builds this file is responsible for."""

    def test_a_refusal_carries_no_rendered_message_field(self) -> None:
        """R12-AC-e — the frozen-message build.

        A `Refusal` that stored its sentence at construction makes UI4's
        cross-surface equality trivially true while defeating the
        value-not-message discipline `lor-shared-groundwork-152` set for
        `CapacityAudit`. The field set is the assertion that catches it.
        """
        assert {field.name for field in dataclasses.fields(Refusal)} == {
            "capability",
            "surface",
            "authority",
            "reason",
            "restriction",
            "current",
            "proposed",
            "env_var",
            "remedy",
        }

    def test_a_decision_carries_only_the_two_fields(self) -> None:
        """R12-AC-e — the same pin on `Decision`, whose contract is R3-AC-f."""
        assert {field.name for field in dataclasses.fields(Decision)} == {"permitted", "refusal"}

    def test_a_stale_value_carries_only_the_three_fields(self) -> None:
        """R6 — `StaleValue` is a name, a class and the command that removes it."""
        assert {field.name for field in dataclasses.fields(StaleValue)} == {
            "name",
            "authority",
            "removal_command",
        }


def _branch_base() -> str | None:
    """The commit this ticket's branch started from, or `None` if it cannot be resolved.

    Not the merge base with `main`: a worktree's local `main` is routinely
    hundreds of commits behind, and against such a base every file this feature
    builds on reads as *added*. The orchestrator lands each ticket as a commit
    whose subject begins `Land `, so the nearest such ancestor is where this
    branch's own diff begins — which is what R11-AC-a/c is about.
    """
    found = run_git(["log", "--format=%H%x09%s", "-200", "HEAD"], cwd=REPO_ROOT)
    if found.returncode != 0:
        return None
    for line in found.stdout.splitlines():
        sha, _, subject = line.partition("\t")
        if subject.startswith("Land "):
            return sha
    return None


class TestR11DiffConstraints:
    """R11 — the gate and organisation constraints this change must not break."""

    def test_the_security_barrel_does_not_export_the_new_names(self) -> None:
        """R11-AC-b, D4 — the barrel is 116 of `MAX_INIT_LINES = 120`.

        Four lines of headroom is not room for four modules' exports, so the new
        names are imported from their own modules and `python/README.md` says so.
        """
        for name in (
            "AuthorityPolicy",
            "CapabilityRule",
            "Surface",
            "Authority",
            "Restriction",
            "RefusalReason",
            "GuardedSettings",
            "render_refusal",
        ):
            assert name not in lore_eden.security.__all__
            assert not hasattr(lore_eden.security, name)

    def test_the_security_barrel_is_still_within_its_gate_cap(self) -> None:
        """R11 — asserted here too, because this change is the one that would blow it."""
        barrel = REPO_ROOT / "python" / "lore_eden" / "security" / "__init__.py"
        assert len(barrel.read_text(encoding="utf-8").splitlines()) <= 120

    @pytest.mark.parametrize(
        "relative",
        [
            "python/lore_eden/security/__init__.py",
            "python/lore_eden/mcp/protocol.py",
        ],
    )
    def test_the_pinned_files_are_unchanged_by_this_branch(self, relative: str) -> None:
        """R11-AC-a/c, D2 — a host composes: verify the credential, then authorise the change.

        The barrel is the load-bearing half: nothing new is re-exported there,
        because it is 116 lines of `MAX_INIT_LINES = 120`. And `protocol.py`
        already turns every raise into `isError: true` — which is the mechanism
        AC4 needs (S1), so changing it would be the wrong change by MCP's own
        categorisation.

        **Narrowed by lor-shared-groundwork-162**, which dropped
        `python/lore_eden/security/capabilities.py` and
        `python/tests/test_capability_tokens.py` from this list. That ticket
        amends both deliberately: it promotes `_validate_identifier` to the public
        `validate_identifier` (its secret escrow needs the identifier rule and may
        not import a private name), amends two `CAPABILITY_NON_SCOPE` *reasons*
        that the escrow has made untrue, and adds the one matching
        `PUBLIC_SURFACE` row. Forking the validator into `escrow.py` to keep this
        pin green is the fork that ticket's D8 exists to prevent, so the pin gave
        way instead.

        This was never a claim about every later branch. It encodes *this*
        ticket's R11-AC-a/c — that this feature composes beside the capability
        token rather than changing it — and `_branch_base()` is relative to
        whatever HEAD it runs on, so on a later branch it asserts that branch's
        diff, not this one's. `capabilities.py`'s public surface stays pinned
        where it belongs: by `test_capability_tokens.py`'s `PUBLIC_SURFACE`.
        """
        base = _branch_base()
        if base is None:
            pytest.skip("no landed ancestor commit to diff this branch against")
        diff = run_git(["diff", "--stat", base, "--", relative], cwd=REPO_ROOT)
        assert diff.returncode == 0
        assert diff.stdout.strip() == "", f"{relative} is modified by this branch"

    def test_the_new_non_test_modules_are_within_the_file_line_cap(self) -> None:
        """R11 — `MAX_FILE_LINES = 1500` for each new module."""
        security = REPO_ROOT / "python" / "lore_eden" / "security"
        for name in ("authority.py", "guarded_settings.py", "settings_tools.py", "__main__.py"):
            path = security / name
            assert len(path.read_text(encoding="utf-8").splitlines()) <= 1500

    def test_this_test_module_is_within_the_test_file_line_cap(self) -> None:
        """R11 — `MAX_TEST_FILE_LINES = 2500`; the new tests are in new files for this reason."""
        for name in ("test_capability_authority.py", "test_guarded_settings_surfaces.py"):
            path = Path(__file__).resolve().parent / name
            assert len(path.read_text(encoding="utf-8").splitlines()) <= 2500


class TestR4DirectionGateAdversarial:
    """R4 — the direction table's *order*, and the values that make it misread.

    Test-break stage (`run_378365`). The suite above has one test per row of
    R4's decision table and none for the order between rows, which is where the
    cheap-check-first bug lives: a build that shortcuts on `proposed == current`
    before the numeric guard, or that treats a falsy current value as no current
    value at all, passes every row test. These are the order and the edges.
    """

    def test_a_current_value_of_zero_is_a_current_value(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4, S3 — `0` is a baseline, not an absent one.

        `if not current` and `current or _ABSENT` are the two natural spellings
        of the absent check and both read `0` as nothing stored, which turns a
        legitimate tightening into `NO_CURRENT_VALUE` and — worse — lets the
        operator-only remedy be named for a capability that has a baseline. A
        timeout of 0 is the tightest a timeout gets; `-1` is tighter still and
        `1` loosens it.
        """
        tightened = policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=-1, current=0
        )
        loosened = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed=1, current=0)

        assert tightened.permitted is True
        assert loosened.permitted is False
        assert loosened.refusal is not None
        assert loosened.refusal.reason is RefusalReason.LOOSENS

    def test_a_proposal_of_zero_against_a_brake_loosens_rather_than_reading_as_absent(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-b — the falsy *proposal*, which is the brake's loosening direction.

        Dropping a minimum pace to `0` removes the brake. A build whose numeric
        guard is `if not proposed` refuses it as `NOT_A_NUMBER`, which is the
        right answer for the wrong reason and renders a sentence naming no
        numbers; UI4 requires the current and proposed numbers for a direction
        refusal.
        """
        decision = policy.decide(
            "plain_host_pace_ms", via=Surface.TOKEN, proposed=0, current=500
        )

        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.LOOSENS
        assert decision.refusal.current == 500
        assert decision.refusal.proposed == 0

    def test_the_numeric_guard_runs_before_the_equality_shortcut(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4 — the table's order, rows 2 and 3, and the hole it closes.

        R4's table puts "`p` or `c` is not a number" above "`p == c`". A build
        that shortcuts on equality first permits a token writing the string
        `"30"` over a stored string `"30"` — and, once the store holds a string,
        permits it forever, because every later identical write is also equal.
        Each row of the table has its own test above; neither sees this.
        """
        decision = policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed="30", current="30"
        )

        assert decision.permitted is False
        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.NOT_A_NUMBER

    def test_the_absent_check_runs_before_the_numeric_guard(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4 — the table's order, rows 1 and 2.

        With nothing stored and an unparsable proposal, both rows match. The
        table's first row wins, so the refusal names the remedy that actually
        resolves it (an operator setting the first value) rather than the shape
        of the value.
        """
        decision = policy.decide("request_timeout_s", via=Surface.TOKEN, proposed="abc")

        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.NO_CURRENT_VALUE

    def test_an_integer_and_an_equal_float_are_the_same_number(
        self, policy: AuthorityPolicy
    ) -> None:
        """R4-AC-c — `proposed == current` is numeric equality, not identity or type equality.

        The CLI types `"30"` as an `int` and `"30.0"` as a `float` (R10-AC-d),
        so the same setting can arrive either way and a doubled command must
        still be the permitted no-op UI6 promises. A build comparing
        `type(p) is type(c)` first, or using `is`, refuses the second run.
        """
        assert policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=30.0, current=30
        ).permitted
        assert policy.decide(
            "plain_host_pace_ms", via=Surface.TOKEN, proposed=500, current=500.0
        ).permitted

    def test_a_float_that_loosens_is_still_refused(self, policy: AuthorityPolicy) -> None:
        """R4 — the mixed-type comparison in the refusing direction too.

        `test_a_float_proposal_is_a_number` asserts only the permitted half, so
        a build that accepted any `float` unconditionally passes it.
        """
        decision = policy.decide(
            "request_timeout_s", via=Surface.TOKEN, proposed=30.5, current=30
        )

        assert decision.refusal is not None
        assert decision.refusal.reason is RefusalReason.LOOSENS


class TestR6StaleValuesAdversarial:
    """R6 / AC5 — the reader half, on inputs the catalogue did not expect.

    Test-break stage (`run_378365`).
    """

    def test_ignored_grants_reads_a_one_shot_iterable_once(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-e — the signature says `Iterable[str]`, and a scope may be a generator.

        `capabilities.py` hands back a `frozenset`, but the parameter is
        declared `Iterable` and a host composing `ignored_grants(a for a in …)`
        is within the contract. A build that iterates twice — once to sort and
        once to classify — silently returns nothing for a generator, which is
        AC5's "silently dropped" through a different door. Duplicates collapse
        to one entry for the same reason a report line is per capability.
        """
        once = (action for action in ("telemetry_level", "allow_private", "allow_private"))

        ignored = policy.ignored_grants(once, via=Surface.TOKEN)

        assert [entry.name for entry in ignored] == ["allow_private", "telemetry_level"]

    def test_a_direction_gated_grant_is_not_an_ignored_grant(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-d's property on the token-side half, which has no test of its own.

        A direction refusal is not staleness. `stale_values` is asserted for
        this (R6-AC-d) and `ignored_grants` is not, so a build that classified a
        grant by "would a write of it be refused?" withdraws every numeric
        grant a token holds and reports a removal command for a setting nobody
        should remove.
        """
        scope = frozenset({"request_timeout_s", "plain_host_pace_ms", "batch_parallel"})

        assert policy.ignored_grants(scope, via=Surface.TOKEN) == ()

    def test_stale_values_sorts_by_name_across_more_than_three_keys(
        self, policy: AuthorityPolicy
    ) -> None:
        """R6-AC-b, UI1 — "sorted by capability name", pinned past the lucky length.

        Three keys can come out ordered from an unsorted build by chance, and
        R8-AC-b's three are all lower-case, so a sort keyed on `str.lower` or a
        sort that never ran both survive it. Mixed case and twelve keys — the
        volume UI1 was measured at — make the comparison the plain one.
        """
        stored: dict[str, object] = dict.fromkeys(
            (
                "zz_fence",
                "Zebra_fence",
                "aa_fence",
                "Aardvark_fence",
                "mid_knob",
                "Mid_knob",
                "_leading",
                "0_numeric",
                "legacy_fence",
                "Legacy_fence",
                "allow_private",
                "telemetry_level",
            ),
            1,
        )

        names = [
            entry.name for entry in policy.stale_values(stored, via=Surface.TOKEN, store=STORE)
        ]

        assert names == sorted(stored)

    def test_a_hostile_stored_key_is_reported_rather_than_crashing(
        self, policy: AuthorityPolicy
    ) -> None:
        """AC5 — an older vocabulary's leftovers are whatever an editor left behind.

        The store is a file a host and an operator both write, so a key can be
        empty, carry a newline, carry the mid-dot the renderer composes with, or
        be non-ASCII. Every one of them is an unclassified stored value that AC5
        requires reported with the command that removes it; none of them may
        raise, because a `report` that raises tells an operator nothing about
        the eleven keys it would have listed.
        """
        hostile = ("", "has\nnewline", "has · separator", "pæce_ms", "  padded  ")
        stored: dict[str, object] = dict.fromkeys(hostile, 1)

        stale = policy.stale_values(stored, via=Surface.TOKEN, store=STORE)

        assert [entry.name for entry in stale] == sorted(hostile)
        for entry in stale:
            assert entry.authority is None
            assert entry.removal_command == removal_line(entry.name)


class TestUI7TheRemovalCommandRunsAsPrinted:
    """UI7 — the printed command runs as printed, at the policy level.

    Spec: the UI7 addendum (artifact `f30619d4`), which supersedes R6's
    `removal_command(name)`, R6-AC-e and R6-AC-f. The runnability half is
    asserted on the surface, in `test_guarded_settings_surfaces.py`, where the
    printed words are fed back through `main`; what belongs here is the shape
    of the string and which producer carries one.
    """

    def test_the_global_store_comes_ahead_of_the_config_group(self) -> None:
        """UI7 — the ordering is contract, not taste.

        `--store` is declared on the **top-level** parser (`__main__._parser`),
        so `config unset <name> --store <path>` is not a form argparse accepts;
        a build that appended the store would print a line that still exits 2
        while matching every substring assertion in this file.
        """
        line = removal_command("allow_private", store=STORE)
        words = line.split()

        assert words == [
            "python",
            "-m",
            "lore_eden.security",
            "--store",
            str(STORE),
            "config",
            "unset",
            "allow_private",
        ]
        assert words.index("--store") < words.index("config")

    def test_the_whole_line_is_pinned_segment_for_segment(self) -> None:
        """UI7, addendum P1 — the one string the MCP surface and the CLI share."""
        assert removal_command("allow_private", store=STORE) == (
            f"python -m lore_eden.security --store {STORE} config unset allow_private"
        )

    def test_the_store_is_keyword_only(self) -> None:
        """UI7, addendum P1 — `removal_command(name, *, store)`.

        The house style for everything but the subject of the call, and the
        reason a caller cannot thread a *name* into the store slot by position.
        """
        with pytest.raises(TypeError):
            removal_command("allow_private", STORE)  # type: ignore[misc]

    def test_a_command_cannot_be_composed_without_a_store(self) -> None:
        """UI7 — the store is required, not defaulted.

        A default store is the rejected half of `lor-shared-groundwork-185`
        (ticket `out_of_scope`): a path that can be defaulted is one an operator
        clears the wrong file with. A build that defaulted it would compose a
        line that runs and removes a value from the wrong store.
        """
        with pytest.raises(TypeError):
            removal_command("allow_private")  # type: ignore[call-arg]

        with pytest.raises(TypeError):
            AuthorityPolicy(CATALOGUE).stale_values(  # type: ignore[call-arg]
                {"allow_private": True}, via=Surface.TOKEN
            )

    def test_the_store_segment_is_bare_text_with_no_quoting(self) -> None:
        """UI7, addendum P1 — no `shlex.quote`, no surrounding quotes, no `~`.

        A path with a space prints a line an operator quotes by hand; that is
        accepted and recorded. Quoting would make the printed bytes depend on
        the path's contents, so the surface test that splits the command out of
        a report line and feeds its `.split()` words to `main` would pass or
        fail on whichever tmp path pytest handed it.
        """
        spaced = Path("/srv/lore eden/guarded settings.json")

        line = removal_command("allow_private", store=spaced)

        assert line.endswith(f"--store {spaced} config unset allow_private")
        assert "'" not in line
        assert '"' not in line
        assert "\\" not in line

    def test_stale_values_threads_the_store_it_was_given(
        self, policy: AuthorityPolicy
    ) -> None:
        """UI7 — one builder, and the store in hand is the store printed.

        A build that kept a module constant for the whole line, or that read a
        store from somewhere other than the call, prints the same command for
        two different stores — and the second operator clears the first one's
        file.
        """
        first = Path("/srv/host-a/guarded-settings.json")
        second = Path("/srv/host-b/guarded-settings.json")

        a = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=first)
        b = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=second)

        assert a[0].removal_command == removal_command("allow_private", store=first)
        assert b[0].removal_command == removal_command("allow_private", store=second)
        assert a[0].removal_command != b[0].removal_command

    def test_every_entry_at_volume_carries_its_own_store_bearing_command(
        self, policy: AuthorityPolicy
    ) -> None:
        """UI7, UI1 — the shared-footer build and the first-line-only build.

        R8-AC-b's three-line ordering assertion passes against a build that
        composed the store into the first line and left the rest alone, because
        nothing there reads past `endswith`. This reads every line.
        """
        stored: dict[str, object] = dict.fromkeys(
            ("zz_fence", "allow_private", "mid_knob", "telemetry_level"), 1
        )

        stale = policy.stale_values(stored, via=Surface.TOKEN, store=STORE)

        assert [entry.name for entry in stale] == sorted(stored)
        for entry in stale:
            assert entry.removal_command == removal_line(entry.name)

    def test_a_withdrawn_grant_carries_no_command_at_all(
        self, policy: AuthorityPolicy
    ) -> None:
        """UI7, addendum P2 — supersedes R6-AC-e.

        No `config unset` reaches an action inside a signed token's scope:
        unsetting a settings key of the same name clears a different thing, or
        nothing. So the entry carries the empty string — the discriminator
        `_line` branches on — rather than a settings command that cannot do
        what the line claims. `StaleValue` stays one frozen value shared by both
        producers, which is why this is not a second field.
        """
        ignored = policy.ignored_grants(
            frozenset({"allow_private", "telemetry_level", "batch_parallel"}),
            via=Surface.TOKEN,
        )

        assert [entry.name for entry in ignored] == ["allow_private", "telemetry_level"]
        for entry in ignored:
            assert entry.removal_command == ""
            assert "config unset" not in entry.removal_command

    def test_ignored_grants_takes_no_store_because_it_prints_no_command(
        self, policy: AuthorityPolicy
    ) -> None:
        """UI7, P2 — the signature says the same thing the empty string says.

        A build that threaded a store into `ignored_grants` has a store to
        compose from and will compose from it, which is the lying line P2
        removes.
        """
        with pytest.raises(TypeError):
            policy.ignored_grants(  # type: ignore[call-arg]
                frozenset({"allow_private"}), via=Surface.TOKEN, store=STORE
            )

    def test_the_unrunnable_form_is_printed_by_nothing(
        self, policy: AuthorityPolicy
    ) -> None:
        """UI7, `lor-shared-groundwork-185` — the regression pin, stated as the defect.

        The shipped line was `python -m lore_eden.security config unset
        allow_private`, which exits 2 with `the following arguments are
        required: --store`. Pinned as an inequality over the producers rather
        than as a search of the module's source, which R12-AC-h forbids and
        which would be unfalsifiable in a module whose vocabulary is this one.
        """
        unrunnable = "python -m lore_eden.security config unset allow_private"

        stale = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=STORE)

        assert stale[0].removal_command != unrunnable
        assert removal_command("allow_private", store=STORE) != unrunnable


class TestUI7TheStoreSegmentIsPrintedVerbatim:
    """UI7, addendum P1 — the printed store is the store the host named.

    Test-break stage (`run_a5ddc7`). `TestUI7TheRemovalCommandRunsAsPrinted`
    pins the shape of the line and its ordering, and the surface module runs
    the words it prints. Neither reads the store segment as *text*: every
    assertion in both files composes its expectation from a `tmp_path` or from
    `STORE`, both of which are already absolute and already normalized, so
    `str(store)` and every rewrite of it are the same string there.

    Five mutants of the reference build therefore passed all 186 tests —
    `store.resolve()`, `store.absolute()`, `os.path.normpath`,
    `os.path.expanduser`, and a `read()` that resolved the path before handing
    it to `stale_values`. P1 is explicit that none of them is the contract:
    "no `shlex.quote`, no surrounding quotes, no `~` collapsing".

    The harm is the one UI7 exists to prevent, one step further on. A rewritten
    path is not a spelling difference: `~/guarded-settings.json` names a
    directory called `~` under the process's working directory, and the
    expansion names a file in somebody's home. An operator who pastes the line
    clears a store the host never opened — "a line that runs and clears the
    wrong file", which the addendum names as the worst of the available
    failures when it refuses a defaulted store.

    Strings only, no filesystem: this is the module where nothing touches a
    file, and the property is about what the builder does to its argument.
    """

    #: Store spellings a rewrite would change, with the rewrite it would print.
    #: `Path` itself already collapses `.`, `//` and a trailing slash, so those
    #: spellings cannot distinguish a build and are not listed.
    SPELLINGS: tuple[tuple[str, str], ...] = (
        ("~/guarded-settings.json", "expanduser"),
        ("/srv/lore-eden/nested/../guarded-settings.json", "normpath"),
        ("guarded-settings.json", "absolute"),
    )

    @pytest.mark.parametrize(("spelling", "rewrite"), SPELLINGS)
    def test_the_store_is_printed_as_the_host_spelled_it(
        self, spelling: str, rewrite: str
    ) -> None:
        """UI7, P1 — `str(store)`, and nothing done to it on the way out."""
        store = Path(spelling)

        line = removal_command("allow_private", store=store)

        assert line == (
            f"python -m lore_eden.security --store {spelling} config unset allow_private"
        )
        assert line.split()[4] == spelling, rewrite

    @pytest.mark.parametrize(("spelling", "rewrite"), SPELLINGS)
    def test_the_rewritten_spelling_appears_nowhere_in_the_line(
        self, spelling: str, rewrite: str
    ) -> None:
        """UI7, P1 — stated as the defect, so each rewrite fails on its own.

        The three rewrites are computed here rather than pinned as literals,
        because `expanduser` and `absolute` depend on the environment the suite
        runs in and a literal would pin this machine's home directory.
        """
        rewritten = {
            "expanduser": os.path.expanduser(spelling),
            "normpath": os.path.normpath(spelling),
            "absolute": str(Path(spelling).absolute()),
        }[rewrite]

        assert rewritten != spelling, "the spelling must be one a rewrite changes"

        line = removal_command("allow_private", store=Path(spelling))

        assert rewritten not in line

    @pytest.mark.parametrize(("spelling", "rewrite"), SPELLINGS)
    def test_stale_values_threads_the_spelling_and_not_a_rewrite_of_it(
        self, policy: AuthorityPolicy, spelling: str, rewrite: str
    ) -> None:
        """UI7 — one builder, and the store *as given* reaches it.

        `test_stale_values_threads_the_store_it_was_given` already fails a
        build that prints a constant for every store. It cannot fail one that
        prints a rewrite of each, because both of its stores are absolute and
        normalized. This one can.
        """
        store = Path(spelling)

        stale = policy.stale_values({"allow_private": True}, via=Surface.TOKEN, store=store)

        assert stale[0].removal_command == removal_line("allow_private", store=store)
        assert stale[0].removal_command.split()[4] == spelling, rewrite
