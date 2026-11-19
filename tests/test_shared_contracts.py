from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from herdr_flow.digests import Sha256Digest, canonical_sha256
from herdr_flow.run_store import RunStore
from herdr_flow.shared_contracts import (
    ApprovalDecision,
    ArtifactReference,
    BuilderPurpose,
    CanonicalBuilder,
    CanonicalBuilderRegistry,
    ContractError,
    ContentReference,
    DevelopmentContext,
    DevelopmentContextSpec,
    DevelopmentFeedback,
    DevelopmentFeedbackAdmission,
    DevelopmentValidationBinding,
    ExactArtifactApprovalRequest,
    FeedbackChangeKind,
    InputSet,
    InputSupplementReference,
    PreparedApprovalIntent,
    ReferenceGraph,
    ReferenceNode,
    SubjectRegistry,
    SubjectSchema,
)


class InputSetTest(unittest.TestCase):
    def test_canonical_record_is_ordered_and_matches_run_store_digest(self) -> None:
        request_digest = Sha256Digest.from_bytes(b"request")
        first_digest = Sha256Digest.from_bytes(b"first supplement")
        second_digest = Sha256Digest.from_bytes(b"second supplement")
        supplements = (
            InputSupplementReference(
                supplement_id="clarification_1",
                reference=ContentReference(
                    path="inputs/00000000000000000001.json",
                    digest=first_digest,
                ),
            ),
            InputSupplementReference(
                supplement_id="clarification_2",
                reference=ContentReference(
                    path="inputs/00000000000000000002.json",
                    digest=second_digest,
                ),
            ),
        )

        input_set = InputSet(
            request=ContentReference(path="request.json", digest=request_digest),
            supplements=supplements,
        )
        expected_record = {
            "schema": "herdr-flow.input-set@1",
            "canonical_version": "canonical-json@1",
            "request": {"path": "request.json", "digest": str(request_digest)},
            "supplements": [
                {
                    "supplement_id": "clarification_1",
                    "path": "inputs/00000000000000000001.json",
                    "digest": str(first_digest),
                },
                {
                    "supplement_id": "clarification_2",
                    "path": "inputs/00000000000000000002.json",
                    "digest": str(second_digest),
                },
            ],
        }

        self.assertEqual(input_set.to_record(), expected_record)
        self.assertEqual(input_set.digest, canonical_sha256(expected_record))
        self.assertNotEqual(
            input_set.digest,
            InputSet(
                request=input_set.request,
                supplements=tuple(reversed(supplements)),
            ).digest,
        )

        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            self.assertEqual(
                input_set.digest,
                store._input_set_digest(
                    request_digest,
                    tuple(item.to_record() for item in supplements),
                ),
            )


class SubjectRegistryTest(unittest.TestCase):
    def test_subject_identity_is_schema_selected_and_unknown_types_fail_closed(
        self,
    ) -> None:
        def canonical_research_input(value: dict[str, object]) -> dict[str, object]:
            if set(value) != {"input_set"} or type(value["input_set"]) is not str:
                raise ValueError("research input must name one Input Set")
            return {"input_set": value["input_set"]}

        registry = SubjectRegistry(
            (
                SubjectSchema(
                    identity="research-input@1",
                    canonicalize=canonical_research_input,
                ),
            )
        )
        value = {"input_set": "sha256:" + "a" * 64}
        subject = registry.identify("research-input@1", value)

        self.assertEqual(subject.schema, "research-input@1")
        self.assertEqual(subject.value, value)
        self.assertEqual(subject.digest, canonical_sha256(value))
        registry.verify(subject.to_record())

        with self.assertRaisesRegex(ContractError, "unsupported subject schema") as caught:
            registry.identify("unregistered-subject@1", value)
        self.assertEqual(caught.exception.reason_code, "subject_schema_unsupported")

        forged = subject.to_record()
        forged["sha256"] = str(Sha256Digest.from_bytes(b"forged"))
        with self.assertRaisesRegex(ContractError, "subject digest") as caught:
            registry.verify(forged)
        self.assertEqual(caught.exception.reason_code, "subject_digest_mismatch")


