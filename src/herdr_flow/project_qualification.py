from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import stat
import tempfile

from .canonical import canonical_json_bytes
from .configuration import ResolvedProject
from .digests import Sha256Digest, canonical_sha256
from .workspace import WorkspaceSafetyError
from .workspace_set import WorkspaceSetInspector


PROJECT_CERTIFICATION_KEY_VERSION = "herdr-flow.project-certification-key@1"
PROJECT_CERTIFICATION_RECORD_VERSION = "herdr-flow.project-certification-record@1"
PROJECT_QUALIFICATION_CATALOG_VERSION = (
    "herdr-flow.project-qualification-catalog@1"
)
PROJECT_QUALIFICATION_CASE_CATALOG_VERSION = "acceptance-cases@283"
PROJECT_STRUCTURAL_POLICY_VERSION = "herdr-flow.project-structural-policy@1"


class ProjectQualificationError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ProjectCapabilitySelection:
    required_builds: tuple[str, ...] = ()
    required_devices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            len(set(self.required_builds)) != len(self.required_builds)
            or len(set(self.required_devices)) != len(self.required_devices)
            or any(
                type(value) is not str or not value
                for value in (*self.required_builds, *self.required_devices)
            )
        ):
            raise ProjectQualificationError(
                "project_capability_selection_invalid",
                "Project capability selection must contain unique names",
            )


def _utc(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ProjectQualificationError(
            "project_qualification_invalid", f"{field} must be timezone-aware"
        )
    return value.astimezone(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: object, *, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ProjectQualificationError(
            "project_certification_corrupt", f"{field} timestamp is invalid"
        )
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ProjectQualificationError(
            "project_certification_corrupt", f"{field} timestamp is invalid"
        ) from exc
    if _timestamp(parsed) != value:
        raise ProjectQualificationError(
            "project_certification_corrupt", f"{field} timestamp is not canonical"
        )
    return parsed


@dataclass(frozen=True, slots=True)
class ProjectCertificationKey:
    project: str
    capability: str
    project_effective_digest: Sha256Digest
    workspace_identity_digest: Sha256Digest
    runner_digest: Sha256Digest
    case_catalog_version: str
    host_os: str
    architecture: str
    policy_version: str

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, Sha256Digest)
            for value in (
                self.project_effective_digest,
                self.workspace_identity_digest,
                self.runner_digest,
            )
        ):
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project certification key digests are invalid",
            )
        for value in (
            self.project,
            self.capability,
            self.case_catalog_version,
            self.host_os,
            self.architecture,
            self.policy_version,
        ):
            if (
                type(value) is not str
                or not value
                or "\x00" in value
                or "\n" in value
                or "\r" in value
            ):
                raise ProjectQualificationError(
                    "project_qualification_invalid",
                    "Project certification key contains an unsafe value",
                )

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())

    def to_record(self) -> dict[str, object]:
        return {
            "schema": PROJECT_CERTIFICATION_KEY_VERSION,
            "project": self.project,
            "capability": self.capability,
            "project_effective_digest": str(self.project_effective_digest),
            "workspace_identity_digest": str(self.workspace_identity_digest),
            "runner_digest": str(self.runner_digest),
            "case_catalog_version": self.case_catalog_version,
            "host_os": self.host_os,
            "architecture": self.architecture,
            "policy_version": self.policy_version,
        }

    @classmethod
    def from_record(
        cls, value: Mapping[str, object]
    ) -> "ProjectCertificationKey":
        expected_fields = {
            "schema",
            "project",
            "capability",
            "project_effective_digest",
            "workspace_identity_digest",
            "runner_digest",
            "case_catalog_version",
            "host_os",
            "architecture",
            "policy_version",
        }
        if not isinstance(value, Mapping) or set(value) != expected_fields:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification key is malformed",
            )
        if value.get("schema") != PROJECT_CERTIFICATION_KEY_VERSION:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification key schema is invalid",
            )
        try:
            return cls(
                project=value["project"],  # type: ignore[arg-type]
                capability=value["capability"],  # type: ignore[arg-type]
                project_effective_digest=Sha256Digest.parse(
                    value["project_effective_digest"]  # type: ignore[arg-type]
                ),
                workspace_identity_digest=Sha256Digest.parse(
                    value["workspace_identity_digest"]  # type: ignore[arg-type]
                ),
                runner_digest=Sha256Digest.parse(
                    value["runner_digest"]  # type: ignore[arg-type]
                ),
                case_catalog_version=value["case_catalog_version"],  # type: ignore[arg-type]
                host_os=value["host_os"],  # type: ignore[arg-type]
                architecture=value["architecture"],  # type: ignore[arg-type]
                policy_version=value["policy_version"],  # type: ignore[arg-type]
            )
        except (TypeError, ValueError, ProjectQualificationError) as exc:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification key is malformed",
            ) from exc


