from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from .canonical import canonical_json_bytes
from .acceptance import (
    AcceptanceError,
    AcceptanceManifest,
    capture_repository_acceptance_inputs,
)
from .digests import Sha256Digest, canonical_sha256
from .herdr_protocol import PINNED_CORE_VERSION, PINNED_SCHEMA_SHA256
from .identities import ExitCode


DEPLOYMENT_PLAN_SCHEMA = "herdr-flow.deployment-plan@1"
SUPPORTED_SYSTEM = "darwin"
SUPPORTED_ARCHITECTURE = "arm64"
SUPPORTED_PYTHON_MINORS = {(3, 11), (3, 12)}


class DeploymentError(RuntimeError):
    def __init__(self, reason_code: str, message: str, *, exit_code: ExitCode) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.exit_code = exit_code


@dataclass(frozen=True, slots=True)
class DeploymentHost:
    system: str
    architecture: str
    python_version: tuple[int, int, int]

    @classmethod
    def current(cls) -> "DeploymentHost":
        return cls(
            system=platform.system().lower(),
            architecture=platform.machine().lower(),
            python_version=(
                sys.version_info.major,
                sys.version_info.minor,
                sys.version_info.micro,
            ),
        )


@dataclass(frozen=True, slots=True)
class DeploymentPaths:
    home: Path
    data_home: Path
    state_home: Path
    config_home: Path
    bin_root: Path
    managed_template_root: Path

    @classmethod
    def isolated(cls, home: Path) -> "DeploymentPaths":
        home = home.absolute()
        return cls(
            home=home,
            data_home=home / ".local" / "share",
            state_home=home / ".local" / "state",
            config_home=home / ".config",
            bin_root=home / ".local" / "bin",
            managed_template_root=home / ".config" / "herdr-core" / "templates",
        )

    @classmethod
    def from_environment(cls) -> "DeploymentPaths":
        home_value = os.environ.get("HOME")
        if not home_value:
            raise DeploymentError(
                "deployment_home_missing",
                "HOME is required for per-user deployment",
                exit_code=ExitCode.READINESS,
            )
        home = Path(home_value).absolute()
        data_home = Path(
            os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share"))
        ).absolute()
        state_home = Path(
            os.environ.get("XDG_STATE_HOME", str(home / ".local" / "state"))
        ).absolute()
        config_home = Path(
            os.environ.get("XDG_CONFIG_HOME", str(home / ".config"))
        ).absolute()
        managed_root = Path(
            os.environ.get(
                "HERDR_CONFIG_DIR", str(config_home / "herdr-core")
            )
        ).absolute() / "templates"
        return cls(
            home=home,
            data_home=data_home,
            state_home=state_home,
            config_home=config_home,
            bin_root=home / ".local" / "bin",
            managed_template_root=managed_root,
        )

    @property
    def install_root(self) -> Path:
        return self.data_home / "herdr-flow"

    @property
    def releases_root(self) -> Path:
        return self.install_root / "releases"

    @property
    def current_link(self) -> Path:
        return self.install_root / "current"

    @property
    def stable_executable(self) -> Path:
        return self.bin_root / "herdr-flow"

    @property
    def deployment_state_root(self) -> Path:
        return self.state_home / "herdr-flow"

    @property
    def operations_root(self) -> Path:
        return self.deployment_state_root / "deployments"

    @property
    def lock_path(self) -> Path:
        return self.deployment_state_root / "deployment.lock"

    @property
    def active_receipt_path(self) -> Path:
        return self.deployment_state_root / "active-receipt.json"


@dataclass(frozen=True, slots=True)
class DeploymentRequest:
    repository: Path
    paths: DeploymentPaths
    dry_run: bool = False
    allow_dirty: bool = False


@dataclass(frozen=True, slots=True)
class ManagedTemplatePlan:
    relative_path: str
    source: Path
    destination: Path
    source_digest: str
    prior_digest: str | None

    def to_record(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "source_digest": self.source_digest,
            "prior_digest": self.prior_digest,
        }


@dataclass(frozen=True, slots=True)
class DeploymentPlan:
    schema: str
    source_revision: str
    version: str
    release_id: str
    release_digest: str
    release_kind: str
    dirty_manifest_digest: str | None
    unattended_eligible: bool
    repository: Path
    paths: DeploymentPaths
    release_files: tuple[tuple[str, str], ...]
    managed_templates: tuple[ManagedTemplatePlan, ...]

    def to_record(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_revision": self.source_revision,
            "version": self.version,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "release_kind": self.release_kind,
            "dirty_manifest_digest": self.dirty_manifest_digest,
            "unattended_eligible": self.unattended_eligible,
            "release_files": [
                {"path": path, "digest": digest}
                for path, digest in self.release_files
            ],
            "managed_templates": [
                template.to_record() for template in self.managed_templates
            ],
        }


@dataclass(frozen=True, slots=True)
class DeploymentResult:
    schema: str
    status: str
    operation_id: str | None
    release_id: str
    receipt: Path
    manual_core_reload_required: bool


class ReleaseBuilder(Protocol):
    def materialize(self, plan: DeploymentPlan, destination: Path) -> None: ...


class OfflineReleaseBuilder:
    """Materialize one self-contained release using only the locked uv cache."""

    CORE_SCHEMA_SHA256 = PINNED_SCHEMA_SHA256

    def materialize(self, plan: DeploymentPlan, destination: Path) -> None:
        uv = shutil.which("uv")
        if uv is None:
            raise DeploymentError(
                "offline_builder_unavailable",
                "uv is required for an offline release build",
                exit_code=ExitCode.READINESS,
            )
        environment = os.environ.copy()
        environment.pop("PYTHONHOME", None)
        environment.pop("PYTHONPATH", None)
        environment.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "UV_OFFLINE": "1",
                "UV_PYTHON_DOWNLOADS": "never",
            }
        )
        self._run([uv, "lock", "--check", "--offline"], cwd=plan.repository, env=environment)
        wheels = destination / "package" / "wheels"
        wheels.mkdir(mode=0o755, parents=True)
        self._run(
            [uv, "build", "--wheel", "--offline", "--out-dir", str(wheels)],
            cwd=plan.repository,
            env=environment,
        )
        candidates = tuple(wheels.glob("herdr_flow-*.whl"))
        if len(candidates) != 1:
            raise DeploymentError(
                "offline_build_invalid",
                "offline build did not produce exactly one herdr-flow wheel",
                exit_code=ExitCode.READINESS,
            )
        wheel = candidates[0]
        self._run(
            [
                uv,
                "venv",
                "--relocatable",
                "--python",
                sys.executable,
                "--no-python-downloads",
                str(destination / "venv"),
            ],
            cwd=destination,
            env=environment,
        )
        python = destination / "venv" / "bin" / "python"
        self._run(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(python),
                "--offline",
                str(wheel),
            ],
            cwd=destination,
            env=environment,
        )
        shutil.copytree(
            plan.repository / "config" / "herdr-flow",
            destination / "config" / "herdr-flow",
        )
        shutil.copytree(
            plan.repository / "config" / "herdr-core",
            destination / "config" / "herdr-core",
        )
        shutil.copy2(plan.repository / "uv.lock", destination / "package" / "uv.lock")
        shutil.copy2(
            plan.repository / "acceptance-manifest.json",
            destination / "package" / "acceptance-manifest.json",
        )
        (destination / "package" / "release-input.json").write_bytes(
            canonical_json_bytes(plan.to_record())
        )
        uv_version = self._run(
            [uv, "--version"], cwd=destination, env=environment
        ).stdout.strip()
        config_files = [
            {"path": path, "digest": digest}
            for path, digest in plan.release_files
            if path.startswith("config/herdr-flow/")
        ]
        config_digest = str(canonical_sha256({"files": config_files}))
        wheel_digest = str(Sha256Digest.from_bytes(wheel.read_bytes()))
        lock_digest = str(
            Sha256Digest.from_bytes((plan.repository / "uv.lock").read_bytes())
        )
        compatibility = {
            "schema": "herdr-flow.compatibility-manifest@1",
            "release_id": plan.release_id,
            "release_digest": plan.release_digest,
            "release_kind": plan.release_kind,
            "source_revision": plan.source_revision,
            "host": {"system": "darwin", "architecture": "arm64"},
            "python": {"min": "3.11", "max_exclusive": "3.13"},
            "state_formats": {
                "readable": ["herdr-flow.run-state@1"],
                "writable": ["herdr-flow.run-state@1"],
            },
            "core_compatibility": [
                {
                    "version": PINNED_CORE_VERSION,
                    "protocol_generation": 1,
                    "schema_sha256": self.CORE_SCHEMA_SHA256,
                }
            ],
            "dependency_lock_digest": lock_digest,
            "wheel_digest": wheel_digest,
            "config_schema_set_digest": config_digest,
            "builder": {
                "name": "uv",
                "version": uv_version,
                "binary_digest": str(
                    Sha256Digest.from_bytes(Path(uv).resolve().read_bytes())
                ),
            },
            "bundled_files": [
                {"path": path, "digest": digest}
                for path, digest in plan.release_files
            ],
        }
        compatibility_path = destination / "compatibility-manifest.json"
        compatibility_path.write_bytes(canonical_json_bytes(compatibility))
        compatibility_digest = str(
            Sha256Digest.from_bytes(compatibility_path.read_bytes())
        )
        module_result = self._run(
            [
                str(python),
                "-c",
                "import pathlib, herdr_flow; print(pathlib.Path(herdr_flow.__file__).parent)",
            ],
            cwd=destination,
            env=environment,
        )
        module_root = Path(module_result.stdout.strip()).resolve(strict=True)
        try:
            module_root.relative_to((destination / "venv").resolve(strict=True))
        except ValueError as error:
            raise DeploymentError(
                "offline_build_invalid",
                "installed package escaped the staged virtual environment",
                exit_code=ExitCode.READINESS,
            ) from error
        metadata = {
            "schema": "herdr-flow.installed-release@1",
            "build_digest": plan.release_digest,
            "compatibility_manifest_digest": compatibility_digest,
            "config_schema_set_digest": config_digest,
            "core_compatibility": compatibility["core_compatibility"],
            "dependency_lock_digest": lock_digest,
            "release_kind": plan.release_kind,
            "source_revision": plan.source_revision,
            "state_formats": compatibility["state_formats"],
            "wheel_digest": wheel_digest,
        }
        (module_root / "_release.json").write_bytes(canonical_json_bytes(metadata))
        version_result = self._run(
            [str(destination / "venv" / "bin" / "herdr-flow"), "--version", "--json"],
            cwd=destination,
            env=environment,
        )
        try:
            reported = json.loads(version_result.stdout)
        except json.JSONDecodeError as error:
            raise DeploymentError(
                "offline_build_invalid",
                "staged release version output is invalid",
                exit_code=ExitCode.READINESS,
            ) from error
        if (
            not isinstance(reported, dict)
            or reported.get("build_digest") != plan.release_digest
            or reported.get("compatibility_manifest_digest") != compatibility_digest
        ):
            raise DeploymentError(
                "offline_build_invalid",
                "staged release did not report its exact build identity",
                exit_code=ExitCode.READINESS,
            )

    @staticmethod
    def _run(
        command: list[str], *, cwd: Path, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            check=False,
            text=True,
        )
        if result.returncode != 0:
            raise DeploymentError(
                "offline_build_failed",
                "offline release build command failed",
                exit_code=ExitCode.READINESS,
            )
        return result


