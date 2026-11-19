from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .canonical import CANONICAL_JSON_VERSION, JsonValue
from .digests import Sha256Digest, canonical_sha256


INPUT_SET_SCHEMA = "herdr-flow.input-set@1"
_SUPPLEMENT_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}\Z")
_SCHEMA_IDENTITY = re.compile(r"[a-z][a-z0-9_.-]*@[1-9][0-9]*(?:\.[0-9]+)*\Z")
_ARTIFACT_TYPE = re.compile(r"[a-z][a-z0-9_-]*\Z")
_DECIDED_AT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z"
)
_TRACE_ID = re.compile(r"trace_sha256:[0-9a-f]{64}\Z")


class ContractError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ContentReference:
    """An immutable, content-addressed Run-relative file reference."""

    path: str
    digest: Sha256Digest

    def __post_init__(self) -> None:
        if type(self.path) is not str or not self.path:
            raise ValueError("content reference path must be a non-empty string")
        parsed = PurePosixPath(self.path)
        if (
            parsed.is_absolute()
            or parsed.as_posix() != self.path
            or any(part in ("", ".", "..") for part in parsed.parts)
        ):
            raise ValueError("content reference path must be canonical and Run-relative")
        if not isinstance(self.digest, Sha256Digest):
            raise TypeError("content reference digest must be a SHA-256 digest")

    def to_record(self) -> dict[str, JsonValue]:
        return {"path": self.path, "digest": str(self.digest)}


@dataclass(frozen=True, slots=True)
class InputSupplementReference:
    """The identity and immutable file reference of one accepted supplement."""

    supplement_id: str
    reference: ContentReference

    def __post_init__(self) -> None:
        if (
            type(self.supplement_id) is not str
            or _SUPPLEMENT_ID.fullmatch(self.supplement_id) is None
        ):
            raise ValueError("input supplement ID must be a canonical identifier")
        if not isinstance(self.reference, ContentReference):
            raise TypeError("input supplement reference must be content-addressed")

    @classmethod
    def from_record(
        cls, record: Mapping[str, JsonValue]
    ) -> "InputSupplementReference":
        if set(record) != {"supplement_id", "path", "digest"}:
            raise ValueError("input supplement reference fields are not canonical")
        supplement_id = record["supplement_id"]
        path = record["path"]
        digest = record["digest"]
        if type(supplement_id) is not str or type(path) is not str:
            raise ValueError("input supplement identity and path must be strings")
        if type(digest) is not str:
            raise ValueError("input supplement digest must be a string")
        return cls(
            supplement_id=supplement_id,
            reference=ContentReference(path=path, digest=Sha256Digest.parse(digest)),
        )

    def to_record(self) -> dict[str, JsonValue]:
        return {"supplement_id": self.supplement_id, **self.reference.to_record()}


@dataclass(frozen=True, slots=True)
class InputSet:
    """Canonical effective input identity shared by every Workflow."""

    request: ContentReference
    supplements: tuple[InputSupplementReference, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.request, ContentReference):
            raise TypeError("Input Set request must be content-addressed")
        if self.request.path != "request.json":
            raise ValueError("Input Set request path must be request.json")
        if type(self.supplements) is not tuple or not all(
            isinstance(item, InputSupplementReference) for item in self.supplements
        ):
            raise TypeError("Input Set supplements must be an immutable ordered tuple")
        identities = [item.supplement_id for item in self.supplements]
        paths = [item.reference.path for item in self.supplements]
        if len(set(identities)) != len(identities):
            raise ValueError("Input Set supplement IDs must be unique")
        if len(set(paths)) != len(paths):
            raise ValueError("Input Set supplement paths must be unique")

    @classmethod
    def from_run_references(
        cls,
        request_digest: Sha256Digest,
        supplements: tuple[Mapping[str, JsonValue], ...],
    ) -> "InputSet":
        return cls(
            request=ContentReference("request.json", request_digest),
            supplements=tuple(
                InputSupplementReference.from_record(record)
                for record in supplements
            ),
        )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": INPUT_SET_SCHEMA,
            "canonical_version": CANONICAL_JSON_VERSION,
            "request": self.request.to_record(),
            "supplements": [item.to_record() for item in self.supplements],
        }

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())