@dataclass(frozen=True, slots=True)
class ProjectCertificationRecord:
    key: ProjectCertificationKey
    started_at: datetime
    ended_at: datetime
    outcome: str
    failure_reason: str | None
    case_catalog_version: str
    host_facts: Mapping[str, object]
    evidence: Mapping[str, object]
    setup_facts: Mapping[str, object]
    teardown_facts: Mapping[str, object]
    verification_facts: Mapping[str, object]

    def __post_init__(self) -> None:
        started = _utc(self.started_at, field="qualification start")
        ended = _utc(self.ended_at, field="qualification end")
        if ended < started:
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification ended before it started",
            )
        if self.outcome not in {"passed", "failed"}:
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification outcome is invalid",
            )
        if (self.outcome == "passed") != (self.failure_reason is None):
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification outcome and failure reason disagree",
            )
        if (
            not self.case_catalog_version
            or self.case_catalog_version != self.key.case_catalog_version
        ):
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification case catalog is inconsistent",
            )
        if self.failure_reason is not None and (
            type(self.failure_reason) is not str
            or not self.failure_reason
            or "\x00" in self.failure_reason
            or "\n" in self.failure_reason
            or "\r" in self.failure_reason
        ):
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification failure reason is unsafe",
            )
        for facts in (
            self.host_facts,
            self.evidence,
            self.setup_facts,
            self.teardown_facts,
            self.verification_facts,
        ):
            if not isinstance(facts, Mapping):
                raise ProjectQualificationError(
                    "project_qualification_invalid",
                    "Project qualification facts must be mappings",
                )
            try:
                canonical_json_bytes(dict(facts))
            except (TypeError, ValueError) as exc:
                raise ProjectQualificationError(
                    "project_qualification_invalid",
                    "Project qualification facts must be canonical JSON",
                ) from exc
        if dict(self.host_facts) != {
            "os": self.key.host_os,
            "architecture": self.key.architecture,
        }:
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Project qualification host facts disagree with the key",
            )
        if self.key.capability == "structural" and (
            self.setup_facts.get("read_only") is not True
            or self.teardown_facts.get("repositories_unchanged") is not True
        ):
            raise ProjectQualificationError(
                "project_qualification_invalid",
                "Structural qualification safety facts are incomplete",
            )
        if self.outcome == "failed" and self.key.capability == "structural":
            if self.verification_facts.get("failure_recorded") is not True:
                raise ProjectQualificationError(
                    "project_qualification_invalid",
                    "Failed structural qualification facts are incomplete",
                )
        if self.outcome == "passed" and self.key.capability == "structural":
            if (
                self.setup_facts.get("workspace_set_admitted") is not True
                or self.verification_facts.get("paths_canonical") is not True
                or self.verification_facts.get("resources_digest_bound") is not True
                or self.verification_facts.get("workspace_identity_digest")
                != str(self.key.workspace_identity_digest)
            ):
                raise ProjectQualificationError(
                    "project_qualification_invalid",
                    "Passing structural qualification facts are incomplete",
                )

    def to_record(self) -> dict[str, object]:
        return {
            "schema": PROJECT_CERTIFICATION_RECORD_VERSION,
            "key": self.key.to_record(),
            "key_digest": str(self.key.digest),
            "started_at": _timestamp(self.started_at),
            "ended_at": _timestamp(self.ended_at),
            "outcome": self.outcome,
            "failure_reason": self.failure_reason,
            "case_catalog_version": self.case_catalog_version,
            "commands": [],
            "host_facts": dict(self.host_facts),
            "evidence": dict(self.evidence),
            "setup_facts": dict(self.setup_facts),
            "teardown_facts": dict(self.teardown_facts),
            "verification_facts": dict(self.verification_facts),
        }

    @classmethod
    def from_record(
        cls, value: Mapping[str, object]
    ) -> "ProjectCertificationRecord":
        expected_fields = {
            "schema",
            "key",
            "key_digest",
            "started_at",
            "ended_at",
            "outcome",
            "failure_reason",
            "case_catalog_version",
            "commands",
            "host_facts",
            "evidence",
            "setup_facts",
            "teardown_facts",
            "verification_facts",
        }
        if not isinstance(value, Mapping) or set(value) != expected_fields:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record is malformed",
            )
        if (
            value.get("schema") != PROJECT_CERTIFICATION_RECORD_VERSION
            or value.get("commands") != []
            or not isinstance(value.get("key"), Mapping)
        ):
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record schema is invalid",
            )
        key = ProjectCertificationKey.from_record(value["key"])  # type: ignore[arg-type]
        if value.get("key_digest") != str(key.digest):
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification key digest is invalid",
            )
        try:
            return cls(
                key=key,
                started_at=_parse_timestamp(
                    value.get("started_at"), field="qualification start"
                ),
                ended_at=_parse_timestamp(
                    value.get("ended_at"), field="qualification end"
                ),
                outcome=value["outcome"],  # type: ignore[arg-type]
                failure_reason=value["failure_reason"],  # type: ignore[arg-type]
                case_catalog_version=value["case_catalog_version"],  # type: ignore[arg-type]
                host_facts=value["host_facts"],  # type: ignore[arg-type]
                evidence=value["evidence"],  # type: ignore[arg-type]
                setup_facts=value["setup_facts"],  # type: ignore[arg-type]
                teardown_facts=value["teardown_facts"],  # type: ignore[arg-type]
                verification_facts=value["verification_facts"],  # type: ignore[arg-type]
            )
        except (KeyError, TypeError, ValueError, ProjectQualificationError) as exc:
            if (
                isinstance(exc, ProjectQualificationError)
                and exc.reason_code == "project_certification_corrupt"
            ):
                raise
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record semantics are invalid",
            ) from exc


