from __future__ import annotations

import os
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]


class DeployScriptTest(unittest.TestCase):
    def test_dry_run_uses_transactional_flow_and_leaves_temporary_home_empty(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            for name in ("src", "config"):
                shutil.copytree(REPO_ROOT / name, project / name)
            for name in ("deploy-herdr.sh", "pyproject.toml", "uv.lock", "README.md"):
                shutil.copy2(REPO_ROOT / name, project / name)
            (project / "acceptance-manifest.json").write_text(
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
            subprocess.run(["git", "init", "-q"], cwd=project, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=project,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test"], cwd=project, check=True
            )
            subprocess.run(["git", "add", "."], cwd=project, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "fixture"], cwd=project, check=True
            )
            home = root / "home"
            home.mkdir(mode=0o700)
            environment = os.environ.copy()
            environment.update(
                {
                    "HOME": str(home),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                }
            )

            result = subprocess.run(
                [
                    str(project / "deploy-herdr.sh"),
                    "--dry-run",
                    "--allow-dirty",
                    "--no-switch",
                ],
                cwd=project,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('"status":"planned"', result.stdout)
            self.assertIn("事务部署预览完成（零写入）", result.stdout)
            self.assertNotIn("复制 bug-analyzer.md", result.stdout)
            self.assertEqual(list(home.iterdir()), [])

    def test_script_contains_no_blind_core_copy(self) -> None:
        source = (REPO_ROOT / "deploy-herdr.sh").read_text(encoding="utf-8")

        self.assertNotIn("cp -R", source)
        self.assertNotIn("config/herdr-core/*", source)
        self.assertIn("python3 -m herdr_flow deploy", source)


if __name__ == "__main__":
    unittest.main()
