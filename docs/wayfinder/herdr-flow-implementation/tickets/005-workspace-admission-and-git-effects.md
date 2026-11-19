---
id: herdr-flow-impl-005
title: Implement Workspace admission, ownership, fingerprints, and Git effects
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

Enforce caller-owned Workspace safety from admission through exact local
commit without disturbing unrelated dirty work.

## Scope

- Resolve Workspace Set identities, HEAD, dirty baselines, applicable
  instructions, task ownership, role projections, generated/scratch/evidence
  roots, and sensitive paths.
- Implement candidate manifests and fingerprints over exact task-owned bytes,
  modes, renames, and symlinks.
- Implement drift checks before every source/Git effect.
- Implement prepared exact-path staging and one-local-commit reconciliation.
- Prohibit reset, stash, clean, checkout-based discard, broad staging, history
  rewriting, push, and PR operations.

## Acceptance

- Temporary-repository tests preserve unrelated staged, unstaged, and
  untracked changes byte-for-byte.
- Ownership expansion, HEAD drift, symlink escape, mode drift, unexpected
  generated writes, or ambiguous commit results fail closed.
- Commit adoption after a lost receipt proves exactly one matching local
  commit and rejects every ambiguous case.
- No actual Spatial Runtime or support repository is changed by tests.

## Resolution

Implemented the public `WorkspaceInspector`, `CandidateManifest`,
`WorkspaceSetInspector`, and `GitEffects` seams over real temporary Git
repositories. Workspace admission freezes repository identity, exact HEAD,
staged, unstaged, untracked, and ignored caller state; validates generated and
sensitive boundaries; and refuses symlink escape, case collision, ownership
overlap, HEAD drift, or external dirty-state drift. Generated writes now
require a pre-write approval bound to a durable reference and a matching
completion receipt, with every declared root and descendant revalidated before
digest traversal.

Task ownership begins from explicit repository-relative paths. Expansion is a
two-step, snapshot-bound operation whose approval cannot be replayed before or
after an intervening write. Workspace Sets pin the exact Spatial Runtime,
analysis-toolkit, and automation repository observations plus selected
instruction and Skill resources. Each role receives only its minimum path,
command, scratch, cache, and evidence projection; support drift fails closed,
and Tester projections retain the device-teardown obligation. No branch or
worktree is created automatically.

Candidate manifests use the versioned
`herdr-flow.candidate-manifest@1` contract and fingerprint only task-owned
source bytes, executable modes, explicit renames, and symlink target bytes.
They preserve typed add, modify, delete, rename, mode-change, and symlink
operations without absorbing unrelated caller or generated content.

Git commit effects are prepared against a temporary index and temporary object
directory, then persisted as immutable Run operation intent before any target
repository Git-object write. Execution uses literal exact-path staging, proves
the staged tree and candidate fingerprint, creates at most one local commit,
and records observations and receipts in the operation ledger. Recovery can
rehydrate the full frozen Workspace, ownership, candidate, generated receipt,
and commit intent through a new Coordinator owner epoch. It adopts only the
single exact child of the pinned base whose tree, message, files, fingerprint,
and index all match; partial staging, duplicate matches, and matching dangling
commits fail closed as ambiguous. Reset, stash, clean, checkout-based discard,
amend, rebase, history rewrite, push, and PR operations are never used.

Eleven ticket-specific T1 cases were added, bringing the acceptance catalog to
56 unique IDs and 56 unique importable selectors. The final component suite
ran 97 tests with two opt-in live T3 cases skipped by default. The locked
offline wheel installed and ran the full suite under Python 3.11 and 3.12.
All Workspace and Git-effect tests used temporary repositories; no Spatial
Runtime, support repository, caller branch, caller worktree, remote, device,
or default Core was changed.
