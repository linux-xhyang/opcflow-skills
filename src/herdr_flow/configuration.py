from __future__ import annotations

from dataclasses import dataclass
import hashlib
from itertools import combinations
from pathlib import Path
from typing import Any, Mapping

import yaml

from .digests import Sha256Digest, canonical_sha256
from .identities import SemanticVersion

CONFIGURATION_CATALOG_VERSION = "herdr-flow.configuration-catalog@1"
RESOLVED_PROJECT_VERSION = "herdr-flow.resolved-project@1"
CONFIGURATION_DOCTOR_VERSION = "herdr-flow.doctor.config@1"


class ConfigurationError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class _StrictYamlLoader(yaml.SafeLoader):
    def compose_node(self, parent: Any, index: Any) -> yaml.Node:
        event = self.peek_event()
        if isinstance(event, yaml.events.AliasEvent) or getattr(event, "anchor", None):
            raise ConfigurationError(
                "configuration_invalid",
                "YAML anchors and aliases are not supported in configuration",
            )
        return super().compose_node(parent, index)


def _construct_strict_mapping(
    loader: _StrictYamlLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise ConfigurationError(
                "configuration_invalid",
                "configuration mapping keys must be scalar values",
            ) from exc
        if duplicate:
            raise ConfigurationError(
                "configuration_duplicate_field",
                "configuration mappings cannot contain duplicate fields",
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictYamlLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_strict_mapping,
)


@dataclass(frozen=True, slots=True)
class WorkflowSource:
    id: str
    version: SemanticVersion
    schema_version: str
    definition: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class SchemaRegistry:
    schema_version: str
    schemas: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class ProjectProfile:
    id: str
    schema_version: str
    document: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ProjectBinding:
    project: str
    schema_version: str
    workspaces: Mapping[str, str]
    scratch_roots: Mapping[str, str]
    device_selectors: Mapping[str, Any]
    digest: Sha256Digest


@dataclass(frozen=True, slots=True)
class ProviderDefaults:
    schema_version: str
    default_provider: str
    providers: Mapping[str, Mapping[str, Any]]
    roles: Mapping[str, Mapping[str, Any]]
    permission_profiles: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class EffectiveProvider:
    executable: str
    default_model: str
    default_permission_profile: str


@dataclass(frozen=True, slots=True)
class ResolvedRoleProfile:
    role: str
    provider: str
    executable: str
    model: str
    launch_profile: str
    permission_profile: str
    capabilities: tuple[str, ...]
    sandbox: str
    permission_mode: str
    approval_policy: str
    allowed_tools: tuple[str, ...]
    disallowed_tools: tuple[str, ...]
    credential_environment: tuple[str, ...]
    automatic_eligible: bool


@dataclass(frozen=True, slots=True)
class ConfigurationCatalog:
    workflows: Mapping[str, WorkflowSource]
    schema_registry: SchemaRegistry
    projects: Mapping[str, ProjectProfile]
    project_bindings: Mapping[str, ProjectBinding]
    provider_defaults: ProviderDefaults
    effective_providers: Mapping[str, EffectiveProvider]
    has_local_provider_overrides: bool
    fingerprint_version: str
    fingerprint: Sha256Digest


@dataclass(frozen=True, slots=True)
class ResolvedWorkspace:
    realpath: Path
    source: str


@dataclass(frozen=True, slots=True)
class ResolvedResource:
    id: str
    workspace: str
    relative_path: str
    realpath: Path
    digest: Sha256Digest


@dataclass(frozen=True, slots=True)
class ResolvedProject:
    project: str
    fingerprint_version: str
    workspaces: Mapping[str, ResolvedWorkspace]
    profile_digest: Sha256Digest
    binding_digest: Sha256Digest
    effective_digest: Sha256Digest
    instructions: tuple[ResolvedResource, ...]
    skills: tuple[ResolvedResource, ...]
    test_entries: tuple[ResolvedResource, ...]
    command_allowlists: Mapping[str, tuple[tuple[str, ...], ...]]
    external_state: tuple[Mapping[str, Any], ...]
    device_selectors: Mapping[str, Any]


def load_configuration(
    *,
    portable_root: Path,
    local_root: Path,
) -> ConfigurationCatalog:
    portable_root = Path(portable_root)
    local_root = Path(local_root)

    raw_workflows = {
        path: _read_mapping(path, allowed_root=portable_root)
        for path in sorted((portable_root / "workflows").glob("*.yaml"))
    }
    _reject_embedded_credentials(raw_workflows.values())
    for path, document in raw_workflows.items():
        _validate_workflow_source(document)
        _require_filename_identity(path, document["id"], suffix=".yaml")
    _require_unique_identities(raw_workflows.values(), field="id", kind="workflow")
    workflows = {
        document["id"]: WorkflowSource(
            id=document["id"],
            version=SemanticVersion.parse(document["version"]),
            schema_version=document["schema_version"],
            definition=document["definition"],
        )
        for document in raw_workflows.values()
    }

    raw_registry = _read_mapping(
        portable_root / "schemas" / "registry.yaml",
        allowed_root=portable_root,
    )
    _reject_embedded_credentials((raw_registry,))
    _validate_schema_registry(raw_registry)
    schema_registry = SchemaRegistry(
        schema_version=raw_registry["schema_version"],
        schemas=tuple(raw_registry["schemas"]),
    )

    raw_projects = {
        path: _read_mapping(path, allowed_root=portable_root)
        for path in sorted((portable_root / "projects").glob("*.yaml"))
    }
    _reject_embedded_credentials(raw_projects.values())
    for path, document in raw_projects.items():
        _validate_project_profile(document)
        _require_filename_identity(path, document["id"], suffix=".yaml")
    _require_unique_identities(raw_projects.values(), field="id", kind="project")
    projects = {
        document["id"]: ProjectProfile(
            id=document["id"],
            schema_version=document["schema_version"],
            document=document,
        )
        for document in raw_projects.values()
    }

    raw_providers = _read_mapping(
        portable_root / "providers.yaml",
        allowed_root=portable_root,
    )
    _reject_embedded_credentials((raw_providers,))
    _validate_provider_defaults(raw_providers)
    provider_defaults = ProviderDefaults(
        schema_version=raw_providers["schema_version"],
        default_provider=raw_providers["default_provider"],
        providers=raw_providers["providers"],
        roles=raw_providers.get("roles", {}),
        permission_profiles=raw_providers.get("permission_profiles", {}),
    )

    provider_override_path = local_root / "providers.local.yaml"
    raw_provider_overrides: dict[str, Any] | None = None
    if provider_override_path.exists():
        raw_provider_overrides = _read_mapping(
            provider_override_path,
            allowed_root=local_root,
        )
        _reject_embedded_credentials((raw_provider_overrides,))
        _validate_provider_overrides(raw_provider_overrides, raw_providers["providers"])

    overrides = (
        raw_provider_overrides["providers"]
        if raw_provider_overrides is not None
        else {}
    )
    effective_providers = {
        name: EffectiveProvider(
            executable=overrides.get(name, {}).get(
                "executable", provider["executable"]
            ),
            default_model=overrides.get(name, {}).get(
                "default_model", provider["default_model"]
            ),
            default_permission_profile=overrides.get(name, {}).get(
                "default_permission_profile", provider["default_permission_profile"]
            ),
        )
        for name, provider in sorted(raw_providers["providers"].items())
    }

    raw_project_bindings = {
        path: _read_mapping(path, allowed_root=local_root)
        for path in sorted((local_root / "projects").glob("*.local.yaml"))
    }
    _reject_embedded_credentials(raw_project_bindings.values())
    _require_unique_identities(
        raw_project_bindings.values(), field="project", kind="project binding"
    )
    project_bindings: dict[str, ProjectBinding] = {}
    for path, document in raw_project_bindings.items():
        _validate_project_binding(document)
        _require_filename_identity(path, document["project"], suffix=".local.yaml")
        binding = ProjectBinding(
            project=document["project"],
            schema_version=document["schema_version"],
            workspaces=document["workspaces"],
            scratch_roots=document["scratch_roots"],
            device_selectors=document["device_selectors"],
            digest=canonical_sha256(document),
        )
        project_bindings[binding.project] = binding

    raw_local_documents = {
        str(path.relative_to(local_root)): document
        for path, document in sorted(
            raw_project_bindings.items(), key=lambda item: str(item[0])
        )
    }
    if raw_provider_overrides is not None:
        raw_local_documents["providers.local.yaml"] = raw_provider_overrides

    fingerprint_record = {
        "schema": CONFIGURATION_CATALOG_VERSION,
        "portable": {
            str(path.relative_to(portable_root)): document
            for path, document in sorted(
                [*raw_workflows.items(), *raw_projects.items()]
                + [
                    (portable_root / "schemas" / "registry.yaml", raw_registry),
                    (portable_root / "providers.yaml", raw_providers),
                ],
                key=lambda item: str(item[0]),
            )
        },
        "local": raw_local_documents,
    }
    return ConfigurationCatalog(
        workflows=workflows,
        schema_registry=schema_registry,
        projects=projects,
        project_bindings=project_bindings,
        provider_defaults=provider_defaults,
        effective_providers=effective_providers,
        has_local_provider_overrides=raw_provider_overrides is not None,
        fingerprint_version=CONFIGURATION_CATALOG_VERSION,
        fingerprint=canonical_sha256(fingerprint_record),
    )


def resolve_role_profile(
    catalog: ConfigurationCatalog,
    *,
    role: str,
) -> ResolvedRoleProfile:
    try:
        role_record = catalog.provider_defaults.roles[role]
    except KeyError as exc:
        raise ConfigurationError(
            "role_profile_not_found",
            f"no explicit provider profile is configured for role: {role}",
        ) from exc
    provider_name = role_record["provider"]
    permission_name = role_record["permission_profile"]
    try:
        provider = catalog.effective_providers[provider_name]
        permission = catalog.provider_defaults.permission_profiles[permission_name]
    except KeyError as exc:
        raise ConfigurationError(
            "role_profile_invalid",
            f"role profile dependencies are unavailable for role: {role}",
        ) from exc
    return ResolvedRoleProfile(
        role=role,
        provider=provider_name,
        executable=provider.executable,
        model=role_record["model"],
        launch_profile=role_record["launch_profile"],
        permission_profile=permission_name,
        capabilities=tuple(role_record["capabilities"]),
        sandbox=permission["sandbox"],
        permission_mode=permission["permission_mode"],
        approval_policy=permission["approval_policy"],
        allowed_tools=tuple(permission["allowed_tools"]),
        disallowed_tools=tuple(permission["disallowed_tools"]),
        credential_environment=tuple(permission["credential_environment"]),
        automatic_eligible=permission["automatic_eligible"],
    )


def resolve_project(
    catalog: ConfigurationCatalog,
    *,
    project: str,
    cwd_override: Path | None = None,
) -> ResolvedProject:
    try:
        profile = catalog.projects[project]
        binding = catalog.project_bindings[project]
    except KeyError as exc:
        raise ConfigurationError(
            "project_not_found",
            f"project profile or local binding is not available: {project}",
        ) from exc

    expected_workspaces = set(profile.document["workspaces"])
    actual_workspaces = set(binding.workspaces)
    if actual_workspaces != expected_workspaces:
        raise ConfigurationError(
            "project_binding_mismatch",
            "project binding workspace names do not exactly match the profile",
        )

    selected_paths = {
        name: (
            Path(cwd_override)
            if name == "target" and cwd_override is not None
            else Path(binding.workspaces[name])
        )
        for name in sorted(expected_workspaces)
    }
    folded_paths: dict[str, str] = {}
    for name, path in selected_paths.items():
        folded = str(path.absolute()).casefold()
        if folded in folded_paths:
            raise ConfigurationError(
                "project_path_conflict",
                f"project workspace paths differ only by case: {folded_paths[folded]}, {name}",
            )
        folded_paths[folded] = name

    workspaces: dict[str, ResolvedWorkspace] = {}
    for name in sorted(expected_workspaces):
        raw_path = selected_paths[name]
        try:
            realpath = raw_path.resolve(strict=True)
        except OSError as exc:
            raise ConfigurationError(
                "project_path_invalid",
                f"project workspace path cannot be resolved: {name}",
            ) from exc
        if not realpath.is_dir():
            raise ConfigurationError(
                "project_path_invalid",
                f"project workspace path is not a directory: {name}",
            )
        workspaces[name] = ResolvedWorkspace(
            realpath=realpath,
            source="cli" if name == "target" and cwd_override is not None else "local",
        )

    for (left_name, left), (right_name, right) in combinations(workspaces.items(), 2):
        if (
            left.realpath == right.realpath
            or left.realpath.is_relative_to(right.realpath)
            or right.realpath.is_relative_to(left.realpath)
            or str(left.realpath).casefold() == str(right.realpath).casefold()
        ):
            raise ConfigurationError(
                "project_path_conflict",
                f"project workspace paths alias or nest: {left_name}, {right_name}",
            )

    instructions = _resolve_resources(
        profile.document["instructions"],
        workspaces,
        kind="instruction",
        require_id=False,
    )
    skills = _resolve_resources(
        profile.document["skills"],
        workspaces,
        kind="skill",
        require_id=True,
    )
    test_entries = _resolve_resources(
        profile.document["test_entries"],
        workspaces,
        kind="test entry",
        require_id=True,
    )

    profile_digest = canonical_sha256(profile.document)
    effective_record = {
        "schema": RESOLVED_PROJECT_VERSION,
        "project": project,
        "profile_digest": str(profile_digest),
        "binding_digest": str(binding.digest),
        "workspaces": {
            name: {
                "realpath": str(workspace.realpath),
                "source": workspace.source,
            }
            for name, workspace in workspaces.items()
        },
        "command_allowlists": profile.document["command_allowlists"],
        "instructions": [_resource_fingerprint_record(item) for item in instructions],
        "skills": [_resource_fingerprint_record(item) for item in skills],
        "test_entries": [_resource_fingerprint_record(item) for item in test_entries],
    }
    command_allowlists = {
        kind: tuple(tuple(argument for argument in command) for command in commands)
        for kind, commands in profile.document["command_allowlists"].items()
    }
    return ResolvedProject(
        project=project,
        fingerprint_version=RESOLVED_PROJECT_VERSION,
        workspaces=workspaces,
        profile_digest=profile_digest,
        binding_digest=binding.digest,
        effective_digest=canonical_sha256(effective_record),
        instructions=instructions,
        skills=skills,
        test_entries=test_entries,
        command_allowlists=command_allowlists,
        external_state=tuple(profile.document["external_state"]),
        device_selectors=binding.device_selectors,
    )


def configuration_doctor_payload(
    catalog: ConfigurationCatalog,
    project: ResolvedProject,
) -> dict[str, Any]:
    def resources(values: tuple[ResolvedResource, ...]) -> list[dict[str, str]]:
        return [
            {
                "id": resource.id,
                "workspace": resource.workspace,
                "relative_path": resource.relative_path,
                "digest": str(resource.digest),
            }
            for resource in values
        ]

    return {
        "schema": CONFIGURATION_DOCTOR_VERSION,
        "status": "ready",
        "configuration": {
            "fingerprint_version": catalog.fingerprint_version,
            "digest": str(catalog.fingerprint),
            "workflows": sorted(catalog.workflows),
            "schemas": sorted(entry["id"] for entry in catalog.schema_registry.schemas),
            "projects": sorted(catalog.projects),
            "providers": sorted(catalog.effective_providers),
            "local_provider_override": catalog.has_local_provider_overrides,
        },
        "project": {
            "id": project.project,
            "fingerprint_version": project.fingerprint_version,
            "effective_digest": str(project.effective_digest),
            "profile_digest": str(project.profile_digest),
            "binding_digest": str(project.binding_digest),
            "workspaces": {
                name: {
                    "realpath": str(workspace.realpath),
                    "source": workspace.source,
                }
                for name, workspace in sorted(project.workspaces.items())
            },
            "instructions": resources(project.instructions),
            "skills": resources(project.skills),
            "test_entries": resources(project.test_entries),
            "command_allowlists": {
                kind: [list(command) for command in commands]
                for kind, commands in sorted(project.command_allowlists.items())
            },
        },
    }


def _resolve_resources(
    entries: Any,
    workspaces: Mapping[str, ResolvedWorkspace],
    *,
    kind: str,
    require_id: bool,
) -> tuple[ResolvedResource, ...]:
    resources: list[ResolvedResource] = []
    for entry in entries:
        workspace_name = entry["workspace"]
        if workspace_name not in workspaces:
            raise ConfigurationError(
                "project_resource_invalid",
                f"{kind} references an unknown workspace",
            )
        relative = Path(entry["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ConfigurationError(
                "project_resource_escape",
                f"{kind} path must be relative and confined to its workspace",
            )
        workspace_root = workspaces[workspace_name].realpath
        try:
            realpath = (workspace_root / relative).resolve(strict=True)
        except OSError as exc:
            raise ConfigurationError(
                "project_resource_invalid",
                f"{kind} path cannot be resolved",
            ) from exc
        if not realpath.is_file() or not realpath.is_relative_to(workspace_root):
            raise ConfigurationError(
                "project_resource_escape",
                f"{kind} path escapes its workspace or is not a regular file",
            )
        digest = Sha256Digest.parse(
            "sha256:" + hashlib.sha256(realpath.read_bytes()).hexdigest()
        )
        resource_id = entry["id"] if require_id else f"{workspace_name}:{entry['path']}"
        resources.append(
            ResolvedResource(
                id=resource_id,
                workspace=workspace_name,
                relative_path=entry["path"],
                realpath=realpath,
                digest=digest,
            )
        )
    return tuple(resources)


def _resource_fingerprint_record(resource: ResolvedResource) -> dict[str, str]:
    return {
        "id": resource.id,
        "workspace": resource.workspace,
        "relative_path": resource.relative_path,
        "realpath": str(resource.realpath),
        "digest": str(resource.digest),
    }


def _read_mapping(path: Path, *, allowed_root: Path) -> dict[str, Any]:
    try:
        resolved_root = allowed_root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        if not resolved_path.is_relative_to(resolved_root):
            raise ConfigurationError(
                "configuration_path_escape",
                "configuration document escapes its declared root",
            )
        value = yaml.load(
            resolved_path.read_text(encoding="utf-8"),
            Loader=_StrictYamlLoader,
        )
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigurationError(
            "configuration_invalid",
            f"configuration document cannot be read safely: {path}",
        ) from exc
    if not isinstance(value, dict):
        raise ConfigurationError(
            "configuration_invalid",
            f"configuration document must be a mapping: {path}",
        )
    return value


def _validate_provider_defaults(document: Mapping[str, Any]) -> None:
    _require_exact_fields(
        document,
        required={"schema_version", "default_provider", "providers"},
        optional={"roles", "permission_profiles"},
        context="provider defaults",
    )
    if document["schema_version"] != "herdr-flow.provider-defaults@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported provider-defaults schema version",
        )
    if not isinstance(document["providers"], dict):
        raise ConfigurationError(
            "configuration_invalid", "provider defaults providers must be a mapping"
        )
    for name, provider in document["providers"].items():
        if not isinstance(name, str) or not isinstance(provider, dict):
            raise ConfigurationError(
                "configuration_invalid", "provider defaults entries must be mappings"
            )
        _require_exact_fields(
            provider,
            required={
                "executable",
                "default_model",
                "default_permission_profile",
            },
            optional=set(),
            context=f"provider defaults entry {name}",
        )
        for field in (
            "executable",
            "default_model",
            "default_permission_profile",
        ):
            _require_nonempty_string(provider[field], f"provider defaults {field}")
    if document["default_provider"] not in document["providers"]:
        raise ConfigurationError(
            "configuration_invalid", "default provider must name a configured provider"
        )
    roles = document.get("roles", {})
    permission_profiles = document.get("permission_profiles", {})
    if bool(roles) != bool(permission_profiles):
        raise ConfigurationError(
            "configuration_invalid",
            "role and permission profiles must be configured together",
        )
    if not roles:
        return
    if not isinstance(roles, dict) or not isinstance(permission_profiles, dict):
        raise ConfigurationError(
            "configuration_invalid", "role and permission profiles must be mappings"
        )
    expected_capabilities = {
        "analyzer": ("read_source",),
        "developer": ("read_source", "write_exact_paths"),
        "reviewer": ("read_source",),
        "tester": ("read_source",),
        "committer": ("inspect_git",),
    }
    if set(roles) != set(expected_capabilities):
        raise ConfigurationError(
            "configuration_invalid", "Bug provider defaults require exactly five roles"
        )
    for role, record in roles.items():
        if not isinstance(record, dict):
            raise ConfigurationError(
                "configuration_invalid", "role profiles must be mappings"
            )
        _require_exact_fields(
            record,
            required={
                "provider",
                "model",
                "launch_profile",
                "permission_profile",
                "capabilities",
            },
            optional=set(),
            context=f"role profile {role}",
        )
        for field in ("provider", "model", "launch_profile", "permission_profile"):
            _require_nonempty_string(record[field], f"role profile {role} {field}")
        if record["provider"] not in document["providers"]:
            raise ConfigurationError(
                "configuration_invalid", f"role {role} names an unknown provider"
            )
        capabilities = _require_unique_string_list(
            record["capabilities"], f"role profile {role} capabilities"
        )
        if capabilities != expected_capabilities[role]:
            raise ConfigurationError(
                "configuration_invalid",
                f"role {role} capabilities do not match the frozen Bug policy",
            )
    referenced_permissions = {record["permission_profile"] for record in roles.values()}
    if set(permission_profiles) != referenced_permissions:
        raise ConfigurationError(
            "configuration_invalid",
            "permission profiles must exactly match the five role references",
        )
    for name, record in permission_profiles.items():
        if not isinstance(record, dict):
            raise ConfigurationError(
                "configuration_invalid", "permission profiles must be mappings"
            )
        _require_exact_fields(
            record,
            required={
                "sandbox",
                "permission_mode",
                "approval_policy",
                "allowed_tools",
                "disallowed_tools",
                "credential_environment",
                "automatic_eligible",
            },
            optional=set(),
            context=f"permission profile {name}",
        )
        for field in ("sandbox", "permission_mode", "approval_policy"):
            _require_nonempty_string(record[field], f"permission profile {name} {field}")
        if record["sandbox"] != "workspace-write":
            raise ConfigurationError(
                "configuration_invalid",
                "role Attempts require the confined workspace-write sandbox",
            )
        if record["permission_mode"] != "default" or record["approval_policy"] != "never":
            raise ConfigurationError(
                "configuration_invalid",
                "automatic TRAE role profiles require default permissions without fallback prompts",
            )
        allowed = _require_unique_string_list(
            record["allowed_tools"], f"permission profile {name} allowed tools"
        )
        denied = _require_unique_string_list(
            record["disallowed_tools"], f"permission profile {name} disallowed tools"
        )
        _require_unique_string_list(
            record["credential_environment"],
            f"permission profile {name} credential environment",
        )
        if set(allowed) & set(denied) or not {"Agent", "Task"} <= set(denied):
            raise ConfigurationError(
                "configuration_invalid",
                "permission profiles must deny delegation without tool conflicts",
            )
        if record["automatic_eligible"] is not True:
            raise ConfigurationError(
                "configuration_invalid", "Bug TRAE profiles must be automatically eligible"
            )


def _validate_workflow_source(document: Mapping[str, Any]) -> None:
    _require_exact_fields(
        document,
        required={"schema_version", "id", "version", "definition"},
        optional=set(),
        context="workflow source",
    )
    if document["schema_version"] != "herdr-flow.workflow-source@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported workflow-source schema version",
        )
    if not isinstance(document["definition"], dict):
        raise ConfigurationError(
            "configuration_invalid", "workflow definition must be a mapping"
        )
    _parse_configuration_semver(document["version"], "workflow version")


