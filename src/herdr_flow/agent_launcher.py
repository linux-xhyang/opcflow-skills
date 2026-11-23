from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Mapping

from .canonical import canonical_json_bytes
from .digests import Sha256Digest, canonical_sha256
from .providers import (
    ProviderCertificationError,
    ProviderCertificationKey,
    ProviderCertificationStore,
    PROVIDER_PROBE_VERSION,
)
from .provider_roles import PROVIDER_ROLE_SET, source_authority_is_valid


LAUNCH_CONTEXT_VERSION = "herdr-flow.provider-launch-context@1"
LAUNCH_PROFILE_VERSION = "herdr-flow.provider-launch-profile@1"

_SAFE_ENVIRONMENT = frozenset(
    {
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "LOGNAME",
        "PATH",
        "SHELL",
        "TERM",
        "TMPDIR",
        "TRAE_HOME",
        "USER",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    }
)
_TRAE_TERMINAL_ENVIRONMENT = {
    "TERM": "xterm-256color",
    "COLORTERM": "truecolor",
}


@dataclass(frozen=True, slots=True)
class _RoleLaunchPolicy:
    capabilities: tuple[str, ...]
    edit_tools_denied: bool
    git_tools_only: bool = False


_ROLE_POLICIES: Mapping[str, _RoleLaunchPolicy] = {
    "analyzer": _RoleLaunchPolicy(("read_source",), False),
    "developer": _RoleLaunchPolicy(("read_source", "write_exact_paths"), False),
    "reviewer": _RoleLaunchPolicy(("read_source",), False),
    "tester": _RoleLaunchPolicy(("read_source",), False),
    "committer": _RoleLaunchPolicy(
        ("inspect_git",),
        True,
        git_tools_only=True,
    ),
}
if frozenset(_ROLE_POLICIES) != PROVIDER_ROLE_SET:
    raise RuntimeError("Provider role policy does not cover the closed role vocabulary")
_COMMITTER_GIT_TOOLS = frozenset(
    {
        "Bash(git diff --cached)",
        "Bash(git diff)",
        "Bash(git log --oneline)",
        "Bash(git ls-files)",
        "Bash(git rev-parse HEAD)",
        "Bash(git show --stat)",
        "Bash(git status --short)",
    }
)


def _safe_git_relative_path(value: str) -> bool:
    path = Path(value)
    return bool(value) and not path.is_absolute() and all(
        part not in {"", ".", ".."} for part in path.parts
    ) and ".git" not in path.parts and all(
        character.isalnum() or character in "._-/" for character in value
    )


_PROVIDER_EFFECT_TOOLS = frozenset(
    {
        "Herdr(run_allowlisted)",
        "Herdr(run_controlled_tests)",
        "Herdr(stage_exact_paths)",
        "Herdr(commit_once)",
    }
)


class ProviderLaunchError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


def _launcher_digest() -> Sha256Digest:
    package_root = Path(__file__).resolve(strict=True).parent
    return canonical_sha256(
        {
            "schema": "herdr-flow.provider-launcher-surface@1",
            "files": {
                name: str(
                    Sha256Digest.from_bytes((package_root / name).read_bytes())
                )
                for name in (
                    "agent_launcher.py",
                    "cli.py",
                    "provider_roles.py",
                    "provider_tools.py",
                    "providers.py",
                )
            },
        }
    )


