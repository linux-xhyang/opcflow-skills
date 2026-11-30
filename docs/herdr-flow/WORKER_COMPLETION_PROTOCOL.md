# Managed Worker Completion Protocol

Normal Herdr Simple phase tasks admitted through `opc-agent-model task` use a
versioned completion protocol. Before delivery, admission freezes the actual
rendered dispatch path/content digest, complete report list and primary report
in a structured sidecar, registry delivery, and pool pending task. The generated
footer is a worker-visible copy, not authority obtainable by scanning raw marker
text. Admission requires absent report paths inside the run evidence directory
and binds the current pool lease, worker instance, immutable Coordinator,
verified native TRAE thread, and exact native turn observed at dispatch.
The outbound Core call consumes the same bounded in-memory snapshot that passed
the final admission/fresh-report check, and its recorded `task_digest` must
equal the frozen digest. Managed intent and launch operation identity are
durable before a row or launch is exposed; missing metadata is ambiguity, not
permission to fall back to legacy delivery.
After an initial Core submission, a missing receipt is never retryable even if
model binding later succeeds. Only an exact never-started `managed_reuse`
pending intent in its admitted phase, with matching row, model, terminal, task
and admission identities, may reach the one send boundary. A same-body retry
must also repeat the admitted stage and candidate fingerprint; a missing or
changed reviewer/tester fingerprint remains a non-send and preserves the
original attempt.
An authentic initial `first_message` receipt is first written to a policy-owned
durable journal keyed by the frozen role/attempt/operation. The journal includes
the admission, owner, creation instance, dispatch and immutable-byte tuple and
cannot be overwritten when the unchanged helper replaces pool pending state
with `recording` and `prepared`. On an interrupted registration, including an
active row with no receipt, a later invocation may register or attach only the
same still-owned instance and unchanged tuple; it never repeats the initial run.
The exact journal is selected under the role-pool guard before fresh-output
validation, so an already-started worker may finish its originally admitted
reports while attachment is interrupted. Only the journal's original request,
role, attempt, operation, owner, instance, dispatch, task digest and report list
receive that authority. The actual pending task and registry row must equal one
precise producer state before recovery writes anything: the policy's initial
`launching` tuple before or after its journal pointer, the helper's exact
`recording` or `prepared` tuple, the policy's exact managed `prepared` tuple
before or after receipt attachment, or the canonical recovered `prepared`
tuple. The ordinary writer and recovery build the policy tuples from the same
frozen journal fields; absent pointer fields are accepted only in their exact
pre-pointer state, never as arbitrary optional fields. A conflicting field is
never overlaid. Before its first write, recovery also requires the complete
unassociated reservation or complete associated worker slot, the live launch
labels, and the frozen Coordinator identity to match the journal. Journal
recovery records native capture as `unknown` unless
dispatch-time native evidence was genuinely observed.
If that authentic initial journal remains unlinked after the original instance
is explicitly finished and its lease released, both normal task admission and
the low-level start path fail closed before any new Core operation or managed
admission mutation. The original receipt and evidence remain unchanged pending
audited operator resolution; release alone does not authorize journal
replacement, a different task, or synthesized native capture.
If the exact original request selects that journal but its saved
`first_message` is absent or malformed, recovery returns
`verification_required` without falling through to ordinary admission writes.
It does not infer an ACK, allocate a replacement dispatch, or alter the saved
journal, pool, or registry evidence.
Reuse
admission similarly freezes preflight/dispatch identity before calling the
helper. If the helper durably records a valid receipt but policy attachment is
interrupted, the exact receipt may be linked after revalidating the original
operation, owner, bytes, digest and pending tuple. Missing or conflicting
evidence remains unknown and non-retryable.

Retained alias-started workers are revalidated using their registered random
launch token, current foreground argv/PID/owner and OSC title, and a unique
exact native `thread/list` name with matching cwd/provider/source/creation time.
Incomplete pages, collisions, changed instances and unregistered aliases fail
closed. Handoff retains the original token. This is a launch challenge; ordinary
titles and inherited inbox paths cannot activate alias identity. Native `resume`
UUIDs continue to use the existing direct identity path. A plain non-resume CLI
process cannot be proved by the current primitives: `TRAECLI_THREAD_ID`,
`TRAECLI_SESSION_INBOX`, cwd, creation time and `HC_TERMINAL_ID` may all be
inherited together from one parent, so even exact agreement on an unchanged PID
is not ownership evidence. It fails closed as `action_required` unless an exact
resume argv or the registered physical-origin nonce/instance proof is available.
Model and completion authority use that same reobserved resolver.
Cross-run alias evidence comes from the registered physical origin, not a
same-role cache in the current run. A pre-bootstrap launch event is usable only
when uniquely present in that origin and consistent with the current terminal
instance/native binding. Runtime-specific addresses or UUIDs are not generic
authorization. Worker and Coordinator ownership use the same read-only current
instance resolver.

