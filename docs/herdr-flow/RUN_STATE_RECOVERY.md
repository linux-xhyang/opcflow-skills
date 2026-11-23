# Run State, Recovery, and Idempotency Contract

This contract defines durable `herdr-flow` Run state, Coordinator ownership,
Herdr terminal binding, crash recovery, operation idempotency, cancellation,
and human reconciliation.

It complements the business
[Artifact and Gate contracts](BUG_CONTRACTS.md), the
[Workspace safety contract](WORKSPACE_SAFETY.md), and the
[Herdr Adapter contract](HERDR_ADAPTER.md).

## Invariants

- Filesystem Run state is the only business source of truth.
- Herdr documents are small, compare-and-swap control-plane projections that
  are always reconstructible from filesystem state.
- Exactly one Coordinator owns a Run for mutation at a time.
- Terminal lifecycle, Artifact acceptance, Gate application, and external
  effects are separate durable facts.
- No missing response, receipt, observer event, or terminal is interpreted as
  proof that an operation did not occur.
- Recovery reconciles observed reality before performing any side effect.
- An accepted Artifact is immutable and is never regenerated.
- Repeated observation is safe; semantic retry receives a new Attempt.
- Workspace, Git, test, device, and teardown postconditions are independently
  verified rather than trusted from Agent narration.

## Durable state boundary

The default state root is outside every Project Workspace:

```text
~/.local/state/herdr-flow/runs/<run_id>/
```

A machine-local setting may override the state root. A Project Profile,
Workflow, role, or Agent cannot place it inside `target`, `analysis_skills`, or
`test_provider`.

The logical layout is:

```text
<run_id>/
  lock
  request.json
  inputs/
    <sequence>.json
  run-context.json
  state.json
  control/
    inbox/
      <request-id>.json
  outbox/
    developer/
      <attempt-target>
  journal/
    <state-seq>.json
  operations/
    <operation-id>/
      intent.json
      observations/
      receipt.json
  stages/
    <stage-id>/
      attempts/
        <attempt-number>/
          attempt.json
          candidates/
          artifacts/
          evidence/
  evidence/
```

`request.json` and `run-context.json` are immutable after Run admission. Each
accepted file under `inputs/` is an immutable, journaled supplement tied to a
specific blocking event and prior state digest. The effective Input Set is the
versioned canonical record of the request plus ordered supplement references
and digests. Accepted Artifacts, operation intents and receipts, journal
records, and content-addressed evidence are immutable. Candidate outputs remain
available for diagnosis even when rejected.

`state.json` is a replaceable materialized view. It records the journal sequence
and digest through which it was built. It can be deleted and deterministically
rebuilt from the journal and immutable records; it can never override them.

Control-inbox files are immutable caller requests rather than accepted Run
state. A command may create one without the owner lock. Only the active
Coordinator validates it and records its digest and disposition in the journal.
This lets cancel and typed human resolution survive owner or Core interruption
without allowing a second process to write business state.

The Developer outbox is non-authoritative candidate intake for a safely reused
Developer terminal. Each Attempt has a distinct target. The Coordinator copies
validated output into immutable Attempt storage; outbox content never overrides
an accepted Artifact or enters commit scope directly.

## Crash-safe filesystem writes

An immutable record is created by writing a temporary file in the destination
filesystem, syncing its contents, atomically renaming it to its final unique
name, and syncing the parent directory before reporting durability.

`state.json` uses the same write, sync, rename, and parent-sync protocol but may
replace its prior version. Critical journal records are never appended to a
shared JSON stream; each sequence number is an independently atomic record.

Every journal record contains at least:

- state format version;
- Run ID and monotonically increasing state sequence;
- previous record digest;
- owner epoch;
- event type;
- digests or relative references for its immutable inputs;
- canonical-record SHA-256 digest.

A sequence gap, duplicate sequence with different content, broken digest chain,
malformed record, or immutable-file digest mismatch blocks mutation. Recovery
does not truncate, skip, rewrite, or guess through corruption.

An absent or stale `state.json` is not corruption when the journal is intact;
the Coordinator rebuilds it and records no new business event for that cache
repair.

## Filesystem state versus Herdr document

The filesystem stores the complete request, immutable input supplements and
effective Input Set identity, resolved Run context, transition history, Stage
and Attempt state, Artifacts, evidence, operation ledger, Workspace
fingerprints, external-effect facts, and final outcome.

One short Herdr document stores only a projection such as:

