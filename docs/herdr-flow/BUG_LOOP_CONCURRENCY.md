# Bug Loop Concurrency, Repair, and Escalation Contract

This contract defines the first `bug-fix` Workflow's concurrent Review/Test
validation, feedback aggregation, Developer repair loop, retry accounting, and
human escalation.

It consumes the accepted
[Artifact and Gate contracts](BUG_CONTRACTS.md),
[role/provider policy](ROLE_PROVIDER_POLICY.md),
[Workspace safety contract](WORKSPACE_SAFETY.md), and
[Run-state/recovery contract](RUN_STATE_RECOVERY.md).

## Invariants

- Review and Test validate the exact same immutable candidate subject.
- A Reviewer or Tester result for one fingerprint never validates another.
- Concurrent sibling results are accepted independently and joined
  deterministically.
- Developer receives one complete repair task per Repair Cycle, never a stream
  of partial feedback.
- The initial implementation is cycle zero; only cycles one and two may launch
  automatically.
- Artifact format repair, Test environment retry, and recovery do not consume
  Repair Cycles.
- No Agent merges feedback, decides Gate outcomes, resets counters, or creates
  an Escalation summary.
- Every `human_required` state has a stable reason code and immutable evidence
  package.

## Validation Cohort

After an accepted Change Artifact passes its Gate, the Coordinator creates an
immutable Validation Cohort record. Its identity is the SHA-256 digest of a
versioned canonical record containing:

- Run and Workflow identities;
- Repair Cycle number;
- base HEAD;
- exact candidate fingerprint and manifest reference;
- accepted Change Artifact reference and digest;
- pinned Review plan and required Reviewer schema;
- pinned Test plan, test sets, environment-retry allowance, and Tester schema;
- Project Profile, Workspace Set, instruction, Skill, and provider-context
  digests;
- owned source paths and generated/scratch/cache roots.

The Coordinator rechecks candidate, Workspace, dependency, and context digests
before each sibling launch and before accepting each sibling Artifact.

A future Requirement Development Workflow extends the pinned context with its
exact Requirement Approval/Baseline, Design/Review, and Development Baseline
digests. Those values form a separate versioned Development Context; they do
not change the candidate's source-byte fingerprint. The extension and its
repair-admission boundary are defined by the
[Requirement Development Extension Contract](REQUIREMENT_DEVELOPMENT_EXTENSION.md).

Review and Test may start concurrently against the caller-provided target. The
Cohort does not create a commit, branch, snapshot checkout, or worktree.
Reviewer source access remains read-only. Tester writes only declared generated,
scratch, cache, Attempt, and external test-provider roots; generated output is
excluded from the candidate fingerprint.

Any owned-path change, HEAD/index change, support-workspace drift, instruction
change, or other pinned-context mismatch invalidates the Cohort. Its results
remain evidence but cannot satisfy Commit or a later Cohort.

## Concurrent sibling barrier

When both siblings are ready, the Coordinator prepares and launches both. If a
repair outcome arrives first, an already-running sibling normally continues so
the repair input can include all safe evidence.

A sibling that has not actually launched is not started after repair is known
or the Cohort is invalid. An already-running sibling is interrupted when
continued execution would violate candidate integrity, ownership, capability,
external-state, mandatory-teardown, cancellation, or another safety invariant.

Developer repair cannot start until both sibling branches have reached one of:

- accepted business Artifact;
- explicit retry classification;
- safely interrupted terminal classification;
- human-required classification.

One serialized Run journal orders otherwise concurrent Artifact acceptance and
join transitions.

## Review and Test outcome combination

Review warnings and notes are advisory. They are retained but do not produce a
Repair Cycle on their own.

The join follows this policy:

| Review result | Test result | Join action |
| --- | --- | --- |
| passed | passed | candidate ready for Commit |
| changes required | passed or code failure | create combined repair bundle |
| passed | code failure | create combined repair bundle |
| changes required | first environment failure | retry Test, then recompute join |
| passed | first environment failure | retry Test, reuse passed Review |
| any non-human result | second consecutive environment failure | escalate |
| any | flaky, blocked, or Test fingerprint mismatch | escalate |
| blocked or Review fingerprint mismatch | any | escalate after drain policy |
| any human-required result | any | escalate after drain policy |

The one environment retry uses a new Test Attempt against the same Cohort and
candidate. An already-passed Review remains valid for that Cohort. The retry
still runs when Review requires repair, provided candidate and execution remain
safe, because it may reveal a code failure useful to the same repair bundle.

Test environment retry never invokes Developer and never consumes a Repair
Cycle. A second consecutive environment failure, flaky result, blocked result,
or fingerprint mismatch cannot be converted into code failure.

## Combined feedback bundle

When the join requires code repair and no human outcome supersedes it, the
Coordinator creates immutable `repair-bundle.json`. An Agent does not summarize
or reinterpret sibling results.

