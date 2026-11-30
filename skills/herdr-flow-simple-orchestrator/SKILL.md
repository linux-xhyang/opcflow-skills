---
name: herdr-flow-simple-orchestrator
description: Lightweight Herdr Core orchestration for small requirements using the installed review, dev, and test templates. Use when the user asks to research or document a requirement, implement a small scoped change, produce planned and post-change module framework diagrams, review actual versus intended scope, run tests, repair findings, and optionally create one local commit without invoking the full durable herdr-flow bug workflow.
---

# Herdr Flow Simple Orchestrator

Drive a small requirement through selected stages with existing Herdr Core
templates. Keep the main agent as Coordinator; treat worker chat as evidence to
inspect, not as authority to expand scope.

This is deliberately lighter than `herdr-flow start bug-fix`. Do not claim its
temporary Markdown reports are formal herdr-flow Artifacts, Gates, T4/T5
records, or deployment evidence.

## Load the phase contracts

Read [references/phase-prompts.md](references/phase-prompts.md) and
[references/scope-diagrams.md](references/scope-diagrams.md) completely before
launching the first worker. Fill every placeholder explicitly; never send an
unresolved placeholder to a worker.

## Select only requested stages

Choose the shortest path that satisfies the request:

- Research only: `research`.
- Requirement document: `research -> document -> human confirmation`.
- Development from an accepted document: `scope-plan -> develop -> review +
  test -> repair`.
- Full delivery: `research -> document -> human confirmation -> scope-plan ->
  develop -> review + test -> repair -> optional local commit`.
- Existing implementation: `reconstructed-scope-plan -> review + test` only
  when the user names the candidate and Workspace. Mark the plan reconstructed.

Do not silently advance into development or commit. A user request that
explicitly includes development and commit authorizes those stages after their
gates pass. Otherwise pause for approval before development and again before
commit.

## Fixed role mapping

Use only templates returned by `hc templates --json`:

| Stage | Logical role | Template | Authority |
| --- | --- | --- | --- |
| Research | `research` | `review` | Read source and evidence; write only the research report |
| Requirement document | `document` | `dev` | Write only the exact document path and its report |
| Module scope plan | `scope` | `review` | Read-only planned framework diagram and scope manifest |
| Development or repair | `developer` | `dev` | Modify only approved implementation/test paths |
| Code/scope review | `reviewer` | `review` | Read-only review plus actual framework diagram comparison |
| Test | `tester` | `test` | Run only approved commands; write only the test report |
| Commit | Main Coordinator | Main Coordinator | Exact path-scoped local commit only |

Never launch `bug-analyzer`, `bug-developer`, `bug-reviewer`, `bug-tester`, or
`bug-committer` directly. Those templates call `herdr-flow agent launch` and
require a formal Run/Stage/Artifact context.

Generic templates use the shared TRAE model launcher, retaining their role
instructions. Validate `hc templates --json` against the registered commands:
`dev -> zsh -ic 'exec opc-agent-model launch --role developer'`,
`review -> zsh -ic 'exec opc-agent-model launch --role reviewer'`, and
`test -> zsh -ic 'exec opc-agent-model launch --role tester'`.
Use the logical role to resolve models; research/scope/reviewer share a
template but can select different strategies. On a launcher mismatch, report
it and deploy with `deploy-herdr.sh --models-only`; do not patch templates as
part of a phase or change the formal bug templates.

## Shared model policy

Read [the model policy usage guide](../../docs/herdr-flow/SHARED_AGENT_MODEL_POLICY.md)
before selecting, switching, or recovering a model. The repository policy is
`config/agent-model-policy.toml`; `opc-agent-model` is its shared control tool.
There is no fixed model requirement in this skill. Preserve permission,
provider, workspace, candidate and role authority while changing models.

By default a user instruction changes only this run. "All workers" excludes
the Coordinator; use explicit `--all-workers --clear-role-overrides` to
replace all worker selections consistently. A specific role overrides the
run-wide choice. Update persistent defaults only when the user asks to save
them. Switching to a fallback is manual `next`, never an automatic full-stage
retry after a credit error.

