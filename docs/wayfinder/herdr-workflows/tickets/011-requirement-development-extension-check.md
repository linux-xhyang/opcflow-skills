---
id: herdr-workflows-011
title: Check the model against a requirement-development workflow
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-003
  - herdr-workflows-004
  - herdr-workflows-005
  - herdr-workflows-006
  - herdr-workflows-008
---

## Question

Can the shared model express requirement confirmation, design, implementation,
review, test, repair, and local commit while reusing the Bug-flow roles and
gates where their semantics match; and which extension points must be present
without fully specifying that later workflow now?

## Verified shared-model fit and gaps

- The static Stage graph, immutable Input Set/Subject/Artifact provenance,
  typed human resolution, Workspace ownership, Validation Cohort, concurrent
  Review/Test barrier, feedback bundle, two-cycle repair budget, recovery, and
  local Commit already express the implementation half of requirement
  development.
- Developer, code Reviewer, Tester, and Committer roles and their permission
  shapes are reusable. Their workflow-specific Artifact payloads may add
  requirement/design traceability without changing candidate fingerprint or
  Commit semantics.
- Research success is only decision-ready evidence. It supplies no stakeholder
  approval and cannot automatically launch development.
- Clarification can reuse `provide-input`, but accepting authority for an exact
  Requirement Proposal needs an explicit immutable approval record; it must not
  be hidden inside chat or inferred from Agent output.
- Requirement confirmation and design require new workflow-specific Artifacts
  and read-only role/templates. They do not require a new scheduler node, Role
  registry, generic expression language, or Herdr Core change.
- The Bug repair loop is reusable only after an implementation candidate
  exists. Requirement or design changes are not code-repair findings and must
  not consume or masquerade as Repair Cycles.

## Decision tree: round 1

Accepted: Q115, Q116, and Q117 as recommended.

### Q115: minimal Requirement Development graph and reuse boundary

Recommended: validate one future static graph,
`confirm_requirement -> requirement_approval -> design -> design_review -> implement -> review + test -> commit`.
Requirement approval is a deterministic human gate, not an Agent Stage.
Confirmation may branch to structured clarification. Design Review must pass
before Developer receives task-owned write access. After an accepted
implementation candidate, reuse the Bug Workflow's exact candidate
fingerprint, concurrent Validation Cohort, Review/Test join, one Test
environment retry, combined feedback bundle, at most two automatic Developer
Repair Cycles, and local Commit gate. A failed Design Review enters
`human_required` in this extension check; automatic design-revision loops are
deferred rather than borrowing Bug Repair Cycles. Push, PR, merge, release,
deployment, and automatic worktree creation remain out of scope.

### Q116: explicit approval and immutable Requirement Baseline

Recommended: `confirm_requirement` produces an immutable
`requirement-proposal.json` with stable acceptance-criterion IDs. A ready
proposal enters `human_required` and can advance only through a typed
`approve-requirement` resolution bound to the blocking event, current state
digest, effective Input Set, proposal path, and proposal SHA-256. The
Coordinator—not an Agent—then creates immutable `requirement-approval.json`
and `requirement-baseline.json` records containing the exact approved proposal,
optional verified Research Result reference, approver identity when available,
approval time, Project/Workflow identities, and all digests. Approval cannot
edit fields, grant capabilities, waive a Gate, or approve a different digest;
changes use `provide-input`, a new confirmation Attempt, and a new approval.
The original and superseded proposals/approvals remain history. Any baseline
change after Design or implementation work starts invalidates every downstream
Artifact and enters `human_required`; automatic mid-Run requirement rebaseline
is deferred, with a new Run as the safe first-version path.

### Q117: requirement/design roles and Research handoff

Recommended: add future configuration-level `requirement-analyst` and
`designer` roles/templates with Analyzer-like read-only source access and only
Attempt/evidence output. A Research Result is optional input: the Coordinator
verifies its manifest and every referenced digest and exposes it as frozen
evidence, but the analyst must still produce a Requirement Proposal and a human
must still approve it. Missing evidence or a need for new research escalates;
the development Workflow never starts a nested Research Run or a child Agent.
After approval, Designer receives the immutable Requirement Baseline and
read-only target/context, while Developer, Reviewer, Tester, and Committer
reuse their existing capability profiles. Network or external tools remain
Stage-specific and off by default. No role may modify Research records,
approval records, instructions, support repositories, or global configuration.

## Decision tree: round 2

Accepted: Q118, Q119, and Q120 as recommended.

### Q118: Requirement Proposal content and confirmation Gate

