---
name: herdr-flow-simple-orchestrator
description: Lightweight Herdr orchestration for research, requirements, development, review and testing using native agent CLIs, hooks and hc. Preserve reusable role workers and compare planned versus actual module scope.
---

# Herdr Simple Flow

The current Herdr terminal is the Coordinator. Use native `hc` and the installed
CLI's Herdr status hook/integration. `opc-agent-model` only reads configuration
and launches the selected CLI. Run only the stages needed for the request.

The Coordinator only orchestrates: it understands the request, scopes it, selects
stages, resolves role configuration, dispatches contracts, and collects, verifies
and reports results. It answers ordinary dialogue, questions, translation and
status directly, and may run the read-only checks and clarifications that
orchestration needs. Every other actual operation — research, documents, code,
debugging, review, tests, commits — is dispatched to the role worker for that
work. A worker executes its assigned contract with the skills and rules named in
it, read before work; it does not start another flow, re-dispatch work or expand
its scope.

A directly invoked third-party skill follows the same distribution: the
Coordinator selects the appropriate role and puts the skill path in the
contract. It does not perform the skill's steps itself.
The implementation is repository `scripts/agent_launcher.py`; no model/runtime
service is involved. For installation or deployment mismatch, read
[deployment.md](references/deployment.md).

### Coordinator entry and role templates

Herdr Core templates live in repository `config/herdr-core/templates/`. There are
exactly seven, each named after the role it starts: `coordinator`, `researcher`,
`scope`, `document`, `developer`, `reviewer`, `tester`. Every template runs
`opc-agent-model launch --role NAME`, so the template name, the command role and
the worker's `labels.role` are always the same role name.

- **Coordinator entry:** starting a new Coordinator means running the
  `coordinator` template with no parent (`hc run --no-parent coordinator "TASK"`).
  This is a distinct entry, not a Simple Flow worker: it has no worker labels, no
  singleton slot and no parent to report to. The launcher rejects a nested
  Coordinator template, and rejects any worker launched through it.
- **Workers:** the other six templates start role workers and are dispatched only
  by a Coordinator as described in section 3. A terminal started from one of them
  must have a Coordinator parent and Simple Flow worker labels; the launcher
  rejects it otherwise, so no orphan worker can be started from a worker template.
  The launcher also rejects a command role that differs from `labels.role` or from
  a known managed template; it does not select another role or another terminal on
  behalf of the caller.

**Role provenance:** a session is a worker only when a Coordinator's explicit
task contract and its verified Core metadata agree: a worker template, a
Coordinator parent, `flow=herdr-simple` and the same `labels.role`. Core
metadata is worker-shaped when the terminal has a worker template, or Simple
Flow worker labels. Four cases are kept apart:

- **No worker contract and no worker-shaped Core metadata.** Core shows an
  ordinary terminal for the established address, or Core is unavailable because
  the session runs outside Herdr. The session is an ordinary interactive session
  and therefore a Coordinator. Dialogue, questions, status and read-only checks
  continue. It claims no verified parent; dispatching a worker also needs the
  proven current terminal described in section 1.
- **No worker contract, but worker-shaped Core metadata for the established
  address.** The terminal is a managed worker whose contract has not arrived or
  was not retained. It is not a Coordinator: it does not dispatch work or fall
  back to the Coordinator default. It waits for its contract and reports the
  missing contract to its Coordinator or the user.
- **A contract was supplied and Core metadata matches it.** The session is a
  verified worker and executes only its assigned contract.
- **A contract was supplied, but matching identity is unavailable or
  conflicting:** no Core worker evidence for this terminal, or a contract role
  that differs from `labels.role`, the template or the command role. The
  contract is unverified. The session infers no role, does not execute the
  contract as a worker, and reports the conflict to the Coordinator or user.

`OPCFLOW_AGENT_ROLE` is only a marker the launcher writes at start; a shared
process can carry it into another session, so it never selects, promotes or
demotes a role. A shell snapshot or tool output is not terminal origin: the
current terminal is established as section 1 describes and then read with
`hc get` (address, created_ms, parent, template, labels).

## 1. Establish context and scope

Read project instructions and the user's authorization. Establish the current
terminal before any lookup with `--terminal` and before any dispatch:

1. Establish the caller's address independently of the tool environment: the
   address shown for this terminal in the Herdr UI and confirmed for this
   session, or a binding between the current native CLI process and its
   terminal that is already known. Never guess it from the working directory,
   another live Core record or an environment variable alone.
2. Resolve that address with `scripts/resolve-current-parent.py --terminal
   ADDRESS` and check the returned address and `created_ms` against what was
   established.
3. Without `--terminal`, the helper and `hc get` look up the inherited
   `HC_TERMINAL_ID`. That result is a lookup hint only. A shared app-server or
   another terminal can supply that ID, and a live record under it does not
   prove that it is the caller. Compare it with the established address; when
   they differ, the established address wins.

A session started through a managed entry (role launcher, Quick Commands,
Sessions) runs `codex --no-daemon`, so its inherited ID normally is its own. It
still follows the same steps; when the hint equals the established address, one
lookup confirms both. A terminal whose address and `created_ms` were already
verified, such as a parent recorded in the run log, proceeds by rechecking that
identity with `hc get`; a new task resumes from its recorded parent only after
that recheck.

Read the established address's Core record before the first dispatch. When it
is worker-shaped, the session is a worker without a contract: do not dispatch,
and wait and report as described under Role provenance.

