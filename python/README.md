# lore-eden (python)

The agent harness: MCP transport, the registry of MCP servers a host makes
reachable, a workflow engine, and driving a CLI agent as a subprocess.

```bash
pip install -e "python[dev]"
```

## Serving MCP

Two pieces, kept apart on purpose. A `ToolRegistry` holds what you offer; an
`McpServer` speaks JSON-RPC and dispatches into it. The transport knows nothing
about any tool, which is what makes it reusable — the version this was extracted
from imported one application's tool table at module scope, so serving a
different set of tools meant editing the protocol handler.

```python
from fastapi import FastAPI
from lore_eden.mcp import McpServer, ServerInfo, ToolRegistry, make_mcp_router

tools = ToolRegistry()

@tools.tool("greet", "Greet somebody.", {"type": "object", "properties": {"name": {"type": "string"}}})
def greet(context, arguments):
    return f"hello {arguments['name']}"

app = FastAPI()
app.include_router(make_mcp_router(McpServer(ServerInfo("my-server"), tools)), prefix="/mcp")
```

That serves `initialize`, `tools/list`, `tools/call`, `ping` and the
`notifications/initialized` handshake, single messages and batches.

### Context

Handlers receive a `context` the host supplies per request, and this package
never inspects it — a database session for one host, a config object or nothing
for another. Pass a FastAPI dependency and it is resolved per request, so a
session opened for one call is not shared with the next:

```python
make_mcp_router(server, get_session)
```

### Tool failure

A tool that raises becomes a failed *call*, not a dead connection: the message
reaches the client in `result.content` with `isError: true`. MCP models it that
way because the model on the other end is expected to read it and try something
else. A malformed request body is different — it never reached a tool, so it
comes back as a JSON-RPC parse error with a 400.

## Reaching other MCP servers

The other direction: which third-party servers this host knows about, whether
they answer, and the client config that reaches them.

```python
from lore_eden.mcp.servers import (
    McpServerCreate, check_server, client_server_entries, create_server, record_health,
)

create_server(session, McpServerCreate(
    name="docs", transport="http", url="https://example.com/mcp", auth_env_var="DOCS_TOKEN",
))

client_server_entries(session)
# {"docs": {"type": "http", "url": "...", "headers": {"Authorization": "Bearer ..."}}}
```

Two properties worth knowing, both deliberate:

**Credentials are never stored.** `auth_env_var` holds the *name* of an
environment variable. A control-plane database gets copied into scratch
directories and worktrees, and a secret at rest in it travels with every copy.
The value is read from the environment at the moment the config is built.

**Disabled servers are withheld, not removed.** A misbehaving server can be
parked without losing how it was configured.

### Health

`check_server` performs a real `initialize` handshake rather than a ping — a URL
that returns 200 for anything, or a command that starts and does nothing, is not
a working MCP server, and a check that called either healthy would be worse than
no check at all. It never raises: a check that blew up would be
indistinguishable from a server that is down.

`record_health` stores the result without touching `updated_at`, so a check does
not read as an edit in the audit trail. It also keeps *never checked* distinct
from *checked and failing*, and `tools=None` (never listed, or refused) distinct
from `tools=[]` (this server exposes nothing).

## Tests

```bash
cd python && python -m pytest
```

The health tests run a real MCP server over a real subprocess — one built from
this package's own `McpServer`. Both halves are exercised against each other
rather than against a fixture that agrees with itself.

### Where the time goes

`lore_eden.testing.pytest_profile` records per-test setup, call and teardown
seconds as named metrics, and prints the slowest. It is inert until
`LORE_EDEN_PROFILE` names an output file; `LORE_EDEN_PROFILE_TOP` sets how many
rows print (default 15). A suite opts in from its `conftest.py`:

```python
from lore_eden.testing import pytest_profile

def pytest_configure(config):
    pytest_profile.register(config, suite="server")
```

```bash
LORE_EDEN_PROFILE=.profile/python.json python -m pytest -q
```

It works under pytest-xdist: only the controller writes, so `-n auto` still
yields one file covering every test.

`lore_eden.testing.profile_delta` is the gate on top of it: a run's per-file
seconds against the median of the newest ten complete runs, failing when a suite
grew more than 20% and naming the ten files that grew most. `from-jest` turns
`jest --json` output into the same schema, so a frontend suite is compared by the
same code. Which runs may form a baseline (a trunk's, never a pull request's) is
the caller's choice:

```bash
python -m lore_eden.testing.profile_delta baseline --run main-3/ --run main-2/ --out base.json
python -m lore_eden.testing.profile_delta compare --baseline base.json --current this-run/
```


## Driving a workflow

A workflow is a list of stages and the transitions between them, both data. This
package routes the cursor and runs the gates; it has no idea what a stage *does*,
and no idea what a work item is.

```python
from lore_eden.workflow import StateMachine, load_template

template = load_template(Path("workflows/recipe.yaml"))
plan = StateMachine.resolve_next_stage_key(template.stages, template.transitions, "cook")
plan.to_key        # "taste"
plan.upstream      # False
```

A reject follows its declared transition; a pass falls through to linear stage
order. `reset_upstream_stages` puts the stages a reroute invalidated back to
pending, and `skip_intermediate_stages` marks what a forward branch jumped over
as `wont_do` — left pending they never resolve, and a work item derived from
stage statuses would hang after finishing its branch.

### Checklists

A stage may carry a `checklist`. The version this was extracted from expanded
three placeholders inline by reading fields off a software-ticket model. Those
are one product's vocabulary, so expansion is a registry instead:

```python
expand_checklist(stage.checklist, {"{{tasting_notes}}": lambda panel: [...]}, panel)
```

Unregistered tokens pass through unchanged — dropping them would silently
shorten a checklist its author wrote deliberately.

### Gates

Gates are configuration: command templates, run in a directory, with
placeholders filled from a context you build.

```python
from lore_eden.workflow import GatesConfig, run_gates_with_autofix

config = GatesConfig(enabled=True, commands=["ruff check ."], autofix_commands=["ruff check --fix ."])
cycle = run_gates_with_autofix(config, repo_root=worktree, context={"transition": "draft_to_review"})
```

Nothing in the engine names a linter — that example is data you supplied.

Two distinctions the outcomes preserve, both of which cost real time when they
were collapsed:

- **`UNAVAILABLE` is not `FAILED`.** A gate that timed out or is not on PATH
  never ran. Reporting it as a failure sends it to the stage's agent to fix, and
  no agent can install a toolchain it cannot see.
- **`SKIPPED` is not `PASSED`.** A run that passed a real gate and one where
  nothing was configured must not read the same.

`run_gates_with_autofix` runs one repair cycle — fixers, then a re-run. Not a
loop: if the fixers did not clear it, running them again will not either. What
happens next is your escalation policy, and `autofix_agent_fallback` records the
intent for it. A gate that could not *run* is never retried.

**`repo_root` must be the tree the stage actually wrote in.** Run gates in a
shared checkout and every one of them passes on work it never saw.


## Running a CLI agent

```python
from lore_eden.agents import PermissionBridge, PermissionDecision

class Inbox:
    def decide(self, request, *, cancelled):
        # Blocking is fine — waiting for a human is the normal case.
        answer = wait_for_approval(request.tool_name, request.tool_input, cancelled)
        return PermissionDecision(approved=answer.allowed, message=answer.reason)

outcome = PermissionBridge(
    argv=["claude", "-p", "--output-format", "stream-json", ...],
    cwd=worktree,
    policy=Inbox(),
    idle_timeout=300,
).run(stdin_text=prompt)
```

Four pieces, separate on purpose: `protocol` (the wire format, pure functions),
`policy` (what a host decides), `process` (subprocess supervision), `bridge`
(the loop joining them). The version this came from had all four in one
1,400-line class interleaved with one control plane's scope-rerouting, rework
budgets, rate limits and telemetry. The protocol is the same everywhere; the
policy never is.

### The default policy refuses

An unconfigured bridge that approved would run tools nobody decided to allow,
with nothing saying so. `allow_all()` exists and has to be asked for by name.

### Two timeouts, not one

A single wall-clock deadline kills a long run that is working perfectly — an
agent editing twenty files legitimately takes longer than one editing two, and
no number is generous enough for the second without being useless for the first.

- **Idle** — the longest the process may go saying *nothing*. Output is
  progress, so any line resets it. This is what catches a hung agent.
- **Hard** — an absolute ceiling (6× idle by default). A process emitting a line
  every few seconds forever never trips the idle budget; this catches the loop
  that is busy rather than stuck.

They are reported separately because they diagnose different faults: idle is
usually a wedged tool, hard is usually a loop, and a caller routes them
differently.

The reading happens on a thread. Iterating the pipe directly blocks until a line
arrives, so nothing else runs while the process is silent — and a deadline
checked only when output appears cannot fire on a process producing none, which
makes it a timeout that works for every case except the one it was written for.

### Traps the protocol module handles