@dataclass(frozen=True, slots=True)
class ProjectCertificationReceipt:
    record_digest: Sha256Digest
    path: Path


class ProjectCertificationStore:
    def __init__(self, root: Path) -> None:
        candidate = Path(root)
        self.root = candidate if candidate.is_absolute() else candidate.absolute()

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        descriptor = os.open(path, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @classmethod
    def _private_directory(cls, path: Path) -> None:
        created = False
        try:
            path.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        metadata = path.lstat()
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise ProjectQualificationError(
                "project_certification_insecure",
                "Project certification directory is not private",
            )
        if created:
            cls._fsync_directory(path.parent)

    @staticmethod
    def _private_record(path: Path) -> bytes:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            metadata = os.fstat(descriptor)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or stat.S_IMODE(metadata.st_mode) != 0o400
                or metadata.st_nlink != 1
            ):
                raise ProjectQualificationError(
                    "project_certification_insecure",
                    "Project certification record is not immutable",
                )
            with os.fdopen(descriptor, "rb") as source:
                descriptor = -1
                return source.read()
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def record(
        self, record: ProjectCertificationRecord
    ) -> ProjectCertificationReceipt:
        payload = canonical_json_bytes(record.to_record())
        record_digest = Sha256Digest.from_bytes(payload)
        self._private_directory(self.root)
        records = self.root / "records"
        self._private_directory(records)
        key_directory = records / record.key.digest.hexadecimal
        self._private_directory(key_directory)
        timestamp = record.ended_at.strftime("%Y%m%dT%H%M%S%fZ")
        path = key_directory / f"{timestamp}-{record_digest.hexadecimal}.json"
        if path.exists():
            if self._private_record(path) != payload:
                raise ProjectQualificationError(
                    "project_certification_conflict",
                    "Project certification record already differs",
                )
            return ProjectCertificationReceipt(record_digest, path)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.tmp-", dir=key_directory
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                descriptor = -1
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
                os.fchmod(output.fileno(), 0o400)
                os.fsync(output.fileno())
            os.rename(temporary, path)
            self._fsync_directory(key_directory)
        except BaseException:
            if descriptor >= 0:
                os.close(descriptor)
            temporary.unlink(missing_ok=True)
            raise
        return ProjectCertificationReceipt(record_digest, path)

    def select(
        self, key: ProjectCertificationKey
    ) -> tuple[Mapping[str, object], Sha256Digest]:
        records_root = self.root / "records"
        key_directory = records_root / key.digest.hexadecimal
        try:
            self._private_directory_for_read(self.root)
            self._private_directory_for_read(records_root)
            self._private_directory_for_read(key_directory)
        except FileNotFoundError as exc:
            raise ProjectQualificationError(
                "project_not_certified",
                "No exact Project certification exists",
            ) from exc
        records = tuple(
            self._read_record(path) for path in sorted(key_directory.glob("*.json"))
        )
        if not records:
            raise ProjectQualificationError(
                "project_not_certified",
                "No exact Project certification exists",
            )
        expected_key = key.to_record()
        for record, _ in records:
            if record.get("key") != expected_key:
                raise ProjectQualificationError(
                    "project_certification_corrupt",
                    "Project certification record is stored under another key",
                )
        record, digest = max(
            records,
            key=lambda item: (str(item[0].get("ended_at", "")), str(item[1])),
        )
        if record.get("outcome") != "passed":
            raise ProjectQualificationError(
                "project_certification_failed",
                "The newest exact Project certification failed",
            )
        return record, digest

    @classmethod
    def _private_directory_for_read(cls, path: Path) -> None:
        metadata = path.lstat()
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise ProjectQualificationError(
                "project_certification_insecure",
                "Project certification directory is not private",
            )

    @classmethod
    def _read_record(
        cls, path: Path
    ) -> tuple[Mapping[str, object], Sha256Digest]:
        try:
            payload = cls._private_record(path)
            expected_digest = path.stem.rsplit("-", 1)[1]
        except (OSError, IndexError) as exc:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record cannot be read",
            ) from exc
        digest = Sha256Digest.from_bytes(payload)
        if digest.hexadecimal != expected_digest:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record digest differs from its identity",
            )
        try:
            raw = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record is not canonical JSON",
            ) from exc
        if (
            not isinstance(raw, dict)
            or raw.get("schema") != PROJECT_CERTIFICATION_RECORD_VERSION
            or canonical_json_bytes(raw) != payload
        ):
            raise ProjectQualificationError(
                "project_certification_corrupt",
                "Project certification record is malformed",
            )
        ProjectCertificationRecord.from_record(raw)
        return raw, digest


