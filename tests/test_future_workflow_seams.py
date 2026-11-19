from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from herdr_flow.digests import canonical_sha256
from herdr_flow.herdr_fake_core import ScriptedCall, StrictFakeCore
from herdr_flow.shared_contracts import (
    ArtifactReference,
    BuilderPurpose,
    CanonicalBuilder,
    CanonicalBuilderRegistry,
    ReferenceGraph,
    ReferenceNode,
)


_RESEARCH_POLICY = {
    "review_passed_decision_ready": ("succeeded", None),
    "review_passed_no_viable_option": ("succeeded", None),
    "scope_clarification_required": (
        "human_required",
        "research_clarification_required",
    ),
    "scope_blocked": ("human_required", "research_scope_blocked"),
    "evidence_insufficient": (
        "human_required",
        "research_evidence_insufficient",
    ),
    "evidence_blocked": ("human_required", "research_evidence_blocked"),
    "external_access_ungranted": (
        "human_required",
        "research_external_access_required",
    ),
    "evidence_policy_violation": ("human_required", "research_policy_violation"),
    "options_blocked": ("human_required", "research_options_blocked"),
    "conclusion_insufficient_evidence": (
        "human_required",
        "research_conclusion_insufficient",
    ),
    "conclusion_blocked": ("human_required", "research_conclusion_blocked"),
    "review_changes_required": ("human_required", "research_revision_required"),
    "review_blocked": ("human_required", "research_review_blocked"),
    "format_invalid_after_repair": (
        "human_required",
        "artifact_invalid_after_repair",
    ),
    "evidence_digest_mismatch": (
        "human_required",
        "artifact_invalid_after_repair",
    ),
    "uncited_claim": ("human_required", "research_evidence_insufficient"),
    "contradicting_evidence_omitted": (
        "human_required",
        "research_revision_required",
    ),
}

_DEVELOPMENT_POLICY = {
    "success_direct_review_first": ("succeeded", None),
    "success_research_test_first": ("succeeded", None),
    "proposal_clarification_required": (
        "human_required",
        "requirement_clarification_required",
    ),
    "proposal_insufficient_evidence": (
        "human_required",
        "requirement_insufficient_evidence",
    ),
    "proposal_blocked": ("human_required", "requirement_blocked"),
    "proposal_ready_for_approval": (
        "human_required",
        "requirement_approval_required",
    ),
    "research_result_invalid": ("human_required", "research_result_invalid"),
    "approval_stale": ("human_required", "stale_control_request"),
    "acceptance_criterion_gap": (
        "human_required",
        "requirement_insufficient_evidence",
    ),
    "requirement_changed": ("human_required", "requirement_baseline_changed"),
    "design_requirement_change": (
        "human_required",
        "design_requirement_change_required",
    ),
    "design_high_risk": ("human_required", "design_high_risk"),
    "design_blocked": ("human_required", "design_blocked"),
    "design_review_changes_required": (
        "human_required",
        "design_revision_required",
    ),
    "ownership_conflict": ("human_required", "development_baseline_conflict"),
    "development_context_drift": (
        "human_required",
        "development_context_mismatch",
    ),
    "implementation_trace_mismatch": (
        "human_required",
        "implementation_traceability_mismatch",
    ),
    "review_context_mismatch": (
        "human_required",
        "development_context_mismatch",
    ),
    "test_context_mismatch": (
        "human_required",
        "development_context_mismatch",
    ),
    "repair_requirement_change": (
        "human_required",
        "requirement_baseline_changed",
    ),
    "commit_context_mismatch": (
        "human_required",
        "development_context_mismatch",
    ),
    "repair_cycle_exhausted": ("human_required", "repair_budget_exhausted"),
}


