"""The two-layer environment sanitizer, as a pure function over a mapping.

Everything here is value-in/value-out: no `os.environ`, no monkeypatching, no
subprocess. That is deliberate and it is the spec's point — the sanitizer is
shaped so a future backend that *constructs* a child environment rather than
*filtering* one calls exactly this code. A test that needed a process to
observe the strip would be testing the supervisor, which is
`test_agent_launch_policy.py`'s job.

Requirement ids (R3-R7, and R9's sanitizer half) refer to the spec artifact
`aca16333-a51e-4a8c-b596-28e01e50b98c`.
"""

from __future__ import annotations

import ast
import dataclasses
import types
from pathlib import Path

import pytest
from lore_eden import environment as environment_module
from lore_eden import git as git_module
from lore_eden.environment import (
    CREDENTIAL_KEYWORDS,
    GIT_BOUNDARY_KEYS,
    GIT_BOUNDARY_PREFIXES,
    PROTECTED_SYSTEM_KEYS,
    CredentialMode,
    EnvironmentPolicy,
    SanitizedEnvironment,
    credential_mode_from_environment,
    sanitize_environment,
)
from lore_eden.instances import registry as registry_module
from source_literals import code_string_literals, parse_module

ENVIRONMENT_SOURCE = Path(environment_module.__file__)


def source_tree() -> ast.Module:
    return parse_module(ENVIRONMENT_SOURCE)


def policy(**kwargs) -> EnvironmentPolicy:
    return EnvironmentPolicy(**kwargs)


def boundary_key() -> str:
    """One of the two default boundary names, read from the policy itself."""
    return EnvironmentPolicy().boundary_keys[0]


# --------------------------------------------------------------------------- #
# R3 - Layer A is unconditional
# --------------------------------------------------------------------------- #


