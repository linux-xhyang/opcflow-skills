from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from types import MappingProxyType

from .canonical import canonical_json_bytes
from .digests import Sha256Digest, canonical_sha256


DEPLOYMENT_QUALIFICATION_MANIFEST_VERSION = (
    "herdr-flow.deployment-qualification-manifest@1"
)
_PROVIDER_ROLES = frozenset(
    {"analyzer", "developer", "reviewer", "tester", "committer"}
)
_IDENTITY_DIGEST_FIELDS = (
    "core_schema_digest",
    "core_binary_digest",
    "provider_binary_digest",
)


class DeploymentQualificationError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


def _copy_mapping(value: Mapping[str, object], *, name: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} must be a mapping"
        )
    try:
        copied = json.loads(canonical_json_bytes(dict(value)))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} must be canonical JSON"
        ) from exc
    if not isinstance(copied, dict):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} must be an object"
        )
    return copied


def _digest(value: object, *, name: str) -> str:
    try:
        return str(Sha256Digest.parse(value))  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} digest is invalid"
        ) from exc


def _identity(value: object, *, name: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} identity is invalid"
        )
    identity = dict(value)
    expected_fields = {
        "provider",
        "core_version",
        "core_protocol_generation",
        "core_schema_digest",
        "core_binary_digest",
        "provider_cli_version",
        "provider_binary_digest",
    }
    if not expected_fields.issubset(identity):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} identity is incomplete"
        )
    if (
        not isinstance(identity["provider"], str)
        or not identity["provider"]
        or not isinstance(identity["core_version"], str)
        or not identity["core_version"]
        or not isinstance(identity["provider_cli_version"], str)
        or not identity["provider_cli_version"]
        or type(identity["core_protocol_generation"]) is not int
    ):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid", f"{name} identity is invalid"
        )
    for field in _IDENTITY_DIGEST_FIELDS:
        _digest(identity[field], name=f"{name} {field}")
    return {field: identity[field] for field in expected_fields}