def _validate_schema_registry(document: Mapping[str, Any]) -> None:
    _require_exact_fields(
        document,
        required={"schema_version", "schemas"},
        optional=set(),
        context="schema registry",
    )
    if document["schema_version"] != "herdr-flow.schema-registry@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported schema-registry version",
        )
    if not isinstance(document["schemas"], list):
        raise ConfigurationError(
            "configuration_invalid", "schema registry schemas must be a list"
        )
    for index, entry in enumerate(document["schemas"]):
        if not isinstance(entry, dict):
            raise ConfigurationError(
                "configuration_invalid", "schema registry entries must be mappings"
            )
        _require_exact_fields(
            entry,
            required={"id", "version", "path"},
            optional=set(),
            context=f"schema registry entry {index}",
        )
        _require_nonempty_string(entry["id"], "schema registry id")
        _parse_configuration_semver(entry["version"], "schema registry version")
        _require_confined_relative_path(entry["path"], "schema registry path")


def _validate_project_profile(document: Mapping[str, Any]) -> None:
    _require_exact_fields(
        document,
        required={
            "schema_version",
            "id",
            "workspaces",
            "instructions",
            "skills",
            "test_entries",
            "command_allowlists",
            "external_state",
        },
        optional=set(),
        context="project profile",
    )
    if document["schema_version"] != "herdr-flow.project-profile@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported project-profile schema version",
        )
    _require_nonempty_string(document["id"], "project id")
    workspaces = document["workspaces"]
    if not isinstance(workspaces, dict) or not workspaces:
        raise ConfigurationError(
            "configuration_invalid", "project workspaces must be a non-empty mapping"
        )
    for name, workspace in workspaces.items():
        _require_nonempty_string(name, "workspace name")
        if not isinstance(workspace, dict):
            raise ConfigurationError(
                "configuration_invalid", "workspace definitions must be mappings"
            )
        _require_exact_fields(
            workspace,
            required={"responsibility"},
            optional=set(),
            context=f"workspace {name}",
        )
        _require_nonempty_string(
            workspace["responsibility"], "workspace responsibility"
        )

    _validate_resource_references(
        document["instructions"], workspaces, kind="instruction", require_id=False
    )
    _validate_resource_references(
        document["skills"], workspaces, kind="skill", require_id=True
    )
    _validate_resource_references(
        document["test_entries"], workspaces, kind="test entry", require_id=True
    )

    allowlists = document["command_allowlists"]
    if not isinstance(allowlists, dict):
        raise ConfigurationError(
            "configuration_invalid", "command allowlists must be a mapping"
        )
    _require_exact_fields(
        allowlists,
        required={"build", "test"},
        optional=set(),
        context="command allowlists",
    )
    for kind, commands in allowlists.items():
        if not isinstance(commands, list):
            raise ConfigurationError(
                "configuration_invalid", f"{kind} commands must be a list"
            )
        for command in commands:
            if (
                not isinstance(command, list)
                or not command
                or any(
                    not isinstance(argument, str) or not argument
                    for argument in command
                )
            ):
                raise ConfigurationError(
                    "configuration_invalid",
                    f"{kind} commands must be non-empty argument arrays",
                )
    if document["id"] == "spatial-runtime":
        build_commands = [tuple(command) for command in allowlists["build"]]
        required_build_commands = {
            ("just", "pack"),
            ("just", "build_runtime"),
        }
        if len(build_commands) != 2 or set(build_commands) != required_build_commands:
            raise ConfigurationError(
                "project_build_allowlist_invalid",
                "spatial-runtime build capabilities must be exactly just pack and just build_runtime",
            )

    external_state = document["external_state"]
    if not isinstance(external_state, list):
        raise ConfigurationError(
            "configuration_invalid", "external state declarations must be a list"
        )
    for index, declaration in enumerate(external_state):
        if not isinstance(declaration, dict):
            raise ConfigurationError(
                "configuration_invalid", "external state declarations must be mappings"
            )
        _require_exact_fields(
            declaration,
            required={"id", "workspace", "protocol", "obligations"},
            optional=set(),
            context=f"external state declaration {index}",
        )
        if declaration["workspace"] not in workspaces:
            raise ConfigurationError(
                "configuration_invalid",
                "external state declaration references an unknown workspace",
            )
        if not isinstance(declaration["obligations"], list) or any(
            not isinstance(item, str) or not item for item in declaration["obligations"]
        ):
            raise ConfigurationError(
                "configuration_invalid", "external state obligations must be strings"
            )


