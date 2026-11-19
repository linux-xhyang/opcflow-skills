# Requirement Development Extension Contract

This contract proves that the thin `herdr-flow` model can express a future
requirement-development Workflow while reusing the Bug implementation,
validation, repair, recovery, Workspace, and local-commit semantics.

It consumes the
[Requirement Research Extension Contract](REQUIREMENT_RESEARCH_EXTENSION.md),
[Artifact and Gate contracts](BUG_CONTRACTS.md),
[Bug-loop contract](BUG_LOOP_CONCURRENCY.md),
[role and Provider policy](ROLE_PROVIDER_POLICY.md),
[Workspace safety contract](WORKSPACE_SAFETY.md),
[Run-state and recovery contract](RUN_STATE_RECOVERY.md),
[Coordinator CLI contract](COORDINATOR_RUNTIME_CLI.md), and
[verification contract](TEST_ACCEPTANCE.md).

The future Workflow YAML, role templates, complete JSON Schemas, prompts,
Requirement/Design Gates, and `approve-requirement` handler remain disabled.

## Extension verdict

The shared scheduler and domain model are sufficient. A future static graph is:

```text
confirm_requirement
  -> requirement_approval
  -> design
  -> design_review
  -> implement
  -> review + test
  -> commit
```

Requirement approval is a deterministic human gate, not an Agent Stage.
Design Review passes before any role receives source-write capability. After
implementation creates a code candidate, the Workflow reuses the Bug
Validation Cohort, Review/Test join, environment retry, feedback bundle,
two-cycle code-repair budget, and one-local-commit Gate.

A failed Design Review enters `human_required`. Requirement and Design
decisions never consume Bug Repair Cycles.

## Input and optional Research Result

The Run uses the workflow-neutral Input Set and subject model. It accepts:

- direct structured Requirement input; or
- direct input plus an explicit `research-result.json` reference.

The Coordinator verifies a Research Result manifest and every referenced
digest before admitting it. The imported package is frozen evidence, not
stakeholder approval, a Requirement Baseline, or authority to start
implementation.

Invalid imported research produces `research_result_invalid`. Missing evidence
or a need for new research enters `human_required`. The development Workflow
does not start a nested Research Run, share mutable Research state, or launch a
child Agent.

## Roles and capability reuse

Future configuration adds two logical roles:

- `requirement-analyst`;
- `designer`.

They use Analyzer-like read-only source capability and write only to their
Attempt/evidence roots. They cannot modify source, Git, imported research,
approval/baseline records, support repositories, instructions, or global
configuration.

After Design Review and Development Baseline creation:

- Developer reuses its task-owned source and generated-root capability;
- code Reviewer reuses read-only candidate inspection;
- Tester reuses controlled test/build/device capability;
- Committer reuses read-only Git approval; Coordinator-owned `GitEffects`
  performs exact-path staging and one local commit.

Network and external tools are Stage-specific and disabled by default. No role
may start a child Agent.

## Requirement Proposal

`requirement-proposal.json` has outcomes:

- `ready_for_approval`
- `clarification_required`
- `insufficient_evidence`
- `blocked`

Its payload records:

- problem and context;
- goals and non-goals;
- stakeholders supplied by input;
- observable behavior;
- stable, unique acceptance-criterion IDs;
- compatibility, performance, security, privacy, and reliability constraints;
- migration and rollout expectations when applicable;
- dependencies, risks, assumptions, and open questions;
- verified Research Result and evidence references;
- affected scope and proposed ownership.

Each acceptance criterion states the observable condition that satisfies it
and the expected evidence or test class. It does not prescribe an
implementation.

The deterministic Gate validates envelope/subject/Input Set identity, schema,
reference closure, digests, unique IDs, required coverage, and outcome. It
does not judge product value.

Transitions are:

| Outcome | Transition |
| --- | --- |
| `ready_for_approval` | `human_required` with `requirement_approval_required` |
| `clarification_required` | `human_required` with `requirement_clarification_required` |
| `insufficient_evidence` | `human_required` with `requirement_insufficient_evidence` |
| `blocked` | `human_required` with `requirement_blocked` |

Clarification uses the shared `provide-input` path, creates a new Input Set,
and re-enters confirmation as a new Attempt.

## Exact Requirement approval

A future `approve-requirement` typed resolution is bound to:

- blocking event and current state digest;
- effective Input Set schema and digest;
- exact Requirement Proposal path and SHA-256;
- Workflow and Project identities;
- permitted approval schema and baseline builder versions.

Approval input may approve or decline the exact proposal. It cannot edit the
proposal, approve another digest, grant capability, waive a Gate, or inject
new acceptance criteria. A requested change uses `provide-input`, a new
confirmation Attempt, and a new approval.

The Coordinator, not an Agent, creates immutable:

- `requirement-approval.json`;
- `requirement-baseline.json`.

The approval record contains the exact decision, proposal and Input Set
identity, optional verified Research Result, available authenticated actor
identity, approval time, blocking event, prior state digest, Workflow/Project
identity, handler/builder versions, and all referenced digests.

The Requirement Baseline canonicalizes the approved proposal, approval record,
Research reference when used, acceptance criteria, constraints, and input
identity. Its `requirement-baseline@1` subject digest is pinned by every
downstream Artifact.

Superseded proposals and approvals remain immutable history. After Design or
implementation begins, a changed Requirement Baseline invalidates every
downstream result and enters `human_required`. The safe first-version path is
a new Run, not automatic mid-Run rebaseline.

## Approval durability and recovery

An enabled exact-Artifact approval handler uses a prepared operation intent
that pins:

- resolution request identity;
- blocking event and state digest;
- Input Set and proposal identities;
- approval decision bytes;
- handler and baseline-builder versions;
- expected approval and baseline paths and bytes/digests.

Recovery adopts an effect only when all identities and bytes match the intent.
An exact duplicate is idempotent. A different second decision, proposal
digest, or stale event is rejected as a stale/invalid control request. No
conflict can force a Gate outcome. A separate explicit `resume` remains
required.

This is a constrained extension seam, not a generic API for blessing arbitrary
state. A future handler must name the exact Artifact schema and permitted
baseline builder.

## Design Artifact

`design.json` has outcomes:

- `ready`
- `requirement_change_required`
- `high_risk`
- `blocked`

A ready Design maps every acceptance-criterion ID to:

- components, interfaces, and data flows;
- planned verification;
- exact intended source paths or bounded ownership proposals.

It also records:

- alternatives and decisions;
- compatibility, migration, and rollback;
- observability, performance, security, and privacy;
- failure handling;
- test strategy and required test classes;
- implementation sequence;
- risks, assumptions, and unresolved items.

Design cannot silently change the Requirement Baseline. A requirement change,
high-risk decision, or blocked outcome enters `human_required`.

## Design Review

`design-review.json` has outcomes:

- `passed`
- `changes_required`
- `blocked`

It contains blocking, warning, and note findings against the exact Requirement
Baseline and Design digest. Review checks criterion coverage, internal
consistency, feasibility, compatibility, risk handling, testability, ownership
scope, and policy compliance.

`changes_required` produces `design_revision_required`. Automatic Design
revision is deferred and does not borrow a Bug Repair Cycle.

## Development Baseline

After Design Review passes, the Coordinator validates proposed ownership
against the frozen Workspace and creates immutable
`development-baseline.json`. Its canonical form pins:

- Input Set;
- Requirement Proposal, Approval, and Baseline;
- imported Research Result when used;
- Design and Design Review;
- Project Profile, effective binding, Workspace, instructions, and Skills;
- base HEAD;
- exact task-owned paths and generated/scratch/cache roots;
- command allowlists and build/test plans;
- provider/capability context;
- all schema, policy, and referenced content digests.

