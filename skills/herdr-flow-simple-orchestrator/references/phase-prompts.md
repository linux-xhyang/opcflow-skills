# Short role tasks

Use this common structure. Replace every placeholder; include only relevant
inputs/commands. Preserve the existing dev/review/test template direction.

```text
Logical role: ROLE. Task: concise objective.
Coordinator: PARENT. Source workspace: CANONICAL_SOURCE.
Scope: exact owned paths; excluded neighboring modules.
Inputs: accepted requirements, report paths and scope-plan digest when changing code.
Skills: readable SKILL.md paths applicable to this task; read before acting.
Output: absolute REPORT path. Acceptance: observable pass conditions.
Commands/permissions: allowed tests and writes; explicit restrictions if relevant.
Write the report, then execute:
hc send PARENT "ROLE: VERDICT; report ABSOLUTE_REPORT; blockers SUMMARY"
If blocked, write the partial report and send the reason immediately.
Keep the CLI available for the next task. Do not start another agent or self-teardown.
```

ROLE guidance:

- researcher: investigate primary sources and repository evidence; preserve open
  questions; write only the designated report, not implementation.
- document: turn confirmed requirements/evidence into the owned document; record
  unresolved decisions and acceptance criteria.
- scope: produce the planned diagram and manifest from
  [scope-diagrams.md](scope-diagrams.md). Verdict ready/blocked.
- developer: implement only the accepted scope, run relevant self-checks and show
  changed paths, behavior and risks. Repair tasks list concrete findings.
- reviewer: inspect the frozen diff independently, report severity + file:line +
  failure scenario, and produce the actual diagram/path comparison. Verdict
  passed/changes_required/blocked. Write only reports, never repair implementation.
- tester: run specified commands against the frozen candidate; include counts,
  command exit codes and evidence. Classify failures code/environment/flaky.
  One flake rerun is allowed unless the task forbids it; preserve both results.
  Verdict passed/failed/blocked/flaky; leave implementation unchanged.

Use absolute report paths accessible to the Coordinator. Native `hc send` is the
completion message; if it fails, preserve the report and exact error. Coordinator
may recover the result through get/read and the report without repeating the
worker task. Hook state cannot substitute for reading the report.
