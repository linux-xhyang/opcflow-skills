# Herdr Flow Glossary

This glossary defines the shared language for the thin, deterministic
`herdr-flow` Coordinator. Herdr Core remains the execution backend and does not
interpret these business concepts.

## Workflow

A versioned, static definition of stages and their transitions. A Workflow is
configuration, not execution state. The identity of a definition is its name
plus version, and an active Run never mutates that definition.

The first Workflow is `bug-fix`. Requirement research and requirement
development are later Workflow definitions that must use the same engine
concepts.

## Run

One execution of one immutable Workflow version against caller-supplied input
and a caller-supplied working directory. A Run owns its state, Attempts, and
Artifacts.

Run states are:

- `created`
- `running`
- `stopped`
- `escalating`
- `human_required`
- `succeeded`
- `failed`
- `cancelled`

## Stage

The smallest schedulable node in a Workflow. A Stage declares a Role, its
Herdr template, its required inputs and Artifacts, and its outgoing
Transitions. Independent ready Stages may run concurrently.

Stage states are:

- `pending`
- `running`
- `succeeded`
- `failed`
- `blocked`
- `cancelled`

A Stage process exiting successfully does not by itself mean its Gate passed.

## Role

The logical capability required by a Stage, such as analyzer, developer,
reviewer, tester, or committer. In the first version a Stage directly declares
both its logical Role and the Herdr template that supplies it. There is no
separate Role registry.

Agent provider, model, command overrides, and permissions are a separate policy
decision; they do not change Workflow semantics.

## Herdr Template

A Herdr Core-native Markdown template under
`config/herdr-core/templates/`. Herdr Core loads its name, description,
command, and instruction body, then starts the configured interactive agent.

A Herdr Template is an execution adapter for a Role. It is not a Workflow or a
Stage definition.

## Attempt

One actual execution of a Stage. Re-entering a Stage creates a new Attempt;
retrying never overwrites the evidence from an earlier Attempt.

An Attempt number is local to its Stage and increases monotonically within a
Run.

## Input Set

The immutable Run request plus the ordered sequence of accepted, immutable
input supplements. Its identity is the SHA-256 of a versioned canonical record.
Chat, terminal text, and notifications never become implicit input. A changed
Input Set creates a new digest and invalidates downstream Artifacts for
advancement without deleting history.

## Subject

The schema-identified, canonical, digested business identity that an Artifact
is about. Bug Artifacts use a Git candidate subject; Research Artifacts use an
inquiry or accepted scope. A common Artifact envelope does not hard-code one
Workflow's subject fields.

## Approval

A typed human decision bound to one exact blocking event, state digest, Input
Set, Artifact schema, Artifact path, and Artifact digest. Approval is a
Coordinator-validated immutable record, not chat, Agent output, a capability
grant, or authority to bless arbitrary state.

## Requirement Baseline

The canonical immutable result of one approved Requirement Proposal and its
exact Approval, Input Set, optional verified Research Result, acceptance
criteria, constraints, and provenance. Downstream Design and Development
Artifacts pin its schema and digest.

## Development Context

The versioned immutable context joining an approved Requirement Baseline,
Design/Review, Development Baseline, Project/Workspace, ownership, instructions,
provider policy, and test plan with one separately fingerprinted code
candidate. Requirement prose is not mixed into the code-byte fingerprint.

## Artifact

An immutable, schema-validated fact produced by a Stage Attempt. Artifacts,
not chat messages, are the evidence used by Gates and later Stages.

Every Artifact pins its Input Set, schema-validated Subject, and exact upstream
Artifact references and digests.

Artifacts are stored by Run, Stage, and Attempt, for example:

```text
<run-state>/<run-id>/artifacts/review/attempt-1/review.json
```

## Gate

A deterministic check that reads schema-valid Artifacts and produces a named
result. Agent exit status, Artifact schema validity, and business acceptance
are distinct checks.

Workflow configuration may reference built-in Gate types and named results. It
may not embed arbitrary programs or a general expression language.

## Transition

The mapping from a Gate's named result to another Stage or to a terminal Run
state. Transitions form a directed state graph and may contain bounded cycles,
such as returning a failed review to the fix Stage.

## Finding

A structured problem recorded inside an Artifact, normally a review or test
Artifact. A Finding has no independent lifecycle in the first version; the
Artifact and subsequent Gate determine whether it blocks progress.

## Repair Cycle

One semantic Developer repair execution after the initial implementation. The
initial implementation is cycle zero; the Bug Workflow permits only automatic
cycles one and two. Format correction, Test environment retry, and recovery are
separate counters.

## Validation Cohort

The immutable subject shared by concurrent Review and Test. It pins one
candidate fingerprint, Change Artifact, validation plans, and execution context
so independently produced results can be joined safely.

## Feedback Bundle

A deterministic Coordinator-produced record combining required and advisory
items from one Validation Cohort's Review and Test Artifacts. It is the only
semantic repair input sent to Developer for a Repair Cycle.

## Escalation

A transition that places the Run in `human_required` with a stable reason code,
immutable context package, and allowed typed resolutions. Escalation is not an
Agent Role or a Stage that guesses on behalf of the user. Only an explicit
human action may resolve the block, followed by explicit resume when permitted.

## Configuration ownership

Source-controlled configuration has two owners:

```text
config/herdr-core/templates/    # Herdr Core-native templates
config/herdr-flow/workflows/    # herdr-flow Workflow definitions
config/herdr-flow/schemas/      # herdr-flow business Artifact schemas
config/herdr-flow/projects/     # portable Project Profiles
```

Runtime state and Artifacts do not belong under either configuration directory.

