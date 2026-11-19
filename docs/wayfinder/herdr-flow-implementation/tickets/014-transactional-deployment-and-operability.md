---
id: herdr-flow-impl-014
title: Implement transactional deployment, rollback, and operability
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-003
  - herdr-flow-impl-006
  - herdr-flow-impl-010
  - herdr-flow-impl-012
  - herdr-flow-impl-013
---

## Objective

Replace blind Herdr-template copying with the immutable release transaction,
managed-file ownership, rollback, recovery, and diagnostics contract.

## Scope

- Build offline wheel/venv releases and compatibility manifests under the
  versioned per-user layout.
- Implement deployment lock/journal/receipt, managed-template backups and
  conflict detection, switch-`current`-last activation, rollback, interrupted
  recovery, retention/GC eligibility, and dry-run preflight.
- Extend doctor/diagnose/support-bundle behavior with strict redaction.
- Preserve existing skills, mods, and key-merge deployment as separately
  reported subsystems.
- Add fault-injected temporary-home/filesystem tests for every effect boundary.

## Acceptance

- No test writes actual `~/.config`, `~/.local`, default Core state, Run state,
  Project repositories, credentials, or devices.
- User-edited/unowned templates and local overrides are never overwritten.
- Every crash boundary is idempotently complete, rollback-safe, or exits 23
  with exact inspection/recovery guidance.
- Dirty development releases are distinct and cannot claim clean
  certification or unattended activation.

## Resolution

Implemented a single deep deployment boundary in `DeploymentManager` and
exposed it through `herdr-flow deploy` plus the human-facing
`deploy-herdr.sh`. Preflight now resolves and validates the complete per-user
layout, supported darwin/arm64 and Python 3.11/3.12 envelope, ownership and
mode requirements, symlink containment, Git input identity, acceptance
manifest, managed-template ownership, and abandoned transactions before any
write. A dirty checkout is rejected unless `--allow-dirty` creates a distinct
development release identity; such a release cannot be an unattended rollback
target. Dry-run executes this production preflight seam and leaves no lock,
journal, backup, release, template, or HOME residue.

Added the offline `uv` wheel/venv builder, canonical compatibility and
installed-release metadata, per-file release integrity inventory, immutable
release sealing, durable advisory lock, intent-before-effect journal, exact
backups, atomic managed-template installation, and switch-`current`-last
activation. Removed the blind `config/herdr-core` directory copy. Templates
are now changed only when absent or byte-equal to the active receipt's
installed digest; unowned collisions and intervening user edits fail closed.
Mods, layouts, key merge, and program merge remain separately reported app
subsystems and cannot hide a failed release activation.

Implemented exact retained-receipt rollback and digest-based interrupted
transaction recovery. Pre-activation crashes reconcile only operation-owned
staging/effects before retry. Post-activation crashes return exit 23 and
require the operator to choose idempotent `recover --complete` or
`recover --rollback`; corrupt journals, missing backups, ambiguous ownership,
and unexpected content are inspection-only. Deployment operations never take
a Run lock or read, restart, migrate, or mutate Core state, terminals, Run
state, Project workspaces, local overrides, credentials, or devices.

Added read-only deployment doctor and diagnose output, allowlisted support
bundles, and content-addressed dry-run-first garbage collection. Support
bundles contain only `deployment-doctor.json`, `manifest.json`, and
`receipts.json`; backup bodies, Artifact bodies, secrets, and host paths are
excluded. GC can remove only the releases bound by the exact published plan
digest and preserves current, receipt-referenced, and incomplete-transaction
releases. Public deployment exits are stable at 0, 2, 4, 10, 23, and 70.

Added 18 focused deployment tests plus wrapper-script, version metadata, wheel
installation, and acceptance-catalog coverage. Every published effect boundary
has fault-injected temporary-filesystem evidence, including live-lock refusal,
corrupt-journal handling, both recovery choices, exact rollback, user-edit
protection, integrity drift, redaction, and GC plan binding. All deployment
tests use temporary HOME/XDG roots and scripted inputs; none touch the default
Core, Run state, Project repositories, credentials, devices, or network.

The final exact acceptance manifest closes 239 cases over 236 distinct public
selectors: T0 accepted 60/60, T1 accepted 122/122 selectors across 123 cases,
T2 accepted 53/53, and T3 accepted 3/3, with zero failure, error, skip, or
expected failure. Its manifest digest is
`sha256:f3897695e12066afaec1d69f79e1997d799b8a4ca7ed47729b1b9a67f657fb6b`
and its current input digest is
`sha256:3b84b309c8c1e8b1013f2bff99a6c535808d3021208875221c41c747be6a4dd4`.
The Python 3.11/3.12 locked wheel installation acceptance passed offline. A
final non-wheel discovery, including isolated Live T3 and the offline builder,
ran 322 tests once in 895.055 seconds and passed. Python compilation, 42 JSON
documents, shell syntax, real-checkout dry-run zero-residue behavior, and
manifest/current-input equality also passed. No branch, worktree, commit,
push, PR, Ticket 015, or Ticket 016 work was created.
