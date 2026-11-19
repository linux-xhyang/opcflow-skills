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