def _validate_resource_references(
    entries: Any,
    workspaces: Mapping[str, Any],
    *,
    kind: str,
    require_id: bool,
) -> None:
    if not isinstance(entries, list):
        raise ConfigurationError(
            "configuration_invalid", f"project {kind} references must be a list"
        )
    required = {"workspace", "path"} | ({"id"} if require_id else set())
    identities: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ConfigurationError(
                "configuration_invalid", f"project {kind} references must be mappings"
            )
        _require_exact_fields(
            entry,
            required=required,
            optional=set(),
            context=f"{kind} reference {index}",
        )
        if entry["workspace"] not in workspaces:
            raise ConfigurationError(
                "configuration_invalid", f"{kind} references an unknown workspace"
            )
        _require_confined_relative_path(entry["path"], f"{kind} path")
        identity = (
            entry["id"] if require_id else f"{entry['workspace']}:{entry['path']}"
        )
        _require_nonempty_string(identity, f"{kind} id")
        if identity in identities:
            raise ConfigurationError(
                "configuration_invalid", f"duplicate {kind} identity"
            )
        identities.add(identity)


def _require_nonempty_string(value: Any, context: str) -> None:
    if not isinstance(value, str) or not value:
        raise ConfigurationError(
            "configuration_invalid", f"{context} must be a non-empty string"
        )


