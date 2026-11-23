# Role, Permission, and Agent Provider Policy

This policy defines the five execution roles in the first `bug-fix` Workflow,
their authority, and how Herdr templates launch certified Agent providers.
Workflow stages and Gates remain provider-independent.

## Roles

The first version has exactly five execution roles:

- Bug Analyzer
- Developer
- Reviewer
- Tester
- Committer

The deterministic Coordinator is not an Agent role. There is no Triage Agent;
ambiguous semantic decisions escalate to a human.

No role may start a child Agent in the first version. Coordinator-owned Stages
are the only unit of delegation and concurrency.

## Permission matrix

| Role | Read source | Modify source | Execute | Local commit | Artifact |
| --- | --- | --- | --- | --- | --- |
| Bug Analyzer | Yes | No | Read-only diagnosis and evidence collection | No | `analysis.json` |
| Developer | Yes | Task-scoped implementation and tests | No command effect | No | `change.json` |
| Reviewer | Yes | No | Read-only inspection | No | `review.json` |
| Tester | Yes | No | Read-only inspection of Coordinator test receipts | No | `test.json` |
| Committer | Yes | No | Read-only Git and approval inspection | No | `commit.json` |

### Bug Analyzer

The Analyzer reads the request, repository, history, supplied logs, and other
authorized evidence. It may run diagnostics that cannot modify source. It
cannot implement a fix, commit, change global tooling, or expand the task.

### Developer

The Developer may edit only task-owned implementation and test files. It
cannot run shell, build, test, or diagnostic commands, create a commit, push,
alter Workflow configuration, or delegate. Command effects and receipts are
Coordinator-owned.

### Reviewer

The Reviewer reads the exact candidate fingerprint and relevant context. It
cannot fix findings or modify source. Its only durable output is the Review
Artifact and referenced evidence.

### Tester

The Tester classifies immutable Coordinator-produced command, TaskManager,
device, evidence, and teardown receipts. It cannot execute commands, acquire
leases, mutate external state, repair implementation code, or commit.

### Committer

The Committer verifies the already-approved candidate and emits an exact
`approved` or `blocked` Commit Artifact. It cannot edit source, stage, commit,
or write Git metadata. After an `approved` Artifact is accepted, the
Coordinator alone prepares, executes, verifies, or recovers the exact-path
local commit through `GitEffects`.

## Template and provider separation

Herdr-native Markdown templates contain provider-independent role instructions
and the Artifact contract expected from that role. Their commands invoke one
wrapper owned by `herdr-flow`, for example:

```yaml
command: herdr-flow agent launch --role reviewer
```

The Coordinator resolves provider, model, permission profile, working roots,
Run, Stage, Attempt, and Artifact target, then supplies them to the wrapper
through the launch environment. The wrapper performs a final `exec` of the
certified provider command.

Stage order, Gate logic, retries, and Transitions never appear in a role
template or provider profile.

## Provider configuration

Portable defaults live in:

```text
config/herdr-flow/providers.yaml
```

Machine-local overrides live in:

```text
~/.config/herdr-flow/providers.local.yaml
```

The local file may override executable paths, provider selection, exact model,
and named permission profiles. Neither file may contain credentials.

Configuration resolves in this order, from highest to lowest precedence:

1. explicit Run CLI override;
2. Workflow Stage Agent configuration;
3. user-local provider override;
4. repository provider defaults;
5. the provider's native default model.

The first version uses explicit provider/model pairs. It does not invent a
cross-provider quality tier such as `high` or `fast`.

## TRAE CLI provider

TRAE CLI is the default provider. Its wrapper starts the interactive process
with:

```text
traecli --no-daemon ...
```

`--no-daemon` is mandatory: execution, current directory, terminal status, and
lifecycle must remain inside the Herdr terminal rather than moving to the
shared background server.

