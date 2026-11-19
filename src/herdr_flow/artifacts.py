from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import re
import stat
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .digests import Sha256Digest, canonical_sha256


_ENVELOPE_VERSION = "1"
_GIT_SHA = re.compile(r"[0-9a-f]{40,64}\Z")


class ArtifactError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ArtifactExpectation:
    schema_identity: str
    artifact_type: str
    run_id: str
    workflow_name: str
    workflow_version: str
    stage: str
    attempt: int
    input_set_schema: str
    input_set_digest: Sha256Digest
    upstream_artifacts: tuple[Mapping[str, Any], ...]
    subject_schema: str
    subject_value: Mapping[str, Any]
    subject_digest: Sha256Digest
    run_root: Path

    def __post_init__(self) -> None:
        for label, value in (
            ("schema identity", self.schema_identity),
            ("artifact type", self.artifact_type),
            ("Run ID", self.run_id),
            ("workflow name", self.workflow_name),
            ("workflow version", self.workflow_version),
            ("stage", self.stage),
            ("Input Set schema", self.input_set_schema),
            ("subject schema", self.subject_schema),
        ):
            if not isinstance(value, str) or not value:
                raise ArtifactError(
                    "artifact_expectation_invalid", f"{label} must be non-empty"
                )
        if type(self.attempt) is not int or self.attempt < 1:
            raise ArtifactError(
                "artifact_expectation_invalid", "attempt must be positive"
            )
        if not isinstance(self.input_set_digest, Sha256Digest) or not isinstance(
            self.subject_digest, Sha256Digest
        ):
            raise ArtifactError(
                "artifact_expectation_invalid", "expected digests must be SHA-256"
            )
        if canonical_sha256(dict(self.subject_value)) != self.subject_digest:
            raise ArtifactError(
                "artifact_expectation_invalid",
                "expected subject digest does not match its value",
            )
        object.__setattr__(self, "run_root", Path(self.run_root))
        object.__setattr__(
            self, "subject_value", _freeze_json(dict(self.subject_value))
        )
        object.__setattr__(
            self,
            "upstream_artifacts",
            tuple(_freeze_json(dict(reference)) for reference in self.upstream_artifacts),
        )


@dataclass(frozen=True, slots=True)
class ArtifactValidationIssue:
    code: str
    path: str
    message: str


@dataclass(frozen=True, slots=True)
class ArtifactDecision:
    accepted: bool
    action: str
    reason_code: str | None
    errors: tuple[ArtifactValidationIssue, ...]
    artifact: Mapping[str, Any] | None
    format_repairs_used: int


@dataclass(frozen=True, slots=True)
class _Schema:
    identity: str
    artifact_type: str
    outcomes: frozenset[str]
    validate_payload: Callable[[Any, Path, str], None]


