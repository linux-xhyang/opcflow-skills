---
id: herdr-workflows-008
title: Resolve Bug-loop concurrency, feedback, and escalation semantics
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-003
  - herdr-workflows-004
  - herdr-workflows-005
  - herdr-workflows-006
---

## Question

How is the fixed revision frozen for concurrent review and test, how are their
results combined into one repair request, when is an existing development
session resumed versus replaced, how are the two automatic repair attempts
counted, and what exact conditions and context trigger human escalation?

The decision must keep the one-turn invalid-Artifact format repair separate
from Stage Attempts and from the two automatic Bug repair cycles.

## Decision tree: round 1

Accepted: Q78, Q79, and Q80 as recommended.

### Q78: frozen validation cohort

Recommended: after each accepted Change Artifact, the Coordinator creates one
immutable Validation Cohort containing the repair-cycle number, exact candidate
fingerprint and manifest, base HEAD, Change Artifact reference, pinned Review
and Test plans, and Project/Workspace context digests. Review and Test receive
the same cohort identity and may start concurrently without creating a commit,
branch, or worktree. Candidate integrity is checked before launch and Artifact
acceptance; generated Test roots are excluded. Any owned-path or dependency
drift invalidates the cohort and prevents its results from passing the join.

### Q79: safe collect-both barrier

Recommended: launch both ready siblings for the frozen cohort and normally let
an already-running sibling finish after the other reports repair-required, so a
single combined feedback bundle includes Review and Test evidence. Do not start
a sibling that has not launched after the cohort is already invalid or repair
is known. Interrupt a running sibling only when candidate integrity, external
state, mandatory teardown, explicit cancellation, or another safety condition
makes continued execution unsafe or irrelevant. No Developer repair begins
until both sibling branches have reached an accepted result or an explicit
terminal classification.

### Q80: automatic repair budget unit

Recommended: the initial Developer implementation is repair cycle zero. At most
two automatic repair cycles, numbered one and two, may follow. A cycle is
consumed when the Coordinator launches a semantic Developer repair Attempt from
an accepted combined feedback bundle. Each completed repair produces a new
candidate and full new Validation Cohort. Format-repair turns, Test environment
reruns, Coordinator recovery Attempts, provider-session recovery, and
read-only Artifact reconstruction do not consume this budget. There is no third
automatic Developer repair launch.

## Decision tree: round 2

Accepted: Q81, Q82, and Q83 as recommended.

### Q81: deterministic combined feedback bundle

Recommended: after both Validation Cohort branches reach accepted or terminal
classification, the Coordinator—not an Agent—creates immutable
`repair-bundle.json`. It references the cohort, candidate fingerprint, Review
and Test Artifacts, and all evidence. It separates required blocking Review
Findings and code test failures from advisory warnings/notes. Exact normalized
duplicates are grouped by stable fingerprint but retain every source and
evidence reference. Ordering is deterministic. Advisory items cannot expand
repair scope or trigger a repair alone. If both branches pass, no bundle is
created and Commit becomes ready.

### Q82: Test classification and cohort reuse

Recommended: `code_failure` joins the required repair bundle;
`environment_failure` starts the one allowed Test retry against the same
candidate and Cohort without rerunning an already-passed Review; a second
consecutive environment failure, `flaky`, `blocked`, or fingerprint mismatch
produces `human_required`. The environment retry still runs when Review already
requires repair if the candidate remains valid and execution is safe, so the
repair bundle can capture latent code failures. Test environment retry never
invokes Developer and never consumes a repair cycle.

### Q83: Developer conversation reuse

Recommended: every repair cycle is a new Developer Attempt even when it reuses
the exact live Developer terminal and provider conversation. Reuse is allowed
only when terminal identity and turn boundary are exact, provider certification
is unchanged, the prior Change Artifact was accepted, Workspace and ownership
remain valid, and the new combined bundle stays in scope. The repair task is a
stable send operation with a new Attempt/outbox target. Accepted Artifacts are
outside the reusable writable outbox. Replace the terminal/session after loss,
ambiguity, provider/profile change, auth/block/error, capability violation,
context invalidation, or human-directed replacement. Certified provider resume
may carry conversation context into a new terminal, but still creates a new
Attempt and binding.

## Decision tree: round 3

Accepted: Q84 and Q85 as recommended.

### Q84: automatic repair admission

Recommended: before consuming a repair cycle, the Coordinator verifies that
the bundle has at least one required item, the old candidate and Workspace are
still exact, every referenced or proposed repair path is already task-owned,
the certified Developer capability remains valid, and no item requires
sensitive files, requirement interpretation, high-risk architecture/API
change, external authority, or unresolved environment repair. Failure of this
admission produces `human_required` without consuming a repair cycle because no
Developer repair Attempt was launched. Advisory-only bundles never enter
Developer repair.

