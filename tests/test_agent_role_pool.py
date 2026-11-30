import copy
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.test_agent_model_policy import FakeBackend, ROOT
import agent_completion as completion
import agent_model_policy as policy


class PoolFakeBackend(FakeBackend):
    def __init__(self):
        super().__init__()
        self.turns = {}
        self.turn_counter = 0

    def latest_turn(self, thread_id, timeout=20):
        self.calls.append(("thread/turns/list", thread_id))
        return self.turns.get(thread_id)

    def run(self, params, timeout=90):
        result = super().run(params, timeout=timeout)
        thread_id = result["foreground"]["thread"]
        self.turn_counter += 1
        self.turns[thread_id] = {"id": f"turn-{self.turn_counter}", "status": "inProgress"}
        return result

    def command(self, *args):
        result = super().command(*args)
        if args[0] == "send":
            terminal = self.terminals[args[-2]]
            thread_id = terminal["foreground"]["thread"]
            self.turn_counter += 1
            self.turns[thread_id] = {"id": f"turn-{self.turn_counter}", "status": "inProgress"}
        return result


class RolePoolTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.env = mock.patch.dict(policy.os.environ, {"OPCFLOW_ROLE_POOL_ROOT": str(self.root / "pools")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.thread = str(uuid.uuid4())
        self.backend = PoolFakeBackend()
        self.backend.terminals["t-parent"] = {"address": "t-parent", "state": "live",
            "foreground": {"argv": ["traex", "resume", self.thread], "thread": self.thread}}
        self.one = self.new_run("r1")
        self.two = self.new_run("r2")

    def new_run(self, name, thread=None, workspace=None):
        directory = self.root / name
        directory.mkdir()
        (directory / "coordinator.json").write_text(json.dumps({"address": "t-parent",
                                                               "thread_id": thread or self.thread}))
        (directory / "request.md").write_text("- workspace: " + str(workspace or self.workspace) + "\n")
        (directory / "workers.json").write_text(json.dumps({"schema_version": 1, "flow": "herdr-simple",
            "run": name, "coordinator": "t-parent", "revision": 0, "workers": []}))
        service = policy.Service(directory, self.backend)
        service.store.init(ROOT / "config/agent-model-policy.toml")
        return service

    def legacy_research(self, service, address="t-old", status="idle"):
        directory = service.store.directory
        run = service.store.registry()["run"]
        thread = str(uuid.uuid4())
        self.backend.terminals[address] = {"address": address, "state": "live", "created_ms": 10,
            "parent": "t-parent", "cwd": str(directory),
            "labels": {"flow": "herdr-simple", "run": run, "role": "research", "stage": "research", "attempt": "2"},
            "status": {"state": status, "app": "traecli"},
            "foreground": {"name": "traex", "thread": thread,
                           "argv": ["traex", "--session-id", thread]}}
        self.backend.threads[thread] = {"id": thread, "model": "GPT-6.2-Sol", "modelProvider": "trae",
                                      "status": {"type": "idle"}}
        registry = service.store.registry()
        registry["workers"].append({"role": "research", "terminal": address, "attempt": 2,
                                    "disposition": "reusable"})
        (directory / "workers.json").write_text(json.dumps(registry))
        (directory / "research.md").write_text("Previous collected research\n")
        return address, thread

    def task_file(self, service, name="research-1"):
        report = service.store.directory / (name + ".md")
        task = service.store.directory / ("task-" + name + ".txt")
        task.write_text("Stage: research\nFrozen request: " + str(service.store.directory / "request.md")
                        + "\nRequired report: " + str(report) + "\nRead the complete current request.\n")
        return task, report

    def make_real_helper_busy_after_dispatch(self, role):
        original = self.backend.command
        observed = {"gets": 0}

        def command(*args):
            if args[0] == "get":
                registry = self.one.store.registry()
                active = [item for item in registry["workers"]
                          if item.get("role") == role
                          and item.get("attempt") == 2
                          and item.get("disposition") == "active"]
                pool = policy.role_pool_for(self.one.store.directory)
                pending = pool.read()["roles"].get(role, {}).get("pending_task") or {}
                if active and pending.get("phase") == "dispatching":
                    observed["gets"] += 1
                    # The real pool scan reads the Coordinator and worker;
                    # send_worker then performs this final preclaim worker get.
                    if observed["gets"] == 3:
                        terminal = original(*args)
                        terminal["status"]["state"] = "working"
                        return terminal
            return original(*args)

        return command, observed

    def released_unknown_launch(self):
        task, _ = self.task_file(self.one, "retired-launch")
        original = self.backend.run
        def run(params, timeout=90):
            original(params, timeout)
            self.backend.terminals["t-retired"] = self.backend.terminals.pop("t-new")
            self.backend.terminals["t-retired"]["address"] = "t-retired"
            raise subprocess.TimeoutExpired("terminal.run", timeout)
        with mock.patch.object(self.backend, "run", side_effect=run):
            with self.assertRaisesRegex(ValueError, "initial delivery outcome unknown"):
                self.one.start("developer", "development", 1, "hs-r1-dev",
                               str(self.workspace), task)
        terminal = self.backend.terminals["t-retired"]
        terminal["state"] = "finished"
        pool = policy.role_pool_for(self.one.store.directory)
        with pool.guard():
            pool.release(self.one.store.directory, "developer", terminal, "explicit cleanup")
        return pool, terminal, task

    def test_released_unknown_launch_can_start_a_new_instance_without_state_rewrite(self):
        pool, terminal, task = self.released_unknown_launch()
        old_events = self.one.store.read()["events"]
        replacement_task, _ = self.task_file(self.one, "replacement-launch")
        result = self.one.task("developer", "repair-r1", replacement_task)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertEqual(result["terminal"], "t-new")
        self.assertEqual(self.backend.terminals["t-retired"], terminal)
        self.assertEqual(self.one.store.read()["events"][:len(old_events)], old_events)
        self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), 2)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_released_unknown_launch_rejects_conflicting_cleanup_evidence_before_writes(self):
        pool, terminal, task = self.released_unknown_launch()
        original_pool = pool.read()
        original_terminal = json.loads(json.dumps(terminal))
        original_state = (self.one.store.directory / "model-policy.json").read_bytes()
        replacement_task, _ = self.task_file(self.one, "replacement-rejected")
        cases = ["live", "current_run", "origin_run", "origin_directory", "current_directory",
                 "pending", "release_address", "operation", "workspace", "missing_release",
                 "extra_creation", "pool", "run", "evidence_dir", "parent"]
        for case in cases:
            with self.subTest(case=case):
                value = json.loads(json.dumps(original_pool))
                terminal.clear(); terminal.update(json.loads(json.dumps(original_terminal)))
                if case == "live": terminal["state"] = "live"
                elif case in {"current_run", "origin_run", "origin_directory", "current_directory"}:
                    value["roles"]["developer"][case] = "foreign"
                elif case == "pending": value["roles"]["developer"]["pending_task"] = {"foreign": True}
                elif case == "release_address":
                    value["events"][-1]["terminal"] = "t-parent"
                elif case == "missing_release": value["events"] = []
                elif case == "extra_creation": value["roles"]["developer"]["created_ms"] = 999
                elif case == "parent": terminal["parent"] = "foreign"
                else: terminal["labels"]["pool_operation" if case == "operation" else "workspace"] = "foreign"
                if case in {"pool", "run", "evidence_dir"}:
                    terminal["labels"] = json.loads(json.dumps(original_terminal["labels"]))
                    terminal["labels"][case] = "foreign"
                pool.write(value)
                before_pool = pool.path.read_bytes()
                calls = sum(call[0] == "terminal.run" for call in self.backend.calls)
                with self.assertRaises(ValueError):
                    self.one.start("developer", "repair-r1", 2, "hs-r1-dev2",
                                   str(self.workspace), task)
                self.assertEqual((self.one.store.directory / "model-policy.json").read_bytes(), original_state)
                self.assertEqual(pool.path.read_bytes(), before_pool)
                self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), calls)
                try:
                    result = self.one.task("developer", "repair-r1", replacement_task)
                except ValueError:
                    pass
                else:
                    self.assertIn(result["decision"], {"wait", "blocked", "verification_required"})
                self.assertEqual((self.one.store.directory / "model-policy.json").read_bytes(), original_state)
                self.assertEqual(pool.path.read_bytes(), before_pool)
                self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), calls)

    def test_start_cannot_create_second_research_in_another_run(self):
        self.legacy_research(self.one)
        task, _ = self.task_file(self.two)
        with self.assertRaisesRegex(ValueError, "retained"):
            self.two.start("research", "research", 1, "hs-r2-research", str(self.two.store.directory), task)
        self.assertFalse(any(call[0] == "terminal.run" for call in self.backend.calls))

    def test_cross_run_task_reuses_without_relabel_or_old_registry_changes(self):
        address, thread = self.legacy_research(self.one)
        before = (self.one.store.directory / "workers.json").read_bytes()
        labels = dict(self.backend.terminals[address]["labels"])
        task, _ = self.task_file(self.two)
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            result = self.two.task("research", "research", task)
        self.assertEqual(result["terminal"], address)
        self.assertEqual(result["decision"], "sent", result)
        self.assertEqual(self.backend.terminals[address]["labels"], labels)
        self.assertEqual((self.one.store.directory / "workers.json").read_bytes(), before)
        self.assertFalse(any(call[0] in {"terminal.run", "label", "kill"} for call in self.backend.calls))
        entry = self.two.store.registry()["workers"][-1]
        self.assertEqual(entry["attempt"], 1)
        self.assertEqual(entry["source_run"], "r1")
        self.assertTrue(Path(entry["handoff_file"]).exists())
        self.assertEqual(self.two.store.read()["roles"]["research"]["thread_id"], thread)

    def test_busy_research_waits_without_attempt_or_launch(self):
        self.legacy_research(self.one, status="working")
        task, _ = self.task_file(self.two)
        result = self.two.task("research", "research", task)
        self.assertEqual(result["decision"], "wait")
        self.assertEqual(self.two.store.registry()["workers"], [])
        self.assertFalse(any(call[0] in {"send", "terminal.run"} for call in self.backend.calls))

    def test_same_run_supplement_uses_attempt_two_and_fresh_report(self):
        address, _ = self.legacy_research(self.one)
        task, report = self.task_file(self.two)
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            first_result = self.two.task("research", "research", task)
            report.write_text("Collected first research")
            first = self.two.store.registry()["workers"][-1]
            native = first["delivery"]["native_thread_id"]
            self.backend.turns[native] = {"id": first["delivery"]["native_turn_id"],
                                          "status": "completed"}
            self.backend.terminals[address]["status"]["state"] = "done"
            collector = completion.CompletionService(
                self.two.store.directory, self.backend, self.two.store,
                policy.helper(self.backend), policy.role_pool_for(self.two.store.directory))
            inspected = collector.collect("research", first_result["attempt"],
                                          first_result["dispatch_id"])
            accepted = collector.collect(
                "research", first_result["attempt"], first_result["dispatch_id"],
                accept=True,
                expected_digests=[item["digest"] for item in inspected["reports"]])
            next_task, _ = self.task_file(self.two, "research-supplement-2")
            result = self.two.task("research", "research-supplement", next_task)
        self.assertEqual(inspected["decision"], "ready")
        self.assertEqual(accepted["decision"], "accepted")
        self.assertEqual(first_result["attempt"], 1)
        self.assertEqual(first_result["dispatch_id"], first["delivery"]["dispatch_id"])
        self.assertEqual(result["terminal"], address)
        self.assertEqual(result["attempt"], 2)
        self.assertEqual(result["dispatch_id"], result["delivery"]["dispatch_id"])
        entries = self.two.store.registry()["workers"]
        self.assertEqual([item["attempt"] for item in entries], [1, 2])
        self.assertEqual(entries[0]["disposition"], "reused")
        self.assertTrue(report.is_file())
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 2)

    def test_reuse_waits_once_for_delayed_native_turn_visibility(self):
        first_task, first_report = self.task_file(self.one, "first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        service = completion.CompletionService(self.one.store.directory, self.backend,
            self.one.store, policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = service.collect("research", 1, first["dispatch_id"])
        service.collect("research", 1, first["dispatch_id"], accept=True,
                        expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "delayed")
        original = self.backend.command
        def command(*args):
            if args[0] == "send":
                return FakeBackend.command(self.backend, *args)
            return original(*args)
        def wait(coordinator, timeout):
            self.backend.turn_counter += 1
            self.backend.turns[thread] = {"id": f"turn-{self.backend.turn_counter}",
                                          "status": "inProgress"}
            return {"ended": True, "status": "working"}
        with mock.patch.object(self.backend, "command", side_effect=command), \
             mock.patch.object(self.backend, "wait_startup", side_effect=wait) as waited, \
             mock.patch.object(policy, "Backend", return_value=self.backend):
            result = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(result["decision"], "sent", result)
        waited.assert_called_once()
        delivery = self.one.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(delivery["native_preflight"]["native_turn_id"],
                         row["delivery"]["native_turn_id"])
        self.assertEqual(delivery["native_capture"], "after_send")

    def test_managed_reuse_helper_busy_is_known_no_send_and_resumes_same_attempt(self):
        first_task, first_report = self.task_file(self.one, "busy-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        collector = completion.CompletionService(
            self.one.store.directory, self.backend, self.one.store,
            policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = collector.collect("research", 1, first["dispatch_id"])
        collector.collect("research", 1, first["dispatch_id"], accept=True,
                          expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "busy-second")
        command, observed = self.make_real_helper_busy_after_dispatch("research")
        with mock.patch.object(self.backend, "command", side_effect=command):
            waiting = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(waiting["decision"], "wait")
        self.assertEqual(observed["gets"], 3)
        self.assertEqual(waiting["attempt"], 2)
        admitted = self.one.store.registry()["workers"][-1]
        self.assertEqual(admitted["attempt"], 2)
        self.assertNotIn("delivery", admitted)
        pending = policy.role_pool_for(self.one.store.directory).read()["roles"]["research"]["pending_task"]
        self.assertEqual((pending["intent"], pending["phase"]), ("managed_reuse", "admitted"))
        resumed = self.one.task("research", "research-supplement", second_task)
        self.assertEqual((resumed["decision"], resumed["attempt"]), ("sent", 2))
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 1)

    def test_known_no_send_review_retry_requires_admitted_stage_and_fingerprint(self):
        first_report = self.one.store.directory / "review-first.md"
        first_scope = self.one.store.directory / "scope-first.md"
        first_task = self.one.store.directory / "review-first.txt"
        first_task.write_text(
            f"Required report: {first_report}\nRequired scope review: {first_scope}\n")
        first = self.one.task("reviewer", "review-v1", first_task, fingerprint="candidate-a")
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("clean")
        first_scope.write_text("aligned")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        collector = completion.CompletionService(
            self.one.store.directory, self.backend, self.one.store,
            policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = collector.collect("reviewer", 1, first["dispatch_id"])
        collector.collect("reviewer", 1, first["dispatch_id"], accept=True,
                          expected_digests=[item["digest"] for item in ready["reports"]])

        report = self.one.store.directory / "review-second.md"
        scope = self.one.store.directory / "scope-second.md"
        task = self.one.store.directory / "review-second.txt"
        task.write_text(f"Required report: {report}\nRequired scope review: {scope}\n")
        command, observed = self.make_real_helper_busy_after_dispatch("reviewer")
        with mock.patch.object(self.backend, "command", side_effect=command):
            waiting = self.one.task("reviewer", "review-v2", task,
                                    fingerprint="candidate-a")
        self.assertEqual((waiting["decision"], waiting["attempt"]), ("wait", 2))
        self.assertEqual(observed["gets"], 3)
        pool = policy.role_pool_for(self.one.store.directory)
        original_pending = copy.deepcopy(pool.read()["roles"]["reviewer"]["pending_task"])
        original_row = copy.deepcopy(self.one.store.registry()["workers"][-1])
        before_sends = len([call for call in self.backend.calls if call[0] == "send"])
        for stage, fingerprint in (("review-v2", None), ("review-v2", "candidate-b"),
                                   ("different-stage", "candidate-a")):
            with self.subTest(stage=stage, fingerprint=fingerprint):
                rejected = self.one.task("reviewer", stage, task, fingerprint=fingerprint)
                self.assertEqual(rejected["decision"], "verification_required")
                self.assertIn("stage or candidate fingerprint differs", rejected["reason"])
                self.assertEqual(pool.read()["roles"]["reviewer"]["pending_task"],
                                 original_pending)
                self.assertEqual(self.one.store.registry()["workers"][-1], original_row)
                self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]),
                                 before_sends)
        resumed = self.one.task("reviewer", "review-v2", task, fingerprint="candidate-a")
        self.assertEqual((resumed["decision"], resumed["attempt"]), ("sent", 2))
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]),
                         before_sends + 1)

    def test_reuse_positive_receipt_is_audited_after_attachment_cut_without_resend(self):
        first_task, first_report = self.task_file(self.one, "attach-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        collector = completion.CompletionService(
            self.one.store.directory, self.backend, self.one.store,
            policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = collector.collect("research", 1, first["dispatch_id"])
        collector.collect("research", 1, first["dispatch_id"], accept=True,
                          expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "attach-second")
        with mock.patch.object(self.one, "_set_delivery_admission",
                               side_effect=RuntimeError("cut after helper receipt")):
            with self.assertRaisesRegex(RuntimeError, "cut after helper receipt"):
                self.one.task("research", "research-supplement", second_task)
        split = self.one.store.registry()["workers"][-1]
        self.assertEqual(split["delivery"]["state"], "started")
        self.assertNotIn("managed", split["delivery"])
        result = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(result["decision"], "verification_required")
        linked = self.one.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(linked["native_capture"], "unknown")
        self.assertEqual(linked["task_digest"], linked["managed"]["task_digest"])
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 1)

    def test_reuse_post_link_pre_capture_cut_is_reconcilable_without_resend(self):
        first_task, first_report = self.task_file(self.one, "post-link-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        collector = completion.CompletionService(
            self.one.store.directory, self.backend, self.one.store,
            policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = collector.collect("research", 1, first["dispatch_id"])
        collector.collect("research", 1, first["dispatch_id"], accept=True,
                          expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "post-link-second")
        original_latest = self.backend.latest_turn
        reads = 0
        def fail_after_send(thread_id, timeout=20):
            nonlocal reads
            reads += 1
            if reads >= 2:
                raise subprocess.TimeoutExpired("native capture", timeout)
            return original_latest(thread_id, timeout)
        with mock.patch.object(self.backend, "latest_turn", side_effect=fail_after_send):
            result = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(result["decision"], "verification_required")
        delivery = self.one.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(delivery["native_capture"], "unknown")
        self.assertEqual(delivery["native_preflight"]["native_thread_id"], thread)
        self.assertEqual(delivery["managed"]["task_digest"], delivery["task_digest"])
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 1)

    def test_reuse_nested_model_gate_uses_one_absolute_deadline(self):
        first_task, first_report = self.task_file(self.one, "deadline-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        collector = completion.CompletionService(
            self.one.store.directory, self.backend, self.one.store,
            policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = collector.collect("research", 1, first["dispatch_id"])
        collector.collect("research", 1, first["dispatch_id"], accept=True,
                          expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "deadline-second")
        original_thread = self.backend.thread
        calls = 0
        observed_timeout = []
        def delayed(thread_id, timeout=20):
            nonlocal calls
            calls += 1
            if calls >= 4:
                observed_timeout.append(timeout)
                threading.Event().wait(timeout)
                raise subprocess.TimeoutExpired("thread/read", timeout)
            return original_thread(thread_id, timeout)
        started = time.monotonic()
        with mock.patch.object(self.backend, "thread", side_effect=delayed), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .08):
            result = self.one.task("research", "research-supplement", second_task)
        elapsed = time.monotonic() - started
        self.assertEqual(result["decision"], "verification_required")
        self.assertTrue(observed_timeout)
        self.assertLess(max(observed_timeout), .08)
        self.assertLess(elapsed, .4)
        self.assertFalse(any(call[0] in {"interrupt", "kill"} for call in self.backend.calls))
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 0)

    def test_reuse_wait_timeout_reserves_final_native_read_budget(self):
        first_task, first_report = self.task_file(self.one, "budget-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        service = completion.CompletionService(self.one.store.directory, self.backend,
            self.one.store, policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = service.collect("research", 1, first["dispatch_id"])
        service.collect("research", 1, first["dispatch_id"], accept=True,
                        expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "budget-second")
        def wait(coordinator, timeout):
            threading.Event().wait(timeout)
            self.backend.turn_counter += 1
            self.backend.turns[thread] = {"id": f"turn-{self.backend.turn_counter}",
                                          "status": "inProgress"}
            raise subprocess.TimeoutExpired("hc wait", timeout)
        started = time.monotonic()
        with mock.patch.object(self.backend, "wait_startup", side_effect=wait), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .2), \
             mock.patch.object(policy, "ADVISORY_WAIT_SECONDS", .03), \
             mock.patch.object(policy, "FINAL_NATIVE_READ_SECONDS", .1), \
             mock.patch.object(policy, "Backend", return_value=self.backend):
            result = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(result["decision"], "sent", result)
        self.assertLess(time.monotonic() - started, .18)
        self.assertEqual(self.one.store.registry()["workers"][-1]["delivery"]["native_capture"],
                         "after_send")

    def test_reuse_core_send_timeout_is_bounded_unknown_and_never_retried(self):
        first_task, first_report = self.task_file(self.one, "send-timeout-first")
        first = self.one.task("research", "research", first_task)
        row = self.one.store.registry()["workers"][-1]
        first_report.write_text("first report")
        thread = row["delivery"]["native_thread_id"]
        self.backend.turns[thread] = {"id": row["delivery"]["native_turn_id"],
                                      "status": "completed"}
        self.backend.terminals[row["terminal"]]["status"]["state"] = "done"
        service = completion.CompletionService(self.one.store.directory, self.backend,
            self.one.store, policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
        ready = service.collect("research", 1, first["dispatch_id"])
        service.collect("research", 1, first["dispatch_id"], accept=True,
                        expected_digests=[item["digest"] for item in ready["reports"]])
        second_task, _ = self.task_file(self.one, "send-timeout-second")
        original = self.backend.command
        bounded_sends = []
        def bounded(*args, timeout=90):
            if args[0] == "send":
                bounded_sends.append(args)
                threading.Event().wait(timeout)
                raise subprocess.TimeoutExpired("hc send", timeout)
            return original(*args)
        self.backend.command_timeout = bounded
        started = time.monotonic()
        with mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .08), \
             mock.patch.object(policy, "FINAL_NATIVE_READ_SECONDS", .02), \
             mock.patch.object(policy, "Backend", return_value=self.backend):
            result = self.one.task("research", "research-supplement", second_task)
            repeated = self.one.task("research", "research-supplement", second_task)
        self.assertEqual(result["decision"], "verification_required")
        self.assertEqual(repeated["decision"], "verification_required")
        self.assertLess(time.monotonic() - started, .2)
        delivery = self.one.store.registry()["workers"][-1]["delivery"]
        self.assertEqual(delivery["state"], "unknown")
        self.assertEqual(len(bounded_sends), 1)

    def test_managed_accept_handoff_returns_fresh_identity_and_rejects_stale_completion(self):
        first_task, first_report = self.task_file(self.one, "research-managed")
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            first_result = self.one.task("research", "research", first_task)
            first_row = self.one.store.registry()["workers"][-1]
            first_report.write_text("Collected managed research")
            native = first_row["delivery"]["native_thread_id"]
            self.backend.turns[native] = {"id": first_row["delivery"]["native_turn_id"],
                                          "status": "completed"}
            self.backend.terminals[first_row["terminal"]]["status"]["state"] = "done"
            old_completion = completion.CompletionService(
                self.one.store.directory, self.backend, self.one.store,
                policy.helper(self.backend), policy.role_pool_for(self.one.store.directory))
            inspected = old_completion.collect(
                "research", first_result["attempt"], first_result["dispatch_id"])
            accepted = old_completion.collect(
                "research", first_result["attempt"], first_result["dispatch_id"],
                accept=True,
                expected_digests=[item["digest"] for item in inspected["reports"]])
            launch_token = self.one.store.read()['roles']['research']['launch_token']
            self.backend.terminals[first_row['terminal']]['foreground']['argv'] = [
                'traex', '--session-id', launch_token]
            self.backend.launch_thread_identity = mock.Mock(return_value=native)
            second_task, _ = self.task_file(self.two, "research-after-handoff")
            second_result = self.two.task("research", "research", second_task)
        self.assertEqual(accepted["decision"], "accepted")
        self.assertEqual(second_result["terminal"], first_row["terminal"])
        self.assertEqual(self.two.store.read()['roles']['research']['launch_token'], launch_token)
        self.assertTrue(self.backend.launch_thread_identity.called)
        self.assertEqual(second_result["attempt"], 1)
        self.assertNotEqual(second_result["dispatch_id"], first_result["dispatch_id"])
        self.assertEqual(second_result["dispatch_id"], second_result["delivery"]["dispatch_id"])
        with self.assertRaisesRegex(ValueError, "current active attempt"):
            old_completion.collect("research", first_result["attempt"],
                                   first_result["dispatch_id"])

    def test_old_run_cannot_control_transferred_worker(self):
        address, _ = self.legacy_research(self.one)
        task, _ = self.task_file(self.two)
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            self.two.task("research", "research", task)
        with self.assertRaisesRegex(ValueError, "another run"):
            self.one.bind("research", address)
        with self.assertRaisesRegex(RuntimeError, "another run"):
            policy.helper(self.backend).mark_worker(self.one.store.directory / "workers.json", "r1", "t-parent", address, "reusable")

    def test_duplicate_research_blocks_without_choosing_winner(self):
        self.legacy_research(self.one)
        self.legacy_research(self.two, "t-second")
        task, _ = self.task_file(self.two)
        result = self.two.task("research", "research", task)
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(set(result["duplicates"]["research"]), {"t-old", "t-second"})
        self.assertFalse(any(call[0] in {"send", "terminal.run", "kill"} for call in self.backend.calls))

    def test_workspace_and_thread_have_separate_pools(self):
        address, _ = self.legacy_research(self.one)
        another_workspace = self.root / "workspace-two"
        another_workspace.mkdir()
        three = self.new_run("r3", workspace=another_workspace)
        task, _ = self.task_file(three)
        result = three.task("research", "research", task, dry_run=True)
        self.assertEqual(result["decision"], "launch")
        four = self.new_run("r4", thread=str(uuid.uuid4()))
        self.assertNotEqual(four.store.read()["role_pool"]["id"], self.one.store.read()["role_pool"]["id"])
        task, _ = self.task_file(four)
        with self.assertRaisesRegex(ValueError, "Coordinator thread"):
            four.task("research", "research", task, dry_run=True)
        new_thread = four.store.read()["role_pool"]["coordinator_thread"]
        self.backend.terminals["t-parent"]["foreground"] = {"argv": ["traecli", "resume", new_thread], "thread": new_thread}
        self.assertEqual(four.task("research", "research", task, dry_run=True)["decision"], "launch")
        self.assertIn(address, self.backend.terminals)

    def test_missing_source_report_waits_without_attempt(self):
        self.legacy_research(self.one)
        (self.one.store.directory / "research.md").unlink()
        task, _ = self.task_file(self.two)
        result = self.two.task("research", "research", task)
        self.assertEqual(result["decision"], "wait")
        self.assertIn("report", result["reason"])
        self.assertEqual(self.two.store.registry()["workers"], [])

    def test_model_failure_retains_worker_without_attempt_or_launch(self):
        self.legacy_research(self.one)
        task, _ = self.task_file(self.two)
        with mock.patch.object(self.backend, "thread", side_effect=RuntimeError("daemon unavailable")):
            result = self.two.task("research", "research", task)
        self.assertEqual(result["decision"], "model_required")
        self.assertEqual(self.two.store.registry()["workers"], [])
        self.assertFalse(any(call[0] in {"send", "terminal.run", "kill"} for call in self.backend.calls))

    def test_initial_unconfirmed_receipt_is_reserved_and_never_resent(self):
        task, report = self.task_file(self.two)
        original = self.backend.run
        def run(params, timeout=90):
            result = original(params)
            result["first_message"].pop("started")
            return result
        with mock.patch.object(self.backend, "run", side_effect=run), mock.patch.object(policy, "Backend", return_value=self.backend):
            result = self.two.task("research", "research", task)
            self.assertEqual(result["decision"], "verification_required")
            self.assertEqual(self.two.store.registry()["workers"][0]["delivery"]["state"], "unconfirmed")
            result = self.two.task("research", "research", task)
            self.assertEqual(result["decision"], "verification_required")
            self.backend.terminals["t-new"]["status"]["state"] = "idle"
            report.write_text("A report alone does not confirm delivery")
            with self.assertRaisesRegex(RuntimeError, "unknown delivery"):
                policy.helper(self.backend).mark_worker(self.two.store.directory / "workers.json", "r2", "t-parent", "t-new", "reusable")
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_unknown_launch_reservation_blocks_even_without_live_address(self):
        task, _ = self.task_file(self.two)
        with mock.patch.object(self.backend, "run", side_effect=RuntimeError("lost launch receipt")):
            with self.assertRaisesRegex(ValueError, "outcome unknown"):
                self.two.task("research", "research", task)
        result = self.one.task("research", "research", self.task_file(self.one)[0])
        self.assertEqual(result["decision"], "wait")
        self.assertEqual(self.one.store.registry()["workers"], [])

    def test_relative_or_existing_research_report_rejected(self):
        task, report = self.task_file(self.two)
        report.write_text("Existing report")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.two.task("research", "research", task)
        task.write_text("Required report: relative.md\n")
        with self.assertRaisesRegex(ValueError, "absolute"):
            self.two.task("research", "research", task)

    def test_release_dry_run_validates_finished_and_ownership(self):
        address, _ = self.legacy_research(self.one)
        self.two.pool_adopt("research")
        pool = policy.role_pool_for(self.two.store.directory)
        before = pool.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "finished"):
            pool.release(self.two.store.directory, "research", self.backend.terminals[address], "test", dry_run=True)
        self.backend.terminals[address]["state"] = "finished"
        pool.release(self.two.store.directory, "research", self.backend.terminals[address], "test", dry_run=True)
        self.assertEqual(before, pool.path.read_bytes())

    def test_concurrent_cross_run_admission_launches_only_one_role(self):
        task_one, _ = self.task_file(self.one)
        task_two, _ = self.task_file(self.two)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(service.task, "research", "research", task)
                       for service, task in ((self.one, task_one), (self.two, task_two))]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(sorted(result["decision"] for result in results), ["started", "wait"])
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)

    def test_old_model_binding_cannot_switch_after_handoff(self):
        address, _ = self.legacy_research(self.one)
        self.one.pool_adopt("research")
        task, _ = self.task_file(self.two)
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            self.two.task("research", "research", task)
        self.one.change("set", ["research"], {"model": "GLM-5.4"})
        result = self.one.apply_role("research")
        self.assertEqual(result["status"], "action_required")
        self.assertFalse(any(call[0] == "thread/settings/update" for call in self.backend.calls))

    def test_unknown_origin_is_not_hidden_by_other_registered_workspace(self):
        self.legacy_research(self.one)
        other = self.root / "other-workspace"
        other.mkdir()
        self.new_run("other-run", workspace=other)
        self.backend.terminals["t-old"]["labels"]["run"] = "missing-evidence"
        task, _ = self.task_file(self.two)
        result = self.two.task("research", "research", task)
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("unknown evidence", result["errors"][0])


if __name__ == "__main__":
    unittest.main()
