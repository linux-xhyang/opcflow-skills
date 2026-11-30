import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.test_agent_model_policy import ROOT
from tests.test_agent_role_pool import PoolFakeBackend
import agent_completion as completion
import agent_model_policy as policy


class CompletionProtocolTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.directory = self.root / "run"
        self.directory.mkdir()
        self.thread = str(uuid.uuid4())
        (self.directory / "coordinator.json").write_text(json.dumps(
            {"address": "t-parent", "thread_id": self.thread}))
        (self.directory / "request.md").write_text(f"- workspace: {self.workspace}\n")
        (self.directory / "workers.json").write_text(json.dumps({
            "schema_version": 1, "flow": "herdr-simple", "run": "r1",
            "coordinator": "t-parent", "revision": 0, "workers": []}))
        self.environment = mock.patch.dict(policy.os.environ,
            {"OPCFLOW_ROLE_POOL_ROOT": str(self.root / "pools")})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.backend = PoolFakeBackend()
        self.backend.terminals["t-parent"] = {"address": "t-parent", "state": "live",
            "created_ms": 1, "status": {"state": "idle", "app": "traecli"},
            "foreground": {"argv": ["traex", "resume", self.thread], "thread": self.thread}}
        self.service = policy.Service(self.directory, self.backend)
        self.service.store.init(ROOT / "config/agent-model-policy.toml")
        self.completion = completion.CompletionService(
            self.directory, self.backend, self.service.store, policy.helper(self.backend),
            policy.role_pool_for(self.directory), self.service.completion_identity)

    def test_coordinator_uses_same_reobserved_owner_resolver_as_worker(self):
        report, row, identity = self.admit()
        self.finish(row, report)
        original = self.service.completion_identity
        def resolve(role, terminal, expected):
            return None if role is None else original(role, terminal, expected)
        self.completion.identity_resolver = resolve
        with self.assertRaisesRegex(ValueError, "Coordinator native identity"):
            self.completion.collect("developer", 1, identity["dispatch_id"])

    def test_collection_revalidates_registered_launch_alias(self):
        report, row, _ = self.admit()
        self.finish(row, report)
        binding = self.service.store.read()['roles']['developer']
        terminal = self.backend.terminals[row['terminal']]
        terminal['foreground']['argv'] = ['traex', '--session-id', binding['launch_token']]
        self.backend.launch_thread_identity = mock.Mock(return_value=binding['thread_id'])
        result = self.completion.collect('developer', row['attempt'], row['delivery']['dispatch_id'])
        self.assertEqual(result['decision'], 'ready')
        self.backend.launch_thread_identity.assert_called_with(
            mock.ANY, binding['launch_token'], 5, expected=binding['thread_id'])
        self.backend.launch_thread_identity.return_value = None
        with self.assertRaisesRegex(ValueError, 'native thread/turn evidence'):
            self.completion.collect('developer', row['attempt'], row['delivery']['dispatch_id'])
        self.assertEqual(self.service.store.registry()['workers'][-1]['disposition'], 'active')

    def admit(self, role="developer", extra="", fingerprint=None):
        report = self.directory / f"{role}.md"
        task = self.directory / f"task-{role}.txt"
        task.write_text(f"Required report: {report}\n{extra}")
        result = self.service.task(role, "development", task,
                                   fingerprint=fingerprint or ("candidate" if role in {"reviewer", "tester"} else None))
        self.assertEqual(result["decision"], "started")
        row = self.service.store.registry()["workers"][-1]
        identity = completion.parse_footer(Path(row["task_file"]).read_text())
        return report, row, identity

    def finish(self, row, report, text="implemented"):
        report.write_text(text)
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"

    def make_reconcilable(self, row, report, turn="recovered-turn"):
        report.write_text("implemented")
        thread = row["delivery"]["native_thread_id"]
        frozen = Path(row["task_file"]).read_text()
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        self.backend.turns[thread] = {"id": turn, "status": "completed"}
        self.backend.latest_turn_full = mock.Mock(return_value={
            "id": turn, "status": "completed", "user_input": frozen})
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": thread,
                                          "native_turn_id": "prior",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        report_digest = completion._read_regular(self.directory, str(report))["digest"]
        return thread, turn, report_digest

    def test_initial_launch_has_one_footer_and_no_extra_task_send(self):
        _, row, identity = self.admit()
        rendered = Path(row["task_file"]).read_text()
        self.assertEqual(rendered.count(completion.MARKER), 1)
        self.assertEqual(identity["reports"], [str((self.directory / "developer.md").resolve())])
        self.assertEqual(row["delivery"]["native_turn_status"], "inProgress")
        managed = row["delivery"]["managed"]
        self.assertEqual(managed["reports"], identity["reports"])
        self.assertEqual(managed["primary_report"], identity["reports"][0])
        self.assertTrue(Path(managed["admission_file"]).is_file())
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_notify_is_conditional_unforced_and_durable_at_most_once(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        first = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        second = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(first["decision"], "sent")
        self.assertEqual(second["decision"], "already_claimed")
        sends = [call for call in self.backend.calls if call[0] == "send"]
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0][1:4], ("--if", "idle", "t-parent"))
        self.assertNotIn("--force", sends[0])
        receipt = json.loads(Path(first["receipt_file"]).read_text())
        self.assertEqual(receipt["state"], "sent")
        self.assertEqual(receipt["reports"][0]["path"], str(report.resolve()))

    def test_valid_core_submission_with_started_false_is_still_sent(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        original = self.backend.command
        def command(*args):
            if args[0] == "send":
                return {"turn": 9, "started": False}
            return original(*args)
        with mock.patch.object(self.backend, "command", side_effect=command):
            result = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "sent")
        self.assertEqual(result["receipt"]["receipt"], {"turn": 9, "started": False})
        self.assertEqual(completion.validate_send_result({"turn": 10, "started": None}),
                         {"turn": 10, "started": None})
        for malformed in ({"turn": True, "started": True}, {"turn": -1},
                          {"turn": 1 << 64}, {"turn": 1, "started": 1},
                          {"turn": 1, "started": []}):
            self.assertIsNone(completion.validate_send_result(malformed))

    def test_lexical_parent_traversal_is_rejected_before_normalization(self):
        raw = str(self.directory / "linked" / ".." / "report.md")
        with self.assertRaisesRegex(ValueError, "parent traversal"):
            completion._parts(self.directory, raw)

    def test_malformed_or_timeout_send_result_is_unknown_and_never_retried(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        original = self.backend.command
        def command(*args):
            if args[0] == "send":
                return {"started": True}  # Missing mandatory Core turn.
            return original(*args)
        with mock.patch.object(self.backend, "command", side_effect=command):
            result = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(self.completion.notify("developer", 1, identity["dispatch_id"],
                                                "implemented")["decision"], "already_claimed")

    def test_concurrent_notify_claims_one_transport_attempt(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.completion.notify(
                "developer", 1, identity["dispatch_id"], "implemented"), range(2)))
        self.assertEqual(sorted(item["decision"] for item in results),
                         ["already_claimed", "sent"])
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 1)

    def test_unsendable_parent_defers_without_consuming_claim(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        self.backend.terminals["t-parent"]["status"]["state"] = "blocked"
        result = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "deferred")
        self.assertFalse((self.directory / "completion-receipts/developer-1.json").exists())
        self.backend.terminals["t-parent"]["status"]["state"] = "working"
        result = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "sent")
        send = [call for call in self.backend.calls if call[0] == "send"][-1]
        self.assertEqual(send[1:4], ("--if", "working", "t-parent"))

    def test_unknown_notification_never_retries(self):
        report, _, identity = self.admit()
        report.write_text("blocked")
        original = self.backend.command
        def fail(*args):
            if args[0] == "send":
                raise RuntimeError("response lost")
            return original(*args)
        with mock.patch.object(self.backend, "command", side_effect=fail):
            result = self.completion.notify("developer", 1, identity["dispatch_id"], "blocked")
        self.assertEqual(result["decision"], "unknown")
        again = self.completion.notify("developer", 1, identity["dispatch_id"], "blocked")
        self.assertEqual(again["decision"], "already_claimed")

    def test_timeout_expired_is_persisted_unknown(self):
        report, _, identity = self.admit()
        report.write_text("blocked")
        original = self.backend.command
        def command(*args):
            if args[0] == "send":
                raise subprocess.TimeoutExpired("hc", 1)
            return original(*args)
        with mock.patch.object(self.backend, "command", side_effect=command):
            result = self.completion.notify("developer", 1, identity["dispatch_id"], "blocked")
        self.assertEqual(result["decision"], "unknown")

    def test_first_receipt_fsyncs_run_directory_before_send(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        with mock.patch.object(completion, "_fsync_directory",
                               wraps=completion._fsync_directory) as sync:
            self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        calls = [Path(item.args[0]) for item in sync.call_args_list]
        self.assertIn(self.directory.resolve(), calls)

    def test_interrupted_receipt_directory_setup_is_fsynced_on_retry(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        (self.directory / "completion-receipts").mkdir()
        with mock.patch.object(completion, "_fsync_directory",
                               wraps=completion._fsync_directory) as sync:
            result = self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "sent")
        self.assertIn(self.directory.resolve(), [Path(call.args[0]) for call in sync.call_args_list])

    def test_explicit_reconciliation_proves_full_frozen_input_and_preserves_unknown(self):
        report, row, identity = self.admit()
        thread = row["delivery"]["native_thread_id"]
        turn = "reconciled-turn"
        report.write_text("implemented")
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        self.backend.turns[thread] = {"id": turn, "status": "completed"}
        frozen = Path(row["task_file"]).read_text()
        self.backend.latest_turn_full = mock.Mock(return_value={
            "id": turn, "status": "completed", "user_input": frozen[:-1]})
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        delivery.update(native_capture="unknown", native_error="dispatch observation expired",
                        initial_launch=False,
                        native_preflight={"native_thread_id": thread,
                                          "native_turn_id": "prior-turn",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        digests = [completion._read_regular(self.completion.directory,
                                            str(report.resolve()))["digest"]]
        result = self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                         expected_digests=digests,
                                         reconcile_native_turn=turn)
        self.assertEqual(result["decision"], "accepted")
        saved = self.service.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(saved["native_capture"], "unknown")
        self.assertEqual(saved["native_reconciliation"]["conversion"],
                         "removed_one_trailing_lf")
        self.assertEqual(saved["native_reconciliation"]["state"], "committed")
        self.assertNotIn("user_input", saved["native_reconciliation"])

    def test_reconciliation_requires_saved_preflight_and_never_substitutes_binding(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        original_thread = delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": "different-preflight",
                                          "native_turn_id": "prior",
                                          "native_turn_status": "completed"})
        (self.directory / "workers.json").write_text(json.dumps(registry))
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        digest = completion._read_regular(self.directory, str(report))["digest"]
        with self.assertRaisesRegex(ValueError, "native thread/turn evidence"):
            self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                    expected_digests=[digest], reconcile_native_turn="turn-x")
        self.assertEqual(self.service.store.read()["roles"]["developer"]["thread_id"],
                         original_thread)
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

    def test_failed_explicit_accept_leaves_only_inert_staged_proof(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        thread = row["delivery"]["native_thread_id"]
        turn = "recovered-turn"
        frozen = Path(row["task_file"]).read_text()
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        self.backend.turns[thread] = {"id": turn, "status": "completed"}
        self.backend.latest_turn_full = mock.Mock(return_value={
            "id": turn, "status": "completed", "user_input": frozen})
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": thread,
                                          "native_turn_id": "prior",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        digest = completion._read_regular(self.directory, str(report))["digest"]
        with mock.patch.object(self.completion.workers, "mark_worker",
                               side_effect=RuntimeError("accept failed")):
            with self.assertRaisesRegex(RuntimeError, "accept failed"):
                self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                        expected_digests=[digest], reconcile_native_turn=turn)
        saved = self.service.store.registry()["workers"][-1]
        self.assertEqual(saved["disposition"], "active")
        self.assertEqual(saved["delivery"]["native_reconciliation"]["state"], "staged")
        self.assertNotIn("reconciled_native_turn_id", saved["delivery"])
        with self.assertRaisesRegex(ValueError, "unresolved completion transition"):
            self.completion.collect("developer", 1, identity["dispatch_id"])

    def test_post_release_crash_guard_blocks_every_admission_and_recovers_exactly(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(row, report)
        with mock.patch.object(self.completion, "_commit_reconciliation",
                               side_effect=RuntimeError("cut after reusable write")):
            with self.assertRaisesRegex(RuntimeError, "cut after reusable"):
                self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                        expected_digests=[report_digest],
                                        reconcile_native_turn=turn)
        saved = self.service.store.registry()["workers"][-1]
        self.assertEqual(saved["disposition"], "reusable")
        self.assertEqual(saved["delivery"]["native_reconciliation"]["state"], "staged")
        pool = policy.role_pool_for(self.directory)
        guard = pool.read()["roles"]["developer"]["completion_guard"]
        self.assertEqual(guard["proof_id"], saved["delivery"]["native_reconciliation"]["proof_id"])
        with self.assertRaisesRegex(ValueError, "unresolved completion transition"):
            self.completion.collect("developer", 1, identity["dispatch_id"])

        next_report = self.directory / "next.md"
        next_task = self.directory / "next-task.txt"
        next_task.write_text(f"Required report: {next_report}\n")
        blocked = self.service.task("developer", "repair", next_task)
        self.assertEqual(blocked["decision"], "verification_required")
        self.assertIn("completion transition", blocked["reason"])
        self.assertEqual(self.service.pool_adopt("developer")["decision"], "blocked")
        with self.assertRaisesRegex(ValueError, "completion transition"):
            self.service.bind("developer", row["terminal"])
        self.assertEqual(self.service.apply_role("developer")["status"], "action_required")
        self.assertEqual(pool.read()["roles"]["developer"]["completion_guard"], guard)

        other = self.root / "other-run"
        other.mkdir()
        (other / "coordinator.json").write_text(json.dumps(
            {"address": "t-parent", "thread_id": self.thread}))
        (other / "request.md").write_text(f"- workspace: {self.workspace}\n")
        (other / "workers.json").write_text(json.dumps({
            "schema_version": 1, "flow": "herdr-simple", "run": "r2",
            "coordinator": "t-parent", "revision": 0, "workers": []}))
        other_service = policy.Service(other, self.backend)
        other_service.store.init(ROOT / "config/agent-model-policy.toml")
        other_report = other / "developer.md"
        other_task = other / "task.txt"
        other_task.write_text(f"Required report: {other_report}\n")
        cross = other_service.task("developer", "repair", other_task)
        self.assertEqual(cross["decision"], "verification_required")
        self.assertEqual(other_service.pool_adopt("developer")["decision"], "blocked")

        registry = self.service.store.registry()
        original_delivery = copy.deepcopy(registry["workers"][-1]["delivery"])
        registry["workers"][-1]["delivery"]["receipt"]["turn"] = 999
        (self.directory / "workers.json").write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError, "delivery tuple changed"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        registry["workers"][-1]["delivery"] = original_delivery
        (self.directory / "workers.json").write_text(json.dumps(registry))

        pool_state = pool.read()
        pool_state["roles"]["developer"]["pending_task"] = {"changed": True}
        pool.write(pool_state)
        with self.assertRaisesRegex(ValueError, "owner, lease, or worker instance"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        pool_state = pool.read()
        pool_state["roles"]["developer"]["pending_task"] = None
        pool.write(pool_state)

        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")
        committed = self.service.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(committed["native_reconciliation"]["state"], "committed")
        self.assertNotIn("completion_guard", pool.read()["roles"]["developer"])

    def test_reconciliation_proof_write_failure_keeps_guard_for_exact_recovery(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(row, report, "proof-write-turn")
        original_write = self.completion.workers._write_json
        def fail_committed(path, value, *args, **kwargs):
            deliveries = [item.get("delivery", {}) for item in value.get("workers", [])]
            if any((item.get("native_reconciliation") or {}).get("state") == "committed"
                   for item in deliveries):
                raise OSError("proof write failed")
            return original_write(path, value, *args, **kwargs)
        with mock.patch.object(self.completion.workers, "_write_json",
                               side_effect=fail_committed):
            with self.assertRaisesRegex(OSError, "proof write failed"):
                self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                        expected_digests=[report_digest],
                                        reconcile_native_turn=turn)
        self.assertEqual(self.service.store.registry()["workers"][-1]["disposition"], "reusable")
        self.assertIsNotNone(policy.role_pool_for(self.directory).read()["roles"]
                             ["developer"].get("completion_guard"))
        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")

    def test_real_mark_pending_clear_cut_is_exactly_recoverable(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "inside-mark-pending-clear-turn")
        pool = policy.role_pool_for(self.directory)
        pool_type = type(pool)
        original_task_state = pool_type.task_state
        failures = {"before": 1}

        def fail_pending_clear(instance, role, value):
            if role == "developer" and value is None and failures.get("before", 0):
                failures["before"] -= 1
                raise OSError("cut before real pending clear")
            return original_task_state(instance, role, value)

        with mock.patch.object(pool_type, "task_state", new=fail_pending_clear):
            with self.assertRaisesRegex(OSError, "before real pending clear"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        saved = self.service.store.registry()["workers"][-1]
        guard = copy.deepcopy(pool.read()["roles"]["developer"]["completion_guard"])
        self.assertEqual(saved["disposition"], "reusable")
        self.assertEqual(saved["delivery"]["native_reconciliation"]["state"], "staged")
        self.assertEqual(pool.read()["roles"]["developer"]["pending_task"],
                         guard["pending"])

        next_report = self.directory / "guarded-next.md"
        next_task = self.directory / "guarded-next.txt"
        next_task.write_text(f"Required report: {next_report}\n")
        blocked = self.service.task("developer", "repair", next_task)
        self.assertEqual(blocked["decision"], "verification_required")
        self.assertEqual(self.service.pool_adopt("developer")["decision"], "blocked")

        other = self.root / "pending-clear-other-run"
        other.mkdir()
        (other / "coordinator.json").write_text(json.dumps(
            {"address": "t-parent", "thread_id": self.thread}))
        (other / "request.md").write_text(f"- workspace: {self.workspace}\n")
        (other / "workers.json").write_text(json.dumps({
            "schema_version": 1, "flow": "herdr-simple", "run": "r-clear-other",
            "coordinator": "t-parent", "revision": 0, "workers": []}))
        other_service = policy.Service(other, self.backend)
        other_service.store.init(ROOT / "config/agent-model-policy.toml")
        other_report = other / "developer.md"
        other_task = other / "task.txt"
        other_task.write_text(f"Required report: {other_report}\n")
        cross = other_service.task("developer", "repair", other_task)
        self.assertEqual(cross["decision"], "verification_required")
        self.assertEqual(other_service.pool_adopt("developer")["decision"], "blocked")

        original_registry = (self.directory / "workers.json").read_bytes()
        pool_state = pool.read()
        pool_state["roles"]["developer"]["pending_task"] = {"changed": True}
        pool.write(pool_state)
        with self.assertRaisesRegex(ValueError, "owner, lease, or worker instance changed"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        pool_state = pool.read()
        pool_state["roles"]["developer"]["pending_task"] = copy.deepcopy(guard["pending"])
        pool.write(pool_state)

        registry = self.service.store.registry()
        registry["workers"][-1]["delivery"]["receipt"]["turn"] = 999
        (self.directory / "workers.json").write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError, "delivery tuple changed"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        (self.directory / "workers.json").write_bytes(original_registry)

        failures["before"] = 1
        with mock.patch.object(pool_type, "task_state", new=fail_pending_clear):
            with self.assertRaisesRegex(OSError, "before real pending clear"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(pool.read()["roles"]["developer"]["pending_task"],
                         guard["pending"])

        def clear_then_fail(instance, role, value):
            result = original_task_state(instance, role, value)
            if role == "developer" and value is None:
                raise OSError("cut after real pending clear")
            return result

        with mock.patch.object(pool_type, "task_state", new=clear_then_fail):
            with self.assertRaisesRegex(OSError, "after real pending clear"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertIsNone(pool.read()["roles"]["developer"]["pending_task"])
        self.assertEqual(pool.read()["roles"]["developer"]["completion_guard"], guard)

        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")
        self.assertEqual(self.service.store.registry()["workers"][-1]["delivery"]
                         ["native_reconciliation"]["state"], "committed")
        self.assertNotIn("completion_guard", pool.read()["roles"]["developer"])

    def test_write_time_proof_rejects_same_id_replacement_before_release(self):
        report, row, identity = self.admit()
        thread, turn, report_digest = self.make_reconcilable(
            row, report, "original-audited-turn")
        original_reconcile = self.completion._reconcile

        def replace_after_staging(context, expected_turn, report_digests):
            proof = original_reconcile(context, expected_turn, report_digests)
            registry = self.service.store.registry()
            stored = registry["workers"][-1]["delivery"]["native_reconciliation"]
            stored["native_turn_id"] = "replacement-turn"
            (self.directory / "workers.json").write_text(json.dumps(registry))
            self.backend.turns[thread] = {"id": "replacement-turn", "status": "completed"}
            self.backend.latest_turn_full.return_value = {
                "id": "replacement-turn", "status": "completed",
                "user_input": "different unaudited input"}
            return proof

        with mock.patch.object(self.completion, "_reconcile",
                               side_effect=replace_after_staging):
            with self.assertRaisesRegex(ValueError, "proof is not committed|explicitly staged"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        saved = self.service.store.registry()["workers"][-1]
        self.assertEqual(saved["disposition"], "active")
        self.assertNotIn("completion_guard", policy.role_pool_for(self.directory).read()
                         ["roles"]["developer"])

    def test_write_time_proof_digest_conversion_and_snapshot_are_immutable(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "immutable-proof-turn")
        context = self.completion._load_context(
            "developer", 1, identity["dispatch_id"], allow_unknown_native=True,
            include_snapshot=True)
        proof = self.completion._reconcile(context, turn, [report_digest])
        workers_path = self.directory / "workers.json"
        original_bytes = workers_path.read_bytes()
        mutations = (
            lambda value: value.update(payload_digest="sha256:" + "0" * 64),
            lambda value: value.update(conversion="removed_one_trailing_lf"),
            lambda value: value["staging_snapshot"].update(task_digest="sha256:" + "1" * 64),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                registry = self.service.store.registry()
                mutate(registry["workers"][-1]["delivery"]["native_reconciliation"])
                workers_path.write_text(json.dumps(registry))
                with self.assertRaisesRegex(
                        ValueError, "proof is not committed|explicitly staged"):
                    self.completion._load_context(
                        "developer", 1, identity["dispatch_id"],
                        use_reconciled_native=True,
                        reconciliation_id=proof["proof_id"],
                        reconciliation_proof=proof)
                self.assertEqual(self.service.store.registry()["workers"][-1]
                                 ["disposition"], "active")
                self.assertNotIn("completion_guard", policy.role_pool_for(self.directory).read()
                                 ["roles"]["developer"])
                workers_path.write_bytes(original_bytes)

        exact = self.completion._load_context(
            "developer", 1, identity["dispatch_id"], use_reconciled_native=True,
            reconciliation_id=proof["proof_id"], reconciliation_proof=proof)
        self.completion._prepare_completion_guard(exact, proof, [report_digest])
        recovered = self.completion._resume_completion_guard(
            "developer", 1, identity["dispatch_id"], turn, [report_digest])
        self.assertEqual(recovered["decision"], "accepted")

    def test_reconciliation_guard_rejects_tuple_change_after_proof_staging(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "post-stage-mutation-turn")
        original_prepare = self.completion._prepare_completion_guard

        def mutate_after_staging(context, proof_record, report_digests):
            registry = self.service.store.registry()
            registry["workers"][-1]["delivery"]["receipt"]["turn"] = 999
            (self.directory / "workers.json").write_text(json.dumps(registry))
            return original_prepare(context, proof_record, report_digests)

        with mock.patch.object(self.completion, "_prepare_completion_guard",
                               side_effect=mutate_after_staging):
            with self.assertRaisesRegex(ValueError, "staged proof changed"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        saved = self.service.store.registry()["workers"][-1]
        self.assertEqual(saved["disposition"], "active")
        self.assertEqual(saved["delivery"]["native_reconciliation"]["state"], "staged")
        self.assertNotIn("completion_guard", policy.role_pool_for(self.directory).read()
                         ["roles"]["developer"])

    def test_committed_guard_recovery_validates_complete_delivery_tuple(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "post-commit-mutation-turn")
        with mock.patch.object(self.completion, "_clear_completion_guard",
                               side_effect=RuntimeError("cut after proof commit")):
            with self.assertRaisesRegex(RuntimeError, "cut after proof commit"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        workers_path = self.directory / "workers.json"
        committed_bytes = workers_path.read_bytes()
        committed = self.service.store.registry()["workers"][-1]
        self.assertEqual(committed["disposition"], "reusable")
        self.assertEqual(committed["delivery"]["native_reconciliation"]["state"],
                         "committed")
        pool = policy.role_pool_for(self.directory)
        guard = copy.deepcopy(pool.read()["roles"]["developer"]["completion_guard"])

        registry = self.service.store.registry()
        registry["workers"][-1]["delivery"]["receipt"]["turn"] = 1000
        workers_path.write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError, "committed reconciliation delivery tuple changed"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(pool.read()["roles"]["developer"]["completion_guard"], guard)

        workers_path.write_bytes(committed_bytes)
        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")
        self.assertNotIn("completion_guard", pool.read()["roles"]["developer"])

    def test_committed_guard_recovery_rejects_restored_pending_before_clear(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "post-commit-restored-pending-turn")
        with mock.patch.object(self.completion, "_clear_completion_guard",
                               side_effect=RuntimeError("cut before guard clear")):
            with self.assertRaisesRegex(RuntimeError, "cut before guard clear"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        pool = policy.role_pool_for(self.directory)
        guard = copy.deepcopy(pool.read()["roles"]["developer"]["completion_guard"])
        committed_bytes = (self.directory / "workers.json").read_bytes()
        self.assertEqual(self.service.store.registry()["workers"][-1]["delivery"]
                         ["native_reconciliation"]["state"], "committed")
        self.assertIsNone(pool.read()["roles"]["developer"]["pending_task"])

        pool.task_state("developer", copy.deepcopy(guard["pending"]))
        with self.assertRaisesRegex(ValueError, "still has a pending task"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual((self.directory / "workers.json").read_bytes(), committed_bytes)
        self.assertEqual(pool.read()["roles"]["developer"]["completion_guard"], guard)

        next_report = self.directory / "committed-guard-next.md"
        next_task = self.directory / "committed-guard-next.txt"
        next_task.write_text(f"Required report: {next_report}\n")
        self.assertEqual(self.service.task("developer", "repair", next_task)["decision"],
                         "verification_required")
        self.assertEqual(self.service.pool_adopt("developer")["decision"], "blocked")

        pool.task_state("developer", None)
        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")
        self.assertNotIn("completion_guard", pool.read()["roles"]["developer"])

    def test_guard_recovery_reobserves_frozen_coordinator_before_transition(self):
        report, row, identity = self.admit()
        _, turn, report_digest = self.make_reconcilable(
            row, report, "changed-coordinator-turn")
        with mock.patch.object(self.completion, "_commit_reconciliation",
                               side_effect=RuntimeError("cut after reusable write")):
            with self.assertRaisesRegex(RuntimeError, "cut after reusable"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[report_digest], reconcile_native_turn=turn)
        pool = policy.role_pool_for(self.directory)
        guard = copy.deepcopy(pool.read()["roles"]["developer"]["completion_guard"])
        original_foreground = copy.deepcopy(
            self.backend.terminals["t-parent"]["foreground"])
        self.backend.terminals["t-parent"]["foreground"] = {
            "argv": ["traex", "resume", str(uuid.uuid4())]}
        with self.assertRaisesRegex(ValueError, "owner, lease, or worker instance changed"):
            self.completion.collect(
                "developer", 1, identity["dispatch_id"], accept=True,
                expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(pool.read()["roles"]["developer"]["completion_guard"], guard)
        self.assertEqual(self.service.store.registry()["workers"][-1]["delivery"]
                         ["native_reconciliation"]["state"], "staged")

        self.backend.terminals["t-parent"]["foreground"] = original_foreground
        recovered = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[report_digest], reconcile_native_turn=turn)
        self.assertEqual(recovered["decision"], "accepted")
        self.assertNotIn("completion_guard", pool.read()["roles"]["developer"])

    def test_reconciliation_reobserves_core_and_receipt_before_staging(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        thread = row["delivery"]["native_thread_id"]
        turn = "moving-turn"
        frozen = Path(row["task_file"]).read_text()
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        self.backend.turns[thread] = {"id": turn, "status": "completed"}
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": thread,
                                          "native_turn_id": "prior",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        def move(_):
            self.backend.terminals[row["terminal"]]["status"]["state"] = "working"
            return {"id": turn, "status": "completed", "user_input": frozen}
        self.backend.latest_turn_full = mock.Mock(side_effect=move)
        digest = completion._read_regular(self.directory, str(report))["digest"]
        with self.assertRaisesRegex(ValueError, "changed before proof staging"):
            self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                    expected_digests=[digest], reconcile_native_turn=turn)
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

    def test_reconciliation_rejects_row_substitution_during_full_input_audit(self):
        report, row, identity = self.admit()
        _, turn, digest = self.make_reconcilable(row, report)
        frozen = Path(row["task_file"]).read_text()
        original = self.service.store.registry()
        for field in ("candidate_fingerprint", "stage"):
            with self.subTest(field=field):
                (self.directory / "workers.json").write_text(json.dumps(original))
                def substitute(_, field=field):
                    registry = self.service.store.registry()
                    registry["workers"][-1][field] = "substituted"
                    (self.directory / "workers.json").write_text(json.dumps(registry))
                    return {"id": turn, "status": "completed", "user_input": frozen}
                self.backend.latest_turn_full = mock.Mock(side_effect=substitute)
                with self.assertRaisesRegex(ValueError, "facts changed before proof staging"):
                    self.completion.collect(
                        "developer", 1, identity["dispatch_id"], accept=True,
                        expected_digests=[digest], reconcile_native_turn=turn)
                saved = self.service.store.registry()["workers"][-1]
                self.assertNotIn("native_reconciliation", saved["delivery"])
                self.assertNotIn("completion_guard",
                                 policy.role_pool_for(self.directory).read()["roles"]["developer"])

    def test_reconciliation_rejects_row_change_after_fresh_context(self):
        report, row, identity = self.admit()
        _, turn, digest = self.make_reconcilable(row, report)
        original_reports = completion._reports
        calls = 0
        def change_after_fresh(*args, **kwargs):
            nonlocal calls
            calls += 1
            result = original_reports(*args, **kwargs)
            if calls == 2:
                registry = self.service.store.registry()
                registry["workers"][-1]["stage"] = "changed-after-fresh-context"
                (self.directory / "workers.json").write_text(json.dumps(registry))
            return result
        with mock.patch.object(completion, "_reports", side_effect=change_after_fresh):
            with self.assertRaisesRegex(ValueError, "reconciliation target changed"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[digest], reconcile_native_turn=turn)
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

    def test_reconciliation_observes_external_change_after_second_report_hash(self):
        report, row, identity = self.admit()
        thread, turn, digest = self.make_reconcilable(row, report)
        original_reports = completion._reports
        calls = 0
        def move_after_hash(*args, **kwargs):
            nonlocal calls
            calls += 1
            result = original_reports(*args, **kwargs)
            if calls == 2:
                self.backend.turns[thread] = {"id": "newer-turn", "status": "completed"}
            return result
        with mock.patch.object(completion, "_reports", side_effect=move_after_hash):
            with self.assertRaisesRegex(ValueError, "external facts changed before proof staging"):
                self.completion.collect(
                    "developer", 1, identity["dispatch_id"], accept=True,
                    expected_digests=[digest], reconcile_native_turn=turn)
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

    def test_reconciliation_observes_core_change_during_locked_task_read(self):
        report, row, identity = self.admit()
        _, turn, digest = self.make_reconcilable(row, report)
        task = str(Path(row["task_file"]).resolve())
        original_read = completion._read_regular
        original_lock = self.completion.workers._registry_lock
        terminal = self.backend.terminals[row["terminal"]]
        original_terminal = copy.deepcopy(terminal)
        for case in ("working", "finished", "new_instance", "wrong_parent"):
            with self.subTest(case=case):
                terminal.clear()
                terminal.update(copy.deepcopy(original_terminal))
                locked = False
                moved = False
                class LockedContext:
                    def __init__(inner_self, context):
                        inner_self.context = context
                    def __enter__(inner_self):
                        nonlocal locked
                        result = inner_self.context.__enter__()
                        locked = True
                        return result
                    def __exit__(inner_self, *args):
                        nonlocal locked
                        locked = False
                        return inner_self.context.__exit__(*args)
                def registry_lock(path):
                    return LockedContext(original_lock(path))
                def move_during_task_read(directory, raw, **kwargs):
                    nonlocal moved
                    result = original_read(directory, raw, **kwargs)
                    if (locked and not moved and str(Path(raw).resolve()) == task
                            and kwargs.get("include_data")):
                        moved = True
                        if case == "working":
                            terminal["status"]["state"] = "working"
                        elif case == "finished":
                            terminal["state"] = "finished"
                        elif case == "new_instance":
                            terminal["created_ms"] += 1
                        else:
                            terminal["parent"] = "foreign-parent"
                    return result
                with mock.patch.object(self.completion.workers, "_registry_lock",
                                       side_effect=registry_lock), \
                        mock.patch.object(completion, "_read_regular",
                                          side_effect=move_during_task_read):
                    with self.assertRaisesRegex(
                            ValueError,
                            "external facts changed|worker instance or native owner changed"):
                        self.completion.collect(
                            "developer", 1, identity["dispatch_id"], accept=True,
                            expected_digests=[digest], reconcile_native_turn=turn)
                self.assertTrue(moved)
                self.assertNotIn("native_reconciliation",
                                 self.service.store.registry()["workers"][-1]["delivery"])
                self.assertNotIn(
                    "completion_guard",
                    policy.role_pool_for(self.directory).read()["roles"]["developer"])
        terminal.clear()
        terminal.update(original_terminal)

    def test_reconciliation_rejects_payload_replace_restore_race(self):
        report, row, identity = self.admit()
        thread = row["delivery"]["native_thread_id"]
        turn = "race-turn"
        report.write_text("implemented")
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        dispatch = Path(row["task_file"])
        frozen = dispatch.read_text()
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": thread,
                                          "native_turn_id": "prior-turn",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        def proof(_):
            dispatch.write_text("substituted while native proof was read")
            dispatch.write_text(frozen)
            return {"id": turn, "status": "completed", "user_input": frozen}
        self.backend.latest_turn_full = mock.Mock(side_effect=proof)
        digest = completion._read_regular(self.completion.directory, str(report.resolve()))["digest"]
        with self.assertRaisesRegex(ValueError, "changed before proof staging|target changed"):
            self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                    expected_digests=[digest], reconcile_native_turn=turn)
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

    def test_reconciliation_checks_core_and_explicit_turn_before_proof_mutation(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        registry = self.service.store.registry()
        delivery = registry["workers"][-1]["delivery"]
        original_turn = delivery["native_turn_id"]
        original_thread = delivery["native_thread_id"]
        delivery.update(native_capture="unknown", initial_launch=False,
                        native_preflight={"native_thread_id": original_thread,
                                          "native_turn_id": "prior-turn",
                                          "native_turn_status": "completed"})
        delivery.pop("native_thread_id")
        delivery.pop("native_turn_id")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        digest = completion._read_regular(self.completion.directory, str(report.resolve()))["digest"]
        proof = mock.Mock()
        self.backend.latest_turn_full = proof
        with self.assertRaisesRegex(ValueError, "ready Core"):
            self.completion.collect("developer", 1, identity["dispatch_id"], accept=True,
                                    expected_digests=[digest], reconcile_native_turn="wrong")
        proof.assert_not_called()
        self.assertNotIn("native_reconciliation",
                         self.service.store.registry()["workers"][-1]["delivery"])

        # A complete existing reconciliation is never silently replaced by an
        # explicit wrong ID, and an incomplete proof cannot promote collect.
        delivery = self.service.store.registry()["workers"][-1]["delivery"]
        delivery.update(reconciled_native_thread_id=thread if (thread := self.service.store.read()["roles"]["developer"]["thread_id"]) else "",
                        reconciled_native_turn_id=original_turn,
                        native_reconciliation={"source": "partial"})
        registry = self.service.store.registry()
        registry["workers"][-1]["delivery"] = delivery
        (self.directory / "workers.json").write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError, "native thread/turn evidence"):
            self.completion.collect("developer", 1, identity["dispatch_id"])

    def test_initial_launch_consumes_verified_snapshot_even_if_path_changes(self):
        report = self.directory / "snapshot.md"
        task = self.directory / "snapshot-task.txt"
        task.write_text(f"Required report: {report}\n")
        original = self.backend.run
        captured = {}
        def mutate(params, timeout=90):
            dispatch = next(self.directory.glob("dispatch-developer-1-*.txt"))
            captured["sent"] = params["argv"][1]
            dispatch.write_text("mutated after final verification")
            return original(params, timeout=timeout)
        with mock.patch.object(self.backend, "run", side_effect=mutate):
            result = self.service.task("developer", "development", task)
        row = self.service.store.registry()["workers"][-1]
        self.assertIn(completion.MARKER, captured["sent"])
        self.assertEqual(row["delivery"]["task_digest"],
                         row["delivery"]["managed"]["task_digest"])
        self.assertEqual(result["decision"], "started")

    def test_initial_intent_without_receipt_is_never_retried_after_bind(self):
        _, row, _ = self.admit()
        registry = self.service.store.registry()
        registry["workers"][-1].pop("delivery")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        pool = policy.role_pool_for(self.directory)
        pending = pool.read()["roles"]["developer"]["pending_task"]
        pending.update(phase="prepared", intent="managed_initial")
        pool.task_state("developer", pending)
        before = len([call for call in self.backend.calls if call[0] in {"send", "terminal.run"}])
        result = self.service.task("developer", "development",
                                   self.directory / "task-developer.txt")
        self.assertEqual(result["decision"], "verification_required")
        self.assertIn("initial", result["reason"])
        after = len([call for call in self.backend.calls if call[0] in {"send", "terminal.run"}])
        self.assertEqual(before, after)

    def test_initial_receipt_survives_registration_cut_and_is_linked_without_resend(self):
        report = self.directory / "cut-report.md"
        task = self.directory / "cut-task.txt"
        task.write_text(f"Required report: {report}\n")
        worker_helper = policy.helper(self.backend)
        original_write = worker_helper._write_json
        registry_path = self.directory / "workers.json"
        failed = False
        def fail_before_registry_write(path, value, *args, **kwargs):
            nonlocal failed
            if Path(path).name == registry_path.name and not failed:
                failed = True
                raise OSError("cut after recording pending replacement")
            return original_write(path, value, *args, **kwargs)
        worker_helper._write_json = fail_before_registry_write
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            with self.assertRaisesRegex(ValueError, "retained original worker"):
                self.service.task("developer", "development", task)
        pool = policy.role_pool_for(self.directory)
        pending = pool.read()["roles"]["developer"]["pending_task"]
        self.assertEqual(pending["phase"], "recording")
        self.assertNotIn("initial_delivery", pending)
        journal = self.service.store.read()["roles"]["developer"]["delivery_journal"]
        self.assertEqual(journal["delivery"]["receipt"],
                         {"sent": True, "started": True, "turn": 1})
        self.assertEqual(journal["delivery"]["managed"], journal["managed"])
        self.assertEqual(self.service.store.registry()["workers"], [])
        report.write_text("worker finished after the recording cut")

        worker_helper._write_json = original_write
        original_record = worker_helper.record_worker
        recovery_cut = True
        def cut_after_real_record(*args, **kwargs):
            nonlocal recovery_cut
            result = original_record(*args, **kwargs)
            if recovery_cut:
                recovery_cut = False
                raise OSError("cut after prepared replacement in recovery")
            return result
        worker_helper.record_worker = cut_after_real_record
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            interrupted = self.service.task("developer", "development", task)
        self.assertEqual(interrupted["decision"], "verification_required")
        self.assertEqual(pool.read()["roles"]["developer"]["pending_task"]["phase"], "prepared")
        self.assertNotIn("delivery", self.service.store.registry()["workers"][-1])

        worker_helper.record_worker = original_record
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            result = self.service.task("developer", "development", task)
        self.assertEqual(result["decision"], "verification_required")
        row = self.service.store.registry()["workers"][-1]
        self.assertEqual(row["delivery"]["receipt"], journal["delivery"]["receipt"])
        self.assertEqual(row["delivery"]["dispatch_id"], journal["managed"]["dispatch_id"])
        self.assertEqual(self.service.store.read()["roles"]["developer"]
                         ["delivery_journal"]["state"], "linked")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] == "terminal.run"]), 1)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_initial_journal_recovers_pre_pointer_policy_cut_without_resend(self):
        report = self.directory / "pre-pointer-report.md"
        task = self.directory / "pre-pointer-task.txt"
        task.write_text(f"Required report: {report}\n")
        pool = policy.role_pool_for(self.directory)
        pool_type = type(pool)
        original_task_state = pool_type.task_state
        cut = {"armed": True}

        def fail_before_journal_pointer(instance, role, value):
            if (role == "developer" and isinstance(value, dict)
                    and value.get("delivery_journal_id") and cut["armed"]):
                cut["armed"] = False
                raise OSError("cut before journal pointer")
            return original_task_state(instance, role, value)

        with mock.patch.object(pool_type, "task_state", new=fail_before_journal_pointer):
            with self.assertRaisesRegex(OSError, "cut before journal pointer"):
                self.service.task("developer", "development", task)
        journal = self.service.store.read()["roles"]["developer"]["delivery_journal"]
        original_pending = copy.deepcopy(
            pool.read()["roles"]["developer"]["pending_task"])
        self.assertEqual(journal["state"], "receipt_saved")
        self.assertEqual(original_pending["phase"], "launching")
        self.assertNotIn("terminal", original_pending)
        self.assertNotIn("delivery_journal_id", original_pending)
        report.write_text("worker completed after journal save")
        before = len([call for call in self.backend.calls
                      if call[0] in {"send", "terminal.run"}])

        changed = copy.deepcopy(original_pending)
        changed["delivery_journal_id"] = "foreign-journal"
        pool.task_state("developer", changed)
        rejected = self.service.task("developer", "development", task)
        self.assertEqual(rejected["decision"], "verification_required")
        self.assertIn("pending tuple changed", rejected["reason"])
        self.assertEqual(pool.read()["roles"]["developer"]["pending_task"], changed)
        pool.task_state("developer", original_pending)

        original_slot = copy.deepcopy(pool.read()["roles"]["developer"])
        terminal = self.backend.terminals[journal["terminal"]]
        original_terminal = copy.deepcopy(terminal)
        slot_cases = ("current_run", "origin_run", "origin_directory",
                      "current_directory", "created_ms")
        for case in slot_cases:
            with self.subTest(slot_case=case):
                value = pool.read()
                value["roles"]["developer"] = copy.deepcopy(original_slot)
                value["roles"]["developer"][case] = "foreign" if case != "created_ms" else 999
                pool.write(value)
                before_state = (self.directory / "model-policy.json").read_bytes()
                before_registry = (self.directory / "workers.json").read_bytes()
                before_slot = copy.deepcopy(pool.read()["roles"]["developer"])
                rejected = self.service.task("developer", "development", task)
                self.assertEqual(rejected["decision"], "verification_required")
                self.assertEqual((self.directory / "model-policy.json").read_bytes(), before_state)
                self.assertEqual((self.directory / "workers.json").read_bytes(), before_registry)
                self.assertEqual(pool.read()["roles"]["developer"], before_slot)
                value = pool.read()
                value["roles"]["developer"] = copy.deepcopy(original_slot)
                pool.write(value)
        label_cases = ("flow", "run", "role", "pool", "workspace",
                       "evidence_dir", "pool_operation", "stage", "attempt")
        for case in label_cases:
            with self.subTest(label_case=case):
                terminal.clear()
                terminal.update(copy.deepcopy(original_terminal))
                terminal["labels"][case] = "foreign"
                before_state = (self.directory / "model-policy.json").read_bytes()
                before_registry = (self.directory / "workers.json").read_bytes()
                before_slot = copy.deepcopy(pool.read()["roles"]["developer"])
                rejected = self.service.task("developer", "development", task)
                self.assertEqual(rejected["decision"], "verification_required")
                self.assertEqual((self.directory / "model-policy.json").read_bytes(), before_state)
                self.assertEqual((self.directory / "workers.json").read_bytes(), before_registry)
                self.assertEqual(pool.read()["roles"]["developer"], before_slot)
        terminal.clear()
        terminal.update(original_terminal)

        recovered = self.service.task("developer", "development", task)
        self.assertEqual(recovered["decision"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), before)
        saved = self.service.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(saved["receipt"], journal["delivery"]["receipt"])
        self.assertEqual(saved["native_capture"], "unknown")
        self.assertEqual(self.service.store.read()["roles"]["developer"]
                         ["delivery_journal"]["state"], "linked")

    def _released_unlinked_initial_journal(self, cut, message_case="valid"):
        report = self.directory / f"released-{cut}.md"
        task = self.directory / f"released-{cut}-task.txt"
        task.write_text(f"Required report: {report}\n")
        pool = policy.role_pool_for(self.directory)
        messages = {
            "valid": {"sent": True, "started": True, "turn": 1},
            "absent": None,
            "wrong-shape": "not-a-send-result",
            "invalid-ack": {"sent": True, "started": True},
        }
        expected_message = messages[message_case]
        original_run = self.backend.run

        def run(params, timeout=90):
            result = original_run(params, timeout=timeout)
            if message_case == "absent":
                result.pop("first_message")
            else:
                result["first_message"] = copy.deepcopy(expected_message)
            return result

        if cut == "pre-pointer":
            pool_type = type(pool)
            original_task_state = pool_type.task_state
            armed = {"value": True}

            def fail_before_pointer(instance, role, value):
                if (role == "developer" and isinstance(value, dict)
                        and value.get("delivery_journal_id") and armed["value"]):
                    armed["value"] = False
                    raise OSError("cut before journal pointer")
                return original_task_state(instance, role, value)

            with mock.patch.object(self.backend, "run", side_effect=run), \
                 mock.patch.object(pool_type, "task_state", new=fail_before_pointer):
                with self.assertRaisesRegex(OSError, "cut before journal pointer"):
                    self.service.task("developer", "development", task)
        elif cut == "helper-row":
            worker_helper = policy.helper(self.backend)
            original_write = worker_helper._write_json
            armed = {"value": True}

            def fail_before_active_row(path, value, *args, **kwargs):
                if Path(path).name == "workers.json" and armed["value"]:
                    armed["value"] = False
                    raise OSError("cut before helper active row")
                return original_write(path, value, *args, **kwargs)

            worker_helper._write_json = fail_before_active_row
            with mock.patch.object(self.backend, "run", side_effect=run), \
                 mock.patch.object(policy, "helper", return_value=worker_helper):
                with self.assertRaisesRegex(ValueError, "retained original worker"):
                    self.service.task("developer", "development", task)
        else:
            self.fail(f"unknown cut {cut}")

        journal = copy.deepcopy(
            self.service.store.read()["roles"]["developer"]["delivery_journal"])
        self.assertEqual(journal["state"], "receipt_saved")
        self.assertEqual(journal["delivery"]["receipt"], expected_message)
        terminal = self.backend.terminals[journal["terminal"]]
        terminal["state"] = "finished"
        with pool.guard():
            pool.release(self.directory, "developer", terminal,
                         f"release {cut} saved-receipt cut")
        return pool, journal

    def _assert_released_rejected_receipt_blocks_exact_task(self, message_case):
        pool, journal = self._released_unlinked_initial_journal(
            "pre-pointer", message_case=message_case)
        task = self.directory / "released-pre-pointer-task.txt"
        evidence = {
            "policy": (self.directory / "model-policy.json").read_bytes(),
            "registry": (self.directory / "workers.json").read_bytes(),
            "pool": pool.path.read_bytes(),
            "dispatches": {path.name: path.read_bytes()
                           for path in self.directory.glob("dispatch-*.txt")},
            "admissions": {path.name: path.read_bytes()
                           for path in self.directory.glob("admission-*.json")},
        }
        outbound = len([call for call in self.backend.calls
                        if call[0] in {"send", "terminal.run"}])

        rejected = self.service.task("developer", "development", task)
        self.assertEqual(rejected["decision"], "verification_required")
        self.assertIn("missing or malformed", rejected["reason"])
        self.assertIn("audited operator resolution", rejected["reason"])
        self.assertEqual(self.service.store.read()["roles"]["developer"]
                         ["delivery_journal"], journal)
        self.assertEqual((self.directory / "model-policy.json").read_bytes(),
                         evidence["policy"])
        self.assertEqual((self.directory / "workers.json").read_bytes(),
                         evidence["registry"])
        self.assertEqual(pool.path.read_bytes(), evidence["pool"])
        self.assertEqual({path.name: path.read_bytes()
                          for path in self.directory.glob("dispatch-*.txt")},
                         evidence["dispatches"])
        self.assertEqual({path.name: path.read_bytes()
                          for path in self.directory.glob("admission-*.json")},
                         evidence["admissions"])
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), outbound)

    def test_released_absent_initial_ack_blocks_exact_task_before_admission_write(self):
        self._assert_released_rejected_receipt_blocks_exact_task("absent")

    def test_released_nonobject_initial_ack_blocks_exact_task_before_admission_write(self):
        self._assert_released_rejected_receipt_blocks_exact_task("wrong-shape")

    def test_released_invalid_initial_ack_blocks_exact_task_before_admission_write(self):
        self._assert_released_rejected_receipt_blocks_exact_task("invalid-ack")

    def _assert_released_journal_blocks_different_task(self, cut):
        pool, journal = self._released_unlinked_initial_journal(cut)
        different_report = self.directory / f"different-{cut}.md"
        different_task = self.directory / f"different-{cut}-task.txt"
        different_task.write_text(
            f"Required report: {different_report}\nDifferent managed task\n")
        evidence = {
            "policy": (self.directory / "model-policy.json").read_bytes(),
            "registry": (self.directory / "workers.json").read_bytes(),
            "pool": pool.path.read_bytes(),
            "admissions": {path.name: path.read_bytes()
                           for path in self.directory.glob("admission-*.json")},
        }
        calls = list(self.backend.calls)

        rejected = self.service.task("developer", "repair", different_task)
        self.assertEqual(rejected["decision"], "verification_required")
        self.assertIn("audited operator resolution", rejected["reason"])
        self.assertEqual(self.service.store.read()["roles"]["developer"]
                         ["delivery_journal"], journal)
        self.assertEqual((self.directory / "model-policy.json").read_bytes(),
                         evidence["policy"])
        self.assertEqual((self.directory / "workers.json").read_bytes(),
                         evidence["registry"])
        self.assertEqual(pool.path.read_bytes(), evidence["pool"])
        self.assertEqual({path.name: path.read_bytes()
                          for path in self.directory.glob("admission-*.json")},
                         evidence["admissions"])
        self.assertEqual(self.backend.calls, calls)

        with self.assertRaisesRegex(ValueError, "audited operator resolution"):
            self.service.start("developer", "repair", 2, "hs-r1-dev2",
                               str(self.workspace), different_task)
        self.assertEqual(self.backend.calls, calls)
        self.assertEqual((self.directory / "model-policy.json").read_bytes(),
                         evidence["policy"])
        self.assertEqual((self.directory / "workers.json").read_bytes(),
                         evidence["registry"])
        self.assertEqual(pool.path.read_bytes(), evidence["pool"])

    def test_released_pre_pointer_receipt_blocks_different_managed_task_before_core(self):
        self._assert_released_journal_blocks_different_task("pre-pointer")

    def test_released_helper_row_receipt_blocks_different_managed_task_before_core(self):
        self._assert_released_journal_blocks_different_task("helper-row")

    def test_initial_journal_recovers_policy_prepared_cut_before_receipt(self):
        report = self.directory / "policy-prepared-report.md"
        task = self.directory / "policy-prepared-task.txt"
        task.write_text(f"Required report: {report}\n")
        pool = policy.role_pool_for(self.directory)
        pool_type = type(pool)
        original_task_state = pool_type.task_state
        cut = {"armed": True}

        def fail_after_policy_prepared(instance, role, value):
            result = original_task_state(instance, role, value)
            if (role == "developer" and isinstance(value, dict)
                    and value.get("phase") == "prepared"
                    and value.get("intent") == "managed_initial" and cut["armed"]):
                cut["armed"] = False
                raise OSError("cut after policy prepared")
            return result

        with mock.patch.object(pool_type, "task_state", new=fail_after_policy_prepared):
            with self.assertRaisesRegex(ValueError, "retained original worker"):
                self.service.task("developer", "development", task)
        pending = copy.deepcopy(pool.read()["roles"]["developer"]["pending_task"])
        self.assertEqual(pending["phase"], "prepared")
        self.assertEqual(pending["intent"], "managed_initial")
        self.assertNotIn("fingerprint", pending)
        self.assertNotIn("terminal", pending)
        self.assertNotIn("delivery_journal_id", pending)
        self.assertNotIn("delivery", self.service.store.registry()["workers"][-1])
        report.write_text("worker completed before receipt attachment")
        before = len([call for call in self.backend.calls
                      if call[0] in {"send", "terminal.run"}])
        recovered = self.service.task("developer", "development", task)
        self.assertEqual(recovered["decision"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), before)
        self.assertEqual(self.service.store.registry()["workers"][-1]["delivery"]
                         ["native_capture"], "unknown")

    def test_initial_journal_recovers_policy_prepared_cut_after_receipt(self):
        report = self.directory / "post-receipt-report.md"
        task = self.directory / "post-receipt-task.txt"
        task.write_text(f"Required report: {report}\n")
        original_link = self.service._mark_delivery_journal_linked
        cut = {"armed": True}

        def fail_before_journal_link(role, journal_id):
            if cut["armed"]:
                cut["armed"] = False
                raise OSError("cut after registry receipt")
            return original_link(role, journal_id)

        with mock.patch.object(self.service, "_mark_delivery_journal_linked",
                               side_effect=fail_before_journal_link):
            with self.assertRaisesRegex(ValueError, "retained original worker"):
                self.service.task("developer", "development", task)
        pool = policy.role_pool_for(self.directory)
        pending = pool.read()["roles"]["developer"]["pending_task"]
        self.assertEqual(pending["phase"], "prepared")
        self.assertEqual(pending["intent"], "managed_initial")
        self.assertNotIn("delivery_journal_id", pending)
        journal = self.service.store.read()["roles"]["developer"]["delivery_journal"]
        self.assertEqual(journal["state"], "receipt_saved")
        self.assertEqual(self.service.store.registry()["workers"][-1]["delivery"],
                         journal["delivery"])
        report.write_text("worker completed after receipt attachment")
        before = len([call for call in self.backend.calls
                      if call[0] in {"send", "terminal.run"}])
        recovered = self.service.task("developer", "development", task)
        self.assertEqual(recovered["decision"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), before)
        self.assertEqual(self.service.store.read()["roles"]["developer"]
                         ["delivery_journal"]["state"], "linked")

    def test_initial_journal_rejects_changed_helper_pending_and_wrong_request(self):
        report = self.directory / "strict-cut-report.md"
        task = self.directory / "strict-cut-task.txt"
        task.write_text(f"Required report: {report}\n")
        worker_helper = policy.helper(self.backend)
        original_write = worker_helper._write_json
        registry_path = self.directory / "workers.json"
        failed = False

        def fail_record(path, value, *args, **kwargs):
            nonlocal failed
            if Path(path).name == registry_path.name and not failed:
                failed = True
                raise OSError("recording cut")
            return original_write(path, value, *args, **kwargs)

        worker_helper._write_json = fail_record
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            with self.assertRaisesRegex(ValueError, "retained original worker"):
                self.service.task("developer", "development", task)
        report.write_text("finished while attachment was interrupted")
        pool = policy.role_pool_for(self.directory)
        original_pending = copy.deepcopy(
            pool.read()["roles"]["developer"]["pending_task"])
        before = len([call for call in self.backend.calls
                      if call[0] in {"send", "terminal.run"}])
        for key, value in (
                ("run", "other-run"), ("attempt", 9),
                ("task_file", str(self.directory / "other-dispatch.txt")),
                ("operation_id", str(uuid.uuid4())),
                ("owner", "other-owner"), ("terminal", "t-other")):
            with self.subTest(key=key):
                changed = copy.deepcopy(original_pending)
                changed[key] = value
                pool.task_state("developer", changed)
                result = self.service.task("developer", "development", task)
                self.assertEqual(result["decision"], "verification_required")
                self.assertIn("pending tuple changed", result["reason"])
                self.assertEqual(pool.read()["roles"]["developer"]["pending_task"],
                                 changed)
                self.assertEqual(self.service.store.registry()["workers"], [])
                pool.task_state("developer", copy.deepcopy(original_pending))

        wrong = self.directory / "wrong-strict-cut-task.txt"
        wrong.write_text(f"Required report: {report}\nDifferent request body\n")
        rejected = self.service.task("developer", "development", wrong)
        self.assertEqual(rejected["decision"], "verification_required")
        self.assertIn("audited operator resolution", rejected["reason"])

        worker_helper._write_json = original_write
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            recovered = self.service.task("developer", "development", task)
        self.assertEqual(recovered["decision"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), before)
        saved = self.service.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(saved["native_capture"], "unknown")
        self.assertNotIn("native_thread_id", saved)
        self.assertNotIn("native_turn_id", saved)

    def test_initial_journal_recovers_frozen_reviewer_reports_after_prepared_cut(self):
        report = self.directory / "review-cut.md"
        scope = self.directory / "scope-cut.md"
        task = self.directory / "review-cut-task.txt"
        task.write_text(
            f"Required report: {report}\nRequired scope review: {scope}\n")
        worker_helper = policy.helper(self.backend)
        original_record = worker_helper.record_worker
        cut = True

        def fail_after_prepared(*args, **kwargs):
            nonlocal cut
            result = original_record(*args, **kwargs)
            if cut:
                cut = False
                raise OSError("prepared cut")
            return result

        worker_helper.record_worker = fail_after_prepared
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            with self.assertRaisesRegex(ValueError, "retained original worker"):
                self.service.task("reviewer", "review", task, fingerprint="candidate-x")
        report.write_text("review completed")
        scope.write_text("scope aligned")
        before = len([call for call in self.backend.calls
                      if call[0] in {"send", "terminal.run"}])
        worker_helper.record_worker = original_record
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            recovered = self.service.task(
                "reviewer", "review", task, fingerprint="candidate-x")
        self.assertEqual(recovered["decision"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls
                              if call[0] in {"send", "terminal.run"}]), before)
        saved = self.service.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(saved["managed"]["reports"],
                         [str(report.resolve()), str(scope.resolve())])
        self.assertEqual(saved["native_capture"], "unknown")

    def test_notify_collect_reject_unsupported_cli_options_before_backend(self):
        cases = (["notify", "--run-dir", str(self.directory), "--role", "developer",
                  "--attempt", "1", "--dispatch-id", "x", "--verdict", "done", "--accept"],
                 ["collect", "--run-dir", str(self.directory), "--role", "developer",
                  "--attempt", "1", "--dispatch-id", "x", "--verdict", "done"])
        with mock.patch.object(policy, "Backend") as backend:
            for argv in cases:
                with self.assertRaises(SystemExit):
                    policy.main(argv)
            backend.assert_not_called()

    def test_fifo_report_fails_without_blocking_pool(self):
        report, _, identity = self.admit()
        os.mkfifo(report)
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, "not regular"):
            self.completion.notify("developer", 1, identity["dispatch_id"], "blocked")
        self.assertLess(time.monotonic() - started, .5)

    def test_replaced_parent_symlink_cannot_redirect_report(self):
        nested = self.directory / "nested"
        nested.mkdir()
        report = nested / "report.md"
        task = self.directory / "nested-task.txt"
        task.write_text(f"Required report: {report}\n")
        result = self.service.task("developer", "development", task)
        row = self.service.store.registry()["workers"][-1]
        identity = completion.parse_footer(Path(row["task_file"]).read_text())
        original = self.directory / "original-nested"
        nested.rename(original)
        external = self.root / "external"
        external.mkdir()
        (external / "report.md").write_text("foreign")
        nested.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(result["decision"], "started")

    def test_dispatch_or_pending_mutation_cannot_redirect_reports(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        dispatch = Path(row["task_file"])
        dispatch.write_text(dispatch.read_text().replace(str(report.resolve()),
                                                        str(self.directory / "other.md")))
        with self.assertRaisesRegex(ValueError, "dispatch"):
            self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")

    def test_pending_metadata_substitution_is_rejected(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        pool = policy.role_pool_for(self.directory)
        pending = pool.read()["roles"]["developer"]["pending_task"]
        pending["managed"] = {**pending["managed"], "primary_report": str(self.directory / "other.md")}
        pool.task_state("developer", pending)
        with self.assertRaisesRegex(ValueError, "pending task"):
            self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")

    def test_collect_waits_for_native_and_core_then_accepts_exact_digests(self):
        report, row, identity = self.admit()
        report.write_text("business verdict: failed")
        waiting = self.completion.collect("developer", 1, identity["dispatch_id"])
        self.assertEqual(waiting["decision"], "wait")
        self.finish(row, report, "business verdict: failed")
        # Core counters are diagnostics only and need not equal the send receipt.
        row = self.service.store.registry()["workers"][-1]
        row["delivery"]["receipt"]["turn"] = 1
        registry = self.service.store.registry()
        registry["workers"][-1] = row
        (self.directory / "workers.json").write_text(json.dumps(registry))
        self.backend.terminals[row["terminal"]]["turn"] = 2
        inspected = self.completion.collect("developer", 1, identity["dispatch_id"])
        self.assertEqual(inspected["decision"], "ready")
        self.assertFalse(inspected["business_verdict_checked"])
        accepted = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[item["digest"] for item in inspected["reports"]])
        self.assertEqual(accepted["decision"], "accepted")
        self.assertEqual(self.service.store.registry()["workers"][-1]["disposition"], "reusable")

    def test_collect_rejects_newer_turn_and_digest_change(self):
        report, row, identity = self.admit()
        self.finish(row, report)
        inspected = self.completion.collect("developer", 1, identity["dispatch_id"])
        report.write_text("changed after inspection")
        rejected = self.completion.collect(
            "developer", 1, identity["dispatch_id"], accept=True,
            expected_digests=[item["digest"] for item in inspected["reports"]])
        self.assertEqual(rejected["decision"], "blocked")
        report.write_text("implemented")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": "later-turn", "status": "completed"}
        with self.assertRaisesRegex(ValueError, "differs"):
            self.completion.collect("developer", 1, identity["dispatch_id"])

    def test_completed_native_with_core_working_is_still_wait(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        result = self.completion.collect("developer", 1, identity["dispatch_id"])
        self.assertEqual(result["decision"], "wait")

    def test_core_blocker_precedes_native_wait_and_dirty_done_is_blocked(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        self.backend.terminals[row["terminal"]]["status"] = {"state": "blocked", "app": "traecli"}
        result = self.completion.collect("developer", 1, identity["dispatch_id"])
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("Core", result["reason"])
        self.finish(row, report)
        self.backend.terminals[row["terminal"]]["status"] = {
            "state": "done", "app": "traecli", "kind": "error"}
        result = self.completion.collect("developer", 1, identity["dispatch_id"])
        self.assertEqual(result["decision"], "blocked")

    def test_wrong_dispatch_and_preexisting_or_unsafe_reports_fail_closed(self):
        report, _, identity = self.admit()
        report.write_text("implemented")
        with self.assertRaisesRegex(ValueError, "dispatch identity"):
            self.completion.notify("developer", 1, "wrong", "done")
        other = self.directory / "existing.md"
        other.write_text("old")
        task = self.directory / "existing-task.txt"
        task.write_text(f"Required report: {other}\n")
        with self.assertRaisesRegex(ValueError, "already exists|fresh"):
            self.service.task("research", "research", task)

    def test_admission_rejects_parent_and_leaf_symlinks(self):
        external = self.root / "external-admission"
        external.mkdir()
        parent = self.directory / "linked-parent"
        parent.symlink_to(external, target_is_directory=True)
        task = self.directory / "parent-link-task.txt"
        task.write_text(f"Required report: {parent / 'report.md'}\n")
        with self.assertRaisesRegex(ValueError, "no-follow"):
            self.service.task("research", "research", task)
        leaf = self.directory / "leaf-link.md"
        leaf.symlink_to(self.directory / "missing-target.md")
        task.write_text(f"Required report: {leaf}\n")
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.service.task("research", "research", task)

    def test_v1_attempt_requires_explicit_transition_collection(self):
        report, row, identity = self.admit()
        report.write_text("implemented")
        registry = self.service.store.registry()
        registry["workers"][-1]["delivery"].pop("managed")
        (self.directory / "workers.json").write_text(json.dumps(registry))
        before = list(self.backend.calls)
        with self.assertRaisesRegex(ValueError, "transition collection"):
            self.completion.notify("developer", 1, identity["dispatch_id"], "implemented")
        self.assertEqual(before, self.backend.calls)

    def test_review_requires_both_fresh_outputs(self):
        report = self.directory / "reviewer.md"
        task = self.directory / "review-task.txt"
        task.write_text(f"Required report: {report}\n")
        with self.assertRaisesRegex(ValueError, "both report and scope review"):
            self.service.task("reviewer", "review", task, fingerprint="candidate")
        scope = self.directory / "scope-review.md"
        task.write_text(f"Required report: {report}\nRequired scope review: {scope}\n")
        result = self.service.task("reviewer", "review", task, fingerprint="candidate")
        self.assertEqual(result["decision"], "started")
        identity = completion.parse_footer(Path(self.service.store.registry()["workers"][-1]["task_file"]).read_text())
        self.assertEqual(identity["reports"], [str(report.resolve()), str(scope.resolve())])

    def test_nonobject_footer_and_public_reserved_marker_fail_before_side_effects(self):
        with self.assertRaisesRegex(ValueError, "identity"):
            completion.parse_footer(completion.MARKER + "[]")
        task = self.directory / "raw-marker.txt"
        task.write_text("reportless\n" + completion.MARKER + "{}\n")
        before = list(self.backend.calls)
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.service.task("developer", "development", task)
        self.assertEqual(before, self.backend.calls)

    def test_completion_has_no_reverse_policy_dependency(self):
        source = (ROOT / "scripts/agent_completion.py").read_text()
        self.assertNotIn("import agent_model_policy", source)

    def test_notify_collect_dry_run_rejected_before_backend_construction(self):
        for command in ("notify", "collect"):
            with self.subTest(command=command), mock.patch.object(
                    policy, "Backend", side_effect=AssertionError("backend accessed")):
                result = policy.main([command, "--run-dir", str(self.directory),
                                      "--role", "developer", "--attempt", "1",
                                      "--dispatch-id", "x", "--dry-run"])
            self.assertEqual(result, 2)

    def test_prepared_or_delivered_task_dry_run_has_no_mutation_or_send(self):
        _, _, _ = self.admit()
        task = self.directory / "task-developer.txt"
        registry = (self.directory / "workers.json").read_bytes()
        pool = policy.role_pool_for(self.directory)
        pool_bytes = pool.path.read_bytes()
        send_count = len([call for call in self.backend.calls if call[0] == "send"])
        result = self.service.task("developer", "development", task, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(registry, (self.directory / "workers.json").read_bytes())
        self.assertEqual(pool_bytes, pool.path.read_bytes())
        self.assertEqual(send_count, len([call for call in self.backend.calls if call[0] == "send"]))


if __name__ == "__main__":
    unittest.main()
