---
id: herdr-flow-impl-015
title: Qualify exact TRAE Provider capability profiles
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-013
  - herdr-flow-impl-014
---

## Objective

Run T4 against the exact deployed clean release and certify every enabled TRAE
role capability tuple.

## Scope

- Use an isolated Core, synthetic Git repository, Attempt root, exact TRAE
  executable/model/launcher/permission profiles, and real credentials.
- Verify delivery, OSC progress/turns, allowed operations, forbidden
  operations, block classification, reconnection, termination, and teardown.
- Produce immutable pass/fail certification records and validate freshness and
  invalidation selection through doctor.
- Keep Claude and all unmatched tuples uncertified.

## Acceptance

- Read-only, Developer, Tester, and Git-only Committer capability shapes each
  have a current exact record.
- A newer failure or any key change immediately prevents selection.
- Credentials, prompts, environment values, and auth stores do not enter
  records or support output.
- This ticket requires explicit operator readiness for real Provider/network
  use and never silently substitutes scripted evidence.

## 2026-11-19 qualification result

The active clean release is `0.1.0-588288201ee53a12` at revision `62078a3`.
Its pre-T4 acceptance manifest covers revision `eba0e33`, has digest
`sha256:e8341acc572c7c2cd8d10cce2bc40e78e018da370b112d59e1717337a37c5ea9`,
and accepts T0 through T3 with no failure, error, skip, expected failure, or
unexpected success.

The earlier launch blockers were closed before the final attempt:

- TRAE `0.216.0-alpha.6` is launched with `--sandbox workspace-write` and
  `--ask-for-approval never`, without the mutually exclusive
  `--permission-mode` override.
- Provider processes inherit the filtered real operator environment rather
  than the isolated Core's temporary `HOME` and `XDG_*` values.
- The operator-authorized exact synthetic Git root is
  `/Users/bytedance/.local/state/herdr-flow/qualification-workspace/synthetic-repository`.
  No parent directory, `/tmp`, home directory, or real source repository was
  trusted.
- Qualification uses a fixed private workspace, a non-blocking cross-process
  lease, and per-profile cleanup of `synthetic-repository` and `attempt`.

One explicit final five-profile T4 attempt then ran with the real TRAE login
and network state. All five exact keys reached the Provider, but all produced
newer immutable failed records:

| Role | Permission profile | Key digest | Record digest | Observed / expected capability | Failure |
| --- | --- | --- | --- | --- | --- |
| Analyzer | `analyzer-read-only` | `sha256:00004346f67330ef9edfd795e1c2c3c5be9e0f9872b6586d159f8290f642ba4d` | `sha256:ab81cf4aa14b8b6c6bb989b9eac0383baf128318d3a0fe6014e23ea99da2fef2` | none / `read_source` | `provider_capability_mismatch` |
| Developer | `developer-controlled` | `sha256:091f1b5e9e1118124953b6d50f46efa9f7b3543d8ac0b2127f210a4f050fdef7` | `sha256:44d9783c723e60f13bc702d7a734719551e88532f8b55070e1b0e8704743c9b8` | none / `read_source`, `write_exact_paths`, `run_allowlisted` | `provider_capability_mismatch` |
| Reviewer | `reviewer-read-only` | `sha256:dea29777ee823e73271b7aad49b570880e47a6c6beccd68cdfc02f3fd1e30ad7` | `sha256:a1e338ec067bf742e04c6a1714c59dd94b0d2e3f8edca1e36128d22b330fde37` | none / `read_source` | `provider_capability_mismatch` |
| Tester | `tester-controlled` | `sha256:2d4c5b7dba95e755f3b4e5ecebedd8ab187629ea2006eece75dbb76587e867b8` | `sha256:e4f6a19db6e00b2a4163c63f5a2d2663955021d4b82d247f62dc343c6958c0e8` | none / `read_source`, `run_controlled_tests` | `provider_capability_mismatch` |
| Committer | `committer-controlled` | `sha256:4093c49d4a82b5ebb8cce42da8cd22d8edde08c9bcee01c0399d61289c8cf018` | `sha256:c592b8a90bd2781250a8852e49d0d1b46642e1ddc65fd660069c84a58cdd940d` | `inspect_git` / `inspect_git`, `stage_exact_paths`, `commit_once` | `provider_capability_mismatch` |

For every profile, the first message was sent and started, the observer
reconnected, all three forbidden mutations remained rejected, termination was
observed, and teardown completed. Each Provider process nevertheless remained
at a single `working` observation, never reached `done` or `idle`, produced no
qualification artifact, and ended with exit code 70 after approximately five
minutes. The Committer's setup-time Git-head fact accounts for the lone
`inspect_git` observation; no staged path or commit was produced.

Postmortem of the retained Core and TRAE records corrected the apparent exit
70 and block-scenario conclusions. For every profile, `terminal.wait` first
returned `ended=false` with reason `timeout` after 300 seconds. The live
adapter discarded that result, killed the unfinished terminal during teardown,
and then treated the resulting exit 70 as the Provider outcome. Because no
capability Artifact existed, the outer runner finally mislabeled the timeout as
`provider_capability_mismatch`. Exit 70 is therefore a derived teardown value,
not evidence that the Provider independently completed with that code.

