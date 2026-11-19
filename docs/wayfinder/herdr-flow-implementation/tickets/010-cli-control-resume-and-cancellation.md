---
id: herdr-flow-impl-010
title: Implement CLI, control inbox, resume, resolution, and cancellation
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-003
  - herdr-flow-impl-004
  - herdr-flow-impl-008
  - herdr-flow-impl-009
---

## Objective

Expose the foreground single-Run Coordinator with stable human/JSON behavior
and explicit durable controls.

## Scope

- Implement start, status, inspect, resume, stop semantics, cancel,
  provide-input, typed resolution, doctor, diagnose, and agent launch command
  routing.
- Implement durable control inbox compare-and-swap, owner fencing, request
  acknowledgement, and stale/conflicting request rejection.
- Implement full resume ordering across journal, document CAS, fresh Core
  snapshot, terminals, Workspace, effects, Artifacts, and teardown.
- Implement signal behavior and the stable exit-code table.

## Acceptance

- JSON/JSONL stdout is versioned and contains no human commentary; diagnostics
  use stderr.
- Status/inspect are read-only even for failed, incompatible, or corrupt Runs.
- Stop never means cancel; cancellation never skips teardown.
- Resume never automatically leaves `human_required` and never blindly
  relaunches or replays an effect.

## Resolution

Implemented the versioned foreground Coordinator and command boundary for
`start`, `status`, `inspect`, `diagnose`, `resume`, `cancel`, typed `resolve`,
provider doctor, and Agent launch routing. Public `start` fails readiness
without the portable configuration reserved for later installation tickets;
read-only commands report durable state, corruption, freshness, verified
Attempt/operation evidence, and Artifact-type plus Stage filters without
acquiring Run ownership. Human output distinguishes Coordinator stop from Run
cancellation, while JSON and JSONL stdout remain versioned and diagnostics stay
on stderr. Every process failure maps to the stable exit table, including
durable-state failures at `23` and unexpected internal failures at `70`.

Control commands publish immutable state-digest-bound inbox requests. The
owner verifies request identity, payload shape, evaluated state, disposition,
and result bytes before journaling, and safely adopts a result across the
result-publication crash gap. Cancel wait follows the exact accepted request
through its later `cancel_requested` event to either `cancelled` or a new
post-request blocker; it cannot mistake an older `human_required` phase for
completion. `provide-input` binds the clarification schema and question IDs to
one immutable supplement. Plain resume never clears `human_required`, and
`abort` enters the normal cancellation path.

Foreground resume now opens and replays filesystem truth before ownership,
runs the full ordered `RunRecovery`, persists its report, and only then enables
the driver through a revocable effect guard. Terminal Runs return idempotently
without acquiring a new owner. A first signal records resume-required without
requesting cancellation; a second signal exits through the same stable class.
Cancellation preserves `cancel_requested` and reaches `cancelled` only after
terminal and teardown reconciliation proves controlled activity is `none` or
`stopped`; historical Attempts or uncertain cleanup remain
`human_required`.

Typed retry resolutions require exact recovery evidence that the prior effect
is absent or cleaned, use the blocker-frozen next Attempt, require a fresh
terminal and Provider session when one was previously bound, and persist one
idempotent resolution-application receipt before driver advancement.
`replace-provider` additionally selects a fresh passed certification by exact
key digest, matches the frozen provider/model/permission-profile tuple, and
pins certification provenance on the new Attempt. Certification records now
publish from a same-filesystem synced temporary file, atomically rename, fsync
the parent directory, and repeat that parent sync when adopting a visible
post-publish record after a crash.

Eighty-one Ticket 010 focused tests cover CLI modes and stable exits, immutable
control crash gaps, exact cancel waiting, recovery and signal ordering,
cancellation teardown, typed input/retry/provider resolution, terminal resume,
and certification fault boundaries. The acceptance catalog contains 196
unique IDs with importable selectors. Independent Spec and Standards reviews
reported no P0/P1 findings. Final discovery covered 275 tests: every enabled
test passed, the three opt-in Live-Core cases remained skipped, and the locked
wheel installed offline and reran the suite under Python 3.11 and 3.12.
