# Requirement Research Extension Contract

This contract proves that the thin `herdr-flow` domain model can express a
future requirement-research Workflow without adding Bug-specific concepts to
the scheduler or changing Herdr Core. It reserves only the shared foundations
that the first Coordinator implementation must not hard-code away.

It consumes the
[Glossary](GLOSSARY.md),
[Artifact and Gate contracts](BUG_CONTRACTS.md),
[role and Provider policy](ROLE_PROVIDER_POLICY.md),
[Workspace safety contract](WORKSPACE_SAFETY.md),
[Run-state and recovery contract](RUN_STATE_RECOVERY.md),
[Coordinator CLI contract](COORDINATOR_RUNTIME_CLI.md), and
[verification contract](TEST_ACCEPTANCE.md).

The Workflow YAML, Herdr templates, complete Research JSON Schemas, prompts,
and Research Gate handlers remain future work.

## Extension verdict

The existing Workflow, Stage, Role, Attempt, Artifact, Gate, Transition, and
Escalation concepts are sufficient. A future static graph can be:

```text
scope
  -> collect_evidence
  -> compare_options
  -> conclude
  -> research_review
```

`scope` may request structured clarification. Insufficient evidence, unsafe
access, policy failure, or blocked review enters `human_required`.

Requirement research does not use Developer, Tester, Committer, candidate
fingerprints, Validation Cohorts, Repair Cycles, or local commits. A successful
Run produces a traceable, decision-ready research result; it does not approve a
product requirement or make a stakeholder decision.

## Shared foundation: effective Input Set

`request.json` remains immutable. Accepted human clarification is stored as an
ordered sequence of immutable input-supplement records.

The Coordinator derives a canonical record:

```json
{
  "schema": "input-set@1",
  "request": {
    "path": "request.json",
    "sha256": "<digest>"
  },
  "supplements": [
    {
      "sequence": 1,
      "path": "inputs/0001.json",
      "sha256": "<digest>",
      "blocking_event": 17,
      "prior_state_digest": "<digest>"
    }
  ]
}
```

The Input Set identity is the SHA-256 of the versioned canonical record.
Ordering is significant. Timestamps, terminal text, chat messages, and Herdr
notifications never become implicit input.

A newly accepted supplement:

- creates a new Input Set digest;
- is journaled before it can affect a Stage;
- creates a new Attempt when the blocked Stage is re-entered;
- invalidates prior downstream Artifacts for advancement;
- retains all earlier Attempts and Artifacts as immutable history.

## Shared foundation: workflow-neutral Artifact envelope

Every business Artifact uses a common envelope whose context and subject are
not tied to Git:

```json
{
  "envelope_version": "1",
  "schema_version": "1.0",
  "artifact_type": "research_evidence",
  "run_id": "short-opaque-id",
  "workflow": {
    "name": "requirement-research",
    "version": "1"
  },
  "stage": "collect_evidence",
  "attempt": 1,
  "context": {
    "input_set": {
      "schema": "input-set@1",
      "sha256": "<digest>"
    },
    "upstream_artifacts": [
      {
        "artifact_type": "research_scope",
        "path": "stages/scope/attempts/1/artifacts/research-scope.json",
        "sha256": "<digest>"
      }
    ]
  },
  "subject": {
    "schema": "research-scope@1",
    "sha256": "<digest>",
    "value": {}
  },
  "outcome": "sufficient",
  "payload": {}
}
```

The Coordinator supplies or independently cross-checks every envelope field.
Artifact schemas select an explicit subject schema. The subject `value` is not
an untyped escape hatch: it must validate against that named schema, and its
digest is computed using the subject schema's canonical form.

Bug Artifacts use a `bug-candidate@1` subject whose value retains base commit
and optional change fingerprint. Research does not pretend that a Git
candidate exists:

- the Scope Artifact uses `research-input@1`, tied to the effective Input Set;
- later Research Artifacts use `research-scope@1`, tied to the accepted ready
  Scope Artifact and Input Set.

Exact upstream references form a closed provenance graph. An unknown schema,
missing reference, digest mismatch, wrong Input Set, or wrong subject is an
invalid candidate, not a business outcome.

Workflow, envelope, subject, and Artifact schema versions are pinned by the
Run. Active Runs never reinterpret or auto-migrate them.

## Structured clarification and `provide-input`

A clarification request is structured output from `scope`. It contains:

- stable question IDs;
- rationale and decision impact;
- a named response schema or enumerated response shape;
- whether each response is required;
- the blocking event and current Input Set identity.

Its Gate produces `human_required` with
`research_clarification_required`. The human responds through:

```text
herdr-flow resolve <run-id> \
  --event <blocking-state-seq> \
  --state-digest <sha256> \
  --type provide-input \
  --input <json-file>
```

The Coordinator:

1. verifies the blocking event and current state digest;
2. verifies that the event permits `provide-input`;
3. validates question IDs and answers against the pinned response schema;
4. rejects missing, extra, stale, conflicting, or unauthorized input;
5. stores one immutable supplement and journals its digest;
6. treats an exact repeated request as idempotent and a different second
   submission for the consumed event as stale;
7. leaves the Run stopped until an explicit `resume`;
8. re-enters `scope` as a new Attempt with the new Input Set.

`provide-input` never means force, skip, arbitrary state mutation, capability
grant, Artifact rewrite, or permission expansion. Workflows must configure a
finite clarification re-entry bound. Exact Research questions and the bound
remain future Workflow configuration.

## Roles and capabilities

The future Workflow uses two configuration-level logical roles:

- `requirement-researcher` for scope, evidence, option comparison, and
  conclusion;
- `research-reviewer` for independent final review.

No Role registry is added. Each Stage still names its Role and Herdr template.
The permission shapes reuse the read-only Analyzer and Reviewer profiles.

The initial Spatial Runtime form remains Project Profile-bound:

- `target` is read-only;
- only selected, digested `analysis_skills` are injected;
- role output is limited to Attempt and evidence roots;
- support repositories remain read-only and receive no caches or generated
  files.

Only `collect_evidence` may receive explicit network or external-tool
capability. Its allowed tools, domains, data-handling policy, and evidence root
are frozen in Run context. Later Stages consume frozen evidence.

No Research role may modify source, Git, support repositories, global
Provider/Herdr/MCP/Skill configuration, credentials, or authentication state.
No role may start a child Agent.

## Source, evidence, and claim provenance

A URL, search result, terminal screen, or Agent summary is not sufficient
evidence by itself. Each source record has:

- stable source ID and locator;
- source kind, publisher, and publication date when known;
- retrieval time and method;
- retrieving tool or selected Skill identity and digest;
- a permitted snapshot or minimal excerpt evidence reference;
- bytes, SHA-256, and media type;
- access limitations, sensitivity, and licensing classification;
- known staleness and reproducibility limitations.

Repository evidence additionally pins repository identity, commit, canonical
path, line or symbol locator, and content digest.

Each claim has a stable ID and references exact supporting, contradicting, or
uncertain source IDs and evidence. Uncited assertions cannot satisfy required
coverage.

All downloads and captures go to the Run evidence root. Credentials,
authentication stores, and unrelated user content are never captured. When
policy forbids retaining full content, the source record stores only permitted
metadata or excerpts and marks the reproducibility limitation.

Source authority, relevance, interpretation, and confidence are structured
Agent assessments. Deterministic Gates validate integrity, traceability,
capability use, and policy compliance; they do not declare a claim true because
an Agent labeled a source authoritative.

## Research Artifact family

### `research-scope.json`

Outcomes:

- `ready`
- `clarification_required`
- `blocked`

The payload records objective, decision to support, research questions,
stakeholders supplied by input, constraints, exclusions, success criteria,
source plan, assumptions, unknowns, and any clarification request.

### `research-evidence.json`

Outcomes:

- `sufficient`
- `insufficient`
- `blocked`

The payload records source and claim records, question coverage,
contradictions, gaps, access limitations, and provenance.

### `option-comparison.json`

Outcomes:

- `comparable`
- `no_viable_option`
- `blocked`

The payload includes the status quo, viable options, explicitly excluded
options, criteria and their rationale/provenance, evidence-backed per-option
assessments, trade-offs, risks, dependencies, reversibility, and uncertainty.
The schema does not require a numeric score or hide value judgments in
arithmetic.

### `research-conclusion.json`

Outcomes:

- `decision_ready`
- `no_viable_option`
- `insufficient_evidence`
- `blocked`

The payload records a recommendation or a no-viable-option conclusion,
rationale, alternatives, supporting and contradicting evidence, risks,
unknowns, follow-ups, and exact upstream references.

### `research-review.json`

Outcomes:

- `passed`
- `changes_required`
- `blocked`

The payload contains blocking, warning, and note findings. All Research
Artifacts reuse the shared one-turn invalid-Artifact format-repair allowance.

## Deterministic Gates and transitions