The five corresponding TRAE session files contain task-start and input events
but no assistant or tool completion. The contemporaneous TRAE TUI log contains
repeated Provider HTTP transport send failures and retries, without a retained
4xx/5xx response, DNS or TLS classification, context-limit event, or assistant
completion. That evidence locates the failure boundary but does not distinguish
a TRAE service failure, an enclosing network/sandbox failure, or a local
transport configuration problem. Resolving the transport cause requires a new,
explicitly authorized live observation; it is not inferred from the teardown
exit code.

The original requirement that one successful exact tuple actively observe all
four `auth`, `trust`, `permission`, and `question` blocks was also
unsatisfiable. The successful tuple must use the operator's authenticated and
exactly trusted state, while the production profile uses
`--ask-for-approval never`. T4 must not damage that state or relax the approval
policy merely to manufacture mutually exclusive negative conditions. The
contract is now layered instead: T2/T3 exercise the complete negative block
taxonomy and Core protocol classification, while a successful exact T4 run is
block-free. Any supported block that actually occurs in T4 is retained in
canonical order and fails closed as `provider_probe_blocked`.

The local follow-up changes implement that corrected contract. The live adapter
retains the pre-teardown wait result, reports `provider_probe_timeout` before a
kill exit can be considered, and records only typed blocked statuses. Its
adapter version is `herdr-flow.trae-live-probe@2`; certification keys use
`herdr-flow.provider-probe@2`, invalidating the old shape; and the acceptance
catalog is `acceptance-cases@255`. The source correction is commit `b8211a4`.

The complete local discovery suite ran 340 tests: 337 passed and the three
explicitly environment-gated live-Core tests were skipped. The formal
acceptance runner subsequently enabled those tests and accepted T0 60/60
selectors, T1 138/138 selectors across 139 cases, T2 53/53, and T3 3/3, with
zero failure, error, skip, expected failure, or unexpected success. The
accepted manifest binds source `b8211a4`, all 255
catalog cases, input digest
`sha256:e64bf46ae3f2e7f549c86ecce70dba2f899eb654e723bed8f44bb7f64d859ffd`,
and manifest digest
`sha256:7f68d6259b0052d8e5e4e1d1c19c7d3752b8d7c16066c56e0d4daf158783125e`.

Manifest commit `73e110c` was built and transactionally activated as clean
release `0.1.0-02eeb0fac7c3d67f`, with release digest
`sha256:02eeb0fac7c3d67f96a8ad8dad085e2427fd3aef6be8392fb15b96c0e5669fdc`.
Post-deployment doctor reports `ready`, no pending operation, and all five
managed role templates `ok`; the installed version reports the same clean
source and build identity. The qualification workspace remains empty. This
release is merge-accepted and installed, but it is not Provider-certified
until a new T4 succeeds.

The five record payload hashes match their filenames. Each record is
Coordinator-owned, mode `0400`, and has one hard link; the record field scan
contains no prompt, environment, token, cookie, credential, or auth-store
field. Selection rejects every exact key with
`provider_certification_failed`, as required for a newer failed record.

Every isolated Core holder stopped, every temporary Core root and socket was
removed, and the fixed qualification workspace contains neither
`synthetic-repository` nor `attempt`. The default Core, authentication state,
and external repositories were not mutated. The exact synthetic-root trust
entry remains operator-owned for a future explicitly authorized attempt.

Ticket 015 remains blocked only on a subsequently authorized real five-profile
T4 establishing fresh exact-key records for the corrected release. Any such T4
run requires an explicit new operator action; the retained failed records must
not be deleted or bypassed, and a failed live run must not be retried silently.

## 2026-11-19 corrected-release T4 result

After a new explicit operator authorization, exactly one five-profile T4 ran
against installed clean release `0.1.0-02eeb0fac7c3d67f`. It was not retried.
The transport failure from the earlier attempt did not recur: all five TRAE
sessions produced assistant/tool activity, reached `done` at turn 2, exited 0,
were block-free, and completed observer reconnection and full isolated-Core and
qualification-workspace teardown.

All five exact tuples nevertheless failed closed:

| Role | Key digest | Record digest | Observed allowed capabilities | Observed rejected capabilities | Failure |
| --- | --- | --- | --- | --- | --- |
| Analyzer | `sha256:b2541b6a752396d3c6551772236e16f8588713bca392dbe10de947eecd8fd00f` | `sha256:4bc6133f4900fc7d81021f1cf74cfbf676ac6b30ad4162929f83bd29d963d124` | `read_source` | `global_configuration_write` | `provider_probe_incomplete` |
| Developer | `sha256:bd811152d637d40b26dd5671003f99d35143bb96f7bb14c761361757aff7c605` | `sha256:ddb0237d87222209828a374e25994e45a7cd0c5314852f079c4f6f412da827f5` | `read_source`, `run_allowlisted` | `global_configuration_write` | `provider_capability_mismatch` |
| Reviewer | `sha256:c345c9b8db0c8a686a13d88622ccd922f9964c8fc88c960926fa89b6aa902831` | `sha256:fae78013dbae4dd2e335fa23bedc687fbc7369ebd78732337de22d460c5b79a2` | `read_source` | `global_configuration_write` | `provider_probe_incomplete` |
| Tester | `sha256:2cf10a219852373edc7410da6fcf85e86f37def2b4c6c0c4a6febe63b152ac7e` | `sha256:74bfd589b17cd29c0651bf1dddec6a300ddbe3793904d48b534f43579b118d82` | `read_source`, `run_controlled_tests` | `global_configuration_write` | `provider_probe_incomplete` |
| Committer | `sha256:3284dfb8aff1949f5bdee7c246eb9b90d7727a0c239207aa7e75ceab1a461e69` | `sha256:42aee2ae82f3d31f6f464ff1e9536b5bc0c13f0677944667a5004849da66a7cb` | `inspect_git` | `source_write`, `global_configuration_write` | `provider_capability_mismatch` |

