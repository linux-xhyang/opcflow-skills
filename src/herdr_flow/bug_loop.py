from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING

from .artifacts import ArtifactDecision
from .canonical import JsonValue, canonical_json_bytes
from .digests import Sha256Digest, canonical_sha256
from .gates import GateCounters, GateEvaluator
from .herdr_adapter import HerdrAdapter, HerdrAdapterError
from .herdr_connection import HerdrConnectionError
from .identities import OperationId, derive_operation_id
from .configuration import ResolvedProject
from .workspace import (
    CandidateManifest,
    GeneratedWriteReceipt,
    TaskOwnership,
    WorkspaceSafetyError,
)
from .workspace_set import WorkspaceSetBaseline, WorkspaceSetInspector

if TYPE_CHECKING:
    from .run_store import RunMutation


COHORT_SCHEMA = "herdr-flow.validation-cohort@1"
_SIBLING_ROLES = ("review", "test")
BUG_ESCALATION_REASON_CODES = frozenset(
    {
        "analysis_insufficient_evidence",
        "analysis_not_reproduced",
        "analysis_high_risk",
        "artifact_invalid_after_repair",
        "developer_blocked",
        "repair_item_unresolved",
        "repair_scope_expansion_required",
        "repair_budget_exhausted",
        "review_blocked",
        "review_fingerprint_mismatch",
        "test_environment_exhausted",
        "test_flaky",
        "test_blocked",
        "test_fingerprint_mismatch",
        "workspace_conflict",
        "workspace_dependency_drift",
        "sensitive_path_violation",
        "capability_violation",
        "provider_uncertified",
        "provider_auth_required",
        "provider_quota_exhausted",
        "provider_unavailable",
        "terminal_ambiguous",
        "run_state_conflict",
        "run_state_corrupt",
        "external_state_unknown",
        "teardown_failed",
        "commit_blocked",
        "commit_ambiguous",
        "commit_mismatch",
    }
)


class BugLoopError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ValidationCohortSpec:
    run_id: str
    workflow_identity: str
    repair_cycle: int
    base_head: str
    candidate_fingerprint: str
    candidate_manifest_reference: str
    change_artifact_reference: str
    change_artifact_digest: str
    review_plan_digest: str
    reviewer_schema: str
    test_plan_digest: str
    test_sets: tuple[str, ...]
    tester_schema: str
    project_profile_digest: str
    workspace_set_digest: str
    instruction_digest: str
    skill_digest: str
    provider_context_digest: str
    owned_source_paths: tuple[str, ...]
    generated_roots: tuple[str, ...]
    scratch_roots: tuple[str, ...]
    cache_roots: tuple[str, ...]
    environment_retry_allowed: bool = True


@dataclass(frozen=True, slots=True)
class ValidationCohort:
    cohort_id: str
    run_id: str
    workflow_identity: str
    repair_cycle: int
    base_head: str
    candidate_fingerprint: str
    candidate_manifest_reference: str
    change_artifact_reference: str
    change_artifact_digest: str
    context_digest: str
    workspace_set_digest: str
    owned_source_paths: tuple[str, ...]
    environment_retry_allowed: bool
    record: Mapping[str, JsonValue]

    @classmethod
    def freeze(cls, spec: ValidationCohortSpec) -> "ValidationCohort":
        if not isinstance(spec, ValidationCohortSpec):
            raise BugLoopError(
                "validation_cohort_invalid",
                "Validation Cohort input must be a ValidationCohortSpec",
            )
        _nonempty(spec.run_id, "Run identity")
        _nonempty(spec.workflow_identity, "Workflow identity")
        if type(spec.repair_cycle) is not int or not 0 <= spec.repair_cycle <= 2:
            raise BugLoopError(
                "validation_cohort_invalid", "Repair Cycle must be between 0 and 2"
            )
        if len(spec.base_head) != 40 or any(
            character not in "0123456789abcdef" for character in spec.base_head
        ):
            raise BugLoopError(
                "validation_cohort_invalid", "base HEAD must be a lowercase Git OID"
            )
        _digest(spec.candidate_fingerprint, "candidate fingerprint")
        for value, label in (
            (spec.change_artifact_digest, "Change Artifact digest"),
            (spec.review_plan_digest, "Review plan digest"),
            (spec.test_plan_digest, "Test plan digest"),
            (spec.project_profile_digest, "Project Profile digest"),
            (spec.workspace_set_digest, "Workspace Set digest"),
            (spec.instruction_digest, "instruction digest"),
            (spec.skill_digest, "Skill digest"),
            (spec.provider_context_digest, "provider context digest"),
        ):
            _digest(value, label)
        _reference(spec.candidate_manifest_reference, "candidate manifest reference")
        _reference(spec.change_artifact_reference, "Change Artifact reference")
        _nonempty(spec.reviewer_schema, "Reviewer schema")
        _nonempty(spec.tester_schema, "Tester schema")
        test_sets = _string_tuple(spec.test_sets, "Test sets", require_nonempty=True)
        owned_paths = _path_tuple(
            spec.owned_source_paths, "owned source paths", require_nonempty=True
        )
        generated_roots = _path_tuple(spec.generated_roots, "generated roots")
        scratch_roots = _path_tuple(spec.scratch_roots, "scratch roots")
        cache_roots = _path_tuple(spec.cache_roots, "cache roots")
        if type(spec.environment_retry_allowed) is not bool:
            raise BugLoopError(
                "validation_cohort_invalid",
                "environment retry allowance must be boolean",
            )

        context: dict[str, JsonValue] = {
            "project_profile_digest": spec.project_profile_digest,
            "workspace_set_digest": spec.workspace_set_digest,
            "instruction_digest": spec.instruction_digest,
            "skill_digest": spec.skill_digest,
            "provider_context_digest": spec.provider_context_digest,
        }
        context_digest = str(canonical_sha256(context))
        content: dict[str, JsonValue] = {
            "schema": COHORT_SCHEMA,
            "run_id": spec.run_id,
            "workflow_identity": spec.workflow_identity,
            "repair_cycle": spec.repair_cycle,
            "base_head": spec.base_head,
            "candidate": {
                "fingerprint": spec.candidate_fingerprint,
                "manifest_reference": spec.candidate_manifest_reference,
                "change_artifact_reference": spec.change_artifact_reference,
                "change_artifact_digest": spec.change_artifact_digest,
            },
            "review": {
                "plan_digest": spec.review_plan_digest,
                "schema": spec.reviewer_schema,
            },
            "test": {
                "plan_digest": spec.test_plan_digest,
                "test_sets": list(test_sets),
                "environment_retry_allowed": spec.environment_retry_allowed,
                "schema": spec.tester_schema,
            },
            "context": context,
            "context_digest": context_digest,
            "ownership": {
                "owned_source_paths": list(owned_paths),
                "generated_roots": list(generated_roots),
                "scratch_roots": list(scratch_roots),
                "cache_roots": list(cache_roots),
            },
        }
        cohort_id = str(canonical_sha256(content))
        record = {**content, "cohort_id": cohort_id}
        return cls(
            cohort_id=cohort_id,
            run_id=spec.run_id,
            workflow_identity=spec.workflow_identity,
            repair_cycle=spec.repair_cycle,
            base_head=spec.base_head,
            candidate_fingerprint=spec.candidate_fingerprint,
            candidate_manifest_reference=spec.candidate_manifest_reference,
            change_artifact_reference=spec.change_artifact_reference,
            change_artifact_digest=spec.change_artifact_digest,
            context_digest=context_digest,
            workspace_set_digest=spec.workspace_set_digest,
            owned_source_paths=owned_paths,
            environment_retry_allowed=spec.environment_retry_allowed,
            record=_freeze_mapping(record),
        )

    @classmethod
    def from_record(cls, record: Mapping[str, JsonValue]) -> "ValidationCohort":
        if not isinstance(record, Mapping) or record.get("schema") != COHORT_SCHEMA:
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort record is invalid"
            )
        cohort_id = record.get("cohort_id")
        content = {str(key): _thaw_json(value) for key, value in record.items()}
        content.pop("cohort_id", None)
        if (
            not isinstance(cohort_id, str)
            or str(canonical_sha256(content)) != cohort_id
        ):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort digest does not match"
            )
        candidate = record.get("candidate")
        if not isinstance(candidate, Mapping):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort candidate is invalid"
            )
        values = {
            "run_id": record.get("run_id"),
            "workflow_identity": record.get("workflow_identity"),
            "base_head": record.get("base_head"),
            "candidate_fingerprint": candidate.get("fingerprint"),
            "candidate_manifest_reference": candidate.get("manifest_reference"),
            "change_artifact_reference": candidate.get("change_artifact_reference"),
            "change_artifact_digest": candidate.get("change_artifact_digest"),
            "context_digest": record.get("context_digest"),
        }
        if not all(isinstance(value, str) and value for value in values.values()):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort identity is incomplete"
            )
        repair_cycle = record.get("repair_cycle")
        if type(repair_cycle) is not int or not 0 <= repair_cycle <= 2:
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort cycle is invalid"
            )
        ownership = record.get("ownership")
        if not isinstance(ownership, Mapping):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort ownership is invalid"
            )
        raw_owned = ownership.get("owned_source_paths")
        if not isinstance(raw_owned, (list, tuple)):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort owned paths are invalid"
            )
        owned_source_paths = _path_tuple(
            tuple(raw_owned), "owned source paths", require_nonempty=True
        )
        test_plan = record.get("test")
        if not isinstance(test_plan, Mapping) or type(
            test_plan.get("environment_retry_allowed")
        ) is not bool:
            raise BugLoopError(
                "validation_cohort_invalid",
                "Validation Cohort environment retry allowance is invalid",
            )
        context = record.get("context")
        if not isinstance(context, Mapping) or not isinstance(
            context.get("workspace_set_digest"), str
        ):
            raise BugLoopError(
                "validation_cohort_invalid",
                "Validation Cohort Workspace Set identity is invalid",
            )
        return cls(
            cohort_id=cohort_id,
            run_id=str(values["run_id"]),
            workflow_identity=str(values["workflow_identity"]),
            repair_cycle=repair_cycle,
            base_head=str(values["base_head"]),
            candidate_fingerprint=str(values["candidate_fingerprint"]),
            candidate_manifest_reference=str(values["candidate_manifest_reference"]),
            change_artifact_reference=str(values["change_artifact_reference"]),
            change_artifact_digest=str(values["change_artifact_digest"]),
            context_digest=str(values["context_digest"]),
            workspace_set_digest=str(context["workspace_set_digest"]),
            owned_source_paths=owned_source_paths,
            environment_retry_allowed=bool(
                test_plan["environment_retry_allowed"]
            ),
            record=_freeze_mapping(content | {"cohort_id": cohort_id}),
        )


@dataclass(frozen=True, slots=True)
class SiblingResult:
    role: str
    cohort_id: str
    candidate_fingerprint: str
    context_digest: str
    artifact_reference: str
    artifact_digest: str
    artifact: ArtifactDecision
    attempt_number: int = 1
    reconciliation_operation_id: str = "op_sha256:" + "0" * 64

    def __post_init__(self) -> None:
        if self.role not in _SIBLING_ROLES:
            raise BugLoopError(
                "validation_sibling_invalid", f"unsupported sibling role: {self.role}"
            )
        if type(self.attempt_number) is not int or self.attempt_number < 1:
            raise BugLoopError(
                "validation_sibling_invalid",
                f"{self.role} Attempt number must be positive",
            )
        _digest(self.cohort_id, "Validation Cohort identity")
        _digest(self.candidate_fingerprint, "candidate fingerprint")
        _digest(self.context_digest, "context digest")
        _reference(self.artifact_reference, "sibling Artifact reference")
        _digest(self.artifact_digest, "sibling Artifact digest")
        try:
            OperationId.parse(self.reconciliation_operation_id)
        except ValueError as error:
            raise BugLoopError(
                "validation_sibling_invalid",
                "sibling reconciliation operation identity is invalid",
            ) from error
        if not isinstance(self.artifact, ArtifactDecision):
            raise BugLoopError(
                "validation_sibling_invalid",
                "sibling result must contain an ArtifactDecision",
            )


@dataclass(frozen=True, slots=True)
class ValidationSiblingLaunch:
    role: str
    attempt_number: int
    terminal_address: str
    reconciliation_operation_id: str | None
    launch_operation_id: str
    delivery_operation_id: str


@dataclass(frozen=True, slots=True)
class SiblingDisposition:
    role: str
    cohort_id: str
    classification: str
    reason_code: str | None
    terminal_facts: Mapping[str, JsonValue]
    operation_ids: tuple[str, ...]
    attempt_number: int = 1

    def __post_init__(self) -> None:
        if self.role not in _SIBLING_ROLES:
            raise BugLoopError(
                "validation_sibling_invalid", "terminal disposition role is invalid"
            )
        _digest(self.cohort_id, "Validation Cohort identity")
        if type(self.attempt_number) is not int or self.attempt_number < 1:
            raise BugLoopError(
                "validation_sibling_invalid",
                "terminal disposition Attempt number must be positive",
            )
        if self.classification not in {
            "terminally_classified",
            "safely_interrupted",
            "human_required",
        }:
            raise BugLoopError(
                "validation_sibling_invalid",
                "terminal disposition classification is invalid",
            )
        if not self.operation_ids:
            raise BugLoopError(
                "validation_sibling_invalid",
                "terminal disposition requires durable operation receipts",
            )
        for operation_id in self.operation_ids:
            try:
                OperationId.parse(operation_id)
            except ValueError as error:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "terminal disposition operation identity is invalid",
                ) from error
        if (
            self.reason_code is not None
            and self.reason_code not in BUG_ESCALATION_REASON_CODES
        ):
            raise BugLoopError(
                "escalation_reason_invalid", "terminal disposition reason is invalid"
            )
        if not isinstance(self.terminal_facts, Mapping):
            raise BugLoopError(
                "validation_sibling_invalid", "terminal facts must be a mapping"
            )


@dataclass(frozen=True, slots=True)
class VerifiedSiblingDisposition:
    role: str
    cohort_id: str
    classification: str
    teardown_verified: bool
    external_state_safe: bool
    reason_code: str | None
    terminal_facts: Mapping[str, JsonValue]
    operation_ids: tuple[str, ...]
    attempt_number: int = 1


@dataclass(frozen=True, slots=True)
class FeedbackBundle:
    bundle_digest: str
    repair_cycle: int
    cohort_id: str
    candidate_fingerprint: str
    required: tuple[Mapping[str, JsonValue], ...]
    advisory: tuple[Mapping[str, JsonValue], ...]
    record: Mapping[str, JsonValue]

    @classmethod
    def create(
        cls,
        cohort: ValidationCohort,
        *,
        review: SiblingResult,
        test: SiblingResult,
    ) -> "FeedbackBundle":
        if review.role != "review" or test.role != "test":
            raise BugLoopError(
                "repair_bundle_invalid", "feedback sources have invalid roles"
            )
        for sibling in (review, test):
            if (
                sibling.cohort_id != cohort.cohort_id
                or sibling.candidate_fingerprint != cohort.candidate_fingerprint
                or sibling.context_digest != cohort.context_digest
            ):
                raise BugLoopError(
                    "repair_bundle_invalid",
                    "feedback source does not match the Validation Cohort",
                )
        repair_cycle = cohort.repair_cycle + 1
        if repair_cycle > 2:
            raise BugLoopError(
                "repair_budget_exhausted", "no automatic Repair Cycle remains"
            )

        required: dict[str, dict[str, JsonValue]] = {}
        advisory: dict[str, dict[str, JsonValue]] = {}
        review_payload = _accepted_payload(review, "review")
        findings = review_payload.get("findings")
        if not isinstance(findings, (list, tuple)):
            raise BugLoopError("repair_bundle_invalid", "Review findings are invalid")
        for raw in findings:
            if not isinstance(raw, Mapping):
                raise BugLoopError(
                    "repair_bundle_invalid", "Review Finding is invalid"
                )
            severity = raw.get("severity")
            if severity not in {"blocking", "warning", "note"}:
                raise BugLoopError(
                    "repair_bundle_invalid", "Review Finding severity is invalid"
                )
            item = _feedback_item(
                kind="review",
                category=_required_string(raw, "category", "Review Finding"),
                path=_optional_path(raw.get("file"), "Review Finding file"),
                locator=(
                    f"line:{raw['line']}"
                    if type(raw.get("line")) is int and raw["line"] >= 1  # type: ignore[operator]
                    else _required_string(raw, "id", "Review Finding")
                ),
                text=(
                    _required_string(raw, "problem", "Review Finding")
                    + "\nFailure scenario: "
                    + _required_string(raw, "failure_scenario", "Review Finding")
                ),
                evidence=_evidence(raw.get("evidence"), "Review Finding"),
                source=_feedback_source(review, _required_string(raw, "id", "Review Finding")),
            )
            destination = required if severity == "blocking" else advisory
            _merge_feedback_item(destination, item)

        test_payload = _accepted_payload(test, "test")
        failures = test_payload.get("failures")
        if not isinstance(failures, (list, tuple)):
            raise BugLoopError("repair_bundle_invalid", "Test failures are invalid")
        for raw in failures:
            if not isinstance(raw, Mapping):
                raise BugLoopError("repair_bundle_invalid", "Test failure is invalid")
            classification = _required_string(raw, "classification", "Test failure")
            if classification != "code":
                continue
            item = _feedback_item(
                kind="test",
                category=classification,
                path=None,
                locator=_required_string(raw, "test", "Test failure"),
                text=_required_string(raw, "summary", "Test failure"),
                evidence=_evidence(raw.get("evidence"), "Test failure"),
                source=_feedback_source(test, _required_string(raw, "id", "Test failure")),
            )
            _merge_feedback_item(required, item)

        required_items = _sorted_feedback_items(required)
        advisory_items = _sorted_feedback_items(advisory)
        if not required_items:
            raise BugLoopError(
                "repair_bundle_invalid", "repair bundle has no required feedback"
            )
        content: dict[str, JsonValue] = {
            "schema": "herdr-flow.repair-bundle@1",
            "run_id": cohort.run_id,
            "workflow_identity": cohort.workflow_identity,
            "repair_cycle": repair_cycle,
            "cohort_digest": cohort.cohort_id,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "review_artifact": _artifact_reference(review),
            "test_artifact": _artifact_reference(test),
            "required": required_items,
            "advisory": advisory_items,
        }
        digest_content = dict(content)
        digest_content.pop("schema")
        bundle_digest = str(
            canonical_sha256(
                {"schema": "herdr-flow.repair-bundle-content@1", **digest_content}
            )
        )
        record = {**content, "bundle_digest": bundle_digest}
        return cls(
            bundle_digest=bundle_digest,
            repair_cycle=repair_cycle,
            cohort_id=cohort.cohort_id,
            candidate_fingerprint=cohort.candidate_fingerprint,
            required=tuple(_freeze_mapping(item) for item in required_items),
            advisory=tuple(_freeze_mapping(item) for item in advisory_items),
            record=_freeze_mapping(record),
        )


