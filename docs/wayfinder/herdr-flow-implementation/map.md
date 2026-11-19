---
id: herdr-flow-implementation-map
title: Implement and qualify the Herdr Bug workflow
status: open
labels:
  - wayfinder:map
assignee:
---

## Destination

Deliver the specified `herdr-flow` Coordinator as a versioned local Python
package that can safely run the Bug analysis, fix, concurrent review/test,
bounded repair, and local-commit workflow through Herdr Core with TRAE CLI,
then install, diagnose, roll back, and qualify that exact release.

## Governing contracts

- [Domain vocabulary](../../herdr-flow/GLOSSARY.md)
- [Bug Artifacts and Gates](../../herdr-flow/BUG_CONTRACTS.md)
- [Herdr adapter](../../herdr-flow/HERDR_ADAPTER.md)
- [Role and Provider policy](../../herdr-flow/ROLE_PROVIDER_POLICY.md)
- [Workspace safety](../../herdr-flow/WORKSPACE_SAFETY.md)
- [Run state and recovery](../../herdr-flow/RUN_STATE_RECOVERY.md)
- [Coordinator CLI](../../herdr-flow/COORDINATOR_RUNTIME_CLI.md)
- [Bug concurrency and repair](../../herdr-flow/BUG_LOOP_CONCURRENCY.md)
- [Verification and acceptance](../../herdr-flow/TEST_ACCEPTANCE.md)
- [Deployment and operability](../../herdr-flow/DEPLOYMENT_OPERABILITY.md)

## Execution rules

- Each implementation ticket delivers its own deterministic tests and contract
  traceability. A final acceptance ticket does not excuse missing component
  tests.
- Only one non-Research ticket is claimed and executed per Wayfinder round.
- No ticket may reset, stash, clean, overwrite, or absorb unrelated user
  changes.
- The caller-provided working directory is used as-is. No branch or worktree is
  created automatically.
- Herdr Core remains unchanged. Runtime control uses structured `hc connect`
  JSON-RPC, not parsed human CLI output.
- The five Bug roles do not create child Agents.
- TRAE CLI is the first default Provider. No other Provider may auto-advance
  without its own exact certification.
- Any `spatial_runtime` build is limited to `just pack` or
  `just build_runtime`. Repository build skills and all other build commands
  are forbidden.
- `pui_automation` execution must use TaskManager plan/claim/lease/writeback and
  verified device restoration. `--keep-device` is forbidden.
- No automatic push, PR, merge, remote worktree, release publication, or
  production rollout is introduced.

## Delivery sequence

The ticket metadata is the source of truth for the open frontier and
dependencies. The intended phases are:

1. deterministic package, configuration, state, Core, Workspace, Provider, and
   Workflow foundations;
2. Stage execution, Bug repair loop, CLI/recovery, and future-workflow seams;
3. portable templates/config and T0-T3 closure;
4. transactional deployment followed by exact T4/T5 qualification.

## Decisions so far