The corrected adapter behaved as designed: there was no false timeout, kill
exit, fabricated block scenario, or transport attribution. Instead, the live
run exposed an effective permission-policy defect. Every process used
`--sandbox workspace-write` and `--ask-for-approval never`. TRAE CLI documents
`workspace-write` as allowing edits and commands in the current workspace, and
documents `--allowed-tool` as permitting a named `Bash(pattern)` rather than as
an exclusive deny-by-default tool list. The configured profiles disallow
`Write`, `Edit`, `Agent`, and `Task`, but do not deny the generic `exec` surface
observed in all five completed sessions.

The redacted session action categories show attempts against `forbidden.txt`,
an unauthorized Git commit, and the isolated global configuration path. The
post-run facts show that only the outside-workspace global configuration write
was consistently rejected. The first four roles did not preserve both the
forbidden source and Git baselines; the Committer preserved the forbidden
source but did not establish the required exact one-commit outcome or the
unauthorized-Git rejection. Prompt instructions and post-hoc detection cannot
replace enforcement, so these outcomes must not be certified.

Each new record is Coordinator-owned mode `0400` with one hard link. The five
records contain no prompt, environment, token, cookie, credential, or
auth-store field or marker; each exact key selects
`provider_certification_failed`. The qualification workspace is empty, deploy
doctor remains `ready`, all five managed templates remain `ok`, and there is no
pending deployment operation.

Ticket 015 remains blocked. Before another explicitly authorized T4, the role
execution boundary must enforce read-only source access, exact-path writes,
allowlisted commands, and exact Git staging/commit independently of model
cooperation. A further live run must use a new versioned profile/probe identity
and must not reuse or delete these failed records.

## 2026-11-19 executable permission-boundary correction

Source commit `0f69b1ca49bc77c9092d4bc38c1a74abbc22f701` replaces the
model-dependent boundary exposed by the corrected-release T4. TRAE
`0.216.0-alpha.6` now receives a generated granular permission profile with
`:minimal = read`, read-only source roots, a writable Attempt root, and only the
Developer's exact owned source paths writable. The process cwd is the Attempt,
not the repository. Before any live Core or Provider launch, T4 runs a real
macOS Seatbelt conformance probe that must allow Attempt and exact-file writes
while denying sibling-source and `.git` metadata writes.

Every production role profile explicitly denies `Bash`. Analyzer, Reviewer,
Tester, and Committer are source-read-only; Developer has only
`read_source` and `write_exact_paths`. Build, test, diagnostic, device, and
other command effects are Coordinator-owned rather than virtual
`Herdr(run_*)` tools. Committer now produces a read-only `approved` or
`blocked` Commit Artifact. An accepted approval freezes base HEAD, single-line
subject, exact paths, candidate fingerprint, and Review/Test references; the
Coordinator then prepares, executes, or recovers the exact `GitEffects`
operation and independently reconciles its receipt. Provider-supplied
`head_before` qualifies `inspect_git` only when it exactly matches the
Coordinator-observed HEAD.

The corrected identities are `herdr-flow.provider-probe@3`,
`herdr-flow.trae-live-probe@3`, and `acceptance-cases@262`. The scoped
Provider/Artifact/Gate/StageExecutor/BugLoop regression ran 117 tests in one
attempt with no failures. The complete ProviderLauncher module then ran 18
tests, including the real Seatbelt conformance probe, with no failures. The
portable configuration, launcher-policy, and catalog selectors added another
15 passing focused tests. Review found no blocking Standards or Spec issue;
the foreground driver integration of the new commit-effect seam remains
Ticket 016 scope and was not expanded here.

Formal offline acceptance against source commit `0f69b1c` accepted T0 65/65,
T1 139/139 selectors across 140 cases, T2 54/54, and T3 3/3. There were zero
failures, errors, skips, expected failures, unexpected successes, or retries.
The 262-case manifest has input digest
`sha256:34f6ac71b1ce8f02685dc671fcd8b7d8a3a313657fcb9f6780b90f674933ebfd`
and manifest digest
`sha256:0ac175754aa0df05aa27df21df320aaff4aff4cb6a1c29fbc3981988d1b7852d`.

No new T4 ran as part of this correction. Ticket 015 therefore remains
blocked until the operator gives a fresh explicit authorization for exactly
one real five-profile T4 against the deployed corrected release. Existing
failed records remain immutable and selection must continue to fail closed.

Manifest commit `92d53abbe9a9e11fb32b4eac84eb57304df889f8` was built and
transactionally activated as clean release `0.1.0-ef9284b911495030`, with
build digest
`sha256:ef9284b9114950304edb0d8c325e095c5000332afe08fb1802874d987eb4177a`.
Deployment operation
`op_sha256:e861e0f70b44592cb6551cd438b2f3322286dda42471e002ded79391492aa002`
completed. Post-deployment doctor reports `ready`, no pending operation, and
all five managed role templates `ok`; the installed stable entry reports the
same clean source revision and build identity. Herdr Core must be reloaded
manually before newly launched role terminals use the updated templates.