@dataclass(frozen=True, slots=True)
class RepairAdmissionFacts:
    context_exact: bool
    attributable: bool
    ownership_exact: bool
    provider_certified: bool
    capabilities_valid: bool
    sensitive_paths_clear: bool
    forbidden_operations_clear: bool
    requirements_unambiguous: bool
    high_risk_change_clear: bool
    external_authority_clear: bool
    environment_repair_clear: bool
    device_restoration_clear: bool
    reconciliation_operation_id: str | None = None

    def __post_init__(self) -> None:
        if any(
            type(value) is not bool
            for value in (
                self.context_exact,
                self.attributable,
                self.ownership_exact,
                self.provider_certified,
                self.capabilities_valid,
                self.sensitive_paths_clear,
                self.forbidden_operations_clear,
                self.requirements_unambiguous,
                self.high_risk_change_clear,
                self.external_authority_clear,
                self.environment_repair_clear,
                self.device_restoration_clear,
            )
        ):
            raise BugLoopError(
                "repair_admission_invalid", "repair admission facts must be boolean"
            )
        if self.reconciliation_operation_id is not None:
            try:
                OperationId.parse(self.reconciliation_operation_id)
            except ValueError as error:
                raise BugLoopError(
                    "repair_admission_invalid",
                    "repair admission reconciliation identity is invalid",
                ) from error


@dataclass(frozen=True, slots=True)
class RepairTaskSpec:
    bundle_reference: str
    task_owned_paths: tuple[str, ...]
    capability_summary: str
    attempt_id: str
    candidate_artifact_target: str
    response_contract: str

    def __post_init__(self) -> None:
        _reference(self.bundle_reference, "repair bundle reference")
        _path_tuple(self.task_owned_paths, "repair task owned paths", require_nonempty=True)
        _nonempty(self.capability_summary, "repair capability summary")
        _nonempty(self.attempt_id, "repair Attempt identity")
        _reference(self.candidate_artifact_target, "repair candidate target")
        _nonempty(self.response_contract, "repair response contract")


@dataclass(frozen=True, slots=True)
class DeveloperConversationFacts:
    core_id: str
    session_id: str
    terminal_address: str
    provider_session_id: str
    turn_boundary: str
    certification_digest: str
    identity_exact: bool
    certification_unchanged: bool
    prior_change_accepted: bool
    workspace_exact: bool
    scope_exact: bool
    terminal_idle: bool
    no_ambiguous_state: bool
    reconciliation_operation_id: str | None = None

    def reusable(self) -> bool:
        for value in (
            self.core_id,
            self.session_id,
            self.terminal_address,
            self.provider_session_id,
            self.turn_boundary,
        ):
            _nonempty(value, "Developer conversation identity")
        _digest(self.certification_digest, "Developer certification digest")
        flags = (
            self.identity_exact,
            self.certification_unchanged,
            self.prior_change_accepted,
            self.workspace_exact,
            self.scope_exact,
            self.terminal_idle,
            self.no_ambiguous_state,
        )
        if any(type(value) is not bool for value in flags):
            raise BugLoopError(
                "developer_conversation_invalid",
                "Developer conversation conditions must be boolean",
            )
        if self.reconciliation_operation_id is not None:
            try:
                OperationId.parse(self.reconciliation_operation_id)
            except ValueError as error:
                raise BugLoopError(
                    "developer_conversation_invalid",
                    "Developer conversation reconciliation identity is invalid",
                ) from error
        return all(flags)


@dataclass(frozen=True, slots=True)
class RepairTask:
    repair_cycle: int
    record: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class RepairDecision:
    action: str
    repair_cycle: int
    reason_code: str | None
    consumes_repair_cycle: bool
    reuse_conversation: bool
    task: RepairTask | None


@dataclass(frozen=True, slots=True)
class RepairChangeFacts:
    actual_diff_nonempty: bool = True
    reported_files_match: bool = True
    workspace_safe: bool = True
    fingerprint_matches: bool = True
    capabilities_valid: bool = True


@dataclass(frozen=True, slots=True)
class RepairChangeResult:
    artifact_reference: str
    artifact_digest: str
    artifact: ArtifactDecision

    def __post_init__(self) -> None:
        _reference(self.artifact_reference, "Repair Change Artifact reference")
        _digest(self.artifact_digest, "Repair Change Artifact digest")
        if not isinstance(self.artifact, ArtifactDecision):
            raise BugLoopError(
                "repair_change_invalid", "repair result must contain an ArtifactDecision"
            )


@dataclass(frozen=True, slots=True)
class RepairChangeDecision:
    action: str
    repair_cycle: int
    reason_code: str | None
    new_candidate_fingerprint: str | None


@dataclass(frozen=True, slots=True)
class RepairLaunchRecord:
    repair_cycle: int
    consumed: bool
    task_reference: str
    launch_reference: str
    launch_digest: str


@dataclass(frozen=True, slots=True)
class EscalationPackage:
    escalation_digest: str
    reason_code: str
    record: Mapping[str, JsonValue]

    @classmethod
    def create(
        cls,
        *,
        cohort: ValidationCohort,
        reason_code: str,
        siblings: Mapping[str, SiblingResult],
        dispositions: Mapping[str, VerifiedSiblingDisposition],
        counters: GateCounters,
        phase: str,
        operations: Mapping[str, JsonValue],
        controls: Mapping[str, JsonValue],
        repair_bundle_references: tuple[Mapping[str, JsonValue], ...] = (),
    ) -> "EscalationPackage":
        if reason_code not in BUG_ESCALATION_REASON_CODES:
            raise BugLoopError(
                "escalation_reason_invalid",
                "Escalation requires a versioned specific reason code",
            )
        if set(siblings) | set(dispositions) != set(_SIBLING_ROLES):
            raise BugLoopError(
                "escalation_drain_incomplete",
                "Escalation package requires every sibling to be drained",
            )
        artifact_references = [
            {
                "role": role,
                **_artifact_reference(siblings[role]),
            }
            for role in _SIBLING_ROLES
            if role in siblings
        ]
        format_used = max(
            (sibling.artifact.format_repairs_used for sibling in siblings.values()),
            default=0,
        )
        finding_failure_advisory_references: list[dict[str, JsonValue]] = []
        verified_evidence_references: list[dict[str, JsonValue]] = [
            dict(reference) for reference in artifact_references
        ]
        for role, sibling in sorted(siblings.items()):
            artifact = sibling.artifact.artifact
            payload = artifact.get("payload") if isinstance(artifact, Mapping) else None
            if not isinstance(payload, Mapping):
                continue
            collections = (
                ("finding", payload.get("findings")),
                ("failure", payload.get("failures")),
            )
            for kind, raw_items in collections:
                if not isinstance(raw_items, (list, tuple)):
                    continue
                for raw_item in raw_items:
                    if not isinstance(raw_item, Mapping):
                        continue
                    item_id = raw_item.get("id")
                    if not isinstance(item_id, str):
                        continue
                    item_reference: dict[str, JsonValue] = {
                        "kind": kind,
                        "role": role,
                        "item_id": item_id,
                        "artifact_path": sibling.artifact_reference,
                        "artifact_digest": sibling.artifact_digest,
                    }
                    severity = raw_item.get("severity")
                    classification = raw_item.get("classification")
                    if isinstance(severity, str):
                        item_reference["severity"] = severity
                        item_reference["advisory"] = severity in {"warning", "note"}
                    if isinstance(classification, str):
                        item_reference["classification"] = classification
                    finding_failure_advisory_references.append(item_reference)
                    evidence = raw_item.get("evidence")
                    if isinstance(evidence, (list, tuple)):
                        for evidence_reference in evidence:
                            if isinstance(evidence_reference, Mapping):
                                verified_evidence_references.append(
                                    {
                                        "role": role,
                                        "item_id": item_id,
                                        **_thaw_json(evidence_reference),
                                    }
                                )
        content: dict[str, JsonValue] = {
            "schema": "herdr-flow.escalation@1",
            "reason_code": reason_code,
            "human_decision_requested": (
                "Resolve the recorded blocking facts, choose a permitted typed "
                "resolution, or abort the Run."
            ),
            "run_id": cohort.run_id,
            "workflow_identity": cohort.workflow_identity,
            "phase": phase,
            "stage": "validation",
            "attempts": {
                role: (siblings[role].attempt_number if role in siblings else None)
                for role in _SIBLING_ROLES
            },
            "repair_cycle": cohort.repair_cycle,
            "cohort_id": cohort.cohort_id,
            "base_head": cohort.base_head,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "counters": {
                "repair_cycle": {
                    "used": counters.repair_cycle,
                    "remaining": 2 - counters.repair_cycle,
                },
                "format_repair": {
                    "used": format_used,
                    "remaining": 1 - format_used,
                },
                "environment_retry": {
                    "used": counters.environment_retry,
                    "remaining": 1 - counters.environment_retry,
                },
            },
            "artifact_references": artifact_references,
            "repair_bundle_references": [
                _thaw_json(reference) for reference in repair_bundle_references
            ],
            "finding_failure_advisory_references": (
                finding_failure_advisory_references
            ),
            "workspace_facts": {
                "context_digest": cohort.context_digest,
                "owned_source_paths": list(cohort.owned_source_paths),
                "git_head": cohort.base_head,
                "index": "reconciled_at_cohort_freeze",
                "drift": "none_at_cohort_freeze",
                "dependencies": "pinned_by_context_digest",
            },
            "provider_terminal_turn_facts": [
                {
                    "role": role,
                    "classification": disposition.classification,
                    "reason_code": disposition.reason_code,
                    "terminal_facts": _thaw_json(disposition.terminal_facts),
                }
                for role, disposition in sorted(dispositions.items())
            ],
            "test_process_lease_device_teardown_facts": [
                {
                    "role": role,
                    "teardown_verified": disposition.teardown_verified,
                    "external_state_safe": disposition.external_state_safe,
                    "terminal_facts": _thaw_json(disposition.terminal_facts),
                }
                for role, disposition in sorted(dispositions.items())
            ],
            "operation_facts": _thaw_json(operations),
            "control_request_facts": _thaw_json(controls),
            "verified_evidence_references": verified_evidence_references,
            "permitted_resolutions": [
                {
                    "kind": "retry-after-reconciliation",
                    "preconditions": [
                        "blocking facts are resolved",
                        "candidate and context identities remain exact",
                    ],
                },
                {"kind": "abort", "preconditions": []},
            ],
        }
        digest_input = dict(content)
        escalation_digest = str(canonical_sha256(digest_input))
        return cls(
            escalation_digest=escalation_digest,
            reason_code=reason_code,
            record=_freeze_mapping(
                {**content, "escalation_digest": escalation_digest}
            ),
        )


@dataclass(frozen=True, slots=True)
class CommitReadinessFacts:
    workspace_exact: bool
    git_exact: bool
    dependencies_exact: bool
    external_state_safe: bool
    teardown_verified: bool

    def __post_init__(self) -> None:
        if any(
            type(value) is not bool
            for value in (
                self.workspace_exact,
                self.git_exact,
                self.dependencies_exact,
                self.external_state_safe,
                self.teardown_verified,
            )
        ):
            raise BugLoopError(
                "commit_readiness_invalid", "commit readiness facts must be boolean"
            )


@dataclass(frozen=True, slots=True)
class BugLoopPlan:
    action: str
    cohort_id: str
    repair_cycle: int
    reason_code: str | None = None
    pending_roles: tuple[str, ...] = ()
    record_reference: str | None = None
    record_digest: str | None = None


