from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from herdr_flow.configuration import (
    ConfigurationError,
    load_configuration,
    resolve_project,
)


class ConfigurationLoadingTest(unittest.TestCase):
    def test_loads_one_strict_versioned_portable_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            (portable / "workflows").mkdir(parents=True)
            (portable / "schemas").mkdir()
            (portable / "projects").mkdir()
            local.mkdir()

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
                {
                    "schema_version": "herdr-flow.schema-registry@1",
                    "schemas": [],
                },
            )
            self._write_json(
                portable / "projects" / "spatial-runtime.yaml",
                {
                    "schema_version": "herdr-flow.project-profile@1",
                    "id": "spatial-runtime",
                    "workspaces": {
                        "analysis_skills": {
                            "responsibility": "diagnosis skills",
                        },
                        "target": {
                            "responsibility": "source under diagnosis",
                        },
                        "test_provider": {
                            "responsibility": "managed tests",
                        },
                    },
                    "instructions": [],
                    "skills": [],
                    "test_entries": [],
                    "command_allowlists": {
                        "build": [
                            ["just", "pack"],
                            ["just", "build_runtime"],
                        ],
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

            catalog = load_configuration(
                portable_root=portable,
                local_root=local,
            )

            self.assertEqual(tuple(catalog.workflows), ("bug-fix",))
            self.assertEqual(str(catalog.workflows["bug-fix"].version), "1.0.0")
            self.assertEqual(
                catalog.schema_registry.schema_version, "herdr-flow.schema-registry@1"
            )
            self.assertEqual(tuple(catalog.projects), ("spatial-runtime",))
            self.assertEqual(catalog.provider_defaults.default_provider, "traex")
            self.assertTrue(str(catalog.fingerprint).startswith("sha256:"))

    def test_loads_safe_block_yaml_not_only_json_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            (portable / "providers.yaml").write_text(
                textwrap.dedent("""\
                    schema_version: herdr-flow.provider-defaults@1
                    default_provider: traex
                    providers:
                      traex:
                        executable: traecli
                        default_model: default
                        default_permission_profile: standard
                    """),
                encoding="utf-8",
            )

            catalog = load_configuration(
                portable_root=portable,
                local_root=local,
            )

            self.assertEqual(catalog.provider_defaults.default_provider, "traex")

    def test_rejects_missing_unknown_and_unsupported_provider_fields(self) -> None:
        cases = {
            "missing": (
                {
                    "schema_version": "herdr-flow.provider-defaults@1",
                    "providers": {},
                },
                "configuration_missing_field",
            ),
            "unknown": (
                {
                    "schema_version": "herdr-flow.provider-defaults@1",
                    "default_provider": "traex",
                    "providers": {},
                    "fallback_provider": "claude",
                },
                "configuration_unknown_field",
            ),
            "unsupported_version": (
                {
                    "schema_version": "herdr-flow.provider-defaults@2",
                    "default_provider": "traex",
                    "providers": {},
                },
                "configuration_unsupported_version",
            ),
        }
        for name, (providers, reason_code) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                self._write_json(portable / "providers.yaml", providers)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(caught.exception.reason_code, reason_code)

    def test_rejects_embedded_credentials_at_any_configuration_depth(self) -> None:
        cases = {
            "provider_api_key": (
                "providers.yaml",
                ("providers", "traex", "api_key"),
                "sk-not-a-real-key",
            ),
            "project_token": (
                "projects/spatial-runtime.yaml",
                ("workspaces", "target", "token"),
                "not-a-real-token",
            ),
        }
        for name, (relative_path, keys, secret) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                path = portable / relative_path
                document = json.loads(path.read_text(encoding="utf-8"))
                parent = document
                for key in keys[:-1]:
                    parent = parent[key]
                parent[keys[-1]] = secret
                self._write_json(path, document)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_secret_forbidden",
                )
                self.assertNotIn(secret, str(caught.exception))

    def test_project_resolution_applies_only_the_permitted_cwd_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            (local / "projects").mkdir(parents=True)
            default_target = root / "repos" / "spatial_runtime-default"
            override_target = root / "repos" / "spatial_runtime-worktree"
            analysis = root / "repos" / "spruntime-analysis-toolkit"
            tests = root / "repos" / "pui_automation"
            for path in (default_target, override_target, analysis, tests):
                path.mkdir(parents=True)
            self._write_json(
                local / "projects" / "spatial-runtime.local.yaml",
                {
                    "schema_version": "herdr-flow.project-binding@1",
                    "project": "spatial-runtime",
                    "workspaces": {
                        "target": str(default_target),
                        "analysis_skills": str(analysis),
                        "test_provider": str(tests),
                    },
                    "scratch_roots": {},
                    "device_selectors": {},
                },
            )

            catalog = load_configuration(portable_root=portable, local_root=local)
            resolved = resolve_project(
                catalog,
                project="spatial-runtime",
                cwd_override=override_target,
            )

            self.assertEqual(
                resolved.workspaces["target"].realpath, override_target.resolve()
            )
            self.assertEqual(resolved.workspaces["target"].source, "cli")
            self.assertEqual(
                resolved.workspaces["analysis_skills"].realpath, analysis.resolve()
            )
            self.assertEqual(resolved.workspaces["analysis_skills"].source, "local")
            self.assertEqual(
                resolved.workspaces["test_provider"].realpath, tests.resolve()
            )
            self.assertEqual(resolved.workspaces["test_provider"].source, "local")

    def test_project_resolution_rejects_nested_case_and_symlink_aliases(self) -> None:
        for conflict in ("nested", "case", "symlink_alias"):
            with (
                self.subTest(conflict=conflict),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                target = root / "repos" / "target"
                test_provider = root / "repos" / "tests"
                target.mkdir(parents=True)
                test_provider.mkdir(parents=True)
                if conflict == "nested":
                    analysis = target / "skills"
                    analysis.mkdir()
                elif conflict == "case":
                    analysis = Path(str(target).upper())
                else:
                    analysis = root / "repos" / "analysis-link"
                    analysis.symlink_to(target, target_is_directory=True)
                self._write_project_binding(
                    local,
                    target=target,
                    analysis=analysis,
                    tests=test_provider,
                )
                catalog = load_configuration(portable_root=portable, local_root=local)

                with self.assertRaises(ConfigurationError) as caught:
                    resolve_project(catalog, project="spatial-runtime")

                self.assertEqual(caught.exception.reason_code, "project_path_conflict")

    def test_provider_local_override_has_precedence_and_changes_fingerprint(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local_without_override = root / "local-default"
            local_with_override = root / "local-override"
            self._write_minimal_catalog(portable)
            local_without_override.mkdir()
            local_with_override.mkdir()
            self._write_json(
                local_with_override / "providers.local.yaml",
                {
                    "schema_version": "herdr-flow.provider-overrides@1",
                    "providers": {
                        "traex": {
                            "executable": "/opt/trae/bin/traecli",
                            "default_model": "named-model",
                        }
                    },
                },
            )

            defaults = load_configuration(
                portable_root=portable,
                local_root=local_without_override,
            )
            overridden = load_configuration(
                portable_root=portable,
                local_root=local_with_override,
            )

            provider = overridden.effective_providers["traex"]
            self.assertEqual(provider.executable, "/opt/trae/bin/traecli")
            self.assertEqual(provider.default_model, "named-model")
            self.assertEqual(provider.default_permission_profile, "standard")
            self.assertNotEqual(defaults.fingerprint, overridden.fingerprint)

    def test_catalog_fingerprint_is_versioned_and_stable_across_order_and_process(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable_a = root / "portable-a"
            portable_b = root / "portable-b"
            local_a = root / "local-a"
            local_b = root / "local-b"
            self._write_minimal_catalog(portable_a)
            self._write_minimal_catalog(portable_b)
            local_a.mkdir()
            local_b.mkdir()
            for path in portable_b.rglob("*.yaml"):
                value = json.loads(path.read_text(encoding="utf-8"))
                self._write_json(path, self._reverse_mappings(value))

            catalog_a = load_configuration(portable_root=portable_a, local_root=local_a)
            catalog_b = load_configuration(portable_root=portable_b, local_root=local_b)

            self.assertEqual(
                catalog_a.fingerprint_version,
                "herdr-flow.configuration-catalog@1",
            )
            self.assertEqual(catalog_a.fingerprint, catalog_b.fingerprint)
            environment = os.environ.copy()
            environment.update(
                {
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                }
            )
            script = (
                "from pathlib import Path; "
                "from herdr_flow.configuration import load_configuration; "
                f"print(load_configuration(portable_root=Path({str(portable_b)!r}), "
                f"local_root=Path({str(local_b)!r})).fingerprint)"
            )
            result = subprocess.run(
                [sys.executable, "-c", script],
                capture_output=True,
                check=False,
                env=environment,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), str(catalog_a.fingerprint))

    def test_every_portable_document_rejects_unknown_root_fields(self) -> None:
        paths = (
            "workflows/bug-fix.yaml",
            "schemas/registry.yaml",
            "projects/spatial-runtime.yaml",
        )
        for relative_path in paths:
            with (
                self.subTest(path=relative_path),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                path = portable / relative_path
                document = json.loads(path.read_text(encoding="utf-8"))
                document["future_field"] = "must not be ignored"
                self._write_json(path, document)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_unknown_field",
                )

    def test_project_resolution_fingerprints_selected_instructions_and_skills(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            target = root / "repos" / "spatial_runtime"
            analysis = root / "repos" / "spruntime-analysis-toolkit"
            tests = root / "repos" / "pui_automation"
            for path in (target, analysis, tests):
                path.mkdir(parents=True)
            (target / "AGENTS.md").write_text(
                "# Target instructions\n", encoding="utf-8"
            )
            (analysis / "skills" / "analysis").mkdir(parents=True)
            (analysis / "skills" / "analysis" / "SKILL.md").write_text(
                "# Analysis skill\n",
                encoding="utf-8",
            )
            (tests / "skills" / "task-manager").mkdir(parents=True)
            (tests / "skills" / "task-manager" / "SKILL.md").write_text(
                "# Test entry\n",
                encoding="utf-8",
            )
            profile_path = portable / "projects" / "spatial-runtime.yaml"
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            profile["instructions"] = [{"workspace": "target", "path": "AGENTS.md"}]
            profile["skills"] = [
                {
                    "id": "analysis",
                    "workspace": "analysis_skills",
                    "path": "skills/analysis/SKILL.md",
                }
            ]
            profile["test_entries"] = [
                {
                    "id": "task-manager",
                    "workspace": "test_provider",
                    "path": "skills/task-manager/SKILL.md",
                }
            ]
            self._write_json(profile_path, profile)
            self._write_project_binding(
                local,
                target=target,
                analysis=analysis,
                tests=tests,
            )

            catalog = load_configuration(portable_root=portable, local_root=local)
            resolved = resolve_project(catalog, project="spatial-runtime")

            self.assertEqual(
                str(resolved.instructions[0].digest),
                "sha256:30d6cb88b07040fee73e00fab13a323d8ba409332c90c0c08cda77ed300d5f02",
            )
            self.assertEqual(resolved.skills[0].id, "analysis")
            self.assertEqual(
                str(resolved.skills[0].digest),
                "sha256:c1989bce6541a3357d8ecb1706a6cc9dfa875cabc0231c8cf64dd54d0ae391bf",
            )
            self.assertEqual(resolved.test_entries[0].id, "task-manager")
            self.assertEqual(
                str(resolved.test_entries[0].digest),
                "sha256:3daa3b84fdb83d0a6b1fb8d9b9a2d30cf6b8152153bbeaf2e5977ef0f49bf780",
            )
            self.assertEqual(
                resolved.command_allowlists["build"],
                (("just", "pack"), ("just", "build_runtime")),
            )

    def test_nested_configuration_shapes_reject_unknown_fields(self) -> None:
        mutations = {
            "schema_registry_entry": (
                "schemas/registry.yaml",
                lambda document: document["schemas"].append(
                    {
                        "id": "analysis",
                        "version": "1.0.0",
                        "path": "analysis.schema.json",
                        "future_field": True,
                    }
                ),
            ),
            "project_workspace": (
                "projects/spatial-runtime.yaml",
                lambda document: document["workspaces"]["target"].update(
                    {"future_field": True}
                ),
            ),
            "command_allowlist": (
                "projects/spatial-runtime.yaml",
                lambda document: document["command_allowlists"].update(
                    {"deploy": [["forbidden"]]}
                ),
            ),
        }
        for name, (relative_path, mutate) in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                path = portable / relative_path
                document = json.loads(path.read_text(encoding="utf-8"))
                mutate(document)
                self._write_json(path, document)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_unknown_field",
                )

    def test_duplicate_workflow_and_project_identities_are_rejected(self) -> None:
        duplicates = {
            "workflow": (
                "workflows/bug-fix.yaml",
                "workflows/bug-fix-copy.yaml",
            ),
            "project": (
                "projects/spatial-runtime.yaml",
                "projects/spatial-runtime-copy.yaml",
            ),
        }
        for name, (source_name, duplicate_name) in duplicates.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                source = portable / source_name
                duplicate = portable / duplicate_name
                duplicate.write_bytes(source.read_bytes())

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_identity_conflict",
                )

    def test_spatial_runtime_rejects_any_other_build_capability(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            path = portable / "projects" / "spatial-runtime.yaml"
            document = json.loads(path.read_text(encoding="utf-8"))
            document["command_allowlists"]["build"].append(
                ["./gradlew", "assembleRelease"]
            )
            self._write_json(path, document)

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(
                caught.exception.reason_code,
                "project_build_allowlist_invalid",
            )

    def test_yaml_duplicate_fields_are_rejected_instead_of_last_writer_wins(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            (portable / "providers.yaml").write_text(
                textwrap.dedent("""\
                    schema_version: herdr-flow.provider-defaults@1
                    default_provider: traex
                    default_provider: claude
                    providers: {}
                    """),
                encoding="utf-8",
            )

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(
                caught.exception.reason_code,
                "configuration_duplicate_field",
            )

    def test_project_binding_requires_absolute_workspace_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            self._write_project_binding(
                local,
                target=Path("relative/spatial_runtime"),
                analysis=root / "analysis",
                tests=root / "tests",
            )

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(
                caught.exception.reason_code,
                "configuration_invalid",
            )

    def test_configuration_files_cannot_escape_declared_roots_through_symlinks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            outside = root / "outside-project.yaml"
            outside.write_bytes(
                (portable / "projects" / "spatial-runtime.yaml").read_bytes()
            )
            (portable / "projects" / "spatial-runtime.yaml").unlink()
            (portable / "projects" / "spatial-runtime.yaml").symlink_to(outside)

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(
                caught.exception.reason_code,
                "configuration_path_escape",
            )

    def test_invalid_semantic_versions_are_normalized_as_configuration_errors(
        self,
    ) -> None:
        invalid_documents = {
            "workflow": ("workflows/bug-fix.yaml", "version"),
            "registry": ("schemas/registry.yaml", None),
        }
        for name, (relative_path, version_field) in invalid_documents.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                path = portable / relative_path
                document = json.loads(path.read_text(encoding="utf-8"))
                if version_field is not None:
                    document[version_field] = "01.0.0"
                else:
                    document["schemas"].append(
                        {
                            "id": "analysis",
                            "version": "01.0.0",
                            "path": "analysis.schema.json",
                        }
                    )
                self._write_json(path, document)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_invalid",
                )

    def test_yaml_anchors_and_aliases_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            (portable / "providers.yaml").write_text(
                textwrap.dedent("""\
                    schema_version: herdr-flow.provider-defaults@1
                    default_provider: traex
                    providers:
                      traex:
                        executable: &executable traecli
                        default_model: *executable
                        default_permission_profile: standard
                    """),
                encoding="utf-8",
            )

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(caught.exception.reason_code, "configuration_invalid")

    def test_file_names_must_match_declared_workflow_and_project_identities(
        self,
    ) -> None:
        renames = {
            "workflow": (
                "workflows/bug-fix.yaml",
                "workflows/not-bug-fix.yaml",
            ),
            "project": (
                "projects/spatial-runtime.yaml",
                "projects/not-spatial-runtime.yaml",
            ),
        }
        for name, (source_name, renamed_name) in renames.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                portable = root / "portable"
                local = root / "local"
                self._write_minimal_catalog(portable)
                local.mkdir()
                (portable / source_name).rename(portable / renamed_name)

                with self.assertRaises(ConfigurationError) as caught:
                    load_configuration(portable_root=portable, local_root=local)

                self.assertEqual(
                    caught.exception.reason_code,
                    "configuration_identity_conflict",
                )

    def test_local_provider_executable_override_must_be_absolute(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portable = root / "portable"
            local = root / "local"
            self._write_minimal_catalog(portable)
            local.mkdir()
            self._write_json(
                local / "providers.local.yaml",
                {
                    "schema_version": "herdr-flow.provider-overrides@1",
                    "providers": {"traex": {"executable": "traecli-other"}},
                },
            )

            with self.assertRaises(ConfigurationError) as caught:
                load_configuration(portable_root=portable, local_root=local)

            self.assertEqual(caught.exception.reason_code, "configuration_invalid")

    def _write_json(self, path: Path, value: object) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def _write_minimal_catalog(self, portable: Path) -> None:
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
            {
                "schema_version": "herdr-flow.schema-registry@1",
                "schemas": [],
            },
        )
        self._write_json(
            portable / "projects" / "spatial-runtime.yaml",
            {
                "schema_version": "herdr-flow.project-profile@1",
                "id": "spatial-runtime",
                "workspaces": {
                    "analysis_skills": {"responsibility": "diagnosis skills"},
                    "target": {"responsibility": "source under diagnosis"},
                    "test_provider": {"responsibility": "managed tests"},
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

    def _write_project_binding(
        self,
        local: Path,
        *,
        target: Path,
        analysis: Path,
        tests: Path,
    ) -> None:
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

    def _reverse_mappings(self, value: object) -> object:
        if isinstance(value, dict):
            return {
                key: self._reverse_mappings(item)
                for key, item in reversed(tuple(value.items()))
            }
        if isinstance(value, list):
            return [self._reverse_mappings(item) for item in value]
        return value


if __name__ == "__main__":
    unittest.main()