Recommended: reserve `requirement-proposal.json` with outcomes
`ready_for_approval`, `clarification_required`, `insufficient_evidence`, and
`blocked`. It records the problem/context, goals and non-goals, supplied
stakeholders, observable behavior, stable uniquely identified acceptance
criteria, constraints, compatibility, performance/security/privacy/reliability
needs, migration/rollout expectations when applicable, dependencies, risks,
assumptions, open questions, verified Research Result/evidence references, and
an affected-scope/ownership proposal. Every acceptance criterion states what
observable result would satisfy it and the intended evidence or test class,
without embedding an implementation. The deterministic Gate validates schema,
identity, reference/digest closure, unique IDs, required coverage, and outcome;
it never decides whether prose is a good product choice. Ready enters the
explicit approval wait; clarification uses `provide-input`; insufficient or
blocked output enters `human_required`. Approval produces a
`requirement-baseline@1` subject digest that every downstream Artifact pins.

### Q119: Design, Design Review, and Development Baseline

Recommended: reserve `design.json` with outcomes `ready`,
`requirement_change_required`, `high_risk`, and `blocked`. A ready design maps
every acceptance-criterion ID to components/interfaces/data flows and planned
verification, records alternatives and decisions, exact intended source paths
or bounded ownership proposals, compatibility/migration/rollback,
observability, performance, security/privacy, failure handling, test strategy,
implementation sequence, risks, assumptions, and unresolved items. It may not
silently change the approved Requirement Baseline. Reserve
`design-review.json` with `passed`, `changes_required`, and `blocked`, using
structured blocking/warning/note findings against the exact Requirement
Baseline and Design digest. `requirement_change_required`, `high_risk`,
blocked, or failed review enters `human_required`; automatic design revision is
deferred. On pass, the Coordinator validates proposed task ownership against
the frozen Workspace and creates immutable `development-baseline.json` from
the Requirement Baseline/approval, Design/Review, Project/Workspace context,
base HEAD, ownership set, command/test plans, and all digests. Only then may
Developer start.

### Q120: implementation Artifact and Validation Cohort reuse

Recommended: reuse the Bug implementation/validation primitives but select
Workflow-specific schemas. A Requirement Change Artifact keeps outcomes
`implemented` and `blocked`, actual-diff verification, and code candidate
fingerprint, while additionally mapping each acceptance-criterion and relevant
design item to changed paths and development evidence. Code Review keeps the
existing outcomes/findings/Gate and adds requirement/design conformance
categories. Test keeps existing outcomes, environment retry, evidence, and
Gate while deriving required test sets from stable acceptance-criterion IDs.
Commit keeps exact-path staging, one local commit, Artifact references, and
fingerprint checks. The code candidate fingerprint remains a digest only of
task-owned source bytes/modes; it is not polluted with prose or requirement
metadata. Instead, the Validation Cohort separately pins the exact Requirement
Baseline, approval, Design, Design Review, Development Baseline, Input Set,
Project/Workspace, provider context, candidate fingerprint, and Artifact
digests. Review, Test, repair, and Commit must match both the code candidate and
this immutable development context.

## Decision tree: round 3

Accepted: Q121 and Q122 as recommended.

### Q121: automatic code-repair admission boundary

Recommended: reuse the exact two-cycle Bug repair mechanism only for findings
that are attributable to the current code candidate, can be fixed entirely
inside existing task-owned paths, and preserve the approved Requirement,
Design, Development Baseline, acceptance criteria, capabilities, and test plan.
The combined feedback bundle carries stable acceptance-criterion and Design
item IDs in addition to Review/Test source IDs. Developer repair dispositions
must mark every required code item fixed with changed paths and evidence; each
accepted repair creates a new code fingerprint and full new Validation Cohort.
A finding that requires requirement reinterpretation/change, new acceptance
criteria, Design change, high-risk architecture/API choice, ownership
expansion, new external authority, capability broadening, or test-plan
weakening produces `human_required` before Developer launch and consumes no
Repair Cycle. Developer cannot label those decisions as code fixes. The
existing environment retry, format repair, recovery counters, drain policy,
conversation-reuse checks, and cycle-one/cycle-two exhaustion semantics remain
unchanged.

### Q122: baseline drift, transitions, and reason taxonomy

Recommended: recheck the exact Requirement Approval/Baseline, Design/Review,
Development Baseline, Input Set, Project/Workspace, ownership, instructions,
Skills, provider context, HEAD, and candidate before every implementation,
Review, Test, repair, and Commit effect. Any mismatch invalidates the current
Validation Cohort; completed output remains evidence but cannot advance. A
Requirement or Design change after Development Baseline creation never
silently rebinds the candidate, resets repair counts, or reuses prior pass
results. Add stable reasons for `requirement_clarification_required`,
`requirement_insufficient_evidence`, `requirement_blocked`,
`requirement_approval_required`, `requirement_baseline_changed`,
`research_result_invalid`, `design_requirement_change_required`,
`design_high_risk`, `design_blocked`, `design_revision_required`,
`development_baseline_conflict`, `development_context_mismatch`, and
`implementation_traceability_mismatch`. Approval-request conflicts remain
stale/invalid control requests rather than forceable Gate outcomes. Existing
workspace, capability, provider, runtime, Review/Test fingerprint, repair, and
Commit reason codes retain their meanings. The safe first-version response to
post-approval Requirement/Design change is immutable escalation context and a
new Run, not automatic rebaseline within the old Run.

