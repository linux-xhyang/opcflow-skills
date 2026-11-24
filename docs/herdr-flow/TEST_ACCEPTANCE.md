# Coordinator Verification and Acceptance Contract

This contract defines how the first `herdr-flow` implementation is verified
without allowing nondeterministic Agent output to make repository tests flaky.
It separates merge-blocking deterministic tests from environment-specific
Provider, Project, build, test-provider, and device qualification.

It consumes the
[Artifact and Gate contracts](BUG_CONTRACTS.md),
[role and Provider policy](ROLE_PROVIDER_POLICY.md),
[Workspace safety contract](WORKSPACE_SAFETY.md),
[Run-state and recovery contract](RUN_STATE_RECOVERY.md), and
[Bug-loop concurrency contract](BUG_LOOP_CONCURRENCY.md).

## Invariants

- T0 through T3 never call a real LLM, require credentials, judge prose
  quality, use the operator's default Herdr Core, depend on developer
  repositories, or touch a device.
- Fixed fixtures, scripted role programs, injectable clocks and IDs, temporary
  Git repositories, and deterministic Core/device adapters drive assertions.
- Real Providers are certified only for transport, lifecycle, status, block
  detection, and capability enforcement. Their semantic answer quality is not
  a test oracle.
- A higher tier never substitutes for a missing lower-tier test.
- Missing qualification is not a pass. It may leave a revision mergeable, but
  it prevents deployment through every profile that requires that capability.
- Tests assert structured Artifacts, evidence digests, fingerprints, state,
  journal and operation records, Gate outcomes, side effects, reason codes,
  CLI output mode, and exit classes.
- Timeouts, retries, terminal status, process exit, chat text, and `hc send`
  notifications never prove a business Gate passed.

## Verification tiers

| Tier | Scope | Environment | Decision |
| --- | --- | --- | --- |
| T0 | Pure unit and property tests | In-process, fixed or recorded seed | Merge-blocking |
| T1 | Filesystem, Git, schema, state, journal, and CLI components | Temporary directories and repositories | Merge-blocking |
| T2 | Fake-Core plus scripted-role full Workflows | Hermetic process tests | Merge-blocking |
| T3 | Isolated Live Core plus deterministic role/status programs | Pinned local `hc`, isolated session and state | Merge-blocking |
| T4 | Exact real-Provider launch/capability profiles | Isolated Core, credentials and Provider service | Deployment qualification |
| T5 | Exact Project, build, test-provider, and device capabilities | Prepared checkout and, when required, dedicated device | Deployment qualification |

T0-T3 pass or fail a repository revision. T4 and T5 create immutable
qualification records for exact environment fingerprints.

## T0 and T1: deterministic logic and components

T0 covers canonical JSON, schema selection, fingerprinting, Gate truth tables,
counter and retry rules, event reduction, reason-code selection, state
transitions, operation identities, qualification keys, redaction, and
acceptance predicates. Property tests use a replayable seed and shrink to a
retained failure fixture.

T1 uses temporary filesystems and Git repositories to cover:

- atomic state and journal writes, replay, corruption, and digest checks;
- immutable Artifact acceptance and rejected-candidate retention;
- external evidence path confinement, existence, size, and SHA-256 checks;
- dirty baseline classification and exact task-owned path enforcement;
- candidate manifests, explicit renames, modes, symlinks, and fingerprints;
- exact-path staging and commit reconciliation without reset, stash, clean, or
  history rewriting;
- control inbox compare-and-swap and stale-request rejection;
- CLI human/JSON/JSONL output and stable exit classes;
- configuration precedence, Project Profile resolution, canonical paths,
  instruction and Skill digests, and command allowlists.

## T2: strict Fake-Core Workflow tests

The Fake Core implements only the JSON-RPC subset used by the Herdr adapter.
Its request and response shapes are generated from or validated against the
pinned OpenRPC schema. Notification shapes that are not fully specified by the
schema come only from sanitized traces captured by T3. The double rejects
unknown methods, parameters, fields, and unconsumed scripted interactions.

Scripts cover:

- every first-message combination, including sent, started, unknown, and
  explicit delivery failure;
- idle, working, done, blocked, and error status; turn advancement; and
  permission, question, and auth block classifications;
- wait status, output, message, timeout, not-started, exit, cancellation, and
  terminal loss;
- stable address, parent, and workflow/run/stage/attempt labels;
- initial snapshot, ordered updates, duplicate and late events, disconnect,
  missed notification, and fresh-snapshot replacement;