- **An approval with an empty `updatedInput` overwrites the agent's arguments.**
  A well-meant "no changes" silently strips the command a shell tool was about
  to run, so it is omitted rather than sent empty.
- **A denial still has to be sent.** An agent waiting on an answer that never
  comes hangs rather than exits.
- **A result event can report failure while the process exits 0.** Reading only
  the exit code calls that a success.
- **A run can report *nothing* and exit 0.** `BridgeOutcome.ok` requires a
  result event, not just a clean exit — see below.


## Building the command line

`build_invocation` turns an adapter-neutral request into argv. It exists because
every CLI spells the same six ideas differently, and several of the couplings
between them are undocumented and silent when broken.

```python
from lore_eden.agents import CliAdapter, InvocationRequest, build_invocation, claude_oauth_env

request = InvocationRequest(
    adapter=CliAdapter.CLAUDE,
    workspace_root=repo,
    system_prompt=instructions,      # the text; the backend says where it landed
    staged=staged,                   # `backend.stage(TurnPayload(...))`
    interactive=True,          # hold stdin open so the bridge can answer
    model="opus",
    effort="high",
    env=claude_oauth_env(token_file=cached_token),
)
invocation = build_invocation(request)
```

### What it knows that you would otherwise learn the hard way

- **`claude -p --output-format stream-json` is rejected without `--verbose`.**
- **Print mode needs `--include-partial-messages`** — it is the only stdout
  heartbeat print mode produces, and without it a long silent think is
  indistinguishable from a hung process, so the idle timeout fires on a working
  agent. A bridged run already emits an event per message, so there the flag is
  opt-in volume.
- **`cursor-agent` has no `--input-format`**, so it cannot be bridged at all.
  Asking for `interactive=True` raises `UnsupportedInvocationError` rather than
  producing a command that hangs on stdin nobody will read. Same for codex and
  opencode.
- **Effort is not a flag everywhere.** `claude` takes `--effort`; **cursor folds
  it into the model id** (`sonnet-4.5` → `sonnet-4.5-high`). A host that sets
  effort on a cursor run expecting a flag gets the default effort and nothing
  says so. `CliInvocation.model` records what was actually pinned.

### The token, and the silence

`claude` reads `CLAUDE_CODE_OAUTH_TOKEN`. Shell out without it and the CLI
reports "not logged in" while the terminal that spawned it is signed in — its
interactive session lives somewhere a subprocess cannot reach.

Worse is an *expired* token: the CLI prints a login message and **exits 0**,
having produced no stream. Exit code, no reported failure, no timeout — every
signal says the run was fine, and a stage advances on work nobody did.

So `BridgeOutcome.ok` requires `saw_result`: a run that reported nothing did not
succeed, whatever it exited with. `ended_silently` separates that case from a
real failure, because the remedy is different — it is an authentication problem
on the host, and retrying gets the same silence.

`claude_oauth_env` returns `{}` when there is no token rather than raising: an
interactive host may be authenticated another way, and guessing that this is
broken would break it.


## What a launch is allowed to be

A launch policy is read **per launch**, not per supervisor. `launch_policy`
takes either a `LaunchPolicy` or a callable that produces one, and the callable
is asked again on every `run()` — so a policy a host revokes stops applying from
the next launch rather than from the next process.

```python
from lore_eden.agents import (
    CredentialMode, EnvironmentPolicy, LaunchPolicy, PreflightFailed,
)
from lore_eden.execution.supervisor import TurnSupervisor

def require_workspace(context):
    if "PATH" not in context.env:
        raise PreflightFailed("the sanitizer took PATH")

result = TurnSupervisor(
    argv=invocation.argv,
    launch_policy=LaunchPolicy(
        preflight=require_workspace,
        environment_policy=EnvironmentPolicy(credential_mode=CredentialMode.OFF),
    ),
).run()

if result.refused:
    print(result.launch_refused)      # why; `stderr` is empty, nothing ran
print(result.removed_env)             # names of what was stripped, never values
```

### The preflight

The library owns *when* it runs — once per launch, after the child environment
is computed and before the process starts. The host owns *what* it checks. It is
handed a `LaunchContext(argv, cwd, env)` whose `env` **is** the environment the
child will receive, already sanitized and already overlaid, so a preflight can
assert on `PATH` and mean it.

**Any** exception refuses the launch, not only `PreflightFailed`: a preflight
that crashed has not established the condition it exists to check, and a
handler keyed to the library's own type would let an `OSError` out of a host's
repair step escape into a caller with no `try`. `run()` itself does not raise —
a refusal is an outcome of the run — and returns
`TurnResult(returncode=None, launch_refused=<reason>)`, where `refused` is
`True`. `KeyboardInterrupt` and `SystemExit` still propagate. A missing binary
also reports `returncode=None`, which is why `launch_refused` is a field of its
own rather than something a caller infers.

### Two layers over the environment

`sanitize_environment(base, policy)` is a pure function over a mapping — no
ambient read, no mutation of the input, no `subprocess` anywhere near it — so a
backend that *constructs* a child environment calls the same code.

**Layer A, the boundary strip, cannot be disabled.** No mode and no allowlist
turns it off, and `EnvironmentPolicy` has no field that could: a boundary key
named explicitly in `credential_allowlist` under `STRICT` is still removed. The
reason is correctness rather than secrecy — a child that inherits
`LORE_EDEN_INSTANCE_ID` declines to register itself, so the parent's record
silently stands in for it. The default set is exactly that variable and
`LORE_EDEN_INSTANCES_DIR`, imported from `lore_eden.env_names` — a leaf that
imports nothing, so reaching the two names costs no package — rather than
restated. Git's location variables are **not** in the default (they are
git's bindings, not the control plane's identity) but are offered as
`GIT_BOUNDARY_KEYS` / `GIT_BOUNDARY_PREFIXES`, imported from `lore_eden.git`,
for a host that adds them:

```python
from lore_eden.environment import GIT_BOUNDARY_KEYS

policy = EnvironmentPolicy(
    boundary_keys=EnvironmentPolicy().boundary_keys + GIT_BOUNDARY_KEYS,
)
```

**Layer B, the credential policy, is the host's choice, and
`CredentialMode.OFF` is the default.** That default is a fact about this
library, not a preference: `claude_oauth_env` above exists to *inject*
`CLAUDE_CODE_OAUTH_TOKEN`, so a credential-stripping default would remove the
variable the documented happy path depends on — and its failure mode is exactly
the silent exit-0 that `BridgeOutcome.ok`'s `saw_result` requirement exists to
catch. `CredentialMode.SCRUB` matches a keyword vocabulary at `_`-delimited
segment boundaries of a variable **name** and never reads a value, so `MONKEY`
and `TOKENIZER_PARALLELISM` survive while `AWS_SECRET_ACCESS_KEY` does not. It
is a **heuristic**; a host that needs certainty uses `CredentialMode.STRICT`
with a `credential_allowlist`. Neither mode can remove the system variables a
child needs in order to run (`PROTECTED_SYSTEM_KEYS`, plus every `LC_*`) — a
floor, not an exhaustive answer. `credential_mode_from_environment(env)` returns
`SCRUB` under CI and `OFF` otherwise, offered as a helper a host calls so the
choice stays visible in host code.

The order is base → Layer A → Layer B → `env_overlay` **last**. The overlay is
the launcher speaking and outranks both layers, which is how a launcher gives a
child a boundary variable of its own on purpose; a key the overlay reinstated is
absent from `removed_env`, because the child received it. With no policy and no
overlay, `environment()` still returns `None` — inherit unchanged, rather than a
snapshot of `os.environ` taken at import time.


## Telling an agent what to do

Prompt assembly is the most domain-specific thing in a harness and the one most
often welded to the runner. In the source project `_build_prompt` ran to ~140
lines of tickets, acceptance criteria, evidence ledgers and a stage-report
contract — none of which means anything to a host doing something else.

So the harness knows only that something takes a context and returns text:

```python
class Draft:
    def build(self, context: PromptContext) -> str:
        return f"Write about {context.values['topic']}."
```

`PromptContext` carries a free-form `values` mapping rather than named fields,
because naming them means choosing a vocabulary and every candidate belongs to
some particular host. `StaticPrompt` and `TemplatePrompt` cover the easy cases;
`TemplatePrompt` **raises on a missing key** rather than rendering an empty slot,
since a prompt with a hole gets answered anyway, badly, and the run then looks
like a model failure rather than a wiring one.


## Dispatch and approvals

Moving a work item through its workflow, and asking a human when a stage needs
signing off.

```python
from lore_eden.workflow import GateService, WorkflowCursor, advance, start

cursor = start(WorkflowCursor(item_id="app-1"), stages).cursor
cursor = advance(cursor, stages, transitions).cursor
```

The item is a **work item**, and this knows almost nothing about it: an id, a
cursor, which stages resolved, and somewhere to record why it is stuck. The
version this came from was typed against one product's ticket model in every
method, which is why the same dispatch logic could not be reused for anything
else even though none of it was ticket-specific.

