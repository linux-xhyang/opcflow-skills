from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import deploy_default_flow as deployment


class DefaultFlowDeploymentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"

    def test_dry_run_does_not_create_home_or_locks(self):
        results = deployment.deploy(home=self.home, dry_run=True)
        self.assertEqual({item["cli"] for item in results}, set(deployment.CLIS))
        self.assertFalse(self.home.exists())

    def test_all_cli_entries_share_rule_and_preserve_user_instructions(self):
        entries = deployment.targets(self.home)
        originals = {}
        for cli in ("trae", "codex", "claude", "opencode"):
            target = entries[cli]["instructions"]
            target.parent.mkdir(parents=True, exist_ok=True)
            originals[cli] = "# Existing user rules\n\nKeep my build commands.\n"
            target.write_text(originals[cli])
        results = deployment.deploy(home=self.home)
        for result in results:
            self.assertEqual(result["status"], "applied")
            self.assertTrue(Path(result["rule"]).is_symlink())
            self.assertEqual(Path(result["rule"]).resolve(), deployment.SOURCE.resolve())
            if result["cli"] in originals:
                self.assertTrue(Path(result["instructions"]).read_text().startswith(originals[result["cli"]]))
                self.assertEqual(Path(result["backup"]).read_text(), originals[result["cli"]])
        import yaml
        config = yaml.safe_load(entries["aider"]["instructions"].read_text())
        self.assertEqual(config["read"], [str(entries["aider"]["rule"])])

    def test_repeated_deployment_has_no_duplicates_or_new_backups(self):
        deployment.deploy(home=self.home)
        before = {str(p):p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        results = deployment.deploy(home=self.home)
        after = {str(p):p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertTrue(all(item["status"] == "unchanged" and item["backup"] is None for item in results))

    def test_conflict_preflight_leaves_every_other_cli_untouched(self):
        entries = deployment.targets(self.home)
        conflict = entries["opencode"]["rule"]
        conflict.parent.mkdir(parents=True)
        conflict.write_text("User rule")
        with self.assertRaisesRegex(ValueError, "user content"):
            deployment.deploy(home=self.home)
        self.assertEqual(conflict.read_text(), "User rule")
        self.assertFalse(entries["trae"]["root"].exists())
        self.assertFalse(entries["codex"]["root"].exists())

    def test_malformed_markers_block_without_overwriting_instructions(self):
        entry = deployment.targets(self.home)["trae"]
        entry["root"].mkdir(parents=True)
        original = "# User\n" + deployment.START + "\nunfinished\n"
        entry["instructions"].write_text(original)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            deployment.deploy(home=self.home)
        self.assertEqual(entry["instructions"].read_text(), original)
        self.assertFalse(entry["rule"].exists())

    def test_symlinked_user_instructions_are_not_replaced(self):
        entry = deployment.targets(self.home)["claude"]
        entry["root"].mkdir(parents=True)
        source = self.home / "my-user-rules.md"
        source.write_text("User instructions\n")
        entry["instructions"].symlink_to(source)
        with self.assertRaisesRegex(ValueError, "regular file"):
            deployment.deploy(home=self.home)
        self.assertTrue(entry["instructions"].is_symlink())
        self.assertEqual(source.read_text(), "User instructions\n")

    def test_aider_existing_read_paths_and_other_settings_survive(self):
        entry = deployment.targets(self.home)["aider"]
        entry["root"].mkdir(parents=True)
        original = "# Preferences\nmodel: example/model\nread:\n  - /tmp/existing.md\n# Keep this comment\nauto-commits: false\n"
        entry["instructions"].write_text(original)
        deployment.deploy(["aider"],home=self.home)
        import yaml
        changed = entry["instructions"].read_text()
        config = yaml.safe_load(changed)
        self.assertEqual(config["read"], ["/tmp/existing.md",str(entry["rule"])])
        self.assertEqual(config["model"], "example/model")
        self.assertFalse(config["auto-commits"])
        self.assertIn("# Keep this comment", changed)
        self.assertEqual(Path(next(entry["root"].glob(".aider.conf.yml.pre-herdr-flow.*"))).read_text(), original)

    def test_codex_global_override_is_updated_when_it_takes_precedence(self):
        directory = self.home / ".codex"
        directory.mkdir(parents=True)
        ordinary = directory / "AGENTS.md"
        override = directory / "AGENTS.override.md"
        ordinary.write_text("Ordinary user file\n")
        override.write_text("Override user file\n")
        result = deployment.deploy(["codex"],home=self.home)[0]
        self.assertEqual(result["instructions"],str(override.resolve()))
        self.assertIn(deployment.START, override.read_text())
        self.assertEqual(ordinary.read_text(),"Ordinary user file\n")


if __name__ == "__main__":
    unittest.main()
