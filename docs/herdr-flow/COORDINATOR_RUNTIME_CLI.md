# Coordinator Runtime and Command Contract

This contract defines the first `herdr-flow` package boundary, process model,
Herdr transport, control requests, commands, output, and exit behavior.

It applies the accepted Workflow, role, Workspace, Artifact, Adapter, and
Run-state contracts without turning the Coordinator into a generic workflow
platform.

## Runtime decision

The first version is a Python 3.11 package that installs one executable:

```text
herdr-flow
```

`start` and `resume` are foreground, single-Run Coordinator processes. They
hold the Run lock, maintain one event loop, own one long-lived structured Herdr
connection, and drive the Run until it succeeds, becomes cancelled or
`human_required`, or the Coordinator process stops.

There is no Coordinator daemon, background service, global scheduler, worker
pool, database, message broker, plugin system, or automatic Run scanner.
Herdr Core remains a separately operated external service.

One Coordinator process may observe concurrent ready Stages, but all durable
Run transitions pass through one serialized transition queue and the Run's
journal.

## Source package boundary

The intended implementation layout is:

```text
pyproject.toml
src/herdr_flow/
  __main__.py
  cli.py
  commands.py
  coordinator.py
  domain.py
  workflow.py
  gates.py
  schemas.py
  run_store.py
  recovery.py
  control.py
  workspace.py
  herdr_adapter.py
  providers.py
  agent_launcher.py
  rendering.py
```

Responsibilities are narrow:

- `cli` parses commands and selects human or machine rendering.
- `commands` performs one command's application-level orchestration.
- `coordinator` owns one active Run and applies its pinned graph.
- `domain`, `workflow`, and `gates` hold pure types, fixed graph primitives,
  and deterministic transitions.
- `schemas` loads and validates the versioned business schemas.
- `run_store` owns atomic records, journal replay, snapshots, locks, and owner
  fencing.
- `recovery` produces a reconciliation report and safe next-action decision;
  it does not execute arbitrary repair scripts.
- `control` writes and consumes immutable local control requests.
- `workspace` resolves Project Profiles, baselines, ownership, drift, and
  candidate fingerprints.
- `herdr_adapter` is the only module that knows Herdr protocol details.
- `providers` resolves certified provider/model/profile tuples.
- `agent_launcher` is the internal Herdr-template entrypoint and performs the
  final capability check before replacing itself with the provider process.
- `rendering` contains human text, JSON, and JSON Lines output only.

Modules use direct calls and explicit data types. The first version does not
add dependency injection, general hooks, user-defined Python, arbitrary gate
expressions, or dynamically loaded Coordinator plugins.

## Herdr integration

A mutating Coordinator opens one long-lived `hc connect` subprocess and speaks
the structured OpenRPC/JSON-RPC interface over stdin/stdout. It does not parse
human CLI output. The adapter provides the narrow capabilities already defined
by the Herdr Adapter contract:

- preflight;
- template launch and first-message verification;
- snapshot and ordered event observation;
- terminal get, wait, send, interrupt, and read;
- document get and compare-and-swap set;
- reconnection and reconciliation.

Short-lived read or control commands may open their own structured connection
when live facts or a CAS wake-up are requested. They never start, stop, restart,
update, or reconfigure the operator's default Herdr Core.

Provider certification uses an isolated, short Herdr session and may manage
only that isolated test Core.

## Role launch boundary

Herdr-native templates remain in `config/herdr-core/templates/`. Their command
is provider-neutral, for example:

```text
herdr-flow agent launch --role reviewer
```

`agent launch` is internal rather than a normal user command. The Coordinator
passes a Run-local launch-context path and digest through the Herdr terminal
environment. The launcher verifies:

- Run, Stage, Attempt, role, terminal, and owner context;
- source, Artifact, scratch, cache, and generated roots;
- read, write, execute, network, and Git capabilities;
- exact provider certification identity;
- output Artifact target.

It then performs a final `exec` of the certified provider command. A mismatch
fails closed before the Agent starts. Workflow transitions, retry policy, and
Gate logic never enter the template or launcher.

## Local control inbox

Read-only commands can run while a Coordinator holds the Run lock. A second
process cannot directly mutate journal state, yet `cancel` and typed human
resolution must survive both Coordinator and Core interruption.

Each Run therefore includes:

```text
control/inbox/<request-id>.json
```

A control command atomically creates one immutable request under the
user-private Run directory. This is an input request, not accepted Run state.
It contains:

- request schema and unique ID;
- Run ID;
- action kind;
- expected state sequence and digest;
- action-specific typed payload;
- caller and creation metadata suitable for local audit.

Only the active owner validates the request and converts it into a journal
event. The processed request digest is recorded in the journal, making replay
idempotent. A stale, malformed, unauthorized, or inapplicable request is
rejected with an immutable result and cannot change the Run.

When Core is reachable, the command also attempts a Herdr document CAS update
as a wake-up hint. Failure of that hint does not lose the filesystem request.
When no owner exists, the control command may acquire ownership and run normal
reconciliation before applying its request.