The wrapper adds the resolved `--model`, generated granular filesystem
`-c` overrides, `--ask-for-approval`, `--cd`, and tool deny arguments. TRAE
0.217 documents `--allowed-tool` only for non-exclusive `Bash(pattern)`
exceptions, so role capabilities are never represented by legacy names such
as `Read`, `Grep`, `Glob`, `Write`, or `Edit`. `permission_mode=default`
remains validated and bound into the exact profile/key digest without becoming
a conflicting argv override. The wrapper never uses `--yolo`,
`danger-full-access`, or `bypass_permissions`. It never requests a Trae-created
worktree because the Run uses the caller-supplied working directory.

Every production and T4 launch injects exactly one Coordinator-owned stdio MCP
server, `herdr_flow_builtin`. It runs the release-bound
`python -m herdr_flow.provider_tools` module and exposes only role-scoped,
read-only operations: Analyzer/Developer/Reviewer/Tester may read, list, and
literal-search approved source roots; Committer may inspect bounded HEAD,
status, working-tree diff, and cached diff facts. Provider tools never own a
build, test, device, stage, commit, shell, or arbitrary filesystem effect.
The replacement MCP table supplies an explicit `env` override table containing
only `HERDR_FLOW_ROLE` and canonical `HERDR_FLOW_SOURCE_ROOTS`. Those values are
derived from the validated execution policy rather than copied from native
TRAE configuration; arbitrary environment names, credentials, Artifact paths,
and writable-root policy are never accepted by this argv seam. The built-in
server consumes only those two policy keys. This is an allowlist claim about
Coordinator-owned overrides and server inputs, not a claim that TRAE replaces
the operating-system base environment inherited by a stdio child.

TRAE merges user MCP configuration with command-line overrides. Before launch,
the Coordinator reads only the MCP server names from the base and selected
native profile, disables every non-built-in server with a per-server
`enabled=false` override, and fully replaces any stale
`herdr_flow_builtin` table. Server URLs, commands, headers, environment values,
and credentials read from native configuration never enter argv or
certification records. The full native
base/profile config bytes are digest-bound to the certification key, so an MCP
inventory or approval-policy change invalidates the prior qualification.

Herdr owns the Provider PTY. The wrapper therefore fixes `TERM=xterm-256color`
and `COLORTERM=truecolor` instead of inheriting an absent launchd terminal or
the operator's `TERM=dumb`. This terminal identity is part of the launcher
digest and keeps TRAE's native OSC 7501 readiness/status reports enabled; it
does not widen filesystem, tool, approval, or credential access.

The inspected TRAE CLI 0.216.0-alpha.6 build exposes `--no-daemon` and contains
native OSC 7501 Herdr status reporting. A real compatibility probe is still
required before the exact executable/profile pair is certified.

## Claude provider

Claude remains configurable, but it is not automatically eligible merely
because a Herdr template can start it. The inspected Claude 2.1.223 executable
did not expose an OSC 7501 marker.

Claude can enter automatic Workflow use only after its exact executable,
version, and permission profile pass the same live compatibility probe as TRAE
CLI, either natively or through a reliable status wrapper. Before certification
it may be launched manually with Claude's native `manual` permission mode but
cannot advance an automated Stage.

## Writable-root profiles

Read-only-source roles use the Stage Attempt directory as their writable Agent
root. The repository is supplied as read-only input.

- Analyzer, Reviewer, and Tester receive only the Attempt output root.
- Developer receives only the Attempt root and exact task-owned source paths;
  the repository root, generated roots, scratch/cache roots, and command
  effects remain unavailable. Accepted candidates and Artifacts are copied
  into Coordinator-owned immutable storage outside the reusable Agent write
  root.
- Committer receives a read-only Git-inspection profile with file-edit, stage,
  commit, and Git-metadata writes denied. Its source root remains read-only and
  only the Attempt root is writable. Frozen pathspec, message bytes, prepared
  intent, staging, commit, receipt, and recovery remain Coordinator-owned and
  never enter the Provider execution context. Inspection uses fixed Git
  plumbing plus local raw-blob comparison; repository-configured clean
  filters, diff drivers, pagers, hooks, and fsmonitor programs are never
  executed.
