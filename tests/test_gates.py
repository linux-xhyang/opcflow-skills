from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
import unittest

from herdr_flow.artifacts import (
    ArtifactDecision,
    ArtifactRegistry,
    ArtifactValidationIssue,
)
from herdr_flow.gates import GateCounters, GateError, GateEvaluator
from tests.test_artifacts import (
    artifact_candidate,
    artifact_expectation,
    valid_artifacts,
)


class GateEvaluatorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.evaluator = GateEvaluator.bug()

    def test_analysis_and_change_truth_tables(self) -> None:
        analysis_cases = (
            ("confirmed", "ready_for_fix", None),
            (
                "insufficient_evidence",
                "human_required",
                "analysis_insufficient_evidence",
            ),
            ("not_reproduced", "human_required", "analysis_not_reproduced"),
            ("high_risk", "human_required", "analysis_high_risk"),
        )
        for outcome, result, reason in analysis_cases:
            with self.subTest(gate="analysis@1", outcome=outcome):
                decision = self.evaluator.evaluate(
                    "analysis@1",
                    artifacts={
                        "analysis": accepted(
                            "analysis", outcome, analysis_payload()
                        )
                    },
                    facts={},
                    counters=GateCounters(),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

        change_cases = (
            ("implemented", change_facts(), "ready_for_validation", None),
            ("blocked", change_facts(), "human_required", "developer_blocked"),
            (
                "implemented",
                {**change_facts(), "reported_files_match": False},
                "human_required",
                "workspace_conflict",
            ),
        )
        for outcome, facts, result, reason in change_cases:
            with self.subTest(gate="change@1", outcome=outcome, reason=reason):
                decision = self.evaluator.evaluate(
                    "change@1",
                    artifacts={"change": accepted("change", outcome, {})},
                    facts=facts,
                    counters=GateCounters(),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

    def test_review_truth_table_is_fingerprint_bound(self) -> None:
        cases = (
            ("passed", [], "fp:1", "passed", None),
            (
                "changes_required",
                [finding("blocking")],
                "fp:1",
                "repair_required",
                None,
            ),
            ("passed", [finding("blocking")], "fp:1", "repair_required", None),
            ("blocked", [], "fp:1", "human_required", "review_blocked"),
            (
                "passed",
                [],
                "fp:other",
                "human_required",
                "review_fingerprint_mismatch",
            ),
        )
        for outcome, findings, reviewed, result, reason in cases:
            with self.subTest(outcome=outcome, reviewed=reviewed, reason=reason):
                decision = self.evaluator.evaluate(
                    "review@1",
                    artifacts={
                        "review": accepted(
                            "review",
                            outcome,
                            {
                                "reviewed_fingerprint": reviewed,
                                "findings": findings,
                            },
                        )
                    },
                    facts={"candidate_fingerprint": "fp:1"},
                    counters=GateCounters(),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

    def test_test_truth_table_keeps_environment_retry_separate(self) -> None:
        cases = (
            ("passed", 0, "fp:1", counts(), "passed", None),
            ("code_failure", 0, "fp:1", counts(failed=1), "repair_required", None),
            ("environment_failure", 0, "fp:1", counts(failed=1), "retry_test", None),
            (
                "environment_failure",
                1,
                "fp:1",
                counts(failed=1),
                "human_required",
                "test_environment_exhausted",
            ),
            ("flaky", 0, "fp:1", counts(retried=1), "human_required", "test_flaky"),
            ("blocked", 0, "fp:1", counts(), "human_required", "test_blocked"),
            (
                "passed",
                0,
                "fp:other",
                counts(),
                "human_required",
                "test_fingerprint_mismatch",
            ),
        )
        for outcome, retries, tested, result_counts, result, reason in cases:
            with self.subTest(outcome=outcome, retries=retries, reason=reason):
                decision = self.evaluator.evaluate(
                    "test@1",
                    artifacts={
                        "test": accepted(
                            "test",
                            outcome,
                            {
                                "tested_fingerprint": tested,
                                "counts": result_counts,
                            },
                        )
                    },
                    facts={"candidate_fingerprint": "fp:1"},
                    counters=GateCounters(environment_retry=retries),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

    def test_commit_requires_all_independently_verified_facts(self) -> None:
        passing = commit_facts()
        cases = (
            ("committed", passing, "run_succeeded", None),
            ("blocked", passing, "human_required", "commit_blocked"),
            (
                "committed",
                {**passing, "head_matches": False},
                "human_required",
                "commit_mismatch",
            ),
        )
        for outcome, facts, result, reason in cases:
            with self.subTest(outcome=outcome, reason=reason):
                decision = self.evaluator.evaluate(
                    "commit@1",
                    artifacts={"commit": accepted("commit", outcome, {})},
                    facts=facts,
                    counters=GateCounters(),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

    def test_validation_join_table_and_repair_budget(self) -> None:
        cases = (
            ("passed", "passed", 0, 0, "ready_for_commit", None),
            ("changes_required", "passed", 0, 0, "repair_required", None),
            ("passed", "code_failure", 0, 0, "repair_required", None),
            ("changes_required", "environment_failure", 0, 0, "retry_test", None),
            (
                "passed",
                "environment_failure",
                1,
                0,
                "human_required",
                "test_environment_exhausted",
            ),
            ("passed", "flaky", 0, 0, "human_required", "test_flaky"),
            ("blocked", "passed", 0, 0, "human_required", "review_blocked"),
            (
                "changes_required",
                "code_failure",
                0,
                2,
                "human_required",
                "repair_budget_exhausted",
            ),
        )
        for review, test, environment_retry, repair_cycle, result, reason in cases:
            with self.subTest(review=review, test=test, reason=reason):
                decision = self.evaluator.evaluate(
                    "validation-join@1",
                    artifacts={
                        "review": accepted(
                            "review",
                            review,
                            {
                                "reviewed_fingerprint": "fp:1",
                                "findings": (
                                    [finding("blocking")]
                                    if review == "changes_required"
                                    else []
                                ),
                            },
                        ),
                        "test": accepted(
                            "test",
                            test,
                            {"tested_fingerprint": "fp:1", "counts": counts()},
                        ),
                    },
                    facts={"candidate_fingerprint": "fp:1"},
                    counters=GateCounters(
                        environment_retry=environment_retry,
                        repair_cycle=repair_cycle,
                    ),
                )
                self.assertEqual((decision.result, decision.reason_code), (result, reason))

    def test_rejected_artifact_and_runtime_prose_cannot_drive_a_gate(self) -> None:
        rejected = ArtifactDecision(
            accepted=False,
            action="request_format_repair",
            reason_code="artifact_invalid",
            errors=(ArtifactValidationIssue("invalid", "$", "invalid"),),
            artifact=None,
            format_repairs_used=0,
        )
        with self.assertRaises(GateError):
            self.evaluator.evaluate(
                "analysis@1",
                artifacts={"analysis": rejected},
                facts={},
                counters=GateCounters(),
            )
        with self.assertRaises(GateError):
            self.evaluator.evaluate(
                "analysis@1",
                artifacts={"analysis": accepted("analysis", "confirmed", analysis_payload())},
                facts={"terminal_status": "completed", "chat": "looks good"},
                counters=GateCounters(),
            )

    def test_registry_accepted_artifact_drives_gate_without_runtime_inference(self) -> None:
        with TemporaryDirectory() as temporary:
            run_root = Path(temporary)
            evidence = run_root / "evidence" / "proof.txt"
            evidence.parent.mkdir()
            evidence.write_bytes(b"verified evidence\n")
            expectation = artifact_expectation(
                run_root, schema="analysis@1.0", artifact_type="analysis"
            )
            candidate = artifact_candidate(
                expectation,
                outcome="confirmed",
                payload=valid_artifacts(evidence)[0][3],
            )
            accepted_decision = ArtifactRegistry.bug().validate_candidate(
                candidate,
                expectation=expectation,
                format_repairs_used=0,
            )

            gate = self.evaluator.evaluate(
                "analysis@1",
                artifacts={"analysis": accepted_decision},
                facts={},
                counters=GateCounters(),
            )

            self.assertEqual((gate.result, gate.reason_code), ("ready_for_fix", None))
def accepted(
    artifact_type: str, outcome: str, payload: dict[str, object]
) -> ArtifactDecision:
    artifact = MappingProxyType(
        {
            "artifact_type": artifact_type,
            "outcome": outcome,
            "subject": MappingProxyType(
                {
                    "value": MappingProxyType(
                        {"base_commit": "a" * 40, "change_fingerprint": "fp:1"}
                    )
                }
            ),
            "payload": payload,
        }
    )
    return ArtifactDecision(
        accepted=True,
        action="accept",
        reason_code=None,
        errors=(),
        artifact=artifact,
        format_repairs_used=0,
    )


def analysis_payload() -> dict[str, object]:
    return {
        "locations": ["src/example.py:10"],
        "evidence": [{"path": "evidence/proof.txt"}],
        "affected_scope": ["src/example.py"],
        "repair_plan": ["Validate the boundary."],
    }


def change_facts() -> dict[str, bool]:
    return {
        "actual_diff_nonempty": True,
        "reported_files_match": True,
        "workspace_safe": True,
        "fingerprint_matches_subject": True,
    }


def finding(severity: str) -> dict[str, str]:
    return {"severity": severity}


def counts(
    *, passed: int = 1, failed: int = 0, skipped: int = 0, retried: int = 0
) -> dict[str, int]:
    return {
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "retried": retried,
    }


def commit_facts() -> dict[str, bool]:
    return {
        "commit_exists": True,
        "head_matches": True,
        "parent_matches": True,
        "files_match": True,
        "fingerprint_matches": True,
        "approvals_match": True,
        "no_blocking_findings": True,
        "workspace_clean": True,
    }


if __name__ == "__main__":
    unittest.main()
