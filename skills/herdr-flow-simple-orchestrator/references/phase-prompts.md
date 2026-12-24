# Short role tasks

Use this common structure. Replace every placeholder; include only relevant
inputs/commands. Preserve the direction of the same-name role templates
(researcher, scope, document, developer, reviewer, tester).

```text
Logical role: ROLE. Task: concise objective.
Flow: herdr-simple.
Coordinator: PARENT. Source workspace: CANONICAL_SOURCE.
Scope: exact owned paths; excluded neighboring modules.
Inputs: accepted requirements, report paths and scope-plan digest when changing code.
SDD context: absolute RUN/sdd-context.json, containing the entry cwd root and
explicit binding JSON (including null). SDD route: absolute artifact-route.json,
containing the selected mode and resolved Output. These fields are mandatory.
Source workspace above remains the assigned code workspace.
Use this binding throughout the task; do not re-resolve active. Record bound
spec/ticket input digests for development/review/test. Report material input
changes before continuing; refresh the bound index after artifact writes.
Skills: readable SKILL.md paths applicable to this task; read before acting.
Output: exact path from the successful saved SDD route, not a self-chosen fallback.
Report metadata: for a report task, the `report` object on `op=write` carries
task_id/role/round/artifact/verdict (+ candidate_digest/cohort when known); the
document role's final summary uses artifact=final, role=coordinator, final=true.
Acceptance: observable pass conditions plus Coordinator verify-output valid=true.
Commands/permissions: allowed tests and writes; explicit restrictions if relevant.
Write the report, then execute:
hc send PARENT "ROLE: VERDICT; report ABSOLUTE_REPORT; blockers SUMMARY"
If blocked with a valid routed Output, write the partial report there and send
the reason immediately. Missing SDD context/route is reported through hc without
writing a file to an unselected path.
If SDD context/route is missing or unreadable, report blocked before artifact
writes; do not guess null, bind current active, or replace Output. Read-only
investigation may continue. Use binding and route from the original contract.
Keep the CLI available for the next task. Do not start another agent or self-teardown.
```

ROLE guidance:

- researcher: investigate primary sources and repository evidence; preserve open
  questions; write only the designated report, not implementation.
- document: turn confirmed requirements/evidence into the owned document; record
  unresolved decisions and acceptance criteria. When dispatched for a task final,
  synthesize `reports/final-<task-id>.md` (task goal, accepted candidate/cohort,
  final implementation, reviewer+tester verdicts, residual risks/blockers,
  evidence digests and history table) and update `overview.md`; earlier reports
  remain history and a failed later round is never final.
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

Coordinator builds this contract only after bind + route. A temporary path chosen
by Coordinator is fallback_output, never user_output. User override requires the
literal user path and quote. Collect with verify-output(route_file, actual_path)
before accepting the worker's verdict; keep the original route across active/cwd
changes. In explicit ordinary mode, preserve the ordinary Output without rebind.