class ArtifactRegistry:
    def __init__(
        self,
        schemas: tuple[_Schema, ...],
        *,
        subject_validators: Mapping[str, Callable[[Mapping[str, Any]], None]],
    ) -> None:
        identities = [schema.identity for schema in schemas]
        if len(set(identities)) != len(identities):
            raise ArtifactError(
                "artifact_registry_invalid", "artifact schema identities must be unique"
            )
        self._schemas = MappingProxyType(
            {schema.identity: schema for schema in schemas}
        )
        if not subject_validators or not all(
            isinstance(identity, str) and identity and callable(validator)
            for identity, validator in subject_validators.items()
        ):
            raise ArtifactError(
                "artifact_registry_invalid",
                "subject validators must be a non-empty versioned mapping",
            )
        self._subject_validators = MappingProxyType(dict(subject_validators))

    @classmethod
    def bug(cls) -> "ArtifactRegistry":
        return cls(
            (
                _Schema(
                    "analysis@1.0",
                    "analysis",
                    frozenset(
                        {
                            "confirmed",
                            "insufficient_evidence",
                            "not_reproduced",
                            "high_risk",
                        }
                    ),
                    _validate_analysis,
                ),
                _Schema(
                    "change@1.0",
                    "change",
                    frozenset({"implemented", "blocked"}),
                    _validate_change,
                ),
                _Schema(
                    "review@1.0",
                    "review",
                    frozenset({"passed", "changes_required", "blocked"}),
                    _validate_review,
                ),
                _Schema(
                    "test@1.0",
                    "test",
                    frozenset(
                        {
                            "passed",
                            "code_failure",
                            "environment_failure",
                            "flaky",
                            "blocked",
                        }
                    ),
                    _validate_test,
                ),
                _Schema(
                    "commit@1.0",
                    "commit",
                    frozenset({"committed", "blocked"}),
                    _validate_commit,
                ),
                _Schema(
                    "repair-change@1.0",
                    "repair-change",
                    frozenset({"implemented", "blocked"}),
                    _validate_repair_change,
                ),
                _Schema(
                    "feedback-bundle@1.0",
                    "feedback-bundle",
                    frozenset({"repair_required"}),
                    _validate_feedback_bundle,
                ),
                _Schema(
                    "bug-result@1.0",
                    "bug-result",
                    frozenset({"succeeded", "human_required", "cancelled"}),
                    _validate_bug_result,
                ),
            ),
            subject_validators={"bug-candidate@1": _validate_bug_subject},
        )

    @property
    def schema_identities(self) -> tuple[str, ...]:
        return tuple(self._schemas)

    def validate_candidate(
        self,
        candidate: Mapping[str, Any],
        *,
        expectation: ArtifactExpectation,
        format_repairs_used: int,
    ) -> ArtifactDecision:
        if type(format_repairs_used) is not int or format_repairs_used < 0:
            raise ArtifactError(
                "artifact_repair_counter_invalid",
                "format repair count must be a non-negative integer",
            )
        try:
            artifact = self._validate(candidate, expectation)
        except _CandidateInvalid as exc:
            exhausted = format_repairs_used >= 1
            return ArtifactDecision(
                accepted=False,
                action="human_required" if exhausted else "request_format_repair",
                reason_code=(
                    "artifact_invalid_after_repair" if exhausted else "artifact_invalid"
                ),
                errors=(
                    ArtifactValidationIssue(
                        code=exc.code, path=exc.path, message=str(exc)
                    ),
                ),
                artifact=None,
                format_repairs_used=format_repairs_used,
            )
        return ArtifactDecision(
            accepted=True,
            action="accept",
            reason_code=None,
            errors=(),
            artifact=_freeze_json(artifact),
            format_repairs_used=format_repairs_used,
        )

    def _validate(
        self, candidate: Mapping[str, Any], expectation: ArtifactExpectation
    ) -> dict[str, Any]:
        artifact = _object(candidate, "$")
        _exact(
            artifact,
            {
                "envelope_version",
                "schema_version",
                "artifact_type",
                "run_id",
                "workflow",
                "stage",
                "attempt",
                "context",
                "subject",
                "outcome",
                "payload",
            },
            "$",
        )
        schema = self._schemas.get(expectation.schema_identity)
        if schema is None:
            _invalid(
                "artifact_schema_unsupported",
                "$.schema_version",
                f"unsupported Artifact schema: {expectation.schema_identity}",
            )
        expected_version = expectation.schema_identity.split("@", 1)[1]
        _equal(artifact["envelope_version"], _ENVELOPE_VERSION, "$.envelope_version")
        _equal(artifact["schema_version"], expected_version, "$.schema_version")
        _equal(artifact["artifact_type"], schema.artifact_type, "$.artifact_type")
        _equal(artifact["artifact_type"], expectation.artifact_type, "$.artifact_type")
        _equal(artifact["run_id"], expectation.run_id, "$.run_id")
        _equal(artifact["stage"], expectation.stage, "$.stage")
        _equal(artifact["attempt"], expectation.attempt, "$.attempt")

        workflow = _object(artifact["workflow"], "$.workflow")
        _exact(workflow, {"name", "version"}, "$.workflow")
        _equal(workflow["name"], expectation.workflow_name, "$.workflow.name")
        _equal(
            workflow["version"], expectation.workflow_version, "$.workflow.version"
        )

        context = _object(artifact["context"], "$.context")
        _exact(context, {"input_set", "upstream_artifacts"}, "$.context")
        input_set = _object(context["input_set"], "$.context.input_set")
        _exact(input_set, {"schema", "sha256"}, "$.context.input_set")
        _equal(
            input_set["schema"],
            expectation.input_set_schema,
            "$.context.input_set.schema",
        )
        _equal(
            input_set["sha256"],
            str(expectation.input_set_digest),
            "$.context.input_set.sha256",
        )
        upstream = _array(
            context["upstream_artifacts"], "$.context.upstream_artifacts"
        )
        for index, reference in enumerate(upstream):
            _validate_artifact_reference(
                reference, f"$.context.upstream_artifacts[{index}]"
            )
        if upstream != [_thaw_json(item) for item in expectation.upstream_artifacts]:
            _invalid(
                "artifact_reference_mismatch",
                "$.context.upstream_artifacts",
                "upstream Artifact references do not match the frozen context",
            )

        subject = _object(artifact["subject"], "$.subject")
        _exact(subject, {"schema", "sha256", "value"}, "$.subject")
        _equal(subject["schema"], expectation.subject_schema, "$.subject.schema")
        subject_validator = self._subject_validators.get(expectation.subject_schema)
        if subject_validator is None:
            _invalid(
                "artifact_subject_schema_unsupported",
                "$.subject.schema",
                f"unsupported subject schema: {expectation.subject_schema}",
            )
        subject_value = _object(subject["value"], "$.subject.value")
        subject_validator(subject_value)
        expected_subject = _thaw_json(expectation.subject_value)
        if subject_value != expected_subject:
            _invalid(
                "artifact_subject_mismatch",
                "$.subject.value",
                "Artifact subject does not match the frozen candidate",
            )
        digest = canonical_sha256(subject_value)
        _equal(subject["sha256"], str(digest), "$.subject.sha256")
        _equal(
            subject["sha256"], str(expectation.subject_digest), "$.subject.sha256"
        )

        outcome = _string(artifact["outcome"], "$.outcome")
        if outcome not in schema.outcomes:
            _invalid(
                "artifact_outcome_invalid",
                "$.outcome",
                f"outcome is not valid for {schema.identity}: {outcome}",
            )
        schema.validate_payload(artifact["payload"], expectation.run_root, outcome)
        return dict(artifact)


