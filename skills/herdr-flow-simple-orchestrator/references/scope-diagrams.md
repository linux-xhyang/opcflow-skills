# Module Scope Diagram Contract

Use this contract to make intended and actual architecture impact comparable.
Keep diagrams bounded to changed modules and their direct dependency boundary;
do not draw the whole repository.

## Stable representation

Use Mermaid `flowchart LR` in both artifacts. Keep the same stable node IDs for
the same modules. Label every node with the module name and its repository path
or narrow path prefix. Label every relevant edge with the interface, data, or
control flow it represents.

Use these semantic classes:

- `existing`: unchanged dependency needed to understand the impact boundary.
- `change`: existing module planned or observed to change.
- `new`: module or responsibility planned or observed to be added.
- `removed`: module or relationship planned or observed to be removed.
- `drift`: actual changed module or relationship absent from the accepted plan.

Do not infer a dependency from directory proximity. Cite a source path and line,
symbol, configuration entry, or candidate diff for every node and edge. Prefer
one responsibility-level module node over one node per file. Represent tests,
configuration, schemas, and deployment surfaces when they are part of the
owned change or observable behavior.

Use this minimal shape, replacing every example name and path:

```mermaid
flowchart LR
  caller["Caller<br/>src/caller"]:::existing
  target["Target service<br/>src/target"]:::change
  adapter["New adapter<br/>src/adapter"]:::new

  caller -->|"existing call"| target
  target -->|"planned interface"| adapter

  classDef existing fill:#eef2f7,stroke:#64748b,color:#0f172a
  classDef change fill:#fef3c7,stroke:#d97706,color:#451a03
  classDef new fill:#dcfce7,stroke:#16a34a,color:#052e16
  classDef removed fill:#f1f5f9,stroke:#475569,color:#334155,stroke-dasharray: 5 5
  classDef drift fill:#fee2e2,stroke:#dc2626,color:#450a0a
```

## Planned scope artifact

Write `scope-plan.md` before any implementation mutation. Include:

1. Accepted requirement, starting HEAD, and owned path rules.
2. A Mermaid planned-impact diagram with changed/new/removed modules and the
   unchanged direct dependencies that define their boundary.
3. A module manifest with node ID, responsibility, evidence, planned change,
   and exact owned paths or narrow path rule.
4. An edge manifest with source, target, interface, current/planned state,
   evidence, and reason for change.
5. Explicit non-goals and excluded neighboring modules.
6. Risks, unknowns, and `ready` or `blocked` verdict.

The Coordinator computes and freezes a SHA-256 digest of the complete artifact.
Show the diagram to the user before Development. An already-authorized full
delivery may continue after reporting it only when the artifact is `ready` and
contains no unresolved architectural choice or scope expansion.

For an implementation that already exists, reconstruct this artifact from the
accepted requirement and pre-review evidence. Mark it `reconstructed`; never
claim it was a pre-change gate.

## Actual scope review artifact

Write `scope-review.md` from the candidate diff during every Review pass.
Include:

1. Candidate fingerprint and accepted `scope-plan.md` digest.
2. A Mermaid actual-impact diagram using the planned node IDs plus clearly
   marked `drift` nodes or edges.
3. A candidate-path mapping table covering every changed path, its actual
   module node, planned module node, and `aligned`, `drift`, or `unmapped`.
4. A node/edge comparison table covering planned versus actual change.
5. Evidence for actual dependencies and a verdict of `aligned`, `scope_drift`,
   or `blocked`.

Treat any candidate path with no mapping, any changed module outside the plan,
or any new/changed dependency edge outside the plan as blocking scope drift.
Treat a planned but absent change as a correctness or completeness finding when
the accepted requirement still requires it. Approved generated output may be
mapped to its generator node only when the plan explicitly allowed it.

Do not repair or retroactively broaden the plan during Review. If scope really
must expand, stop for user approval, produce a revised plan with a new digest,
and only then resume Development. After every Repair, regenerate the actual
diagram and rerun the full comparison against the currently accepted plan.