@dataclass(frozen=True, slots=True)
class SubjectSchema:
    """One versioned subject canonicalization contract."""

    identity: str
    canonicalize: Callable[[dict[str, Any]], Mapping[str, Any]]

    def __post_init__(self) -> None:
        if (
            type(self.identity) is not str
            or _SCHEMA_IDENTITY.fullmatch(self.identity) is None
        ):
            raise ContractError(
                "subject_registry_invalid", "subject schema identity is invalid"
            )
        if not callable(self.canonicalize):
            raise ContractError(
                "subject_registry_invalid", "subject canonicalizer must be callable"
            )


@dataclass(frozen=True, slots=True)
class SubjectIdentity:
    schema: str
    value: Mapping[str, Any]
    digest: Sha256Digest

    def __post_init__(self) -> None:
        if (
            type(self.schema) is not str
            or _SCHEMA_IDENTITY.fullmatch(self.schema) is None
        ):
            raise ContractError("subject_invalid", "subject schema is invalid")
        if not isinstance(self.digest, Sha256Digest):
            raise ContractError("subject_invalid", "subject digest must be SHA-256")
        canonical_value = _json_copy(self.value, "subject value")
        if canonical_sha256(canonical_value) != self.digest:
            raise ContractError(
                "subject_digest_mismatch", "subject digest does not match its value"
            )
        object.__setattr__(self, "value", _freeze_json(canonical_value))

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": self.schema,
            "sha256": str(self.digest),
            "value": _thaw_json(self.value),
        }


class SubjectRegistry:
    """Closed registry for schema-selected, canonically digested subjects."""

    def __init__(self, schemas: tuple[SubjectSchema, ...]) -> None:
        if type(schemas) is not tuple or not schemas:
            raise ContractError(
                "subject_registry_invalid", "subject schemas must be a non-empty tuple"
            )
        identities = [schema.identity for schema in schemas]
        if len(set(identities)) != len(identities):
            raise ContractError(
                "subject_registry_invalid", "subject schema identities must be unique"
            )
        self._schemas = MappingProxyType(
            {schema.identity: schema for schema in schemas}
        )

    @property
    def schema_identities(self) -> tuple[str, ...]:
        return tuple(self._schemas)

    def identify(
        self, schema_identity: str, value: Mapping[str, Any]
    ) -> SubjectIdentity:
        schema = self._schemas.get(schema_identity)
        if schema is None:
            raise ContractError(
                "subject_schema_unsupported",
                f"unsupported subject schema: {schema_identity}",
            )
        canonical_input = _json_copy(value, "subject value")
        try:
            canonical = schema.canonicalize(canonical_input)
        except (KeyError, TypeError, ValueError) as error:
            raise ContractError("subject_invalid", str(error)) from error
        canonical_value = _json_copy(canonical, "canonical subject value")
        return SubjectIdentity(
            schema=schema_identity,
            value=canonical_value,
            digest=canonical_sha256(canonical_value),
        )

    def verify(self, record: Mapping[str, Any]) -> SubjectIdentity:
        if set(record) != {"schema", "sha256", "value"}:
            raise ContractError("subject_invalid", "subject fields are not canonical")
        schema = record["schema"]
        claimed_digest = record["sha256"]
        value = record["value"]
        if type(schema) is not str or type(claimed_digest) is not str:
            raise ContractError(
                "subject_invalid", "subject schema and digest must be strings"
            )
        if not isinstance(value, Mapping):
            raise ContractError("subject_invalid", "subject value must be an object")
        subject = self.identify(schema, value)
        try:
            claimed = Sha256Digest.parse(claimed_digest)
        except ValueError as error:
            raise ContractError("subject_digest_mismatch", str(error)) from error
        if claimed != subject.digest:
            raise ContractError(
                "subject_digest_mismatch", "subject digest does not match its value"
            )
        return subject


@dataclass(frozen=True, slots=True)
class ArtifactReference:
    artifact_type: str
    path: str
    digest: Sha256Digest

    def __post_init__(self) -> None:
        if (
            type(self.artifact_type) is not str
            or _ARTIFACT_TYPE.fullmatch(self.artifact_type) is None
        ):
            raise ContractError(
                "reference_invalid", "Artifact reference type is invalid"
            )
        try:
            ContentReference(self.path, self.digest)
        except (TypeError, ValueError) as error:
            raise ContractError("reference_invalid", str(error)) from error

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "ArtifactReference":
        if set(record) != {"artifact_type", "path", "sha256"}:
            raise ContractError(
                "reference_invalid", "Artifact reference fields are not canonical"
            )
        artifact_type = record["artifact_type"]
        path = record["path"]
        digest = record["sha256"]
        if not all(type(value) is str for value in (artifact_type, path, digest)):
            raise ContractError(
                "reference_invalid", "Artifact reference fields must be strings"
            )
        try:
            parsed = Sha256Digest.parse(digest)
        except ValueError as error:
            raise ContractError("reference_invalid", str(error)) from error
        return cls(artifact_type=artifact_type, path=path, digest=parsed)

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "artifact_type": self.artifact_type,
            "path": self.path,
            "sha256": str(self.digest),
        }


