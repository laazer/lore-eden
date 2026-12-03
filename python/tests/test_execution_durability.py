"""The claim survives a real kill — proved with a real `SIGKILL`, not by reading
`atexit`'s registry.

AC30, AC31 and AC35. Criterion 7 is the one a reviewer cannot check by reading:
"an evicted container, a dead host or a killed process leaves the same recoverable
signature" is satisfied on paper by any implementation, and falsified only by
killing something.

So the pattern is `test_capacity_durability.py:26-70`'s, deliberately: a **real
child process** doing the real write, killed from outside with a signal it cannot
catch. It is not softened into "mock the clear to raise", which would test the
mock, and it is not replaced by an assertion that `atexit`'s registry is empty,
which proves nothing about recovery — a `finally` block is not in `atexit` either
and fails the same way.

Three kills, because they are three different claims:

1. **Killed while in flight** (AC31). The claim is still readable afterwards. This
   is the whole of criterion 7: the signature an evicted container leaves and the
   signature a SIGKILLed process leaves are the same one.
2. **Killed inside a resume** (AC35). The incremented attempt count is still
   there. Incrementing *after* the resume would make a backend evicted mid-resume
   spend no attempts at all, and the counter that exists to stop a crash-loop
   becomes the thing that permits one.
3. **Killed with the claim already cleared** — the control. Without it, a store
   that never cleared anything would pass both cases above, and the suite would be
   measuring nothing.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "lore_eden" / "execution"

posix_only = pytest.mark.skipif(os.name != "posix", reason="needs fork and SIGKILL")

#: How long to wait for the child to say it is ready. Generous: a loaded machine
#: is not a failing one, and a hang fails rather than wedges.
READY_TIMEOUT = 30.0

#: A child that takes a claim, says so, and then waits to be killed. Run as a
#: real child because a `SIGKILL` cannot be caught — which is the point.
CHILD = """
import sys
from datetime import datetime, timezone
from pathlib import Path
from lore_eden.execution.claim_stores import FileTurnClaimStore
from lore_eden.execution.records import TurnClaim

root, turn_id, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
store = FileTurnClaimStore(root)
store.claim(
    TurnClaim(
        turn_id=turn_id,
        backend_id="local",
        owner_token="the-killed-child",
        claimed_at=datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc),
    )
)
if mode == "resume":
    store.begin_attempt(turn_id, owner_token="the-killed-child")
if mode == "cleared":
    store.clear(turn_id, owner_token="the-killed-child", terminal="finished")
sys.stdout.write("ready\\n")
sys.stdout.flush()
# Nothing below this line runs. No `finally`, no `atexit`, no handler: a host
# that is SIGKILLed gets none of them, and that is the case recovery is for.
while True:
    sys.stdin.readline()
