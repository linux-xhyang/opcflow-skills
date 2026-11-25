---
id: herdr-workflows-009
title: Define Coordinator verification and acceptance strategy
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-002
  - herdr-workflows-003
  - herdr-workflows-005
  - herdr-workflows-006
  - herdr-workflows-008
---

## Question

Which unit, contract, fake-Core, live-Core, interruption, dirty-workspace,
concurrency, failure-routing, and end-to-end scenarios are required to accept
the implementation without allowing nondeterministic agent output to make the
test suite flaky?

Coverage must include missing and invalid Artifact candidates, the single
format-repair allowance, schema-version pinning, evidence digest mismatch, and
Review/Test fingerprint mismatch.

Provider coverage must certify first-message delivery, OSC status/turn
progress, role-specific writable roots, blocked/auth detection, and invalidation
when an executable path, CLI version, or launch profile changes.

## Decision tree: round 1

Accepted: Q92 and Q93 as recommended.

### Q92: deterministic automated-test boundary

Recommended: repository unit, component, contract, interruption, and end-to-end
tests never invoke a real LLM or judge natural-language quality. They use fixed
Artifact/evidence fixtures, injectable clocks/IDs, temporary Git repositories,
scripted provider programs, and Fake Core/device adapters. Assertions cover
schemas, fingerprints, state/journal records, operations, Gate results,
capabilities, side effects, reason codes, CLI output, and exit codes. Real Agent
providers are tested only for transport/lifecycle/capability certification, not
semantic correctness.

### Q93: hermetic CI versus environment qualification

Recommended: merge-blocking repository CI requires no credentials, network,
default Herdr Core, developer repositories, or device. Isolated Live-Core tests
use a dedicated short session and deterministic mock role program. Real
Provider, local Project Profile, `spatial_runtime`, `pui_automation`, and device
checks are separate fingerprinted qualification gates run only in prepared
environments. A missing qualification never silently passes; deployment policy
must explicitly require a current matching record where that capability is
needed.

## Verified Core and Provider test boundary

- Local `hc` is 0.1.21 with OpenRPC 1.3.2 and protocol generation 1.
- Structured methods expose terminal launch/get/wait/send/interrupt, initial
  event snapshots and ordered updates, document CAS, stable terminal facts,
  first-message results, OSC status/turn, and normalized error kinds.
- A Fake Core can prove Coordinator requests, event/recovery interpretation,
  CAS conflict behavior, error mapping, operation receipts, and certification
  cache invalidation, but cannot prove PTY behavior or actual OSC emission.
- An isolated Live Core with a deterministic test program is required for
  framing, template readiness, PTY injection, OSC parsing, event reconnect,
  document persistence/CAS, interrupts, and terminal-loss behavior.
- Exact Provider certification additionally requires the real interactive
  executable/profile tuple. Current Trae CLI is 0.215.1-alpha.5 and exposes the
  planned flags, but help/version alone cannot certify OSC, auth/block handling,
  or permissions.
- Some event notification payload details are not explicit component schemas;
  implementation must capture sanitized isolated-Core traces rather than invent
  Fake-Core fixtures.

## Verified Project and device test boundary

- `smartest-task-manager` is the authority for PUI state, plan slots, claims,
  leases, scheduling, result writeback, and final-report validity. Workers must
  claim returned batches and reuse their worker/lease identity.
- Device occupation/reacquisition/release belongs to the local-runner protocol,
  not Coordinator or the main Tester prompt. The current runner uses a
  7,200-second lease without heartbeat and releases the device in `finally`, but
  failed final writeback can leave the TaskManager lease until expiry.
- PUI evidence spans TaskManager state, `.artifacts/local_runs/<run_id>/`, raw
  logs, snapshots, dumps/screenshots, and final HTML reports. A Test Artifact
  must reference and digest the authoritative subset rather than copy prose.
- `pico-device-runner prepare` replaces test APKs, starts instrumentation, and
  creates forwarding; `restore` must undo injected controller/key/fake-pose and
  forwarding state. Qualification must prove the paired teardown.
- The external device occupation helper path used by the runner is absent on
  the inspected Mac, so this host is not currently device-qualified.
- Current PUI instructions do not provide a blanket denylist for `pm clear`,
  reboot, uninstall, factory reset, broad deletion, or data overwrite. The
  Project Profile/test policy must add explicit prohibitions and approval gates.
- `spatial_runtime` builds are restricted to `just pack` and
  `just build_runtime`. Other root recipes include build/install, force-stop,
  file push, log/screenshot deletion, or incomplete restoration and are not
  implicit acceptance entry points.

## Decision tree: round 2

Accepted: Q94, Q95, and Q96 as recommended.

### Q94: required test tiers and gates

Recommended: define six explicit tiers. T0 pure unit and property tests; T1
filesystem/Git/schema/CLI component tests; T2 Fake-Core plus scripted-role full
Workflow tests; T3 isolated Live-Core tests with deterministic role programs;
T4 exact real-Provider certification; and T5 Project/device qualification. T0
through T3 are merge-blocking and credential-free. T4 and T5 are separately
fingerprinted qualification records required by deployment only when the target
profile uses those capabilities. No higher tier substitutes for a lower one.

