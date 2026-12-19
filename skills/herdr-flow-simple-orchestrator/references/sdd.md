# SDD entry, routing and delivery procedure

This procedure is the authoritative definition of SDD rules for agents. It is
part of Herdr Simple Flow and the Coordinator executes it; reading the global
default rule, this file or a skill does not run commands. It governs
document-only tasks as well as development/review/test. Roles and native hc
orchestration stay the same: SDD reuses the flow's role workers, task contracts,
scope, review/test and report acceptance, and adds requirement artifacts and
stage inputs/outputs. Stages are triggered by the user. SDD is not a second
workflow or state machine, and spec management adds no Git, worktree, commit or
deployment authorization.

Direct user invocation of any third-party output skill (wayfinder, research,
to-spec, to-tickets, implement-spec and any later one) uses this same entry gate.
The Coordinator performs bind and route before the skill's storage or
child-dispatch steps; the skill's name does not exempt it from the gate. The
skill's concrete work is dispatched to the appropriate role worker; the
Coordinator does not perform the skill's steps itself.
Natural-language feature and repair requests use the same flow, even when short
or following completed discussion/wayfinding. Use prior decisions as inputs,
complete the applicable stage entry and role contracts before source edits, and
inherit an existing business-task binding when continuing the same task. An
independently started task resolves its binding again.

## 1. Bind once before selecting a final Output

After verifying the initiating Core terminal, execute the backend bind command.
Use that terminal explicitly so a tool environment cannot accidentally bind a
different CLI. Capture successful stdout as JSON, read it, and save the entire
response in the unique control run directory as `sdd-context.json`.

```text
opc-specs --request {"op":"bind","terminal":"VERIFIED_PARENT"}
```

`VERIFIED_PARENT` is an example placeholder; replace it with the already-known
address. When the absolute CLI cwd is already known, pass it as `workspace`
instead. Avoid shell interpolation of arbitrary prompts or JSON. Structured argv
or `--stdin` is preferred for payloads. Log the command, receipt and context path.

The project root is that CLI's own cwd. The backend resolves it from
`HC_TERMINAL_ID` or the supplied terminal: it queries `hc get`, checks the
returned address, and reads the CLI's live `foreground.cwd`; only when the live
cwd is missing does it use the terminal's `cwd`. Only `.herdr/specs` under that
root is accessed. The default Space.folder, Git metadata, parent directories,
other terminals and the process cwd are never used to infer the root.

The JSON must have `schema_version=1` and an explicit `binding` key. A non-null
binding names the actual spec directory and stable identity. Null is an explicit
ordinary mode: no active is required, no automatic spec creation, no later
rebind, and the task keeps its ordinary skill path, which covers small temporary
changes. Show the resolved spec directory or ordinary mode to the user.

Keep three outcomes apart:

- **Bound**: `binding` is an object. Later stages and workers of the same task
  inherit it, and switching active does not change the task's target.
- **Explicit null**: `binding` is `null`, with the backend's `reason` (no active,
  or the CLI cwd is missing, invalid or unsupported). Ordinary tasks keep
  running. A task that explicitly requires SDD output reports the missing
  context. Simple Flow still routes a fixed ordinary Output and verifies
  delivery.
- **Unavailable**: the backend is not installed or the bind command fails. This
  is a failure, not a null bind. Record the unavailability, never fabricate a
  successful receipt, let ordinary tasks continue, and block explicit SDD output
  until the backend works.

A missing or unreadable context record, or one without the `binding` key, is
none of these: it is an incomplete contract (section 3).

Control run directories contain receipts/context/logs; their existence does not
authorize using them as final artifact directories while bound.

## 2. Route every artifact through the saved context

Execute `route` before writing a final artifact or dispatching a worker. Inputs:

- `context_file`: the absolute saved bind JSON, or `context`: that complete JSON.
- `kind`: discussion, spec, ticket, research or report.
- `filename`: one safe filename for ticket/research/report kinds.
- `fallback_output`: an absolute path for explicit ordinary mode, if needed.
- `user_output`: only when the user literally requested a path, `{path, quote}`.

Example payload for a generic researched document:

```json
{
  "op": "route",
  "context_file": "/absolute/run/sdd-context.json",
  "kind": "research",
  "filename": "feature-notes.md",
  "fallback_output": "/absolute/run/feature-notes.md"
}
```

Bound mode always selects the original spec directory's artifact path. The
Coordinator's fallback cannot override it. Missing context or missing binding
key is incomplete, not null. A changed/deleted original binding is an error;
never replace it with the new active or reconstruct its old directory.