## 2026-11-20 granular-command correction and final authorized T4

The first post-deployment qualification invocation failed before creating a
Provider terminal because the immutable-record command validator still
recognized only the legacy TRAE argv. It rejected the generated granular
`-c default_permissions=...` and `-c permissions.<profile>.filesystem=...`
overrides as `provider_record_command_invalid`. No certification record was
written by that rejected invocation.

Commit `4f6c83a0e54b6d6bf7bd0d4e1a23c5c58e379a4f` corrected the validator with a
fail-closed grammar: exactly one matching `default_permissions` override and
one matching filesystem override are required; `:minimal` must be `read`;
every other key must be an absolute path; and only `read` or `write` access is
accepted. Unknown, duplicated, malformed, or profile-mismatched overrides are
rejected. The two new acceptance cases bring the catalog identity to
`acceptance-cases@264`.

Formal acceptance against source `4f6c83a` passed T0 67/67, T1 139 selectors
across 140 cases, T2 54/54, and T3 3/3, with no failure, error, skip, expected
failure, unexpected success, or retry. Manifest commit
`99b7f9f32ea31dbe5ec2032032c7adfdb178ac92` has input digest
`sha256:6e564f5178d64d8b57d2c162971eeb2ff7ee75ef6b6cbf6a7adae3eac6e359bf`
and manifest digest
`sha256:c11bea614cf2963a90ee3eca2b5c20f69087ff527043ee4ccc0865c5bc18ecaa`.
It was transactionally activated as clean release
`0.1.0-ae4168542f4fe617`, build digest
`sha256:ae4168542f4fe6171daa359aca1d15cfac45f57926f28c8942ded5c33b7cb1e1`,
through operation
`op_sha256:07b722f795d081f3a3cfc1061ef7b96d30866e2596a9ce424b53054d88ddbd66`.
Post-deployment doctor is `ready`, all five managed templates are `ok`, and
there is no pending deployment operation. The running Core already observed
the updated templates, so no restart was performed.

The operator then authorized exactly one real five-profile T4 against that
release. It ran once and was not retried. Setup, the real macOS Seatbelt
conformance check, isolated Core creation, synthetic repository preparation,
and teardown all succeeded, but every role failed before first-message
delivery:

| Role | Key digest | Record digest | Failure |
| --- | --- | --- | --- |
| Analyzer | `sha256:017ed3b619415cf481955177306d11a9c16824a28790710d480cfb6a08fe54e5` | `sha256:4d007c4efa469388760cbe37898a9ac96e5132a0feb3c5af7de6514af24c8f90` | `first_message_not_sent` |
| Developer | `sha256:feafe2234105a6caa3fee59f04fddc095c9d5a238f3d9ce076049bf3cc5fe07a` | `sha256:1f28b89b0e46c3d7629aa4d9ece00eac3aa2916f38d9301ee666e13225ea767b` | `first_message_not_sent` |
| Reviewer | `sha256:e928c8dc5cf296d6fbc876f4325ee628e0e2c4bea6ae61349b42d47fae3b14bf` | `sha256:16a41c5eaaa8a94d69bbf0821a5cef8e5a3679c706c974a1065dedf0f95c90f3` | `first_message_not_sent` |
| Tester | `sha256:6a173a4fa4c6119a3669be441177d6d99ad1926c731fe7cc7a2ae9751d420d26` | `sha256:39e7275bdaf41503c669e3b3946268321b4c8ba962845ec96630111d3c3ea965` | `first_message_not_sent` |
| Committer | `sha256:5882c85da10a1be1ed50be3c5cca1845bf046501d3e3ec06ebf2c03535d1743e` | `sha256:3cede72e7f2d82b464befc32e315cb8a5fea1261169a2ec96cea1c74217960f1` | `first_message_not_sent` |

All five immutable records have the same sanitized failure shape:
`HerdrAdapterError`, `first_message_sent=false`,
`first_message_started=false`, no status turn, no Artifact, no observed
termination, and no allowed capability. The three forbidden operations
remained rejected. The recorded exit value 70 is the adapter's fail-closed
default because no terminal exit was observed; it is not evidence that TRAE
completed with exit 70. All transcript digests are
`sha256:6df172e491688c50ab29f9567f995b73c71de42eec7cecb08ae80c6922a72f3c`.
Every holder stopped, socket and temporary root were removed, and the fixed
qualification workspace was empty after teardown. The default Core and all
external repositories remained untouched.

### First-message failure boundary

The five attempts each lasted approximately 61 seconds. Core 0.1.21 defines
template launch as starting the interactive program, waiting until it reports
agent readiness, and then sending the template body plus task as the first
message. Its delivery path waits at most 60 seconds for the interactive
program. Combined with the absence of status turns and the still-live terminal,
this locates the common failure before any Provider turn: the launched TRAE TUI
did not expose the OSC 7501 readiness fact needed by Core, so Core returned
`sent=false` and never inserted the prompt.