class FutureWorkflowSeamMatrixTest(unittest.TestCase):
    def test_research_t2_matrix_and_scripted_success_manifests(self) -> None:
        fixture = _matrix_fixture()
        cases = fixture["research"]
        self.assertEqual({case["signal"] for case in cases}, set(_RESEARCH_POLICY))
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(
                    _RESEARCH_POLICY[case["signal"]],
                    (case["state"], case["reason"]),
                )

        for outcome in ("decision_ready", "no_viable_option"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                source.mkdir()
                sentinel = source / "unchanged.txt"
                sentinel.write_text("caller-owned\n", encoding="utf-8")
                before = _tree_snapshot(source)

                result, effects = _scripted_result_manifest(
                    workflow="requirement-research",
                    stages=("scope", "evidence", "options", "conclusion", "review"),
                    outcome=outcome,
                )

                self.assertEqual(result.record["outcome"], outcome)
                self.assertEqual(result.record["schema"], "research-result@1")
                self.assertEqual(_tree_snapshot(source), before)
                self.assertTrue(set(effects).isdisjoint(fixture["forbidden_effects"]))

    def test_development_t2_matrix_and_both_join_orders(self) -> None:
        fixture = _matrix_fixture()
        cases = fixture["development"]
        self.assertEqual({case["signal"] for case in cases}, set(_DEVELOPMENT_POLICY))
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(
                    _DEVELOPMENT_POLICY[case["signal"]],
                    (case["state"], case["reason"]),
                )

        orders = (
            ("review", "test"),
            ("test", "review"),
        )
        for join_order in orders:
            with self.subTest(join_order=join_order), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                source.mkdir()
                sentinel = source / "unchanged.txt"
                sentinel.write_text("no Workflow enabled\n", encoding="utf-8")
                before = _tree_snapshot(source)
                stages = (
                    "requirement-proposal",
                    "design",
                    "design-review",
                    "implementation",
                    *join_order,
                    "commit",
                )

                result, effects = _scripted_result_manifest(
                    workflow="requirement-development",
                    stages=stages,
                    outcome="committed",
                )

                self.assertEqual(result.record["schema"], "development-result@1")
                self.assertEqual(result.record["outcome"], "committed")
                self.assertEqual(_tree_snapshot(source), before)
                self.assertTrue(set(effects).isdisjoint(fixture["forbidden_effects"]))


def _scripted_result_manifest(
    *, workflow: str, stages: tuple[str, ...], outcome: str
):
    outputs = [
        {
            "schema": "herdr-flow.scripted-seam-output@1",
            "workflow": workflow,
            "stage": stage,
            "ordinal": ordinal,
            "outcome": outcome if stage in {"review", "commit"} else "accepted",
        }
        for ordinal, stage in enumerate(stages, start=1)
    ]
    names = [f"hf_{workflow.replace('-', '_')}_{ordinal}" for ordinal in range(1, len(stages) + 1)]
    script = [
        ScriptedCall(
            method="doc.get",
            params={"name": name, "on": "core:fixture"},
            result={"value": output, "version": 1},
        )
        for name, output in zip(names, outputs, strict=True)
    ]
    fake = StrictFakeCore(script)
    observed: list[dict[str, object]] = []
    with fake.connect() as connection:
        for name in names:
            response = connection.call("doc.get", {"name": name, "on": "core:fixture"})
            value = response["value"]
            if not isinstance(value, dict):
                raise AssertionError("scripted role output must be an object")
            observed.append(value)
    fake.assert_consumed()

    nodes: list[ReferenceNode] = []
    previous: ArtifactReference | None = None
    for output in observed:
        stage = str(output["stage"])
        reference = ArtifactReference(
            artifact_type=stage.replace("-", "_"),
            path=f"stages/{stage}/attempts/1/artifacts/{stage}.json",
            digest=canonical_sha256(output),
        )
        nodes.append(
            ReferenceNode(
                reference=reference,
                upstream=(previous,) if previous is not None else (),
            )
        )
        previous = reference
    assert previous is not None
    closure = ReferenceGraph.close(roots=(previous,), nodes=tuple(nodes))
    result_schema = (
        "research-result@1"
        if workflow == "requirement-research"
        else "development-result@1"
    )
    builder_identity = (
        "research-result-builder@1"
        if workflow == "requirement-research"
        else "development-result-builder@1"
    )
    builders = CanonicalBuilderRegistry(
        (
            CanonicalBuilder(
                identity=builder_identity,
                purpose=BuilderPurpose.RESULT,
                output_schema=result_schema,
                build=lambda facts: {
                    "schema": result_schema,
                    "workflow": facts["workflow"],
                    "outcome": facts["outcome"],
                    "trace_id": facts["trace_id"],
                    "artifacts": facts["artifacts"],
                },
            ),
        )
    )
    result = builders.build(
        identity=builder_identity,
        purpose=BuilderPurpose.RESULT,
        facts={
            "workflow": workflow,
            "outcome": outcome,
            "trace_id": closure.trace_id,
            "artifacts": [node.reference.to_record() for node in closure.nodes],
        },
    )
    return result, ("fake_core_read", "result_manifest")


def _matrix_fixture() -> dict[str, object]:
    path = Path(__file__).parent / "fixtures" / "future-workflow-seam-matrix.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("schema") != "herdr-flow.future-workflow-seam-matrix@1":
        raise AssertionError("future Workflow seam matrix schema is invalid")
    return value


def _tree_snapshot(root: Path) -> tuple[tuple[str, bytes], ...]:
    return tuple(
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    )


if __name__ == "__main__":
    unittest.main()