User explicit paths have priority, but record the original quote containing the
literal path. A path invented in a worker contract, run log, or skill default is
not user_output. Relative user paths resolve against the saved entry root.

Read the successful route JSON and save it as an absolute per-artifact route
record. Its `path` is the exact Output. Do not independently reconstruct or
replace the path. Pass both record paths and Output in the worker contract.

The five kinds place artifacts; content follows the caller's template:

| Kind | Artifact | Location under a bound spec |
| --- | --- | --- |
| discussion | Confirmed decisions, rationale and open questions | `discussion.md` |
| spec | Requirement and design spec | `spec.md` |
| ticket | Each independent implementation ticket | `tickets/` |
| research | Investigation and evidence notes | `research/` |
| report | Scope, review, test and acceptance reports | `reports/` |

Reuse the caller's requested content template; kind controls placement. The
whole `.herdr/specs` tree is local output and is not committed to Git.

### Third-party storage and local trackers

Treat skill-selected repo notes, `docs`, `.scratch`, outside-repo paths and
external trackers as defaults, not user overrides. With a valid binding, generate
every artifact route before creating a local tracker or dispatching research.
The bound spec is the local tracker/output location: without an explicit user
external destination, no separate tracker setup or publication to an external
service is needed. With explicit null, keep the ordinary skill destination
through a saved route. User-requested destinations still use the literal path
and quote. A run directory may hold control records; a final research note is a
routed artifact.

For wayfinder, use the existing `research` routing bucket with distinct flat
filenames. These examples are filename conventions, not new backend kinds:

| Artifact | Example filename |
| --- | --- |
| Map | `wayfinder-virtual-mesh-dump-map.md` |
| Local tracker operations | `wayfinder-virtual-mesh-dump-tracker.md` |
| Decision ticket | `wayfinder-virtual-mesh-dump-decision-mesh-access.md` |
| Research findings | `wayfinder-virtual-mesh-dump-research-mesh-access.md` |

The effort prefix groups one map and avoids collisions with other maps. Preserve
the original map/ticket templates and `wayfinder:*` labels, stable ids, parent,
assignee/claim, blocked_by edges and resolution. Use the local Markdown tracker's
metadata conventions and update links to the actual routed filenames. Decision
tickets remain planning decisions; `ticket` is for implementation slices. A map
is a separate research artifact and never replaces `spec.md` or `discussion.md`.

For other skills, select an existing kind and independent safe basename in the
contract before writes: general research and `research` findings use research,
`to-spec` uses spec, and `to-tickets` implementation slices use ticket. A
routing bucket does not change the document's semantics, confirmation steps or
tracker metadata. The current backend supports flat filenames only; a nested
tracker layout needs a separate backend change, so a new artifact type names an
existing kind and an independent filename in its contract instead of letting the
skill default create an unsupported nested directory.

## 3. Worker contract and writes

Contracts contain `Flow: herdr-simple`, `SDD context`, `SDD route` and `Output`.
For a business document, development, review or test task, the contract also
lists the absolute path of this procedure under Skills, and the worker reads it
before work: the global default rule carries no SDD rules, so the contract is
where a worker receives them.
Missing/unreadable fields block final writes; report the reason to Coordinator
and complete the contract first. Workers do not reinterpret absence as null,
resolve current active themselves, or re-query the cwd to replace the entry root.
Source workspace remains the explicitly assigned code workspace.
This applies to every child, including third-party background/research agents
and `spawn_agent` with a fresh context; a new context receives these records
explicitly. Reuse Simple Flow role workers; any child already running through
another mechanism receives the same saved records and delivery checks. For
research, say "source read-only; may write the specified report" and give its
exact routed Output; the report write permission and the path must agree. The
child never replaces the parent's binding with its own cwd or chooses its own
directory. The `implement-spec` task graph runs through the same Simple Flow
roles and task contracts; it does not create a worktree, branch or separate
worker pool on the third-party skill's behalf.

For bound default output, use `opc-specs write` with the saved context's binding,
route kind/filename and content. It checks target identity and refreshes the index.
For user override or ordinary mode, write the exact routed path using the
authorized task's normal tools. Preserve existing output permissions and scope.
After each artifact, report the actual absolute path; do not report an intended
path when the file was written elsewhere.