@dataclass(frozen=True, slots=True)
class ReferenceNode:
    reference: ArtifactReference
    upstream: tuple[ArtifactReference, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.reference, ArtifactReference):
            raise ContractError("reference_invalid", "node reference is invalid")
        if type(self.upstream) is not tuple or not all(
            isinstance(item, ArtifactReference) for item in self.upstream
        ):
            raise ContractError(
                "reference_invalid", "upstream references must be an immutable tuple"
            )
        paths = [item.path for item in self.upstream]
        if len(set(paths)) != len(paths):
            raise ContractError(
                "reference_duplicate", "upstream reference paths must be unique"
            )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "reference": self.reference.to_record(),
            "upstream": [
                item.to_record() for item in sorted(self.upstream, key=lambda ref: ref.path)
            ],
        }


@dataclass(frozen=True, slots=True)
class ReferenceGraph:
    """A complete immutable provenance closure with an order-stable trace ID."""

    roots: tuple[ArtifactReference, ...]
    nodes: tuple[ReferenceNode, ...]

    def __post_init__(self) -> None:
        if type(self.roots) is not tuple or not self.roots:
            raise ContractError(
                "reference_graph_invalid", "reference graph needs at least one root"
            )
        if type(self.nodes) is not tuple or not self.nodes:
            raise ContractError(
                "reference_graph_invalid", "reference graph needs at least one node"
            )
        if not all(isinstance(root, ArtifactReference) for root in self.roots) or not all(
            isinstance(node, ReferenceNode) for node in self.nodes
        ):
            raise ContractError(
                "reference_graph_invalid", "reference graph entries are invalid"
            )
        canonical_roots = tuple(sorted(self.roots, key=lambda ref: ref.path))
        canonical_nodes = tuple(
            sorted(self.nodes, key=lambda node: node.reference.path)
        )
        if self.roots != canonical_roots or self.nodes != canonical_nodes:
            raise ContractError(
                "reference_graph_invalid", "reference graph must be canonically ordered"
            )
        by_path: dict[str, ReferenceNode] = {}
        for node in self.nodes:
            if node.reference.path in by_path:
                raise ContractError(
                    "reference_duplicate", "reference graph paths must be unique"
                )
            by_path[node.reference.path] = node
        visited: set[str] = set()
        active: set[str] = set()

        def visit(reference: ArtifactReference) -> None:
            node = by_path.get(reference.path)
            if node is None:
                raise ContractError(
                    "reference_missing", f"missing reference: {reference.path}"
                )
            if node.reference != reference:
                raise ContractError(
                    "reference_mismatch",
                    f"reference identity mismatch: {reference.path}",
                )
            if reference.path in active:
                raise ContractError(
                    "reference_cycle", f"reference cycle: {reference.path}"
                )
            if reference.path in visited:
                return
            active.add(reference.path)
            for upstream in node.upstream:
                visit(upstream)
            active.remove(reference.path)
            visited.add(reference.path)

        for root in self.roots:
            visit(root)
        unreachable = set(by_path).difference(visited)
        if unreachable:
            raise ContractError(
                "reference_unreachable",
                f"unreachable reference: {sorted(unreachable)[0]}",
            )

    @classmethod
    def close(
        cls,
        *,
        roots: tuple[ArtifactReference, ...],
        nodes: tuple[ReferenceNode, ...],
    ) -> "ReferenceGraph":
        if (
            type(roots) is not tuple
            or type(nodes) is not tuple
            or not roots
            or not nodes
            or not all(isinstance(root, ArtifactReference) for root in roots)
            or not all(isinstance(node, ReferenceNode) for node in nodes)
        ):
            raise ContractError(
                "reference_graph_invalid", "reference graph entries are invalid"
            )
        return cls(
            roots=tuple(sorted(roots, key=lambda ref: ref.path)),
            nodes=tuple(sorted(nodes, key=lambda node: node.reference.path)),
        )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow.reference-closure@1",
            "roots": [root.to_record() for root in self.roots],
            "nodes": [node.to_record() for node in self.nodes],
        }

    @property
    def trace_id(self) -> str:
        return f"trace_sha256:{canonical_sha256(self.to_record()).hexadecimal}"


