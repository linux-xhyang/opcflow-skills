---
id: herdr-flow-impl-013
title: Close the deterministic T0 through T3 acceptance catalog
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-004
  - herdr-flow-impl-005
  - herdr-flow-impl-006
  - herdr-flow-impl-007
  - herdr-flow-impl-008
  - herdr-flow-impl-009
  - herdr-flow-impl-010
  - herdr-flow-impl-011
  - herdr-flow-impl-012
---

## Objective

Prove the complete enabled implementation against every merge-blocking
contract case before it can be packaged for deployment.

## Scope

- Complete the versioned acceptance-case catalog and trace every stable reason
  code, Gate branch, recovery boundary, concurrency order, teardown obligation,
  CLI mode, and redaction rule.
- Run T0/T1 and strict Fake-Core T2 full Bug Workflows.
- Run isolated Live-Core T3 with deterministic role/status programs and capture
  sanitized schema-checked fixtures.
- Produce one content-addressed merge-acceptance manifest for the exact source,
  lock, schemas, fixtures, Core contract, and darwin/arm64 host.

## Acceptance

- All required cases pass with no unexplained skip, expected failure, flake,
  hidden retry, leaked process, or teardown/redaction failure.
- T3 uses an isolated Core and never touches the default session/state.
- No real LLM, credential, developer checkout, build, device, or network is
  required by T0-T3.
- Any drift fails rather than regenerating or blessing fixtures.

## Resolution

Closed the versioned merge-blocking catalog at 219 cases and 216 distinct
public selectors: T0 has 51 cases/selectors, T1 has 112 cases over 111
selectors, T2 has 53 cases/selectors, and T3 has 3 cases/selectors. The catalog
strictly validates every versioned field, selector, unique case identity, tier,
and the complete 30-code Bug escalation taxonomy. Missing or drifted evidence
fails without regenerating fixtures.

Added the isolated `AcceptanceRunner` and worker boundary. Each tier executes
once in its own subprocess with an allowlisted temporary HOME/XDG environment,
offline dependency policy, structured pass/failure/error/skip/expected-failure
facts, no hidden retry, and an explicit timeout. Invalid selectors retain their
safe public selector identity without publishing host tracebacks. Explicit
virtualenv interpreter paths are preserved rather than resolving their
symlinks to a base Python and escaping the installed environment.

Completed isolated Live-Core coverage against `hc 0.1.21`, protocol generation
1, and the pinned schema digest. The deterministic status emitter now uses the
OSC 7501 colon-delimited record grammar accepted by Core 0.1.21. T3 proves
private holder/template launch, first-message sent/started facts, status and
turn advancement, wait/get/kill behavior, document CAS/events, observer
disconnect/reconnect, Core stop, holder exit, socket removal, and private-root
removal. The operator's default Core/session is never addressed. Sanitized
trace loading rejects secrets and host-path drift before a fixture can seed T2.

Added exact repository input capture over source, lock, schemas, tests,
fixtures/catalog, and contracts. The content-addressed merge manifest binds the
catalog digest and exact case/selector coverage, source revision, grouped file
digests, darwin/arm64 host, Core tuple, and all four single-attempt tier results.
Manifest verification rejects both digest drift and a rehashed but logically
inconsistent decision. Publication is atomic and refuses conflicting existing
decisions.

The wheel acceptance now copies the contracts used by exact input capture and
keeps Python 3.11/3.12 virtualenv interpreter identity intact. The final exact
run accepted T0 51/51, T1 111/111 selectors, T2 53/53, and T3 3/3 with zero
failure, error, skip, or expected failure. `acceptance-manifest.json` verifies
against the current input set with manifest digest
`sha256:4ea944088f2d2e7d441f225990bde5d398af5fe848cfecd502a415fc7d8ee022`
and input digest
`sha256:0d2127fdf747b13e550bb97ecb66ce80fc79275b68a5b3d272d78c171446fcc6`.
No real LLM, credential, developer checkout, build, device, default Core,
branch, worktree, commit, push, PR, or Ticket 014 deployment transaction was
used.
