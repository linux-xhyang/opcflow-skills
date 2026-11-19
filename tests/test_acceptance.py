from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import unittest

from herdr_flow.acceptance import (
    AcceptanceCatalog,
    AcceptanceCase,
    AcceptanceError,
    AcceptanceInputSet,
    AcceptanceManifest,
    AcceptanceRunner,
    AcceptanceTierResult,
    capture_repository_acceptance_inputs,
)
from herdr_flow.bug_loop import BUG_ESCALATION_REASON_CODES
from herdr_flow.digests import canonical_sha256


REPO_ROOT = Path(__file__).resolve().parents[1]


class AcceptanceCatalogTest(unittest.TestCase):
    def test_catalog_closes_the_versioned_bug_escalation_reason_taxonomy(self) -> None:
        catalog = AcceptanceCatalog.load(REPO_ROOT / "tests" / "acceptance-cases.json")

        self.assertEqual(catalog.schema, "herdr-flow.acceptance-catalog@1")
        self.assertEqual(len(catalog.cases), 239)
        self.assertEqual(
            frozenset(catalog.stable_reason_codes), BUG_ESCALATION_REASON_CODES
        )
        case_selectors = {case.test for case in catalog.cases}
        for reason_code, selectors in catalog.stable_reason_codes.items():
            with self.subTest(reason_code=reason_code):
                self.assertTrue(selectors)
                self.assertTrue(set(selectors).issubset(case_selectors))

    def test_every_catalog_selector_loads_as_a_real_public_test(self) -> None:
        catalog = AcceptanceCatalog.load(REPO_ROOT / "tests" / "acceptance-cases.json")

        loaded = catalog.load_test_selectors()

        self.assertEqual(set(loaded), {case.test for case in catalog.cases})
        self.assertTrue(all(count > 0 for count in loaded.values()))

    def test_catalog_drift_never_regenerates_or_blesses_missing_evidence(self) -> None:
        source = REPO_ROOT / "tests" / "acceptance-cases.json"
        document = json.loads(source.read_text(encoding="utf-8"))
        document["cases"][0].pop("required_evidence")

        with TemporaryDirectory() as temporary:
            drifted = Path(temporary) / "acceptance-cases.json"
            drifted.write_text(json.dumps(document), encoding="utf-8")

            with self.assertRaises(AcceptanceError) as caught:
                AcceptanceCatalog.load(drifted)

        self.assertEqual(caught.exception.reason_code, "acceptance_catalog_invalid")
        self.assertNotIn("required_evidence", document["cases"][0])


class AcceptanceRunnerTest(unittest.TestCase):
    def test_t0_runs_once_without_skip_retry_or_expected_failure(self) -> None:
        catalog = AcceptanceCatalog.load(REPO_ROOT / "tests" / "acceptance-cases.json")
        runner = AcceptanceRunner(
            catalog=catalog,
            repo_root=REPO_ROOT,
            python=Path(sys.executable),
        )

        result = runner.run_tier("T0")

        expected_cases = tuple(
            case.case_id for case in catalog.cases if case.tier == "T0"
        )
        self.assertEqual(result.schema, "herdr-flow.acceptance-tier-result@1")
        self.assertEqual(result.tier, "T0")
        self.assertEqual(result.case_ids, expected_cases)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.failures, ())
        self.assertEqual(result.errors, ())
        self.assertEqual(result.skipped, ())
        self.assertEqual(result.expected_failures, ())
        self.assertEqual(result.unexpected_successes, ())
        self.assertTrue(result.accepted)

    def test_runner_reports_the_invalid_selector_without_host_traceback(self) -> None:
        selector = "tests.missing_acceptance_module.MissingTest.test_missing"
        catalog = AcceptanceCatalog(
            schema="herdr-flow.acceptance-catalog@1",
            cases=(
                AcceptanceCase(
                    case_id="T0-MISSING-001",
                    tier="T0",
                    test=selector,
                ),
            ),
            stable_reason_codes={},
            catalog_digest="sha256:" + "1" * 64,
        )
        runner = AcceptanceRunner(catalog=catalog, repo_root=REPO_ROOT)

        result = runner.run_tier("T0")

        self.assertFalse(result.accepted)
        self.assertEqual(result.errors, (f"selector_load_failed:{selector}",))

    def test_runner_preserves_an_explicit_virtualenv_interpreter_path(self) -> None:
        catalog = AcceptanceCatalog.load(REPO_ROOT / "tests" / "acceptance-cases.json")
        with TemporaryDirectory() as temporary:
            interpreter = Path(temporary) / "venv" / "bin" / "python"
            interpreter.parent.mkdir(parents=True)
            interpreter.symlink_to(Path(sys.executable))

            runner = AcceptanceRunner(
                catalog=catalog,
                repo_root=REPO_ROOT,
                python=interpreter,
            )

            self.assertEqual(runner.python, interpreter.absolute())
            self.assertNotEqual(runner.python, interpreter.resolve())