- Launcher construction and certification both require MCP source roots to
  equal all and only the canonical non-minimal `read` entries in the granular
  filesystem policy. Analyzer, Reviewer, Tester, and Committer reject source
  and writable overlap in either direction. Developer permits only explicit
  writable descendants of a source root and rejects a writable source root or
  writable ancestor.
- Virtual `Herdr(run_allowlisted)` and `Herdr(run_controlled_tests)` tool names
  are rejected because TRAE accepts only `Bash(pattern)` CLI overrides and
  those overrides are not an exclusive command allowlist. Build, test,
  TaskManager, and device effects and receipts remain Coordinator-owned.

The Provider executable and the certification root are outside every
Agent-controlled writable, generated, scratch, and cache root. A resolved
overlap in either direction rejects the launch context.

Approved source paths are opened component-by-component relative to retained
directory descriptors with `O_NOFOLLOW`. The policy binds each source root's
device/inode identity at initialization and fails closed if a root or any
intermediate component is replaced. List/search never descend into symlinks or
`.git`, and file, line, match, tree, request, and output sizes are bounded.

If a provider or platform cannot prove this separation, that profile is not
certified. The workflow cannot silently replace capability enforcement with a
prompt saying "do not modify files".

Exact pre-existing-change ownership and writable path rules are defined by the
[workspace-safety contract](WORKSPACE_SAFETY.md).

## Prompt-free TRAE readiness probe

`herdr-flow doctor providers --readiness` is a launch-compatibility diagnostic,
not Provider certification. It exists to determine whether an exact TRAE TUI
reports Herdr readiness before Core attempts template first-message delivery.
It is mutually exclusive with `--qualify`, creates no certification record,
does not satisfy T4, and never enables an automatic Workflow role.

The diagnostic is fixed to the configured least-privilege Analyzer profile and
one three-case matrix:

1. `granular-attempt`: the current granular permission profile with the
   Attempt directory as cwd;
2. `granular-repository`: only cwd changes to the synthetic repository;
3. `readonly-attempt`: only the permission mechanism changes to TRAE's
   `--sandbox read-only` with the Attempt cwd retained.

Each case starts the exact Provider argv through raw Core `terminal.run`. It
does not select a Herdr template, supply a task or Prompt, call `terminal.send`,
read terminal text, inspect a transcript, request a capability Artifact, or
exercise source, command, device, or Git capabilities. The observer reads only
typed terminal readiness/status facts. It interrupts the exact terminal and
kills it if still live before advancing to the next case.

The public result is `herdr-flow.trae-readiness-probe@2`. It retains fixed case
names, cwd/permission-shape enums, allowlisted status facts, exit/teardown
facts, exact Core/Provider/profile digests, and SHA-256 command digests. Raw
argv, paths, environment values, Prompt/task text, transcripts, credentials,
and arbitrary status/version strings are not retained. Unknown public facts
are normalized to fixed `unknown`, `invalid`, or
`readiness_fact_invalid` values.

The canonical TRAE OSC 7501 application identity is the exact literal
`traecli`, matching the native emitter in TRAE CLI 0.216.0-alpha.6. A readiness
case is ready only when Core returns an allowlisted status and `app=traecli`.
The public record exposes that one literal and normalizes every other app value,
including the obsolete local assumption `trae`, to null. The identity check is
not removed or widened to arbitrary applications.

The only diagnoses are:

- `current_shape_ready`;
- `attempt_cwd_incompatible`;
- `granular_permissions_incompatible`;
- `multiple_launch_deltas`;
- `herdr_readiness_unavailable`;
- `readiness_probe_incomplete`.

Any missing case, unfinished terminal, or incomplete isolated-Core/workspace
teardown yields `readiness_probe_incomplete`. A green current shape proves only
that Core can observe readiness for that raw TUI launch. A separately and
explicitly authorized T4 must still prove first-message delivery, status/turn
progression, capability enforcement, Artifact production, termination, and
teardown for every exact enabled role tuple.