def _failure_reasons(
    *,
    merge_acceptance: Mapping[str, object],
    release: Mapping[str, object],
    core: Mapping[str, object],
    readiness: Mapping[str, object],
    provider: Mapping[str, object],
    project: Mapping[str, object],
) -> list[str]:
    reasons: list[str] = []
    if (
        merge_acceptance.get("schema") != "herdr-flow.acceptance-manifest@1"
        or merge_acceptance.get("outcome") != "accepted"
    ):
        reasons.append("merge_acceptance_not_accepted")
    _digest(merge_acceptance.get("manifest_digest"), name="merge acceptance")
    if release.get("release_kind") != "clean":
        reasons.append("release_not_clean")
    _digest(release.get("release_digest"), name="release")
    if (
        not isinstance(merge_acceptance.get("source_revision"), str)
        or not isinstance(release.get("source_revision"), str)
        or merge_acceptance.get("source_revision")
        != release.get("source_revision")
    ):
        reasons.append("release_revision_mismatch")
    if (
        core.get("version") != "0.1.22"
        or core.get("protocol_generation") != 1
    ):
        reasons.append("core_contract_mismatch")
    _digest(core.get("binary_digest"), name="Core binary")
    _digest(core.get("schema_digest"), name="Core schema")
    if readiness.get("status") != "ready":
        reasons.append("provider_readiness_not_ready")
    readiness_identity = _identity(
        readiness.get("identity"), name="readiness"
    )
    provider_identity = _identity(
        provider.get("identity"), name="Provider qualification"
    )
    expected_core_identity = {
        "core_version": core.get("version"),
        "core_protocol_generation": core.get("protocol_generation"),
        "core_schema_digest": core.get("schema_digest"),
        "core_binary_digest": core.get("binary_digest"),
    }
    if (
        readiness_identity != provider_identity
        or any(
            provider_identity[field] != value
            for field, value in expected_core_identity.items()
        )
    ):
        reasons.append("qualification_identity_mismatch")
    provider_counts = provider.get("counts")
    profiles = provider.get("profiles")
    if not isinstance(profiles, list) or len(profiles) != 5:
        raise DeploymentQualificationError(
            "deployment_qualification_invalid",
            "Provider qualification profiles are invalid",
        )
    observed_roles: set[str] = set()
    observed_keys: set[object] = set()
    observed_records: set[object] = set()
    passed_profiles = 0
    provider_profiles_valid = True
    for profile in profiles:
        if (
            not isinstance(profile, dict)
            or not isinstance(profile.get("role"), str)
            or not isinstance(profile.get("permission_profile"), str)
            or not profile.get("permission_profile")
        ):
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Provider qualification profile is invalid",
            )
        observed_roles.add(profile["role"])
        _digest(profile.get("key_digest"), name="Provider key")
        _digest(profile.get("record_digest"), name="Provider record")
        observed_keys.add(profile.get("key_digest"))
        observed_records.add(profile.get("record_digest"))
        passed = (
            profile.get("outcome") == "passed"
            and profile.get("failure_reason") is None
        )
        passed_profiles += passed
        provider_profiles_valid = provider_profiles_valid and passed
    expected_provider_counts = {
        "total": len(profiles),
        "passed": passed_profiles,
        "failed": len(profiles) - passed_profiles,
    }
    if (
        provider.get("schema") != "herdr-flow.provider-qualification-catalog@1"
        or provider.get("status") != "ready"
        or provider_counts != expected_provider_counts
        or expected_provider_counts != {"total": 5, "passed": 5, "failed": 0}
        or observed_roles != _PROVIDER_ROLES
        or len(observed_keys) != 5
        or len(observed_records) != 5
        or not provider_profiles_valid
    ):
        reasons.append("provider_qualification_not_ready")
    capabilities = project.get("capabilities")
    if (
        project.get("schema") != "herdr-flow.project-qualification-catalog@1"
        or not isinstance(capabilities, list)
    ):
        raise DeploymentQualificationError(
            "deployment_qualification_invalid",
            "Project qualification catalog is invalid",
        )
    if project.get("status") != "ready":
        reasons.append("project_qualification_not_ready")
    observed_capabilities: set[str] = set()
    project_counts = {
        "total": len(capabilities),
        "passed": 0,
        "failed": 0,
        "not_applicable": 0,
    }
    structural_ready = False
    for capability in capabilities:
        if (
            not isinstance(capability, dict)
            or not isinstance(capability.get("capability"), str)
            or not isinstance(capability.get("required"), bool)
        ):
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Project qualification capability is invalid",
            )
        capability_name = capability["capability"]
        if capability_name in observed_capabilities:
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Project qualification capability is duplicated",
            )
        observed_capabilities.add(capability_name)
        required = capability["required"]
        outcome = capability.get("outcome")
        if outcome not in {"passed", "failed", "missing", "not_applicable"}:
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Project qualification outcome is invalid",
            )
        if required and outcome != "passed":
            reasons.append(
                "project_capability_not_ready:" + capability_name
            )
        if outcome == "passed":
            _digest(capability.get("key_digest"), name="Project capability key")
            _digest(
                capability.get("record_digest"), name="Project capability record"
            )
            if capability.get("failure_reason") is not None:
                raise DeploymentQualificationError(
                    "deployment_qualification_invalid",
                    "Passing Project capability has a failure reason",
                )
            project_counts["passed"] += 1
            structural_ready = structural_ready or (
                capability_name == "structural" and required
            )
        elif not required and outcome == "not_applicable":
            if (
                capability.get("failure_reason") != "capability_not_selected"
                or capability.get("key_digest") is not None
                or capability.get("record_digest") is not None
            ):
                raise DeploymentQualificationError(
                    "deployment_qualification_invalid",
                    "Not-applicable Project capability is inconsistent",
                )
            project_counts["not_applicable"] += 1
            continue
        else:
            project_counts["failed"] += 1
            if not isinstance(capability.get("failure_reason"), str):
                raise DeploymentQualificationError(
                    "deployment_qualification_invalid",
                    "Failed Project capability has no failure reason",
                )
        if not required:
            reasons.append(
                "project_optional_capability_failed:" + capability_name
            )
    if "structural" not in observed_capabilities:
        reasons.append("project_capability_missing:structural")
    elif not structural_ready:
        reasons.append("project_capability_not_ready:structural")
    if project.get("counts") != project_counts:
        reasons.append("project_qualification_not_ready")
    if reasons:
        reasons = list(dict.fromkeys(reasons))
    return reasons