class AcceptanceManifestTest(unittest.TestCase):
    def test_repository_input_capture_has_closed_release_relevant_groups(self) -> None:
        inputs = capture_repository_acceptance_inputs(REPO_ROOT)

        self.assertEqual(
            set(inputs.groups),
            {"source", "lock", "schemas", "tests", "fixtures", "contracts"},
        )
        groups = inputs.record["groups"]
        self.assertIsInstance(groups, dict)
        source_paths = {
            item["path"] for item in groups["source"]["files"]  # type: ignore[index]
        }
        self.assertIn("src/herdr_flow/acceptance.py", source_paths)
        self.assertIn("config/herdr-flow/workflows/bug-fix.yaml", source_paths)
        self.assertNotIn("acceptance-manifest.json", source_paths)

    def test_manifest_binds_exact_inputs_host_core_and_all_four_tiers(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "source": ("src/coordinator.py",),
                "lock": ("uv.lock",),
                "schemas": ("config/schema.json",),
                "fixtures": ("tests/fixtures/trace.json",),
                "catalog": ("tests/acceptance-cases.json",),
            }
            for relative, content in (
                ("src/coordinator.py", "VERSION = 1\n"),
                ("uv.lock", "version = 1\n"),
                ("config/schema.json", '{"schema":"fixture@1"}\n'),
                ("tests/fixtures/trace.json", '{"sanitized":true}\n'),
                ("tests/acceptance-cases.json", '{"schema":"catalog@1"}\n'),
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

            inputs = AcceptanceInputSet.capture(root, groups=files)
            catalog = _manifest_catalog()
            manifest = AcceptanceManifest.create(
                source_revision="a" * 40,
                inputs=inputs,
                catalog=catalog,
                tier_results=tuple(
                    _accepted_tier(tier, catalog)
                    for tier in ("T0", "T1", "T2", "T3")
                ),
                host={"os": "darwin", "architecture": "arm64"},
                core_contract={
                    "version": "0.1.21",
                    "protocol_generation": 1,
                    "schema_sha256": "b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256",
                },
            )

            manifest_path = root / "acceptance-manifest.json"
            manifest.write(manifest_path)
            loaded = AcceptanceManifest.load(manifest_path)

            verified = AcceptanceManifest.verify(manifest.record)
            (root / "src" / "coordinator.py").write_text(
                "VERSION = 2\n", encoding="utf-8"
            )
            drifted_inputs = AcceptanceInputSet.capture(root, groups=files)
            drifted = AcceptanceManifest.create(
                source_revision="a" * 40,
                inputs=drifted_inputs,
                catalog=catalog,
                tier_results=tuple(
                    _accepted_tier(tier, catalog)
                    for tier in ("T0", "T1", "T2", "T3")
                ),
                host={"os": "darwin", "architecture": "arm64"},
                core_contract={
                    "version": "0.1.21",
                    "protocol_generation": 1,
                    "schema_sha256": "b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256",
                },
            )

        self.assertEqual(verified.manifest_digest, manifest.manifest_digest)
        self.assertEqual(loaded.manifest_digest, manifest.manifest_digest)
        self.assertTrue(manifest.accepted)
        self.assertNotEqual(inputs.groups["source"], drifted_inputs.groups["source"])
        self.assertNotEqual(manifest.manifest_digest, drifted.manifest_digest)

    def test_manifest_verification_rejects_a_rehashed_inconsistent_decision(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "source.py"
            path.write_text("VERSION = 1\n", encoding="utf-8")
            inputs = AcceptanceInputSet.capture(root, groups={"source": ("source.py",)})
            catalog = _manifest_catalog()
            manifest = AcceptanceManifest.create(
                source_revision="a" * 40,
                inputs=inputs,
                catalog=catalog,
                tier_results=tuple(
                    _accepted_tier(tier, catalog)
                    for tier in ("T0", "T1", "T2", "T3")
                ),
                host={"os": "darwin", "architecture": "arm64"},
                core_contract={
                    "version": "0.1.21",
                    "protocol_generation": 1,
                    "schema_sha256": "b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256",
                },
            )

        inconsistent = json.loads(json.dumps(dict(manifest.record)))
        inconsistent["tiers"][0]["accepted"] = False
        inconsistent["manifest_digest"] = str(
            canonical_sha256(
                {
                    key: value
                    for key, value in inconsistent.items()
                    if key != "manifest_digest"
                }
            )
        )

        with self.assertRaisesRegex(
            AcceptanceError, "acceptance manifest decision is inconsistent"
        ):
            AcceptanceManifest.verify(inconsistent)


def _manifest_catalog() -> AcceptanceCatalog:
    cases = tuple(
        AcceptanceCase(
            case_id=f"{tier}-CASE-001",
            tier=tier,
            test=f"tests.fixture.test_{tier.lower()}",
        )
        for tier in ("T0", "T1", "T2", "T3")
    )
    return AcceptanceCatalog(
        schema="herdr-flow.acceptance-catalog@1",
        cases=cases,
        stable_reason_codes={},
        catalog_digest="sha256:" + "1" * 64,
    )


def _accepted_tier(tier: str, catalog: AcceptanceCatalog) -> AcceptanceTierResult:
    tier_cases = tuple(case for case in catalog.cases if case.tier == tier)
    selectors = tuple(sorted({case.test for case in tier_cases}))
    return AcceptanceTierResult(
        schema="herdr-flow.acceptance-tier-result@1",
        tier=tier,
        case_ids=tuple(case.case_id for case in tier_cases),
        selectors=selectors,
        passed=selectors,
        failures=(),
        errors=(),
        skipped=(),
        expected_failures=(),
        unexpected_successes=(),
        attempts=1,
        accepted=True,
    )


if __name__ == "__main__":
    unittest.main()
