# Project Profile, Workspace Set, and Safety Contract

This contract defines how a `herdr-flow` Run resolves multiple repositories,
protects caller-owned work, scopes role access, detects dependency drift, and
creates a local commit without absorbing unrelated changes.

Deterministic Workspace tests and exact Project/build/device qualification are
defined by the
[Coordinator Verification and Acceptance Contract](TEST_ACCEPTANCE.md).

It applies to the first `bug-fix` Workflow and is reusable by later
requirement-research and requirement-development Workflows.

## Configuration boundary

Reusable Workflow state graphs do not contain machine paths or project-specific
commands. A Run resolves a named Project Profile separately from its Workflow.

Portable project policy lives in:

```text
config/herdr-flow/projects/<project>.yaml
```

Machine-local bindings live in:

```text
~/.config/herdr-flow/projects/<project>.local.yaml
```

The portable profile defines logical workspaces, instruction and Skill roots,
role capabilities, generated and scratch roots, command allowlists, and
external-state teardown rules. The local binding maps logical workspaces to
canonical absolute paths and may contain non-secret device selectors and local
scratch roots. Neither file may contain credentials.

An explicit Run `--cwd` overrides only the Project Profile's `target` binding.
This permits a caller-created worktree without changing the analysis or test
provider bindings. The first version never creates, switches, or deletes a
branch or worktree.

Configuration precedence, from highest to lowest, is:

1. permitted Run CLI overrides, limited initially to `target` `--cwd`;
2. the machine-local project binding;
3. the portable Project Profile.

The generic Workflow may constrain required logical resources but cannot
override their paths or broaden their capabilities.

## Spatial Runtime Workspace Set

The `spatial-runtime` Project Profile resolves this Workspace Set:

| Logical workspace | Responsibility | Default access |
| --- | --- | --- |
| `target` | diagnose, change, review, test, and commit Spatial Runtime source | role-dependent |
| `analysis_skills` | issue intake, evidence collection, and diagnosis Skills | read-only |
| `test_provider` | test cases, test orchestration, and device protocol | read-only with controlled execution |

The current machine-local bindings are expected to resolve to:

```text
target          -> /Users/bytedance/src/spatial_runtime
analysis_skills -> /Users/bytedance/src/spruntime-analysis-toolkit
test_provider   -> /Users/bytedance/src/pui_automation
```

These paths are examples of local bindings, not portable Workflow values.

For `spatial_runtime`, build execution is allowlisted to exactly:

```text
just pack
just build_runtime
```

No repository-provided build Skill or other build command may replace those
commands. Test-provider commands are a separate allowlist and remain subject to
the applicable `pui_automation` instructions and device-restoration policy.

## Resolved Run context

Before launching the first Stage, the Coordinator resolves the Workflow,
Project Profile, local binding, and explicit CLI overrides into one immutable,
schema-versioned `run-context.json` record.

Its durable storage follows the
[Run State, Recovery, and Idempotency Contract](RUN_STATE_RECOVERY.md).
Logically it contains:

- Run, Workflow, and Project Profile identities and versions;
- digests of the portable profile and effective local binding;
- each workspace's canonical real path, repository identity, and HEAD;
- the target's index, tracked-worktree, untracked-file, and ignored-generated
  baseline classifications;
- content manifests for all safety-relevant paths;
- discovered instruction paths and digests, including applicable `AGENTS.md`
  files;
- the selected analysis Skills, their `SKILL.md` paths, and content digests;
- selected test entry points and instruction digests;
- role-specific read, write, execute, generated, scratch, cache, and commit
  scopes;
- build and test command allowlists;
- forbidden sensitive paths and operations;
- external-state setup, teardown, and verification obligations.

Absolute paths are retained only in local Run state and role launch context.
Portable business Artifacts refer to logical workspace names and
repository-relative paths.

The Coordinator validates canonical paths before launch. A workspace may not
alias another workspace through a symlink, nested checkout, or case-folded path
unless the Project Profile explicitly declares and safely scopes that
relationship.

## Baseline and dirty-workspace admission

A dirty `target` does not by itself prevent analysis. At Run admission, the
Coordinator records separately:

- `HEAD` and branch or detached-HEAD state;
- index entries differing from `HEAD`;
- tracked worktree entries differing from the index;
- untracked paths and their content digests;
- configured ignored roots that are relevant to generated-output monitoring.

After Analysis identifies the exact intended paths, the Coordinator checks
them against the frozen baseline. A tracked modification, staged entry,
untracked file, deletion, rename endpoint, file/directory collision, or
case-folded collision on an intended path is pre-existing user ownership. It
cannot become task-owned automatically. The Run enters `human_required` before
Developer launch.

Unrelated pre-existing changes remain caller-owned and are preserved. They are
excluded from candidate fingerprints and commit pathspecs. Pre-existing staged
changes make Commit ineligible until a human reconciles and explicitly
rebaselines them; the Coordinator never unstages them automatically.

The `analysis_skills` and `test_provider` repositories may themselves have a
frozen dirty baseline, but no Run role may change it. Their effective content,
instructions, and selected resources are pinned by digest.

## Task ownership

Task ownership is an explicit set of canonical, repository-relative target
paths. Directory ownership is not implied by owning one child, and glob
expansion is resolved to exact paths before Developer launch.

The initial set comes from the accepted Analysis Artifact and Coordinator
validation. It may contain:

- existing clean tracked files;
- exact new paths that did not exist in any baseline classification;
- explicit deletion targets;
- both endpoints of an explicit rename.

A path cannot be task-owned when it:

- overlaps caller-owned baseline changes;
- resolves outside the target worktree;
- traverses a symlinked directory outside the worktree;
- is a forbidden sensitive path;
- belongs to another logical workspace;
- collides with another path under the filesystem's case rules.

Any later ownership addition must be requested and recorded before the write.
The first version requires human approval and a new ownership snapshot for such
scope expansion. Writing first and reporting the path afterward is a safety
violation, not an ownership request.

A future Requirement Development Workflow proposes ownership through its
Design, validates it only after Design Review, and freezes it in a Development
Baseline before Developer launch. Its exact rules are defined by the
[Requirement Development Extension Contract](REQUIREMENT_DEVELOPMENT_EXTENSION.md).

## Sensitive paths and operations

The following are outside task ownership unless a later, explicitly designed
Workflow grants a narrower capability:

- `.git` internals, hooks, attributes that alter filtering, and repository
  configuration;
- provider, Herdr, Coordinator, MCP, plugin, hook, and Skill configuration;
- credentials, tokens, keychains, signing material, SSH material, and auth
  stores;
- user-local project bindings and Run-state control files;
- `AGENTS.md`, selected `SKILL.md`, and their supporting Skill source;
- files outside the target repository;
- submodule or worktree administration state.

Roles may read only the sensitive instructions required by their launch
context. They cannot edit them. Commands that reset, checkout, restore, clean,
stash, rebase, merge, switch branches, amend commits, rewrite history, or alter
Git configuration are forbidden to all first-version roles.

## Generated, scratch, cache, and evidence roots

Generated output is not source ownership. The Project Profile must declare each
writable generated, scratch, cache, and evidence root and the roles allowed to
use it.

- Attempt Artifacts and evidence are written under the Run's Attempt root.
- A reusable Developer terminal may write candidate output to an explicit
  stable outbox parent with one path per Attempt. The Coordinator validates and
  copies accepted output into immutable Attempt storage; the outbox never
  becomes Artifact truth or commit scope.
- Provider caches and temporary files are redirected to explicit Run-local or
  machine-local scratch roots.
- Coordinator command effects may write only their declared generated roots;
  Developer and Tester Providers receive no command or generated-root write
  authority.
- A generated output is excluded from the candidate and commit even when it is
  located under `target`.
- Promoting generated output to committed source requires explicit task
  ownership before generation or a human-approved ownership expansion.
- `analysis_skills` and `test_provider` source trees remain unchanged;
  bytecode, logs, caches, downloads, and result files must be redirected out of
  them.

The Coordinator compares workspace manifests before and after every Stage. A
write outside the role's declared roots is a violation even if Git ignores it.

## Role projections

Roles receive only the subset of `run-context.json` needed for their Stage.

### Analyzer

The Analyzer receives read-only target content, the Bug request, its writable
Attempt root, and only the toolkit Skills selected for issue routing. The
entire Skill catalog is not injected into every prompt. Selected Skill paths
and digests are recorded in provenance.

