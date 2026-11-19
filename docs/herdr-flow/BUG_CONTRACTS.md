# Bug Workflow Input, Artifact, and Gate Contracts

This document specifies the first-version business contracts for the `bug-fix`
Workflow. It does not define role permissions, workspace ownership, or the
concrete JSON Schema files. Run-state storage and recovery are defined by the
[Run State, Recovery, and Idempotency Contract](RUN_STATE_RECOVERY.md).
Concurrent Review/Test joining, repair accounting, and Escalation are defined
by the
[Bug Loop Concurrency, Repair, and Escalation Contract](BUG_LOOP_CONCURRENCY.md).

## Contract invariants

- Structured, schema-valid Artifacts are the only business facts consumed by
  Gates.
- Herdr status, process exit, and `hc send` notifications never make a Gate
  pass by themselves.
- The Coordinator generates or independently verifies Run identity, Stage,
  Attempt, Git baseline, revision fingerprint, and Artifact references.
- An accepted Artifact is immutable. A later execution creates another
  Attempt and another Artifact path.
- Review and Test pass only for the exact same change fingerprint.
- Gates are deterministic and never invoke an LLM.

## Versioned implementation boundary

The common envelope validator is workflow-neutral. Artifact-type schemas and
subject schemas are selected through separate versioned registry entries. The
first enabled registry contains only the eight Bug Artifact schemas and the
`bug-candidate@1` subject; Requirement Research and Requirement Development
subject/schema handlers remain unregistered and disabled.

Every built-in Gate has one frozen contract binding its Gate version to the
exact Artifact schema family and complete result set. Workflow parsing rejects
missing, extra, or Agent-authored results, Gate/schema mismatches, non-member
joins, unreachable nodes, unbounded cycles, and escalation remapping before a
Run can start. Gate evaluation accepts only an accepted Artifact decision,
independently observed facts, and frozen counters.

## Run input

Starting a Bug Run requires:

- a non-empty Bug `description`;
- a resolvable Project Profile;
- an existing target Git working directory, supplied by explicit `--cwd` or the
  Project Profile's machine-local default binding.

The Bug request may also provide:

- `title`;
- `source_ref`, such as an issue URL or request identifier;
- `reproduction`;
- `expected_behavior`;
- `observed_behavior`;
- evidence references;
- constraints;
- test hints.

The Coordinator freezes the business request as `request.json`. The resolved
Project Profile and Workspace Set are Run execution state, not reusable
Workflow configuration, and are recorded in immutable `run-context.json` with
the initial Git and content baselines. Their resolution and safety rules are
defined by the
[workspace-safety contract](WORKSPACE_SAFETY.md).

Neither an omitted reproduction nor omitted expected behavior prevents the
analysis Stage from starting. The analyzer gathers evidence and escalates when
it cannot establish a safe basis for modification.

## Common Artifact envelope

Every accepted business Artifact uses the workflow-neutral envelope defined by
the
[Requirement Research Extension Contract](REQUIREMENT_RESEARCH_EXTENSION.md).
The Bug Analysis Artifact is represented as:

```json
{
  "envelope_version": "1",
  "schema_version": "1.0",
  "artifact_type": "analysis",
  "run_id": "short-opaque-id",
  "workflow": {
    "name": "bug-fix",
    "version": "1"
  },
  "stage": "analysis",
  "attempt": 1,
  "context": {
    "input_set": {
      "schema": "input-set@1",
      "sha256": "<digest>"
    },
    "upstream_artifacts": []
  },
  "subject": {
    "schema": "bug-candidate@1",
    "sha256": "<digest>",
    "value": {
      "base_commit": "<sha>",
      "change_fingerprint": null
    }
  },
  "outcome": "confirmed",
  "payload": {}
}
```

The Coordinator supplies or cross-checks all envelope, Input Set, upstream,
subject-schema, and digest fields. A mismatch with the active Run is an invalid
Artifact, not a business failure.

In `bug-candidate@1`, `base_commit` identifies the Run's Git baseline and
`change_fingerprint` is null before a change exists. For Change, Review, Test,
and Commit Artifacts it is the Coordinator-computed fingerprint of the exact
candidate change. The subject value validates against its named schema; it is
not an arbitrary extension object.

The fingerprint algorithm is selected by the workspace-safety decision, but
the value is opaque to roles and must be stable for the same candidate change.

## External evidence references

Large logs, test output, patches, and other evidence are not embedded in a JSON
Artifact. An evidence reference contains:

```json
{
  "path": "evidence/test-output.txt",
  "bytes": 12345,
  "sha256": "<digest>",
  "media_type": "text/plain"
}
```

Paths are relative to the Run directory and may not escape it. The Coordinator
checks existence, size, and digest before accepting the Artifact.

## Analysis Artifact

`analysis.json` has one of these outcomes:

- `confirmed`
- `insufficient_evidence`
- `not_reproduced`
- `high_risk`

Its payload records:

- a root-cause explanation;
- concrete code or configuration locations;
- reproduction or investigation results;
- evidence references;
- affected scope;
- a repair plan;
- risks, unknowns, and confidence.

### Analysis Gate

`confirmed` produces `ready_for_fix` only when the Artifact contains locatable
evidence, an affected scope, and a repair plan. The other three outcomes
produce `human_required`.