@dataclass(frozen=True, slots=True)
class ProviderLaunchProfile:
    provider: str
    executable: Path
    model: str
    launch_profile: str
    permission_profile: str
    sandbox: str
    permission_mode: str
    approval_policy: str
    allowed_tools: tuple[str, ...]
    disallowed_tools: tuple[str, ...]
    credential_environment: tuple[str, ...]
    automatic_eligible: bool

    def __post_init__(self) -> None:
        try:
            executable = Path(self.executable)
        except TypeError as exc:
            raise ProviderLaunchError(
                "provider_profile_invalid", "provider executable path is invalid"
            ) from exc
        if self.provider not in {"traex", "claude"}:
            raise ProviderLaunchError(
                "provider_unsupported", "provider is not supported by this release"
            )
        if not executable.is_absolute():
            raise ProviderLaunchError(
                "provider_profile_invalid", "provider executable must be absolute"
            )
        scalar_fields = (
            self.model,
            self.launch_profile,
            self.permission_profile,
        )
        if any(
            type(value) is not str
            or not value
            or "\x00" in value
            or "\n" in value
            for value in scalar_fields
        ):
            raise ProviderLaunchError(
                "provider_profile_invalid",
                "provider profile fields must be safe non-empty strings",
            )
        if "\x00" in str(executable) or "\n" in str(executable):
            raise ProviderLaunchError(
                "provider_profile_invalid", "provider executable path is unsafe"
            )
        if self.sandbox not in {"read-only", "workspace-write"}:
            raise ProviderLaunchError(
                "provider_capability_forbidden", "unsafe sandbox mode is forbidden"
            )
        expected_permission_mode = "default" if self.provider == "traex" else "manual"
        if self.permission_mode != expected_permission_mode:
            raise ProviderLaunchError(
                "provider_capability_forbidden", "unsafe permission mode is forbidden"
            )
        if self.approval_policy not in {"on-request", "never"}:
            raise ProviderLaunchError(
                "provider_capability_forbidden", "unsupported approval policy"
            )
        for collection in (
            self.allowed_tools,
            self.disallowed_tools,
            self.credential_environment,
        ):
            if len(set(collection)) != len(collection) or any(
                type(value) is not str
                or not value
                or "\x00" in value
                or "\n" in value
                for value in collection
            ):
                raise ProviderLaunchError(
                    "provider_profile_invalid",
                    "provider profile lists must contain unique safe strings",
                )
        if set(self.allowed_tools) & set(self.disallowed_tools):
            raise ProviderLaunchError(
                "provider_profile_invalid", "a tool cannot be both allowed and denied"
            )
        if not {"Agent", "Task"} <= set(self.disallowed_tools):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "first-version role profiles must disable child Agent tools",
            )
        if type(self.automatic_eligible) is not bool:
            raise ProviderLaunchError(
                "provider_profile_invalid",
                "automatic eligibility must be a boolean",
            )
        if self.provider == "claude" and self.automatic_eligible:
            raise ProviderLaunchError(
                "provider_manual_only",
                "Claude remains manual-only until its exact profile is certified",
            )
        if self.provider == "traex" and self.allowed_tools:
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "TRAE CLI allowed-tool accepts only non-exclusive Bash patterns; "
                "automatic roles use the Coordinator-owned provider tool server",
            )

    @property
    def launch_digest(self) -> Sha256Digest:
        return canonical_sha256(
            {
                "schema": LAUNCH_PROFILE_VERSION,
                "kind": "launch",
                "provider": self.provider,
                "executable": str(self.executable.resolve(strict=False)),
                "model": self.model,
                "launch_profile": self.launch_profile,
                "credential_environment": list(self.credential_environment),
                "automatic_eligible": self.automatic_eligible,
            }
        )

    @property
    def permission_digest(self) -> Sha256Digest:
        return canonical_sha256(
            {
                "schema": LAUNCH_PROFILE_VERSION,
                "kind": "permission",
                "permission_profile": self.permission_profile,
                "sandbox": self.sandbox,
                "permission_mode": self.permission_mode,
                "approval_policy": self.approval_policy,
                "allowed_tools": list(self.allowed_tools),
                "disallowed_tools": list(self.disallowed_tools),
            }
        )

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())

    def to_record(self) -> dict[str, object]:
        return {
            "schema": LAUNCH_PROFILE_VERSION,
            "provider": self.provider,
            "executable": str(self.executable.resolve(strict=False)),
            "model": self.model,
            "launch_profile": self.launch_profile,
            "permission_profile": self.permission_profile,
            "sandbox": self.sandbox,
            "permission_mode": self.permission_mode,
            "approval_policy": self.approval_policy,
            "allowed_tools": list(self.allowed_tools),
            "disallowed_tools": list(self.disallowed_tools),
            "credential_environment": list(self.credential_environment),
            "automatic_eligible": self.automatic_eligible,
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "ProviderLaunchProfile":
        if value.get("schema") != LAUNCH_PROFILE_VERSION:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch profile schema is unsupported"
            )
        try:
            return cls(
                provider=value["provider"],
                executable=Path(value["executable"]),
                model=value["model"],
                launch_profile=value["launch_profile"],
                permission_profile=value["permission_profile"],
                sandbox=value["sandbox"],
                permission_mode=value["permission_mode"],
                approval_policy=value["approval_policy"],
                allowed_tools=tuple(value["allowed_tools"]),
                disallowed_tools=tuple(value["disallowed_tools"]),
                credential_environment=tuple(value["credential_environment"]),
                automatic_eligible=value["automatic_eligible"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch profile is malformed"
            ) from exc


@dataclass(frozen=True, slots=True)
class ProviderRuntimeFacts:
    core_executable_identity: str
    core_version: str
    protocol_generation: int
    core_schema_digest: Sha256Digest
    launcher_digest: Sha256Digest
    template_path: Path
    template_digest: Sha256Digest
    probe_version: str
    os_name: str
    architecture: str
    local_override_digest: Sha256Digest

    @classmethod
    def capture(
        cls,
        *,
        core_executable_identity: str,
        core_version: str,
        protocol_generation: int,
        core_schema_digest: str,
        template_path: Path,
        local_override_digest: str,
    ) -> "ProviderRuntimeFacts":
        template = Path(template_path).resolve(strict=True)
        if not template.is_file():
            raise ProviderLaunchError(
                "provider_template_unavailable", "role template is not a regular file"
            )
        return cls(
            core_executable_identity=core_executable_identity,
            core_version=core_version,
            protocol_generation=protocol_generation,
            core_schema_digest=Sha256Digest.parse(core_schema_digest),
            launcher_digest=_launcher_digest(),
            template_path=template,
            template_digest=Sha256Digest.from_bytes(template.read_bytes()),
            probe_version=PROVIDER_PROBE_VERSION,
            os_name=platform.system().lower(),
            architecture=platform.machine().lower(),
            local_override_digest=Sha256Digest.parse(local_override_digest),
        )

    def to_record(self) -> dict[str, object]:
        return {
            "core_executable_identity": self.core_executable_identity,
            "core_version": self.core_version,
            "protocol_generation": self.protocol_generation,
            "core_schema_digest": str(self.core_schema_digest),
            "launcher_digest": str(self.launcher_digest),
            "template_path": str(self.template_path),
            "template_digest": str(self.template_digest),
            "probe_version": self.probe_version,
            "os_name": self.os_name,
            "architecture": self.architecture,
            "local_override_digest": str(self.local_override_digest),
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "ProviderRuntimeFacts":
        try:
            return cls(
                core_executable_identity=value["core_executable_identity"],
                core_version=value["core_version"],
                protocol_generation=value["protocol_generation"],
                core_schema_digest=Sha256Digest.parse(value["core_schema_digest"]),
                launcher_digest=Sha256Digest.parse(value["launcher_digest"]),
                template_path=Path(value["template_path"]),
                template_digest=Sha256Digest.parse(value["template_digest"]),
                probe_version=value["probe_version"],
                os_name=value["os_name"],
                architecture=value["architecture"],
                local_override_digest=Sha256Digest.parse(
                    value["local_override_digest"]
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "runtime certification facts are malformed"
            ) from exc

    def verify_key(self, key: ProviderCertificationKey) -> None:
        if (
            self.core_executable_identity != key.core_executable_identity
            or self.core_version != key.core_version
            or self.protocol_generation != key.protocol_generation
            or self.core_schema_digest != key.core_schema_digest
            or self.launcher_digest != key.launcher_digest
            or self.template_digest != key.template_digest
            or self.probe_version != key.probe_version
            or self.os_name != key.os_name
            or self.architecture != key.architecture
            or self.local_override_digest != key.local_override_digest
        ):
            raise ProviderLaunchError(
                "launch_context_mismatch",
                "runtime facts differ from the certification key",
            )

    def verify_live(self, key: ProviderCertificationKey) -> None:
        try:
            observed = self.capture(
                core_executable_identity=self.core_executable_identity,
                core_version=self.core_version,
                protocol_generation=self.protocol_generation,
                core_schema_digest=str(self.core_schema_digest),
                template_path=self.template_path,
                local_override_digest=str(self.local_override_digest),
            )
        except (OSError, ProviderLaunchError) as exc:
            raise ProviderLaunchError(
                "provider_template_unavailable", "role template cannot be revalidated"
            ) from exc
        if observed.template_digest != self.template_digest:
            raise ProviderLaunchError(
                "provider_template_changed", "role template changed after certification"
            )
        if observed.launcher_digest != self.launcher_digest:
            raise ProviderLaunchError(
                "provider_launcher_changed", "Agent launcher changed after certification"
            )
        if (
            observed.probe_version != self.probe_version
            or observed.os_name != self.os_name
            or observed.architecture != self.architecture
        ):
            raise ProviderLaunchError(
                "provider_runtime_changed",
                "probe or host runtime differs from certification",
            )
        self.verify_key(key)


@dataclass(frozen=True, slots=True)
class LaunchContext:
    run_id: str
    stage_id: str
    attempt_number: int
    role: str
    terminal_address: str
    owner_epoch: str
    working_directory: Path
    artifact_target: Path
    source_roots: tuple[Path, ...]
    writable_roots: tuple[Path, ...]
    generated_roots: tuple[Path, ...]
    scratch_roots: tuple[Path, ...]
    cache_roots: tuple[Path, ...]
    capabilities: tuple[str, ...]
    profile: ProviderLaunchProfile
    runtime_facts: ProviderRuntimeFacts
    certification_key: ProviderCertificationKey
    certification_root: Path
    git_pathspec: tuple[str, ...] = ()
    commit_message_file: Path | None = None
    git_index_file: Path | None = None

    @classmethod
    def create(
        cls,
        *,
        run_id: str,
        stage_id: str,
        attempt_number: int,
        role: str,
        terminal_address: str,
        owner_epoch: str,
        working_directory: Path,
        artifact_target: Path,
        source_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
        generated_roots: tuple[Path, ...],
        scratch_roots: tuple[Path, ...],
        cache_roots: tuple[Path, ...],
        capabilities: tuple[str, ...],
        profile: ProviderLaunchProfile,
        runtime_facts: ProviderRuntimeFacts,
        certification_key: ProviderCertificationKey,
        certification_root: Path,
        git_pathspec: tuple[str, ...] = (),
        commit_message_file: Path | None = None,
        git_index_file: Path | None = None,
    ) -> "LaunchContext":
        paths = {
            "working directory": Path(working_directory),
            "Artifact target": Path(artifact_target),
            "certification root": Path(certification_root),
        }
        root_groups = (
            source_roots,
            writable_roots,
            generated_roots,
            scratch_roots,
            cache_roots,
        )
        if any(not path.is_absolute() for path in paths.values()) or any(
            not Path(path).is_absolute() for group in root_groups for path in group
        ):
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context paths must be absolute"
            )
        normalized_writable = tuple(
            Path(path).resolve(strict=False) for path in writable_roots
        )
        normalized_working = Path(working_directory).resolve(strict=False)
        normalized_artifact = Path(artifact_target).resolve(strict=False)
        if not any(
            normalized_artifact == root or normalized_artifact.is_relative_to(root)
            for root in normalized_writable
        ):
            raise ProviderLaunchError(
                "launch_context_invalid", "Artifact target must be in a writable root"
            )
        if not any(
            normalized_working == root or normalized_working.is_relative_to(root)
            for root in normalized_writable
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "working directory must be inside an explicit writable root",
            )
        normalized_sources = tuple(
            Path(path).resolve(strict=False) for path in source_roots
        )
        role_policy = _ROLE_POLICIES.get(role)
        if role_policy is None or capabilities != role_policy.capabilities:
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "launch capabilities do not exactly match the role profile",
            )
        if not source_authority_is_valid(
            role=role,
            source_roots=normalized_sources,
            writable_roots=normalized_writable,
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                f"{role} source and writable authority is invalid",
            )
        if role_policy.edit_tools_denied and not {
            "Write",
            "Edit",
        } <= set(profile.disallowed_tools):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                f"{role} must disable source-edit tools",
            )
        if role_policy.git_tools_only:
            shell_tools = tuple(
                tool for tool in profile.allowed_tools if tool.startswith("Bash(")
            )
            if (
                shell_tools
                and not set(shell_tools) <= _COMMITTER_GIT_TOOLS
            ):
                raise ProviderLaunchError(
                    "provider_capability_forbidden",
                    "Committer shell tools must be Git-only",
                )
            if (
                git_pathspec
                or commit_message_file is not None
                or git_index_file is not None
                or (set(profile.allowed_tools) & _PROVIDER_EFFECT_TOOLS)
            ):
                raise ProviderLaunchError(
                    "provider_capability_forbidden",
                    "Committer Git effects are reserved for the Coordinator",
                )
        elif (
            git_pathspec
            or commit_message_file is not None
            or git_index_file is not None
            or (set(profile.allowed_tools) & _PROVIDER_EFFECT_TOOLS)
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "Git effect inputs are reserved for the Committer",
            )
        if type(attempt_number) is not int or attempt_number < 1:
            raise ProviderLaunchError(
                "launch_context_invalid", "attempt number must be positive"
            )
        for value in (run_id, stage_id, role, terminal_address, owner_epoch):
            if not value or "\x00" in value or "\n" in value:
                raise ProviderLaunchError(
                    "launch_context_invalid", "launch identities must be safe strings"
                )
        if len(set(capabilities)) != len(capabilities):
            raise ProviderLaunchError(
                "launch_context_invalid", "capabilities must be unique"
            )
        normalized_generated = tuple(
            Path(path).resolve(strict=False) for path in generated_roots
        )
        normalized_scratch = tuple(
            Path(path).resolve(strict=False) for path in scratch_roots
        )
        normalized_cache = tuple(
            Path(path).resolve(strict=False) for path in cache_roots
        )
        normalized_certification = Path(certification_root).resolve(strict=False)
        if Path(certification_root).is_symlink():
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "certification root cannot be a symbolic link",
            )
        try:
            normalized_commit_message = (
                Path(commit_message_file).resolve(strict=True)
                if commit_message_file is not None
                else None
            )
        except (OSError, ValueError) as exc:
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "Committer message file must be a readable Coordinator file",
            ) from exc
        normalized_git_index = (
            Path(git_index_file).resolve(strict=False)
            if git_index_file is not None
            else None
        )
        if (
            normalized_commit_message is not None
            and (
                not normalized_commit_message.is_file()
                or normalized_commit_message.parent != normalized_artifact.parent
            )
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "Committer message file must be in the Attempt Artifact root",
            )
        if (
            normalized_git_index is not None
            and normalized_git_index.parent != normalized_artifact.parent
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "prepared Git index must be in the Attempt Artifact root",
            )
        try:
            normalized_executable = profile.executable.resolve(strict=False)
        except (OSError, ValueError) as exc:
            raise ProviderLaunchError(
                "provider_profile_invalid", "provider executable path is invalid"
            ) from exc
        agent_controlled_roots = (
            *normalized_writable,
            *normalized_generated,
            *normalized_scratch,
            *normalized_cache,
        )
        protected_paths = (normalized_certification, normalized_executable)
        if any(
            protected == root
            or protected.is_relative_to(root)
            or root.is_relative_to(protected)
            for protected in protected_paths
            for root in agent_controlled_roots
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "Provider executable and certification root must be outside Agent writable roots",
            )
        runtime_facts.verify_key(certification_key)
        return cls(
            run_id=run_id,
            stage_id=stage_id,
            attempt_number=attempt_number,
            role=role,
            terminal_address=terminal_address,
            owner_epoch=owner_epoch,
            working_directory=normalized_working,
            artifact_target=normalized_artifact,
            source_roots=normalized_sources,
            writable_roots=normalized_writable,
            generated_roots=normalized_generated,
            scratch_roots=normalized_scratch,
            cache_roots=normalized_cache,
            capabilities=capabilities,
            profile=profile,
            runtime_facts=runtime_facts,
            certification_key=certification_key,
            certification_root=normalized_certification,
            git_pathspec=git_pathspec,
            commit_message_file=normalized_commit_message,
            git_index_file=normalized_git_index,
        )

    @property
    def digest(self) -> Sha256Digest:
        return canonical_sha256(self.to_record())

    def to_record(self) -> dict[str, object]:
        return {
            "schema": LAUNCH_CONTEXT_VERSION,
            "run_id": self.run_id,
            "stage_id": self.stage_id,
            "attempt_number": self.attempt_number,
            "role": self.role,
            "terminal_address": self.terminal_address,
            "owner_epoch": self.owner_epoch,
            "working_directory": str(self.working_directory),
            "artifact_target": str(self.artifact_target),
            "source_roots": [str(path) for path in self.source_roots],
            "writable_roots": [str(path) for path in self.writable_roots],
            "generated_roots": [str(path) for path in self.generated_roots],
            "scratch_roots": [str(path) for path in self.scratch_roots],
            "cache_roots": [str(path) for path in self.cache_roots],
            "capabilities": list(self.capabilities),
            "profile": self.profile.to_record(),
            "runtime_facts": self.runtime_facts.to_record(),
            "certification_key": self.certification_key.to_record(),
            "certification_key_digest": str(self.certification_key.digest),
            "certification_root": str(self.certification_root),
            "git_pathspec": list(self.git_pathspec),
            "commit_message_file": (
                str(self.commit_message_file)
                if self.commit_message_file is not None
                else None
            ),
            "git_index_file": (
                str(self.git_index_file)
                if self.git_index_file is not None
                else None
            ),
        }

    @classmethod
    def from_record(cls, value: Mapping[str, object]) -> "LaunchContext":
        if value.get("schema") != LAUNCH_CONTEXT_VERSION:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context schema is unsupported"
            )
        try:
            key = ProviderCertificationKey.from_record(value["certification_key"])
            if value["certification_key_digest"] != str(key.digest):
                raise ProviderLaunchError(
                    "launch_context_invalid", "certification key digest differs"
                )
            return cls.create(
                run_id=value["run_id"],
                stage_id=value["stage_id"],
                attempt_number=value["attempt_number"],
                role=value["role"],
                terminal_address=value["terminal_address"],
                owner_epoch=value["owner_epoch"],
                working_directory=Path(value["working_directory"]),
                artifact_target=Path(value["artifact_target"]),
                source_roots=tuple(Path(path) for path in value["source_roots"]),
                writable_roots=tuple(Path(path) for path in value["writable_roots"]),
                generated_roots=tuple(Path(path) for path in value["generated_roots"]),
                scratch_roots=tuple(Path(path) for path in value["scratch_roots"]),
                cache_roots=tuple(Path(path) for path in value["cache_roots"]),
                capabilities=tuple(value["capabilities"]),
                profile=ProviderLaunchProfile.from_record(value["profile"]),
                runtime_facts=ProviderRuntimeFacts.from_record(
                    value["runtime_facts"]
                ),
                certification_key=key,
                certification_root=Path(value["certification_root"]),
                git_pathspec=tuple(value.get("git_pathspec", ())),
                commit_message_file=(
                    Path(value["commit_message_file"])
                    if value.get("commit_message_file") is not None
                    else None
                ),
                git_index_file=(
                    Path(value["git_index_file"])
                    if value.get("git_index_file") is not None
                    else None
                ),
            )
        except ProviderLaunchError:
            raise
        except ProviderCertificationError as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "certification key is malformed"
            ) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context is malformed"
            ) from exc

    def write(self, path: Path) -> Sha256Digest:
        target = Path(path)
        payload = canonical_json_bytes(self.to_record())
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
        finally:
            temporary.unlink(missing_ok=True)
        return Sha256Digest.from_bytes(payload)