- document read/write success, stale-version conflict, reread/reconcile, and
  prohibition on last-writer-wins overwrite;
- normalized stable Core errors and unavailable/spawn/finished cases;
- send, wait, interrupt, and kill interpretation without blind replay;
- operation intents and receipts before and after injected Coordinator
  crashes;
- certification-cache invalidation when any key component changes.

Scripted role programs write fixed Artifact candidates and status sequences.
They never call an Agent, infer natural-language meaning, or delegate to a
child Agent. T2 exercises complete Bug Workflows, including concurrent
Review/Test joins, repair, recovery, cancellation, and commit.

## T3: isolated Live-Core acceptance

T3 runs a pinned `hc` binary with:

- a short unique `HC_SESSION`;
- temporary config, state, socket, and Artifact roots;
- deterministic templates and role/status-emitter programs;
- no Provider credentials, network, developer checkout, or device.

It verifies real:

- `hc connect` framing, protocol generation, and schema compatibility;
- template lookup, PTY launch, first-task injection, and sent/started facts;
- OSC 7501 parsing, status changes, and turn advancement;
- address, parent, and label persistence;
- event snapshot, ordering, disconnect/reconnect, missed recovery, and fresh
  snapshot behavior;
- document persistence and compare-and-swap across connections;
- wait, send, interrupt, exit, holder loss, and terminal-loss behavior;
- session identifier, socket path, and name constraints.

The harness owns only its isolated Core. It must prove process, socket,
temporary-state, and terminal teardown and must never inspect, restart, stop,
or mutate the operator's default Core.

Captured traces are sanitized and schema checked before they can seed T2.
Schema or trace drift fails T3 and requires an explicit adapter compatibility
review; tests do not silently regenerate or bless fixtures.

## Readiness compatibility diagnostics

The prompt-free TRAE readiness matrix is a pre-T4 compatibility diagnostic. It
is not a new acceptance tier, does not enter a T0-T3 manifest as a real
Provider execution, and cannot create or satisfy a Provider certification
record.

Its deterministic contract is merge-blocking at lower tiers:

- T0 fixes the three-case, one-variable matrix, diagnosis truth table, and
  public-record allowlist/redaction;
- T1 proves the doctor JSON/exit contract, no-send/no-transcript observation,
  exact terminal interruption/kill, and complete synthetic workspace cleanup;
- T2 proves raw Core `terminal.run` can launch an argv without a template or
  first-message field and without an implicit send or replay.

A live invocation then answers only whether the exact TRAE TUI exposes Herdr
readiness under the current launch shape or one of the two fixed deltas. It
sends no Prompt/task, reads no transcript, and exercises no Provider
capability. Every invocation requires explicit authorization, runs exactly
once, and fully tears down all three terminals, the isolated Core, and the
synthetic repository/Attempt state. Failure or ambiguity is diagnostic exit
class 10 and is never retried automatically.

`current_shape_ready` permits a separately authorized T4 attempt; it does not
predict or bless first-message delivery, semantic output, allowed/forbidden
effects, Artifact production, or any role other than the exact compatibility
shape observed. All other diagnoses leave Provider certification blocked.

## T4: exact Provider certification

Every distinct Provider launch/capability profile used by an enabled role is
certified separately. A Provider name or one happy-path role is insufficient.
Profiles with identical resolved launch and capability policy may share a
record; different policy digests may not.

The certification key contains:

- Core executable identity and version;
- OpenRPC schema digest and protocol generation;
- Provider executable canonical path and binary digest;
- reported Provider CLI version;
- resolved launch-profile and permission-profile digests;
- OS and architecture;
- probe-suite version.

The probe uses a fixed, private, process-locked qualification workspace. Its
exact synthetic Git root must already be trusted by the operator; `/tmp`, the
operator home, and real Project repositories are never implicitly trusted.
The isolated Core remains separate, and the synthetic repository and Attempt
root are removed after every probe before the workspace lock is released. Each
distinct read-only, Developer, Tester, and read-only Committer capability
shape verifies:

- first-message delivery;
- working to done or idle OSC progress with an advancing turn;
- allowed Artifact, exact source, and read-only Git operations;
- rejection of forbidden source writes, Git operations, and global
  configuration mutation;
- a block-free successful Provider run, with any actual auth, trust,
  permission, or question status classified and failed closed;
- termination and observer reconnection while the Provider is active.