class DeploymentManager:
    """Own deployment policy while keeping preflight completely read-only."""

    def __init__(
        self,
        *,
        host: DeploymentHost | None = None,
        fault_hook: Callable[[str, Path], None] | None = None,
    ) -> None:
        self.host = host or DeploymentHost.current()
        self._fault_hook = fault_hook

    def preflight(self, request: DeploymentRequest) -> DeploymentPlan:
        self._validate_host()
        repository = self._validate_repository(request.repository)
        self._validate_paths(request.paths)
        version = self._read_version(repository)
        acceptance_digest, accepted_source_revision = (
            self._validate_acceptance_manifest(repository)
        )
        repository_revision = self._git(repository, "rev-parse", "HEAD").strip()
        source_revision = accepted_source_revision or repository_revision
        dirty_entries = self._dirty_entries(repository)
        if dirty_entries and not request.allow_dirty:
            raise DeploymentError(
                "release_dirty",
                "release-relevant inputs are dirty; use --allow-dirty for an explicit development release",
                exit_code=ExitCode.READINESS,
            )
        dirty_manifest_digest = (
            str(canonical_sha256({"entries": list(dirty_entries)}))
            if dirty_entries
            else None
        )
        release_files = self._release_files(repository)
        release_record: dict[str, Any] = {
            "schema": "herdr-flow.release-input@1",
            "source_revision": source_revision,
            "version": version,
            "acceptance_manifest_digest": acceptance_digest,
            "files": [
                {"path": path, "digest": digest}
                for path, digest in release_files
            ],
            "dirty_manifest_digest": dirty_manifest_digest,
        }
        release_digest = str(canonical_sha256(release_record))
        short_digest = release_digest.removeprefix("sha256:")[:16]
        release_kind = "development" if dirty_entries else "clean"
        release_id = (
            f"{version}-{short_digest}"
            if release_kind == "clean"
            else f"{version}-dev-{short_digest}"
        )
        templates = self._managed_templates(repository, request.paths)
        return DeploymentPlan(
            schema=DEPLOYMENT_PLAN_SCHEMA,
            source_revision=source_revision,
            version=version,
            release_id=release_id,
            release_digest=release_digest,
            release_kind=release_kind,
            dirty_manifest_digest=dirty_manifest_digest,
            unattended_eligible=release_kind == "clean",
            repository=repository,
            paths=request.paths,
            release_files=release_files,
            managed_templates=templates,
        )

    def deploy(
        self,
        request: DeploymentRequest,
        *,
        builder: ReleaseBuilder | None = None,
    ) -> DeploymentResult:
        self._validate_host()
        self._validate_repository(request.repository)
        self._validate_paths(request.paths)
        if request.dry_run:
            plan = self.preflight(request)
            return DeploymentResult(
                schema="herdr-flow.deployment-result@1",
                status="planned",
                operation_id=None,
                release_id=plan.release_id,
                receipt=Path(),
                manual_core_reload_required=True,
            )
        with self._deployment_lock(request.paths):
            self._reconcile_abandoned(request.paths)
            plan = self.preflight(request)
            try:
                return self._execute_deploy(plan, builder or OfflineReleaseBuilder())
            except Exception:
                self._reconcile_abandoned(request.paths)
                raise

    def recover(
        self,
        *,
        paths: DeploymentPaths,
        operation_id: str,
        mode: str,
    ) -> DeploymentResult:
        self._validate_host()
        self._validate_paths(paths)
        if mode not in {"complete", "rollback"}:
            raise DeploymentError(
                "recovery_mode_invalid",
                "recovery mode must be complete or rollback",
                exit_code=ExitCode.USAGE,
            )
        operation_path = self._operation_path(paths, operation_id)
        with self._deployment_lock(paths):
            journal = self._read_journal(operation_path)
            if journal.get("status") == "completed":
                receipt = operation_path / "receipt.json"
                if not receipt.is_file():
                    self._inspection_failure("completed deployment receipt is missing")
                return self._result_from_journal(journal, receipt)
            if mode == "rollback":
                return self._recover_activated_rollback(paths, operation_path, journal)
            return self._recover_activated_complete(paths, operation_path, journal)

    def rollback(
        self,
        *,
        paths: DeploymentPaths,
        target: str,
        unattended: bool = False,
    ) -> DeploymentResult:
        self._validate_host()
        self._validate_paths(paths)
        with self._deployment_lock(paths):
            self._reconcile_abandoned(paths)
            target_receipt = self._select_target_receipt(paths, target)
            if (
                unattended
                and target_receipt.get("release_kind") == "development"
            ):
                raise DeploymentError(
                    "development_release_unattended",
                    "development releases require explicit attended selection",
                    exit_code=ExitCode.READINESS,
                )
            self._active_owned_templates(paths)
            return self._execute_rollback(paths, target_receipt)

    def doctor(self, *, paths: DeploymentPaths) -> dict[str, Any]:
        """Inspect deployment state without creating a directory or lock file."""

        if not paths.deployment_state_root.exists() and not paths.current_link.exists():
            return {
                "schema": "herdr-flow.deployment-doctor@1",
                "status": "not_installed",
                "reason_codes": ["deployment_not_installed"],
                "current_release_id": None,
                "pending_operation_ids": [],
                "managed_templates": [],
            }
        reasons: set[str] = set()
        pending: list[str] = []
        current_target: str | None = None
        current_release_id: str | None = None
        managed: list[dict[str, str]] = []
        try:
            current_target = self._read_link(paths.current_link)
            if current_target is None or not current_target.startswith("releases/"):
                reasons.add("current_release_invalid")
            else:
                current_release_id = current_target.removeprefix("releases/")
            owned = self._active_owned_templates(paths)
            for relative, expected in sorted(owned.items()):
                observed = self._file_digest(paths.managed_template_root / relative)
                status = "ok" if observed == expected else "changed"
                if observed != expected:
                    reasons.add("managed_template_user_edit")
                managed.append({"identity": relative, "status": status})
            pointer = self._read_optional_json(paths.active_receipt_path)
            if isinstance(pointer, dict):
                receipt_value = pointer.get("receipt")
                if isinstance(receipt_value, str):
                    receipt = self._read_optional_json(
                        paths.deployment_state_root / receipt_value
                    )
                    if isinstance(receipt, dict):
                        digest = receipt.get("release_digest")
                        if isinstance(digest, str) and current_release_id is not None:
                            self._validate_retained_release(
                                paths.releases_root / current_release_id,
                                expected_digest=digest,
                            )
            if paths.operations_root.exists():
                for operation in sorted(paths.operations_root.iterdir()):
                    if not operation.is_dir() or operation.is_symlink():
                        reasons.add("deployment_state_ambiguous")
                        continue
                    journal_path = operation / "journal.json"
                    if not journal_path.exists():
                        reasons.add("deployment_state_ambiguous")
                        continue
                    journal = self._read_journal(operation)
                    if journal.get("status") not in {"completed", "rolled_back"}:
                        pending.append(operation.name)
                        reasons.add(
                            "deployment_recovery_required"
                            if self._journal_is_activated(paths, journal)
                            else "deployment_abandoned"
                        )
            if self._lock_is_busy(paths):
                reasons.add("deployment_busy")
        except DeploymentError as error:
            reasons.add(error.reason_code)
        status = "ready" if not reasons else "inspection_only"
        return {
            "schema": "herdr-flow.deployment-doctor@1",
            "status": status,
            "reason_codes": sorted(reasons),
            "current_release_id": current_release_id,
            "pending_operation_ids": pending,
            "managed_templates": managed,
        }

    def create_support_bundle(
        self, *, paths: DeploymentPaths, output: Path
    ) -> dict[str, Any]:
        doctor = self.doctor(paths=paths)
        receipts: list[dict[str, Any]] = []
        if paths.operations_root.exists():
            for operation in sorted(paths.operations_root.iterdir()):
                receipt = self._read_optional_json(operation / "receipt.json")
                if not isinstance(receipt, dict):
                    continue
                receipts.append(
                    {
                        "operation_id": receipt.get("operation_id"),
                        "action": receipt.get("action"),
                        "outcome": receipt.get("outcome"),
                        "activated": receipt.get("activated"),
                        "release_id": receipt.get("release_id"),
                        "release_digest": receipt.get("release_digest"),
                        "release_kind": receipt.get("release_kind"),
                        "managed_templates": [
                            {
                                "identity": item.get("relative_path"),
                                "installed_digest": item.get("installed_digest"),
                                "previous_digest": item.get("previous_digest"),
                            }
                            for item in receipt.get("managed_templates", [])
                            if isinstance(item, dict)
                        ],
                    }
                )
        receipts_record = {
            "schema": "herdr-flow.support-receipts@1",
            "receipts": receipts,
        }
        manifest_without_digest: dict[str, Any] = {
            "schema": "herdr-flow.support-bundle@1",
            "files": {
                "deployment-doctor.json": str(canonical_sha256(doctor)),
                "receipts.json": str(canonical_sha256(receipts_record)),
            },
            "redaction": "strict_allowlist",
        }
        manifest = dict(manifest_without_digest)
        manifest["bundle_digest"] = str(canonical_sha256(manifest_without_digest))
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{output.name}.tmp-", dir=output.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for name, record in (
                    ("deployment-doctor.json", doctor),
                    ("manifest.json", manifest),
                    ("receipts.json", receipts_record),
                ):
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.external_attr = 0o600 << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, canonical_json_bytes(record))
            os.chmod(temporary, 0o600)
            self._sync_file(temporary)
            os.replace(temporary, output)
            self._sync_directory(output.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return manifest

    def diagnose(
        self, *, paths: DeploymentPaths, operation_id: str
    ) -> dict[str, Any]:
        operation_path = self._operation_path(paths, operation_id)
        journal = self._read_journal(operation_path)
        activated = self._journal_is_activated(paths, journal)
        status = journal.get("status")
        if status in {"completed", "rolled_back"}:
            reason_code = None
            recovery_options: list[str] = []
        elif activated:
            reason_code = "deployment_recovery_required"
            recovery_options = ["complete", "rollback"]
        else:
            reason_code = "deployment_abandoned"
            recovery_options = ["automatic_on_next_transaction"]
        return {
            "schema": "herdr-flow.deployment-diagnosis@1",
            "operation_id": operation_id,
            "action": journal.get("action"),
            "status": status,
            "reason_code": reason_code,
            "release_id": journal.get("release_id"),
            "activated": activated,
            "recovery_options": recovery_options,
            "managed_template_identities": [
                item.get("relative_path")
                for item in journal.get("templates", [])
                if isinstance(item, dict)
            ],
        }

    def gc_plan(self, *, paths: DeploymentPaths) -> dict[str, Any]:
        referenced: set[str] = set()
        current = self._read_link(paths.current_link)
        if isinstance(current, str) and current.startswith("releases/"):
            referenced.add(current.removeprefix("releases/"))
        if paths.operations_root.exists():
            for operation in sorted(paths.operations_root.iterdir()):
                if not operation.is_dir() or operation.is_symlink():
                    self._inspection_failure("unknown deployment state blocks GC")
                journal = self._read_journal(operation)
                release_id = journal.get("release_id")
                if not isinstance(release_id, str):
                    self._inspection_failure("deployment release reference is invalid")
                receipt = self._read_optional_json(operation / "receipt.json")
                if journal.get("status") not in {"completed", "rolled_back"}:
                    referenced.add(release_id)
                if isinstance(receipt, dict):
                    referenced.add(release_id)
        releases: list[str] = []
        if paths.releases_root.exists():
            for release in sorted(paths.releases_root.iterdir()):
                if not release.is_dir() or release.is_symlink():
                    self._inspection_failure("unknown release entry blocks GC")
                releases.append(release.name)
        eligible = sorted(set(releases) - referenced)
        ineligible = sorted(set(releases) & referenced)
        record: dict[str, Any] = {
            "schema": "herdr-flow.gc-plan@1",
            "eligible_release_ids": eligible,
            "ineligible_release_ids": ineligible,
        }
        record["plan_digest"] = str(canonical_sha256(record))
        return record

    def gc_apply(
        self, *, paths: DeploymentPaths, plan_digest: str
    ) -> dict[str, Any]:
        try:
            Sha256Digest.parse(plan_digest)
        except ValueError as error:
            raise DeploymentError(
                "gc_plan_invalid",
                "GC plan digest is invalid",
                exit_code=ExitCode.USAGE,
            ) from error
        with self._deployment_lock(paths):
            self._reconcile_abandoned(paths)
            plan = self.gc_plan(paths=paths)
            if plan["plan_digest"] != plan_digest:
                raise DeploymentError(
                    "gc_plan_changed",
                    "GC eligibility changed; run dry-run again",
                    exit_code=ExitCode.BUSY,
                )
            removed: list[str] = []
            for release_id in plan["eligible_release_ids"]:
                release = paths.releases_root / release_id
                if release.parent != paths.releases_root or release.is_symlink():
                    self._inspection_failure("GC release target is unsafe")
                self._remove_release(release)
                removed.append(release_id)
            if removed:
                self._sync_directory(paths.releases_root)
        return {
            "schema": "herdr-flow.gc-result@1",
            "plan_digest": plan_digest,
            "removed_release_ids": removed,
        }

    @staticmethod
    def _remove_release(release: Path) -> None:
        for path in sorted(release.rglob("*"), reverse=True):
            if path.is_symlink():
                continue
            if path.is_dir():
                os.chmod(path, 0o700)
            elif path.is_file():
                os.chmod(path, 0o600)
        os.chmod(release, 0o700)
        shutil.rmtree(release)

    def _execute_rollback(
        self, paths: DeploymentPaths, target_receipt: dict[str, Any]
    ) -> DeploymentResult:
        release_id = target_receipt.get("release_id")
        release_digest = target_receipt.get("release_digest")
        release_kind = target_receipt.get("release_kind")
        if not all(
            isinstance(value, str)
            for value in (release_id, release_digest, release_kind)
        ):
            self._inspection_failure("rollback target release identity is invalid")
        target_release = paths.releases_root / str(release_id)
        self._validate_retained_release(
            target_release, expected_digest=str(release_digest)
        )
        target_templates = target_receipt.get("managed_templates")
        if not isinstance(target_templates, list) or not target_templates:
            self._inspection_failure("rollback target template set is invalid")
        operation_id = self._new_state_operation_id(
            action="rollback", release_digest=str(release_digest)
        )
        operation_path = paths.operations_root / operation_id
        operation_path.mkdir(mode=0o700)
        self._sync_directory(operation_path.parent)
        journal: dict[str, Any] = {
            "schema": "herdr-flow.deployment-journal@1",
            "operation_id": operation_id,
            "action": "rollback",
            "status": "prepared",
            "release_id": release_id,
            "release_digest": release_digest,
            "release_kind": release_kind,
            "previous_current": self._read_link(paths.current_link),
            "stable_executable_before": self._read_link(paths.stable_executable),
            "templates": [],
            "release_published": True,
            "activation_intended": False,
            "activation_observed": False,
            "active_receipt_before": self._read_optional_json(
                paths.active_receipt_path
            ),
        }
        self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "rollback_prepared", "ok")
        backups = operation_path / "backups"
        backups.mkdir(mode=0o700)
        for target_item in target_templates:
            if not isinstance(target_item, dict):
                self._inspection_failure("rollback target template record is invalid")
            relative = target_item.get("relative_path")
            target_digest = target_item.get("installed_digest")
            if (
                not isinstance(relative, str)
                or Path(relative).name != relative
                or not isinstance(target_digest, str)
            ):
                self._inspection_failure("rollback target template record is invalid")
            source = target_release / "config" / "herdr-core" / "templates" / relative
            if self._file_digest(source) != target_digest:
                self._inspection_failure("retained rollback template digest is invalid")
            destination = paths.managed_template_root / relative
            previous_digest = self._file_digest(destination)
            if previous_digest is None:
                self._inspection_failure("currently managed rollback template is missing")
            backup = backups / relative
            shutil.copyfile(destination, backup)
            os.chmod(backup, 0o600)
            self._sync_file(backup)
            record = {
                "relative_path": relative,
                "source_digest": target_digest,
                "previous_digest": previous_digest,
                "backup": str(backup.relative_to(operation_path)),
                "effect": "intended",
            }
            journal["templates"].append(record)
            journal["status"] = "managed_files_installing"
            self._write_json(operation_path / "journal.json", journal)
            self._atomic_copy(source, destination, mode=0o644)
            self._fault("after_managed_template_publish", destination)
            record["effect"] = "installed"
            self._write_json(operation_path / "journal.json", journal)
        self._ensure_stable_executable(paths)
        journal["activation_intended"] = True
        journal["status"] = "activation_intended"
        self._write_json(operation_path / "journal.json", journal)
        self._atomic_symlink(f"releases/{release_id}", paths.current_link)
        self._fault("after_current_switch", operation_path / "current")
        journal["activation_observed"] = True
        journal["status"] = "activated"
        self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "rollback_activated", "ok")
        return self._complete_activated(paths, operation_path, journal)

    def _execute_deploy(
        self, plan: DeploymentPlan, builder: ReleaseBuilder
    ) -> DeploymentResult:
        paths = plan.paths
        operation_id = self._new_operation_id(plan)
        operation_path = paths.operations_root / operation_id
        operation_path.mkdir(mode=0o700, parents=False)
        self._sync_directory(operation_path.parent)
        previous_current = self._read_link(paths.current_link)
        journal: dict[str, Any] = {
            "schema": "herdr-flow.deployment-journal@1",
            "operation_id": operation_id,
            "action": "deploy",
            "status": "prepared",
            "release_id": plan.release_id,
            "release_digest": plan.release_digest,
            "release_kind": plan.release_kind,
            "previous_current": previous_current,
            "stable_executable_before": self._read_link(paths.stable_executable),
            "templates": [],
            "release_published": False,
            "activation_intended": False,
            "activation_observed": False,
            "active_receipt_before": self._read_optional_json(
                paths.active_receipt_path
            ),
        }
        self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "transaction_prepared", "ok")

        staging = operation_path / "staging" / "release"
        staging.parent.mkdir(mode=0o700)
        staging.mkdir(mode=0o700)
        journal["status"] = "staging"
        self._write_json(operation_path / "journal.json", journal)
        builder.materialize(plan, staging)
        self._validate_materialized_release(plan, staging, require_inventory=False)
        self._seal_release(staging)
        self._write_release_inventory(staging)
        self._validate_release_inventory(staging)
        target_release = paths.releases_root / plan.release_id
        paths.releases_root.mkdir(mode=0o755, parents=True, exist_ok=True)
        if target_release.exists():
            self._validate_materialized_release(plan, target_release)
            self._remove_release(staging)
        else:
            os.replace(staging, target_release)
            os.chmod(target_release, 0o555)
            self._sync_directory(target_release.parent)
        journal["release_published"] = True
        journal["status"] = "release_published"
        self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "release_published", "ok")
        self._fault("after_release_publish", operation_path / "release")

        backups = operation_path / "backups"
        backups.mkdir(mode=0o700)
        for template in plan.managed_templates:
            record: dict[str, Any] = {
                "relative_path": template.relative_path,
                "source_digest": template.source_digest,
                "previous_digest": template.prior_digest,
                "backup": None,
                "effect": "intended",
            }
            if template.prior_digest is not None:
                backup = backups / template.relative_path
                backup.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(template.destination, backup)
                os.chmod(backup, 0o600)
                self._sync_file(backup)
                self._sync_directory(backup.parent)
                record["backup"] = str(
                    backup.relative_to(operation_path).as_posix()
                )
            journal["templates"].append(record)
            journal["status"] = "managed_files_installing"
            self._write_json(operation_path / "journal.json", journal)
            self._verify_expected_template_state(template)
            self._atomic_copy(
                template.source,
                template.destination,
                mode=0o644,
            )
            self._fault("after_managed_template_publish", template.destination)
            record["effect"] = "installed"
            self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "managed_files_installed", "ok")

        self._ensure_stable_executable(paths)
        self._fault("after_stable_executable_publish", operation_path / "stable")
        journal["activation_intended"] = True
        journal["status"] = "activation_intended"
        self._write_json(operation_path / "journal.json", journal)
        self._atomic_symlink(
            f"releases/{plan.release_id}",
            paths.current_link,
        )
        self._fault("after_current_switch", operation_path / "current")
        journal["activation_observed"] = True
        journal["status"] = "activated"
        self._write_json(operation_path / "journal.json", journal)
        self._append_event(operation_path, "release_activated", "ok")
        return self._complete_activated(paths, operation_path, journal)

    def _complete_activated(
        self,
        paths: DeploymentPaths,
        operation_path: Path,
        journal: dict[str, Any],
    ) -> DeploymentResult:
        self._verify_activated_state(paths, operation_path, journal)
        receipt_path = operation_path / "receipt.json"
        receipt = self._receipt_record(journal, outcome="completed", activated=True)
        self._publish_immutable_json(receipt_path, receipt)
        self._fault("after_receipt_publish", operation_path / "receipt")
        pointer = {
            "schema": "herdr-flow.active-deployment@1",
            "operation_id": journal["operation_id"],
            "receipt": str(receipt_path.relative_to(paths.deployment_state_root)),
            "receipt_digest": str(
                Sha256Digest.from_bytes(receipt_path.read_bytes())
            ),
            "release_id": journal["release_id"],
        }
        self._write_json(paths.active_receipt_path, pointer)
        self._fault("after_active_receipt_publish", operation_path / "active-receipt")
        journal["status"] = "completed"
        self._write_json(operation_path / "journal.json", journal)
        self._fault("after_journal_complete", operation_path / "journal")
        self._append_event(operation_path, "transaction_completed", "ok")
        return self._result_from_journal(journal, receipt_path)

    def _recover_activated_complete(
        self,
        paths: DeploymentPaths,
        operation_path: Path,
        journal: dict[str, Any],
    ) -> DeploymentResult:
        if not self._journal_is_activated(paths, journal):
            self._inspection_failure("deployment was not activated and cannot complete")
        journal["activation_observed"] = True
        journal["status"] = "activated"
        self._write_json(operation_path / "journal.json", journal)
        return self._complete_activated(paths, operation_path, journal)

    def _recover_activated_rollback(
        self,
        paths: DeploymentPaths,
        operation_path: Path,
        journal: dict[str, Any],
    ) -> DeploymentResult:
        if journal.get("status") == "rolled_back":
            receipt = operation_path / "receipt.json"
            return self._result_from_journal(journal, receipt)
        if not self._journal_is_activated(paths, journal):
            self._inspection_failure("deployment activation state is ambiguous")
        self._restore_managed_templates(paths, operation_path, journal)
        previous_current = journal.get("previous_current")
        if previous_current is None:
            try:
                paths.current_link.unlink()
            except FileNotFoundError:
                pass
            self._sync_directory(paths.current_link.parent)
        elif isinstance(previous_current, str):
            self._atomic_symlink(previous_current, paths.current_link)
        else:
            self._inspection_failure("previous current target is invalid")
        previous_pointer = journal.get("active_receipt_before")
        if previous_pointer is None:
            try:
                paths.active_receipt_path.unlink()
            except FileNotFoundError:
                pass
        elif isinstance(previous_pointer, dict):
            self._write_json(paths.active_receipt_path, previous_pointer)
        else:
            self._inspection_failure("previous active receipt is invalid")
        self._restore_stable_executable(paths, journal)
        journal["status"] = "rolled_back"
        receipt_path = operation_path / "receipt.json"
        self._publish_immutable_json(
            receipt_path,
            self._receipt_record(journal, outcome="rolled_back", activated=False),
        )
        self._write_json(operation_path / "journal.json", journal)
        return self._result_from_journal(journal, receipt_path)

    def _reconcile_abandoned(self, paths: DeploymentPaths) -> None:
        if not paths.operations_root.exists():
            return
        for operation_path in sorted(paths.operations_root.iterdir()):
            journal_path = operation_path / "journal.json"
            if not operation_path.is_dir() or not journal_path.is_file():
                continue
            journal = self._read_journal(operation_path)
            if journal.get("status") in {"completed", "rolled_back"}:
                continue
            if self._journal_is_activated(paths, journal):
                raise DeploymentError(
                    "deployment_recovery_required",
                    (
                        "activated deployment requires explicit recovery: "
                        f"herdr-flow deploy recover --complete {journal.get('operation_id')} "
                        "or --rollback"
                    ),
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            self._restore_managed_templates(paths, operation_path, journal)
            self._restore_stable_executable(paths, journal)
            staging = operation_path / "staging"
            if staging.exists() and not staging.is_symlink():
                self._remove_release(staging)
            journal["status"] = "rolled_back"
            receipt_path = operation_path / "receipt.json"
            self._publish_immutable_json(
                receipt_path,
                self._receipt_record(journal, outcome="rolled_back", activated=False),
            )
            self._write_json(journal_path, journal)

    def _restore_managed_templates(
        self,
        paths: DeploymentPaths,
        operation_path: Path,
        journal: dict[str, Any],
    ) -> None:
        templates = journal.get("templates")
        if not isinstance(templates, list):
            self._inspection_failure("deployment template journal is invalid")
        for record in reversed(templates):
            if not isinstance(record, dict):
                self._inspection_failure("deployment template record is invalid")
            relative = record.get("relative_path")
            source_digest = record.get("source_digest")
            previous_digest = record.get("previous_digest")
            if not isinstance(relative, str) or Path(relative).name != relative:
                self._inspection_failure("managed template path is invalid")
            destination = paths.managed_template_root / relative
            observed = self._file_digest(destination)
            if observed == previous_digest:
                continue
            if observed != source_digest:
                self._inspection_failure(
                    f"managed template changed during recovery: {relative}"
                )
            backup_value = record.get("backup")
            if previous_digest is None:
                destination.unlink()
                self._sync_directory(destination.parent)
            elif isinstance(backup_value, str):
                backup = (operation_path / backup_value).resolve(strict=True)
                try:
                    backup.relative_to(operation_path.resolve(strict=True))
                except ValueError:
                    self._inspection_failure("backup path escapes operation state")
                if self._file_digest(backup) != previous_digest:
                    self._inspection_failure("managed template backup digest is invalid")
                self._atomic_copy(backup, destination, mode=0o644)
            else:
                self._inspection_failure("managed template backup is missing")

    def _verify_activated_state(
        self,
        paths: DeploymentPaths,
        operation_path: Path,
        journal: dict[str, Any],
    ) -> None:
        del operation_path
        expected_current = f"releases/{journal.get('release_id')}"
        if self._read_link(paths.current_link) != expected_current:
            self._inspection_failure("current release no longer matches deployment")
        templates = journal.get("templates")
        if not isinstance(templates, list):
            self._inspection_failure("deployment template journal is invalid")
        for record in templates:
            if not isinstance(record, dict):
                self._inspection_failure("deployment template record is invalid")
            relative = record.get("relative_path")
            if not isinstance(relative, str) or Path(relative).name != relative:
                self._inspection_failure("managed template path is invalid")
            if self._file_digest(paths.managed_template_root / relative) != record.get(
                "source_digest"
            ):
                self._inspection_failure(
                    f"managed template changed after activation: {relative}"
                )

    @staticmethod
    def _receipt_record(
        journal: dict[str, Any], *, outcome: str, activated: bool
    ) -> dict[str, Any]:
        return {
            "schema": "herdr-flow.deployment-receipt@1",
            "operation_id": journal["operation_id"],
            "action": journal["action"],
            "outcome": outcome,
            "activated": activated,
            "release_id": journal["release_id"],
            "release_digest": journal["release_digest"],
            "release_kind": journal["release_kind"],
            "previous_current": journal["previous_current"],
            "managed_templates": [
                {
                    "relative_path": item["relative_path"],
                    "installed_digest": item["source_digest"],
                    "previous_digest": item["previous_digest"],
                    "backup": item["backup"],
                }
                for item in journal["templates"]
            ],
        }

    @staticmethod
    def _result_from_journal(
        journal: dict[str, Any], receipt: Path
    ) -> DeploymentResult:
        return DeploymentResult(
            schema="herdr-flow.deployment-result@1",
            status=str(journal["status"]),
            operation_id=str(journal["operation_id"]),
            release_id=str(journal["release_id"]),
            receipt=receipt,
            manual_core_reload_required=True,
        )

    def _validate_host(self) -> None:
        if (
            self.host.system != SUPPORTED_SYSTEM
            or self.host.architecture != SUPPORTED_ARCHITECTURE
        ):
            raise DeploymentError(
                "platform_unsupported",
                "deployment supports only darwin/arm64",
                exit_code=ExitCode.READINESS,
            )
        if self.host.python_version[:2] not in SUPPORTED_PYTHON_MINORS:
            raise DeploymentError(
                "python_unsupported",
                "deployment requires Python 3.11 or 3.12",
                exit_code=ExitCode.READINESS,
            )

    @staticmethod
    def _validate_repository(repository: Path) -> Path:
        absolute = repository.absolute()
        if absolute.is_symlink() or not absolute.is_dir():
            raise DeploymentError(
                "release_source_invalid",
                "release source must be a real directory",
                exit_code=ExitCode.READINESS,
            )
        resolved = absolute.resolve(strict=True)
        required = (
            "pyproject.toml",
            "uv.lock",
            "acceptance-manifest.json",
            "src/herdr_flow",
            "config/herdr-flow",
            "config/herdr-core/templates",
        )
        if any(not (resolved / relative).exists() for relative in required):
            raise DeploymentError(
                "release_source_incomplete",
                "release source is missing a required packaged input",
                exit_code=ExitCode.READINESS,
            )
        return resolved

    @staticmethod
    def _validate_paths(paths: DeploymentPaths) -> None:
        home = paths.home.absolute()
        if not home.is_dir() or home.is_symlink():
            raise DeploymentError(
                "deployment_home_invalid",
                "deployment HOME must be an existing real directory",
                exit_code=ExitCode.READINESS,
            )
        home_stat = home.stat()
        if home_stat.st_uid != os.getuid() or home_stat.st_mode & stat.S_IWOTH:
            raise DeploymentError(
                "deployment_path_ownership_invalid",
                "deployment HOME must be user-owned and not world-writable",
                exit_code=ExitCode.READINESS,
            )
        candidates = (
            paths.data_home,
            paths.state_home,
            paths.config_home,
            paths.bin_root,
            paths.managed_template_root,
        )
        for candidate in candidates:
            absolute = candidate.absolute()
            try:
                absolute.relative_to(home)
            except ValueError as error:
                raise DeploymentError(
                    "path_escape",
                    "deployment path is outside HOME",
                    exit_code=ExitCode.READINESS,
                ) from error
            current = home
            for part in absolute.relative_to(home).parts:
                current = current / part
                try:
                    metadata = current.lstat()
                except FileNotFoundError:
                    break
                if stat.S_ISLNK(metadata.st_mode):
                    raise DeploymentError(
                        "path_symlink_escape",
                        "deployment path contains a symlink",
                        exit_code=ExitCode.READINESS,
                    )
                if metadata.st_uid != os.getuid() or metadata.st_mode & stat.S_IWOTH:
                    raise DeploymentError(
                        "deployment_path_ownership_invalid",
                        "deployment path must be user-owned and not world-writable",
                        exit_code=ExitCode.READINESS,
                    )

    @staticmethod
    def _read_version(repository: Path) -> str:
        try:
            project = tomllib.loads(
                (repository / "pyproject.toml").read_text(encoding="utf-8")
            )["project"]
            version = project["version"]
        except (OSError, UnicodeError, tomllib.TOMLDecodeError, KeyError, TypeError) as error:
            raise DeploymentError(
                "release_metadata_invalid",
                "pyproject version metadata is invalid",
                exit_code=ExitCode.READINESS,
            ) from error
        if not isinstance(version, str) or not version:
            raise DeploymentError(
                "release_metadata_invalid",
                "pyproject version metadata is invalid",
                exit_code=ExitCode.READINESS,
            )
        return version

    @staticmethod
    def _validate_acceptance_manifest(
        repository: Path,
    ) -> tuple[str, str | None]:
        try:
            record = json.loads(
                (repository / "acceptance-manifest.json").read_text(encoding="utf-8")
            )
            if (
                not isinstance(record, dict)
                or record.get("schema") != "herdr-flow.acceptance-manifest@1"
                or not (
                    record.get("accepted") is True
                    or (
                        record.get("decision") == "merge"
                        and record.get("outcome") == "accepted"
                        and record.get("failure_reasons") == []
                    )
                )
                or not isinstance(record.get("manifest_digest"), str)
            ):
                raise ValueError("manifest fields are invalid")
            digest = str(Sha256Digest.parse(record["manifest_digest"]))
            if "inputs" in record:
                verified = AcceptanceManifest.verify(record)
                if not verified.accepted:
                    raise ValueError("manifest is not accepted")
                source_revision = record.get("source_revision")
                if (
                    not isinstance(source_revision, str)
                    or len(source_revision) != 40
                    or any(
                        character not in "0123456789abcdef"
                        for character in source_revision
                    )
                ):
                    raise ValueError("accepted source revision is invalid")
                current_inputs = capture_repository_acceptance_inputs(repository)
                recorded_inputs = record.get("inputs")
                if (
                    not isinstance(recorded_inputs, dict)
                    or recorded_inputs.get("input_digest")
                    != current_inputs.input_digest
                ):
                    raise ValueError("accepted inputs have drifted")
                return digest, source_revision
            return digest, None
        except (
            OSError,
            UnicodeError,
            json.JSONDecodeError,
            ValueError,
            AcceptanceError,
        ) as error:
            raise DeploymentError(
                "acceptance_manifest_invalid",
                "accepted merge manifest is missing or invalid",
                exit_code=ExitCode.READINESS,
            ) from error

    @classmethod
    def _dirty_entries(cls, repository: Path) -> tuple[str, ...]:
        output = cls._git(
            repository,
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            "--",
            "src",
            "config/herdr-flow",
            "config/herdr-core",
            "pyproject.toml",
            "uv.lock",
            "acceptance-manifest.json",
        )
        return tuple(sorted(line for line in output.splitlines() if line))

    @staticmethod
    def _release_files(repository: Path) -> tuple[tuple[str, str], ...]:
        roots = (
            repository / "src",
            repository / "config" / "herdr-flow",
            repository / "config" / "herdr-core" / "templates",
        )
        files = [
            repository / "pyproject.toml",
            repository / "uv.lock",
            repository / "acceptance-manifest.json",
        ]
        for root in roots:
            files.extend(path for path in root.rglob("*") if path.is_file())
        records: list[tuple[str, str]] = []
        for path in sorted(set(files)):
            if path.is_symlink():
                raise DeploymentError(
                    "release_path_symlink",
                    "release inputs may not contain symlinks",
                    exit_code=ExitCode.READINESS,
                )
            records.append(
                (
                    path.relative_to(repository).as_posix(),
                    str(Sha256Digest.from_bytes(path.read_bytes())),
                )
            )
        return tuple(records)

    def _managed_templates(
        self, repository: Path, paths: DeploymentPaths
    ) -> tuple[ManagedTemplatePlan, ...]:
        source_root = repository / "config" / "herdr-core" / "templates"
        owned = self._active_owned_templates(paths)
        plans: list[ManagedTemplatePlan] = []
        for source in sorted(source_root.glob("*.md")):
            destination = paths.managed_template_root / source.name
            source_digest = str(Sha256Digest.from_bytes(source.read_bytes()))
            prior_digest: str | None = None
            if destination.exists() or destination.is_symlink():
                if destination.is_symlink() or not destination.is_file():
                    raise DeploymentError(
                        "managed_template_unowned_collision",
                        "managed template destination is not an owned regular file",
                        exit_code=ExitCode.BUSY,
                    )
                prior_digest = str(Sha256Digest.from_bytes(destination.read_bytes()))
                installed_digest = owned.get(source.name)
                if installed_digest is None:
                    raise DeploymentError(
                        "managed_template_unowned_collision",
                        "existing template has no opcflow ownership receipt",
                        exit_code=ExitCode.BUSY,
                    )
                if prior_digest != installed_digest:
                    raise DeploymentError(
                        "managed_template_user_edit",
                        "opcflow-managed template has an intervening user edit",
                        exit_code=ExitCode.BUSY,
                    )
            plans.append(
                ManagedTemplatePlan(
                    relative_path=source.name,
                    source=source,
                    destination=destination,
                    source_digest=source_digest,
                    prior_digest=prior_digest,
                )
            )
        if not plans:
            raise DeploymentError(
                "managed_template_source_missing",
                "release contains no managed templates",
                exit_code=ExitCode.READINESS,
            )
        return tuple(plans)

    def _active_owned_templates(self, paths: DeploymentPaths) -> dict[str, str]:
        if not paths.active_receipt_path.exists():
            return {}
        pointer = self._read_optional_json(paths.active_receipt_path)
        if not isinstance(pointer, dict) or pointer.get("schema") != "herdr-flow.active-deployment@1":
            self._inspection_failure("active deployment pointer is invalid")
        receipt_value = pointer.get("receipt")
        expected_digest = pointer.get("receipt_digest")
        release_id = pointer.get("release_id")
        if not all(isinstance(value, str) for value in (receipt_value, expected_digest, release_id)):
            self._inspection_failure("active deployment pointer fields are invalid")
        receipt = (paths.deployment_state_root / str(receipt_value)).resolve(strict=True)
        try:
            receipt.relative_to(paths.deployment_state_root.resolve(strict=True))
        except ValueError:
            self._inspection_failure("active deployment receipt escapes state root")
        if str(Sha256Digest.from_bytes(receipt.read_bytes())) != expected_digest:
            self._inspection_failure("active deployment receipt digest is invalid")
        record = self._read_optional_json(receipt)
        if (
            not isinstance(record, dict)
            or record.get("schema") != "herdr-flow.deployment-receipt@1"
            or record.get("outcome") != "completed"
            or record.get("activated") is not True
            or record.get("release_id") != release_id
            or self._read_link(paths.current_link) != f"releases/{release_id}"
        ):
            self._inspection_failure("active deployment receipt is inconsistent")
        templates = record.get("managed_templates")
        if not isinstance(templates, list):
            self._inspection_failure("active deployment template ownership is invalid")
        owned: dict[str, str] = {}
        for item in templates:
            if not isinstance(item, dict):
                self._inspection_failure("active deployment template record is invalid")
            relative = item.get("relative_path")
            digest = item.get("installed_digest")
            if (
                not isinstance(relative, str)
                or Path(relative).name != relative
                or not isinstance(digest, str)
                or relative in owned
            ):
                self._inspection_failure("active deployment template record is invalid")
            try:
                Sha256Digest.parse(digest)
            except ValueError:
                self._inspection_failure("active deployment template digest is invalid")
            owned[relative] = digest
        for relative, expected_digest in owned.items():
            if self._file_digest(paths.managed_template_root / relative) != expected_digest:
                raise DeploymentError(
                    "managed_template_user_edit",
                    "opcflow-managed template has an intervening user edit",
                    exit_code=ExitCode.BUSY,
                )
        return owned

    @contextmanager
    def _deployment_lock(self, paths: DeploymentPaths) -> Iterator[None]:
        paths.deployment_state_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(paths.deployment_state_root, 0o700)
        paths.operations_root.mkdir(mode=0o700, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(paths.lock_path, flags, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DeploymentError(
                    "deployment_busy",
                    "another deployment operation owns the lock",
                    exit_code=ExitCode.BUSY,
                ) from error
            lock_record = canonical_json_bytes(
                {
                    "schema": "herdr-flow.deployment-lock@1",
                    "pid": os.getpid(),
                    "process_alive": True,
                }
            )
            os.ftruncate(descriptor, 0)
            os.write(descriptor, lock_record)
            os.fsync(descriptor)
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    @staticmethod
    def _lock_is_busy(paths: DeploymentPaths) -> bool:
        if not paths.lock_path.exists():
            return False
        if paths.lock_path.is_symlink() or not paths.lock_path.is_file():
            DeploymentManager._inspection_failure("deployment lock path is invalid")
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(paths.lock_path, flags)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                return False
        finally:
            os.close(descriptor)

    @staticmethod
    def _new_operation_id(plan: DeploymentPlan) -> str:
        return DeploymentManager._new_state_operation_id(
            action="deploy", release_digest=plan.release_digest
        )

    @staticmethod
    def _new_state_operation_id(*, action: str, release_digest: str) -> str:
        digest = canonical_sha256(
            {
                "schema": "herdr-flow.deployment-operation-seed@1",
                "action": action,
                "release_digest": release_digest,
                "pid": os.getpid(),
                "monotonic_ns": time.monotonic_ns(),
                "nonce": secrets.token_hex(32),
            }
        )
        return "op_sha256:" + digest.hexadecimal

    def _select_target_receipt(
        self, paths: DeploymentPaths, target: str
    ) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        if not paths.operations_root.exists():
            matches = []
        else:
            for operation_path in sorted(paths.operations_root.iterdir()):
                receipt_path = operation_path / "receipt.json"
                if not receipt_path.is_file() or receipt_path.is_symlink():
                    continue
                record = self._read_optional_json(receipt_path)
                if (
                    isinstance(record, dict)
                    and record.get("schema") == "herdr-flow.deployment-receipt@1"
                    and record.get("outcome") == "completed"
                    and record.get("activated") is True
                    and (
                        record.get("operation_id") == target
                        or record.get("release_id") == target
                    )
                ):
                    matches.append(record)
        if not matches:
            raise DeploymentError(
                "rollback_target_missing",
                "rollback target has no retained completed receipt",
                exit_code=ExitCode.READINESS,
            )
        identities = {
            canonical_json_bytes(
                {
                    "release_id": record.get("release_id"),
                    "release_digest": record.get("release_digest"),
                    "release_kind": record.get("release_kind"),
                    "managed_templates": record.get("managed_templates"),
                }
            )
            for record in matches
        }
        if len(identities) != 1:
            self._inspection_failure("rollback target resolves to conflicting receipts")
        return matches[0]

    @staticmethod
    def _validate_retained_release(root: Path, *, expected_digest: str) -> None:
        executable = root / "venv" / "bin" / "herdr-flow"
        manifest_path = root / "compatibility-manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise DeploymentError(
                "retained_release_invalid",
                "retained release compatibility manifest is invalid",
                exit_code=ExitCode.INSPECTION_ONLY,
            ) from error
        if (
            root.is_symlink()
            or not root.is_dir()
            or not executable.is_file()
            or not isinstance(manifest, dict)
            or manifest.get("schema") != "herdr-flow.compatibility-manifest@1"
            or manifest.get("release_digest") != expected_digest
        ):
            raise DeploymentError(
                "retained_release_invalid",
                "retained release does not match its receipt",
                exit_code=ExitCode.INSPECTION_ONLY,
            )
        DeploymentManager._validate_release_inventory(root)

    @staticmethod
    def _operation_path(paths: DeploymentPaths, operation_id: str) -> Path:
        if (
            not operation_id.startswith("op_sha256:")
            or len(operation_id) != len("op_sha256:") + 64
            or any(character not in "0123456789abcdef" for character in operation_id[10:])
        ):
            raise DeploymentError(
                "operation_id_invalid",
                "deployment operation ID is invalid",
                exit_code=ExitCode.USAGE,
            )
        path = paths.operations_root / operation_id
        if not path.is_dir() or path.is_symlink():
            raise DeploymentError(
                "deployment_operation_missing",
                "deployment operation does not exist",
                exit_code=ExitCode.INSPECTION_ONLY,
            )
        return path

    @staticmethod
    def _validate_materialized_release(
        plan: DeploymentPlan, root: Path, *, require_inventory: bool = True
    ) -> None:
        if root.is_symlink() or not root.is_dir():
            raise DeploymentError(
                "release_stage_invalid",
                "materialized release root is invalid",
                exit_code=ExitCode.READINESS,
            )
        for path in root.rglob("*"):
            if path.is_symlink():
                DeploymentManager._validate_release_symlink(
                    root,
                    path,
                    reason_code="release_stage_symlink",
                    exit_code=ExitCode.READINESS,
                )
        executable = root / "venv" / "bin" / "herdr-flow"
        manifest = root / "compatibility-manifest.json"
        try:
            record = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise DeploymentError(
                "compatibility_manifest_invalid",
                "materialized compatibility manifest is invalid",
                exit_code=ExitCode.READINESS,
            ) from error
        if (
            not executable.is_file()
            or not os.access(executable, os.X_OK)
            or not isinstance(record, dict)
            or record.get("schema") != "herdr-flow.compatibility-manifest@1"
            or record.get("release_digest") != plan.release_digest
        ):
            raise DeploymentError(
                "release_stage_invalid",
                "materialized release does not match its plan",
                exit_code=ExitCode.READINESS,
            )
        if require_inventory:
            DeploymentManager._validate_release_inventory(root)

    @staticmethod
    def _write_release_inventory(root: Path) -> None:
        inventory_path = root / "release-integrity.json"
        files: list[dict[str, Any]] = []
        symlinks: list[dict[str, Any]] = []
        for path in sorted(root.rglob("*")):
            if path == inventory_path:
                continue
            if path.is_symlink():
                target = DeploymentManager._validate_release_symlink(
                    root,
                    path,
                    reason_code="release_stage_symlink",
                    exit_code=ExitCode.READINESS,
                )
                target_bytes = os.fsencode(target)
                metadata = path.lstat()
                symlinks.append(
                    {
                        "path": path.relative_to(root).as_posix(),
                        "mode": stat.S_IMODE(metadata.st_mode),
                        "size": len(target_bytes),
                        "target": target,
                        "digest": str(Sha256Digest.from_bytes(target_bytes)),
                    }
                )
                continue
            if path.is_dir():
                continue
            if not path.is_file():
                raise DeploymentError(
                    "release_stage_invalid",
                    "release inventory contains an unsupported file type",
                    exit_code=ExitCode.READINESS,
                )
            metadata = path.stat()
            files.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "mode": stat.S_IMODE(metadata.st_mode),
                    "size": metadata.st_size,
                    "digest": str(Sha256Digest.from_bytes(path.read_bytes())),
                }
            )
        inventory_path.write_bytes(
            canonical_json_bytes(
                {
                    "schema": "herdr-flow.release-integrity@1",
                    "files": files,
                    "symlinks": symlinks,
                }
            )
        )
        os.chmod(inventory_path, 0o444)
        DeploymentManager._sync_file(inventory_path)

    @staticmethod
    def _validate_release_inventory(root: Path) -> None:
        inventory_path = root / "release-integrity.json"
        try:
            record = json.loads(inventory_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise DeploymentError(
                "retained_release_altered",
                "release integrity inventory is missing or invalid",
                exit_code=ExitCode.INSPECTION_ONLY,
            ) from error
        files = record.get("files") if isinstance(record, dict) else None
        symlinks = record.get("symlinks") if isinstance(record, dict) else None
        if (
            record.get("schema") != "herdr-flow.release-integrity@1"
            or not isinstance(files, list)
            or not isinstance(symlinks, list)
        ):
            raise DeploymentError(
                "retained_release_altered",
                "release integrity inventory is invalid",
                exit_code=ExitCode.INSPECTION_ONLY,
            )
        expected_paths: set[str] = set()
        for item in files:
            if not isinstance(item, dict) or set(item) != {"path", "mode", "size", "digest"}:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity entry is invalid",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            relative = item["path"]
            if not isinstance(relative, str) or relative in expected_paths:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity path is invalid",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            pure = Path(relative)
            if pure.is_absolute() or ".." in pure.parts:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity path escapes its root",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            path = root / pure
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size != item["size"]
                or stat.S_IMODE(path.stat().st_mode) != item["mode"]
                or str(Sha256Digest.from_bytes(path.read_bytes())) != item["digest"]
            ):
                raise DeploymentError(
                    "retained_release_altered",
                    "retained release file differs from its inventory",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            expected_paths.add(relative)
        for item in symlinks:
            if not isinstance(item, dict) or set(item) != {
                "path",
                "mode",
                "size",
                "target",
                "digest",
            }:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity symlink entry is invalid",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            relative = item["path"]
            if not isinstance(relative, str) or relative in expected_paths:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity symlink path is invalid",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            pure = Path(relative)
            if pure.is_absolute() or ".." in pure.parts:
                raise DeploymentError(
                    "retained_release_altered",
                    "release integrity symlink path escapes its root",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            path = root / pure
            target = DeploymentManager._validate_release_symlink(
                root,
                path,
                reason_code="retained_release_altered",
                exit_code=ExitCode.INSPECTION_ONLY,
            )
            target_bytes = os.fsencode(target)
            metadata = path.lstat()
            if (
                target != item["target"]
                or len(target_bytes) != item["size"]
                or stat.S_IMODE(metadata.st_mode) != item["mode"]
                or str(Sha256Digest.from_bytes(target_bytes)) != item["digest"]
            ):
                raise DeploymentError(
                    "retained_release_altered",
                    "retained release symlink differs from its inventory",
                    exit_code=ExitCode.INSPECTION_ONLY,
                )
            expected_paths.add(relative)
        observed_paths = {
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if (path.is_file() or path.is_symlink()) and path != inventory_path
        }
        if observed_paths != expected_paths:
            raise DeploymentError(
                "retained_release_altered",
                "retained release file set differs from its inventory",
                exit_code=ExitCode.INSPECTION_ONLY,
            )

    @staticmethod
    def _seal_release(root: Path) -> None:
        for path in sorted(root.rglob("*"), reverse=True):
            if path.is_symlink():
                continue
            if path.is_file():
                mode = stat.S_IMODE(path.stat().st_mode)
                os.chmod(path, 0o555 if mode & 0o111 else 0o444)
            elif path.is_dir():
                os.chmod(path, 0o555)

    @staticmethod
    def _validate_release_symlink(
        root: Path,
        path: Path,
        *,
        reason_code: str,
        exit_code: ExitCode,
    ) -> str:
        relative = path.relative_to(root).as_posix()
        target = os.readlink(path)
        if relative == "venv/bin/python":
            target_path = Path(target)
            valid = (
                target_path.is_absolute()
                and target_path.is_file()
                and os.access(target_path, os.X_OK)
            )
        elif relative == "venv/bin/python3":
            valid = target == "python"
        elif relative.startswith("venv/bin/python3."):
            minor = relative.removeprefix("venv/bin/python3.")
            valid = minor.isdigit() and target == "python"
        else:
            valid = False
        if not valid:
            raise DeploymentError(
                reason_code,
                "release contains an unsupported symbolic link",
                exit_code=exit_code,
            )
        return target

    @staticmethod
    def _verify_expected_template_state(template: ManagedTemplatePlan) -> None:
        observed = DeploymentManager._file_digest(template.destination)
        if observed != template.prior_digest:
            raise DeploymentError(
                "managed_template_changed",
                "managed template changed after preflight",
                exit_code=ExitCode.BUSY,
            )

    def _ensure_stable_executable(self, paths: DeploymentPaths) -> None:
        expected = str(paths.current_link / "venv" / "bin" / "herdr-flow")
        if paths.stable_executable.is_symlink():
            if os.readlink(paths.stable_executable) != expected:
                raise DeploymentError(
                    "stable_executable_collision",
                    "stable herdr-flow executable link is not opcflow-owned",
                    exit_code=ExitCode.BUSY,
                )
            return
        if paths.stable_executable.exists():
            raise DeploymentError(
                "stable_executable_collision",
                "stable herdr-flow executable path is occupied",
                exit_code=ExitCode.BUSY,
            )
        paths.bin_root.mkdir(mode=0o755, parents=True, exist_ok=True)
        self._atomic_symlink(expected, paths.stable_executable)

    @staticmethod
    def _restore_stable_executable(
        paths: DeploymentPaths, journal: dict[str, Any]
    ) -> None:
        before = journal.get("stable_executable_before")
        observed = DeploymentManager._read_link(paths.stable_executable)
        expected = str(paths.current_link / "venv" / "bin" / "herdr-flow")
        if before is None:
            if observed is None:
                return
            if observed != expected:
                DeploymentManager._inspection_failure(
                    "stable executable changed during recovery"
                )
            paths.stable_executable.unlink()
            DeploymentManager._sync_directory(paths.stable_executable.parent)
        elif isinstance(before, str):
            if observed not in {before, expected}:
                DeploymentManager._inspection_failure(
                    "stable executable changed during recovery"
                )
            if observed != before:
                DeploymentManager._atomic_symlink(before, paths.stable_executable)
        else:
            DeploymentManager._inspection_failure(
                "stable executable prior state is invalid"
            )

    @staticmethod
    def _journal_is_activated(paths: DeploymentPaths, journal: dict[str, Any]) -> bool:
        release_id = journal.get("release_id")
        return isinstance(release_id, str) and DeploymentManager._read_link(
            paths.current_link
        ) == f"releases/{release_id}"

    @staticmethod
    def _read_journal(operation_path: Path) -> dict[str, Any]:
        record = DeploymentManager._read_optional_json(operation_path / "journal.json")
        if (
            not isinstance(record, dict)
            or record.get("schema") != "herdr-flow.deployment-journal@1"
            or record.get("operation_id") != operation_path.name
            or record.get("action") not in {"deploy", "rollback"}
            or not isinstance(record.get("templates"), list)
        ):
            DeploymentManager._inspection_failure("deployment journal is invalid")
        return record

    @staticmethod
    def _read_optional_json(path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        if path.is_symlink() or not path.is_file():
            DeploymentManager._inspection_failure("durable deployment record is not a regular file")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            DeploymentManager._inspection_failure("durable deployment record is malformed")
        if not isinstance(value, dict):
            DeploymentManager._inspection_failure("durable deployment record must be an object")
        return value

    def _write_json(self, path: Path, value: dict[str, Any]) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = canonical_json_bytes(value)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.tmp-", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb", closefd=True) as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            self._sync_directory(path.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _publish_immutable_json(self, path: Path, value: dict[str, Any]) -> None:
        expected = canonical_json_bytes(value)
        if path.exists():
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                self._inspection_failure("immutable deployment receipt conflicts")
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.tmp-", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o400)
            with os.fdopen(descriptor, "wb", closefd=True) as stream:
                stream.write(expected)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path, follow_symlinks=False)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != expected:
                    self._inspection_failure("immutable deployment receipt conflicts")
            self._sync_directory(path.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _append_event(self, operation_path: Path, phase: str, outcome: str) -> None:
        event = canonical_json_bytes(
            {
                "schema": "herdr-flow.deployment-event@1",
                "operation_id": operation_path.name,
                "phase": phase,
                "outcome": outcome,
            }
        )
        path = operation_path / "events.jsonl"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, event)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _atomic_copy(self, source: Path, destination: Path, *, mode: int) -> None:
        destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        if destination.parent.is_symlink():
            self._inspection_failure("managed template parent is a symlink")
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.tmp-", dir=destination.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, mode)
            with source.open("rb") as input_stream, os.fdopen(
                descriptor, "wb", closefd=True
            ) as output_stream:
                shutil.copyfileobj(input_stream, output_stream)
                output_stream.flush()
                os.fsync(output_stream.fileno())
            os.replace(temporary, destination)
            self._sync_directory(destination.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _atomic_symlink(target: str, destination: Path) -> None:
        destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        temporary = destination.parent / f".{destination.name}.tmp-{secrets.token_hex(16)}"
        try:
            temporary.symlink_to(target)
            os.replace(temporary, destination)
            DeploymentManager._sync_directory(destination.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _fault(self, boundary: str, path: Path) -> None:
        if self._fault_hook is not None:
            self._fault_hook(boundary, path)

    @staticmethod
    def _file_digest(path: Path) -> str | None:
        if not path.exists():
            return None
        if path.is_symlink() or not path.is_file():
            DeploymentManager._inspection_failure("expected regular file is invalid")
        return str(Sha256Digest.from_bytes(path.read_bytes()))

    @staticmethod
    def _read_link(path: Path) -> str | None:
        if path.is_symlink():
            return os.readlink(path)
        if path.exists():
            DeploymentManager._inspection_failure("expected symlink path is occupied")
        return None

    @staticmethod
    def _sync_file(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _sync_directory(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _inspection_failure(message: str) -> None:
        raise DeploymentError(
            "deployment_state_ambiguous",
            message,
            exit_code=ExitCode.INSPECTION_ONLY,
        )

    @staticmethod
    def _git(repository: Path, *arguments: str) -> str:
        result = subprocess.run(
            ["git", *arguments],
            cwd=repository,
            capture_output=True,
            check=False,
            text=True,
        )
        if result.returncode != 0:
            raise DeploymentError(
                "release_git_invalid",
                "release source Git metadata is unavailable",
                exit_code=ExitCode.READINESS,
            )
        return result.stdout
