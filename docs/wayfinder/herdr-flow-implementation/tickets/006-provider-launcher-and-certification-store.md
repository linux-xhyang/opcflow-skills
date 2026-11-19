---
id: herdr-flow-impl-006
title: Implement provider-neutral launch and certification records
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-002
  - herdr-flow-impl-004
---

## Objective

Launch a configured role through an exact Provider/profile tuple and select
only matching immutable certification evidence.

## Scope

- Implement `herdr-flow agent launch` argument/env construction without shell
  interpolation or credential logging.
- Implement TRAE CLI `--no-daemon` profile resolution and deferred Claude
  profile support without certifying it.
- Implement permission/writable-root profiles and non-delegation instructions.
- Implement immutable T4 certification keys, records, seven-day freshness,
  newer-failure supersession, and every invalidation field.
- Implement no-fallback readiness selection and redacted doctor output.

## Acceptance

- Scripted Provider fixtures prove exact argv/env policy, first-message/status
  integration, blocks, exits, and forbidden-capability handling.
- Binary replacement, Core/schema, launcher/template, model/profile,
  permission, override, probe, OS/arch, failure, and expiry changes invalidate
  selection.
- No test needs real credentials or calls a real LLM.
- Claude and uncertified TRAE tuples cannot auto-advance.

## TDD seams

- `ProviderLauncher.prepare` validates one immutable launch context and exact
  certification identity, then returns the shell-free argv/environment plan.
  It catches policy, context, executable, and credential-forwarding mistakes;
  real Provider semantics remain T4 qualification evidence.
- `ProviderCertificationStore.record/select/doctor` owns immutable history,
  exact-key selection, freshness, failure supersession, and redacted mismatch
  facts. It catches reuse and fallback errors; it does not run a real Provider
  or infer semantic answer quality.

## Resolution

Implemented provider-neutral, digest-bound launch contexts and shell-free
execution plans through the public `ProviderLauncher` seam. TRAE automatic
plans pin `--no-daemon`, exact model/profile, safe sandbox and permission mode,
approval policy, working roots, tool policy, non-delegation context, and a
filtered credential environment. Every automatic Run revalidates runtime,
template, launcher, certification identity, and Provider binary; performs a
redacted `login status` readiness preflight; then rehashes the executable after
preflight and immediately before `execve`. Embedded-NUL/type errors and exec
failures map to stable readiness results rather than tracebacks.

Five role policies now fail closed on capability broadening. Read-only roles
cannot receive writable source roots, Developer is limited to its controlled
source projection, and Committer disables edit tools. Committer mutation
permissions are declared as static Herdr effect markers and expanded only from
the Run's frozen separator-protected pathspec, Coordinator-owned message file,
and Attempt-local prepared `GIT_INDEX_FILE`; arbitrary Git/shell patterns are
rejected. Certification state and the Provider executable must remain outside
every Agent-controlled writable, generated, scratch, and cache root. No branch
or worktree is created.

TRAE uses its supported `default` permission mode. Deferred Claude support
builds a real Claude-native manual plan using `manual`, remains ineligible for
automatic Stages, and creates no certification. Both Providers forbid child
Agent tools and filter inherited environment variables without logging
credential values.

Implemented full T4 certification keys, strictly typed probe evidence,
canonical content-addressed records, exact-key/no-fallback selection, seven-day
freshness, and newer-failure supersession. The store validates private
Coordinator-owned `0700` directories and non-symlink, single-link,
Coordinator-owned `0400` records on every read. Mode, owner, type, link,
canonical-byte, digest, key-directory, or secret-material drift fails closed.
Doctor results expose only stable readiness, age, outcome, key digest, and
mismatch field names.

`herdr-flow doctor providers [--provider ...] [--profile ...]` now honors the
public optional-flag contract in human and JSON modes. Before portable Provider
configuration is connected, a context-free invocation returns the redacted
`provider_context_required` readiness result rather than an argparse error.
The internal Coordinator path can still supply a canonical context/digest for
exact read-only inspection, and doctor never invokes the Provider.

Five additional traced cases brought the catalog to 77 unique IDs and 77
unique importable selectors. The final Provider suite ran 21 tests. The final
component suite ran 118 tests successfully with two opt-in live T3 cases
skipped by default. The locked offline wheel installed and ran its full suite
under Python 3.11 and 3.12. No real credentials, LLM calls, default Core,
Spatial Runtime/support repository, branch, worktree, remote, or device was
used or changed.