def qualify_project_structure(
    project: ResolvedProject,
    *,
    store: ProjectCertificationStore,
    case_catalog_version: str,
    selection: ProjectCapabilitySelection | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, object]:
    now = clock or (lambda: datetime.now(timezone.utc))
    selected = selection or ProjectCapabilitySelection()
    _validate_capability_selection(project, selected)
    started_at = now()
    try:
        baseline = WorkspaceSetInspector.admit(project)
    except WorkspaceSafetyError as exc:
        ended_at = now()
        workspace_identity = canonical_sha256(
            {
                "schema": "herdr-flow.project-admission-failure@1",
                "project": project.project,
                "project_effective_digest": str(project.effective_digest),
                "reason_code": exc.reason_code,
            }
        )
        key = _structural_key(project, workspace_identity, case_catalog_version)
        record = ProjectCertificationRecord(
            key=key,
            started_at=started_at,
            ended_at=ended_at,
            outcome="failed",
            failure_reason=exc.reason_code,
            case_catalog_version=case_catalog_version,
            host_facts={"os": key.host_os, "architecture": key.architecture},
            evidence={"admission": "failed"},
            setup_facts={
                "read_only": True,
                "workspace_set_admitted": False,
            },
            teardown_facts={"repositories_unchanged": True},
            verification_facts={"failure_recorded": True},
        )
        receipt = store.record(record)
        structural = {
            "capability": "structural",
            "required": True,
            "outcome": "failed",
            "failure_reason": exc.reason_code,
            "key_digest": str(key.digest),
            "record_digest": str(receipt.record_digest),
        }
        return _catalog_payload(
            project, structural, selected
        )
    ended_at = now()
    workspace_identity = WorkspaceSetInspector.identity_digest(baseline)
    key = _structural_key(project, workspace_identity, case_catalog_version)
    record = ProjectCertificationRecord(
        key=key,
        started_at=started_at,
        ended_at=ended_at,
        outcome="passed",
        failure_reason=None,
        case_catalog_version=case_catalog_version,
        host_facts={"os": key.host_os, "architecture": key.architecture},
        evidence={
            "workspace_count": len(baseline.workspaces),
            "resource_digests": [
                {
                    "kind": resource.kind,
                    "id": resource.id,
                    "workspace": resource.workspace,
                    "relative_path": resource.relative_path,
                    "digest": str(resource.digest),
                }
                for resource in baseline.resources
            ],
            "repositories": [
                {
                    "workspace": member.name,
                    "repository_id": str(member.baseline.repository_id),
                    "head": member.baseline.head,
                    "branch": member.baseline.branch,
                    "index_digest": str(member.baseline.index_digest),
                    "staged_count": len(member.baseline.staged),
                    "unstaged_count": len(member.baseline.unstaged),
                    "untracked_count": len(member.baseline.untracked),
                    "ignored_count": len(member.baseline.ignored),
                }
                for member in baseline.workspaces
            ],
            "command_allowlists": {
                name: [list(command) for command in commands]
                for name, commands in sorted(baseline.command_allowlists.items())
            },
        },
        setup_facts={"read_only": True, "workspace_set_admitted": True},
        teardown_facts={"repositories_unchanged": True},
        verification_facts={
            "paths_canonical": True,
            "resources_digest_bound": True,
            "workspace_identity_digest": str(workspace_identity),
        },
    )
    receipt = store.record(record)
    structural = {
        "capability": "structural",
        "required": True,
        "outcome": "passed",
        "failure_reason": None,
        "key_digest": str(key.digest),
        "record_digest": str(receipt.record_digest),
    }
    return _catalog_payload(
        project, structural, selected
    )