State is a **value**, not a row. A cursor goes in and a new one comes out; the
host maps it to and from its own storage. That is what lets all of this be
tested without a database.

### Approvals name a subject, not a ticket

```python
Approval(subject_type="grant_application", subject_id="app-1", title="Fund it")
```

The record this came from had four foreign keys into one product's schema, which
is what stopped it being used for anything else. A type and an id means one store
holds approvals for whatever a host has.

The keys are **gone rather than nullable**: a nullable FK still constrains what
can be stored to rows in that table, which is the coupling, and a column nothing
references reads as an oversight.

### Three outcomes, not two

- **approved** — the stage passes, the item moves on
- **approved with rework** — the gate is satisfied *and* something must be redone
  first. A reviewer saying "yes, but fix the budget line" is not rejecting, and
  forcing it into a rejection loses the difference between "this failed" and
  "this passed, with follow-up"
- **rejected** — back to the previous stage, or blocked in place if there is
  nowhere to send it

### Auto-approval still writes a row

A gate that auto-approved silently would be indistinguishable from one that never
ran, so "was this signed off, and by whom?" would have no answer for exactly the
runs where it matters most. `resolved_by` distinguishes a person from
`AUTOMATION`.

### Answering a stage the item has left is refused

The item moves on while a question sits unanswered; applying the answer to
wherever it is *now* would resolve a stage nobody asked about. It blocks and says
so.

### Resuming is a hook

Approving a gate leaves the item on a stage ready to run, and asking the operator
to then press Run is a second decision carrying no information — but *what*
running means is the host's.

## Running a stage

`lore_eden.runner` is the loop that joins the two halves. Before it, the workflow
package could say which stage is next and the agents package could run a
subprocess, and nothing connected them — so every host wrote this loop, and this
loop is where all the decisions are.

```python
from lore_eden.runner import AgentBinding, AgentRegistry, StageRunner

registry = AgentRegistry()
registry.register(AgentBinding(agent_id="writer", prompt=Draft(), policy=my_policy))
registry.register(AgentBinding(agent_id="critic", prompt=Critique(), policy=my_policy))

runner = StageRunner(
    registry=registry, stages=stages, transitions=transitions,
    workspace_root=repo, prompt_dir=repo / ".prompts",
    gates=GatesConfig(enabled=True, commands=["pytest"]),
)

execution = runner.run_stage(cursor)
cursor = execution.dispatch.cursor
```

Resolve the agent, build the prompt, run it through the bridge, judge the run,
gate it, advance the cursor.

### Exit 0 is not a pass

The rule the package exists to hold. A CLI agent exiting 0 means the process
ended; it says nothing about whether the work was done. An agent that misread the
task, ran out of context, or decided the request was impossible all exit 0 after
saying so politely.

Mapping `returncode == 0` to a pass is the most tempting shortcut available,
because it works in every happy-path test anyone writes. So the default reader
**requires an explicit report**:

```
STAGE-OUTCOME: pass
STAGE-OUTCOME: reject   the opening does not say what this is about
```

Anything else is a reject carrying a reason that names *which* failure it was —
a run that crashed, one that timed out, one that ended in silence, and one that
finished chattily without a verdict are four different problems and a caller has
to tell them apart. `StageReport.reported` says whether the verdict came from the
agent or was inferred.

The last matching line wins, not the first: an agent that reconsiders leaves
both, and its final word is the one it meant.

### Gates run only on a pass

Gating work the agent has already disowned spends a test suite to confirm
something known. A gate that then fails turns the pass into a reject, and
`StageExecution.gate_blocked` distinguishes that from the agent rejecting its own
work — same outcome, different conversation with whoever looks at it next.

### Agent resolution is one function

`resolve_agent(stage, override=..., default=...)` — precedence stated, no I/O,
testable without running anything. Override, then the stage, then a host default.

This is a module rather than two lines because the source project resolved it
from three places at once with no stated order, and the result is a filed bug: a
stage honours a **stale** pin, dispatches to the wrong agent, which routes back,
which reads the same stale pin. A loop costing a full agent run per iteration.

The failure was never that three sources is too many — it was that the
precedence lived in the order of some `if` statements spread across a service,
so nobody could see it, test it, or say what it was. `AgentResolution.explain()`
names the winner and what lost.

**An override is consumed.** `consumes_override` tells the caller to clear the
stored pin, because a pin that outlives the run it was set for is read again by
the next one — which is the loop above.

## Storage

Protocols first, implementations second — and that ordering is the point.
Whichever schema gets written first becomes the thing everything couples to, so
the interface has to exist before any schema does. The source project has no
storage seam at all, which is what makes its orchestration hard to lift.

```python
from lore_eden.store import InMemoryCursorStore, InMemoryRunStore, RunRecord
```

`lore_eden.store` imports no database library. `lore_eden.store.sql` does, behind
the `sql` extra:

```bash
pip install "lore-eden[sql]"
```

A host with its own database implements `CursorStore` and `RunStore` and installs
neither. A test asserts the purity by importing `workflow`, `runner`, `agents` and
`store` in a **subprocess** and inspecting its `sys.modules` — by the time the test
file itself runs, its own imports have polluted the picture.

The in-memory stores are not only a test double. A host running one work item at a
time in one process — a script, a CLI, a scheduled job — needs no database, and
making it install one would tax the simplest case. Both implementations run through
the same test suite, which is what keeps the dict version a usable deployment rather
than a stub that drifts.

### A run that died is not a run that is going

A process holding a `running` row that is then killed — a reboot, an eviction, a
Ctrl-C — leaves that row saying `running` forever. Nothing can tell it from work in
flight, so a UI shows it busy, a queue will not start the next item, and the work
item reads as blocked. That is how a dead run becomes a blocked ticket nobody can
explain.

So a run carries a **heartbeat**, and `effective_status()` reports a stale `running`
as `abandoned`. Computed, never stored: whatever kills the process is exactly the
thing that stops it writing a final status, so a status only a live process could
write is no use for describing a dead one.

Read `effective_status()` anywhere a human or a queue acts on the answer. `status` is
what was written; `effective_status()` is what is true.

### Reading an override consumes it

`take_agent_override` returns the pin **and clears it**, in one call, because the
alternative is a caller that reads and forgets to clear — which is the source's
stale-pin dispatch loop. `save_cursor` deliberately does not write the field either:
a caller holding a record read *before* the take would otherwise put the pin back.

### Foreign keys, and where the PRAGMA goes

SQLite ignores foreign keys unless asked, **per connection**. A schema declaring them
enforces nothing by default, so a test writing an orphan passes and proves the
opposite of what it looks like it proves.

`enforce_sqlite_foreign_keys()` registers the PRAGMA on the SQLAlchemy `Engine`
*class*, so the application's engine, each test's, and a one-off script's all get it.
Registered per engine, the one engine somebody forgot is the one that writes the
orphan.

### Migrations are append-only

A migration that has run somewhere cannot be edited, because the database it ran
against will not run it again — editing one produces two schemas both claiming the
same version. Each guards its own changes and is safe to re-run, which is why there
is no ledger table: a ledger is one more thing that can disagree with the schema it
describes.

## Supervising work that is not a local subprocess

`lore_eden.supervision` is the harness a supervisor is built out of when the
thing it supervises might not be a process on this machine. One backend ships
with it — a local process group — but the liveness contract is deliberately not
pid-shaped, because a container, a pod or a queue lease has no pid at all.

```python
from lore_eden.supervision import (
    InMemorySupervisionStore,
    Liveness,
    LocalProcessBackend,
    SignalGroupReclaim,
    SupervisedRecord,
    reaping_supervisor,
    run_command,
    supervisor,
)
from lore_eden.supervision import PsIdentity

probe = PsIdentity(run_command)
store = InMemorySupervisionStore()
backend = LocalProcessBackend(store, probe)

# A looking handle. It has no `reclaim` attribute at all.
reader = supervisor(backend)
assert not hasattr(reader, "reclaim")

# A reaping one cannot be built without being handed the means to reap.
reaper = reaping_supervisor(SignalGroupReclaim(probe), backend)
```

Three shapes are worth knowing before reading the modules:

**Liveness has three answers.** `records` holds every enum in the package:
`Liveness` is `alive` / `dead` / `unknown`, each with a `LivenessReason`. A
local backend answers `dead` only from a probe that proves process identity —
the kernel instance the token named is gone, no process holds its pid in a
namespace that *is* this one, or the recorded start value has changed — and
never from a bare PID existence check. The inverse is stricter and also holds:
`alive` never follows from pid existence alone, so a pid that exists with an
unreadable start value is `unknown`. A caller that needs a binary answer rounds
it at its own call site, explicitly.

**A record separates where to reach it from who owns it.** `SupervisedRecord`'s
discovery half — `backend_id`, `address`, `labels` — can outlive the process it
describes, which is why none of it proves anything. Its `identity_token` cannot,
and `protocols` publishes the comparison as the predicate of a single
conditional write:

```python
store.reclaim_if_owned(record_id, identity_token=..., expected_version=..., change=...)
```

There is no `load`/`save` pair and no `atomic()`: read-then-check-then-act *is*
the defect. `memory_store` and `file_store` implement that statement — the
second holding one `flock` across the comparison and the write — and one
conformance suite covers both, so the call cannot have two answers on two hosts.

**Reaping is the type of the handle, not a flag.** `harness` publishes
`SupervisorView` and `ReapingSupervisor`; the second takes a `ReclaimAuthority`
with no default, no `None` accepted and nothing in the package that supplies
one. A read-only or embedded consumer is unable to reap by the shape of what it
was handed. `reclaim` probes first, refuses on `unknown` without signalling or
writing anything, and on `alive` takes the record *before* it calls the
authority — taking it is how the caller establishes it owns what it is about to
signal.

`identity` mints and reads the token and is the only module here permitted to
spawn; on Linux the token carries `/proc/sys/kernel/random/boot_id` and raw
start ticks compared as integers, and on a host with no `/proc` it reads
`ps -p <pid> -o lstart=` through an injected runner with `LC_ALL=C` and `TZ=UTC`
pinned and nothing inherited. Which probe a host uses is a constructor argument,
never a branch on the platform: CI runs one of them and a development machine
the other, so an inline branch would leave one untested everywhere. `local` is
the one shipped backend and the only module permitted to import `signal`.

`reclaim` is the only operation. There is deliberately **no restart or re-run
path** in the package, so there is no second operation left ungated; that is
asserted structurally rather than assumed. A later one needs an acceptance
criterion of its own first.

## Where a turn runs: the execution backend

`lore_eden.execution` owns the half of running an agent that is not about
agents at all: a turn as a **value**, a deadline loop that drives a handle, and
a durable record that the turn is in flight. `lore_eden.agents` sits on top of
it and never learns which backend it got.

```python
from lore_eden.agents.bridge import PermissionBridge
from lore_eden.execution.claim_stores import FileTurnClaimStore
from lore_eden.execution.container import ContainerBackend
from lore_eden.execution.records import TurnPayload

claims = FileTurnClaimStore(state_dir / "turns")
backend = ContainerBackend(claims=claims, image="ghcr.io/example/agent:1")

# The system prompt's *text* crosses, and the backend says where it landed.
staged = backend.stage(TurnPayload(files={"system-prompt": instructions}))

outcome = PermissionBridge(
    argv=invocation.argv,        # built against `staged.paths`
    backend=backend,
    staged=staged,
    policy=host_policy,
    idle_timeout=300.0,
).run()
```

Seven modules, and which one to read for what:

- `records` — every value a turn is made of, and every enum the package has.
- `protocols` — the two seams: `TurnHandle` (one running turn) and
  `ExecutionBackend` (one kind of execution).
- `supervisor` — the deadline loop, above the backend.
- `local` — a turn as a child of this process. The one module that may spawn.
- `container` — a turn in a container, over an injected `docker` runner. No
  daemon library is a dependency.
- `claims` and `claim_stores` — the durable intent that a turn is in flight.

### A turn is a value, not a call

`TurnSpec` is frozen and JSON-shaped: no `Path`, no open file, no handle on
anything. That is what lets a backend on another host be handed one. `cwd` is a
string the **backend** interprets, never a path the caller dereferences — and a
`Path` added "just for `cwd`" would leave every behavioural test green and the
value uncrossable, which is why it is asserted structurally.

The same rule is why a system prompt travels as text. `claude` wants
`--append-system-prompt-file`, and a host path in that flag is a shared
filesystem assumed silently. So the prompt's contents go into a `TurnPayload`,
the backend stages them, and the flag is emitted against the staged path.
Asking for one that was never staged raises rather than building a command that
fails obscurely inside the container.

### The claim is written before the turn starts

`backend.start()` records the claim **before the turn starts**, and teardown
only ever clears it. That ordering is the whole mechanism: a claim written
afterwards is absent for exactly the window recovery exists to cover, so a
container evicted between the spawn and the write leaves nothing behind at all.

Because the claim precedes the start and teardown only clears it, an evicted
container, a dead host and a `SIGKILL`ed process leave the **same** recoverable
signature — one claim, no terminal. That is what makes a single recovery pass
possible rather than one per failure mode.

Nothing here depends on a shutdown hook or a `finally` clause running. No
module in the package imports `atexit` or `signal`, and no claim is cleared
from a `finally`: a `finally` runs on an exception and *not* on a `SIGKILL`, so
clearing there gives up precisely the claims that did not need giving up and
keeps the ones recovery is for.

### Durability covers process death, not power loss

`FileTurnClaimStore` writes every record whole through `os.replace`, a POSIX
rename. That survives **process death** in all its forms — a `SIGKILL`, an OOM
kill, a container eviction, a reboot — and a reader never sees half a record.

It does **not** survive **power loss**, and that is a deliberate limit rather
than an oversight: surviving it needs a flush of the record *and* of the
directory holding it, neither of which is here. The store's own docstring says
so in those words, and a later change that wants it edits that docstring in the
same commit.

### Recovery is at-least-once, so a turn's side effects must be idempotent

`recovering_turn_runner(...).recover()` is **at-least-once**. The same orphan
can be recovered twice — by two hosts, or by one host whose sweep died after
acting and before recording — so a turn's external side effects must be
**idempotent**. Nothing in this package can make them so; it can only promise
not to pretend otherwise.

Three rules keep that from becoming a licence to guess:

- **Exactly one sweeper, admitted by the store.** Not a lock on the machine:
  `flock` is local to a kernel under options nothing can state from here, and
  two hosts sharing a store is the case a sweep exists for. A sweeper the store
  refuses returns without sweeping and without raising — being refused is the
  normal path for every host but one.
- **`UNKNOWN` refuses.** A probe that cannot prove the previous owner dead
  writes nothing and ends nothing. For a container that means an unclassifiable
  `docker inspect` failure is `UNKNOWN`, never rounded to dead: an unreachable
  daemon read as "no such container" is every in-flight turn on the host
  declared dead at once.
- **Resumes are bounded.** The attempt counter is spent *before* the resume and
  reset only by a terminal, so a backend that can be evicted repeatedly cannot
  crash-loop the scheduler. `MAX_RESUME_ATTEMPTS` is the cap, and going over it
  writes a terminal naming the exhaustion rather than quietly stopping.

The capability to sweep is the **type of the handle**. `turn_runner(...)` has
no `recover` attribute at all, and `recovering_turn_runner(...)` cannot be
built without a `SweepAuthority` somebody handed in — nothing in the package
hands one out. An embedded consumer is therefore unable to sweep by the shape
of what it was given, with no flag to set wrong.

### What the container backend knows that you would otherwise measure

Each of these is a defect the obvious implementation ships, and each was
measured against a real daemon rather than reasoned about:

- **`docker run`'s exit code cannot carry the turn's result.** 125, 126 and 127
  are CLI-reserved and an unreachable daemon exits **1**. The result comes from
  `docker inspect --format` against the container **id**.
- **A container name is reusable the moment the container is removed.** So the
  identity token is `.Id` **plus** `.State.StartedAt`, and nothing is ever
  addressed by name. The start time is what distinguishes a restarted container
  from the one the claim names.
- **`--rm` defeats the inspect**, because the container is gone the instant it
  exits — so every turn would read as lost. The removal is explicit instead,
  ordered after the inspect.
- **`docker cp` creates no intermediate directories.** A payload staged into a
  chosen `/work/` works on an image that happens to have it and fails on every
  other, so the target is `/tmp` as one flat component.
- **An unrecognised outcome is lost, a zero included.** `docker info` exits
  **zero** with an unreachable daemon, so a rc of 0 is not evidence a turn ran.

The CLI is reached only through two constructor seams — `invoke` for the
one-shot calls and `spawn` for the attached run — both defaulting to
module-level functions, so a test that passes a fake has genuinely replaced the
daemon. No Docker library is a dependency.

## Metering one machine's capacity

One Docker daemon, several agents, nothing at the daemon enforcing sharing: the
machine gets over-subscribed and every suite on it slows down together.
`lore_eden.capacity` is the ledger that stops it — ceiling discovery, leases
held and waiting, admission under a policy the pool declares for itself,
reclamation of leases whose holder died. One `status()` call answers both *may
I go?* and *when will I go?*.

```python
from lore_eden.capacity import (
    CapacityBoard,
    CapacitySettings,
    Claim,
    DomainSpec,
    FifoQueue,
    InMemoryCapacityStore,
    UnusableLedgerPolicy,
)

board = CapacityBoard(
    InMemoryCapacityStore(),
    settings=CapacitySettings(
        ceiling_cpus=4.0,
        ceiling_memory_mb=8192,
        max_leases=2,
        # Each pool registered with the policy that governs it. A pool named by
        # no domain falls under the host's own line, which is this one.
        domains=(DomainSpec("host", FifoQueue(counter_pool_id="host")),),
    ),
)
board.refresh_ceiling("host")

answer = board.reserve(
    Claim(
        holder_label="my e2e suite",
        cpus=2.0,
        memory_mb=4096,
        on_unusable_ledger=UnusableLedgerPolicy.REFUSE,
    )
)
assert answer.may_start
```