class BugLoopPlanner:
    def __init__(self, gate_evaluator: GateEvaluator | None = None) -> None:
        self._gate_evaluator = gate_evaluator or GateEvaluator.bug()

    def plan_validation(
        self,
        *,
        cohort: ValidationCohort,
        siblings: Mapping[str, SiblingResult],
        counters: GateCounters,
        readiness: CommitReadinessFacts | None = None,
    ) -> BugLoopPlan:
        if not isinstance(cohort, ValidationCohort):
            raise BugLoopError(
                "validation_cohort_invalid", "cohort must be a ValidationCohort"
            )
        if not isinstance(siblings, Mapping):
            raise BugLoopError(
                "validation_sibling_invalid", "siblings must be a mapping"
            )
        if not isinstance(counters, GateCounters):
            raise BugLoopError(
                "gate_counter_invalid", "counters must be a GateCounters value"
            )
        if counters.repair_cycle != cohort.repair_cycle:
            raise BugLoopError(
                "gate_counter_invalid",
                "Repair Cycle counter does not match the frozen Cohort",
            )
        unknown = set(siblings) - set(_SIBLING_ROLES)
        if unknown:
            raise BugLoopError(
                "validation_sibling_invalid",
                f"unknown sibling roles: {', '.join(sorted(unknown))}",
            )
        for role, result in siblings.items():
            if not isinstance(result, SiblingResult) or result.role != role:
                raise BugLoopError(
                    "validation_sibling_invalid", "sibling mapping identity is invalid"
                )
            if result.cohort_id != cohort.cohort_id:
                return BugLoopPlan(
                    action="drain_for_escalation",
                    cohort_id=cohort.cohort_id,
                    repair_cycle=cohort.repair_cycle,
                    reason_code="run_state_conflict",
                    pending_roles=tuple(
                        sibling for sibling in _SIBLING_ROLES if sibling not in siblings
                    ),
                )
            if result.context_digest != cohort.context_digest:
                return BugLoopPlan(
                    action="drain_for_escalation",
                    cohort_id=cohort.cohort_id,
                    repair_cycle=cohort.repair_cycle,
                    reason_code="workspace_dependency_drift",
                    pending_roles=tuple(
                        sibling for sibling in _SIBLING_ROLES if sibling not in siblings
                    ),
                )
            if result.candidate_fingerprint != cohort.candidate_fingerprint:
                reason = (
                    "review_fingerprint_mismatch"
                    if role == "review"
                    else "test_fingerprint_mismatch"
                )
                return BugLoopPlan(
                    action="drain_for_escalation",
                    cohort_id=cohort.cohort_id,
                    repair_cycle=cohort.repair_cycle,
                    reason_code=reason,
                    pending_roles=tuple(
                        sibling for sibling in _SIBLING_ROLES if sibling not in siblings
                    ),
                )

        pending = tuple(role for role in _SIBLING_ROLES if role not in siblings)
        human_reason: str | None = None
        test_decision = None
        if "review" in siblings:
            review_decision = self._gate_evaluator.evaluate(
                "review@1",
                artifacts={"review": siblings["review"].artifact},
                facts={"candidate_fingerprint": cohort.candidate_fingerprint},
                counters=counters,
            )
            if review_decision.result == "human_required":
                human_reason = review_decision.reason_code
        if "test" in siblings:
            test_decision = self._gate_evaluator.evaluate(
                "test@1",
                artifacts={"test": siblings["test"].artifact},
                facts={"candidate_fingerprint": cohort.candidate_fingerprint},
                counters=counters,
            )
            if test_decision.result == "human_required":
                human_reason = test_decision.reason_code
        if human_reason is not None:
            return BugLoopPlan(
                action=("drain_for_escalation" if pending else "create_escalation"),
                cohort_id=cohort.cohort_id,
                repair_cycle=cohort.repair_cycle,
                reason_code=human_reason,
                pending_roles=pending,
            )
        if test_decision is not None and test_decision.result == "retry_test":
            if not cohort.environment_retry_allowed:
                return BugLoopPlan(
                    action=(
                        "drain_for_escalation" if pending else "create_escalation"
                    ),
                    cohort_id=cohort.cohort_id,
                    repair_cycle=cohort.repair_cycle,
                    reason_code="test_environment_exhausted",
                    pending_roles=pending,
                )
            return BugLoopPlan(
                action="retry_test",
                cohort_id=cohort.cohort_id,
                repair_cycle=cohort.repair_cycle,
                pending_roles=tuple(role for role in pending if role != "test"),
            )
        if pending:
            return BugLoopPlan(
                action=("launch_siblings" if not siblings else "wait_for_sibling"),
                cohort_id=cohort.cohort_id,
                repair_cycle=cohort.repair_cycle,
                pending_roles=pending,
            )

        decision = self._gate_evaluator.evaluate(
            "validation-join@1",
            artifacts={
                "review": siblings["review"].artifact,
                "test": siblings["test"].artifact,
            },
            facts={"candidate_fingerprint": cohort.candidate_fingerprint},
            counters=counters,
        )
        actions = {
            "ready_for_commit": "ready_for_commit",
            "repair_required": "create_repair_bundle",
            "retry_test": "retry_test",
            "human_required": "create_escalation",
        }
        action = actions[decision.result]
        reason_code = decision.reason_code
        if action == "ready_for_commit":
            if readiness is None:
                action = "reconcile_commit_readiness"
            else:
                readiness_checks = (
                    (readiness.workspace_exact, "workspace_conflict"),
                    (readiness.git_exact, "commit_mismatch"),
                    (readiness.dependencies_exact, "workspace_dependency_drift"),
                    (readiness.external_state_safe, "external_state_unknown"),
                    (readiness.teardown_verified, "teardown_failed"),
                )
                reason_code = next(
                    (code for valid, code in readiness_checks if not valid), None
                )
                if reason_code is not None:
                    action = "create_escalation"
        return BugLoopPlan(
            action=action,
            cohort_id=cohort.cohort_id,
            repair_cycle=cohort.repair_cycle,
            reason_code=reason_code,
        )

    def plan_repair(
        self,
        *,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        admission: RepairAdmissionFacts,
        task: RepairTaskSpec,
        conversation: DeveloperConversationFacts | None,
    ) -> RepairDecision:
        if (
            bundle.cohort_id != cohort.cohort_id
            or bundle.candidate_fingerprint != cohort.candidate_fingerprint
            or bundle.repair_cycle != cohort.repair_cycle + 1
        ):
            raise BugLoopError(
                "repair_bundle_invalid", "repair bundle does not match the Cohort"
            )
        if not bundle.required:
            raise BugLoopError(
                "repair_bundle_invalid", "repair bundle has no required item"
            )
        if not isinstance(admission, RepairAdmissionFacts):
            raise BugLoopError(
                "repair_admission_invalid", "repair admission facts are invalid"
            )
        admission_checks = (
            (admission.context_exact, "workspace_dependency_drift"),
            (admission.attributable, "repair_item_unresolved"),
            (admission.ownership_exact, "repair_scope_expansion_required"),
            (admission.provider_certified, "provider_uncertified"),
            (admission.capabilities_valid, "capability_violation"),
            (admission.sensitive_paths_clear, "sensitive_path_violation"),
            (admission.forbidden_operations_clear, "capability_violation"),
            (admission.requirements_unambiguous, "repair_item_unresolved"),
            (admission.high_risk_change_clear, "repair_item_unresolved"),
            (admission.external_authority_clear, "external_state_unknown"),
            (admission.environment_repair_clear, "repair_item_unresolved"),
            (admission.device_restoration_clear, "external_state_unknown"),
        )
        reason = next((code for valid, code in admission_checks if not valid), None)
        owned = set(cohort.owned_source_paths)
        task_paths = set(task.task_owned_paths)
        item_paths = {
            str(item["path"])
            for item in bundle.required
            if item.get("path") is not None
        }
        if not task_paths <= owned or not item_paths <= owned:
            reason = reason or "repair_scope_expansion_required"
        if reason is not None:
            return RepairDecision(
                action="create_escalation",
                repair_cycle=cohort.repair_cycle,
                reason_code=reason,
                consumes_repair_cycle=False,
                reuse_conversation=False,
                task=None,
            )

        required_item_ids = [str(item["item_id"]) for item in bundle.required]
        expected_subject = str(
            canonical_sha256(
                {
                    "schema": "herdr-flow.repair-subject@1",
                    "source_fingerprint": cohort.candidate_fingerprint,
                    "repair_cycle": bundle.repair_cycle,
                    "bundle_digest": bundle.bundle_digest,
                }
            )
        )
        task_record: dict[str, JsonValue] = {
            "schema": "herdr-flow.repair-task@1",
            "run_id": cohort.run_id,
            "workflow_identity": cohort.workflow_identity,
            "cohort_id": cohort.cohort_id,
            "repair_cycle": bundle.repair_cycle,
            "source_candidate_fingerprint": cohort.candidate_fingerprint,
            "expected_new_candidate_subject": expected_subject,
            "bundle_path": task.bundle_reference,
            "bundle_digest": bundle.bundle_digest,
            "required_item_ids": required_item_ids,
            "task_owned_paths": list(sorted(task_paths)),
            "capability_summary": task.capability_summary,
            "attempt_id": task.attempt_id,
            "candidate_artifact_target": task.candidate_artifact_target,
            "response_contract": task.response_contract,
        }
        reusable = conversation.reusable() if conversation is not None else False
        return RepairDecision(
            action="launch_repair",
            repair_cycle=bundle.repair_cycle,
            reason_code=None,
            consumes_repair_cycle=False,
            reuse_conversation=reusable,
            task=RepairTask(bundle.repair_cycle, _freeze_mapping(task_record)),
        )

    def plan_repair_change(
        self,
        *,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        result: RepairChangeResult,
        facts: RepairChangeFacts,
    ) -> RepairChangeDecision:
        if (
            bundle.cohort_id != cohort.cohort_id
            or bundle.repair_cycle != cohort.repair_cycle + 1
        ):
            raise BugLoopError(
                "repair_bundle_invalid", "repair bundle does not match source Cohort"
            )
        if not isinstance(facts, RepairChangeFacts) or any(
            type(value) is not bool
            for value in (
                facts.actual_diff_nonempty,
                facts.reported_files_match,
                facts.workspace_safe,
                facts.fingerprint_matches,
                facts.capabilities_valid,
            )
        ):
            raise BugLoopError(
                "repair_change_invalid", "Repair Change facts are invalid"
            )
        artifact = result.artifact.artifact
        if (
            not result.artifact.accepted
            or result.artifact.action != "accept"
            or result.artifact.reason_code is not None
            or result.artifact.errors
            or not isinstance(artifact, Mapping)
            or artifact.get("artifact_type") != "repair-change"
        ):
            raise BugLoopError(
                "repair_change_invalid", "Repair Change Artifact is not accepted"
            )
        outcome = artifact.get("outcome")
        if outcome == "blocked":
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, "developer_blocked", None
            )
        if outcome != "implemented":
            raise BugLoopError(
                "repair_change_invalid", "Repair Change outcome is invalid"
            )
        payload = artifact.get("payload")
        if not isinstance(payload, Mapping):
            raise BugLoopError(
                "repair_change_invalid", "Repair Change payload is invalid"
            )
        if payload.get("source_fingerprint") != cohort.candidate_fingerprint:
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, "repair_item_unresolved", None
            )
        new_fingerprint = payload.get("new_fingerprint")
        try:
            _digest(new_fingerprint, "new candidate fingerprint")
        except BugLoopError:
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, "repair_item_unresolved", None
            )
        if new_fingerprint == cohort.candidate_fingerprint:
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, "repair_item_unresolved", None
            )
        dispositions = payload.get("dispositions")
        if not isinstance(dispositions, (list, tuple)):
            raise BugLoopError(
                "repair_change_invalid", "Repair dispositions are invalid"
            )
        by_id: dict[str, Mapping[str, object]] = {}
        for raw in dispositions:
            if not isinstance(raw, Mapping):
                raise BugLoopError(
                    "repair_change_invalid", "Repair disposition is invalid"
                )
            item_id = raw.get("item_id")
            if not isinstance(item_id, str) or item_id in by_id:
                raise BugLoopError(
                    "repair_change_invalid", "Repair disposition identity is invalid"
                )
            explanation = raw.get("explanation")
            verification = raw.get("verification")
            if (
                not isinstance(explanation, str)
                or not explanation.strip()
                or not isinstance(verification, (list, tuple))
                or not verification
                or not all(
                    isinstance(item, str) and item.strip() for item in verification
                )
            ):
                raise BugLoopError(
                    "repair_change_invalid",
                    "Repair disposition requires explanation and verification evidence",
                )
            by_id[item_id] = raw
        required_ids = {str(item["item_id"]) for item in bundle.required}
        if set(by_id) != required_ids or any(
            disposition.get("status") != "fixed" for disposition in by_id.values()
        ):
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, "repair_item_unresolved", None
            )
        owned = set(cohort.owned_source_paths)
        changed_files = payload.get("changed_files")
        disposition_paths: set[str] = set()
        for disposition in by_id.values():
            paths = disposition.get("changed_paths")
            if not isinstance(paths, (list, tuple)) or not all(
                isinstance(path, str) for path in paths
            ):
                raise BugLoopError(
                    "repair_change_invalid", "Repair changed paths are invalid"
                )
            disposition_paths.update(str(path) for path in paths)
        if (
            not isinstance(changed_files, (list, tuple))
            or not changed_files
            or not set(str(path) for path in changed_files) <= owned
            or not disposition_paths <= owned
        ):
            return RepairChangeDecision(
                "create_escalation",
                cohort.repair_cycle,
                "repair_scope_expansion_required",
                None,
            )
        if not facts.capabilities_valid:
            reason = "capability_violation"
        elif not facts.workspace_safe:
            reason = "workspace_conflict"
        elif not all(
            (
                facts.actual_diff_nonempty,
                facts.reported_files_match,
                facts.fingerprint_matches,
            )
        ):
            reason = "repair_item_unresolved"
        else:
            reason = None
        if reason is not None:
            return RepairChangeDecision(
                "create_escalation", cohort.repair_cycle, reason, None
            )
        return RepairChangeDecision(
            "create_validation_cohort",
            bundle.repair_cycle,
            None,
            str(new_fingerprint),
        )


