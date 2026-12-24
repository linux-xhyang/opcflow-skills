from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = REPO_ROOT / "config" / "herdr-core" / "templates"
ROLES = ("coordinator", "researcher", "scope", "document", "developer", "reviewer", "tester")
# Last commit that still carried the retired templates; used only to prove retirement.
RETIRED_SOURCE_COMMIT = "3bcad40dbe16fe5ab92843cb26919cf1c0be9ae6"
RETIRED_BUG_TEMPLATES = ("bug-analyzer", "bug-committer", "bug-developer", "bug-reviewer", "bug-tester")


def retired_source(relative: str) -> bytes | None:
    """Content a pre-migration install received from this repository, or None without history."""
    result = subprocess.run(["git", "show", f"{RETIRED_SOURCE_COMMIT}:{relative}"], cwd=REPO_ROOT,
                            capture_output=True, check=False)
    return result.stdout if result.returncode == 0 and result.stdout else None


class DeployScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        tools = tempfile.TemporaryDirectory()
        self.addCleanup(tools.cleanup)
        self.tools = Path(tools.name).resolve()

    def environment(self, root=None, home=None, templates=None):
        """Minimal environment: nothing but PATH is inherited, so no real configuration can leak in.

        The interpreter running the tests is first on PATH: the launcher needs Python 3.11+
        and must not depend on packages found through the real home directory.
        """
        root, home = root or self.root, home or self.root / "home"
        python = self.tools / "python3"
        if not python.exists():
            python.symlink_to(sys.executable)
        return {"PATH": str(self.tools) + os.pathsep + os.environ["PATH"], "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
                "XDG_STATE_HOME": str(home / ".local/state"), "PYTHONDONTWRITEBYTECODE": "1",
                "OPCFLOW_MODEL_BIN_DIR": str(root / "bin"), "OPCFLOW_MODEL_POLICY_DST": str(root / "config/policy.toml"),
                "HERDR_TEMPLATES_DIR": str(templates or root / "templates"), "HERDR_MODS_DIR": str(root / "mods"),
                "HERDR_APP_HOME": str(root / "herdr-app"), "HERDR_LAYOUTS_DIR": str(root / "herdr-app/layouts")}

    def deploy(self, *args, root=None, script=None, templates=None):
        return subprocess.run([str(script or REPO_ROOT / "deploy-herdr.sh"), *args],
                              env=self.environment(root, templates=templates), capture_output=True, text=True)

    def copy_repository(self, destination=None):
        """Full deployment syncs generated files inside the repo it runs from; use a copy."""
        project = destination or self.root / "project"
        project.mkdir()
        for name in ("config", "scripts"):
            shutil.copytree(REPO_ROOT / name, project / name)
        shutil.copy2(REPO_ROOT / "deploy-herdr.sh", project / "deploy-herdr.sh")
        return project

    @staticmethod
    def snapshot(templates):
        """Link targets, file contents and directory markers of one templates directory."""
        result = {}
        for path in templates.iterdir():
            result[path.name] = (os.readlink(path) if path.is_symlink()
                                 else path.read_bytes() if path.is_file() else None)
        return result

    def linked_roles(self, root=None):
        templates = Path(root or self.root) / "templates"
        return {path.name: os.readlink(path) for path in templates.glob("*.md") if path.is_symlink()}

    # Templates and script content

    def test_repository_has_exactly_seven_name_matched_role_templates(self):
        names = {path.name for path in TEMPLATES.iterdir()}
        self.assertEqual(names, {role + ".md" for role in ROLES})
        self.assertFalse((REPO_ROOT / "config/herdr-core/generic-templates").exists())
        for role in ROLES:
            text = (TEMPLATES / f"{role}.md").read_text(encoding="utf-8")
            header, body = text.split("---\n", 2)[1:]
            self.assertIn(f"name: {role}\n", header)
            self.assertIn(f"command: zsh -ic 'exec opc-agent-model launch --role {role}'\n", header)
            self.assertNotIn("herdr-flow agent", text)
            self.assertIn(role, body.lower())
            if role == "coordinator":
                # The Coordinator entry reports to the user; it has no worker reporting line.
                self.assertNotIn("hc send <协调者地址>", body)
                self.assertIn("没有 parent terminal", body)
            else:
                self.assertIn("hc send <协调者地址>", body)
                self.assertIn(f"{role}:", body)

    def test_formal_package_config_and_packaging_are_absent(self):
        for relative in ("src", "config/herdr-flow", "pyproject.toml", "uv.lock", "acceptance-manifest.json",
                         "tests/acceptance-cases.json", "tests/fixtures"):
            self.assertFalse((REPO_ROOT / relative).exists(), relative)

    def test_script_has_no_formal_release_or_package_dependency(self):
        source = (REPO_ROOT / "deploy-herdr.sh").read_text(encoding="utf-8")
        for retired in ("herdr_flow", "herdr-flow", "PYTHONPATH", "cp -R", "config/herdr-core/*",
                        "allow-dirty", "rollback", "recover", "doctor", "diagnose", "support-bundle",
                        "generic_template"):
            self.assertNotIn(retired, source)
        self.assertIn("preflight_role_template", source)
        self.assertIn("retire_obsolete_templates", source)

    def test_retired_operations_are_rejected(self):
        for args in (("--allow-dirty",), ("doctor",), ("rollback", "target"), ("recover", "--complete", "op"),
                     ("diagnose", "op"), ("gc",), ("support-bundle", "out")):
            with self.subTest(args=args):
                result = self.deploy(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(list(self.root.iterdir()), [])

    # Deployment

    def test_simple_only_links_the_seven_role_templates(self):
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linked_roles(), {role + ".md": str(TEMPLATES / f"{role}.md") for role in ROLES})
        self.assertEqual((self.root / "bin/opc-agent-model").readlink(), REPO_ROOT / "scripts/agent_launcher.py")
        self.assertFalse((self.root / "home").exists())

    def test_full_deploy_dry_run_is_zero_write_and_has_no_release_dependency(self):
        project = self.copy_repository()
        result = self.deploy("--dry-run", "--no-switch", root=self.root, script=project / "deploy-herdr.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        for role in ROLES:
            self.assertIn(f"role template: {role} -> ", result.stdout)
        self.assertNotIn("herdr-flow", result.stdout)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["project"])
        self.assertFalse((self.root / "home").exists())

    def test_full_deploy_links_templates_without_release_state(self):
        project = self.copy_repository()
        result = self.deploy("--no-switch", root=self.root, script=project / "deploy-herdr.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linked_roles(), {role + ".md": str(project / "config/herdr-core/templates" / f"{role}.md")
                                               for role in ROLES})
        for name in ("releases", "deployments"):
            self.assertFalse((self.root / "home/.local/share/herdr-flow" / name).exists())
            self.assertFalse((self.root / "home/.local/state/herdr-flow" / name).exists())
        self.assertFalse((self.root / "home/.config/herdr-flow").exists())

    def test_dry_run_never_writes(self):
        result = self.deploy("--simple-only", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    # Collisions

    def test_role_template_collision_blocks_before_any_writes(self):
        source = (TEMPLATES / "developer.md").read_bytes()
        foreign = self.root / "user-template.md"
        foreign.write_bytes(b"user template")
        variants = {
            "different-file": lambda dst: dst.write_bytes(b"user template"),
            "directory": lambda dst: dst.mkdir(),
            "foreign-link": lambda dst: dst.symlink_to(foreign),
            "dangling-foreign-link": lambda dst: dst.symlink_to(self.root / "missing.md"),
        }
        for label, create in variants.items():
            with self.subTest(variant=label):
                templates = self.root / label / "templates"
                templates.mkdir(parents=True)
                destination = templates / "developer.md"
                create(destination)
                before = self.snapshot(templates)
                result = self.deploy("--simple-only", root=self.root / label)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("developer.md", result.stderr)
                self.assertEqual({path.name for path in templates.iterdir()}, {"developer.md"})
                self.assertEqual(self.snapshot(templates), before)
                self.assertEqual(sorted(path.name for path in (self.root / label).iterdir()), ["templates"])

    def test_identical_regular_file_is_replaced_by_the_repository_link(self):
        templates = self.root / "templates"
        templates.mkdir()
        shutil.copy2(TEMPLATES / "developer.md", templates / "developer.md")
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linked_roles()["developer.md"], str(TEMPLATES / "developer.md"))

    def test_existing_repository_links_are_left_in_place(self):
        self.deploy("--simple-only")
        before = self.linked_roles()
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.linked_roles(), before)
        self.assertEqual(sum("role template:" in line and "已链接" in line for line in result.stdout.splitlines()), 7)

    # Retirement of obsolete entries

    def test_owned_obsolete_links_are_retired(self):
        templates = self.root / "templates"
        templates.mkdir()
        for name in ("dev", "review", "test"):
            # The repository source is gone, so an installed link is a dangling alias.
            (templates / f"{name}.md").symlink_to(REPO_ROOT / "config/herdr-core/generic-templates" / f"{name}.md")
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in templates.iterdir()), sorted(role + ".md" for role in ROLES))
        self.assertEqual(result.stdout.count("退役已确认属于本仓库的旧模板"), 3)

    def test_foreign_obsolete_links_and_files_are_preserved_and_reported(self):
        templates = self.root / "templates"
        templates.mkdir()
        user_file = self.root / "user-dev.md"
        user_file.write_text("user template")
        (templates / "dev.md").symlink_to(user_file)
        user_link = self.root / "user-review.md"
        user_link.write_text("user template")
        (templates / "review.md").symlink_to(user_link)
        (templates / "test.md").write_text("user edited test template")
        (templates / "dev.md.pre-model-policy").write_text("old backup")
        (templates / "bug-custom.md").write_text("custom bug template")
        (templates / "bug-analyzer.md").mkdir()
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.readlink(templates / "dev.md"), str(user_file))
        self.assertEqual(os.readlink(templates / "review.md"), str(user_link))
        self.assertEqual((templates / "test.md").read_text(), "user edited test template")
        self.assertEqual((templates / "dev.md.pre-model-policy").read_text(), "old backup")
        self.assertEqual((templates / "bug-custom.md").read_text(), "custom bug template")
        self.assertTrue((templates / "bug-analyzer.md").is_dir())
        for name in ("dev.md", "review.md", "test.md", "dev.md.pre-model-policy", "bug-custom.md"):
            self.assertIn(name, result.stdout)
        self.assertNotIn("退役已确认属于本仓库的旧模板", result.stdout)
        self.assertEqual({name for name, target in self.linked_roles().items() if target.startswith(str(TEMPLATES))},
                         {role + ".md" for role in ROLES})

    def test_old_managed_regular_files_are_retired_only_with_exact_content(self):
        for name in RETIRED_BUG_TEMPLATES:
            content = retired_source(f"config/herdr-core/templates/{name}.md")
            if content is None:
                self.skipTest("retired template content is unavailable without repository history")
            with self.subTest(template=name):
                label = self.root / name
                templates = label / "templates"
                templates.mkdir(parents=True)
                (templates / f"{name}.md").write_bytes(content)
                result = self.deploy("--simple-only", root=label)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((templates / f"{name}.md").exists())
                self.assertFalse((templates / f"{name}.md").is_symlink())
                self.assertEqual(len(self.linked_roles(label)), 7)
                edited = self.root / (name + "-edited")
                templates = edited / "templates"
                templates.mkdir(parents=True)
                (templates / f"{name}.md").write_bytes(content + b"\nuser edit\n")
                result = self.deploy("--simple-only", root=edited)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((templates / f"{name}.md").read_bytes(), content + b"\nuser edit\n")
                self.assertIn(f"{name}.md", result.stdout)

    def test_dry_run_reports_retirement_without_removing_anything(self):
        templates = self.root / "templates"
        templates.mkdir()
        owned = templates / "dev.md"
        owned.symlink_to(REPO_ROOT / "config/herdr-core/generic-templates/dev.md")
        foreign = templates / "review.md"
        foreign.write_text("user template")
        result = self.deploy("--simple-only", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(owned.is_symlink())
        self.assertEqual(foreign.read_text(), "user template")
        self.assertIn(f"rm {owned}", result.stdout)
        self.assertNotIn(f"rm {foreign}", result.stdout)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["templates"])

    # Foreign links and unusable roots

    def deploy_both_modes(self, label, templates=None):
        """Run simple-only and full deployment against one prepared root."""
        base = self.root / label
        project = self.copy_repository(base / "project")
        return [(mode, self.deploy(*args, root=base, script=project / "deploy-herdr.sh", templates=templates))
                for mode, args in (("simple-only", ("--simple-only",)), ("full", ("--no-switch",)))]

    def test_foreign_launcher_link_is_preserved_in_both_modes(self):
        for dangling in (False, True):
            label = f"launcher-{int(dangling)}"
            base = self.root / label
            (base / "bin").mkdir(parents=True)
            target = base / "user-launcher"
            if not dangling:
                target.write_text("user launcher")
            link = base / "bin/opc-agent-model"
            link.symlink_to(target)
            before = sorted(path.name for path in base.iterdir())
            for mode, result in self.deploy_both_modes(label):
                with self.subTest(dangling=dangling, mode=mode):
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("opc-agent-model", result.stderr)
                    self.assertEqual(os.readlink(link), str(target))
                    self.assertEqual(sorted(path.name for path in base.iterdir()), sorted(before + ["project"]))
                    self.assertEqual([path.name for path in (base / "bin").iterdir()], ["opc-agent-model"])

    def test_unusable_directory_roots_are_rejected_before_any_write(self):
        def template_root_file(base):
            (base / "templates").write_text("not a directory")
        def template_root_dangling_link(base):
            (base / "templates").symlink_to(base / "missing")
        def template_root_link_to_file(base):
            (base / "file").write_text("file")
            (base / "templates").symlink_to(base / "file")
        def launcher_root_file(base):
            (base / "bin").write_text("not a directory")
        def template_ancestor_file(base):
            (base / "ancestor").write_text("not a directory")
        variants = {"template-root-file": (template_root_file, "templates"),
                    "template-root-dangling-link": (template_root_dangling_link, "templates"),
                    "template-root-link-to-file": (template_root_link_to_file, "templates"),
                    "launcher-root-file": (launcher_root_file, "bin"),
                    "template-ancestor-file": (template_ancestor_file, "ancestor/templates")}
        for name, (prepare, unusable) in variants.items():
            label = "root-" + name
            base = self.root / label
            base.mkdir()
            prepare(base)
            before = sorted(path.name for path in base.iterdir())
            templates = base / unusable if "/" in unusable else None
            for mode, result in self.deploy_both_modes(label, templates):
                with self.subTest(variant=name, mode=mode):
                    self.assertEqual(result.returncode, 2, result.stderr)
                    # The message names the first unusable component: the root or an ancestor of it.
                    self.assertIn(str(base / unusable.split("/")[0]), result.stderr)
                    self.assertEqual(sorted(path.name for path in base.iterdir()), sorted(before + ["project"]))

    def test_foreign_mod_layout_and_app_config_links_are_rejected_before_any_write(self):
        project = self.copy_repository()
        mod = sorted(path.parent.name for path in (project / "config/herdr-mod").glob("*/mod.json"))[0]
        user_directory = self.root / "user-mod"
        user_directory.mkdir()
        user_file = self.root / "user.json"
        user_file.write_text("{}")
        cases = {"mod": ("mods/" + mod, user_directory),
                 "layout": ("herdr-app/layouts/emacs-main.json", user_file),
                 "app-config": ("herdr-app/keys.json", user_file)}
        for name, (relative, target) in cases.items():
            with self.subTest(target=name):
                base = self.root / name
                destination = base / relative
                destination.parent.mkdir(parents=True)
                destination.symlink_to(target)
                result = self.deploy("--no-switch", root=base, script=project / "deploy-herdr.sh")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(str(destination), result.stderr)
                self.assertEqual(os.readlink(destination), str(target))
                # Nothing was written: only the planted link and the directories leading to it exist.
                created = sorted(str(path.relative_to(base)) for path in base.rglob("*") if path != destination)
                parts = destination.parent.relative_to(base).parts
                self.assertEqual(created, sorted(str(Path(*parts[:index + 1])) for index in range(len(parts))))

    # Launcher, configuration and default flow

    def test_simple_deploy_repoints_old_launcher_and_removes_only_owned_dangling_config(self):
        (self.root / "bin").mkdir()
        (self.root / "config").mkdir()
        (self.root / "bin/opc-agent-model").symlink_to(REPO_ROOT / "scripts/agent-model-policy.py")
        legacy = self.root / "config/agent-model-policy.toml"
        legacy.symlink_to(REPO_ROOT / "config/agent-model-policy.toml")
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "bin/opc-agent-model").readlink(), REPO_ROOT / "scripts/agent_launcher.py")
        self.assertFalse(legacy.is_symlink())

    def test_unowned_legacy_configuration_blocks_bootstrap_without_overwrite(self):
        (self.root / "config").mkdir()
        legacy = self.root / "config/agent-model-policy.toml"
        legacy.write_text("user legacy")
        result = self.deploy("--simple-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(legacy.read_text(), "user legacy")
        self.assertFalse((self.root / "bin").exists())
        self.assertFalse((self.root / "config/policy.toml").exists())

    def test_simple_only_deploys_role_panel_and_toolbar_mod(self):
        sources = {name: REPO_ROOT / f"config/herdr-mod/{name}" for name in ("flow-roles", "quick-tabs")}
        for source in sources.values():
            self.assertTrue((source / "main.js").is_file())
        result = self.deploy("--simple-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, source in sources.items():
            self.assertEqual((self.root / f"mods/{name}").readlink(), source)

    def test_lightweight_mod_conflict_prevents_all_deployment_writes(self):
        for name in ("flow-roles", "quick-tabs"):
            for linked in (False, True):
                with self.subTest(name=name, linked=linked), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / "mods").mkdir()
                    destination = root / f"mods/{name}"
                    if linked:
                        owned = root / "user-mod"
                        owned.mkdir()
                        destination.symlink_to(owned)
                    else:
                        destination.mkdir()
                    result = self.deploy("--simple-only", root=root)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((root / "bin").exists())
                    self.assertFalse((root / "config").exists())
                    self.assertFalse((root / "templates").exists())
                    self.assertTrue(destination.exists())

    def test_models_only_alias_deploys_the_same_role_templates(self):
        result = self.deploy("--models-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "bin/opc-agent-model").resolve(), REPO_ROOT / "scripts/agent_launcher.py")
        self.assertEqual((self.root / "config/policy.toml").resolve(), REPO_ROOT / "config/agents-role.example.toml")
        self.assertEqual(set(self.linked_roles()), {role + ".md" for role in ROLES})
        self.assertNotIn("preflight", result.stdout)
        cli = subprocess.run([str(self.root / "bin/opc-agent-model"), "--help"], capture_output=True, text=True)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertIn("launch", cli.stdout)
        self.assertNotIn("policy-set", cli.stdout)

    def test_models_only_preserves_user_schema3_configuration(self):
        config = self.root / "config/policy.toml"
        config.parent.mkdir()
        custom = (REPO_ROOT / "config/agents-role.example.toml").read_text().replace('agent = "claude"', 'agent = "codex"')
        config.write_text(custom)
        result = self.deploy("--models-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.read_text(), custom)
        self.assertFalse(config.is_symlink())

    def test_models_only_legacy_config_blocks_before_any_writes(self):
        config = self.root / "config/policy.toml"
        config.parent.mkdir()
        config.write_text("schema_version=2")
        result = self.deploy("--models-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(config.read_text(), "schema_version=2")
        self.assertFalse((self.root / "bin").exists())
        self.assertFalse((self.root / "templates").exists())

    def test_models_only_dry_run_is_zero_write_and_conflict_is_not_overwritten(self):
        environment = self.environment()
        script = str(REPO_ROOT / "deploy-herdr.sh")
        result = subprocess.run([script, "--models-only", "--dry-run"], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])
        (self.root / "bin").mkdir()
        conflict = self.root / "bin/opc-agent-model"
        conflict.write_text("user-owned")
        result = subprocess.run([script, "--models-only"], env=environment, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(conflict.read_text(), "user-owned")
        self.assertFalse((self.root / "config").exists())

    def skill_environment(self, root):
        environment = self.environment(root)
        home = root / "home"
        environment.update({"TRAE_HOME": str(home / ".trae"), "CODEX_HOME": str(home / ".codex"),
                            "CLAUDE_CONFIG_DIR": str(home / ".claude"), "OPENCODE_CONFIG_DIR": str(home / ".config/opencode"),
                            "SKILLS_DIR": str(home / ".agents/skills"), "TRAE_SKILLS_DIR": str(home / ".trae/skills"),
                            "CLAUDE_SKILLS_DIR": str(home / ".claude/skills")})
        return environment

    def test_default_flow_skill_deploy_dry_run_is_zero_write(self):
        result = subprocess.run([str(REPO_ROOT / "deploy-skills.sh"), "--default-flow", "--dry-run"],
                                env=self.skill_environment(self.root), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("agent_launcher.py", result.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_runtime_prevents_default_flow_and_skill_deploy(self):
        config = self.root / "config/policy.toml"
        config.parent.mkdir()
        config.write_text("schema_version=2")
        result = subprocess.run([str(REPO_ROOT / "deploy-skills.sh"), "--default-flow"],
                                env=self.skill_environment(self.root), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "home").exists())
        self.assertFalse((self.root / "bin").exists())
        self.assertEqual(config.read_text(), "schema_version=2")

    def test_default_flow_deploy_installs_runtime_before_enabling_rules(self):
        result = subprocess.run([str(REPO_ROOT / "deploy-skills.sh"), "--default-flow"],
                                env=self.skill_environment(self.root), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "bin/opc-agent-model").resolve(), REPO_ROOT / "scripts/agent_launcher.py")
        self.assertTrue((self.root / "config/policy.toml").exists())
        self.assertEqual(set(self.linked_roles()), {role + ".md" for role in ROLES})
        self.assertTrue((self.root / "home/.agents/skills/herdr-flow-simple-orchestrator").exists())
        self.assertIn("herdr-flow-default.md", (self.root / "home/.codex/AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