class ReferenceGraphTest(unittest.TestCase):
    def test_closed_graph_has_stable_trace_id_and_rejects_missing_references(
        self,
    ) -> None:
        scope = ReferenceNode(
            reference=ArtifactReference(
                artifact_type="research_scope",
                path="stages/scope/attempts/1/artifacts/research-scope.json",
                digest=Sha256Digest.from_bytes(b"scope"),
            )
        )
        evidence = ReferenceNode(
            reference=ArtifactReference(
                artifact_type="research_evidence",
                path="stages/evidence/attempts/1/artifacts/research-evidence.json",
                digest=Sha256Digest.from_bytes(b"evidence"),
            ),
            upstream=(scope.reference,),
        )
        result = ReferenceNode(
            reference=ArtifactReference(
                artifact_type="research_result",
                path="results/research-result.json",
                digest=Sha256Digest.from_bytes(b"result"),
            ),
            upstream=(evidence.reference, scope.reference),
        )

        closure = ReferenceGraph.close(
            roots=(result.reference,),
            nodes=(result, scope, evidence),
        )
        reordered = ReferenceGraph.close(
            roots=(result.reference,),
            nodes=(evidence, result, scope),
        )

        self.assertEqual(closure.trace_id, reordered.trace_id)
        self.assertEqual(closure.to_record(), reordered.to_record())
        self.assertEqual(
            closure.trace_id,
            "trace_sha256:" + canonical_sha256(closure.to_record()).hexadecimal,
        )
        with self.assertRaisesRegex(ContractError, "canonically ordered"):
            ReferenceGraph(roots=(result.reference,), nodes=(result, scope, evidence))

        missing_scope = ReferenceNode(
            reference=evidence.reference,
            upstream=(scope.reference,),
        )
        with self.assertRaisesRegex(ContractError, "missing reference") as caught:
            ReferenceGraph.close(
                roots=(missing_scope.reference,),
                nodes=(missing_scope,),
            )
        self.assertEqual(caught.exception.reason_code, "reference_missing")


class ExactArtifactApprovalTest(unittest.TestCase):
    def test_request_builders_and_prepared_recovery_bind_one_exact_artifact(
        self,
    ) -> None:
        proposal = ArtifactReference(
            artifact_type="requirement_proposal",
            path="stages/confirm/attempts/1/artifacts/requirement-proposal.json",
            digest=Sha256Digest.from_bytes(b"proposal one"),
        )
        request = ExactArtifactApprovalRequest(
            approval_type="requirement-approval@1",
            run_id="run-approval-1",
            blocking_event="requirement_approval_required",
            blocking_state_seq=17,
            blocking_state_digest=Sha256Digest.from_bytes(b"state 17"),
            input_set_schema="herdr-flow.input-set@1",
            input_set_digest=Sha256Digest.from_bytes(b"input set"),
            artifact=proposal,
            artifact_schema="requirement-proposal@1.0",
            workflow_name="requirement-development",
            workflow_version="1",
            project_identity="project:spatial-runtime",
            project_digest=Sha256Digest.from_bytes(b"project profile"),
            approval_schema="requirement-approval@1",
            approval_builder="requirement-approval-builder@1",
            baseline_builder="requirement-baseline-builder@1",
        )
        decision = ApprovalDecision(
            decision="approve",
            actor="user:fixture",
            decided_at="2026-11-18T03:00:00Z",
        )
        builders = CanonicalBuilderRegistry(
            (
                CanonicalBuilder(
                    identity="requirement-approval-builder@1",
                    purpose=BuilderPurpose.APPROVAL,
                    output_schema="requirement-approval@1",
                    build=lambda facts: {
                        "schema": "requirement-approval@1",
                        "request_id": facts["request_id"],
                        "decision": facts["decision"],
                    },
                ),
                CanonicalBuilder(
                    identity="requirement-baseline-builder@1",
                    purpose=BuilderPurpose.BASELINE,
                    output_schema="requirement-baseline@1",
                    build=lambda facts: {
                        "schema": "requirement-baseline@1",
                        "request_id": facts["request_id"],
                        "approval_sha256": facts["approval_sha256"],
                    },
                ),
            )
        )
        approval = builders.build(
            identity=request.approval_builder,
            purpose=BuilderPurpose.APPROVAL,
            facts={"request_id": request.request_id, "decision": decision.to_record()},
        )
        baseline = builders.build(
            identity=request.baseline_builder,
            purpose=BuilderPurpose.BASELINE,
            facts={
                "request_id": request.request_id,
                "approval_sha256": str(approval.digest),
            },
        )
        intent = PreparedApprovalIntent.create(
            request=request,
            decision=decision,
            approval_path="approvals/requirement-approval.json",
            approval=approval,
            baseline_path="baselines/requirement-baseline.json",
            baseline=baseline,
        )

        self.assertEqual(intent.verify_outputs(approval.record, baseline.record), None)
        self.assertEqual(intent.verify_outputs(approval.record, baseline.record), None)
        changed_request = replace(
            request,
            artifact=ArtifactReference(
                artifact_type=proposal.artifact_type,
                path=proposal.path,
                digest=Sha256Digest.from_bytes(b"proposal two"),
            ),
        )
        self.assertNotEqual(request.request_id, changed_request.request_id)
        self.assertNotEqual(
            request.request_id,
            replace(request, run_id="run-other").request_id,
        )

        forged_baseline = dict(baseline.record)
        forged_baseline["approval_sha256"] = str(
            Sha256Digest.from_bytes(b"different approval")
        )
        with self.assertRaisesRegex(ContractError, "prepared approval outputs") as caught:
            intent.verify_outputs(approval.record, forged_baseline)
        self.assertEqual(caught.exception.reason_code, "approval_recovery_mismatch")

        with self.assertRaisesRegex(ContractError, "builder purpose") as caught:
            builders.build(
                identity=request.approval_builder,
                purpose=BuilderPurpose.RESULT,
                facts={},
            )
        self.assertEqual(caught.exception.reason_code, "builder_purpose_mismatch")