class TestLayerAIsUnconditional:
    """R3. No mode and no allowlist can save a boundary variable."""

    @pytest.mark.parametrize(
        "mode",
        [CredentialMode.OFF, CredentialMode.SCRUB, CredentialMode.STRICT],
    )
    def test_a_boundary_key_is_stripped_in_every_mode(self, mode: CredentialMode) -> None:
        """R3.1-R3.3. The three plain cases. Necessary, and not the criterion."""
        key = boundary_key()

        result = sanitize_environment({key: "parent", "PATH": "/bin"}, policy(credential_mode=mode))

        assert key not in result.env
        assert key in result.removed

    def test_naming_a_boundary_key_in_the_allowlist_does_not_save_it(self) -> None:
        """R3.4. This case, not the three above, is AC3's actual clause.

        `STRICT` plus an explicit allowlist entry is the most generous thing a
        host can say about a variable. Layer A still removes it, because Layer A
        is never consulted against Layer B's allowlist. An implementation that
        filtered the boundary set through the allowlist would pass R3.1-R3.3.
        """
        key = boundary_key()

        result = sanitize_environment(
            {key: "parent", "PATH": "/bin"},
            policy(credential_mode=CredentialMode.STRICT, credential_allowlist=(key, "PATH")),
        )

        assert key not in result.env
        assert key in result.removed

    def test_the_policy_has_no_field_that_could_disable_layer_a(self) -> None:
        """R3.5. Enforced by the absence of a field, not by a comment.

        Pinned as exact equality rather than a blocklist of forbidden names: a
        `boundary_enabled: bool = True` added later fails here, and so does any
        other name nobody thought to forbid in advance. If a field is added for
        a good reason, this list is the place that has to agree to it.
        """
        names = {f.name for f in dataclasses.fields(EnvironmentPolicy)}

        assert names == {
            "boundary_keys",
            "boundary_prefixes",
            "credential_mode",
            "credential_allowlist",
        }

    def test_an_immutable_base_is_accepted_and_the_input_is_not_mutated(self) -> None:
        """R3.6. Pure over the mapping it was handed."""
        key = boundary_key()
        underlying = {key: "parent", "PATH": "/bin"}
        base = types.MappingProxyType(underlying)

        result = sanitize_environment(base, EnvironmentPolicy())

        assert key not in result.env
        assert underlying[key] == "parent"
        assert dict(base) == {key: "parent", "PATH": "/bin"}

    def test_the_module_reads_no_ambient_environment(self) -> None:
        """R3.7. An ambient read inside would make it untestable as a function.

        Checked as `os` never being imported rather than as a text search for
        `environ`: the module's own vocabulary is full of the word
        `environment`, so a substring test would be unfalsifiable noise.
        """
        source = ENVIRONMENT_SOURCE.read_text(encoding="utf-8")
        imported: set[str] = set()
        for node in ast.walk(source_tree()):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        assert "os" not in imported
        assert "os.environ" not in source
        assert "getenv" not in source

    def test_the_result_is_frozen(self) -> None:
        """The sanitizer's answer is a value; a caller cannot edit it in place."""
        result = sanitize_environment({"PATH": "/bin"}, EnvironmentPolicy())

        assert isinstance(result, SanitizedEnvironment)
        with pytest.raises(dataclasses.FrozenInstanceError):
            result.removed = ()  # type: ignore[misc]

    def test_layer_a_strips_by_prefix_too(self) -> None:
        """`boundary_prefixes` is not decoration; a host-supplied prefix applies.

        The base is inserted in reverse-sorted order on purpose. With `A` before
        `B` an implementation that never sorts `removed` passes anyway, because
        dict order and sorted order coincide - so the test would be asserting
        nothing about R9.2 while looking as though it did.
        """
        result = sanitize_environment(
            {"HOST_THING_B": "2", "HOST_THING_A": "1", "PATH": "/bin"},
            policy(boundary_keys=(), boundary_prefixes=("HOST_THING_",)),
        )

        assert "HOST_THING_A" not in result.env
        assert "HOST_THING_B" not in result.env
        assert result.removed == ("HOST_THING_A", "HOST_THING_B")

    def test_a_boundary_prefix_matches_a_prefix_and_not_a_substring(self) -> None:
        """Layer A's version of R7.1, and the same defect class.

        `any(prefix in name for ...)` is the shape a reader skims past, and it
        removes a host's unrelated `X_HOST_THING_A`. Layer A is the layer that
        cannot be turned off, so over-matching here is the expensive direction:
        there is no mode a host can set to get the variable back.
        """
        result = sanitize_environment(
            {"X_HOST_THING_A": "keep", "HOST_THING_A": "drop"},
            policy(boundary_keys=(), boundary_prefixes=("HOST_THING_",)),
        )

        assert result.env == {"X_HOST_THING_A": "keep"}
        assert result.removed == ("HOST_THING_A",)

    def test_a_boundary_key_set_to_the_empty_string_is_still_removed(self) -> None:
        """Presence, not truthiness. An inherited empty value is still inherited.

        `LORE_EDEN_INSTANCE_ID=` is set as far as `registry.register_self` is
        concerned, so a filter written as `if base.get(name):` leaves the child
        bound to the parent's record while reporting nothing removed - a strip
        that silently does not strip, which is worse than no strip at all.
        """
        key = boundary_key()

        result = sanitize_environment({key: "", "PATH": "/bin"}, EnvironmentPolicy())

        assert key not in result.env
        assert result.removed == (key,)

    def test_an_empty_base_sanitizes_to_an_empty_result(self) -> None:
        """The degenerate input. Nothing to strip is not the same as crashing."""
        result = sanitize_environment({}, EnvironmentPolicy())

        assert result.env == {}
        assert result.removed == ()

    @pytest.mark.parametrize(
        "mode",
        [CredentialMode.OFF, CredentialMode.SCRUB, CredentialMode.STRICT],
    )
    def test_layer_b_does_not_mutate_the_input_either(self, mode: CredentialMode) -> None:
        """R3.6 extended past Layer A, which is the half R3.6 actually exercises.

        The existing purity test runs the default policy, so only Layer A ever
        touches the mapping. A Layer B written as `for name in list(base): del
        base[name]` would pass it and raise `TypeError` here.
        """
        underlying = {"SOME_APP_SETTING": "v", "MY_TOKEN": "s3cret", "PATH": "/bin"}
        base = types.MappingProxyType(underlying)

        result = sanitize_environment(base, policy(credential_mode=mode))

        assert dict(base) == {
            "SOME_APP_SETTING": "v",
            "MY_TOKEN": "s3cret",
            "PATH": "/bin",
        }
        assert result.env is not underlying

    def test_sanitizing_the_same_input_twice_gives_the_same_answer(self) -> None:
        """Determinism, and the guard against module-level state.

        A compiled pattern or an accumulating `removed` set held at module level
        would make the second call differ from the first - and in a suite that
        runs the sanitizer dozens of times, the symptom would be an unrelated
        test failing by execution order.
        """
        base = {boundary_key(): "parent", "MY_TOKEN": "s", "PATH": "/bin"}
        host = policy(credential_mode=CredentialMode.SCRUB)

        first = sanitize_environment(base, host)
        second = sanitize_environment(base, host)

        assert first == second


