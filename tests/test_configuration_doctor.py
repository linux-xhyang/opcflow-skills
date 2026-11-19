from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"


class ConfigurationDoctorTest(unittest.TestCase):
    def test_json_doctor_is_read_only_and_redacts_local_provider_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            target = root / "repos" / "spatial_runtime"
            analysis = root / "repos" / "spruntime-analysis-toolkit"
            tests = root / "repos" / "pui_automation"
            self._write_catalog(portable)
            for path in (target, analysis, tests):
                path.mkdir(parents=True)
            (local / "projects").mkdir(parents=True)
            self._write_json(
                local / "projects" / "spatial-runtime.local.yaml",
                {
                    "schema_version": "herdr-flow.project-binding@1",
                    "project": "spatial-runtime",
                    "workspaces": {
                        "target": str(target),
                        "analysis_skills": str(analysis),
                        "test_provider": str(tests),
                    },
                    "scratch_roots": {},
                    "device_selectors": {},
                },
            )
            redacted_value = "/private/DO_NOT_ECHO/traecli"
            self._write_json(
                local / "providers.local.yaml",
                {
                    "schema_version": "herdr-flow.provider-overrides@1",
                    "providers": {
                        "traex": {
                            "executable": redacted_value,
                            "default_model": "DO_NOT_ECHO_MODEL",
                        }
                    },
                },
            )
            before = self._manifest(root)
            environment = os.environ.copy()
            environment.update(
                {
                    "HOME": str(root / "isolated-home"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(SOURCE_ROOT),
                    "XDG_CONFIG_HOME": str(root / "isolated-config"),
                    "XDG_DATA_HOME": str(root / "isolated-data"),
                    "XDG_STATE_HOME": str(root / "isolated-state"),
                }
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "doctor",
                    "config",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(portable),
                    "--local-root",
                    str(local),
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
            self.assertNotIn(redacted_value, result.stdout)
            self.assertNotIn("DO_NOT_ECHO_MODEL", result.stdout)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.doctor.config@1")
            self.assertEqual(payload["status"], "ready")
            self.assertEqual(payload["configuration"]["providers"], ["traex"])
            self.assertTrue(payload["configuration"]["local_provider_override"])
            self.assertEqual(payload["project"]["id"], "spatial-runtime")
            self.assertEqual(
                payload["project"]["command_allowlists"]["build"],
                [["just", "pack"], ["just", "build_runtime"]],
            )
            self.assertEqual(before, self._manifest(root))

    def test_json_doctor_normalizes_malformed_yaml_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_catalog(portable)
            local.mkdir()
            (portable / "providers.yaml").write_text(
                "providers: [unterminated\n",
                encoding="utf-8",
            )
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
                    "config",
                    "--project",
                    "spatial-runtime",
                    "--portable-root",
                    str(portable),
                    "--local-root",
                    str(local),
                    "--json",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 10)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.doctor.config@1",
                    "status": "not_ready",
                    "reason_code": "configuration_invalid",
                },
            )

    def _write_catalog(self, portable: Path) -> None:
        (portable / "workflows").mkdir(parents=True)
        (portable / "schemas").mkdir()
        (portable / "projects").mkdir()
        self._write_json(
            portable / "workflows" / "bug-fix.yaml",
            {
                "schema_version": "herdr-flow.workflow-source@1",
                "id": "bug-fix",
                "version": "1.0.0",
                "definition": {},
            },
        )
        self._write_json(
            portable / "schemas" / "registry.yaml",
            {"schema_version": "herdr-flow.schema-registry@1", "schemas": []},
        )
        self._write_json(
            portable / "projects" / "spatial-runtime.yaml",
            {
                "schema_version": "herdr-flow.project-profile@1",
                "id": "spatial-runtime",
                "workspaces": {
                    "target": {"responsibility": "source"},
                    "analysis_skills": {"responsibility": "analysis"},
                    "test_provider": {"responsibility": "tests"},
                },
                "instructions": [],
                "skills": [],
                "test_entries": [],
                "command_allowlists": {
                    "build": [["just", "pack"], ["just", "build_runtime"]],
                    "test": [],
                },
                "external_state": [],
            },
        )
        self._write_json(
            portable / "providers.yaml",
            {
                "schema_version": "herdr-flow.provider-defaults@1",
                "default_provider": "traex",
                "providers": {
                    "traex": {
                        "executable": "traecli",
                        "default_model": "default",
                        "default_permission_profile": "standard",
                    }
                },
            },
        )

    def _write_json(self, path: Path, value: object) -> None:
        path.write_text(json.dumps(value), encoding="utf-8")

    def _manifest(self, root: Path) -> dict[str, bytes]:
        return {
            str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }


if __name__ == "__main__":
    unittest.main()