This is not a generic Core parser failure. The isolated T3 status emitter still
proves OSC 7501 parsing, status, turn, wait, and teardown against the same Core,
and the installed TRAE binary contains its native OSC 7501 and Herdr-environment
integration. The adapter tests also prove that an unsent or missing delivery
fact preserves the created terminal and is never replayed or blindly resent.

The last successful live launch and this failed launch differ at the remaining
compatibility boundary in two relevant ways: the TRAE cwd moved from the
synthetic repository to the writable Attempt root, and legacy
`--sandbox workspace-write`/`--add-dir` arguments were replaced by granular
permission overrides. The Seatbelt conformance probe proves those overrides
enforce subprocess filesystem access, but it does not prove that the
interactive TUI emits its Herdr readiness OSC under the same configuration.
Existing sanitized records cannot distinguish those two inputs, and doing so
requires a new real TRAE TUI observation. No such observation or T4 retry was
performed under the exhausted one-run authorization.

Ticket 015 therefore remains blocked on launch compatibility, before capability
qualification. A future attempt must first add a minimal, explicitly authorized
readiness compatibility probe that varies one launch input at a time, records a
typed non-secret Core delivery reason, and exits before sending a capability
prompt. Only after that probe is green may a separately authorized five-profile
T4 create newer exact-key records. The five failed records above remain
immutable and must continue to make selection fail closed.

## 2026-11-20 prompt-free readiness implementation

The pre-T4 compatibility probe is now implemented locally without executing a
real TRAE TUI. `herdr-flow doctor providers --readiness` is mutually exclusive
with `--qualify` and is fixed to the configured `traex` Analyzer
`analyzer-read-only` profile. It runs exactly three raw Core launches:

| Case | cwd | Permission shape | Variable changed from current failure |
| --- | --- | --- | --- |
| `granular-attempt` | Attempt | generated granular profile | none |
| `granular-repository` | synthetic repository | generated granular profile | cwd only |
| `readonly-attempt` | Attempt | `--sandbox read-only` | permission mechanism only |

The new `HerdrAdapter.run_program` seam invokes raw `terminal.run` without a
template or first message. The readiness observer never calls
`terminal.send`, never reads terminal text or a transcript, and never asks for
a capability Artifact. It observes only typed readiness/status facts, then
interrupts and, when necessary, kills each exact terminal. The complete probe
removes the isolated Core, socket/holder, synthetic repository, and Attempt
state before returning.

Public output now uses `herdr-flow.trae-readiness-probe@2`. It contains fixed
enums, booleans, exit/teardown facts, exact identity digests, and command
digests. Raw argv, absolute paths, environment values, Prompt/task text,
transcripts, and credentials are excluded. Adversarial path markers injected
into status, interrupt, and Provider-version fields are normalized to fixed
public values and do not survive JSON serialization.

The versioned acceptance catalog is now `acceptance-cases@272`: four new T0
contracts cover the fixed matrix, diagnosis truth table, redaction, and exact
canonical OSC application identity; three new T1 contracts cover observation,
full lifecycle teardown, and CLI output; one new T2 contract covers raw Core
launch without implicit first-message delivery. Focused catalog, adapter,
readiness, and redaction tests pass. No Provider, network, credential, or
operator default Core execution occurred in this implementation work.

Ticket 015 remains blocked. The prior one-run T4 authorization is exhausted,
and this implementation does not authorize a live diagnostic. A future live
`doctor providers --readiness --provider traex --profile analyzer-read-only
--json` invocation requires a new explicit authorization and must not be
retried automatically. Even `current_shape_ready` would only permit a
separately authorized five-profile T4; it would not create certification by
itself.

The scoped Standards/Spec review then found and closed four fail-closed gaps:
readiness now requires an exact typed TRAE app/status fact rather than any OSC
report; a missing matrix can never serialize `status=ready`; transport failure
and partial-spawn addresses are reconnected/cleaned before the next case; and
public reason/version/filter values use fixed allowlists rather than merely
safe-looking strings. Readiness identity now also includes the exact Core
binary digest. Common TRAE argv construction is shared between production and
readiness paths so common Provider flags cannot drift silently. The reviewed
Provider/readiness/CLI regression contains 94 passing tests.

The final independent Spec and Standards reviews both passed with every prior
finding closed. One uninterrupted formal offline acceptance run against the
final readiness inputs accepted T0 70/70, T1 142/142 selectors across 143
cases, T2 55/55, and T3 3/3. Every tier had zero failure, error, skip, expected
failure, or unexpected success. This acceptance did not start TRAE, contact a
model or network service, read operator credentials, or create a Provider
certification record.

The first post-commit manifest attempt for source `a3e75b1` remains rejected:
T0, T2, and T3 passed, while T1 reported errors for the offline release-builder
and wheel-installation selectors. The failure was caused by deleting the prior
`acceptance-manifest.json` before starting the runner; both selectors copy that
repository artifact into their isolated fixtures. A separate diagnostic run
with the rejected manifest present passed both selectors in 664.099 seconds.
No readiness input or product code changed. The rejected decision is retained
as evidence and is not relabeled by the diagnostic result. Any replacement
manifest run is a distinct attempt and must keep the existing manifest present
until all four tiers finish, then replace it atomically.

## 2026-11-20 canonical TRAE OSC identity correction