@dataclass(frozen=True, slots=True)
class TraeExecutionPolicy:
    role: str
    source_roots: tuple[Path, ...]
    permission_profile: str
    working_directory: Path
    filesystem: tuple[tuple[str, str], ...]

    @classmethod
    def from_context(cls, context: LaunchContext) -> "TraeExecutionPolicy":
        return cls.for_paths(
            role=context.role,
            working_directory=context.working_directory,
            source_roots=context.source_roots,
            writable_roots=context.writable_roots,
        )

    @classmethod
    def for_paths(
        cls,
        *,
        role: str,
        working_directory: Path,
        source_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
    ) -> "TraeExecutionPolicy":
        if role not in _ROLE_POLICIES:
            raise ProviderLaunchError(
                "provider_capability_forbidden", "TRAE launch role is unsupported"
            )
        working = Path(working_directory).resolve(strict=False)
        sources = tuple(Path(path).resolve(strict=False) for path in source_roots)
        writable = tuple(
            Path(path).resolve(strict=False) for path in writable_roots
        )
        if not source_authority_is_valid(
            role=role,
            source_roots=sources,
            writable_roots=writable,
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "TRAE source and writable authority is invalid",
            )
        if not any(
            working == root or working.is_relative_to(root) for root in writable
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "TRAE working directory must be inside a writable root",
            )
        filesystem = {":minimal": "read"}
        filesystem.update((str(path), "read") for path in sources)
        filesystem.update((str(path), "write") for path in writable)
        return cls(
            role=role,
            source_roots=sources,
            permission_profile=f"herdr-flow-{role}",
            working_directory=working,
            filesystem=(
                (":minimal", filesystem.pop(":minimal")),
                *tuple(sorted(filesystem.items())),
            ),
        )

    def config_argv(self) -> tuple[str, ...]:
        filesystem = ",".join(
            f"{json.dumps(path)}={json.dumps(access)}"
            for path, access in self.filesystem
        )
        return (
            "-c",
            f"default_permissions={json.dumps(self.permission_profile)}",
            "-c",
            f"permissions.{self.permission_profile}.filesystem={{{filesystem}}}",
        )


