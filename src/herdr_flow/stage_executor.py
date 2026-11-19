from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .agent_launcher import (
    LaunchContext,
    ProviderLaunchProfile,
    ProviderRuntimeFacts,
)
from .artifacts import (
    ArtifactDecision,
    ArtifactExpectation,
    ArtifactRegistry,
    ArtifactValidationIssue,
)
from .canonical import canonical_json_bytes
from .configuration import ResolvedProject
from .digests import Sha256Digest, canonical_sha256
from .herdr_adapter import HerdrAdapter, HerdrAdapterError, TerminalFacts
from .identities import OperationId, derive_operation_id
from .run_store import RunStore
from .providers import ProviderCertificationKey
from .workflow import StageDefinition
from .workspace import (
    CandidateManifest,
    CommitReceipt,
    GeneratedWriteReceipt,
    GitEffects,
    TaskOwnership,
    WorkspaceSafetyError,
)
from .workspace_set import (
    RoleWorkspaceProjection,
    WorkspaceSetBaseline,
    WorkspaceSetInspector,
)


class StageExecutionError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class StageProviderContext:
    profile: ProviderLaunchProfile
    runtime_facts: ProviderRuntimeFacts
    certification_key: ProviderCertificationKey
    certification_root: Path
    scratch_roots: tuple[Path, ...] = ()
    cache_roots: tuple[Path, ...] = ()
    commit_message_file: Path | None = None
    git_index_file: Path | None = None

    def __post_init__(self) -> None:
        certification = Path(self.certification_root)
        scratch = tuple(Path(path) for path in self.scratch_roots)
        cache = tuple(Path(path) for path in self.cache_roots)
        if not certification.is_absolute() or any(
            not path.is_absolute() for path in (*scratch, *cache)
        ):
            raise StageExecutionError(
                "stage_spec_invalid", "Provider context roots must be absolute"
            )
        object.__setattr__(
            self, "certification_root", certification.resolve(strict=False)
        )
        object.__setattr__(
            self,
            "scratch_roots",
            tuple(path.resolve(strict=False) for path in scratch),
        )
        object.__setattr__(
            self,
            "cache_roots",
            tuple(path.resolve(strict=False) for path in cache),
        )


@dataclass(frozen=True, slots=True)
class StageWorkspaceGuard:
    baseline: WorkspaceSetBaseline
    project: ResolvedProject
    ownership: TaskOwnership
    generated_receipt: GeneratedWriteReceipt | None = None


@dataclass(frozen=True, slots=True)
class StageAttemptSpec:
    run_id: str
    workflow_name: str
    workflow_version: str
    stage: StageDefinition
    attempt_number: int
    attempt_kind: str
    instruction: str
    coordinator_address: str
    terminal_name: str
    parent_terminal: str | None
    working_directory: Path
    artifact_target: Path
    artifact_name: str
    source_roots: tuple[Path, ...]
    projection: RoleWorkspaceProjection
    expectation: ArtifactExpectation
    subject_fingerprint: Sha256Digest
    core_namespace: str
    machine_identity: str
    provider_identity: str
    provider_session_id: str
    workspace_guard: StageWorkspaceGuard
    provider_context: StageProviderContext | None = None

    def __post_init__(self) -> None:
        if type(self.attempt_number) is not int or self.attempt_number < 1:
            raise StageExecutionError(
                "stage_spec_invalid", "Attempt number must be positive"
            )
        for label, value in (
            ("Run ID", self.run_id),
            ("Workflow name", self.workflow_name),
            ("Workflow version", self.workflow_version),
            ("Attempt kind", self.attempt_kind),
            ("instruction", self.instruction),
            ("Coordinator address", self.coordinator_address),
            ("terminal name", self.terminal_name),
            ("Artifact name", self.artifact_name),
            ("Core namespace", self.core_namespace),
            ("machine identity", self.machine_identity),
            ("Provider identity", self.provider_identity),
            ("Provider session ID", self.provider_session_id),
        ):
            if type(value) is not str or not value or "\x00" in value:
                raise StageExecutionError(
                    "stage_spec_invalid", f"{label} must be a safe non-empty string"
                )
        working = Path(self.working_directory)
        artifact = Path(self.artifact_target)
        sources = tuple(Path(path) for path in self.source_roots)
        if not working.is_absolute() or not artifact.is_absolute() or any(
            not path.is_absolute() for path in sources
        ):
            raise StageExecutionError(
                "stage_spec_invalid", "Stage paths must be absolute"
            )
        working = working.resolve(strict=False)
        artifact = artifact.resolve(strict=False)
        sources = tuple(path.resolve(strict=False) for path in sources)
        if artifact.name != self.artifact_name or not artifact.is_relative_to(working):
            raise StageExecutionError(
                "stage_spec_invalid",
                "Artifact target must be the named file below the Attempt root",
            )
        if self.projection.role != self.stage.role:
            raise StageExecutionError(
                "stage_spec_invalid", "role projection does not match the Stage role"
            )
        if (
            self.expectation.run_id != self.run_id
            or self.expectation.workflow_name != self.workflow_name
            or self.expectation.workflow_version != self.workflow_version
            or self.expectation.stage != self.stage.id
            or self.expectation.attempt != self.attempt_number
            or self.expectation.schema_identity != self.stage.artifact_schema
            or self.expectation.subject_digest != self.subject_fingerprint
        ):
            raise StageExecutionError(
                "stage_spec_invalid", "Artifact expectation does not match the Attempt"
            )
        local_roots = tuple(
            Path(path).resolve(strict=False)
            for path in self.projection.writable_local_roots
        )
        if not any(
            working == root or working.is_relative_to(root) for root in local_roots
        ):
            raise StageExecutionError(
                "stage_spec_invalid",
                "Attempt root is not in the role's local writable projection",
            )
        declared_sources = tuple(
            Path(path).resolve(strict=False)
            for path in self.projection.readable_workspace_roots
        )
        if sources != declared_sources:
            raise StageExecutionError(
                "stage_spec_invalid",
                "source roots must exactly match the role workspace projection",
            )
        if self.provider_context is not None:
            declared_local = set(local_roots)
            if not set(
                (*self.provider_context.scratch_roots, *self.provider_context.cache_roots)
            ) <= declared_local:
                raise StageExecutionError(
                    "stage_spec_invalid",
                    "Provider scratch and cache roots must be role-projected",
                )
        target_root = self.workspace_guard.baseline.member(
            self.workspace_guard.baseline.target_workspace
        ).baseline.root
        if sources != (target_root,):
            raise StageExecutionError(
                "stage_spec_invalid",
                "Stage source root differs from the frozen Workspace Set target",
            )
        if self.workspace_guard.project.effective_digest != (
            self.workspace_guard.baseline.project_digest
        ):
            raise StageExecutionError(
                "stage_spec_invalid", "Workspace Set Project digest is inconsistent"
            )
        object.__setattr__(self, "working_directory", working)
        object.__setattr__(self, "artifact_target", artifact)
        object.__setattr__(self, "source_roots", sources)

    @property
    def terminal_labels(self) -> Mapping[str, str]:
        return MappingProxyType(
            {
                "workflow": self.workflow_name,
                "run": self.run_id,
                "stage": self.stage.id,
                "attempt": str(self.attempt_number),
                "role": self.stage.role,
            }
        )

    def first_message(self) -> str:
        record = {
            "schema": "herdr-flow.stage-task@1",
            "run_id": self.run_id,
            "workflow": {
                "name": self.workflow_name,
                "version": self.workflow_version,
            },
            "stage": self.stage.id,
            "attempt": self.attempt_number,
            "attempt_kind": self.attempt_kind,
            "role": self.stage.role,
            "coordinator_address": self.coordinator_address,
            "instruction": self.instruction,
            "artifact_target": str(self.artifact_target),
            "source_roots": [str(path) for path in self.source_roots],
            "upstream_artifacts": [
                dict(reference) for reference in self.expectation.upstream_artifacts
            ],
            "candidate_fingerprint": self.expectation.subject_value.get(
                "change_fingerprint"
            ),
            "subject": {
                "schema": self.expectation.subject_schema,
                "sha256": str(self.expectation.subject_digest),
                "value": dict(self.expectation.subject_value),
            },
            "workspace_projection": {
                "readable_workspaces": list(self.projection.readable_workspaces),
                "readable_workspace_roots": [
                    str(path) for path in self.projection.readable_workspace_roots
                ],
                "writable_target_paths": list(
                    self.projection.writable_target_paths
                ),
                "writable_generated_roots": list(
                    self.projection.writable_generated_roots
                ),
                "git_pathspec": list(self.projection.git_pathspec),
                "writable_local_roots": [
                    str(path) for path in self.projection.writable_local_roots
                ],
                "capabilities": list(self.projection.capabilities),
                "allowed_commands": [
                    list(command) for command in self.projection.allowed_commands
                ],
                "teardown_required": self.projection.teardown_required,
                "resources": [
                    {
                        "kind": resource.kind,
                        "id": resource.id,
                        "workspace": resource.workspace,
                        "path": str(resource.realpath),
                        "sha256": str(resource.digest),
                    }
                    for resource in self.projection.resources
                ],
            },
        }
        return canonical_json_bytes(record).decode("utf-8")

    @property
    def launch_operation_id(self) -> OperationId:
        return derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=self.run_id,
            stage_id=self.stage.id,
            attempt_number=self.attempt_number,
            action_kind="terminal_launch",
            action_ordinal=1,
            subject_fingerprint=str(self.subject_fingerprint),
            input_digest=str(self.expectation.input_set_digest),
        )


