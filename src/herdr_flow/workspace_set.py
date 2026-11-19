from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .configuration import ResolvedProject, ResolvedResource
from .digests import Sha256Digest, canonical_sha256
from .workspace import (
    CandidateManifest,
    GeneratedWriteReceipt,
    TaskOwnership,
    WorkspaceBaseline,
    WorkspaceInspector,
    WorkspaceSafetyError,
)


@dataclass(frozen=True, slots=True)
class WorkspaceMember:
    name: str
    baseline: WorkspaceBaseline
    writable_target: bool


@dataclass(frozen=True, slots=True)
class ResourcePin:
    kind: str
    id: str
    workspace: str
    relative_path: str
    realpath: Path
    digest: Sha256Digest


@dataclass(frozen=True, slots=True)
class WorkspaceSetBaseline:
    project: str
    project_digest: Sha256Digest
    target_workspace: str
    workspaces: tuple[WorkspaceMember, ...]
    resources: tuple[ResourcePin, ...]
    command_allowlists: Mapping[str, tuple[tuple[str, ...], ...]]

    def member(self, name: str) -> WorkspaceMember:
        for member in self.workspaces:
            if member.name == name:
                return member
        raise WorkspaceSafetyError(
            "workspace_not_found", f"logical workspace is not frozen: {name}"
        )


@dataclass(frozen=True, slots=True)
class RoleWorkspaceProjection:
    role: str
    readable_workspaces: tuple[str, ...]
    readable_workspace_roots: tuple[Path, ...]
    writable_target_paths: tuple[str, ...]
    writable_generated_roots: tuple[str, ...]
    git_pathspec: tuple[str, ...]
    resources: tuple[ResourcePin, ...]
    capabilities: tuple[str, ...]
    writable_local_roots: tuple[Path, ...]
    allowed_commands: tuple[tuple[str, ...], ...]
    teardown_required: bool


@dataclass(frozen=True, slots=True)
class RolePolicy:
    requires_ownership: bool
    resource_kinds: frozenset[str]
    capabilities: tuple[str, ...]
    writes_owned_paths: bool = False
    writes_generated_roots: bool = False
    receives_git_pathspec: bool = False
    receives_test_local_roots: bool = False
    allowlist_key: str | None = None
    teardown_required: bool = False


ROLE_POLICIES: Mapping[str, RolePolicy] = {
    "analyzer": RolePolicy(
        False, frozenset({"instruction", "skill"}), ("read_source",)
    ),
    "developer": RolePolicy(
        True,
        frozenset({"instruction"}),
        ("read_source", "write_exact_paths", "run_allowlisted"),
        writes_owned_paths=True,
        writes_generated_roots=True,
        allowlist_key="build",
    ),
    "reviewer": RolePolicy(False, frozenset({"instruction"}), ("read_source",)),
    "tester": RolePolicy(
        False,
        frozenset({"instruction", "test_entry"}),
        ("read_source", "run_controlled_tests"),
        writes_generated_roots=True,
        receives_test_local_roots=True,
        allowlist_key="test",
        teardown_required=True,
    ),
    "committer": RolePolicy(
        True,
        frozenset(),
        ("inspect_git", "stage_exact_paths", "commit_once"),
        receives_git_pathspec=True,
    ),
}