```json
{
  "schema": "herdr-flow-control@1",
  "run_id": "r_ab12cd34",
  "state_seq": 42,
  "state_digest": "sha256:...",
  "owner_epoch": 3,
  "phase": "testing",
  "desired_action": null,
  "active": [
    {
      "stage": "test",
      "attempt": 2,
      "core_id": "...",
      "address": "t7"
    }
  ]
}
```

The document name is a short opaque identifier using the conservative
`[a-z0-9_-]` subset and fitting Herdr's 1–32 character terminal-name limit.
The value remains well below Herdr Core 0.1.22's 1 MiB serialized-value limit.

Every update uses the opaque version returned by the latest `doc.get`. A CAS
conflict causes reread and reconciliation; it is never overwritten. A missing
or stale projection can be rebuilt only after filesystem reconciliation and a
fresh terminal snapshot. A document never supplies Artifact, Gate, Workspace,
or Git truth.

## Single writer and owner fencing

A mutating Coordinator must hold the Run's exclusive process lock. After
validating filesystem state and the current control document, ownership is
represented by a monotonically increasing `owner_epoch` journal event and
mirrored through Herdr document CAS.

Every mutable state operation must match both the expected state sequence and
current owner epoch. A Coordinator stops mutation immediately when it:

- loses or cannot prove its filesystem lock;
- observes a different owner epoch;
- encounters an unreconciled document CAS conflict;
- discovers a newer filesystem sequence than its in-memory state.

Coordinator ownership does not invalidate or restart live Herdr terminals. A
new owner reconciles and adopts their existing Stage and Attempt bindings.

The first version's lock is intentionally machine-local. A future remote
workspace provider must define a separate distributed lease and fencing
protocol before cross-machine Coordinator ownership is permitted.

## Identities

### Run, Stage, and Attempt

Run IDs are short opaque identifiers. Stage IDs come from the pinned Workflow.
Attempt numbers increase monotonically within a Stage. An Attempt also records
its kind, including normal, business repair, environment retry, format repair,
or recovery.

Recovery Attempts do not consume the Bug Workflow's business-repair or
environment-retry allowances.

### Terminal binding

An Attempt's terminal binding records:

- permanent Herdr Core ID;
- Core session or namespace;
- stable machine identity for remote execution, not a mutable alias;
- stable terminal address;
- terminal name, template, parent, and required labels;
- first-message sent and started facts;
- provider identity and separately scoped provider conversation/session ID.

The stable address is authoritative within its Core. Names and labels are
discovery and validation aids, not identity substitutes. Provider resume starts
a new process and Herdr terminal; it is not reattachment to the old terminal.

### Operation

Every effectful logical action has a versioned operation identity:

```text
SHA-256(canonical-json(
  operation-id-version,
  run-id,
  stage-id,
  attempt-number,
  action-kind,
  action-ordinal,
  subject-fingerprint,
  input-digest
))
```

Coordinator process identity and owner epoch are deliberately excluded so the
same logical action has the same ID after recovery. A semantic retry receives a
new Attempt and therefore a new operation identity.

## Effect protocol

Before invoking Herdr, an Agent provider, Git, a test runner, a device manager,
or another external effect, the Coordinator durably creates `intent.json` with
status `prepared`. The intent pins all available preconditions and expected
postconditions.

After invocation, independently observed facts are written as immutable
observations. A terminal operation receipt records whether the effect was
verified, adopted during recovery, failed, or remained ambiguous. Only then may
a journal transition consume the receipt.

A missing receipt is an unknown outcome, not permission to invoke again.
Recovery first evaluates the action-specific postcondition. Reinvocation with
the same operation ID is allowed only when its recovery rule proves the effect
absent and proves all original preconditions still hold. Otherwise the Run is
blocked or a new Attempt is required.

Message sends, initial-task delivery, format-repair feedback, interrupts,
teardown, terminal launch, provider resume, test execution, and Git commit are
distinct action kinds and cannot share an operation receipt.

## Attempt milestones

The following facts are durable and distinct:

1. Attempt planned;
2. terminal launch prepared;
3. exact terminal bound and first-message result recorded;
4. terminal observed working, idle, done, exited, lost, or ambiguous;
5. candidate Artifact present;
6. candidate validated and Artifact accepted;
7. deterministic Gate evaluated;
8. resulting transition committed.

Terminal idle, done, or process exit does not accept an Artifact or pass a
Gate. An Attempt is business-complete only when the expected Artifact is valid,
its provenance and subject match, all required external postconditions hold,
and Artifact acceptance is journaled.