def _require_unique_string_list(value: Any, context: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or any(not isinstance(item, str) or not item for item in value)
        or len(set(value)) != len(value)
    ):
        raise ConfigurationError(
            "configuration_invalid", f"{context} must be a unique string list"
        )
    return tuple(value)


def _require_confined_relative_path(value: Any, context: str) -> None:
    _require_nonempty_string(value, context)
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ConfigurationError(
            "configuration_invalid", f"{context} must be a confined relative path"
        )


def _parse_configuration_semver(value: Any, context: str) -> SemanticVersion:
    try:
        return SemanticVersion.parse(value)
    except ValueError as exc:
        raise ConfigurationError(
            "configuration_invalid", f"{context} must be canonical SemVer"
        ) from exc


def _validate_provider_overrides(
    document: Mapping[str, Any],
    defaults: Mapping[str, Any],
) -> None:
    _require_exact_fields(
        document,
        required={"schema_version", "providers"},
        optional=set(),
        context="provider overrides",
    )
    if document["schema_version"] != "herdr-flow.provider-overrides@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported provider-overrides schema version",
        )
    if not isinstance(document["providers"], dict):
        raise ConfigurationError(
            "configuration_invalid", "provider overrides providers must be a mapping"
        )
    for name, provider in document["providers"].items():
        if name not in defaults:
            raise ConfigurationError(
                "configuration_invalid",
                f"provider override has no portable default: {name}",
            )
        if not isinstance(provider, dict):
            raise ConfigurationError(
                "configuration_invalid", "provider override entries must be mappings"
            )
        _require_exact_fields(
            provider,
            required=set(),
            optional={
                "executable",
                "default_model",
                "default_permission_profile",
            },
            context=f"provider override entry {name}",
        )
        for field, value in provider.items():
            _require_nonempty_string(value, f"provider override {field}")
        if "executable" in provider and not Path(provider["executable"]).is_absolute():
            raise ConfigurationError(
                "configuration_invalid",
                "provider executable override must be an absolute path",
            )


