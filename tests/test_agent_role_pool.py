import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.test_agent_model_policy import FakeBackend, ROOT
import agent_model_policy as policy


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
        self.backend = FakeBackend()
        self.backend.terminals["t-parent"] = {"address": "t-parent", "state": "live",
            "foreground": {"argv": ["traex", "--session-id", self.thread], "thread": self.thread}}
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
        self.assertEqual(result["decision"], "sent")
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
            self.two.task("research", "research", task)
            report.write_text("Collected first research")
            workers = policy.helper(self.backend)
            workers.mark_worker(self.two.store.directory / "workers.json", "r2", "t-parent", address, "reusable")
            next_task, _ = self.task_file(self.two, "research-supplement-2")
            result = self.two.task("research", "research-supplement", next_task)
        self.assertEqual(result["terminal"], address)
        entries = self.two.store.registry()["workers"]
        self.assertEqual([item["attempt"] for item in entries], [1, 2])
        self.assertEqual(entries[0]["disposition"], "reused")
        self.assertTrue(report.is_file())
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "send"]), 2)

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
        def run(params):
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
            with self.assertRaisesRegex(RuntimeError, "lost launch"):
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