class DevelopmentContextTest(unittest.TestCase):
    def test_context_digest_is_separate_from_code_candidate_identity(self) -> None:
        def reference(name: str) -> ContentReference:
            return ContentReference(
                path=f"baselines/{name}.json",
                digest=Sha256Digest.from_bytes(name.encode()),
            )

        spec = DevelopmentContextSpec(
            input_set_schema="herdr-flow.input-set@1",
            input_set_digest=Sha256Digest.from_bytes(b"input set"),
            requirement_proposal=reference("requirement-proposal"),
            requirement_approval=reference("requirement-approval"),
            requirement_baseline=reference("requirement-baseline"),
            research_result=None,
            design=reference("design"),
            design_review=reference("design-review"),
            development_baseline=reference("development-baseline"),
            project_profile_digest=Sha256Digest.from_bytes(b"project"),
            workspace_set_digest=Sha256Digest.from_bytes(b"workspace"),
            ownership_digest=Sha256Digest.from_bytes(b"ownership"),
            instruction_digest=Sha256Digest.from_bytes(b"instructions"),
            skill_digest=Sha256Digest.from_bytes(b"skills"),
            provider_context_digest=Sha256Digest.from_bytes(b"provider"),
            review_plan_digest=Sha256Digest.from_bytes(b"review plan"),
            test_plan_digest=Sha256Digest.from_bytes(b"test plan"),
        )
        context = DevelopmentContext.freeze(spec)
        first = DevelopmentValidationBinding.freeze(
            context=context,
            candidate_fingerprint=Sha256Digest.from_bytes(b"candidate one"),
            candidate_manifest=reference("candidate-one"),
        )
        second = DevelopmentValidationBinding.freeze(
            context=context,
            candidate_fingerprint=Sha256Digest.from_bytes(b"candidate two"),
            candidate_manifest=reference("candidate-two"),
        )

        self.assertEqual(first.development_context_digest, context.digest)
        self.assertEqual(second.development_context_digest, context.digest)
        self.assertNotEqual(first.binding_id, second.binding_id)
        changed_requirement = DevelopmentContext.freeze(
            replace(
                spec,
                requirement_baseline=ContentReference(
                    path=spec.requirement_baseline.path,
                    digest=Sha256Digest.from_bytes(b"changed requirement"),
                ),
            )
        )
        self.assertNotEqual(context.digest, changed_requirement.digest)
        with self.assertRaisesRegex(ContractError, "digest does not match"):
            DevelopmentContext(
                digest=Sha256Digest.from_bytes(b"forged context"),
                record=context.record,
            )


class DevelopmentFeedbackAdmissionTest(unittest.TestCase):
    def test_only_traceable_code_feedback_inside_frozen_context_is_admitted(
        self,
    ) -> None:
        context_digest = Sha256Digest.from_bytes(b"development context")
        trace_id = "trace_sha256:" + "a" * 64
        code_feedback = DevelopmentFeedback(
            item_id="review:blocking-1",
            change_kind=FeedbackChangeKind.CODE,
            path="src/runtime.cpp",
            upstream_trace_ids=(trace_id,),
        )
        requirement_feedback = DevelopmentFeedback(
            item_id="review:requirement-1",
            change_kind=FeedbackChangeKind.REQUIREMENT,
            path=None,
            upstream_trace_ids=(trace_id,),
        )

        admitted = DevelopmentFeedbackAdmission.evaluate(
            expected_context_digest=context_digest,
            observed_context_digest=context_digest,
            owned_source_paths=("src/runtime.cpp",),
            feedback=(code_feedback,),
        )
        rejected_change = DevelopmentFeedbackAdmission.evaluate(
            expected_context_digest=context_digest,
            observed_context_digest=context_digest,
            owned_source_paths=("src/runtime.cpp",),
            feedback=(requirement_feedback,),
        )
        rejected_drift = DevelopmentFeedbackAdmission.evaluate(
            expected_context_digest=context_digest,
            observed_context_digest=Sha256Digest.from_bytes(b"drifted context"),
            owned_source_paths=("src/runtime.cpp",),
            feedback=(code_feedback,),
        )

        self.assertTrue(admitted.admitted)
        self.assertEqual(admitted.upstream_trace_ids, (trace_id,))
        self.assertFalse(rejected_change.admitted)
        self.assertEqual(
            rejected_change.reason_code, "requirement_baseline_changed"
        )
        self.assertFalse(rejected_change.consumes_repair_cycle)
        self.assertFalse(rejected_drift.admitted)
        self.assertEqual(rejected_drift.reason_code, "development_context_mismatch")


if __name__ == "__main__":
    unittest.main()