@dataclass(frozen=True, slots=True)
class StageExecutionResult:
    disposition: str
    reason_code: str | None
    operation_id: OperationId
    terminal_address: str | None
    semantic_outcome: str | None = None
    artifact_reference: str | None = None


@dataclass(frozen=True, slots=True)
class StageRecoveryDecision:
    action: str
    reason_code: str | None
    operation_id: OperationId
    terminal_address: str | None


@dataclass(frozen=True, slots=True)
class _ArtifactCandidateRead:
    record: Mapping[str, Any]
    artifact: Mapping[str, Any] | None
    digest: Sha256Digest
    format_issue: ArtifactValidationIssue | None = None


class StageExecutor:
    def __init__(
        self,
        *,
        store: RunStore,
        adapter: HerdrAdapter,
        artifacts: ArtifactRegistry,
        crash_hook: Callable[[str], None] | None = None,
    ) -> None:
        self._store = store
        self._adapter = adapter
        self._artifacts = artifacts
        self._crash_hook = crash_hook

    def start(self, spec: StageAttemptSpec) -> StageExecutionResult:
        if spec.stage.artifact_schema not in self._artifacts.schema_identities:
            raise StageExecutionError(
                "artifact_schema_unsupported",
                "Stage Artifact schema is not enabled by the Registry",
            )
        operation_id = spec.launch_operation_id
        delivery_operation_id = self.operation_id(
            spec, action_kind="initial_task_delivery", action_ordinal=1
        )
        with self._store.mutate(spec.run_id) as owner:
            if owner.snapshot.input_set_digest != spec.expectation.input_set_digest:
                raise StageExecutionError(
                    "input_set_changed",
                    "Attempt Input Set differs from current durable Run state",
                )
            accepted_result = self._accepted_artifact_result(
                owner, spec, operation_id
            )
            if accepted_result is not None:
                return accepted_result
            if owner.snapshot.desired_action == "cancel_requested":
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="cancel_requested",
                    operation_id=operation_id,
                    terminal_address=None,
                )
            attempt_key = f"{spec.stage.id}/{spec.attempt_number}"
            if attempt_key not in owner.snapshot.attempts:
                owner.plan_attempt(
                    spec.stage.id,
                    spec.attempt_number,
                    self._attempt_record(spec),
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            self._crash("after_attempt_plan")
            operation_existed = str(operation_id) in owner.snapshot.operations
            receipt = (
                owner.read_operation_receipt(operation_id)
                if operation_existed
                else None
            )
            candidate_result = self._process_existing_candidate(
                owner, spec, operation_id, receipt
            )
            if candidate_result is not None:
                return candidate_result
            if not operation_existed:
                self._adapter.require_template(spec.stage.template)
                owner.prepare_operation(
                    operation_id,
                    self._launch_intent(spec),
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.prepare_operation(
                    delivery_operation_id,
                    {
                        "action": "initial_task_delivery",
                        "launch_operation_id": str(operation_id),
                        "task_digest": str(
                            Sha256Digest.from_bytes(spec.first_message().encode())
                        ),
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            if receipt is not None:
                delivery_receipt = owner.read_operation_receipt(
                    delivery_operation_id
                )
                if delivery_receipt is None:
                    return StageExecutionResult(
                        disposition="human_required",
                        reason_code="initial_task_delivery_unknown",
                        operation_id=delivery_operation_id,
                        terminal_address=self._receipt_address(receipt),
                    )
                if delivery_receipt.get("verified") is not True:
                    reason = delivery_receipt.get("failure_reason")
                    return StageExecutionResult(
                        disposition="human_required",
                        reason_code=(
                            reason
                            if type(reason) is str
                            else "initial_task_delivery_unknown"
                        ),
                        operation_id=delivery_operation_id,
                        terminal_address=self._receipt_address(receipt),
                    )
                return self._reattach_from_receipt(spec, operation_id, receipt)
            if operation_existed:
                listing = self._adapter.list_terminals(
                    labels=spec.terminal_labels, include_finished=True
                )
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=(
                        "launch_outcome_ambiguous"
                        if listing.terminals
                        else "launch_effect_absence_unproven"
                    ),
                    operation_id=operation_id,
                    terminal_address=None,
                )
            launch_environment = self._bootstrap_environment(spec)
            self._crash("before_terminal_launch")
            try:
                launch = self._adapter.run_template(
                    template=spec.stage.template,
                    task=spec.first_message(),
                    cwd=spec.working_directory,
                    name=spec.terminal_name,
                    parent=spec.parent_terminal,
                    labels=spec.terminal_labels,
                    environment=launch_environment,
                )
            except HerdrAdapterError as error:
                address = error.facts.get("address")
                launch_verified = (
                    error.reason_code
                    in {"first_message_not_sent", "first_message_not_started"}
                    and type(address) is str
                )
                launch_receipt: dict[str, Any] = {
                    "core_id": self._adapter.welcome.core_id,
                    "core_generation": self._adapter.welcome.generation,
                    "core_namespace": spec.core_namespace,
                    "machine_identity": spec.machine_identity,
                    "provider_identity": spec.provider_identity,
                    "provider_session_id": spec.provider_session_id,
                    "verified": launch_verified,
                    "failure_reason": (
                        None if launch_verified else error.reason_code
                    ),
                    "facts": error.facts,
                }
                if type(address) is str:
                    launch_receipt.update(
                        {
                            "terminal_address": address,
                            "terminal_name": error.facts.get("name"),
                            "template": error.facts.get("template"),
                            "parent": error.facts.get("parent"),
                            "labels": error.facts.get("labels"),
                        }
                    )
                owner.record_receipt(
                    operation_id,
                    outcome="verified" if launch_verified else "failed",
                    receipt=launch_receipt,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.record_receipt(
                    delivery_operation_id,
                    outcome=("ambiguous" if launch_verified else "failed"),
                    receipt={
                        "verified": False,
                        "failure_reason": error.reason_code,
                        "terminal_address": (
                            address if type(address) is str else None
                        ),
                        "first_message": error.facts.get("first_message"),
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=error.reason_code,
                    operation_id=operation_id,
                    terminal_address=(address if type(address) is str else None),
                )
            self._verify_terminal(spec, launch.terminal)
            self._crash("after_terminal_launch")
            context_reference = self._publish_provider_context(
                spec,
                terminal_address=launch.terminal.address,
                owner_epoch=owner.snapshot.owner_epoch,
            )
            owner.record_receipt(
                operation_id,
                outcome="verified",
                receipt={
                    "core_id": self._adapter.welcome.core_id,
                    "core_generation": self._adapter.welcome.generation,
                    "core_namespace": spec.core_namespace,
                    "machine_identity": spec.machine_identity,
                    "provider_identity": spec.provider_identity,
                    "provider_session_id": spec.provider_session_id,
                    "verified": True,
                    "terminal_address": launch.terminal.address,
                    "terminal_name": launch.terminal.name,
                    "template": launch.terminal.template,
                    "parent": launch.terminal.parent,
                    "labels": dict(launch.terminal.labels),
                    "provider_context": context_reference,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            self._crash("after_launch_receipt")
            owner.record_receipt(
                delivery_operation_id,
                outcome="verified",
                receipt={
                    "verified": True,
                    "terminal_address": launch.terminal.address,
                    "first_message": {
                        "sent": launch.first_message.sent,
                        "started": launch.first_message.started,
                        "turn": launch.first_message.turn,
                        "reason": launch.first_message.reason,
                    },
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            self._crash("after_delivery_receipt")
            return StageExecutionResult(
                disposition="launched",
                reason_code=None,
                operation_id=operation_id,
                terminal_address=launch.terminal.address,
            )

    def apply_commit_effect(
        self,
        spec: StageAttemptSpec,
        *,
        candidate: CandidateManifest,
    ) -> CommitReceipt:
        if spec.stage.role != "committer":
            raise StageExecutionError(
                "commit_effect_forbidden",
                "only the Committer Stage can request a Coordinator Git effect",
            )
        expected_fingerprint = spec.expectation.subject_value.get(
            "change_fingerprint"
        )
        if expected_fingerprint != str(candidate.fingerprint):
            raise StageExecutionError(
                "commit_intent_mismatch",
                "Committer subject differs from the approved candidate",
            )
        target = spec.workspace_guard.baseline.member(
            spec.workspace_guard.baseline.target_workspace
        ).baseline
        operation_id = derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=spec.run_id,
            stage_id=spec.stage.id,
            attempt_number=spec.attempt_number,
            action_kind="git_commit",
            action_ordinal=1,
            subject_fingerprint=str(candidate.fingerprint),
            input_digest=str(spec.expectation.input_set_digest),
        )
        with self._store.mutate(spec.run_id) as owner:
            if owner.snapshot.input_set_digest != spec.expectation.input_set_digest:
                raise StageExecutionError(
                    "input_set_changed",
                    "Commit effect Input Set differs from durable Run state",
                )
            artifact_key = (
                f"{spec.stage.id}/{spec.attempt_number}/{spec.artifact_name}"
            )
            if artifact_key not in owner.snapshot.artifacts:
                raise StageExecutionError(
                    "commit_approval_missing",
                    "Coordinator Git effect requires an accepted Commit approval",
                )
            _, accepted_artifact = owner.read_accepted_artifact(artifact_key)
            approval = self._thaw_json(accepted_artifact)
            if not isinstance(approval, dict):
                raise StageExecutionError(
                    "accepted_artifact_invalid",
                    "accepted Commit approval is not an object",
                )
            decision = self._artifacts.validate_candidate(
                approval,
                expectation=spec.expectation,
                format_repairs_used=0,
            )
            if not decision.accepted or approval.get("outcome") != "approved":
                raise StageExecutionError(
                    "commit_approval_invalid",
                    "accepted Commit Artifact does not approve this effect",
                )
            payload = approval.get("payload")
            if not isinstance(payload, dict):
                raise StageExecutionError(
                    "commit_approval_invalid",
                    "accepted Commit approval payload is malformed",
                )
            exact_paths = tuple(
                sorted(
                    {
                        path
                        for entry in candidate.entries
                        for path in (entry.path, entry.old_path)
                        if path is not None
                    },
                    key=lambda path: path.encode("utf-8"),
                )
            )
            subject = payload.get("subject")
            if (
                payload.get("base_head") != target.head
                or payload.get("candidate_fingerprint")
                != str(candidate.fingerprint)
                or payload.get("exact_paths") != list(exact_paths)
                or type(subject) is not str
                or not subject
                or any(character in subject for character in ("\x00", "\r", "\n"))
            ):
                raise StageExecutionError(
                    "commit_intent_mismatch",
                    "accepted Commit approval differs from the frozen intent",
                )
            message = subject.encode("utf-8") + b"\n"
            if str(operation_id) in owner.snapshot.operations:
                recovered = GitEffects.rehydrate(owner, operation_id)
                if recovered.prepared.intent.message != message:
                    raise StageExecutionError(
                        "commit_intent_mismatch",
                        "recovered Commit effect has different message bytes",
                    )
                try:
                    return GitEffects.reconcile(
                        owner,
                        recovered.prepared,
                        target,
                        spec.workspace_guard.ownership,
                        candidate,
                        generated_receipt=spec.workspace_guard.generated_receipt,
                    )
                except WorkspaceSafetyError as error:
                    if error.reason_code != "commit_effect_absent":
                        raise
                    return GitEffects.execute(
                        owner,
                        recovered.prepared,
                        target,
                        spec.workspace_guard.ownership,
                        candidate,
                        generated_receipt=spec.workspace_guard.generated_receipt,
                    )
            prepared = GitEffects.prepare(
                owner,
                operation_id,
                target,
                spec.workspace_guard.ownership,
                candidate,
                message=message,
                generated_receipt=spec.workspace_guard.generated_receipt,
            )
            self._crash("after_commit_effect_prepare")
            return GitEffects.execute(
                owner,
                prepared,
                target,
                spec.workspace_guard.ownership,
                candidate,
                generated_receipt=spec.workspace_guard.generated_receipt,
            )

    def observe(
        self,
        spec: StageAttemptSpec,
        *,
        wait_timeout: float | None = None,
        format_repairs_used: int = 0,
    ) -> StageExecutionResult:
        operation_id = spec.launch_operation_id
        with self._store.mutate(spec.run_id) as owner:
            accepted_result = self._accepted_artifact_result(
                owner, spec, operation_id
            )
            if accepted_result is not None:
                return accepted_result
            operation = owner.snapshot.operations.get(str(operation_id))
            if operation is None:
                raise StageExecutionError(
                    "stage_not_started", "Stage launch operation is not prepared"
                )
            receipt = owner.read_operation_receipt(operation_id)
            terminal_address = (
                self._receipt_address(receipt) if receipt is not None else None
            )
            candidate_read = self._read_candidate(spec.artifact_target)
            if candidate_read is not None:
                format_repairs_used, repair_pending = self._format_repair_state(
                    owner, spec, candidate_read.digest
                )
                candidate = candidate_read.artifact
                if candidate is None:
                    exhausted = format_repairs_used >= 1
                    issue = candidate_read.format_issue
                    if issue is None:
                        raise StageExecutionError(
                            "artifact_candidate_format_invalid",
                            "Malformed Artifact candidate has no validation issue",
                        )
                    decision = ArtifactDecision(
                        accepted=False,
                        action=(
                            "human_required"
                            if exhausted
                            else "request_format_repair"
                        ),
                        reason_code=(
                            "artifact_invalid_after_repair"
                            if exhausted
                            else "artifact_invalid"
                        ),
                        errors=(issue,),
                        artifact=None,
                        format_repairs_used=format_repairs_used,
                    )
                else:
                    decision = self._artifacts.validate_candidate(
                        candidate,
                        expectation=spec.expectation,
                        format_repairs_used=format_repairs_used,
                    )
                candidate_id = (
                    f"candidate_{candidate_read.digest.hexadecimal[:24]}"
                )
                self._crash("before_candidate_record")
                reference = owner.record_candidate(
                    spec.stage.id,
                    spec.attempt_number,
                    candidate_id,
                    candidate_read.record,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self._crash("after_candidate_record")
                if decision.accepted:
                    if candidate is None:
                        raise StageExecutionError(
                            "artifact_candidate_format_invalid",
                            "Malformed Artifact candidate cannot be accepted",
                        )
                    try:
                        target = spec.workspace_guard.baseline.member(
                            spec.workspace_guard.baseline.target_workspace
                        ).baseline
                        writes_target = bool(spec.projection.writable_target_paths)
                        workspace_candidate = (
                            CandidateManifest.capture(
                                target, spec.workspace_guard.ownership
                            )
                            if writes_target
                            else None
                        )
                        WorkspaceSetInspector.verify(
                            spec.workspace_guard.baseline,
                            spec.workspace_guard.project,
                            (
                                spec.workspace_guard.ownership
                                if writes_target
                                else None
                            ),
                            workspace_candidate,
                            generated_receipt=spec.workspace_guard.generated_receipt,
                        )
                    except WorkspaceSafetyError as error:
                        owner.reject_candidate(
                            reference,
                            reason=error.reason_code,
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )
                        return StageExecutionResult(
                            disposition="human_required",
                            reason_code=error.reason_code,
                            operation_id=operation_id,
                            terminal_address=terminal_address,
                        )
                    accepted = owner.accept_artifact(
                        reference,
                        spec.artifact_name,
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    self._crash("after_artifact_acceptance")
                    outcome = candidate.get("outcome")
                    if type(outcome) is not str:
                        raise StageExecutionError(
                            "artifact_candidate_invalid",
                            "accepted Artifact has no semantic outcome",
                        )
                    disposition = self.artifact_disposition(outcome)
                    return StageExecutionResult(
                        disposition=disposition,
                        reason_code=None,
                        operation_id=operation_id,
                        terminal_address=terminal_address,
                        semantic_outcome=outcome,
                        artifact_reference=accepted.path,
                    )
                owner.reject_candidate(
                    reference,
                    reason=decision.reason_code or "artifact_invalid",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                if decision.action == "request_format_repair":
                    if repair_pending:
                        return StageExecutionResult(
                            disposition="format_failure",
                            reason_code="format_repair_pending",
                            operation_id=operation_id,
                            terminal_address=terminal_address,
                        )
                    if receipt is None:
                        return StageExecutionResult(
                            disposition="human_required",
                            reason_code="launch_outcome_ambiguous",
                            operation_id=operation_id,
                            terminal_address=None,
                        )
                    send_result = self._send_format_repair(
                        owner, spec, receipt, decision, candidate_read.digest
                    )
                    if send_result is not None:
                        return send_result
                return StageExecutionResult(
                    disposition=(
                        "format_failure"
                        if decision.action == "request_format_repair"
                        else "human_required"
                    ),
                    reason_code=decision.reason_code,
                    operation_id=operation_id,
                    terminal_address=terminal_address,
                )

            if receipt is None:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="launch_outcome_ambiguous",
                    operation_id=operation_id,
                    terminal_address=None,
                )

            try:
                terminal = self._terminal_from_receipt(spec, receipt)
                if terminal.status == "blocked":
                    observation = {
                        "core_id": self._adapter.welcome.core_id,
                        "terminal_address": terminal.address,
                        "terminal": {
                            "state": terminal.state,
                            "status": terminal.status,
                            "turn": terminal.turn,
                            "reported": terminal.reported,
                            "exit_code": terminal.exit_code,
                            "reason": terminal.reason,
                        },
                        "wait": None,
                    }
                    owner.record_observation(
                        operation_id,
                        f"observation_{canonical_sha256(observation).hexadecimal[:24]}",
                        observation,
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    block_kind = (
                        terminal.status_facts.kind
                        if terminal.status_facts is not None
                        else None
                    )
                    return StageExecutionResult(
                        disposition="provider_blocked",
                        reason_code=(
                            f"provider_blocked_{block_kind}"
                            if block_kind in {"auth", "permission", "question"}
                            else "provider_blocked"
                        ),
                        operation_id=operation_id,
                        terminal_address=terminal.address,
                    )
                waited = self._adapter.wait_terminal(
                    terminal.address, timeout=wait_timeout
                )
            except HerdrAdapterError as error:
                if error.reason_code == "terminal_lost":
                    return StageExecutionResult(
                        disposition="terminal_lost",
                        reason_code="terminal_lost_without_artifact",
                        operation_id=operation_id,
                        terminal_address=self._receipt_address(receipt),
                    )
                raise
            except StageExecutionError as error:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=error.reason_code,
                    operation_id=operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            observation = {
                "core_id": self._adapter.welcome.core_id,
                "terminal_address": terminal.address,
                "terminal": {
                    "state": terminal.state,
                    "status": terminal.status,
                    "turn": terminal.turn,
                    "reported": terminal.reported,
                    "exit_code": terminal.exit_code,
                    "reason": terminal.reason,
                },
                "wait": {
                    "ended": waited.ended,
                    "reason": waited.reason,
                    "turn": waited.turn,
                    "status": waited.status,
                    "exit_code": waited.exit_code,
                    "signal": waited.signal,
                },
            }
            observation_id = (
                f"observation_{canonical_sha256(observation).hexadecimal[:24]}"
            )
            owner.record_observation(
                operation_id,
                observation_id,
                observation,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            self._crash("after_terminal_observation")
            if waited.reason == "timeout":
                return StageExecutionResult(
                    disposition="timeout",
                    reason_code="wait_timeout",
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            if waited.reason == "running" or not waited.ended:
                return StageExecutionResult(
                    disposition="running",
                    reason_code=None,
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            if waited.reason == "exit":
                return StageExecutionResult(
                    disposition="exited",
                    reason_code="terminal_exited_without_artifact",
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            return StageExecutionResult(
                disposition="artifact_pending",
                reason_code="terminal_boundary_without_artifact",
                operation_id=operation_id,
                terminal_address=terminal.address,
            )

    def reconcile(self, spec: StageAttemptSpec) -> StageRecoveryDecision:
        operation_id = spec.launch_operation_id
        with self._store.mutate(spec.run_id) as owner:
            accepted_result = self._accepted_artifact_result(
                owner, spec, operation_id
            )
            if accepted_result is not None:
                return StageRecoveryDecision(
                    action="use_accepted_artifact",
                    reason_code=None,
                    operation_id=operation_id,
                    terminal_address=None,
                )
            operation = owner.snapshot.operations.get(str(operation_id))
            receipt = (
                owner.read_operation_receipt(operation_id)
                if operation is not None
                else None
            )
            candidate_read = self._read_candidate(spec.artifact_target)
            if candidate_read is not None:
                attempt_key = f"{spec.stage.id}/{spec.attempt_number}"
                if attempt_key not in owner.snapshot.attempts:
                    return StageRecoveryDecision(
                        action="human_required",
                        reason_code="candidate_without_admitted_attempt",
                        operation_id=operation_id,
                        terminal_address=None,
                    )
                format_repairs_used, repair_pending = self._format_repair_state(
                    owner, spec, candidate_read.digest
                )
                candidate = candidate_read.artifact
                if candidate is None:
                    issue = candidate_read.format_issue
                    if issue is None:
                        raise StageExecutionError(
                            "artifact_candidate_format_invalid",
                            "Malformed Artifact candidate has no validation issue",
                        )
                    decision = ArtifactDecision(
                        accepted=False,
                        action=(
                            "human_required"
                            if format_repairs_used >= 1
                            else "request_format_repair"
                        ),
                        reason_code=(
                            "artifact_invalid_after_repair"
                            if format_repairs_used >= 1
                            else "artifact_invalid"
                        ),
                        errors=(issue,),
                        artifact=None,
                        format_repairs_used=format_repairs_used,
                    )
                else:
                    decision = self._artifacts.validate_candidate(
                        candidate,
                        expectation=spec.expectation,
                        format_repairs_used=format_repairs_used,
                    )
                reference = owner.record_candidate(
                    spec.stage.id,
                    spec.attempt_number,
                    f"candidate_{candidate_read.digest.hexadecimal[:24]}",
                    candidate_read.record,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                if decision.accepted:
                    if candidate is None:
                        raise StageExecutionError(
                            "artifact_candidate_format_invalid",
                            "Malformed Artifact candidate cannot be accepted",
                        )
                    try:
                        target = spec.workspace_guard.baseline.member(
                            spec.workspace_guard.baseline.target_workspace
                        ).baseline
                        writes_target = bool(spec.projection.writable_target_paths)
                        workspace_candidate = (
                            CandidateManifest.capture(
                                target, spec.workspace_guard.ownership
                            )
                            if writes_target
                            else None
                        )
                        WorkspaceSetInspector.verify(
                            spec.workspace_guard.baseline,
                            spec.workspace_guard.project,
                            (
                                spec.workspace_guard.ownership
                                if writes_target
                                else None
                            ),
                            workspace_candidate,
                            generated_receipt=spec.workspace_guard.generated_receipt,
                        )
                    except WorkspaceSafetyError as error:
                        owner.reject_candidate(
                            reference,
                            reason=error.reason_code,
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )
                        return StageRecoveryDecision(
                            action="human_required",
                            reason_code=error.reason_code,
                            operation_id=operation_id,
                            terminal_address=(
                                self._receipt_address(receipt)
                                if receipt is not None
                                else None
                            ),
                        )
                    owner.accept_artifact(
                        reference,
                        spec.artifact_name,
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    return StageRecoveryDecision(
                        action="use_accepted_artifact",
                        reason_code=None,
                        operation_id=operation_id,
                        terminal_address=(
                            self._receipt_address(receipt)
                            if receipt is not None
                            else None
                        ),
                    )
                owner.reject_candidate(
                    reference,
                    reason=decision.reason_code or "artifact_invalid",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                if decision.action == "request_format_repair" and repair_pending:
                    return StageRecoveryDecision(
                        action="wait_for_candidate_rewrite",
                        reason_code="format_repair_pending",
                        operation_id=operation_id,
                        terminal_address=(
                            self._receipt_address(receipt)
                            if receipt is not None
                            else None
                        ),
                    )
                if decision.action == "request_format_repair" and receipt is not None:
                    send_result = self._send_format_repair(
                        owner, spec, receipt, decision, candidate_read.digest
                    )
                    if send_result is not None:
                        return StageRecoveryDecision(
                            action="human_required",
                            reason_code=send_result.reason_code,
                            operation_id=send_result.operation_id,
                            terminal_address=send_result.terminal_address,
                        )
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code=(
                        "launch_outcome_ambiguous"
                        if receipt is None
                        else decision.reason_code
                    ),
                    operation_id=operation_id,
                    terminal_address=(
                        self._receipt_address(receipt)
                        if receipt is not None
                        else None
                    ),
                )
            if operation is None:
                return StageRecoveryDecision(
                    action="start",
                    reason_code=None,
                    operation_id=operation_id,
                    terminal_address=None,
                )
            if receipt is None:
                listing = self._adapter.list_terminals(
                    labels=spec.terminal_labels, include_finished=True
                )
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code=(
                        "launch_outcome_ambiguous"
                        if listing.terminals
                        else "launch_effect_absence_unproven"
                    ),
                    operation_id=operation_id,
                    terminal_address=None,
                )
            delivery_operation_id = self.operation_id(
                spec, action_kind="initial_task_delivery", action_ordinal=1
            )
            if str(delivery_operation_id) not in owner.snapshot.operations:
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code="initial_task_delivery_unknown",
                    operation_id=delivery_operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            delivery_receipt = owner.read_operation_receipt(delivery_operation_id)
            if delivery_receipt is None:
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code="initial_task_delivery_unknown",
                    operation_id=delivery_operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            if delivery_receipt.get("verified") is not True:
                failure_reason = delivery_receipt.get("failure_reason")
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code=(
                        failure_reason
                        if type(failure_reason) is str
                        else "initial_task_delivery_unknown"
                    ),
                    operation_id=delivery_operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            try:
                address = self._validated_receipt_address(spec, receipt)
                observer = self._adapter.subscribe_events(
                    labels=spec.terminal_labels, terminal=address
                )
                snapshot = observer.snapshot
                snapshot_record = {
                    "core_id": self._adapter.welcome.core_id,
                    "core_generation": self._adapter.welcome.generation,
                    "sequence": snapshot.seq,
                    "requested_terminal": address,
                    "terminals": [
                        {
                            "address": terminal.address,
                            "name": terminal.name,
                            "template": terminal.template,
                            "parent": terminal.parent,
                            "labels": dict(terminal.labels),
                            "state": terminal.state,
                            "status": terminal.status,
                            "turn": terminal.turn,
                            "exit_code": terminal.exit_code,
                            "reason": terminal.reason,
                        }
                        for terminal in snapshot.terminals
                    ],
                }
                owner.record_observation(
                    operation_id,
                    f"reconcile_{canonical_sha256(snapshot_record).hexadecimal[:24]}",
                    snapshot_record,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                matches = tuple(
                    terminal
                    for terminal in snapshot.terminals
                    if terminal.address == address
                )
                if len(matches) != 1 or len(snapshot.terminals) != 1:
                    if not matches and not snapshot.terminals:
                        raise HerdrAdapterError(
                            "terminal_lost",
                            "fresh event snapshot has no exact terminal",
                            facts={"terminal": address, "seq": snapshot.seq},
                        )
                    raise StageExecutionError(
                        "terminal_binding_conflict",
                        "fresh event snapshot does not contain one exact terminal",
                    )
                terminal = matches[0]
                self._verify_terminal(spec, terminal)
            except HerdrAdapterError as error:
                if error.reason_code != "terminal_lost":
                    return StageRecoveryDecision(
                        action="human_required",
                        reason_code=error.reason_code,
                        operation_id=operation_id,
                        terminal_address=self._receipt_address(receipt),
                    )
                recovery_safe = spec.stage.role in {"analyzer", "reviewer"}
                return StageRecoveryDecision(
                    action=("new_recovery_attempt" if recovery_safe else "human_required"),
                    reason_code=(
                        "exact_terminal_lost"
                        if recovery_safe
                        else "side_effecting_terminal_lost"
                    ),
                    operation_id=operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            except StageExecutionError as error:
                return StageRecoveryDecision(
                    action="human_required",
                    reason_code=error.reason_code,
                    operation_id=operation_id,
                    terminal_address=self._receipt_address(receipt),
                )
            if terminal.state == "finished":
                return StageRecoveryDecision(
                    action="collect_candidate",
                    reason_code="terminal_finished_without_artifact",
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            return StageRecoveryDecision(
                action="reattach_exact",
                reason_code=None,
                operation_id=operation_id,
                terminal_address=terminal.address,
            )

    def stop(
        self,
        spec: StageAttemptSpec,
        *,
        reason: str,
        interrupt_timeout: float = 10.0,
    ) -> StageExecutionResult:
        if reason not in {"explicit_cancel", "mandatory_teardown"}:
            raise StageExecutionError(
                "terminal_stop_forbidden",
                "terminal interrupt and kill require cancellation or teardown",
            )
        launch_operation_id = spec.launch_operation_id
        interrupt_operation_id = self._operation_id(
            spec, action_kind="terminal_interrupt", action_ordinal=1
        )
        with self._store.mutate(spec.run_id) as owner:
            if reason == "explicit_cancel":
                owner.request_cancel(
                    reason=reason,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            if str(launch_operation_id) not in owner.snapshot.operations:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="launch_outcome_ambiguous",
                    operation_id=interrupt_operation_id,
                    terminal_address=None,
                )
            launch_receipt = owner.read_operation_receipt(launch_operation_id)
            if launch_receipt is None:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="launch_outcome_ambiguous",
                    operation_id=interrupt_operation_id,
                    terminal_address=None,
                )
            try:
                terminal = self._terminal_from_receipt(spec, launch_receipt)
            except HerdrAdapterError as error:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=(
                        "terminal_stop_outcome_ambiguous"
                        if error.reason_code == "terminal_lost"
                        else error.reason_code
                    ),
                    operation_id=interrupt_operation_id,
                    terminal_address=self._receipt_address(launch_receipt),
                )
            except StageExecutionError as error:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=error.reason_code,
                    operation_id=interrupt_operation_id,
                    terminal_address=(
                        launch_receipt.get("terminal_address")
                        if type(launch_receipt.get("terminal_address")) is str
                        else None
                    ),
                )
            if terminal.state == "finished":
                kill_operation_id = self._operation_id(
                    spec, action_kind="terminal_kill", action_ordinal=1
                )
                if (
                    reason == "mandatory_teardown"
                    and str(kill_operation_id) in owner.snapshot.operations
                ):
                    return self._kill_after_interrupt(owner, spec, terminal)
                if str(interrupt_operation_id) in owner.snapshot.operations:
                    interrupt_receipt = owner.read_operation_receipt(
                        interrupt_operation_id
                    )
                    if interrupt_receipt is None:
                        owner.record_receipt(
                            interrupt_operation_id,
                            outcome="adopted",
                            receipt={
                                "terminal_address": terminal.address,
                                "outcome": "finished",
                                "observed_state": terminal.state,
                                "reason": terminal.reason,
                            },
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )
                        return StageExecutionResult(
                            disposition=(
                                "terminal_stopped"
                                if reason == "explicit_cancel"
                                else "teardown_complete"
                            ),
                            reason_code=reason,
                            operation_id=interrupt_operation_id,
                            terminal_address=terminal.address,
                        )
                observation_operation_id = (
                    interrupt_operation_id
                    if str(interrupt_operation_id) in owner.snapshot.operations
                    else launch_operation_id
                )
                self._record_finished_observation(
                    owner, observation_operation_id, terminal, reason=reason
                )
                return StageExecutionResult(
                    disposition=(
                        "terminal_stopped"
                        if reason == "explicit_cancel"
                        else "teardown_complete"
                    ),
                    reason_code=reason,
                    operation_id=observation_operation_id,
                    terminal_address=terminal.address,
                )
            existed = str(interrupt_operation_id) in owner.snapshot.operations
            if not existed:
                owner.prepare_operation(
                    interrupt_operation_id,
                    {
                        "action": "terminal_interrupt",
                        "reason": reason,
                        "terminal_address": terminal.address,
                        "timeout": interrupt_timeout,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            receipt = owner.read_operation_receipt(interrupt_operation_id)
            if receipt is not None:
                interrupt_outcome = receipt.get("outcome")
                if (
                    reason == "mandatory_teardown"
                    and interrupt_outcome not in {"stopped", "finished"}
                ):
                    if terminal.state == "finished":
                        self._record_finished_observation(
                            owner,
                            interrupt_operation_id,
                            terminal,
                            reason=reason,
                        )
                        return StageExecutionResult(
                            disposition="teardown_complete",
                            reason_code=reason,
                            operation_id=interrupt_operation_id,
                            terminal_address=terminal.address,
                        )
                    return self._kill_after_interrupt(owner, spec, terminal)
                if (
                    reason == "explicit_cancel"
                    and interrupt_outcome not in {"stopped", "finished"}
                ):
                    return StageExecutionResult(
                        disposition="human_required",
                        reason_code="interrupt_did_not_stop_terminal",
                        operation_id=interrupt_operation_id,
                        terminal_address=terminal.address,
                    )
                return StageExecutionResult(
                    disposition=(
                        "terminal_stopped"
                        if reason == "explicit_cancel"
                        else "teardown_complete"
                    ),
                    reason_code=reason,
                    operation_id=interrupt_operation_id,
                    terminal_address=terminal.address,
                )
            if existed:
                if terminal.state == "finished":
                    owner.record_receipt(
                        interrupt_operation_id,
                        outcome="adopted",
                        receipt={
                            "terminal_address": terminal.address,
                            "outcome": "finished",
                            "observed_state": terminal.state,
                            "reason": terminal.reason,
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                else:
                    return StageExecutionResult(
                        disposition="human_required",
                        reason_code="interrupt_outcome_ambiguous",
                        operation_id=interrupt_operation_id,
                        terminal_address=terminal.address,
                    )
            else:
                interrupted = self._adapter.interrupt_terminal(
                    terminal.address, timeout=interrupt_timeout
                )
                self._crash("after_terminal_interrupt")
                interruption_stopped = interrupted.outcome in {
                    "stopped",
                    "finished",
                }
                owner.record_receipt(
                    interrupt_operation_id,
                    outcome=(
                        "verified"
                        if interruption_stopped or reason == "mandatory_teardown"
                        else "failed"
                    ),
                    receipt={
                        "terminal_address": terminal.address,
                        "outcome": interrupted.outcome,
                        "key": interrupted.key,
                        "reason": reason,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self._crash("after_interrupt_receipt")
                if (
                    reason == "mandatory_teardown"
                    and not interruption_stopped
                ):
                    return self._kill_after_interrupt(owner, spec, terminal)
                if reason == "explicit_cancel" and not interruption_stopped:
                    return StageExecutionResult(
                        disposition="human_required",
                        reason_code="interrupt_did_not_stop_terminal",
                        operation_id=interrupt_operation_id,
                        terminal_address=terminal.address,
                    )
            return StageExecutionResult(
                disposition=(
                    "terminal_stopped"
                    if reason == "explicit_cancel"
                    else "teardown_complete"
                ),
                reason_code=reason,
                operation_id=interrupt_operation_id,
                terminal_address=terminal.address,
            )

    def _reattach_from_receipt(
        self,
        spec: StageAttemptSpec,
        operation_id: OperationId,
        receipt: Mapping[str, Any],
    ) -> StageExecutionResult:
        if receipt.get("verified") is False:
            reason = receipt.get("failure_reason")
            return StageExecutionResult(
                disposition="human_required",
                reason_code=(
                    reason if type(reason) is str else "launch_outcome_ambiguous"
                ),
                operation_id=operation_id,
                terminal_address=(
                    receipt.get("terminal_address")
                    if type(receipt.get("terminal_address")) is str
                    else None
                ),
            )
        if (
            receipt.get("core_id") != self._adapter.welcome.core_id
            or receipt.get("core_generation") != self._adapter.welcome.generation
            or receipt.get("core_namespace") != spec.core_namespace
            or receipt.get("machine_identity") != spec.machine_identity
            or receipt.get("provider_identity") != spec.provider_identity
            or receipt.get("provider_session_id") != spec.provider_session_id
        ):
            return StageExecutionResult(
                disposition="human_required",
                reason_code="core_identity_changed",
                operation_id=operation_id,
                terminal_address=None,
            )
        address = receipt.get("terminal_address")
        if type(address) is not str or not address:
            raise StageExecutionError(
                "launch_receipt_invalid", "launch receipt has no exact terminal address"
            )
        try:
            terminal = self._adapter.get_terminal(address)
        except HerdrAdapterError as error:
            if error.reason_code == "terminal_lost":
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="exact_terminal_lost",
                    operation_id=operation_id,
                    terminal_address=address,
                )
            raise
        try:
            self._verify_terminal(spec, terminal)
        except StageExecutionError:
            return StageExecutionResult(
                disposition="human_required",
                reason_code="terminal_binding_conflict",
                operation_id=operation_id,
                terminal_address=address,
            )
        return StageExecutionResult(
            disposition="reattached",
            reason_code=None,
            operation_id=operation_id,
            terminal_address=address,
        )

    def _terminal_from_receipt(
        self, spec: StageAttemptSpec, receipt: Mapping[str, Any]
    ) -> TerminalFacts:
        address = self._validated_receipt_address(spec, receipt)
        terminal = self._adapter.get_terminal(address)
        self._verify_terminal(spec, terminal)
        return terminal

    def _validated_receipt_address(
        self, spec: StageAttemptSpec, receipt: Mapping[str, Any]
    ) -> str:
        if (
            receipt.get("core_id") != self._adapter.welcome.core_id
            or receipt.get("core_generation") != self._adapter.welcome.generation
            or receipt.get("core_namespace") != spec.core_namespace
            or receipt.get("machine_identity") != spec.machine_identity
            or receipt.get("provider_identity") != spec.provider_identity
            or receipt.get("provider_session_id") != spec.provider_session_id
        ):
            raise StageExecutionError(
                "core_identity_changed", "durable terminal belongs to another Core"
            )
        return self._receipt_address(receipt)

    def _record_finished_observation(
        self,
        owner: Any,
        operation_id: OperationId,
        terminal: TerminalFacts,
        *,
        reason: str,
    ) -> None:
        observation = {
            "terminal_address": terminal.address,
            "state": terminal.state,
            "status": terminal.status,
            "exit_code": terminal.exit_code,
            "terminal_reason": terminal.reason,
            "stop_reason": reason,
        }
        owner.record_observation(
            operation_id,
            f"finished_{canonical_sha256(observation).hexadecimal[:24]}",
            observation,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )

    @staticmethod
    def _receipt_address(receipt: Mapping[str, Any]) -> str:
        address = receipt.get("terminal_address")
        if type(address) is not str or not address:
            raise StageExecutionError(
                "launch_receipt_invalid", "launch receipt has no exact terminal address"
            )
        return address

    @staticmethod
    def _read_candidate(path: Path) -> _ArtifactCandidateRead | None:
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise StageExecutionError(
                "artifact_candidate_unreadable",
                "Artifact candidate cannot be opened without following links",
            ) from error
        try:
            facts = os.fstat(descriptor)
            if not stat.S_ISREG(facts.st_mode) or facts.st_nlink != 1:
                raise StageExecutionError(
                    "artifact_candidate_unreadable",
                    "Artifact candidate must be a single-link regular file",
                )
            if facts.st_size > 8 * 1024 * 1024:
                raise StageExecutionError(
                    "artifact_candidate_too_large",
                    "Artifact candidate exceeds the 8 MiB limit",
                )
            chunks: list[bytes] = []
            remaining = facts.st_size
            while remaining:
                chunk = os.read(descriptor, min(remaining, 1024 * 1024))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            payload = b"".join(chunks)
            if len(payload) != facts.st_size:
                raise StageExecutionError(
                    "artifact_candidate_unreadable",
                    "Artifact candidate changed while it was read",
                )
        finally:
            os.close(descriptor)
        digest = Sha256Digest.from_bytes(payload)
        try:
            value = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            message = "Artifact candidate is not one UTF-8 JSON object"
            issue = ArtifactValidationIssue(
                code="artifact_candidate_format_invalid",
                path="$",
                message=message,
            )
            return _ArtifactCandidateRead(
                record=MappingProxyType(
                    {
                        "schema": "herdr-flow.malformed-artifact-candidate@1",
                        "content_sha256": str(digest),
                        "content_base64": base64.b64encode(payload).decode("ascii"),
                        "reason_code": issue.code,
                        "message": issue.message,
                    }
                ),
                artifact=None,
                digest=digest,
                format_issue=issue,
            )
        if not isinstance(value, dict):
            message = "Artifact candidate is not one JSON object"
            issue = ArtifactValidationIssue(
                code="artifact_candidate_format_invalid",
                path="$",
                message=message,
            )
            return _ArtifactCandidateRead(
                record=MappingProxyType(
                    {
                        "schema": "herdr-flow.malformed-artifact-candidate@1",
                        "content_sha256": str(digest),
                        "content_base64": base64.b64encode(payload).decode("ascii"),
                        "reason_code": issue.code,
                        "message": issue.message,
                    }
                ),
                artifact=None,
                digest=digest,
                format_issue=issue,
            )
        return _ArtifactCandidateRead(
            record=MappingProxyType(value),
            artifact=MappingProxyType(value),
            digest=digest,
        )

    def _process_existing_candidate(
        self,
        owner: Any,
        spec: StageAttemptSpec,
        operation_id: OperationId,
        launch_receipt: Mapping[str, Any] | None,
    ) -> StageExecutionResult | None:
        candidate_read = self._read_candidate(spec.artifact_target)
        if candidate_read is None:
            return None
        terminal_address = (
            self._receipt_address(launch_receipt)
            if launch_receipt is not None
            else None
        )
        format_repairs_used, repair_pending = self._format_repair_state(
            owner, spec, candidate_read.digest
        )
        candidate = candidate_read.artifact
        if candidate is None:
            issue = candidate_read.format_issue
            if issue is None:
                raise StageExecutionError(
                    "artifact_candidate_format_invalid",
                    "Malformed Artifact candidate has no validation issue",
                )
            exhausted = format_repairs_used >= 1
            decision = ArtifactDecision(
                accepted=False,
                action=("human_required" if exhausted else "request_format_repair"),
                reason_code=(
                    "artifact_invalid_after_repair"
                    if exhausted
                    else "artifact_invalid"
                ),
                errors=(issue,),
                artifact=None,
                format_repairs_used=format_repairs_used,
            )
        else:
            decision = self._artifacts.validate_candidate(
                candidate,
                expectation=spec.expectation,
                format_repairs_used=format_repairs_used,
            )
        self._crash("before_candidate_record")
        reference = owner.record_candidate(
            spec.stage.id,
            spec.attempt_number,
            f"candidate_{candidate_read.digest.hexadecimal[:24]}",
            candidate_read.record,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        self._crash("after_candidate_record")
        if decision.accepted:
            if candidate is None:
                raise StageExecutionError(
                    "artifact_candidate_format_invalid",
                    "Malformed Artifact candidate cannot be accepted",
                )
            try:
                target = spec.workspace_guard.baseline.member(
                    spec.workspace_guard.baseline.target_workspace
                ).baseline
                writes_target = bool(spec.projection.writable_target_paths)
                workspace_candidate = (
                    CandidateManifest.capture(target, spec.workspace_guard.ownership)
                    if writes_target
                    else None
                )
                WorkspaceSetInspector.verify(
                    spec.workspace_guard.baseline,
                    spec.workspace_guard.project,
                    spec.workspace_guard.ownership if writes_target else None,
                    workspace_candidate,
                    generated_receipt=spec.workspace_guard.generated_receipt,
                )
            except WorkspaceSafetyError as error:
                owner.reject_candidate(
                    reference,
                    reason=error.reason_code,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=error.reason_code,
                    operation_id=operation_id,
                    terminal_address=terminal_address,
                )
            accepted = owner.accept_artifact(
                reference,
                spec.artifact_name,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            self._crash("after_artifact_acceptance")
            outcome = candidate.get("outcome")
            if type(outcome) is not str:
                raise StageExecutionError(
                    "artifact_candidate_invalid",
                    "accepted Artifact has no semantic outcome",
                )
            return StageExecutionResult(
                disposition=self.artifact_disposition(outcome),
                reason_code=None,
                operation_id=operation_id,
                terminal_address=terminal_address,
                semantic_outcome=outcome,
                artifact_reference=accepted.path,
            )
        owner.reject_candidate(
            reference,
            reason=decision.reason_code or "artifact_invalid",
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        if decision.action == "request_format_repair":
            if repair_pending:
                return StageExecutionResult(
                    disposition="format_failure",
                    reason_code="format_repair_pending",
                    operation_id=operation_id,
                    terminal_address=terminal_address,
                )
            if launch_receipt is None:
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code=(
                        "launch_outcome_ambiguous"
                        if str(operation_id) in owner.snapshot.operations
                        else "artifact_invalid_without_terminal"
                    ),
                    operation_id=operation_id,
                    terminal_address=None,
                )
            send_result = self._send_format_repair(
                owner,
                spec,
                launch_receipt,
                decision,
                candidate_read.digest,
            )
            if send_result is not None:
                return send_result
        return StageExecutionResult(
            disposition=(
                "format_failure"
                if decision.action == "request_format_repair"
                else "human_required"
            ),
            reason_code=decision.reason_code,
            operation_id=operation_id,
            terminal_address=terminal_address,
        )

    def _accepted_artifact_result(
        self,
        owner: Any,
        spec: StageAttemptSpec,
        operation_id: OperationId,
    ) -> StageExecutionResult | None:
        artifact_key = f"{spec.stage.id}/{spec.attempt_number}/{spec.artifact_name}"
        if artifact_key not in owner.snapshot.artifacts:
            return None
        if owner.snapshot.input_set_digest != spec.expectation.input_set_digest:
            raise StageExecutionError(
                "accepted_artifact_mismatch",
                "accepted Artifact belongs to an obsolete Input Set",
            )
        reference, artifact = owner.read_accepted_artifact(artifact_key)
        candidate = self._thaw_json(artifact)
        if not isinstance(candidate, dict):
            raise StageExecutionError(
                "accepted_artifact_invalid",
                "accepted Artifact payload is not an object",
            )
        decision = self._artifacts.validate_candidate(
            candidate,
            expectation=spec.expectation,
            format_repairs_used=0,
        )
        if not decision.accepted:
            summary = "; ".join(
                f"{issue.code} at {issue.path}" for issue in decision.errors
            )
            raise StageExecutionError(
                "accepted_artifact_mismatch",
                summary or "accepted Artifact does not match the current Attempt",
            )
        outcome = candidate.get("outcome")
        if type(outcome) is not str:
            raise StageExecutionError(
                "accepted_artifact_invalid",
                "accepted Artifact has no semantic outcome",
            )
        return StageExecutionResult(
            disposition=self.artifact_disposition(outcome),
            reason_code=None,
            operation_id=operation_id,
            terminal_address=None,
            semantic_outcome=outcome,
            artifact_reference=reference.path,
        )

    @staticmethod
    def _thaw_json(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                str(key): StageExecutor._thaw_json(item)
                for key, item in value.items()
            }
        if isinstance(value, tuple):
            return [StageExecutor._thaw_json(item) for item in value]
        return value

    def _format_repair_state(
        self,
        owner: Any,
        spec: StageAttemptSpec,
        candidate_digest: Sha256Digest,
    ) -> tuple[int, bool]:
        operation_id = self.operation_id(
            spec, action_kind="format_repair_feedback", action_ordinal=1
        )
        if str(operation_id) not in owner.snapshot.operations:
            return 0, False
        intent = owner.read_operation_intent(operation_id)
        repaired_digest = intent.get("candidate_digest")
        if type(repaired_digest) is not str:
            raise StageExecutionError(
                "format_repair_intent_invalid",
                "format repair intent has no candidate digest",
            )
        try:
            repaired = Sha256Digest.parse(repaired_digest)
        except ValueError as error:
            raise StageExecutionError(
                "format_repair_intent_invalid",
                "format repair intent candidate digest is invalid",
            ) from error
        receipt = owner.read_operation_receipt(operation_id)
        if receipt is None:
            return 0, False
        if repaired == candidate_digest:
            return 0, True
        return 1, False

    def _verify_terminal(
        self, spec: StageAttemptSpec, terminal: TerminalFacts
    ) -> None:
        if (
            terminal.name != spec.terminal_name
            or terminal.template != spec.stage.template
            or terminal.parent != spec.parent_terminal
            or dict(terminal.labels) != dict(spec.terminal_labels)
        ):
            raise StageExecutionError(
                "terminal_binding_conflict",
                "terminal identity differs from the durable launch intent",
            )

    @staticmethod
    def _bootstrap_paths(spec: StageAttemptSpec) -> tuple[Path, Path]:
        root = spec.working_directory / ".herdr-flow"
        return root / "launch-context.json", root / "launch-context.sha256"

    def _bootstrap_environment(
        self, spec: StageAttemptSpec
    ) -> Mapping[str, str] | None:
        if spec.provider_context is None:
            return None
        context_path, digest_path = self._bootstrap_paths(spec)
        return MappingProxyType(
            {
                "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE": str(digest_path),
            }
        )

    def _publish_provider_context(
        self,
        spec: StageAttemptSpec,
        *,
        terminal_address: str,
        owner_epoch: int,
    ) -> Mapping[str, Any] | None:
        provider = spec.provider_context
        if provider is None:
            return None
        context_path, digest_path = self._bootstrap_paths(spec)
        generated_roots = tuple(
            (spec.source_roots[0] / relative).resolve(strict=False)
            for relative in spec.projection.writable_generated_roots
        )
        writable_roots = list(spec.projection.writable_local_roots)
        writable_source_paths = (
            spec.projection.writable_target_paths
            if spec.stage.role == "developer"
            else spec.projection.git_pathspec
        )
        writable_roots.extend(
            (spec.source_roots[0] / relative).resolve(strict=False)
            for relative in writable_source_paths
        )
        writable_roots.extend(generated_roots)
        writable_roots = list(dict.fromkeys(writable_roots))
        context = LaunchContext.create(
            run_id=spec.run_id,
            stage_id=spec.stage.id,
            attempt_number=spec.attempt_number,
            role=spec.stage.role,
            terminal_address=terminal_address,
            owner_epoch=str(owner_epoch),
            working_directory=spec.working_directory,
            artifact_target=spec.artifact_target,
            source_roots=spec.source_roots,
            writable_roots=tuple(writable_roots),
            generated_roots=generated_roots,
            scratch_roots=provider.scratch_roots,
            cache_roots=provider.cache_roots,
            capabilities=spec.projection.capabilities,
            profile=provider.profile,
            runtime_facts=provider.runtime_facts,
            certification_key=provider.certification_key,
            certification_root=provider.certification_root,
            git_pathspec=spec.projection.git_pathspec,
            commit_message_file=provider.commit_message_file,
            git_index_file=provider.git_index_file,
        )
        digest = context.write(context_path)
        self._publish_digest_sidecar(digest_path, digest)
        self._crash("after_provider_context_publish")
        return {"path": str(context_path), "digest": str(digest)}

    @staticmethod
    def _publish_digest_sidecar(path: Path, digest: Sha256Digest) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        payload = (str(digest) + "\n").encode("ascii")
        try:
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "wb") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            os.chmod(path, 0o600)
        finally:
            temporary.unlink(missing_ok=True)

    def _kill_after_interrupt(
        self, owner: Any, spec: StageAttemptSpec, terminal: TerminalFacts
    ) -> StageExecutionResult:
        operation_id = self._operation_id(
            spec, action_kind="terminal_kill", action_ordinal=1
        )
        existed = str(operation_id) in owner.snapshot.operations
        if not existed:
            owner.prepare_operation(
                operation_id,
                {
                    "action": "terminal_kill",
                    "reason": "mandatory_teardown",
                    "terminal_address": terminal.address,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        receipt = owner.read_operation_receipt(operation_id)
        if receipt is not None:
            if receipt.get("observed_state") != "finished":
                return StageExecutionResult(
                    disposition="human_required",
                    reason_code="kill_postcondition_unverified",
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            return StageExecutionResult(
                disposition="teardown_complete",
                reason_code="mandatory_teardown",
                operation_id=operation_id,
                terminal_address=terminal.address,
            )
        if existed:
            if terminal.state == "finished":
                owner.record_receipt(
                    operation_id,
                    outcome="adopted",
                    receipt={
                        "terminal_address": terminal.address,
                        "observed_state": terminal.state,
                        "reason": terminal.reason,
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return StageExecutionResult(
                    disposition="teardown_complete",
                    reason_code="mandatory_teardown",
                    operation_id=operation_id,
                    terminal_address=terminal.address,
                )
            return StageExecutionResult(
                disposition="human_required",
                reason_code="kill_outcome_ambiguous",
                operation_id=operation_id,
                terminal_address=terminal.address,
            )
        killed = self._adapter.kill_terminal(
            terminal.address, caller=spec.coordinator_address
        )
        self._crash("after_terminal_kill")
        owner.record_receipt(
            operation_id,
            outcome=("verified" if killed.state == "finished" else "failed"),
            receipt={
                "terminal_address": terminal.address,
                "observed_state": killed.state,
                "reason": killed.reason,
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        if killed.state != "finished":
            return StageExecutionResult(
                disposition="human_required",
                reason_code="kill_postcondition_unverified",
                operation_id=operation_id,
                terminal_address=terminal.address,
            )
        return StageExecutionResult(
            disposition="teardown_complete",
            reason_code="mandatory_teardown",
            operation_id=operation_id,
            terminal_address=terminal.address,
        )

    def _send_format_repair(
        self,
        owner: Any,
        spec: StageAttemptSpec,
        launch_receipt: Mapping[str, Any],
        decision: ArtifactDecision,
        candidate_digest: Sha256Digest,
    ) -> StageExecutionResult | None:
        terminal = self._terminal_from_receipt(spec, launch_receipt)
        operation_id = self.operation_id(
            spec, action_kind="format_repair_feedback", action_ordinal=1
        )
        existed = str(operation_id) in owner.snapshot.operations
        if not existed:
            owner.prepare_operation(
                operation_id,
                {
                    "action": "format_repair_feedback",
                    "effect": "terminal_send",
                    "purpose": "format_repair",
                    "candidate_digest": str(candidate_digest),
                    "terminal_address": terminal.address,
                    "message_digest": str(
                        Sha256Digest.from_bytes(
                            self.format_repair_message(decision).encode("utf-8")
                        )
                    ),
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        receipt = owner.read_operation_receipt(operation_id)
        if receipt is not None:
            return None
        if existed:
            return StageExecutionResult(
                disposition="human_required",
                reason_code="format_repair_send_ambiguous",
                operation_id=operation_id,
                terminal_address=terminal.address,
            )
        sent = self._adapter.send_terminal(
            terminal.address,
            self.format_repair_message(decision),
            force=False,
            wait=False,
        )
        self._crash("after_format_repair_send")
        owner.record_receipt(
            operation_id,
            outcome="verified",
            receipt={
                "terminal_address": terminal.address,
                "turn": sent.turn,
                "started": sent.started,
                "status": sent.status,
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return None

    @staticmethod
    def format_repair_message(decision: ArtifactDecision) -> str:
        if decision.action != "request_format_repair":
            raise StageExecutionError(
                "format_repair_not_permitted",
                "format feedback requires a repairable Artifact decision",
            )
        return canonical_json_bytes(
            {
                "schema": "herdr-flow.format-repair@1",
                "reason_code": decision.reason_code,
                "errors": [
                    {
                        "code": error.code,
                        "path": error.path,
                        "message": error.message,
                    }
                    for error in decision.errors
                ],
                "instruction": "Write one corrected Artifact to the same target.",
            }
        ).decode("utf-8")

    @staticmethod
    def artifact_disposition(outcome: str) -> str:
        return (
            "environment_failure"
            if outcome == "environment_failure"
            else "semantic_outcome"
        )

    @staticmethod
    def operation_id(
        spec: StageAttemptSpec, *, action_kind: str, action_ordinal: int
    ) -> OperationId:
        return StageExecutor._operation_id(
            spec, action_kind=action_kind, action_ordinal=action_ordinal
        )

    @staticmethod
    def _operation_id(
        spec: StageAttemptSpec, *, action_kind: str, action_ordinal: int
    ) -> OperationId:
        return derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=spec.run_id,
            stage_id=spec.stage.id,
            attempt_number=spec.attempt_number,
            action_kind=action_kind,
            action_ordinal=action_ordinal,
            subject_fingerprint=str(spec.subject_fingerprint),
            input_digest=str(spec.expectation.input_set_digest),
        )

    @staticmethod
    def _attempt_record(spec: StageAttemptSpec) -> dict[str, Any]:
        return {
            "workflow": {
                "name": spec.workflow_name,
                "version": spec.workflow_version,
            },
            "stage": spec.stage.id,
            "role": spec.stage.role,
            "template": spec.stage.template,
            "attempt_kind": spec.attempt_kind,
            "artifact_schema": spec.stage.artifact_schema,
            "artifact_target": str(spec.artifact_target),
            "subject_fingerprint": str(spec.subject_fingerprint),
            "capabilities": list(spec.projection.capabilities),
            "terminal_binding": {
                "core_namespace": spec.core_namespace,
                "machine_identity": spec.machine_identity,
                "provider_identity": spec.provider_identity,
                "provider_session_id": spec.provider_session_id,
                "terminal_name": spec.terminal_name,
                "template": spec.stage.template,
                "parent": spec.parent_terminal,
                "labels": dict(spec.terminal_labels),
            },
        }

    def _launch_intent(self, spec: StageAttemptSpec) -> dict[str, Any]:
        bootstrap = None
        if spec.provider_context is not None:
            context_path, digest_path = StageExecutor._bootstrap_paths(spec)
            bootstrap = {
                "context_path": str(context_path),
                "digest_path": str(digest_path),
                "provider": spec.provider_context.profile.provider,
                "profile_digest": str(spec.provider_context.profile.digest),
                "certification_key_digest": str(
                    spec.provider_context.certification_key.digest
                ),
            }
        return {
            "action": "terminal_launch",
            "core_id": self._adapter.welcome.core_id,
            "core_generation": self._adapter.welcome.generation,
            "core_namespace": spec.core_namespace,
            "machine_identity": spec.machine_identity,
            "provider_identity": spec.provider_identity,
            "provider_session_id": spec.provider_session_id,
            "template": spec.stage.template,
            "terminal_name": spec.terminal_name,
            "parent": spec.parent_terminal,
            "labels": dict(spec.terminal_labels),
            "working_directory": str(spec.working_directory),
            "task_digest": str(Sha256Digest.from_bytes(spec.first_message().encode())),
            "provider_bootstrap": bootstrap,
            "projection": {
                "source_roots": [str(path) for path in spec.source_roots],
                "resources": [
                    {
                        "kind": resource.kind,
                        "id": resource.id,
                        "workspace": resource.workspace,
                        "path": str(resource.realpath),
                        "sha256": str(resource.digest),
                    }
                    for resource in spec.projection.resources
                ],
                "writable_target_paths": list(
                    spec.projection.writable_target_paths
                ),
                "writable_generated_roots": list(
                    spec.projection.writable_generated_roots
                ),
                "writable_local_roots": [
                    str(path) for path in spec.projection.writable_local_roots
                ],
                "capabilities": list(spec.projection.capabilities),
                "allowed_commands": [
                    list(command) for command in spec.projection.allowed_commands
                ],
                "coordinator_address": spec.coordinator_address,
            },
        }

    def _crash(self, boundary: str) -> None:
        if self._crash_hook is not None:
            self._crash_hook(boundary)