def _validate_project_binding(document: Mapping[str, Any]) -> None:
    _require_exact_fields(
        document,
        required={
            "schema_version",
            "project",
            "workspaces",
            "scratch_roots",
            "device_selectors",
        },
        optional=set(),
        context="project binding",
    )
    if document["schema_version"] != "herdr-flow.project-binding@1":
        raise ConfigurationError(
            "configuration_unsupported_version",
            "unsupported project-binding schema version",
        )
    _require_nonempty_string(document["project"], "project binding identity")
    _validate_absolute_path_mapping(
        document["workspaces"], context="project binding workspaces", allow_empty=False
    )
    _validate_absolute_path_mapping(
        document["scratch_roots"],
        context="project binding scratch roots",
        allow_empty=True,
    )
    if not isinstance(document["device_selectors"], dict):
        raise ConfigurationError(
            "configuration_invalid",
            "project binding device selectors must be a mapping",
        )


def _validate_absolute_path_mapping(
    value: Any,
    *,
    context: str,
    allow_empty: bool,
) -> None:
    if not isinstance(value, dict) or (not value and not allow_empty):
        raise ConfigurationError(
            "configuration_invalid", f"{context} must be a mapping"
        )
    for name, path_value in value.items():
        _require_nonempty_string(name, f"{context} name")
        _require_nonempty_string(path_value, f"{context} path")
        if not Path(path_value).is_absolute():
            raise ConfigurationError(
                "configuration_invalid", f"{context} paths must be absolute"
            )


