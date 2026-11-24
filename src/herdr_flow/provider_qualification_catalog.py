from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
from typing import Iterable

from .agent_launcher import ProviderLaunchProfile, ProviderRuntimeFacts
from .configuration import load_configuration, resolve_role_profile
from .digests import Sha256Digest, canonical_sha256
from .herdr_connection import PROTOCOL_GENERATION
from .provider_live_qualification import TraeLiveProbeAdapter, TraeLiveProbeSpec
from .provider_readiness import (
    ReadinessProbeReport,
    TraeReadinessProbe,
    TraeReadinessProbeSpec,
)
from .provider_qualification import (
    ProviderQualificationRequest,
    ProviderQualificationResult,
    ProviderQualificationRunner,
)
from .provider_roles import PROVIDER_ROLES
from .providers import (
    PROVIDER_PROBE_VERSION,
    ProviderCertificationKey,
    ProviderCertificationStore,
)


QUALIFICATION_CATALOG_VERSION = "herdr-flow.provider-qualification-catalog@1"
QUALIFICATION_CASE_CATALOG_VERSION = "acceptance-cases@283"
QUALIFICATION_ARTIFACT_SCHEMA_VERSION = "herdr-flow.artifacts@1"
QUALIFICATION_POLICY_VERSION = "herdr-flow.provider-policy@1"
_ROLES = PROVIDER_ROLES


