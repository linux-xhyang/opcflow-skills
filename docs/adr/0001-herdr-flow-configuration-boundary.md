# ADR 0001: Keep Herdr Flow Configuration Outside Herdr Core

- Status: Accepted
- Date: 2026-11-16

## Context

Herdr Core 0.1.21 natively loads Markdown templates and provides persistent
terminals, parent-child relationships, labels, status, events, messages,
machines, and small atomic JSON documents. It does not load business Workflow
definitions or validate workflow Artifacts.

The first required workflow analyzes and fixes a Bug, reviews and tests the
change, and creates a local commit. Future requirement-research and
requirement-development workflows must reuse the same small domain model.

Putting unknown `workflows/` or `schemas/` directories beneath
`config/herdr-core` would imply that Herdr Core owns or understands them. A
fully generic orchestration platform would also exceed the current need.

## Decision

Add a thin, deterministic `herdr-flow` Coordinator owned by this repository.
Herdr Core remains unchanged and is used only as the execution backend.

Configuration ownership is explicit:

```text
config/herdr-core/templates/    # loaded by Herdr Core
config/herdr-flow/workflows/    # loaded by herdr-flow
config/herdr-flow/schemas/      # loaded by herdr-flow
config/herdr-flow/projects/     # portable project and workspace policy
~/.config/herdr-flow/projects/  # machine-local paths and non-secret bindings
```

The reusable Workflow references a Project Profile by identity. It does not
embed repository paths, project-specific build commands, Skill roots, test
providers, or device bindings. Project resolution and role-scoped injection
follow the separate workspace-safety contract.

Workflow definitions use versioned YAML directed state graphs. The first
version has only the primitives required by the Bug workflow:

- stages that reference a logical Role and Herdr template;
- immutable per-Attempt Artifacts;
- deterministic built-in Gates with named results;
- explicit Transitions, including bounded repair cycles;
- independent ready Stages that may run concurrently;
- explicit Escalation to a blocked Run.

Workflow YAML cannot contain arbitrary scripts or a general expression
language. The first version has no separate Role registry; each Stage directly
names its logical Role and default Herdr template. Provider, model, launch
command, and permission policy will be decided separately.

Runtime state and Artifacts are stored outside configuration. Their filesystem
and Herdr Core document split follows the
[Run State, Recovery, and Idempotency Contract](../herdr-flow/RUN_STATE_RECOVERY.md).

## Consequences

- Existing Herdr templates continue to work without modifying Herdr Core.
- `herdr-flow` can evolve its Workflow and Artifact versions independently
  under the
  [Deployment, Compatibility, and Operability Contract](../herdr-flow/DEPLOYMENT_OPERABILITY.md).
- Requirement workflows can validate the shared vocabulary without forcing
  their complete role and prompt design into the first Bug implementation.
- The repository must deploy and support one additional executable and its
  configuration.
- The Coordinator must adapt Herdr terminal and event behavior instead of
  relying on native Workflow semantics.

## Rejected alternatives

### Encode the whole workflow in a Coordinator Agent prompt

This reuses current templates but cannot deterministically enforce state,
schema validation, retries, recovery, and gates.

### Add Workflow semantics directly to Herdr Core

This expands the scope into an upstream Core change and couples business
workflow evolution to the Core release cycle.

### Store Workflow and Schema files under `config/herdr-core`

Herdr Core does not interpret those files. Keeping them there would obscure
ownership and compatibility responsibilities.

### Build a general-purpose workflow engine first

The initial destination needs a Bug workflow and two extension checks. More
primitive types should be added only when those concrete workflows require
them.

