---
id: herdr-flow-impl-007
title: Implement Workflow parsing, deterministic Gates, and Bug schemas
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-002
  - herdr-flow-impl-003
---

## Objective

Implement the versioned static graph and Artifact/Gate semantics without a
general expression language or Agent-authored transitions.

## Scope

- Parse strict Workflow YAML stages, roles/templates, schemas, built-in Gates,
  transitions, concurrency readiness, counters, and escalation targets.
- Implement workflow-neutral common Artifact envelope and Bug Analysis,
  Change, Review, Test, Commit, repair, feedback, and result schemas.
- Implement candidate validation, immutable acceptance, one bounded format
  repair, deterministic Gate truth tables, and stable reason codes.
- Reject unknown Workflow primitives, schemas, Gates, versions, and fields.

## Acceptance

- T0 property/table tests cover every Gate outcome and transition.
- Semantic content is never inferred from chat, terminal status, timeout, or
  `hc send`.
- Schema major/minor admission and reference/digest closure match the frozen
  Run context.
- The implementation exposes versioned dispatch seams but enables only the Bug
  Workflow.

## Resolution

Implemented the exact `bug-fix@1.0.0` static graph through the public
`WorkflowDefinition.parse`, `ready_stages`, and `transition` seams. Parsing is
strict over fields, versions, Stage/concurrency identities, reference closure,
initial reachability, member-only joins, all-members-ready barriers, bounded
cycles, escalation targets, and the frozen Gate-to-Artifact-schema-to-result
contract. No expression language or Agent-authored transition is accepted.

Added a workflow-neutral common Artifact envelope with independently
registered subject validators. The enabled registry contains only
`bug-candidate@1` and the eight pinned Bug families: Analysis, Change, Review,
Test, Commit, Repair Change, Feedback Bundle, and Bug Result. Validation binds
the exact Run/Input Set/upstream/subject context; verifies strict payload and
outcome coherence; confines evidence through no-follow directory/file
descriptors before checking bytes and SHA-256; binds typed Artifact references;
and returns deeply immutable acceptance or one bounded format-repair decision.
Feedback items retain typed sources and normalized canonical IDs, deterministic
ordering, and a canonical bundle digest.

Added pure `GateEvaluator` tables for all five Stages and the Validation join.
Only Registry-accepted Artifacts, independent facts, and frozen format,
environment, and repair counters are admitted. Fingerprint mismatch, blocking
Findings, Test classifications, retry exhaustion, repair exhaustion, Commit
facts, and stable human-required reasons are deterministic; terminal state,
chat, timeout, process exit, and `hc send` are rejected inputs.

Nineteen ticket-specific T0/T1 tests and acceptance entries were added. The
catalog now contains 96 unique IDs and 96 unique importable selectors. The
final focused suite passed 19/19, the complete component suite passed under the
source tree with two opt-in Live-Core cases skipped, and the locked wheel was
installed offline and regressed under Python 3.11 and 3.12. Stage execution,
concurrent lifecycle/persistence, portable production configuration, and
future Workflow enablement remain owned by tickets 008, 009, 012, and 011.