The bundle records:

- schema, Run, Workflow, Repair Cycle, Cohort, and candidate identities;
- exact Review and Test Artifact references and digests;
- source Finding/failure IDs and evidence references;
- `required` items: blocking Review Findings and code test failures;
- `advisory` items: warnings and notes;
- deterministic item ordering and bundle digest.

Each normalized item ID is a SHA-256 digest over its version, kind, category,
canonical repository-relative location when present, stable source locator,
problem/failure text, and evidence digests. Only exact normalized duplicates
are grouped. Grouping retains every source Artifact, original item ID, and
evidence reference. The Coordinator performs no semantic deduplication or
conflict interpretation.

Required items sort by kind, canonical path, locator, and item ID. Advisory
items use the same ordering in a separate list. Advisory-only output cannot
trigger repair or expand task ownership.

When Review and Test both pass, the Coordinator creates no repair bundle; the
accepted Cohort becomes the Commit input.

## Automatic repair admission

Before launching a Developer repair and consuming a cycle, the Coordinator
verifies:

- the bundle contains at least one required item;
- Cohort, candidate, Workspace, and dependencies remain exact;
- required feedback is attributable to the current candidate and existing
  task-owned scope;
- every referenced or proposed repair path is already task-owned;
- Developer provider certification and capabilities remain valid;
- no sensitive path or forbidden operation is required;
- no item requires unresolved requirement interpretation, high-risk
  architecture/API change, external authority, environment repair, device
  restoration, or ownership expansion.

Admission failure produces a specific `human_required` reason without
consuming a Repair Cycle because no semantic Developer repair Attempt launched.

## Repair Cycle accounting

The initial Developer implementation is `repair_cycle=0`. The automatic budget
allows only `repair_cycle=1` and `repair_cycle=2`.

A cycle is consumed exactly when the Coordinator durably launches a semantic
Developer repair Attempt from an accepted bundle. Repeated or newly discovered
required items share the remaining Run budget; no item has a separate budget
and no later result resets the count.

The following are separate counters and do not consume a Repair Cycle:

- the single invalid-Artifact format-repair turn;
- the single Test environment retry per applicable Cohort;
- Coordinator or terminal recovery Attempts;
- certified provider conversation recovery;
- write-denied Artifact reconstruction.

After validation of Repair Cycle two, any remaining required repair result
produces `repair_budget_exhausted`. No third automatic Developer repair may
launch.

## Developer Attempt and conversation reuse

Every Repair Cycle creates a new Developer Attempt, even when it uses the same
Herdr terminal and provider conversation.

The exact live Developer terminal may be reused only when:

- Core, session, terminal address, provider session, and turn boundary match;
- the provider/model/profile certification is unchanged;
- the prior Change Artifact was accepted;
- Workspace, ownership, and candidate state remain valid;
- the new bundle remains inside the admitted task scope;
- the terminal is idle and has no ambiguous draft, question, auth, or effect.

The reusable Developer capability includes the task-owned target paths and a
stable Developer outbox parent. Each Attempt receives a distinct candidate
target beneath that outbox. Accepted candidates and Artifacts are copied into
Coordinator-owned immutable Attempt storage and are never writable through the
reused Agent root.

Terminal/session replacement is required after identity loss or ambiguity,
provider/model/profile change, auth/block/error, capability violation,
Workspace/context invalidation, or human-directed replacement.

A certified provider conversation resume may carry context into a new Herdr
terminal. It still creates a new Attempt, terminal binding, launch operation,
and outbox target.

## Atomic repair-task delivery

Sibling findings are never sent piecemeal. After bundle acceptance and repair
admission, the Coordinator creates exactly one immutable repair-task record for
the cycle containing:

- Run, Workflow, Cohort, and Repair Cycle;
- source candidate fingerprint and expected new candidate subject;
- bundle path and digest;
- required item IDs;
- task-owned paths and capability summary;
- new Attempt and candidate Artifact target;
- exact response contract.

A reused terminal receives that record through one stable send operation. A
replacement terminal receives it as the template first message. Both delivery
paths use identical task content and verify first delivery. Chat notifications,
parent messages, and human prose cannot add hidden repair requirements.

## Repair Change Artifact

The repair Change Artifact references the exact bundle and records one
disposition for every required item. Only `fixed` can advance automatically.
Each fixed disposition contains:

- required item ID;
- changed task-owned paths;
- repair explanation;
- development-stage verification evidence.

The values `not_reproduced`, `disputed`, `deferred`, `out_of_scope`, and a
missing disposition all produce `repair_item_unresolved`. Advisory items may be
acknowledged or left unchanged but cannot justify an unowned modification.

The Repair Change Gate also requires:

- a non-empty actual task-owned diff consistent with all dispositions;
- no capability, ownership, sensitive-path, or dependency violation;
- a new candidate fingerprint different from the source Cohort;
- an Artifact whose reported paths and evidence match independently observed
  state.

