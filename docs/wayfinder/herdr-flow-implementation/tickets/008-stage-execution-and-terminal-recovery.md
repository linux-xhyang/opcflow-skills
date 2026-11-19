---
id: herdr-flow-impl-008
title: Implement Stage execution and terminal lifecycle recovery
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-003
  - herdr-flow-impl-004
  - herdr-flow-impl-005
  - herdr-flow-impl-006
  - herdr-flow-impl-007
---

## Objective

Join durable operations, exact terminals, role launch, Workspace projections,
and Artifact acceptance into one recoverable Stage executor.

## Scope

- Implement launch intent/receipt, stable terminal labels/address binding,
  first-task delivery, status observation, wait/send, and Artifact collection.
- Reattach the same live terminal after observer or Coordinator loss.
- Distinguish timeout, provider block, exit, terminal loss, format failure,
  environment failure, and semantic outcome.
- Implement safe interrupt/kill only for explicit cancellation and mandatory
  teardown.
- Never treat Herdr `keep` or provider resume as the same live terminal.

## Acceptance

- T2 crash injection covers before/after launch, delivery, Artifact write,
  acceptance, and terminal completion.
- A live long build/test remains attached across wait timeouts and is never
  relaunched.
- Address/label conflict, missing side-effecting terminal, or uncertain
  outcome escalates without replay.
- Every role receives only its declared paths, context, capability, and
  coordinator address.

## Resolution

Implemented a workflow-neutral `StageExecutor` with four narrow public actions:
`start`, `observe`, `reconcile`, and `stop`. `StageAttemptSpec` freezes the
Workflow/Stage/Attempt identity, Artifact expectation, exact source and local
roots, resource pins, capabilities, coordinator address, and terminal binding
labels. It rejects any source root, local root, role, schema, subject, or Input
Set mismatch before launch.

Stage launch now admits the Attempt and persists separate, stable
`terminal_launch` and `initial_task_delivery` operations around their effects.
It launches one named template, requires both sent and non-false started facts,
and records the exact Core namespace/generation/identity, machine identity,
Provider session, address, name, template, parent, labels, and delivery facts
in immutable receipts. Missing or malformed delivery facts retain the created
terminal identity for exact recovery rather than collapsing into an addressless
failure. Certified Provider launches use a two-file bootstrap:
`terminal.run` receives only reserved context/digest paths; after Core returns
the exact address, the Coordinator atomically publishes a digest-bound
`LaunchContext`. The launcher waits only for that bounded publication and then
performs the existing certification and capability checks. No terminal address
is guessed and no first task is resent.

Observation and restart recovery are candidate-first even after Attempt
admission but before launch intent, after a launch effect with a missing
receipt, and after a receipted launch. Candidate JSON is read from one
no-follow single-link descriptor with a size bound, validated by the versioned
Artifact Registry, retained immutably, and accepted before terminal recovery.
Invalid or malformed candidates can cause exactly one structured send under
the distinct, durable `format_repair_feedback` action kind. Its intent binds the
rejected candidate digest, so an unchanged candidate remains repair-pending and
only a distinct, still-invalid rewrite exhausts the allowance. Otherwise
exact-terminal get/wait facts are journaled and timeout, running, provider
auth/permission/question block, exit, terminal loss, format failure,
environment failure, and semantic outcome remain distinct. A wait timeout
never launches, interrupts, or kills a terminal.

Recovery opens a fresh event subscription snapshot, trusts only a verified
receipt address on the same Core and execution identities, and rechecks the
full name/template/parent/label binding. A prepared launch without a receipt
never replays, even when terminal discovery is empty; matching label candidates
are discovery evidence only and both cases require resolution.
Analyzer/Reviewer loss proposes a new recovery Attempt, while side-effecting
role loss requires a human. Explicit cancellation first persists
`cancel_requested`; explicit cancellation and mandatory teardown are the only
terminal-stop authorities. Interrupt and kill have separate durable operation
IDs and receipts; a timed-out interrupt can never prove cancellation or
teardown, and mandatory recovery adopts a terminal that already finished
before considering kill.

Role authority remains least-privilege at the executable seam. Declared
generated directories are real Provider writable roots, while an automatic
Developer launch fails closed with
`provider_exact_path_enforcement_unavailable` when the Provider can grant only
directory-wide authority and cannot prove exact task-owned file enforcement.
Provider eligibility is evaluated only after durable accepted-Artifact and
candidate recovery. Reviewer task context includes its frozen Analysis/Change
Artifact references, subject digest, and exact change fingerprint. Durable
accepted Artifacts are revalidated against the current Stage expectation and
Input Set before adoption; obsolete Artifacts remain historical.

Thirty-six Stage-executor tests cover exact launch/reattach, Provider bootstrap,
delivery failure, crash windows before/after Attempt planning, launch, delivery,
completion, and Artifact acceptance, long-wait attachment, lifecycle
classification, durable format repair, fresh-snapshot reconciliation,
cancellation, and teardown recovery. A real isolated Core test additionally
proves observer socket loss, typed disconnect, fresh reconnect snapshot, later
event delivery, and complete teardown. The acceptance catalog contains 128
unique IDs with importable selectors. The complete component suite passed 176
tests with three opt-in Live-Core cases skipped; those reconnect and document
cases were also run explicitly against the isolated Core. The locked wheel
installed and regressed offline under Python 3.11 and 3.12. Cross-Stage
scheduling, concurrent Review/Test join, repair cohorts, and the complete Bug
loop remain owned by ticket 009.
