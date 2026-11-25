---
id: herdr-workflows-map
title: Design an extensible Herdr engineering workflow
status: closed
labels:
  - wayfinder:map
assignee:
---

## Destination

Produce an implementation-ready specification for a thin, deterministic
`herdr-flow` Coordinator in `opcflow`: it must run the Bug analysis, fix,
review, test, and local-commit workflow through Herdr Core, while preserving
explicit extension points for requirement research and requirement development.

## Notes

- This map plans the implementation; it does not implement the Coordinator,
  roles, workflows, or schemas.
- Herdr Core 0.1.21 remains unchanged and is the execution backend. Its native
  templates and terminal, event, document, machine, and messaging APIs are the
  integration boundary.
- The deterministic Coordinator is a new, thin `herdr-flow` component owned by
  this repository. It starts with only the behavior required by the Bug flow,
  not a general-purpose workflow engine.
- Roles stay as Herdr-native `templates/*.md`. Workflow definitions and
  business Artifact schemas are owned and interpreted by `herdr-flow`, not by
  Herdr Core.
- Agent provider and model are configurable per role. TraeX CLI is the current
  default; Claude remains a supported provider.
- The Bug flow is `analysis -> fix -> review + test -> commit`. Review and test
  may run concurrently. A blocking finding or code failure returns to fix, for
  at most two automatic repair attempts before human escalation.
- The commit role creates a local commit only after all gates pass. Push and PR
  creation are not automatic.
- The current default uses the caller-provided working directory. It never
  creates a branch or worktree. A manually prepared worktree is just another
  `cwd`.
- Automatic remote branch/worktree provisioning may be added later through a
  workspace-provider extension after a development server is configured.
- Normal low-risk Bug work advances without human approval. Ambiguity,
  high-risk changes, unrecoverable environment failures, retry exhaustion, or
  workspace conflicts pause for a human.
- Structured Artifacts are the source of truth. `hc send` is notification and
  steering, never sufficient evidence that a gate passed.
- Requirement-research and requirement-development flows are modeled only far
  enough to test the extension boundary in this effort.

## Decisions so far

- [Define the minimal workflow domain model and configuration boundary](tickets/001-minimal-workflow-domain-model.md): use a thin Coordinator-owned, versioned state graph with immutable Artifacts and deterministic Gates, while Herdr Core owns only native role templates.
- [Prove the Herdr-backed Coordinator lifecycle](tickets/002-prove-herdr-coordinator-lifecycle.md): Herdr Core 0.1.21 supplies the required execution primitives when a narrow adapter enforces delivery checks, snapshot reconciliation, compare-and-swap state, and lifecycle safety.
- [Define Bug inputs, Artifacts, and gate contracts](tickets/003-bug-artifact-and-gate-contracts.md): pin versioned, fingerprint-bound Analysis, Change, Review, Test, and Commit Artifacts whose deterministic Gates explicitly advance, repair, retry, or require a human.
- [Set role boundaries, permissions, and agent-provider policy](tickets/004-role-boundaries-and-provider-policy.md): use five non-delegating roles behind a provider-neutral launcher, default to certified TRAE CLI with `--no-daemon`, and allow no permission downgrade or silent provider fallback.
- [Define the caller-provided workspace safety contract](tickets/005-current-workspace-safety-contract.md): resolve a Project Profile into a pinned multi-repository Workspace Set, preserve unrelated dirty work, enforce exact-path ownership and fingerprints, and commit only the approved target candidate.
- [Decide run-state, recovery, and idempotency semantics](tickets/006-run-state-recovery-and-idempotency.md): make crash-safe filesystem state authoritative, mirror only a CAS control projection in Herdr, and reconcile stable operations, terminals, Artifacts, external effects, and commits before resuming.
- [Shape the thin Coordinator runtime and command experience](tickets/007-coordinator-runtime-and-command-experience.md): use a foreground single-Run Python Coordinator over structured Herdr RPC, with read-only inspection, durable control requests, explicit resolution, provider doctor, and no daemon or generic engine.
- [Resolve Bug-loop concurrency, feedback, and escalation semantics](tickets/008-bug-loop-concurrency-and-escalation.md): validate one frozen candidate through concurrent Review/Test cohorts, combine evidence deterministically, allow two bounded repair cycles, and escalate with stable reason codes and immutable context.
- [Define Coordinator verification and acceptance strategy](tickets/009-test-and-acceptance-strategy.md): require six deterministic and environment-qualified tiers, strict Fake/isolated-Live Core boundaries, fingerprinted Provider/Project/device evidence, and separate fail-closed merge and deployment manifests.
- [Check the model against a requirement-research workflow](tickets/010-requirement-research-extension-check.md): keep the engine workflow-neutral through Input Sets, schema-identified subjects, structured clarification, frozen research provenance, deterministic result manifests, and scripted T0-T2 extension proof while deferring the actual Research Workflow.
- [Check the model against a requirement-development workflow](tickets/011-requirement-development-extension-check.md): add exact Requirement approval and Design/Development baselines, then reuse fingerprint-bound Review/Test/repair/local-commit semantics through a separately digested Development Context while deferring the actual future Workflow.
- [Decide deployment, compatibility, and operational boundaries](tickets/012-deployment-migration-and-operability.md): install immutable content-addressed per-user releases, admit exact Core/config/qualification tuples, preserve pinned Runs and user-owned files through transactional recovery, and expose only structured redacted diagnostics.

## Resolution

The planning destination is complete. The contracts under `docs/herdr-flow/`
define an implementation-ready thin Coordinator for the Bug workflow, with
deterministic Artifact/Gate semantics, Herdr lifecycle adaptation, caller-owned
workspace safety, crash recovery, CLI behavior, bounded concurrency and repair,
six-tier acceptance, requirement-workflow extension seams, and fail-closed
deployment/operability.

This map implemented no Coordinator, Workflow, Schema, role template, launcher,
or deployment transaction. Requirement Research and Requirement Development
remain disabled future workflows, and automatic remote worktrees, push, PR,
release, and production rollout remain out of scope.

## Not yet specified

- A graphical or Herdr-app entrypoint beyond the initial CLI may be specified
  after the command and resume experience is concrete.

## Out of scope

- Implementing or deploying `herdr-flow`, role templates, workflow files, or
  schemas during this Wayfinder effort.
- Modifying Herdr Core or adding native Workflow semantics to its upstream
  codebase.
- Provisioning the future development server or implementing automatic remote
  branch/worktree creation.
- Fully specifying requirement-research and requirement-development roles and
  prompts; this effort only validates that the shared model can express them.
- Automatic push, pull-request creation, merge, release, or production rollout.

