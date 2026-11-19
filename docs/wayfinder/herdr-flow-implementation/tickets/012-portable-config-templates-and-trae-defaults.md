---
id: herdr-flow-impl-012
title: Add portable Bug config, native templates, and TRAE defaults
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-002
  - herdr-flow-impl-006
  - herdr-flow-impl-008
  - herdr-flow-impl-010
---

## Objective

Materialize the reviewed contracts as portable release configuration and five
provider-neutral native Herdr role templates.

## Scope

- Add Bug Workflow, all enabled schemas, Spatial Runtime Project Profile,
  provider defaults, permission profiles, and five Herdr templates.
- Make templates invoke stable `herdr-flow agent launch` commands rather than
  Claude directly.
- Bind the target, analysis-toolkit, and PUI automation repositories through
  machine-local Project files, not portable absolute paths.
- Encode non-delegation, Artifact-only results, role capabilities, exact build
  allowlist, and TaskManager/device obligations.
- Add strict config/template digest and snapshot tests.

## Acceptance

- Analyzer, Developer, Reviewer, Tester, and Committer resolve to exact TRAE
  launch/capability profiles with no fallback.
- Absolute host paths and credentials do not appear in portable files.
- Requirement workflows remain absent/disabled.
- Existing user templates and local overrides are not touched by tests.

## Resolution

Materialized the reviewed first-version release catalog under
`config/herdr-flow/`: the only enabled Workflow is `bug-fix@1.0.0`, its static
graph binds the five stages to the frozen Gate/schema/result contracts, and
the schema registry closes over exactly the eight Bug Artifact families. Each
registry entry now points to a real identity- and semantic-version-marked JSON
Schema document. The shared envelope pins the Bug subject, digest-bearing
Artifact/evidence references, Input Set, Workflow, Stage, and Attempt fields;
the existing strict Python registry remains the runtime semantic validator.
Requirement Research and Requirement Development configuration remains absent.

Added the portable `spatial-runtime` Project Profile with exactly three logical
workspaces. It selects the target `AGENTS.md`, the analysis toolkit's
`meego-analyzer` entry, the PUI `AGENTS.md`, and the
`smartest-task-manager` entry by confined relative paths; absolute checkout
paths remain exclusively machine-local. The build capability is exactly
`just pack` and `just build_runtime`. PUI external-state obligations require
validate/plan, successful claim, stable worker/lease identity, heartbeat,
TaskManager writeback and validation, verified device restoration, and forbid
`--keep-device`.

Extended strict provider defaults with one explicit role and permission
profile per Analyzer, Developer, Reviewer, Tester, and Committer. The public
`resolve_role_profile` seam combines effective machine-local executable
selection with the exact portable TRAE provider, `GPT-5.6-Sol` model,
`embedded-herdr` launch profile, frozen capability tuple, tool policy,
non-delegation, sandbox, permission mode, approval policy, and automatic
eligibility. All five roles must be present together; unknown roles, broadened
capabilities, missing permission records, tool conflicts, delegation, and
implicit fallback fail closed. Older configuration fixtures without role
profiles remain loadable but cannot resolve a role.

Replaced the three legacy direct-provider templates with exactly five
provider-neutral `bug-*` native templates. Every command uses
`herdr-flow agent launch --role <role>`, forbids child Agents, treats only its
structured Artifact as business output, and records a checkable completion
condition. Developer retains the Spatial Runtime build allowlist; Tester
retains the full TaskManager lease/writeback and device-restoration contract;
Committer is limited to the prepared exact-path single local commit. No
template invokes a provider or `hc send` directly.

Added production catalog/doctor resolution, exact role mapping, native
template, concrete schema closure, future-Workflow absence, byte snapshot, and
read-only local-override tests. All machine bindings and user template fixtures
use temporary directories and are verified byte-identical after loading. A
release snapshot pins every portable config/schema/template file by SHA-256,
and the wheel regression now copies the release config into its isolated
project and includes these tests.

The acceptance catalog contains 216 unique cases with 216 loadable selectors.
The final tree discovers 292 tests: the 291 non-wheel tests resolve to 288
passes and three opt-in Live-Core skips after the one stale pre-Ticket-012
readiness assertion was updated and rerun. The locked wheel installs offline
and passes its expanded internal suite under Python 3.11 and 3.12; its initial
sandbox-only uv cache denial was resolved by the approved read-only cache
rerun. Source/test compilation, JSON parsing, portable host-path/credential
audit, and whitespace checks pass. No user Home configuration, deployment
transaction, source repository, branch, worktree, commit, push, or future
Workflow enablement was introduced.