Importing the package pulls in no database driver at all — no SQLModel, no
SQLAlchemy, no psycopg, no Django. The storage is a protocol with three
implementations here (a dict, a directory, SQL) and room for a host's own, which
is what lets a Django host and a SQLModel host hold leases on one board.
`SqlCapacityStore` lives in `lore_eden.store.sql` and is reached by that path,
because re-exporting it from the `lore_eden.store` barrel *is* the import the
barrel promises not to do.

The walkthrough, in the order it reads: `records` (the values and every enum),
`clock` (one clock, with a backwards step clamped to no time elapsed),
`protocols` (the storage seam), `claims` (what a caller asks for), `outcomes`
(what it gets back), `ceiling` (the limit and where it came from),
`docker_source` (the one module that spawns a process), `policies` (how a
registered domain grants), `line` (the read-side line: grouping, ranking and
the wait estimate, as pure functions that write nothing), `settings`, `board`
(the engine), `memory_store`, and `file_store`.

### A domain declares how it grants

Admission used to be a property of the board: one line, one rule, and no place a
pool could say how it hands capacity out. Now a pool is registered — a
`DomainSpec` binding it to a **grant policy** — and the board dispatches on that.
Three ship:

| Policy | What it does | Order | Queues? |
|---|---|---|---|
| `FifoQueue(counter_pool_id)` | the full request or a place in line, served head first | `FIFO` | yes |
| `HardCount(slots)` | a fixed number of indivisible slots; over the count is refused at once | `NONE` | never |
| `EvenShare(participants)` | a divisible pool split evenly at launch, given back on settle or release | `RACE` | yes |

`FifoQueue` is the behaviour this board always had, named for what it already
was. `host` and `docker` share one instance, so there is still exactly one line
and exactly the position numbers it produced before the seam existed.

`EvenShare` divides at launch rather than first-come: `share = min(requested,
floor_to_resolution(cap / participants))`, granted when the share clears
`max(minimum, resolution)` and refused with its books otherwise. There is no
`max(minimum, …)` term inside the share — with one, eight claimants whose floor
is 2.0 are each admitted at 2.0 against a ceiling of 8.0, and admission falls
back to arrival order. Without it the shares of `participants` claimants can
never sum above the cap. A claimant wanting less than its share leaves the
remainder unused; reclaiming that is progressive filling, which this policy
deliberately does not attempt.

A position is reported only where the order is real. `Reservation.order` carries
the domain's guarantee and `position` is non-zero only under `FIFO`; under
`RACE` and `NONE` it is zero and `order_reason` says why. That is a fact about
the domain rather than about the outcome — a *granted* reservation from a `RACE`
domain reports zero too, because the number would be a place in a line that
decides nothing. The stored `LeaseRecord.position` is untouched: it still backs
the FIFO line.

One claim may not straddle two policies. An even-share pool and a FIFO pool in
one atomic booking have no single admission answer, and the store seam's
one-guarded-statement-per-pool rule gives no way to unwind half of it, so it
raises `MixedPolicyClaim`. Compared by value, not by class: two cohorts of
different sizes divide the same claim two different ways.

### A wait carries an argument, not a forecast

A queued claim used to come back with a polling hint and a `None` estimate,
neither of which is a claim that progress is possible. A board with four cpus of
measured external load and **no leases at all** would hand back `QUEUED
position=1` — a wait nothing could ever end.

So before any `QUEUED` answer is returned the board builds a `WaitWarrant`: a
non-empty set of leases, every one of them occupying at that moment, whose
release would let the claim through. A waiting lease holds no capacity, so it
can never appear in one; measured external load can never appear in one either,
because no lease holds it and no release frees it. With no warrant the claim is
resolved **now** — granted if it fits, refused with its books if it does not.
`drain()` re-validates the head's warrant and resolves a head whose warrant has
died, rather than letting it block the line; that re-validation has to live
there and not only on the reserve path, because on a quiet machine nothing new
arrives to notice.

It is a snapshot, not a lock. The warrant argues that progress is possible; it
does not reserve the leases it names, and it is re-derived on every pass. And it
is not backfill: a head holding a **live** warrant still blocks, which is the
feature this package deliberately does not have.

### One call also answers "when will I go"

`status()` carries the queue view beside the records: `BoardStatus.queues`, one
`QueueStatus` per **counter pool** that has somebody waiting. Not per pool — a
claim naming `host` and `docker` takes one place from one counter, and two
domains may share a counter or keep their own. Grouping has to happen before
ranking, because `store.take_position` is per counter: two counters contribute
two independent monotonic sequences, and sorting every waiting record into one
tuple weaves two lines together.

Every number is a count, never a pre-divided one. `PoolStatus.slots_in_use`
sits beside `ceiling_leases` as two integers and `QueueStatus.depth` is a
third, because a consumer handed `0.5` cannot recover "two of four", cannot
render either number, and cannot tell a half-full board of four from a
half-full board of forty. `slots_in_use` is summed over the lease records
rather than read off the cached `held_count`: a cache that has leaked must not
be what a caller is told is in use.

`QueuePlace.place` is a **1-based rank within its own queue**, not the stored
`LeaseRecord.position`, which comes off a counter that never resets — a line of
three can be stored at 5, 7 and 9 and still read as 1, 2 and 3. A place is
stable across repeated reads because `status()` writes nothing at all; a
derivation reaching for `take_position` to learn where a line starts would move
the counter on every poll.

Two estimates, named apart, both a `WaitEstimate`: `QueueStatus.clear` (the
whole line has drained) and `QueuePlace.wait` (this claim starts). They are
related by a checkable identity rather than a comment — **the line clears when
its last waiter starts** — so `clear.seconds` is the maximum of the per-claim
waits and `clear.basis` the weakest among them. `BoardStatus.clear` is the
latest of the lines, never the nearest: a board reporting the nearest tells a
caller the machine is free while one of its lines is still being served.

The projection walks the line the way `drain()` does rather than dividing
`depth × mean_hold / slots`, because a charge carries cpus *and* memory *and* a
slot — so three small releases can unblock a small waiter while never
unblocking a large one. A holder with no prediction makes every waiter behind
it unknown rather than being skipped, and a line holding one member it cannot
predict reports no clear time at all: the maximum over the numbers that happen
to be there is the moment its *second to last* member starts.

### A number says what it is worth

`WaitEstimate` is `seconds: float | None` beside `basis: WaitBasis`, and the
basis is the point. A forecast from measured holds and an upper bound read off
a TTL are different claims; an absence for want of history is not an idle line.

| `WaitBasis` | `seconds` | Means |
|---|---|---|
| `OBSERVED_LEASE_DURATIONS` | a number | every holder in the chain was predicted from clean-release history |
| `TTL_BOUND` | a number | at least one holder had no history and was predicted from `expires_at` — a bound, not a forecast |
| `NO_HISTORY` | `None` | no history and no TTL to bound with |
| `EMPTY_LINE` | `0.0` | nothing is waiting, so no history is needed to answer |
| `RACE_ORDER` | `None` | the counter's policy does not promise `FIFO`; there is no line to walk |

Absent is `None` and is never spelled `0.0`: zero is reserved to the empty
line, so a caller polling an unpredictable board is not told its turn has come.
`TTL_BOUND` degrades **stickily** — one TTL-predicted holder anywhere in a
chain makes the whole chain a bound, because reporting it
`OBSERVED_LEASE_DURATIONS` would present a ceiling as a forecast.

Only clean releases feed the history: `end_reason` in `{RELEASED,
RUN_COMPLETED}`. `TTL_EXPIRED` and `ABANDONED` record the moment a reaper
*noticed*, and `PID_GONE` and `FORCE_RELEASED` are a third party noticing by
the same argument; folded in they teach the estimator that every claim lasts
exactly one TTL — a bias measured in production in the source project, and one
the no-history case still passes over. The history is keyed by footprint, takes
the mean rather than the median (a wait is a sum of holds, and medians summed
down a line of eight fall short eight times), and is read off the single lease
scan `status()` already takes, so the whole queue view costs no extra store
call.

An unreachable board reports `queues == ()` with `clear.seconds is None`. An
idle board reports `queues == ()` with `0.0` and `EMPTY_LINE`. Both are empty;
only one of them is a fact about the machine.

### The ceiling says per dimension where its number came from

`Ceiling.source` is one field describing three numbers with two provenances:
`derived_ceiling` reads `cpus` and `memory_mb` off the probe while `leases`
always comes from `CapacitySettings.max_leases`. So a probed one-cpu machine
and a board capped at one slot by configuration were indistinguishable.
`Ceiling.origin_of(resource)` and `PoolStatus.origin_of(resource)` answer per
dimension, and `CeilingOrigin` carries the dichotomy as a **pair** —
`discovered` for `PROBE`/`STALE_PROBE`, `operator_set` for `CONFIG_OVERRIDE`,
and both `False` on `UNKNOWN`, which one boolean cannot express.

