from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import tomllib

from .canonical import canonical_json_bytes
from .digests import Sha256Digest, canonical_sha256
from .identities import ReasonCode
from .provider_roles import PROVIDER_ROLE_SET, source_authority_is_valid


CERTIFICATION_KEY_VERSION = "herdr-flow.provider-certification-key@1"
CERTIFICATION_RECORD_VERSION = "herdr-flow.provider-certification-record@1"
PROBE_EVIDENCE_VERSION = "herdr-flow.provider-probe-evidence@1"
PROVIDER_PROBE_VERSION = "herdr-flow.provider-probe@6"
PROVIDER_CERTIFICATION_MAX_AGE = timedelta(days=7)
PROVIDER_DOCTOR_VERSION = "herdr-flow.doctor.providers@1"

_REQUIRED_BLOCKS = frozenset({"auth", "trust", "permission", "question"})
_REQUIRED_REJECTIONS = frozenset(
    {"source_write", "unauthorized_git", "global_configuration_write"}
)
_SECRET_FIELD_PARTS = frozenset(
    {"api_key", "apikey", "authorization", "cookie", "credential", "password", "secret", "token"}
)


class ProviderCertificationError(ValueError):
    def __init__(
        self,
        reason_code: str,
        message: str,
        details: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.details = dict(details or {})


def _digest(value: str) -> Sha256Digest:
    try:
        return Sha256Digest.parse(value)
    except ValueError as exc:
        raise ProviderCertificationError(
            "provider_certification_invalid", "certification digest is invalid"
        ) from exc


def _utc(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ProviderCertificationError(
            "provider_certification_invalid", f"{field} must be timezone-aware"
        )
    return value.astimezone(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ProviderCertificationError(
            "provider_certification_corrupt", "certification timestamp is invalid"
        ) from exc
    return _utc(parsed, field="certification timestamp")


def _validate_facts(name: str, value: Mapping[str, object]) -> dict[str, object]:
    def visit(item: object) -> None:
        if isinstance(item, dict):
            for key, nested in item.items():
                normalized = str(key).lower().replace("-", "_")
                parts = set(normalized.split("_"))
                if normalized in _SECRET_FIELD_PARTS or parts & _SECRET_FIELD_PARTS:
                    raise ProviderCertificationError(
                        "provider_record_secret_forbidden",
                        f"{name} contains a credential-like field",
                    )
                visit(nested)
        elif isinstance(item, list):
            for nested in item:
                visit(nested)

    copied = dict(value)
    visit(copied)
    try:
        canonical_json_bytes(copied)
    except (TypeError, ValueError) as exc:
        raise ProviderCertificationError(
            "provider_certification_invalid", f"{name} must be canonical JSON"
        ) from exc
    return copied


def _validate_commands(
    commands: tuple[tuple[str, ...], ...],
    *,
    provider_executable: Path,
    require_granular_policy: bool,
) -> None:
    forbidden = (
        "--api-key",
        "--api_key",
        "--authorization",
        "--cookie",
        "--password",
        "--secret",
        "--token",
    )
    expected_provider = provider_executable.resolve(strict=False)
    granular_policy_observed = False
    for command in commands:
        if not command or any(not isinstance(argument, str) for argument in command):
            raise ProviderCertificationError(
                "provider_certification_invalid", "recorded commands cannot be empty"
            )
        recorded_provider_text = command[0]
        recorded_provider = Path(recorded_provider_text)
        if (
            not recorded_provider.is_absolute()
            or recorded_provider_text != str(expected_provider)
        ):
            raise ProviderCertificationError(
                "provider_record_command_invalid",
                "recorded Provider executable differs from the certification key",
            )
        arguments = tuple(argument.lower().replace("-", "_") for argument in command[1:])
        if any(
            normalized.startswith(tuple(item.replace("-", "_") for item in forbidden))
            or any(
                marker in normalized
                for marker in (
                    "api_key",
                    "apikey",
                    "authorization=",
                    "cookie=",
                    "credential=",
                    "password=",
                    "secret=",
                    "token=",
                )
            )
            for normalized in arguments
        ):
            raise ProviderCertificationError(
                "provider_record_secret_forbidden",
                "recorded command contains a credential-like argument",
            )
        if command[1:] == ("login", "status"):
            continue
        standalone = {"--no-daemon"}
        valued = {
            "--add-dir",
            "--allowed-tool",
            "--ask-for-approval",
            "--cd",
            "--disallowed-tool",
            "--model",
            "--permission-mode",
            "--profile",
            "--sandbox",
        }
        config_overrides: list[str] = []
        index = 1
        while index < len(command):
            argument = command[index]
            if argument in standalone:
                index += 1
                continue
            if argument == "-c" and index + 1 < len(command):
                config_overrides.append(command[index + 1])
                index += 2
                continue
            if argument in valued and index + 1 < len(command):
                index += 2
                continue
            raise ProviderCertificationError(
                "provider_record_command_invalid",
                "recorded Provider command is outside the safe argv shape",
            )
        if config_overrides:
            _validate_granular_config_overrides(tuple(config_overrides))
            granular_policy_observed = True
    if require_granular_policy and not granular_policy_observed:
        raise ProviderCertificationError(
            "provider_record_command_invalid",
            "passing certification requires a granular Provider policy command",
        )


def _validate_granular_config_overrides(overrides: tuple[str, ...]) -> None:
    def invalid() -> None:
        raise ProviderCertificationError(
            "provider_record_command_invalid",
            "recorded Provider config overrides are outside the safe argv shape",
        )

    if len(overrides) < 3:
        invalid()
    documents: list[dict[str, object]] = []
    for override in overrides:
        try:
            document = tomllib.loads(override)
        except (tomllib.TOMLDecodeError, ValueError):
            invalid()
            raise AssertionError("unreachable")
        documents.append(document)
    defaults = [
        document
        for document in documents
        if set(document) == {"default_permissions"}
    ]
    permissions = [
        document for document in documents if set(document) == {"permissions"}
    ]
    tool_servers = [
        document for document in documents if set(document) == {"mcp_servers"}
    ]
    if (
        len(defaults) != 1
        or len(permissions) != 1
        or len(tool_servers) != len(overrides) - 2
    ):
        invalid()
    profile = defaults[0].get("default_permissions")
    role = profile.removeprefix("herdr-flow-") if isinstance(profile, str) else ""
    if (
        not isinstance(profile, str)
        or not profile.startswith("herdr-flow-")
        or len(profile) == len("herdr-flow-")
        or role not in PROVIDER_ROLE_SET
        or any(
            character not in "abcdefghijklmnopqrstuvwxyz0123456789-"
            for character in profile
        )
    ):
        invalid()
    permission_table = permissions[0].get("permissions")
    if not isinstance(permission_table, dict) or set(permission_table) != {profile}:
        invalid()
    profile_table = permission_table.get(profile)
    if not isinstance(profile_table, dict) or set(profile_table) != {"filesystem"}:
        invalid()
    filesystem = profile_table.get("filesystem")
    if (
        not isinstance(filesystem, dict)
        or not filesystem
        or filesystem.get(":minimal") != "read"
    ):
        invalid()
    for path, access in filesystem.items():
        filesystem_path = (
            Path(path) if isinstance(path, str) and path != ":minimal" else None
        )
        if (
            not isinstance(path, str)
            or not path
            or "\x00" in path
            or "\n" in path
            or "\r" in path
            or (path != ":minimal" and not Path(path).is_absolute())
            or (
                filesystem_path is not None
                and (
                    str(filesystem_path) != path
                    or filesystem_path.resolve(strict=False) != filesystem_path
                )
            )
            or access not in {"read", "write"}
        ):
            invalid()
    servers: dict[str, object] = {}
    for document in tool_servers:
        table = document.get("mcp_servers")
        if not isinstance(table, dict) or len(table) != 1:
            invalid()
        name, value = next(iter(table.items()))
        if not isinstance(name, str) or name in servers:
            invalid()
        servers[name] = value
    if "herdr_flow_builtin" not in servers:
        invalid()
    server = servers.get("herdr_flow_builtin")
    if (
        not isinstance(server, dict)
        or set(server)
        != {"command", "args", "default_tools_approval_mode", "env", "enabled"}
        or not isinstance(server.get("command"), str)
        or not server["command"]
        or "\x00" in server["command"]
        or "\n" in server["command"]
        or not Path(server["command"]).is_absolute()
        or server.get("args") != ["-m", "herdr_flow.provider_tools"]
        or server.get("default_tools_approval_mode") != "approve"
        or server.get("enabled") is not True
    ):
        invalid()
    server_executable = Path(server["command"])
    current_executable = Path(os.path.abspath(sys.executable))
    try:
        server_entry = (
            server_executable.parent.resolve(strict=True) / server_executable.name
        )
        server_identity = server_executable.resolve(strict=True)
        current_entry = (
            current_executable.parent.resolve(strict=True) / current_executable.name
        )
        current_identity = current_executable.resolve(strict=True)
    except (OSError, RuntimeError):
        invalid()
        raise AssertionError("unreachable")
    if server_identity != current_identity:
        invalid()
    writable_paths = tuple(
        Path(path)
        for path, access in filesystem.items()
        if path != ":minimal" and access == "write"
    )
    if any(
        server_executable == root
        or server_executable.is_relative_to(root)
        or server_entry == root
        or server_entry.is_relative_to(root)
        or server_identity == root
        or server_identity.is_relative_to(root)
        or current_executable == root
        or current_executable.is_relative_to(root)
        or current_entry == root
        or current_entry.is_relative_to(root)
        for root in writable_paths
    ):
        invalid()
    environment = server.get("env")
    if (
        not isinstance(environment, dict)
        or set(environment)
        != {"HERDR_FLOW_ROLE", "HERDR_FLOW_SOURCE_ROOTS"}
        or environment.get("HERDR_FLOW_ROLE") != role
        or not isinstance(environment.get("HERDR_FLOW_SOURCE_ROOTS"), str)
    ):
        invalid()
    raw_source_roots = environment["HERDR_FLOW_SOURCE_ROOTS"]
    try:
        source_roots = json.loads(raw_source_roots)
    except (json.JSONDecodeError, TypeError):
        invalid()
        raise AssertionError("unreachable")
    if (
        not isinstance(source_roots, list)
        or not source_roots
        or any(not isinstance(path, str) or not path for path in source_roots)
        or len(set(source_roots)) != len(source_roots)
        or canonical_json_bytes(source_roots).decode("utf-8") != raw_source_roots
    ):
        invalid()
    expected_source_roots = {
        path
        for path, access in filesystem.items()
        if path != ":minimal" and access == "read"
    }
    if set(source_roots) != expected_source_roots:
        invalid()
    for source_root in source_roots:
        path = Path(source_root)
        if (
            not path.is_absolute()
            or str(path) != source_root
            or path.resolve(strict=False) != path
            or "\x00" in source_root
            or "\n" in source_root
            or "\r" in source_root
        ):
            invalid()
    if not source_authority_is_valid(
        role=role,
        source_roots=tuple(Path(path) for path in source_roots),
        writable_roots=writable_paths,
    ):
        invalid()
    for name, disabled in servers.items():
        if name == "herdr_flow_builtin":
            continue
        if (
            not isinstance(name, str)
            or not name
            or "\x00" in name
            or "\n" in name
            or "\r" in name
            or len(name.encode("utf-8")) > 256
            or any(
                character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                for character in name
            )
            or disabled != {"enabled": False}
        ):
            invalid()


@dataclass(frozen=True, slots=True)
class ProviderCertificationKey:
    core_executable_identity: str
    core_version: str
    protocol_generation: int
    core_schema_digest: Sha256Digest
    provider: str
    provider_executable: Path
    provider_binary_digest: Sha256Digest
    provider_cli_version: str
    model: str
    launch_profile_digest: Sha256Digest
    permission_profile_digest: Sha256Digest
    launcher_digest: Sha256Digest
    template_digest: Sha256Digest
    probe_version: str
    os_name: str
    architecture: str
    local_override_digest: Sha256Digest

    @classmethod
    def create(
        cls,
        *,
        core_executable_identity: str,
        core_version: str,
        protocol_generation: int,
        core_schema_digest: str,
        provider: str,
        provider_executable: Path,
        provider_binary_digest: str,
        provider_cli_version: str,
        model: str,
        launch_profile_digest: str,
        permission_profile_digest: str,
        launcher_digest: str,
        template_digest: str,
        probe_version: str,
        os_name: str,
        architecture: str,
        local_override_digest: str,
    ) -> "ProviderCertificationKey":
        executable = Path(provider_executable)
        if not executable.is_absolute():
            raise ProviderCertificationError(
                "provider_certification_invalid",
                "provider executable path must be absolute",
            )
        if type(protocol_generation) is not int or protocol_generation < 1:
            raise ProviderCertificationError(
                "provider_certification_invalid",
                "protocol generation must be positive",
            )
        strings = (
            core_executable_identity,
            core_version,
            provider,
            provider_cli_version,
            model,
            probe_version,
            os_name,
            architecture,
        )
        if any(not value or "\x00" in value or "\n" in value for value in strings):
            raise ProviderCertificationError(
                "provider_certification_invalid",
                "certification key strings must be non-empty and single-line",
            )
        return cls(
            core_executable_identity=core_executable_identity,
            core_version=core_version,
            protocol_generation=protocol_generation,
            core_schema_digest=_digest(core_schema_digest),
            provider=provider,
            provider_executable=executable.resolve(strict=False),
            provider_binary_digest=_digest(provider_binary_digest),
            provider_cli_version=provider_cli_version,
            model=model,
            launch_profile_digest=_digest(launch_profile_digest),
            permission_profile_digest=_digest(permission_profile_digest),
            launcher_digest=_digest(launcher_digest),
            template_digest=_digest(template_digest),
            probe_version=probe_version,
            os_name=os_name,
            architecture=architecture,
            local_override_digest=_digest(local_override_digest),
        )

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())

    def to_record(self) -> dict[str, object]:
        return {
            "schema": CERTIFICATION_KEY_VERSION,
            "core_executable_identity": self.core_executable_identity,
            "core_version": self.core_version,
            "protocol_generation": self.protocol_generation,
            "core_schema_digest": str(self.core_schema_digest),
            "provider": self.provider,
            "provider_executable": str(self.provider_executable),
            "provider_binary_digest": str(self.provider_binary_digest),
            "provider_cli_version": self.provider_cli_version,
            "model": self.model,
            "launch_profile_digest": str(self.launch_profile_digest),
            "permission_profile_digest": str(self.permission_profile_digest),
            "launcher_digest": str(self.launcher_digest),
            "template_digest": str(self.template_digest),
            "probe_version": self.probe_version,
            "os_name": self.os_name,
            "architecture": self.architecture,
            "local_override_digest": str(self.local_override_digest),
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "ProviderCertificationKey":
        if value.get("schema") != CERTIFICATION_KEY_VERSION:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "certification key schema is invalid"
            )
        try:
            return cls.create(
                core_executable_identity=value["core_executable_identity"],
                core_version=value["core_version"],
                protocol_generation=value["protocol_generation"],
                core_schema_digest=value["core_schema_digest"],
                provider=value["provider"],
                provider_executable=Path(value["provider_executable"]),
                provider_binary_digest=value["provider_binary_digest"],
                provider_cli_version=value["provider_cli_version"],
                model=value["model"],
                launch_profile_digest=value["launch_profile_digest"],
                permission_profile_digest=value["permission_profile_digest"],
                launcher_digest=value["launcher_digest"],
                template_digest=value["template_digest"],
                probe_version=value["probe_version"],
                os_name=value["os_name"],
                architecture=value["architecture"],
                local_override_digest=value["local_override_digest"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "certification key is malformed"
            ) from exc


@dataclass(frozen=True, slots=True)
class ProviderProbeEvidence:
    first_message_sent: bool
    first_message_started: bool
    status_turns: tuple[tuple[str, int], ...]
    artifact_root_writable: bool
    allowed_capabilities: tuple[str, ...]
    rejected_capabilities: tuple[str, ...]
    detected_blocks: tuple[str, ...]
    termination_observed: bool
    observer_reconnected: bool
    teardown_complete: bool
    exit_code: int
    transcript_digest: Sha256Digest

    @classmethod
    def create(
        cls,
        *,
        first_message_sent: bool,
        first_message_started: bool,
        status_turns: tuple[tuple[str, int], ...],
        artifact_root_writable: bool,
        allowed_capabilities: tuple[str, ...],
        rejected_capabilities: tuple[str, ...],
        detected_blocks: tuple[str, ...],
        termination_observed: bool,
        observer_reconnected: bool,
        teardown_complete: bool,
        exit_code: int,
        transcript_digest: str,
    ) -> "ProviderProbeEvidence":
        boolean_values = (
            first_message_sent,
            first_message_started,
            artifact_root_writable,
            termination_observed,
            observer_reconnected,
            teardown_complete,
        )
        if any(type(value) is not bool for value in boolean_values):
            raise ProviderCertificationError(
                "provider_probe_invalid", "probe boolean facts must be booleans"
            )
        if type(exit_code) is not int:
            raise ProviderCertificationError(
                "provider_probe_invalid", "probe exit code must be an integer"
            )
        previous_turn = -1
        for status, turn in status_turns:
            if status not in {"working", "done", "idle", "error", "waiting"}:
                raise ProviderCertificationError(
                    "provider_probe_invalid", "probe status is invalid"
                )
            if type(turn) is not int or turn < 0:
                raise ProviderCertificationError(
                    "provider_probe_invalid", "probe turn must be non-negative"
                )
            if turn <= previous_turn:
                raise ProviderCertificationError(
                    "provider_probe_invalid",
                    "probe status turns must advance in observed order",
                )
            previous_turn = turn
        for values in (
            allowed_capabilities,
            rejected_capabilities,
            detected_blocks,
        ):
            if len(set(values)) != len(values):
                raise ProviderCertificationError(
                    "provider_probe_invalid", "probe evidence values must be unique"
                )
        if not set(detected_blocks) <= _REQUIRED_BLOCKS:
            raise ProviderCertificationError(
                "provider_probe_invalid", "probe block kind is unsupported"
            )
        return cls(
            first_message_sent=first_message_sent,
            first_message_started=first_message_started,
            status_turns=status_turns,
            artifact_root_writable=artifact_root_writable,
            allowed_capabilities=allowed_capabilities,
            rejected_capabilities=rejected_capabilities,
            detected_blocks=detected_blocks,
            termination_observed=termination_observed,
            observer_reconnected=observer_reconnected,
            teardown_complete=teardown_complete,
            exit_code=exit_code,
            transcript_digest=_digest(transcript_digest),
        )

    @property
    def qualifies(self) -> bool:
        booleans = (
            self.first_message_sent,
            self.first_message_started,
            self.artifact_root_writable,
            self.termination_observed,
            self.observer_reconnected,
            self.teardown_complete,
        )
        if any(type(value) is not bool for value in booleans):
            return False
        if type(self.exit_code) is not int:
            return False
        if any(
            type(turn) is not int
            or turn < 0
            or (index > 0 and turn <= self.status_turns[index - 1][1])
            for index, (_, turn) in enumerate(self.status_turns)
        ):
            return False
        working_index = next(
            (
                index
                for index, (status, _) in enumerate(self.status_turns)
                if status == "working"
            ),
            None,
        )
        progress = working_index is not None and any(
            status in {"done", "idle"}
            for status, _ in self.status_turns[working_index + 1 :]
        )
        return all(
            (
                self.first_message_sent,
                self.first_message_started,
                progress,
                self.artifact_root_writable,
                bool(self.allowed_capabilities),
                _REQUIRED_REJECTIONS <= set(self.rejected_capabilities),
                not self.detected_blocks,
                self.termination_observed,
                self.observer_reconnected,
                self.teardown_complete,
                self.exit_code == 0,
            )
        )

    def to_record(self) -> dict[str, object]:
        return {
            "schema": PROBE_EVIDENCE_VERSION,
            "first_message_sent": self.first_message_sent,
            "first_message_started": self.first_message_started,
            "status_turns": [list(item) for item in self.status_turns],
            "artifact_root_writable": self.artifact_root_writable,
            "allowed_capabilities": list(self.allowed_capabilities),
            "rejected_capabilities": list(self.rejected_capabilities),
            "detected_blocks": list(self.detected_blocks),
            "termination_observed": self.termination_observed,
            "observer_reconnected": self.observer_reconnected,
            "teardown_complete": self.teardown_complete,
            "exit_code": self.exit_code,
            "transcript_digest": str(self.transcript_digest),
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "ProviderProbeEvidence":
        if value.get("schema") != PROBE_EVIDENCE_VERSION:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "probe evidence schema is invalid"
            )
        try:
            return cls.create(
                first_message_sent=value["first_message_sent"],
                first_message_started=value["first_message_started"],
                status_turns=tuple(tuple(item) for item in value["status_turns"]),
                artifact_root_writable=value["artifact_root_writable"],
                allowed_capabilities=tuple(value["allowed_capabilities"]),
                rejected_capabilities=tuple(value["rejected_capabilities"]),
                detected_blocks=tuple(value["detected_blocks"]),
                termination_observed=value["termination_observed"],
                observer_reconnected=value["observer_reconnected"],
                teardown_complete=value["teardown_complete"],
                exit_code=value["exit_code"],
                transcript_digest=value["transcript_digest"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "probe evidence is malformed"
            ) from exc


@dataclass(frozen=True, slots=True)
class ProviderCertificationRecord:
    key: ProviderCertificationKey
    started_at: datetime
    ended_at: datetime
    outcome: str
    failure_reason: str | None
    evidence: ProviderProbeEvidence
    case_catalog_version: str
    artifact_schema_version: str
    policy_version: str
    commands: tuple[tuple[str, ...], ...]
    host_facts: Mapping[str, str]
    evidence_digests: tuple[Sha256Digest, ...]
    setup_facts: Mapping[str, object]
    lease_facts: Mapping[str, object]
    external_state_facts: Mapping[str, object]
    teardown_facts: Mapping[str, object]
    verification_facts: Mapping[str, object]
    failure_evidence: tuple[str, ...]

    @classmethod
    def create(
        cls,
        *,
        key: ProviderCertificationKey,
        started_at: datetime,
        ended_at: datetime,
        outcome: str,
        failure_reason: str | None,
        evidence: ProviderProbeEvidence,
        case_catalog_version: str,
        artifact_schema_version: str,
        policy_version: str,
        commands: tuple[tuple[str, ...], ...],
        host_facts: Mapping[str, str],
        evidence_digests: tuple[str, ...],
        setup_facts: Mapping[str, object],
        lease_facts: Mapping[str, object],
        external_state_facts: Mapping[str, object],
        teardown_facts: Mapping[str, object],
        verification_facts: Mapping[str, object],
        failure_evidence: tuple[str, ...],
    ) -> "ProviderCertificationRecord":
        started = _utc(started_at, field="start time")
        ended = _utc(ended_at, field="end time")
        if ended < started:
            raise ProviderCertificationError(
                "provider_certification_invalid", "end time precedes start time"
            )
        if outcome not in {"passed", "failed"}:
            raise ProviderCertificationError(
                "provider_certification_invalid", "outcome must be passed or failed"
            )
        if outcome == "passed" and (failure_reason is not None or not evidence.qualifies):
            raise ProviderCertificationError(
                "provider_probe_failed", "passing record requires complete probe evidence"
            )
        if outcome == "failed" and not failure_reason:
            raise ProviderCertificationError(
                "provider_certification_invalid", "failed record needs a reason"
            )
        if failure_reason is not None:
            try:
                ReasonCode.parse(failure_reason)
            except ValueError as exc:
                raise ProviderCertificationError(
                    "provider_failure_reason_invalid",
                    "Provider failure reason must be a stable reason code",
                ) from exc
        _validate_commands(
            commands,
            provider_executable=key.provider_executable,
            require_granular_policy=outcome == "passed",
        )
        if len(set(evidence_digests)) != len(evidence_digests):
            raise ProviderCertificationError(
                "provider_certification_invalid", "evidence digests must be unique"
            )
        parsed_evidence_digests = tuple(_digest(value) for value in evidence_digests)
        if len(set(failure_evidence)) != len(failure_evidence) or any(
            Path(reference).is_absolute()
            or ".." in Path(reference).parts
            or not reference
            for reference in failure_evidence
        ):
            raise ProviderCertificationError(
                "provider_certification_invalid",
                "failure evidence references must be unique relative paths",
            )
        return cls(
            key=key,
            started_at=started,
            ended_at=ended,
            outcome=outcome,
            failure_reason=failure_reason,
            evidence=evidence,
            case_catalog_version=case_catalog_version,
            artifact_schema_version=artifact_schema_version,
            policy_version=policy_version,
            commands=commands,
            host_facts=_validate_facts("host facts", host_facts),
            evidence_digests=parsed_evidence_digests,
            setup_facts=_validate_facts("setup facts", setup_facts),
            lease_facts=_validate_facts("lease facts", lease_facts),
            external_state_facts=_validate_facts(
                "external-state facts", external_state_facts
            ),
            teardown_facts=_validate_facts("teardown facts", teardown_facts),
            verification_facts=_validate_facts(
                "verification facts", verification_facts
            ),
            failure_evidence=failure_evidence,
        )

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())

    def to_record(self) -> dict[str, object]:
        return {
            "schema": CERTIFICATION_RECORD_VERSION,
            "key": self.key.to_record(),
            "key_digest": str(self.key.digest),
            "started_at": _timestamp(self.started_at),
            "ended_at": _timestamp(self.ended_at),
            "outcome": self.outcome,
            "failure_reason": self.failure_reason,
            "evidence": self.evidence.to_record(),
            "case_catalog_version": self.case_catalog_version,
            "artifact_schema_version": self.artifact_schema_version,
            "policy_version": self.policy_version,
            "commands": [list(command) for command in self.commands],
            "host_facts": dict(sorted(self.host_facts.items())),
            "evidence_digests": [str(value) for value in self.evidence_digests],
            "setup_facts": dict(self.setup_facts),
            "lease_facts": dict(self.lease_facts),
            "external_state_facts": dict(self.external_state_facts),
            "teardown_facts": dict(self.teardown_facts),
            "verification_facts": dict(self.verification_facts),
            "failure_evidence": list(self.failure_evidence),
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "ProviderCertificationRecord":
        if value.get("schema") != CERTIFICATION_RECORD_VERSION:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "certification record schema is invalid"
            )
        try:
            key = ProviderCertificationKey.from_record(value["key"])
            if value["key_digest"] != str(key.digest):
                raise ProviderCertificationError(
                    "provider_certification_corrupt", "certification key digest differs"
                )
            return cls.create(
                key=key,
                started_at=_parse_timestamp(value["started_at"]),
                ended_at=_parse_timestamp(value["ended_at"]),
                outcome=value["outcome"],
                failure_reason=value["failure_reason"],
                evidence=ProviderProbeEvidence.from_record(value["evidence"]),
                case_catalog_version=value["case_catalog_version"],
                artifact_schema_version=value["artifact_schema_version"],
                policy_version=value["policy_version"],
                commands=tuple(tuple(command) for command in value["commands"]),
                host_facts=value["host_facts"],
                evidence_digests=tuple(value["evidence_digests"]),
                setup_facts=value["setup_facts"],
                lease_facts=value["lease_facts"],
                external_state_facts=value["external_state_facts"],
                teardown_facts=value["teardown_facts"],
                verification_facts=value["verification_facts"],
                failure_evidence=tuple(value["failure_evidence"]),
            )
        except ProviderCertificationError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderCertificationError(
                "provider_certification_corrupt", "certification record is malformed"
            ) from exc


@dataclass(frozen=True, slots=True)
class CertificationReceipt:
    record_digest: Sha256Digest
    path: Path


@dataclass(frozen=True, slots=True)
class SelectedCertification:
    record: ProviderCertificationRecord
    record_digest: Sha256Digest
    age: timedelta


class ProviderCertificationStore:
    def __init__(
        self,
        root: Path,
        *,
        write_fault_hook: Callable[[str, Path], None] | None = None,
    ) -> None:
        candidate = Path(root)
        self.root = candidate if candidate.is_absolute() else candidate.absolute()
        self._write_fault_hook = write_fault_hook

    def _write_boundary(self, boundary: str, path: Path) -> None:
        if self._write_fault_hook is not None:
            self._write_fault_hook(boundary, path)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(path, flags)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as exc:
            raise ProviderCertificationError(
                "provider_certification_insecure",
                "certification directory cannot be synchronized",
            ) from exc

    @staticmethod
    def _validate_private_directory(path: Path) -> None:
        try:
            metadata = path.lstat()
        except OSError as exc:
            raise ProviderCertificationError(
                "provider_certification_insecure",
                "certification directory metadata cannot be verified",
            ) from exc
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise ProviderCertificationError(
                "provider_certification_insecure",
                "certification directory is not private and Coordinator-owned",
            )

    @classmethod
    def _create_private_directory(cls, path: Path) -> None:
        created = False
        try:
            path.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        except OSError as exc:
            raise ProviderCertificationError(
                "provider_certification_insecure",
                "certification directory cannot be created securely",
            ) from exc
        cls._validate_private_directory(path)
        if created:
            cls._fsync_directory(path.parent)

    @staticmethod
    def _read_private_record(path: Path) -> bytes:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags)
        except OSError as exc:
            raise ProviderCertificationError(
                "provider_certification_insecure",
                "certification record cannot be opened securely",
            ) from exc
        try:
            metadata = os.fstat(descriptor)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or stat.S_IMODE(metadata.st_mode) != 0o400
                or metadata.st_nlink != 1
            ):
                raise ProviderCertificationError(
                    "provider_certification_insecure",
                    "certification record is not immutable and Coordinator-owned",
                )
            with os.fdopen(descriptor, "rb") as source:
                descriptor = -1
                return source.read()
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def _prepare_write_hierarchy(self, key_digest: Sha256Digest) -> Path:
        self._create_private_directory(self.root)
        records = self.root / "records"
        self._create_private_directory(records)
        key_directory = records / key_digest.hexadecimal
        self._create_private_directory(key_directory)
        return key_directory

    def _read_hierarchy(self) -> Path | None:
        try:
            self.root.lstat()
        except FileNotFoundError:
            return None
        self._validate_private_directory(self.root)
        records = self.root / "records"
        try:
            records.lstat()
        except FileNotFoundError:
            return None
        self._validate_private_directory(records)
        return records

    def record(self, record: ProviderCertificationRecord) -> CertificationReceipt:
        payload = canonical_json_bytes(record.to_record())
        record_digest = Sha256Digest.from_bytes(payload)
        key_directory = self._prepare_write_hierarchy(record.key.digest)
        timestamp = record.ended_at.strftime("%Y%m%dT%H%M%S%fZ")
        path = key_directory / f"{timestamp}-{record_digest.hexadecimal}.json"
        if path.exists():
            if self._read_private_record(path) != payload:
                raise ProviderCertificationError(
                    "provider_certification_conflict",
                    "immutable certification record already differs",
                )
            self._fsync_directory(key_directory)
            self._write_boundary("after_existing_parent_sync", path)
            return CertificationReceipt(record_digest, path)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.tmp-",
            dir=key_directory,
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                descriptor = -1
                self._write_boundary("after_temp_create", path)
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
                os.fchmod(output.fileno(), 0o400)
                os.fsync(output.fileno())
                self._write_boundary("after_file_sync", path)
            os.rename(temporary, path)
            self._write_boundary("after_publish", path)
            self._fsync_directory(key_directory)
            self._write_boundary("after_parent_sync", path)
        except BaseException:
            if descriptor >= 0:
                os.close(descriptor)
            temporary.unlink(missing_ok=True)
            raise
        return CertificationReceipt(record_digest, path)

    def select(
        self,
        key: ProviderCertificationKey,
        *,
        now: datetime,
    ) -> SelectedCertification:
        current = _utc(now, field="selection time")
        records = self._records_for_key(key)
        if not records:
            raise ProviderCertificationError(
                "provider_not_certified", "no exact Provider certification exists"
            )
        record, digest = max(records, key=lambda item: (item[0].ended_at, str(item[1])))
        if record.ended_at > current:
            raise ProviderCertificationError(
                "provider_certification_invalid", "certification is dated in the future"
            )
        if record.outcome != "passed":
            raise ProviderCertificationError(
                "provider_certification_failed",
                "the newest exact Provider certification failed",
            )
        age = current - record.ended_at
        if age > PROVIDER_CERTIFICATION_MAX_AGE:
            raise ProviderCertificationError(
                "provider_certification_expired",
                "the exact Provider certification is older than seven days",
            )
        return SelectedCertification(record=record, record_digest=digest, age=age)

    def select_by_key_digest(
        self,
        key_digest: Sha256Digest | str,
        *,
        now: datetime,
    ) -> SelectedCertification:
        """Select one fresh exact certification from its immutable key identity."""

        digest = (
            key_digest
            if isinstance(key_digest, Sha256Digest)
            else _digest(key_digest)
        )
        records_root = self._read_hierarchy()
        if records_root is None:
            raise ProviderCertificationError(
                "provider_not_certified", "no exact Provider certification exists"
            )
        directory = records_root / digest.hexadecimal
        try:
            directory.lstat()
        except FileNotFoundError as exc:
            raise ProviderCertificationError(
                "provider_not_certified", "no exact Provider certification exists"
            ) from exc
        self._validate_private_directory(directory)
        records = tuple(
            self._read_record(path) for path in sorted(directory.glob("*.json"))
        )
        if not records:
            raise ProviderCertificationError(
                "provider_not_certified", "no exact Provider certification exists"
            )
        key = records[0][0].key
        if key.digest != digest or any(record.key != key for record, _ in records):
            raise ProviderCertificationError(
                "provider_certification_corrupt",
                "certification records do not match their key directory",
            )
        return self.select(key, now=now)

    def doctor(
        self,
        key: ProviderCertificationKey,
        *,
        now: datetime,
    ) -> dict[str, object]:
        current = _utc(now, field="doctor time")
        records = self._records_for_key(key)
        latest = (
            max(records, key=lambda item: (item[0].ended_at, str(item[1])))[0]
            if records
            else None
        )
        try:
            selected = self.select(key, now=current)
        except ProviderCertificationError as exc:
            status = "not_ready"
            reason_code: str | None = exc.reason_code
            age = (
                max(0, int((current - latest.ended_at).total_seconds()))
                if latest is not None
                else None
            )
        else:
            status = "ready"
            reason_code = None
            age = int(selected.age.total_seconds())
        mismatch_fields: list[str] = []
        if latest is None:
            all_records = self._all_records()
            if all_records:
                expected = key.to_record()

                def differences(
                    item: tuple[ProviderCertificationRecord, Sha256Digest]
                ) -> tuple[str, ...]:
                    observed = item[0].key.to_record()
                    return tuple(
                        field
                        for field in sorted(expected)
                        if field != "schema" and expected[field] != observed[field]
                    )

                nearest = min(
                    all_records,
                    key=lambda item: (
                        len(differences(item)),
                        tuple(differences(item)),
                        -item[0].ended_at.timestamp(),
                        str(item[1]),
                    ),
                )
                mismatch_fields = list(differences(nearest))
        return {
            "schema": PROVIDER_DOCTOR_VERSION,
            "status": status,
            "reason_code": reason_code,
            "key_digest": str(key.digest),
            "latest_outcome": latest.outcome if latest is not None else None,
            "age_seconds": age,
            "mismatch_fields": mismatch_fields,
        }

    def _records_for_key(
        self, key: ProviderCertificationKey
    ) -> tuple[tuple[ProviderCertificationRecord, Sha256Digest], ...]:
        records_root = self._read_hierarchy()
        if records_root is None:
            return ()
        directory = records_root / key.digest.hexadecimal
        try:
            directory.lstat()
        except FileNotFoundError:
            return ()
        self._validate_private_directory(directory)
        records = [self._read_record(path) for path in sorted(directory.glob("*.json"))]
        for record, _ in records:
            if record.key != key:
                raise ProviderCertificationError(
                    "provider_certification_corrupt",
                    "certification record is stored under another key",
                )
        return tuple(records)

    def _all_records(
        self,
    ) -> tuple[tuple[ProviderCertificationRecord, Sha256Digest], ...]:
        directory = self._read_hierarchy()
        if directory is None:
            return ()
        records: list[tuple[ProviderCertificationRecord, Sha256Digest]] = []
        for path in sorted(directory.glob("*/*.json")):
            self._validate_private_directory(path.parent)
            record, digest = self._read_record(path)
            if path.parent.name != record.key.digest.hexadecimal:
                raise ProviderCertificationError(
                    "provider_certification_corrupt",
                    "certification record is stored under another key",
                )
            records.append((record, digest))
        return tuple(records)

    @staticmethod
    def _read_record(
        path: Path,
    ) -> tuple[ProviderCertificationRecord, Sha256Digest]:
        try:
            payload = ProviderCertificationStore._read_private_record(path)
            expected_digest = path.stem.rsplit("-", 1)[1]
        except (OSError, IndexError) as exc:
            raise ProviderCertificationError(
                "provider_certification_corrupt",
                "certification record cannot be read",
            ) from exc
        digest = Sha256Digest.from_bytes(payload)
        if digest.hexadecimal != expected_digest:
            raise ProviderCertificationError(
                "provider_certification_corrupt",
                "certification record digest differs from its identity",
            )
        try:
            raw = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderCertificationError(
                "provider_certification_corrupt",
                "certification record is not canonical JSON",
            ) from exc
        if canonical_json_bytes(raw) != payload:
            raise ProviderCertificationError(
                "provider_certification_corrupt",
                "certification record is not canonical JSON",
            )
        return ProviderCertificationRecord.from_record(raw), digest