Because this command launches the real TRAE binary against operator-owned
authentication and local configuration, it requires the same explicit live
authorization discipline as T4. It is never run by T0-T3, deployment, doctor
without `--readiness`, or an automatic retry.

## Provider certification

The tier, evidence, fingerprint, freshness, and deployment-acceptance rules are
defined by the
[Coordinator Verification and Acceptance Contract](TEST_ACCEPTANCE.md).

`herdr-flow doctor providers --qualify` explicitly certifies a tuple of:

- executable path;
- provider CLI version;
- launch profile.

The probe must verify:

- template first-message delivery reports `sent=true`;
- the Agent reports working and later done or idle with an advancing turn;
- the Artifact root is writable;
- source and Git permissions match the role profile;
- the successful exact run is block-free; any actual auth, trust, permission,
  or question status is classified to its stable kind and fails qualification;
- termination and event-observer reconnection behave correctly.

Negative block classification and Core protocol compatibility are exercised by
T2 scripted cases and the isolated T3 Core status probe. T4 does not destroy or
replace the operator's authentication or exact trust state, relax the
production approval policy, or substitute a scripted Provider in order to
manufacture all four negative blocks inside a successful exact tuple. It
observes the real Provider; a supported blocked status becomes
`provider_probe_blocked`, while an uncompleted wait becomes
`provider_probe_timeout` before teardown kill and its synthetic exit code are
considered.

The isolated Core keeps its own temporary `HOME` and XDG roots, but the
Provider process is filtered from the same operator environment as a real
Agent launch. Replacing the Provider's `HOME` or XDG roots with the Core's
temporary roots would hide the native authentication and workspace-trust
configuration and would not certify the launch used by a Run. Only names from
the credential-minimal environment allowlist are forwarded; environment values
never enter certification records.

TRAE workspace trust is fail-closed. T4 uses exactly one fixed private Git root
at `<state>/herdr-flow/qualification-workspace/synthetic-repository`; it never
trusts `/tmp`, the operator home, or a real Project repository on behalf of the
operator. The exact root must already be `trusted` in the operator base TRAE
configuration. A digest of only that trust fact participates in the local
override key; other base configuration values are neither retained nor
recorded. The containing workspace is `0700`, process-locked, and its synthetic
repository and Attempt directory are removed before the lock is released.

A version, path, or profile change invalidates the certification. Workflow
start fails with a provider-readiness error until the new tuple passes.
The launcher digest covers every module that defines launch argv, certification
validation, built-in MCP tools, or the closed role/source-authority policy.
A passing record contains at least one exact canonical Provider argv with the
complete granular filesystem and built-in MCP table; login-status or
policy-free commands alone can be retained only as failed diagnostic evidence.
The executable is rehashed before readiness, after readiness, and immediately
before final execution. Certification directories are private
Coordinator-owned `0700` directories; record files are non-symlink,
single-link, Coordinator-owned `0400` files. Metadata drift fails closed.

## Fallback policy

There is no silent cross-provider fallback. Authentication, quota, model,
provider, or certification failure produces `human_required` because a switch
can change permissions, cost, and behavior.

Provider-native model fallback is disabled by default. If explicitly enabled
in a provider profile, the actual provider and model used are recorded in the
Run and every resulting Artifact provenance record.

## Network and credentials

Agent tool network access and Web search are disabled by default. Provider
transport to its model service is not equivalent to granting network tools.

A Run that needs external evidence must explicitly grant network capability to
the named Stage. Credentials come only from the provider's native authenticated
state or environment injection and never appear in Workflow configuration,
Artifacts, logs, or provider YAML.

Roles cannot modify provider login, MCP, plugin, hook, skill, or global CLI
configuration.

## Violation handling

The Coordinator compares Git, filesystem, terminal, and Artifact state before
and after every Stage. Any source change by a read-only role, out-of-scope
Developer change, unauthorized Git operation, or unexpected Committer output
produces `human_required`.

The Coordinator does not automatically reset, delete, or overwrite the
violation because the affected state may include pre-existing user work.

