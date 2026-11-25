---
id: herdr-workflows-012
title: Decide deployment, compatibility, and operational boundaries
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-004
  - herdr-workflows-006
  - herdr-workflows-007
  - herdr-workflows-009
  - herdr-workflows-010
  - herdr-workflows-011
---

## Question

How is `herdr-flow` installed and versioned alongside the existing copied
Herdr templates, what compatibility contract ties it to Herdr Core and Artifact
schema versions, how are active runs migrated or rejected safely, and which
logs and diagnostics make failures supportable before implementation begins?

The compatibility contract must include provider certification invalidation,
local provider overrides, and diagnostics that never expose credentials.

## Verified current deployment boundary

- No `pyproject.toml`, lock file, `herdr-flow` package, Workflow/Schema/Project
  config tree, release artifact, or installed `herdr-flow` executable exists
  yet.
- The runtime contract targets a Python 3.11 package; the inspected host has a
  local Python 3.12.11 executable. Packaging must declare and test its supported
  interpreter range rather than use an unspecified system Python.
- `hc` 0.1.21 and TRAE CLI 0.215.1-alpha.5 are arm64 macOS executables. `hc` is
  already installed through a versioned `current` symlink under
  `~/.local/share/herdr-core`, which provides a useful atomic-activation model
  but is not controlled by this repository.
- Current `deploy.sh` is Bash 3.2 compatible and has `--dry-run`. It symlinks
  skills and Herdr mods, incrementally merges `keys.json`, and blindly copies
  `config/herdr-core/*` with `cp -R`. It has no release manifest, template
  ownership, conflict detection, multi-version binary install, transaction
  journal, or rollback command.
- The deployed Herdr Core config contains only `dev`, `review`, and `test`
  templates. Their repository sources still invoke Claude directly rather than
  the planned `herdr-flow agent launch` wrapper.
- Herdr Core state is separate under `~/.local/state/herdr-core/default`.
  Future deployment must not read, restart, stop, migrate, or mutate that
  default Core or its live terminals.

## Decision tree: round 1

Accepted: Q126, Q127, and Q128 as recommended.

### Q126: package and versioned installation layout

Recommended: keep `deploy.sh` as the human entrypoint but install one locally
built, content-addressed Python wheel into an immutable versioned virtual
environment under
`${XDG_DATA_HOME:-~/.local/share}/herdr-flow/releases/<version>-<digest>/`.
The initial supported interpreter range is Python `>=3.11,<3.13`; the exact
interpreter path/version and wheel/dependency-lock digests are recorded.
Deployment performs no network dependency resolution. An atomic `current`
symlink selects one validated release, and `~/.local/bin/herdr-flow` is a stable
symlink through `current`. `herdr-flow --version --json` reports semantic
version, source revision, build digest, state-format support, bundled config and
schema-set digests, supported Core protocol/schema range, and interpreter facts.
There is no daemon or service install. Old releases remain immutable for
rollback and for read-only inspection/export of older Runs, subject to an
explicit retention policy.

### Q127: portable config, local overrides, and Herdr template ownership

Recommended: package portable `workflows/`, `schemas/`, `projects/`, provider
defaults, and native Herdr templates inside each immutable release; a Run pins
their release-relative paths and digests. Machine-local
`~/.config/herdr-flow/providers.local.yaml` and
`projects/*.local.yaml` remain user-owned, contain no credentials, and are
never copied over or deleted by deploy/rollback. Herdr Core templates are
installed as individually managed files into its existing template directory,
with ownership/digest records and exact backups stored outside Herdr Core
config. Upgrade replaces only an unmodified file previously installed by
opcflow; a user-edited or unowned collision fails preflight and requires
explicit reconciliation. Unrelated user templates are never removed. Template
commands invoke the stable `herdr-flow agent launch` path, but deploy never
restarts the operator's default Core; it reports when a manual Core reload or
restart is required.

### Q128: transactional deploy, rollback, and existing deploy-script scope