Report paths are checked by rooted directory-fd walks. Every assigned parent and
leaf is examined without following symlinks; collection opens the leaf
nonblocking, requires a regular file, streams its digest, and compares inode,
device, size, mtime, ctime, and a second rooted lookup. FIFO/device input cannot
hang collection, and a replaced parent/leaf cannot redirect evidence. Dispatch,
sidecar, pending metadata, footer identity, and reports must continue to match
their frozen digests and paths on notify and collect.
Lexical `..` is rejected before normalization; only the fixed platform aliases
`/var` to `/private/var` and `/tmp` to `/private/tmp` are supported.

## Worker notification

After writing all assigned reports, the worker invokes the generated
`opc-agent-model notify` command once. The helper revalidates the active attempt,
lease, owner, native turn and report files. It durably claims one receipt before
one conditional, unforced advisory send to the frozen Coordinator. Creation or
safe reuse of the receipt directory is fsynced in the run directory before the
first outbound claim/send. A valid Core SendResult must be an object with an
integer `turn` in the unsigned 64-bit range. Optional `started`, when present,
is exactly `true`, `false`, or `null`; absence and all three values mean the
advisory was submitted and are recorded as `sent`. `false`/`null`/absence are not proof of
nondelivery. Timeout, non-object, missing/malformed fields, or opaque errors are
recorded as `unknown`. Existing, corrupt, or abandoned claims are never resent.
A crash after the durable claim can therefore lose the advisory by design.

Notification is not task completion, user receipt, report approval, or a
business verdict. A blocked or unsendable Coordinator leaves collection as the
authoritative recovery path. Notify reads the owned foreground process and the
existing per-user Core/daemon sockets. If the TRAE sandbox asks for local
process/socket permission (including a `ps` preflight), the worker requests it
for that invocation once. Permission denial is a recorded unsent/unknown outcome:
there is no `--force`, global permission change, automatic retry, or raw-send
bypass.

## Coordinator collection

Use `opc-agent-model collect --run-dir ... --role ... --attempt ...
--dispatch-id ...` after each bounded child-event wait. `ready` requires the
same current lease and terminal instance, confirmed task delivery, the admitted
native turn as the latest turn with status `completed`, compatible Core
`idle`/clean TRAE `done`, and fresh nonempty regular reports. Native
`inProgress`, or native completion while Core still says `working`, returns
`wait`. Core counters and `hc wait ended=true` are never turn identity.
Core blockers are surfaced before native waiting, and inspect/accept use the
same readiness predicate. The Coordinator keeps its workflow turn open and
loops bounded child-event waits plus collect; it never resends a task as a
status probe or spins on unrelated counter advances.
The post-send child-event wait is advisory and short. Its timeout does not
consume the independently reserved final native-read slice; Core CLI/socket
setup, writes and proxy close share absolute bounds. If the final slice expires,
capture remains `unknown`; neither task nor notification is resent and the
original worker/reservation stays intact.
The helper's nested model gate uses the same policy-owned absolute deadline and
backend, including Coordinator/worker gets, process/nonce checks and native
model readback. This context is scoped to one call; ordinary model checks retain
their default bounds. An explicit helper `wait` returned before a delivery claim
is a proved no-send: the exact admitted reuse attempt returns to `admitted` and
may resume once. Exceptions, missing/malformed results, and valid submitted
receipts with `started=false`/`null` are not no-send evidence.

After reading the reports and applying every requirement, candidate, scope,
review and test gate, repeat collect with `--accept` and every returned
`--report-digest`. Acceptance rechecks the same facts and bytes, then uses the
existing registry/pool reusable transition. It releases only the technical task
reservation; a failed report remains a failed business gate.

Accept reobserves lease/owner/instance, delivery, exact latest native turn,
Core readiness, and report bytes as late as possible. Core/native state is
external and cannot be committed atomically with local registry/pool files;
the implementation narrows this unavoidable boundary by immediately invoking
the existing reusable transition while retaining the pool guard. A later
external change remains diagnostic non-success evidence, never a silently
waived business or scope gate.

`task` returns stable `attempt` and `dispatch_id` plus current delivery metadata
for both first launch and reuse. Persist them. After Coordinator resume, locate
the one active registry row and require the same pair and managed metadata in
the pool pending task; do not guess from labels, filenames, newest reports, or
footer searches.

### Audited v2 native-turn reconciliation