### Q95: Fake-Core contract source and scope

Recommended: generate or validate request/response fixtures against the pinned
OpenRPC schema and use sanitized traces captured from isolated Core for
notifications not fully described by the schema. The Fake Core implements only
the adapter-used subset but scripts every first-message combination, OSC/turn
sequence, blocked/auth/question state, timeout/not-started/exit/loss, snapshot,
duplicate/late/missed event, CAS conflict, and stable Core error. Schema or
trace drift fails tests and requires explicit adapter compatibility review; the
test double never silently accepts unknown methods or fields.

### Q96: isolated Live-Core acceptance

Recommended: run a pinned `hc` binary in a short unique `HC_SESSION` with
temporary config/state and deterministic mock role/status-emitter programs.
Verify real `hc connect` framing, template first-task injection,
sent/started facts, OSC 7501 parsing and turn advancement, parent/labels,
snapshot/reconnect/missed recovery, document persistence/CAS across connections,
wait/interrupt/exit/holder-loss behavior, and identifier/socket constraints.
The harness may start/stop only its isolated Core, proves teardown, and never
reads, restarts, or mutates the operator's default Core.

## Decision tree: round 3

Accepted: Q97, Q98, and Q99 as recommended.

### Q97: exact real-Provider certification matrix

Recommended: certify every distinct provider launch/capability profile used by
an enabled role, rather than certifying only a provider name or one happy-path
role. Run the probe against a synthetic repository and Attempt root inside the
isolated Core. The certification key covers the Core executable/version,
OpenRPC and protocol generation, provider executable realpath and binary
digest, reported CLI version, resolved launch-profile and permission-profile
digests, OS/architecture, and probe-suite version. Each distinct profile must
prove first-message delivery, working to done/idle OSC progress with advancing
turn, allowed Artifact/scratch/source/Git operations, rejection of forbidden
writes and Git operations, detection of auth/trust/permission/question blocks,
termination, and observer reconnection. Semantic answer quality is never part
of certification. TRAE CLI is eligible only after this live matrix passes;
Claude and any other provider remain manual-only until their own exact tuples
pass. Any key change invalidates the record and fails closed, with no silent
cross-provider fallback.

### Q98: Project Profile and Spatial Runtime build qualification

Recommended: split Project qualification into a read-only structural check and
explicit capability runs. The structural check resolves and pins the target,
analysis-skill, and test-provider realpaths, repository identities, HEAD and
dirty baselines, applicable instruction/Skill digests, role scopes, command
allowlists, generated roots, and teardown obligations without running a build
or changing any repository. A build capability is qualified separately only
when explicitly requested in a prepared caller-provided checkout; the first
version never creates a worktree. For `spatial_runtime`, the only legal build
capabilities invoke exactly `just pack` or `just build_runtime`, each producing
its own fingerprinted result. The harness captures before/after manifests,
allows writes only in declared generated/output roots, reuses the same Herdr
terminal through long waits, and never resets, cleans, stashes, or absorbs
pre-existing changes. An undeclared command, instruction/profile drift,
overlapping dirty path, or out-of-scope write fails qualification rather than
trying another recipe.

### Q99: PUI TaskManager/device qualification and destructive-operation policy

Recommended: device qualification uses a dedicated known-safe fixture through
the real `smartest-task-manager` plan/claim/lease/writeback protocol and the
declared local-runner entry point. It must prove device occupation,
reacquisition, evidence indexing, final TaskManager writeback, paired setup and
restore, lease/device release in failure paths, and before/after state equality
for every reversible mutation. `--keep-device` is forbidden. The first-version
automation absolutely forbids application-data clearing (`pm clear`), factory
reset, reboot/bootloader transitions, broad or recursive deletion, unscoped
uninstall, and overwriting user/device data. Profile-scoped operations such as
installing or replacing named automation APKs, force-stopping named test
packages, port forwarding, and clearing logcat require an explicitly declared
dedicated/disposable-device capability; otherwise they also fail closed.
Injected controller, key, pose, and forwarding state must always be restored.
The current Mac cannot pass this tier until its external device-occupation
helper exists, and the current runner cannot pass on a non-disposable device
while it clears logcat or replaces APKs without restoring their prior state.

## Decision tree: round 4

Accepted: Q100, Q101, and Q102 as recommended.

### Q100: deterministic scenario catalog and coverage ownership