Existing workers switch in their original TRAE threads through structured
`thread/settings/update`, followed by `thread/read` verification; no model
command is typed into a dialog. Busy workers remain pending. Before a later
phase or clarification, run `opc-agent-model apply --run-dir <run-dir>
--pending` and inspect per-role results. Unverified/error results retain the
worker and block its next business task; they never authorize a duplicate.

An existing run adopts models by initializing state once, then binding each
registered live worker with `opc-agent-model bind --run-dir <run-dir> --role
<role> --terminal <terminal>`. The tool proves foreground thread identity
and reads its loaded model. If identity or daemon access is unavailable,
report action_required and retain it. Old startup argv is not model proof.

## Admit the request

Before any worker launch, resolve and report:

1. Absolute Workspace path and repository identity.
2. Requested last stage: research, document, development, validation, or local
   commit.
3. Requirement text or accepted requirement document.
4. Exact requirement-document path when documentation is requested.
5. Owned implementation and test paths, or a narrow rule for discovering them
   during research that requires confirmation before development.
6. Explicit test commands and whether any build/device/external state is in
   scope.
7. Whether the user prepared a worktree. Never create one automatically.
8. Module granularity for the framework diagrams and direct dependency
   boundaries that must remain unchanged.

Run read-only admission checks:

```text
git -C <workspace> rev-parse --show-toplevel
git -C <workspace> rev-parse HEAD
git -C <workspace> status --short
git -C <workspace> diff --cached --name-only
hc server status
hc templates --json
```

Preserve the starting HEAD, branch, dirty paths, staged paths, and untracked
paths in the run record. Existing changes belong to the user. Refuse a worker
write path that overlaps a pre-existing changed path unless the user explicitly
assigns that exact path to this run.

For `/Users/bytedance/src/spatial_runtime`, never invoke repository build
skills or alternate build commands. If a build is explicitly requested, allow
only `just pack` and `just build_runtime`. Do not infer build or device
authority from a general request to test.

## Create private run evidence

Create one private temporary directory with `mktemp -d`, using a prefix such as
`herdr-flow-simple.XXXXXX`, and set mode `0700`. Record:

- `request.md`: frozen request, Workspace, starting HEAD, owned paths, selected
  stages, commands, and safety constraints.
- `coordinator.json`: initiating-agent address, TRAE thread identity, resolver
  evidence, and any same-thread terminal transition.
- `workers.json`: attempt registry with logical role, terminal, candidate
  fingerprint, and disposition.
- `model-policy.json`: shared policy snapshot, overrides, model bindings,
  pending operations and canonical audit events.
- `research.md`: research result.
- `document-report.md`: requirement-document write summary.
- `scope-plan.md`: frozen planned module framework diagram and scope manifests.
- `development.md`: implementation summary and validation performed.
- `review.md`: ordered findings and verdict.
- `scope-review.md`: actual module framework diagram and planned/actual scope
  comparison.
- `test.md`: exact commands, counts, failures, and verdict.
- `final.md`: final candidate, commit, terminal addresses, and remaining work.

Pass absolute artifact paths to workers. Do not delete the directory
automatically; report it to the user for inspection. It is temporary evidence,
not a formal durable herdr-flow store.

After freezing the Coordinator and choosing the run token, initialize the
worker registry exactly once:

```text
python3 <skill-dir>/scripts/check-worker-singleton.py init \
  --registry <run-dir>/workers.json \
  --run <token> --coordinator <coordinator>
```

Initialize the shared model snapshot once after workers.json exists:

```text
opc-agent-model init --run-dir <run-dir>
opc-agent-model show --run-dir <run-dir>
```

On resume, read the existing snapshot. `restore` returns to that snapshot;
only explicit `reload` loads newer shared policy. Do not replace model state.

An existing registry must match the frozen run and Coordinator. Never replace,
truncate, or silently reconstruct it. A legacy in-progress run may initialize
one empty registry only after a full live-worker scan is captured in
`final.md`; do not pretend earlier attempts were registered.

## Launch and observe workers

The agent executing this skill is the Coordinator and the sole parent for every
phase worker. Resolve it once at run admission, write the complete resolver
result to `coordinator.json`, and freeze its `address` and `thread_id` for that
run. Do not launch a child probe, infer the parent from the target Workspace,
reuse a historical terminal, or fall back to standalone mode.

