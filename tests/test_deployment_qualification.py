from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from herdr_flow.deployment_qualification import DeploymentQualificationManifest


def _qualification_inputs() -> dict[str, object]:
    provider_profiles = [
        {
            "role": role,
            "permission_profile": profile,
            "key_digest": "sha256:" + character * 64,
            "record_digest": "sha256:" + character * 64,
            "outcome": "passed",
            "failure_reason": None,
        }
        for role, profile, character in (
            ("analyzer", "analyzer-read-only", "a"),
            ("developer", "developer-controlled", "b"),
            ("reviewer", "reviewer-read-only", "c"),
            ("tester", "tester-controlled", "d"),
            ("committer", "committer-controlled", "e"),
        )
    ]
    project_capabilities = [
        {
            "capability": "structural",
            "required": True,
            "outcome": "passed",
            "failure_reason": None,
            "key_digest": "sha256:" + "1" * 64,
            "record_digest": "sha256:" + "2" * 64,
        },
        *[
            {
                "capability": capability,
                "required": False,
                "outcome": "not_applicable",
                "failure_reason": "capability_not_selected",
                "key_digest": None,
                "record_digest": None,
            }
            for capability in (
                "build:just-pack",
                "build:just-build_runtime",
                "device:pui-managed-test-device",
            )
        ],
    ]
    provider_identity = {
        "provider": "traex",
        "core_version": "0.1.22",
        "core_protocol_generation": 1,
        "core_schema_digest": "sha256:" + "6" * 64,
        "core_binary_digest": "sha256:" + "5" * 64,
        "provider_cli_version": "0.217.0-alpha.5",
        "provider_binary_digest": "sha256:" + "7" * 64,
    }
    return {
        "generated_at": datetime(2026, 11, 24, 7, 0, tzinfo=timezone.utc),
        "merge_acceptance": {
            "schema": "herdr-flow.acceptance-manifest@1",
            "outcome": "accepted",
            "source_revision": "a" * 40,
            "manifest_digest": "sha256:" + "3" * 64,
        },
        "release": {
            "release_id": "0.1.0-fixture",
            "release_kind": "clean",
            "source_revision": "a" * 40,
            "release_digest": "sha256:" + "4" * 64,
        },
        "core": {
            "version": "0.1.22",
            "protocol_generation": 1,
            "binary_digest": "sha256:" + "5" * 64,
            "schema_digest": "sha256:" + "6" * 64,
        },
        "readiness": {
            "status": "ready",
            "identity": dict(provider_identity),
        },
        "provider": {
            "schema": "herdr-flow.provider-qualification-catalog@1",
            "status": "ready",
            "identity": dict(provider_identity),
            "counts": {"total": 5, "passed": 5, "failed": 0},
            "profiles": provider_profiles,
        },
        "project": {
            "schema": "herdr-flow.project-qualification-catalog@1",
            "status": "ready",
            "project": "spatial-runtime",
            "counts": {
                "total": 4,
                "passed": 1,
                "failed": 0,
                "not_applicable": 3,
            },
            "capabilities": project_capabilities,
        },
    }


class DeploymentQualificationManifestTest(unittest.TestCase):
    def test_manifest_binds_merge_release_t4_and_selected_t5_capabilities(self) -> None:
        inputs = _qualification_inputs()
        manifest = DeploymentQualificationManifest.create(**inputs)  # type: ignore[arg-type]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deployment-qualification-manifest.json"
            manifest.write(path)
            loaded = DeploymentQualificationManifest.load(path)

        self.assertEqual(manifest.record["outcome"], "qualified")
        self.assertEqual(manifest.record["failure_reasons"], [])
        self.assertEqual(loaded.manifest_digest, manifest.manifest_digest)
        self.assertEqual(
            json.loads(json.dumps(dict(manifest.record)))["project"]["capabilities"],
            inputs["project"]["capabilities"],  # type: ignore[index]
        )

    def test_revision_mismatch_cannot_be_qualified(self) -> None:
        inputs = _qualification_inputs()
        inputs["release"]["source_revision"] = "b" * 40  # type: ignore[index]

        manifest = DeploymentQualificationManifest.create(**inputs)  # type: ignore[arg-type]

        self.assertFalse(manifest.qualified)
        self.assertIn("release_revision_mismatch", manifest.record["failure_reasons"])

    def test_duplicate_or_failed_provider_roles_cannot_be_qualified(self) -> None:
        for mutate in ("duplicate", "duplicate_record", "failed"):
            with self.subTest(mutate=mutate):
                inputs = deepcopy(_qualification_inputs())
                profiles = inputs["provider"]["profiles"]  # type: ignore[index]
                if mutate == "duplicate":
                    profiles[1]["role"] = "analyzer"
                elif mutate == "duplicate_record":
                    profiles[1]["key_digest"] = profiles[0]["key_digest"]
                    profiles[1]["record_digest"] = profiles[0]["record_digest"]
                else:
                    profiles[1]["outcome"] = "failed"
                    profiles[1]["failure_reason"] = "qualification_failed"

                manifest = DeploymentQualificationManifest.create(**inputs)  # type: ignore[arg-type]

                self.assertFalse(manifest.qualified)
                self.assertIn(
                    "provider_qualification_not_ready",
                    manifest.record["failure_reasons"],
                )

    def test_empty_project_capability_catalog_cannot_be_qualified(self) -> None:
        inputs = _qualification_inputs()
        inputs["project"]["capabilities"] = []  # type: ignore[index]

        manifest = DeploymentQualificationManifest.create(**inputs)  # type: ignore[arg-type]

        self.assertFalse(manifest.qualified)
        self.assertIn(
            "project_capability_missing:structural",
            manifest.record["failure_reasons"],
        )

    def test_readiness_provider_and_core_identity_must_match_t4(self) -> None:
        for field, value in (
            ("provider_binary_digest", "sha256:" + "8" * 64),
            ("core_binary_digest", "sha256:" + "9" * 64),
        ):
            with self.subTest(field=field):
                inputs = deepcopy(_qualification_inputs())
                inputs["readiness"]["identity"][field] = value  # type: ignore[index]

                manifest = DeploymentQualificationManifest.create(**inputs)  # type: ignore[arg-type]

                self.assertFalse(manifest.qualified)
                self.assertIn(
                    "qualification_identity_mismatch",
                    manifest.record["failure_reasons"],
                )


if __name__ == "__main__":
    unittest.main()
