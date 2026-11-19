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


class VersionCommandTest(unittest.TestCase):
    def test_version_json_reports_foundation_metadata_without_user_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            isolated_root = Path(directory)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(isolated_root / "home"),
                    "PYTHONPATH": str(SOURCE_ROOT),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "XDG_CONFIG_HOME": str(isolated_root / "config"),
                    "XDG_DATA_HOME": str(isolated_root / "data"),
                    "XDG_STATE_HOME": str(isolated_root / "state"),
                }
            )

            result = subprocess.run(
                [sys.executable, "-m", "herdr_flow", "--version", "--json"],
                cwd=isolated_root,
                env=env,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "build_digest": None,
                    "compatibility_manifest_digest": None,
                    "config_schema_set_digest": None,
                    "core_compatibility": [],
                    "dependency_lock_digest": None,
                    "interpreter": {
                        "implementation": sys.implementation.name,
                        "realpath": str(Path(sys.executable).resolve()),
                        "version": (
                            f"{sys.version_info.major}."
                            f"{sys.version_info.minor}."
                            f"{sys.version_info.micro}"
                        ),
                    },
                    "name": "herdr-flow",
                    "release_kind": "development",
                    "schema": "herdr-flow.version@1",
                    "source_revision": None,
                    "state_formats": {"readable": [], "writable": []},
                    "supported_python": ">=3.11,<3.13",
                    "version": "0.1.0",
                    "wheel_digest": None,
                },
            )
            self.assertEqual(list(isolated_root.iterdir()), [])

    def test_version_payload_uses_strict_installed_release_metadata(self) -> None:
        from herdr_flow.version import version_payload

        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / "_release.json"
            metadata.write_text(
                json.dumps(
                    {
                        "schema": "herdr-flow.installed-release@1",
                        "build_digest": "sha256:" + "1" * 64,
                        "compatibility_manifest_digest": "sha256:" + "2" * 64,
                        "config_schema_set_digest": "sha256:" + "3" * 64,
                        "core_compatibility": [
                            {
                                "version": "0.1.21",
                                "protocol_generation": 1,
                                "schema_sha256": "b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256",
                            }
                        ],
                        "dependency_lock_digest": "sha256:" + "4" * 64,
                        "release_kind": "clean",
                        "source_revision": "a" * 40,
                        "state_formats": {"readable": [1], "writable": [1]},
                        "wheel_digest": "sha256:" + "5" * 64,
                    }
                ),
                encoding="utf-8",
            )

            payload = version_payload(metadata_path=metadata)

            self.assertEqual(payload["release_kind"], "clean")
            self.assertEqual(payload["source_revision"], "a" * 40)
            self.assertEqual(payload["wheel_digest"], "sha256:" + "5" * 64)


if __name__ == "__main__":
    unittest.main()