# --------------------------------------------------------------------------- #
# R4 - the default set, imported rather than forked
# --------------------------------------------------------------------------- #


class TestLayerADefaultSet:
    """R4. Two `LORE_EDEN_` names, imported. Git's imported and host-addable."""

    def test_the_default_is_the_registrys_own_two_constants(self) -> None:
        """R4.1. Asserted against the imported constants, so a rename cannot drift.

        A test restating the two literals would pass while the registry read a
        third name and the strip removed the old one - which is the failure
        `import, never fork` exists to prevent, reproduced in the test suite.
        """
        assert set(EnvironmentPolicy().boundary_keys) == {
            registry_module.ENV_INSTANCE_ID,
            registry_module.ENV_REGISTRY_DIR,
        }

    def test_the_default_has_no_prefixes(self) -> None:
        """R4.1. An empty default: a prefix strip is a host's choice, never a default."""
        assert EnvironmentPolicy().boundary_prefixes == ()

    def test_other_lore_eden_variables_survive_the_default(self) -> None:
        """R4.2. The assertion that stops a `LORE_EDEN_` prefix strip later.

        Six other `LORE_EDEN_*` names exist in this repo and every one is test
        configuration. A prefix strip would look like a simplification and would
        silently take them with it.
        """
        base = {
            "LORE_EDEN_PROFILE": "1",
            "LORE_EDEN_FULL_TESTS": "1",
            "LORE_EDEN_TESTS_BASE": "/tmp/x",
        }

        result = sanitize_environment(base, EnvironmentPolicy())

        assert result.env == base
        assert result.removed == ()

    def test_the_git_constants_are_gits_own_objects(self) -> None:
        """R4.3. Identity against the imported objects, not a re-listing."""
        assert GIT_BOUNDARY_KEYS == git_module.GIT_LOCATION_ENV_VARS
        assert GIT_BOUNDARY_PREFIXES == git_module.GIT_CONFIG_ENV_PREFIXES

    def test_git_dir_survives_the_default_policy(self) -> None:
        """R4.4, first half. Decision D1: the default stays narrow."""
        result = sanitize_environment({"GIT_DIR": "/elsewhere/.git"}, EnvironmentPolicy())

        assert result.env == {"GIT_DIR": "/elsewhere/.git"}
        assert result.removed == ()

    def test_git_dir_is_stripped_once_a_host_adds_the_constant(self) -> None:
        """R4.4, second half. The recovery path for D1, proven rather than promised."""
        host = policy(boundary_keys=EnvironmentPolicy().boundary_keys + GIT_BOUNDARY_KEYS)

        result = sanitize_environment({"GIT_DIR": "/elsewhere/.git", "PATH": "/bin"}, host)

        assert "GIT_DIR" not in result.env
        assert "GIT_DIR" in result.removed
        assert result.env["PATH"] == "/bin"

    def test_a_numbered_git_config_pair_is_stripped_by_the_prefix_constant(self) -> None:
        """R4.5. `boundary_prefixes` has a real user, and it is git's config pairs."""
        host = policy(boundary_prefixes=GIT_BOUNDARY_PREFIXES)

        result = sanitize_environment(
            {"GIT_CONFIG_KEY_0": "core.attributesFile", "GIT_CONFIG_VALUE_0": "/x", "PATH": "/bin"},
            host,
        )

        assert "GIT_CONFIG_KEY_0" not in result.env
        assert "GIT_CONFIG_VALUE_0" not in result.env
        assert result.removed == ("GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0")

    def test_no_boundary_variable_name_is_written_as_a_literal_in_the_module(self) -> None:
        """R4.6. The sets are imported; a literal would be a fork waiting to drift.

        Docstrings are exempt (see `docstring_nodes`) - documenting what is
        stripped is good, defining it from literals is the defect.
        """
        literals = set(code_string_literals(source_tree()))

        assert registry_module.ENV_INSTANCE_ID not in literals
        assert registry_module.ENV_REGISTRY_DIR not in literals
        assert "GIT_DIR" not in literals
        for name in git_module.GIT_LOCATION_ENV_VARS:
            assert name not in literals
        for prefix in git_module.GIT_CONFIG_ENV_PREFIXES:
            assert prefix not in literals