| Rung | `CPUS` | `MEMORY_MB` | `SLOTS` |
|---|---|---|---|
| `CONFIG_OVERRIDE` | `CONFIG_OVERRIDE` | `CONFIG_OVERRIDE` | `CONFIG_OVERRIDE` |
| `PROBE` | `PROBE` | `PROBE` | **`CONFIG_OVERRIDE`** |
| `STALE_PROBE` | `STALE_PROBE` | `STALE_PROBE` | `STALE_PROBE` |
| `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` |

On `STALE_PROBE` the slot count stays `STALE_PROBE`: every number there is read
back from `previous`, so claiming `CONFIG_OVERRIDE` would assert the *current*
settings where the figure is an earlier settings read. On `UNKNOWN` everything
stays `UNKNOWN`, because `leases=0` there is a fail-closed sentinel and saying
an operator chose zero slots would be a lie — and would contradict
`Ceiling.known`, already `False`. No fourth `CeilingOrigin` member, so no
store-format change across the three stores.

### A refusal balances against the books

Every refusal for want of room carries a `CapacityAudit`: the cap, and one
`HolderShare` per lease charging that pool, one for the measured external load,
and exactly one for the refused claim's own ask. The shares sum to the stated
total, which exceeds the cap — so the reader can check the arithmetic rather
than take the refusal's word for it. `Settlement` tells the four kinds of share
apart: `REQUESTED`, `RESERVED` (booked, not yet settled), `SETTLED` (a reported
figure, `0.0` included) and `EXTERNAL` (load no lease accounts for, without
which the sum cannot close on the board with no holders).

The audit is a value **re-derived from the records**, with a `render()` that
formats it. A frozen message cannot report a holder's settled figure once it
becomes known, and that is the whole reason settling exists: `board.settle(lease,
cpus=…, memory_mb=…)` records what a holder actually spent and hands the unspent
difference back while the lease stays held. `0.0` is a legitimate figure — the
holder cut before it spent anything — and is stored as `0.0` rather than left as
"not settled", which is a different fact about the machine. That is why
`settled_*` and `granted_*` are nullable, and why settling is written through
`put_lease` rather than a `StatusChange`, whose `None`-means-leave-alone filter
can never write a NULL.

### Every threshold says where its number came from

Each numeric field of `CapacitySettings`, each knob on a grant policy, and each
module-level constant in the package carries a `Calibration` at its declaration:
a `LimitKind` (is this a RAM guard or a vendor cap?), how the number was arrived
at, what was sampled, and what goes wrong without it.
`test_capacity_calibration.py` derives that rule over the package rather than
listing the thresholds, so one added later fails until somebody explains it.

Most of these numbers were ported from loregarden and never measured, and the
calibrations say exactly that. An invented figure would be worse than an
admitted absence — the next reader would tune against it.

### The seam is the hard part, not the arithmetic

Correctness here does not come from the logic; it comes from one statement. No
SQLite statement both sums a ledger and inserts conditionally on that sum, so
`SELECT SUM` then `INSERT` double-books with two processes on one file —
measured in this repository at **70 of 80** increments lost, with no exception
and no retry, while the same work as a single guarded `UPDATE` got 80 of 80.

So the protocol publishes the conditional update itself. There is no
`load_pool`/`save_pool` pair and no `atomic()`: **no store method returns a
value the caller writes back.** `claim_capacity` books every pool of a claim or
none of them in one statement, and its `False` means either "lost the race" or
"does not fit" — the board tells those apart by re-reading the numbers, never by
inspecting the revision counter, which moves for reasons that have nothing to do
with this claim.

### Pool totals are a cache; the lease records are the truth

Which is what makes a crash inside a multi-pool claim survivable. It can leave
the totals over-counting — capacity leaked, conservative — and never
under-counting, and `recompute_pool_totals` repairs them from the sum over the
records. `status()` reports the discrepancy, so a leak is visible rather than
mysterious.

### Three outcomes, not two

A board that cannot be read is neither a grant nor a denial, and the caller's
response to it is a property of the claim rather than a default:
`on_unusable_ledger` has no default, so a `Claim` that does not say raises.
`PROCEED_UNMETERED` gets `UNMETERED` — may start, and told it is not metered —
and `REFUSE` gets `LEDGER_UNREACHABLE`, whose message names the ledger and never
the machine's size. "The board is down" reported as "the machine is full" sends
the reader to buy hardware for a missing mount.

The same rule holds when nobody asked for capacity at all. `status()` does not
raise — an operator wants an answer, not a traceback — so instead it labels the
one it gives: `unusable`, `ledger_name` and `ledger_error`, matching the release,
renew and reclaim results. Without that, a board that could not be read returns
the four empty collections a healthy idle machine returns, and "I could not
look" is indistinguishable from "nothing is running". The flag is derived per
call rather than latched, so a volume that comes back reads healthy again at
once.

A bad record and a board that is gone stay different answers. A record that will
not parse, or that cannot be read, comes back in `unreadable` with `unusable`
False: the directory was listed, so it is a repairable fact about a board that
answered. A directory that cannot be *listed* is the board being gone, and the
store raises rather than reporting an empty scan — which is why `file_store`
lists through `os.scandir` and not `Path.glob`, since pathlib catches
`PermissionError` inside its own walk and yields nothing.

### What a SQLite host owes it, and what it does not

`configure_sqlite_for_capacity(engine)` is **liveness, not correctness**. The
ledger is correct without it, which is why the conformance suite runs its
contention cases against a bare `create_engine(url)`. What it buys is that
pysqlite's deferred transaction stops surfacing as `database is locked` under
contention — and what it costs is transaction control for every connection that
engine makes, the ledger's and the host's alike.

## A worked example

[`examples/draft_and_critique.py`](examples/draft_and_critique.py) is a complete
host in one file. Two agents take turns on a text file: one drafts, one
critiques, and the critic can send it back.

```bash
python examples/draft_and_critique.py
```

```
draft:pass
critique:reject
draft:pass
critique:pass
denied 4 tool call(s); 4 run(s) recorded
```

It exercises an MCP server the agents call back into, a workflow template with a
reject edge and a terminal stage, a prompt builder per stage, a permission policy
that denies one tool and allows the rest, a shell gate, and persistence.

It runs a **fake** agent — CI has no authenticated `claude`, and an example that
cannot run rots into a lie within two refactors. The real invocation is at the
bottom of the file, commented, with the three things about it that are documented
nowhere else.

**It is deliberately not software work.** No tickets, no reviews, no acceptance
criteria — because a harness for "interacting with agents" that can only express
its own authors' job is not general, and the fastest way to find out is to make it
do something else. A test asserts the example's code and the prompts reaching the
agent contain none of that vocabulary.

### What writing it found

The point of building a host was to find the gaps, and it found two:

- **Nothing converted a stored cursor to a workflow one.** `CursorRecord` holds
  strings; `WorkflowCursor` holds `StageStatus` members. Every host using both
  packages would have written that conversion. It is `to_workflow_cursor` /
  `to_cursor_record` now.
- **`ToolRegistry` could not list its tool names.** `definitions()` returns wire
  payloads, so a host asking "what do I offer?" either dug through those or
  reached for a private attribute. Added `names()`, `__contains__` and `__len__`.

A test asserts the example imports only public names, and that each one appears in
its package's `__all__` — a name importable but undiscoverable is the same gap in a
quieter form.

### Resuming in a new process

[`examples/resumable_host.py`](examples/resumable_host.py) runs **one stage per
invocation** and exits — the shape a cron job, a queue worker or a CI step
actually has. Nothing stays in memory between stages, so everything the next
invocation needs has to be in the database.

```bash
while python examples/resumable_host.py --db run.db --workspace ./work; do :; done
```

```
draft:pass -> critique
critique:reject -> draft
draft:pass -> critique
critique:pass -> done
```

Each of those lines is a separate interpreter. The tests drive it as subprocesses
for that reason: a mistake that only bites across a real process boundary — a
datetime that does not survive SQLite, a pin consumed in memory but not on disk —
would not show in an in-process loop.

It also demonstrates the sweep: a run row left saying `running` by a process that
never came back is found by `stale_runs` and closed out by the next invocation,
with a reason saying what happened.

**Running a finished item again is a no-op**, not a crash. A terminal stage names
no agent, so the runner used to raise `UnknownAgentError` — reachable whenever a
caller reads the cursor fresh rather than remembering it finished, which is a cron
firing once more, a duplicate queue message, or an operator re-running a command.
The in-process example never hit it because its loop broke on `finished` first.

## Service scaffolding

`corpocoin` and `bridgepath` each grew the same layer around FastAPI. Where the
two disagreed, the module that owns each piece records which won and why — the
losing version is still running in one of them, and a note in a commit message
would not reach whoever reads the code.

