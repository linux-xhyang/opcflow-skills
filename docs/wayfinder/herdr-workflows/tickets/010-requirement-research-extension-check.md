---
id: herdr-workflows-010
title: Check the model against a requirement-research workflow
status: closed
labels:
  - wayfinder:grilling
parent: herdr-workflows-map
assignee: trae
blocked_by:
  - herdr-workflows-003
  - herdr-workflows-004
  - herdr-workflows-006
---

## Question

Can the shared model express clarification, evidence collection, source
assessment, option comparison, and a final research conclusion without adding
Bug-specific concepts to the engine; and which extension points must be added
now versus deferred to the future requirement-research effort?

## Verified shared-model fit and gap

- The static Stage graph, immutable per-Attempt Artifacts, deterministic Gates,
  explicit Transitions, bounded re-entry, and Escalation already express a
  research pipeline without adding a new engine node type.
- Logical Roles and Herdr templates are declared per Stage, so research-specific
  role names and prompts are configuration, not a Role registry or Core change.
- Analyzer/Reviewer read-only capability shapes, selected analysis Skills,
  Project Profile workspaces, explicit Stage network capability, external
  evidence references, and provider certification are reusable.
- Bug candidate fingerprints, Validation Cohorts, Repair Cycles, Tester,
  Committer, and Git commit Gates do not belong in requirement research.
- The current typed resolution catalog can retry, reconcile workspace/external
  state, replace a provider, or abort, but cannot append a user's structured
  clarification answer. Plain resume cannot safely invent or accept that input.
  A generic immutable input-supplement resolution is the one shared runtime
  extension exposed by this workflow check.
- The initial extension check can remain bound to a Project Profile and a
  read-only target repository. Repository-optional general research is not
  required to prove the current Spatial Runtime use case.

## Decision tree: round 1

Accepted: Q104, Q105, and Q106 as recommended.

### Q104: minimal requirement-research graph and success meaning

Recommended: validate one static future graph,
`scope -> collect_evidence -> compare_options -> conclude -> research_review`,
using the existing Workflow, Stage, Attempt, Artifact, Gate, Transition, and
Escalation concepts. `scope` may branch to structured clarification;
insufficient or unsafe evidence may escalate. The workflow has no Developer,
Tester, Committer, candidate fingerprint, Validation Cohort, Repair Cycle, or
local commit. A passed final review means the output is traceable and
decision-ready, not that `herdr-flow` approved a product requirement or made a
stakeholder decision. Automatic research-revision loops and detailed prompts
remain deferred; the first future workflow may escalate a failed research
review instead of inventing Bug-style repair semantics.

### Q105: clarification as a generic immutable input supplement

Recommended: add one provider-neutral resolution type, `provide-input`. A
schema-valid clarification request contains stable question IDs, rationale,
decision impact, and the expected response shape. Its Gate enters
`human_required` with a specific reason and immutable context. The human
submits versioned JSON tied to the blocking event and current state digest;
the Coordinator appends an immutable, digested input-supplement record, never
rewrites the original request or rejected Artifact, and still requires an
explicit `resume`. Resume creates a new Stage Attempt whose effective input is
the ordered original request plus accepted supplements. Workflows must bound
clarification re-entry; free-form chat, terminal messages, and `hc send` cannot
become hidden Run input. This generic mechanism is added now because
requirement development will also need it; exact research questions and round
limits remain future workflow configuration.

### Q106: research roles, Project binding, and external-access capability

Recommended: use configuration-level `requirement-researcher` and
`research-reviewer` roles/templates without adding an engine Role registry.
Their permission profiles reuse the existing read-only Analyzer and Reviewer
shapes. The initial Spatial Runtime research flow remains Project
Profile-bound: it can read the target repository and only selected, digested
Skills from `analysis_skills`, while writing solely to its Attempt/evidence
roots. Only `collect_evidence` may receive explicitly configured network or
external-tool capability; later stages consume frozen evidence. No role may
modify source, Git, support repositories, global provider configuration, or
start a child Agent. Credentials remain native/injected and never enter
Workflow configuration or Artifacts. Repository-optional research, dynamic
source fan-out, collaborative research teams, and device-backed investigation
are deferred rather than generalized into the first Coordinator.

## Decision tree: round 2

Accepted: Q107 and Q108 as recommended.

### Q107: generic effective-input and Artifact-subject identity