Recovery validates an existing candidate before sending feedback, resuming a
provider, or launching another terminal. An accepted Artifact is never
regenerated. If acceptance is durable but its Gate transition is absent, the
pure Gate is evaluated again against the current state sequence and its single
result is committed.

A format repair uses the same business Attempt and a separate stable send
operation. A semantic retry creates a new Attempt.

## Resume protocol

A live Coordinator automatically recovers an observer disconnect by consuming
a fresh Herdr snapshot before applying later events. It does not change owner
epoch for an observer-only reconnect.

After Coordinator process exit, no daemon startup, shell hook, project command,
or Herdr Core restart automatically resumes Runs. An operator explicitly
requests `herdr-flow resume <run_id>`.

Resume performs these steps without Workflow or task side effects; only
ownership and reconciliation bookkeeping may be written:

1. verify state-format compatibility and open the Run read-only;
2. acquire the exclusive filesystem lock;
3. verify and replay the journal, rebuilding `state.json` when safe;
4. read the Herdr document with its CAS version;
5. reject a foreign or newer owner, then allocate and journal a new owner epoch
   for reconciliation; update a current control document through CAS, but leave
   a missing or stale projection pending;
6. consume a fresh terminal snapshot from the configured Core/session;
7. resolve exact terminal bindings before considering label candidates;
8. reconcile Workspace Set identity, Git, fingerprints, instructions, and
   support-repository digests;
9. reconcile prepared operations, receipts, candidate and accepted Artifacts;
10. reconcile processes, test leases, devices, generated output, and mandatory
   teardown;
11. compute and persist a recovery report and proposed safe next action;
12. rebuild or update the control projection through CAS after reconciliation;
13. only then enable permitted state transitions and effects.

An address/label mismatch, multiple candidates, changed Core identity, missing
exact terminal for a side-effecting Attempt, or uncertain handoff is ambiguous.
Labels alone never authorize adopt, send, relaunch, or retry.

## Recovery matrix

All roles first adopt an already accepted Artifact and then validate an
existing candidate before considering terminal recovery.

### Analyzer and Reviewer

- Reattach an exact live terminal.
- If the exact terminal is definitively gone and no candidate exists, mark the
  old Attempt interrupted and start a recovery Attempt.
- A certified provider conversation resume may supply context, but it still
  uses a new Herdr terminal and recovery Attempt.
- Ambiguous identity blocks rather than launching a duplicate role.

### Developer

- Reattach an exact live terminal before inspecting relaunch options.
- Accept a valid Change candidate only when the actual owned-path fingerprint
  matches it and all Workspace safety checks pass.
- If the terminal is gone and the Workspace equals its pre-Attempt fingerprint,
  a recovery Attempt may start.
- If fully attributable completed changes exist but the Artifact is missing,
  only a write-denied Artifact-recovery launch may describe the existing
  candidate.
- Partial, unattributed, out-of-scope, or drifted writes produce
  `human_required`; a normal Developer is never relaunched over them.

### Tester and external effects

- Reconcile the exact terminal and long-running process before any rerun.
- Reconcile test-manager leases, devices, generated outputs, evidence, setup,
  and teardown operations.
- Accept a matching Test Artifact only when mandatory teardown is verified.
- If execution is proven not to have started or all effects are proven absent,
  a recovery Attempt may start.
- When effects occurred, run only a persisted, separately identified teardown
  operation whose repetition is known safe.
- A new Attempt may start only after verified cleanup. Unknown or failed
  cleanup produces `human_required`.
- Recovery never restarts a still-running long build or test and does not
  consume the Workflow's environment-retry allowance.

### Committer

The prepared commit intent pins:

- base HEAD;
- exact separator-protected pathspec;
- approved candidate fingerprint;
- staged tree ID;
- exact commit message bytes.

Recovery may adopt current HEAD only when it is exactly one child of the pinned
base and its tree, message, files, and candidate fingerprint all match. The
Coordinator may deterministically reconstruct a missing Commit Artifact from
the immutable intent and verified Git facts, with explicit recovery provenance.

If HEAD remains at the base, no matching commit exists, no Committer terminal is
live, and the index and Workspace still match the approved candidate, a new
recovery Commit Attempt may execute the commit.

Any other HEAD, index, tree, reflog, scope, or identity ambiguity produces
`human_required`. Recovery never resets, amends, cherry-picks, rewrites
history, or creates a second equivalent commit.