# --------------------------------------------------------------------------- #
# R5 - Layer B, and why OFF is the default
# --------------------------------------------------------------------------- #


class TestCredentialModeDefault:
    """R5. A configurable credential policy whose default does no harm."""

    def test_off_is_the_default(self) -> None:
        """R5.1."""
        assert EnvironmentPolicy().credential_mode is CredentialMode.OFF

    def test_the_token_the_library_itself_injects_survives_the_default(self) -> None:
        """R5.2. The reason `OFF` is the default, as an assertion.

        `claude_oauth_env` exists to inject `CLAUDE_CODE_OAUTH_TOKEN`. A `SCRUB`
        default would strip the variable the library's own documented happy path
        depends on, and the symptom would be the silent exit-0 that
        `BridgeOutcome.ok`'s `saw_result` requirement exists to catch.
        """
        base = {"CLAUDE_CODE_OAUTH_TOKEN": "oat-xxxx", "PATH": "/bin"}

        result = sanitize_environment(base, EnvironmentPolicy())

        assert result.env["CLAUDE_CODE_OAUTH_TOKEN"] == "oat-xxxx"
        assert result.removed == ()

    def test_the_token_is_in_no_default_boundary_set(self) -> None:
        """R5.2. It is a credential a host chooses about, not a boundary variable."""
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in EnvironmentPolicy().boundary_keys
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in GIT_BOUNDARY_KEYS

    def test_scrub_removes_a_credential_shaped_name(self) -> None:
        """R5.3."""
        result = sanitize_environment(
            {"AWS_SECRET_ACCESS_KEY": "s3cret", "PATH": "/bin"},
            policy(credential_mode=CredentialMode.SCRUB),
        )

        assert "AWS_SECRET_ACCESS_KEY" not in result.env
        assert "AWS_SECRET_ACCESS_KEY" in result.removed

    def test_strict_keeps_only_what_the_allowlist_names(self) -> None:
        """R5.4. Allowlist-only, and it narrows Layer B rather than escaping Layer A."""
        result = sanitize_environment(
            {"MY_VAR": "keep", "SOME_APP_SETTING": "drop", "PATH": "/bin"},
            policy(credential_mode=CredentialMode.STRICT, credential_allowlist=("MY_VAR",)),
        )

        assert result.env["MY_VAR"] == "keep"
        assert "SOME_APP_SETTING" not in result.env
        assert "SOME_APP_SETTING" in result.removed

    @pytest.mark.parametrize(
        ("base", "expected"),
        [
            ({"CI": "1"}, CredentialMode.SCRUB),
            ({"GITHUB_ACTIONS": "true"}, CredentialMode.SCRUB),
            ({}, CredentialMode.OFF),
            ({"CI": ""}, CredentialMode.OFF),
        ],
    )
    def test_the_environment_helper_reads_the_usual_ci_signals(
        self, base: dict[str, str], expected: CredentialMode
    ) -> None:
        """R5.5. Offered as a helper a host calls, so the choice stays in host code."""
        assert credential_mode_from_environment(base) is expected

    def test_the_mode_is_a_str_enum_without_strenum(self) -> None:
        """R5.6. `enum.StrEnum` is 3.11+ and the floor is 3.10."""
        import enum

        assert issubclass(CredentialMode, str)
        assert issubclass(CredentialMode, enum.Enum)
        assert "StrEnum" not in ENVIRONMENT_SOURCE.read_text(encoding="utf-8")

    def test_the_deliberate_omissions_are_named_in_the_docstring(self) -> None:
        """R5.7. A blocklist that does not say what it left out is not reviewable."""
        doc = ast.get_docstring(source_tree()) or ""
        omissions = ("GH_TOKEN", "GITHUB_TOKEN", "NPM_TOKEN")

        for name in omissions:
            assert name in doc, f"{name} is not recorded as a deliberate omission"
            assert name not in CREDENTIAL_KEYWORDS

    def test_scrub_is_documented_as_a_heuristic_pointing_at_strict(self) -> None:
        """R7's docstring requirement. A host needing certainty must be told where."""
        doc = (ast.get_docstring(source_tree()) or "").lower()

        assert "heuristic" in doc
        assert "strict" in doc

    def test_the_keyword_vocabulary_is_a_named_constant(self) -> None:
        """R5.8, first half. `py_string_vocab` treats an inline closed set as unnamed."""
        assert CREDENTIAL_KEYWORDS
        assert {"TOKEN", "KEY", "SECRET"} <= {k.upper() for k in CREDENTIAL_KEYWORDS}

    def test_no_inline_closed_set_of_literals_defines_a_vocabulary(self) -> None:
        """R5.8, second half. Four or more string literals in a set must be named.

        Checked against the module's AST rather than by eye: a set or frozenset
        of four-plus strings is allowed only as the value of a module-level
        assignment, which is what makes it importable and assertable by name.
        """
        tree = source_tree()
        named: set[int] = set()
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for inner in ast.walk(node.value):
                    named.add(id(inner))

        for node in ast.walk(tree):
            if not isinstance(node, (ast.Set, ast.Tuple, ast.List)):
                continue
            strings = [
                element
                for element in node.elts
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            ]
            if len(strings) >= 4:
                assert id(node) in named, (
                    "a closed set of four or more string literals must be a "
                    "module-level named constant"
                )