Recommended: deployment uses one durable local transaction: resolve paths and
versions, run dry preflight, stage the release and all managed files, validate
package/config/schema/template/CLI self-checks, snapshot the previous managed
state, apply template/config files atomically, switch `current` last, then write
an immutable deployment receipt and run read-only postflight. Any failure before
activation leaves the old release active; a later failure restores only files
that still match the transaction's installed digests. `deploy.sh rollback
<receipt-or-version>` switches to a retained compatible release and restores
its exact managed templates/config, refusing to overwrite user edits. Deploy
and rollback never modify Run state, Project workspaces, provider credentials,
Herdr Core state, or live terminals. The current blind `cp -R` Herdr template
step must be replaced by this managed-file path before `herdr-flow` release;
existing skill/mod symlinks and non-overwriting key merge stay separate and
cannot make a failed `herdr-flow` activation appear successful.

## Decision tree: round 2

Accepted: Q129, Q130, and Q131 as recommended.

### Q129: release compatibility manifest and Core/config admission

Recommended: every release contains one signed-by-content
`compatibility-manifest.json` whose digest is reported by `--version`. It
declares the release/build and Python range; readable and writable Run-state
format ranges; Input Set, envelope, fingerprint, operation-ID, canonical JSON,
and Development Context versions; bundled Workflow/Schema/Project/provider
config identities and digests; CLI/probe versions; and an explicit allowlist of
supported Herdr Core tuples. The initial Core tuple is exact: Core 0.1.21,
protocol generation 1, and the pinned OpenRPC schema digest/version observed as
1.3.2. A new Core patch/minor/schema is unsupported until isolated T3
qualification and an explicit manifest update; semantic-version range alone
never grants compatibility. `start` validates the complete effective portable
config plus local binding/override schemas, rejects unknown fields and secrets,
then performs Core/provider/Project preflight. Unknown or unsupported versions,
missing digests, or altered packaged files fail with readiness exit 10 before
Run admission or terminal launch.

### Q130: active Run resume, release retention, and migration policy

Recommended: every Run records the creating release ID and complete
compatibility manifest digest in immutable admission state. It also pins all
business/config/schema versions and digests already defined. The current
binary may mutate/resume a Run only when its manifest declares the pinned state
readable and writable and it has the exact Workflow/Gate/Schema/canonicalization
semantics; otherwise it permits only status/inspect/export and exits 23 for
mutation, naming the required retained release when available. No active,
stopped, `human_required`, or externally active Run is auto-migrated. The first
implementation provides no in-place Run migration: compatible Runs resume as
is; incompatible incomplete Runs use their retained release or require a new
Run; terminal Runs remain immutable and inspectable. A future explicit offline
migrator, if added, must acquire the lock, prove no live terminal/lease/effect,
write a copy-on-write new Run directory with a migration manifest, verify every
digest, and preserve the source forever; failure never partially upgrades the
source. Release GC cannot remove a release referenced by any nonterminal Run
or the last reader/exporter for retained terminal Runs.

### Q131: Provider certification and local-override invalidation

Recommended: deployment never copies a generic “certified” bit. Qualification
history remains immutable and keyed by the full T4 fingerprint: Core
executable/version/protocol/schema, Provider executable realpath/binary digest
and reported version, resolved provider/model/launch/permission profile,
wrapper and Herdr template digests, probe version, OS/architecture, and every
effective non-secret local override digest that influences launch/capability.
A release reuses an unexpired pass only when this complete relevant key is
byte-identical; an unrelated package/document change need not invalidate it.
Executable replacement at the same path, local override change, template or
launcher change, Core/schema change, probe change, newer failure, or seven-day
expiry invalidates selection immediately. Start fails closed until the exact
tuple is recertified; it never falls back to another provider/profile/model.
Deploy and rollback preserve certification history but select only records
matching the newly active release context. Diagnostics show paths, versions,
digests, mismatch fields, age, and readiness without printing environment
values, tokens, auth-store contents, prompt text, or other credentials.

## Decision tree: round 3

Accepted: Q132, Q133, and Q134 as recommended.

### Q132: operational logs, diagnostics, and support bundles

Recommended: make diagnostics structured, local, and reference-oriented. Every
deploy, rollback, recovery, doctor invocation, and Coordinator Run operation
gets a stable operation ID. Deployment operations write append-only JSONL
events and a final immutable receipt beneath
`${XDG_STATE_HOME:-~/.local/state}/herdr-flow/deployments/<operation-id>/`;
Run-time events remain inside the pinned Run directory. Records contain UTC
time, phase, reason code, release/config/schema/Core/provider fingerprints,
managed-path identity, outcome, and references plus digests for relevant
Artifacts, but never copy Artifact bodies, prompts, terminal output,
environment values, command-line secrets, credentials, or auth-store content.
Human output is concise; `--json` is the stable automation surface and stderr
is reserved for diagnostics. `herdr-flow doctor --json` checks installation,
manifest integrity, Core schema compatibility, config validation, provider
certification readiness, Run readability, path ownership/modes, retained
release availability, and pending deployment transactions without launching a
terminal or mutating state. `herdr-flow diagnose <run> --json` is read-only and
explains admission, resume, terminal reconciliation, Gate, and external-effect
failures by stable reason code. An explicit support-bundle command exports only
an allowlisted manifest, redacted diagnostic records, receipts, and requested
Artifact metadata; provider transcripts and Artifact bodies are opt-in and are
never included by default.

### Q133: deploy concurrency, interrupted transaction recovery, and live Runs

Recommended: serialize deploy, rollback, and deployment recovery with one
per-user advisory lock stored outside immutable releases. Preflight refuses a
second writer and reports the owning PID, operation ID, start time, and whether
the process is still live; it never steals a live lock. Each transaction
journals staged digests, backups, every applied managed file, the previous and
candidate `current` targets, activation, and postflight before executing the
next step. A later deploy first reconciles an abandoned journal by exact file
and symlink digests: before activation it removes only transaction-owned staged
content; after activation it requires the operator to choose the documented
`recover --complete` or `recover --rollback` path, and either choice refuses to
overwrite intervening user edits. Recovery is idempotent and produces its own
receipt. Deployment takes no Run lock, sends no Core event, and does not stop
or re-exec a live Coordinator: an already running process continues with its
loaded pinned release, while new invocations follow the newly selected
`current`. Retention protects every release pinned by a nonterminal Run and
every executable still referenced by a live process; rollback changes only
future command resolution and managed templates/config, never the semantics of
an already running process.

### Q134: initial host, filesystem, provenance, and permissions boundary

Recommended: support only per-user arm64 macOS in the first release, with
Python 3.11 or 3.12, the exact admitted Herdr Core tuple, and a local filesystem
that provides atomic same-volume rename, durable file locks, symlinks, and
POSIX ownership/modes. Linux, x86_64, network/shared filesystems, containers,
system-wide installs, `sudo`, and multi-user shared state fail closed as
unsupported until separately qualified. Resolve and validate every configured
path before writes; reject symlink escapes, non-user-owned destinations,
world-writable parents, cross-device activation, and files whose realpath is
outside the declared release/config roots. Private state, locks, journals,
backups, and local overrides use user-only permissions; public executable and
portable-config files remain read-only to other users but writable only by the
owner. Release input is a locally trusted opcflow checkout: the receipt records
the exact Git revision, dirty-path manifest, wheel and lock digests, builder
version, interpreter, and every bundled file digest. Content digests provide
integrity, not publisher authenticity. A normal release requires all
release-relevant tracked inputs clean; an explicit `--allow-dirty` developer
install gets a distinct development identity, cannot reuse Provider
certification from a clean release, and is ineligible as an unattended
deployment or rollback target.

## Resolution

Adopt the immutable per-user release layout, exact compatibility admission,
managed-template ownership, transactional activation/rollback/recovery, pinned
Run compatibility, qualification invalidation, and redacted diagnostics in the
[Deployment, Compatibility, and Operability Contract](../../../herdr-flow/DEPLOYMENT_OPERABILITY.md).

The first release supports only arm64 macOS, Python 3.11/3.12, the explicitly
admitted Herdr Core tuple, and a qualifying local POSIX filesystem. Deployment
is offline and content-addressed, switches `current` last, never modifies
default Core state or live Runs, and refuses unknown state or user-edited
managed files. Active and incomplete Runs are never auto-migrated; incompatible
Runs remain inspectable and use a retained release or a new Run.

Provider certification is selected by the complete effective tuple and expires
or invalidates on any relevant binary, Core, template, launcher, override,
probe, failure, or freshness change. Diagnostics and support bundles are
structured and allowlisted and never expose credentials. No release, deploy,
rollback, Core, Provider, Project build, or device qualification was performed
as part of this planning ticket.


