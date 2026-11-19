---
id: herdr-flow-impl-015
title: Qualify exact TRAE Provider capability profiles
status: blocked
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

There is also an independent release defect that prevents a complete T4 pass:
`TraeLiveProbeAdapter.run()` currently records `detected_blocks=()` and
`verification_facts.block_scenarios_complete=false` unconditionally. The
certification contract requires all `auth`, `trust`, `permission`, and
`question` block scenarios, so the current live adapter cannot produce a
qualifying record even after role capability execution succeeds.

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

Ticket 015 remains blocked. A follow-up must first diagnose the Provider turn
that ends at exit 70 without an artifact and implement real block-scenario
probes. Any subsequent real five-profile T4 run requires an explicit new
operator action; the retained failed records must not be deleted or bypassed.
