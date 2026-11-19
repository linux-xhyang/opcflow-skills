---
id: herdr-flow-impl-002
title: Implement strict configuration and Project resolution
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-001
---

## Objective

Implement versioned portable configuration plus non-secret machine-local
bindings with deterministic precedence, validation, and fingerprints.

## Scope

- Define strict schemas and loaders for Workflow, Schema registry, Project
  Profile, provider defaults, provider local overrides, and Project local
  bindings.
- Reject unknown fields, embedded credentials, path ambiguity, symlink escape,
  unsupported versions, and implicit fallback.
- Resolve the three-repository Spatial Runtime Workspace Set without accessing
  a device or running build/test commands.
- Fingerprint effective configuration, applicable instructions, selected Skill
  identities, command allowlists, and local override influence.
- Provide read-only configuration doctor output and redaction tests.

## Acceptance

- Precedence, canonical realpaths, schema versions, and fingerprints are stable
  across mapping order and process restart.
- Fixtures cover missing/extra fields, secrets, path nesting/case/symlink
  conflicts, dirty local overrides, and exact Project selection.
- The Spatial Runtime profile permits only `just pack` and
  `just build_runtime` as build capabilities.
- No source repository, global config, Core, Provider, or device is mutated.

## Resolution

Implemented the confirmed `load_configuration(...)`, `resolve_project(...)`,
and `herdr-flow doctor config --json` seams. Portable Workflow sources, the
Schema registry, Project Profiles, and Provider defaults now load from strict,
versioned YAML; machine-local Project bindings and Provider overrides are
validated separately and participate in typed catalog fingerprints.

The loader rejects unsupported versions, missing and unknown fields, duplicate
keys and identities, YAML anchors/aliases, credential-shaped fields, filename
identity mismatch, relative machine paths, configuration symlink escapes, and
undeclared local Provider overrides. Catalog fingerprints are stable across
mapping order and fresh-process reloads. Local Provider values have explicit
precedence without being emitted by doctor output.

Project resolution applies `--cwd` only to `target`, canonicalizes the target,
analysis-toolkit, and test-provider roots, rejects alias/nesting/case conflicts,
confines selected instructions and Skills to their logical workspace, and
fingerprints their exact bytes. The `spatial-runtime` profile schema enforces
exactly `just pack` and `just build_runtime` as build capabilities.

The read-only doctor emits versioned ready/not-ready JSON, stable reason codes,
configuration/Project/resource digests, and redacted Provider facts. It does
not call Core or a Provider, access a device, run build/test commands, or write
user state.

Twelve ticket-specific T0/T1 cases were added to the acceptance catalog,
bringing it to 23 unique resolvable selectors. The 32-test
foundation/configuration suite passed from installed wheels under both Python
3.11.14 and 3.12.11 with locked PyYAML 6.0.3 in fully offline temporary
environments. No portable production config or machine-local binding was
installed; those remain owned by ticket 012.