No Developer starts and no source write is permitted before this record is
durable and conflict-free.

The Development Baseline digest is separate from the code candidate
fingerprint. Requirement prose never changes the byte/mode fingerprint of an
identical candidate, while Validation Cohorts still bind both identities.

## Implementation and Artifact reuse

The future Workflow selects Requirement-specific payload schemas behind the
existing implementation Artifact/Gate semantics.

### Requirement Change Artifact

It retains `implemented` and `blocked`, actual-diff verification, owned-path
checks, and the Coordinator-computed candidate fingerprint. It additionally
maps:

- every acceptance-criterion ID;
- every relevant Design item;
- changed paths;
- development-stage verification evidence.

A missing or mismatched trace produces
`implementation_traceability_mismatch`.

### Code Review

It reuses `passed`, `changes_required`, and `blocked`, structured Findings, and
the exact candidate match. Finding categories include Requirement and Design
conformance while preserving normal correctness, safety, and maintainability
review.

### Test

It reuses `passed`, `code_failure`, `environment_failure`, `flaky`, and
`blocked`, including the one environment retry. Required test sets and evidence
map to stable acceptance-criterion IDs and the frozen Design test plan.

### Commit

It reuses exact-path staging, one local commit, parent/tree/file/fingerprint
verification, and Review/Test Artifact references. It additionally pins the
Development Baseline and accepted criterion coverage.

## Requirement Development Validation Cohort

The code candidate fingerprint remains a digest only of task-owned source
bytes, modes, operations, and fingerprint format version.

The Validation Cohort separately pins:

- Requirement Proposal, Approval, and Baseline;
- imported Research Result when used;
- Design and Design Review;
- Development Baseline;
- Input Set;
- Project/Workspace, ownership, instructions, and Skills;
- provider/capability context;
- candidate fingerprint and manifest;
- Change Artifact;
- Review and Test plans/schemas;
- all referenced digests.

Review, Test, repair, and Commit must match both the code candidate and the
versioned Development Context. A mismatch invalidates the Cohort; output
remains evidence but cannot advance.

## Automatic code-repair boundary

The Bug two-cycle repair mechanism is reused only when every required item:

- is attributable to the current code candidate;
- is fixable entirely inside existing task-owned paths;
- preserves Requirement, Design, Development Baseline, acceptance criteria,
  capabilities, and test plan.

The feedback bundle carries stable acceptance-criterion and Design item IDs in
addition to Review/Test source IDs. Developer repair dispositions mark each
required code item fixed with paths and evidence. Each accepted repair creates
a new code fingerprint and complete new Validation Cohort.

The following enter `human_required` before Developer launch and consume no
Repair Cycle:

- Requirement reinterpretation or change;
- new or changed acceptance criteria;
- Design change;
- high-risk architecture/API decision;
- ownership expansion;
- new external authority;
- capability broadening;
- test-plan weakening.

Environment retry, format repair, recovery, sibling drain, conversation reuse,
and cycle-one/cycle-two exhaustion retain the Bug semantics.

## Drift and reason taxonomy

Before every implementation, Review, Test, repair, and Commit effect, the
Coordinator rechecks the exact:

- Requirement Approval/Baseline;
- Design/Review;
- Development Baseline and Input Set;
- Project/Workspace, ownership, instructions, and Skills;
- provider context, HEAD, and candidate.

No mismatch silently rebinds a candidate, resets repair counts, or reuses pass
results.

Stable Requirement Development reason codes are:

- `requirement_clarification_required`
- `requirement_insufficient_evidence`
- `requirement_blocked`
- `requirement_approval_required`
- `requirement_baseline_changed`
- `research_result_invalid`
- `design_requirement_change_required`
- `design_high_risk`
- `design_blocked`
- `design_revision_required`
- `development_baseline_conflict`
- `development_context_mismatch`
- `implementation_traceability_mismatch`