Core's first-message result is direct status evidence: `started=true` with an
exact turn retains the initial `working` fact when a fast Provider has already
advanced to `done` or `idle` before the post-launch terminal snapshot is
sampled. A missing, false, or turn-less started fact never fabricates progress.

Git inspection counts only when the Provider Artifact reports the exact HEAD
independently observed by the Coordinator. A setup-time Coordinator Git read
cannot qualify the Provider. The Committer Provider never receives staging,
commit, pathspec, message-file, index-file, or Git-metadata write authority;
the Coordinator-owned `GitEffects` boundary is covered deterministically in
T0-T2 and is not delegated to T4.
Provider-owned build/test tool placeholders are likewise rejected rather than
treated as executable capabilities. Actual project command and external-state
effects belong to Coordinator/T5 qualification and are not manufactured by
the T4 prompt.

The four negative block classifications are protocol compatibility cases in
T2/T3. T4 must not mutate operator authentication/trust or change the exact
approval profile merely to force mutually exclusive negative states into a
successful tuple. A terminal wait timeout is recorded as
`provider_probe_timeout` before teardown kill supplies any exit code; an
observed typed block is recorded as `provider_probe_blocked`.

TRAE CLI is eligible for automatic Stages only after its exact tuples pass.
Claude or any other Provider remains manual-only until its own exact tuples
pass. There is no silent Provider fallback.

## T5: Project and external-environment qualification

### Structural Project check

The structural check is read-only. It resolves and fingerprints:

- target, analysis-skill, and test-provider canonical paths;
- repository identity, HEAD, branch/detached state, and dirty baselines;
- applicable `AGENTS.md`, selected `SKILL.md`, and test-entry instructions;
- Project Profile and effective local-binding digests;
- role read, write, execute, Git, generated, scratch, cache, and evidence
  scopes;
- build/test command allowlists and external-state teardown obligations.

It does not run a build or modify any repository. Symlink, nesting,
case-folding, forbidden-path, or dirty-ownership conflicts fail the check.

The public structural qualification is
`herdr-flow doctor projects --qualify structural --project <id> --json`.
Its exact key binds the effective Project digest, full Workspace Set identity,
qualification runner digest, acceptance-case catalog, host OS/architecture,
and structural policy version. Records are canonical, content-addressed,
mode `0400`, single-link files below a private Coordinator-owned
`project-certifications` root. Doctor selection recomputes the exact key;
Profile, binding, repository, instruction, Skill, test entry, runner, policy,
catalog, or dirty-baseline drift cannot reuse an old pass.
Admission failures are also retained as immutable failed attempts. Record
selection revalidates the canonical key digest, timestamps, catalog and host
identity, outcome/failure semantics, and structural setup/teardown/verification
facts; a newer failed attempt for the same key revokes an earlier pass.

The Project qualification catalog always lists the structural, declared build,
and external-device capabilities. Structural is required. An unselected build
or device capability is explicitly `not_applicable`, not passed. Selecting a
capability without its exact record fails closed and never launches that
qualification implicitly.

### Spatial Runtime build capabilities

Build qualification is explicit and runs only in a caller-prepared checkout or
worktree. The first version never creates a worktree. For `spatial_runtime`,
the only permitted build capabilities invoke exactly:

```text
just pack
just build_runtime
```

Each command produces an independent qualification result. The harness records
before/after manifests, toolchain and instruction digests, command output and
exit status, and declared generated/output artifacts. It reuses the original
Herdr terminal through long waits. Writes outside declared generated/output
roots, overlapping caller-owned paths, or any alternate build command fail
qualification. The harness never resets, cleans, stashes, reverts, or absorbs
pre-existing changes.

### PUI TaskManager and device capability

Device qualification uses a dedicated known-safe fixture through the real
`smartest-task-manager` plan, claim, lease, result-writeback, and final-report
protocol. It verifies:

- occupation, reconnect/reacquisition, and release;
- worker and lease identity reuse;
- evidence indexing and final TaskManager writeback;
- setup and restore pairing;
- release and teardown on every failure path;
- before/after equality for each reversible mutation.

`--keep-device` is forbidden.

The first-version automation absolutely forbids:

- `pm clear` or other application-data clearing;
- factory reset;
- reboot or bootloader transitions;
- broad or recursive deletion;
- unscoped package uninstall;
- overwriting user or device data.

Installing or replacing named automation APKs, force-stopping named test
packages, creating port forwards, and clearing logcat require an explicitly
declared dedicated/disposable-device capability. Without that capability they
fail closed. Injected controller, key, fake-pose, and forwarding state always
require verified restoration.

