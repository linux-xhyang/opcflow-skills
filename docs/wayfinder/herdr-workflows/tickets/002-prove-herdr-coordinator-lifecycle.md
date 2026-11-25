---
id: herdr-workflows-002
title: Prove the Herdr-backed Coordinator lifecycle
status: closed
labels:
  - wayfinder:prototype
parent: herdr-workflows-map
assignee: trae
blocked_by: []
---

## Question

Can a disposable Coordinator prototype reliably launch a named template with a
first task, preserve parent and labels, observe status and turn events, receive
notifications, atomically persist a small run document, survive an interrupted
observer, and reconnect to the same terminals on Herdr Core 0.1.21; and what
minimal adapter contract should isolate any observed gaps?

## Prototype

The accepted interactive replay is captured on the local throwaway branch
`prototype/herdr-coordinator-lifecycle` at commit
`ea0fc570cb30e534381bdda3538332a9f6de4507`, in
`docs/wayfinder/herdr-workflows/prototypes/herdr-lifecycle-PROTOTYPE.html`.

## Resolution

Herdr Core 0.1.21 provides sufficient lifecycle primitives for the thin
Coordinator, provided they are isolated behind the
[Herdr Adapter Contract](../../../herdr-flow/HERDR_ADAPTER.md).

The adapter must verify first-message delivery, keep Herdr status separate from
Artifact/Gate completion, reconcile a fresh event snapshot after observer
interruption, use compare-and-swap for small Run documents, treat messages only
as notifications, preflight short identifiers, and surface Core availability
without restarting the user's Core.

The live isolated probe verified template task delivery, parent and label
preservation, status and turn observation, child-to-parent reporting, document
conflict detection, and observer reconnection to the same terminals.


