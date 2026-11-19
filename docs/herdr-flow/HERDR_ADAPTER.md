# Herdr Adapter Contract

This contract captures the lifecycle behavior validated against Herdr Core
0.1.21. It is the boundary between the deterministic `herdr-flow` Coordinator
and Herdr Core. It does not define Bug workflow semantics.

## Responsibilities

The adapter exposes six capabilities to the Coordinator:

1. **Preflight**
   - verify the required template exists;
   - validate terminal, label, document, and session identifiers before launch;
   - report Core or machine availability without silently restarting either.
2. **Template launch**
   - start a named Herdr template with its first task, `cwd`, parent, and labels;
   - return the stable terminal address and first-message delivery result.
3. **Terminal observation**
   - get current terminal facts;
   - wait for a specific turn or status boundary;
   - subscribe to a labeled snapshot plus ordered lifecycle events.
4. **Terminal messaging**
   - send feedback or steering to an existing terminal;
   - return the turn associated with the send when available.
5. **Run-document compare-and-swap**
   - read a small JSON document and its version;
   - update it only when the expected version still matches.
6. **Reconciliation**
   - reconnect after observer interruption;
   - match terminals by stable address and workflow/run/stage/attempt labels;
   - resume event processing from a fresh snapshot before applying later events.

## Required safety rules

### A created terminal is not proof that its first task started

Every template launch must inspect `first_message.sent` and, when present,
`first_message.started`. If delivery is false or unknown, the adapter returns a
launch-delivery error with the reason and current terminal facts.

It must not blindly resend the first task. A caller may first read or attach to
the terminal, resolve readiness or a dialog, and then make an explicit send.

### Status, turn, and business completion are distinct

Herdr status and turn data indicate agent lifecycle progress. They do not prove
that a Stage Artifact is valid or that a business Gate passed. The Coordinator
must validate the expected Artifact separately.

Programs that never report Herdr status are treated as working until exit and
cannot use the normal safe template-first-message path without an explicit
fallback policy.

### Messages are notifications, not durable state

`terminal.send`/`hc send` is suitable for feedback and wake-up notification.
Workflow truth remains in versioned Run state and immutable Artifacts.

### Reconnection begins with a snapshot

An event observer may disconnect without ending terminals. On reconnect, the
adapter first consumes the subscription snapshot, reconciles all matching
terminals, records its sequence, and only then applies later events. It never
assumes its old in-memory view is current.

### Run-document updates use compare-and-swap

The caller supplies the version returned by the last read. A version conflict
is surfaced to the Coordinator for reread and reconciliation; it is never
overwritten automatically.

The exact division between this small Herdr document and filesystem Run state
is defined by the
[Run State, Recovery, and Idempotency Contract](RUN_STATE_RECOVERY.md).

### Core lifecycle belongs to the operator

The adapter reports `unavailable`, holder loss, or restart events. It does not
automatically stop or restart the user's Herdr Core. Test harnesses use a short,
isolated session and may manage only that isolated Core.

### Identifiers are preflighted

Terminal names follow Herdr's 1-32 character rules. Session/socket paths are
also platform-limited; the adapter uses short opaque identifiers rather than
embedding full Workflow names or paths in `HC_SESSION`.

## Normalized failure classes

The adapter must preserve original Herdr facts while classifying at least:

- `invalid_identifier`
- `template_not_found`
- `launch_unavailable`
- `first_message_not_sent`
- `blocked`
- `terminal_lost`
- `document_conflict`
- `observer_missed_events`

Workflow policy decides whether these failures retry, block for a human, or end
the Run.

## Probe evidence

An isolated Herdr Core 0.1.21 probe established that:

- a status-reporting template accepted its first task with `sent=true` and
  `started=true`;
- parent and workflow/run/stage labels survived launch;
- status and turn changes were observable;
- a child report reached the parent terminal;
- document version zero advanced to one, and a stale version-zero update was
  rejected as `conflict`;
- a new event observer recovered the same terminals and labels from a fresh
  snapshot after the prior observer disconnected.

The accepted interactive replay is retained on the local throwaway branch
`prototype/herdr-coordinator-lifecycle` at commit
`ea0fc570cb30e534381bdda3538332a9f6de4507`.