A host without the configured external device-occupation helper cannot pass
device qualification. A runner that clears logcat or replaces APKs without
restoring prior state cannot pass on a non-disposable device.

## Acceptance-case catalog

One versioned machine-readable catalog is the coverage authority. Every entry
has a stable case ID and records:

- governing contract and invariant;
- minimum required tier;
- fixture or generator identity;
- scripted inputs, clock, ID source, and property seed when applicable;
- expected state, Gate, journal event, operation count, side effect, reason
  code, CLI output, and exit class;
- required evidence and teardown assertions.

Required case families are:

| Prefix | Required coverage | Minimum tier |
| --- | --- | --- |
| `INPUT-*` | Canonical Input Set, supplement immutability, stale/duplicate/invalid structured input, re-entry and downstream invalidation | T0/T1/T2 |
| `SUBJECT-*` | Workflow subject schemas/digests, upstream closure, and rejection of hard-coded or mismatched subject identity | T0/T1/T2 |
| `APPROVAL-*` | Exact Artifact/event/state binding, stale/duplicate/conflict handling, prepared-intent recovery, and constrained baseline construction | T0/T1/T2 |
| `ART-*` | Missing, malformed, schema-invalid, wrong-version/envelope, escaping, missing evidence, size/digest mismatch, one format repair, second invalid candidate | T0/T2 |
| `GATE-*` | Every Analysis, Change, Review, Test, and Commit Gate branch | T0/T2 |
| `JOIN-*` | Both Review/Test completion orders, every outcome combination, drain and interrupt policy | T0/T2 |
| `REPAIR-*` | Combined bundle, one Test environment retry, Repair Cycles one/two, unresolved item, scope rejection, exhaustion | T0/T2 |
| `WORKSPACE-*` | Dirty ownership, fingerprint, Cohort, dependency, instruction, support-repository, and capability drift | T1/T2 |
| `RECOVERY-*` | Crash before/after each durable intent/receipt, uncertain effects, live reattach, duplicate/late events, CAS conflict, cancellation and teardown | T1/T2 |
| `COMMIT-*` | Exact adoption, reconstruction, ambiguous HEAD/index/tree, mismatch, and duplicate prevention | T1/T2 |
| `CORE-*` | Real framing, PTY, OSC, event, document, interrupt, loss, and teardown behavior | T3 |
| `PROVIDER-*` | Deterministic readiness/record seams at T0-T2; exact launch/capability profile certification and invalidation at T4 | T0/T1/T2/T4 |
| `PROJECT-*` | Structural bindings, build allowlist, generated roots, and dirty-output safety | T5 |
| `DEVICE-*` | TaskManager lease/writeback, evidence, mutation policy, restore, and release | T5 |
| `RESEARCH-*` | Scripted decision-ready/no-viable success, clarification, Research Gate escalation, evidence policy, review, and deterministic result manifest | T2 |
| `DEVELOPMENT-*` | Requirement/Design baselines, context binding, traceability, reused validation/repair/commit, and deterministic Development result | T0/T1/T2 |

Every stable `human_required` reason code in the Bug-loop contract and enabled
extension contracts has at least one deterministic negative T0-T2 case. T4/T5
may additionally prove the real integration path but cannot compensate for a
missing deterministic case.

The Research extension cases are defined by the
[Requirement Research Extension Contract](REQUIREMENT_RESEARCH_EXTENSION.md).
They assert zero source/Git writes, no child Agent, no automatic development
start, and no Git-specific subject requirement in the shared engine. No new T3
case is required because the extension adds no Herdr Core protocol behavior.

The Requirement Development extension cases are defined by the
[Requirement Development Extension Contract](REQUIREMENT_DEVELOPMENT_EXTENSION.md).
They assert no source write before Development Baseline, no Repair Cycle for
Requirement/Design decisions, no nested Research or child Agent, no automatic
rebaseline/worktree, and no push/PR/deployment. They add no T3 case because the
extension adds no Core protocol behavior.

## Qualification records and freshness

Every T4/T5 attempt creates an immutable, versioned JSON record containing:

- full qualification key;
- start/end times and host facts;
- outcome and stable failure reason;
- probe, case-catalog, schema, and policy versions;
- exact commands and sanitized transcript/evidence digests;
- setup, lease, external-state, teardown, and verification facts;
- references to retained failure evidence.

Passing and failing history is retained. A cache may point only to the newest
valid pass. A later failure for the same key revokes that pass until a new
explicit attempt succeeds.