# --------------------------------------------------------------------------- #
# R6 - the protected floor
# --------------------------------------------------------------------------- #

PROTECTED_SAMPLE = ("PATH", "HOME", "USER", "SHELL", "TMPDIR", "TERM", "LANG", "TZ", "PWD")


class TestProtectedSystemFloor:
    """R6. Layer B cannot remove the variables a child needs in order to run."""

    def test_strict_with_an_empty_allowlist_keeps_the_floor(self) -> None:
        """R6.1. The worst thing a host can configure, and the child still runs."""
        base = {name: f"value-of-{name}" for name in PROTECTED_SAMPLE}

        result = sanitize_environment(
            base, policy(credential_mode=CredentialMode.STRICT, credential_allowlist=())
        )

        assert result.env == base
        assert result.removed == ()

    def test_scrub_keeps_the_floor(self) -> None:
        """R6.2. Including the names a keyword would otherwise reach."""
        base = {name: f"value-of-{name}" for name in PROTECTED_SAMPLE}

        result = sanitize_environment(base, policy(credential_mode=CredentialMode.SCRUB))

        assert result.env == base
        assert result.removed == ()

    def test_locale_variables_are_kept_by_a_prefix_rule(self) -> None:
        """R6.3. `LC_*` is a rule, not an enumeration, so an unlisted one survives."""
        base = {"LC_ALL": "C", "LC_CTYPE": "UTF-8", "LC_SOMETHING_NEW": "x"}

        result = sanitize_environment(
            base, policy(credential_mode=CredentialMode.STRICT, credential_allowlist=())
        )

        assert result.env == base
        assert result.removed == ()

    def test_the_locale_names_are_not_enumerated_in_the_protected_set(self) -> None:
        """R6.3. If `LC_ALL` is in the constant, the prefix rule is not what passed."""
        assert "LC_ALL" not in PROTECTED_SYSTEM_KEYS
        assert "LC_CTYPE" not in PROTECTED_SYSTEM_KEYS

    def test_the_floor_does_not_override_layer_a(self) -> None:
        """R6.4. The criterion a correct-looking implementation violates.

        A `PATH` that a host has deliberately put in `boundary_keys` comes out
        removed. An implementation that applied the floor as a final `reinstate
        these` pass would pass R6.1-R6.3 and silently turn the floor into the
        escape hatch from Layer A that R3.4 forbids - so the floor has to be
        expressed as `Layer B does not consider these`, not as `these are added
        back`.
        """
        result = sanitize_environment(
            {"PATH": "/bin", "HOME": "/root"},
            policy(
                boundary_keys=("PATH",),
                credential_mode=CredentialMode.STRICT,
                credential_allowlist=("PATH",),
            ),
        )

        assert "PATH" not in result.env
        assert "PATH" in result.removed
        assert result.env["HOME"] == "/root"

    def test_the_floor_does_not_override_a_boundary_prefix_either(self) -> None:
        """R6.4 through the prefix branch, because a partial fix passes R6.4.

        An implementation that moved the floor out of the keys branch but left a
        `reinstate these` pass in front of the prefix branch would satisfy R6.4
        exactly and still hand a host's deliberately-stripped `TMPDIR` to the
        child. The floor is Layer-B-only in both branches or in neither.
        """
        result = sanitize_environment(
            {"TMPDIR": "/parent-tmp", "PATH": "/bin"},
            policy(
                boundary_keys=(),
                boundary_prefixes=("TMP",),
                credential_mode=CredentialMode.STRICT,
                credential_allowlist=(),
            ),
        )

        assert "TMPDIR" not in result.env
        assert result.removed == ("TMPDIR",)
        assert result.env["PATH"] == "/bin"

    def test_the_floor_is_a_named_importable_constant(self) -> None:
        """R6.5. A host reading the floor must be able to read it by name."""
        assert set(PROTECTED_SAMPLE) <= set(PROTECTED_SYSTEM_KEYS)


