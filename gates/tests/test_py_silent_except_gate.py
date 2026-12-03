"""The success-shape rule, ported from loregarden's copy of this gate.

The original rule asked one question: is this a *broad* catch whose body
discards the failure? That misses the handler that lies in its signature
instead of in its catch — `except OSError: return []` out of a function
annotated `-> list[str]`, where a corrupt file and an empty one are the same
value to every caller.

The two sides of the rule are what these tests are about. It has to fire on a
narrow catch, which the gate had never done before, and it has to stay off the
cases that made narrowing the catch the recommended fix in the first place: an
`-> X | None` whose None is the declared contract, and an unannotated helper
whose caller was never promised anything.
"""

from __future__ import annotations

import json

HEADER = '"""A module under test."""\n\nimport logging\n\nlogger = logging.getLogger(__name__)\n\n'


def module(body: str) -> str:
    return HEADER + body.lstrip("\n")


def run(repo):
    return repo.gate(
        "py_silent_except_check.py", "--repo", str(repo.root), "--scope", "worktree"
    )


def check(repo, body: str):
    repo.write("server/myapp/subject.py", module(body))
    return run(repo)


EMPTY_LIST_FROM_LIST_RETURN = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError:
        return []
'''

FALSE_FROM_BOOL_RETURN = '''
def ready(path) -> bool:
    try:
        return path.read_text() == "ok"
    except OSError:
        return False
