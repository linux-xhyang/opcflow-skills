---
id: herdr-workflows-006
title: Decide run-state, recovery, and idempotency semantics
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-001
  - herdr-workflows-002
---

## Question

Which state is durable in the filesystem versus a Herdr Core document, how are
terminal identities and stage attempts reconciled after Coordinator or Core
interruption, and what idempotency key and reconciliation rules prevent a
successful writing or commit stage from being executed twice?

## Verified Herdr Core 0.1.21 facts

- `doc.set` atomically persists one JSON value of at most 1 MiB and requires
  the opaque version returned by the latest `doc.get`; a stale version returns
  `conflict` rather than overwriting. No multi-document transaction is
  documented.
- Core documents persist in the selected Core/session namespace. They are
  suitable for a compact coordination index, not the complete Run, Artifact,
  evidence, or transition history.
- A terminal address is stable for that terminal on its Core. Durable terminal
  identity must include the permanent Core ID, Core session/namespace, stable
  address, and a non-alias machine identity for remote execution.
- Terminal names are unique only among live terminals. Names and labels aid
  reconciliation but are not durable identity substitutes.
- `hc get`, `read`, and `attach` operate on an existing terminal. `hc run`
  always creates a new terminal and repeats template first-message delivery.
- A wait timeout does not stop the existing terminal. Recovery must inspect and
  reconnect to its returned address rather than launch a duplicate task.
- Core restart is designed to hand off live programs and persisted terminal
  metadata, but handoff persistence is best effort. `keep` never reruns the
  original command; provider conversation resume starts a new process and is
  not the same Herdr terminal.
- Observer recovery starts with a fresh snapshot. Address and label conflicts,
  missing terminals, and uncertain handoff must be reconciled before any send,
  relaunch, Gate, or side effect.

## Decision tree: round 1

Accepted: Q62 and Q63 as recommended.

### Q62: authoritative state split

Recommended: filesystem Run state is the only business source of truth. It
holds immutable inputs, context, Artifacts, evidence, an append-only transition
journal, atomic materialized state, and operation receipts. A small Herdr
document mirrors only discovery and control facts such as Run ID, state
sequence/digest, phase, active terminal addresses, owner epoch, and desired
action. A Herdr document is always reconstructible from filesystem state and
never overwrites business facts during reconciliation.

### Q63: single writer and fencing

Recommended: one Coordinator may write a Run at a time. An exclusive Run lock
and monotonically increasing owner epoch fence state transitions; every write
must match the expected state sequence and owner epoch, and the Herdr document
mirrors them through compare-and-swap. A Coordinator that loses its lock,
observes a CAS conflict, or discovers a newer epoch stops advancing. A resumed
Coordinator first adopts and reconnects live terminals; an ownership change
does not itself restart a Stage. Cross-machine leasing is deferred until a
remote workspace provider exists.

## Decision tree: round 2

Accepted: Q64, Q65, and Q66 as recommended.

### Q64: Run directory and crash-safe records

Recommended: store Run data outside every workspace under
`~/.local/state/herdr-flow/runs/<run_id>/` by default, with an explicit
machine-local state-root override. Use immutable request, context, Artifact,
evidence, and operation files; an append-only sequence of atomically created
journal records; and a replaceable `state.json` materialized view that can be
rebuilt from the journal. Critical writes use write-to-temporary, file sync,
atomic rename, and parent-directory sync before the Coordinator reports them
durable. A malformed tail or sequence gap blocks recovery rather than being
silently discarded.

### Q65: automatic reconnect versus explicit resume

Recommended: a live Coordinator automatically reconnects an interrupted event
observer by consuming a fresh snapshot. After Coordinator process exit, no
daemon startup or project command scans and resumes Runs automatically. The
operator invokes `herdr-flow resume <run_id>`, which acquires ownership,
increments the owner epoch, and enters a reconciliation-only phase before any
send, launch, Gate, workspace write, test, or commit. A reconciled normal Run
may continue deterministic transitions; `human_required`, cancelled, or
terminal Runs require an explicit permitted action and never auto-continue.