# --------------------------------------------------------------------------- #
# R7 - segment-bounded matching, names only
# --------------------------------------------------------------------------- #


class TestScrubMatching:
    """R7. A keyword matches a segment of a name, and never a value."""

    @pytest.mark.parametrize("name", ["MONKEY", "TOKENIZER_PARALLELISM", "KEYBOARD_LAYOUT"])
    def test_an_ordinary_name_carrying_a_keyword_as_a_substring_survives(self, name: str) -> None:
        """R7.1 and R7.5. This is the test a substring implementation fails.

        Keep it. `keyword in name` passes every removal case in R7.2 and R7.3
        and fails only here - which is why these three names, and not the
        removals, are the evidence that the match is segment-bounded.
        """
        result = sanitize_environment(
            {name: "ordinary", "PATH": "/bin"}, policy(credential_mode=CredentialMode.SCRUB)
        )

        assert result.env[name] == "ordinary"
        assert name not in result.removed

    @pytest.mark.parametrize("name", ["AWS_SECRET_ACCESS_KEY", "KEY_FILE", "API_KEY_ID"])
    def test_a_keyword_at_a_segment_boundary_is_matched(self, name: str) -> None:
        """R7.2."""
        result = sanitize_environment(
            {name: "s3cret", "PATH": "/bin"}, policy(credential_mode=CredentialMode.SCRUB)
        )

        assert name not in result.env
        assert name in result.removed

    @pytest.mark.parametrize("name", ["TOKEN_PATH", "MY_TOKEN_PATH", "MY_TOKEN"])
    def test_a_keyword_matches_at_the_start_middle_and_end(self, name: str) -> None:
        """R7.3. Three positions, because an anchored regex gets one of them wrong."""
        result = sanitize_environment(
            {name: "s3cret", "PATH": "/bin"}, policy(credential_mode=CredentialMode.SCRUB)
        )

        assert name not in result.env
        assert name in result.removed

    def test_a_name_without_a_keyword_survives_whatever_its_value_looks_like(self) -> None:
        """R7.4. The no-value-inspection criterion.

        A value-shape heuristic is the thing a well-meaning implementer adds
        next. It would read credentials it has no reason to read, and it would
        produce a strip whose reason cannot be stated in `removed_env` - which
        is names-only by R9.
        """
        result = sanitize_environment(
            {"GREETING": "sk-ant-api03-xxxx", "PATH": "/bin"},
            policy(credential_mode=CredentialMode.SCRUB),
        )

        assert result.env["GREETING"] == "sk-ant-api03-xxxx"
        assert result.removed == ()

    def test_a_credential_name_with_an_empty_value_is_still_removed(self) -> None:
        """Names only cuts both ways: R7.4's rule applied to the empty value.

        `SCRUB` decides on the name, so `MY_TOKEN=` goes. An implementation that
        skipped falsy values would leave the name in the child's environment and
        out of `removed_env`, and the asymmetry with R7.4 is the tell: a
        value-blind matcher cannot consult a value to keep one either.
        """
        result = sanitize_environment(
            {"MY_TOKEN": "", "PATH": "/bin"}, policy(credential_mode=CredentialMode.SCRUB)
        )

        assert "MY_TOKEN" not in result.env
        assert result.removed == ("MY_TOKEN",)

    def test_strict_keeps_an_allowlisted_name_that_carries_a_keyword(self) -> None:
        """The two Layer B modes are alternatives, not a pipeline.

        `STRICT` is defined as `remove every key not in the allowlist`, so an
        allowlisted `MY_TOKEN` survives. An implementation that ran the keyword
        vocabulary in addition to the allowlist would pass every other Layer B
        test here and quietly make `STRICT` unable to pass a credential a host
        explicitly named - which is the only thing `STRICT` is for.
        """
        result = sanitize_environment(
            {"MY_TOKEN": "s3cret", "OTHER": "drop", "PATH": "/bin"},
            policy(
                credential_mode=CredentialMode.STRICT, credential_allowlist=("MY_TOKEN",)
            ),
        )

        assert result.env["MY_TOKEN"] == "s3cret"
        assert result.removed == ("OTHER",)

    def test_matching_is_case_insensitive_against_the_keyword(self) -> None:
        """A lowercase name is the same credential; the match must not depend on case."""
        result = sanitize_environment(
            {"my_token": "s3cret", "PATH": "/bin"}, policy(credential_mode=CredentialMode.SCRUB)
        )

        assert "my_token" not in result.env
        assert "my_token" in result.removed