class ProviderQualificationCatalogError(RuntimeError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class ConfiguredQualificationResult:
    role: str
    permission_profile: str
    result: ProviderQualificationResult


@dataclass(frozen=True, slots=True)
class ConfiguredReadinessResult:
    role: str
    provider: str
    permission_profile: str
    core_version: str
    core_schema_digest: str
    core_binary_digest: str
    provider_cli_version: str
    provider_binary_digest: str
    launch_profile_digest: str
    permission_profile_digest: str
    report: ReadinessProbeReport


def probe_configured_trae_readiness(
    *,
    portable_root: Path,
    local_root: Path,
    certification_root: Path,
    hc_executable: Path,
    trae_home: Path,
    provider_filter: str | None = None,
    permission_profile_filter: str | None = None,
) -> ConfiguredReadinessResult:
    """Run the prompt-free Analyzer launch compatibility matrix."""

    catalog = load_configuration(
        portable_root=portable_root,
        local_root=local_root,
    )
    resolved = resolve_role_profile(catalog, role="analyzer")
    if provider_filter is not None and provider_filter != resolved.provider:
        raise ProviderQualificationCatalogError(
            "provider_readiness_profile_not_found",
            "the readiness probe is bound to the configured Analyzer Provider",
        )
    if (
        permission_profile_filter is not None
        and permission_profile_filter != resolved.permission_profile
    ):
        raise ProviderQualificationCatalogError(
            "provider_readiness_profile_not_found",
            "the readiness probe is bound to the configured Analyzer profile",
        )
    core_path = hc_executable.resolve(strict=True)
    executable = _resolve_executable(resolved.executable)
    workspace = (
        certification_root.resolve(strict=False).parent / "qualification-workspace"
    )
    if _workspace_trust_level(
        trae_home=trae_home,
        qualification_workspace=workspace,
    ) != "trusted":
        raise ProviderQualificationCatalogError(
            "provider_workspace_untrusted",
            "the exact Provider qualification workspace is not trusted",
        )
    profile = ProviderLaunchProfile(
        provider=resolved.provider,
        executable=executable,
        model=resolved.model,
        launch_profile=resolved.launch_profile,
        permission_profile=resolved.permission_profile,
        sandbox=resolved.sandbox,
        permission_mode=resolved.permission_mode,
        approval_policy=resolved.approval_policy,
        allowed_tools=resolved.allowed_tools,
        disallowed_tools=resolved.disallowed_tools,
        credential_environment=resolved.credential_environment,
        automatic_eligible=resolved.automatic_eligible,
    )
    core_version = _command_version(core_path)
    core_schema_digest = str(Sha256Digest.from_bytes(_run_command(core_path, "schema")))
    core_binary_digest = str(Sha256Digest.from_bytes(core_path.read_bytes()))
    provider_cli_version = _command_version(executable)
    provider_binary_digest = str(Sha256Digest.from_bytes(executable.read_bytes()))
    report = TraeReadinessProbe(
        TraeReadinessProbeSpec(
            hc_executable=core_path,
            profile=profile,
            trae_home=trae_home,
            workspace_root=workspace,
        )
    ).run()
    return ConfiguredReadinessResult(
        role="analyzer",
        provider=profile.provider,
        permission_profile=profile.permission_profile,
        core_version=core_version,
        core_schema_digest=core_schema_digest,
        core_binary_digest=core_binary_digest,
        provider_cli_version=provider_cli_version,
        provider_binary_digest=provider_binary_digest,
        launch_profile_digest=str(profile.launch_digest),
        permission_profile_digest=str(profile.permission_digest),
        report=report,
    )


def readiness_doctor_payload(result: ConfiguredReadinessResult) -> dict[str, object]:
    payload: dict[str, object] = dict(result.report.to_record())
    payload.update(
        {
            "role": result.role,
            "provider": result.provider,
            "permission_profile": result.permission_profile,
            "identity": {
                "provider": result.provider,
                "core_version": _public_version(result.core_version),
                "core_protocol_generation": PROTOCOL_GENERATION,
                "core_schema_digest": _public_digest(result.core_schema_digest),
                "core_binary_digest": _public_digest(result.core_binary_digest),
                "provider_cli_version": _public_version(
                    result.provider_cli_version
                ),
                "provider_binary_digest": _public_digest(
                    result.provider_binary_digest
                ),
                "launch_profile_digest": _public_digest(
                    result.launch_profile_digest
                ),
                "permission_profile_digest": _public_digest(
                    result.permission_profile_digest
                ),
            },
        }
    )
    return payload


def _public_version(value: str) -> str:
    return (
        value
        if re.fullmatch(
            r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?",
            value,
        )
        else "unknown"
    )


def _public_digest(value: str) -> str:
    return value if re.fullmatch(r"sha256:[0-9a-f]{64}", value) else "invalid"


def qualify_configured_trae_profiles(
    *,
    portable_root: Path,
    local_root: Path,
    template_root: Path,
    certification_root: Path,
    hc_executable: Path,
    trae_home: Path,
    provider_filter: str | None = None,
    permission_profile_filter: str | None = None,
) -> tuple[ConfiguredQualificationResult, ...]:
    catalog = load_configuration(
        portable_root=portable_root,
        local_root=local_root,
    )
    core_path = hc_executable.resolve(strict=True)
    core_version = _command_version(core_path)
    schema_digest = Sha256Digest.from_bytes(
        _run_command(core_path, "schema")
    )
    core_identity = (
        f"{core_path}@{Sha256Digest.from_bytes(core_path.read_bytes())}"
    )
    store = ProviderCertificationStore(certification_root)
    runner = ProviderQualificationRunner(store)
    results: list[ConfiguredQualificationResult] = []
    provider_snapshots: dict[
        tuple[str, str], tuple[Path, Sha256Digest, str]
    ] = {}
    qualification_workspace = (
        certification_root.resolve(strict=False).parent / "qualification-workspace"
    )
    if _workspace_trust_level(
        trae_home=trae_home,
        qualification_workspace=qualification_workspace,
    ) != "trusted":
        raise ProviderQualificationCatalogError(
            "provider_workspace_untrusted",
            "the exact Provider qualification workspace is not trusted",
        )

    for role in _ROLES:
        resolved = resolve_role_profile(catalog, role=role)
        if provider_filter is not None and resolved.provider != provider_filter:
            continue
        if (
            permission_profile_filter is not None
            and resolved.permission_profile != permission_profile_filter
        ):
            continue
        snapshot_key = (resolved.provider, resolved.executable)
        observed_snapshot = _provider_snapshot(resolved.executable)
        pinned_snapshot = provider_snapshots.setdefault(
            snapshot_key, observed_snapshot
        )
        if observed_snapshot != pinned_snapshot:
            raise ProviderQualificationCatalogError(
                "provider_identity_changed",
                "the configured Provider identity changed during qualification",
            )
        executable, provider_binary_digest, provider_cli_version = pinned_snapshot
        local_override_digest = _local_override_digest(
            local_root,
            trae_home=trae_home,
            launch_profile=resolved.launch_profile,
            qualification_workspace=qualification_workspace,
        )
        profile = ProviderLaunchProfile(
            provider=resolved.provider,
            executable=executable,
            model=resolved.model,
            launch_profile=resolved.launch_profile,
            permission_profile=resolved.permission_profile,
            sandbox=resolved.sandbox,
            permission_mode=resolved.permission_mode,
            approval_policy=resolved.approval_policy,
            allowed_tools=resolved.allowed_tools,
            disallowed_tools=resolved.disallowed_tools,
            credential_environment=resolved.credential_environment,
            automatic_eligible=resolved.automatic_eligible,
        )
        template_path = template_root / f"bug-{role}.md"
        runtime = ProviderRuntimeFacts.capture(
            core_executable_identity=core_identity,
            core_version=core_version,
            protocol_generation=PROTOCOL_GENERATION,
            core_schema_digest=str(schema_digest),
            template_path=template_path,
            local_override_digest=str(local_override_digest),
        )
        key = ProviderCertificationKey.create(
            core_executable_identity=runtime.core_executable_identity,
            core_version=runtime.core_version,
            protocol_generation=runtime.protocol_generation,
            core_schema_digest=str(runtime.core_schema_digest),
            provider=profile.provider,
            provider_executable=profile.executable,
            provider_binary_digest=str(provider_binary_digest),
            provider_cli_version=provider_cli_version,
            model=profile.model,
            launch_profile_digest=str(profile.launch_digest),
            permission_profile_digest=str(profile.permission_digest),
            launcher_digest=str(runtime.launcher_digest),
            template_digest=str(runtime.template_digest),
            probe_version=PROVIDER_PROBE_VERSION,
            os_name=runtime.os_name,
            architecture=runtime.architecture,
            local_override_digest=str(runtime.local_override_digest),
        )
        request = ProviderQualificationRequest(
            key=key,
            expected_capabilities=resolved.capabilities,
            case_catalog_version=QUALIFICATION_CASE_CATALOG_VERSION,
            artifact_schema_version=QUALIFICATION_ARTIFACT_SCHEMA_VERSION,
            policy_version=QUALIFICATION_POLICY_VERSION,
        )
        result = runner.qualify(
            request,
            TraeLiveProbeAdapter(
                TraeLiveProbeSpec(
                    hc_executable=core_path,
                    profile=profile,
                    role=role,
                    trae_home=trae_home,
                    workspace_root=qualification_workspace,
                )
            ),
        )
        results.append(
            ConfiguredQualificationResult(
                role=role,
                permission_profile=profile.permission_profile,
                result=result,
            )
        )
    for snapshot_key, pinned_snapshot in provider_snapshots.items():
        if _provider_snapshot(snapshot_key[1]) != pinned_snapshot:
            raise ProviderQualificationCatalogError(
                "provider_identity_changed",
                "the configured Provider identity changed during qualification",
            )
    return tuple(results)


def qualification_doctor_payload(
    results: Iterable[ConfiguredQualificationResult],
) -> dict[str, object]:
    items = tuple(results)
    passed = sum(item.result.record.outcome == "passed" for item in items)
    identities = {
        _catalog_identity(item.result.record.key)
        for item in items
    }
    identity_matches = len(identities) <= 1
    ready = bool(items) and passed == len(items) and identity_matches
    identity = (
        _catalog_public_identity(items[0].result.record.key)
        if items and identity_matches
        else None
    )
    return {
        "schema": QUALIFICATION_CATALOG_VERSION,
        "status": "ready" if ready else "not_ready",
        "reason_code": (
            None
            if ready
            else (
                "provider_qualification_identity_mismatch"
                if not identity_matches
                else "provider_qualification_failed"
            )
        ),
        "identity": identity,
        "profiles": [
            {
                "role": item.role,
                "permission_profile": item.permission_profile,
                "key_digest": str(item.result.record.key.digest),
                "record_digest": str(item.result.receipt.record_digest),
                "outcome": item.result.record.outcome,
                "failure_reason": item.result.record.failure_reason,
            }
            for item in items
        ],
        "counts": {
            "total": len(items),
            "passed": passed,
            "failed": len(items) - passed,
        },
    }


def _provider_snapshot(value: str) -> tuple[Path, Sha256Digest, str]:
    executable = _resolve_executable(value)
    return (
        executable,
        Sha256Digest.from_bytes(executable.read_bytes()),
        _command_version(executable),
    )


def _catalog_identity(key: ProviderCertificationKey) -> tuple[object, ...]:
    return (
        key.core_executable_identity,
        key.core_version,
        key.protocol_generation,
        key.core_schema_digest,
        key.provider,
        key.provider_executable,
        key.provider_binary_digest,
        key.provider_cli_version,
        key.probe_version,
        key.os_name,
        key.architecture,
    )


def _catalog_public_identity(key: ProviderCertificationKey) -> dict[str, object]:
    core_binary_digest = key.core_executable_identity.rsplit("@", 1)[-1]
    return {
        "provider": key.provider,
        "core_version": _public_version(key.core_version),
        "core_protocol_generation": key.protocol_generation,
        "core_schema_digest": _public_digest(str(key.core_schema_digest)),
        "core_binary_digest": _public_digest(core_binary_digest),
        "provider_cli_version": _public_version(key.provider_cli_version),
        "provider_binary_digest": _public_digest(
            str(key.provider_binary_digest)
        ),
    }


def _resolve_executable(value: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve(strict=True)
    resolved = shutil.which(value)
    if resolved is None:
        raise FileNotFoundError(f"Provider executable is unavailable: {value}")
    return Path(resolved).resolve(strict=True)


def _run_command(executable: Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        (str(executable), *arguments),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=30,
    )
    return completed.stdout


def _command_version(executable: Path) -> str:
    output = _run_command(executable, "--version").decode(
        "utf-8", errors="strict"
    )
    first_line = output.splitlines()[0].strip()
    if not first_line:
        raise ValueError("executable returned an empty version")
    return first_line.rsplit(" ", 1)[-1]


def _local_override_digest(
    local_root: Path,
    *,
    trae_home: Path,
    launch_profile: str,
    qualification_workspace: Path,
) -> Sha256Digest:
    provider_override = local_root / "providers.local.yaml"
    base_config = trae_home / "traecli.toml"
    native_profile = trae_home / f"{launch_profile}.traecli.toml"

    def file_digest(path: Path) -> str:
        try:
            return str(Sha256Digest.from_bytes(path.read_bytes()))
        except FileNotFoundError:
            return "absent"

    return canonical_sha256(
        {
            "schema": QUALIFICATION_CATALOG_VERSION,
            "provider_override_digest": file_digest(provider_override),
            "native_base_config_digest": file_digest(base_config),
            "native_profile": launch_profile,
            "native_profile_digest": file_digest(native_profile),
            "workspace_trust_digest": str(
                canonical_sha256(
                    {
                        "repository": str(
                            qualification_workspace.resolve(strict=False)
                            / "synthetic-repository"
                        ),
                        "trust_level": _workspace_trust_level(
                            trae_home=trae_home,
                            qualification_workspace=qualification_workspace,
                        ),
                    }
                )
            ),
        }
    )


def _workspace_trust_level(
    *,
    trae_home: Path,
    qualification_workspace: Path,
) -> str:
    base_config = trae_home / "traecli.toml"
    try:
        document = tomllib.loads(base_config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "absent"
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return "invalid"
    projects = document.get("projects")
    if not isinstance(projects, dict):
        return "absent"
    repository = str(
        qualification_workspace.resolve(strict=False) / "synthetic-repository"
    )
    project = projects.get(repository)
    if not isinstance(project, dict):
        return "absent"
    trust_level = project.get("trust_level")
    return trust_level if isinstance(trust_level, str) else "invalid"