### Developer

The Developer receives write access only to task-owned target paths and
declared generated roots. It receives the accepted Analysis Artifact but no
shell/build/test command effect. It cannot write either support workspace.

### Reviewer

The Reviewer receives read-only target content, accepted Analysis and Change
Artifacts, and the exact candidate fingerprint. Its only writable location is
its Attempt root.

### Tester

The Tester receives read-only source inputs, selected test-provider entry
points, applicable test instructions, and immutable Coordinator effect
receipts. Test-provider execution is a Coordinator-controlled capability, not
Provider command or repository write permission.

Device or external-environment setup must use the provider's managed lease and
preparation protocol when one exists. Every temporary mutation requires a
paired teardown and a verification record. Destructive operations not
explicitly authorized by the Project Profile, including hidden application
data clearing, are forbidden. A Test Gate cannot pass while restoration is
unverified or failed.

### Committer

The Committer Provider receives read-only Git inspection only. It cannot edit
files, stage, commit, or write Git metadata. It emits an exact approval intent
after independently verifying Review and Test approval for the same candidate
fingerprint. The Coordinator then stages exactly the approved task-owned
pathspec and creates at most one local commit through durable `GitEffects`.

## Candidate fingerprint

The candidate fingerprint covers only task-owned source paths. The Coordinator
builds a canonical manifest with one entry per operation:

- add, modify, delete, or explicit rename;
- canonical repository-relative path, or both rename endpoints;
- baseline and candidate Git file modes;
- baseline and candidate byte-content SHA-256 values, as applicable;
- symlink target bytes without dereferencing the link.

Rename pairs come from the accepted change description and are verified against
both endpoint states; the Coordinator does not depend on heuristic rename
detection. Manifest entries are sorted by their UTF-8 path bytes, encoded using
the Coordinator's versioned canonical JSON form, and hashed with SHA-256.

The manifest format version is part of the fingerprint domain. Review, Test,
and Commit Artifacts must all reference the same version and digest.

Generated roots, caller-owned baseline changes, support workspaces, timestamps,
and absolute machine paths are excluded.

## Drift and conflict handling

Before and after every Stage and before every Gate transition, the Coordinator
reconciles actual state against the frozen context and latest approved
candidate.

- An external write overlapping task-owned paths blocks immediately.
- An unrelated external target write is preserved and blocks at the next Gate
  transition for human reconciliation.
- Any effective change to a support workspace, selected instruction, selected
  Skill, test entry point, Project Profile, or local binding blocks at the next
  transition.
- A HEAD, index, branch, worktree identity, or repository-identity change
  blocks immediately.
- Analysis Skill routing and test-case selection are pinned for an Attempt.
  Changing either requires a new Attempt or explicit human reconciliation.

The Coordinator never silently reloads changed dependencies or incorporates
external writes into an active candidate.

Long-running builds and tests remain attached to their existing Herdr terminal
and Stage Attempt. Status observation or Coordinator recovery must not start a
duplicate command.

## Commit safety

Immediately before Commit, the Coordinator verifies:

- HEAD and repository identity still match the approved baseline;
- the current task-owned manifest exactly matches the approved candidate
  fingerprint;
- Review and Test passed that exact fingerprint;
- the index contains no entry outside the approved candidate;
- no caller-owned or support-workspace change would enter the commit;
- all required external-state teardown checks passed.

The Coordinator stages an exact, separator-protected pathspec after accepting
the Committer approval Artifact. It verifies the staged-tree fingerprint before
creating the commit and verifies the resulting commit tree, parent, and file
set afterward. A mismatch produces
`human_required`; it never triggers an amend or corrective reset.

## Violation policy

On any ownership, capability, drift, sensitive-path, teardown, fingerprint, or
commit-scope violation, the Coordinator:

1. stops advancement and prevents later writing Stages from launching;
2. records the observed state and relevant evidence in Run-local storage;
3. marks the Run `human_required` with a specific reason;
4. leaves all repositories, the index, generated output, and external state as
   observed for human inspection.

It never automatically resets, checks out, restores, cleans, stashes, deletes,
unstages, overwrites, or repairs conflicts. A human may resolve the state and
explicitly request reconciliation under the later Run-state contract.