def project_structure_doctor(
    project: ResolvedProject,
    *,
    store: ProjectCertificationStore,
    case_catalog_version: str,
    selection: ProjectCapabilitySelection | None = None,
) -> dict[str, object]:
    selected = selection or ProjectCapabilitySelection()
    _validate_capability_selection(project, selected)
    baseline = WorkspaceSetInspector.admit(project)
    workspace_identity = WorkspaceSetInspector.identity_digest(baseline)
    key = _structural_key(project, workspace_identity, case_catalog_version)
    try:
        _record, record_digest = store.select(key)
    except ProjectQualificationError as exc:
        structural = {
            "capability": "structural",
            "required": True,
            "outcome": "missing",
            "failure_reason": exc.reason_code,
            "key_digest": str(key.digest),
            "record_digest": None,
        }
        return _catalog_payload(project, structural, selected)
    structural = {
        "capability": "structural",
        "required": True,
        "outcome": "passed",
        "failure_reason": None,
        "key_digest": str(key.digest),
        "record_digest": str(record_digest),
    }
    return _catalog_payload(project, structural, selected)


def _catalog_payload(
    project: ResolvedProject,
    structural: Mapping[str, object],
    selection: ProjectCapabilitySelection,
) -> dict[str, object]:
    capabilities = _capability_catalog(project, structural, selection)
    missing = next(
        (
            item
            for item in capabilities
            if item["required"] and item["outcome"] != "passed"
        ),
        None,
    )
    return {
        "schema": PROJECT_QUALIFICATION_CATALOG_VERSION,
        "status": "not_ready" if missing is not None else "ready",
        "reason_code": missing["failure_reason"] if missing is not None else None,
        "counts": _capability_counts(capabilities),
        "capabilities": capabilities,
    }


