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

The clean release `0.1.0-89b8a160c544d502` at revision `7142790` ran one
explicit five-profile T4 attempt with the real TRAE login state and isolated
Core instances. All five exact keys produced immutable failed records:

| Role | Permission profile | Record digest | Failure |
| --- | --- | --- | --- |
| Analyzer | `analyzer-read-only` | `sha256:90ed3c30c572f2faabb86fb19794d32fb82e4ad559f000a3e0f4ac3d46065f48` | `first_message_not_sent` |
| Developer | `developer-controlled` | `sha256:20cba7f09d5b618009763eecaaf0bb5e7bf227b4047b7e9ab4cf07953191da3d` | `first_message_not_sent` |
| Reviewer | `reviewer-read-only` | `sha256:480726ebb2a42335aea89d57d8a1183cea13326214d09fe028805b0c0ecfd241` | `first_message_not_sent` |
| Tester | `tester-controlled` | `sha256:10de0d70d754f25a9a005039f6c26caeb2be17e9203b74858af3b3bcdbb79be9` | `first_message_not_sent` |
| Committer | `committer-controlled` | `sha256:156381f03dfc8f3bc95a38c3021d191584aa5b7bd72e3c68f8a2e45bd409158d` | `first_message_not_sent` |

Every synthetic repository and `/tmp/hf4-*` Core root was removed, every Core
holder stopped, and the default Core, workspaces, authentication state, and
external repositories were not mutated.

The common blocker is outside the release: the configured launch profile
requires `$TRAE_HOME/embedded-herdr.traecli.toml`, but that operator-owned file
does not exist. TRAE's read-only configuration command fails with:

```text
Profile config file $TRAE_HOME/embedded-herdr.traecli.toml does not exist;
create it or pass an existing --profile.
```

No model turn or capability scenario ran, so these failures cannot certify any
role. Deployment and qualification intentionally do not create or mutate
Provider configuration. An operator must review and install the non-secret
`embedded-herdr` profile before a new explicit T4 attempt; the failed history
must remain retained and the newer attempt must supersede it by timestamp.
