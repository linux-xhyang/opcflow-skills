from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from herdr_flow.control import consume_control
from herdr_flow.run_store import RunStore


class ControlConsumptionTest(unittest.TestCase):
    def test_replace_provider_requires_explicit_certified_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_replace_provider", request={}, run_context={})
            with store.mutate("r_replace_provider") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "provider_unavailable",
                        "allowed_resolutions": ["replace-provider"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
                store.submit_control(
                    "r_replace_provider",
                    request_id="replace_missing_identity",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "replace-provider",
                        "input": None,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:30:00Z",
                )

                consumed = consume_control(owner, "replace_missing_identity")

                self.assertEqual(consumed.disposition, "rejected")
                self.assertEqual(consumed.reason, "invalid_control_request")
                self.assertNotIn(
                    "resolution/replace_missing_identity",
                    owner.snapshot.loop_records,
                )

    def test_accepted_cancel_is_pending_after_crash_before_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_cancel_gap", request={}, run_context={})

            with store.mutate("r_cancel_gap") as first_owner:
                current = first_owner.snapshot
                store.submit_control(
                    "r_cancel_gap",
                    request_id="cancel_gap",
                    action="cancel",
                    expected_state_seq=current.state_seq,
                    expected_state_digest=current.state_digest,
                    payload={"reason": "stop controlled work"},
                    caller={"pid": 42, "command": "cancel"},
                    created_at="2026-11-18T10:00:00Z",
                )
                first_owner.process_control(
                    "cancel_gap",
                    expected_state_seq=first_owner.snapshot.state_seq,
                    expected_owner_epoch=first_owner.snapshot.owner_epoch,
                )
                self.assertEqual(first_owner.snapshot.desired_action, None)

            self.assertTrue(store.has_pending_control_requests("r_cancel_gap"))
            with store.mutate("r_cancel_gap") as resumed_owner:
                self.assertEqual(
                    resumed_owner.pending_control_request_ids(),
                    ("cancel_gap",),
                )
                consumed = consume_control(resumed_owner, "cancel_gap")
                self.assertEqual(consumed.disposition, "accepted")
                self.assertEqual(
                    resumed_owner.snapshot.desired_action,
                    "cancel_requested",
                )

    def test_pending_resolution_survives_next_owner_acquisition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_owner_gap", request={}, run_context={})
            with store.mutate("r_owner_gap") as first_owner:
                first_owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=first_owner.snapshot.state_seq,
                    expected_owner_epoch=first_owner.snapshot.owner_epoch,
                )
                blocking = first_owner.snapshot

            store.submit_control(
                "r_owner_gap",
                request_id="resolve_after_owner_gap",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "workspace-reconciled",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T10:05:00Z",
            )

            with store.mutate("r_owner_gap") as resumed_owner:
                consumed = consume_control(
                    resumed_owner, "resolve_after_owner_gap"
                )

                self.assertEqual(consumed.disposition, "accepted")
                self.assertEqual(
                    consumed.resolution_type, "workspace-reconciled"
                )
                self.assertIn(
                    "resolution/resolve_after_owner_gap",
                    resumed_owner.snapshot.loop_records,
                )

    def test_owner_accepts_cancel_once_and_persists_desired_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_cancel", request={}, run_context={})

            with store.mutate("r_cancel") as owner:
                current = owner.snapshot
                request = store.submit_control(
                    "r_cancel",
                    request_id="cancel_once",
                    action="cancel",
                    expected_state_seq=current.state_seq,
                    expected_state_digest=current.state_digest,
                    payload={"reason": "stop controlled work"},
                    caller={"pid": 42, "command": "cancel"},
                    created_at="2026-11-18T10:00:00Z",
                )

                first = consume_control(owner, request.request_id)
                accepted_seq = owner.snapshot.state_seq
                second = consume_control(owner, request.request_id)

                self.assertEqual(first.disposition, "accepted")
                self.assertEqual(first.action, "cancel")
                self.assertEqual(second, first)
                self.assertEqual(owner.snapshot.state_seq, accepted_seq)
                self.assertEqual(owner.snapshot.desired_action, "cancel_requested")
                self.assertEqual(
                    owner.snapshot.controls[request.request_id]["disposition"],
                    "accepted",
                )

    def test_typed_resolution_is_recorded_but_does_not_resume_human_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_resolve", request={}, run_context={})

            with store.mutate("r_resolve") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled", "abort"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
                request = store.submit_control(
                    "r_resolve",
                    request_id="resolve_once",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "workspace-reconciled",
                        "input": None,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:01:00Z",
                )

                first = consume_control(owner, request.request_id)
                accepted_seq = owner.snapshot.state_seq
                second = consume_control(owner, request.request_id)

                self.assertEqual(first.disposition, "accepted")
                self.assertEqual(first.action, "resolve")
                self.assertEqual(first.resolution_type, "workspace-reconciled")
                self.assertEqual(second, first)
                self.assertEqual(owner.snapshot.state_seq, accepted_seq)
                self.assertEqual(owner.snapshot.phase, "human_required")
                self.assertEqual(owner.snapshot.desired_action, None)
                resolution = owner.read_loop_record("resolution/resolve_once")
                self.assertEqual(resolution["blocking_state_seq"], blocking.state_seq)
                self.assertEqual(
                    resolution["blocking_state_digest"],
                    str(blocking.state_digest),
                )
                self.assertEqual(
                    resolution["resolution_type"], "workspace-reconciled"
                )
                self.assertEqual(resolution["requires_explicit_resume"], True)

    def test_abort_resolution_enters_normal_cancellation_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_abort", request={}, run_context={})

            with store.mutate("r_abort") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["abort"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
                request = store.submit_control(
                    "r_abort",
                    request_id="abort_once",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "abort",
                        "input": None,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:02:00Z",
                )

                consumed = consume_control(owner, request.request_id)

                self.assertEqual(consumed.disposition, "accepted")
                self.assertEqual(consumed.resolution_type, "abort")
                self.assertEqual(owner.snapshot.desired_action, "cancel_requested")
                resolution = owner.read_loop_record("resolution/abort_once")
                self.assertEqual(resolution["requires_explicit_resume"], False)

    def test_provide_input_accepts_one_schema_bound_supplement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            created = store.create(
                "r_input", request={"description": "initial"}, run_context={}
            )

            with store.mutate("r_input") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "clarification_required",
                        "allowed_resolutions": ["provide-input", "abort"],
                        "clarification": {
                            "event_id": "clarify_1",
                            "response_schema": (
                                "herdr-flow.clarification-response@1"
                            ),
                            "question_ids": ["q_owner", "q_scope"],
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
                response = {
                    "schema": "herdr-flow.clarification-response@1",
                    "answers": [
                        {"question_id": "q_owner", "value": "runtime team"},
                        {"question_id": "q_scope", "value": "owned file only"},
                    ],
                }
                request = store.submit_control(
                    "r_input",
                    request_id="input_once",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "provide-input",
                        "input": response,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:03:00Z",
                )

                consumed = consume_control(owner, request.request_id)
                accepted_seq = owner.snapshot.state_seq
                replayed = consume_control(owner, request.request_id)

                self.assertEqual(consumed.resolution_type, "provide-input")
                self.assertEqual(replayed, consumed)
                self.assertEqual(owner.snapshot.state_seq, accepted_seq)
                self.assertEqual(owner.snapshot.phase, "human_required")
                self.assertEqual(len(owner.snapshot.inputs), 1)
                self.assertNotEqual(
                    owner.snapshot.input_set_digest, created.snapshot.input_set_digest
                )
                supplement = owner.snapshot.inputs[0]
                self.assertEqual(supplement["supplement_id"], "input_once")
                resolution = owner.read_loop_record("resolution/input_once")
                self.assertEqual(
                    resolution["input_supplement_reference"], supplement["path"]
                )
                self.assertEqual(
                    resolution["input_supplement_digest"], supplement["digest"]
                )
                self.assertEqual(resolution["requires_explicit_resume"], True)

    def test_provide_input_adopts_supplement_after_crash_before_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_input_recovery", request={}, run_context={})
            response = {
                "schema": "herdr-flow.clarification-response@1",
                "answers": [{"question_id": "q_scope", "value": "owned path"}],
            }

            with store.mutate("r_input_recovery") as first_owner:
                first_owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "clarification_required",
                        "allowed_resolutions": ["provide-input"],
                        "clarification": {
                            "event_id": "clarify_recovery",
                            "response_schema": (
                                "herdr-flow.clarification-response@1"
                            ),
                            "question_ids": ["q_scope"],
                        },
                    },
                    expected_state_seq=first_owner.snapshot.state_seq,
                    expected_owner_epoch=first_owner.snapshot.owner_epoch,
                )
                blocking = first_owner.snapshot
                store.submit_control(
                    "r_input_recovery",
                    request_id="input_recovery",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "provide-input",
                        "input": response,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:04:00Z",
                )
                first_owner.process_control(
                    "input_recovery",
                    expected_state_seq=first_owner.snapshot.state_seq,
                    expected_owner_epoch=first_owner.snapshot.owner_epoch,
                )
                first_owner.accept_input(
                    "input_recovery",
                    blocking_event="clarify_recovery",
                    supplement=response,
                    expected_state_seq=first_owner.snapshot.state_seq,
                    expected_owner_epoch=first_owner.snapshot.owner_epoch,
                )
                self.assertEqual(len(first_owner.snapshot.inputs), 1)
                self.assertNotIn(
                    "resolution/input_recovery", first_owner.snapshot.loop_records
                )

            self.assertTrue(
                store.has_pending_control_requests("r_input_recovery")
            )
            with store.mutate("r_input_recovery") as resumed_owner:
                self.assertEqual(
                    resumed_owner.pending_control_request_ids(),
                    ("input_recovery",),
                )
                consumed = consume_control(resumed_owner, "input_recovery")

                self.assertEqual(consumed.disposition, "accepted")
                self.assertEqual(len(resumed_owner.snapshot.inputs), 1)
                supplement = resumed_owner.snapshot.inputs[0]
                resolution = resumed_owner.read_loop_record(
                    "resolution/input_recovery"
                )
                self.assertEqual(
                    resolution["input_supplement_reference"], supplement["path"]
                )
                self.assertEqual(
                    resolution["input_supplement_digest"], supplement["digest"]
                )

    def test_provide_input_rejects_wrong_schema_questions_and_unauthorized_event(
        self,
    ) -> None:
        cases = (
            (
                "wrong_schema",
                ["provide-input"],
                {
                    "schema": "other-response@1",
                    "answers": [{"question_id": "q_scope", "value": "owned"}],
                },
                "invalid_control_request",
            ),
            (
                "wrong_questions",
                ["provide-input"],
                {
                    "schema": "herdr-flow.clarification-response@1",
                    "answers": [{"question_id": "q_other", "value": "owned"}],
                },
                "invalid_control_request",
            ),
            (
                "unauthorized",
                ["abort"],
                {
                    "schema": "herdr-flow.clarification-response@1",
                    "answers": [{"question_id": "q_scope", "value": "owned"}],
                },
                "resolution_inapplicable",
            ),
        )
        for name, allowed, response, expected_reason in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                store = RunStore(Path(directory) / "runs")
                store.create("r_input_invalid", request={}, run_context={})
                with store.mutate("r_input_invalid") as owner:
                    owner.commit(
                        "human_required",
                        data={
                            "phase": "human_required",
                            "reason_code": "research_clarification_required",
                            "allowed_resolutions": allowed,
                            "clarification": {
                                "event_id": "research_scope_clarification_1",
                                "response_schema": (
                                    "herdr-flow.clarification-response@1"
                                ),
                                "question_ids": ["q_scope"],
                            },
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    blocking = owner.snapshot
                    request = store.submit_control(
                        "r_input_invalid",
                        request_id=f"input_{name}",
                        action="resolve",
                        expected_state_seq=blocking.state_seq,
                        expected_state_digest=blocking.state_digest,
                        payload={
                            "blocking_state_seq": blocking.state_seq,
                            "resolution_type": "provide-input",
                            "input": response,
                        },
                        caller={"pid": 42, "command": "resolve"},
                        created_at="2026-11-18T10:05:00Z",
                    )

                    consumed = consume_control(owner, request.request_id)

                    self.assertEqual(consumed.disposition, "rejected")
                    self.assertEqual(consumed.reason, expected_reason)
                    self.assertEqual(owner.snapshot.inputs, ())

    def test_disabled_and_unknown_approval_resolution_types_fail_closed(self) -> None:
        for resolution_type in ("approve-requirement", "approve-arbitrary"):
            with (
                self.subTest(resolution_type=resolution_type),
                tempfile.TemporaryDirectory() as directory,
            ):
                store = RunStore(Path(directory) / "runs")
                store.create("r_approval_disabled", request={}, run_context={})
                with store.mutate("r_approval_disabled") as owner:
                    owner.commit(
                        "human_required",
                        data={
                            "phase": "human_required",
                            "reason_code": "requirement_approval_required",
                            "allowed_resolutions": [resolution_type],
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    blocking = owner.snapshot
                    request = store.submit_control(
                        "r_approval_disabled",
                        request_id=f"approval_{resolution_type}",
                        action="resolve",
                        expected_state_seq=blocking.state_seq,
                        expected_state_digest=blocking.state_digest,
                        payload={
                            "blocking_state_seq": blocking.state_seq,
                            "resolution_type": resolution_type,
                            "input": {"decision": "approve"},
                        },
                        caller={"pid": 42, "command": "resolve"},
                        created_at="2026-11-18T10:06:00Z",
                    )

                    consumed = consume_control(owner, request.request_id)

                    self.assertEqual(consumed.disposition, "rejected")
                    self.assertEqual(consumed.reason, "invalid_control_request")
                    self.assertNotIn(
                        f"resolution/{request.request_id}", owner.snapshot.loop_records
                    )


if __name__ == "__main__":
    unittest.main()