class _CandidateInvalid(ValueError):
    def __init__(self, code: str, path: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.path = path


def _validate_bug_subject(value: Mapping[str, Any]) -> None:
    _exact(value, {"base_commit", "change_fingerprint"}, "$.subject.value")
    base_commit = _string(value["base_commit"], "$.subject.value.base_commit")
    if _GIT_SHA.fullmatch(base_commit) is None:
        _invalid(
            "artifact_subject_invalid",
            "$.subject.value.base_commit",
            "base commit must be a lowercase Git object ID",
        )
    fingerprint = value["change_fingerprint"]
    if fingerprint is not None:
        _string(fingerprint, "$.subject.value.change_fingerprint")


def _validate_analysis(value: Any, run_root: Path, outcome: str) -> None:
    payload = _object(value, "$.payload")
    _exact(
        payload,
        {
            "root_cause",
            "locations",
            "investigation",
            "evidence",
            "affected_scope",
            "repair_plan",
            "risks",
            "unknowns",
            "confidence",
        },
        "$.payload",
    )
    _string(payload["root_cause"], "$.payload.root_cause")
    confirmed = outcome == "confirmed"
    _string_list(payload["locations"], "$.payload.locations", nonempty=confirmed)
    _string(payload["investigation"], "$.payload.investigation")
    _evidence_list(payload["evidence"], "$.payload.evidence", run_root)
    if confirmed and not payload["evidence"]:
        _invalid(
            "artifact_payload_invalid",
            "$.payload.evidence",
            "confirmed Analysis Artifact needs locatable evidence",
        )
    _string_list(
        payload["affected_scope"], "$.payload.affected_scope", nonempty=confirmed
    )
    _string_list(payload["repair_plan"], "$.payload.repair_plan", nonempty=confirmed)
    _string_list(payload["risks"], "$.payload.risks")
    _string_list(payload["unknowns"], "$.payload.unknowns")
    if _string(payload["confidence"], "$.payload.confidence") not in {
        "low",
        "medium",
        "high",
    }:
        _invalid(
            "artifact_payload_invalid",
            "$.payload.confidence",
            "confidence must be low, medium, or high",
        )


def _validate_change(value: Any, run_root: Path, outcome: str) -> None:
    del run_root
    payload = _object(value, "$.payload")
    fields = {
        "summary",
        "changed_files",
        "plan_links",
        "tests_changed",
        "test_results",
        "deviations",
        "residual_issues",
    }
    _exact(payload, fields, "$.payload")
    _string(payload["summary"], "$.payload.summary")
    for field in fields - {"summary"}:
        _string_list(
            payload[field],
            f"$.payload.{field}",
            nonempty=(
                outcome == "implemented"
                and field in {"changed_files", "plan_links", "test_results"}
            ),
        )


def _validate_review(value: Any, run_root: Path, outcome: str) -> None:
    payload = _object(value, "$.payload")
    _exact(payload, {"reviewed_fingerprint", "findings"}, "$.payload")
    if outcome == "blocked":
        _nullable_string(
            payload["reviewed_fingerprint"], "$.payload.reviewed_fingerprint"
        )
    else:
        _string(payload["reviewed_fingerprint"], "$.payload.reviewed_fingerprint")
    findings = _array(payload["findings"], "$.payload.findings")
    blocking_findings = 0
    for index, raw in enumerate(findings):
        path = f"$.payload.findings[{index}]"
        finding = _object(raw, path)
        required = {
            "id",
            "severity",
            "category",
            "file",
            "line",
            "problem",
            "failure_scenario",
            "evidence",
            "suggested_repair",
        }
        _exact(finding, required, path)
        _string(finding["id"], f"{path}.id")
        if _string(finding["severity"], f"{path}.severity") not in {
            "blocking",
            "warning",
            "note",
        }:
            _invalid(
                "artifact_payload_invalid",
                f"{path}.severity",
                "Finding severity is invalid",
            )
        if finding["severity"] == "blocking":
            blocking_findings += 1
        _string(finding["category"], f"{path}.category")
        _nullable_string(finding["file"], f"{path}.file")
        if finding["line"] is not None and (
            type(finding["line"]) is not int or finding["line"] < 1
        ):
            _invalid(
                "artifact_payload_invalid",
                f"{path}.line",
                "Finding line must be null or positive",
            )
        _string(finding["problem"], f"{path}.problem")
        _string(finding["failure_scenario"], f"{path}.failure_scenario")
        _evidence_list(finding["evidence"], f"{path}.evidence", run_root)
        _nullable_string(finding["suggested_repair"], f"{path}.suggested_repair")
    if outcome == "passed" and blocking_findings:
        _invalid(
            "artifact_payload_invalid",
            "$.payload.findings",
            "passed Review Artifact cannot contain blocking Findings",
        )
    if outcome == "changes_required" and not blocking_findings:
        _invalid(
            "artifact_payload_invalid",
            "$.payload.findings",
            "changes-required Review Artifact needs a blocking Finding",
        )


def _validate_test(value: Any, run_root: Path, outcome: str) -> None:
    payload = _object(value, "$.payload")
    fields = {
        "tested_fingerprint",
        "commands",
        "required_tests",
        "counts",
        "failures",
        "output",
        "evidence",
        "environment",
        "flake_rerun",
    }
    _exact(payload, fields, "$.payload")
    if outcome == "blocked":
        _nullable_string(
            payload["tested_fingerprint"], "$.payload.tested_fingerprint"
        )
    else:
        _string(payload["tested_fingerprint"], "$.payload.tested_fingerprint")
    _string_list(
        payload["commands"], "$.payload.commands", nonempty=outcome != "blocked"
    )
    _string_list(
        payload["required_tests"],
        "$.payload.required_tests",
        nonempty=outcome != "blocked",
    )
    counts = _object(payload["counts"], "$.payload.counts")
    _exact(counts, {"passed", "failed", "skipped", "retried"}, "$.payload.counts")
    for name, count in counts.items():
        if type(count) is not int or count < 0:
            _invalid(
                "artifact_payload_invalid",
                f"$.payload.counts.{name}",
                "test count must be a non-negative integer",
            )
    failures = _array(payload["failures"], "$.payload.failures")
    classifications: list[str] = []
    for index, failure in enumerate(failures):
        record = _object(failure, f"$.payload.failures[{index}]")
        _exact(
            record,
            {"id", "classification", "test", "summary", "evidence"},
            f"$.payload.failures[{index}]",
        )
        for field in ("id", "classification", "test", "summary"):
            _string(record[field], f"$.payload.failures[{index}].{field}")
        classification = record["classification"]
        if classification not in {"code", "environment", "flaky"}:
            _invalid(
                "artifact_payload_invalid",
                f"$.payload.failures[{index}].classification",
                "test failure classification is invalid",
            )
        classifications.append(classification)
        _evidence_list(
            record["evidence"], f"$.payload.failures[{index}].evidence", run_root
        )
    _string(payload["output"], "$.payload.output")
    _evidence_list(payload["evidence"], "$.payload.evidence", run_root)
    environment = _object(payload["environment"], "$.payload.environment")
    for name, item in environment.items():
        _string(name, "$.payload.environment key")
        _string(item, f"$.payload.environment.{name}")
    flake_rerun = _nullable_string(
        payload["flake_rerun"], "$.payload.flake_rerun"
    )
    if outcome == "passed" and (
        counts["passed"] < 1 or counts["failed"] != 0 or failures
    ):
        _invalid(
            "artifact_payload_invalid",
            "$.payload",
            "passed Test Artifact cannot contain failures",
        )
    if outcome == "code_failure" and (
        counts["failed"] < 1 or "code" not in classifications
    ):
        _invalid(
            "artifact_payload_invalid",
            "$.payload.failures",
            "code-failure Test Artifact needs a classified code failure",
        )
    if outcome == "environment_failure" and (
        counts["failed"] < 1 or "environment" not in classifications
    ):
        _invalid(
            "artifact_payload_invalid",
            "$.payload.failures",
            "environment-failure Test Artifact needs an environment failure",
        )
    if outcome == "flaky" and (
        counts["retried"] < 1
        or "flaky" not in classifications
        or flake_rerun is None
    ):
        _invalid(
            "artifact_payload_invalid",
            "$.payload.flake_rerun",
            "flaky Test Artifact needs a classified failure and rerun result",
        )


def _validate_commit(value: Any, run_root: Path, outcome: str) -> None:
    del run_root
    payload = _object(value, "$.payload")
    _exact(
        payload,
        {
            "commit_sha",
            "parent_sha",
            "subject",
            "committed_files",
            "committed_fingerprint",
            "workspace_state",
            "review_artifact",
            "test_artifact",
        },
        "$.payload",
    )
    _string(payload["subject"], "$.payload.subject")
    _string(payload["workspace_state"], "$.payload.workspace_state")
    for field in ("commit_sha", "parent_sha", "committed_fingerprint"):
        if outcome == "blocked":
            _nullable_string(payload[field], f"$.payload.{field}")
        else:
            _string(payload[field], f"$.payload.{field}")
    for field in ("commit_sha", "parent_sha"):
        if payload[field] is not None and _GIT_SHA.fullmatch(payload[field]) is None:
            _invalid(
                "artifact_payload_invalid",
                f"$.payload.{field}",
                f"{field} must be a lowercase Git object ID",
            )
    _string_list(
        payload["committed_files"],
        "$.payload.committed_files",
        nonempty=outcome == "committed",
    )
    for field in ("review_artifact", "test_artifact"):
        if outcome == "blocked" and payload[field] is None:
            continue
        _validate_artifact_reference(
            payload[field],
            f"$.payload.{field}",
            expected_type=field.removesuffix("_artifact"),
        )


def _validate_repair_change(value: Any, run_root: Path, outcome: str) -> None:
    del run_root
    payload = _object(value, "$.payload")
    _exact(
        payload,
        {
            "source_bundle",
            "source_fingerprint",
            "new_fingerprint",
            "changed_files",
            "dispositions",
        },
        "$.payload",
    )
    _validate_artifact_reference(
        payload["source_bundle"],
        "$.payload.source_bundle",
        expected_type="feedback-bundle",
    )
    _string(payload["source_fingerprint"], "$.payload.source_fingerprint")
    if outcome == "blocked":
        _nullable_string(payload["new_fingerprint"], "$.payload.new_fingerprint")
    else:
        _string(payload["new_fingerprint"], "$.payload.new_fingerprint")
    _string_list(
        payload["changed_files"],
        "$.payload.changed_files",
        nonempty=outcome == "implemented",
    )
    dispositions = _array(payload["dispositions"], "$.payload.dispositions")
    if outcome == "implemented" and not dispositions:
        _invalid(
            "artifact_payload_invalid",
            "$.payload.dispositions",
            "repair dispositions must not be empty",
        )
    for index, raw in enumerate(dispositions):
        path = f"$.payload.dispositions[{index}]"
        disposition = _object(raw, path)
        _exact(
            disposition,
            {"item_id", "status", "changed_paths", "explanation", "verification"},
            path,
        )
        _string(disposition["item_id"], f"{path}.item_id")
        if _string(disposition["status"], f"{path}.status") not in {
            "fixed",
            "not_reproduced",
            "disputed",
            "deferred",
            "out_of_scope",
        }:
            _invalid(
                "artifact_payload_invalid", f"{path}.status", "invalid disposition"
            )
        _string_list(disposition["changed_paths"], f"{path}.changed_paths")
        _string(disposition["explanation"], f"{path}.explanation")
        _string_list(disposition["verification"], f"{path}.verification")


def _validate_feedback_bundle(value: Any, run_root: Path, outcome: str) -> None:
    del outcome
    payload = _object(value, "$.payload")
    _exact(
        payload,
        {
            "repair_cycle",
            "cohort_digest",
            "candidate_fingerprint",
            "review_artifact",
            "test_artifact",
            "required",
            "advisory",
            "bundle_digest",
        },
        "$.payload",
    )
    if (
        type(payload["repair_cycle"]) is not int
        or not 1 <= payload["repair_cycle"] <= 2
    ):
        _invalid(
            "artifact_payload_invalid",
            "$.payload.repair_cycle",
            "repair cycle must be one or two",
        )
    _digest(payload["cohort_digest"], "$.payload.cohort_digest")
    _string(payload["candidate_fingerprint"], "$.payload.candidate_fingerprint")
    _validate_artifact_reference(
        payload["review_artifact"],
        "$.payload.review_artifact",
        expected_type="review",
    )
    _validate_artifact_reference(
        payload["test_artifact"],
        "$.payload.test_artifact",
        expected_type="test",
    )
    item_ids: set[str] = set()
    for field in ("required", "advisory"):
        items = _array(payload[field], f"$.payload.{field}")
        if field == "required" and not items:
            _invalid(
                "artifact_payload_invalid",
                "$.payload.required",
                "feedback bundle must contain a required item",
            )
        sort_keys: list[tuple[str, str, str, str]] = []
        for index, raw in enumerate(items):
            path = f"$.payload.{field}[{index}]"
            item_id, sort_key = _validate_feedback_item(raw, path, run_root)
            if item_id in item_ids:
                _invalid(
                    "artifact_payload_invalid",
                    f"{path}.item_id",
                    "feedback item IDs must be unique",
                )
            item_ids.add(item_id)
            sort_keys.append(sort_key)
        if sort_keys != sorted(sort_keys):
            _invalid(
                "artifact_payload_invalid",
                f"$.payload.{field}",
                "feedback items are not in deterministic order",
            )
    bundle_digest = _digest(payload["bundle_digest"], "$.payload.bundle_digest")
    digest_record = dict(payload)
    digest_record.pop("bundle_digest")
    expected_digest = canonical_sha256(
        {"schema": "feedback-bundle-content@1", **digest_record}
    )
    if bundle_digest != expected_digest:
        _invalid(
            "artifact_digest_invalid",
            "$.payload.bundle_digest",
            "feedback bundle digest does not match its canonical content",
        )


def _validate_feedback_item(
    value: Any, path: str, run_root: Path
) -> tuple[str, tuple[str, str, str, str]]:
    item = _object(value, path)
    _exact(
        item,
        {
            "item_id",
            "kind",
            "category",
            "path",
            "locator",
            "text",
            "evidence",
            "sources",
        },
        path,
    )
    item_id = _string(item["item_id"], f"{path}.item_id")
    _digest(item_id, f"{path}.item_id")
    kind = _string(item["kind"], f"{path}.kind")
    if kind not in {"review", "test"}:
        _invalid(
            "artifact_payload_invalid",
            f"{path}.kind",
            "feedback item kind must be review or test",
        )
    category = _string(item["category"], f"{path}.category")
    item_path = item["path"]
    if item_path is not None:
        item_path = _relative_path(item_path, f"{path}.path")
    locator = _nullable_string(item["locator"], f"{path}.locator")
    text = _string(item["text"], f"{path}.text")
    _evidence_list(item["evidence"], f"{path}.evidence", run_root)
    sources = _array(item["sources"], f"{path}.sources")
    if not sources:
        _invalid(
            "artifact_payload_invalid",
            f"{path}.sources",
            "feedback item must retain at least one source",
        )
    for index, raw_source in enumerate(sources):
        source_path = f"{path}.sources[{index}]"
        source = _object(raw_source, source_path)
        _exact(source, {"artifact", "original_item_id"}, source_path)
        _validate_artifact_reference(
            source["artifact"],
            f"{source_path}.artifact",
            expected_type=kind,
        )
        _string(source["original_item_id"], f"{source_path}.original_item_id")
    normalized = {
        "schema": "feedback-item@1",
        "kind": kind,
        "category": category,
        "path": item_path,
        "locator": locator,
        "text": text,
        "evidence_digests": [entry["sha256"] for entry in item["evidence"]],
    }
    if item_id != str(canonical_sha256(normalized)):
        _invalid(
            "artifact_digest_invalid",
            f"{path}.item_id",
            "feedback item ID does not match normalized content",
        )
    return item_id, (kind, item_path or "", locator or "", item_id)


def _validate_bug_result(value: Any, run_root: Path, outcome: str) -> None:
    del run_root
    payload = _object(value, "$.payload")
    _exact(
        payload,
        {
            "final_fingerprint",
            "analysis_artifact",
            "change_artifact",
            "review_artifact",
            "test_artifact",
            "commit_artifact",
            "warnings",
        },
        "$.payload",
    )
    if outcome == "succeeded":
        _string(payload["final_fingerprint"], "$.payload.final_fingerprint")
    else:
        _nullable_string(
            payload["final_fingerprint"], "$.payload.final_fingerprint"
        )
    for field in (
        "analysis_artifact",
        "change_artifact",
        "review_artifact",
        "test_artifact",
        "commit_artifact",
    ):
        if outcome != "succeeded" and payload[field] is None:
            continue
        _validate_artifact_reference(
            payload[field],
            f"$.payload.{field}",
            expected_type=field.removesuffix("_artifact").replace("_", "-"),
        )
    _string_list(payload["warnings"], "$.payload.warnings")


def _validate_artifact_reference(
    value: Any, path: str, *, expected_type: str | None = None
) -> None:
    reference = _object(value, path)
    _exact(reference, {"artifact_type", "path", "sha256"}, path)
    artifact_type = _string(reference["artifact_type"], f"{path}.artifact_type")
    if expected_type is not None and artifact_type != expected_type:
        _invalid(
            "artifact_reference_mismatch",
            f"{path}.artifact_type",
            f"Artifact reference must name type {expected_type}",
        )
    _relative_path(reference["path"], f"{path}.path")
    _digest(reference["sha256"], f"{path}.sha256")


def _evidence_list(value: Any, path: str, run_root: Path) -> None:
    entries = _array(value, path)
    for index, raw in enumerate(entries):
        item_path = f"{path}[{index}]"
        evidence = _object(raw, item_path)
        _exact(evidence, {"path", "bytes", "sha256", "media_type"}, item_path)
        relative = _relative_path(evidence["path"], f"{item_path}.path")
        if type(evidence["bytes"]) is not int or evidence["bytes"] < 0:
            _invalid(
                "artifact_evidence_invalid",
                f"{item_path}.bytes",
                "evidence byte count must be non-negative",
            )
        digest = _digest(evidence["sha256"], f"{item_path}.sha256")
        _string(evidence["media_type"], f"{item_path}.media_type")
        try:
            content = _read_confined_file(run_root, relative)
        except FileNotFoundError as exc:
            _invalid(
                "artifact_evidence_missing",
                f"{item_path}.path",
                "evidence file is missing",
            )
            raise AssertionError("unreachable") from exc
        except OSError as exc:
            _invalid(
                "artifact_evidence_invalid",
                f"{item_path}.path",
                "evidence is not a confined readable regular file",
            )
            raise AssertionError("unreachable") from exc
        if len(content) != evidence["bytes"]:
            _invalid(
                "artifact_evidence_mismatch",
                f"{item_path}.bytes",
                "evidence byte count does not match the file",
            )
        if Sha256Digest.from_bytes(content) != digest:
            _invalid(
                "artifact_evidence_mismatch",
                f"{item_path}.sha256",
                "evidence digest does not match the file",
            )


def _read_confined_file(run_root: Path, relative: str) -> bytes:
    parts = PurePosixPath(relative).parts
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
        file_flags |= os.O_CLOEXEC
    descriptors: list[int] = []
    try:
        current = os.open(run_root, directory_flags)
        descriptors.append(current)
        for part in parts[:-1]:
            current = os.open(part, directory_flags, dir_fd=current)
            descriptors.append(current)
        file_descriptor = os.open(parts[-1], file_flags, dir_fd=current)
        descriptors.append(file_descriptor)
        metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("evidence is not a regular file")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(file_descriptor, 1024 * 1024)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
    finally:
        for descriptor in reversed(descriptors):
            try:
                os.close(descriptor)
            except OSError:
                pass


def _object(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(
        isinstance(key, str) for key in value
    ):
        _invalid("artifact_structure_invalid", path, "value must be an object")
    return value


def _array(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        _invalid("artifact_structure_invalid", path, "value must be an array")
    return value


def _exact(value: Mapping[str, Any], fields: set[str], path: str) -> None:
    unknown = set(value) - fields
    missing = fields - set(value)
    if unknown:
        _invalid(
            "artifact_unknown_field",
            path,
            f"unknown fields: {', '.join(sorted(unknown))}",
        )
    if missing:
        _invalid(
            "artifact_missing_field",
            path,
            f"missing fields: {', '.join(sorted(missing))}",
        )


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        _invalid(
            "artifact_value_invalid", path, "value must be a non-empty string"
        )
    return value


def _nullable_string(value: Any, path: str) -> str | None:
    if value is None:
        return None
    return _string(value, path)


def _string_list(value: Any, path: str, *, nonempty: bool = False) -> list[str]:
    records = _array(value, path)
    if nonempty and not records:
        _invalid("artifact_payload_invalid", path, "array must not be empty")
    for index, item in enumerate(records):
        _string(item, f"{path}[{index}]")
    return records


def _relative_path(value: Any, path: str) -> str:
    text = _string(value, path)
    pure = PurePosixPath(text)
    if (
        pure.is_absolute()
        or text != pure.as_posix()
        or not pure.parts
        or any(part in {"", ".", ".."} for part in pure.parts)
    ):
        _invalid(
            "artifact_reference_invalid", path, "path must be confined and relative"
        )
    return text


def _digest(value: Any, path: str) -> Sha256Digest:
    try:
        return Sha256Digest.parse(value)
    except (TypeError, ValueError) as exc:
        _invalid("artifact_digest_invalid", path, "value must be a SHA-256 digest")
        raise AssertionError("unreachable") from exc


def _equal(actual: Any, expected: Any, path: str) -> None:
    if type(actual) is not type(expected) or actual != expected:
        _invalid(
            "artifact_context_mismatch", path, "value does not match frozen Run context"
        )


def _invalid(code: str, path: str, message: str) -> None:
    raise _CandidateInvalid(code, path, message)


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value