### Q66: durable terminal binding and ambiguous discovery

Recommended: bind an Attempt to the permanent Core ID, Core session namespace,
stable machine identity when remote, terminal address, template, labels, and
first-message result. Store provider conversation/session identity separately
because provider resume is a new process, not terminal reattachment. Recovery
looks up the exact binding first and uses labels only to discover candidates.
An address/label mismatch, multiple candidates, changed Core identity, or a
missing exact terminal for a side-effecting Attempt is ambiguous and cannot be
adopted or relaunched until later effect reconciliation proves the safe action.

## Decision tree: round 3

Accepted: Q67 and Q68 as recommended.

### Q67: stable operation identity and write-ahead intent

Recommended: every effectful logical action has a stable operation ID derived
from canonical Run ID, Stage, Attempt, action kind and ordinal, subject
fingerprint, and input digest. Coordinator owner epoch and process identity are
excluded so recovery computes the same ID. Before invoking Herdr, a provider,
Git, a test runner, or an external device action, the Coordinator durably writes
a `prepared` operation intent. It later writes observed facts and a completion
receipt, then commits the state transition that references that receipt. The
same operation ID is never invoked a second time merely because its receipt is
missing; recovery first proves the real postcondition. A semantic retry uses a
new Attempt, while repeated observation of one action retains the same ID.

### Q68: Attempt completion and Artifact adoption

Recommended: terminal lifecycle, candidate Artifact production, Artifact
acceptance, and Gate application are separate durable milestones. An Attempt is
business-complete only when its expected Artifact is schema-valid, provenance
and fingerprints match, required external postconditions hold, and the
acceptance is journaled. Terminal idle/exit alone never completes it. Recovery
validates an already-written candidate before messaging or relaunching; an
accepted Artifact is never regenerated. If acceptance exists but the Gate
transition does not, recovery reapplies the deterministic Gate exactly once by
state sequence. Format repair stays in the same Attempt and uses a separate
stable send operation; semantic retry creates a new Attempt.

## Decision tree: round 4

Accepted: Q69, Q70, Q71, and Q72 as recommended.

### Q69: read-only Stage recovery

Recommended: Analyzer and Reviewer recovery first adopts a valid candidate
Artifact if one exists. Otherwise a live exact terminal is reattached. If the
terminal is definitively gone and no candidate exists, mark the old Attempt
`interrupted` and start a new `recovery` Attempt. A provider conversation may
be resumed only through a certified provider capability and still receives a
new Herdr terminal and Attempt identity. Recovery Attempts do not consume Bug
repair-attempt allowance. Ambiguous terminal identity blocks rather than
launching another role.

### Q70: target-writing Developer recovery

Recommended: reattach an exact live terminal first. If a valid Change candidate
and the actual owned-path fingerprint agree, validate and accept it. If the
terminal is gone and the workspace exactly matches its pre-Attempt fingerprint,
start a new recovery Attempt. If attributable completed changes exist but the
Artifact is missing, permit only a write-denied Artifact-recovery launch that
describes the existing candidate. Partial, unattributed, out-of-scope, or
drifted writes produce `human_required`; no normal Developer is automatically
relaunched over them.

### Q71: Tester and external-effect recovery

Recommended: before considering test retry, reconcile the exact terminal,
long-running process, test-manager lease, device state, generated outputs,
evidence, and teardown operations. A matching valid Test Artifact is accepted
only with verified teardown. An active process is reattached and never
duplicated. If the test did not start or all effects are proven absent, create a
new recovery Attempt. If effects occurred, run only the persisted, separately
identified safe teardown operation; after verified cleanup the interrupted
Attempt may be replaced. Unknown or failed cleanup produces `human_required`.
Recovery interruption does not consume the Workflow's environment-retry
allowance.

