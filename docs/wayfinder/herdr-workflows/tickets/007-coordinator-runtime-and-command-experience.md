---
id: herdr-workflows-007
title: Shape the thin Coordinator runtime and command experience
status: closed
labels:
  - wayfinder:prototype
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-001
  - herdr-workflows-002
  - herdr-workflows-006
---

## Question

What concrete package boundary, process model, Herdr adapter, and minimal
`start`, `status`, `resume`, `inspect`, `cancel`, and `doctor providers`
command experience make the Coordinator observable and operable without
growing it into a generic workflow platform?

## Prototype

The accepted single-file logic prototype is retained on the local throwaway
branch `prototype/herdr-coordinator-runtime-cli` at commit `d36f1a6` as
`docs/wayfinder/herdr-workflows/prototypes/herdr-runtime-cli-PROTOTYPE.html`.

It exercises foreground start, read-only status, terminal reattachment after a
Coordinator crash, commit adoption after a missing receipt, cancellation with
device teardown, and typed resolution of `human_required`.

## Resolution

Adopt the Python package boundary, foreground single-Run process model,
long-lived structured Herdr connection, immutable control inbox, internal Agent
launcher, command behavior, output modes, signals, and exit classes in
[Coordinator Runtime and Command Contract](../../../herdr-flow/COORDINATOR_RUNTIME_CLI.md).

There is no Coordinator daemon. `start` and `resume` own a Run in the
foreground; `status` and `inspect` remain read-only; `cancel` submits a durable
request; `resolve` is the one necessary addition because plain resume cannot
clear `human_required`; and provider certification stays an isolated standalone
doctor operation. The prototype's HTML shell remains outside the main line.