class BuilderPurpose(Enum):
    APPROVAL = "approval"
    BASELINE = "baseline"
    RESULT = "result"


@dataclass(frozen=True, slots=True)
class CanonicalBuilder:
    identity: str
    purpose: BuilderPurpose
    output_schema: str
    build: Callable[[dict[str, JsonValue]], Mapping[str, Any]]

    def __post_init__(self) -> None:
        if (
            type(self.identity) is not str
            or _SCHEMA_IDENTITY.fullmatch(self.identity) is None
            or type(self.output_schema) is not str
            or _SCHEMA_IDENTITY.fullmatch(self.output_schema) is None
            or not isinstance(self.purpose, BuilderPurpose)
            or not callable(self.build)
        ):
            raise ContractError(
                "builder_registry_invalid", "canonical builder definition is invalid"
            )


@dataclass(frozen=True, slots=True)
class BuiltCanonicalRecord:
    builder_identity: str
    purpose: BuilderPurpose
    output_schema: str
    record: Mapping[str, Any]
    digest: Sha256Digest

    def __post_init__(self) -> None:
        canonical = _json_copy(
            self.record, "built record", reason_code="builder_output_invalid"
        )
        if canonical.get("schema") != self.output_schema:
            raise ContractError(
                "builder_output_invalid", "built record schema does not match builder"
            )
        if canonical_sha256(canonical) != self.digest:
            raise ContractError(
                "builder_output_invalid", "built record digest does not match bytes"
            )
        object.__setattr__(self, "record", _freeze_json(canonical))


class CanonicalBuilderRegistry:
    """Closed Coordinator-owned registry for approval, baseline, and result builders."""

    def __init__(self, builders: tuple[CanonicalBuilder, ...]) -> None:
        if type(builders) is not tuple or not builders:
            raise ContractError(
                "builder_registry_invalid", "canonical builders must be non-empty"
            )
        identities = [builder.identity for builder in builders]
        if len(set(identities)) != len(identities):
            raise ContractError(
                "builder_registry_invalid", "canonical builder identities must be unique"
            )
        self._builders = MappingProxyType(
            {builder.identity: builder for builder in builders}
        )

    def build(
        self,
        *,
        identity: str,
        purpose: BuilderPurpose,
        facts: Mapping[str, Any],
    ) -> BuiltCanonicalRecord:
        builder = self._builders.get(identity)
        if builder is None:
            raise ContractError(
                "builder_unsupported", f"unsupported canonical builder: {identity}"
            )
        if builder.purpose is not purpose:
            raise ContractError(
                "builder_purpose_mismatch",
                f"builder purpose does not match {purpose.value}",
            )
        canonical_facts = _json_copy(
            facts, "builder facts", reason_code="builder_input_invalid"
        )
        try:
            built = builder.build(canonical_facts)
        except (KeyError, TypeError, ValueError) as error:
            raise ContractError("builder_input_invalid", str(error)) from error
        record = _json_copy(
            built, "built record", reason_code="builder_output_invalid"
        )
        if record.get("schema") != builder.output_schema:
            raise ContractError(
                "builder_output_invalid", "built record schema does not match builder"
            )
        return BuiltCanonicalRecord(
            builder_identity=builder.identity,
            purpose=builder.purpose,
            output_schema=builder.output_schema,
            record=record,
            digest=canonical_sha256(record),
        )


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    decision: str
    actor: str | None
    decided_at: str

    def __post_init__(self) -> None:
        if self.decision not in {"approve", "decline"}:
            raise ContractError(
                "approval_decision_invalid", "approval decision must approve or decline"
            )
        if self.actor is not None and (type(self.actor) is not str or not self.actor):
            raise ContractError(
                "approval_decision_invalid", "approval actor must be non-empty when known"
            )
        if (
            type(self.decided_at) is not str
            or _DECIDED_AT.fullmatch(self.decided_at) is None
        ):
            raise ContractError(
                "approval_decision_invalid", "approval time must be canonical UTC"
            )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow.approval-decision@1",
            "decision": self.decision,
            "actor": self.actor,
            "decided_at": self.decided_at,
        }