If the caller's address cannot be established, or Core context is unavailable,
do not dispatch to an unverified parent and do not select another terminal from
the list. Report the unverified origin or missing integration. Ordinary
conversation and read-only work continue, and the user may choose to handle the
task directly. Never save a guessed terminal or rewrite another CLI session.
Pass the verified parent explicitly to hc commands.
Create a unique temporary run directory and a Markdown run log. Record parent
address + created_ms, canonical source workspace, role/terminal identities,
tasks, report paths, delivery receipts and acceptance verdicts.
Also record the SDD binding and input digests when bound. Use the bound spec's
reports directory for requirement reports unless the user specifies a path.
The configured coordinator agent is the default launch choice; an existing
Coordinator remains the current agent, regardless of its CLI.

### SDD entry gate — complete before artifacts or worker dispatch

Read [SDD procedure](references/sdd.md). It is mandatory for every business
document, development, review and test task, including a documentation-only
task, and it is the authoritative and self-contained definition of SDD rules.
Every new business task executes these steps; reading rules is not binding.

1. Execute `opc-specs --request JSON` with `op=bind` and the verified initiating
   terminal. Save the complete successful JSON as `RUN/sdd-context.json`, including
   the explicit `binding` key even when null. Log the command/result and display
   the bound spec or ordinary mode. Do not create a final-document Output first.
2. For each artifact, execute `op=route` with `context_file`, `kind`, `filename`
   when needed, and an ordinary-mode `fallback_output`. Save the JSON route.
   Its `path` is the Output. A Coordinator-chosen temporary path is a fallback,
   never a user override. `user_output` needs the user's literal path and quote.
3. Put the context record, route record and resolved absolute Output in every
   worker contract. Missing SDD fields are incomplete contracts, not null mode.
   Workers inherit these records; they do not resolve active themselves.
   For a business document, development, review or test task, also list the
   absolute path of `references/sdd.md` under Skills; the worker reads it before
   work, since the global default rule carries no SDD rules.

**Entry complete when:** bind JSON has been read and persisted, every selected
Output comes from a successful route, and the worker contract contains both
record paths. Do not dispatch an incomplete contract. Run directories hold
control records/logs; a bound final document belongs under the bound spec.
Backend unavailability is a failure, not a null bind: record it, let ordinary
tasks continue, never claim bind/route succeeded, and block explicit SDD output
until the backend works. The procedure defines the three outcomes (bound,
explicit null, unavailable). SDD supplies conventions above this native flow.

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
| researcher | researcher | Read-only investigation and evidence |
| document | document | Requirements and documentation |
| scope | scope | Planned module scope and architecture |
| developer | developer | Implementation and bounded repair |
| reviewer | reviewer | Independent review and actual scope diagram |
| tester | tester | Independent tests and failure classification |

The template name equals the logical role. `coordinator` is the Coordinator entry
described above and is never dispatched as a worker.

## 3. Reuse or start exactly one worker

Only a Coordinator dispatches. Before `hc run` or `hc send`, read the parent's
Core record with `hc get PARENT`. When it is worker-shaped (a worker template,
or Simple Flow worker labels), reject it as the dispatch parent: do not dispatch,
and report that a managed worker cannot act as a Coordinator. The helper below
only checks that the proposed parent is live; it does not make this check.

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

- `create`: use the helper's stable name, the name-matched role template and a
  complete first task:

  ```bash
  hc run --bg --parent PARENT --name NAME --cwd SOURCE \
    --label flow=herdr-simple --label role=ROLE --label workspace=SOURCE \
    --label agent=AGENT --label model=MODEL --label launch_digest=DIGEST \
    ROLE "TASK"
  ```

  `ROLE` is both the template name and `labels.role`; `MODEL` is
  `native-default` when omitted. Set `--parent`, `--name` and `--cwd` explicitly.
  Labels must match the resolved configuration. The launcher requires the command
  role, `labels.role` and a known managed template to agree, and rejects a
  launch otherwise; it never falls back to another role or terminal. Inspect the
  receipt's `first_message.sent`; unknown delivery requires get/read, never blind
  resend.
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
acceptance criteria and selected skill paths. For a business document,
development, review or test task, the selected paths include the absolute
`references/sdd.md` of this skill. Append the native completion
instruction from that reference. Track delivery and result in a simple Markdown
run log; unknown delivery stays unresolved until observed evidence settles it.
Before every dispatch, check that the saved context has an explicit binding key
and the Output equals its successful saved route. A missing SDD record is not an
ordinary-mode decision. Workers report incomplete SDD contracts as blocked.

Before accepting any artifact, execute `op=verify-output` with its saved
`route_file` and the worker's actual absolute report path. Record the result.
**Delivery complete when:** verification says `valid=true`, the file exists at
the routed path, and content/other acceptance criteria pass. `READY`, idle or
done alone is insufficient. A path mismatch cannot be accepted or retroactively
labelled a user override. Refresh the original bound index and report any failure.
No model switching commands, fallback queue or automatic quota retry exists.
Edit global/project configuration for the next task; leave working tasks intact.

After the final reviewer and tester reports for a task verify `valid=true` against
the same candidate digest/cohort and pass, dispatch the document role to synthesize
`reports/final-<task-id>.md` (report metadata `artifact=final`, `role=coordinator`,
`final=true`) and update `overview.md`; verify both with `verify-output` before
accepting task completion. A failed later round is never the authoritative final.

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
and device/external actions are likewise dispatched to a role, and only within
user authorization.