For a new run, execute the bundled
[scripts/resolve-current-parent.py](scripts/resolve-current-parent.py) and read
its JSON result. The helper inspects live TRAE terminals with `hc get` and uses,
in order, exact foreground thread argv, current `TRAECLI_SESSION_INBOX` session
metadata joined with terminal creation time, cwd, and foreground
`HC_TERMINAL_ID`, or foreground thread identity where the OS exposes it. The
session path identifies a newly started `traex` whose argv contains no thread
ID. A generic tool subprocess's
`HC_TERMINAL_ID` remains only a final candidate hint because it can be stale.
The helper never prints or persists complete process environments.

For every later phase or user clarification in the same run, reuse the frozen
record and validate it with:

```text
python3 scripts/resolve-current-parent.py \
  --frozen <coordinator> --recorded-thread <thread-id>
```

Do not repeat initial discovery merely because the request, requirement, scope
plan, candidate, or stage changed. Such changes may supersede downstream
artifacts, but they do not supersede Coordinator identity. If the frozen
terminal is no longer live because the same TRAE thread was resumed elsewhere,
run initial discovery once, require the same `thread_id`, record the terminal
transition in `coordinator.json` and `final.md`, and then continue. A different
thread requires an explicit new run or user-approved handoff.

Validate the selected address with `hc get <coordinator> --json`. Require a live
TRAE terminal and a foreground process that reports the same
`HC_TERMINAL_ID`. The Coordinator cwd need not equal the target Workspace: a
current agent may intentionally orchestrate work in another Workspace.

If the current initiating agent cannot be resolved uniquely or frozen identity
validation fails, stop before launching a worker and report an agent-identity
error. Do not guess from title, cwd, newest terminal, labels, or an old
`HC_TERMINAL_ID`. An in-progress legacy run may adopt its already validated
Coordinator only when the frozen request names the exact address and an
existing phase worker's `hc get` record independently shows that same parent;
write `coordinator.json` before continuing.

Render every phase placeholder into one complete task file, then admit it only
through the managed `opc-agent-model task` entry below. That entry owns the
template launch, frozen parent, first message and structured completion footer;
normal workflow code must not issue a direct phase launch or repair a bad
admission with follow-up text. Use bounded child-event waits and managed
`collect`; `hc get`/`hc read` remain diagnostics, never collection authority.

Generate a short run token and names no longer than 32 characters, for example
`hs-a1b2-research`. The logical role, not the generic template name, is the
singleton key. Thus the `review` template has independent `research`, `scope`,
and `reviewer` roles, while `dev` has `document` and `developer` roles.

## Shared role pool and task admission

The singleton key is **Coordinator TRAE thread + canonical Workspace + logical
role**. Business run tokens, attempts, candidate fingerprints and reports remain
run-local. A new run in this scope discovers retained workers from earlier runs;
run completion collects reports and retains workers for future tasks.

Two initiating agents with different TRAE thread UUIDs in the same Workspace
have separate pools and may each own one worker of every role. Resuming the
same thread keeps its pool; reconcile immutable parent transitions before reuse.
Pool isolation does not isolate source writes. Concurrent development in one
Workspace must use non-overlapping owned paths or run serially; use separate
user-created worktrees when independent development needs isolated files.

Duplicate means two or more live terminals with the same scope and role.
Working, idle and done all count as live; finished terminals do not. Run,
attempt, stage, template, worker name and model do not create a new role slot.
Unknown source or conflicting identity blocks admission separately from a
confirmed duplicate. Use the pool-enabled task/check entry for this scope;
legacy checks without pool context remain run-local.

Freeze `coordinator.json`, the Workspace in `request.md`, and initialize the
run registry before `opc-agent-model init --run-dir <run-dir>`. Initialization
registers the run in the shared pool. For an existing model-enabled run use
`opc-agent-model pool-init --run-dir <run-dir>`, then inspect
`opc-agent-model pool-show --run-dir <run-dir>`. Legacy workers require an
inspected reusable source entry and a nonempty source report before adoption.
Multiple live workers for the same scope/role block admission; retain both and
report their evidence for explicit reconciliation. Select neither implicitly.