"""


def kill_a_child_holding_a_claim(root: Path, turn_id: str, mode: str) -> None:
    """Start the child, wait for its claim, then `SIGKILL` it.

    `SIGKILL` rather than `terminate`: a `SIGTERM` can be caught, and an
    implementation that cleared the claim from a handler would pass a test written
    with one while failing the case the criterion names.
    """
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(root), turn_id, mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        deadline = time.monotonic() + READY_TIMEOUT
        while time.monotonic() < deadline:
            line = child.stdout.readline()
            if line.strip() == "ready":
                break
            if child.poll() is not None:
                raise AssertionError(
                    f"the child exited before claiming: {child.stderr.read()}"
                )
        else:
            raise AssertionError("the child never reported a claim")
        child.kill()
        child.wait(timeout=READY_TIMEOUT)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert child.returncode != 0, "the child exited cleanly, so nothing was killed"


# --------------------------------------------------------------------------- #
# AC31, AC35 - the three kills
# --------------------------------------------------------------------------- #


@posix_only
class TestAKilledOwnerLeavesTheClaimBehind:
    def test_a_sigkilled_turn_leaves_a_readable_claim(self, tmp_path) -> None:
        """AC31. The signature an evicted container leaves and the signature a
        killed process leaves are the same one, which is what makes a single
        recovery pass possible at all."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        kill_a_child_holding_a_claim(root, "turn-killed", "hold")

        held = FileTurnClaimStore(root).claim_for("turn-killed")

        assert held is not None, "the claim is gone, so nothing can be recovered"
        assert held.owner_token == "the-killed-child"
        assert held.attempts == 1
        assert held.terminal == "", "a killed turn was recorded as finished"

    def test_a_process_killed_inside_a_resume_leaves_the_incremented_count(
        self, tmp_path
    ) -> None:
        """AC35. The ordering proof, and the reason the increment comes **first**:
        a backend evicted inside its resume must have spent the attempt. Increment
        afterwards and a turn that dies mid-resume every time is retried for
        ever — the counter that exists to stop a crash-loop permitting one."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        kill_a_child_holding_a_claim(root, "turn-resumed", "resume")

        held = FileTurnClaimStore(root).claim_for("turn-resumed")

        assert held is not None
        assert held.attempts == 2, "the resume spent no attempt"

    def test_the_control_a_cleared_claim_really_is_gone(self, tmp_path) -> None:
        """The control. Without it a store that never cleared anything passes both
        cases above, and this file measures nothing. Green before and after: it
        asserts the ordinary teardown path, not the structure being added."""
        from lore_eden.execution.claim_stores import FileTurnClaimStore

        root = tmp_path / "claims"
        kill_a_child_holding_a_claim(root, "turn-cleared", "cleared")

        store = FileTurnClaimStore(root)
        held = store.claim_for("turn-cleared")

        assert held is None or held.terminal, (
            "the clear did nothing, so the two cases above prove nothing"
        )

    def test_a_claim_outlives_a_whole_host_restart(self, tmp_path) -> None:
        """AC31's 'dead host' half, as far as a test can reach it: nothing of the
        writing process survives — not its memory, not its file handles, not its
        interpreter — and the claim is still there for a different process to
        read. Power loss is explicitly out of scope (D1) and documented in the
        store's own docstring instead."""
        root = tmp_path / "claims"
        kill_a_child_holding_a_claim(root, "turn-host", "hold")

        probe = (
            "import sys\n"
            "from lore_eden.execution.claim_stores import FileTurnClaimStore\n"
            "held = FileTurnClaimStore(sys.argv[1]).claim_for('turn-host')\n"
            "print('found' if held is not None else 'missing')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe, str(root)],
            capture_output=True,
            text=True,
            check=True,
        )

        assert result.stdout.strip() == "found"


# --------------------------------------------------------------------------- #
# AC30 - no recovery may depend on a hook running
# --------------------------------------------------------------------------- #


class TestRecoveryDependsOnNoHook:
    def test_no_module_registers_a_shutdown_hook(self) -> None:
        """AC30. Asserted over imports rather than over `atexit`'s registry: the
        registry is empty in a process that never imported the module, so reading
        it is green for the wrong reason. A `SIGKILL` runs neither an `atexit`
        callback nor a signal handler, so a claim cleared by one is reliably
        present on the tidy exits and reliably absent on the kills.

        The non-empty guard is load-bearing. `test_the_probe_itself_would_notice_a_hook`
        is a *separate test*, so pytest reports the two independently — and
        without this line this assertion passed against a package that did not
        exist yet, green for the one reason an absence check must never be green
        for. Observed at the `test-break` stage: two tests in this class passed
        while their own control failed."""
        modules = sorted(PACKAGE.rglob("*.py"))
        assert modules, f"no modules under {PACKAGE}: this check would be vacuous"
        for path in modules:
            roots: set[str] = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    roots.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    roots.add(node.module.split(".")[0])

            assert "atexit" not in roots, path.name
            assert "signal" not in roots, path.name

    def test_the_claim_is_never_cleared_from_a_finally_block(self) -> None:
        """AC30's other half, and the one a reviewer misses because a `finally`
        looks like the careful thing to do. It runs on an exception and not on a
        `SIGKILL`, so it clears exactly the claims that did not need clearing.

        Guarded against an empty package for the same reason as above."""
        modules = sorted(PACKAGE.rglob("*.py"))
        assert modules, f"no modules under {PACKAGE}: this check would be vacuous"
        offenders: list[str] = []
        for path in modules:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Try) or not node.finalbody:
                    continue
                body = "\n".join(ast.unparse(item) for item in node.finalbody)
                if any(verb in body for verb in ("clear(", "release(", "unlink(")):
                    offenders.append(f"{path.name}:{node.lineno}")

        assert offenders == [], f"a claim is cleared in a finally block at {offenders}"

    def test_the_probe_itself_would_notice_a_hook(self) -> None:
        """The control for the two assertions above: both are absence checks over a
        parse, and a parse that silently returned nothing would make them green
        however many hooks arrived. `execution/local.py` is parsed and its own
        imports are found, so the reader is known to work."""
        parsed = ast.parse((PACKAGE / "local.py").read_text(encoding="utf-8"))
        roots = {
            alias.name.split(".")[0]
            for node in ast.walk(parsed)
            if isinstance(node, ast.Import)
            for alias in node.names
        }

        assert "subprocess" in roots, "the import reader saw nothing at all"
