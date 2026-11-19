from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .artifacts import ArtifactDecision


@dataclass(frozen=True, slots=True)
class GateContract:
    artifact_schema: str | None
    results: frozenset[str]


BUG_GATE_CONTRACTS: Mapping[str, GateContract] = MappingProxyType(
    {
        "analysis@1": GateContract(
            "analysis@1.0", frozenset({"ready_for_fix", "human_required"})
        ),
        "change@1": GateContract(
            "change@1.0",
            frozenset({"ready_for_validation", "human_required"}),
        ),
        "review@1": GateContract(
            "review@1.0",
            frozenset({"passed", "repair_required", "human_required"}),
        ),
        "test@1": GateContract(
            "test@1.0",
            frozenset(
                {"passed", "repair_required", "retry_test", "human_required"}
            ),
        ),
        "commit@1": GateContract(
            "commit@1.0", frozenset({"run_succeeded", "human_required"})
        ),
        "validation-join@1": GateContract(
            None,
            frozenset(
                {
                    "ready_for_commit",
                    "repair_required",
                    "retry_test",
                    "human_required",
                }
            ),
        ),
    }
)
BUG_GATE_IDS = frozenset(BUG_GATE_CONTRACTS)


class GateError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class GateCounters:
    format_repair: int = 0
    environment_retry: int = 0
    repair_cycle: int = 0

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("format_repair", self.format_repair, 1),
            ("environment_retry", self.environment_retry, 1),
            ("repair_cycle", self.repair_cycle, 2),
        ):
            if type(value) is not int or not 0 <= value <= maximum:
                raise GateError(
                    "gate_counter_invalid",
                    f"{name} must be an integer between 0 and {maximum}",
                )


@dataclass(frozen=True, slots=True)
class GateDecision:
    gate: str
    result: str
    reason_code: str | None