## Concurrent Stage recovery

Each concurrent Stage and Attempt is reconciled independently. One serialized
journal orders Artifact acceptance and state transitions. During reconciliation
one sibling cannot launch, cancel, supersede, or infer the result of another.

A join is ready only when all required input Artifacts are accepted for the
same subject fingerprint and reconciled Workspace state. A stale sibling result
is retained as evidence but cannot satisfy the join. Business policy for
cancelling or continuing siblings after a repair result follows the
[Bug Loop Concurrency, Repair, and Escalation Contract](BUG_LOOP_CONCURRENCY.md).

## Cancellation

Cancellation first records a durable `cancel_requested` desired action. It
prevents new Stage launches and creates stable interrupt operations for live
terminals. The Coordinator then reconciles controlled processes, leases,
devices, and mandatory teardown.

Cancellation never rolls back source, index, or Git state. The Run becomes
`cancelled` only when controlled activity has stopped and required teardown is
verified. Unknown activity or failed cleanup produces `human_required` while
preserving the cancel request and evidence.

## Human-required resolution

Plain resume cannot clear `human_required`. A human supplies a typed resolution
that references the blocking event and current state digest. The Coordinator
records the resolution immutably and rechecks all affected facts.

For `provide-input`, recovery verifies the exact clarification event, pinned
response schema, submitted question IDs, and supplement digest before adopting
the resolution. A durable supplement with a missing final receipt is adopted
only when all identities and bytes match the prepared intent. An exact repeated
submission is idempotent; a different response for a consumed event is stale.
The new Input Set digest is journaled before a Stage may re-enter, and all prior
downstream Artifacts remain history but cannot advance the new Input Set.

For an enabled exact-Artifact approval type, the prepared intent additionally
pins the Input Set, Artifact schema/path/digest, decision bytes, handler and
baseline-builder versions, and expected approval/baseline output bytes and
digests. Recovery adopts only an exact byte-for-byte effect. An exact duplicate
is idempotent; a different decision, Artifact, or consumed event is stale. A
handler may build only its named baseline type and cannot grant capability,
rewrite the approved Artifact, or approve arbitrary Run state. The initial Bug
Workflow enables no approval type; future Requirement Development reserves the
constrained `approve-requirement` handler.

A resolution may authorize a safe continuation, a new Attempt, downstream
fingerprint invalidation, or abort. It may also leave the Run blocked.
Rebaseline never silently claims caller-owned changes, mutates an accepted
Artifact, or converts drift into the old candidate. Conflicts that cannot be
safely represented start a new Run rather than rewriting Run history.

The concrete resolution command syntax and permitted resolution catalog belong
to the Coordinator command-experience specification.

## Compatibility

A Run pins:

- Coordinator state-format major version;
- Workflow name, version, and digest;
- Input Set canonical-form version;
- common Artifact-envelope version;
- workflow subject-schema names, versions, and digests;
- accepted Artifact schema versions;
- Project Profile and effective local-binding digests;
- Workspace fingerprint algorithm and version;
- exact provider certification identities.

Resume uses this frozen context instead of current configuration. A binary that
cannot read the pinned state-format major version permits only inspection and
export; it cannot mutate the Run. Active Runs never auto-migrate.

Explicit offline migration, backups, retention, garbage collection, and
deployment-version compatibility follow the
[Deployment, Compatibility, and Operability Contract](DEPLOYMENT_OPERABILITY.md).

## Core and document failures

When Herdr Core is unavailable, filesystem inspection remains possible. The
Coordinator cannot launch or send, infer a terminal conclusion, or advance a
Gate that depends on unresolved terminal facts.

With the Run lock held, a missing or stale document may be rebuilt only after a
fresh snapshot and full filesystem reconciliation. A document reporting a
newer or foreign owner epoch fences the current Coordinator. Repeated CAS
conflict after reread and reconciliation produces `human_required`.

No control document, event stream, screen content, Agent status, message, or
provider log can overwrite journal, accepted Artifact, Workspace, Git, test,
device, or teardown facts.

## Deferred policy

This contract does not choose:

- when a repair result cancels a concurrent sibling;
- the Bug Workflow's business repair and environment retry limits;
- concrete CLI output, prompts, or typed-resolution command syntax;
- remote multi-machine leasing;
- automatic branch or worktree provisioning;
- offline migration, archival, retention, or garbage collection.

Those decisions belong to their dependent concurrency, command-experience,
workspace-provider, and operability tickets.
