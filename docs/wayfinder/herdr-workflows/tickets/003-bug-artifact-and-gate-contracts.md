---
id: herdr-workflows-003
title: Define Bug inputs, Artifacts, and gate contracts
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-001
---

## Question

What minimum input and versioned Artifact contracts must analysis, fix, review,
test, and commit produce, and which schema-valid facts make each gate pass,
return to fix, retry an environment operation, or escalate to a human?

## Resolution

Adopt the versioned input, common envelope, Analysis, Change, Review, Test, and
Commit contracts in
[Bug Workflow Input, Artifact, and Gate Contracts](../../../herdr-flow/BUG_CONTRACTS.md).

Review and Test bind to a Coordinator-computed change fingerprint. Gates are
deterministic, treat messages and process state only as lifecycle signals, and
produce explicit advance, repair, retry, or human-required outcomes. A role
gets one schema-format repair turn per business Attempt; a second invalid
candidate requires a human. Schema versions are pinned for the life of a Run,
and large evidence is stored by relative path, byte count, and SHA-256.