@dataclass(frozen=True, slots=True)
class DeploymentQualificationManifest:
    schema: str
    manifest_digest: str
    qualified: bool
    record: Mapping[str, object]

    @classmethod
    def create(
        cls,
        *,
        generated_at: datetime,
        merge_acceptance: Mapping[str, object],
        release: Mapping[str, object],
        core: Mapping[str, object],
        readiness: Mapping[str, object],
        provider: Mapping[str, object],
        project: Mapping[str, object],
    ) -> "DeploymentQualificationManifest":
        if not isinstance(generated_at, datetime) or generated_at.tzinfo is None:
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification time must be timezone-aware",
            )
        inputs = {
            "merge_acceptance": _copy_mapping(
                merge_acceptance, name="merge acceptance"
            ),
            "release": _copy_mapping(release, name="release"),
            "core": _copy_mapping(core, name="Core"),
            "readiness": _copy_mapping(readiness, name="readiness"),
            "provider": _copy_mapping(provider, name="Provider qualification"),
            "project": _copy_mapping(project, name="Project qualification"),
        }
        reasons = _failure_reasons(**inputs)
        content: dict[str, object] = {
            "schema": DEPLOYMENT_QUALIFICATION_MANIFEST_VERSION,
            "decision": "deployment",
            "generated_at": generated_at.astimezone(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            **inputs,
            "outcome": "qualified" if not reasons else "not_qualified",
            "failure_reasons": reasons,
        }
        manifest_digest = str(canonical_sha256(content))
        record = {**content, "manifest_digest": manifest_digest}
        return cls(
            schema=DEPLOYMENT_QUALIFICATION_MANIFEST_VERSION,
            manifest_digest=manifest_digest,
            qualified=not reasons,
            record=MappingProxyType(record),
        )

    @classmethod
    def verify(
        cls, record: Mapping[str, object]
    ) -> "DeploymentQualificationManifest":
        if (
            not isinstance(record, Mapping)
            or record.get("schema") != DEPLOYMENT_QUALIFICATION_MANIFEST_VERSION
            or record.get("decision") != "deployment"
        ):
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification manifest schema is invalid",
            )
        manifest_digest = record.get("manifest_digest")
        content = dict(record)
        content.pop("manifest_digest", None)
        if (
            not isinstance(manifest_digest, str)
            or str(canonical_sha256(content)) != manifest_digest
        ):
            raise DeploymentQualificationError(
                "deployment_qualification_digest_mismatch",
                "Deployment qualification manifest digest is invalid",
            )
        names = (
            "merge_acceptance",
            "release",
            "core",
            "readiness",
            "provider",
            "project",
        )
        inputs = {
            name: _copy_mapping(record.get(name), name=name)  # type: ignore[arg-type]
            for name in names
        }
        reasons = _failure_reasons(**inputs)
        expected_outcome = "qualified" if not reasons else "not_qualified"
        if (
            record.get("failure_reasons") != reasons
            or record.get("outcome") != expected_outcome
        ):
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification decision is inconsistent",
            )
        return cls(
            schema=DEPLOYMENT_QUALIFICATION_MANIFEST_VERSION,
            manifest_digest=manifest_digest,
            qualified=not reasons,
            record=MappingProxyType(dict(record)),
        )

    @classmethod
    def load(cls, path: Path) -> "DeploymentQualificationManifest":
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification manifest is not valid JSON",
            ) from exc
        if not isinstance(raw, dict):
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification manifest must be an object",
            )
        return cls.verify(raw)

    def write(self, path: Path) -> None:
        destination = Path(path)
        if destination.is_symlink():
            raise DeploymentQualificationError(
                "deployment_qualification_invalid",
                "Deployment qualification output cannot be a symlink",
            )
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = canonical_json_bytes(dict(self.record)) + b"\n"
        if destination.exists():
            existing = self.load(destination)
            if existing.manifest_digest != self.manifest_digest:
                raise DeploymentQualificationError(
                    "deployment_qualification_conflict",
                    "Deployment qualification output already differs",
                )
            return
        temporary = destination.with_name(f".{destination.name}.tmp-{os.getpid()}")
        descriptor: int | None = None
        try:
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = None
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        except OSError as exc:
            raise DeploymentQualificationError(
                "deployment_qualification_write_failed",
                "Deployment qualification manifest could not be published",
            ) from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            temporary.unlink(missing_ok=True)
