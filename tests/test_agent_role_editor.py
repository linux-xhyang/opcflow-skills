from pathlib import Path
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import agent_launcher as launcher
from tests.test_agent_runtime_policy import BASE


class AgentRoleEditorTest(unittest.TestCase):
    def setUp(self):
        # Cache fixtures describe the default provider. Individual routing tests
        # supply their own environment; the developer's shell must not alter it.
        provider_environment = mock.patch.dict(os.environ, dict.fromkeys((
            "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
        ), ""))
        provider_environment.start()
        self.addCleanup(provider_environment.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "source"
        self.workspace.mkdir()
        self.global_config = self.root / "agents_role.toml"
        self.global_config.write_text(BASE)
        self.project_config = self.workspace / ".herdr" / "agents_role.toml"

    def request(self, op, scope="project", **extra):
        return launcher.editor_request({
            "op": op,
            "scope": scope,
            "workspace": str(self.workspace),
            "global_config": str(self.global_config),
            **extra,
        })

    def write_project(self, text):
        self.project_config.parent.mkdir()
        self.project_config.write_text(text)

    def role(self, response, name="developer"):
        return next(row for row in response["roles"] if row["role"] == name)

    def test_read_reports_precedence_sources_and_configured_values(self):
        self.write_project('schema_version=3\n[roles.developer]\nagent="claude"\n')
        response = self.request("read")
        row = self.role(response)
        self.assertEqual((row["agent"], row["model"]), ("claude", "claude-default"))
        self.assertEqual((row["agent_source"], row["model_source"]), ("project", "agent-default"))
        self.assertEqual(row["configured"]["agent"], {"kind": "set", "value": "claude"})
        self.assertEqual(row["configured"]["model"], {"kind": "inherit"})
        self.assertEqual(response["agents"], ["claude", "codex", "custom"])

    def test_preview_changed_agent_drops_old_role_model_without_writing(self):
        before = self.global_config.read_bytes()
        preview = self.request("preview", changes={
            "developer": {"agent": {"kind": "set", "value": "claude"}}
        })
        row = self.role(preview)
        self.assertEqual((row["agent"], row["model"]), ("claude", "claude-default"))
        self.assertEqual(self.global_config.read_bytes(), before)
        self.assertFalse(self.project_config.exists())

    def test_native_default_and_inherit_are_distinct(self):
        read = self.request("read")
        native = self.request("save", changes={
            "developer": {"model": {"kind": "native"}}
        }, revision=read["revision"])
        self.assertIsNone(self.role(native)["model"])
        self.assertEqual(self.role(native)["configured"]["model"], {"kind": "native"})
        self.assertIn('model = ""', self.project_config.read_text())

        inherited = self.request("save", changes={
            "developer": {"model": {"kind": "inherit"}}
        }, revision=native["revision"])
        self.assertEqual(self.role(inherited)["model"], "codex-role")
        self.assertEqual(self.role(inherited)["configured"]["model"], {"kind": "inherit"})
        self.assertNotIn("model =", self.project_config.read_text())

    def test_save_preserves_comments_skills_profiles_permissions_and_other_roles(self):
        original = BASE.replace(
            '[roles.developer]\nagent = "codex"\nmodel = "codex-role"\nskills = ["research"]',
            '# role comment\n[roles.developer]\nagent = "codex" # keep field note\nmodel = "codex-role"\nskills = ["research"]\n\n# other\n[roles.tester]\nmodel = "test-model"',
        )
        self.global_config.write_text(original)
        read = self.request("read", "global")
        saved = self.request("save", "global", changes={
            "developer": {
                "agent": {"kind": "set", "value": "claude"},
                "model": {"kind": "set", "value": "sonnet"},
            }
        }, revision=read["revision"])
        text = self.global_config.read_text()
        self.assertIn("# role comment", text)
        self.assertIn("# keep field note", text)
        self.assertIn('skills = ["research"]', text)
        self.assertIn('[roles.tester]\nmodel = "test-model"', text)
        self.assertIn('[agents.custom]\ncommand = ["custom"]', text)
        self.assertEqual((self.role(saved)["agent"], self.role(saved)["model"]), ("claude", "sonnet"))
        self.assertEqual(Path(saved["backup_path"]).read_text(), original)

    def test_conflict_never_overwrites_external_change(self):
        read = self.request("read")
        self.write_project("schema_version=3\n# external\n")
        with self.assertRaisesRegex(launcher.PolicyError, "conflict"):
            self.request("save", changes={
                "tester": {"model": {"kind": "set", "value": "new"}}
            }, revision=read["revision"])
        self.assertEqual(self.project_config.read_text(), "schema_version=3\n# external\n")

    def test_project_save_rechecks_global_dependency(self):
        read = self.request("read")
        self.global_config.write_text(BASE.replace("codex-default", "externally-changed"))
        with self.assertRaisesRegex(launcher.PolicyError, "conflict"):
            self.request("save", changes={
                "tester": {"model": {"kind": "set", "value": "new"}}
            }, revision=read["revision"])
        self.assertFalse(self.project_config.exists())

    def test_global_symlink_is_preserved_and_canonical_target_is_backed_up(self):
        real = self.root / "real.toml"
        real.write_text(BASE)
        self.global_config.unlink()
        self.global_config.symlink_to(real.name)
        read = self.request("read", "global")
        saved = self.request("save", "global", changes={
            "tester": {"model": {"kind": "set", "value": "test-model"}}
        }, revision=read["revision"])
        self.assertTrue(self.global_config.is_symlink())
        self.assertEqual(Path(saved["target"]["canonical_path"]), real.resolve())
        self.assertIn('model = "test-model"', real.read_text())
        self.assertEqual(Path(saved["backup_path"]).read_text(), BASE)

    def test_symlink_target_change_is_a_conflict(self):
        first = self.root / "first.toml"
        second = self.root / "second.toml"
        first.write_text(BASE)
        second.write_text(BASE)
        self.global_config.unlink()
        self.global_config.symlink_to(first.name)
        read = self.request("read", "global")
        self.global_config.unlink()
        self.global_config.symlink_to(second.name)
        with self.assertRaisesRegex(launcher.PolicyError, "conflict"):
            self.request("save", "global", changes={
                "tester": {"model": {"kind": "native"}}
            }, revision=read["revision"])
        self.assertEqual(first.read_text(), BASE)
        self.assertEqual(second.read_text(), BASE)

    def test_ambiguous_toml_is_rejected_without_writing(self):
        ambiguous = BASE.replace("[roles.developer]", '[roles."developer"]')
        self.global_config.write_text(ambiguous)
        read = self.request("read", "global")
        with self.assertRaises(launcher.PolicyError):
            self.request("save", "global", changes={
                "developer": {"model": {"kind": "native"}}
            }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), ambiguous)

    def test_atomic_replace_failure_leaves_config_unchanged(self):
        read = self.request("read", "global")
        with mock.patch.object(launcher.os, "replace", side_effect=OSError("atomic failed")):
            with self.assertRaisesRegex(OSError, "atomic failed"):
                self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": "new"}}
                }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), BASE)

    def test_late_content_edit_during_backup_is_rejected_before_replace(self):
        read = self.request("read", "global")
        external = BASE.replace("codex-role", "external-role")
        original_chmod = launcher.os.chmod

        def change_after_backup(path, mode):
            original_chmod(path, mode)
            if ".bak." in Path(path).name:
                self.global_config.write_text(external)

        with mock.patch.object(launcher.os, "chmod", side_effect=change_after_backup):
            with self.assertRaisesRegex(launcher.PolicyError, "conflict"):
                self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": "ours"}}
                }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), external)

    def test_late_symlink_swap_during_backup_is_rejected(self):
        first = self.root / "first.toml"
        second = self.root / "second.toml"
        first.write_text(BASE)
        second.write_text(BASE)
        self.global_config.unlink()
        self.global_config.symlink_to(first.name)
        read = self.request("read", "global")
        original_chmod = launcher.os.chmod

        def swap_after_backup(path, mode):
            original_chmod(path, mode)
            if ".bak." in Path(path).name:
                self.global_config.unlink()
                self.global_config.symlink_to(second.name)

        with mock.patch.object(launcher.os, "chmod", side_effect=swap_after_backup):
            with self.assertRaisesRegex(launcher.PolicyError, "conflict"):
                self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": "ours"}}
                }, revision=read["revision"])
        self.assertEqual(first.read_text(), BASE)
        self.assertEqual(second.read_text(), BASE)
        self.assertEqual(self.global_config.resolve(), second.resolve())

    def test_every_write_uses_stable_sidecar_lock(self):
        for scope in ("project", "global"):
            with self.subTest(scope=scope):
                read = self.request("read", scope)
                opened = []
                original_open = Path.open

                def record_open(path, *args, **kwargs):
                    if args and args[0] == "a+b":
                        opened.append(Path(path))
                    return original_open(path, *args, **kwargs)

                with mock.patch.object(Path, "open", record_open):
                    self.request("save", scope, changes={
                        "tester": {"model": {"kind": "set", "value": f"{scope}-model"}}
                    }, revision=read["revision"])
                self.assertEqual(len(opened), 1)
                self.assertTrue(opened[0].name.endswith(".lock"))
                self.assertNotEqual(opened[0], self.project_config if scope == "project" else self.global_config)

    def test_external_change_immediately_after_replace_is_not_owned_or_successful(self):
        for mode in ("content", "replace"):
            with self.subTest(mode=mode):
                self.global_config.write_text(BASE)
                read = self.request("read", "global")
                external = BASE.replace("codex-role", f"external-{mode}")
                original_replace = launcher.os.replace
                commit_seen = False

                def replace_then_external(source, target):
                    nonlocal commit_seen
                    original_replace(source, target)
                    if not commit_seen:
                        commit_seen = True
                        if mode == "content":
                            Path(target).write_text(external)
                        else:
                            foreign = self.root / f"foreign-{mode}.toml"
                            foreign.write_text(external)
                            original_replace(foreign, target)

                with mock.patch.object(launcher.os, "replace", side_effect=replace_then_external):
                    with self.assertRaisesRegex(launcher.PolicyError, "ownership"):
                        self.request("save", "global", changes={
                            "developer": {"model": {"kind": "set", "value": "ours"}}
                        }, revision=read["revision"])
                self.assertEqual(self.global_config.read_text(), external)

    def test_unique_backup_never_follows_or_overwrites_fixed_backup(self):
        for unsafe in ("file", "symlink"):
            with self.subTest(unsafe=unsafe):
                self.global_config.write_text(BASE)
                fixed = self.global_config.with_name(self.global_config.name + ".bak")
                fixed.unlink(missing_ok=True)
                unrelated = self.root / f"unrelated-{unsafe}.txt"
                unrelated.write_text("do not touch")
                if unsafe == "file":
                    fixed.write_text("existing backup")
                else:
                    fixed.symlink_to(unrelated.name)
                read = self.request("read", "global")
                saved = self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": f"saved-{unsafe}"}}
                }, revision=read["revision"])
                actual = Path(saved["backup_path"])
                self.assertNotEqual(actual, fixed)
                self.assertTrue(actual.is_file())
                self.assertFalse(actual.is_symlink())
                self.assertEqual(actual.read_text(), BASE)
                if unsafe == "file":
                    self.assertEqual(fixed.read_text(), "existing backup")
                else:
                    self.assertTrue(fixed.is_symlink())
                    self.assertEqual(unrelated.read_text(), "do not touch")

    def test_readback_must_match_requested_fields_including_inherit_absence(self):
        read = self.request("read", "global")
        original_reload = launcher._consistent_reload
        calls = 0

        def stale_readback(config, scope):
            nonlocal calls
            calls += 1
            parsed, revision = original_reload(config, scope)
            if calls == 3:
                parsed["global"]["roles"]["developer"]["model"] = "still-present"
            return parsed, revision

        with mock.patch.object(launcher, "_consistent_reload", side_effect=stale_readback):
            with self.assertRaisesRegex(launcher.PolicyError, "should be inherited"):
                self.request("save", "global", changes={
                    "developer": {"model": {"kind": "inherit"}}
                }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), BASE)

    def test_failed_replace_does_not_rollback_external_edit(self):
        read = self.request("read", "global")
        external = BASE.replace("codex-role", "external-after-failure")

        def fail_after_external(_source, _target):
            self.global_config.write_text(external)
            raise OSError("atomic failed")

        with mock.patch.object(launcher.os, "replace", side_effect=fail_after_external):
            with self.assertRaisesRegex(OSError, "atomic failed"):
                self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": "ours"}}
                }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), external)

    def test_readback_failure_does_not_rollback_subsequent_writer(self):
        read = self.request("read", "global")
        external = BASE.replace("codex-role", "external-after-commit")
        original_reload = launcher._consistent_reload
        calls = 0

        def fail_readback(config, scope):
            nonlocal calls
            calls += 1
            if calls == 3:
                self.global_config.write_text(external)
                raise launcher.PolicyError("readback failed")
            return original_reload(config, scope)

        with mock.patch.object(launcher, "_consistent_reload", side_effect=fail_readback):
            with self.assertRaisesRegex(launcher.PolicyError, "readback failed"):
                self.request("save", "global", changes={
                    "tester": {"model": {"kind": "set", "value": "ours"}}
                }, revision=read["revision"])
        self.assertEqual(self.global_config.read_text(), external)

    def test_parse_is_bracketed_by_matching_dependency_snapshots(self):
        original_load = launcher.load_config
        calls = 0
        changed = BASE.replace("codex-role", "changed-during-parse")

        def mutate_after_parse(*args, **kwargs):
            nonlocal calls
            calls += 1
            result = original_load(*args, **kwargs)
            if calls == 2:
                self.global_config.write_text(changed)
            return result

        with mock.patch.object(launcher, "load_config", side_effect=mutate_after_parse):
            response = self.request("read", "global")
        self.assertEqual(self.role(response)["model"], "changed-during-parse")
        self.assertEqual(response["revision"]["target"]["digest"], launcher._file_snapshot(self.global_config)["digest"])

    def test_implicit_missing_global_supports_project_and_global_save(self):
        for scope in ("project", "global"):
            with self.subTest(scope=scope):
                root = self.root / scope
                workspace = root / "source"
                xdg = root / "xdg"
                workspace.mkdir(parents=True)
                request = {"scope": scope, "workspace": str(workspace)}
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}, clear=True):
                    read = launcher.editor_request({"op": "read", **request})
                    saved = launcher.editor_request({
                        "op": "save", **request,
                        "changes": {"tester": {"model": {"kind": "set", "value": f"{scope}-model"}}},
                        "revision": read["revision"],
                    })
                target = workspace / ".herdr" / "agents_role.toml" if scope == "project" else xdg / "opcflow" / "agents_role.toml"
                self.assertTrue(target.exists())
                self.assertEqual(self.role(saved, "tester")["model"], f"{scope}-model")
                if scope == "project":
                    self.assertFalse((xdg / "opcflow" / "agents_role.toml").exists())

    def test_trae_catalog_uses_only_config_name_and_honors_command_override(self):
        payload = [{"name": "Selectable", "config_name": "selector"},
                   {"name": "Display only", "config_name": None}]
        commands = (["/opt/bin/traecli", "--no-daemon"], ["traex", "--no-daemon"])
        for command in commands:
            with self.subTest(command=command):
                config = launcher.load_config(self.workspace, self.global_config)
                config["global"]["agents"]["claude"]["command"] = list(command)
                result = mock.Mock(returncode=0, stdout=json.dumps(payload), stderr="")
                with mock.patch.object(launcher.subprocess, "run", return_value=result) as run:
                    catalog = launcher.discover_models(config, "claude")
                run.assert_called_once_with(command[:1] + ["models", "--json"],
                                            capture_output=True, text=True, timeout=5, check=False)
                self.assertEqual(config["global"]["agents"]["claude"]["command"], command)
                self.assertEqual(catalog["status"], "partial")
                self.assertEqual(catalog["models"][0]["value"], "selector")
                self.assertTrue(catalog["models"][0]["selectable"])
                self.assertFalse(catalog["models"][1]["selectable"])
                self.assertIsNone(catalog["models"][1]["value"])

    def test_trae_catalog_removes_only_the_exact_no_daemon_token(self):
        config = launcher.load_config(self.workspace, self.global_config)
        command = ["/opt/--no-daemon/traex", "--no-daemon", "--no-daemon"]
        config["global"]["agents"]["claude"]["command"] = command
        result = mock.Mock(returncode=0, stdout=json.dumps([{"name": "M", "config_name": "m"}]), stderr="")
        with mock.patch.object(launcher.subprocess, "run", return_value=result) as run:
            catalog = launcher.discover_models(config, "claude")
        run.assert_called_once_with(["/opt/--no-daemon/traex", "models", "--json"],
                                    capture_output=True, text=True, timeout=5, check=False)
        self.assertEqual((catalog["status"], [item["value"] for item in catalog["models"]]),
                         ("available", ["m"]))
        self.assertEqual(config["global"]["agents"]["claude"]["command"], command)
        for lookalike in ("--no-daemon=1", "--daemon", "models"):
            with self.subTest(lookalike=lookalike):
                config["global"]["agents"]["claude"]["command"] = ["traex", lookalike]
                with mock.patch.object(launcher.subprocess, "run",
                                       side_effect=AssertionError("must not execute")):
                    catalog = launcher.discover_models(config, "claude")
                self.assertEqual(catalog["status"], "unavailable")

    def test_context_changing_or_positional_prefixes_never_read_or_execute_catalog(self):
        commands = (["traex", "exec"], ["traex", "run", "prompt"],
                    ["codex", "--oss"], ["codex", "--remote"],
                    ["codex", "-p", "work"], ["codex", "-c", "x=y"],
                    ["codex", "--no-daemon", "exec"], ["codex", "--no-daemon", "models"],
                    ["claude", "--settings", "alternate.json"], ["claude", "prompt"])
        for command in commands:
            with self.subTest(command=command):
                config = launcher.load_config(self.workspace, self.global_config)
                config["global"]["agents"]["custom"]["command"] = list(command)
                with mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not execute")), \
                     mock.patch.object(launcher, "_read_catalog_json", side_effect=AssertionError("must not read default cache")):
                    catalog = launcher.discover_models(config, "custom")
                self.assertEqual(catalog["status"], "unavailable")
                self.assertIn("context", catalog["source"].lower())

    def test_trae_timeout_is_a_safe_unavailable_catalog(self):
        config = launcher.load_config(self.workspace, self.global_config)
        config["global"]["agents"]["claude"]["command"] = ["traex"]
        with mock.patch.object(launcher.subprocess, "run", side_effect=launcher.subprocess.TimeoutExpired("traex", 5)):
            catalog = launcher.discover_models(config, "claude")
        self.assertEqual((catalog["status"], catalog["models"]), ("unavailable", []))

    def test_codex_catalog_honors_home_and_filters_visibility(self):
        home = self.root / "codex-home"; home.mkdir()
        (home / "models_cache.json").write_text(json.dumps({
            "fetched_at": "fresh", "identity": {"secret": "not returned"},
            "models": [{"slug": "listed", "display_name": "Ferry GPT-6.2-Astra 排331", "visibility": "list"},
                       {"slug": "hidden", "display_name": "Hidden", "visibility": "hide"}],
        }))
        config = launcher.load_config(self.workspace, self.global_config)
        config["global"]["agents"]["codex"]["command"] = ["codex", "--no-alt-screen", "--no-daemon"]
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}, clear=False), \
             mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not run Codex")):
            catalog = launcher.discover_models(config, "codex")
        self.assertEqual(catalog["status"], "cached")
        self.assertEqual(catalog["source"], "Codex account cache")
        self.assertEqual(catalog["freshness"], "fresh")
        self.assertEqual([item["value"] for item in catalog["models"]], ["listed"])
        self.assertEqual(catalog["models"][0]["label"], "Ferry GPT-6.2-Astra")
        self.assertNotIn("identity", json.dumps(catalog))

    def test_claude_gateway_cache_and_help_alias_fallback(self):
        home = self.root / "claude-home"; (home / "cache").mkdir(parents=True)
        cache = home / "cache/gateway-models.json"
        cache.write_text(json.dumps({"baseUrl": "https://secret.invalid", "fetchedAt": 123,
                                     "models": [{"id": "gateway/id", "display_name": "Gateway"}]}))
        config = launcher.load_config(self.workspace, self.global_config)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)}, clear=False):
            catalog = launcher.discover_models(config, "claude")
        self.assertEqual(catalog["models"][0]["value"], "gateway/id")
        self.assertNotIn("baseUrl", json.dumps(catalog))
        cache.unlink()
        help_result = mock.Mock(returncode=0, stdout="--model accepts fable, opus, or sonnet aliases", stderr="")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)}, clear=False), \
             mock.patch.object(launcher.subprocess, "run", return_value=help_result):
            aliases = launcher.discover_models(config, "claude")
        self.assertEqual(aliases["status"], "aliases")
        self.assertEqual([item["value"] for item in aliases["models"]], ["fable", "opus", "sonnet"])

    def test_custom_wrapper_is_never_invoked_for_catalog(self):
        config = launcher.load_config(self.workspace, self.global_config)
        config["global"]["agents"]["custom"]["command"] = ["wrapper", "codex"]
        with mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not invoke wrapper")):
            catalog = launcher.discover_models(config, "custom")
        self.assertEqual(catalog["status"], "unavailable")

    def test_provider_environment_does_not_read_unrelated_cache_or_run_commands(self):
        config = launcher.load_config(self.workspace, self.global_config)
        for agent, variable in (
            ("codex", "OPENAI_BASE_URL"),
            ("claude", "CLAUDE_CODE_USE_BEDROCK"),
            ("claude", "CLAUDE_CODE_USE_VERTEX"),
            ("claude", "CLAUDE_CODE_USE_FOUNDRY"),
        ):
            with self.subTest(variable=variable), mock.patch.dict(os.environ, {variable: "private-value"}, clear=True), \
                 mock.patch.object(launcher, "_read_catalog_json", side_effect=AssertionError("wrong provider cache")), \
                 mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not run")):
                catalog = launcher.discover_models(config, agent)
            self.assertEqual((catalog["status"], catalog["models"]), ("unavailable", []))
            self.assertNotIn("private-value", json.dumps(catalog))

    def test_claude_endpoint_uses_only_matching_gateway_catalog(self):
        config = launcher.load_config(self.workspace, self.global_config)
        payload = {"baseUrl": "https://matching.private", "models": [{"id": "matched-model"}]}
        for endpoint, expected in (("https://matching.private/", "cached"),
                                   ("https://different.private", "unavailable")):
            with self.subTest(endpoint=endpoint), mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": endpoint}, clear=True), \
                 mock.patch.object(launcher, "_read_catalog_json", return_value=payload), \
                 mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not run")):
                catalog = launcher.discover_models(config, "claude")
            self.assertEqual(catalog["status"], expected)
            self.assertNotIn(".private", json.dumps(catalog))
            self.assertEqual([item["value"] for item in catalog["models"]],
                             ["matched-model"] if expected == "cached" else [])

    def test_claude_custom_endpoint_without_cache_does_not_offer_default_aliases(self):
        config = launcher.load_config(self.workspace, self.global_config)
        with mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": "https://private.invalid"}, clear=True), \
             mock.patch.object(launcher, "_read_catalog_json", side_effect=launcher.PolicyError("missing")), \
             mock.patch.object(launcher.subprocess, "run", side_effect=AssertionError("must not run help")):
            catalog = launcher.discover_models(config, "claude")
        self.assertEqual((catalog["status"], catalog["models"]), ("unavailable", []))
        self.assertNotIn("private.invalid", json.dumps(catalog))
        self.assertIn("Custom", catalog["message"])

    def test_json_argv_transport_treats_model_as_literal_data(self):
        read = self.request("read")
        value = 'literal-$(touch never)-`id`'
        payload = json.dumps({
            "op": "preview", "scope": "project", "workspace": str(self.workspace),
            "global_config": str(self.global_config), "revision": read["revision"],
            "changes": {"developer": {"model": {"kind": "set", "value": value}}},
        })
        stdout = io.StringIO()
        with mock.patch("sys.stdout", stdout), mock.patch("subprocess.run", side_effect=AssertionError("must not spawn")):
            code = launcher.main(["config-json", "--request", payload])
        self.assertEqual(code, 0)
        self.assertEqual(self.role(json.loads(stdout.getvalue()))["model"], value)
        self.assertFalse((self.workspace / "never").exists())


if __name__ == "__main__":
    unittest.main()