Recommended: maintain one versioned, machine-readable acceptance-case catalog
whose stable case IDs map every invariant and every `human_required` reason code
to a minimum test tier, scripted inputs, expected Gate/state/journal outcome,
operation counts, side effects, and CLI exit class. It must cover: missing,
malformed, schema-invalid, wrong-version, wrong-envelope, escaping, missing, or
digest-mismatched Artifact/evidence candidates; exactly one format-repair send
and escalation after a second invalid candidate; all Analysis, Change, Review,
Test, and Commit Gate branches; both Review/Test completion orders and all join
combinations; one Test environment retry; combined feedback; Repair Cycles one
and two followed by exhaustion; fingerprint, Cohort, dependency, instruction,
and dirty-workspace drift; and crash/recovery at every durable operation
boundary, including uncertain delivery/effects, live-terminal reuse, duplicate,
late, and missed events, CAS conflict, cancellation, teardown, and commit
reconciliation. T0/T1 prove pure invariants, T2 proves full scripted Workflows,
and T3 repeats only the transport/lifecycle cases that require a real Core.
Every stable reason code must have at least one deterministic negative test;
higher tiers never compensate for a missing lower-tier case.

### Q101: qualification records, fingerprints, and freshness

Recommended: every T4/T5 attempt writes an immutable, versioned JSON record
containing its full certification key, start/end times, outcome, probe/case
versions, exact commands, sanitized transcript and evidence digests, setup and
teardown facts, and failure reason. Passing and failing history is retained;
the cache points only to the newest valid pass, and a later failure for the
same key revokes that pass. Provider certification expires after seven days
even when its static key is unchanged, and every Run still performs a
lightweight auth/readiness preflight. Project structural and build records do
not expire by time, because any Project Profile, binding, repository HEAD,
instruction, Skill, toolchain, command, or output-policy digest change creates
a different key. Device certification is bound to the exact device,
firmware/build, TaskManager, runner, occupation helper, test policy, and
teardown probe, expires after 24 hours, and also requires a per-Run lease and
baseline preflight. A deployment policy may require shorter freshness but may
not silently extend these defaults.

### Q102: fixture governance, failure evidence, and retry policy

Recommended: checked-in Fake-Core, Artifact, Git, and Workflow fixtures are
generated or validated by explicit tooling, schema checked, sanitized, and
updated only through a reviewed diff; tests never auto-bless new responses.
Deterministic tests use injectable clocks/IDs and record every property-test
seed. A failure bundle retains the case ID, seed, scripted event stream,
temporary-repository manifest, sanitized stdout/stderr or RPC trace, Run
state/journal, operation ledger, and resulting Artifact/evidence digests.
T0-T3 have no automatic retry: a timeout, crash, or ordering mismatch fails the
run, and a diagnostic rerun cannot convert the original result to pass. T4/T5
reruns are explicit new attempts that retain and, for the same key, supersede
the earlier result. Secret-redaction checks are themselves merge-blocking, raw
provider credentials or user/device content are never retained, and an
underspecified Core trace cannot become a golden fixture without explicit
adapter review.

## Decision tree: round 5

Accepted: Q103 as recommended.

### Q103: final merge and deployment acceptance predicate

Recommended: distinguish repository merge acceptance from target-profile
deployment qualification and generate one versioned, content-addressed
`acceptance-manifest.json` for each decision. A revision is merge-acceptable
only when T0-T3 all pass for the same source revision, lock/dependency set,
schema set, fixture set, acceptance-case catalog, Core contract, and every
declared Coordinator host platform; every required case ID ran, all stable
reason codes are covered, and there are no unexplained skips, expected
failures, flakes, retries converted to pass, or redaction failures. The first
declared host is `darwin/arm64`; an untested platform is unsupported rather
than implicitly accepted.

A target Project Profile is deployment-qualified only when that exact
merge-acceptable revision additionally has current matching T4 records for
every enabled provider launch/capability tuple and current matching T5 records
for every required Project, build, test-provider, and device capability, with
successful teardown proof and per-Run readiness checks. A capability absent
from the selected profile is explicitly `not_applicable`; a required missing,
expired, failed, skipped, or superseded qualification fails closed. T4/T5 may
be unavailable without blocking a repository merge, but that revision cannot
run the affected deployment profile. The manifest records all input digests,
test/qualification record references, supported host, outcome, and exact
failure reasons. No human waiver can relabel a failing or incomplete manifest
as accepted in the first version; an exceptional manual deployment remains
outside `herdr-flow` automation and audit claims.

## Resolution

Adopt the six-tier deterministic verification and environment-qualification
model in the
[Coordinator Verification and Acceptance Contract](../../../herdr-flow/TEST_ACCEPTANCE.md).

T0-T3 are credential-free and merge-blocking: pure/component tests, strict
Fake-Core full Workflows, and an isolated Live Core with deterministic role
programs. T4 certifies exact real-Provider launch/capability tuples; T5
qualifies exact Project, build, test-provider, and device capabilities. The
acceptance-case catalog covers every Gate branch, stable escalation reason,
repair/retry boundary, concurrency order, recovery boundary, and teardown
obligation. Qualification records are immutable, fingerprinted, freshness
bounded where environment state can drift, and fail closed.

Repository merge acceptance and target-profile deployment qualification remain
separate predicates in a content-addressed acceptance manifest. The first
declared Coordinator host is `darwin/arm64`; an untested host is unsupported.
No real Provider, Spatial Runtime build, or device qualification was performed
as part of this planning ticket.