```python
from lore_eden.service import (
    DomainError, NotFoundError, install_domain_error_handlers,
    RequestIDMiddleware, SecurityHeadersMiddleware, PaginationParams,
)

app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware, is_production=True)
install_domain_error_handlers(app)
```

### Domain errors carry no HTTP status

```python
raise NotFoundError("No deal with that id")   # in a service, importing no web framework
```

The other live design had the exception carry its own `status_code`. An
exception that knows an HTTP status has an opinion about a transport it should
not know exists, which is what stops it being raised from a worker, a CLI or a
test. A subprocess test asserts raising one pulls in neither FastAPI nor
Starlette.

`status_for` walks the MRO, so a host's own `DealNotFound(NotFoundError)` maps
to 404 without registering anything. A flat dict of exact types would send it to
500 — a hierarchy silently failing to be one.

### A stale justification, kept as a measurement

`corpocoin`'s request-id middleware is pure ASGI, and its docstring says why:
`BaseHTTPMiddleware` runs the response body in a new task, losing contextvars
bound before it.

**That was true and is no longer.** A test builds the `BaseHTTPMiddleware`
version and asserts the contextvar *survives* — on Starlette 1.6 it does. Both
backends floor at `fastapi>=0.111.0`, well past the fix. Pure ASGI is still what
we ship, on weaker honest merits: one less task hop, no dependency on
`BaseHTTPMiddleware` streaming semantics. Had the extraction not tested the
claim, this library would be repeating a retired bug report as a current reason.

### The rate limiter logs when it stops limiting

`fail_open` keeps the source's availability choice — a limiter that cannot reach
its counter lets traffic through rather than refusing everyone — but it now logs
at error level when it does. The silent version is a control an attacker
disables by taking out one dependency.

The counter is injected, so a host with Redis passes one backed by it and a test
passes a dict. This package gains no Redis dependency for a feature not every
consumer wants.

## Security

`pip install "lore-eden[security]"`. Nothing in the harness, runner, workflow
engine or store imports it.

### A timing defence that spends real time

`bridgepath` guards its login against account enumeration by verifying a dummy
hash when no user matches, so the absent-user path costs what the present-user
path costs. The idea is right. The implementation did no work:

```python
try:
    _verify_password_hash("dummy", "$2b$12$0000…")   # 63 chars; bcrypt's are 60
except Exception:
    pass
```

Malformed, so `checkpw` raises immediately — **measured at 0.0 ms against
356 ms** for a real verify, about 22,000×. The bare `except` hides the raise, so
the code reads as defended while the signal it removes is intact.

`spend_verification_time()` hashes against a dummy generated **at import**, so
it cannot be a malformed literal nobody eyeballs, and nothing here swallows an
exception. A test asserts the two paths stay within 3× of each other.

### The token checks nobody remembers

- **No default signing secret.** A library shipping one ships a forgery kit.
- **A short HMAC secret is refused, not warned about.** PyJWT warns below
  32 bytes and signs anyway; a warning in a log nobody greps is how a
  12-character secret reaches production.
- **`decode_token` takes the expected token *kind*.** A valid signature says a
  token came from you, not that it is the token this endpoint wanted. Without
  that check a long-lived refresh token works as an access token everywhere.
- **Extra claims merge *under* the registered ones**, so a caller passing `exp`
  cannot silently extend a lifetime.

`TokenKind` is an enum rather than two string constants, because `kind` and
`expect` are the parameters that decide whether a refresh token may act as an
access token, and a typo there is a hole a type checker would have caught.

### Authority-classified capability scope

A capability token's scope is a flat set of action names, and membership answers
*may this holder do the thing called X*. It cannot answer *who is allowed to be
the one writing X, and in which direction* — so that lives in a layer beside the
token rather than inside it:

```python
from lore_eden.security.authority import (
    Authority, AuthorityPolicy, CapabilityRule, Restriction, Surface,
)
from lore_eden.security.guarded_settings import GuardedSettings

policy = AuthorityPolicy((
    CapabilityRule("allow_private", authority=Authority.ENVIRONMENT_ONLY,
                   env_var="MYAPP_ALLOW_PRIVATE"),
    CapabilityRule("telemetry_level", authority=Authority.OPERATOR_ONLY),
    CapabilityRule("request_timeout_s", authority=Authority.PARAMETER,
                   restriction=Restriction.LOWER_IS_TIGHTER),
    CapabilityRule("plain_host_pace_ms", authority=Authority.PARAMETER,
                   restriction=Restriction.HIGHER_IS_TIGHTER),
))
settings = GuardedSettings(Path("settings.json"), policy, os.environ)
```

**These names are imported from their own modules, not from the
`lore_eden.security` barrel.** The barrel is four lines under its gate cap and a
test pins its contents, so nothing new is re-exported there.

The classification is the host's, not this library's. lore-eden ships no
catalogue of its own settings: deciding that your concurrency cap is
operator-only is a security policy, and a library that shipped one would be
making it for you. A host that declares nothing has classified nothing, so every
name is unclassified and every write is refused — an empty policy permits no
writes rather than all of them.

Three things it buys that a scope check cannot:

- **Direction is declared, never read from a name.** A timeout tightens
  downward; a rate brake tightens *upward*. A build that hard-codes
  `proposed < current` as tightening is right for the first and lets a token
  release the second, which is the same word "limit" going two ways.
- **A refusal leaves nothing behind.** `apply` decides every change before it
  writes anything, so a refused call with one permitted change in it writes
  none of them, and a refused first write leaves no file at all. The bytes are
  `json.dumps(..., sort_keys=True, indent=2, ensure_ascii=False)`, so two runs
  of the same write are byte-identical.
- **A value under a withdrawn classification is neither honoured nor dropped.**
  `settings.report(via=...)` prints one line per ignored value with the exact
  `python -m lore_eden.security --store <store path> config unset <name>` that
  clears it — the global `--store` ahead of the `config` group, because that is
  the only ordering argparse accepts and so the only form that runs when an
  operator pastes the line. A grant withdrawn from inside a *signed* token's
  scope carries no command at all: no `config unset` reaches one, so its line
  says the token must be re-minted without the action. Every permitted `set`
  carries those lines too — on the CLI's stderr, and inside the MCP result's
  content. Removal itself stays permitted from every surface, because it only
  narrows authority.

`register_guarded_settings_tools(registry, settings=settings)` mounts the same
policy as four MCP tools, where a refusal raises and reaches the client as
`isError: true` — MCP's channel for a tool execution error, inside a JSON-RPC
success. `python -m lore_eden.security --store <store path> config report` is
the operator's side of it. Both render refusals through one function,
`render_refusal`, so the two
surfaces cannot drift.

The CLI needs the `[security]` extras to start, for a reason unrelated to what
it does: importing anything under `lore_eden.security` pulls `bcrypt`, `jwt` and
`cryptography` through the package's `__init__`. `from
lore_eden.security.capabilities import ...` has cost the same since it landed.

### A secret escrow beside the capability token

A capability token says *what may be done*. Some work also needs a secret the
executor must **use** and the agent must never **read** — a registry password, a
deploy key. Scoping the token cannot help: the secret is not the token. So there
are two channels, and they never meet in one object.

```python
from lore_eden.security.escrow import (
    EscrowPolicy, InMemoryEscrowStore, deposit_secret, redeem_secret, sweep_escrow,
)

escrow = EscrowPolicy(store=InMemoryEscrowStore(), keyring=keyring, audit_sink=sink)

# The control plane, which holds the broad secret.
receipt = deposit_secret(secret=registry_password, work_unit="b-91",
                         issuer=issuer, required_action="registry:push", policy=escrow)

# The executor, which holds the capability and the receipt's deposit_id.
verified = verify_capability(token, expect_work_unit="b-91",
                             expect_scope="registry:push", expect_issuer=issuer, policy=policy)
redemption = redeem_secret(verified, receipt.deposit_id, policy=escrow)
password = redemption.secret.reveal()
```

The receipt carries a deposit id, the binding, the expiry and a byte length —
never the value. The secret exists in exactly one object, a `HeldSecret`, whose
`repr` and `str` redact and which refuses to be pickled or deep-copied;
`.reveal()` is the one way out, named so `grep -rn "\.reveal()"` enumerates every
use.

- **`rotate_work_unit` drops every deposit for the work unit.** A deposit is
  keyed on the same `(issuer, work_unit, epoch)` triple the signing key is
  derived from, so bulk revocation of deposits comes for free, with no second
  redeem key to compare in constant time and get wrong.
- **Exactly once is the `EscrowStore` contract's property.** `take` is handed a
  `decide` callback and evaluates it inside one exclusive hold — read, decide,
  delete, return — so a refusal cannot consume somebody else's deposit and a
  second redemption is a not-found. A store whose `take` is not atomic breaks
  that in a way this library cannot see, which `ESCROW_NON_SCOPE` says in
  writing.
- **Three causes, one answer.** Never-existed, already-redeemed and expired all
  return `NOT_FOUND` with nothing to tell them apart; the cause goes to the
  host's audit sink, which the host has and the holder does not.
- **Nothing owns a clock.** `now` is a defaulted keyword parameter on every
  entry point, and expiry acts by `sweep_escrow` plus the two paths that touch a
  record — no timer, no alarm, no background thread.

**These names are imported from their own module, not from the
`lore_eden.security` barrel.** The barrel is four lines under its gate cap and a
test pins its contents, so nothing new is re-exported there.

## Shelling out to git

`py_git_subprocess_check` refuses a bare `subprocess.run(["git", ...])` and
tells the repo to route it through "the helper we already have". **lore-eden
shipped that gate and no helper**, so the rule was inert in every adopting repo
— including this one — until each wrote its own wrapper.

```python
from lore_eden.git import run_git, run_gh, scrubbed_env

