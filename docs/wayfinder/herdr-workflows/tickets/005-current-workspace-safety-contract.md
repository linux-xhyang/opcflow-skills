---
id: herdr-workflows-005
title: Define the caller-provided workspace safety contract
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-001
---

## Question

When a run operates directly in the caller-provided `cwd`, including a manually
created worktree or an already-dirty working tree, what baseline must be
recorded and what ownership, scope, conflict, sensitive-file, generated-file,
and commit rules prevent the workflow from modifying or committing unrelated
user work?

The decision must define how read-only-source roles receive a writable Attempt
output root, how Tester scratch/cache roots are distinguished from source, and
how Developer and Committer changes are attributed without silently resetting
violations.

## Proposal under review: project profile and workspace set

A Run must not treat one `cwd` as all of its context. It resolves a named
Project Profile into a Workspace Set with three distinct responsibilities:

| Workspace | Logical role | Default access | Current local repository |
| --- | --- | --- | --- |
| `target` | source to diagnose, change, review, test, and commit | role-dependent | `spatial_runtime` |
| `analysis_skills` | issue intake, routing, and diagnosis Skills | read-only | `spruntime-analysis-toolkit` |
| `test_provider` | test-case definitions and device-execution protocol | read-only, controlled execution | `pui_automation` |

Portable project policy belongs to:

```text
config/herdr-flow/projects/spatial-runtime.yaml
```

It names logical workspaces rather than absolute paths and declares:

- the target repository's instruction-discovery policy;
- analysis Skill roots and routing metadata;
- the test provider's instruction and test-case roots;
- per-role workspace access;
- allowed generated, scratch, cache, and Artifact roots;
- command allowlists, including only `just pack` and `just build_runtime` for
  `spatial_runtime` builds;
- required setup, teardown, environment-restoration, and evidence rules.

Machine-local path and device bindings belong to:

```text
~/.config/herdr-flow/projects/spatial-runtime.local.yaml
```

The local file maps the logical workspace names to this machine's absolute
paths and may provide non-secret device selectors or local scratch roots. It
must not contain credentials. An explicit Run `--cwd` overrides only the
`target` path, allowing the caller to supply a manually created worktree while
the analysis and test-provider repositories keep their configured bindings.

The reusable `bug-fix` Workflow names a `project` input and logical resources;
it does not contain these repository paths or project-specific commands.

## Run-context injection

Before the first Stage, the Coordinator resolves both configuration layers and
writes an immutable, schema-versioned `run-context.json` in Run state. It
records at least:

- the Project Profile and local-binding digests;
- each workspace's canonical real path, Git identity and HEAD;
- a canonical dirty baseline and source manifest fingerprint;
- discovered `AGENTS.md` and selected `SKILL.md` paths and digests;
- the selected analysis Skills and test entry points;
- the build/test command allowlists;
- role-specific read, write, execute, scratch, cache, and commit scopes;
- required external-state teardown checks.

Each role receives only a projection of that context:

- Analyzer receives read-only target input, the matched subset of toolkit
  Skills, and its writable Attempt root. The complete Skill catalog is not
  loaded into every prompt.
- Developer receives the writable task scope in `target`, the approved build
  commands, the Analysis Artifact, and no write access to support repositories.
- Reviewer receives read-only target and Artifacts for the exact candidate
  fingerprint.
- Tester receives read-only source inputs, controlled test-provider execution,
  explicit scratch/cache/generated roots, and the applicable `pui_automation`
  instructions. Device or environment mutations require verified teardown.
- Committer receives only target Git metadata, the approved pathspec, and the
  exact candidate fingerprint; it never stages support-repository changes.

Changing a resolved repository, instruction file, selected Skill, Project
Profile, or local binding while the Run is active is dependency drift. The
Coordinator blocks before the next state transition and requires explicit
human reconciliation; it does not silently reload configuration. Long-running
builds and tests remain attached to their existing Herdr session and are never
restarted merely to refresh status.

## Decisions still required

The Workspace Set version of the safety questions is:

1. May a Run start when `target` is already dirty, provided its canonical
   baseline is frozen and task ownership does not overlap existing changes?
2. Should task ownership use exact repository-relative paths, with a new path
   requiring an explicit ownership addition before modification?
3. Should candidate fingerprints use a canonical manifest of owned paths,
   modes, file bytes, deletions, and rename pairs, hashed with SHA-256?
4. Should any external write overlapping owned paths block immediately, while
   unrelated target writes and all support-workspace drift block at the next
   transition for human reconciliation?
5. May Developer and Tester write only declared generated/scratch/cache roots,
   with those outputs excluded from commit scope unless a path is explicitly
   promoted to task-owned source?
6. Must sensitive paths such as credentials, user-local configuration, Git
   internals, provider state, hooks, and Skill sources always be outside task
   ownership?
7. Must Committer stage an exact approved pathspec and reject any staged or
   unstaged mismatch from the approved candidate fingerprint?
8. On every violation, should the Run preserve evidence and stop without
   reset, checkout, clean, stash, deletion, or automatic conflict repair?
9. Should analysis Skill routing and test-case selection be pinned in
   `run-context.json`, with later changes requiring a new Attempt or human
   reconciliation rather than silently changing the active Attempt?
10. Should `pui_automation` remain unchanged by the Run, with all test output
    redirected to Run scratch and all temporary device state verified restored
    before the Test Gate can pass?
11. Should an explicit `--cwd` be the only first-version override for the
    target workspace, with no automatic branch or worktree creation?

## Resolution

All eleven decisions are accepted as recommended. Adopt the multi-repository
Project Profile, immutable Workspace Set, exact-path ownership, SHA-256
candidate fingerprint, drift detection, generated-root separation,
device-restoration, and exact-path commit rules in
[Project Profile, Workspace Set, and Safety Contract](../../../herdr-flow/WORKSPACE_SAFETY.md).

Portable project policy lives under `config/herdr-flow/projects/`, while
machine-local path and device bindings live under
`~/.config/herdr-flow/projects/`. A Run may inspect an already-dirty target but
cannot claim overlapping caller changes. Violations preserve evidence and stop
for a human without automatic reset, stash, clean, deletion, or conflict
repair. The first version accepts only an explicit `--cwd` target override and
does not provision branches or worktrees.


