from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from herdr_flow.run_store import (
    FenceViolation,
    RunBusyError,
    RunOpenMode,
    RunStore,
    RunStoreError,
)


class RunAdmissionAndReplayTest(unittest.TestCase):
    def test_admission_publishes_private_immutable_records_and_initial_journal(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "state" / "runs"
            store = RunStore(root)

            inspection = store.create(
                "r_example",
                request={"description": "reproducible crash"},
                run_context={"workflow": "bug-fix", "workflow_version": "1.0.0"},
            )

            run_root = root / "r_example"
            self.assertEqual(inspection.mode, RunOpenMode.READY)
            self.assertEqual(inspection.snapshot.state_seq, 1)
            self.assertEqual(inspection.snapshot.owner_epoch, 0)
            self.assertEqual(inspection.snapshot.phase, "admitted")
            self.assertEqual(
                {path.name for path in run_root.iterdir()},
                {
                    "control",
                    "evidence",
                    "inputs",
                    "journal",
                    "lock",
                    "operations",
                    "outbox",
                    "request.json",
                    "run-context.json",
                    "stages",
                    "state.json",
                },
            )
            self.assertEqual(run_root.stat().st_mode & 0o777, 0o700)
            self.assertEqual((run_root / "request.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(tuple((run_root / "journal").glob("*.json"))), 1)

            reopened = store.inspect("r_example")
            self.assertEqual(reopened.snapshot, inspection.snapshot)
            self.assertTrue(reopened.state_cache_fresh)

    def test_missing_or_stale_state_cache_does_not_override_journal_replay(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            original = store.create("r_replay", request={}, run_context={})
            state_path = root / "r_replay" / "state.json"

            state_path.unlink()
            missing = store.inspect("r_replay")
            self.assertEqual(missing.mode, RunOpenMode.READY)
            self.assertEqual(missing.snapshot, original.snapshot)
            self.assertFalse(missing.state_cache_fresh)
            self.assertFalse(state_path.exists())

            state_path.write_text(
                json.dumps({"schema": "forged", "state_seq": 9000}),
                encoding="utf-8",
            )
            stale = store.inspect("r_replay")
            self.assertEqual(stale.mode, RunOpenMode.READY)
            self.assertEqual(stale.snapshot, original.snapshot)
            self.assertFalse(stale.state_cache_fresh)

    def test_altered_immutable_input_or_broken_journal_is_inspection_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create(
                "r_corrupt", request={"description": "original"}, run_context={}
            )
            run_root = root / "r_corrupt"

            request_record = json.loads(
                (run_root / "request.json").read_text(encoding="utf-8")
            )
            request_record["request"]["description"] = "altered"
            (run_root / "request.json").write_text(
                json.dumps(request_record), encoding="utf-8"
            )

            inspection = store.inspect("r_corrupt")
            self.assertEqual(inspection.mode, RunOpenMode.INSPECTION_ONLY)
            self.assertIsNone(inspection.snapshot)
            self.assertTrue(
                any(
                    problem.code == "immutable_digest_mismatch"
                    for problem in inspection.problems
                )
            )
            with self.assertRaises(RunStoreError):
                store.mutate("r_corrupt")

    def test_malformed_digest_and_sequence_gap_never_get_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_chain", request={}, run_context={})
            with store.mutate("r_chain") as owner:
                owner.commit(
                    "phase_changed",
                    data={"phase": "analysis"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            journal = root / "r_chain" / "journal"
            third = journal / "00000000000000000003.json"
            fourth = journal / "00000000000000000004.json"
            third.rename(fourth)

            gap = store.inspect("r_chain")
            self.assertEqual(gap.mode, RunOpenMode.INSPECTION_ONLY)
            self.assertEqual(gap.problems[0].code, "journal_sequence_gap")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_digest", request={}, run_context={})
            journal_path = root / "r_digest" / "journal" / "00000000000000000001.json"
            record = json.loads(journal_path.read_text(encoding="utf-8"))
            record["data"]["phase"] = "forged"
            journal_path.write_text(json.dumps(record), encoding="utf-8")

            mismatch = store.inspect("r_digest")
            self.assertEqual(mismatch.mode, RunOpenMode.INSPECTION_ONLY)
            self.assertEqual(mismatch.problems[0].code, "journal_digest_mismatch")

    def test_state_root_cannot_be_inside_a_project_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "target"
            workspace.mkdir()

            with self.assertRaisesRegex(
                RunStoreError, "outside every project workspace"
            ):
                RunStore(
                    workspace / ".state" / "runs",
                    project_workspaces=(workspace,),
                )


class OwnerMutationTest(unittest.TestCase):
    def test_owner_lock_epoch_and_expected_state_fence_every_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_owner", request={}, run_context={})

            with store.mutate("r_owner") as owner:
                self.assertEqual(owner.snapshot.owner_epoch, 1)
                self.assertEqual(owner.snapshot.state_seq, 2)
                with self.assertRaises(RunBusyError):
                    with store.mutate("r_owner"):
                        self.fail("a second owner must not enter")

                with self.assertRaises(FenceViolation):
                    owner.commit(
                        "phase_changed",
                        data={"phase": "analysis"},
                        expected_state_seq=1,
                        expected_owner_epoch=1,
                    )
                with self.assertRaises(FenceViolation):
                    owner.commit(
                        "phase_changed",
                        data={"phase": "analysis"},
                        expected_state_seq=2,
                        expected_owner_epoch=0,
                    )

                updated = owner.commit(
                    "phase_changed",
                    data={"phase": "analysis"},
                    expected_state_seq=2,
                    expected_owner_epoch=1,
                )
                self.assertEqual(updated.state_seq, 3)
                self.assertEqual(updated.phase, "analysis")
                with self.assertRaises(TypeError):
                    updated.artifacts["forged"] = {}  # type: ignore[index]

            with self.assertRaises(FenceViolation):
                owner.commit(
                    "phase_changed",
                    data={"phase": "fixing"},
                    expected_state_seq=3,
                    expected_owner_epoch=1,
                )

            with store.mutate("r_owner") as next_owner:
                self.assertEqual(next_owner.snapshot.owner_epoch, 2)
                self.assertEqual(next_owner.snapshot.state_seq, 4)

    def test_owner_rebuilds_missing_state_cache_before_claiming_new_epoch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_rebuild", request={}, run_context={})
            state_path = root / "r_rebuild" / "state.json"
            state_path.unlink()

            with store.mutate("r_rebuild") as owner:
                self.assertEqual(owner.snapshot.state_seq, 2)
                self.assertEqual(owner.snapshot.owner_epoch, 1)
                self.assertTrue(state_path.is_file())

            inspection = store.inspect("r_rebuild")
            self.assertEqual(inspection.mode, RunOpenMode.READY)
            self.assertTrue(inspection.state_cache_fresh)


if __name__ == "__main__":
    unittest.main()