The write is guarded. When the original target was deleted, moved to the trash
or replaced by a same-named directory, stop and report; do not rebuild the
original target or write to the new active. A user-specified other path follows
the original task. After the document is written, refresh the static index with
the `index` operation carrying the same binding. An index failure keeps the
document and is reported as a failure. Backend operations and usage are listed
by `opc-specs --help`.

## 4. Verify before accepting delivery

```json
{
  "op": "verify-output",
  "route_file": "/absolute/run/feature-route.json",
  "actual_path": "/absolute/worker/reported/path.md"
}
```

The backend recomputes the expected route, checks the original binding when
bound, compares the actual path, checks the file and returns a digest when valid.
Read and record the result. `valid=false`, missing file, stale identity or path
mismatch blocks acceptance even when a worker says READY/done. Accept a delivery
only when `valid=true` and the content meets the acceptance criteria. Do not
re-label Coordinator output as user override to make verification pass.

On a mismatch, keep the existing file, report the exact discrepancy and request
a bounded correction using the original context/route. On success, still review
content and other task criteria. Refresh the original bound index if needed;
index failure preserves the artifact and is reported explicitly.

## 5. Development and acceptance basis

Discussion records confirmed decisions as it proceeds. Generate the spec
explicitly once the user confirms the shared understanding. Split tickets into
verifiable vertical slices with blocking relations, and save them individually
after the user confirms; saving tickets does not start development.

At the start of development or acceptance, execute `inputs` with the saved
binding and read the spec/ticket file digests. Compare the current spec and
tickets: a material difference updates the affected tickets first, and a
changed split is confirmed again. Reports name their input paths and digests.
After acceptance, recheck the input digests; a change during execution requires
renewed verification. When inputs change, earlier reports remain as historical
evidence and are not acceptance of the current version. When writing a report,
put the `inputs` it relies on in `provenance`; the backend stores the basis with
the report.

## 6. Report series, final summary and overview

Every new role report carries `report` metadata on the `write` request:
`schema_version=1`, a stable ASCII `task_id`, `role`
(developer/reviewer/tester/scope-plan/scope-review/coordinator), a positive
integer `round`, `artifact` (`attempt`|`final`), `verdict`, optional
`candidate_digest`/`cohort`, arrays `supersedes`/`joined_with` of safe report
basenames, and booleans `final`/`inferred`. The backend validates it before the
document write and stores `<filename>.report.json`. A structured report filename
must end in `.md`, and rewriting a report that already has a `.report.json`
without supplying metadata is rejected before the document mutates.

Coherence is enforced in both directions: `artifact=final` ⇔ (`final=true` and
`role=coordinator`); an authoritative final requires `inferred=false`; an attempt
requires `final=false`, a non-coordinator role and an empty `joined_with`. Never
infer the authoritative final from round number or mtime.

After the final reviewer and tester reports for a task verify `valid=true` against
the same candidate digest/cohort and pass, the Coordinator dispatches the document
role to synthesize `reports/final-<task-id>.md` and update `overview.md`. The final
summary records the task goal, accepted candidate/cohort, final implementation, the
reviewer and tester verdicts, residual risks/blockers and excluded verification,
and exact evidence links/digests plus a history table for r1…rN. The backend
enforces the join gate under the binding lock: a final requires nonempty
`candidate_digest`/`cohort`, and `joined_with` must reference existing regular
non-symlink `.md` reports with valid structured sidecars sharing the same
`task_id`/`round`/`candidate_digest`/`cohort`, each `artifact=attempt`,
`final=false`, `inferred=false`, and `verdict=passed` (`developer`/`scope-review`
may also be `complete`); at least one reviewer and one tester are required.
`supersedes` references must exist as regular non-symlink report basenames (legacy
or sidecar-less allowed). Verify both files before accepting task completion.
Earlier reports remain history; a failed later round is never the authoritative
final.

`overview.md` is a fixed bound artifact (`kind=overview`) holding the whole-spec
outline; the index renders it first as `overall-outline` and groups reports by
`task_id`, showing exactly one unambiguous authoritative final inline and raw
attempts under collapsed history. Legacy flat report filenames are grouped by
inferred `task_id`/`role`/`round` for display only (marked `inferred`, never final);
matching legacy entries merge into a structured series' history. Unparseable
reports go to 「未分类历史」. Multiple finals or invalid metadata are visible
warnings, not a silent selection, and always link to the affected raw reports.

## Limit

The global default rule, this procedure and worker contracts remain cooperative
agent rules. The backend enforces calls through its routing/write/verification
entry, not arbitrary hc programs or file tools. This is not a second workflow
engine or a filesystem sandbox. Never describe it as universal interception.