The control inbox is not a general IPC or job queue. Version one permits only
the fixed `cancel` and typed `resolve` request schemas.

## Command surface

### `start`

```text
herdr-flow start bug-fix \
  --project spatial-runtime \
  --cwd /path/to/spatial_runtime-or-worktree \
  --description "bug description"
```

`--request <json-file>` may supply the complete versioned Bug request instead
of individual request flags. An explicit `--cwd` overrides only the target
Workspace. Repeatable, role-qualified provider and model overrides are allowed
only when they resolve to a certified tuple and do not weaken capabilities.

`start` performs configuration, provider, Core, Workspace, and request
preflight before admitting the Run. It creates immutable Run input/context,
prints the Run ID, acquires owner epoch one, and remains in the foreground.

There is no `--daemon`, `--detach`, automatic branch, or automatic worktree
option. A user who wants a persistent shell may deliberately run the command in
an ordinary Herdr terminal without changing Coordinator semantics.

### `status`

```text
herdr-flow status <run-id> [--live]
```

The default reads only atomically published filesystem state and reports its
sequence, digest, phase, active Stages, pending desired action, result, and
freshness. It never acquires mutation ownership or starts Core.

`--live` may query an already available Core for a clearly separated terminal
overlay. Live facts cannot replace filesystem state, and failure to obtain the
overlay does not make the durable summary unreadable.

### `resume`

```text
herdr-flow resume <run-id>
```

`resume` is a foreground owner command. It follows the full reconciliation
protocol before enabling any effect. It cannot clear `human_required`, resume a
cancelled or terminal Run, silently switch providers, or migrate an unsupported
state format.

### `inspect`

```text
herdr-flow inspect <run-id> \
  [--stage <stage-id>] [--attempt <number>] \
  [--journal] [--operations] [--artifact <type>]
```

`inspect` is read-only and works while Core is unavailable. It verifies and
renders the materialized state, journal chain, terminal bindings, Attempt
milestones, control requests, operation intents/receipts, Artifact references,
Findings, evidence paths, Workspace fingerprints, and recovery reports.

Large evidence remains in its file and is shown by verified path, size, digest,
and media type unless the user explicitly requests its content.

### `cancel`

```text
herdr-flow cancel <run-id> [--reason <text>] [--wait]
```

`cancel` writes one immutable, digest-bound control request. With an active
owner it returns after acceptance into the inbox; `--wait` observes until the
request is journaled and the Run reaches `cancelled` or `human_required`.

Without an owner, `cancel` acquires the Run lock, performs recovery, and drives
the accepted cancellation through terminal interruption and mandatory
teardown. It never resets or rolls back Workspace or Git state.

### `resolve`

`resolve` is required because plain resume cannot clear `human_required`:

```text
herdr-flow resolve <run-id> \
  --event <blocking-state-seq> \
  --state-digest <sha256> \
  --type <resolution-type> \
  [--input <json-file>]
```

The first version supports only:

- `retry-attempt`: request a new Attempt after the recovery matrix proves the
  prior effect absent or safely cleaned;
- `workspace-reconciled`: ask the Coordinator to recheck an externally resolved
  Workspace conflict without automatically claiming user changes;
- `external-state-restored`: ask it to verify a lease, device, environment, or
  teardown repair;
- `replace-provider`: select an explicit certified replacement and create a new
  Attempt without changing earlier provenance;
- `provide-input`: validate a response against the schema of the exact
  clarification event, append one immutable input supplement, and authorize a
  new Attempt only after a separate explicit resume;
- `abort`: enter the normal cancellation path.

No type means “force”, “ignore”, “accept arbitrary state”, “rewrite Artifact”,
“skip Gate”, “grant capability”, or “change permission”. `provide-input` is
bound to the blocking event and current state digest; an exact duplicate is
idempotent and a conflicting second response is stale. The owner records a
valid resolution, but a separate explicit `resume` remains required for further
execution.

Workflow-specific approval resolution types use the same control request,
blocking-event, state-digest, prepared-operation, and explicit-resume path, but
are disabled unless a built-in handler names the exact approvable Artifact
schema and Coordinator-owned baseline builder. Unknown approval types fail
closed. The future Requirement Development Workflow reserves
`approve-requirement`; it is not enabled by the initial Bug Workflow.

### `doctor providers`

The resulting record is governed by the T4 fingerprint, evidence, freshness,
and invalidation rules in the
[Coordinator Verification and Acceptance Contract](TEST_ACCEPTANCE.md).

```text
herdr-flow doctor providers --qualify [--provider <name>] [--profile <name>]
```

`--qualify` is the explicit real-Provider/network boundary. It probes exact
executable path, version, launch-profile, and permission-profile tuples in an
isolated session. It verifies first-message delivery, status/turn reporting,
capabilities, Artifact roots, auth/trust/permission/question detection,
termination, and observer reconnection. Every attempt publishes an immutable
pass or fail record; the command never converts an unavailable live probe into
scripted evidence.