# --------------------------------------------------------------------------- #
# R9 - what came out, by name
# --------------------------------------------------------------------------- #


class TestRemovedNames:
    """R9, at the sanitizer. The process-level half is in the launch-policy suite."""

    def test_removed_is_sorted_and_free_of_duplicates(self) -> None:
        """R9.2. A key hit by both layers is removed once and named once."""
        key = boundary_key()
        base = {
            key: "parent",
            "ZZ_TOKEN": "a",
            "AA_SECRET": "b",
            "PATH": "/bin",
        }
        host = policy(
            boundary_keys=EnvironmentPolicy().boundary_keys + ("ZZ_TOKEN",),
            credential_mode=CredentialMode.SCRUB,
        )

        result = sanitize_environment(base, host)

        assert result.removed == tuple(sorted(result.removed))
        assert len(result.removed) == len(set(result.removed))
        assert set(result.removed) == {key, "ZZ_TOKEN", "AA_SECRET"}

    def test_no_removed_value_appears_in_the_repr(self) -> None:
        """R9.3, scoped to removed variables only - see the spec's scoping note."""
        key = boundary_key()
        base = {key: "parent-sentinel-9f3a", "PATH": "/bin"}

        result = sanitize_environment(base, EnvironmentPolicy())

        assert result.removed == (key,)
        assert "parent-sentinel-9f3a" not in repr(result)

    def test_nothing_removed_is_an_empty_tuple(self) -> None:
        """R9.5, at the sanitizer. Empty, not None - the field is always a tuple."""
        result = sanitize_environment({"PATH": "/bin"}, EnvironmentPolicy())

        assert result.removed == ()
        assert result.env == {"PATH": "/bin"}

    def test_a_key_absent_from_the_base_is_not_reported_as_removed(self) -> None:
        """A boundary key nobody set was not removed; saying so would be noise."""
        result = sanitize_environment({"PATH": "/bin"}, EnvironmentPolicy())

        assert boundary_key() not in result.removed