class WorkspaceSetInspector:
    @staticmethod
    def identity_digest(baseline: WorkspaceSetBaseline) -> Sha256Digest:
        """Return the canonical identity of one admitted Workspace Set."""

        return canonical_sha256(
            {
                "schema": "herdr-flow.workspace-set-identity@1",
                "project": baseline.project,
                "project_digest": str(baseline.project_digest),
                "target_workspace": baseline.target_workspace,
                "workspaces": [
                    {
                        "name": member.name,
                        "writable_target": member.writable_target,
                        "baseline": {
                            "root": str(member.baseline.root),
                            "repository_id": str(member.baseline.repository_id),
                            "root_device": member.baseline.root_device,
                            "root_inode": member.baseline.root_inode,
                            "head": member.baseline.head,
                            "branch": member.baseline.branch,
                            "index_digest": str(member.baseline.index_digest),
                            "staged": list(member.baseline.staged),
                            "unstaged": list(member.baseline.unstaged),
                            "untracked": list(member.baseline.untracked),
                            "ignored": list(member.baseline.ignored),
                            "caller_snapshots": [
                                {
                                    "category": snapshot.category,
                                    "path": snapshot.path,
                                    "mode": snapshot.mode,
                                    "digest": snapshot.digest,
                                }
                                for snapshot in member.baseline.caller_snapshots
                            ],
                            "generated_roots": list(member.baseline.generated_roots),
                            "generated_digest": str(member.baseline.generated_digest),
                            "generated_root_digests": [
                                [path, str(digest)]
                                for path, digest in member.baseline.generated_root_digests
                            ],
                            "sensitive_paths": list(member.baseline.sensitive_paths),
                        },
                    }
                    for member in baseline.workspaces
                ],
                "resources": [
                    {
                        "kind": resource.kind,
                        "id": resource.id,
                        "workspace": resource.workspace,
                        "relative_path": resource.relative_path,
                        "realpath": str(resource.realpath),
                        "digest": str(resource.digest),
                    }
                    for resource in baseline.resources
                ],
                "command_allowlists": {
                    name: [list(command) for command in commands]
                    for name, commands in sorted(baseline.command_allowlists.items())
                },
            }
        )

    @classmethod
    def admit(
        cls,
        project: ResolvedProject,
        *,
        target_workspace: str = "target",
        generated_roots: tuple[str, ...] = (),
        sensitive_paths: tuple[str, ...] = (),
    ) -> WorkspaceSetBaseline:
        if target_workspace not in project.workspaces:
            raise WorkspaceSafetyError(
                "workspace_not_found",
                "resolved project does not contain the target workspace",
            )
        cls._validate_workspace_roots(
            {name: workspace.realpath for name, workspace in project.workspaces.items()}
        )
        resources = cls._resource_pins(project)
        target_resource_paths = tuple(
            resource.relative_path
            for resource in resources
            if resource.workspace == target_workspace
        )
        members = tuple(
            WorkspaceMember(
                name=name,
                baseline=WorkspaceInspector.admit(
                    workspace.realpath,
                    generated_roots=(
                        generated_roots if name == target_workspace else ()
                    ),
                    sensitive_paths=(
                        (*sensitive_paths, *target_resource_paths)
                        if name == target_workspace
                        else ()
                    ),
                ),
                writable_target=name == target_workspace,
            )
            for name, workspace in sorted(project.workspaces.items())
        )
        return WorkspaceSetBaseline(
            project=project.project,
            project_digest=project.effective_digest,
            target_workspace=target_workspace,
            workspaces=members,
            resources=resources,
            command_allowlists=project.command_allowlists,
        )

    @classmethod
    def verify(
        cls,
        baseline: WorkspaceSetBaseline,
        project: ResolvedProject,
        ownership: TaskOwnership | None,
        candidate: CandidateManifest | None,
        *,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> None:
        if (
            project.project != baseline.project
            or project.effective_digest != baseline.project_digest
        ):
            raise WorkspaceSafetyError(
                "project_profile_drift", "resolved Project Profile changed"
            )
        target = baseline.member(baseline.target_workspace)
        WorkspaceInspector.verify(
            target.baseline,
            ownership,
            candidate,
            generated_receipt=generated_receipt,
        )
        for member in baseline.workspaces:
            if member.writable_target:
                continue
            observed = WorkspaceInspector.admit(member.baseline.root)
            if observed != member.baseline:
                raise WorkspaceSafetyError(
                    "support_workspace_drift",
                    "read-only support workspace changed after admission",
                    {"workspace": member.name},
                )
        observed_resources = cls._resource_pins(project)
        if observed_resources != baseline.resources:
            raise WorkspaceSafetyError(
                "selected_resource_drift",
                "selected instruction, Skill, or test entry changed",
            )

    @staticmethod
    def project_role(
        baseline: WorkspaceSetBaseline,
        role: str,
        *,
        ownership: TaskOwnership | None = None,
        attempt_root: Path | None = None,
        scratch_roots: tuple[Path, ...] = (),
        cache_roots: tuple[Path, ...] = (),
        evidence_roots: tuple[Path, ...] = (),
    ) -> RoleWorkspaceProjection:
        policy = ROLE_POLICIES.get(role)
        if policy is None:
            raise WorkspaceSafetyError(
                "role_projection_invalid", f"unsupported role projection: {role}"
            )
        target = baseline.member(baseline.target_workspace)
        if policy.requires_ownership and ownership is None:
            raise WorkspaceSafetyError(
                "role_projection_invalid", f"{role} requires frozen task ownership"
            )
        if ownership is not None and ownership.root != target.baseline.root:
            raise WorkspaceSafetyError(
                "role_projection_invalid", "task ownership belongs to another target"
            )
        local_roots = WorkspaceSetInspector._normalize_local_roots(
            baseline,
            (
                *((attempt_root,) if attempt_root is not None else ()),
                *(scratch_roots if policy.receives_test_local_roots else ()),
                *(cache_roots if policy.receives_test_local_roots else ()),
                *(evidence_roots if policy.receives_test_local_roots else ()),
            ),
        )

        return RoleWorkspaceProjection(
            role=role,
            readable_workspaces=(baseline.target_workspace,),
            readable_workspace_roots=(target.baseline.root,),
            writable_target_paths=(
                ownership.paths
                if policy.writes_owned_paths and ownership is not None
                else ()
            ),
            writable_generated_roots=(
                target.baseline.generated_roots if policy.writes_generated_roots else ()
            ),
            git_pathspec=(
                ownership.paths
                if policy.receives_git_pathspec and ownership is not None
                else ()
            ),
            resources=tuple(
                resource
                for resource in baseline.resources
                if resource.kind in policy.resource_kinds
            ),
            capabilities=policy.capabilities,
            writable_local_roots=local_roots,
            allowed_commands=(
                baseline.command_allowlists.get(policy.allowlist_key, ())
                if policy.allowlist_key is not None
                else ()
            ),
            teardown_required=policy.teardown_required,
        )

    @staticmethod
    def _normalize_local_roots(
        baseline: WorkspaceSetBaseline, roots: tuple[Path, ...]
    ) -> tuple[Path, ...]:
        normalized: list[Path] = []
        workspace_roots = tuple(member.baseline.root for member in baseline.workspaces)
        for value in roots:
            path = Path(value)
            if not path.is_absolute():
                raise WorkspaceSafetyError(
                    "role_projection_invalid", "local writable roots must be absolute"
                )
            path = path.resolve(strict=False)
            if any(
                path == root or root in path.parents or path in root.parents
                for root in workspace_roots
            ):
                raise WorkspaceSafetyError(
                    "role_projection_invalid",
                    "local scratch, cache, evidence, and Attempt roots cannot be inside repositories",
                )
            normalized.append(path)
        if len(set(normalized)) != len(normalized):
            raise WorkspaceSafetyError(
                "role_projection_invalid", "local writable roots cannot alias"
            )
        return tuple(normalized)

    @staticmethod
    def _resource_pins(project: ResolvedProject) -> tuple[ResourcePin, ...]:
        groups: tuple[tuple[str, tuple[ResolvedResource, ...]], ...] = (
            ("instruction", project.instructions),
            ("skill", project.skills),
            ("test_entry", project.test_entries),
        )
        pins: list[ResourcePin] = []
        for kind, resources in groups:
            for resource in resources:
                try:
                    digest = Sha256Digest.from_bytes(resource.realpath.read_bytes())
                except OSError as exc:
                    raise WorkspaceSafetyError(
                        "selected_resource_drift",
                        "selected resource is no longer a readable regular file",
                        {"path": str(resource.realpath)},
                    ) from exc
                if digest != resource.digest:
                    raise WorkspaceSafetyError(
                        "selected_resource_drift",
                        "selected resource bytes differ from resolved configuration",
                        {"path": str(resource.realpath)},
                    )
                pins.append(
                    ResourcePin(
                        kind=kind,
                        id=resource.id,
                        workspace=resource.workspace,
                        relative_path=resource.relative_path,
                        realpath=resource.realpath,
                        digest=digest,
                    )
                )
        return tuple(
            sorted(
                pins,
                key=lambda pin: (
                    pin.kind.encode("utf-8"),
                    pin.workspace.encode("utf-8"),
                    pin.relative_path.encode("utf-8"),
                ),
            )
        )

    @staticmethod
    def _validate_workspace_roots(workspaces: Mapping[str, Path]) -> None:
        resolved = {
            name: path.resolve(strict=True) for name, path in workspaces.items()
        }
        folded: dict[str, str] = {}
        for name, path in resolved.items():
            key = str(path).casefold()
            if key in folded:
                raise WorkspaceSafetyError(
                    "workspace_identity_conflict",
                    "logical workspaces alias under filesystem case rules",
                    {"workspace": name, "other_workspace": folded[key]},
                )
            folded[key] = name
        items = tuple(resolved.items())
        for index, (left_name, left) in enumerate(items):
            for right_name, right in items[index + 1 :]:
                if left in right.parents or right in left.parents:
                    raise WorkspaceSafetyError(
                        "workspace_identity_conflict",
                        "logical workspace roots cannot nest",
                        {"workspace": left_name, "other_workspace": right_name},
                    )