- [Scaffold the Python package and deterministic primitives](tickets/001-python-package-and-deterministic-primitives.md): establish the offline-installable Python 3.11/3.12 package, side-effect-free version command, versioned canonical JSON and SHA-256 contracts, typed persisted identities, and eleven traced T0/T1 acceptance cases without introducing Workflow behavior or general dependency injection.
- [Implement strict configuration and Project resolution](tickets/002-configuration-and-project-resolution.md): load versioned portable/local YAML fail-closed, fingerprint effective Provider and Project inputs, resolve the three-workspace Spatial Runtime context with confined instruction/Skill digests and exact build capabilities, and expose a read-only redacted configuration doctor without shipping production config yet.
- [Implement durable Run, Artifact, journal, and recovery storage](tickets/003-durable-run-artifact-and-recovery-store.md): make a private filesystem Run root authoritative through immutable digest-bound records, atomic journal/state publication, replay, single-owner epoch/sequence fencing, canonical Input Sets, Attempt/Artifact/operation/control ledgers, inspection-only export, four-boundary fault recovery, and a one-way snapshot-derived Herdr document CAS projection seam without connecting Core.
- [Implement the Herdr JSON-RPC adapter and Core harness](tickets/004-herdr-jsonrpc-adapter-and-core-harness.md): pin the structured generation-1 JSON-lines boundary, typed template/terminal/document operations, first-message and normalized Core facts, CAS conflicts, snapshot/ordered-event/missed/reconnect/cancel semantics, a schema-limited strict socket Fake Core with sanitized traces, and an isolated credential-free T3 harness that owns only its short-lived session and proves teardown.
- [Implement Workspace admission, ownership, fingerprints, and Git effects](tickets/005-workspace-admission-and-git-effects.md): freeze caller and support repository observations including ignored state, enforce approval-bound ownership and generated-write receipts, project least-authority three-repository Workspace Sets, fingerprint typed task-owned candidates, and execute or recover one exact local commit from durable Run intent without disturbing unrelated work or creating a branch/worktree.
- [Implement provider-neutral launch and certification records](tickets/006-provider-launcher-and-certification-store.md): build digest-bound shell-free TRAE launch plans with per-Run readiness and final binary revalidation, keep Claude manual-only with its native safe permission mode, project five least-authority role profiles including prepared-index exact-path Committer effects, and select only exact fresh immutable T4 evidence from a private tamper-evident certification store with redacted public doctor output.
- [Implement Workflow parsing, deterministic Gates, and Bug schemas](tickets/007-workflow-gates-and-bug-artifact-schemas.md): freeze the exact `bug-fix@1.0.0` graph, Gate/schema/result bindings, all-members-ready validation barrier, three bounded counters, workflow-neutral envelope and subject dispatch, eight strict Bug Artifact families, confined evidence and typed reference closure, one format-repair decision, and deterministic Stage/join Gate tables without enabling Stage execution or future workflows.
- [Implement Stage execution and terminal lifecycle recovery](tickets/008-stage-execution-and-terminal-recovery.md): join durable Attempt/operation records, exact Herdr terminal receipts, atomic Provider launch-context bootstrap, least-authority Workspace/resource projections with exact-path fail-closed enforcement, universally candidate-first Artifact acceptance, typed wait/block/exit/loss outcomes, fresh-snapshot exact-address reconciliation, one distinctly receipted format repair, and durable cancel/mandatory-teardown interrupt/kill recovery without label-only adoption or uncertain replay.
- [Implement the Bug validation, repair, and escalation loop](tickets/009-bug-loop-concurrency-repair-and-escalation.md): freeze exact Validation Cohorts, launch concurrent Review/Test siblings from fresh live context, join accepted Artifacts independent of order, bind the single Test retry and every teardown to its exact Attempt, normalize mixed feedback into one immutable repair task, reuse a Developer conversation only across an exact next-turn boundary, fail closed across delivery crashes, bound repair to two cycles, drain every sibling before cancellation or escalation, and gate commit readiness on the latest candidate, Workspace, teardown, and external-state evidence.
- [Implement CLI, control inbox, resume, resolution, and cancellation](tickets/010-cli-control-resume-and-cancellation.md): expose versioned read-only and foreground commands with stable exits, consume immutable digest-bound control requests across crash gaps, perform ordered recovery before any effect, keep stop distinct from cancellation, require verified teardown and stopped activity before cancellation completes, apply typed input/retry/provider resolutions only from exact durable evidence, and preserve idempotency across signals, ownership changes, and resolution-application crashes.
- [Implement and test future Workflow seams without enabling them](tickets/011-future-workflow-seams-without-enablement.md): extract the canonical effective Input Set, closed versioned subject/reference and trace identities, constrained exact-Artifact approval intents and Coordinator builders, and a candidate-independent Development Context with trace-aware feedback admission; prove Research/Development T0-T2 seam matrices while leaving every future Workflow, role, schema family, Gate, and approval handler disabled.
- [Add portable Bug config, native templates, and TRAE defaults](tickets/012-portable-config-templates-and-trae-defaults.md): ship the sole `bug-fix@1.0.0` graph, eight concrete Bug schema documents, the three-workspace Spatial Runtime Project Profile, exact five-role TRAE launch/capability/permission mappings, and five provider-neutral Artifact-only Herdr templates; pin every release file by digest while keeping absolute bindings machine-local, user files untouched, future Workflows disabled, and deployment deferred.

## Out of scope

- Enabling Requirement Research or Requirement Development workflows.
- Modifying Herdr Core.
- Automatic development-server or remote workspace provisioning.
- In-place Run migration.
- Linux, x86_64, container, network-filesystem, system-wide, or multi-user
  installation.
- Push, PR, merge, release publication, or production deployment.