### Q85: per-item repair disposition

Recommended: the repair Change Artifact references the exact bundle and records
one disposition for every required item. Only `fixed` is automatically
acceptable, with changed paths, explanation, and supporting development
evidence. `not_reproduced`, `disputed`, `deferred`, `out_of_scope`, or missing
disposition produces `human_required`; the Coordinator never lets Developer
suppress a Reviewer Finding or code failure. Advisory items may be acknowledged
or left unchanged but cannot justify unowned edits. Any newly discovered scope
must follow the existing human-approved ownership-expansion rule.

## Decision tree: round 4

Accepted: Q86 and Q87 as recommended.

### Q86: repaired Change Gate and full revalidation

Recommended: a repair Change Artifact passes only when it references the exact
repair bundle, marks every required item `fixed` with evidence, reports an
actual task-owned diff consistent with those dispositions, and produces a new
candidate fingerprint different from the prior cohort. A blocked Developer,
missing/non-fixed disposition, empty or mismatched diff, provider/capability
violation, or unchanged fingerprint produces `human_required`. Acceptance
invalidates all prior fingerprint-dependent Review/Test pass results and creates
a full new Validation Cohort; old results remain immutable history but cannot
satisfy Commit.

### Q87: repair-loop transition and exhaustion

Recommended: after each repaired cohort, combine its Review/Test outcomes using
the same rules. If required feedback remains and the accepted bundle passes
repair admission, launch the next cycle only when its number is at most two.
Repeated or newly discovered required items use the same remaining budget; they
do not reset it. After validation of repair cycle two, any required repair
result escalates immediately, regardless of whether it repeats an old item or
introduces a new one. Human, provider, workspace, environment, or capability
outcomes never masquerade as repair exhaustion and retain their specific reason
codes.

## Decision tree: round 5

Accepted: Q88, Q89, Q90, and Q91 as recommended.

### Q88: atomic repair-task delivery

Recommended: sibling results are never forwarded piecemeal to Developer. After
the deterministic bundle is accepted and repair admission passes, the
Coordinator delivers exactly one repair task for that cycle. A reused terminal
receives one stable send operation; a replacement terminal receives the same
task as its template first message. The task pins Run, repair cycle, source and
target fingerprints, bundle path/digest, owned paths, required item IDs, and
candidate Artifact target. Notifications or human prose cannot add hidden
requirements to that task.

### Q89: escalation drain policy

Recommended: once a human outcome is known, launch no new sibling or repair
Stage. Enter transient `escalating` while an already-running sibling remains
safe and relevant, allowing it to finish for evidence. Immediately interrupt
and perform teardown when candidate integrity, ownership, capability, external
state, cancellation, or another safety invariant is compromised. Finalize
`human_required` after every sibling is accepted, terminally classified, or
safely interrupted; never wait for an arbitrary timeout to claim completion.

### Q90: stable escalation reason taxonomy

Recommended: every `human_required` transition has a stable specific reason
code; bare or generic escalation is invalid. The first taxonomy covers Analysis
uncertainty/high risk, invalid Artifact after format repair, Developer blocked
or unresolved bundle items, scope expansion, repair-budget exhaustion,
Review/Test blocked or mismatch, flaky/exhausted environment, Workspace or
capability violation, provider/cert/auth/quota failure, ambiguous terminal or
Run state, external-state/teardown failure, and Commit ambiguity. The detailed
message may evolve without changing the reason code's meaning.

### Q91: deterministic escalation package and notification

Recommended: the Coordinator creates immutable `escalation.json` without an
LLM. It records reason code, exact human decision requested, Run/phase/Stage/
Attempt/cycle/Cohort identities, fingerprints, counter budgets, Artifact and
bundle references, Findings/failures, Workspace/Git state, provider/terminal
facts, test/device/lease/teardown state, operation/recovery facts, evidence, and
the allowed typed resolution kinds. It excludes credentials and unneeded
sensitive data. Herdr parent messages and CLI output contain only a concise
summary and verified path/digest; they are notification, not state.

## Resolution

Adopt the immutable Validation Cohort, safe collect-both barrier, deterministic
feedback bundle, two-cycle repair budget, Developer conversation reuse,
per-item disposition, full revalidation, and deterministic Escalation rules in
[Bug Loop Concurrency, Repair, and Escalation Contract](../../../herdr-flow/BUG_LOOP_CONCURRENCY.md).

The initial implementation is cycle zero and only cycles one and two may launch
automatically. Sibling results are never streamed piecemeal to Developer.
Format repair, Test environment retry, and recovery keep separate counters.
Every human escalation has a stable reason code and immutable context package;
Herdr messages remain notifications only.


