from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from herdr_flow.identities import derive_operation_id
from herdr_flow.run_store import (
    FenceViolation,
    ImmutableRecordError,
    RunOpenMode,
    RunStore,
)


class ArtifactStoreTest(unittest.TestCase):
    def test_rejected_candidates_are_retained_and_accepted_artifacts_cannot_change(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_artifact", request={}, run_context={})

            with store.mutate("r_artifact") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {"role": "bug-analyzer", "input": "initial"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                rejected = owner.record_candidate(
                    "analysis",
                    1,
                    "candidate_bad",
                    {"status": "incomplete"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.reject_candidate(
                    rejected,
                    reason="schema_invalid",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                accepted_candidate = owner.record_candidate(
                    "analysis",
                    1,
                    "candidate_good",
                    {"status": "diagnosed", "cause": "null fence"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                accepted = owner.accept_artifact(
                    accepted_candidate,
                    "analysis.json",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

                self.assertTrue((root / "r_artifact" / rejected.path).is_file())
                self.assertTrue((root / "r_artifact" / accepted.path).is_file())
                self.assertIn("analysis/1/analysis.json", owner.snapshot.artifacts)

                conflicting = owner.record_candidate(
                    "analysis",
                    1,
                    "candidate_conflict",
                    {"status": "diagnosed", "cause": "different"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                with self.assertRaises(ImmutableRecordError):
                    owner.accept_artifact(
                        conflicting,
                        "analysis.json",
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                accepted_artifacts = dict(owner.snapshot.artifacts)

            replayed = store.inspect("r_artifact")
            self.assertEqual(replayed.mode, RunOpenMode.READY)
            self.assertEqual(replayed.snapshot.artifacts, accepted_artifacts)


class InputAndAttemptStoreTest(unittest.TestCase):
    def test_input_supplements_and_attempt_admission_replay_as_immutable_facts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            created = store.create(
                "r_inputs", request={"description": "initial"}, run_context={}
            )
            initial_input_set = created.snapshot.input_set_digest

            with store.mutate("r_inputs") as owner:
                supplement = owner.accept_input(
                    "clarification_1",
                    blocking_event="missing_repro",
                    supplement={"answer": "only after wake"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(supplement.path, "inputs/00000000000000000001.json")
                self.assertNotEqual(owner.snapshot.input_set_digest, initial_input_set)
                self.assertEqual(len(owner.snapshot.inputs), 1)

                attempt = owner.plan_attempt(
                    "analysis",
                    1,
                    {
                        "role": "bug-analyzer",
                        "input_set": str(owner.snapshot.input_set_digest),
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(
                    attempt.path, "stages/analysis/attempts/1/attempt.json"
                )
                self.assertIn("analysis/1", owner.snapshot.attempts)
                expected = owner.snapshot

            self.assertEqual(store.inspect("r_inputs").snapshot, expected)


class OperationLedgerTest(unittest.TestCase):
    def test_prepared_operation_is_unknown_until_an_immutable_receipt_is_journaled(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_operation", request={}, run_context={})
            operation_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id="r_operation",
                stage_id="analysis",
                attempt_number=1,
                action_kind="terminal_launch",
                action_ordinal=1,
                subject_fingerprint="sha256:" + "1" * 64,
                input_digest="sha256:" + "2" * 64,
            )

            with store.mutate("r_operation") as owner:
                owner.prepare_operation(
                    operation_id,
                    {"preconditions": {"core": "isolated"}},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(
                    owner.snapshot.operations[str(operation_id)]["status"], "prepared"
                )

                stale_sequence = owner.snapshot.state_seq
                owner.record_observation(
                    operation_id,
                    "snapshot_1",
                    {"terminal": "t7", "observed": "running"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                with self.assertRaises(FenceViolation):
                    owner.record_receipt(
                        operation_id,
                        outcome="verified",
                        receipt={"terminal": "t7"},
                        expected_state_seq=stale_sequence,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                self.assertEqual(
                    owner.snapshot.operations[str(operation_id)]["status"], "prepared"
                )

                owner.record_receipt(
                    operation_id,
                    outcome="verified",
                    receipt={"terminal": "t7"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(
                    owner.snapshot.operations[str(operation_id)]["status"], "verified"
                )

                with self.assertRaises(ImmutableRecordError):
                    owner.record_receipt(
                        operation_id,
                        outcome="failed",
                        receipt={"error": "late conflict"},
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )


class ControlInboxTest(unittest.TestCase):
    def test_owner_rejects_preexisting_result_for_another_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            created = store.create("r_forged_result", request={}, run_context={})
            store.submit_control(
                "r_forged_result",
                request_id="cancel_forged",
                action="cancel",
                expected_state_seq=created.snapshot.state_seq,
                expected_state_digest=created.snapshot.state_digest,
                payload={},
                caller={"pid": 42},
                created_at="2026-11-18T10:20:00Z",
            )
            result_path = (
                root
                / "r_forged_result"
                / "control"
                / "results"
                / "cancel_forged.json"
            )
            result_path.parent.mkdir(parents=True)
            result_path.write_text(
                json.dumps(
                    {
                        "schema": "herdr-flow.control-result@1",
                        "run_id": "another_run",
                        "request_id": "cancel_forged",
                        "request_digest": "sha256:" + "0" * 64,
                        "evaluated_state_seq": 1,
                        "evaluated_state_digest": "sha256:" + "0" * 64,
                        "disposition": "accepted",
                        "reason": None,
                    }
                ),
                encoding="utf-8",
            )

            with store.mutate("r_forged_result") as owner:
                with self.assertRaises(ImmutableRecordError):
                    owner.process_control(
                        "cancel_forged",
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )

    def test_owner_journals_valid_and_stale_control_request_dispositions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_control", request={}, run_context={})

            with store.mutate("r_control") as owner:
                current = owner.snapshot
                request = store.submit_control(
                    "r_control",
                    request_id="cancel_1",
                    action="cancel",
                    expected_state_seq=current.state_seq,
                    expected_state_digest=current.state_digest,
                    payload={"reason": "operator request"},
                    caller={"pid": 42},
                    created_at="2026-11-16T12:00:00Z",
                )
                owner.process_control(
                    request.request_id,
                    expected_state_seq=current.state_seq,
                    expected_owner_epoch=current.owner_epoch,
                )
                self.assertEqual(
                    owner.snapshot.controls["cancel_1"]["disposition"], "accepted"
                )

                stale = store.submit_control(
                    "r_control",
                    request_id="cancel_stale",
                    action="cancel",
                    expected_state_seq=1,
                    expected_state_digest=store.inspect("r_control").journal[0][
                        "record_digest"
                    ],
                    payload={},
                    caller={"pid": 42},
                    created_at="2026-11-16T12:01:00Z",
                )
                owner.process_control(
                    stale.request_id,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(
                    owner.snapshot.controls["cancel_stale"],
                    {"disposition": "rejected", "reason": "stale_control_request"},
                )

    def test_malformed_control_request_gets_an_immutable_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runs"
            store = RunStore(root)
            store.create("r_bad_control", request={}, run_context={})
            malformed = root / "r_bad_control" / "control" / "inbox" / "bad_1.json"
            malformed.write_bytes(b"{not-json")

            with store.mutate("r_bad_control") as owner:
                owner.process_control(
                    "bad_1",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                self.assertEqual(
                    owner.snapshot.controls["bad_1"],
                    {"disposition": "rejected", "reason": "invalid_control_request"},
                )
                self.assertTrue(
                    (
                        root / "r_bad_control" / "control" / "results" / "bad_1.json"
                    ).is_file()
                )


if __name__ == "__main__":
    unittest.main()