| Stage | Outcome | Transition |
| --- | --- | --- |
| Scope | `ready` | Collect evidence |
| Scope | `clarification_required` | `human_required` |
| Scope | `blocked` | `human_required` |
| Evidence | `sufficient` | Compare options |
| Evidence | `insufficient` or `blocked` | `human_required` |
| Evidence | ungranted external access or policy violation | `human_required` |
| Options | `comparable` or `no_viable_option` | Conclude |
| Options | `blocked` | `human_required` |
| Conclusion | `decision_ready` or `no_viable_option` | Research Review |
| Conclusion | `insufficient_evidence` or `blocked` | `human_required` |
| Review | `passed` | Run succeeded |
| Review | `changes_required` or `blocked` | `human_required` |

A well-supported negative conclusion is a valid research result. Success pins
the exact Conclusion and Review pair and records no stakeholder approval.
Automatic research revision is deferred; `changes_required` does not borrow
the Bug Repair Cycle.

Stable Research reason codes are:

- `research_clarification_required`
- `research_scope_blocked`
- `research_evidence_insufficient`
- `research_evidence_blocked`
- `research_external_access_required`
- `research_policy_violation`
- `research_options_blocked`
- `research_conclusion_insufficient`
- `research_conclusion_blocked`
- `research_revision_required`
- `research_review_blocked`

Artifact, Provider, runtime, Workspace, and capability failures retain their
shared reason families.

## Research Review boundary

Research Review is an independent read-only Agent assessment. It checks:

- source suitability and visible limitations;
- claim traceability;
- preservation of contradicting evidence and uncertainty;
- alignment of criteria with the accepted Scope;
- consistent comparison across options;
- justification for exclusions;
- whether the recommendation follows from the recorded comparison;
- sensitive and licensed-data policy;
- overstatement of confidence.

The Reviewer cannot add evidence, change Scope, choose for a stakeholder,
rewrite the conclusion, grant capabilities, or modify source. The deterministic
Gate verifies matching Input Set, subject, upstream set, and the absence of a
blocking finding for `passed`.

A pass means the package is decision-ready and auditable. It is not a guarantee
of objective truth or requirement approval.

## Deterministic result and future handoff

After Review pass, the Coordinator creates immutable
`research-result.json`. It contains:

- Run and Workflow identities and versions;
- effective Input Set and subject digests;
- paths and SHA-256 values for accepted Scope, Evidence, Options, Conclusion,
  and Review Artifacts;
- retained warnings and notes;
- provenance-policy version;
- final `decision_ready` or `no_viable_option` outcome.

The manifest contains no hidden chat and makes no approval claim.

A future requirement-development Run may explicitly import the manifest by
reference and verify every digest. It never starts automatically, shares
mutable Run state, or treats Research success as stakeholder approval. The
approval record, Requirement Baseline, and development-start contract are
defined by the
[Requirement Development Extension Contract](REQUIREMENT_DEVELOPMENT_EXTENSION.md).

## Required first-implementation seams

The first Coordinator implementation includes:

- the generic Input Set and workflow-neutral Artifact envelope;
- schema-identified, digested subjects and exact upstream references;
- immutable input supplements;
- `provide-input` validation, durability, idempotency, and re-entry safety;
- Workflow/version-aware Artifact and Gate dispatch that rejects unknown types;
- shared source and evidence reference primitives;
- deterministic result-manifest generation.

These seams do not require the future Research Workflow to be enabled.

## Deferred Research implementation

The first implementation does not yet add:

- requirement-research Workflow YAML;
- Research Herdr templates, full JSON Schemas, prompts, or Gate handlers;
- source-ranking taxonomies;
- automatic research revision;
- repository-optional Runs;
- dynamic source fan-out or researcher swarms;
- device-backed research;
- live-source refresh;
- stakeholder approval semantics;
- automatic chaining to requirement development.

No plugin system, general expression language, general DAG engine, or Herdr
Core modification is introduced for those deferred features.

## Extension acceptance

The verification catalog adds T0/T1 cases for:

- canonical Input Set ordering and digest;
- subject-schema validation and digest;
- upstream-reference closure;
- supplement immutability;
- stale, duplicate, invalid, or unauthorized `provide-input`;
- new-Attempt re-entry and downstream invalidation;
- exact `research-result.json` generation.

T2 uses scripted Research roles to cover:

- `decision_ready` and `no_viable_option` success;
- clarification, resolution, and explicit resume;
- every Research Gate escalation;
- one-turn format repair;
- evidence digest and reference failures;
- uncited and contradicting claims;
- external-access and policy violations;
- Review `changes_required` and `blocked`.

Tests assert no source or Git writes, no child Agent, and no automatic
development start. No additional T3 case is required because the extension
adds no Core protocol behavior. Enabled real Research profiles require their
own T4 certification; Project/network policy requires matching T5
qualification.

A Bug-only implementation that hard-codes Git subject fields or cannot execute
the scripted Research graph does not pass the extension check.