@dataclass(frozen=True, slots=True)
class ExactArtifactApprovalRequest:
    """A constrained approval request bound to one immutable Artifact and Run state."""

    approval_type: str
    run_id: str
    blocking_event: str
    blocking_state_seq: int
    blocking_state_digest: Sha256Digest
    input_set_schema: str
    input_set_digest: Sha256Digest
    artifact: ArtifactReference
    artifact_schema: str
    workflow_name: str
    workflow_version: str
    project_identity: str
    project_digest: Sha256Digest
    approval_schema: str
    approval_builder: str
    baseline_builder: str

    def __post_init__(self) -> None:
        for label, value in (
            ("approval type", self.approval_type),
            ("Input Set schema", self.input_set_schema),
            ("Artifact schema", self.artifact_schema),
            ("approval schema", self.approval_schema),
            ("approval builder", self.approval_builder),
            ("baseline builder", self.baseline_builder),
        ):
            if type(value) is not str or _SCHEMA_IDENTITY.fullmatch(value) is None:
                raise ContractError(
                    "approval_request_invalid", f"{label} must be versioned"
                )
        for label, value in (
            ("Run ID", self.run_id),
            ("blocking event", self.blocking_event),
            ("workflow name", self.workflow_name),
            ("workflow version", self.workflow_version),
            ("project identity", self.project_identity),
        ):
            if type(value) is not str or not value:
                raise ContractError(
                    "approval_request_invalid", f"{label} must be non-empty"
                )
        if type(self.blocking_state_seq) is not int or self.blocking_state_seq < 1:
            raise ContractError(
                "approval_request_invalid", "blocking state sequence must be positive"
            )
        if not isinstance(self.artifact, ArtifactReference) or not all(
            isinstance(digest, Sha256Digest)
            for digest in (
                self.blocking_state_digest,
                self.input_set_digest,
                self.project_digest,
            )
        ):
            raise ContractError(
                "approval_request_invalid", "approval identities must be content-addressed"
            )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow.exact-artifact-approval-request@1",
            "approval_type": self.approval_type,
            "run_id": self.run_id,
            "blocking": {
                "event": self.blocking_event,
                "state_seq": self.blocking_state_seq,
                "state_digest": str(self.blocking_state_digest),
            },
            "input_set": {
                "schema": self.input_set_schema,
                "sha256": str(self.input_set_digest),
            },
            "artifact": {
                **self.artifact.to_record(),
                "schema": self.artifact_schema,
            },
            "workflow": {
                "name": self.workflow_name,
                "version": self.workflow_version,
            },
            "project": {
                "identity": self.project_identity,
                "sha256": str(self.project_digest),
            },
            "builders": {
                "approval_schema": self.approval_schema,
                "approval": self.approval_builder,
                "baseline": self.baseline_builder,
            },
        }

    @property
    def request_id(self) -> str:
        return (
            "approval_request_sha256:"
            + canonical_sha256(self.to_record()).hexadecimal
        )


@dataclass(frozen=True, slots=True)
class PreparedApprovalIntent:
    request: ExactArtifactApprovalRequest
    decision: ApprovalDecision
    approval_reference: ContentReference
    approval: BuiltCanonicalRecord
    baseline_reference: ContentReference
    baseline: BuiltCanonicalRecord

    @classmethod
    def create(
        cls,
        *,
        request: ExactArtifactApprovalRequest,
        decision: ApprovalDecision,
        approval_path: str,
        approval: BuiltCanonicalRecord,
        baseline_path: str,
        baseline: BuiltCanonicalRecord,
    ) -> "PreparedApprovalIntent":
        if (
            approval.builder_identity != request.approval_builder
            or approval.purpose is not BuilderPurpose.APPROVAL
            or approval.output_schema != request.approval_schema
            or baseline.builder_identity != request.baseline_builder
            or baseline.purpose is not BuilderPurpose.BASELINE
        ):
            raise ContractError(
                "approval_intent_invalid", "prepared builders do not match request"
            )
        return cls(
            request=request,
            decision=decision,
            approval_reference=ContentReference(approval_path, approval.digest),
            approval=approval,
            baseline_reference=ContentReference(baseline_path, baseline.digest),
            baseline=baseline,
        )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow.prepared-approval-intent@1",
            "request_id": self.request.request_id,
            "request": self.request.to_record(),
            "decision": self.decision.to_record(),
            "approval_builder": self.approval.builder_identity,
            "baseline_builder": self.baseline.builder_identity,
            "approval": {
                **self.approval_reference.to_record(),
                "record": _thaw_json(self.approval.record),
            },
            "baseline": {
                **self.baseline_reference.to_record(),
                "record": _thaw_json(self.baseline.record),
            },
        }

    @property
    def intent_id(self) -> str:
        return "approval_intent_sha256:" + canonical_sha256(self.to_record()).hexadecimal

    def verify_outputs(
        self,
        approval_record: Mapping[str, Any],
        baseline_record: Mapping[str, Any],
    ) -> None:
        observed_approval = _json_copy(
            approval_record,
            "approval output",
            reason_code="approval_recovery_mismatch",
        )
        observed_baseline = _json_copy(
            baseline_record,
            "baseline output",
            reason_code="approval_recovery_mismatch",
        )
        expected_approval = _thaw_json(self.approval.record)
        expected_baseline = _thaw_json(self.baseline.record)
        if (
            observed_approval != expected_approval
            or canonical_sha256(observed_approval) != self.approval_reference.digest
            or observed_baseline != expected_baseline
            or canonical_sha256(observed_baseline) != self.baseline_reference.digest
        ):
            raise ContractError(
                "approval_recovery_mismatch",
                "prepared approval outputs do not match exact intent",
            )


