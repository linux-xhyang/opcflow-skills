---
id: herdr-workflows-004
title: Set role boundaries, permissions, and agent-provider policy
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-001
---

## Question

Which roles are required for the first Bug workflow, what may each role read,
write, execute, commit, or delegate, and how should each Herdr template select
TraeX CLI by default while allowing an explicit provider, model, and launch
command override without duplicating workflow semantics?

The decision must also state how each supported provider proves Herdr
readiness/status reporting for safe template first-message delivery, or which
explicit fallback applies when it cannot report status.

## Resolution

Adopt the five-role capability matrix, provider-neutral template wrapper,
TRAE CLI default, conditional Claude support, and certification requirements in
[Role, Permission, and Agent Provider Policy](../../../herdr-flow/ROLE_PROVIDER_POLICY.md).

Templates invoke `herdr-flow agent launch`, while the Coordinator resolves the
exact provider, model, permission profile, and roots. TRAE CLI must use
`--no-daemon`; no role may use bypass permissions or create subagents. An exact
provider path/version/profile tuple must pass `herdr-flow doctor providers`
before automatic use, and failures never silently fall back across providers.