run_git(["log", "--oneline", "-1"], cwd=repo)
```

`GIT_DIR` **overrides `cwd`**, so `git -C /some/workspace status` run from
inside a hook silently operates on the repo the hook fired for. Not
hypothetical: loregarden's pre-push suite hit it — throwaway repos in `tmp_path`
inherited a worktree's `GIT_DIR` and died on `git add .` with exit 128, an error
naming neither the variable nor the repository it had been redirected to.

`GIT_CONFIG_COUNT` and its numbered pairs are scrubbed for a subtler reason: one
pair setting `core.attributesFile` can mark sources `-diff`, which empties a
diff while `--name-only` still lists the file. A scrubbed child cannot be handed
a config that makes its own output lie.

**The parameters are named, not a `**kwargs` passthrough.** The source passed
one and it reads as a harmless thin wrapper — but a bag documents nothing, hides
a typo'd keyword as silence, and would let a caller pass its own `env=` straight
through, defeating the entire purpose. A test asserts an unexpected keyword
raises.

The gate's var list is duplicated here, because the gates are stdlib-only and
installed by filesystem path while this package is installed by pip — neither
can import the other. A test asserts the two lists agree, so the duplication is
guarded rather than merely regretted.

## Paths and migrations

`lore_eden.paths` normalizes a path a person typed. The failure it prevents is
that each of these produces a *plausible* path rather than an error — the
process opens something, just not what the operator named:

```python
from lore_eden.paths import expand_path, resolve_sqlite_path

expand_path(r"~/Library/Mobile\ Documents")   # the backslash a terminal adds
expand_path("data/app.db", repo_root=root)     # relative to the repo, not the cwd
resolve_sqlite_path("sqlite:///data/app.db", root)
```

Empty input raises rather than resolving to the working directory, which is what
`Path("")` means; a non-SQLite URL raises rather than being guessed at. The
iCloud and Obsidian detection that sits beside these in loregarden stayed there
— it is a host's feature, tied to one OS and one app.

`lore_eden.store.migration_utils` backs the doctrine `migrations.py` already
states: every migration guards its own changes, so it needs to ask about the
schema.

```python
from lore_eden.store.migration_utils import add_columns_if_missing, relax_not_null

def _0004_runs_carry_a_label(session):
    add_columns_if_missing(session, "lore_eden_runs",
                           {"label": "ALTER TABLE lore_eden_runs ADD COLUMN label TEXT"})
```

`relax_not_null` is the one worth knowing about: SQLite has no `ALTER COLUMN`,
so dropping a constraint means rebuilding the table. The replacement schema is
read back from `PRAGMA` rather than restated, so the rebuild stays correct
whatever earlier migrations added — a hand-written `CREATE TABLE` silently drops
what it was not updated to know about. Indexes and outgoing foreign keys are
replayed, since a dropped table takes both.

It needs foreign-key enforcement off, and `run_migrations` now provides that.
Note the shape of the bug it fixes: `migrations.py` **documented** that
guarantee before anything implemented it, and `PRAGMA foreign_keys` is silently
ignored inside a transaction — so a guard that does nothing is indistinguishable
from one that works. The tests assert the pragma's value and that a bad
reference is still rejected afterwards, never that the statement was issued.


## Timestamps

`lore_eden.timestamps` owns one clock and one conversion:

```python
from lore_eden.timestamps import as_utc, iso_utc, utcnow

record.started_at = utcnow()            # aware, and the same clock the store uses
iso_utc(row.started_at)                 # '2026-08-08T14:19:57.465660+00:00'
```

The reason this is a module rather than two inline calls: a plain `DateTime`
column on SQLite drops the zone on write and returns a **naive** value on read,
so `row.started_at.isoformat()` emits no offset — and ECMAScript parses an
offset-less date-time as *local* time. A UI then shows a UTC instant as the
viewer's wall clock, wrong by their whole UTC offset, on every timestamp, with
nothing visibly broken.

`as_utc` tags a naive value as the UTC it already is rather than shifting it,
which is correct only where every write went through `utcnow()`. A store that
writes local time needs its own conversion, not this one.

`utcnow()` is also the replacement for `datetime.utcnow()`, which returns a
naive value and is deprecated from 3.12 — the two read alike and differ in
exactly the way this module exists to prevent.


## Log lines a person can read

A streaming harness emits a lot of one-line labels, and written as f-strings
they drift: a separator left stranded next to an absent segment, a `None`
rendered as the four characters `None`, a different separator in the next
module. `lore_eden.dot_line` composes them instead.

```python
from lore_eden.dot_line import Dot, SYS, TOOL, kv_space, shell

str(Dot("session init") / model)        # 'session init · haiku'
str(Dot("session init") / None)         # 'session init'   — no trailing separator
SYS / "codex thread" / thread_id        # LogLine('SYS', 'codex thread · abc123')
TOOL / shell(command) / kv_space(exit_=0, ms=812)
```

An empty or `None` segment contributes nothing, which is what makes
`Dot(label) / optional_detail` safe to write unconditionally — no branch at the
call site, and no way to leave a dangling `·`. `0` and `False` are kept, because
`retries=0` is a fact worth printing.

`Tag` binds a channel and yields a `LogLine` that keeps accepting `/`. The
shipped channels are `SYS` (harness narration), `OUT` (agent stdout),
`TOOL`/`CMD`, `RUN`, and `OK`/`FAIL`/`ERR`; `Tag("AUDIT")` makes another. A
`LogLine` iterates and compares equal to a `(tag, text)` tuple, so a formatter
that already speaks in tuples takes one unchanged:

```python
tag, text = SYS / "turn started" / model
assert (SYS / "ready") == ("SYS", "ready")
```

Two helpers exist because their absence reads as a bug rather than as no data:
`kv("tokens", None)` gives `tokens=—`, not `tokens=`, and `shell(None)` gives
`$ command`, not a bare `$`. `OUT.maybe(raw)` returns `None` for blank output
instead of emitting an empty line — agent stdout arrives as a lone newline often
enough to matter.

A host's own label type can compose on equal terms by implementing
`display_parts()`, the `DisplaySegments` protocol:

```python
class TicketLabel:
    def display_parts(self) -> tuple[str, ...]:
        return (f"#{self.ticket_id}", self.title)

str(Dot("stage") / label)   # 'stage · #546 · extract the harness'
```

That protocol is also why this is not an internal type switch: a closed
`isinstance` check on `Dot`/`LogLine` could not have let a foreign type join.

### Turning the gate's mid-dot rule on

The `py-organization` gate flags a function that hand-rolls three or more
`f"… · …"` labels, and it stays **off until a repo names its helper** — a gate
cannot invent a module the reader does not have. Point it at this one in
`.lore-eden-gates.json`:

```json
{ "mid_dot_helper": "lore_eden.dot_line.Dot / mid_dot" }
```

This repo sets exactly that, so the rule now applies to `lore_eden` itself.

## Confidence from graded outcomes

`lore_eden.confidence` folds graded outcomes into a Beta posterior. The host
decides how much of each outcome is success and how much failure; this module
does the arithmetic, and does it so that any ordering of the same evidence
scores identically (`math.fsum`, not a running `+=`), the lower bound narrows
as evidence accumulates, and a fresh failure outweighs an old success.

```python
from lore_eden.confidence import Evidence, score

posterior = score([Evidence(1.0, 0.0, when) for when in passes], as_of=now)
posterior.mean, posterior.lower_bound, posterior.trusted()
```

## Row history

`lore_eden.store.row_history.RowHistory` keeps the version of a SQLite row that
an upsert is about to replace, inside the caller's transaction: nothing for a
create or an unchanged write, NULL (never `''`) for attribution nobody gave,
and the newest `keep` versions per key with numbering that continues past the
prune.

## Near-duplicates and trends

`lore_eden.similarity.near_duplicate_pairs` proposes merge candidates from
caller-supplied term sets: deterministic, capped, and never pairing two items
the caller knows disagree. `lore_eden.trend.compare` sets one reading of
"a rise is bad" metrics against the previous one, ignores wobble below a
threshold, and names a single metric to watch.
