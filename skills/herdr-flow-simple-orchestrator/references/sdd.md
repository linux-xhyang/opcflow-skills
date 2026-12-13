# SDD entry, routing and delivery procedure

This procedure is part of Herdr Simple Flow. The Coordinator executes it; reading
global rules or this file does not run commands. It governs document-only tasks
as well as development/review/test. Roles and native hc orchestration stay the same.

## 1. Bind once before selecting a final Output

After verifying the initiating Core terminal, execute the backend bind command.
Use that terminal explicitly so a tool environment cannot accidentally bind a
different CLI. Capture successful stdout as JSON, read it, and save the entire
response in the unique control run directory as `sdd-context.json`.

```text
opc-specs --request {"op":"bind","terminal":"VERIFIED_PARENT"}
```

`VERIFIED_PARENT` is an example placeholder; replace it with the already-known
address. Avoid shell interpolation of arbitrary prompts or JSON. Structured argv
or `--stdin` is preferred for payloads. Log the command, receipt and context path.

The JSON must have `schema_version=1` and an explicit `binding` key. A non-null
binding names the actual spec directory and stable identity. Null is an explicit
ordinary mode: no active is required, no automatic spec creation, no later rebind.
The cwd root comes from that CLI's hc metadata, not saved Space.folder or Git.
Show the resolved spec directory or ordinary mode to the user.

Backend unavailable is a distinct failure, not a successful null bind. Follow the
global ordinary-task fallback, record unavailability and never fabricate a
successful receipt. Explicit SDD output waits for a working backend. The normal
installed backend returns null/reason for unavailable cwd context.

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

Use discussion/spec kinds for those named artifacts, ticket for each ticket,
research for investigation/documentation notes, and report for scope/review/test
reports. Reuse the caller's requested content template; kind controls placement.

## 3. Worker contract and writes

Contracts contain `Flow: herdr-simple`, `SDD context`, `SDD route` and `Output`.
Missing/unreadable fields block final writes; report the reason to Coordinator.
Workers do not reinterpret absence as null or resolve current active themselves.
Source workspace remains the explicitly assigned code workspace.

For bound default output, use `opc-specs write` with the saved context's binding,
route kind/filename and content. It checks target identity and refreshes the index.
For user override or ordinary mode, write the exact routed path using the
authorized task's normal tools. Preserve existing output permissions and scope.
After each artifact, report the actual absolute path; do not report an intended
path when the file was written elsewhere.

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
mismatch blocks acceptance even when a worker says READY/done. Do not re-label
Coordinator output as user override to make verification pass.

On a mismatch, keep the existing file, report the exact discrepancy and request
a bounded correction using the original context/route. On success, still review
content and other task criteria. Refresh the original bound index if needed;
index failure preserves the artifact and is reported explicitly.

## Limit

Global instructions, this procedure and worker contracts remain cooperative agent
rules. The backend enforces calls through its routing/write/verification entry,
not arbitrary hc programs or file tools. This is not a second workflow engine or
a filesystem sandbox. Never describe it as universal interception.