Recommended: make the supposedly common Artifact envelope genuinely
workflow-neutral before implementation. A Run retains immutable `request.json`
plus ordered, immutable input supplements and derives a versioned canonical
`input-set` digest. Every accepted Artifact pins that digest and exact upstream
Artifact references/digests. Its subject is a schema-identified, digested
workflow value, not hard-coded Git fields. The Bug subject schema continues to
validate base commit and optional change fingerprint; a Research subject
schema identifies the effective inquiry/scope without pretending a code
candidate exists. Gates validate the named subject schema and digest rather
than accepting arbitrary JSON. A new accepted supplement changes the input-set
digest, creates a new scope Attempt, and invalidates all prior downstream
results for advancement while retaining them as history. Workflow/schema
versions pin the envelope and subject versions; active Runs never reinterpret
them. This small provenance extension is shared with later requirement
development and replaces no Artifact with chat text.

### Q108: external source capture, provenance, and access safety

Recommended: a live URL, search result, terminal screen, or Agent summary is
never sufficient evidence by itself. Each source record has a stable source ID,
locator, source kind, publisher/date when known, retrieval time and method,
retrieving tool or selected Skill digest, permitted snapshot or minimal excerpt
reference with bytes/SHA-256/media type, access limitations, sensitivity and
licensing classification, and known staleness or reproducibility limits.
Repository evidence pins repository identity, commit, canonical path, line or
symbol locator, and content digest. Claims cite supporting, contradicting, or
uncertain source IDs and exact evidence references. `collect_evidence` writes
downloads/captures only into its Run evidence root under explicit tool/domain
and data-handling policy; credentials and authentication stores are never
captured. When policy forbids retaining full content, store only permitted
metadata/excerpts and explicitly mark the reproducibility limitation. Source
authority, relevance, and interpretation remain structured Agent assessments
checked by Research Review; deterministic Gates verify integrity,
traceability, capability use, and policy compliance but never declare a claim
true merely from an authority label.

## Decision tree: round 3

Accepted: Q109, Q110, and Q111 as recommended.

### Q109: minimal Research Artifact family

Recommended: reserve five workflow-specific immutable Artifact types without
implementing their full JSON Schemas or prompts in this effort.
`research-scope.json` records the objective, decision to support, questions,
stakeholders supplied by the input, constraints, exclusions, success criteria,
source plan, assumptions, unknowns, and any structured clarification request;
its outcomes are `ready`, `clarification_required`, and `blocked`.
`research-evidence.json` records source and claim records, question coverage,
contradictions, gaps, access limitations, and provenance; its outcomes are
`sufficient`, `insufficient`, and `blocked`. `option-comparison.json` records
the status quo plus viable and explicitly excluded options, criteria with
rationale/provenance, evidence-backed per-option assessments, trade-offs,
risks, dependencies, reversibility, and uncertainty; its outcomes are
`comparable`, `no_viable_option`, and `blocked`. It does not require a numeric
score or hide value judgments in arithmetic. `research-conclusion.json`
records a recommendation or no-viable-option conclusion, rationale,
alternatives, supporting and contradicting evidence, risks, unknowns,
follow-ups, and exact upstream references; its outcomes are `decision_ready`,
`no_viable_option`, `insufficient_evidence`, and `blocked`.
`research-review.json` records `passed`, `changes_required`, or `blocked` plus
structured findings. All five use the generic input/subject/upstream identity
from Q107 and the existing one-turn invalid-Artifact format-repair rule.

### Q110: deterministic Research Gate and transition semantics

Recommended: Gates validate schemas, identities, digests, reference closure,
required coverage, allowed capabilities, and enumerated outcomes, then map
them without interpreting prose. Scope `ready` advances; clarification or
blocked scope enters `human_required`. Evidence `sufficient` advances;
insufficient, blocked, policy-violating, or newly required ungranted external
access enters `human_required` without broadening the frozen Run capability.
Options `comparable` and `no_viable_option` both advance to conclusion;
`blocked` escalates. Conclusion `decision_ready` and `no_viable_option` both
advance to Research Review, because a well-supported negative conclusion is a
valid research result; insufficient or blocked conclusion escalates. Review
`passed` succeeds the Run; `changes_required` or `blocked` enters
`human_required` because automatic research revision is deferred. A success
retains the exact Conclusion and Review pair but records no stakeholder
approval. Add stable research reason codes for clarification, scope blocked,
evidence insufficient/blocked, external access required, policy violation,
options blocked, conclusion insufficient/blocked, revision required, and
review blocked. Artifact format repair, provider/runtime/workspace failures,
and capability violations retain their existing shared reason families.

