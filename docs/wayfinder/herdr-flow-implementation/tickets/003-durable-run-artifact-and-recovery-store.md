---
id: herdr-flow-impl-003
title: Implement durable Run, Artifact, journal, and recovery storage
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-001
---

## Objective

Make filesystem state authoritative and crash-safe before any real terminal or
Workspace effect can run.

## Scope

- Implement Run layout, immutable admission/Input Set, Attempts, Artifact
  candidates/acceptance, state snapshots, append-only journal, operations,
  receipts, control inbox, locks, and owner epochs.
- Implement atomic write/rename/fsync boundaries and digest/reference closure.
- Implement prepared-effect reconciliation and idempotency records.
- Implement read-only inspect/export for incompatible or corrupt state.
- Implement Herdr-document projection interfaces as an adapter seam, not as
  business truth.

## Acceptance

- Fault injection at every write boundary proves replay or a stable
  inspection-only failure without partial acceptance.
- Locks fence concurrent owners; stale control requests and receipts cannot
  mutate newer state.
- Immutable files cannot be silently replaced, and journal replay produces the
  same canonical state.
- Tests use temporary roots only and leave no process, lock, or user-state
  residue.

## Resolution

Implemented the crash-safe filesystem authority behind the confirmed
`RunStore.create/inspect/export`, `RunStore.mutate`, typed durable-record, and
`DocumentProjectionStore` seams. Admission writes immutable request and pinned
Run-context records, a digest-chained initial journal event, a canonical
effective Input Set identity, and a replaceable materialized state view beneath
a private state root outside all Project Workspaces.

Owner sessions use a non-blocking machine-local advisory lock, a journaled
monotonic owner epoch, expected state sequence, and state digest to fence every
mutation. Journal replay validates contiguous sequences, previous-record and
self digests, owner-epoch transitions, confined immutable references, and exact
referenced-file digests. Missing or stale `state.json` is rebuilt only while
locked; incompatible, malformed, altered, or discontinuous authority remains
readable/exportable but inspection-only.

The store now persists ordered Input supplements and their derived Input Set,
immutable Attempt admission, retained Artifact candidates and immutable
acceptance, prepared operation intents, observations and terminal receipts,
and caller-created control requests with owner-journaled dispositions. Orphaned
same-content intents are adoptable after an interrupted publish; missing
receipts remain unknown outcomes. Malformed and stale control requests produce
immutable rejected results without changing business phase.

Immutable JSON uses same-filesystem, no-replace atomic publication after file
sync and before parent-directory sync; replaceable state uses atomic replace
with the same durability boundaries. Deterministic fault injection at temp
creation, file sync, publication, and parent sync proved journal, state-cache,
and prepared-intent recovery without partial acceptance or temp residue.

The Herdr document boundary is a compact snapshot-derived
`herdr-flow-control@1` value behind a `get`/compare-and-swap Protocol. It has no
API capable of turning projection data into filesystem business truth, and no
real Core adapter is introduced by this ticket.

Fifteen ticket-specific T0/T1 cases were added, bringing the acceptance catalog
to 38 unique importable selectors. The final 49-test foundation,
configuration, and durable-store suite passed from the locked offline wheel
under Python 3.11.14 and 3.12.11 with PyYAML 6.0.3. Black, JSON validation, and
patch whitespace checks passed. All filesystem tests used temporary roots; no
Core, Provider, Project repository, build, device, user Run state, branch,
worktree, commit, push, or PR was touched.
