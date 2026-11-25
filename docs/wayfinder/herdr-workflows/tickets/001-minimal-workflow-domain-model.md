---
id: herdr-workflows-001
title: Define the minimal workflow domain model and configuration boundary
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by: []
---

## Question

What is the smallest precise vocabulary and configuration model for Workflow,
Run, Stage, Role, Artifact, Gate, Transition, Attempt, Finding, and Escalation
that expresses the Bug flow without pretending Herdr Core natively understands
workflow or business-schema files, and which parts belong under
`config/herdr-core` versus a separate `config/herdr-flow` boundary?

## Resolution

Use the minimal domain vocabulary and invariants recorded in
[Herdr Flow Glossary](../../../herdr-flow/GLOSSARY.md). Herdr Core owns only its
native templates; the thin Coordinator owns versioned YAML Workflow definitions
and JSON Artifact schemas under a separate `config/herdr-flow` boundary.

Stages form a directed state graph, reference a logical Role and Herdr
template directly, produce immutable per-Attempt Artifacts, and advance only
through deterministic built-in Gates and explicit Transitions. Configuration
cannot embed arbitrary code. Escalation blocks the Run for a human rather than
acting as another Agent Role.

The boundary and rejected alternatives are recorded in
[ADR 0001: Keep Herdr Flow Configuration Outside Herdr Core](../../../adr/0001-herdr-flow-configuration-boundary.md).


