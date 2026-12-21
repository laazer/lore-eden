"""A fake CLI agent that speaks stream-json over stdio.

Used by the bridge tests. A real subprocess rather than a mocked one, because
the things that break a permission bridge are all at the process boundary:
whether the response reaches stdin while the child is still reading, whether a
child that exited early takes the supervisor down with it, whether a denial
actually stops the agent.

Driven by argv so one script covers every scenario:

    fake_agent.py ask <tool>      ask permission, then report what it was told
    fake_agent.py ask-many <n>    ask n times
    fake_agent.py quiet <secs>    say nothing for n seconds (idle timeout)
    fake_agent.py chatty <secs>   emit constantly for n seconds (hard cap)
    fake_agent.py stubborn <secs> say nothing AND ignore SIGTERM (teardown insists)
    fake_agent.py fail            emit a failed result event
    fake_agent.py ok              emit a successful result event
    fake_agent.py crash           exit non-zero without a result event
    fake_agent.py expired         exit 0 with no stream at all (expired session)
    fake_agent.py env-echo NAME.. report which of NAME.. it actually inherited

The `env-echo` mode is how a launch-policy test observes a strip at the process
boundary rather than at a dataclass. It prints only the variables it was asked
about, and only the ones it has: a variable the sanitizer removed therefore
cannot reach stdout at all, which is what keeps the names-never-values
assertion on `ProcessResult` honest (the result's repr includes stdout).
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def read_response() -> dict | None:
    line = sys.stdin.readline()
    if not line.strip():
        return None
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def behaviour_of(response: dict | None) -> str:
    if response is None:
        return "none"
    inner = (response.get("response") or {}).get("response") or {}
    return str(inner.get("behavior") or "none")


def ask(tool: str, request_id: str = "req-1") -> str:
    emit(
        {
            "type": "control_request",
            "request_id": request_id,
            "request": {
                "subtype": "can_use_tool",
                "tool_name": tool,
                "tool_input": {"command": "echo hi"},
            },
        }
    )
    return behaviour_of(read_response())


def main() -> int:
    emit({"type": "system", "subtype": "init", "session_id": "sess-42"})
    mode = sys.argv[1] if len(sys.argv) > 1 else "ok"

    if mode == "ask":
        tool = sys.argv[2] if len(sys.argv) > 2 else "Bash"
        behaviour = ask(tool)
        emit({"type": "assistant", "text": f"permission was {behaviour}"})
        emit({"type": "result", "subtype": "success", "is_error": behaviour != "allow"})
        return 0

    if mode == "ask-many":
        count = int(sys.argv[2])
        seen = [ask(f"Tool{i}", f"req-{i}") for i in range(count)]
        emit({"type": "assistant", "text": ",".join(seen)})
        emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    if mode == "quiet":
        time.sleep(float(sys.argv[2]))
        emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    if mode == "chatty":
        deadline = time.monotonic() + float(sys.argv[2])
        while time.monotonic() < deadline:
            emit({"type": "assistant", "text": "still going"})
            # 0.02s, not 0.05s. The hard-cap test runs this against a 0.3s idle
            # budget, so at 0.05s a stall of six missed writes flips which
            # deadline fires and the test asserts the wrong one. Tightening the
            # interval widens that margin from 6 gaps to 15. Hardening, not a
            # fix: the one observed failure was never reproduced — see the note
            # in test_agent_bridge.TestTimeouts.
            time.sleep(0.02)
        emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    if mode == "stubborn":
        # `quiet` dies on a SIGTERM, so a supervisor that only ever *asks* passes
        # every teardown assertion written against it. This mode refuses the ask —
        # the way a CLI agent with children of its own does — so "teardown asks
        # then insists" (AC19) becomes falsifiable: nothing short of a SIGKILL
        # ends it.
        for ignorable in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(ignorable, signal.SIG_IGN)
        deadline = time.monotonic() + float(sys.argv[2])
        while time.monotonic() < deadline:
            time.sleep(0.05)
        emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    if mode == "env-echo":
        requested = sys.argv[2:]
        emit({"type": "env", "env": {n: os.environ[n] for n in requested if n in os.environ}})
        emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    if mode == "fail":
        emit({"type": "result", "subtype": "error", "is_error": True})
        return 0

    if mode == "crash":
        sys.stderr.write("something went wrong\n")
        return 3

    if mode == "expired":
        # What an expired `claude` OAuth session actually does: prints a login
        # message and exits **0**, having emitted no stream at all. Judged on
        # the exit code it is indistinguishable from a clean run.
        sys.stderr.write("Invalid API key · Please run /login\n")
        return 0

    emit({"type": "result", "subtype": "success", "is_error": False})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