def _require_exact_fields(
    document: Mapping[str, Any],
    *,
    required: set[str],
    optional: set[str],
    context: str,
) -> None:
    fields = set(document)
    unknown = fields - required - optional
    if unknown:
        raise ConfigurationError(
            "configuration_unknown_field",
            f"{context} contains unknown fields: {', '.join(sorted(unknown))}",
        )
    missing = required - fields
    if missing:
        raise ConfigurationError(
            "configuration_missing_field",
            f"{context} is missing fields: {', '.join(sorted(missing))}",
        )


def _require_unique_identities(
    documents: Any,
    *,
    field: str,
    kind: str,
) -> None:
    seen: set[str] = set()
    for document in documents:
        identity = document[field]
        if identity in seen:
            raise ConfigurationError(
                "configuration_identity_conflict",
                f"duplicate {kind} identity: {identity}",
            )
        seen.add(identity)


def _require_filename_identity(path: Path, identity: str, *, suffix: str) -> None:
    if path.name != f"{identity}{suffix}":
        raise ConfigurationError(
            "configuration_identity_conflict",
            "configuration filename does not match its declared identity",
        )


_SECRET_FIELD_NAMES = {
    "access_key",
    "api_key",
    "api_token",
    "auth_token",
    "credential",
    "credentials",
    "password",
    "passphrase",
    "private_key",
    "secret",
    "secret_key",
    "secrets",
    "token",
    "tokens",
}


def _reject_embedded_credentials(documents: Any) -> None:
    for document in documents:
        _reject_embedded_credentials_in_value(document)


def _reject_embedded_credentials_in_value(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                isinstance(key, str)
                and key.lower().replace("-", "_") in _SECRET_FIELD_NAMES
            ):
                raise ConfigurationError(
                    "configuration_secret_forbidden",
                    "credentials and secret fields are forbidden in configuration",
                )
            _reject_embedded_credentials_in_value(item)
    elif isinstance(value, list):
        for item in value:
            _reject_embedded_credentials_in_value(item)
