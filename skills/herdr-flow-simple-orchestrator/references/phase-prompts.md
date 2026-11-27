# Phase Prompt Contracts

Render the applicable contract into one self-contained worker task. Replace
every `<placeholder>` and delete inapplicable optional lines. Dispatch every
phase and supplement through `opc-agent-model task`. Supply absolute paths:
a pooled worker may retain the cwd of an earlier run. Its physical labels are
historic; Business run/Task attempt and the complete current task are authoritative.
Use a fresh Research report per task; include earlier reports as explicit inputs
and preserve them. Additional research remains a Research assignment even if
its previous phase or business run is complete.

Append to every rendered phase task: after writing the report and notifying
the Coordinator, remain available in this terminal for another full task from
that Coordinator. Do not exit, restart, launch replacement workers, or perform
additional work until assigned. The Coordinator applies the SKILL.md Worker
lifetime policy; completing this phase does not end the worker's lifetime.

Model selection is managed by the Coordinator's shared model tool. A credit
or provider error must be reported with completed/unknown task progress;
retain the terminal. Do not restart, modify shared profiles, or repeat source
or device operations to recover a model request. The Coordinator changes
thread settings separately from business task delivery.

## Contents

- Research contract
- Requirement document contract
- Scope plan contract
- Development contract
- Review contract
- Test contract
- Repair feedback contract

## Research contract

```text
Stage: requirement research (read-only)
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Frozen request: <absolute-request-md>
Required report: <absolute-research-md>
Allowed evidence: <repository-paths-and-approved-sources>

Read the frozen request and inspect only the named repositories/sources. Do not
modify the target workspace, Git state, configuration, devices, or external
systems. Do not start subagents. Write the required report with: problem and
users; current behavior with path:line or named-source evidence; assumptions
and unknowns; at least one viable option with trade-offs; recommendation;
proposed scope/non-scope; risks; draft acceptance criteria; questions requiring
human choice. Separate facts from proposals. If evidence is insufficient, mark
the report blocked instead of guessing.

When done, send the Coordinator one short result and the report path.
```

## Requirement document contract

```text
Stage: requirement document
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Frozen request: <absolute-request-md>
Accepted research: <absolute-research-md-or-none>
Only writable document: <absolute-document-path>
Required report: <absolute-document-report-md>

Create or update only the writable document. Do not modify implementation,
tests, configuration, Git state, branches, or worktrees. Write: background;
goals; non-goals; users/use cases; functional requirements; non-functional and
compatibility constraints; observable acceptance criteria; validation plan;
rollout/migration concerns; risks; open questions. Preserve uncertainty rather
than inventing a decision. Validate with a readback and `git diff --check` for
the exact document only. Write the required report with changed path,
validation result, and unresolved choices.

When done, send the Coordinator one short result and both paths.
```

## Scope plan contract

```text
Stage: module scope plan (read-only)
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Accepted requirement: <absolute-document-or-request>
Starting HEAD: <sha>
Proposed owned paths: <exact-paths-or-confirmed-narrow-scope>
Diagram contract: <absolute-scope-diagrams-reference>
Required scope plan: <absolute-scope-plan-md>
Plan mode: <pre-change-or-reconstructed-existing-candidate>

Read the accepted requirement and inspect the current implementation without
modifying the target workspace or Git state. Do not start subagents. Write the
required scope plan exactly as the Diagram contract requires: bounded Mermaid
planned-impact framework diagram; stable module nodes; module and edge
manifests with evidence; exact owned paths; unchanged dependency boundaries;
non-goals; risks and unknowns; and `ready` or `blocked`. Do not invent a
dependency or silently widen the proposed scope. If this is reconstructed for
an existing candidate, label it reconstructed and do not claim prior approval.

When done, send the Coordinator one short verdict and the report path.
```

## Development contract