Use the single task entry for every requested phase, clarification, supplement,
plan revision, repair and new run:

```text
opc-agent-model task --run-dir <absolute-run-dir> \
  --role <logical-role> --stage <stage> \
  --task-file <absolute-complete-rendered-task-file> \
  [--candidate-fingerprint <digest>]
```

Write a self-contained task using the phase contracts. Use absolute paths for
Workspace, frozen request, previous evidence, scope plan and required reports.
Read-only roles start in the private run directory; Document/Developer/Test
start in the Workspace. A reused worker retains its original cwd and permission
boundary, so resolve missing access through its existing permission flow.

The task tool holds the pool lock across discovery and admission, computes this
run's next attempt, verifies immutable parent and loaded model, attaches a
collected worker or starts one through the original template, records admission,
and delivers once. A new worker receives its first task through the template;
it receives no second send. Reviewer/Tester require the current exact candidate
fingerprint. `start`, direct `hc run`, relabel/record/send are implementation or
legacy interfaces; normal workflow tasks use `task` so they cannot bypass the
pool. The Coordinator owns admission; roles may execute in parallel afterwards.

Inspect the returned decision:

- `started` / `sent`: collect the turn and its required report; this is task
  admission, not a business gate pass. Require `delivery.state=started` for a
  confirmed send; an unconfirmed receipt requires inspection.
- `wait`: retain and wait for the named worker or unresolved reservation. No
  attempt is allocated for a busy/uncollected role. Collect its previous turn
  before submitting another complete task. If the managed helper itself returns
  busy before writing a delivery claim, this is a known no-send: retain the same
  admitted attempt and resume it once the exact worker/model tuple is ready.
- `blocked`: duplicates, ambiguous evidence, scope/role conflicts or immutable
  parent transitions require reconciliation. No launch or implicit winner.
- `model_required`: keep the worker, resolve identity/model access or pending
  configuration, then invoke the same complete task again. No new instance.
- `verification_required`: startup/delivery was attempted but confirmation is
  incomplete. Inspect the original terminal, request and report; repeating the
  command must not repeat delivery. Keep unresolved reservations until audited
  reconciliation or verified termination.

An initial launch with no persisted receipt is always verification-required,
including after native/model binding becomes available. An authentic saved
initial or reuse receipt may only be audit-linked to its unchanged original
operation/admission/digest after an attachment interruption; this recovery
never repeats Core run/send. Only a structured, never-started reuse admission
may cross the send boundary. After a positive
reuse send, the short Core child-event wait is advisory: its timeout leaves an
independent final native-read budget and never authorizes resend or teardown.
The helper's nested model verification shares that same absolute deadline and
still performs actual native model readback.

Managed phase admission requires fresh report paths in the private run
directory and appends one reserved completion footer to the dispatched task.
Before the first outbound operation, the task entry freezes the actual rendered
dispatch path and digest, admitted report list and primary report in a structured
admission sidecar and the pending delivery. The generated footer is only a
worker-visible copy of that identity; marker text is never admission authority.
The managed delivery binds the exact terminal instance, verified native TRAE
thread and native turn captured at dispatch. It is absent from dry runs, busy
decisions, and context-free legacy starts. Never paste, edit, or synthesize it.
Legacy attempts without structured admission/native evidence cannot be upgraded
retroactively; only the explicitly audited transition path in
[the completion protocol](../../docs/herdr-flow/WORKER_COMPLETION_PROTOCOL.md)
may recover them. Raw `hc send` is not a normal admission or completion path.
Audited reconciliation checks Core readiness and the exact explicit turn before
writing proof, compares against the in-memory digest-verified dispatch snapshot,
requires the saved preflight thread to match the current binding, and rechecks
the frozen receipt/pending/bytes/reports tuple immediately before publication.
It validates generated full-item type/ID envelopes. Proof is staged and inert
until that same explicit accept succeeds; ordinary collect never promotes it.
Before releasing the worker, collect writes a durable shared-pool completion
guard over the exact staged tuple. While that guard exists, same-run and
cross-run task admission, adoption/handoff, bind, apply and model readiness all
stop. An interrupted release/commit is resumed only by the same explicit
reconciliation inputs and never resends business or notification traffic.