The Gate cannot promote an uncertain explanation merely because its confidence
string is optimistic.

## Change Artifact

`change.json` has one of these outcomes:

- `implemented`
- `blocked`

Its payload records:

- the implementation summary;
- changed files;
- how each change relates to the repair plan;
- tests added or modified;
- development-stage test commands and results;
- deviations from the plan;
- residual issues.

The Coordinator computes the actual Git diff and change fingerprint. It
cross-checks the reported files and writes the verified fingerprint into the
accepted envelope.

### Change Gate

`implemented` produces `ready_for_validation` only when the actual diff is
non-empty and consistent with the Artifact. A reported/actual workspace
mismatch or a `blocked` outcome produces `human_required`.

Ownership, allowed paths, pre-existing modifications, sensitive files, and
commit scope are defined by the workspace-safety contract.

## Review Artifact

`review.json` has one of these outcomes:

- `passed`
- `changes_required`
- `blocked`

Its payload records the reviewed fingerprint and a list of Findings. Each
Finding contains:

- severity: `blocking`, `warning`, or `note`;
- category;
- file and line, when applicable;
- problem statement;
- concrete failure scenario;
- supporting evidence;
- an optional suggested repair.

### Review Gate

- A matching fingerprint with no `blocking` Finding produces `passed`.
- Any `blocking` Finding produces `repair_required`.
- A fingerprint mismatch, `blocked` outcome, or inability to establish the
  reviewed revision produces `human_required`.

Warnings and notes do not block Commit, but the final Run result retains them.

## Test Artifact

`test.json` has one of these outcomes:

- `passed`
- `code_failure`
- `environment_failure`
- `flaky`
- `blocked`

Its payload records:

- the tested fingerprint;
- exact commands;
- required test sets;
- pass, failure, skip, and retry counts;
- classified failures and concise output;
- external log references;
- relevant environment facts;
- the result of a flake rerun.

### Test Gate

- A matching fingerprint with all required tests passing produces `passed`.
- `code_failure` produces `repair_required`.
- The first `environment_failure` produces `retry_test`; a second consecutive
  environment failure produces `human_required`.
- `flaky`, `blocked`, or a fingerprint mismatch produces `human_required`.

A flaky test can never silently satisfy the Gate.

## Commit Artifact

`commit.json` is the read-only Committer's approval intent and has one of these outcomes:

- `approved`
- `blocked`

Its payload records:

- base HEAD;
- exact single-line commit subject;
- exact candidate paths;
- candidate fingerprint;
- observed pre-effect workspace state;
- exact Review and Test Artifact references.

It never claims that a Git effect already happened and contains no guessed
commit SHA. After acceptance, the Coordinator persists a prepared Git intent
and the final commit/parent/tree/files/fingerprint in a `GitEffects` receipt.

### Commit Gate

`approved` produces `run_succeeded` only after the Coordinator-owned Git effect
has completed and all of the following hold:

- the commit object exists and is the current HEAD;
- its parent, files, and fingerprint match the approved candidate;
- the referenced Review and Test Artifacts both passed for that fingerprint;
- no blocking Finding remains;
- no unexpected staged or new working-tree change was introduced by Commit.

Any mismatch or `blocked` outcome produces `human_required`. This Gate never
pushes, opens a pull request, or merges.

## Invalid Artifact repair

A missing, malformed, or schema-invalid candidate output is not an accepted
Artifact and does not advance a Gate.

The Coordinator retains rejected candidates as diagnostic evidence and sends
the exact validation errors and target path back to the same role once. That
single format-repair turn does not create a new business Attempt and must not
repeat the role's semantic work.

If the corrected candidate is still invalid, the Gate produces
`human_required`. Format-repair allowance is independent from the Bug flow's
two automatic repair cycles.

## Deterministic Gate inputs

A Gate may inspect only:

- JSON Schema validity;
- enumerated outcomes;
- required fields;
- file existence, size, and digest;
- Git facts and change fingerprints;
- Artifact references;
- Finding counts and severities;
- test counts and classifications;
- Attempt, retry, and format-repair counters.

A Gate cannot ask another Agent to reinterpret or override the Artifact.

## Schema versioning

Each Artifact type has its own semantic schema version, such as
`analysis@1.0` or `review@1.1`.

- Backward-compatible optional fields increment the minor version.
- Removing a field, changing its meaning, or changing required fields
  increments the major version.
- A Run pins the accepted versions when it starts.
- An active Run never migrates automatically to another schema version.
- The Workflow definition declares its accepted Artifact schema versions.

Migration and deployment behavior for inactive or resumed Runs follows the
[Deployment, Compatibility, and Operability Contract](DEPLOYMENT_OPERABILITY.md).

## Gate outcome summary

| Stage | Advance | Repair | Retry | Human |
| --- | --- | --- | --- | --- |
| Analysis | `ready_for_fix` | — | — | `human_required` |
| Fix | `ready_for_validation` | — | — | `human_required` |
| Review | `passed` | `repair_required` | — | `human_required` |
| Test | `passed` | `repair_required` | `retry_test` | `human_required` |
| Commit | `run_succeeded` | — | — | `human_required` |

The Review and Test rows are evaluated within a fingerprint-bound Validation
Cohort. Their combined transition, environment retry, feedback bundle, and
bounded repair loop follow the Bug-loop concurrency contract.