@dataclass(frozen=True, slots=True)
class DevelopmentContextSpec:
    input_set_schema: str
    input_set_digest: Sha256Digest
    requirement_proposal: ContentReference
    requirement_approval: ContentReference
    requirement_baseline: ContentReference
    research_result: ContentReference | None
    design: ContentReference
    design_review: ContentReference
    development_baseline: ContentReference
    project_profile_digest: Sha256Digest
    workspace_set_digest: Sha256Digest
    ownership_digest: Sha256Digest
    instruction_digest: Sha256Digest
    skill_digest: Sha256Digest
    provider_context_digest: Sha256Digest
    review_plan_digest: Sha256Digest
    test_plan_digest: Sha256Digest

    def __post_init__(self) -> None:
        if (
            type(self.input_set_schema) is not str
            or _SCHEMA_IDENTITY.fullmatch(self.input_set_schema) is None
        ):
            raise ContractError(
                "development_context_invalid", "Input Set schema must be versioned"
            )
        references = (
            self.requirement_proposal,
            self.requirement_approval,
            self.requirement_baseline,
            self.design,
            self.design_review,
            self.development_baseline,
        )
        if not all(isinstance(reference, ContentReference) for reference in references):
            raise ContractError(
                "development_context_invalid", "Development references are invalid"
            )
        if self.research_result is not None and not isinstance(
            self.research_result, ContentReference
        ):
            raise ContractError(
                "development_context_invalid", "Research Result reference is invalid"
            )
        digests = (
            self.input_set_digest,
            self.project_profile_digest,
            self.workspace_set_digest,
            self.ownership_digest,
            self.instruction_digest,
            self.skill_digest,
            self.provider_context_digest,
            self.review_plan_digest,
            self.test_plan_digest,
        )
        if not all(isinstance(digest, Sha256Digest) for digest in digests):
            raise ContractError(
                "development_context_invalid", "Development digests are invalid"
            )


@dataclass(frozen=True, slots=True)
class DevelopmentContext:
    digest: Sha256Digest
    record: Mapping[str, Any]

    def __post_init__(self) -> None:
        canonical = _json_copy(
            self.record,
            "Development Context",
            reason_code="development_context_invalid",
        )
        if (
            canonical.get("schema") != "herdr-flow.development-context@1"
            or not isinstance(self.digest, Sha256Digest)
            or canonical_sha256(canonical) != self.digest
        ):
            raise ContractError(
                "development_context_invalid",
                "Development Context digest does not match its record",
            )
        object.__setattr__(self, "record", _freeze_json(canonical))

    @classmethod
    def freeze(cls, spec: DevelopmentContextSpec) -> "DevelopmentContext":
        if not isinstance(spec, DevelopmentContextSpec):
            raise ContractError(
                "development_context_invalid", "Development Context spec is invalid"
            )
        references: dict[str, JsonValue] = {
            "requirement_proposal": spec.requirement_proposal.to_record(),
            "requirement_approval": spec.requirement_approval.to_record(),
            "requirement_baseline": spec.requirement_baseline.to_record(),
            "research_result": (
                spec.research_result.to_record()
                if spec.research_result is not None
                else None
            ),
            "design": spec.design.to_record(),
            "design_review": spec.design_review.to_record(),
            "development_baseline": spec.development_baseline.to_record(),
        }
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.development-context@1",
            "input_set": {
                "schema": spec.input_set_schema,
                "sha256": str(spec.input_set_digest),
            },
            "references": references,
            "execution": {
                "project_profile_sha256": str(spec.project_profile_digest),
                "workspace_set_sha256": str(spec.workspace_set_digest),
                "ownership_sha256": str(spec.ownership_digest),
                "instruction_sha256": str(spec.instruction_digest),
                "skill_sha256": str(spec.skill_digest),
                "provider_context_sha256": str(spec.provider_context_digest),
            },
            "validation": {
                "review_plan_sha256": str(spec.review_plan_digest),
                "test_plan_sha256": str(spec.test_plan_digest),
            },
        }
        return cls(
            digest=canonical_sha256(record),
            record=_freeze_json(record),
        )


