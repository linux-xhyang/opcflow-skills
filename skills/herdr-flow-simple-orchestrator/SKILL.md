---
name: herdr-flow-simple-orchestrator
description: Lightweight Herdr orchestration for research, requirements, development, review and testing using native agent CLIs, hooks and hc. Preserve reusable role workers and compare planned versus actual module scope.
---

# Herdr Simple Flow

The current Herdr terminal is the Coordinator. Use native `hc` and the installed
CLI's Herdr status hook/integration. `opc-agent-model` only reads configuration
and launches the selected CLI. Run only the stages needed for the request.
A worker receiving a role task executes that task; it does not start another flow.
The implementation is repository `scripts/agent_launcher.py`; no model/runtime
service is involved. For installation or deployment mismatch, read
[deployment.md](references/deployment.md).

## 1. Establish context and scope

Read project instructions and the user's authorization. Resolve the current
terminal with `scripts/resolve-current-parent.py`; supply `--terminal` only when
it is the known current terminal. If Core context is unavailable, report the
missing integration rather than selecting another terminal from the list.
If HC_TERMINAL_ID is stale, use an independently known current address with
`--terminal` and verify Core address/created_ms; never save a guessed terminal or
rewrite another CLI session. Pass this verified parent explicitly to hc commands.
A new task resumes from its recorded parent only after rechecking that identity.
Create a unique temporary run directory and a Markdown run log. Record parent
address + created_ms, canonical source workspace, role/terminal identities,
tasks, report paths, delivery receipts and acceptance verdicts.
The configured coordinator agent is the default launch choice; an existing
Coordinator remains the current agent, regardless of its CLI.

For code changes, read [scope-diagrams.md](references/scope-diagrams.md), write
and show `scope-plan.md` before implementation. Freeze its digest. Every changed
module, interface, test and deployment surface must have an owned path and
planned diagram node. Scope expansion requires approval. Existing authorized
scope may proceed once ready. Default: use the current checkout or a worktree
already created by the user.

## 2. Resolve role configuration and skills

Run `opc-agent-model resolve --role ROLE --workspace SOURCE --check-command`.
The `flow-roles` mod can view/edit these role settings; it only writes the
selected configuration file. Existing worker lifecycle rules still apply.
Configuration precedence and examples are in
[configuration](../../docs/herdr-flow/SIMPLE_FLOW_CONFIGURATION.md).
Resolve selected skills with repository `scripts/agent_role_skills.py resolve
--role-json ROLE_JSON`; read the resulting SKILL.md references and include the
applicable paths in the task. Missing skills are a concrete blocker; install
only with separate authorization. Project skills replace the global role list.
Reuse installed OPC/thirdparty skills for the role's direction.

| Logical role | Template | Work |
|---|---|---|
| researcher | review | Read-only investigation and evidence |
| document | dev | Requirements and documentation |
| scope | review | Planned module scope and architecture |
| developer | dev | Implementation and bounded repair |
| reviewer | review | Independent review and actual scope diagram |
| tester | test | Independent tests and failure classification |

## 3. Reuse or start exactly one worker

Before every task run the read-only helper:

New workers use `hs-{role}-{16 hex}` (for example `hs-developer-a1b2c3d4e5f60718`).
The hash uses parent + canonical workspace + logical role; names do not define
identity. Existing workers keep their actual names and remain reusable after a
naming-format update. The helper returns that actual name for an existing slot.

```bash
python3 scripts/check-worker-singleton.py check \
  --coordinator PARENT --workspace SOURCE --role ROLE \
  --launch-digest DIGEST
```

Here `scripts/` is this skill's directory; use its canonical absolute path,
not the source workspace's scripts directory. Use canonical addresses and source
workspace. Identity is parent + workspace + logical role; a different business
run or model does not create a second slot. Different parents have separate
workers; serialize writes or allocate disjoint owned paths within one workspace.

- `create`: use the helper's stable name, the selected template, and a complete
  first task in `hc run --bg`. Labels: `flow=herdr-simple`, `role`, `workspace`,
  `agent`, `model` (`native-default` when omitted), `launch_digest`.
  Set `--parent PARENT`, `--name NAME`, `--cwd SOURCE` explicitly. Labels must
  match the resolved configuration; the launcher reads logical role/workspace
  labels even when the template's default role differs. Inspect the receipt's
  `first_message.sent`; unknown delivery requires get/read, never blind resend.
- `wait`: use `hc wait WORKER --timeout 30`, read progress, continue independent
  work and keep the user informed. Do not start another instance or send a task
  into the working CLI. Quota errors require the user to edit configuration.
- `collect`: read report and `hc get/read`. Verify the prior task's verdict,
  changed paths and tests; record it before checking with `--result-handled`.
- `reuse`: recheck identity, created_ms and status immediately before sending.
  Idle uses `hc send --if idle WORKER TASK`; done uses ordinary `hc send` because
  Core has no `--if done`. A race/error requires inspection, not force or retry.
- `replace_when_ready`: validate new configuration, executable and skills first;
  recheck the exact old identity and idle/done status, `hc kill`, verify finished,
  then repeat the singleton check and launch with the name returned by the fresh
  `create` decision.
- `inspect` / `blocked`: read the reason and report. Resolve permission dialogs
  within existing authorization. Interrupt/force/cleanup only with authorization.

Core rejects a duplicate live name. On conflict query and verify the existing
identity; never add a suffix. If multiple matching or legacy ambiguous workers
are found, stop admission and request a scoped cleanup. Finished terminals retain
history and do not reserve the slot. Keep workers after completed tasks unless
configuration changes, they are unusable, or the user requests cleanup.

## 4. Dispatch and assess results

Use [phase-prompts.md](references/phase-prompts.md) to build a short task with
role, parent, source workspace, scope, inputs, output report, allowed commands,
acceptance criteria and selected skill paths. Append the native completion
instruction from that reference. Track delivery and result in a simple Markdown
run log; unknown delivery stays unresolved until observed evidence settles it.
No model switching commands, fallback queue or automatic quota retry exists.
Edit global/project configuration for the next task; leave working tasks intact.

Workflow: research/document as needed → scope-plan → develop → independent
review/test → bounded repair → renewed review/test → authorized local commit.
Review and Test may run together against a frozen candidate. Record its diff
fingerprint and recheck after both; changes during validation invalidate the
verdict. Review includes `scope-review.md`, comparing actual and planned diagrams
and every changed path. Any scope drift or unresolved finding blocks acceptance.

Core idle/done and a child notification are lifecycle evidence. Completion
requires the actual report and acceptance criteria to pass. Read blocked/error
and exited notifications promptly; report cause and recovery path. An exited
worker with incomplete delivery does not authorize repeating its old task.
At most two repair rounds by default; further rounds require user authorization.
After passing, summarize changes, test evidence and limitations; commit, deploy
and device/external actions only within user authorization.
