from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class SpecsDeploymentTest(unittest.TestCase):
    def model_environment(self, root):
        environment = os.environ.copy()
        environment.update({
            "OPCFLOW_MODEL_BIN_DIR": str(root / "bin"),
            "OPCFLOW_MODEL_POLICY_DST": str(root / "config/policy.toml"),
            "HERDR_TEMPLATES_DIR": str(root / "templates"),
            "HERDR_MODS_DIR": str(root / "mods"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        return environment

    def deploy(self, root, *args):
        return subprocess.run(
            [str(REPO_ROOT / "deploy-herdr.sh"), *args],
            env=self.model_environment(root), capture_output=True, text=True)

    def test_simple_only_deploys_specs_cli_and_mod(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.deploy(root, "--simple-only")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "bin/opc-specs").readlink(), REPO_ROOT / "scripts/specs.py")
            for name in ("flow-roles", "quick-tabs", "specs"):
                self.assertEqual((root / f"mods/{name}").readlink(), REPO_ROOT / f"config/herdr-mod/{name}")

    def test_deployed_specs_cli_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(self.deploy(root, "--simple-only").returncode, 0)
            cli = subprocess.run(
                [str(root / "bin/opc-specs"), "--request", '{"op":"list","workspace":"/tmp"}'],
                capture_output=True, text=True)
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertIn('"op": "list"', cli.stdout)

    def test_specs_cli_collision_blocks_before_any_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bin").mkdir()
            conflict = root / "bin/opc-specs"
            conflict.write_text("user-owned")
            result = self.deploy(root, "--simple-only")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(conflict.read_text(), "user-owned")
            self.assertFalse((root / "config").exists())
            self.assertFalse((root / "mods").exists())
            self.assertFalse((root / "templates").exists())

    def test_specs_cli_foreign_symlink_collision_blocks_before_any_writes(self):
        for dangling in (False, True):
            with self.subTest(dangling=dangling), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "bin").mkdir()
                target = root / "user-backend"
                if not dangling:
                    target.write_text("user-owned")
                link = root / "bin/opc-specs"
                link.symlink_to(target)
                result = self.deploy(root, "--simple-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(link.readlink(), target)
                self.assertFalse((root / "config").exists())
                self.assertFalse((root / "mods").exists())
                self.assertFalse((root / "templates").exists())

    def test_specs_mod_collision_prevents_all_deployment_writes(self):
        for linked in (False, True):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "mods").mkdir()
                destination = root / "mods/specs"
                if linked:
                    owned = root / "user-mod"
                    owned.mkdir()
                    destination.symlink_to(owned)
                else:
                    destination.mkdir()
                result = self.deploy(root, "--simple-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((root / "bin").exists())
                self.assertFalse((root / "config").exists())
                self.assertTrue(destination.exists())

    def test_models_only_alias_also_deploys_specs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.deploy(root, "--models-only")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "bin/opc-specs").resolve(), REPO_ROOT / "scripts/specs.py")
            self.assertTrue((root / "mods/specs").is_symlink())
            self.assertNotIn("herdr-flow preflight", result.stdout)

    def test_specs_mod_has_runtime_entry_points(self):
        specs = REPO_ROOT / "config/herdr-mod/specs"
        self.assertTrue((specs / "mod.json").is_file())
        self.assertTrue((specs / "main.js").is_file())
        self.assertTrue((specs / "backend.js").is_file())
        self.assertTrue((specs / "model.js").is_file())


if __name__ == "__main__":
    unittest.main()
