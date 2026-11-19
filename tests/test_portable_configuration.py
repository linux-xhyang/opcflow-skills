from __future__ import annotations

import json
import hashlib
from pathlib import Path
import tempfile
import unittest

from herdr_flow.configuration import (
    ConfigurationError,
    configuration_doctor_payload,
    load_configuration,
    resolve_project,
    resolve_role_profile,
)
from herdr_flow.workflow import WorkflowDefinition


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PORTABLE_ROOT = REPOSITORY_ROOT / "config" / "herdr-flow"

BUG_SCHEMAS = (
    "analysis@1.0",
    "change@1.0",
    "review@1.0",
    "test@1.0",
    "commit@1.0",
    "repair-change@1.0",
    "feedback-bundle@1.0",
    "bug-result@1.0",
)


class PortableConfigurationTest(unittest.TestCase):
    def test_production_catalog_resolves_only_the_bug_workflow_and_local_project(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "local"
            target = root / "repos" / "spatial_runtime"
            analysis = root / "repos" / "spruntime-analysis-toolkit"
            tests = root / "repos" / "pui_automation"
            self._materialize_bound_resources(target, analysis, tests)
            self._write_project_binding(local, target, analysis, tests)

            catalog = load_configuration(
                portable_root=PORTABLE_ROOT,
                local_root=local,
            )
            resolved = resolve_project(catalog, project="spatial-runtime")
            schema_identities = tuple(
                entry["id"] for entry in catalog.schema_registry.schemas
            )
            workflow = WorkflowDefinition.parse(
                catalog.workflows["bug-fix"],
                available_schemas=frozenset(schema_identities),
            )
            doctor = configuration_doctor_payload(catalog, resolved)

            self.assertEqual(tuple(catalog.workflows), ("bug-fix",))
            self.assertEqual(workflow.identity, "bug-fix@1.0.0")
            self.assertEqual(schema_identities, BUG_SCHEMAS)
            self.assertEqual(tuple(catalog.projects), ("spatial-runtime",))
            self.assertEqual(catalog.provider_defaults.default_provider, "traex")
            self.assertEqual(doctor["status"], "ready")
            self.assertEqual(doctor["configuration"]["workflows"], ["bug-fix"])
            self.assertEqual(doctor["project"]["id"], "spatial-runtime")
            self.assertEqual(
                tuple(resolved.workspaces),
                ("analysis_skills", "target", "test_provider"),
            )
            self.assertEqual(
                resolved.command_allowlists["build"],
                (("just", "pack"), ("just", "build_runtime")),
            )
            self.assertEqual(
                resolved.command_allowlists["test"],
                tuple(
                    ("smartest-task-manager", action)
                    for action in (
                        "validate",
                        "plan",
                        "claim",
                        "heartbeat",
                        "update",
                        "release",
                    )
                ),
            )
            self.assertEqual(
                resolved.workspaces["target"].realpath,
                target.resolve(),
            )
            self.assertEqual(
                resolved.workspaces["analysis_skills"].realpath,
                analysis.resolve(),
            )
            self.assertEqual(
                resolved.workspaces["test_provider"].realpath,
                tests.resolve(),
            )

    def test_every_bug_role_resolves_to_one_exact_trae_profile_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory) / "local"
            local.mkdir()
            catalog = load_configuration(
                portable_root=PORTABLE_ROOT,
                local_root=local,
            )
            expected_capabilities = {
                "analyzer": ("read_source",),
                "developer": (
                    "read_source",
                    "write_exact_paths",
                    "run_allowlisted",
                ),
                "reviewer": ("read_source",),
                "tester": ("read_source", "run_controlled_tests"),
                "committer": (
                    "inspect_git",
                    "stage_exact_paths",
                    "commit_once",
                ),
            }

            for role, capabilities in expected_capabilities.items():
                with self.subTest(role=role):
                    profile = resolve_role_profile(catalog, role=role)
                    self.assertEqual(profile.role, role)
                    self.assertEqual(profile.provider, "traex")
                    self.assertEqual(profile.executable, "traecli")
                    self.assertEqual(profile.model, "GPT-5.6-Sol")
                    self.assertEqual(profile.launch_profile, "embedded-herdr")
                    self.assertEqual(
                        profile.permission_profile,
                        f"{role}-{'read-only' if role in {'analyzer', 'reviewer'} else 'controlled'}",
                    )
                    self.assertEqual(profile.capabilities, capabilities)
                    self.assertEqual(profile.sandbox, "workspace-write")
                    self.assertEqual(profile.permission_mode, "default")
                    self.assertEqual(profile.approval_policy, "never")
                    self.assertIn("Agent", profile.disallowed_tools)
                    self.assertIn("Task", profile.disallowed_tools)
                    self.assertTrue(profile.automatic_eligible)

            with self.assertRaises(ConfigurationError) as caught:
                resolve_role_profile(catalog, role="triage")
            self.assertEqual(caught.exception.reason_code, "role_profile_not_found")

    def test_native_templates_are_exact_provider_neutral_artifact_roles(self) -> None:
        template_root = REPOSITORY_ROOT / "config" / "herdr-core" / "templates"
        expected = {
            "bug-analyzer.md": ("analyzer", "analysis.json"),
            "bug-developer.md": ("developer", "change.json"),
            "bug-reviewer.md": ("reviewer", "review.json"),
            "bug-tester.md": ("tester", "test.json"),
            "bug-committer.md": ("committer", "commit.json"),
        }

        self.assertEqual(
            tuple(sorted(path.name for path in template_root.glob("*.md"))),
            tuple(sorted(expected)),
        )
        for filename, (role, artifact) in expected.items():
            with self.subTest(role=role):
                text = (template_root / filename).read_text(encoding="utf-8")
                self.assertIn(f"name: bug-{role}", text)
                self.assertIn(
                    f"command: herdr-flow agent launch --role {role}",
                    text,
                )
                self.assertIn(artifact, text)
                self.assertIn("不得启动子 Agent", text)
                self.assertIn("Artifact", text)
                self.assertNotIn("claude", text.lower())
                self.assertNotIn("hc send", text)

        tester = (template_root / "bug-tester.md").read_text(encoding="utf-8")
        for obligation in (
            "plan",
            "claim",
            "lease_token",
            "heartbeat",
            "update",
            "release",
            "validate",
            "恢复",
            "--keep-device",
        ):
            self.assertIn(obligation, tester)
        developer = (template_root / "bug-developer.md").read_text(encoding="utf-8")
        self.assertIn("just pack", developer)
        self.assertIn("just build_runtime", developer)

    def test_registry_paths_are_real_bug_schemas_and_future_workflows_are_absent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory) / "local"
            local.mkdir()
            catalog = load_configuration(
                portable_root=PORTABLE_ROOT,
                local_root=local,
            )

            for entry in catalog.schema_registry.schemas:
                with self.subTest(schema=entry["id"]):
                    path = PORTABLE_ROOT / entry["path"]
                    self.assertTrue(path.is_file())
                    schema = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(schema["x-herdr-schema-identity"], entry["id"])
                    self.assertEqual(schema["x-herdr-semantic-version"], entry["version"])

            portable_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in sorted(PORTABLE_ROOT.rglob("*"))
                if path.is_file()
            )
            self.assertNotIn("/Users/", portable_text)
            self.assertNotIn("requirement-research", portable_text.lower())
            self.assertNotIn("requirement-development", portable_text.lower())
            self.assertEqual(tuple(catalog.workflows), ("bug-fix",))

    def test_portable_config_and_native_templates_match_the_release_snapshot(self) -> None:
        snapshot_path = (
            REPOSITORY_ROOT
            / "tests"
            / "fixtures"
            / "portable-config-template-digests.json"
        )
        expected = json.loads(snapshot_path.read_text(encoding="utf-8"))
        roots = (
            REPOSITORY_ROOT / "config" / "herdr-flow",
            REPOSITORY_ROOT / "config" / "herdr-core" / "templates",
        )
        actual = {
            str(path.relative_to(REPOSITORY_ROOT)): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for root in roots
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }
        self.assertEqual(actual, expected)

    def test_loading_local_overrides_never_rewrites_user_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "user-config" / "herdr-flow"
            templates = root / "user-config" / "herdr-core" / "templates"
            local.mkdir(parents=True)
            templates.mkdir(parents=True)
            override = local / "providers.local.yaml"
            override.write_text(
                json.dumps(
                    {
                        "schema_version": "herdr-flow.provider-overrides@1",
                        "providers": {
                            "traex": {
                                "executable": "/opt/trae/bin/traecli",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            custom_template = templates / "custom.md"
            custom_template.write_text("user-owned template\n", encoding="utf-8")
            before = {
                override: override.read_bytes(),
                custom_template: custom_template.read_bytes(),
            }

            catalog = load_configuration(
                portable_root=PORTABLE_ROOT,
                local_root=local,
            )

            self.assertEqual(
                resolve_role_profile(catalog, role="analyzer").executable,
                "/opt/trae/bin/traecli",
            )
            self.assertEqual(
                {path: path.read_bytes() for path in before},
                before,
            )

    def _materialize_bound_resources(
        self,
        target: Path,
        analysis: Path,
        tests: Path,
    ) -> None:
        resources = {
            target / "AGENTS.md": "# target instructions\n",
            analysis
            / ".trae"
            / "skills"
            / "meego-analyzer"
            / "SKILL.md": "# analysis entry\n",
            tests / "AGENTS.md": "# managed test instructions\n",
            tests
            / ".trae"
            / "skills"
            / "smartest-task-manager"
            / "scripts"
            / "task_manager.py": "# managed test entry\n",
        }
        for path, content in resources.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def _write_project_binding(
        self,
        local: Path,
        target: Path,
        analysis: Path,
        tests: Path,
    ) -> None:
        projects = local / "projects"
        projects.mkdir(parents=True)
        (projects / "spatial-runtime.local.yaml").write_text(
            json.dumps(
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
                }
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    unittest.main()
