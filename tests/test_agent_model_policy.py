from __future__ import annotations

import copy
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import agent_model_policy as policy


class FakeBackend:
    def __init__(self):
        self.calls = []
        self.terminals = {}
        self.threads = {}
        self.fail_switch = False
        self.missing_receipt = False

    def catalog(self):
        return {"GLM-5.4", "DeepSeek-V4-Pro", "GPT-5.6-Sol", "GPT-6.2-Sol"}

    def command(self, *args):
        self.calls.append(args)
        if args[0] == "get":
            return copy.deepcopy(self.terminals[args[1]])
        if args[0] == "ls":
            return {"terminals": list(self.terminals.values())}
        if args[0] == "templates":
            return {"templates": [{"name": template, "command":
                f"zsh -ic 'exec opc-agent-model launch --role {role}'"}
                for template, role in policy.TEMPLATE_ROLES.items()]}
        if args[0] == "send":
            return {"started": True, "turn": 2}
        raise AssertionError(args)

    def thread_identity(self, terminal):
        return terminal["foreground"].get("thread")

    def thread(self, thread_id):
        self.calls.append(("thread/read", thread_id))
        return copy.deepcopy(self.threads[thread_id])

    def switch(self, thread_id, model):
        self.calls.append(("thread/settings/update", thread_id, model))
        self.threads[thread_id]["model"] = model
        if self.fail_switch:
            raise RuntimeError("connection lost after update")
        return {} if self.missing_receipt else {"threadSettings": {"model": model, "modelProvider": "trae"}}

    def run(self, params):
        self.calls.append(("terminal.run", copy.deepcopy(params)))
        address = "t-new"
        thread_id = params["env"]["OPCFLOW_AGENT_THREAD"]
        self.terminals[address] = {"address": address, "state": "live",
            "parent": params["parent"], "labels": params["labels"], "template": params["argv"][0],
            "status": {"state": "working", "app": "traecli"},
            "foreground": {"name": "traex", "thread": thread_id}}
        self.threads[thread_id] = {"id": thread_id, "model": params["env"]["OPCFLOW_AGENT_MODEL"],
                                 "modelProvider": "trae", "status": {"type": "active"}}
        return {**self.terminals[address], "first_message": {"sent": True, "started": True}}


def parallel_set(directory, role, result):
    try:
        policy.Service(directory, FakeBackend()).change("set", [role], {"model": "DeepSeek-V4-Pro"})
        result.put("success")
    except Exception as error:
        result.put(str(error))


class ModelPolicyTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.source = self.directory / "policy.toml"
        self.source.write_text((ROOT / "config/agent-model-policy.toml").read_text())
        self.registry = {"schema_version": 1, "flow": "herdr-simple", "run": "r1",
                         "coordinator": "t-parent", "workers": []}
        self.write_registry()
        self.backend = FakeBackend()
        self.service = policy.Service(self.directory, self.backend)
        self.service.store.init(self.source)

    def write_registry(self):
        (self.directory / "workers.json").write_text(json.dumps(self.registry))

    def worker(self, role="developer", state="done"):
        address = "t-" + role
        thread_id = "thread-" + role
        model = policy.resolve(self.service.store.read(), role)["model"]
        self.backend.terminals[address] = {"address": address, "state": "live", "parent": "t-parent",
            "labels": {"flow": "herdr-simple", "run": "r1", "role": role, "attempt": "1", "stage": "development"},
            "status": {"state": state, "app": "traecli"},
            "foreground": {"name": "traex", "thread": thread_id}}
        self.backend.threads[thread_id] = {"id": thread_id, "model": model,
            "modelProvider": "trae", "status": {"type": "idle"}}
        self.registry["workers"].append({"role": role, "terminal": address, "attempt": 1,
                                         "disposition": "reusable"})
        self.write_registry()
        self.service.bind(role, address)
        return address, thread_id

    def test_priority_and_uniform_override_are_explicit(self):
        self.service.change("set", ["developer"], {"model": "DeepSeek-V4-Pro"})
        self.service.change("set", selected={"model": "GLM-5.4"})
        state = self.service.store.read()
        self.assertEqual(policy.resolve(state, "developer")["model"], "DeepSeek-V4-Pro")
        self.assertEqual(policy.resolve(state, "reviewer")["source"], "run.all")
        self.service.change("set", selected={"model": "GLM-5.4"}, clear=True)
        self.assertTrue(all(item["model"] == "GLM-5.4" for item in self.service.show()["roles"].values()))

    def test_restore_uses_snapshot_until_explicit_reload(self):
        self.source.write_text(self.source.read_text().replace('model = "GLM-5.4"', 'model = "DeepSeek-V4-Pro"')
                               .replace('fallback = ["DeepSeek-V4-Pro"]', 'fallback = ["GLM-5.4"]'))
        self.service.change("set", selected={"model": "GPT-5.6-Sol"}, clear=True)
        self.service.change("restore")
        self.assertEqual(policy.resolve(self.service.store.read(), "tester")["model"], "GLM-5.4")
        self.service.change("reload")
        self.assertEqual(policy.resolve(self.service.store.read(), "tester")["model"], "DeepSeek-V4-Pro")

    def test_policy_validation_rejects_unknown_and_duplicate_fields(self):
        original = policy.load_policy(self.source)
        for change in (lambda x: x.update(extra=1),
                       lambda x: x["roles"].update(typo={"strategy": "balanced"}),
                       lambda x: x["strategies"]["balanced"].update(fallback=["GLM-5.4"]),
                       lambda x: x["defaults"].update(fallback_mode="automatic")):
            value = copy.deepcopy(original)
            change(value)
            with self.assertRaises(ValueError):
                policy.validate_policy(value)

    def test_unavailable_model_leaves_state_unchanged(self):
        before = self.service.store.path.read_bytes()
        with self.assertRaises(ValueError):
            self.service.change("set", ["developer"], {"model": "Not-Available"})
        self.assertEqual(before, self.service.store.path.read_bytes())

    def test_dry_run_has_no_writes(self):
        before = {p.name: p.read_bytes() for p in self.directory.iterdir() if p.is_file()}
        self.service.change("set", selected={"model": "GLM-5.4"}, dry_run=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir() if p.is_file()})

    def test_manual_next_exhausts_without_automatic_retry(self):
        self.service.next_model("developer")
        self.assertEqual(policy.resolve(self.service.store.read(), "developer")["model"], "DeepSeek-V4-Pro")
        self.service.next_model("developer")
        self.assertEqual(policy.resolve(self.service.store.read(), "developer")["model"], "GLM-5.4")
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.service.next_model("developer")
        self.assertEqual(self.backend.calls, [])

    def test_done_switch_keeps_thread_terminal_attempt_and_business_state(self):
        address, thread_id = self.worker()
        before = (self.directory / "workers.json").read_bytes()
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        result = self.service.apply(["developer"])["developer"]
        self.assertEqual(result["status"], "verified")
        self.assertEqual(self.backend.threads[thread_id]["model"], "GLM-5.4")
        self.assertEqual(before, (self.directory / "workers.json").read_bytes())
        self.assertEqual(self.service.store.read()["roles"]["developer"]["terminal"], address)
        self.assertFalse(any(call[0] in {"send", "run", "kill", "interrupt"} for call in self.backend.calls))

    def test_busy_pending_then_apply_at_done_boundary(self):
        address, _ = self.worker(state="working")
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "pending")
        self.assertFalse(any(call[0] == "thread/settings/update" for call in self.backend.calls))
        self.backend.terminals[address]["status"]["state"] = "done"
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "verified")

    def test_daemon_active_thread_is_pending_even_with_stale_core_done(self):
        _, thread_id = self.worker(state="done")
        self.backend.threads[thread_id]["status"] = {"type": "active", "activeFlags": []}
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "pending")
        self.assertFalse(any(call[0] == "thread/settings/update" for call in self.backend.calls))

    def test_core_busy_marks_pending_without_waiting_for_daemon_model_read(self):
        self.worker(state="working")
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        with mock.patch.object(self.backend, "thread", side_effect=RuntimeError("daemon delayed")) as read:
            self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "pending")
            read.assert_not_called()

    def test_structured_blocked_switch_does_not_type_into_dialog(self):
        self.worker(state="blocked")
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "verified")
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_unknown_update_is_reconciled_without_second_switch(self):
        self.worker()
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        self.backend.fail_switch = True
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "action_required")
        self.assertEqual(self.service.store.read()["roles"]["developer"]["status"], "verification_required")
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "verified")
        self.assertEqual(sum(call[0] == "thread/settings/update" for call in self.backend.calls), 1)

    def test_older_server_empty_receipt_requires_followup_read(self):
        self.worker()
        self.backend.missing_receipt = True
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "verification_required")
        self.assertEqual(self.service.apply(["developer"])["developer"]["status"], "verified")

    def test_model_gate_rejects_external_model_drift(self):
        address, thread_id = self.worker()
        policy.assert_model_ready(self.directory, "developer", address, self.backend)
        self.backend.threads[thread_id]["model"] = "GLM-5.4"
        with self.assertRaisesRegex(ValueError, "actual session model"):
            policy.assert_model_ready(self.directory, "developer", address, self.backend)

    def test_model_gate_rejects_pending_and_wrong_parent(self):
        address, _ = self.worker()
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        with self.assertRaises(ValueError):
            policy.assert_model_ready(self.directory, "developer", address, self.backend)
        self.backend.terminals[address]["parent"] = "t-wrong"
        with self.assertRaises(ValueError):
            self.service.bind("developer", address)

    def test_business_send_is_blocked_until_model_application_is_verified(self):
        address, _ = self.worker()
        self.registry["workers"][0]["disposition"] = "active"
        self.write_registry()
        task = self.directory / "task.txt"
        task.write_text("One complete task")
        self.service.change("set", ["developer"], {"model": "GLM-5.4"})
        worker_helper = policy.helper(self.backend)
        with mock.patch.object(policy, "Backend", return_value=self.backend):
            with self.assertRaisesRegex(RuntimeError, "not verified"):
                worker_helper.send_worker(self.directory / "workers.json", "r1", "t-parent",
                                          "developer", address, 1, task)
            self.assertFalse(any(call[0] == "send" for call in self.backend.calls))
            self.service.apply(["developer"])
            result = worker_helper.send_worker(self.directory / "workers.json", "r1", "t-parent",
                                               "developer", address, 1, task)
            self.assertEqual(result["decision"], "sent")

    def test_no_loaded_thread_is_not_verified_from_persisted_model(self):
        address, thread_id = self.worker()
        self.backend.threads[thread_id]["status"] = {"type": "notLoaded"}
        with self.assertRaisesRegex(ValueError, "loaded thread"):
            self.service.bind("developer", address)

    def test_partial_application_retains_each_role_result(self):
        self.worker("developer", "working")
        self.worker("reviewer", "done")
        self.service.change("set", selected={"model": "GLM-5.4"}, clear=True)
        result = self.service.apply(["developer", "reviewer"])
        self.assertEqual(result["developer"]["status"], "pending")
        self.assertEqual(result["reviewer"]["status"], "verified")
        self.assertEqual(self.service.apply([]), {})

    def test_parallel_state_updates_preserve_both_successes(self):
        context = multiprocessing.get_context("spawn")
        results = context.Queue()
        processes = [context.Process(target=parallel_set, args=(str(self.directory), role, results))
                     for role in ("developer", "reviewer")]
        for process in processes:
            process.start()
        for process in processes:
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("state writer did not finish")
            self.assertEqual(process.exitcode, 0)
        self.assertEqual([results.get(timeout=2) for _ in processes], ["success", "success"])
        self.assertEqual(set(self.service.store.read()["overrides"]["roles"]), {"developer", "reviewer"})

    def test_saved_default_preserves_symlink_and_other_roles(self):
        link = self.directory / "deployed.toml"
        link.symlink_to(self.source)
        policy.save_default(link, ["developer"], {"model": "GLM-5.4"})
        self.assertTrue(link.is_symlink())
        saved = policy.load_policy(link)
        self.assertEqual(saved["roles"]["developer"], {"model": "GLM-5.4"})
        self.assertEqual(saved["roles"]["reviewer"], {"strategy": "quality"})

    def test_start_passes_model_env_and_keeps_template_first_task(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        result = self.service.start("developer", "development", 1, "hs-r1-dev", str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        params = next(call[1] for call in self.backend.calls if call[0] == "terminal.run")
        self.assertEqual(params["argv"], ["dev", "Full phase task"])
        self.assertEqual(params["parent"], "t-parent")
        self.assertEqual(params["env"]["OPCFLOW_AGENT_MODEL"], "GPT-5.6-Sol")
        self.assertNotIn("HC_TERMINAL_ID", params["env"])
        self.assertEqual(json.loads((self.directory / "workers.json").read_text())["workers"][0]["attempt"], 1)
        with self.assertRaises(ValueError):
            self.service.start("developer", "repair-r1", 2, "hs-r1-dev2", str(self.directory), task)

    def test_launcher_uses_validated_argv_without_shell_or_permission_flags(self):
        with mock.patch.object(policy, "Backend", return_value=self.backend), mock.patch.dict(
            policy.os.environ, {"OPCFLOW_AGENT_ROLE": "developer", "OPCFLOW_AGENT_MODEL": "GLM-5.4"}
        ), mock.patch.object(policy.os, "execvp", side_effect=SystemExit(0)) as execute:
            with self.assertRaises(SystemExit):
                policy.main(["launch", "--role", "developer"])
            self.assertEqual(execute.call_args.args, ("traex", ["traex", "--model", "GLM-5.4"]))

    def test_launcher_explicit_model_overrides_inherited_selection(self):
        with mock.patch.object(policy, "Backend", return_value=self.backend), mock.patch.dict(
            policy.os.environ, {"OPCFLOW_AGENT_ROLE": "developer", "OPCFLOW_AGENT_MODEL": "GLM-5.4"}
        ), mock.patch.object(policy.os, "execvp", side_effect=SystemExit(0)) as execute:
            with self.assertRaises(SystemExit):
                policy.main(["launch", "--role", "developer", "--model", "DeepSeek-V4-Pro"])
            self.assertEqual(execute.call_args.args, ("traex", ["traex", "--model", "DeepSeek-V4-Pro"]))


if __name__ == "__main__":
    unittest.main()
