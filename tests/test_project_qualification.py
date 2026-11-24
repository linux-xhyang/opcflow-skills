from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from herdr_flow.digests import Sha256Digest
from herdr_flow.project_qualification import (
    ProjectCertificationKey,
    ProjectCertificationRecord,
    ProjectCertificationStore,
    ProjectQualificationError,
    qualify_project_structure,
)
from herdr_flow.workspace import WorkspaceSafetyError


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"
PORTABLE_ROOT = REPO_ROOT / "config" / "herdr-flow"


class ProjectQualificationCliTest(unittest.TestCase):
    def test_structural_qualification_is_read_only_and_writes_one_immutable_record(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "config"
            state = root / "state"
            repositories = root / "repositories"
            target = repositories / "spatial_runtime"
            analysis = repositories / "spruntime-analysis-toolkit"
            test_provider = repositories / "pui_automation"
            self._repository(target, {"AGENTS.md": "target instructions\n"})
            self._repository(
                analysis,
                {
                    ".trae/skills/meego-analyzer/SKILL.md": (
                        "---\nname: meego-analyzer\n---\nanalysis instructions\n"
                    )
                },
            )
            self._repository(
                test_provider,
                {
                    "AGENTS.md": "test instructions\n",
                    ".trae/skills/smartest-task-manager/scripts/task_manager.py": (
                        "print('fixture')\n"
                    ),
                },
            )
            binding = local / "projects" / "spatial-runtime.local.yaml"
            binding.parent.mkdir(parents=True)
            binding.write_text(
                json.dumps(
                    {
                        "schema_version": "herdr-flow.project-binding@1",
                        "project": "spatial-runtime",
                        "workspaces": {
                            "analysis_skills": str(analysis),
                            "target": str(target),
                            "test_provider": str(test_provider),
                        },
                        "scratch_roots": {},
                        "device_selectors": {},
                    }
                ),
                encoding="utf-8",
            )
            state.mkdir()
            before = {
                path: self._status(path)
                for path in (target, analysis, test_provider)
            }
            environment = os.environ.copy()
            environment.update(
                {
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(SOURCE_ROOT),
                }
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "projects",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(PORTABLE_ROOT),
                    "--local-root",
                    str(local),
                    "--certification-root",
                    str(state / "project-certifications"),
                    "--qualify",
                    "structural",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(
                payload["schema"], "herdr-flow.project-qualification-catalog@1"
            )
            self.assertEqual(payload["status"], "ready")
            self.assertEqual(
                payload["counts"],
                {"failed": 0, "not_applicable": 3, "passed": 1, "total": 4},
            )
            self.assertEqual(
                [(item["capability"], item["outcome"]) for item in payload["capabilities"]],
                [
                    ("structural", "passed"),
                    ("build:just-pack", "not_applicable"),
                    ("build:just-build_runtime", "not_applicable"),
                    ("device:pui-managed-test-device", "not_applicable"),
                ],
            )
            record_paths = tuple(
                (state / "project-certifications" / "records").glob("*/*.json")
            )
            self.assertEqual(len(record_paths), 1)
            record = record_paths[0]
            self.assertEqual(record.stat().st_mode & 0o777, 0o400)
            self.assertEqual(record.stat().st_nlink, 1)
            record_payload = json.loads(record.read_text(encoding="utf-8"))
            self.assertEqual(
                record_payload["key"]["case_catalog_version"],
                "acceptance-cases@283",
            )
            self.assertEqual(
                record_payload["key"]["policy_version"],
                "herdr-flow.project-structural-policy@1",
            )
            self.assertRegex(
                record_payload["key"]["runner_digest"], r"^sha256:[0-9a-f]{64}$"
            )
            doctor = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "projects",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(PORTABLE_ROOT),
                    "--local-root",
                    str(local),
                    "--certification-root",
                    str(state / "project-certifications"),
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            doctor_payload = json.loads(doctor.stdout)
            self.assertEqual(doctor_payload["status"], "ready")
            self.assertEqual(
                doctor_payload["counts"],
                {"failed": 0, "not_applicable": 3, "passed": 1, "total": 4},
            )
            self.assertEqual(
                len(tuple((state / "project-certifications" / "records").glob("*/*.json"))),
                1,
            )
            required_build = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "projects",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(PORTABLE_ROOT),
                    "--local-root",
                    str(local),
                    "--certification-root",
                    str(state / "project-certifications"),
                    "--require-build",
                    "pack",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(required_build.returncode, 10, required_build.stderr)
            required_payload = json.loads(required_build.stdout)
            self.assertEqual(required_payload["status"], "not_ready")
            self.assertEqual(
                required_payload["reason_code"], "project_build_not_certified"
            )
            pack = next(
                item
                for item in required_payload["capabilities"]
                if item["capability"] == "build:just-pack"
            )
            self.assertTrue(pack["required"])
            self.assertEqual(pack["outcome"], "missing")
            self.assertEqual(
                len(tuple((state / "project-certifications" / "records").glob("*/*.json"))),
                1,
            )
            required_device = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "projects",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(PORTABLE_ROOT),
                    "--local-root",
                    str(local),
                    "--certification-root",
                    str(state / "project-certifications"),
                    "--require-device",
                    "pui-managed-test-device",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(required_device.returncode, 10, required_device.stderr)
            device_payload = json.loads(required_device.stdout)
            self.assertEqual(device_payload["status"], "not_ready")
            self.assertEqual(
                device_payload["reason_code"], "project_device_selector_missing"
            )
            self.assertEqual(
                len(tuple((state / "project-certifications" / "records").glob("*/*.json"))),
                1,
            )
            for flag, value in (
                ("--require-build", "unknown-build"),
                ("--require-device", "unknown-device"),
            ):
                with self.subTest(flag=flag):
                    unknown = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "herdr_flow",
                            "doctor",
                            "projects",
                            "--project",
                            "spatial-runtime",
                            "--portable-root",
                            str(PORTABLE_ROOT),
                            "--local-root",
                            str(local),
                            "--certification-root",
                            str(state / "project-certifications"),
                            flag,
                            value,
                            "--json",
                        ],
                        cwd=root,
                        env=environment,
                        capture_output=True,
                        check=False,
                        text=True,
                    )
                    self.assertEqual(unknown.returncode, 10, unknown.stderr)
                    unknown_payload = json.loads(unknown.stdout)
                    self.assertEqual(
                        unknown_payload["reason_code"],
                        "project_capability_selection_invalid",
                    )
                    self.assertEqual(unknown_payload["capabilities"], [])
            invalid_qualification = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "projects",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(PORTABLE_ROOT),
                    "--local-root",
                    str(local),
                    "--certification-root",
                    str(state / "project-certifications"),
                    "--qualify",
                    "structural",
                    "--require-device",
                    "unknown-device",
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(invalid_qualification.returncode, 10)
            self.assertEqual(
                json.loads(invalid_qualification.stdout)["reason_code"],
                "project_capability_selection_invalid",
            )
            self.assertEqual(
                len(tuple((state / "project-certifications" / "records").glob("*/*.json"))),
                1,
            )
            self.assertEqual(
                {
                    path: self._status(path)
                    for path in (target, analysis, test_provider)
                },
                before,
            )

    @staticmethod
    def _repository(root: Path, files: dict[str, str]) -> None:
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(
            ["git", "config", "user.email", "fixture@example.invalid"],
            cwd=root,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Fixture"], cwd=root, check=True
        )
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", "--", "."], cwd=root, check=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "fixture"], cwd=root, check=True
        )

    @staticmethod
    def _status(root: Path) -> tuple[str, str]:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return head, status