Without `--qualify`, a public invocation with no Run-bound tuple returns
`provider_context_required` with readiness exit 10. It does not fail argument
parsing or disclose paths. The Coordinator's internal Run-bound call supplies a
canonical launch context and its digest; those transport arguments are
intentionally not part of the public CLI contract.

Successful results are cached under the local `herdr-flow` state root and are
invalidated by executable path, binary version, profile digest, or probe-version
change. The command never changes provider authentication or credentials.

### `doctor projects`

```text
herdr-flow doctor projects --project <id> [--cwd <prepared-worktree>] \
  [--qualify structural] [--require-build pack|build_runtime] \
  [--require-device <capability-id>] --json
```

`--qualify structural` is the explicit read-only T5 boundary. It resolves the
portable Project Profile and machine-local binding, admits the exact Git
Workspace Set, fingerprints repository identities, HEAD/branch and caller-owned
dirty state, and binds all selected instruction, Skill, test-entry, command,
host, policy, runner, and acceptance-catalog digests. It writes one immutable
content-addressed Project certification record under the local state root. It
does not run a build, test, TaskManager command, or device operation.

Without `--qualify`, the command recomputes the current exact key and selects
the newest matching record. The structural capability is always required.
Build and device capabilities are `not_applicable` unless explicitly selected
with `--require-build` or `--require-device`; once selected, a missing exact
record fails readiness and never causes an implicit qualification attempt. A
device selection with no matching machine-local device selector fails as
`project_device_selector_missing` without discovering or mutating a device.
Any selection not declared by the resolved Project Profile fails before the
qualification attempt as `project_capability_selection_invalid`.

For Spatial Runtime, the only accepted build selections remain `pack` and
`build_runtime`, mapping exactly to `just pack` and `just build_runtime`.
Neither this doctor nor deployment creates a worktree. A future explicit build
qualification must receive a caller-prepared checkout or worktree and declared
generated/output roots.

## Output modes

Human mode prints the Run ID first for `start`, followed by concise state
transitions, Stage/Attempt identities, terminal addresses, and actionable
blockers. It prints Artifact and evidence paths rather than long Agent prose.

`--json` has two forms:

- `status`, `inspect`, `cancel`, `resolve`, and `doctor` return one versioned
  JSON result object;
- foreground `start` and `resume` emit versioned JSON Lines events, beginning
  with `run_admitted` or `resume_started` and ending with one terminal result.

Machine output never mixes human commentary into stdout. Diagnostic logging
uses stderr.

## Exit behavior

Stable process exit classes are:

| Code | Meaning |
| --- | --- |
| `0` | command succeeded, read completed, request accepted, or Run succeeded |
| `2` | command usage or input validation error |
| `3` | Run not found |
| `4` | Run busy or ownership conflict |
| `10` | configuration, preflight, provider certification, or Core readiness failure |
| `20` | Run stopped at `human_required` |
| `21` | Coordinator stopped and the Run requires explicit resume |
| `22` | Run reached `cancelled` |
| `23` | incompatible or corrupt durable state; inspection only |
| `24` | control request was stale, invalid, or rejected |
| `70` | unexpected internal error |

Read-only `status` returns zero when it successfully reports a cancelled,
failed, or human-required Run; callers inspect the structured Run status.

## Signals and foreground ownership

Cancellation is always explicit. A first `SIGINT` or `SIGTERM` to a foreground
Coordinator requests a graceful Coordinator stop, disables new launches,
records the latest observations, publishes that the Run needs resume, and
releases ownership. It does not mean “cancel the Run” and does not roll back or
blindly kill role terminals.

A second `SIGINT` exits promptly. The next `resume` treats any missing final
receipt as an unknown outcome and follows normal reconciliation.

The CLI prints this distinction while active:

```text
Ctrl-C stops the Coordinator; it does not cancel the Run.
Use `herdr-flow cancel <run-id>` to interrupt roles and run teardown.
```

## Prototype verdict

The throwaway logic prototype exercised:

- provider certification followed by foreground start and read-only status;
- Coordinator loss after terminal launch and exact-terminal reattachment;
- Git commit success with a missing receipt and deterministic commit adoption;
- cancellation during device testing with mandatory teardown;
- rejection of plain resume from `human_required`, followed by typed resolution.

The model remained understandable without a daemon or generic engine. The one
missing boundary exposed by the prototype was a durable local control inbox for
commands issued while another process owns the Run; that inbox is now part of
this contract and the Run-state layout.

The accepted prototype is retained only on throwaway branch
`prototype/herdr-coordinator-runtime-cli` at commit `d36f1a6`. The production
implementation must follow this contract rather than reuse the HTML shell.

## Related deferred work

Packaging, installer behavior, retention, and offline migration follow the
[Deployment, Compatibility, and Operability Contract](DEPLOYMENT_OPERABILITY.md).
Graphical Herdr-app controls, remote Coordinator leasing, and
development-server workspace provisioning remain future work.