## Decision tree: round 4

Accepted: Q123 and Q124 as recommended.

### Q123: deterministic Requirement Development result

Recommended: after the local Commit Gate passes, the Coordinator creates
immutable `development-result.json` rather than asking an Agent to summarize
the Run. It pins Workflow/Project/Input Set identities; Research Result when
used; Requirement Proposal/Approval/Baseline; Design/Review; Development
Baseline; final candidate fingerprint and manifest; accepted Change,
Review/Test, repair bundles and dispositions, Commit Artifact and SHA; stable
acceptance-criterion coverage; retained warnings/notes; final Workspace state;
and every referenced digest. The Run succeeds only after this manifest is
durable and internally closed. It states that exactly one local commit was
created and makes no push, PR, merge, release, deployment, or requirement-value
claim. It contains references and digests rather than hidden chat or a new
Agent-authored interpretation.

### Q124: first-implementation seams versus deferred Workflow behavior

Recommended: in addition to the Research extension foundations, the first
Coordinator keeps these generic seams: typed exact-Artifact approval requests
with prepared intent/idempotent recovery; Coordinator-owned canonical approval
and baseline/result manifest builders; Workflow-specific schema/Gate/resolution
dispatch that fails unknown types; stable trace IDs and reference-closure
validation; a Validation Cohort that pins a versioned development-context
digest separately from the code candidate; and feedback/repair admission that
can carry upstream trace IDs and reject context-changing work. These seams are
tested without enabling a Requirement Development Workflow. Defer the actual
Workflow YAML, requirement/designer templates, full Schemas/prompts, Gate and
`approve-requirement` handlers, automatic Design revision, mid-Run Requirement
rebaseline, nested Research, remote branch/worktree provisioning, push/PR,
release/deployment, and cross-Run workflow chaining. No generic approval that
can bless arbitrary state, plugin engine, expression language, or Herdr Core
change is introduced; a future approval handler must name the exact Artifact
schema and permitted baseline builder.

## Decision tree: round 5

Accepted: Q125 as recommended.

### Q125: Requirement Development extension acceptance matrix

Recommended: extend the deterministic acceptance catalog before declaring the
shared model ready. T0/T1 cover Requirement Proposal criterion-ID uniqueness
and reference closure; exact proposal/event/state binding for approval;
stale/duplicate/conflicting approval, prepared-intent recovery, and immutable
Approval/Requirement/Development Baseline construction; Design-to-criterion,
test-plan, and ownership mapping; development-context canonicalization and
digest; independence of code fingerprint from requirement prose; context-drift
invalidation; and exact `development-result.json` closure. T2 scripted roles
cover both direct requirement input and a verified Research Result, structured
clarification, explicit approval/resume, Design/Review pass, implementation,
both concurrent Review/Test completion orders, environment retry, code repair,
two-cycle exhaustion, and one-local-commit success. Negative cases cover every
new reason code, invalid Research import, wrong/stale approval digest,
criterion gaps, requirement/design change, high-risk or blocked Design,
ownership conflict, context drift, implementation traceability mismatch,
Review/Test mismatch, non-code feedback rejected from Repair, and Commit/result
context mismatch. Tests assert no source write before Development Baseline, no
repair-budget consumption for Requirement/Design decisions, no child Agent or
nested Research, no automatic rebaseline/worktree, and no push/PR/deployment.
No new T3 case is required because no Core protocol changes. When the future
Workflow is enabled, distinct Requirement Analyst/Designer and reused role
profiles require T4 certification, and the exact Project/build/test/device
capabilities require T5 qualification; Spatial Runtime builds remain limited
to `just pack` and `just build_runtime`. A first implementation passes the
extension check only if these T0-T2 seam tests pass even though the future
Workflow configuration and handlers remain disabled.

## Resolution

The shared model can express requirement development by adding explicit
Requirement approval and Design/Development baselines before reusing the Bug
implementation, concurrent validation, repair, recovery, Workspace, and local
Commit semantics. Adopt the complete extension boundary in the
[Requirement Development Extension Contract](../../../herdr-flow/REQUIREMENT_DEVELOPMENT_EXTENSION.md).

The first Coordinator keeps generic exact-Artifact approval, canonical
baseline/result builders, trace/reference validation, and a separately digested
Development Context as tested seams. It does not enable the future Workflow,
roles, schemas, handlers, automatic design revision or rebaseline, nested
Research, remote worktrees, push/PR, release, or deployment.

T0-T2 scripted acceptance proves approval durability, requirement/design
traceability, context-bound validation and repair, and deterministic local
commit results without a real LLM. No new Core behavior means no added T3 case;
future enabled profiles and exact Project/build/test/device capabilities still
require T4/T5 qualification.