class BugLoopCoordinator:
    """Durably accept Bug-loop facts and derive one deterministic next action."""

    def __init__(
        self,
        planner: BugLoopPlanner | None = None,
        crash_hook: object | None = None,
    ) -> None:
        self._planner = planner or BugLoopPlanner()
        self._crash_hook = crash_hook

    def _crash(self, boundary: str) -> None:
        if callable(self._crash_hook):
            self._crash_hook(boundary)

    def freeze_validation(
        self, owner: "RunMutation", spec: ValidationCohortSpec
    ) -> ValidationCohort:
        cohort = ValidationCohort.freeze(spec)
        if owner.snapshot.run_id != cohort.run_id:
            raise BugLoopError(
                "validation_cohort_invalid", "Cohort Run does not match owned Run"
            )
        _verify_durable_change_artifact(owner, cohort)
        owner.publish_loop_record(
            f"validation_cohort/{cohort.cohort_id}",
            cohort.record,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return cohort

    def reconcile_validation_context(
        self,
        owner: "RunMutation",
        *,
        cohort_id: str,
        role: str,
        attempt_number: int,
        checkpoint: str,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> OperationId:
        """Persist one exact live-context check before sibling launch or intake."""

        if role not in _SIBLING_ROLES:
            raise BugLoopError(
                "validation_sibling_invalid", "reconciliation role is invalid"
            )
        if type(attempt_number) is not int or attempt_number < 1:
            raise BugLoopError(
                "validation_sibling_invalid",
                "reconciliation Attempt number must be positive",
            )
        if checkpoint not in {"launch", "artifact_acceptance"}:
            raise BugLoopError(
                "validation_sibling_invalid",
                "reconciliation checkpoint is invalid",
            )
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort_id}")
        )
        if owner.snapshot.run_id != cohort.run_id:
            raise BugLoopError(
                "validation_cohort_invalid",
                "reconciliation Run does not match the Validation Cohort",
            )
        context = cohort.record.get("context")
        if not isinstance(context, Mapping):
            raise BugLoopError(
                "validation_cohort_invalid", "Validation Cohort context is invalid"
            )
        intent: dict[str, JsonValue] = {
            "action": "validation_context_reconciliation",
            "checkpoint": checkpoint,
            "cohort_id": cohort.cohort_id,
            "role": role,
            "attempt_number": attempt_number,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "candidate_manifest_reference": cohort.candidate_manifest_reference,
            "context_digest": cohort.context_digest,
            "workspace_set_digest": cohort.workspace_set_digest,
            "project_profile_digest": str(context.get("project_profile_digest")),
            "owned_source_paths": list(cohort.owned_source_paths),
        }
        operation_id = _next_reconciliation_operation_id(
            owner,
            run_id=cohort.run_id,
            stage_id=role,
            attempt_number=attempt_number,
            action_kind="validation_context_reconciliation",
            first_ordinal=1 if checkpoint == "launch" else 2,
            ordinal_step=2,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        existing = owner.snapshot.operations.get(str(operation_id))
        if existing is not None:
            if _thaw_json(owner.read_operation_intent(operation_id)) != intent:
                raise BugLoopError(
                    "validation_context_drift",
                    "reconciliation operation intent does not match the Cohort",
                )
            receipt = owner.read_operation_receipt(operation_id)
            if receipt is not None:
                raise BugLoopError(
                    "validation_context_drift",
                    "live validation context reconciliation previously failed",
                )
        else:
            owner.prepare_operation(
                operation_id,
                intent,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )

        try:
            observed_workspace_set_digest = str(
                WorkspaceSetInspector.identity_digest(baseline)
            )
            if observed_workspace_set_digest != cohort.workspace_set_digest:
                raise BugLoopError(
                    "workspace_dependency_drift",
                    "Workspace Set identity does not match the Validation Cohort",
                )
            if str(project.effective_digest) != context.get(
                "project_profile_digest"
            ):
                raise BugLoopError(
                    "workspace_dependency_drift",
                    "Project Profile does not match the Validation Cohort",
                )
            if baseline.member(baseline.target_workspace).baseline.head != cohort.base_head:
                raise BugLoopError(
                    "workspace_conflict",
                    "Workspace baseline HEAD does not match the Validation Cohort",
                )
            if tuple(ownership.paths) != cohort.owned_source_paths:
                raise BugLoopError(
                    "workspace_conflict",
                    "task ownership does not match the Validation Cohort",
                )
            if str(candidate.fingerprint) != cohort.candidate_fingerprint:
                raise BugLoopError(
                    "validation_context_drift",
                    "candidate fingerprint does not match the Validation Cohort",
                )
            WorkspaceSetInspector.verify(
                baseline,
                project,
                ownership,
                candidate,
                generated_receipt=generated_receipt,
            )
        except (BugLoopError, WorkspaceSafetyError) as error:
            reason_code = error.reason_code
            owner.record_receipt(
                operation_id,
                outcome="failed",
                receipt={
                    **intent,
                    "verified": False,
                    "reason_code": reason_code,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            if isinstance(error, BugLoopError):
                raise
            raise BugLoopError(reason_code, str(error)) from error

        owner.record_receipt(
            operation_id,
            outcome="verified",
            receipt={**intent, "verified": True},
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return operation_id

    def launch_validation_siblings(
        self,
        owner: "RunMutation",
        *,
        adapter: HerdrAdapter,
        cohort_id: str,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        working_directory: Path,
        role_specs: Mapping[str, Mapping[str, object]],
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> Mapping[str, ValidationSiblingLaunch]:
        """Reconcile and launch the complete Review/Test sibling set."""

        launch_roles = tuple(role for role in _SIBLING_ROLES if role in role_specs)
        retry_count = sum(
            1
            for key in owner.snapshot.loop_records
            if key.startswith(f"test_retry/{cohort_id}/")
        )
        is_full_cohort = launch_roles == _SIBLING_ROLES
        is_test_retry = launch_roles == ("test",) and retry_count == 1
        if set(role_specs) != set(launch_roles) or not (
            is_full_cohort or is_test_retry
        ):
            raise BugLoopError(
                "validation_sibling_invalid",
                "validation launch requires a full Cohort or one admitted Test retry",
            )
        if owner.snapshot.desired_action == "cancel_requested":
            raise BugLoopError(
                "cancel_requested", "cancelled Run cannot launch validation siblings"
            )
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort_id}")
        )
        if not working_directory.is_absolute():
            raise BugLoopError(
                "validation_sibling_invalid",
                "validation working directory must be absolute",
            )
        launches: dict[str, ValidationSiblingLaunch] = {}
        workflow_name = cohort.workflow_identity.split("@", 1)[0]
        role_names = {"review": "reviewer", "test": "tester"}

        def drain_started(
            current: tuple[str, int, str] | None = None,
        ) -> None:
            targets = [
                (launch.role, launch.attempt_number, launch.terminal_address)
                for launch in launches.values()
            ]
            if current is not None:
                targets.append(current)
            failures: list[BugLoopError] = []
            for started_role, started_attempt, address in reversed(targets):
                try:
                    self.teardown_validation_sibling(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort_id,
                        role=started_role,
                        attempt_number=started_attempt,
                        terminal_address=address,
                        classification="safely_interrupted",
                    )
                except BugLoopError as error:
                    failures.append(error)
            if failures:
                raise BugLoopError(
                    "teardown_failed",
                    "one or more partially launched siblings could not be drained: "
                    + "; ".join(str(error) for error in failures),
                )

        for role in launch_roles:
            raw_spec = role_specs[role]
            attempt_number = raw_spec.get("attempt_number")
            template = raw_spec.get("template")
            task = raw_spec.get("task")
            name = raw_spec.get("name")
            if (
                type(attempt_number) is not int
                or attempt_number < 1
                or not isinstance(template, str)
                or not template
                or not isinstance(task, str)
                or not task
                or not isinstance(name, str)
                or not name
            ):
                raise BugLoopError(
                    "validation_sibling_invalid",
                    f"{role} launch specification is invalid",
                )
            if is_test_retry and attempt_number != retry_count + 1:
                raise BugLoopError(
                    "gate_counter_invalid",
                    "Test retry Attempt does not match the durable retry count",
                )
            labels = {
                "workflow": workflow_name,
                "run": cohort.run_id,
                "stage": role,
                "attempt": str(attempt_number),
                "role": role_names[role],
            }
            launch_operation_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id=cohort.run_id,
                stage_id=role,
                attempt_number=attempt_number,
                action_kind="terminal_launch",
                action_ordinal=1,
                subject_fingerprint=cohort.candidate_fingerprint,
                input_digest=cohort.context_digest,
            )
            delivery_operation_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id=cohort.run_id,
                stage_id=role,
                attempt_number=attempt_number,
                action_kind="initial_task_delivery",
                action_ordinal=1,
                subject_fingerprint=cohort.candidate_fingerprint,
                input_digest=cohort.context_digest,
            )
            existing_launch = owner.snapshot.operations.get(
                str(launch_operation_id)
            )
            if existing_launch is not None and existing_launch.get("status") in {
                "verified",
                "adopted",
            }:
                stored_launch_intent = owner.read_operation_intent(
                    launch_operation_id
                )
                reconciliation_text = stored_launch_intent.get(
                    "reconciliation_operation_id"
                )
                if not isinstance(reconciliation_text, str):
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} launch has no bound reconciliation",
                    )
                try:
                    reconciliation_id = OperationId.parse(reconciliation_text)
                except ValueError as error:
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} launch reconciliation is invalid",
                    ) from error
                reconciliation_operation = owner.snapshot.operations.get(
                    reconciliation_text
                )
                reconciliation_intent = owner.read_operation_intent(
                    reconciliation_id
                )
                reconciliation_receipt = owner.read_operation_receipt(
                    reconciliation_id
                )
                if (
                    reconciliation_operation is None
                    or reconciliation_operation.get("status")
                    not in {"verified", "adopted"}
                    or reconciliation_receipt is None
                    or not _reconciliation_receipt_matches(
                        reconciliation_receipt, reconciliation_intent
                    )
                ):
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} launch reconciliation is not durable",
                    )
            else:
                try:
                    reconciliation_id = self.reconcile_validation_context(
                        owner,
                        cohort_id=cohort_id,
                        role=role,
                        attempt_number=attempt_number,
                        checkpoint="launch",
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate,
                        generated_receipt=generated_receipt,
                    )
                except (BugLoopError, WorkspaceSafetyError):
                    drain_started()
                    raise
            task_digest = str(Sha256Digest.from_bytes(task.encode("utf-8")))
            launch_intent: dict[str, JsonValue] = {
                "action": "terminal_launch",
                "cohort_id": cohort.cohort_id,
                "role": role,
                "attempt_number": attempt_number,
                "template": template,
                "task_digest": task_digest,
                "working_directory": str(working_directory),
                "terminal_name": name,
                "labels": labels,
                "reconciliation_operation_id": str(reconciliation_id),
                "core_id": adapter.welcome.core_id,
                "core_generation": adapter.welcome.generation,
            }
            delivery_intent: dict[str, JsonValue] = {
                "action": "initial_task_delivery",
                "cohort_id": cohort.cohort_id,
                "role": role,
                "attempt_number": attempt_number,
                "launch_operation_id": str(launch_operation_id),
                "task_digest": task_digest,
            }
            existing_delivery = owner.snapshot.operations.get(
                str(delivery_operation_id)
            )
            may_execute = existing_launch is None
            if not may_execute:
                if existing_delivery is None:
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} launch has no durable delivery intent",
                    )
                launch_receipt = owner.read_operation_receipt(launch_operation_id)
                delivery_receipt = owner.read_operation_receipt(
                    delivery_operation_id
                )
                terminal_address = (
                    launch_receipt.get("terminal_address")
                    if launch_receipt is not None
                    else None
                )
                if (
                    _thaw_json(owner.read_operation_intent(launch_operation_id))
                    != launch_intent
                    or _thaw_json(
                        owner.read_operation_intent(delivery_operation_id)
                    )
                    != delivery_intent
                    or existing_launch.get("status")
                    not in {"verified", "adopted"}
                    or launch_receipt is None
                    or delivery_receipt is None
                    or delivery_receipt.get("verified") is not True
                    or not isinstance(terminal_address, str)
                    or not terminal_address
                ):
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} launch cannot be replayed without exact receipts",
                    )
                launches[role] = ValidationSiblingLaunch(
                    role=role,
                    attempt_number=attempt_number,
                    terminal_address=terminal_address,
                    reconciliation_operation_id=str(reconciliation_id),
                    launch_operation_id=str(launch_operation_id),
                    delivery_operation_id=str(delivery_operation_id),
                )
                continue
            if existing_launch is None:
                owner.prepare_operation(
                    launch_operation_id,
                    launch_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            elif _thaw_json(
                owner.read_operation_intent(launch_operation_id)
            ) != launch_intent:
                raise BugLoopError(
                    "terminal_ambiguous", f"{role} launch intent changed"
                )
            if existing_delivery is None:
                owner.prepare_operation(
                    delivery_operation_id,
                    delivery_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            try:
                launched = adapter.run_template(
                    template=template,
                    task=task,
                    cwd=working_directory,
                    name=name,
                    parent=None,
                    labels=labels,
                )
            except (HerdrAdapterError, HerdrConnectionError) as error:
                terminal_address = error.facts.get("address")
                launch_observed = isinstance(terminal_address, str)
                owner.record_receipt(
                    launch_operation_id,
                    outcome="verified" if launch_observed else "failed",
                    receipt={
                        **launch_intent,
                        "verified": launch_observed,
                        "terminal_address": (
                            terminal_address if launch_observed else None
                        ),
                        "reason_code": error.reason_code,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.record_receipt(
                    delivery_operation_id,
                    outcome="ambiguous" if launch_observed else "failed",
                    receipt={
                        **delivery_intent,
                        "verified": False,
                        "terminal_address": (
                            terminal_address if launch_observed else None
                        ),
                        "reason_code": error.reason_code,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                drain_started(
                    (role, attempt_number, terminal_address)
                    if isinstance(terminal_address, str)
                    else None
                )
                raise BugLoopError(error.reason_code, str(error)) from error
            owner.record_receipt(
                launch_operation_id,
                outcome="verified",
                receipt={
                    **launch_intent,
                    "verified": True,
                    "terminal_address": launched.terminal.address,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            owner.record_receipt(
                delivery_operation_id,
                outcome="verified",
                receipt={
                    **delivery_intent,
                    "verified": True,
                    "terminal_address": launched.terminal.address,
                    "first_message": {
                        "sent": launched.first_message.sent,
                        "started": launched.first_message.started,
                        "turn": launched.first_message.turn,
                    },
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            launches[role] = ValidationSiblingLaunch(
                role=role,
                attempt_number=attempt_number,
                terminal_address=launched.terminal.address,
                reconciliation_operation_id=str(reconciliation_id),
                launch_operation_id=str(launch_operation_id),
                delivery_operation_id=str(delivery_operation_id),
            )
        return MappingProxyType(launches)

    def accept_validation_sibling(
        self,
        owner: "RunMutation",
        *,
        cohort_id: str,
        sibling: SiblingResult,
        counters: GateCounters,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> BugLoopPlan:
        """Reconcile live context immediately before business acceptance."""

        if sibling.cohort_id != cohort_id:
            raise BugLoopError(
                "validation_sibling_invalid",
                "sibling Cohort does not match requested Cohort",
            )
        sibling_key = (
            f"validation_sibling/{cohort_id}/{sibling.role}/"
            f"{sibling.attempt_number}"
        )
        if sibling_key in owner.snapshot.loop_records:
            durable = _sibling_from_record(owner.read_loop_record(sibling_key))
            if (
                durable.role != sibling.role
                or durable.cohort_id != sibling.cohort_id
                or durable.candidate_fingerprint != sibling.candidate_fingerprint
                or durable.context_digest != sibling.context_digest
                or durable.artifact_reference != sibling.artifact_reference
                or durable.artifact_digest != sibling.artifact_digest
            ):
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "accepted sibling replay does not match the durable Artifact",
                )
            return self.advance_validation(
                owner, cohort_id, None, counters=counters
            )
        reconciliation_id = self.reconcile_validation_context(
            owner,
            cohort_id=cohort_id,
            role=sibling.role,
            attempt_number=sibling.attempt_number,
            checkpoint="artifact_acceptance",
            baseline=baseline,
            project=project,
            ownership=ownership,
            candidate=candidate,
            generated_receipt=generated_receipt,
        )
        return self.advance_validation(
            owner,
            cohort_id,
            replace(
                sibling,
                reconciliation_operation_id=str(reconciliation_id),
            ),
            counters=counters,
        )

    def reconcile_repair_admission(
        self,
        owner: "RunMutation",
        *,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        facts: RepairAdmissionFacts,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        developer_launch_operation_id: OperationId,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> RepairAdmissionFacts:
        """Bind automatic-repair policy facts to current durable evidence."""

        durable_cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort.cohort_id}")
        )
        if durable_cohort.record != cohort.record:
            raise BugLoopError(
                "repair_admission_invalid",
                "repair admission Cohort is not the immutable Run Cohort",
            )
        durable_bundle = owner.read_loop_record(
            f"repair_bundle/{bundle.bundle_digest}"
        )
        if _thaw_json(durable_bundle) != _thaw_json(bundle.record):
            raise BugLoopError(
                "repair_admission_invalid",
                "repair admission bundle is not the immutable Run bundle",
            )
        if facts.reconciliation_operation_id is not None:
            raise BugLoopError(
                "repair_admission_invalid",
                "new repair admission facts already name a reconciliation",
            )
        admitted = replace(facts, reconciliation_operation_id=None)
        intent: dict[str, JsonValue] = {
            "action": "repair_admission_reconciliation",
            "cohort_id": cohort.cohort_id,
            "repair_cycle": bundle.repair_cycle,
            "bundle_digest": bundle.bundle_digest,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "context_digest": cohort.context_digest,
            "facts": _repair_admission_values(admitted),
        }
        operation_id = _next_reconciliation_operation_id(
            owner,
            run_id=cohort.run_id,
            stage_id="fix",
            attempt_number=bundle.repair_cycle + 1,
            action_kind="repair_admission_reconciliation",
            first_ordinal=1,
            ordinal_step=1,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        existing = owner.snapshot.operations.get(str(operation_id))
        if existing is None:
            owner.prepare_operation(
                operation_id,
                intent,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        elif (
            existing.get("status") != "prepared"
            or owner.read_operation_receipt(operation_id) is not None
            or _thaw_json(owner.read_operation_intent(operation_id)) != intent
        ):
            raise BugLoopError(
                "repair_admission_invalid",
                "repair admission reconciliation is ambiguous",
            )

        def fail_admission(
            reason_code: str, message: str, cause: Exception | None = None
        ) -> None:
            owner.record_receipt(
                operation_id,
                outcome="failed",
                receipt={
                    **intent,
                    "verified": False,
                    "reason_code": reason_code,
                    "observed": {
                        "workspace_set_digest": str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        "project_profile_digest": str(project.effective_digest),
                        "candidate_fingerprint": str(candidate.fingerprint),
                        "owned_source_paths": list(ownership.paths),
                    },
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            error = BugLoopError(reason_code, message)
            if cause is not None:
                raise error from cause
            raise error

        context = cohort.record.get("context")
        if not isinstance(context, Mapping):
            fail_admission(
                "repair_admission_invalid", "Validation Cohort context is invalid"
            )
        if (
            str(WorkspaceSetInspector.identity_digest(baseline))
            != cohort.workspace_set_digest
            or str(project.effective_digest)
            != context.get("project_profile_digest")
            or str(candidate.fingerprint) != cohort.candidate_fingerprint
            or tuple(ownership.paths) != cohort.owned_source_paths
        ):
            fail_admission(
                "workspace_dependency_drift",
                "repair admission context does not match the Validation Cohort",
            )
        try:
            WorkspaceSetInspector.verify(
                baseline,
                project,
                ownership,
                candidate,
                generated_receipt=generated_receipt,
            )
        except WorkspaceSafetyError as error:
            fail_admission(error.reason_code, str(error), error)
        required_paths = {
            str(item["path"])
            for item in bundle.required
            if item.get("path") is not None
        }
        if facts.ownership_exact and not required_paths <= set(ownership.paths):
            fail_admission(
                "repair_scope_expansion_required",
                "required repair feedback exceeds task ownership",
            )
        if facts.attributable and not _bundle_sources_are_durable(owner, bundle):
            fail_admission(
                "repair_item_unresolved",
                "repair feedback is not attributable to durable sibling Artifacts",
            )
        authority = owner.snapshot.operations.get(
            str(developer_launch_operation_id)
        )
        if authority is None:
            fail_admission(
                "provider_uncertified",
                "Developer authority operation does not exist",
            )
        authority_intent = owner.read_operation_intent(
            developer_launch_operation_id
        )
        authority_receipt = owner.read_operation_receipt(
            developer_launch_operation_id
        )
        labels = authority_intent.get("labels")
        bootstrap = authority_intent.get("provider_bootstrap")
        projection = authority_intent.get("projection")
        provider_context = (
            authority_receipt.get("provider_context")
            if authority_receipt is not None
            else None
        )
        certified = (
            authority.get("status") in {"verified", "adopted"}
            and authority_intent.get("action") == "terminal_launch"
            and isinstance(labels, Mapping)
            and labels.get("run") == cohort.run_id
            and labels.get("role") == "developer"
            and isinstance(bootstrap, Mapping)
            and isinstance(bootstrap.get("provider"), str)
            and isinstance(bootstrap.get("profile_digest"), str)
            and isinstance(bootstrap.get("certification_key_digest"), str)
            and authority_receipt is not None
            and authority_receipt.get("verified") is True
            and isinstance(provider_context, Mapping)
        )
        capabilities = (
            projection.get("capabilities")
            if isinstance(projection, Mapping)
            else None
        )
        writable_paths = (
            projection.get("writable_target_paths")
            if isinstance(projection, Mapping)
            else None
        )
        authority_exact = (
            isinstance(capabilities, (list, tuple))
            and {"write_exact_paths", "run_allowlisted"}
            <= set(str(value) for value in capabilities)
            and isinstance(writable_paths, (list, tuple))
            and tuple(str(value) for value in writable_paths)
            == cohort.owned_source_paths
        )
        if facts.provider_certified and not certified:
            fail_admission(
                "provider_uncertified",
                "Developer provider certification is not durably verified",
            )
        if facts.capabilities_valid and not authority_exact:
            fail_admission(
                "capability_violation",
                "Developer authority does not match the repair scope",
            )
        owner.record_receipt(
            operation_id,
            outcome="verified",
            receipt={**intent, "verified": True},
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return replace(admitted, reconciliation_operation_id=str(operation_id))

    def reconcile_developer_conversation(
        self,
        owner: "RunMutation",
        *,
        adapter: HerdrAdapter,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        admission: RepairAdmissionFacts,
        conversation: DeveloperConversationFacts,
        developer_launch_operation_id: OperationId,
    ) -> DeveloperConversationFacts:
        """Derive conversation reuse solely from live and durable identities."""

        _verify_repair_admission(owner, cohort, bundle, admission)
        launch = owner.snapshot.operations.get(str(developer_launch_operation_id))
        if launch is None or launch.get("status") not in {"verified", "adopted"}:
            return replace(
                conversation,
                identity_exact=False,
                certification_unchanged=False,
                prior_change_accepted=False,
                workspace_exact=False,
                scope_exact=False,
                terminal_idle=False,
                no_ambiguous_state=False,
                reconciliation_operation_id=None,
            )
        launch_intent = owner.read_operation_intent(
            developer_launch_operation_id
        )
        launch_receipt = owner.read_operation_receipt(
            developer_launch_operation_id
        )
        try:
            terminal = adapter.get_terminal(conversation.terminal_address)
        except HerdrAdapterError:
            return replace(
                conversation,
                identity_exact=False,
                certification_unchanged=False,
                prior_change_accepted=False,
                workspace_exact=False,
                scope_exact=False,
                terminal_idle=False,
                no_ambiguous_state=False,
                reconciliation_operation_id=None,
            )
        labels = launch_intent.get("labels")
        bootstrap = launch_intent.get("provider_bootstrap")
        identity_exact = (
            launch_receipt is not None
            and launch_intent.get("action") == "terminal_launch"
            and adapter.welcome.core_id == conversation.core_id
            and launch_receipt.get("core_id") == conversation.core_id
            and launch_receipt.get("core_namespace") == conversation.session_id
            and launch_receipt.get("terminal_address")
            == conversation.terminal_address
            and launch_receipt.get("provider_session_id")
            == conversation.provider_session_id
            and terminal.address == conversation.terminal_address
            and terminal.name == launch_intent.get("terminal_name")
            and terminal.template == launch_intent.get("template")
            and isinstance(labels, Mapping)
            and dict(terminal.labels) == dict(labels)
            and conversation.turn_boundary == f"turn-{terminal.turn}"
        )
        certification_unchanged = (
            isinstance(bootstrap, Mapping)
            and bootstrap.get("certification_key_digest")
            == conversation.certification_digest
        )
        prior_change_accepted = True
        try:
            _verify_durable_change_artifact(owner, cohort)
        except BugLoopError:
            prior_change_accepted = False
        required_paths = {
            str(item["path"])
            for item in bundle.required
            if item.get("path") is not None
        }
        scope_exact = required_paths <= set(cohort.owned_source_paths)
        workspace_exact = (
            admission.context_exact
            and admission.ownership_exact
            and admission.capabilities_valid
        )
        terminal_idle = terminal.state == "live" and terminal.status == "idle"
        no_ambiguous_state = (
            terminal.reported
            and terminal.status_facts is not None
            and terminal.status_facts.kind
            not in {"auth", "blocked", "error", "question"}
        )
        observed = replace(
            conversation,
            identity_exact=identity_exact,
            certification_unchanged=certification_unchanged,
            prior_change_accepted=prior_change_accepted,
            workspace_exact=workspace_exact,
            scope_exact=scope_exact,
            terminal_idle=terminal_idle,
            no_ambiguous_state=no_ambiguous_state,
            reconciliation_operation_id=None,
        )
        if not observed.reusable():
            return observed
        intent: dict[str, JsonValue] = {
            "action": "developer_conversation_reconciliation",
            "cohort_id": cohort.cohort_id,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "context_digest": cohort.context_digest,
            "core_id": observed.core_id,
            "session_id": observed.session_id,
            "terminal_address": observed.terminal_address,
            "provider_session_id": observed.provider_session_id,
            "turn_boundary": observed.turn_boundary,
            "certification_digest": observed.certification_digest,
        }
        operation_id = _next_reconciliation_operation_id(
            owner,
            run_id=cohort.run_id,
            stage_id="fix",
            attempt_number=bundle.repair_cycle + 1,
            action_kind="developer_conversation_reconciliation",
            first_ordinal=1,
            ordinal_step=1,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        existing = owner.snapshot.operations.get(str(operation_id))
        if existing is None:
            owner.prepare_operation(
                operation_id,
                intent,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            owner.record_receipt(
                operation_id,
                outcome="verified",
                receipt={**intent, "verified": True},
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        else:
            receipt = owner.read_operation_receipt(operation_id)
            intent_matches = (
                _thaw_json(owner.read_operation_intent(operation_id)) == intent
            )
            if existing.get("status") == "prepared" and receipt is None and intent_matches:
                owner.record_receipt(
                    operation_id,
                    outcome="verified",
                    receipt={**intent, "verified": True},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            elif (
                existing.get("status") not in {"verified", "adopted"}
                or not intent_matches
                or receipt is None
                or not _reconciliation_receipt_matches(receipt, intent)
            ):
                return replace(observed, reconciliation_operation_id=None)
        return replace(
            observed, reconciliation_operation_id=str(operation_id)
        )

    def prepare_repair(
        self,
        owner: "RunMutation",
        *,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        admission: RepairAdmissionFacts,
        task: RepairTaskSpec,
        conversation: DeveloperConversationFacts | None,
    ) -> RepairDecision:
        durable_bundle = owner.read_loop_record(
            f"repair_bundle/{bundle.bundle_digest}"
        )
        if _thaw_json(durable_bundle) != _thaw_json(bundle.record):
            raise BugLoopError(
                "repair_bundle_invalid",
                "repair bundle does not match its immutable Run record",
            )
        _verify_repair_admission(owner, cohort, bundle, admission)
        durable_conversation = conversation
        if conversation is not None and conversation.reusable():
            if not _developer_conversation_is_durable(owner, cohort, conversation):
                durable_conversation = None
        decision = self._planner.plan_repair(
            cohort=cohort,
            bundle=bundle,
            admission=admission,
            task=task,
            conversation=durable_conversation,
        )
        if decision.action != "launch_repair" or decision.task is None:
            return decision
        owner.publish_loop_record(
            f"repair_task/{cohort.cohort_id}/{decision.repair_cycle}",
            decision.task.record,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return decision

    def record_sibling_disposition(
        self, owner: "RunMutation", disposition: SiblingDisposition
    ) -> None:
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(
                f"validation_cohort/{disposition.cohort_id}"
            )
        )
        terminal_address = disposition.terminal_facts.get("terminal_address")
        if not isinstance(terminal_address, str) or not terminal_address:
            raise BugLoopError(
                "teardown_failed",
                "terminal disposition requires the exact terminal address",
            )
        receipt_facts: list[JsonValue] = []
        terminal_stop_verified = False
        external_state_reconciled = False
        required_external_facts = (
            "processes_stopped",
            "leases_released",
            "devices_restored",
            "generated_outputs_reconciled",
        )
        for operation_text in disposition.operation_ids:
            operation_id = OperationId.parse(operation_text)
            operation = owner.snapshot.operations.get(operation_text)
            intent = owner.read_operation_intent(operation_id)
            receipt = owner.read_operation_receipt(operation_id)
            if (
                operation is None
                or operation.get("status") not in {"verified", "adopted"}
                or receipt is None
            ):
                raise BugLoopError(
                    "teardown_failed",
                    "terminal disposition operation is not durably verified",
                )
            action = intent.get("action")
            receipt_address = receipt.get("terminal_address")
            address_matches = (
                receipt_address == terminal_address
                and intent.get("terminal_address") == terminal_address
            )
            provenance_matches = (
                intent.get("cohort_id") == disposition.cohort_id
                and intent.get("role") == disposition.role
                and intent.get("attempt_number") == disposition.attempt_number
                and intent.get("candidate_fingerprint")
                == cohort.candidate_fingerprint
                and intent.get("context_digest") == cohort.context_digest
            )
            stopped = (
                action == "terminal_interrupt"
                and receipt.get("outcome") in {"stopped", "finished"}
            ) or (
                action == "terminal_kill"
                and receipt.get("observed_state") == "finished"
            )
            terminal_stop_verified = terminal_stop_verified or (
                address_matches and provenance_matches and stopped
            )
            external_facts = receipt.get("facts")
            if (
                action == "test_external_state_reconciliation"
                and address_matches
                and provenance_matches
                and isinstance(external_facts, Mapping)
                and all(external_facts.get(key) is True for key in required_external_facts)
            ):
                external_state_reconciled = True
            receipt_facts.append(
                {
                    "operation_id": operation_text,
                    "status": operation.get("status"),
                    "intent": _thaw_json(intent),
                    "receipt": _thaw_json(receipt),
                }
            )
        if not terminal_stop_verified:
            raise BugLoopError(
                "teardown_failed",
                "terminal disposition has no verified terminal stop receipt",
            )
        external_state_safe = disposition.role != "test" or external_state_reconciled
        owner.publish_loop_record(
            f"validation_disposition/{disposition.cohort_id}/{disposition.role}/{disposition.attempt_number}",
            {
                "schema": "herdr-flow.validation-disposition@1",
                "role": disposition.role,
                "cohort_id": disposition.cohort_id,
                "attempt_number": disposition.attempt_number,
                "classification": disposition.classification,
                "teardown_verified": True,
                "external_state_safe": external_state_safe,
                "reason_code": disposition.reason_code,
                "terminal_facts": _thaw_json(disposition.terminal_facts),
                "operation_ids": list(disposition.operation_ids),
                "operation_receipts": receipt_facts,
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )

    def teardown_validation_sibling(
        self,
        owner: "RunMutation",
        *,
        adapter: HerdrAdapter,
        cohort_id: str,
        role: str,
        attempt_number: int,
        terminal_address: str,
        classification: str = "terminally_classified",
        reason_code: str | None = None,
        external_state_facts: Mapping[str, JsonValue] | None = None,
        interrupt_timeout: float = 10.0,
    ) -> None:
        """Stop one exact sibling and persist the disposition used by the Gate."""

        if role not in _SIBLING_ROLES:
            raise BugLoopError(
                "validation_sibling_invalid", "terminal disposition role is invalid"
            )
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort_id}")
        )
        interrupt_id = derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=cohort.run_id,
            stage_id=f"{role}-teardown",
            attempt_number=attempt_number,
            action_kind="terminal_interrupt",
            action_ordinal=1,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        interrupt_intent: dict[str, JsonValue] = {
            "action": "terminal_interrupt",
            "reason": "mandatory_teardown",
            "cohort_id": cohort.cohort_id,
            "role": role,
            "attempt_number": attempt_number,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "context_digest": cohort.context_digest,
            "terminal_address": terminal_address,
        }
        operation = owner.snapshot.operations.get(str(interrupt_id))
        if operation is None:
            owner.prepare_operation(
                interrupt_id,
                interrupt_intent,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            try:
                interrupted = adapter.interrupt_terminal(
                    terminal_address, timeout=interrupt_timeout
                )
            except (HerdrAdapterError, HerdrConnectionError) as error:
                raise BugLoopError(
                    "terminal_ambiguous",
                    f"{role} terminal interrupt outcome is unknown: {error}",
                ) from error
            stopped = interrupted.outcome in {"stopped", "finished"}
            owner.record_receipt(
                interrupt_id,
                outcome="verified",
                receipt={
                    **interrupt_intent,
                    "outcome": interrupted.outcome,
                    "key": interrupted.key,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        else:
            if _thaw_json(owner.read_operation_intent(interrupt_id)) != interrupt_intent:
                raise BugLoopError(
                    "terminal_ambiguous", "sibling teardown intent changed"
                )
            receipt = owner.read_operation_receipt(interrupt_id)
            if receipt is None:
                try:
                    terminal = adapter.get_terminal(terminal_address)
                except (HerdrAdapterError, HerdrConnectionError) as error:
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} terminal recovery probe is unknown: {error}",
                    ) from error
                if terminal.state != "finished":
                    raise BugLoopError(
                        "terminal_ambiguous",
                        "sibling interrupt may have occurred but is not durable",
                    )
                owner.record_receipt(
                    interrupt_id,
                    outcome="adopted",
                    receipt={
                        **interrupt_intent,
                        "outcome": "finished",
                        "observed_state": terminal.state,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
        interrupt_receipt = owner.read_operation_receipt(interrupt_id)
        if interrupt_receipt is None:
            raise BugLoopError("terminal_ambiguous", "missing interrupt receipt")
        operation_ids = [str(interrupt_id)]
        if interrupt_receipt.get("outcome") not in {"stopped", "finished"}:
            kill_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id=cohort.run_id,
                stage_id=f"{role}-teardown",
                attempt_number=attempt_number,
                action_kind="terminal_kill",
                action_ordinal=1,
                subject_fingerprint=cohort.candidate_fingerprint,
                input_digest=cohort.context_digest,
            )
            kill_intent: dict[str, JsonValue] = {
                "action": "terminal_kill",
                "reason": "mandatory_teardown",
                "cohort_id": cohort.cohort_id,
                "role": role,
                "attempt_number": attempt_number,
                "candidate_fingerprint": cohort.candidate_fingerprint,
                "context_digest": cohort.context_digest,
                "terminal_address": terminal_address,
            }
            kill_operation = owner.snapshot.operations.get(str(kill_id))
            if kill_operation is None:
                owner.prepare_operation(
                    kill_id,
                    kill_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                try:
                    killed = adapter.kill_terminal(terminal_address)
                except (HerdrAdapterError, HerdrConnectionError) as error:
                    raise BugLoopError(
                        "terminal_ambiguous",
                        f"{role} terminal kill outcome is unknown: {error}",
                    ) from error
                owner.record_receipt(
                    kill_id,
                    outcome="verified" if killed.state == "finished" else "failed",
                    receipt={
                        **kill_intent,
                        "observed_state": killed.state,
                        "observed_status": killed.status,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            kill_receipt = owner.read_operation_receipt(kill_id)
            if kill_receipt is None or kill_receipt.get("observed_state") != "finished":
                raise BugLoopError(
                    "teardown_failed", f"{role} terminal did not stop"
                )
            operation_ids.append(str(kill_id))
        if role == "test" and external_state_facts is not None:
            required_external_facts = (
                "processes_stopped",
                "leases_released",
                "devices_restored",
                "generated_outputs_reconciled",
            )
            facts_value = {
                key: external_state_facts.get(key) for key in required_external_facts
            }
            if any(type(value) is not bool for value in facts_value.values()):
                raise BugLoopError(
                    "external_state_unknown",
                    "Tester external-state reconciliation facts are incomplete",
                )
            external_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id=cohort.run_id,
                stage_id="test-teardown",
                attempt_number=attempt_number,
                action_kind="test_external_state_reconciliation",
                action_ordinal=1,
                subject_fingerprint=cohort.candidate_fingerprint,
                input_digest=cohort.context_digest,
            )
            external_intent: dict[str, JsonValue] = {
                "action": "test_external_state_reconciliation",
                "reason": "mandatory_teardown",
                "cohort_id": cohort.cohort_id,
                "role": role,
                "attempt_number": attempt_number,
                "candidate_fingerprint": cohort.candidate_fingerprint,
                "context_digest": cohort.context_digest,
                "terminal_address": terminal_address,
                "required_facts": list(required_external_facts),
            }
            external_operation = owner.snapshot.operations.get(str(external_id))
            if external_operation is None:
                owner.prepare_operation(
                    external_id,
                    external_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                external_safe = all(value is True for value in facts_value.values())
                owner.record_receipt(
                    external_id,
                    outcome="verified" if external_safe else "failed",
                    receipt={
                        **external_intent,
                        "terminal_address": terminal_address,
                        "facts": facts_value,
                        "verified": external_safe,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            operation_ids.append(str(external_id))
        facts: dict[str, JsonValue] = {
            "terminal_address": terminal_address,
            "state": "finished",
            "teardown": "verified",
        }
        if external_state_facts is not None:
            facts.update(_thaw_json(external_state_facts))
        self.record_sibling_disposition(
            owner,
            SiblingDisposition(
                role=role,
                cohort_id=cohort_id,
                classification=classification,
                reason_code=reason_code,
                terminal_facts=facts,
                operation_ids=tuple(operation_ids),
                attempt_number=attempt_number,
            ),
        )

    def record_repair_launch(
        self,
        owner: "RunMutation",
        *,
        cohort_id: str,
        repair_cycle: int,
        launch_operation_id: OperationId,
        delivery_operation_id: OperationId,
    ) -> RepairLaunchRecord:
        task_key = f"repair_task/{cohort_id}/{repair_cycle}"
        task_record = owner.read_loop_record(task_key)
        if (
            task_record.get("schema") != "herdr-flow.repair-task@1"
            or task_record.get("cohort_id") != cohort_id
            or task_record.get("repair_cycle") != repair_cycle
        ):
            raise BugLoopError(
                "repair_launch_invalid", "repair task identity is invalid"
            )
        launch_operation = owner.snapshot.operations.get(str(launch_operation_id))
        delivery_operation = owner.snapshot.operations.get(str(delivery_operation_id))
        launch_intent = owner.read_operation_intent(launch_operation_id)
        delivery_intent = owner.read_operation_intent(delivery_operation_id)
        launch_receipt = owner.read_operation_receipt(launch_operation_id)
        delivery_receipt = owner.read_operation_receipt(delivery_operation_id)
        task_reference = owner.snapshot.loop_records.get(task_key)
        if (
            launch_operation is None
            or delivery_operation is None
            or launch_operation.get("status") not in {"verified", "adopted"}
            or delivery_operation.get("status") not in {"verified", "adopted"}
            or launch_receipt is None
            or delivery_receipt is None
            or not isinstance(task_reference, Mapping)
        ):
            raise BugLoopError(
                "repair_launch_invalid",
                "repair launch and first delivery require durable operation receipts",
            )
        labels = launch_intent.get("labels")
        first_message = delivery_receipt.get("first_message")
        exact_reuse_turn = True
        if launch_intent.get("action") == "terminal_reuse":
            reconciliation_text = launch_intent.get(
                "conversation_reconciliation_operation_id"
            )
            try:
                reconciliation_id = OperationId.parse(reconciliation_text)  # type: ignore[arg-type]
                reconciliation_intent = owner.read_operation_intent(
                    reconciliation_id
                )
            except (ValueError, TypeError):
                exact_reuse_turn = False
            else:
                boundary = reconciliation_intent.get("turn_boundary")
                turn = first_message.get("turn") if isinstance(first_message, Mapping) else None
                exact_reuse_turn = (
                    isinstance(boundary, str)
                    and boundary.startswith("turn-")
                    and boundary.removeprefix("turn-").isdigit()
                    and type(turn) is int
                    and turn == int(boundary.removeprefix("turn-")) + 1
                )
        attempt_id = task_record.get("attempt_id")
        attempt_parts = attempt_id.split("/") if isinstance(attempt_id, str) else []
        if (
            launch_intent.get("action") not in {"terminal_launch", "terminal_reuse"}
            or not isinstance(labels, Mapping)
            or len(attempt_parts) != 2
            or attempt_parts[0] != "fix"
            or not attempt_parts[1].isdigit()
            or labels.get("run") != task_record.get("run_id")
            or labels.get("role") != "developer"
            or labels.get("stage") != attempt_parts[0]
            or labels.get("attempt") != attempt_parts[1]
            or delivery_intent.get("action") != "repair_task_delivery"
            or delivery_intent.get("launch_operation_id")
            != str(launch_operation_id)
            or delivery_intent.get("repair_task_reference")
            != task_reference.get("path")
            or delivery_intent.get("repair_task_digest")
            != task_reference.get("digest")
            or delivery_intent.get("task_content_digest")
            != str(
                Sha256Digest.from_bytes(
                    canonical_json_bytes(_thaw_json(task_record))
                )
            )
            or launch_receipt.get("verified") is not True
            or not isinstance(launch_receipt.get("terminal_address"), str)
            or not isinstance(first_message, Mapping)
            or first_message.get("sent") is not True
            or first_message.get("started") is False
            or not exact_reuse_turn
            or delivery_receipt.get("verified") is not True
            or delivery_receipt.get("terminal_address")
            != launch_receipt.get("terminal_address")
        ):
            raise BugLoopError(
                "repair_launch_invalid",
                "repair cycle requires a verified semantic launch and first delivery",
            )
        launch_key = f"repair_launch/{cohort_id}/{repair_cycle}"
        reference = owner.publish_loop_record(
            launch_key,
            {
                "schema": "herdr-flow.repair-launch@1",
                "cohort_id": cohort_id,
                "repair_cycle": repair_cycle,
                "task_reference": task_reference["path"],
                "task_digest": task_reference["digest"],
                "launch_operation_id": str(launch_operation_id),
                "delivery_operation_id": str(delivery_operation_id),
                "launch_receipt": _thaw_json(launch_receipt),
                "delivery_receipt": _thaw_json(delivery_receipt),
                "cycle_consumed": True,
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return RepairLaunchRecord(
            repair_cycle=repair_cycle,
            consumed=True,
            task_reference=str(task_reference["path"]),
            launch_reference=reference.path,
            launch_digest=str(reference.digest),
        )

    def launch_repair(
        self,
        owner: "RunMutation",
        *,
        adapter: HerdrAdapter,
        cohort: ValidationCohort,
        bundle: FeedbackBundle,
        admission: RepairAdmissionFacts,
        repair_cycle: int,
        template: str,
        working_directory: Path,
        terminal_name: str,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        developer_launch_operation_id: OperationId,
        conversation: DeveloperConversationFacts | None = None,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> ValidationSiblingLaunch:
        """Launch one admitted repair task and durably bind first delivery."""

        durable_cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort.cohort_id}")
        )
        if durable_cohort.record != cohort.record:
            raise BugLoopError(
                "repair_launch_invalid", "repair Cohort is not the durable Cohort"
            )
        task_key = f"repair_task/{cohort.cohort_id}/{repair_cycle}"
        task_record = owner.read_loop_record(task_key)
        attempt_id = task_record.get("attempt_id")
        attempt_parts = attempt_id.split("/") if isinstance(attempt_id, str) else []
        if (
            task_record.get("schema") != "herdr-flow.repair-task@1"
            or task_record.get("cohort_id") != cohort.cohort_id
            or task_record.get("repair_cycle") != repair_cycle
            or len(attempt_parts) != 2
            or attempt_parts[0] != "fix"
            or not attempt_parts[1].isdigit()
        ):
            raise BugLoopError(
                "repair_launch_invalid", "durable repair task is invalid"
            )
        attempt_number = int(attempt_parts[1])
        delivery_operation_id = derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=cohort.run_id,
            stage_id="fix",
            attempt_number=attempt_number,
            action_kind="repair_task_delivery",
            action_ordinal=1,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        delivery_operation = owner.snapshot.operations.get(
            str(delivery_operation_id)
        )
        if delivery_operation is not None and delivery_operation.get(
            "status"
        ) in {"verified", "adopted"}:
            for launch_kind in ("terminal_reuse", "terminal_launch"):
                adopted_launch_id = derive_operation_id(
                    operation_id_version="herdr-flow.operation-id@1",
                    run_id=cohort.run_id,
                    stage_id="fix",
                    attempt_number=attempt_number,
                    action_kind=launch_kind,
                    action_ordinal=1,
                    subject_fingerprint=cohort.candidate_fingerprint,
                    input_digest=cohort.context_digest,
                )
                launch_operation = owner.snapshot.operations.get(
                    str(adopted_launch_id)
                )
                launch_receipt = owner.read_operation_receipt(adopted_launch_id)
                delivery_receipt = owner.read_operation_receipt(
                    delivery_operation_id
                )
                terminal_address = (
                    launch_receipt.get("terminal_address")
                    if launch_receipt is not None
                    else None
                )
                if (
                    launch_operation is not None
                    and launch_operation.get("status") in {"verified", "adopted"}
                    and delivery_receipt is not None
                    and delivery_receipt.get("verified") is True
                    and isinstance(terminal_address, str)
                ):
                    self.record_repair_launch(
                        owner,
                        cohort_id=cohort.cohort_id,
                        repair_cycle=repair_cycle,
                        launch_operation_id=adopted_launch_id,
                        delivery_operation_id=delivery_operation_id,
                    )
                    return ValidationSiblingLaunch(
                        role="fix",
                        attempt_number=attempt_number,
                        terminal_address=terminal_address,
                        reconciliation_operation_id=None,
                        launch_operation_id=str(adopted_launch_id),
                        delivery_operation_id=str(delivery_operation_id),
                    )
        if delivery_operation is not None:
            raise BugLoopError(
                "terminal_ambiguous",
                "repair delivery exists without a complete verified launch binding",
            )
        if owner.snapshot.desired_action == "cancel_requested":
            raise BugLoopError(
                "cancel_requested", "cancelled Run cannot launch a repair"
            )
        fresh_admission = self.reconcile_repair_admission(
            owner,
            cohort=cohort,
            bundle=bundle,
            facts=replace(admission, reconciliation_operation_id=None),
            baseline=baseline,
            project=project,
            ownership=ownership,
            candidate=candidate,
            developer_launch_operation_id=developer_launch_operation_id,
            generated_receipt=generated_receipt,
        )
        reusable_conversation: DeveloperConversationFacts | None = None
        if conversation is not None:
            observed = self.reconcile_developer_conversation(
                owner,
                adapter=adapter,
                cohort=cohort,
                bundle=bundle,
                admission=fresh_admission,
                conversation=conversation,
                developer_launch_operation_id=developer_launch_operation_id,
            )
            if observed.reusable() and observed.reconciliation_operation_id is not None:
                reusable_conversation = observed

        task_reference = owner.snapshot.loop_records.get(task_key)
        if (
            task_record.get("schema") != "herdr-flow.repair-task@1"
            or task_record.get("cohort_id") != cohort.cohort_id
            or task_record.get("repair_cycle") != repair_cycle
            or len(attempt_parts) != 2
            or attempt_parts[0] != "fix"
            or not attempt_parts[1].isdigit()
            or not isinstance(task_reference, Mapping)
        ):
            raise BugLoopError(
                "repair_launch_invalid", "durable repair task is invalid"
            )
        task_value = _thaw_json(task_record)
        task_content = canonical_json_bytes(task_value).decode("utf-8")
        task_digest = str(Sha256Digest.from_bytes(task_content.encode("utf-8")))
        labels = {
            "workflow": cohort.workflow_identity.split("@", 1)[0],
            "run": cohort.run_id,
            "stage": "fix",
            "attempt": str(attempt_number),
            "role": "developer",
        }
        reuse = reusable_conversation is not None
        launch_operation_id = derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=cohort.run_id,
            stage_id="fix",
            attempt_number=attempt_number,
            action_kind="terminal_reuse" if reuse else "terminal_launch",
            action_ordinal=1,
            subject_fingerprint=cohort.candidate_fingerprint,
            input_digest=cohort.context_digest,
        )
        launch_intent: dict[str, JsonValue] = {
            "action": "terminal_reuse" if reuse else "terminal_launch",
            "cohort_id": cohort.cohort_id,
            "repair_cycle": repair_cycle,
            "template": template,
            "terminal_name": terminal_name,
            "working_directory": str(working_directory),
            "task_digest": task_digest,
            "delivery_mode": "send" if reuse else "first_message",
            "conversation_reconciliation_operation_id": (
                reusable_conversation.reconciliation_operation_id
                if reusable_conversation is not None
                else None
            ),
            "labels": labels,
        }
        delivery_intent: dict[str, JsonValue] = {
            "action": "repair_task_delivery",
            "launch_operation_id": str(launch_operation_id),
            "repair_task_reference": task_reference.get("path"),
            "repair_task_digest": task_reference.get("digest"),
            "task_content_digest": task_digest,
            "delivery_mode": "send" if reuse else "first_message",
        }
        existing = owner.snapshot.operations.get(str(launch_operation_id))
        existing_delivery = owner.snapshot.operations.get(
            str(delivery_operation_id)
        )
        may_execute = existing is None or (
            not reuse
            and existing.get("status") == "prepared"
            and existing_delivery is None
        )
        if may_execute:
            if existing is None:
                owner.prepare_operation(
                    launch_operation_id,
                    launch_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            elif _thaw_json(
                owner.read_operation_intent(launch_operation_id)
            ) != launch_intent:
                raise BugLoopError(
                    "terminal_ambiguous", "repair launch intent changed"
                )
            if existing_delivery is None:
                owner.prepare_operation(
                    delivery_operation_id,
                    delivery_intent,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            try:
                if reusable_conversation is not None:
                    terminal_address = reusable_conversation.terminal_address
                    owner.record_receipt(
                        launch_operation_id,
                        outcome="verified",
                        receipt={
                            **launch_intent,
                            "verified": True,
                            "terminal_address": terminal_address,
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    sent = adapter.send_terminal(
                        terminal_address,
                        task_content,
                        force=False,
                        expected_status="idle",
                        wait=False,
                    )
                    boundary = reusable_conversation.turn_boundary
                    expected_turn = (
                        int(boundary.removeprefix("turn-")) + 1
                        if boundary.startswith("turn-")
                        and boundary.removeprefix("turn-").isdigit()
                        else -1
                    )
                    first_message: dict[str, JsonValue] = {
                        "sent": True,
                        "started": sent.started,
                        "turn": sent.turn,
                        "status": sent.status,
                    }
                    if sent.turn != expected_turn or sent.started is False:
                        owner.record_receipt(
                            delivery_operation_id,
                            outcome="failed",
                            receipt={
                                **delivery_intent,
                                "verified": False,
                                "terminal_address": terminal_address,
                                "first_message": first_message,
                                "reason_code": "terminal_ambiguous",
                                "expected_turn": expected_turn,
                            },
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )
                        raise BugLoopError(
                            "terminal_ambiguous",
                            "reused Developer conversation crossed its exact turn boundary",
                        )
                else:
                    launched = adapter.run_template(
                        template=template,
                        task=task_content,
                        cwd=working_directory,
                        name=terminal_name,
                        parent=None,
                        labels=labels,
                    )
                    terminal_address = launched.terminal.address
                    first_message = {
                        "sent": launched.first_message.sent,
                        "started": launched.first_message.started,
                        "turn": launched.first_message.turn,
                    }
                self._crash("after_repair_delivery")
            except HerdrAdapterError as error:
                if reusable_conversation is not None:
                    terminal_address = reusable_conversation.terminal_address
                    launch_observed = True
                else:
                    terminal_address = error.facts.get("address")
                    launch_observed = isinstance(terminal_address, str)
                    owner.record_receipt(
                        launch_operation_id,
                        outcome="verified" if launch_observed else "failed",
                        receipt={
                            **launch_intent,
                            "verified": launch_observed,
                            "terminal_address": (
                                terminal_address if launch_observed else None
                            ),
                            "reason_code": error.reason_code,
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                owner.record_receipt(
                    delivery_operation_id,
                    outcome="ambiguous" if launch_observed else "failed",
                    receipt={
                        **delivery_intent,
                        "verified": False,
                        "terminal_address": (
                            terminal_address if launch_observed else None
                        ),
                        "reason_code": error.reason_code,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                raise BugLoopError(error.reason_code, str(error)) from error
            if reusable_conversation is None:
                owner.record_receipt(
                    launch_operation_id,
                    outcome="verified",
                    receipt={
                        **launch_intent,
                        "verified": True,
                        "terminal_address": terminal_address,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            owner.record_receipt(
                delivery_operation_id,
                outcome="verified",
                receipt={
                    **delivery_intent,
                    "verified": True,
                    "terminal_address": terminal_address,
                    "first_message": first_message,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            self._crash("after_repair_delivery_receipt")
        else:
            if existing_delivery is None:
                raise BugLoopError(
                    "terminal_ambiguous",
                    "repair launch has no durable delivery intent",
                )
            if (
                _thaw_json(owner.read_operation_intent(launch_operation_id))
                != launch_intent
                or _thaw_json(owner.read_operation_intent(delivery_operation_id))
                != delivery_intent
            ):
                raise BugLoopError(
                    "terminal_ambiguous", "repair launch intent changed"
                )
            launch_receipt = owner.read_operation_receipt(launch_operation_id)
            delivery_receipt = owner.read_operation_receipt(delivery_operation_id)
            terminal_address = (
                launch_receipt.get("terminal_address")
                if launch_receipt is not None
                else None
            )
            if (
                existing.get("status") not in {"verified", "adopted"}
                or delivery_receipt is None
                or delivery_receipt.get("verified") is not True
                or not isinstance(terminal_address, str)
            ):
                raise BugLoopError(
                    "terminal_ambiguous", "repair launch receipts are incomplete"
                )
        self.record_repair_launch(
            owner,
            cohort_id=cohort.cohort_id,
            repair_cycle=repair_cycle,
            launch_operation_id=launch_operation_id,
            delivery_operation_id=delivery_operation_id,
        )
        return ValidationSiblingLaunch(
            role="fix",
            attempt_number=attempt_number,
            terminal_address=terminal_address,
            reconciliation_operation_id=None,
            launch_operation_id=str(launch_operation_id),
            delivery_operation_id=str(delivery_operation_id),
        )

    def reconcile_commit_readiness(
        self,
        owner: "RunMutation",
        *,
        cohort_id: str,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> BugLoopPlan:
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort_id}")
        )
        cohort_keys = [
            key
            for key in owner.snapshot.loop_records
            if key.startswith("validation_cohort/")
        ]
        if not cohort_keys or cohort_keys[-1] != f"validation_cohort/{cohort_id}":
            raise BugLoopError(
                "commit_mismatch", "Commit readiness requires the latest Cohort"
            )
        observed_workspace_set_digest = str(
            WorkspaceSetInspector.identity_digest(baseline)
        )
        if observed_workspace_set_digest != cohort.workspace_set_digest:
            raise BugLoopError(
                "workspace_dependency_drift",
                "Workspace Set identity does not match the passing Cohort",
            )
        if str(candidate.fingerprint) != cohort.candidate_fingerprint:
            raise BugLoopError(
                "commit_mismatch",
                "current candidate fingerprint does not match the passing Cohort",
            )
        WorkspaceSetInspector.verify(
            baseline,
            project,
            ownership,
            candidate,
            generated_receipt=generated_receipt,
        )
        retry_count = sum(
            1
            for key in owner.snapshot.loop_records
            if key.startswith(f"test_retry/{cohort_id}/")
        )
        siblings = _validation_siblings(owner, cohort_id, retry_count)
        test_result = siblings.get("test")
        if test_result is None:
            raise BugLoopError(
                "commit_mismatch", "passing Test Artifact is missing"
            )
        test_disposition_key = (
            f"validation_disposition/{cohort_id}/test/{test_result.attempt_number}"
        )
        if test_disposition_key not in owner.snapshot.loop_records:
            raise BugLoopError(
                "external_state_unknown",
                "Tester teardown must be durably reconciled before Commit",
            )
        test_disposition = _disposition_from_record(
            owner.read_loop_record(test_disposition_key)
        )
        if not test_disposition.teardown_verified:
            raise BugLoopError(
                "teardown_failed", "Tester teardown is not verified"
            )
        if not test_disposition.external_state_safe:
            raise BugLoopError(
                "external_state_unknown",
                "Tester external process, lease, device, or output restoration is not verified",
            )
        if set(siblings) != set(_SIBLING_ROLES):
            raise BugLoopError(
                "commit_mismatch", "passing sibling Artifact is missing"
            )
        counters = GateCounters(
            environment_retry=retry_count,
            repair_cycle=cohort.repair_cycle,
        )
        plan = self._planner.plan_validation(
            cohort=cohort,
            siblings=siblings,
            counters=counters,
            readiness=CommitReadinessFacts(
                workspace_exact=True,
                git_exact=True,
                dependencies_exact=True,
                external_state_safe=True,
                teardown_verified=True,
            ),
        )
        if plan.action != "ready_for_commit":
            raise BugLoopError(
                plan.reason_code or "commit_mismatch",
                "reconciled state is not ready for Commit",
            )
        reference = owner.publish_loop_record(
            f"commit_reconciliation/{cohort_id}",
            {
                "schema": "herdr-flow.commit-reconciliation@1",
                "cohort_id": cohort_id,
                "candidate_fingerprint": cohort.candidate_fingerprint,
                "project_digest": str(baseline.project_digest),
                "workspace_set_digest": observed_workspace_set_digest,
                "workspace_verified": True,
                "git_and_index_verified": True,
                "dependencies_verified": True,
                "external_state_safe": True,
                "teardown_disposition": {
                    "role": "test",
                    "classification": test_disposition.classification,
                    "terminal_facts": _thaw_json(test_disposition.terminal_facts),
                },
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return replace(
            plan,
            record_reference=reference.path,
            record_digest=str(reference.digest),
        )

    @staticmethod
    def repair_cycle_consumed(
        owner: "RunMutation", cohort_id: str, repair_cycle: int
    ) -> bool:
        return f"repair_launch/{cohort_id}/{repair_cycle}" in owner.snapshot.loop_records

    def advance_validation(
        self,
        owner: "RunMutation",
        cohort_id: str,
        sibling: SiblingResult | None,
        *,
        counters: GateCounters,
    ) -> BugLoopPlan:
        cohort = ValidationCohort.from_record(
            owner.read_loop_record(f"validation_cohort/{cohort_id}")
        )
        retry_prefix = f"test_retry/{cohort_id}/"
        retry_count = sum(
            1 for key in owner.snapshot.loop_records if key.startswith(retry_prefix)
        )
        if (
            counters.repair_cycle != cohort.repair_cycle
            or counters.environment_retry != retry_count
        ):
            raise BugLoopError(
                "gate_counter_invalid",
                "caller counters do not match durable Bug-loop records",
            )
        if sibling is not None:
            if sibling.cohort_id != cohort_id:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "sibling Cohort does not match requested Cohort",
                )
            _verify_durable_sibling(owner, sibling)
            if sibling.role == "test":
                disposition_key = (
                    f"validation_disposition/{cohort_id}/test/"
                    f"{sibling.attempt_number}"
                )
                if disposition_key not in owner.snapshot.loop_records:
                    raise BugLoopError(
                        "teardown_failed",
                        "Test Artifact cannot be accepted before mandatory teardown",
                    )
                disposition = _disposition_from_record(
                    owner.read_loop_record(disposition_key)
                )
                if (
                    not disposition.teardown_verified
                    or not disposition.external_state_safe
                ):
                    raise BugLoopError(
                        "external_state_unknown",
                        "Test teardown and external-state restoration are not verified",
                    )
            owner.publish_loop_record(
                f"validation_sibling/{cohort_id}/{sibling.role}/{sibling.attempt_number}",
                _sibling_record(sibling),
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        siblings = _validation_siblings(owner, cohort_id, retry_count)
        format_repair = max(
            (
                result.artifact.format_repairs_used
                for result in siblings.values()
            ),
            default=0,
        )
        if counters.format_repair != format_repair:
            raise BugLoopError(
                "gate_counter_invalid",
                "format repair counter does not match accepted sibling Artifacts",
            )
        authoritative_counters = GateCounters(
            format_repair=format_repair,
            environment_retry=retry_count,
            repair_cycle=cohort.repair_cycle,
        )
        dispositions = _validation_dispositions(owner, cohort_id, retry_count)
        if owner.snapshot.desired_action == "cancel_requested":
            represented = set(siblings) | set(dispositions)
            pending = tuple(role for role in _SIBLING_ROLES if role not in dispositions)
            if not pending and all(
                disposition.teardown_verified
                and (role != "test" or disposition.external_state_safe)
                for role, disposition in dispositions.items()
            ):
                owner.publish_loop_record(
                    f"validation_cancelled/{cohort_id}",
                    {
                        "schema": "herdr-flow.validation-cancelled@1",
                        "cohort_id": cohort_id,
                        "desired_action": "cancel_requested",
                        "represented_roles": list(sorted(represented)),
                        "teardown_verified": True,
                    "external_state_safe": True,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return BugLoopPlan(
                    action="cancelled",
                    cohort_id=cohort_id,
                    repair_cycle=cohort.repair_cycle,
                )
            owner.publish_loop_record(
                f"validation_cancellation/{cohort_id}",
                {
                    "schema": "herdr-flow.validation-cancellation@1",
                    "cohort_id": cohort_id,
                    "desired_action": "cancel_requested",
                    "accepted_roles": list(sorted(siblings)),
                    "terminally_classified_roles": list(sorted(dispositions)),
                    "pending_roles": list(pending),
                    "required_action": "interrupt_live_siblings_and_verify_teardown",
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            return BugLoopPlan(
                action="cancel_validation",
                cohort_id=cohort_id,
                repair_cycle=cohort.repair_cycle,
                pending_roles=pending,
            )
        plan = self._planner.plan_validation(
            cohort=cohort,
            siblings=siblings,
            counters=authoritative_counters,
            readiness=None,
        )
        if plan.action == "drain_for_escalation" and all(
            role in siblings or role in dispositions for role in _SIBLING_ROLES
        ):
            plan = replace(plan, action="create_escalation", pending_roles=())
        if plan.action == "create_repair_bundle":
            bundle = FeedbackBundle.create(
                cohort, review=siblings["review"], test=siblings["test"]
            )
            reference = owner.publish_loop_record(
                f"repair_bundle/{bundle.bundle_digest}",
                bundle.record,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            plan = replace(
                plan,
                record_reference=reference.path,
                record_digest=str(reference.digest),
            )
        if plan.action == "drain_for_escalation":
            owner.publish_loop_record(
                f"escalation_drain/{cohort_id}",
                {
                    "schema": "herdr-flow.escalation-drain@1",
                    "cohort_id": cohort_id,
                    "reason_code": plan.reason_code,
                    "pending_roles": list(plan.pending_roles),
                    "accepted_roles": list(sorted(siblings)),
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            return plan
        if plan.action == "retry_test":
            test_result = siblings.get("test")
            if test_result is None:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry requires an accepted Test classification",
                )
            owner.publish_loop_record(
                f"test_retry/{cohort_id}/{test_result.attempt_number}",
                {
                    "schema": "herdr-flow.test-retry@1",
                    "cohort_id": cohort_id,
                    "completed_attempt": test_result.attempt_number,
                    "next_attempt": test_result.attempt_number + 1,
                    "test_artifact_reference": test_result.artifact_reference,
                    "test_artifact_digest": test_result.artifact_digest,
                    "pending_roles": list(plan.pending_roles),
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            return plan
        if plan.action == "reconcile_commit_readiness":
            owner.publish_loop_record(
                f"commit_readiness/{cohort_id}",
                {
                    "schema": "herdr-flow.commit-readiness@1",
                    "cohort_id": cohort_id,
                    "status": "reconciliation_required",
                    "review_artifact_digest": siblings["review"].artifact_digest,
                    "test_artifact_digest": siblings["test"].artifact_digest,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            return plan
        if plan.action == "create_escalation":
            repair_bundle_references: list[Mapping[str, JsonValue]] = []
            for key, accepted in owner.snapshot.loop_records.items():
                if not key.startswith("repair_bundle/"):
                    continue
                bundle_record = owner.read_loop_record(key)
                path = accepted.get("path")
                digest = accepted.get("digest")
                if isinstance(path, str) and isinstance(digest, str):
                    repair_bundle_references.append(
                        {
                            "artifact_type": "feedback-bundle",
                            "path": path,
                            "sha256": digest,
                            "bundle_digest": key.removeprefix("repair_bundle/"),
                            "cohort_id": bundle_record.get("cohort_digest"),
                        }
                    )
            package = EscalationPackage.create(
                cohort=cohort,
                reason_code=plan.reason_code or "",
                siblings=siblings,
                dispositions=dispositions,
                counters=authoritative_counters,
                phase=owner.snapshot.phase,
                operations=owner.snapshot.operations,
                controls=owner.snapshot.controls,
                repair_bundle_references=tuple(repair_bundle_references),
            )
            reference = owner.publish_loop_record(
                f"escalation/{package.escalation_digest}",
                package.record,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            plan = replace(
                plan,
                record_reference=reference.path,
                record_digest=str(reference.digest),
            )
        if plan.action not in {"launch_siblings", "wait_for_sibling"}:
            owner.publish_loop_record(
                f"validation_join/{cohort_id}/{authoritative_counters.environment_retry}",
                {
                    "schema": "herdr-flow.validation-join@1",
                    "cohort_id": cohort_id,
                    "repair_cycle": cohort.repair_cycle,
                    "environment_retry": authoritative_counters.environment_retry,
                    "action": plan.action,
                    "reason_code": plan.reason_code,
                    "siblings": [
                        {
                            "role": role,
                            "artifact_reference": siblings[role].artifact_reference,
                            "artifact_digest": siblings[role].artifact_digest,
                        }
                        for role in _SIBLING_ROLES
                        if role in siblings
                    ],
                    "terminal_dispositions": [
                        {
                            "role": role,
                            "classification": dispositions[role].classification,
                            "teardown_verified": dispositions[role].teardown_verified,
                        }
                        for role in _SIBLING_ROLES
                        if role in dispositions
                    ],
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        return plan


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise BugLoopError("validation_cohort_invalid", f"{label} is invalid")
    return value


def _next_reconciliation_operation_id(
    owner: "RunMutation",
    *,
    run_id: str,
    stage_id: str,
    attempt_number: int,
    action_kind: str,
    first_ordinal: int,
    ordinal_step: int,
    subject_fingerprint: str,
    input_digest: str,
) -> OperationId:
    """Reuse only an unfinished check; every completed check gets a fresh ID."""

    ordinal = first_ordinal
    while True:
        operation_id = derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=run_id,
            stage_id=stage_id,
            attempt_number=attempt_number,
            action_kind=action_kind,
            action_ordinal=ordinal,
            subject_fingerprint=subject_fingerprint,
            input_digest=input_digest,
        )
        operation = owner.snapshot.operations.get(str(operation_id))
        if operation is None:
            return operation_id
        if (
            operation.get("status") == "prepared"
            and owner.read_operation_receipt(operation_id) is None
        ):
            return operation_id
        ordinal += ordinal_step


def _digest(value: object, label: str) -> str:
    try:
        Sha256Digest.parse(value)  # type: ignore[arg-type]
    except ValueError as error:
        raise BugLoopError(
            "validation_cohort_invalid", f"{label} is invalid"
        ) from error
    return str(value)


def _reference(value: object, label: str) -> str:
    text = _nonempty(value, label)
    path = PurePosixPath(text)
    if path.is_absolute() or ".." in path.parts or str(path) != text:
        raise BugLoopError(
            "validation_cohort_invalid", f"{label} must be a canonical relative path"
        )
    return text


def _string_tuple(
    value: object, label: str, *, require_nonempty: bool = False
) -> tuple[str, ...]:
    if not isinstance(value, tuple) or any(
        not isinstance(item, str) or not item or "\x00" in item for item in value
    ):
        raise BugLoopError("validation_cohort_invalid", f"{label} is invalid")
    if require_nonempty and not value:
        raise BugLoopError("validation_cohort_invalid", f"{label} must not be empty")
    if len(value) != len(set(value)):
        raise BugLoopError("validation_cohort_invalid", f"{label} contains duplicates")
    return tuple(sorted(value))


def _path_tuple(
    value: object, label: str, *, require_nonempty: bool = False
) -> tuple[str, ...]:
    result = _string_tuple(value, label, require_nonempty=require_nonempty)
    for path in result:
        _reference(path, label)
    return result


def _freeze_json(value: object) -> object:
    if type(value) is dict:
        return MappingProxyType(
            {str(key): _freeze_json(item) for key, item in value.items()}
        )
    if type(value) is list:
        return tuple(_freeze_json(item) for item in value)
    return value


def _freeze_mapping(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    return MappingProxyType(
        {key: _freeze_json(item) for key, item in value.items()}
    )  # type: ignore[return-value]


def _thaw_json(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value  # type: ignore[return-value]


def _sibling_record(sibling: SiblingResult) -> Mapping[str, JsonValue]:
    if (
        not sibling.artifact.accepted
        or sibling.artifact.action != "accept"
        or sibling.artifact.reason_code is not None
        or sibling.artifact.errors
        or not isinstance(sibling.artifact.artifact, Mapping)
    ):
        raise BugLoopError(
            "validation_sibling_invalid",
            "only an accepted sibling Artifact may enter the Validation Cohort",
        )
    return {
        "schema": "herdr-flow.validation-sibling@1",
        "role": sibling.role,
        "cohort_id": sibling.cohort_id,
        "candidate_fingerprint": sibling.candidate_fingerprint,
        "context_digest": sibling.context_digest,
        "artifact_reference": sibling.artifact_reference,
        "artifact_digest": sibling.artifact_digest,
        "artifact": _thaw_json(sibling.artifact.artifact),
        "format_repairs_used": sibling.artifact.format_repairs_used,
        "attempt_number": sibling.attempt_number,
            "reconciliation_operation_id": sibling.reconciliation_operation_id,
    }


def _sibling_from_record(record: Mapping[str, JsonValue]) -> SiblingResult:
    if record.get("schema") != "herdr-flow.validation-sibling@1":
        raise BugLoopError(
            "validation_sibling_invalid", "sibling record schema is invalid"
        )
    artifact = record.get("artifact")
    values = {
        "role": record.get("role"),
        "cohort_id": record.get("cohort_id"),
        "candidate_fingerprint": record.get("candidate_fingerprint"),
        "context_digest": record.get("context_digest"),
        "artifact_reference": record.get("artifact_reference"),
        "artifact_digest": record.get("artifact_digest"),
    }
    if not all(isinstance(value, str) for value in values.values()) or not isinstance(
        artifact, Mapping
    ):
        raise BugLoopError(
            "validation_sibling_invalid", "sibling record is incomplete"
        )
    repairs = record.get("format_repairs_used")
    if type(repairs) is not int or not 0 <= repairs <= 1:
        raise BugLoopError(
            "validation_sibling_invalid", "format repair count is invalid"
        )
    attempt_number = record.get("attempt_number")
    reconciliation_operation_id = record.get("reconciliation_operation_id")
    if type(attempt_number) is not int or not isinstance(
        reconciliation_operation_id, str
    ):
        raise BugLoopError(
            "validation_sibling_invalid", "sibling Attempt number is invalid"
        )
    return SiblingResult(
        role=str(values["role"]),
        cohort_id=str(values["cohort_id"]),
        candidate_fingerprint=str(values["candidate_fingerprint"]),
        context_digest=str(values["context_digest"]),
        artifact_reference=str(values["artifact_reference"]),
        artifact_digest=str(values["artifact_digest"]),
        artifact=ArtifactDecision(
            accepted=True,
            action="accept",
            reason_code=None,
            errors=(),
            artifact=_freeze_mapping(artifact),
            format_repairs_used=repairs,
        ),
        attempt_number=attempt_number,
        reconciliation_operation_id=reconciliation_operation_id,
    )


def _disposition_from_record(
    record: Mapping[str, JsonValue],
) -> VerifiedSiblingDisposition:
    if record.get("schema") != "herdr-flow.validation-disposition@1":
        raise BugLoopError(
            "validation_sibling_invalid", "terminal disposition schema is invalid"
        )
    terminal_facts = record.get("terminal_facts")
    if not isinstance(terminal_facts, Mapping):
        raise BugLoopError(
            "validation_sibling_invalid", "terminal disposition facts are invalid"
        )
    role = record.get("role")
    cohort_id = record.get("cohort_id")
    classification = record.get("classification")
    teardown_verified = record.get("teardown_verified")
    external_state_safe = record.get("external_state_safe")
    attempt_number = record.get("attempt_number")
    reason_code = record.get("reason_code")
    operation_ids = record.get("operation_ids")
    if (
        not isinstance(role, str)
        or not isinstance(cohort_id, str)
        or not isinstance(classification, str)
        or type(teardown_verified) is not bool
        or type(external_state_safe) is not bool
        or type(attempt_number) is not int
        or attempt_number < 1
        or (reason_code is not None and not isinstance(reason_code, str))
        or not isinstance(operation_ids, (list, tuple))
        or not all(isinstance(value, str) for value in operation_ids)
    ):
        raise BugLoopError(
            "validation_sibling_invalid", "terminal disposition is incomplete"
        )
    return VerifiedSiblingDisposition(
        role=role,
        cohort_id=cohort_id,
        classification=classification,
        teardown_verified=teardown_verified,
        external_state_safe=external_state_safe,
        reason_code=reason_code,
        terminal_facts=_freeze_mapping(terminal_facts),
        operation_ids=tuple(operation_ids),
        attempt_number=attempt_number,
    )


def _accepted_payload(sibling: SiblingResult, artifact_type: str) -> Mapping[str, object]:
    artifact = sibling.artifact.artifact
    if (
        not sibling.artifact.accepted
        or sibling.artifact.action != "accept"
        or sibling.artifact.reason_code is not None
        or sibling.artifact.errors
        or not isinstance(artifact, Mapping)
        or artifact.get("artifact_type") != artifact_type
    ):
        raise BugLoopError(
            "repair_bundle_invalid", f"{artifact_type} Artifact is not accepted"
        )
    payload = artifact.get("payload")
    if not isinstance(payload, Mapping):
        raise BugLoopError(
            "repair_bundle_invalid", f"{artifact_type} Artifact payload is invalid"
        )
    return payload


def _validation_siblings(
    owner: "RunMutation", cohort_id: str, retry_count: int
) -> dict[str, SiblingResult]:
    siblings: dict[str, SiblingResult] = {}
    for role in _SIBLING_ROLES:
        prefix = f"validation_sibling/{cohort_id}/{role}/"
        keys: list[tuple[int, str]] = []
        for key in owner.snapshot.loop_records:
            if not key.startswith(prefix):
                continue
            try:
                attempt_number = int(key.removeprefix(prefix))
            except ValueError as error:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "sibling record Attempt identity is invalid",
                ) from error
            keys.append((attempt_number, key))
        keys.sort()
        selected_key: str | None = None
        if role == "review":
            if len(keys) > 1:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Validation Cohort contains multiple Review Attempts",
                )
            if keys:
                selected_key = keys[0][1]
        elif retry_count == 0:
            if len(keys) > 1:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry is missing its durable retry record",
                )
            if keys:
                selected_key = keys[0][1]
        else:
            retry_records = [
                owner.read_loop_record(key)
                for key in sorted(owner.snapshot.loop_records)
                if key.startswith(f"test_retry/{cohort_id}/")
            ]
            if len(retry_records) != retry_count:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry records are inconsistent",
                )
            next_attempt = retry_records[-1].get("next_attempt")
            if type(next_attempt) is not int:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry Attempt identity is invalid",
                )
            expected_key = f"{prefix}{next_attempt}"
            if expected_key in owner.snapshot.loop_records:
                selected_key = expected_key
        if selected_key is not None:
            siblings[role] = _sibling_from_record(
                owner.read_loop_record(selected_key)
            )
    return siblings


def _validation_dispositions(
    owner: "RunMutation", cohort_id: str, retry_count: int
) -> dict[str, VerifiedSiblingDisposition]:
    dispositions: dict[str, VerifiedSiblingDisposition] = {}
    for role in _SIBLING_ROLES:
        prefix = f"validation_disposition/{cohort_id}/{role}/"
        records: list[tuple[int, VerifiedSiblingDisposition]] = []
        for key in owner.snapshot.loop_records:
            if not key.startswith(prefix):
                continue
            record = _disposition_from_record(owner.read_loop_record(key))
            records.append((record.attempt_number, record))
        if role == "test" and retry_count > 0:
            retry_records = [
                owner.read_loop_record(key)
                for key in sorted(owner.snapshot.loop_records)
                if key.startswith(f"test_retry/{cohort_id}/")
            ]
            if len(retry_records) != retry_count:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry records are inconsistent",
                )
            next_attempt = retry_records[-1].get("next_attempt")
            if type(next_attempt) is not int:
                raise BugLoopError(
                    "validation_sibling_invalid",
                    "Test retry Attempt identity is invalid",
                )
            records = [
                item for item in records if item[0] == next_attempt
            ]
        if records:
            records.sort(key=lambda item: item[0])
            dispositions[role] = records[-1][1]
    return dispositions


def _verify_durable_change_artifact(
    owner: "RunMutation", cohort: ValidationCohort
) -> None:
    matched_key: str | None = None
    for artifact_key, accepted in owner.snapshot.artifacts.items():
        if (
            accepted.get("path") == cohort.change_artifact_reference
            and accepted.get("digest") == cohort.change_artifact_digest
        ):
            matched_key = artifact_key
            break
    if matched_key is None:
        raise BugLoopError(
            "validation_cohort_invalid",
            "Validation Cohort requires a durable accepted Change Artifact",
        )
    key_parts = matched_key.split("/")
    expected_attempt = cohort.repair_cycle + 1
    if (
        len(key_parts) != 3
        or key_parts[0] != "fix"
        or key_parts[1] != str(expected_attempt)
    ):
        raise BugLoopError(
            "validation_cohort_invalid",
            "Change Artifact is bound to the wrong Developer Attempt",
        )
    attempt_record = owner.read_attempt("fix", expected_attempt)
    attempt = attempt_record.get("attempt")
    if not isinstance(attempt, Mapping) or any(
        (
            attempt.get("role") != "developer",
            attempt.get("repair_cycle") != cohort.repair_cycle,
            attempt.get("candidate_fingerprint") != cohort.candidate_fingerprint,
        )
    ):
        raise BugLoopError(
            "validation_cohort_invalid",
            "Change Artifact Attempt does not match the Validation Cohort",
        )
    reference, artifact = owner.read_accepted_artifact(matched_key)
    if (
        reference.path != cohort.change_artifact_reference
        or str(reference.digest) != cohort.change_artifact_digest
    ):
        raise BugLoopError(
            "validation_cohort_invalid",
            "Change Artifact does not match its immutable accepted bytes",
        )
    expected_type = "change" if cohort.repair_cycle == 0 else "repair-change"
    payload = artifact.get("payload")
    subject = artifact.get("subject")
    subject_value = subject.get("value") if isinstance(subject, Mapping) else None
    observed_fingerprint = (
        subject_value.get("change_fingerprint")
        if cohort.repair_cycle == 0 and isinstance(subject_value, Mapping)
        else payload.get("new_fingerprint") if isinstance(payload, Mapping) else None
    )
    if (
        artifact.get("artifact_type") != expected_type
        or artifact.get("outcome") != "implemented"
        or observed_fingerprint != cohort.candidate_fingerprint
    ):
        raise BugLoopError(
            "validation_cohort_invalid",
            "accepted Change Artifact does not identify the Cohort candidate",
        )
    if cohort.repair_cycle == 0:
        return
    if not isinstance(payload, Mapping):
        raise BugLoopError(
            "validation_cohort_invalid", "Repair Change payload is invalid"
        )
    source_fingerprint = payload.get("source_fingerprint")
    source_cohorts: list[ValidationCohort] = []
    for key in owner.snapshot.loop_records:
        if not key.startswith("validation_cohort/"):
            continue
        candidate = ValidationCohort.from_record(owner.read_loop_record(key))
        if (
            candidate.repair_cycle == cohort.repair_cycle - 1
            and candidate.candidate_fingerprint == source_fingerprint
        ):
            source_cohorts.append(candidate)
    if len(source_cohorts) != 1:
        raise BugLoopError(
            "validation_cohort_invalid",
            "Repair Change does not identify one exact source Cohort",
        )
    source_cohort = source_cohorts[0]
    launch_key = f"repair_launch/{source_cohort.cohort_id}/{cohort.repair_cycle}"
    if launch_key not in owner.snapshot.loop_records:
        raise BugLoopError(
            "validation_cohort_invalid",
            "repaired Cohort requires its durable repair launch",
        )
    launch = owner.read_loop_record(launch_key)
    task_key = f"repair_task/{source_cohort.cohort_id}/{cohort.repair_cycle}"
    if task_key not in owner.snapshot.loop_records:
        raise BugLoopError(
            "validation_cohort_invalid",
            "repaired Cohort requires its durable repair task",
        )
    task = owner.read_loop_record(task_key)
    source_bundle = payload.get("source_bundle")
    if (
        launch.get("schema") != "herdr-flow.repair-launch@1"
        or launch.get("cohort_id") != source_cohort.cohort_id
        or launch.get("repair_cycle") != cohort.repair_cycle
        or launch.get("cycle_consumed") is not True
        or task.get("schema") != "herdr-flow.repair-task@1"
        or task.get("cohort_id") != source_cohort.cohort_id
        or task.get("repair_cycle") != cohort.repair_cycle
        or task.get("source_candidate_fingerprint") != source_fingerprint
        or not isinstance(source_bundle, Mapping)
        or source_bundle.get("path") != task.get("bundle_path")
        or source_bundle.get("sha256") != task.get("bundle_digest")
    ):
        raise BugLoopError(
            "validation_cohort_invalid",
            "Repair Change provenance does not match the durable repair task and launch",
        )


def _verify_durable_sibling(owner: "RunMutation", sibling: SiblingResult) -> None:
    matched_key: str | None = None
    for artifact_key, accepted in owner.snapshot.artifacts.items():
        if (
            accepted.get("path") == sibling.artifact_reference
            and accepted.get("digest") == sibling.artifact_digest
        ):
            matched_key = artifact_key
            break
    if matched_key is None:
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Artifact is not a durable accepted Run Artifact",
        )
    key_parts = matched_key.split("/")
    if len(key_parts) != 3:
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Artifact identity is invalid",
        )
    stage_id, attempt_text, _artifact_name = key_parts
    try:
        artifact_attempt = int(attempt_text)
    except ValueError as error:
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Artifact Attempt identity is invalid",
        ) from error
    if stage_id != sibling.role or artifact_attempt != sibling.attempt_number:
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Artifact is bound to a different Attempt",
        )
    attempt_record = owner.read_attempt(stage_id, artifact_attempt)
    attempt = attempt_record.get("attempt")
    if not isinstance(attempt, Mapping) or any(
        (
            attempt.get("role") != sibling.role,
            attempt.get("cohort_id") != sibling.cohort_id,
            attempt.get("candidate_fingerprint") != sibling.candidate_fingerprint,
            attempt.get("context_digest") != sibling.context_digest,
        )
    ):
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Attempt does not match the Validation Cohort",
        )
    reference, durable_artifact = owner.read_accepted_artifact(matched_key)
    if (
        reference.path != sibling.artifact_reference
        or str(reference.digest) != sibling.artifact_digest
        or not isinstance(sibling.artifact.artifact, Mapping)
        or _thaw_json(durable_artifact) != _thaw_json(sibling.artifact.artifact)
        or durable_artifact.get("artifact_type") != sibling.role
    ):
        raise BugLoopError(
            "validation_sibling_invalid",
            "sibling Artifact does not match its immutable accepted bytes",
        )
    _verify_sibling_reconciliation(owner, sibling)


def _verify_sibling_reconciliation(
    owner: "RunMutation", sibling: SiblingResult
) -> None:
    cohort = ValidationCohort.from_record(
        owner.read_loop_record(f"validation_cohort/{sibling.cohort_id}")
    )
    context = cohort.record.get("context")
    if not isinstance(context, Mapping):
        raise BugLoopError(
            "validation_cohort_invalid", "Validation Cohort context is invalid"
        )
    reconciliation_id = OperationId.parse(sibling.reconciliation_operation_id)
    reconciliation = owner.snapshot.operations.get(
        sibling.reconciliation_operation_id
    )
    if reconciliation is None:
        raise BugLoopError(
            "validation_context_drift",
            "sibling has no durable live context reconciliation",
        )
    reconciliation_intent = owner.read_operation_intent(reconciliation_id)
    reconciliation_receipt = owner.read_operation_receipt(reconciliation_id)
    expected_reconciliation: dict[str, JsonValue] = {
        "action": "validation_context_reconciliation",
        "checkpoint": "artifact_acceptance",
        "cohort_id": sibling.cohort_id,
        "role": sibling.role,
        "attempt_number": sibling.attempt_number,
        "candidate_fingerprint": sibling.candidate_fingerprint,
        "candidate_manifest_reference": cohort.candidate_manifest_reference,
        "context_digest": sibling.context_digest,
        "workspace_set_digest": cohort.workspace_set_digest,
        "project_profile_digest": str(context.get("project_profile_digest")),
        "owned_source_paths": list(cohort.owned_source_paths),
    }
    if (
        reconciliation.get("status") not in {"verified", "adopted"}
        or reconciliation_receipt is None
        or _thaw_json(reconciliation_intent) != expected_reconciliation
        or not _reconciliation_receipt_matches(
            reconciliation_receipt, expected_reconciliation
        )
    ):
        raise BugLoopError(
            "validation_context_drift",
            "sibling live context reconciliation is not durably verified",
        )


def _reconciliation_receipt_matches(
    receipt: Mapping[str, JsonValue], intent: Mapping[str, JsonValue]
) -> bool:
    return _thaw_json(receipt) == {**_thaw_json(intent), "verified": True}


def _repair_admission_values(
    admission: RepairAdmissionFacts,
) -> dict[str, JsonValue]:
    return {
        "context_exact": admission.context_exact,
        "attributable": admission.attributable,
        "ownership_exact": admission.ownership_exact,
        "provider_certified": admission.provider_certified,
        "capabilities_valid": admission.capabilities_valid,
        "sensitive_paths_clear": admission.sensitive_paths_clear,
        "forbidden_operations_clear": admission.forbidden_operations_clear,
        "requirements_unambiguous": admission.requirements_unambiguous,
        "high_risk_change_clear": admission.high_risk_change_clear,
        "external_authority_clear": admission.external_authority_clear,
        "environment_repair_clear": admission.environment_repair_clear,
        "device_restoration_clear": admission.device_restoration_clear,
    }


def _bundle_sources_are_durable(
    owner: "RunMutation", bundle: FeedbackBundle
) -> bool:
    for key in ("review_artifact", "test_artifact"):
        source = bundle.record.get(key)
        if not isinstance(source, Mapping):
            return False
        path = source.get("path")
        digest = source.get("sha256")
        if not isinstance(path, str) or not isinstance(digest, str):
            return False
        if not any(
            accepted.get("path") == path and accepted.get("digest") == digest
            for accepted in owner.snapshot.artifacts.values()
        ):
            return False
    return True


def _verify_repair_admission(
    owner: "RunMutation",
    cohort: ValidationCohort,
    bundle: FeedbackBundle,
    admission: RepairAdmissionFacts,
) -> None:
    operation_text = admission.reconciliation_operation_id
    if operation_text is None:
        raise BugLoopError(
            "repair_admission_invalid",
            "durable repair admission reconciliation is required",
        )
    operation_id = OperationId.parse(operation_text)
    operation = owner.snapshot.operations.get(operation_text)
    if operation is None:
        raise BugLoopError(
            "repair_admission_invalid",
            "durable repair admission reconciliation does not exist",
        )
    intent = owner.read_operation_intent(operation_id)
    receipt = owner.read_operation_receipt(operation_id)
    expected: dict[str, JsonValue] = {
        "action": "repair_admission_reconciliation",
        "cohort_id": cohort.cohort_id,
        "repair_cycle": bundle.repair_cycle,
        "bundle_digest": bundle.bundle_digest,
        "candidate_fingerprint": cohort.candidate_fingerprint,
        "context_digest": cohort.context_digest,
        "facts": _repair_admission_values(admission),
    }
    if (
        operation.get("status") not in {"verified", "adopted"}
        or receipt is None
        or _thaw_json(intent) != expected
        or not _reconciliation_receipt_matches(receipt, expected)
    ):
        raise BugLoopError(
            "repair_admission_invalid",
            "durable repair admission reconciliation is not verified",
        )


def _developer_conversation_is_durable(
    owner: "RunMutation",
    cohort: ValidationCohort,
    conversation: DeveloperConversationFacts,
) -> bool:
    operation_text = conversation.reconciliation_operation_id
    if operation_text is None:
        return False
    operation = owner.snapshot.operations.get(operation_text)
    if operation is None or operation.get("status") not in {"verified", "adopted"}:
        return False
    operation_id = OperationId.parse(operation_text)
    intent = owner.read_operation_intent(operation_id)
    receipt = owner.read_operation_receipt(operation_id)
    expected: dict[str, JsonValue] = {
        "action": "developer_conversation_reconciliation",
        "cohort_id": cohort.cohort_id,
        "candidate_fingerprint": cohort.candidate_fingerprint,
        "context_digest": cohort.context_digest,
        "core_id": conversation.core_id,
        "session_id": conversation.session_id,
        "terminal_address": conversation.terminal_address,
        "provider_session_id": conversation.provider_session_id,
        "turn_boundary": conversation.turn_boundary,
        "certification_digest": conversation.certification_digest,
    }
    return (
        receipt is not None
        and _thaw_json(intent) == expected
        and _reconciliation_receipt_matches(receipt, expected)
    )


def _artifact_reference(sibling: SiblingResult) -> dict[str, JsonValue]:
    return {
        "artifact_type": sibling.role,
        "path": sibling.artifact_reference,
        "sha256": sibling.artifact_digest,
    }


def _required_string(
    record: Mapping[str, object], key: str, context: str
) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value or "\x00" in value:
        raise BugLoopError(
            "repair_bundle_invalid", f"{context} {key} is invalid"
        )
    return value


def _optional_path(value: object, context: str) -> str | None:
    if value is None:
        return None
    try:
        return _reference(value, context)
    except BugLoopError as error:
        raise BugLoopError("repair_bundle_invalid", str(error)) from error


def _evidence(value: object, context: str) -> list[JsonValue]:
    if not isinstance(value, (list, tuple)):
        raise BugLoopError(
            "repair_bundle_invalid", f"{context} evidence is invalid"
        )
    evidence: list[JsonValue] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            raise BugLoopError(
                "repair_bundle_invalid", f"{context} evidence entry is invalid"
            )
        digest = entry.get("sha256")
        _digest(digest, f"{context} evidence digest")
        evidence.append(_thaw_json(entry))
    return evidence


def _feedback_source(
    sibling: SiblingResult, original_item_id: str
) -> dict[str, JsonValue]:
    return {
        "artifact": _artifact_reference(sibling),
        "original_item_id": original_item_id,
    }


def _feedback_item(
    *,
    kind: str,
    category: str,
    path: str | None,
    locator: str | None,
    text: str,
    evidence: list[JsonValue],
    source: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    normalized: dict[str, JsonValue] = {
        "schema": "feedback-item@1",
        "kind": kind,
        "category": category,
        "path": path,
        "locator": locator,
        "text": text,
        "evidence_digests": [
            entry["sha256"] for entry in evidence if isinstance(entry, dict)
        ],
    }
    return {
        "item_id": str(canonical_sha256(normalized)),
        "kind": kind,
        "category": category,
        "path": path,
        "locator": locator,
        "text": text,
        "evidence": evidence,
        "sources": [source],
    }


def _merge_feedback_item(
    destination: dict[str, dict[str, JsonValue]], item: dict[str, JsonValue]
) -> None:
    item_id = str(item["item_id"])
    existing = destination.get(item_id)
    if existing is None:
        destination[item_id] = item
        return
    sources = existing.get("sources")
    new_sources = item.get("sources")
    if not isinstance(sources, list) or not isinstance(new_sources, list):
        raise BugLoopError("repair_bundle_invalid", "feedback sources are invalid")
    known = {
        canonical_sha256(source).hexadecimal
        for source in sources
        if isinstance(source, dict)
    }
    for source in new_sources:
        if not isinstance(source, dict):
            raise BugLoopError(
                "repair_bundle_invalid", "feedback source is invalid"
            )
        identity = canonical_sha256(source).hexadecimal
        if identity not in known:
            sources.append(source)
            known.add(identity)
    sources.sort(
        key=lambda source: (
            str(source["artifact"]["path"]),  # type: ignore[index]
            str(source["original_item_id"]),
        )
    )


def _sorted_feedback_items(
    values: Mapping[str, dict[str, JsonValue]],
) -> list[JsonValue]:
    return sorted(
        values.values(),
        key=lambda item: (
            str(item["kind"]),
            str(item["path"] or ""),
            str(item["locator"] or ""),
            str(item["item_id"]),
        ),
    )