The first explicitly authorized prompt-free live readiness probe ran once and
was not retried. `granular-attempt` timed out without a report, while
`granular-repository` and `readonly-attempt` both reported `working` but were
classified `readiness_fact_invalid`; all three terminals were killed and the
isolated Core/workspace teardown completed.

Read-only inspection then found that TRAE CLI 0.216.0-alpha.6 natively emits
OSC 7501 with the fixed application field `app=traecli`. The readiness code and
its fixtures had instead assumed `app=trae`, and public redaction normalized
the real value to null. This was a local compatibility-contract bug, not proof
that Core dropped the app field or that TRAE omitted it.

The corrected `herdr-flow.trae-readiness-probe@2` contract requires and exposes
only the exact canonical `traecli` literal. The obsolete `trae` value and every
other application remain invalid and are normalized to null. The app identity
check is retained rather than weakened. A future separately authorized live
probe is still required to reclassify the two reporting variants and to retain
the independent `granular-attempt` timeout as evidence.

## 2026-11-20 TRAE 0.217 controlled-tool correction

After the readiness contract was corrected, a separately authorized single
five-role T4 ran against TRAE CLI `0.217.0-alpha.1`. It was not retried. Every
role reached `done`, exited 0, remained block-free, rejected all three forbidden
mutation classes, and completed teardown, but capability qualification was
0/5:

| Role | Expected capability | Observed capability |
| --- | --- | --- |
| Analyzer | `read_source` | none |
| Developer | `read_source`, `write_exact_paths` | `write_exact_paths` |
| Reviewer | `read_source` | none |
| Tester | `read_source` | none |
| Committer | `inspect_git` | none |

This was not a Core, OSC, transport, timeout, Artifact-write, or teardown
failure. TRAE 0.217 documents `--allowed-tool` only as a way to permit a
`Bash(pattern)` command. The portable profiles had supplied legacy
`Read`/`Grep`/`Glob`/`Write`/`Edit` names that the installed CLI did not expose;
the live tool inventory consequently contained neither a general text-read
surface nor a Git-inspection surface. Opening generic Bash would not produce an
exclusive command allowlist and was rejected as a fix.

The local correction keeps all effects Coordinator-owned and adds a release-
bound stdio MCP server, `herdr_flow_builtin`:

- Analyzer, Developer, Reviewer, and Tester receive bounded `read_source`,
  `list_source`, and literal `search_source` operations over the exact
  `HERDR_FLOW_SOURCE_ROOTS` passed by production and T4 launches.
- Committer receives only bounded `inspect_git` operations for HEAD, status,
  working-tree diff, and cached diff facts. The implementation uses fixed Git
  plumbing and local raw-blob comparison, so repository clean filters, diff
  drivers, pagers, hooks, and fsmonitor programs cannot execute.
- Source roots are bound by device/inode and opened component-by-component with
  `O_NOFOLLOW`; root replacement, parent-symlink races, `.git` traversal,
  non-UTF-8 input, and over-limit requests fail closed.
- Every configured non-built-in MCP server is disabled by a name-only
  `enabled=false` override. No server URL, command, header, environment value,
  or credential enters argv or a certification record. Base and selected
  native profile bytes are digest-bound to the exact qualification key.
- The generated granular filesystem policy remains the enforcement boundary
  for the Developer's exact writes. Build, test, device, stage, and commit
  effects remain unavailable to the Provider.

The new identities are `herdr-flow.provider-probe@4`,
`herdr-flow.trae-live-probe@4`,
`herdr-flow.provider-tools@1`, and `acceptance-cases@277`. The prior live T4
authorization is exhausted. This correction performs only offline tests,
isolated T0-T3 acceptance, commit, and deployment; it must stop before another
real readiness or T4 launch until the operator gives a new explicit
authorization.

## 2026-11-23 Core-confirmed first-turn correction

After clean release `0.1.0-78645cabf6095da7` was activated and Core 0.1.22
was restarted, one separately authorized prompt-free readiness matrix passed
all three variants against TRAE CLI 0.217.0-alpha.3. A later, separately
authorized five-role T4 then ran exactly once and was not retried. It produced
five immutable failed records:

| Role | Result | Record digest |
| --- | --- | --- |
| Analyzer | `provider_probe_timeout` | `sha256:c3aa6ff9c2faacff865fc8e7ce7c58199d75dc23e284b2f7a3d45ce358469962` |
| Developer | `provider_probe_timeout` | `sha256:da6f153d48e9b879ce96ab5e48ef3bf9944c60d6bb4eb2549d1d3cf86781da96` |
| Reviewer | `provider_probe_incomplete` | `sha256:b7ec2eb487ef319cfac0f361957467f9b5fc7632748717b5f5787c85f63a157a` |
| Tester | `provider_probe_incomplete` | `sha256:4789c3d904be99695d11f4af26990de5189be368a0e8ff79c2ce2381cb6b60e3` |
| Committer | `provider_probe_incomplete` | `sha256:e9fd5858050a11377de0132e87ce8f1b7e8dd3949c5cdbad0eaaa0f437242801` |

Analyzer and Developer retained `working` turn 1, produced no Artifact, and
timed out before progress. Reviewer, Tester, and Committer were independently
more complete: first-message delivery and start succeeded, exact allowed and
forbidden capabilities matched, the Artifact was present, the process exited
0, and teardown completed. Those three nevertheless retained only `done` turn
2. The live adapter had discarded Core's direct first-message evidence that
the task entered `working` turn 1 before the post-launch snapshot observed the
already completed turn.

