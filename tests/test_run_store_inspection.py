from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from herdr_flow.canonical import canonical_json_bytes
from herdr_flow.digests import Sha256Digest, canonical_sha256
from herdr_flow.projection import (
    ControlProjection,
    DocumentProjectionStore,
    VersionedProjection,
)
from herdr_flow.run_store import RunOpenMode, RunStore


class InspectionAndExportTest(unittest.TestCase):
    def test_incompatible_state_remains_inspectable_and_export_is_read_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_future", request={}, run_context={})
            run_root = root / "r_future"
            context_path = run_root / "run-context.json"
            journal_path = next((run_root / "journal").glob("*.json"))

            context = json.loads(context_path.read_text(encoding="utf-8"))
            context["state_format"] = "herdr-flow.run-state@2"
            context_path.write_bytes(canonical_json_bytes(context))
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            journal["references"]["run-context.json"] = str(
                Sha256Digest.from_bytes(context_path.read_bytes())
            )
            del journal["record_digest"]
            journal["record_digest"] = str(canonical_sha256(journal))
            journal_path.write_bytes(canonical_json_bytes(journal))

            before = {
                path: path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }
            inspection = store.inspect("r_future")
            exported = store.export("r_future")
            after = {
                path: path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }

            self.assertEqual(inspection.mode, RunOpenMode.INSPECTION_ONLY)
            self.assertTrue(
                any(
                    problem.code == "state_format_incompatible"
                    for problem in inspection.problems
                )
            )
            self.assertEqual(exported.mode, RunOpenMode.INSPECTION_ONLY)
            self.assertIn("run-context.json", {entry.path for entry in exported.files})
            self.assertIn(
                journal_path.relative_to(run_root).as_posix(),
                {entry.path for entry in exported.files},
            )
            self.assertEqual(before, after)


class DocumentProjectionContractTest(unittest.TestCase):
    def test_projection_is_derived_from_snapshot_and_only_exposes_a_cas_port(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            created = store.create("r_projection", request={}, run_context={})
            projection = ControlProjection.from_snapshot(
                created.snapshot,
                active=({"stage": "analysis", "attempt": 1, "address": "t7"},),
            )

            self.assertEqual(
                projection.to_record(),
                {
                    "schema": "herdr-flow-control@1",
                    "run_id": "r_projection",
                    "state_seq": 1,
                    "state_digest": str(created.snapshot.state_digest),
                    "owner_epoch": 0,
                    "phase": "admitted",
                    "desired_action": None,
                    "active": [{"stage": "analysis", "attempt": 1, "address": "t7"}],
                },
            )

            fake = _FakeProjectionStore()
            self.assertIsInstance(fake, DocumentProjectionStore)
            version = fake.compare_and_swap("hf_r_projection", None, projection)
            self.assertEqual(version, "v1")
            self.assertEqual(
                fake.get("hf_r_projection"), VersionedProjection("v1", projection)
            )
            self.assertEqual(store.inspect("r_projection").snapshot, created.snapshot)


class _FakeProjectionStore:
    def __init__(self) -> None:
        self.value: VersionedProjection | None = None

    def get(self, document_name: str) -> VersionedProjection | None:
        return self.value

    def compare_and_swap(
        self,
        document_name: str,
        expected_version: str | None,
        projection: ControlProjection,
    ) -> str:
        actual = self.value.version if self.value else None
        if actual != expected_version:
            raise RuntimeError("CAS conflict")
        version = "v1" if self.value is None else "v2"
        self.value = VersionedProjection(version, projection)
        return version


if __name__ == "__main__":
    unittest.main()
