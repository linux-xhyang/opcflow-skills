from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from herdr_flow.identities import derive_operation_id
from herdr_flow.run_store import RunOpenMode, RunStore

BOUNDARIES = (
    "after_temp_create",
    "after_file_sync",
    "after_publish",
    "after_parent_sync",
)


class InjectedWriteCrash(RuntimeError):
    pass


class ArmedFault:
    def __init__(self) -> None:
        self.boundary: str | None = None
        self.filename: str | None = None

    def arm(self, boundary: str, filename: str) -> None:
        self.boundary = boundary
        self.filename = filename

    def __call__(self, boundary: str, path: Path) -> None:
        if boundary == self.boundary and path.name == self.filename:
            self.boundary = None
            raise InjectedWriteCrash(f"crash {boundary} for {path.name}")


class AtomicJournalRecoveryTest(unittest.TestCase):
    def test_each_journal_publish_boundary_replays_previous_or_new_complete_record(
        self,
    ) -> None:
        for boundary in BOUNDARIES:
            with (
                self.subTest(boundary=boundary),
                tempfile.TemporaryDirectory() as directory,
            ):
                fault = ArmedFault()
                root = Path(directory) / "runs"
                store = RunStore(root, write_fault_hook=fault)
                store.create("r_journal", request={}, run_context={})

                with store.mutate("r_journal") as owner:
                    fault.arm(boundary, "00000000000000000003.json")
                    with self.assertRaises(InjectedWriteCrash):
                        owner.commit(
                            "phase_changed",
                            data={"phase": "analysis"},
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )

                inspection = store.inspect("r_journal")
                self.assertEqual(inspection.mode, RunOpenMode.READY)
                if boundary in {"after_temp_create", "after_file_sync"}:
                    self.assertEqual(inspection.snapshot.state_seq, 2)
                    self.assertEqual(inspection.snapshot.phase, "admitted")
                else:
                    self.assertEqual(inspection.snapshot.state_seq, 3)
                    self.assertEqual(inspection.snapshot.phase, "analysis")
                    self.assertFalse(inspection.state_cache_fresh)
                self.assertEqual(
                    tuple((root / "r_journal" / "journal").glob("*.tmp-*")), ()
                )
                with store.mutate("r_journal") as recovered:
                    self.assertEqual(recovered.snapshot.owner_epoch, 2)

    def test_each_state_cache_boundary_is_rebuilt_only_from_the_journal(self) -> None:
        for boundary in BOUNDARIES:
            with (
                self.subTest(boundary=boundary),
                tempfile.TemporaryDirectory() as directory,
            ):
                fault = ArmedFault()
                root = Path(directory) / "runs"
                store = RunStore(root, write_fault_hook=fault)
                store.create("r_state", request={}, run_context={})

                with store.mutate("r_state") as owner:
                    fault.arm(boundary, "state.json")
                    with self.assertRaises(InjectedWriteCrash):
                        owner.commit(
                            "phase_changed",
                            data={"phase": "analysis"},
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )

                inspection = store.inspect("r_state")
                self.assertEqual(inspection.mode, RunOpenMode.READY)
                self.assertEqual(inspection.snapshot.state_seq, 3)
                self.assertEqual(inspection.snapshot.phase, "analysis")
                self.assertEqual(
                    inspection.state_cache_fresh,
                    boundary in {"after_publish", "after_parent_sync"},
                )
                with store.mutate("r_state") as recovered:
                    self.assertEqual(recovered.snapshot.owner_epoch, 2)
                    self.assertTrue((root / "r_state" / "state.json").is_file())


class ImmutableIntentRecoveryTest(unittest.TestCase):
    def test_each_immutable_intent_boundary_is_absent_or_adoptable_never_partial(
        self,
    ) -> None:
        for boundary in BOUNDARIES:
            with (
                self.subTest(boundary=boundary),
                tempfile.TemporaryDirectory() as directory,
            ):
                fault = ArmedFault()
                store = RunStore(Path(directory) / "runs", write_fault_hook=fault)
                store.create("r_intent", request={}, run_context={})
                operation_id = derive_operation_id(
                    operation_id_version="herdr-flow.operation-id@1",
                    run_id="r_intent",
                    stage_id="analysis",
                    attempt_number=1,
                    action_kind="terminal_launch",
                    action_ordinal=1,
                    subject_fingerprint="sha256:" + "1" * 64,
                    input_digest="sha256:" + "2" * 64,
                )

                with store.mutate("r_intent") as owner:
                    fault.arm(boundary, "intent.json")
                    with self.assertRaises(InjectedWriteCrash):
                        owner.prepare_operation(
                            operation_id,
                            {"precondition": "fixed"},
                            expected_state_seq=owner.snapshot.state_seq,
                            expected_owner_epoch=owner.snapshot.owner_epoch,
                        )

                self.assertNotIn(
                    str(operation_id), store.inspect("r_intent").snapshot.operations
                )
                with store.mutate("r_intent") as recovered:
                    recovered.prepare_operation(
                        operation_id,
                        {"precondition": "fixed"},
                        expected_state_seq=recovered.snapshot.state_seq,
                        expected_owner_epoch=recovered.snapshot.owner_epoch,
                    )
                    self.assertEqual(
                        recovered.snapshot.operations[str(operation_id)]["status"],
                        "prepared",
                    )


if __name__ == "__main__":
    unittest.main()