A blocked Developer, invalid disposition, empty or mismatched diff, unchanged
fingerprint, or violation produces its specific human-required reason.

Acceptance invalidates every prior fingerprint-dependent Review/Test pass and
creates a full new Validation Cohort. Prior results remain immutable history but
cannot satisfy Commit.

## Artifact format repair separation

For every role, a missing, malformed, or schema-invalid candidate receives at
most one exact validation-error response in the same business Attempt. This is
a stable format-repair send operation, not semantic feedback.

The role may correct only the Artifact representation; it may not redo analysis,
implementation, review, or testing during that turn. A second invalid candidate
produces `artifact_invalid_after_repair`.

Format repair does not create a new semantic Attempt, Test environment retry,
or Repair Cycle. Semantic business outcomes cannot be changed by labeling a
second execution as format repair.

## Loop transition

For each repaired candidate:

1. accept its Change Artifact and new fingerprint;
2. create and run a full new Validation Cohort;
3. join Review/Test results using the same deterministic table;
4. commit when both pass;
5. otherwise create and admit the next bundle only if another cycle is allowed;
6. escalate when a human outcome exists or the budget is exhausted.

Provider, Workspace, environment, device, recovery, and capability failures
retain their own reason codes. They never masquerade as repair exhaustion.

## Escalation drain policy

Once a human outcome is known, the Coordinator launches no new sibling, repair,
or Commit Stage.

The Run enters transient `escalating` while an already-running sibling is both
safe and relevant. That sibling may finish to contribute evidence. The
Coordinator immediately interrupts affected siblings and runs mandatory
teardown when candidate integrity, ownership, capability, external state,
cancellation, or another safety invariant is compromised.

The Run becomes `human_required` after every sibling is:

- represented by an accepted Artifact;
- terminally classified;
- or safely interrupted with teardown disposition.

The Coordinator does not use an arbitrary elapsed timeout to claim a sibling
finished. Operator cancellation remains available while draining.

## Escalation reason taxonomy

Every human-required transition has one stable reason code. A bare generic
reason is invalid.

| Area | Reason codes |
| --- | --- |
| Analysis | `analysis_insufficient_evidence`, `analysis_not_reproduced`, `analysis_high_risk` |
| Artifact | `artifact_invalid_after_repair` |
| Developer/repair | `developer_blocked`, `repair_item_unresolved`, `repair_scope_expansion_required`, `repair_budget_exhausted` |
| Review | `review_blocked`, `review_fingerprint_mismatch` |
| Test | `test_environment_exhausted`, `test_flaky`, `test_blocked`, `test_fingerprint_mismatch` |
| Workspace | `workspace_conflict`, `workspace_dependency_drift`, `sensitive_path_violation` |
| Capability | `capability_violation` |
| Provider | `provider_uncertified`, `provider_auth_required`, `provider_quota_exhausted`, `provider_unavailable` |
| Runtime | `terminal_ambiguous`, `run_state_conflict`, `run_state_corrupt` |
| External state | `external_state_unknown`, `teardown_failed` |
| Commit | `commit_blocked`, `commit_ambiguous`, `commit_mismatch` |

The message and evidence may become more detailed without changing a reason
code's meaning. Adding or splitting reason codes requires an explicit schema
version change and compatibility handling.

## Escalation package

The Coordinator creates immutable `escalation.json` without calling an Agent.
It records:

- schema version, reason code, and exact human decision requested;
- Run, Workflow, phase, Stage, Attempt, Repair Cycle, and Cohort identities;
- base and candidate fingerprints;
- used and remaining Repair Cycle, format-repair, and environment-retry counts;
- relevant Artifact, repair bundle, Finding, failure, and advisory references;
- Workspace ownership, Git, index, drift, and dependency facts;
- provider certification, terminal, delivery, status, and turn facts;
- test process, lease, device, generated-output, and teardown facts;
- operation intents, receipts, recovery, and control-request facts;
- verified evidence references;
- currently permitted typed resolution kinds and their preconditions.

Credentials and unrelated sensitive data are excluded. The Escalation package
is stored under immutable Run state and referenced by its path and SHA-256.

Herdr parent messages and CLI output contain only a concise reason, required
human decision, and verified Escalation path/digest. They are notification and
never substitute for the package or journal transition.

## Commit readiness

Commit becomes ready only for the latest Cohort when:

- Review passed for its exact fingerprint;
- Test passed for the same fingerprint after any permitted environment retry;
- no human-required or required repair outcome remains;
- Workspace, Git, dependency, and external-state reconciliation still pass;
- mandatory teardown is verified.

Warnings, notes, prior Cohorts, repair bundles, and Escalations remain in Run
history. Commit references only the latest passing Review/Test pair while final
Run inspection can display the complete history.