### Q72: Commit adoption and retry

Recommended: the prepared commit operation pins base HEAD, exact pathspec,
candidate fingerprint, staged tree, and commit message before Git commit. On
recovery, adopt the current HEAD only when it is exactly one child of the pinned
base and its tree, message, files, and candidate fingerprint all match. The
Coordinator may deterministically reconstruct the missing Commit Artifact from
the operation intent and verified Git facts, marked with recovery provenance.
If HEAD remains at the base, no commit exists, no terminal is live, and index
and workspace still match the approved candidate, a new recovery Commit
Attempt may execute it. Any other HEAD, index, tree, reflog, or scope ambiguity
produces `human_required`; recovery never resets, amends, cherry-picks, or
creates a second matching commit.

## Decision tree: round 5

Accepted: Q73, Q74, Q75, Q76, and Q77 as recommended.

### Q73: concurrent Stage reconciliation barrier

Recommended: reconcile each active Stage and Attempt independently, while one
serialized journal orders accepted state transitions. During recovery no
sibling result can launch, cancel, or supersede another sibling. A join becomes
ready only after every required input Artifact is accepted for the exact same
subject fingerprint and workspace state. A stale sibling result is retained as
evidence but cannot satisfy the join. Business policy for cancelling or
continuing a sibling after repair is deferred to the concurrency ticket.

### Q74: cancellation and mandatory teardown

Recommended: cancellation is a durable desired action, not an immediate final
state. It prevents new Stage launches, records stable interrupt operations for
live terminals, then reconciles processes, leases, devices, and required
teardown. It never rolls back source or Git. A Run becomes `cancelled` only when
controlled activity has stopped and mandatory teardown is verified. Unknown
activity or failed cleanup becomes `human_required`, preserving the cancel
request and evidence.

### Q75: resolving `human_required`

Recommended: no free-form `resume` clears a block. A human supplies an explicit
typed resolution that references the blocking event and current state digest.
The Coordinator records it immutably, rechecks all facts, and either continues,
creates a new Attempt, invalidates fingerprint-dependent downstream results, or
keeps the Run blocked. Rebaseline never silently claims user changes, mutates
accepted Artifacts, or converts drift into the old candidate. Unsupported
conflict repair starts a new Run rather than rewriting history.

### Q76: version-pinned resume

Recommended: a Run pins the Coordinator state-format major version, Workflow
digest/version, Artifact schema versions, Project Profile/local-binding digest,
fingerprint algorithm, and provider certification identities. Resume uses the
pinned context, not current config. A binary that cannot read the pinned major
version refuses mutation and permits only inspection/export. Active Runs never
auto-migrate; explicit offline migration and deployment compatibility policy
are deferred to the operability ticket.

### Q77: Core document and availability reconciliation

Recommended: when Herdr Core is unavailable, filesystem inspection remains
possible but no Stage launch, send, terminal conclusion, or Gate advancement is
allowed. With the Run lock held, a missing or stale Herdr document may be
rebuilt only after a fresh terminal snapshot and filesystem reconciliation. A
document reporting a newer/foreign owner epoch or repeated CAS conflict fences
the Coordinator; it rereads and reconciles, then stops `human_required` if the
conflict remains. No document value ever overwrites journal or Artifact facts.

## Resolution

Adopt the filesystem-authoritative, single-writer, operation-ledger, explicit
resume, effect-reconciliation, and version-pinning semantics in
[Run State, Recovery, and Idempotency Contract](../../../herdr-flow/RUN_STATE_RECOVERY.md).

Herdr documents remain reconstructible control-plane projections. Recovery
reattaches exact live terminals before considering a retry, adopts verified
Artifacts and Git effects instead of repeating them, and blocks on ambiguous
workspace, terminal, external-effect, teardown, or commit state. Cancellation
does not roll back user work, and `human_required` can be cleared only by an
explicit typed resolution against the current state digest.