class GateEvaluator:
    @classmethod
    def bug(cls) -> "GateEvaluator":
        return cls()

    def evaluate(
        self,
        gate: str,
        *,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> GateDecision:
        if gate not in BUG_GATE_IDS:
            raise GateError("gate_unknown", f"unsupported Gate: {gate}")
        if not isinstance(artifacts, Mapping) or not isinstance(facts, Mapping):
            raise GateError(
                "gate_input_invalid", "Gate artifacts and facts must be mappings"
            )
        if not isinstance(counters, GateCounters):
            raise GateError(
                "gate_input_invalid", "Gate counters must be a frozen GateCounters"
            )
        dispatch = {
            "analysis@1": self._analysis,
            "change@1": self._change,
            "review@1": self._review,
            "test@1": self._test,
            "commit@1": self._commit,
            "validation-join@1": self._validation_join,
        }
        result, reason_code = dispatch[gate](artifacts, facts, counters)
        return GateDecision(gate=gate, result=result, reason_code=reason_code)

    def _analysis(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        del counters
        _exact_keys(facts, set(), "analysis facts")
        artifact = _one_artifact(artifacts, "analysis")
        outcome = _outcome(artifact)
        if outcome == "confirmed":
            payload = _payload(artifact)
            for field in ("locations", "evidence", "affected_scope", "repair_plan"):
                value = payload.get(field)
                if not isinstance(value, (list, tuple)) or not value:
                    raise GateError(
                        "gate_artifact_invalid",
                        f"accepted Analysis Artifact lacks required {field}",
                    )
            return "ready_for_fix", None
        reasons = {
            "insufficient_evidence": "analysis_insufficient_evidence",
            "not_reproduced": "analysis_not_reproduced",
            "high_risk": "analysis_high_risk",
        }
        if outcome not in reasons:
            raise GateError(
                "gate_artifact_invalid", f"invalid Analysis outcome: {outcome}"
            )
        return "human_required", reasons[outcome]

    def _change(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        del counters
        expected = {
            "actual_diff_nonempty",
            "reported_files_match",
            "workspace_safe",
            "fingerprint_matches_subject",
        }
        _boolean_facts(facts, expected, "Change")
        artifact = _one_artifact(artifacts, "change")
        outcome = _outcome(artifact)
        if outcome == "blocked":
            return "human_required", "developer_blocked"
        if outcome != "implemented":
            raise GateError(
                "gate_artifact_invalid", f"invalid Change outcome: {outcome}"
            )
        if not all(facts[field] for field in expected):
            return "human_required", "workspace_conflict"
        return "ready_for_validation", None

    def _review(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        del counters
        candidate = _fingerprint_fact(facts, "Review")
        artifact = _one_artifact(artifacts, "review")
        payload = _payload(artifact)
        reviewed = payload.get("reviewed_fingerprint")
        subject = _subject_fingerprint(artifact)
        if reviewed != candidate or subject != candidate:
            return "human_required", "review_fingerprint_mismatch"
        outcome = _outcome(artifact)
        if outcome == "blocked":
            return "human_required", "review_blocked"
        if outcome not in {"passed", "changes_required"}:
            raise GateError(
                "gate_artifact_invalid", f"invalid Review outcome: {outcome}"
            )
        if outcome == "changes_required" or _has_blocking_findings(payload):
            return "repair_required", None
        return "passed", None

    def _test(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        candidate = _fingerprint_fact(facts, "Test")
        artifact = _one_artifact(artifacts, "test")
        payload = _payload(artifact)
        tested = payload.get("tested_fingerprint")
        subject = _subject_fingerprint(artifact)
        if tested != candidate or subject != candidate:
            return "human_required", "test_fingerprint_mismatch"
        outcome = _outcome(artifact)
        if outcome == "passed":
            counts = _test_counts(payload)
            if counts["failed"] != 0 or counts["passed"] < 1:
                return "human_required", "test_blocked"
            return "passed", None
        if outcome == "code_failure":
            return "repair_required", None
        if outcome == "environment_failure":
            if counters.environment_retry == 0:
                return "retry_test", None
            return "human_required", "test_environment_exhausted"
        if outcome == "flaky":
            return "human_required", "test_flaky"
        if outcome == "blocked":
            return "human_required", "test_blocked"
        raise GateError("gate_artifact_invalid", f"invalid Test outcome: {outcome}")

    def _commit(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        del counters
        expected = {
            "commit_exists",
            "head_matches",
            "parent_matches",
            "files_match",
            "fingerprint_matches",
            "approvals_match",
            "no_blocking_findings",
            "workspace_clean",
        }
        _boolean_facts(facts, expected, "Commit")
        artifact = _one_artifact(artifacts, "commit")
        outcome = _outcome(artifact)
        if outcome == "blocked":
            return "human_required", "commit_blocked"
        if outcome != "committed":
            raise GateError(
                "gate_artifact_invalid", f"invalid Commit outcome: {outcome}"
            )
        if not all(facts[field] for field in expected):
            return "human_required", "commit_mismatch"
        return "run_succeeded", None

    def _validation_join(
        self,
        artifacts: Mapping[str, ArtifactDecision],
        facts: Mapping[str, Any],
        counters: GateCounters,
    ) -> tuple[str, str | None]:
        candidate = _fingerprint_fact(facts, "Validation join")
        _exact_keys(artifacts, {"review", "test"}, "Validation join artifacts")
        review = _accepted_artifact(artifacts["review"], "review")
        test = _accepted_artifact(artifacts["test"], "test")
        review_payload = _payload(review)
        test_payload = _payload(test)
        if (
            review_payload.get("reviewed_fingerprint") != candidate
            or _subject_fingerprint(review) != candidate
        ):
            return "human_required", "review_fingerprint_mismatch"
        if (
            test_payload.get("tested_fingerprint") != candidate
            or _subject_fingerprint(test) != candidate
        ):
            return "human_required", "test_fingerprint_mismatch"

        review_outcome = _outcome(review)
        test_outcome = _outcome(test)
        if review_outcome == "blocked":
            return "human_required", "review_blocked"
        if test_outcome == "flaky":
            return "human_required", "test_flaky"
        if test_outcome == "blocked":
            return "human_required", "test_blocked"
        if test_outcome == "environment_failure":
            if counters.environment_retry == 0:
                return "retry_test", None
            return "human_required", "test_environment_exhausted"

        review_requires_repair = review_outcome == "changes_required" or (
            review_outcome == "passed" and _has_blocking_findings(review_payload)
        )
        test_requires_repair = test_outcome == "code_failure"
        if review_requires_repair or test_requires_repair:
            if counters.repair_cycle >= 2:
                return "human_required", "repair_budget_exhausted"
            return "repair_required", None
        if review_outcome == "passed" and test_outcome == "passed":
            counts = _test_counts(test_payload)
            if counts["failed"] == 0 and counts["passed"] >= 1:
                return "ready_for_commit", None
        raise GateError(
            "gate_artifact_invalid",
            "Review/Test outcomes do not form a supported Validation join state",
        )


def _one_artifact(
    artifacts: Mapping[str, ArtifactDecision], artifact_type: str
) -> Mapping[str, Any]:
    _exact_keys(artifacts, {artifact_type}, f"{artifact_type} Gate artifacts")
    return _accepted_artifact(artifacts[artifact_type], artifact_type)


def _accepted_artifact(
    decision: ArtifactDecision, artifact_type: str
) -> Mapping[str, Any]:
    if (
        not isinstance(decision, ArtifactDecision)
        or not decision.accepted
        or decision.action != "accept"
        or decision.reason_code is not None
        or decision.errors
        or not isinstance(decision.artifact, Mapping)
    ):
        raise GateError(
            "gate_artifact_unaccepted",
            f"{artifact_type} Gate requires an accepted Artifact decision",
        )
    if decision.artifact.get("artifact_type") != artifact_type:
        raise GateError(
            "gate_artifact_invalid",
            f"Gate expected {artifact_type} Artifact",
        )
    return decision.artifact


def _outcome(artifact: Mapping[str, Any]) -> str:
    outcome = artifact.get("outcome")
    if not isinstance(outcome, str) or not outcome:
        raise GateError("gate_artifact_invalid", "Artifact outcome is invalid")
    return outcome


def _payload(artifact: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = artifact.get("payload")
    if not isinstance(payload, Mapping):
        raise GateError("gate_artifact_invalid", "Artifact payload is invalid")
    return payload


def _subject_fingerprint(artifact: Mapping[str, Any]) -> str | None:
    subject = artifact.get("subject")
    if not isinstance(subject, Mapping):
        raise GateError("gate_artifact_invalid", "Artifact subject is missing")
    value = subject.get("value")
    if not isinstance(value, Mapping):
        raise GateError("gate_artifact_invalid", "Artifact subject value is missing")
    fingerprint = value.get("change_fingerprint")
    if fingerprint is not None and not isinstance(fingerprint, str):
        raise GateError(
            "gate_artifact_invalid", "Artifact subject fingerprint is invalid"
        )
    return fingerprint


def _has_blocking_findings(payload: Mapping[str, Any]) -> bool:
    findings = payload.get("findings")
    if not isinstance(findings, (list, tuple)):
        raise GateError("gate_artifact_invalid", "Review findings are invalid")
    for finding in findings:
        if not isinstance(finding, Mapping):
            raise GateError("gate_artifact_invalid", "Review Finding is invalid")
        severity = finding.get("severity")
        if severity not in {"blocking", "warning", "note"}:
            raise GateError(
                "gate_artifact_invalid", "Review Finding severity is invalid"
            )
        if severity == "blocking":
            return True
    return False


def _test_counts(payload: Mapping[str, Any]) -> Mapping[str, int]:
    counts = payload.get("counts")
    if not isinstance(counts, Mapping):
        raise GateError("gate_artifact_invalid", "Test counts are missing")
    _exact_keys(counts, {"passed", "failed", "skipped", "retried"}, "Test counts")
    for name, value in counts.items():
        if type(value) is not int or value < 0:
            raise GateError(
                "gate_artifact_invalid", f"Test count {name} is invalid"
            )
    return counts


def _fingerprint_fact(facts: Mapping[str, Any], context: str) -> str:
    _exact_keys(facts, {"candidate_fingerprint"}, f"{context} facts")
    fingerprint = facts["candidate_fingerprint"]
    if not isinstance(fingerprint, str) or not fingerprint:
        raise GateError(
            "gate_fact_invalid", f"{context} candidate fingerprint is invalid"
        )
    return fingerprint


def _boolean_facts(
    facts: Mapping[str, Any], expected: set[str], context: str
) -> None:
    _exact_keys(facts, expected, f"{context} facts")
    for name, value in facts.items():
        if type(value) is not bool:
            raise GateError(
                "gate_fact_invalid", f"{context} fact {name} must be boolean"
            )


def _exact_keys(value: Mapping[str, Any], expected: set[str], context: str) -> None:
    if not isinstance(value, Mapping) or not all(
        isinstance(key, str) for key in value
    ):
        raise GateError("gate_input_invalid", f"{context} must be a string mapping")
    unknown = set(value) - expected
    missing = expected - set(value)
    if unknown:
        raise GateError(
            "gate_fact_unknown",
            f"{context} contains unknown fields: {', '.join(sorted(unknown))}",
        )
    if missing:
        raise GateError(
            "gate_fact_missing",
            f"{context} is missing fields: {', '.join(sorted(missing))}",
        )