@dataclass(frozen=True, slots=True)
class DevelopmentValidationBinding:
    development_context_digest: Sha256Digest
    candidate_fingerprint: Sha256Digest
    candidate_manifest: ContentReference
    binding_id: Sha256Digest
    record: Mapping[str, Any]

    def __post_init__(self) -> None:
        canonical = _json_copy(
            self.record,
            "Development binding",
            reason_code="development_binding_invalid",
        )
        if (
            canonical.get("schema")
            != "herdr-flow.development-validation-binding@1"
            or canonical.get("development_context_sha256")
            != str(self.development_context_digest)
            or not isinstance(self.candidate_fingerprint, Sha256Digest)
            or not isinstance(self.candidate_manifest, ContentReference)
            or not isinstance(self.binding_id, Sha256Digest)
            or canonical_sha256(canonical) != self.binding_id
        ):
            raise ContractError(
                "development_binding_invalid",
                "Development binding digest does not match its record",
            )
        object.__setattr__(self, "record", _freeze_json(canonical))

    @classmethod
    def freeze(
        cls,
        *,
        context: DevelopmentContext,
        candidate_fingerprint: Sha256Digest,
        candidate_manifest: ContentReference,
    ) -> "DevelopmentValidationBinding":
        if (
            not isinstance(context, DevelopmentContext)
            or not isinstance(candidate_fingerprint, Sha256Digest)
            or not isinstance(candidate_manifest, ContentReference)
        ):
            raise ContractError(
                "development_binding_invalid", "Development binding identity is invalid"
            )
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.development-validation-binding@1",
            "development_context_sha256": str(context.digest),
            "candidate": {
                "fingerprint": str(candidate_fingerprint),
                "manifest": candidate_manifest.to_record(),
            },
        }
        return cls(
            development_context_digest=context.digest,
            candidate_fingerprint=candidate_fingerprint,
            candidate_manifest=candidate_manifest,
            binding_id=canonical_sha256(record),
            record=_freeze_json(record),
        )


class FeedbackChangeKind(Enum):
    CODE = "code"
    REQUIREMENT = "requirement"
    ACCEPTANCE_CRITERIA = "acceptance_criteria"
    DESIGN = "design"
    HIGH_RISK = "high_risk"
    OWNERSHIP = "ownership"
    CAPABILITY = "capability"
    TEST_PLAN = "test_plan"
    EXTERNAL_AUTHORITY = "external_authority"


@dataclass(frozen=True, slots=True)
class DevelopmentFeedback:
    item_id: str
    change_kind: FeedbackChangeKind
    path: str | None
    upstream_trace_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.item_id) is not str or not self.item_id:
            raise ContractError(
                "development_feedback_invalid", "feedback item ID must be non-empty"
            )
        if not isinstance(self.change_kind, FeedbackChangeKind):
            raise ContractError(
                "development_feedback_invalid", "feedback change kind is invalid"
            )
        if self.path is not None:
            try:
                ContentReference(self.path, Sha256Digest("0" * 64))
            except (TypeError, ValueError) as error:
                raise ContractError("development_feedback_invalid", str(error)) from error
        if (
            type(self.upstream_trace_ids) is not tuple
            or not self.upstream_trace_ids
            or len(set(self.upstream_trace_ids)) != len(self.upstream_trace_ids)
            or any(
                type(trace_id) is not str or _TRACE_ID.fullmatch(trace_id) is None
                for trace_id in self.upstream_trace_ids
            )
        ):
            raise ContractError(
                "development_feedback_invalid",
                "feedback must carry unique stable upstream trace IDs",
            )


