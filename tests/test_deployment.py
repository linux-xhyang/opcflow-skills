from __future__ import annotations

import json
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from typing import Callable
import zipfile

from herdr_flow.deployment import (
    DeploymentError,
    DeploymentHost,
    DeploymentManager,
    DeploymentPlan,
    DeploymentPaths,
    DeploymentRequest,
    DeploymentResult,
    ManagedTemplatePlan,
    OfflineReleaseBuilder,
)
from herdr_flow.digests import Sha256Digest
from herdr_flow.identities import ExitCode


REPO_ROOT = Path(__file__).resolve().parents[1]


class DeploymentPreflightTest(unittest.TestCase):
    def test_clean_release_uses_verified_acceptance_source_revision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            accepted_revision = "a" * 40

            with patch.object(
                DeploymentManager,
                "_validate_acceptance_manifest",
                return_value=("sha256:" + "b" * 64, accepted_revision),
            ):
                plan = self._manager().preflight(
                    DeploymentRequest(
                        repository=repository,
                        paths=DeploymentPaths.isolated(home),
                        dry_run=True,
                    )
                )

            self.assertEqual(plan.source_revision, accepted_revision)
            self.assertNotEqual(
                plan.source_revision,
                subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=repository, text=True
                ).strip(),
            )

    def test_clean_preflight_is_read_only_and_closes_the_release_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            before = self._tree(root)

            plan = self._manager().preflight(
                DeploymentRequest(
                    repository=repository,
                    paths=DeploymentPaths.isolated(home),
                    dry_run=True,
                )
            )

            self.assertEqual(plan.schema, "herdr-flow.deployment-plan@1")
            self.assertEqual(plan.release_kind, "clean")
            self.assertTrue(plan.unattended_eligible)
            self.assertRegex(plan.release_id, r"^0\.1\.0-[0-9a-f]{16}$")
            self.assertEqual(
                tuple(item.relative_path for item in plan.managed_templates),
                ("bug-analyzer.md", "bug-developer.md"),
            )
            self.assertEqual(before, self._tree(root))

    def test_dirty_release_requires_explicit_development_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            (repository / "src" / "herdr_flow" / "sample.py").write_text(
                "VALUE = 2\n", encoding="utf-8"
            )
            home = root / "home"
            home.mkdir(mode=0o700)
            request = DeploymentRequest(
                repository=repository,
                paths=DeploymentPaths.isolated(home),
                dry_run=True,
            )

            with self.assertRaises(DeploymentError) as caught:
                self._manager().preflight(request)

            self.assertEqual(caught.exception.reason_code, "release_dirty")
            development = self._manager().preflight(
                DeploymentRequest(
                    repository=repository,
                    paths=request.paths,
                    dry_run=True,
                    allow_dirty=True,
                )
            )
            self.assertEqual(development.release_kind, "development")
            self.assertFalse(development.unattended_eligible)
            self.assertIsNotNone(development.dirty_manifest_digest)
            self.assertIn("-dev-", development.release_id)

    def test_unsupported_host_and_symlink_escape_fail_without_residue(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            before = self._tree(root)

            with self.assertRaises(DeploymentError) as caught:
                DeploymentManager(
                    host=DeploymentHost(
                        system="linux",
                        architecture="x86_64",
                        python_version=(3, 12, 0),
                    )
                ).preflight(
                    DeploymentRequest(
                        repository=repository,
                        paths=paths,
                        dry_run=True,
                    )
                )

            self.assertEqual(caught.exception.reason_code, "platform_unsupported")
            self.assertEqual(before, self._tree(root))

            outside = root / "outside"
            outside.mkdir()
            paths.config_home.mkdir(parents=True)
            paths.managed_template_root.parent.mkdir(parents=True, exist_ok=True)
            paths.managed_template_root.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(DeploymentError) as caught:
                self._manager().preflight(
                    DeploymentRequest(
                        repository=repository,
                        paths=paths,
                        dry_run=True,
                    )
                )
            self.assertEqual(caught.exception.reason_code, "path_symlink_escape")

    def test_unowned_template_collision_is_refused_during_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            paths.managed_template_root.mkdir(parents=True)
            collision = paths.managed_template_root / "bug-analyzer.md"
            collision.write_text("user owned\n", encoding="utf-8")

            with self.assertRaises(DeploymentError) as caught:
                self._manager().preflight(
                    DeploymentRequest(
                        repository=repository,
                        paths=paths,
                        dry_run=True,
                    )
                )

            self.assertEqual(
                caught.exception.reason_code, "managed_template_unowned_collision"
            )
            self.assertEqual(collision.read_text(encoding="utf-8"), "user owned\n")

    @staticmethod
    def _manager() -> DeploymentManager:
        return DeploymentManager(
            host=DeploymentHost(
                system="darwin",
                architecture="arm64",
                python_version=(3, 12, 0),
            )
        )

    @staticmethod
    def _repository(path: Path) -> Path:
        (path / "src" / "herdr_flow").mkdir(parents=True)
        (path / "config" / "herdr-flow" / "workflows").mkdir(parents=True)
        (path / "config" / "herdr-core" / "templates").mkdir(parents=True)
        (path / "src" / "herdr_flow" / "sample.py").write_text(
            "VALUE = 1\n", encoding="utf-8"
        )
        (path / "config" / "herdr-flow" / "workflows" / "bug-fix.yaml").write_text(
            "schema_version: herdr-flow.workflow-source@1\n", encoding="utf-8"
        )
        for name in ("bug-analyzer.md", "bug-developer.md"):
            (path / "config" / "herdr-core" / "templates" / name).write_text(
                f"# {name}\n", encoding="utf-8"
            )
        (path / "pyproject.toml").write_text(
            '[project]\nname = "herdr-flow"\nversion = "0.1.0"\n',
            encoding="utf-8",
        )
        (path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
        (path / "acceptance-manifest.json").write_text(
            json.dumps(
                {
                    "schema": "herdr-flow.acceptance-manifest@1",
                    "accepted": True,
                    "manifest_digest": "sha256:" + "a" * 64,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q"], cwd=path, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=path, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
        subprocess.run(["git", "add", "."], cwd=path, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=path, check=True)
        return path

    @staticmethod
    def _tree(root: Path) -> tuple[tuple[str, str], ...]:
        entries: list[tuple[str, str]] = []
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                entries.append((relative, "symlink:" + os.readlink(path)))
            elif path.is_file():
                entries.append((relative, "file:" + path.read_bytes().hex()))
            else:
                entries.append((relative, "directory"))
        return tuple(entries)


class _DeploymentSupport:
    _manager = staticmethod(DeploymentPreflightTest._manager)
    _repository = staticmethod(DeploymentPreflightTest._repository)
    _tree = staticmethod(DeploymentPreflightTest._tree)


class InjectedDeploymentCrash(BaseException):
    pass


class FixtureReleaseBuilder:
    def materialize(self, plan: object, destination: Path) -> None:
        executable = destination / "venv" / "bin" / "herdr-flow"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        (destination / "package").mkdir()
        template_root = destination / "config" / "herdr-core" / "templates"
        template_root.mkdir(parents=True)
        for template in getattr(plan, "managed_templates"):
            (template_root / template.relative_path).write_bytes(template.source.read_bytes())
        (destination / "compatibility-manifest.json").write_text(
            json.dumps(
                {
                    "schema": "herdr-flow.compatibility-manifest@1",
                    "release_digest": getattr(plan, "release_digest"),
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )


class UvSymlinkFixtureReleaseBuilder(FixtureReleaseBuilder):
    def materialize(self, plan: object, destination: Path) -> None:
        super().materialize(plan, destination)
        bin_root = destination / "venv" / "bin"
        (bin_root / "python").symlink_to(Path(sys.executable).resolve())
        (bin_root / "python3").symlink_to("python")
        (bin_root / f"python{sys.version_info.major}.{sys.version_info.minor}").symlink_to(
            "python"
        )


class FailingUvSymlinkFixtureReleaseBuilder:
    def materialize(self, plan: object, destination: Path) -> None:
        del plan
        bin_root = destination / "venv" / "bin"
        bin_root.mkdir(parents=True)
        (bin_root / "python").symlink_to(Path(sys.executable).resolve())
        (bin_root / "python3").symlink_to("python")
        raise DeploymentError(
            "offline_build_failed",
            "offline release build command failed",
            exit_code=ExitCode.READINESS,
        )


class DeploymentTransactionTest(_DeploymentSupport, unittest.TestCase):
    def test_deploy_installs_managed_files_and_switches_current_last(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            paths.managed_template_root.mkdir(parents=True)
            unrelated = paths.managed_template_root / "mine.md"
            unrelated.write_text("keep me\n", encoding="utf-8")

            result = self._manager().deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )

            self.assertIsInstance(result, DeploymentResult)
            self.assertEqual(result.status, "completed")
            self.assertEqual(
                os.readlink(paths.current_link), f"releases/{result.release_id}"
            )
            self.assertEqual(
                os.readlink(paths.stable_executable),
                str(paths.current_link / "venv" / "bin" / "herdr-flow"),
            )
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep me\n")
            for name in ("bug-analyzer.md", "bug-developer.md"):
                self.assertEqual(
                    (paths.managed_template_root / name).read_bytes(),
                    (repository / "config" / "herdr-core" / "templates" / name).read_bytes(),
                )
            receipt = json.loads(result.receipt.read_text(encoding="utf-8"))
            self.assertEqual(receipt["schema"], "herdr-flow.deployment-receipt@1")
            self.assertEqual(receipt["outcome"], "completed")
            self.assertTrue(receipt["activated"])

    def test_uv_python_symlinks_are_inventoried_and_revalidated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)

            result = self._manager().deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=UvSymlinkFixtureReleaseBuilder(),
            )

            release = paths.releases_root / result.release_id
            inventory = json.loads(
                (release / "release-integrity.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                [item["path"] for item in inventory["symlinks"]],
                [
                    "venv/bin/python",
                    "venv/bin/python3",
                    f"venv/bin/python{sys.version_info.major}.{sys.version_info.minor}",
                ],
            )
            self.assertEqual(self._manager().doctor(paths=paths)["status"], "ready")
            bin_root = release / "venv" / "bin"
            bin_root.chmod(0o755)
            (bin_root / "python3").unlink()
            (bin_root / "python3").symlink_to("python3.999")
            self.assertIn(
                "retained_release_altered",
                self._manager().doctor(paths=paths)["reason_codes"],
            )

    def test_staging_builder_failure_preserves_reason_and_rolls_back_uv_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()

            with self.assertRaises(DeploymentError) as caught:
                manager.deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FailingUvSymlinkFixtureReleaseBuilder(),
                )

            self.assertEqual(caught.exception.reason_code, "offline_build_failed")
            operations = tuple(paths.operations_root.iterdir())
            self.assertEqual(len(operations), 1)
            operation = operations[0]
            journal = json.loads(
                (operation / "journal.json").read_text(encoding="utf-8")
            )
            receipt = json.loads(
                (operation / "receipt.json").read_text(encoding="utf-8")
            )
            self.assertEqual(journal["status"], "rolled_back")
            self.assertEqual(receipt["outcome"], "rolled_back")
            self.assertFalse((operation / "staging").exists())

            retry = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            self.assertEqual(retry.status, "completed")

    def test_owned_upgrade_succeeds_but_intervening_user_edit_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            first = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            source = repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md"
            source.write_text("# upgraded\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repository, check=True)
            subprocess.run(["git", "commit", "-qm", "upgrade"], cwd=repository, check=True)

            second = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )

            self.assertNotEqual(first.release_id, second.release_id)
            installed = paths.managed_template_root / "bug-analyzer.md"
            self.assertEqual(installed.read_text(encoding="utf-8"), "# upgraded\n")
            installed.write_text("# user edit\n", encoding="utf-8")
            with self.assertRaises(DeploymentError) as caught:
                manager.preflight(
                    DeploymentRequest(repository=repository, paths=paths, dry_run=True)
                )
            self.assertEqual(caught.exception.reason_code, "managed_template_user_edit")
            with self.assertRaises(DeploymentError) as rollback_caught:
                manager.rollback(paths=paths, target=first.release_id)
            self.assertEqual(
                rollback_caught.exception.reason_code, "managed_template_user_edit"
            )
            self.assertEqual(installed.read_text(encoding="utf-8"), "# user edit\n")

    def test_pre_activation_crash_is_reconciled_before_a_retry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            armed = True

            def crash(boundary: str, path: Path) -> None:
                nonlocal armed
                if armed and boundary == "after_managed_template_publish":
                    armed = False
                    raise InjectedDeploymentCrash(path.name)

            with self.assertRaises(InjectedDeploymentCrash):
                DeploymentManager(host=self._host(), fault_hook=crash).deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FixtureReleaseBuilder(),
                )
            self.assertFalse(paths.current_link.exists())

            result = self._manager().deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )

            self.assertEqual(result.status, "completed")
            self.assertEqual(
                (paths.managed_template_root / "bug-analyzer.md").read_bytes(),
                (repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md").read_bytes(),
            )

    def test_post_activation_crash_requires_explicit_idempotent_completion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            operation_id: str | None = None

            def crash(boundary: str, path: Path) -> None:
                nonlocal operation_id
                if boundary == "after_current_switch":
                    operation_id = path.parent.name
                    raise InjectedDeploymentCrash(path.name)

            with self.assertRaises(InjectedDeploymentCrash):
                DeploymentManager(host=self._host(), fault_hook=crash).deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FixtureReleaseBuilder(),
                )
            self.assertIsNotNone(operation_id)
            diagnosis = self._manager().diagnose(
                paths=paths, operation_id=operation_id or ""
            )
            self.assertEqual(
                diagnosis["reason_code"], "deployment_recovery_required"
            )
            self.assertEqual(diagnosis["recovery_options"], ["complete", "rollback"])
            with self.assertRaises(DeploymentError) as caught:
                self._manager().deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FixtureReleaseBuilder(),
                )
            self.assertEqual(caught.exception.reason_code, "deployment_recovery_required")
            self.assertEqual(caught.exception.exit_code, 23)

            recovered = self._manager().recover(
                paths=paths,
                operation_id=operation_id or "",
                mode="complete",
            )
            repeated = self._manager().recover(
                paths=paths,
                operation_id=operation_id or "",
                mode="complete",
            )

            self.assertEqual(recovered.status, "completed")
            self.assertEqual(repeated.receipt.read_bytes(), recovered.receipt.read_bytes())

    def test_post_activation_recovery_can_restore_the_exact_previous_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            first_bytes = (
                repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md"
            ).read_bytes()
            first = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            source = repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md"
            source.write_text("# interrupted second\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repository, check=True)
            subprocess.run(["git", "commit", "-qm", "second"], cwd=repository, check=True)
            operation_id: str | None = None

            def crash(boundary: str, path: Path) -> None:
                nonlocal operation_id
                if boundary == "after_current_switch":
                    operation_id = path.parent.name
                    raise InjectedDeploymentCrash(boundary)

            with self.assertRaises(InjectedDeploymentCrash):
                DeploymentManager(host=self._host(), fault_hook=crash).deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FixtureReleaseBuilder(),
                )

            rolled_back = manager.recover(
                paths=paths,
                operation_id=operation_id or "",
                mode="rollback",
            )

            self.assertEqual(rolled_back.status, "rolled_back")
            self.assertEqual(os.readlink(paths.current_link), f"releases/{first.release_id}")
            self.assertEqual(
                (paths.managed_template_root / "bug-analyzer.md").read_bytes(),
                first_bytes,
            )
            self.assertEqual(
                os.readlink(paths.stable_executable),
                str(paths.current_link / "venv" / "bin" / "herdr-flow"),
            )

    def test_rollback_selects_an_exact_retained_receipt_and_preserves_unrelated_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            first_source = (
                repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md"
            ).read_bytes()
            first = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            source = repository / "config" / "herdr-core" / "templates" / "bug-analyzer.md"
            source.write_text("# second release\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repository, check=True)
            subprocess.run(["git", "commit", "-qm", "second"], cwd=repository, check=True)
            manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            unrelated = paths.managed_template_root / "mine.md"
            unrelated.write_text("keep\n", encoding="utf-8")

            rolled_back = manager.rollback(paths=paths, target=first.release_id)

            self.assertEqual(rolled_back.status, "completed")
            self.assertEqual(
                os.readlink(paths.current_link), f"releases/{first.release_id}"
            )
            self.assertEqual(
                (paths.managed_template_root / "bug-analyzer.md").read_bytes(),
                first_source,
            )
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep\n")
            receipt = json.loads(rolled_back.receipt.read_text(encoding="utf-8"))
            self.assertEqual(receipt["action"], "rollback")

    def test_unattended_rollback_refuses_a_development_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            (repository / "src" / "herdr_flow" / "sample.py").write_text(
                "VALUE = 9\n", encoding="utf-8"
            )
            development = self._manager().deploy(
                DeploymentRequest(
                    repository=repository, paths=paths, allow_dirty=True
                ),
                builder=FixtureReleaseBuilder(),
            )

            with self.assertRaises(DeploymentError) as caught:
                self._manager().rollback(
                    paths=paths,
                    target=development.release_id,
                    unattended=True,
                )

            self.assertEqual(
                caught.exception.reason_code, "development_release_unattended"
            )

    def test_every_published_effect_boundary_has_a_deterministic_recovery_path(self) -> None:
        for boundary, activated in (
            ("after_release_publish", False),
            ("after_stable_executable_publish", False),
            ("after_receipt_publish", True),
            ("after_active_receipt_publish", True),
        ):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                repository = self._repository(root / "repository")
                home = root / "home"
                home.mkdir(mode=0o700)
                paths = DeploymentPaths.isolated(home)
                operation_id: str | None = None

                def crash(observed: str, path: Path) -> None:
                    nonlocal operation_id
                    if observed == boundary:
                        operation_id = path.parent.name
                        raise InjectedDeploymentCrash(boundary)

                with self.assertRaises(InjectedDeploymentCrash):
                    DeploymentManager(host=self._host(), fault_hook=crash).deploy(
                        DeploymentRequest(repository=repository, paths=paths),
                        builder=FixtureReleaseBuilder(),
                    )
                self.assertIsNotNone(operation_id)
                if activated:
                    result = self._manager().recover(
                        paths=paths,
                        operation_id=operation_id or "",
                        mode="complete",
                    )
                else:
                    result = self._manager().deploy(
                        DeploymentRequest(repository=repository, paths=paths),
                        builder=FixtureReleaseBuilder(),
                    )
                self.assertEqual(result.status, "completed")
                self.assertEqual(
                    self._manager().doctor(paths=paths)["status"], "ready"
                )

    def test_live_lock_and_corrupt_abandoned_journal_fail_without_stealing_or_guessing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            paths.deployment_state_root.mkdir(parents=True, mode=0o700)
            paths.operations_root.mkdir(mode=0o700)
            descriptor = os.open(paths.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with self.assertRaises(DeploymentError) as busy:
                    self._manager().deploy(
                        DeploymentRequest(repository=repository, paths=paths),
                        builder=FixtureReleaseBuilder(),
                    )
                self.assertEqual(busy.exception.reason_code, "deployment_busy")
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)

            corrupt = paths.operations_root / ("op_sha256:" + "1" * 64)
            corrupt.mkdir()
            (corrupt / "journal.json").write_text('{"schema":"wrong"}\n', encoding="utf-8")
            with self.assertRaises(DeploymentError) as ambiguous:
                self._manager().deploy(
                    DeploymentRequest(repository=repository, paths=paths),
                    builder=FixtureReleaseBuilder(),
                )
            self.assertEqual(ambiguous.exception.exit_code, 23)
            self.assertEqual(
                ambiguous.exception.reason_code, "deployment_state_ambiguous"
            )

    @staticmethod
    def _host() -> DeploymentHost:
        return DeploymentHost(
            system="darwin", architecture="arm64", python_version=(3, 12, 0)
        )


class DeploymentOperabilityTest(_DeploymentSupport, unittest.TestCase):
    def test_doctor_is_read_only_and_reports_integrity_without_host_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            before = self._tree(root)

            absent = manager.doctor(paths=paths)

            self.assertEqual(absent["schema"], "herdr-flow.deployment-doctor@1")
            self.assertEqual(absent["status"], "not_installed")
            self.assertEqual(before, self._tree(root))
            repository = self._repository(root / "repository")
            manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            ready_before = self._tree(root)
            ready = manager.doctor(paths=paths)
            serialized = json.dumps(ready, sort_keys=True)

            self.assertEqual(ready["status"], "ready")
            self.assertNotIn(str(root), serialized)
            self.assertEqual(ready_before, self._tree(root))
            executable = paths.releases_root / ready["current_release_id"] / "venv" / "bin" / "herdr-flow"
            executable.chmod(0o755)
            executable.write_text("#!/bin/sh\nexit 9\n", encoding="utf-8")
            altered = manager.doctor(paths=paths)
            self.assertIn("retained_release_altered", altered["reason_codes"])
            (paths.managed_template_root / "bug-analyzer.md").write_text(
                "secret-token=DO_NOT_ECHO\n", encoding="utf-8"
            )
            changed = manager.doctor(paths=paths)
            changed_text = json.dumps(changed, sort_keys=True)
            self.assertEqual(changed["status"], "inspection_only")
            self.assertIn("managed_template_user_edit", changed["reason_codes"])
            self.assertNotIn("DO_NOT_ECHO", changed_text)

    def test_support_bundle_is_allowlisted_and_excludes_bodies_backups_and_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            result = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            secret = "DO_NOT_ECHO_SUPPORT_SECRET"
            (result.receipt.parent / "backups" / "secret.txt").write_text(
                secret, encoding="utf-8"
            )
            output = root / "support.zip"

            manifest = manager.create_support_bundle(paths=paths, output=output)

            self.assertEqual(manifest["schema"], "herdr-flow.support-bundle@1")
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(
                    sorted(archive.namelist()),
                    ["deployment-doctor.json", "manifest.json", "receipts.json"],
                )
                content = b"".join(archive.read(name) for name in archive.namelist())
            self.assertNotIn(secret.encode(), content)
            self.assertNotIn(str(root).encode(), content)
            self.assertNotIn(b"backups/secret.txt", content)

    def test_gc_is_dry_run_first_and_removes_only_the_bound_orphan_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            paths = DeploymentPaths.isolated(home)
            manager = self._manager()
            active = manager.deploy(
                DeploymentRequest(repository=repository, paths=paths),
                builder=FixtureReleaseBuilder(),
            )
            orphan = paths.releases_root / "0.0.0-orphan"
            orphan.mkdir()
            (orphan / "marker").write_text("orphan\n", encoding="utf-8")
            (orphan / "marker").chmod(0o444)
            orphan.chmod(0o555)

            plan = manager.gc_plan(paths=paths)

            self.assertEqual(plan["eligible_release_ids"], ["0.0.0-orphan"])
            self.assertIn(active.release_id, plan["ineligible_release_ids"])
            self.assertTrue(orphan.exists())
            with self.assertRaises(DeploymentError) as caught:
                manager.gc_apply(paths=paths, plan_digest="sha256:" + "0" * 64)
            self.assertEqual(caught.exception.reason_code, "gc_plan_changed")
            applied = manager.gc_apply(
                paths=paths, plan_digest=plan["plan_digest"]
            )
            self.assertEqual(applied["removed_release_ids"], ["0.0.0-orphan"])
            self.assertFalse(orphan.exists())


class DeploymentCliTest(_DeploymentSupport, unittest.TestCase):
    def test_cli_dry_run_and_doctor_share_the_read_only_public_seam(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self._repository(root / "repository")
            home = root / "home"
            home.mkdir(mode=0o700)
            environment = os.environ.copy()
            environment.update(
                {
                    "HOME": str(home),
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                }
            )

            dry_run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "deploy",
                    "apply",
                    "--repository",
                    str(repository),
                    "--dry-run",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )
            doctor = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "deploy",
                    "doctor",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
            self.assertEqual(json.loads(dry_run.stdout)["status"], "planned")
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            self.assertEqual(json.loads(doctor.stdout)["status"], "not_installed")
            self.assertEqual(list(home.iterdir()), [])


class OfflineReleaseBuilderTest(unittest.TestCase):
    def test_locked_builder_materializes_self_identifying_release_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            home.mkdir(mode=0o700)
            template_root = REPO_ROOT / "config" / "herdr-core" / "templates"
            templates = tuple(
                ManagedTemplatePlan(
                    relative_path=source.name,
                    source=source,
                    destination=home / ".config" / "herdr-core" / "templates" / source.name,
                    source_digest=str(Sha256Digest.from_bytes(source.read_bytes())),
                    prior_digest=None,
                )
                for source in sorted(template_root.glob("*.md"))
            )
            plan = DeploymentPlan(
                schema="herdr-flow.deployment-plan@1",
                source_revision="a" * 40,
                version="0.1.0",
                release_id="0.1.0-dev-" + "1" * 16,
                release_digest="sha256:" + "1" * 64,
                release_kind="development",
                dirty_manifest_digest="sha256:" + "2" * 64,
                unattended_eligible=False,
                repository=REPO_ROOT,
                paths=DeploymentPaths.isolated(home),
                release_files=tuple(
                    (source.relative_to(REPO_ROOT).as_posix(), str(Sha256Digest.from_bytes(source.read_bytes())))
                    for source in templates_source_files(template_root)
                ),
                managed_templates=templates,
            )
            destination = root / "release"
            destination.mkdir()

            OfflineReleaseBuilder().materialize(plan, destination)
            relocated = root / "published-release"
            os.replace(destination, relocated)
            runtime_environment = os.environ.copy()
            runtime_environment.pop("PYTHONHOME", None)
            runtime_environment.pop("PYTHONPATH", None)
            runtime_environment["PYTHONDONTWRITEBYTECODE"] = "1"

            result = subprocess.run(
                [str(relocated / "venv" / "bin" / "herdr-flow"), "--version", "--json"],
                cwd=root,
                env=runtime_environment,
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["build_digest"], plan.release_digest)
            self.assertEqual(payload["release_kind"], "development")
            self.assertEqual(payload["source_revision"], "a" * 40)
            self.assertEqual(
                payload["core_compatibility"],
                [
                    {
                        "version": "0.1.22",
                        "protocol_generation": 1,
                        "schema_sha256": "52f03b8cf1021043b9a962b3fb891dfc06b1806754ff49ef81d4ef62afdbe6bb",
                    }
                ],
            )
            self.assertTrue((relocated / "config" / "herdr-flow" / "providers.yaml").is_file())


def templates_source_files(template_root: Path) -> tuple[Path, ...]:
    return (
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / "uv.lock",
        REPO_ROOT / "acceptance-manifest.json",
        *tuple(sorted(template_root.glob("*.md"))),
    )


if __name__ == "__main__":
    unittest.main()