class ProjectCertificationRecordTest(unittest.TestCase):
    def test_record_round_trips_and_rejects_semantic_tampering(self) -> None:
        record = self._record()
        payload = record.to_record()

        restored = ProjectCertificationRecord.from_record(payload)

        self.assertEqual(restored.key, record.key)
        self.assertEqual(restored.outcome, "passed")
        mutations = (
            ("key_digest", "sha256:" + "9" * 64),
            ("case_catalog_version", "acceptance-cases@wrong"),
            ("ended_at", "not-a-timestamp"),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                changed = deepcopy(payload)
                changed[field] = value
                with self.assertRaises(ProjectQualificationError) as caught:
                    ProjectCertificationRecord.from_record(changed)
                self.assertEqual(
                    caught.exception.reason_code, "project_certification_corrupt"
                )
        changed = deepcopy(payload)
        changed["teardown_facts"]["repositories_unchanged"] = False
        with self.assertRaises(ProjectQualificationError) as caught:
            ProjectCertificationRecord.from_record(changed)
        self.assertEqual(caught.exception.reason_code, "project_certification_corrupt")
        failed = self._record(
            outcome="failed",
            failure_reason="project_workspace_admission_failed",
        ).to_record()
        failed["teardown_facts"]["repositories_unchanged"] = False
        with self.assertRaises(ProjectQualificationError) as caught:
            ProjectCertificationRecord.from_record(failed)
        self.assertEqual(caught.exception.reason_code, "project_certification_corrupt")

    def test_newer_failure_for_same_key_revokes_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ProjectCertificationStore(Path(directory) / "certifications")
            passed = self._record()
            failed = self._record(
                started_at=passed.ended_at + timedelta(seconds=1),
                outcome="failed",
                failure_reason="project_workspace_admission_failed",
            )

            store.record(passed)
            store.record(failed)

            with self.assertRaises(ProjectQualificationError) as caught:
                store.select(passed.key)
            self.assertEqual(
                caught.exception.reason_code, "project_certification_failed"
            )
            self.assertEqual(
                len(tuple((store.root / "records").glob("*/*.json"))), 2
            )

    def test_admission_failure_writes_immutable_failed_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ProjectCertificationStore(root / "certifications")
            project = SimpleNamespace(
                project="spatial-runtime",
                effective_digest=Sha256Digest.parse("sha256:" + "1" * 64),
                command_allowlists={"build": ()},
                external_state=(),
                device_selectors={},
            )
            times = iter(
                (
                    datetime(2026, 11, 24, 8, 0, tzinfo=timezone.utc),
                    datetime(2026, 11, 24, 8, 0, 1, tzinfo=timezone.utc),
                )
            )
            failure = WorkspaceSafetyError(
                "workspace_path_forbidden", "fixture admission failure"
            )

            with patch(
                "herdr_flow.project_qualification.WorkspaceSetInspector.admit",
                side_effect=failure,
            ):
                payload = qualify_project_structure(
                    project,
                    store=store,
                    case_catalog_version="acceptance-cases@283",
                    clock=lambda: next(times),
                )

            self.assertEqual(payload["status"], "not_ready")
            self.assertEqual(payload["reason_code"], "workspace_path_forbidden")
            paths = tuple((store.root / "records").glob("*/*.json"))
            self.assertEqual(len(paths), 1)
            self.assertEqual(paths[0].stat().st_mode & 0o777, 0o400)
            recorded = json.loads(paths[0].read_text(encoding="utf-8"))
            self.assertEqual(recorded["outcome"], "failed")
            self.assertEqual(recorded["failure_reason"], "workspace_path_forbidden")
            self.assertFalse(recorded["setup_facts"]["workspace_set_admitted"])

    @staticmethod
    def _key() -> ProjectCertificationKey:
        return ProjectCertificationKey(
            project="spatial-runtime",
            capability="structural",
            project_effective_digest=Sha256Digest.parse("sha256:" + "1" * 64),
            workspace_identity_digest=Sha256Digest.parse("sha256:" + "2" * 64),
            runner_digest=Sha256Digest.parse("sha256:" + "3" * 64),
            case_catalog_version="acceptance-cases@283",
            host_os="darwin",
            architecture="arm64",
            policy_version="herdr-flow.project-structural-policy@1",
        )

    @classmethod
    def _record(
        cls,
        *,
        started_at: datetime | None = None,
        outcome: str = "passed",
        failure_reason: str | None = None,
    ) -> ProjectCertificationRecord:
        started = started_at or datetime(2026, 11, 24, 7, 0, tzinfo=timezone.utc)
        passed = outcome == "passed"
        return ProjectCertificationRecord(
            key=cls._key(),
            started_at=started,
            ended_at=started + timedelta(seconds=1),
            outcome=outcome,
            failure_reason=failure_reason,
            case_catalog_version="acceptance-cases@283",
            host_facts={"os": "darwin", "architecture": "arm64"},
            evidence=(
                {
                    "workspace_count": 1,
                    "resource_digests": [],
                    "repositories": [],
                    "command_allowlists": {},
                }
                if passed
                else {"admission": "failed"}
            ),
            setup_facts={
                "read_only": True,
                "workspace_set_admitted": passed,
            },
            teardown_facts={"repositories_unchanged": True},
            verification_facts=(
                {
                    "paths_canonical": True,
                    "resources_digest_bound": True,
                    "workspace_identity_digest": "sha256:" + "2" * 64,
                }
                if passed
                else {"failure_recorded": True}
            ),
        )


if __name__ == "__main__":
    unittest.main()