Approval conflicts remain stale/invalid control requests. Existing Artifact,
Workspace, capability, Provider, runtime, Review/Test fingerprint, repair,
external-state, and Commit reason codes retain their meanings.

## Deterministic Development result

After Commit Gate success, the Coordinator creates immutable
`development-result.json` containing:

- Workflow, Project, and Input Set identities;
- Research Result when used;
- Requirement Proposal, Approval, and Baseline;
- Design and Design Review;
- Development Baseline;
- final candidate fingerprint and manifest;
- accepted Change, Review, and Test Artifacts;
- repair bundles and dispositions;
- Commit Artifact and commit SHA;
- acceptance-criterion coverage;
- warnings and notes;
- final Workspace state;
- all referenced paths and digests.

The Run succeeds only after the manifest is durable and its reference graph is
closed. It declares one local commit. It makes no push, PR, merge, release,
deployment, or product-value claim and contains no hidden chat or new
Agent-authored summary.

## Required first-implementation seams

In addition to the Research extension foundations, the first Coordinator keeps
these generic seams:

- typed exact-Artifact approval requests with prepared intent and idempotent
  recovery;
- Coordinator-owned canonical approval, baseline, and result manifest
  builders;
- Workflow-specific schema, Gate, and resolution dispatch that rejects unknown
  types;
- stable trace IDs and reference-closure validation;
- a Validation Cohort that pins a versioned Development Context separately
  from the code candidate;
- feedback and repair admission that carries upstream trace IDs and rejects
  context-changing work.

The seams are testable without enabling the future Workflow.

## Deferred Requirement Development implementation

The first implementation does not yet add:

- Requirement Development Workflow YAML;
- Requirement Analyst or Designer templates;
- complete Requirement/Design schemas and prompts;
- Requirement/Design Gate handlers;
- the `approve-requirement` handler;
- automatic Design revision;
- mid-Run Requirement rebaseline;
- nested Research;
- remote branch/worktree provisioning;
- push, PR, release, or deployment;
- automatic cross-Run Workflow chaining.

No generic arbitrary-state approval, plugin engine, expression language, or
Herdr Core modification is introduced.

## Extension acceptance

T0/T1 cases cover:

- acceptance-criterion ID uniqueness and reference closure;
- exact proposal/event/state binding for approval;
- stale, duplicate, and conflicting approval;
- approval prepared-intent recovery;
- immutable Approval, Requirement Baseline, and Development Baseline
  construction;
- Design-to-criterion, test-plan, and ownership mappings;
- Development Context canonicalization and digest;
- independence of code fingerprint from Requirement prose;
- context-drift invalidation;
- exact `development-result.json` closure.

T2 scripted roles cover:

- direct Requirement input and verified Research import;
- clarification, approval, and explicit resume;
- Design and Design Review pass;
- implementation and both Review/Test completion orders;
- environment retry;
- code repair and two-cycle exhaustion;
- one-local-commit success.

Negative cases cover every new reason code, invalid Research import, wrong or
stale approval digest, criterion gaps, Requirement/Design change, high-risk or
blocked Design, ownership conflict, context drift, implementation traceability
mismatch, Review/Test context mismatch, rejection of non-code feedback from
Repair, and Commit/result context mismatch.

Tests assert:

- no source write before Development Baseline;
- no Repair Cycle consumed by Requirement/Design decisions;
- no child Agent or nested Research;
- no automatic rebaseline, branch, or worktree;
- no push, PR, release, or deployment.

No T3 case is added because no Core protocol changes. When the future Workflow
is enabled, distinct Requirement Analyst/Designer and reused role profiles need
T4 certification. Exact Project/build/test/device capabilities need T5
qualification. Spatial Runtime builds remain limited to:

```text
just pack
just build_runtime
```

The first implementation passes this extension check only when these T0-T2
seam tests pass while the future Workflow and handlers remain disabled.