'''

EMPTY_STRING_FROM_STR_RETURN = '''
def token(path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""
'''

NONE_FROM_OPTIONAL_RETURN = '''
def name(path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None
'''

NONE_FROM_TYPING_OPTIONAL_RETURN = '''
from typing import Optional


def name(path) -> Optional[str]:
    try:
        return path.read_text()
    except OSError:
        return None
'''

NONE_FROM_STRING_ANNOTATION = '''
def name(path) -> "str | None":
    try:
        return path.read_text()
    except OSError:
        return None
'''

EMPTY_LIST_FROM_UNANNOTATED = '''
def names(path):
    try:
        return path.read_text().split()
    except OSError:
        return []
'''

EMPTY_LIST_AFTER_WARNING = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        logger.warning("could not read %s: %s", path, exc)
        return []
'''

EMPTY_LIST_AFTER_DEBUG = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        logger.debug("could not read %s: %s", path, exc)
        return []
'''

ERROR_CARRIED_INTO_RESULT = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        return [str(exc)]
'''

CONDITIONAL_RAISE_THEN_EMPTY = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        if exc.errno == 13:
            raise
        return []
'''

UNCONDITIONAL_RAISE = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        raise RuntimeError("unreadable") from exc
'''

MEANINGFUL_SENTINEL = '''
def status(path) -> str:
    try:
        return path.read_text()
    except OSError:
        return "unavailable"
'''

WAIVED_EMPTY_LIST = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError:  # py-silent: allow - an absent listing is the empty one here
        return []
'''

REPO_SURFACING_HELPER = '''
def emit_error(message: str) -> None:
    print(message)


def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except OSError as exc:
        emit_error(f"could not read {path}: {exc}")
        return []
'''

BROAD_AND_INERT = '''
def names(path) -> list[str]:
    try:
        return path.read_text().split()
    except Exception:
        return []
'''


class TestTheRuleFires:
    """A quiet exit returning what the signature says cannot mean failure."""

    def test_an_empty_list_from_a_list_return_is_flagged(self, nested_repo):
        result = check(nested_repo, EMPTY_LIST_FROM_LIST_RETURN)

        assert result.returncode == 1, result.stdout
        assert "indistinguishable from success" in result.stdout

    def test_false_from_a_bool_return_is_flagged(self, nested_repo):
        result = check(nested_repo, FALSE_FROM_BOOL_RETURN)

        assert result.returncode == 1, result.stdout

    def test_an_empty_string_from_a_str_return_is_flagged(self, nested_repo):
        result = check(nested_repo, EMPTY_STRING_FROM_STR_RETURN)

        assert result.returncode == 1, result.stdout

    def test_a_quiet_branch_beside_a_raise_is_still_flagged(self, nested_repo):
        """The branch that re-raises says nothing about the branch that does not,
        and the second one is the path nobody sees."""
        result = check(nested_repo, CONDITIONAL_RAISE_THEN_EMPTY)

        assert result.returncode == 1, result.stdout

    def test_a_debug_log_does_not_count_as_reporting_it(self, nested_repo):
        """debug sits below the default handler level, so a failure recorded
        there is recorded nowhere an operator will look."""
        result = check(nested_repo, EMPTY_LIST_AFTER_DEBUG)

        assert result.returncode == 1, result.stdout


class TestTheRuleStaysOff:
    """The cases that made "narrow the catch" the recommended fix."""

    def test_an_optional_return_is_the_declared_contract(self, nested_repo):
        result = check(nested_repo, NONE_FROM_OPTIONAL_RETURN)

        assert result.returncode == 0, result.stdout

    def test_typing_optional_spells_the_same_contract(self, nested_repo):
        result = check(nested_repo, NONE_FROM_TYPING_OPTIONAL_RETURN)

        assert result.returncode == 0, result.stdout

    def test_a_string_annotation_is_read_through(self, nested_repo):
        """`from __future__ import annotations` is not required for a quoted
        annotation, and a rule that only understood the unquoted form would
        grade two spellings of one contract differently."""
        result = check(nested_repo, NONE_FROM_STRING_ANNOTATION)

        assert result.returncode == 0, result.stdout

    def test_an_unannotated_helper_is_left_alone(self, nested_repo):
        """Without a return annotation nothing was promised, which is the
        expected-named-failure case this gate has always deliberately skipped."""
        result = check(nested_repo, EMPTY_LIST_FROM_UNANNOTATED)

        assert result.returncode == 0, result.stdout

    def test_a_warning_before_the_return_satisfies_it(self, nested_repo):
        result = check(nested_repo, EMPTY_LIST_AFTER_WARNING)

        assert result.returncode == 0, result.stdout

    def test_an_error_carried_into_the_result_satisfies_it(self, nested_repo):
        result = check(nested_repo, ERROR_CARRIED_INTO_RESULT)

        assert result.returncode == 0, result.stdout

    def test_a_raise_is_not_a_quiet_exit(self, nested_repo):
        result = check(nested_repo, UNCONDITIONAL_RAISE)

        assert result.returncode == 0, result.stdout

    def test_a_sentinel_that_carries_something_is_not_success_shaped(self, nested_repo):
        """`return "unavailable"` tells the caller what happened; `return ""`
        does not. The rule is about values indistinguishable from an answer."""
        result = check(nested_repo, MEANINGFUL_SENTINEL)

        assert result.returncode == 0, result.stdout

    def test_the_waiver_marker_is_honoured(self, nested_repo):
        result = check(nested_repo, WAIVED_EMPTY_LIST)

        assert result.returncode == 0, result.stdout


class TestRepoSurfacingHelpers:
    """A repo's own name for "a human will see this" is configuration.

    The gate ships the universal names — `print`, `print_exc`,
    `capture_exception`, and the logger methods at warning and above. A codebase
    that routes failures through its own reporting call has to be able to say
    so, or the rule reads every one of those handlers as silent. Hardcoding
    another repo's helper names is what made these gates un-extractable.
    """

    def test_an_unconfigured_helper_does_not_count(self, nested_repo):
        result = check(nested_repo, REPO_SURFACING_HELPER)

        assert result.returncode == 1, result.stdout

    def test_a_configured_helper_counts(self, nested_repo):
        nested_repo.write(
            ".lore-eden-gates.json", json.dumps({"surfacing_calls": ["emit_error"]})
        )

        result = check(nested_repo, REPO_SURFACING_HELPER)

        assert result.returncode == 0, result.stdout

    def test_a_malformed_list_fails_rather_than_disabling_the_rule(self, nested_repo):
        """A config that silently does nothing is indistinguishable from a gate
        that found nothing — the invariant the whole house-rules module holds."""
        nested_repo.write(".lore-eden-gates.json", json.dumps({"surfacing_calls": "emit_error"}))

        result = check(nested_repo, EMPTY_LIST_AFTER_WARNING)

        assert result.returncode == 1, result.stdout
        assert "surfacing_calls" in result.stdout


def test_the_original_broad_and_inert_rule_still_fires(nested_repo):
    """Adding a second rule must not have moved the first one."""
    result = check(nested_repo, BROAD_AND_INERT)

    assert result.returncode == 1, result.stdout
    assert "nothing logged, raised, or recorded" in result.stdout
