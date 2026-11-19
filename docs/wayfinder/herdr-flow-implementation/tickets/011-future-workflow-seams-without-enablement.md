---
id: herdr-flow-impl-011
title: Implement and test future Workflow seams without enabling them
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-007
  - herdr-flow-impl-009
  - herdr-flow-impl-010
---

## Objective

Prove the shared implementation remains extensible for Requirement Research
and Requirement Development without shipping either Workflow.

## Scope

- Implement workflow-neutral Input Set supplements and effective-input digest.
- Implement structured clarification through `provide-input`.
- Implement schema-identified subjects, exact-Artifact approval request
  plumbing, canonical baseline/result builder interfaces, reference closure,
  trace IDs, and separate Development Context digest.
- Implement feedback admission capable of rejecting upstream context changes.
- Add T0-T2 fixtures specified by both extension contracts.

## Acceptance

- Research and Development extension seam matrices pass deterministically.
- No Requirement Workflow YAML, role template, full business schema, approval
  handler, design loop, nested Research, or automatic rebaseline is enabled.
- The Bug Workflow behavior and candidate fingerprint are unchanged by the
  added seams.
- Unknown approval/subject/schema types fail closed.

## Resolution

Implemented a workflow-neutral shared-contract layer without registering or
enabling either future Workflow. `InputSet` now owns the canonical ordered
request/supplement representation and the existing Run store delegates to it,
preserving the Bug digest bytes and order sensitivity. Versioned subject
registries, immutable content and Artifact references, closed provenance
graphs, and order-stable trace IDs provide the non-Git identity seams while
unknown subjects, missing or mismatched references, cycles, unreachable
nodes, and direct non-canonical graph construction fail closed.

Added constrained exact-Artifact approval values and Coordinator-owned
approval/baseline/result builder dispatch. Approval requests bind the Run,
blocking event and state, Input Set, exact Artifact schema/path/digest,
Workflow, Project, approval schema, and permitted builder versions. Prepared
approval intents pin decision and expected output records and accept only
byte-identical idempotent recovery. No approval control handler is registered:
both the reserved `approve-requirement` name and arbitrary approval types are
rejected by the enabled control boundary.

Added a canonical Development Context distinct from the code candidate, plus
a Validation binding that pins both. Trace-aware feedback admission accepts
only code-attributable work inside frozen owned paths; Requirement,
acceptance-criterion, Design, high-risk, ownership, capability, test-plan,
external-authority, and context changes escalate before Developer launch and
consume no Repair Cycle. The existing structured `provide-input` path now has
explicit acceptance coverage for exact schema/question/event binding,
idempotency, crash adoption, unauthorized or malformed responses, explicit
resume, and stale downstream Artifact invalidation.

Checked-in Research and Development seam matrices exercise strict Fake-Core
scripted outputs, all extension reason branches, both successful Research
outcomes, both Review/Test completion orders, canonical result builders, and
closed result provenance. They assert no source write, child Agent, nested
Research, automatic rebaseline, branch/worktree, push, PR, release, or
deployment. The enabled Bug Artifact registry still contains only its eight
schema families, and configuration/source audits found no Requirement
Workflow, role, template, Gate, or approval handler.

The acceptance catalog now contains 210 unique cases with loadable selectors.
The final tree discovers 286 tests: all 285 non-wheel tests pass with the three
opt-in Live-Core cases skipped. The locked wheel installs offline and reruns
its expanded suite, including the new shared contracts, control, and scripted
seam matrices, under Python 3.11 and 3.12. Compilation, whitespace checks, and
the no-enablement audit pass.
