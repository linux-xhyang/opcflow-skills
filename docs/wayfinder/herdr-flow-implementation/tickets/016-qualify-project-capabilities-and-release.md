---
id: herdr-flow-impl-016
title: Qualify Project capabilities and finalize the local release
status: open
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee:
blocked_by:
  - herdr-flow-impl-014
  - herdr-flow-impl-015
---

## Objective

Run exact T5 qualifications required by the selected Spatial Runtime profile,
then issue the final deployment-acceptance manifest and operator handoff.

## Scope

- Run structural checks for target, analysis-toolkit, and PUI automation
  repositories and their applicable instructions/Skills.
- On an explicitly prepared caller workspace, qualify only selected build
  capabilities using `just pack` and/or `just build_runtime`.
- When a device capability is selected and prerequisites exist, qualify the
  PUI TaskManager plan/claim/lease/writeback and full restore protocol on a
  dedicated safe fixture.
- Generate the exact acceptance manifest and verify start/resume/doctor against
  the deployed clean release without performing a production task.
- Document unsupported or not-applicable capabilities without relabeling them
  as passes.

## Acceptance

- No repository build skill or alternate Spatial Runtime build command runs.
- No automatic worktree is created; no pre-existing change is reset, cleaned,
  stashed, reverted, staged, or committed.
- Device qualification forbids `--keep-device`, `pm clear`, reboot, broad
  deletion, and unverified mutations; teardown equality is mandatory.
- Missing helper, credential, device, or capability evidence fails that exact
  profile closed rather than blocking unrelated merge acceptance.
- The final manifest names every source, release, Core, Provider, Project,
  capability, qualification, and digest used for the local release claim.

## 2026-11-24 structural T5 implementation and first qualification

The previously deployed release had Project resolution and T5 contracts but no
Project qualification runner, immutable store, selection doctor, or deployment
qualification manifest. A TDD vertical slice added the public
`doctor projects` seam and proved the following behavior through the CLI:

- `--qualify structural` admits and fingerprints the exact three-repository
  Workspace Set without running build, test, TaskManager, or device commands;
- one canonical content-addressed record is written mode `0400` with one hard
  link, and a later doctor selects it without writing a second record;
- the key binds the effective Project, Workspace Set, runner, acceptance
  catalog, host, and policy identities;
- structural is required, while the two declared build capabilities and the
  PUI-managed device capability are explicitly `not_applicable` when not
  selected;
- selecting `pack` with no exact build record fails as
  `project_build_not_certified` without executing `just pack`;
- selecting the PUI device capability with an empty local selector fails as
  `project_device_selector_missing` without device discovery or mutation.

The missing machine-local binding was installed at
`~/.config/herdr-flow/projects/spatial-runtime.local.yaml` with only the three
approved absolute repository paths; scratch roots and device selectors remain
empty. One source-run structural T5 then completed in 180.74 seconds with
`status=ready`, key digest
`sha256:5e7ed8db66c615972a4cc676ee70c270875dff3e3004c2139d7799fc2d9d5744`,
and record digest
`sha256:23ccaa5d0b895994484f05090438f11eef62539b3b219cce907d8e917ad76802`.
The payload digest matches its filename and the file is mode `0400` with one
hard link. No repository status changed.

That first record intentionally becomes stale when the T5 runner changes later
in this ticket. The final deployed runner must receive a fresh structural
qualification before closure. No build capability is selected because the
current target is a caller-owned dirty checkout with no declared generated
output roots; no device capability is selected because the local binding has
no device selector. Neither condition is relabeled as a pass.

The implementation also adds a separately verifiable
`herdr-flow.deployment-qualification-manifest@1` module. It combines the merge
manifest, clean release, Core, readiness, coherent five-role T4 catalog, exact
Project T5 catalog, and explicit `not_applicable` capabilities. Ticket 016
remains open until review, formal acceptance, clean deployment, a fresh
installed-run structural T5, and publication of that final handoff.

## 2026-11-24 review fixes and source acceptance

The first dual-axis review found fail-open seams in both T5 record selection
and the final handoff. The implementation now rejects undeclared build/device
selections before an attempt, strictly reconstructs Project keys and records,
checks key/timestamp/catalog/host/fact consistency, retains admission failures,
and lets a newer failure revoke an older pass. The handoff now recomputes the
source-revision match, Core/readiness/T4 identity match, five distinct passing
role records, Project structural presence, capability semantics, and catalog
counts. Empty capabilities, duplicated T4 records, failed profiles, and
re-hashed inconsistent decisions cannot qualify.

Source validation after these changes completed without retry:

- the affected qualification suites passed 39 tests;
- the full repository suite passed 386 tests with only the three live-T3 tests
  skipped in its default environment; the locked wheel installed and ran its
  installed regression on Python 3.11 and 3.12;
- formal T0 passed 74/74, T1 passed 150/150 selectors, T2 passed 55/55, and the
  isolated live-Core T3 passed 3/3 with no failures, errors, skips, expected
  failures, or unexpected successes;
- after implementation commit
  `ac715eec8e072e1b3f3972e79f13141ada1ffc7b`, the formal acceptance manifest
  was regenerated without retry with digest
  `sha256:b0793065d462f732a08771f1b9b8bb1c898366d0d62528ebc1bf153fa56e0826`
  and input digest
  `sha256:84542587f3f5d900965d6e2eec6c210a9680b7645e15efadf1a6defe0b4b81b6`;
- the final standalone locked-wheel acceptance also passed on Python 3.11 and
  3.12 in 741.117 seconds.

Ticket 016 remains open at this point: a clean committed release, deployed-run
structural T5, and final deployment handoff still have to be produced. Build
and device capabilities remain unselected and must stay `not_applicable`; no
Spatial Runtime build, TaskManager action, or device mutation has run.