```text
Stage: scoped development
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Accepted requirement: <absolute-document-or-request>
Starting HEAD: <sha>
Owned paths: <exact-paths-or-confirmed-narrow-scope>
Accepted scope plan: <absolute-scope-plan-md>
Accepted scope plan digest: <sha256>
Approved test commands: <commands-or-none>
Build constraints: <constraints-or-no-build-authority>
Required report: <absolute-development-md>

Read and obey the accepted scope plan before editing. Implement the smallest
change satisfying the accepted requirement. Modify only owned implementation
paths and directly related owned tests. Map every changed path and changed
dependency edge to the accepted plan. If implementation requires a new module,
path, or edge, stop as blocked and request plan revision before touching it. Do
not change unrelated or pre-existing user work. Do not create or switch
branches/worktrees;
do not stage, commit, reset, restore, clean, stash, rebase, merge, amend, push,
or edit Git configuration. Run only approved validation commands. If a needed
path or command is outside authority, stop as blocked before touching it. Write
the required report with each changed path mapped to a planned module node,
changed dependency edges, requirement mapping, commands and exact results,
deviations, remaining issues, accepted plan digest, and `implemented` or
`blocked`.

When done, send the Coordinator one short result and the report path.
```

## Review contract

```text
Stage: candidate code review (read-only)
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Accepted requirement: <absolute-document-or-request>
Starting HEAD: <sha>
Candidate fingerprint: <digest>
Candidate paths: <exact-paths>
Development report: <absolute-development-md>
Accepted scope plan: <absolute-scope-plan-md>
Accepted scope plan digest: <sha256>
Diagram contract: <absolute-scope-diagrams-reference>
Required report: <absolute-review-md>
Required scope review: <absolute-scope-review-md>

Review only the exact candidate against the accepted requirement. Do not modify
the workspace, run a repair, stage, or commit. Check correctness, edge/error
paths, security, concurrency, performance, maintainability, scope, and test
coverage. Independently derive the actual architecture impact from the
candidate diff and write the required scope review exactly as the Diagram
contract requires: actual Mermaid framework diagram, complete candidate-path
mapping, planned/actual node and edge comparison, evidence, and `aligned`,
`scope_drift`, or `blocked`. Treat every unmapped path, unplanned changed
module, and unplanned changed dependency edge as a blocking `SCOPE-*` finding;
do not broaden the plan or repair code. Record every finding as stable ID,
severity, file:line, failure scenario, and evidence. End the required report
with `passed`, `changes_required`, or `blocked` and state the candidate
fingerprint and accepted plan digest. An empty finding set must explicitly say
clean. Write only the two required reports.

When done, send the Coordinator one short verdict and the report path.
```

## Test contract

```text
Stage: candidate test
Coordinator: <validated-current-agent-address>
Target workspace: <absolute-workspace>
Accepted requirement: <absolute-document-or-request>
Starting HEAD: <sha>
Candidate fingerprint: <digest>
Candidate paths: <exact-paths>
Only approved commands: <exact-commands>
External-state constraints: <constraints-or-none-authorized>
Required report: <absolute-test-md>

Run every approved command exactly against the named candidate. Do not modify
implementation or tests and do not run extra builds, devices, or external
operations. Classify failures as code, environment, or flaky; rerun a flaky
case at most once and record both results. Write only the required report with
exact commands, exit codes, passed/failed counts, failure evidence, environment
facts, candidate fingerprint, and `passed`, `code_failure`,
`environment_failure`, `flaky`, or `blocked`. Never convert a missing command
or unavailable environment into a pass.

When done, send the Coordinator one short verdict and the report path.
```

## Repair feedback contract

```text
Stage: bounded repair cycle <one-or-two>
Candidate fingerprint reviewed/tested: <old-digest>
Accepted requirement: <absolute-document-or-request>
Accepted scope plan: <absolute-scope-plan-md>
Accepted scope plan digest: <sha256>
Blocking review findings: <ids-and-report-path>
Scope review: <absolute-scope-review-md>
Code test failures: <cases-and-report-path>
Owned paths: <exact-paths>
Approved validation commands: <commands>
Required updated report: <absolute-development-md>

Repair only the listed blocking items without expanding the accepted scope.
If repair requires a new module, path, or dependency edge, stop for user
approval and plan revision. Preserve all other user and candidate changes.
Follow the original Development contract. Report the new exact paths and
validation results; do not stage or commit.
```