Ordinary collect never fills a missing dispatch-time native turn. For an
immutable v2 reuse attempt whose original `native_capture` remains `unknown`, a
Coordinator may explicitly run `collect --accept --reconcile-native-turn
<expected-uuid>` with every current report digest. This recovery revalidates the
strict `started=true` business receipt, lease, owner, instance, bound thread,
frozen admission and reports. It reads exactly the newest full native turn
(`limit=1`, descending), requires the named turn to be current and `completed`,
requires the returned view discriminator to be `full`, validates every item
envelope against the generated discriminator set with a nonempty string item
ID, and requires exactly one complete text user input. A typed cursor to
older history is not traversed. Core readiness and explicit-turn eligibility
are checked before proof mutation. Comparison uses the admission-time verified
snapshot; a final locked recheck rejects replace/restore races and changed
pending/delivery tuples. The original complete registry row is the immutable
baseline before, during, and after the full-input audit. Reports and the locked
task are hashed before the exact Core terminal is fetched again through the
backend. That current observation must retain the admitted instance, immutable
parent, lease and native owner before its readiness and the latest native turn
are accepted immediately before proof publication. The user text must equal the frozen dispatch bytes. The only
tolerated conversion is removal of exactly one final LF. The proof stores
source, time, payload digest and conversion, not reasoning/output or process
environment, and preserves original unknown-at-dispatch fields. Pre-v2
attempts, initial launches, stale/malformed turns, substring/generic-trim
matches and incomplete report evidence remain ineligible.
The recovered thread must equal the dispatch-time `native_preflight` thread and
the current binding; a current binding never substitutes for missing provenance.
Proof is first durable as `staged`, which ordinary collect ignores. The same
explicit accept reobserves instance, Core readiness, exact latest turn, full
delivery/pending tuple, immutable dispatch bytes and report digests, then writes
a shared-pool completion guard containing that exact tuple before marking the
attempt reusable. Task admission, handoff/adoption and model bind/apply/readiness
all fail closed while the guard exists. If the process stops after the real
reusable write but before proof commit, only the same explicit accept with the
same turn and report digests can finish that local transition; it never resends
task or notification. The staged proof durably carries its original complete
row/delivery/receipt, pending, admission and immutable task identity snapshot;
the in-memory transition retains the complete write-time proof record, including
the selected thread/turn, audited input digest, conversion and snapshot. Every
final context check and guard preparation requires the disk proof to equal that
original record; matching proof IDs never authorize replacement evidence.
Guard preparation reconstructs the row with the original proof, not a reread
substitute. Recovery after proof commit derives the sole permitted
committed delivery from the guarded staged delivery: only the proof state,
recorded commit timestamp and matching reconciled native IDs may differ. Before
mark, proof commit, or guard clear, recovery also reobserves the frozen
Coordinator through the current identity resolver and requires its native
thread to equal the pool descriptor. The real reusable helper writes the row
before separately clearing pool pending state. Its exact intermediate
`reusable` row plus the guard's unchanged original pending tuple is recoverable:
recovery performs only the missing pending clear through the existing pool API.
Any other non-null pending tuple fails closed. Once the proof is committed,
every non-null pending tuple fails closed, including a byte-identical restored
copy of the former guarded pending state. The guard is cleared only after the
reusable row, pending clear and complete `committed` tuple are all durable.
External Core/native observation still cannot be atomic with local files, but
the local mark/commit ordering is recoverable.

## Recovery matrix

| Observation | Action |
| --- | --- |
| `wait` | Keep the workflow turn open; bounded wait, then collect again. |
| Notification `sent`, `unknown`, denied, or absent | Collect identically; never resend notification. |
| Missing native turn after confirmed v2 reuse delivery | Preserve evidence; only explicit full-input audited reconciliation may recover it. |
| Helper returned explicit pre-send `wait` with no delivery | Preserve the same admitted attempt; wait for readiness, then resume once. |
| Authentic receipt exists but admission attachment was interrupted | Audit-link the exact saved operation/receipt/digest tuple; never resend. |
| Unknown delivery or owner/lease mismatch | Preserve evidence and worker; reconciliation must not waive it. |
| Report digest changes before accept | Reinspect the report and use a new collect result; do not waive the mismatch. |
| Legacy attempt without structured admission/native evidence | Stop managed notify/collect and record `transition collection required`; the Coordinator may inspect that preserved old attempt through an explicit auditable transition path, never by inventing v2 evidence. |
| Accepted failed/blocked report | Worker can be reusable, but the phase gate remains failed. |

The protocol cannot force worker invocation, guarantee advisory reception,
authenticate arbitrary same-user callers, prevent unsupported raw `hc` input,
or keep an outer Coordinator turn alive. The skill owns the bounded wait loop
and semantic report review. Concurrent out-of-band prompts break the bounded
latest-turn causality assumption and must be treated as unsupported evidence.
