---
id: herdr-flow-impl-004
title: Implement the Herdr JSON-RPC adapter and Core harness
status: closed
labels:
  - wayfinder:building
parent: herdr-flow-implementation-map
assignee: trae
blocked_by:
  - herdr-flow-impl-001
---

## Objective

Implement the narrow structured `hc connect` boundary and deterministic Core
test doubles required by every role lifecycle.

## Scope

- Implement one long-lived JSON-RPC connection with request IDs, framing,
  normalized errors, reconnect, initial snapshot, ordered events, heartbeat,
  missed-event replacement, and cancellation.
- Cover terminal run/get/list/read/send/wait/interrupt/kill/label, templates,
  versioned documents, and compare-and-swap conflicts.
- Implement a strict schema-validated Fake Core and sanitized trace fixtures.
- Add isolated Live-Core T3 harness plumbing with unique session, temporary
  config/state/socket roots, and deterministic status emitters.

## Acceptance

- Fake Core rejects unknown methods, fields, parameters, and unscripted calls.
- Tests cover every documented terminal status/wait result, first-message
  outcome, document conflict, disconnect, missed event, and ambiguous terminal
  binding.
- T3 harness never accesses, starts, stops, or mutates the operator's default
  Core and proves complete teardown.
- Human `hc` output is never parsed as a protocol.

## Resolution

Implemented the public `HerdrConnection`, `HerdrAdapter`, `StrictFakeCore`, and
`IsolatedCoreHarness` seams. `HerdrConnection` speaks only generation-1 plain
JSON-lines JSON-RPC over one long-lived socket, assigns monotonic request IDs,
rejects mismatched IDs and a Core that forces framed mode, preserves structured
RPC error facts, and provides a cancellable structured-notification reader. No
human `hc` output is used as protocol input.

`HerdrAdapter` now preflights templates and identifiers, launches a template
with exact first-message delivery facts, and exposes typed terminal
get/list/read/send/wait/interrupt/kill/label operations. It preserves all five
status words, permission/question/auth block kinds, recursive child waits,
message senders, output/timeout/not-started/exit/running reasons, and raw
terminal facts without treating lifecycle state as business completion.
Terminal lookup by durable labels fails explicitly on zero or multiple matches;
launch-unavailable, blocked, operation-cancelled, terminal-lost, and stale
document-conflict errors retain the original Core data.

Versioned documents use exact read-version compare-and-swap. A conflict is
returned to the Coordinator without reread, overwrite, or retry. Event
subscriptions begin with a typed snapshot, accept only contiguous increasing
events, expose heartbeats, ignore duplicate/late events, replace all observer
state on `missed`, turn sequence gaps and disconnects into explicit
reconciliation errors, and allow cancellation by closing only the observer
connection. Reconnection is a new handshake and subscription whose fresh
snapshot replaces prior in-memory state.

The strict Fake Core uses a real socketpair, validates the adapter's method and
parameter subset against the pinned Core 0.1.21 schema surface, rejects unknown
methods/fields, missing required parameters, unexpected requests, and
unconsumed interactions, and validates event/heartbeat/missed notifications.
The pinned OpenRPC SHA-256 is
`b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256`.
A sanitized isolated-live trace records the real document event and heartbeat
shapes; missed replacement remains exercised deterministically from the
documented contract.

`IsolatedCoreHarness` creates a short random session plus private HOME,
XDG config/state/runtime, socket, Artifact, template, and deterministic OSC
7501 status-emitter roots. Its subprocess environment is allowlisted and omits
Provider credentials. It connects directly to only its explicit private Unix
socket, checks the schema digest, and records Core-stop, socket-removal, and
root-removal teardown facts. Startup and teardown failure paths retain or
annotate evidence rather than silently deleting a live socket root.

Live T3 proved the real 0.1.21 handshake/schema, independent event and document
connections, document CAS, document event, observer cancellation, Core stop,
socket removal, and root removal without addressing the operator's default
Core. This host cannot provide a holder to an isolated session, so the live PTY
status-emitter case reports `launch_unavailable: no holder` and skips after
proving teardown; the emitter fixture and full first-message/status/turn path
remain covered by the strict Fake Core and are ready for a holder-capable T3
host.

Seven ticket-specific T2/T3 cases were added, bringing the acceptance catalog
to 45 unique importable selectors. The final component suite ran 72 tests with
the two opt-in live cases skipped by default; explicit T3 ran two tests and
skipped only the holder-dependent PTY case. The locked offline wheel installed
and ran the full suite under Python 3.11 and 3.12. No Provider, Project build,
device, default Core, branch, worktree, commit, push, or PR was used.