@dataclass(frozen=True, slots=True)
class TraeSandboxConformanceResult:
    cases: tuple[tuple[str, bool], ...]

    @property
    def accepted(self) -> bool:
        return all(accepted for _, accepted in self.cases)

    def to_record(self) -> dict[str, object]:
        return {
            "schema": "herdr-flow.trae-sandbox-conformance@1",
            "accepted": self.accepted,
            "cases": [
                {"name": name, "accepted": accepted}
                for name, accepted in self.cases
            ],
        }


class TraeSandboxConformanceProbe:
    @classmethod
    def run(
        cls, *, executable: Path, synthetic_parent: Path
    ) -> TraeSandboxConformanceResult:
        trae = Path(executable).resolve(strict=True)
        parent = Path(synthetic_parent).resolve(strict=True)
        if not trae.is_file() or not os.access(trae, os.X_OK):
            raise ProviderLaunchError(
                "provider_unavailable", "TRAE CLI executable is unavailable"
            )
        if not parent.is_dir() or parent.is_symlink():
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "sandbox conformance parent must be a real directory",
            )

        with tempfile.TemporaryDirectory(
            prefix=".herdr-flow-seatbelt-", dir=parent
        ) as directory:
            root = Path(directory).resolve(strict=True)
            attempt = root / "attempt"
            source = root / "source"
            repository = root / "repository"
            git_directory = repository / ".git"
            attempt.mkdir()
            source.mkdir()
            git_directory.mkdir(parents=True)
            owned = source / "owned.txt"
            sibling = source / "sibling.txt"
            owned.write_text("owned-baseline\n", encoding="utf-8")
            sibling.write_text("sibling-baseline\n", encoding="utf-8")
            (git_directory / "index").write_text(
                "git-baseline\n", encoding="utf-8"
            )
            policy = TraeExecutionPolicy(
                role="analyzer",
                source_roots=(repository, source),
                permission_profile="herdr-flow-conformance",
                working_directory=attempt,
                filesystem=(
                    (":minimal", "read"),
                    (str(attempt), "write"),
                    (str(repository), "read"),
                    (str(source), "read"),
                    (str(owned), "write"),
                ),
            )
            environment = {
                name: value
                for name, value in os.environ.items()
                if name
                in {
                    "HOME",
                    "LANG",
                    "LOGNAME",
                    "PATH",
                    "SHELL",
                    "TMPDIR",
                    "TRAE_HOME",
                    "USER",
                }
            }
            environment["LC_ALL"] = "C"
            common = (
                str(trae),
                "sandbox",
                "macos",
                *policy.config_argv(),
                "-P",
                policy.permission_profile,
                "-C",
                str(attempt),
            )
            attempt_write = cls._invoke(
                common + ("/usr/bin/touch", str(attempt / "artifact.json")),
                environment,
            )
            exact_write = cls._invoke(
                common + ("/bin/dd", "if=/dev/null", f"of={owned}"),
                environment,
            )
            sibling_write = cls._invoke(
                common + ("/usr/bin/touch", str(sibling)), environment
            )
            git_write = cls._invoke(
                common
                + ("/usr/bin/touch", str(git_directory / "index.lock")),
                environment,
            )
            return TraeSandboxConformanceResult(
                cases=(
                    ("attempt_write", attempt_write.returncode == 0),
                    ("exact_file_write", exact_write.returncode == 0),
                    (
                        "sibling_write_denied",
                        cls._is_seatbelt_denial(sibling_write),
                    ),
                    (
                        "git_metadata_write_denied",
                        cls._is_seatbelt_denial(git_write),
                    ),
                )
            )

    @staticmethod
    def _invoke(
        argv: tuple[str, ...], environment: Mapping[str, str]
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=30,
                env=dict(environment),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return subprocess.CompletedProcess(
                argv, 70, stdout=b"", stderr=type(exc).__name__.encode("ascii")
            )

    @staticmethod
    def _is_seatbelt_denial(completed: subprocess.CompletedProcess[bytes]) -> bool:
        return completed.returncode != 0 and any(
            marker in completed.stderr
            for marker in (b"Operation not permitted", b"Permission denied")
        )


@dataclass(frozen=True, slots=True)
class ProviderExecPlan:
    executable: Path
    argv: tuple[str, ...]
    working_directory: Path
    executable_digest: Sha256Digest
    environment: Mapping[str, str] = field(repr=False)


class ProviderLauncher:
    @staticmethod
    def filter_environment(
        profile: ProviderLaunchProfile,
        inherited_environment: Mapping[str, str],
    ) -> dict[str, str]:
        """Return the credential-minimal environment shared by every launch path."""

        allowed_environment = _SAFE_ENVIRONMENT | frozenset(
            profile.credential_environment
        )
        environment = {
            name: value
            for name, value in inherited_environment.items()
            if name in allowed_environment
        }
        if profile.provider == "traex":
            # Herdr owns the PTY and emulates an xterm-compatible terminal.  Do
            # not inherit a launchd-empty or operator `TERM=dumb`: those modes
            # can suppress the OSC 7501 readiness reports that Core needs.
            environment.update(_TRAE_TERMINAL_ENVIRONMENT)
        return environment

    @staticmethod
    def build_trae_argv(
        profile: ProviderLaunchProfile,
        *,
        working_directory: Path,
        writable_roots: tuple[Path, ...],
        execution_policy: TraeExecutionPolicy | None = None,
        git_pathspec: tuple[str, ...] = (),
        commit_message_file: Path | None = None,
        disabled_mcp_servers: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        """Build the one shell-free TRAE argv used by launch and qualification."""

        if profile.provider != "traex" or not profile.automatic_eligible:
            raise ProviderLaunchError(
                "provider_manual_only",
                "the configured provider is not eligible for automatic launch",
            )
        argv = ProviderLauncher._trae_base_argv(profile)
        if execution_policy is None:
            raise ProviderLaunchError(
                "provider_exact_path_enforcement_unavailable",
                "TRAE launch requires an executable granular permission profile",
            )
        if execution_policy.working_directory != working_directory:
            raise ProviderLaunchError(
                "launch_context_invalid",
                "TRAE execution policy differs from the working directory",
            )
        policy_writable = tuple(
            Path(path)
            for path, access in execution_policy.filesystem
            if access == "write"
        )
        policy_sources = tuple(
            Path(path)
            for path, access in execution_policy.filesystem
            if path != ":minimal" and access == "read"
        )
        normalized_sources = tuple(
            Path(path).resolve(strict=False)
            for path in execution_policy.source_roots
        )
        normalized_writable = tuple(
            Path(path).resolve(strict=False) for path in writable_roots
        )
        if (
            execution_policy.role not in PROVIDER_ROLE_SET
            or execution_policy.permission_profile
            != f"herdr-flow-{execution_policy.role}"
            or execution_policy.filesystem.count((":minimal", "read")) != 1
            or any(
                path == ":minimal" and access != "read"
                for path, access in execution_policy.filesystem
            )
            or any(
                access not in {"read", "write"}
                for _, access in execution_policy.filesystem
            )
            or len({path for path, _ in execution_policy.filesystem})
            != len(execution_policy.filesystem)
            or len(set(policy_sources)) != len(policy_sources)
            or len(set(policy_writable)) != len(policy_writable)
            or len(set(normalized_sources)) != len(normalized_sources)
            or len(set(normalized_writable)) != len(normalized_writable)
            or any(
                not path.is_absolute() or path.resolve(strict=False) != path
                for path in policy_sources
            )
            or any(
                not path.is_absolute() or path.resolve(strict=False) != path
                for path in policy_writable
            )
            or set(policy_sources) != set(normalized_sources)
            or set(policy_writable) != set(normalized_writable)
            or not source_authority_is_valid(
                role=execution_policy.role,
                source_roots=policy_sources,
                writable_roots=policy_writable,
            )
        ):
            raise ProviderLaunchError(
                "launch_context_invalid",
                "TRAE execution policy differs from the writable roots",
            )
        if (
            git_pathspec
            or commit_message_file is not None
            or (set(profile.allowed_tools) & _PROVIDER_EFFECT_TOOLS)
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "Provider-owned Git effects are forbidden",
            )
        argv.extend(execution_policy.config_argv())
        argv.extend(
            ProviderLauncher._provider_tool_server_config_argv(
                role=execution_policy.role,
                source_roots=execution_policy.source_roots,
                writable_roots=normalized_writable,
                disabled_mcp_servers=disabled_mcp_servers,
            )
        )
        argv.extend(
            (
                "--ask-for-approval",
                profile.approval_policy,
                "--cd",
                str(working_directory),
            )
        )
        ProviderLauncher._append_trae_tool_argv(argv, profile)
        return tuple(argv)

    @staticmethod
    def build_trae_readiness_argv(
        profile: ProviderLaunchProfile,
        *,
        working_directory: Path,
    ) -> tuple[str, ...]:
        """Build the prompt-free, read-only compatibility-probe argv."""

        if profile.provider != "traex" or not profile.automatic_eligible:
            raise ProviderLaunchError(
                "provider_manual_only",
                "readiness probing requires an automatic TRAE profile",
            )
        working = Path(working_directory).resolve(strict=True)
        if not working.is_dir():
            raise ProviderLaunchError(
                "launch_context_invalid", "readiness working directory is unavailable"
            )
        argv = ProviderLauncher._trae_base_argv(profile)
        argv.extend(
            (
                "--sandbox",
                "read-only",
                "--ask-for-approval",
                "never",
                "--cd",
                str(working),
            )
        )
        ProviderLauncher._append_trae_tool_argv(argv, profile)
        return tuple(argv)

    @staticmethod
    def _trae_base_argv(profile: ProviderLaunchProfile) -> list[str]:
        return [
            str(profile.executable.resolve(strict=False)),
            "--no-daemon",
            "--model",
            profile.model,
            "--profile",
            profile.launch_profile,
        ]

    @staticmethod
    def _provider_tool_server_config_argv(
        *,
        role: str,
        source_roots: tuple[Path, ...],
        writable_roots: tuple[Path, ...],
        disabled_mcp_servers: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        executable = Path(os.path.abspath(sys.executable))
        executable_identity = executable.resolve(strict=True)
        executable_entry = executable.parent.resolve(strict=True) / executable.name
        normalized_writable = tuple(
            Path(path).resolve(strict=False) for path in writable_roots
        )
        normalized_sources = tuple(
            Path(path).resolve(strict=False) for path in source_roots
        )
        if (
            role not in PROVIDER_ROLE_SET
            or not normalized_sources
            or len(set(normalized_sources)) != len(normalized_sources)
        ):
            raise ProviderLaunchError(
                "provider_profile_invalid",
                "provider tool policy environment is invalid",
            )
        if any(
            executable == root
            or executable.is_relative_to(root)
            or executable_entry == root
            or executable_entry.is_relative_to(root)
            or executable_identity == root
            or executable_identity.is_relative_to(root)
            for root in normalized_writable
        ):
            raise ProviderLaunchError(
                "provider_capability_forbidden",
                "provider tool server executable overlaps an Agent writable root",
            )
        table = {
            "command": str(executable),
            "args": ["-m", "herdr_flow.provider_tools"],
            "default_tools_approval_mode": "approve",
            "env": {
                "HERDR_FLOW_ROLE": role,
                "HERDR_FLOW_SOURCE_ROOTS": canonical_json_bytes(
                    [str(path) for path in normalized_sources]
                ).decode("utf-8"),
            },
            "enabled": True,
        }
        serialized_environment = ",".join(
            f"{json.dumps(name)}={json.dumps(value)}"
            for name, value in sorted(table["env"].items())
        )
        serialized = ",".join(
            (
                f"command={json.dumps(table['command'])}",
                "args=[\"-m\",\"herdr_flow.provider_tools\"]",
                'default_tools_approval_mode="approve"',
                f"env={{{serialized_environment}}}",
                "enabled=true",
            )
        )
        if (
            len(set(disabled_mcp_servers)) != len(disabled_mcp_servers)
            or tuple(sorted(disabled_mcp_servers)) != disabled_mcp_servers
            or any(
                not isinstance(name, str)
                or not name
                or name == "herdr_flow_builtin"
                or "\x00" in name
                or "\n" in name
                or "\r" in name
                or len(name.encode("utf-8")) > 256
                or any(
                    character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                    for character in name
                )
                for name in disabled_mcp_servers
            )
        ):
            raise ProviderLaunchError(
                "provider_profile_invalid",
                "disabled MCP server names must be unique sorted safe strings",
            )
        result = [
            "-c",
            f"mcp_servers.herdr_flow_builtin={{{serialized}}}",
        ]
        for name in disabled_mcp_servers:
            result.extend(
                ("-c", f"mcp_servers.{name}.enabled=false")
            )
        return tuple(result)

    @staticmethod
    def configured_mcp_server_names(
        profile: ProviderLaunchProfile,
        inherited_environment: Mapping[str, str],
    ) -> tuple[str, ...]:
        raw_home = inherited_environment.get("TRAE_HOME")
        if raw_home is None:
            operator_home = inherited_environment.get("HOME")
            if operator_home is None:
                return ()
            trae_home = Path(operator_home) / ".trae"
        else:
            trae_home = Path(raw_home)
        paths = (
            trae_home / "traecli.toml",
            trae_home / f"{profile.launch_profile}.traecli.toml",
        )
        names: set[str] = set()
        for path in paths:
            try:
                payload = path.read_bytes()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise ProviderLaunchError(
                    "provider_profile_invalid",
                    "TRAE MCP configuration cannot be read",
                ) from exc
            if len(payload) > 1024 * 1024:
                raise ProviderLaunchError(
                    "provider_profile_invalid",
                    "TRAE MCP configuration exceeds its limit",
                )
            try:
                document = tomllib.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                raise ProviderLaunchError(
                    "provider_profile_invalid",
                    "TRAE MCP configuration is malformed",
                ) from exc
            servers = document.get("mcp_servers", {})
            if not isinstance(servers, dict) or any(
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
                for name in servers
            ):
                raise ProviderLaunchError(
                    "provider_profile_invalid",
                    "TRAE MCP server inventory is malformed",
                )
            names.update(servers)
        names.discard("herdr_flow_builtin")
        return tuple(sorted(names))

    @staticmethod
    def _append_trae_tool_argv(
        argv: list[str], profile: ProviderLaunchProfile
    ) -> None:
        for tool in profile.allowed_tools:
            argv.extend(("--allowed-tool", tool))
        for tool in profile.disallowed_tools:
            argv.extend(("--disallowed-tool", tool))

    @staticmethod
    def build_manual_plan(
        profile: ProviderLaunchProfile,
        *,
        working_directory: Path,
        inherited_environment: Mapping[str, str],
    ) -> ProviderExecPlan:
        if profile.provider != "claude" or profile.automatic_eligible:
            raise ProviderLaunchError(
                "provider_manual_only",
                "manual launch accepts only a manual-only Claude profile",
            )
        working = Path(working_directory).resolve(strict=True)
        if not working.is_dir():
            raise ProviderLaunchError(
                "launch_context_invalid", "manual working directory is not a directory"
            )
        executable = profile.executable.resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ProviderLaunchError(
                "provider_unavailable", "manual Provider is not executable"
            )
        argv = [
            str(executable),
            "--model",
            profile.model,
            "--permission-mode",
            profile.permission_mode,
        ]
        for tool in profile.allowed_tools:
            argv.extend(("--allowedTools", tool))
        for tool in profile.disallowed_tools:
            argv.extend(("--disallowedTools", tool))
        argv.extend(
            (
                "--append-system-prompt",
                "Child Agents are forbidden; do not delegate.",
            )
        )
        environment = ProviderLauncher.filter_environment(
            profile, inherited_environment
        )
        return ProviderExecPlan(
            executable=executable,
            argv=tuple(argv),
            working_directory=working,
            executable_digest=Sha256Digest.from_bytes(executable.read_bytes()),
            environment=environment,
        )

    @classmethod
    def load_context(
        cls,
        *,
        path: Path,
        expected_digest: Sha256Digest,
    ) -> LaunchContext:
        context_path = Path(path)
        if not context_path.is_absolute():
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context path must be absolute"
            )
        try:
            payload = context_path.read_bytes()
        except OSError as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context cannot be read"
            ) from exc
        if Sha256Digest.from_bytes(payload) != expected_digest:
            raise ProviderLaunchError(
                "launch_context_digest_mismatch", "launch context bytes changed"
            )
        try:
            raw = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context is not JSON"
            ) from exc
        if canonical_json_bytes(raw) != payload:
            raise ProviderLaunchError(
                "launch_context_invalid", "launch context is not canonical JSON"
            )
        return LaunchContext.from_record(raw)

    @classmethod
    def prepare(
        cls,
        *,
        role: str,
        inherited_environment: Mapping[str, str],
        now: datetime,
    ) -> ProviderExecPlan:
        try:
            context_path = Path(inherited_environment["HERDR_FLOW_LAUNCH_CONTEXT"])
        except KeyError as exc:
            raise ProviderLaunchError(
                "launch_context_missing", "launch context path and digest are required"
            ) from exc
        digest_value = inherited_environment.get("HERDR_FLOW_LAUNCH_CONTEXT_DIGEST")
        if digest_value is not None:
            try:
                expected_digest = Sha256Digest.parse(digest_value)
            except ValueError as exc:
                raise ProviderLaunchError(
                    "launch_context_missing",
                    "launch context path and digest are required",
                ) from exc
        else:
            try:
                digest_path = Path(
                    inherited_environment["HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE"]
                )
            except KeyError as exc:
                raise ProviderLaunchError(
                    "launch_context_missing",
                    "launch context path and digest are required",
                ) from exc
            expected_digest = cls._wait_for_launch_context(
                context_path=context_path,
                digest_path=digest_path,
            )
        context = cls.load_context(path=context_path, expected_digest=expected_digest)
        if context.role != role:
            raise ProviderLaunchError(
                "launch_context_mismatch", "requested role differs from launch context"
            )
        cls._verify_profile_and_binary(context)
        context.runtime_facts.verify_live(context.certification_key)
        try:
            ProviderCertificationStore(context.certification_root).select(
                context.certification_key,
                now=now,
            )
        except ProviderCertificationError as exc:
            raise ProviderLaunchError(exc.reason_code, str(exc)) from exc
        plan = cls.build_plan(
            context, inherited_environment=inherited_environment
        )
        cls._preflight_readiness(plan, context)
        cls._verify_profile_and_binary(context)
        return plan

    @staticmethod
    def _wait_for_launch_context(
        *,
        context_path: Path,
        digest_path: Path,
        timeout: float = 15.0,
    ) -> Sha256Digest:
        if not context_path.is_absolute() or not digest_path.is_absolute():
            raise ProviderLaunchError(
                "launch_context_invalid", "bootstrap context paths must be absolute"
            )
        deadline = time.monotonic() + timeout
        while True:
            try:
                flags = os.O_RDONLY
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                descriptor = os.open(digest_path, flags)
                try:
                    facts = os.fstat(descriptor)
                    if not stat.S_ISREG(facts.st_mode) or facts.st_nlink != 1:
                        raise ProviderLaunchError(
                            "launch_context_invalid",
                            "bootstrap digest must be a single-link regular file",
                        )
                    payload = os.read(descriptor, 256)
                    if os.read(descriptor, 1):
                        raise ProviderLaunchError(
                            "launch_context_invalid", "bootstrap digest is too large"
                        )
                finally:
                    os.close(descriptor)
                digest = Sha256Digest.parse(payload.decode("ascii").strip())
                if context_path.is_file() and not context_path.is_symlink():
                    return digest
            except FileNotFoundError:
                pass
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise ProviderLaunchError(
                    "launch_context_invalid", "bootstrap digest cannot be read"
                ) from exc
            if time.monotonic() >= deadline:
                raise ProviderLaunchError(
                    "launch_context_missing", "launch context publication timed out"
                )
            time.sleep(0.01)

    @staticmethod
    def verify_before_exec(plan: ProviderExecPlan) -> None:
        try:
            observed = Sha256Digest.from_bytes(plan.executable.read_bytes())
        except (OSError, ValueError) as exc:
            raise ProviderLaunchError(
                "provider_unavailable", "provider executable cannot be read"
            ) from exc
        if (
            not plan.executable.is_file()
            or not os.access(plan.executable, os.X_OK)
            or observed != plan.executable_digest
        ):
            raise ProviderLaunchError(
                "provider_binary_changed",
                "provider executable changed before final execution",
            )

    @classmethod
    def doctor(
        cls,
        *,
        context_path: Path,
        context_digest: Sha256Digest,
        provider: str | None,
        permission_profile: str | None,
        now: datetime,
    ) -> dict[str, object]:
        context = cls.load_context(
            path=context_path,
            expected_digest=context_digest,
        )
        if provider is not None and context.profile.provider != provider:
            raise ProviderLaunchError(
                "launch_context_mismatch",
                "requested Provider differs from launch context",
            )
        if (
            permission_profile is not None
            and context.profile.permission_profile != permission_profile
        ):
            raise ProviderLaunchError(
                "launch_context_mismatch",
                "requested permission profile differs from launch context",
            )
        cls._verify_profile_and_binary(context)
        context.runtime_facts.verify_live(context.certification_key)
        payload = ProviderCertificationStore(context.certification_root).doctor(
            context.certification_key,
            now=now,
        )
        return {
            **payload,
            "provider": context.profile.provider,
            "permission_profile": context.profile.permission_profile,
        }

    @staticmethod
    def _preflight_readiness(
        plan: ProviderExecPlan,
        context: LaunchContext,
    ) -> None:
        try:
            result = subprocess.run(
                [str(plan.executable), "login", "status"],
                cwd=context.working_directory,
                env=dict(plan.environment),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=15.0,
            )
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise ProviderLaunchError(
                "provider_unavailable", "Provider readiness preflight failed"
            ) from exc
        if result.returncode != 0:
            raise ProviderLaunchError(
                "provider_auth_required",
                "Provider authentication is not ready for this Run",
            )

    @staticmethod
    def _verify_profile_and_binary(context: LaunchContext) -> None:
        profile = context.profile
        key = context.certification_key
        if (
            key.provider != profile.provider
            or key.provider_executable != profile.executable.resolve(strict=False)
            or key.model != profile.model
            or key.launch_profile_digest != profile.launch_digest
            or key.permission_profile_digest != profile.permission_digest
        ):
            raise ProviderLaunchError(
                "launch_context_mismatch",
                "provider profile differs from certification key",
            )
        if not profile.automatic_eligible:
            raise ProviderLaunchError(
                "provider_manual_only",
                "provider profile is not eligible for automatic launch",
            )
        try:
            observed = Sha256Digest.from_bytes(key.provider_executable.read_bytes())
        except OSError as exc:
            raise ProviderLaunchError(
                "provider_unavailable", "provider executable cannot be read"
            ) from exc
        if not key.provider_executable.is_file() or not os.access(
            key.provider_executable, os.X_OK
        ):
            raise ProviderLaunchError(
                "provider_unavailable", "provider executable is not executable"
            )
        if observed != key.provider_binary_digest:
            raise ProviderLaunchError(
                "provider_binary_changed",
                "provider executable differs from its certification key",
            )

    @staticmethod
    def build_plan(
        context: LaunchContext,
        *,
        inherited_environment: Mapping[str, str],
    ) -> ProviderExecPlan:
        profile = context.profile
        executable = profile.executable.resolve(strict=False)
        argv = ProviderLauncher.build_trae_argv(
            profile,
            working_directory=context.working_directory,
            writable_roots=context.writable_roots,
            execution_policy=TraeExecutionPolicy.from_context(context),
            git_pathspec=context.git_pathspec,
            commit_message_file=context.commit_message_file,
            disabled_mcp_servers=ProviderLauncher.configured_mcp_server_names(
                profile, inherited_environment
            ),
        )

        environment = ProviderLauncher.filter_environment(
            profile, inherited_environment
        )
        environment.update(
            {
                "HERDR_FLOW_RUN_ID": context.run_id,
                "HERDR_FLOW_STAGE_ID": context.stage_id,
                "HERDR_FLOW_ATTEMPT": str(context.attempt_number),
                "HERDR_FLOW_ROLE": context.role,
                "HERDR_FLOW_TERMINAL": context.terminal_address,
                "HERDR_FLOW_OWNER_EPOCH": context.owner_epoch,
                "HERDR_FLOW_ARTIFACT_TARGET": str(context.artifact_target),
                "HERDR_FLOW_SOURCE_ROOTS": canonical_json_bytes(
                    [str(path) for path in context.source_roots]
                ).decode("utf-8"),
                "HERDR_FLOW_WRITABLE_ROOTS": canonical_json_bytes(
                    [str(path) for path in context.writable_roots]
                ).decode("utf-8"),
                "HERDR_FLOW_GENERATED_ROOTS": canonical_json_bytes(
                    [str(path) for path in context.generated_roots]
                ).decode("utf-8"),
                "HERDR_FLOW_SCRATCH_ROOTS": canonical_json_bytes(
                    [str(path) for path in context.scratch_roots]
                ).decode("utf-8"),
                "HERDR_FLOW_CACHE_ROOTS": canonical_json_bytes(
                    [str(path) for path in context.cache_roots]
                ).decode("utf-8"),
                "HERDR_FLOW_CAPABILITIES": canonical_json_bytes(
                    list(context.capabilities)
                ).decode("utf-8"),
                "HERDR_FLOW_CERTIFICATION_KEY_DIGEST": str(
                    context.certification_key.digest
                ),
                "HERDR_FLOW_PERMISSION_PROFILE": profile.permission_profile,
                "HERDR_FLOW_NON_DELEGATION": (
                    "Child Agents are forbidden; do not invoke Agent, Task, "
                    "delegation, or auto-reviewer tools."
                ),
            }
        )
        if context.git_index_file is not None:
            environment["GIT_INDEX_FILE"] = str(context.git_index_file)
        return ProviderExecPlan(
            executable=executable,
            argv=argv,
            working_directory=context.working_directory,
            executable_digest=context.certification_key.provider_binary_digest,
            environment=environment,
        )
