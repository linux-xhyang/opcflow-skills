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
            for name in ("src", "config", "scripts"):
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
                ["git", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "fixture"], cwd=project, check=True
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
            self.assertIn("generic template: dev", result.stdout)
            self.assertIn("generic template: review", result.stdout)
            self.assertIn("generic template: test", result.stdout)
            self.assertNotIn("复制 bug-analyzer.md", result.stdout)
            self.assertEqual(list(home.iterdir()), [])

    def test_generic_templates_are_separate_and_match_simple_orchestrator_contracts(
        self,
    ) -> None:
        generic_root = REPO_ROOT / "config" / "herdr-core" / "generic-templates"
        native_root = REPO_ROOT / "config" / "herdr-core" / "templates"
        skill = (
            REPO_ROOT / "skills" / "herdr-flow-simple-orchestrator" / "SKILL.md"
        ).read_text(encoding="utf-8")

        self.assertEqual(
            {path.name for path in generic_root.glob("*.md")},
            {"dev.md", "review.md", "test.md"},
        )
        self.assertEqual(
            {path.name for path in native_root.glob("*.md")},
            {
                "bug-analyzer.md",
                "bug-committer.md",
                "bug-developer.md",
                "bug-reviewer.md",
                "bug-tester.md",
            },
        )

        dev_command = "command: zsh -ic 'exec opc-agent-model launch --role developer'"
        review_command = "command: zsh -ic 'exec opc-agent-model launch --role reviewer'"
        test_command = "command: zsh -ic 'exec opc-agent-model launch --role tester'"
        self.assertIn(
            dev_command, (generic_root / "dev.md").read_text(encoding="utf-8")
        )
        self.assertIn(
            review_command,
            (generic_root / "review.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            test_command,
            (generic_root / "test.md").read_text(encoding="utf-8"),
        )
        self.assertIn("opc-agent-model", skill)
        self.assertNotIn("require it to\nreport `dev` as", skill)

    def test_script_contains_no_blind_core_copy(self) -> None:
        source = (REPO_ROOT / "deploy-herdr.sh").read_text(encoding="utf-8")

        self.assertNotIn("cp -R", source)
        self.assertNotIn("config/herdr-core/*", source)
        self.assertIn("python3 -m herdr_flow deploy", source)

    def model_environment(self, root):
        environment = os.environ.copy()
        environment.update({"OPCFLOW_MODEL_BIN_DIR": str(root / "bin"),
                            "OPCFLOW_MODEL_POLICY_DST": str(root / "config/policy.toml"),
                            "HERDR_TEMPLATES_DIR": str(root / "templates"),
                            "HERDR_MODS_DIR": str(root / "mods"),
                            "PYTHONDONTWRITEBYTECODE": "1"})
        return environment

    def skill_environment(self, root):
        environment = self.model_environment(root)
        home = root / "home"
        environment.update({"HOME":str(home), "XDG_CONFIG_HOME":str(home/".config"),
                            "TRAE_HOME":str(home/".trae"), "CODEX_HOME":str(home/".codex"),
                            "CLAUDE_CONFIG_DIR":str(home/".claude"),
                            "OPENCODE_CONFIG_DIR":str(home/".config/opencode"),
                            "SKILLS_DIR":str(home/".agents/skills"),
                            "TRAE_SKILLS_DIR":str(home/".trae/skills"),
                            "CLAUDE_SKILLS_DIR":str(home/".claude/skills")})
        return environment

    def test_simple_deploy_repoints_old_launcher_and_removes_only_owned_dangling_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"bin").mkdir();(root/"config").mkdir()
            (root/"bin/opc-agent-model").symlink_to(REPO_ROOT/"scripts/agent-model-policy.py")
            legacy=root/"config/agent-model-policy.toml"
            legacy.symlink_to(REPO_ROOT/"config/agent-model-policy.toml")
            result=subprocess.run([str(REPO_ROOT/"deploy-herdr.sh"),"--simple-only"],
                                  env=self.model_environment(root),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((root/"bin/opc-agent-model").readlink(),REPO_ROOT/"scripts/agent_launcher.py")
            self.assertFalse(legacy.is_symlink())

    def test_unowned_legacy_configuration_blocks_bootstrap_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/"config").mkdir()
            legacy=root/"config/agent-model-policy.toml";legacy.write_text("user legacy")
            result=subprocess.run([str(REPO_ROOT/"deploy-herdr.sh"),"--simple-only"],
                                  env=self.model_environment(root),capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(legacy.read_text(),"user legacy")
            self.assertFalse((root/"bin").exists())
            self.assertFalse((root/"config/policy.toml").exists())

    def test_simple_only_deploys_role_panel_and_toolbar_mod(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            sources={name:REPO_ROOT/f"config/herdr-mod/{name}" for name in ("flow-roles","quick-tabs")}
            for source in sources.values():
                self.assertTrue((source/"main.js").is_file())
            result=subprocess.run([str(REPO_ROOT/"deploy-herdr.sh"),"--simple-only"],
                                  env=self.model_environment(root),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            for name,source in sources.items():
                self.assertEqual((root/f"mods/{name}").readlink(),source)

    def test_lightweight_mod_conflict_prevents_all_deployment_writes(self):
        for name in ("flow-roles","quick-tabs"):
            for linked in (False,True):
                with self.subTest(name=name,linked=linked), tempfile.TemporaryDirectory() as directory:
                    root=Path(directory);(root/"mods").mkdir()
                    destination=root/f"mods/{name}"
                    if linked:
                        owned=root/"user-mod";owned.mkdir();destination.symlink_to(owned)
                    else:destination.mkdir()
                    result=subprocess.run([str(REPO_ROOT/"deploy-herdr.sh"),"--simple-only"],
                                          env=self.model_environment(root),capture_output=True,text=True)
                    self.assertNotEqual(result.returncode,0)
                    self.assertFalse((root/"bin").exists())
                    self.assertFalse((root/"config").exists())
                    self.assertFalse((root/"templates").exists())
                    self.assertTrue(destination.exists())

    def test_simple_only_alias_deploys_current_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([str(REPO_ROOT/"deploy-herdr.sh"),"--simple-only"],
                                    env=self.model_environment(root),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((root/"bin/opc-agent-model").resolve(),REPO_ROOT/"scripts/agent_launcher.py")

    def test_default_flow_skill_deploy_dry_run_is_zero_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            result=subprocess.run([str(REPO_ROOT/"deploy-skills.sh"),"--default-flow","--dry-run"],
                                  env=self.skill_environment(root),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("agent_launcher.py",result.stdout)
            self.assertEqual(list(root.iterdir()),[])

    def test_invalid_runtime_prevents_default_flow_and_skill_deploy(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            config=root/"config/policy.toml";config.parent.mkdir();config.write_text("schema_version=2")
            result=subprocess.run([str(REPO_ROOT/"deploy-skills.sh"),"--default-flow"],
                                  env=self.skill_environment(root),capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse((root/"home").exists())
            self.assertFalse((root/"bin").exists())
            self.assertEqual(config.read_text(),"schema_version=2")

    def test_default_flow_deploy_installs_runtime_before_enabling_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            result=subprocess.run([str(REPO_ROOT/"deploy-skills.sh"),"--default-flow"],
                                  env=self.skill_environment(root),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((root/"bin/opc-agent-model").resolve(),REPO_ROOT/"scripts/agent_launcher.py")
            self.assertTrue((root/"config/policy.toml").exists())
            self.assertTrue((root/"templates/dev.md").exists())
            self.assertTrue((root/"home/.agents/skills/herdr-flow-simple-orchestrator").exists())
            self.assertIn("herdr-flow-default.md",(root/"home/.codex/AGENTS.md").read_text())

    def test_models_only_deploys_links_without_running_core_or_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                env=self.model_environment(root), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "bin/opc-agent-model").resolve(), REPO_ROOT / "scripts/agent_launcher.py")
            self.assertEqual((root / "config/policy.toml").resolve(), REPO_ROOT / "config/agents-role.example.toml")
            self.assertTrue((root / "templates/dev.md").is_symlink())
            self.assertNotIn("herdr-flow preflight", result.stdout)
            cli = subprocess.run([str(root / "bin/opc-agent-model"), "--help"],
                                 capture_output=True, text=True)
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertIn("launch", cli.stdout)
            self.assertNotIn("policy-set", cli.stdout)

    def test_models_only_preserves_user_schema3_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config/policy.toml"
            config.parent.mkdir()
            custom = (REPO_ROOT / "config/agents-role.example.toml").read_text().replace('agent = "claude"', 'agent = "codex"')
            config.write_text(custom)
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                                    env=self.model_environment(root), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(config.read_text(), custom)
            self.assertFalse(config.is_symlink())

    def test_models_only_legacy_config_blocks_before_any_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config/policy.toml"
            config.parent.mkdir()
            config.write_text("schema_version=2")
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                                    env=self.model_environment(root), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(config.read_text(), "schema_version=2")
            self.assertFalse((root / "bin").exists())
            self.assertFalse((root / "templates").exists())

    def test_models_only_dry_run_is_zero_write_and_conflict_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = self.model_environment(root)
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only", "--dry-run"],
                                    env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(root.iterdir()), [])
            (root / "bin").mkdir()
            conflict = root / "bin/opc-agent-model"
            conflict.write_text("user-owned")
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                                    env=environment, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(conflict.read_text(), "user-owned")
            self.assertFalse((root / "config").exists())

    def test_models_only_migrates_exact_legacy_copy_with_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "templates"
            target.mkdir()
            source = REPO_ROOT / "config/herdr-core/generic-templates/dev.md"
            original = source.read_text().replace("exec opc-agent-model launch --role developer",
                                                 "exec traex --model GPT-5.6-Sol")
            (target / "dev.md").write_text(original)
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                                    env=self.model_environment(root), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((target / "dev.md").is_symlink())
            self.assertEqual((target / "dev.md.pre-model-policy").read_text(), original)

    def test_models_only_does_not_migrate_custom_template_body(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "templates"
            target.mkdir()
            text = (REPO_ROOT / "config/herdr-core/generic-templates/dev.md").read_text() + '\nCustom instruction\n'
            (target / "dev.md").write_text(text)
            result = subprocess.run([str(REPO_ROOT / "deploy-herdr.sh"), "--models-only"],
                                    env=self.model_environment(root), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / "dev.md").read_text(), text)
            self.assertFalse((root / "bin").exists())


if __name__ == "__main__":
    unittest.main()