### Q111: Research Review quality boundary

Recommended: Research Review is an independent read-only Agent assessment, not
a deterministic truth oracle. It checks whether sources are appropriate and
their limitations visible, claims are traceable, contradicting evidence and
uncertainty are preserved, criteria reflect the accepted scope, options are
compared consistently, exclusions are justified, the recommendation follows
from the recorded comparison, sensitive/licensed data policy is respected,
and confidence is not overstated. It may produce blocking, warning, and note
findings, but cannot add evidence, change the scope, choose for the stakeholder,
rewrite the conclusion, grant network access, or modify source. The Gate only
checks a matching subject/input/upstream set and the presence of no blocking
finding for `passed`. Review pass means a decision-ready, auditable research
package; it is not a guarantee of objective truth or requirement approval.

## Decision tree: round 4

Accepted: Q112, Q113, and Q114 as recommended.

### Q112: deterministic research result and future handoff

Recommended: on Research Review pass, the Coordinator creates a small
immutable `research-result.json` manifest rather than asking an Agent to
summarize again. It pins Run/Workflow versions, effective input-set and subject
digests, the accepted Scope/Evidence/Options/Conclusion/Review Artifact paths
and SHA-256 values, retained warnings/notes, provenance-policy version, and
final outcome. It copies no hidden chat and makes no approval claim. A future
requirement-development Run may explicitly import this manifest by reference
and verify every digest, but never starts automatically, shares mutable state,
or assumes Research success equals stakeholder approval. The exact approval
Artifact, requirement baseline, and development-start contract belong to
ticket 011. This manifest is the only handoff seam that must be reserved now.

### Q113: extensions required now versus explicitly deferred

Recommended: the first Coordinator implementation includes the genuinely
generic Artifact envelope with input-set, schema-identified subject, and exact
upstream references; immutable input supplements; `provide-input` resolution
and re-entry safety; workflow/version-aware Artifact and Gate dispatch that
fails unknown types; source/evidence reference primitives; and deterministic
result-manifest generation. These are small shared foundations needed by both
future requirement workflows. It does not implement the requirement-research
YAML, Herdr templates, full JSON Schemas, prompts, research-specific Gate
handlers, source-ranking taxonomy, or automatic revision loop yet. Also defer
repository-optional Runs, dynamic fan-out, collaborative researcher swarms,
device research, live-source refresh, stakeholder approval semantics, and
automatic chaining to development. No plugin system, expression language,
general DAG engine, or Herdr Core modification is introduced for those future
features.

### Q114: extension acceptance proof

Recommended: add deterministic T0-T2 cases to the acceptance catalog before
calling the shared model extensible. T0/T1 prove canonical input-set ordering
and digests, workflow-specific subject validation, upstream-reference closure,
supplement immutability, stale/duplicate/invalid `provide-input` rejection,
new-Attempt re-entry, downstream invalidation, and exact result-manifest
generation. T2 runs scripted Research roles through decision-ready and
no-viable-option success, clarification/resolve/resume, every Research Gate
escalation, one-turn format repair, evidence digest/reference failures,
uncited/contradictory claim handling, external-access and policy violations,
and Review changes-required/blocked outcomes. It asserts zero source/Git
writes, no child Agent, and no automatic development start. No new T3 case is
required because the extension adds no Core protocol behavior; enabled real
Research profiles later require their own T4 certification and Project/network
policy requires matching T5 qualification. A Bug-only implementation that
hard-codes Git subject fields or cannot execute the scripted Research graph
does not pass this extension check.

## Resolution

The shared model can express requirement research without new scheduler or
Herdr Core primitives. Adopt the static research graph, structured
clarification, provenance, Artifact, Gate, Review, result-manifest, deferred
scope, and extension-test decisions in the
[Requirement Research Extension Contract](../../../herdr-flow/REQUIREMENT_RESEARCH_EXTENSION.md).

The first Coordinator must keep its Artifact envelope and Gate dispatch
workflow-neutral, represent effective input through immutable supplements and
an Input Set digest, support safe `provide-input`, and generate deterministic
result manifests. It does not yet implement the future Research Workflow,
templates, complete schemas, prompts, Gate handlers, automatic revision, or
development handoff. Research success is decision-ready evidence, not
stakeholder approval.

T0-T2 scripted acceptance proves these seams without a real LLM. The extension
adds no Core protocol behavior and therefore adds no T3 scenario; real future
Research provider and Project/network profiles will require their own T4/T5
qualification.