def _capability_catalog(
    project: ResolvedProject,
    structural: Mapping[str, object],
    selection: ProjectCapabilitySelection,
) -> list[dict[str, object]]:
    _validate_capability_selection(project, selection)
    optional: list[dict[str, object]] = []
    for command in project.command_allowlists.get("build", ()):
        name = command[1] if len(command) == 2 and command[0] == "just" else ""
        required = name in selection.required_builds
        optional.append(
            {
                "capability": "build:" + "-".join(command),
                "required": required,
                "outcome": "missing" if required else "not_applicable",
                "failure_reason": (
                    "project_build_not_certified"
                    if required
                    else "capability_not_selected"
                ),
                "key_digest": None,
                "record_digest": None,
            }
        )
    for external in project.external_state:
        name = str(external["id"])
        required = name in selection.required_devices
        selector_missing = required and name not in project.device_selectors
        optional.append(
            {
                "capability": "device:" + name,
                "required": required,
                "outcome": "missing" if required else "not_applicable",
                "failure_reason": (
                    "project_device_selector_missing"
                    if selector_missing
                    else "project_device_not_certified"
                    if required
                    else "capability_not_selected"
                ),
                "key_digest": None,
                "record_digest": None,
            }
        )
    return [dict(structural), *optional]


def _validate_capability_selection(
    project: ResolvedProject,
    selection: ProjectCapabilitySelection,
) -> None:
    available_builds = {
        command[1]
        for command in project.command_allowlists.get("build", ())
        if len(command) == 2 and command[0] == "just"
    }
    available_devices = {str(item["id"]) for item in project.external_state}
    if (
        not set(selection.required_builds).issubset(available_builds)
        or not set(selection.required_devices).issubset(available_devices)
    ):
        raise ProjectQualificationError(
            "project_capability_selection_invalid",
            "Project capability selection is not declared by the Project Profile",
        )


def _capability_counts(
    capabilities: list[dict[str, object]],
) -> dict[str, int]:
    return {
        "total": len(capabilities),
        "passed": sum(item["outcome"] == "passed" for item in capabilities),
        "failed": sum(item["outcome"] in {"failed", "missing"} for item in capabilities),
        "not_applicable": sum(
            item["outcome"] == "not_applicable" for item in capabilities
        ),
    }


def _structural_key(
    project: ResolvedProject,
    workspace_identity: Sha256Digest,
    case_catalog_version: str,
) -> ProjectCertificationKey:
    return ProjectCertificationKey(
        project=project.project,
        capability="structural",
        project_effective_digest=project.effective_digest,
        workspace_identity_digest=workspace_identity,
        runner_digest=_runner_digest(),
        case_catalog_version=case_catalog_version,
        host_os=platform.system().lower(),
        architecture=platform.machine().lower(),
        policy_version=PROJECT_STRUCTURAL_POLICY_VERSION,
    )


def _runner_digest() -> Sha256Digest:
    package_root = Path(__file__).resolve().parent
    return canonical_sha256(
        {
            "schema": "herdr-flow.project-qualification-runner-input@1",
            "modules": [
                {
                    "path": name,
                    "digest": str(Sha256Digest.from_bytes((package_root / name).read_bytes())),
                }
                for name in (
                    "configuration.py",
                    "project_qualification.py",
                    "workspace.py",
                    "workspace_set.py",
                )
            ],
        }
    )
