# lore-eden

Shared libraries for building on agents.

Three packages that do not depend on each other, so take the one you need:

- **[`python/`](python/)** — a harness for driving agent workflows. Mount an MCP
  server on FastAPI, run a stage machine over your own work items, supervise CLI
  agents, and gate their tool calls behind approvals.
- **[`ts/`](ts/)** — a React UI kit. Design tokens with dark/light theming,
  responsive breakpoints, a named-region window layout, a pane/canvas system, and
  chat.
- **[`gates/`](gates/)** — CI gates that grade a repository whose layout they
  detect rather than assume, from lefthook hooks or from a build step.

Agent work here means any agent work. Nothing in the harness knows what a ticket
or a pull request is; that is the host's vocabulary, supplied through interfaces.

## The harness

An MCP server is a tool registry plus a router:

```python
from fastapi import FastAPI
from lore_eden.mcp import McpServer, ServerInfo, ToolRegistry, make_mcp_router

registry = ToolRegistry()

@registry.tool("summarize", "Summarize a document")
async def summarize(document_id: str) -> dict:
    return {"summary": ...}

app = FastAPI()
app.include_router(
    make_mcp_router(McpServer(ServerInfo("my-host", "1.0"), registry)),
    prefix="/mcp",
)
```

Registering a name twice raises `DuplicateToolError` rather than replacing the
first — a silent overwrite is a tool that stops being callable while everything
still looks wired up.

On Django, the same server mounts as a view:

```python
from django.urls import path
from lore_eden.mcp import make_mcp_django_view

urlpatterns = [
    path("mcp", make_mcp_django_view(McpServer(ServerInfo("my-host", "1.0"), registry))),
]
```

Both transports are driven by one conformance suite, so they answer alike. The
protocol handler itself imports neither web framework — `lore_eden.mcp` defers
each transport's import to first use — so a Django host installs
`lore-eden[django]` and never pulls FastAPI into a request path.

An append-only ledger holds whatever a host records, and replays it through a
reducer the host supplies:

```python
from lore_eden.ledger import EntityType, EventType, Ledger
from lore_eden.store import InMemoryLedgerStore

ledger = Ledger(InMemoryLedgerStore())
ledger.append(
    event_type=EventType("recorded"),
    entity_id="cl-1",
    entity_type=EntityType("cost_line"),
    payload={"amount_cents": 1250},
)

total = ledger.replay(
    "cl-1", EntityType("cost_line"),
    lambda state, event: state + event.payload["amount_cents"], 0,
    cache_as="total",
)
```

There is no update and no delete on the store protocol — the surface *is* the
immutability guarantee — and each event's checksum chains to its predecessor's,
so an edited payload is detectable even if its own checksum is recomputed.
`verify_chain` says where the chain broke.

Derived reads are cached through `lore_eden.cache`, where a value cannot be
stored without declaring what it derives from. Writes invalidate by tag, so a
write path never has to know which cached reads exist.

A workflow is stages, transitions, and the shell commands that gate them:

```python
from lore_eden.workflow import GatesConfig, WorkflowCursor, advance, run_gates, start

moved = start(WorkflowCursor(item_id="doc-42"), stages)

gate = run_gates(GatesConfig(enabled=True, commands=["pytest"]),
                 repo_root=repo, context={"stage": moved.cursor.stage_key})

result = advance(moved.cursor, stages, transitions,
                 outcome="pass" if gate.ok else "reject")
```

Stages route on the *outcome*, not on a step counter, so a failing gate sends
work backwards without the caller sequencing it. `WorkflowCursor` is frozen and
every move returns a new one — the host holds the record a UI renders from, and
mutating it underneath means a screen that disagrees with what was stored.

A gate that ran and passed is distinguishable from one that never ran:
`GateRunResult` carries an explicit `outcome` alongside `ok`, because collapsing
"passed" and "skipped" into one indistinguishable success is a bug that has
shipped before.

Approvals are a separate concern — `GateService` parks a work item on a decision
a human or another system has to make, and resumes it when the answer arrives.

