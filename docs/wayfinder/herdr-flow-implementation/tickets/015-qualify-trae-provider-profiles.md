---
id: herdr-flow-impl-015
title: Qualify exact TRAE Provider capability profiles
status: in_progress
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-013
  - herdr-flow-impl-014
---

## Objective

Run T4 against the exact deployed clean release and certify every enabled TRAE
role capability tuple.

## Scope

- Use an isolated Core, synthetic Git repository, Attempt root, exact TRAE
  executable/model/launcher/permission profiles, and real credentials.
- Verify delivery, OSC progress/turns, allowed operations, forbidden
  operations, block classification, reconnection, termination, and teardown.
- Produce immutable pass/fail certification records and validate freshness and
  invalidation selection through doctor.
- Keep Claude and all unmatched tuples uncertified.

## Acceptance

- Read-only, Developer, Tester, and Git-only Committer capability shapes each
  have a current exact record.
- A newer failure or any key change immediately prevents selection.
- Credentials, prompts, environment values, and auth stores do not enter
  records or support output.
- This ticket requires explicit operator readiness for real Provider/network
  use and never silently substitutes scripted evidence.