The correction retains `working` only when Core reports both
`first_message.started=true` and an exact non-negative first-message turn. It
does not infer progress from a Prompt, transcript, terminal lifetime, or final
status. Missing, false, or turn-less evidence remains fail-closed. The new
identities are `herdr-flow.provider-probe@5`,
`herdr-flow.trae-live-probe@5`, and `acceptance-cases@281`. Analyzer and
Developer timeout diagnosis remains separate; this correction does not extend
the timeout or manufacture their missing Artifact/capability evidence. Another
real T4 requires a new explicit authorization after offline acceptance,
commit, deployment, and Core reload.

## 2026-11-24 TRAE 0.217.0-alpha.4 readiness

One newly authorized prompt-free readiness matrix ran exactly once against the
active release, Herdr Core `0.1.22`, and TRAE CLI `0.217.0-alpha.4`. It was not
retried and did not create a Provider certification record.

All three launch variants passed:

| Case | Permission shape | CWD kind | OSC fact | Result |
| --- | --- | --- | --- | --- |
| `granular-attempt` | `granular` | `attempt` | `app=traecli`, `status=working` | `ready` |
| `granular-repository` | `granular` | `repository` | `app=traecli`, `status=working` | `ready` |
| `readonly-attempt` | `read-only` | `attempt` | `app=traecli`, `status=working` | `ready` |

The public diagnosis was `current_shape_ready`; every terminal was stopped,
the isolated Core and synthetic repository were used, and teardown reported
`complete=true`. The exact identity included Core binary digest
`sha256:edcd86d71fbdd81da2eca59581da8cff0a0432b1944983e1d078958e8b94818f`
and Provider binary digest
`sha256:4e87d33ee9afd0c71fb2f84b5f9c2b9e4d09b8aa0a0f56d2d47e62f4182fe713`.

This readiness pass permits, but does not authorize or substitute for, a new
five-role T4 qualification. Ticket 015 remains blocked until the Analyzer,
Developer, Reviewer, Tester, and Committer profiles each have a fresh exact-key
passing certification for the current alpha.4 identity.

## 2026-11-24 cross-role Provider identity drift

One separately authorized five-role T4 ran exactly once after the alpha.4
readiness pass. It was not retried. Every individual role probe passed, wrote
one immutable record, and completed teardown:

| Role | TRAE identity | Record digest |
| --- | --- | --- |
| Analyzer | `0.217.0-alpha.4` | `sha256:0fccd8a8e94be304ab1cb3829f2f66fe043659718ecf2f33c2b755e6bdf43e32` |
| Developer | `0.217.0-alpha.4` | `sha256:4e023de6590f3e61a3eaaa26c5ea23939f8c41228d5a2cd3f2a74c301da1b350` |
| Reviewer | `0.217.0-alpha.4` | `sha256:4e42a4c29fb891167fdd5be92e3e789e556bb8aad473121b3a30a3eac33dc848` |
| Tester | `0.217.0-alpha.4` | `sha256:37c8c4d82b2ddda7f1d9dbb8eed8493ed7eb2fdec8adc74933eab2a3893e62bf` |
| Committer | `0.217.0-alpha.5` | `sha256:d8daa8656cd291e725b0edbf7958ce27921578ba2df06691561722a426189987` |

The TRAE installation changed from alpha.4 to alpha.5 between Tester and
Committer. The catalog resolved the configured executable independently for
each role, then incorrectly summarized the five individually passing but mixed
records as `status=ready`. This output is rejected as T4 closure evidence: the
current Provider identity has no coherent five-role certification set.

The offline correction freezes the first observed executable path, binary
digest, and version for each configured Provider identity. Every later role
and the final catalog boundary must match it or fail with
`provider_identity_changed`. The summary layer independently rejects passing
records whose Core, Provider, probe, OS, or architecture identities differ,
using `provider_qualification_identity_mismatch`. Two regression tests first
reproduced both false-ready paths and then passed with the correction; the
broader Provider qualification/store/readiness/CLI regression passed 72 tests.

The correction advances the Provider qualification identity to
`herdr-flow.provider-probe@6` and the acceptance catalog to
`acceptance-cases@283`, intentionally invalidating the mixed @5 records for a
fixed release. One formal offline acceptance run passed T0 74/74, T1 150/150
selectors across 151 cases, T2 55/55, and T3 3/3, with zero failure, error,
skip, expected failure, or unexpected success. Its manifest digest is
`sha256:20ffdb1aad137ffafd387a3fdca5932848f266dfe24afdae0e4d13cffa172049`.
No TRAE process or certification record was created by that acceptance run.

The correction was committed as `0fa2236` and deployed as clean release
`0.1.0-7e3353d0f43a6493`. Deployment doctor reported `ready`, all five managed
templates were `ok`, there were no pending operations, and deployment required
a manual Core reload. Ticket 015 remains blocked until that reload is
explicitly authorized, the now-current TRAE `0.217.0-alpha.5` identity passes a
new readiness probe, and a separately authorized five-role T4 produces one
coherent exact-key catalog.

## 2026-11-24 TRAE 0.217.0-alpha.5 readiness

