"""The reusable workflow takes exactly one pin.

AC1's first half and R7. A consumer writes one line —

    uses: laazer/lore-eden/.github/workflows/reusable-gates.yml@<ref>

— and the workflow checks **its own source** out at `job.workflow_sha` /
`job.workflow_repository`, which GitHub sets to the commit and repository the
caller pinned. The `lore-eden-ref` input is gone: a second ref is a second pin,
and a second pin that defaults to a branch is no pin at all.

The failure this is written against is quiet. If `job.workflow_sha` were empty
— it does not exist on GitHub Enterprise Server, an accepted limit, since
lore-eden and TinkerCG are both on github.com — a `ref:` fallback would check
out the default branch and the job would pass having graded the caller's code
against whatever is on main today. So the assertion is not "there is a pin"; it
is that **nothing here names a second ref or defaults to a branch**.

The live fresh-repo Actions run is `tin-slice-card-5`'s, which depends on this
ticket. R7 of the specification says why the criterion's original wording could
not be settled inside a stage run.
"""

from __future__ import annotations

import re

import pytest
from repo_paths import REPO_ROOT

WORKFLOW = REPO_ROOT / ".github" / "workflows" / "reusable-gates.yml"

#: Branch names a `ref:` must never fall back to. A pin that resolves to a
#: moving target is the defect, not the absence of a pin.
BRANCH_DEFAULTS = ("main", "master", "HEAD", "develop")


@pytest.fixture(scope="module")
def workflow() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


class TestThereIsNoSecondPin:
    def test_the_lore_eden_ref_input_is_gone(self, workflow):
        assert "lore-eden-ref" not in workflow

    def test_it_checks_its_own_source_out_at_the_callers_commit(self, workflow):
        assert "job.workflow_sha" in workflow
        assert "job.workflow_repository" in workflow

    def test_no_ref_falls_back_to_a_branch(self, workflow):
        """`ref: main`, `ref: ${{ inputs.x || 'main' }}` and friends. The
        fallback is what turns an unset `job.workflow_sha` into a silent pass
        over the wrong code."""
        offenders = [
            line.strip()
            for line in workflow.splitlines()
            if re.match(r"^\s*ref:", line)
            and any(branch in line for branch in BRANCH_DEFAULTS)
        ]
        assert offenders == []

    def test_no_input_defaults_to_a_branch(self, workflow):
        offenders = [
            line.strip()
            for line in workflow.splitlines()
            if re.match(r"^\s*default:", line)
            and any(f"{branch}" == line.split(":", 1)[1].strip().strip("'\"") for branch in BRANCH_DEFAULTS)
        ]
        assert offenders == []

    def test_it_does_not_hardcode_the_repository_name(self, workflow):
        """`repository: laazer/lore-eden` plus a branch ref is the shape this
        replaces; the context is the repository the caller pinned, whatever it
        is called."""
        offenders = [
            line.strip()
            for line in workflow.splitlines()
            if re.match(r"^\s*repository:", line) and "job.workflow_repository" not in line
        ]
        assert offenders == []


class TestWhatTheConsumerStillGetsToChoose:
    def test_the_profile_is_an_input(self, workflow):
        """The classifier stays advisory — CI takes the profile rather than
        self-selecting, which is deliberately out of scope."""
        assert "profile" in workflow

    def test_the_scope_is_still_an_input(self, workflow):
        assert "scope" in workflow

    def test_there_is_no_runs_on_input(self, workflow):
        """A job calling a reusable workflow may not set `runs-on`, and no
        shipped gate is platform-restricted, so the input would be an untested
        surface added for nobody."""
        assert "runs-on:" in workflow
        assert "inputs.runs-on" not in workflow
        assert "inputs.runs_on" not in workflow

    def test_the_full_history_is_still_fetched(self, workflow):
        """A branch scope needs a merge base, and a shallow clone has neither
        that nor the remote ref."""
        assert "fetch-depth: 0" in workflow
