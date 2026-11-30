from __future__ import annotations

import copy
import json
import multiprocessing
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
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

    def thread_identity(self, terminal, timeout=5):
        return terminal["foreground"].get("thread")

    def thread(self, thread_id, timeout=20):
        self.calls.append(("thread/read", thread_id))
        return copy.deepcopy(self.threads[thread_id])

    def get_terminal(self, address, timeout=90):
        return self.command("get", address)

    def wait_startup(self, coordinator, timeout):
        return self.command("wait", "--children", "any", "--timeout", str(timeout), coordinator)

    def switch(self, thread_id, model):
        self.calls.append(("thread/settings/update", thread_id, model))
        self.threads[thread_id]["model"] = model
        if self.fail_switch:
            raise RuntimeError("connection lost after update")
        return {} if self.missing_receipt else {"threadSettings": {"model": model, "modelProvider": "trae"}}

    def run(self, params, timeout=90):
        self.calls.append(("terminal.run", copy.deepcopy(params)))
        address = "t-new"
        thread_id = params["env"]["OPCFLOW_AGENT_THREAD"]
        self.terminals[address] = {"address": address, "state": "live",
            "created_ms": 100,
            "parent": params["parent"], "labels": params["labels"], "template": params["argv"][0],
            "status": {"state": "working", "app": "traecli"},
            "foreground": {"name": "traex", "thread": thread_id}}
        self.threads[thread_id] = {"id": thread_id, "model": params["env"]["OPCFLOW_AGENT_MODEL"],
                                 "modelProvider": "trae", "status": {"type": "active"}}
        return {**self.terminals[address],
                "first_message": {"sent": True, "started": True, "turn": 1}}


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
            "created_ms": 42,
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

    def test_alias_binding_requires_unique_registered_launch_token(self):
        address, native = self.worker()
        token = '614761e1-e222-41e4-8bb9-a5595dd04ac8'
        terminal = self.backend.terminals[address]
        terminal['foreground']['argv'] = ['traex', '--session-id', token]
        self.backend.launch_thread_identity = mock.Mock(return_value=native)
        self.assertIsNone(self.service._thread_identity(terminal))
        self.backend.launch_thread_identity.assert_not_called()
        with self.service.store.transaction() as state:
            state['roles']['developer']['launch_token'] = token
        self.assertEqual(self.service._thread_identity(terminal), native)
        self.backend.launch_thread_identity.assert_called_once_with(terminal, token, 5, expected=native)
        with self.service.store.transaction() as state:
            state['roles']['reviewer']['launch_token'] = token
        self.assertIsNone(self.service._thread_identity(terminal))
        self.assertEqual(self.backend.launch_thread_identity.call_count, 1)

    def test_launch_binding_requires_physical_origin_and_rejects_conflicting_cache(self):
        origin = self.directory / "origin"
        origin.mkdir()
        native = str(uuid.uuid4())
        origin_token = str(uuid.uuid4())
        current_token = str(uuid.uuid4())
        terminal = {"address": "t-worker", "labels": {"role": "developer"}}
        origin_state = self.service.store.read()
        origin_state["roles"]["developer"].update(
            terminal="t-worker", thread_id=native, launch_token=origin_token)
        (origin / "model-policy.json").write_text(json.dumps(origin_state))
        with self.service.store.transaction() as state:
            state["roles"]["developer"].update(
                terminal="t-worker", thread_id=native, launch_token=current_token)
        pool = mock.Mock()
        pool.read.return_value = {"roles": {"developer": {"origin_directory": str(origin)}}}
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))
            with self.service.store.transaction() as state:
                state["roles"]["developer"]["launch_token"] = origin_token
            origin_state["roles"]["developer"].pop("launch_token")
            (origin / "model-policy.json").write_text(json.dumps(origin_state))
            self.assertIsNone(self.service._launch_binding(terminal))

    def test_launch_binding_requires_origin_and_legacy_operation_instance_join(self):
        native = str(uuid.uuid4())
        token = str(uuid.uuid4())
        operation = str(uuid.uuid4())
        terminal = {"address": "t-worker", "created_ms": 42,
                    "labels": {"role": "developer", "pool_operation": operation}}
        with self.service.store.transaction() as state:
            state["roles"]["developer"].update(
                terminal="t-worker", thread_id=native, operation_id=operation)
            state["events"].append({"action": "launching", "role": "developer",
                                    "id": "wrong-operation", "thread_id": token})
        pool = mock.Mock()
        pool.read.return_value = {"roles": {"developer": {
            "terminal": "t-worker", "created_ms": 42}}}
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))
        pool.read.return_value["roles"]["developer"]["origin_directory"] = str(self.directory)
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))
        state = self.service.store.read()
        state["events"][-1]["id"] = operation
        self.service.store.path.write_text(json.dumps(state))
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertEqual(self.service._launch_binding(terminal)["launch_token"], token)

        for bad in (None, True, "42", 41):
            pool.read.return_value["roles"]["developer"]["created_ms"] = bad
            with mock.patch.object(policy, "role_pool_for", return_value=pool):
                self.assertIsNone(self.service._launch_binding(terminal))
        pool.read.return_value["roles"]["developer"]["created_ms"] = 42
        terminal["labels"]["pool_operation"] = "different-live-operation"
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))
        terminal["labels"].pop("pool_operation")
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))
        terminal["labels"]["pool_operation"] = operation
        with self.service.store.transaction() as state:
            state["roles"]["developer"].pop("operation_id", None)
        with mock.patch.object(policy, "role_pool_for", return_value=pool):
            self.assertIsNone(self.service._launch_binding(terminal))

    def test_model_owner_uses_reobserved_coordinator_identity(self):
        address, _ = self.worker()
        coordinator_thread = str(uuid.uuid4())
        self.backend.terminals["t-parent"] = {
            "address": "t-parent", "state": "live",
            "foreground": {"argv": ["traex", "resume", coordinator_thread],
                           "thread": coordinator_thread}}
        pool = mock.Mock()
        pool.descriptor = {"coordinator_thread": coordinator_thread}
        pool.owns.return_value = True
        with mock.patch.object(policy, "role_pool_for", return_value=pool), \
             mock.patch.object(self.backend, "thread_identity", return_value=None) as identity:
            with self.assertRaisesRegex(ValueError, "Coordinator thread"):
                self.service.owned(self.service.store.read(), "developer", address)
        identity.assert_called_once_with(mock.ANY, 5)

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

    def test_first_bind_uses_native_identity_instead_of_launch_title_token(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        original = self.backend.run
        native = "actual-native-thread"
        def launch(params, timeout=90):
            result = original(params)
            token = params["env"]["OPCFLOW_AGENT_THREAD"]
            self.backend.threads[native] = {**self.backend.threads.pop(token), "id": native}
            self.backend.terminals["t-new"]["foreground"]["thread"] = native
            return result
        with mock.patch.object(self.backend, "run", side_effect=launch):
            result = self.service.start("developer", "development", 1, "hs-r1-dev", str(self.directory), task)
        self.assertEqual(result["binding"]["thread_id"], native)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertNotEqual(self.service.store.read()["roles"]["developer"]["launch_token"], native)
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)

    def test_slow_initial_delivery_leaves_a_fresh_native_settling_budget(self):
        task = self.directory / "cold-task.txt"
        task.write_text("Full phase task")
        original_run = self.backend.run
        original_identity = self.backend.thread_identity
        budgets = []
        def run(params, timeout=90):
            budgets.append(("delivery", timeout))
            if timeout <= .18:
                raise subprocess.TimeoutExpired("terminal.run", timeout)
            threading.Event().wait(.18)
            return original_run(params, timeout=timeout)
        def identity(terminal, timeout=5):
            budgets.append(("identity", timeout))
            return original_identity(terminal, timeout)
        with mock.patch.object(policy, "INITIAL_DELIVERY_SECONDS", .35), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .12), \
             mock.patch.object(self.backend, "run", side_effect=run), \
             mock.patch.object(self.backend, "thread_identity", side_effect=identity):
            result = self.service.start("developer", "development", 1, "hs-r1-dev",
                                        str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertGreater(budgets[0][1], .18)
        self.assertGreater(next(value for kind, value in budgets if kind == "identity"), .06)
        self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), 1)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))

    def test_replacement_launch_clears_finished_instance_binding_before_run(self):
        old_address, old_native = self.worker()
        self.backend.terminals[old_address]["state"] = "finished"
        self.registry["workers"][0]["disposition"] = "finished"
        self.write_registry()
        old_row = copy.deepcopy(self.registry["workers"][0])
        task = self.directory / "replacement-task.txt"
        task.write_text("Full replacement task")
        original_run = self.backend.run
        native = str(uuid.uuid4())
        def run(params, timeout=90):
            current = self.service.store.read()["roles"]["developer"]
            for key in ("terminal", "thread_id", "created_ms", "actual_model",
                        "verified_at", "fact_source"):
                self.assertIsNone(current[key], key)
            self.assertEqual(current["launch_token"], params["env"]["OPCFLOW_AGENT_THREAD"])
            result = original_run(params, timeout=timeout)
            token = params["env"]["OPCFLOW_AGENT_THREAD"]
            self.backend.threads[native] = {**self.backend.threads.pop(token), "id": native}
            self.backend.terminals["t-new"]["foreground"].update(
                thread=native, argv=["traex", "--session-id", token])
            return result
        def prove(terminal, token, timeout=5, expected=None):
            self.assertIsNone(expected)
            return native
        with mock.patch.object(self.backend, "run", side_effect=run), \
             mock.patch.object(self.backend, "launch_thread_identity", side_effect=prove,
                               create=True) as proof:
            result = self.service.start("developer", "repair-r1", 2, "hs-r1-dev2",
                                        str(self.directory), task)
        self.assertGreaterEqual(proof.call_count, 1)
        self.assertTrue(all(call.kwargs["expected"] is None for call in proof.call_args_list))
        self.assertEqual(result["binding"]["thread_id"], native)
        self.assertNotEqual(native, old_native)
        self.assertEqual(self.service.store.registry()["workers"][0], old_row)
        self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), 1)

    def test_low_level_start_treats_raw_legacy_marker_as_inert_text(self):
        task = self.directory / "task.txt"
        text = 'Full phase task\nOPCFLOW_MANAGED_COMPLETION_V1 []\n'
        task.write_text(text)
        result = self.service.start("developer", "development", 1, "hs-r1-dev",
                                    str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        params = next(call[1] for call in self.backend.calls if call[0] == "terminal.run")
        self.assertEqual(params["argv"], ["dev", text])

    def test_initial_first_message_evidence_is_preserved_when_not_started(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        original = self.backend.run
        def run(params, timeout=90):
            result = original(params)
            result["first_message"] = {"sent": True, "started": False, "turn": 1}
            return result
        with mock.patch.object(self.backend, "run", side_effect=run):
            result = self.service.start("developer", "development", 1, "hs-r1-dev",
                                        str(self.directory), task)
        self.assertFalse(result["native_bound"])
        delivery = self.service.store.registry()["workers"][0]["delivery"]
        self.assertEqual(delivery["state"], "unconfirmed")
        self.assertEqual(delivery["receipt"], {"sent": True, "started": False, "turn": 1})
        self.assertEqual(self.service.store.read()["roles"]["developer"]["terminal"], "t-new")

    def test_fresh_alias_launch_registers_address_before_native_nonce_proof(self):
        task = self.directory / "alias-task.txt"
        task.write_text("Full phase task")
        original_run = self.backend.run
        observed = []
        def run(params, timeout=90):
            result = original_run(params, timeout=timeout)
            token = params["env"]["OPCFLOW_AGENT_THREAD"]
            self.backend.terminals["t-new"]["foreground"]["argv"] = ["traex", "--session-id", token]
            return {**result, "foreground": self.backend.terminals["t-new"]["foreground"]}
        def prove(terminal, token, timeout=5, expected=None):
            binding = self.service.store.read()["roles"]["developer"]
            observed.append((binding["terminal"], binding["launch_token"], token, expected))
            return self.backend.terminals["t-new"]["foreground"]["thread"]
        with mock.patch.object(self.backend, "run", side_effect=run), \
             mock.patch.object(self.backend, "launch_thread_identity", side_effect=prove, create=True):
            result = self.service.start("developer", "development", 1, "hs-r1-dev",
                                        str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertEqual(observed[0][0], "t-new")
        self.assertEqual(observed[0][1], observed[0][2])

    def test_first_bind_waits_for_metadata_without_relaunch_or_business_resend(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        original_identity = self.backend.thread_identity
        original_command = self.backend.command
        calls = 0
        def identity(terminal, timeout=5):
            nonlocal calls
            calls += 1
            return None if calls == 1 else original_identity(terminal)
        def command(*args):
            if args[0] == "wait":
                self.backend.calls.append(args)
                return {"ended": False, "reason": "timeout"}
            return original_command(*args)
        with mock.patch.object(self.backend, "thread_identity", side_effect=identity), mock.patch.object(self.backend, "command", side_effect=command):
            result = self.service.start("developer", "development", 1, "hs-r1-dev", str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)
        self.assertFalse(any(call[0] == "send" for call in self.backend.calls))
        self.assertTrue(any(call[:3] == ("wait", "--children", "any") for call in self.backend.calls))

    def test_unavailable_startup_identity_retains_the_original_operation(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        def wait(coordinator, timeout):
            threading.Event().wait(timeout)
            return {"ended": False, "reason": "timeout"}
        started = time.monotonic()
        with mock.patch.object(self.backend, "thread_identity", return_value=None), \
             mock.patch.object(self.backend, "wait_startup", side_effect=wait), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .05):
            with self.assertRaisesRegex(ValueError, "retained"):
                self.service.start("developer", "development", 1, "hs-r1-dev", str(self.directory), task)
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, .04)
        self.assertLess(elapsed, .5)
        binding = self.service.store.read()["roles"]["developer"]
        self.assertEqual(binding["terminal"], "t-new")
        self.assertIsNone(binding["thread_id"])
        self.assertEqual(binding["status"], "verification_required")
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)

    def test_initial_binding_wait_uses_remaining_budget_for_its_terminal(self):
        task = self.directory / "settling-task.txt"
        task.write_text("Full phase task")
        original_identity = self.backend.thread_identity
        published = False
        waits = []
        def identity(terminal, timeout=5):
            return original_identity(terminal, timeout) if published else None
        def command(*args, timeout=90):
            nonlocal published
            if args[0] == "wait":
                waits.append((args, timeout))
                self.assertEqual(args[-1], "t-new")
                self.assertNotIn("--children", args)
                self.assertGreater(timeout, .06)
                threading.Event().wait(.06)
                published = True
                return {"ended": False, "reason": "timeout"}
            return self.backend.command(*args)
        self.backend.command_timeout = command
        started = time.monotonic()
        with mock.patch.object(self.backend, "thread_identity", side_effect=identity), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .18), \
             mock.patch.object(policy, "FINAL_NATIVE_READ_SECONDS", .02), \
             mock.patch.object(policy, "ADVISORY_WAIT_SECONDS", .005):
            result = self.service.start("developer", "development", 1, "hs-r1-dev",
                                        str(self.directory), task)
        self.assertEqual(result["binding"]["status"], "verified")
        self.assertEqual(len(waits), 1)
        self.assertGreaterEqual(time.monotonic() - started, .05)
        self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), 1)
        self.assertFalse(any(call[0] in {"send", "kill", "interrupt"} for call in self.backend.calls))

    def test_initial_scoped_wait_timeout_retains_the_confirmed_worker(self):
        task = self.directory / "unpublished-task.txt"
        task.write_text("Full phase task")
        waits = []
        def command(*args, timeout=90):
            if args[0] == "wait":
                waits.append(args)
                threading.Event().wait(timeout)
                raise subprocess.TimeoutExpired("hc wait", timeout)
            return self.backend.command(*args)
        self.backend.command_timeout = command
        started = time.monotonic()
        with mock.patch.object(self.backend, "thread_identity", return_value=None), \
             mock.patch.object(policy, "STARTUP_SETTLE_SECONDS", .10), \
             mock.patch.object(policy, "FINAL_NATIVE_READ_SECONDS", .02):
            with self.assertRaisesRegex(ValueError, "retained"):
                self.service.start("developer", "development", 1, "hs-r1-dev",
                                   str(self.directory), task)
        self.assertEqual(len(waits), 1)
        self.assertEqual(waits[0][-1], "t-new")
        self.assertLess(time.monotonic() - started, .5)
        binding = self.service.store.read()["roles"]["developer"]
        self.assertEqual(binding["terminal"], "t-new")
        self.assertEqual(binding["status"], "verification_required")
        self.assertEqual(sum(call[0] == "terminal.run" for call in self.backend.calls), 1)
        self.assertFalse(any(call[0] in {"send", "kill", "interrupt"} for call in self.backend.calls))

    def test_registration_timeout_retains_worker_without_interrupt_or_kill(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        worker_helper = policy.helper(self.backend)
        worker_helper.record_worker = mock.Mock(side_effect=subprocess.TimeoutExpired("record", .1))
        with mock.patch.object(policy, "helper", return_value=worker_helper):
            with self.assertRaisesRegex(ValueError, "retained"):
                self.service.start("developer", "development", 1, "hs-r1-dev",
                                   str(self.directory), task)
        binding = self.service.store.read()["roles"]["developer"]
        self.assertEqual(binding["terminal"], "t-new")
        self.assertEqual(binding["status"], "verification_required")
        self.assertFalse(any(call[0] in {"interrupt", "kill"} for call in self.backend.calls))

    def test_unrelated_startup_news_is_observed_once_without_spin(self):
        task = self.directory / "task.txt"
        task.write_text("Full phase task")
        with mock.patch.object(self.backend, "thread_identity", return_value=None), \
             mock.patch.object(self.backend, "wait_startup",
                               return_value={"ended": True, "reason": "message"}) as wait:
            with self.assertRaises(ValueError):
                self.service.start("developer", "development", 1, "hs-r1-dev",
                                   str(self.directory), task)
        wait.assert_called_once()
        self.assertEqual(len([call for call in self.backend.calls if call[0] == "terminal.run"]), 1)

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
