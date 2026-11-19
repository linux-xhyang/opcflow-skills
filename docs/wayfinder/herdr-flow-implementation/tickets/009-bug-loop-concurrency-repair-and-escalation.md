---
id: herdr-flow-impl-009
title: Implement the Bug validation, repair, and escalation loop
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-008
---

## Objective

Execute the complete Analysis to Fix to concurrent Review/Test to bounded
repair barrier deterministically.

## Scope

- Freeze Validation Cohorts and launch Review/Test only from one exact
  candidate and development context.
- Join both sibling outcomes independent of completion order.
- Implement one Test environment retry, combined feedback, Developer repair
  disposition, two Repair Cycles, and new full validation per candidate.
- Implement escalation drain, reason taxonomy, immutable escalation package,
  and commit readiness.
- Reuse a Developer conversation only when every contract condition remains
  exact; otherwise launch a new Attempt.

## Acceptance

- T2 covers both sibling orders, mixed outcomes, environment retry, format
  repair, code repair, blocked roles, crash/recovery, cancellation, and repair
  exhaustion.
- Findings never cross candidate or context fingerprints.
- Non-code, ownership-expanding, high-risk, or ambiguous feedback enters
  `human_required` without consuming a Repair Cycle.
- No sibling is abandoned and no Agent decides the join result.

## Resolution

Implemented a filesystem-authoritative `BugLoopCoordinator` and pure
`BugLoopPlanner` for the complete bounded Bug validation loop. A frozen
Validation Cohort binds the accepted Change or Repair Change Artifact, exact
candidate fingerprint, Workspace Set, Project Profile, ownership, plans,
schemas, Provider context, and repair cycle. Review and Test are launched from
fresh live reconciliation through separate launch and first-delivery
operations, and their accepted Artifacts join deterministically independent of
completion order. Every acceptance rechecks the current Workspace, candidate,
Attempt, Cohort, context, and immutable Artifact provenance.

The Test path admits exactly one environment retry as a new Attempt. Sibling
selection, teardown, cancellation, and escalation bind the durable retry
`next_attempt`; an older disposition can never certify the current retry.
Mandatory teardown binds its receipts to the exact Cohort, role, Attempt,
candidate, context, and terminal address. Tester external state has an
independent reconciliation receipt for processes, leases, devices, and
generated outputs. Partial-launch and escalation drain are best-effort across
all observed siblings, including recovery from a prepared interrupt whose
terminal probe fails, so one ambiguous teardown cannot silently abandon
another terminal.

Mixed Review/Test feedback becomes one canonical, deduplicated, stably ordered
bundle. Automatic repair repeats live Workspace, Provider, scope, risk, and
authority admission immediately before any effect, persists failed admission
evidence, and consumes a Repair Cycle only after an immutable repair task is
durably launched and delivered. Developer conversation reuse requires exact
Core/session/provider/certification/workspace/scope/idle facts and the send
must advance exactly one turn. Delivery intents bind the canonical task path,
record digest, and content digest; a crash after send but before receipt fails
closed before fresh reconciliation, so it neither resends nor falls back to a
new terminal. Every Repair Change resolves all required items with owned-path
evidence and produces a new candidate and full Validation Cohort. Remaining
feedback after cycle two creates an immutable escalation and never starts a
third Developer effect.

Cancellation, blocked roles, escalation, and commit readiness now depend only
on durable Run evidence. Commit readiness rechecks the latest passing Cohort,
current Git and Workspace Set, exact candidate, sibling outcomes, teardown,
and restored external state. No branch, worktree, remote effect, Core change,
or automatic commit was introduced.

Thirty-three Ticket 009 tests cover both sibling orders, mixed outcomes,
environment retry, fresh context checks, format-repaired Artifacts, code
repair, exact conversation reuse, crash boundaries, partial-launch drain,
blocked roles, cancellation, cross-Attempt receipt rejection, two-cycle
exhaustion, escalation, and commit readiness. The acceptance catalog contains
161 unique IDs with importable selectors, including Strict Fake-Core T2 cases
backed by real temporary Git workspaces. Independent Spec and Standards reviews
reported no P0/P1 findings. The complete suite passed 210 tests with the three
opt-in Live-Core cases skipped, and the locked wheel installed and reran the
same suite offline under Python 3.11 and 3.12.