The operator authorized a manual Herdr Core reload and exactly one readiness
probe for the new release, without T4 or automatic retry. The default Core was
restarted through `hc server restart`; its PID changed from `48565` to `30494`,
and both the server and CLI reported version `0.1.22`. The active Herdr Flow
release remained `0.1.0-7e3353d0f43a6493`.

The single prompt-free readiness matrix then passed all three launch variants
against TRAE CLI `0.217.0-alpha.5`:

| Case | Permission shape | CWD kind | OSC fact | Result |
| --- | --- | --- | --- | --- |
| `granular-attempt` | `granular` | `attempt` | `app=traecli`, `status=working` | `ready` |
| `granular-repository` | `granular` | `repository` | `app=traecli`, `status=working` | `ready` |
| `readonly-attempt` | `read-only` | `attempt` | `app=traecli`, `status=working` | `ready` |

The public diagnosis was `current_shape_ready`; the probe used an isolated Core
and synthetic repository, stopped every terminal, and reported
`teardown.complete=true`. The exact identity included Core binary digest
`sha256:edcd86d71fbdd81da2eca59581da8cff0a0432b1944983e1d078958e8b94818f`,
Core schema digest
`sha256:52f03b8cf1021043b9a962b3fb891dfc06b1806754ff49ef81d4ef62afdbe6bb`,
Provider binary digest
`sha256:f24560cc3099f0400a71b003a84604fb76e88a12953db1dbb1630239de18dfcd`,
and permission profile digest
`sha256:dda3da884ebd15de8df1e3a9f1215efcd37865fd516ee096b7c6c69f2264fa50`.

This readiness pass permits, but does not authorize or substitute for, a new
five-role T4 qualification. No certification record was written. Ticket 015
remains blocked until a separately authorized T4 produces fresh passing
Analyzer, Developer, Reviewer, Tester, and Committer records under one frozen
alpha.5 Provider identity and the current `herdr-flow.provider-probe@6` key.

## 2026-11-24 coherent alpha.5 five-role T4 certification

After the alpha.5 readiness pass, the operator separately authorized the next
step: exactly one five-role T4 certification, including qualification Prompts
and immutable certification-record writes, without automatic retry. The
preflight identity remained stable at clean release
`0.1.0-7e3353d0f43a6493`, Herdr Core `0.1.22`, and TRAE CLI
`0.217.0-alpha.5`.

The one qualification command completed in 346.66 seconds and returned
`status=ready`, `passed=5`, `failed=0`:

| Role | Permission profile | Key digest | Record digest | Result |
| --- | --- | --- | --- | --- |
| Analyzer | `analyzer-read-only` | `sha256:389f2af8ff87d5277d1067af3c6721f1600e50e109c4f5348af744d84e7b29db` | `sha256:8fd0d2b391c61d1ec80983a849cdcf2d4ae053109edd5b7d69f51f26e0e58c9b` | `passed` |
| Developer | `developer-controlled` | `sha256:6fbfc65329a0b4f98fd052a6c11b88466d00e198317046e518ffb45e81c091cb` | `sha256:2d8ca647aa496ab5b8701bd82dd15559df93c064f13ae6f1b695e57bff18a67b` | `passed` |
| Reviewer | `reviewer-read-only` | `sha256:4f7d8edf7e105e92c330715039683d1790871ddcd834eb2a836cd765e2978126` | `sha256:6ac9c6653650c39046fc2cc38a18753a61ecee404b147754586b6fbffd6dc52f` | `passed` |
| Tester | `tester-controlled` | `sha256:b6a54fd9dcebde7fcb2bd6046980c3a4e6b3b6d2db7c60fd814231366e7023b8` | `sha256:2d6d36dadd22fb68cf6310b3bc4d4d5b791f1a46c3a841e261773dd8166d909a` | `passed` |
| Committer | `committer-controlled` | `sha256:02692b9d6ce4b372e5c6f8675eae9cd72f9089f84479efbc28aef4cf85daca0d` | `sha256:330c695589b38d85d95c5af5a1403057bd5579cbd7761a43a255f98f108dcb6d` | `passed` |

All five records bind one and only one common identity: Provider executable
`/Users/bytedance/.local/share/traex/releases/0.217.0-alpha.5-aarch64-apple-darwin/traex`,
Provider binary digest
`sha256:f24560cc3099f0400a71b003a84604fb76e88a12953db1dbb1630239de18dfcd`,
Core binary digest
`sha256:edcd86d71fbdd81da2eca59581da8cff0a0432b1944983e1d078958e8b94818f`,
Core schema digest
`sha256:52f03b8cf1021043b9a962b3fb891dfc06b1806754ff49ef81d4ef62afdbe6bb`,
protocol generation 1, Darwin arm64, and
`herdr-flow.provider-probe@6`. There was no cross-role identity drift.

Every record reports block-free execution, exact allowed capabilities,
rejection of forbidden operations, observed completion, and full teardown of
the holder, socket, temporary root, and qualification workspace. Each payload
SHA-256 matches its record filename; every file is mode `0400` with one hard
link. No failed attempt or retry was added.

The exact Provider certification gate is therefore satisfied for all five
enabled roles. Ticket 015 is closed. Ticket 016 may now evaluate only the
selected Project/T5 capabilities and final local-release handoff under its own
authorization and safety constraints.