`lore_eden.runner` joins the two halves: resolve which agent runs a stage, build
its prompt, run it through the bridge, judge the result, gate it, advance.

```python
execution = StageRunner(registry=registry, stages=stages, ...).run_stage(cursor)
```

**Exit 0 is not a pass.** A CLI agent exiting 0 means the process ended, not that
the work was done — an agent that misread the task or ran out of context exits 0
after saying so politely. The default reader requires the agent to report a
verdict, and rejects anything it cannot read one from.

`lore_eden.agents` drives a CLI agent and answers what it asks for:
`PermissionBridge` turns the agent's tool-permission prompts into decisions a
host can approve, deny, or defer. **Where** the turn runs is
`lore_eden.execution`'s business — `TurnSupervisor` enforces an idle timeout
distinctly from a hard one (a silent agent and a slow agent are different
problems) over an execution backend, which may be a child process on this
machine or a container somewhere else.

## Local instances

`lore_eden.instances` runs a project's servers and dev clients on free ports and
lets anything on the machine find them. A UI-only change runs a *branch client*
against the shared *main* server; a server change runs a *branch server* on a
port of its own, with a client pointed at it.

```python
from lore_eden.instances import (
    CommandTemplate, FileInstanceRegistry, InstanceKind, InstanceManager,
    TemplateCatalog, TemplateParam, make_instances_router, register_self,
)

templates = TemplateCatalog()
templates.register(CommandTemplate(
    project="shop", name="api", kind=InstanceKind.SERVER,
    command=["uvicorn", "shop.main:app", "--port", "{port}"],
    cwd="{param:checkout}/server",
    params=[TemplateParam(key="checkout", label="Checkout", required=True)],
))
manager = InstanceManager(FileInstanceRegistry(), templates)
app.include_router(make_instances_router(lambda: manager), prefix="/api/instances")

# At startup, so tools can find the main server:
handle = register_self(FileInstanceRegistry(), project="shop", name="main",
                       kind=InstanceKind.SERVER, host="127.0.0.1", port=8000)
```

**Launching takes a template name, never a command.** The endpoint runs
processes, so the host decides in code what can run. A template with setup to
do — snapshotting a database, say — implements `InstanceTemplate` instead of
using `CommandTemplate`.

The registry is one JSON file per instance under `~/.lore-eden/instances`
(`$LORE_EDEN_INSTANCES_DIR` overrides it), so finding a server needs no control
plane to be running:

```bash
python -m lore_eden.instances --project shop url main   # exits 1 when none is live
python -m lore_eden.instances list
```

State is worked out when a record is read, not taken from the file. A record
only says a process was started; the process table says whether it is still
running. An instance that crashes stays listed as `exited`, with its exit code and
log, until someone dismisses it. It does not just drop off the list. Readiness is
probed on read, so launch returns straight away and a UI polling the list is what
moves an instance from `starting` to `ready`. Each launch gets its own process
group, and stop signals the whole group, so forked workers do not keep the port.
POSIX only.

A project can also declare its templates as data, so nobody has to write
Python to launch it. A host reads the file and builds a `SpecTemplate` for each
entry:

```yaml
version: 1
templates:
  - name: api
    kind: server
    cwd: server                 # relative to the chosen worktree
    command: ["uvicorn", "shop.main:app", "--port", "{port}"]
    health_path: /health
  - name: web
    kind: client
    cwd: web
    command: ["npm", "run", "dev", "--", "--port", "{port}", "--strictPort"]
    target: {env: API_URL}      # pick a server at launch; its URL goes here
```

Every spec template launches from a worktree of the project. The worktree is
picked at launch from `git worktree list`, never typed in. A `cwd` that
escapes the worktree, through `..` or through a symlink, is refused. A
template with a `target` offers the project's live servers and its main, and
passes the chosen one's URL in the named variable. `load_template_file`
reports a bad file with the field that is wrong. It never skips the file
silently. `validate_spec` checks a stored row the same way.

Agents get the same operations as MCP tools, over the same manager, so an agent
and a person at the UI act on the same instances:

```python
from lore_eden.instances import register_instance_tools

register_instance_tools(registry, lambda: manager, prefix="shop_")
# shop_list_instances, shop_launch_instance, shop_instance_status,
# shop_restart_instance, shop_stop_instance
```

A failure comes back as `ok: false` with an `error_kind` and `retryable`, not
as an exception. That way an agent can tell "no such template" apart from "no
port free yet". Launch never blocks the agent's turn for long: `wait_seconds`
is capped at 30, and after that the agent polls `instance_status`. A host with
its own dispatch table takes the `(definition, handler)` pairs from
`instance_tools()` and registers them itself.

`restart_instance` runs a launched instance's command again in place, with the
same id, port and URL, so a client pointed at it keeps working. A launched
server runs no reloader, so a restart is how it picks up a code change. The
listing keeps an agent's turn small: a choice list longer than 12 (a worktree
picker, say) comes back as a count and three examples, and
`list_instances(template=...)` returns every choice. The HTTP router always
returns full lists, because a person's picker needs them.

The UI half is `InstancesPanel` in `@lore-eden/ui`, over `createInstancesClient`
and `useInstances` for a host that wants its own layout:

```tsx
const client = useMemo(() => createInstancesClient('/api/instances'), []);
<InstancesPanel client={client} project="shop" onError={(title, e) => toast(title, e)} />
```

## The UI kit

```bash
cd ts && npm install
```

Tokens are defined once and derived into the views callers need, so a
component references a token rather than freezing its value:

```tsx
import { ThemeProvider } from '@lore-eden/ui/theme';
import { vars } from '@lore-eden/ui/tokens';
import { useScreenSize, useRegion } from '@lore-eden/ui/flex';

<ThemeProvider mode="light">
  <div style={{ color: vars.accent }}>…</div>
</ThemeProvider>
```

Two independent notions of size, which is worth getting straight early:

| | measures | stops |
|---|---|---|
| `useScreenSize()` | the window | `xs` `sm` `md` `lg` `xl` `x2` |
| `usePaneSize()` | the container a pane is in | three tiers |

A component inside a pane usually wants the second — a narrow pane on a wide
monitor is still narrow.

`useRegion('appBar')` asks where a piece of chrome belongs instead of deriving a
position, and the z-index comes from a named ladder rather than from whatever
number beat the last one somebody saw.

The chat primitives are a composer, a message list, a part registry, and a
streaming transport, each usable without the others.

Underneath sits a layer with no dependency on the rest: typed CSS lengths that
refuse to be added across units, an observer registry with named change
channels, a "go back to where I was" checkpoint stack over any router, an async
result as a discriminated union, and a handful of hooks.

## The gates

```bash
gates/scripts/install-workspace-hooks.sh /path/to/repo
```

That writes a marker-delimited managed block into the target's `lefthook.yml`
pointing back at this checkout, rather than copying scripts in — a copy in each
repo is a copy that drifts, which is the problem these were extracted to solve.

The gates are diff-scoped: only lines your change added or edited can fail one,
so installing them into an old repository does not stop work on day one. They
run on the worktree as readily as on the index, because at a build step an
agent's edits are uncommitted and a module just written is the least-reviewed
code there is.

See [`gates/README.md`](gates/README.md) for the individual gates, scopes,
configuration and waivers.

## What this is made of

Nothing here is written from scratch. Every module arrives by extraction from one
of two working projects — `loregarden`, an agent SDLC control plane, and
`loremaker` — taking whichever implementation was already the stronger one, and
fixing what the comparison exposed rather than copying it forward. The defects
each extraction found are recorded in its pull request.

The extraction discipline, and the rules that keep the source projects running
while it happens, are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Requirements

Python 3.10+. The gates are dependency-free and run under whatever `python3` a
repo hands them, and refuse an older one by name — the version needed, the
version found, and the interpreter it came from — rather than failing on an AST
attribute that does not exist yet. The TypeScript gate needs `npm install` in
`gates/` once. The UI
kit needs `npm install` in `ts/`, and the harness `pip install -e "python[dev]"`.

## License

AGPL-3.0. See [LICENSE](LICENSE).