@dataclass(frozen=True, slots=True)
class DevelopmentFeedbackAdmission:
    admitted: bool
    reason_code: str | None
    consumes_repair_cycle: bool
    upstream_trace_ids: tuple[str, ...]

    @classmethod
    def evaluate(
        cls,
        *,
        expected_context_digest: Sha256Digest,
        observed_context_digest: Sha256Digest,
        owned_source_paths: tuple[str, ...],
        feedback: tuple[DevelopmentFeedback, ...],
    ) -> "DevelopmentFeedbackAdmission":
        if not isinstance(expected_context_digest, Sha256Digest) or not isinstance(
            observed_context_digest, Sha256Digest
        ):
            raise ContractError(
                "development_feedback_invalid", "context digests are invalid"
            )
        if type(owned_source_paths) is not tuple or not owned_source_paths:
            raise ContractError(
                "development_feedback_invalid", "owned source paths must be non-empty"
            )
        for path in owned_source_paths:
            try:
                ContentReference(path, Sha256Digest("0" * 64))
            except (TypeError, ValueError) as error:
                raise ContractError("development_feedback_invalid", str(error)) from error
        if len(set(owned_source_paths)) != len(owned_source_paths):
            raise ContractError(
                "development_feedback_invalid", "owned source paths must be unique"
            )
        if type(feedback) is not tuple or not feedback or not all(
            isinstance(item, DevelopmentFeedback) for item in feedback
        ):
            raise ContractError(
                "development_feedback_invalid", "feedback items must be non-empty"
            )
        trace_ids = tuple(
            sorted({trace for item in feedback for trace in item.upstream_trace_ids})
        )
        if observed_context_digest != expected_context_digest:
            return cls(
                admitted=False,
                reason_code="development_context_mismatch",
                consumes_repair_cycle=False,
                upstream_trace_ids=trace_ids,
            )
        reason_by_kind = {
            FeedbackChangeKind.REQUIREMENT: "requirement_baseline_changed",
            FeedbackChangeKind.ACCEPTANCE_CRITERIA: "requirement_baseline_changed",
            FeedbackChangeKind.DESIGN: "design_requirement_change_required",
            FeedbackChangeKind.HIGH_RISK: "design_high_risk",
            FeedbackChangeKind.OWNERSHIP: "repair_scope_expansion_required",
            FeedbackChangeKind.CAPABILITY: "development_context_mismatch",
            FeedbackChangeKind.TEST_PLAN: "development_context_mismatch",
            FeedbackChangeKind.EXTERNAL_AUTHORITY: "development_context_mismatch",
        }
        for item in feedback:
            if item.change_kind is not FeedbackChangeKind.CODE:
                return cls(
                    admitted=False,
                    reason_code=reason_by_kind[item.change_kind],
                    consumes_repair_cycle=False,
                    upstream_trace_ids=trace_ids,
                )
            if item.path is None or item.path not in owned_source_paths:
                return cls(
                    admitted=False,
                    reason_code="repair_scope_expansion_required",
                    consumes_repair_cycle=False,
                    upstream_trace_ids=trace_ids,
                )
        return cls(
            admitted=True,
            reason_code=None,
            consumes_repair_cycle=False,
            upstream_trace_ids=trace_ids,
        )


def _json_copy(
    value: object, label: str, *, reason_code: str = "subject_invalid"
) -> dict[str, JsonValue]:
    if not isinstance(value, Mapping):
        raise ContractError(reason_code, f"{label} must be an object")
    copied = {
        key: _copy_json(item, reason_code=reason_code) for key, item in value.items()
    }
    if not all(type(key) is str for key in copied):
        raise ContractError(reason_code, f"{label} keys must be strings")
    canonical_sha256(copied)
    return copied


def _copy_json(value: object, *, reason_code: str) -> JsonValue:
    if value is None or type(value) in (bool, int, float, str):
        return value
    if isinstance(value, Mapping):
        if not all(type(key) is str for key in value):
            raise ContractError(reason_code, "JSON object keys must be strings")
        return {
            key: _copy_json(item, reason_code=reason_code)
            for key, item in value.items()
        }
    if type(value) in (list, tuple):
        return [_copy_json(item, reason_code=reason_code) for item in value]
    raise ContractError(
        reason_code, f"unsupported JSON value: {type(value).__name__}"
    )


def _freeze_json(value: JsonValue) -> Any:
    if type(value) is dict:
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if type(value) is list:
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if type(value) is tuple:
        return [_thaw_json(item) for item in value]
    if value is None or type(value) in (bool, int, float, str):
        return value
    raise TypeError(f"unsupported frozen JSON value: {type(value).__name__}")