Persist the returned `attempt`, `dispatch_id`, and current `delivery` immediately.
On Coordinator resume, recover them from the one active registry row and require
an exact match with the pool slot's `pending_task`; never derive them from a
terminal label, footer search, report filename, or latest-attempt guess. The same
pair is required by notify and collect, including after terminal resume.

Pool, model state and registry transactions use stable sidecar locks and atomic
replacement. An unfinished external operation reserves the role before the
operation; a crash leaves an inspectable reservation. Never remove lock files,
manually rewrite state, or use an older helper concurrently. Current pool lease
ownership is required for sending, marking and changing the worker's model;
a prior run cannot control a worker after handoff.

Cross-run reuse preserves original physical run/stage/attempt labels and old
registry bytes. The new run records its own attempt and a
`worker-handoff-<role>-<uuid>.json` with source registry/report digests. The
complete current task, not historic terminal labels or conversation memory,
defines the active assignment. Check live scope with:

```text
python3 <skill-dir>/scripts/check-worker-singleton.py check \
  --run <token> --coordinator <coordinator> --role <logical-role> \
  --run-dir <absolute-run-dir>
```

After a bounded wait, inspect a managed attempt without resending it:

```text
opc-agent-model collect --run-dir <run-dir> --role <role> \
  --attempt <attempt> --dispatch-id <dispatch-id>
```

`ready` returns exact report digests but does not approve their contents. After
the Coordinator reads every report and independently applies the requirement,
candidate, plan, scope, review and test gates, accept the technical collection:

```text
opc-agent-model collect --run-dir <run-dir> --role <role> \
  --attempt <attempt> --dispatch-id <dispatch-id> --accept \
  --report-digest <each-inspected-digest>
```

Accept rechecks current lease, immutable owner and instance, confirmed delivery,
the exact latest native turn as `completed`, Core readiness, and report bytes
under the pool guard before using the existing reusable disposition. A failed or
blocked business verdict may still be technically collected, but never passes a
business gate. Unknown delivery, missing native evidence, a later turn, changed
digest, or stale/unsafe report retains the attempt for diagnosis.

The worker's notify helper reads the frozen run evidence, the owned foreground
process and the existing per-user Core/daemon sockets. A TRAE sandbox may ask
that worker for local process/socket access (for example at the `ps` preflight).
The worker requests or approves permission for that existing invocation once.
Denial or an unavailable socket is recorded in its report; it does not use
`--force`, change global permissions, retry notify, or substitute a raw send.

### Worker lifetime and explicit cleanup

Keep one worker per logical role across phases and completed runs in this pool.
Report acceptance, `done`, `final.md`, candidate changes and new user requests
retain the worker. Cleanup requires a user request or verified unusability.
Record the reason and actual source/device effects, confirm ownership, inspect
the current turn, terminate only the owned worker, verify `state=finished`, then
mark the registry `finished` if it has a current entry. Release its pool
reservation using `opc-agent-model pool-release --run-dir <run-dir> --role
<role> --terminal <terminal> --reason <reason>`. This command only releases a
verified finished worker and does not kill one. A missing launch address needs
an operation-label match before release. No report or delivery failure alone
permits teardown. Preserve terminal and evidence records.

The detailed pool layout, migration, recovery limits and architecture are in
[the shared control guide](../../docs/herdr-flow/SHARED_AGENT_MODEL_POLICY.md).

