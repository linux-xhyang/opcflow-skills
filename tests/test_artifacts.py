from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from herdr_flow.artifacts import ArtifactExpectation, ArtifactRegistry
from herdr_flow.digests import Sha256Digest, canonical_sha256


class ArtifactRegistryTest(unittest.TestCase):
    def test_commit_artifact_is_an_approval_intent_not_a_git_effect_claim(
        self,
    ) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            expectation = artifact_expectation(
                run_root, schema="commit@1.0", artifact_type="commit"
            )
            reference = {
                "artifact_type": "review",
                "path": "stages/review/attempts/1/artifacts/review.json",
                "sha256": "sha256:" + "a" * 64,
            }
            payload = {
                "base_head": "b" * 40,
                "subject": "fix: validate boundary",
                "exact_paths": ["src/example.py"],
                "candidate_fingerprint": "fp:1",
                "workspace_state": "approved candidate unchanged",
                "review_artifact": reference,
                "test_artifact": {**reference, "artifact_type": "test"},
            }

            approved = registry.validate_candidate(
                artifact_candidate(
                    expectation, outcome="approved", payload=payload
                ),
                expectation=expectation,
                format_repairs_used=0,
            )
            fabricated = registry.validate_candidate(
                artifact_candidate(
                    expectation, outcome="committed", payload=payload
                ),
                expectation=expectation,
                format_repairs_used=0,
            )

            self.assertTrue(approved.accepted, approved.errors)
            self.assertFalse(fabricated.accepted)
            self.assertEqual(fabricated.errors[0].code, "artifact_outcome_invalid")

    def test_bug_registry_accepts_all_pinned_schema_families(self) -> None:
        registry = ArtifactRegistry.bug()

        self.assertEqual(
            registry.schema_identities,
            (
                "analysis@1.0",
                "change@1.0",
                "review@1.0",
                "test@1.0",
                "commit@1.0",
                "repair-change@1.0",
                "feedback-bundle@1.0",
                "bug-result@1.0",
            ),
        )
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            for schema, artifact_type, outcome, payload in valid_artifacts(evidence):
                with self.subTest(schema=schema):
                    expectation = artifact_expectation(
                        run_root, schema=schema, artifact_type=artifact_type
                    )
                    candidate = artifact_candidate(
                        expectation, outcome=outcome, payload=payload
                    )
                    decision = registry.validate_candidate(
                        candidate,
                        expectation=expectation,
                        format_repairs_used=0,
                    )

                    self.assertTrue(decision.accepted, decision.errors)
                    self.assertEqual(decision.action, "accept")
                    self.assertIsNone(decision.reason_code)
                    self.assertEqual(decision.artifact["artifact_type"], artifact_type)
                    with self.assertRaises(TypeError):
                        decision.artifact["payload"]["unexpected"] = True

    def test_future_workflow_artifact_schemas_remain_unregistered(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            expectation = artifact_expectation(
                Path(temporary),
                schema="research-scope@1.0",
                artifact_type="research_scope",
            )
            candidate = artifact_candidate(
                expectation,
                outcome="ready",
                payload={},
            )

            decision = registry.validate_candidate(
                candidate,
                expectation=expectation,
                format_repairs_used=0,
            )

            self.assertNotIn("research-scope@1.0", registry.schema_identities)
            self.assertFalse(decision.accepted)
            self.assertEqual(decision.reason_code, "artifact_invalid")
            self.assertEqual(decision.errors[0].code, "artifact_schema_unsupported")

    def test_envelope_reference_and_evidence_closure_fail_closed(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            expectation = artifact_expectation(
                run_root, schema="analysis@1.0", artifact_type="analysis"
            )
            payload = valid_artifacts(evidence)[0][3]
            base = artifact_candidate(
                expectation, outcome="confirmed", payload=payload
            )
            mutations = (
                ("unknown envelope field", lambda value: value.update({"chat": "ok"})),
                ("wrong schema", lambda value: value.update({"schema_version": "1.1"})),
                ("wrong type", lambda value: value.update({"artifact_type": "review"})),
                ("wrong run", lambda value: value.update({"run_id": "run-other"})),
                ("wrong stage", lambda value: value.update({"stage": "fix"})),
                ("wrong attempt", lambda value: value.update({"attempt": 2})),
                (
                    "wrong input",
                    lambda value: value["context"]["input_set"].update(
                        {"sha256": str(Sha256Digest.from_bytes(b"wrong"))}
                    ),
                ),
                (
                    "wrong upstream",
                    lambda value: value["context"]["upstream_artifacts"].append(
                        {
                            "artifact_type": "change",
                            "path": "stages/fix/change.json",
                            "sha256": str(Sha256Digest.from_bytes(b"wrong")),
                        }
                    ),
                ),
                (
                    "wrong subject digest",
                    lambda value: value["subject"].update(
                        {"sha256": str(Sha256Digest.from_bytes(b"wrong"))}
                    ),
                ),
                (
                    "bad evidence digest",
                    lambda value: value["payload"]["evidence"][0].update(
                        {"sha256": str(Sha256Digest.from_bytes(b"wrong"))}
                    ),
                ),
                (
                    "semantic field missing",
                    lambda value: value["payload"].pop("repair_plan"),
                ),
                (
                    "confirmed without evidence",
                    lambda value: value["payload"].update({"evidence": []}),
                ),
                ("unknown outcome", lambda value: value.update({"outcome": "optimistic"})),
            )
            for label, mutate in mutations:
                with self.subTest(label=label):
                    candidate = deepcopy(base)
                    mutate(candidate)
                    decision = registry.validate_candidate(
                        candidate,
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertFalse(decision.accepted)
                    self.assertEqual(decision.action, "request_format_repair")
                    self.assertEqual(decision.reason_code, "artifact_invalid")
                    self.assertTrue(decision.errors)

    def test_one_format_repair_is_separate_from_business_attempt(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            expectation = artifact_expectation(
                Path(temporary), schema="analysis@1.0", artifact_type="analysis"
            )
            candidate = artifact_candidate(
                expectation, outcome="confirmed", payload={}
            )

            first = registry.validate_candidate(
                candidate, expectation=expectation, format_repairs_used=0
            )
            exhausted = registry.validate_candidate(
                candidate, expectation=expectation, format_repairs_used=1
            )

            self.assertEqual(first.action, "request_format_repair")
            self.assertEqual(first.format_repairs_used, 0)
            self.assertEqual(exhausted.action, "human_required")
            self.assertEqual(
                exhausted.reason_code, "artifact_invalid_after_repair"
            )
            self.assertEqual(exhausted.format_repairs_used, 1)

    def test_nonadvance_outcomes_have_strict_schema_valid_representations(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            positive = {
                schema: payload
                for schema, _artifact_type, _outcome, payload in valid_artifacts(
                    evidence
                )
            }
            cases = (
                (
                    "analysis@1.0",
                    "analysis",
                    "insufficient_evidence",
                    {
                        **positive["analysis@1.0"],
                        "locations": [],
                        "evidence": [],
                        "affected_scope": [],
                        "repair_plan": [],
                        "confidence": "low",
                    },
                ),
                (
                    "change@1.0",
                    "change",
                    "blocked",
                    {
                        **positive["change@1.0"],
                        "changed_files": [],
                        "plan_links": [],
                        "test_results": [],
                        "residual_issues": ["Required authority is unavailable."],
                    },
                ),
                (
                    "review@1.0",
                    "review",
                    "blocked",
                    {"reviewed_fingerprint": None, "findings": []},
                ),
                (
                    "test@1.0",
                    "test",
                    "blocked",
                    {
                        **positive["test@1.0"],
                        "tested_fingerprint": None,
                        "commands": [],
                        "required_tests": [],
                        "counts": {
                            "passed": 0,
                            "failed": 0,
                            "skipped": 0,
                            "retried": 0,
                        },
                    },
                ),
                (
                    "commit@1.0",
                    "commit",
                    "blocked",
                    {
                        **positive["commit@1.0"],
                        "base_head": None,
                        "exact_paths": [],
                        "candidate_fingerprint": None,
                        "review_artifact": None,
                        "test_artifact": None,
                    },
                ),
                (
                    "repair-change@1.0",
                    "repair-change",
                    "blocked",
                    {
                        **positive["repair-change@1.0"],
                        "new_fingerprint": None,
                        "changed_files": [],
                        "dispositions": [],
                    },
                ),
                (
                    "bug-result@1.0",
                    "bug-result",
                    "human_required",
                    {
                        "final_fingerprint": None,
                        "analysis_artifact": None,
                        "change_artifact": None,
                        "review_artifact": None,
                        "test_artifact": None,
                        "commit_artifact": None,
                        "warnings": ["Human decision is required."],
                    },
                ),
            )
            for schema, artifact_type, outcome, payload in cases:
                with self.subTest(schema=schema, outcome=outcome):
                    expectation = artifact_expectation(
                        run_root, schema=schema, artifact_type=artifact_type
                    )
                    decision = registry.validate_candidate(
                        artifact_candidate(
                            expectation, outcome=outcome, payload=payload
                        ),
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertTrue(decision.accepted, decision.errors)

    def test_evidence_references_reject_missing_size_escape_and_symlink(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_root = root / "run"
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir(parents=True)
            evidence.write_bytes(b"verified evidence\n")
            outside = root / "outside.txt"
            outside.write_bytes(b"outside bytes\n")
            link = run_root / "evidence" / "link.txt"
            link.symlink_to(outside)
            expectation = artifact_expectation(
                run_root, schema="analysis@1.0", artifact_type="analysis"
            )
            base_payload = valid_artifacts(evidence)[0][3]
            outside_reference = {
                "path": "evidence/link.txt",
                "bytes": outside.stat().st_size,
                "sha256": str(Sha256Digest.from_bytes(outside.read_bytes())),
                "media_type": "text/plain",
            }
            mutations = (
                (
                    "missing",
                    lambda value: value["payload"]["evidence"][0].update(
                        {"path": "evidence/missing.txt"}
                    ),
                ),
                (
                    "size mismatch",
                    lambda value: value["payload"]["evidence"][0].update(
                        {"bytes": evidence.stat().st_size + 1}
                    ),
                ),
                (
                    "lexical escape",
                    lambda value: value["payload"]["evidence"][0].update(
                        {"path": "../outside.txt"}
                    ),
                ),
                (
                    "symlink escape",
                    lambda value: value["payload"].update(
                        {"evidence": [outside_reference]}
                    ),
                ),
            )
            for label, mutate in mutations:
                with self.subTest(label=label):
                    candidate = artifact_candidate(
                        expectation,
                        outcome="confirmed",
                        payload=deepcopy(base_payload),
                    )
                    mutate(candidate)
                    decision = registry.validate_candidate(
                        candidate,
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertFalse(decision.accepted)
                    self.assertTrue(decision.errors)

    def test_review_outcome_is_coherent_with_blocking_findings(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            expectation = artifact_expectation(
                Path(temporary), schema="review@1.0", artifact_type="review"
            )
            cases = (
                ("passed", [review_finding("warning")], True),
                ("passed", [review_finding("note")], True),
                ("changes_required", [review_finding("blocking")], True),
                ("passed", [review_finding("blocking")], False),
                ("changes_required", [], False),
            )
            for outcome, findings, accepted in cases:
                with self.subTest(outcome=outcome, findings=findings):
                    decision = registry.validate_candidate(
                        artifact_candidate(
                            expectation,
                            outcome=outcome,
                            payload={
                                "reviewed_fingerprint": "fp:1",
                                "findings": findings,
                            },
                        ),
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertEqual(decision.accepted, accepted, decision.errors)

    def test_test_outcome_is_coherent_with_failures_and_flake_rerun(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            expectation = artifact_expectation(
                run_root, schema="test@1.0", artifact_type="test"
            )
            base = valid_artifacts(evidence)[3][3]
            failure = {
                "id": "failure:1",
                "classification": "code",
                "test": "unit",
                "summary": "assertion failed",
                "evidence": [],
            }
            cases = (
                ("passed", base, True),
                (
                    "code_failure",
                    {
                        **base,
                        "counts": {
                            "passed": 0,
                            "failed": 1,
                            "skipped": 0,
                            "retried": 0,
                        },
                        "failures": [failure],
                    },
                    True,
                ),
                (
                    "environment_failure",
                    {
                        **base,
                        "counts": {
                            "passed": 0,
                            "failed": 1,
                            "skipped": 0,
                            "retried": 0,
                        },
                        "failures": [
                            {**failure, "classification": "environment"}
                        ],
                    },
                    True,
                ),
                (
                    "flaky",
                    {
                        **base,
                        "counts": {
                            "passed": 0,
                            "failed": 1,
                            "skipped": 0,
                            "retried": 1,
                        },
                        "failures": [{**failure, "classification": "flaky"}],
                        "flake_rerun": "failed again on the required rerun",
                    },
                    True,
                ),
                ("code_failure", base, False),
                (
                    "passed",
                    {
                        **base,
                        "counts": {
                            "passed": 0,
                            "failed": 0,
                            "skipped": 0,
                            "retried": 0,
                        },
                    },
                    False,
                ),
                (
                    "flaky",
                    {
                        **base,
                        "counts": {
                            "passed": 0,
                            "failed": 1,
                            "skipped": 0,
                            "retried": 1,
                        },
                        "failures": [{**failure, "classification": "flaky"}],
                        "flake_rerun": None,
                    },
                    False,
                ),
            )
            for outcome, payload, accepted in cases:
                with self.subTest(outcome=outcome, accepted=accepted):
                    decision = registry.validate_candidate(
                        artifact_candidate(
                            expectation,
                            outcome=outcome,
                            payload=deepcopy(payload),
                        ),
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertEqual(decision.accepted, accepted, decision.errors)

    def test_typed_artifact_references_cannot_cross_roles(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            records = valid_artifacts(evidence)
            cases: list[tuple[str, str, dict[str, object]]] = []

            commit = deepcopy(records[4][3])
            commit["review_artifact"]["artifact_type"] = "test"
            cases.append(("commit@1.0", "commit", commit))

            repair = deepcopy(records[5][3])
            repair["source_bundle"]["artifact_type"] = "review"
            cases.append(("repair-change@1.0", "repair-change", repair))

            feedback = deepcopy(records[6][3])
            feedback["review_artifact"]["artifact_type"] = "banana"
            reseal_feedback_bundle(feedback)
            cases.append(("feedback-bundle@1.0", "feedback-bundle", feedback))

            result = deepcopy(records[7][3])
            result["commit_artifact"]["artifact_type"] = "test"
            cases.append(("bug-result@1.0", "bug-result", result))

            outcomes = {
                "commit": "approved",
                "repair-change": "implemented",
                "feedback-bundle": "repair_required",
                "bug-result": "succeeded",
            }
            for schema, artifact_type, payload in cases:
                with self.subTest(schema=schema):
                    expectation = artifact_expectation(
                        run_root, schema=schema, artifact_type=artifact_type
                    )
                    decision = registry.validate_candidate(
                        artifact_candidate(
                            expectation,
                            outcome=outcomes[artifact_type],
                            payload=payload,
                        ),
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertFalse(decision.accepted)

    def test_feedback_bundle_closes_normalized_sources_order_and_digest(self) -> None:
        registry = ArtifactRegistry.bug()
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            expectation = artifact_expectation(
                run_root,
                schema="feedback-bundle@1.0",
                artifact_type="feedback-bundle",
            )
            base = valid_artifacts(evidence)[6][3]
            second = feedback_item_record(
                kind="test",
                category="correctness",
                item_path="tests/test_example.py",
                locator="case:boundary",
                text="The boundary case fails.",
                source_artifact=base["test_artifact"],
                original_item_id="failure:1",
            )
            two_items = deepcopy(base)
            two_items["required"].append(second)
            reseal_feedback_bundle(two_items)
            reversed_items = deepcopy(two_items)
            reversed_items["required"].reverse()
            reseal_feedback_bundle(reversed_items)
            exhausted_cycle = deepcopy(base)
            exhausted_cycle["repair_cycle"] = 3
            reseal_feedback_bundle(exhausted_cycle)
            mutations = (
                (base, True),
                (two_items, True),
                (
                    {
                        **deepcopy(base),
                        "bundle_digest": str(Sha256Digest.from_bytes(b"wrong")),
                    },
                    False,
                ),
                (reversed_items, False),
                (exhausted_cycle, False),
            )
            for payload, accepted in mutations:
                with self.subTest(accepted=accepted, payload=payload):
                    decision = registry.validate_candidate(
                        artifact_candidate(
                            expectation,
                            outcome="repair_required",
                            payload=deepcopy(payload),
                        ),
                        expectation=expectation,
                        format_repairs_used=0,
                    )
                    self.assertEqual(decision.accepted, accepted, decision.errors)


def artifact_expectation(
    run_root: Path, *, schema: str, artifact_type: str
) -> ArtifactExpectation:
    subject_value = {
        "base_commit": "a" * 40,
        "change_fingerprint": None if artifact_type == "analysis" else "fp:1",
    }
    return ArtifactExpectation(
        schema_identity=schema,
        artifact_type=artifact_type,
        run_id="run-0001",
        workflow_name="bug-fix",
        workflow_version="1",
        stage="analysis" if artifact_type == "analysis" else "fix",
        attempt=1,
        input_set_schema="input-set@1",
        input_set_digest=Sha256Digest.from_bytes(b"input-set"),
        upstream_artifacts=(),
        subject_schema="bug-candidate@1",
        subject_value=subject_value,
        subject_digest=canonical_sha256(subject_value),
        run_root=run_root,
    )


def artifact_candidate(
    expectation: ArtifactExpectation, *, outcome: str, payload: dict[str, object]
) -> dict[str, object]:
    return {
        "envelope_version": "1",
        "schema_version": expectation.schema_identity.split("@", 1)[1],
        "artifact_type": expectation.artifact_type,
        "run_id": expectation.run_id,
        "workflow": {
            "name": expectation.workflow_name,
            "version": expectation.workflow_version,
        },
        "stage": expectation.stage,
        "attempt": expectation.attempt,
        "context": {
            "input_set": {
                "schema": expectation.input_set_schema,
                "sha256": str(expectation.input_set_digest),
            },
            "upstream_artifacts": [],
        },
        "subject": {
            "schema": expectation.subject_schema,
            "sha256": str(expectation.subject_digest),
            "value": dict(expectation.subject_value),
        },
        "outcome": outcome,
        "payload": payload,
    }


def valid_artifacts(
    evidence_path: Path,
) -> tuple[tuple[str, str, str, dict[str, object]], ...]:
    evidence = {
        "path": "evidence/proof.txt",
        "bytes": evidence_path.stat().st_size,
        "sha256": str(Sha256Digest.from_bytes(evidence_path.read_bytes())),
        "media_type": "text/plain",
    }
    artifact_ref = {
        "artifact_type": "review",
        "path": "stages/review/attempts/1/artifacts/review.json",
        "sha256": str(Sha256Digest.from_bytes(b"review")),
    }
    feedback_item = feedback_item_record(
        kind="review",
        category="correctness",
        item_path="src/example.py",
        locator="line:10",
        text="The boundary needs explicit validation.",
        source_artifact=artifact_ref,
        original_item_id="finding:blocking-1",
    )
    feedback_payload: dict[str, object] = {
        "repair_cycle": 1,
        "cohort_digest": str(Sha256Digest.from_bytes(b"cohort")),
        "candidate_fingerprint": "fp:1",
        "review_artifact": artifact_ref,
        "test_artifact": {**artifact_ref, "artifact_type": "test"},
        "required": [feedback_item],
        "advisory": [],
    }
    feedback_payload["bundle_digest"] = str(
        canonical_sha256(
            {"schema": "feedback-bundle-content@1", **feedback_payload}
        )
    )
    return (
        (
            "analysis@1.0",
            "analysis",
            "confirmed",
            {
                "root_cause": "A validated boundary was missing.",
                "locations": ["src/example.py:10"],
                "investigation": "Reproduced with the focused test.",
                "evidence": [evidence],
                "affected_scope": ["src/example.py"],
                "repair_plan": ["Validate the boundary."],
                "risks": [],
                "unknowns": [],
                "confidence": "high",
            },
        ),
        (
            "change@1.0",
            "change",
            "implemented",
            {
                "summary": "Added validation.",
                "changed_files": ["src/example.py"],
                "plan_links": ["Validate the boundary."],
                "tests_changed": ["tests/test_example.py"],
                "test_results": ["focused test passed"],
                "deviations": [],
                "residual_issues": [],
            },
        ),
        (
            "review@1.0",
            "review",
            "passed",
            {"reviewed_fingerprint": "fp:1", "findings": []},
        ),
        (
            "test@1.0",
            "test",
            "passed",
            {
                "tested_fingerprint": "fp:1",
                "commands": ["python -m unittest"],
                "required_tests": ["unit"],
                "counts": {"passed": 1, "failed": 0, "skipped": 0, "retried": 0},
                "failures": [],
                "output": "all required tests passed",
                "evidence": [evidence],
                "environment": {"python": "3.12"},
                "flake_rerun": None,
            },
        ),
        (
            "commit@1.0",
            "commit",
            "approved",
            {
                "base_head": "a" * 40,
                "subject": "fix: validate boundary",
                "exact_paths": ["src/example.py"],
                "candidate_fingerprint": "fp:1",
                "workspace_state": "approved candidate unchanged",
                "review_artifact": artifact_ref,
                "test_artifact": {**artifact_ref, "artifact_type": "test"},
            },
        ),
        (
            "repair-change@1.0",
            "repair-change",
            "implemented",
            {
                "source_bundle": {
                    **artifact_ref,
                    "artifact_type": "feedback-bundle",
                },
                "source_fingerprint": "fp:1",
                "new_fingerprint": "fp:2",
                "changed_files": ["src/example.py"],
                "dispositions": [
                    {
                        "item_id": "item:1",
                        "status": "fixed",
                        "changed_paths": ["src/example.py"],
                        "explanation": "Handled the edge case.",
                        "verification": ["focused test passed"],
                    }
                ],
            },
        ),
        (
            "feedback-bundle@1.0",
            "feedback-bundle",
            "repair_required",
            feedback_payload,
        ),
        (
            "bug-result@1.0",
            "bug-result",
            "succeeded",
            {
                "final_fingerprint": "fp:1",
                "analysis_artifact": {**artifact_ref, "artifact_type": "analysis"},
                "change_artifact": {**artifact_ref, "artifact_type": "change"},
                "review_artifact": artifact_ref,
                "test_artifact": {**artifact_ref, "artifact_type": "test"},
                "commit_artifact": {**artifact_ref, "artifact_type": "commit"},
                "warnings": [],
            },
        ),
    )


def review_finding(severity: str) -> dict[str, object]:
    return {
        "id": f"finding:{severity}",
        "severity": severity,
        "category": "correctness",
        "file": "src/example.py",
        "line": 10,
        "problem": "The boundary needs explicit validation.",
        "failure_scenario": "Invalid input crosses the boundary.",
        "evidence": [],
        "suggested_repair": "Validate before use.",
    }


def feedback_item_record(
    *,
    kind: str,
    category: str,
    item_path: str | None,
    locator: str | None,
    text: str,
    source_artifact: dict[str, object],
    original_item_id: str,
) -> dict[str, object]:
    normalized = {
        "schema": "feedback-item@1",
        "kind": kind,
        "category": category,
        "path": item_path,
        "locator": locator,
        "text": text,
        "evidence_digests": [],
    }
    return {
        "item_id": str(canonical_sha256(normalized)),
        "kind": kind,
        "category": category,
        "path": item_path,
        "locator": locator,
        "text": text,
        "evidence": [],
        "sources": [
            {
                "artifact": source_artifact,
                "original_item_id": original_item_id,
            }
        ],
    }


def reseal_feedback_bundle(payload: dict[str, object]) -> None:
    content = deepcopy(payload)
    content.pop("bundle_digest", None)
    payload["bundle_digest"] = str(
        canonical_sha256({"schema": "feedback-bundle-content@1", **content})
    )


if __name__ == "__main__":
    unittest.main()
