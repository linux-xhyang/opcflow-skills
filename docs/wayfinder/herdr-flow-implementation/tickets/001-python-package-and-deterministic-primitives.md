---
id: herdr-flow-impl-001
title: Scaffold the Python package and deterministic primitives
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by: []
---

## Objective

Create the smallest installable `herdr-flow` Python package and test harness on
which every later contract can depend.

## Scope

- Add `pyproject.toml`, a reproducible dependency lock, `src/herdr_flow/`, and
  the `herdr-flow` console entrypoint for Python `>=3.11,<3.13`.
- Define explicit typed foundation values and deterministic test fixtures.
  Defer filesystem/process adapters and narrow clock/ID injection to the first
  owning modules; do not introduce a general dependency-injection framework.
- Implement canonical JSON and typed version/digest/operation/reason/exit-code
  primitives without Workflow behavior.
- Implement `--version --json` from build metadata with honest placeholders
  for not-yet-bundled manifests.
- Establish T0/T1 fixtures, temporary roots, deterministic seeds, and
  stdout/stderr capture.
- Record contract-to-test IDs in the initial acceptance catalog.

## Acceptance

- A clean local environment installs the wheel offline from the locked inputs.
- Unit/property tests prove canonicalization, stable identities, validation,
  JSON output, and exit-code enums on Python 3.11 and 3.12 fixtures.
- Package import and `--version --json` perform no Core, Provider, repository,
  network, device, or user-config access.
- No deploy script, Herdr template, or user directory is changed.

## Resolution

Implemented the installable `herdr-flow` 0.1.0 foundation package for Python
3.11 and 3.12 with a locked, dependency-free runtime and pinned
`setuptools==80.9.0` build backend. The public foundation seams are the
side-effect-free `herdr-flow --version --json` command, versioned canonical
JSON and SHA-256 helpers, and validated Semantic Version, operation, reason,
and exit-code identities.

The acceptance catalog records eleven deterministic T0/T1 cases, including
invalid JSON-domain values, non-scalar Unicode, recursive containers, invalid
persisted identities, and offline wheel installation. Final verification
resolved every catalog selector, passed all ten CLI/foundation tests under
both Python 3.11.14 and 3.12.11, and built and installed the locked wheel
offline into clean temporary environments for both supported interpreters.

This ticket introduced no Workflow behavior, filesystem/process adapter,
general dependency-injection framework, Core or Provider call, deployment
change, Herdr template change, or user-directory write.