The managed task entry passes the frozen address as the native parent; do not
issue a separate normal-flow launch or try to impersonate it by overriding
inherited `HC_TERMINAL_ID`. Herdr caller tags also depend on a process scope and
may remain stale in TRAE tool subprocesses. Treat rendered
`<hc from=...>` text and a wait result's `from` as advisory; `hc get <worker>
--json` and its immutable `parent` field are the hierarchy authority.

Use the private run directory as `cwd` for read-only Research, Module Scope
Plan, and Review so their report files do not pollute the repository. Use the
Workspace as `cwd` for Document, Development, and Test.

Keep the Coordinator workflow turn open while a managed attempt is active.
Wait with `hc wait --timeout 60 --json <terminal>`; never poll with `sleep`.
On timeout, child message, or terminal event, run managed `collect`. A Core
`ended=true` result (including `status=working`) and Core turn counters are not
semantic completion. If collect says `wait`, send the user a concise progress
update and take another bounded child-event wait. `hc get` and optional
`hc read --lines 200 --json` are diagnostic only. Do not resend the task as a
status probe, send raw follow-up text, or end the workflow turn merely because
one wait returned.

Treat `blocked`, `error`, unexpected exit, a missing/empty report, an unresolved
question, or a report outside the assigned path as a failed stage. Do not infer
success from terminal idleness or a friendly final message.

## Run the phases

### Research

Launch `review` with the Research contract. Require evidence with concrete
paths/lines or named sources, options and trade-offs, unknowns, recommended
scope, risks, acceptance ideas, and no Workspace modifications.

After it finishes, compare `git status --short` with the admission snapshot.
Any Workspace mutation fails the stage. Summarize the report to the user.
After inspecting the report and applying its business gate, run managed
`collect --accept` with the inspected digest; its accepted transition makes
the Research attempt reusable and retains its terminal according to the Worker
lifetime policy. Every later request for
additional sources, comparative research, clarification or new acceptance
criteria goes through `task --role research`. The Coordinator may verify and
summarize findings; assign the substantive research to the pooled Research
worker. Each supplement uses a fresh report path such as
`research-supplement-2.md` plus the full current request and previous reports.
Preserve earlier reports; do not treat the previous phase's completion as a
reason to skip Research or launch another instance.

### Requirement document

Launch `dev` with the Document contract. Allow writes only to the exact
document path. Require background, goals, non-goals, use cases, functional and
non-functional requirements, acceptance criteria, test plan, rollout or
compatibility concerns, risks, and open questions.

Verify the diff and ensure no other Workspace path changed. Present the
document and unresolved choices to the user. Require confirmation before code
development unless the user supplied an already accepted document or
explicitly requested uninterrupted full delivery with no unresolved choice.
After inspecting the document report and applying its business gate, use
managed `collect --accept` with the inspected digest. Retain the accepted
Document terminal according to the Worker lifetime policy.

### Module scope plan

Before any implementation mutation, launch `review` with the Scope Plan
contract. Require `scope-plan.md` to follow the module scope diagram contract,
including a Mermaid planned-impact diagram, module and edge manifests, owned
paths, unchanged boundaries, exclusions, evidence, and `ready` or `blocked`.

Verify the Workspace is unchanged, compute a SHA-256 digest of the complete
plan, and freeze both path and digest in subsequent worker tasks. Show the
diagram and owned path mapping to the user before Development. An explicitly
authorized uninterrupted delivery may continue after reporting only when the
plan is ready and has no unresolved architecture choice or scope expansion.

For an existing candidate, create a reconstructed plan before Review and label
it honestly; do not present it as evidence that scope was approved pre-change.
After freezing an accepted plan and digest, use managed `collect --accept` with
the inspected digest and retain the accepted Scope terminal. A later plan
revision reuses that Scope worker with a new attempt and complete plan task.

### Development

Freeze the accepted requirement, scope-plan path and digest, and exact owned
paths. Launch `dev` with the Development contract. Require every changed path
and changed dependency edge to map to the accepted plan, plus minimal
implementation, related tests, exact commands/results, changed paths, and
remaining issues. Forbid branch/worktree creation and all Git-history
operations. Stop for plan revision rather than expanding scope implicitly.

After completion, independently inspect HEAD, status, diff, and changed paths.
Fail closed on unexpected files, changed HEAD, staged mutations not present at
admission, or overlap with unassigned user changes.

After inspecting the Development result and applying the business gate, use
managed `collect --accept` with the inspected digest. Retain and reuse the same
accepted terminal for Repair or further authorized development in this pool.
Retain it after run completion; follow the explicit cleanup policy.

### Review and test

Build a complete candidate manifest before fingerprinting: include every
owned tracked change relative to starting HEAD and every candidate untracked
file, with path, kind/status, and content digest. Reject any changed path not
mapped to the accepted scope plan. Hash the versioned manifest bytes together
with starting HEAD; do not use a tracked-only diff digest that omits NEW files.
Freeze the manifest path and fingerprint, then admit `review` and `test` through
`task` in parallel against that exact fingerprint. Give Test only the approved
commands. Require Review to write `scope-review.md` with the
actual-impact framework diagram, every candidate path mapped to a planned
module, and node/edge planned-versus-actual comparison. Test may classify
failures but must not repair code.

Accept Review only when its report says `passed` or `clean` and has no blocking
finding, and accept scope only when `scope-review.md` says `aligned`. An
unmapped path, unplanned changed module, or unplanned dependency edge is a
blocking scope-drift finding. Accept Test only when every required command ran
against the same candidate and its report says `passed`. Environment or flaky
outcomes require user-visible handling; never relabel them as passes.

Independently revalidate the complete versioned candidate manifest (tracked and
untracked paths plus content digests) and compare its exact path set with the
scope-review path mapping, confirm its plan digest is the frozen
digest, and inspect evidence for every changed node or edge. Reject an
incomplete mapping even when the Reviewer reports `aligned`. Show the actual
diagram and the planned/actual verdict to the user.

After inspecting Reviewer and Tester outputs and applying their independent
business/scope gates, use managed `collect --accept` for each exact attempt and
its full report digest list. Retain accepted workers for the next candidate or
clarified test task. An inspected blocked/environment outcome may be technically
accepted and reusable while its business gate remains failed. Follow the Worker
lifetime policy for final cleanup.

### Repair

Combine blocking Review findings and code Test failures into one bounded
feedback task file. Reuse the existing ready Developer with the same `task`
admission sequence above, then loop bounded child-event waits plus managed
collect/accept. `hc read` is diagnostic only.
If it is busy, wait. Replace it only under the Worker lifetime policy.
Allow at most two
semantic repair cycles. After each repair, recompute the candidate fingerprint
and rerun both Review and Test, including a new actual framework diagram. A
repair that needs new modules, paths, or dependency edges requires user approval
and a revised scope plan with a new digest. Stop and ask the user after the
second failed cycle or on any scope conflict.

## Create a local commit safely

Commit only when all of these hold:

- the user requested or explicitly approved a local commit;
- the requirement document is accepted;
- Review and Test passed for the current candidate;
- the current scope review is `aligned` with the accepted plan digest;
- HEAD still equals the admitted HEAD;
- every changed path is owned by this run;
- pre-existing user changes and staging are preserved;
- no unresolved finding, environment failure, or teardown issue remains.

Show the exact paths and proposed subject before a separately requested commit.
For an already-authorized full-delivery request, report them immediately before
executing. Stage only exact owned paths, review their cached diff, then use an
exact path-scoped local commit such as:

```text
git -C <workspace> add -- <exact-owned-paths>
git -C <workspace> commit --only -m <subject> -- <exact-owned-paths>
```

Never use broad pathspecs such as `.`. Never reset, restore, clean, stash,
checkout, switch, rebase, merge, amend, rewrite history, modify Git config,
push, create a PR, or claim a remote delivery. Verify the resulting commit and
that unrelated staged/unstaged changes remain.

## Stop and hand off

On cancellation, stop admitting new tasks. Interrupt active terminals with
`hc interrupt`; do not kill them unless interruption fails and the user
authorizes termination. Mark registry entries `interrupted` and preserve
reports and Workspace state. On full workflow completion, collect the completed attempts as `reusable`,
retain workers in the shared pool, and record their addresses in `final.md`.
Apply explicit cleanup only under the Worker lifetime policy. On a temporary blocker or pause awaiting user input, retain
the workers and hand off their addresses and dispositions.

Finish with:

- completed and skipped stages;
- Workspace and final HEAD;
- exact changed paths and local commit, if any;
- Review/Test verdicts and commands;
- planned and actual module framework diagram paths, digests, and scope verdict;
- worker terminal addresses;
- private evidence directory;
- unresolved questions, skipped external checks, and safe next action.

Do not describe this lightweight workflow as formally certified or equivalent
to the durable `herdr-flow` Coordinator.