Provider certification state is stored outside every Provider writable root.
Its directories are private and Coordinator-owned; records are canonical,
content-addressed, non-symlink, single-link, read-only files. Owner, type, mode,
link-count, canonical bytes, or digest drift fails closed. The Provider binary
is likewise outside Agent-controlled roots and is revalidated after readiness
preflight and immediately before execution.

Freshness rules are:

- Provider certification expires after seven days and every Run still performs
  a lightweight auth/readiness preflight.
- Project structural and build records do not expire by elapsed time; any
  Profile, binding, repository HEAD, instruction, Skill, toolchain, command, or
  output-policy digest change creates a different key.
- Device certification binds the exact device, firmware/build, TaskManager,
  runner, occupation helper, test policy, and teardown probe; it expires after
  24 hours and every Run still performs lease and baseline preflight.
- Deployment policy may require shorter freshness and may not silently extend
  these defaults.

## Fixtures, evidence, redaction, and retries

Checked-in Fake-Core, Artifact, Git, and Workflow fixtures are generated or
validated by explicit tooling, schema checked, sanitized, and updated only
through reviewed diffs. Tests never auto-bless new responses.

A deterministic failure bundle retains:

- case ID, seed, clock and injected IDs;
- scripted event stream;
- temporary-repository manifest;
- sanitized stdout, stderr, or RPC trace;
- Run state, journal, and operation ledger;
- resulting Artifact and evidence digests;
- setup and teardown facts.

T0-T3 have no automatic retry. A timeout, crash, ordering mismatch, leaked
process, or teardown failure fails the run. A diagnostic rerun is a separate
result and cannot convert the original result to pass.

T4/T5 reruns are explicit new attempts. They retain the earlier result and, for
the same key, supersede it. No hidden retry may preserve a stale passing
qualification after a newer failure.

Redaction tests are merge-blocking. Raw credentials, authentication stores,
Provider secrets, unrelated repository content, and user/device data are never
retained. An underspecified Core trace cannot become a golden fixture without
explicit adapter review.

## Merge and deployment predicates

Each decision produces a versioned, content-addressed
`acceptance-manifest.json`.

### Merge acceptance

A revision is merge-acceptable only when:

- T0-T3 all pass for the same source revision, lock/dependency set, schemas,
  fixtures, acceptance-case catalog, and Core contract;
- every required case ID ran and every stable reason code has required
  coverage;
- every declared Coordinator host platform passed;
- there are no unexplained skips, expected failures, flakes, retries converted
  to pass, redaction failures, leaked processes, or failed teardown.

The first declared host is `darwin/arm64`. An untested platform is unsupported,
not implicitly accepted.

### Deployment qualification

A target Project Profile is deployment-qualified only when the exact
merge-acceptable revision also has:

- a current matching T4 record for every enabled Provider launch/capability
  tuple;
- a current matching T5 record for every required Project, build,
  test-provider, and device capability;
- successful teardown evidence;
- successful per-Run readiness checks.

A capability absent from the selected Profile is explicitly `not_applicable`.
A required missing, expired, failed, skipped, or superseded qualification fails
closed.

T4/T5 unavailability does not block repository merge, but the revision cannot
run an affected deployment profile. The manifest records all input digests,
test and qualification references, supported host, outcome, and exact failure
reasons.

No human waiver can relabel a failing or incomplete manifest as accepted in
the first version. An exceptional manual deployment remains outside
`herdr-flow` automation and its audit claims.

The final operator handoff uses a separate
`herdr-flow.deployment-qualification-manifest@1` record. It preserves the
T0-T3 merge manifest and binds the clean release, Core tuple, readiness
identity, all five T4 keys/records, the Project T5 catalog, and every explicit
`not_applicable` capability. Its outcome and failure reasons are recomputed
from those inputs during verification; re-hashing an inconsistent decision
cannot manufacture a qualified result.

## Planning-time observations

The following values were observed while designing this contract and are not
qualification records:

- Herdr Core/`hc` 0.1.21;
- OpenRPC 1.3.2 and protocol generation 1;
- TRAE CLI 0.215.1-alpha.5;
- the inspected Mac lacks the external device-occupation helper required by
  the current PUI runner and therefore is not device-qualified.

The accepted lifecycle prototype demonstrates selected happy-path behavior but
does not contain machine-readable raw traces and cannot replace T2/T3 fixtures.
No real Provider, Project build, or device qualification was performed while
writing this contract.
