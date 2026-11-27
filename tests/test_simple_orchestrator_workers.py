from __future__ import annotations

import importlib.util
import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    REPO_ROOT
    / "skills"
    / "herdr-flow-simple-orchestrator"
    / "scripts"
    / "check-worker-singleton.py"
)
SPEC = importlib.util.spec_from_file_location("check_worker_singleton", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
worker_singleton = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker_singleton)


def terminal(
    address: str,
    stage: str,
    *,
    role: str | None = None,
    status: str = "idle",
    state: str = "live",
    parent: str = "t39",
    attempt: str | None = None,
) -> dict[str, object]:
    labels = {"flow": "herdr-simple", "run": "pj26a", "stage": stage}
    if role is not None:
        labels["role"] = role
    if attempt is not None:
        labels["attempt"] = attempt
    return {
        "address": address,
        "state": state,
        "parent": parent,
        "template": "review",
        "status": {"state": status, "app": "traecli"},
        "foreground": {"name": "traex", "argv": ["traex"]},
        "labels": labels,
    }


def concurrent_record(path, role, loaded, release, finished, results, action="record"):
    """Hold the first writer after its actual registry read."""
    item = terminal(role, "review" if role == "reviewer" else "test",
                    role=role, attempt="1")
    original_load = worker_singleton._load_registry

    def load(*args):
        registry = original_load(*args)
        loaded.set()
        if release is not None and not release.wait(5):
            raise RuntimeError("test writer was not released")
        return registry

    def hc(*args):
        if args == ("ls", "--all"):
            return {"terminals": [item]}
        return item

    try:
        with mock.patch.object(worker_singleton, "_hc", hc), mock.patch.object(
            worker_singleton, "_load_registry", load
        ):
            if action == "mark":
                worker_singleton.mark_worker(
                    Path(path), "pj26a", "t39", role, "finished"
                )
            else:
                worker_singleton.record_worker(
                    Path(path), "pj26a", "t39", role, role, 1, "candidate"
                )
        results.put("success")
    except Exception as error:
        results.put(str(error))
    finally:
        finished.set()


class WorkerSingletonTest(unittest.TestCase):
    def fake_hc(self, details: dict[str, dict[str, object]]):
        def invoke(*args: str):
            if args == ("ls", "--all"):
                return {
                    "terminals": [
                        {"address": address, "state": item["state"]}
                        for address, item in details.items()
                    ]
                }
            if args[0] == "get":
                return details[args[1]]
            raise AssertionError(args)

        return invoke

    def test_legacy_stage_labels_detect_scope_and_reviewer_duplicates(self) -> None:
        details = {
            "t3c": terminal("t3c", "scope-plan"),
            "t3h": terminal("t3h", "scope-plan-v2"),
            "t3m": terminal("t3m", "review"),
            "t3p": terminal("t3p", "review-v2", status="working"),
            "t3n": terminal("t3n", "test-v2"),
        }
        with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
            result = worker_singleton.check_role("pj26a", "t39", None)

        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["duplicates"]["scope"], ["t3c", "t3h"])
        self.assertEqual(result["duplicates"]["reviewer"], ["t3m", "t3p"])
        self.assertNotIn("tester", result["duplicates"])

    def test_role_check_reuses_idle_and_waits_for_working_worker(self) -> None:
        idle = {"t1": terminal("t1", "test-v2")}
        with mock.patch.object(worker_singleton, "_hc", self.fake_hc(idle)):
            result = worker_singleton.check_role("pj26a", "t39", "tester")
        self.assertEqual(result["decision"], "reuse")
        self.assertEqual(result["terminal"], "t1")

        working = {"t1": terminal("t1", "test-v2", status="working")}
        with mock.patch.object(worker_singleton, "_hc", self.fake_hc(working)):
            result = worker_singleton.check_role("pj26a", "t39", "tester")
        self.assertEqual(result["decision"], "wait")

    def test_new_role_label_must_agree_with_legacy_stage(self) -> None:
        details = {"t1": terminal("t1", "review-v2", role="tester")}
        with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
            result = worker_singleton.check_role("pj26a", "t39", "tester")
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("conflicts", result["errors"][0])

    def test_done_reuses_and_busy_waits(self) -> None:
        for status in ("done", "working", "busy", "unknown"):
            details = {"t1": terminal("t1", "test", status=status)}
            with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                result = worker_singleton.check_role("pj26a", "t39", "tester")
            self.assertEqual(result["decision"],
                             "reuse" if status == "done" else "wait")

    def test_legacy_repair_stages_and_explicit_role(self) -> None:
        for stage, role in (("review-r1", "reviewer"), ("test-r1", "tester"),
                            ("review-a0-1", "reviewer"), ("test-v2", "tester")):
            self.assertEqual(worker_singleton._role_from_stage(stage), role)
        self.assertIsNone(worker_singleton._role_from_stage("reviewOther"))
        self.assertEqual(worker_singleton._worker_role(
            terminal("t1", "custom", role="tester")), ("tester", None))
        self.assertIsNotNone(worker_singleton._worker_role(
            terminal("t1", "review-r1", role="tester"))[1])
        details = {"t1": terminal("t1", "review-r1"),
                   "t2": terminal("t2", "review-v2")}
        with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
            self.assertEqual(worker_singleton.check_role(
                "pj26a", "t39", "reviewer")["decision"], "blocked")

    def concurrent_updates(self, path, second_role="tester", action="record"):
        context = multiprocessing.get_context("spawn")
        first_loaded, second_loaded = context.Event(), context.Event()
        release, first_done, second_done = (context.Event() for _ in range(3))
        results = context.Queue()
        first = context.Process(target=concurrent_record, args=(
            str(path), "reviewer", first_loaded, release, first_done, results))
        second = context.Process(target=concurrent_record, args=(
            str(path), second_role, second_loaded, None, second_done, results, action))
        first.start()
        try:
            self.assertTrue(first_loaded.wait(5))
            second.start()
            # Without a transaction lock, the second writer commits while
            # the first holds an older snapshot, which then overwrites it.
            second_done.wait(1)
        finally:
            release.set()
            first.join(5)
            if second.pid is not None:
                second.join(5)
            for process in (first, second):
                if process.pid is not None and process.is_alive():
                    process.terminate()
                    process.join()
        self.assertEqual(first.exitcode, 0)
        self.assertEqual(second.exitcode, 0)
        return [results.get(timeout=2) for _ in range(2)]

    def test_concurrent_records_never_lose_successful_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            worker_singleton.init_registry(path, "pj26a", "t39")
            self.assertEqual(self.concurrent_updates(path),
                             ["success", "success"])
            registry = json.loads(path.read_text())
            self.assertEqual({entry["role"] for entry in registry["workers"]},
                             {"reviewer", "tester"})
            self.assertEqual(registry["revision"], 2)

    def test_same_role_concurrent_record_has_one_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            worker_singleton.init_registry(path, "pj26a", "t39")
            outcomes = self.concurrent_updates(path, second_role="reviewer")
            self.assertEqual(outcomes.count("success"), 1)
            self.assertTrue(any("attempt must be 2" in value for value in outcomes))
            self.assertEqual(len(json.loads(path.read_text())["workers"]), 1)

    def test_concurrent_mark_and_record_preserve_both_updates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            registry = worker_singleton.init_registry(path, "pj26a", "t39")
            registry.pop("revision")  # Legacy registry remains supported.
            registry["workers"] = [{"terminal": "tester", "role": "tester",
                                    "attempt": 1, "disposition": "active"}]
            path.write_text(json.dumps(registry))
            self.assertEqual(self.concurrent_updates(path, action="mark"),
                             ["success", "success"])
            entries = {item["role"]: item for item in json.loads(path.read_text())["workers"]}
            self.assertEqual(entries["tester"]["disposition"], "finished")
            self.assertEqual(entries["reviewer"]["disposition"], "active")

    def test_busy_reuse_registration_preserves_prior_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            registry = worker_singleton.init_registry(path, "pj26a", "t39")
            registry["workers"] = [{"terminal": "t1", "role": "tester",
                                    "attempt": 1, "disposition": "reusable"}]
            path.write_text(json.dumps(registry))
            before = path.read_bytes()
            for status in ("working", "blocked"):
                details = {"t1": terminal("t1", "test-r1", role="tester",
                                           attempt="2", status=status)}
                with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                    with self.assertRaisesRegex(RuntimeError, "requires a ready"):
                        worker_singleton.record_worker(path, "pj26a", "t39",
                                                       "tester", "t1", 2, "candidate")
                self.assertEqual(path.read_bytes(), before)

    def test_done_worker_is_registered_and_sent_without_idle_guard(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            registry = worker_singleton.init_registry(path, "pj26a", "t39")
            registry["workers"] = [{"terminal": "t1", "role": "tester",
                                    "attempt": 1, "disposition": "reusable"}]
            path.write_text(json.dumps(registry))
            task = Path(directory) / "task.txt"
            task.write_text("Full new task")
            details = {"t1": terminal("t1", "test-r1", role="tester",
                                      attempt="2", status="done")}
            calls = []
            fake = self.fake_hc(details)

            def hc(*args):
                calls.append(args)
                if args[0] == "send":
                    return {"started": True, "turn": 2, "status": "working"}
                return fake(*args)

            with mock.patch.object(worker_singleton, "_hc", hc):
                worker_singleton.record_worker(path, "pj26a", "t39",
                                               "tester", "t1", 2, "candidate")
                result = worker_singleton.send_worker(path, "pj26a", "t39",
                                                      "tester", "t1", 2, task)
                with self.assertRaisesRegex(RuntimeError, "already attempted"):
                    worker_singleton.send_worker(path, "pj26a", "t39",
                                                 "tester", "t1", 2, task)
            self.assertEqual(result["decision"], "sent")
            self.assertEqual([call for call in calls if call[0] == "send"],
                             [("send", "t1", "Full new task")])
            self.assertFalse(any(call[0] in {"kill", "run", "interrupt"} for call in calls))
            self.assertEqual(json.loads(path.read_text())["workers"][-1]
                             ["delivery"]["state"], "started")

    def test_send_waits_for_busy_worker_and_retains_admission(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            registry = worker_singleton.init_registry(path, "pj26a", "t39")
            registry["workers"] = [{"terminal": "t1", "role": "tester",
                                    "attempt": 1, "disposition": "active"}]
            path.write_text(json.dumps(registry))
            before = path.read_bytes()
            task = Path(directory) / "task.txt"
            task.write_text("Full new task")
            details = {"t1": terminal("t1", "test", role="tester",
                                      attempt="1", status="working")}
            with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                result = worker_singleton.send_worker(path, "pj26a", "t39",
                                                      "tester", "t1", 1, task)
            self.assertEqual(result["decision"], "wait")
            self.assertEqual(path.read_bytes(), before)

    def test_send_checks_idle_guard_unverified_done_and_last_snapshot(self) -> None:
        for scenario in ("idle", "other-app", "shell", "became-busy"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "workers.json"
                registry = worker_singleton.init_registry(path, "pj26a", "t39")
                registry["workers"] = [{"terminal": "t1", "role": "tester",
                                        "attempt": 1, "disposition": "active"}]
                path.write_text(json.dumps(registry))
                before = path.read_bytes()
                task = Path(directory) / "task.txt"
                task.write_text("Full new task")
                item = terminal("t1", "test", role="tester", attempt="1",
                                status="idle" if scenario == "idle" else "done")
                if scenario == "other-app":
                    item["status"]["app"] = "unknown"
                if scenario == "shell":
                    item["foreground"] = {"argv": ["bash"]}
                calls, gets = [], 0

                def hc(*args):
                    nonlocal gets
                    calls.append(args)
                    if args[0] == "ls":
                        return {"terminals": [item]}
                    if args[0] == "get":
                        gets += 1
                        if scenario == "became-busy" and gets == 2:
                            item["status"]["state"] = "working"
                        return item
                    if args[0] == "send":
                        return {"started": True, "turn": 2}
                    raise AssertionError(args)

                with mock.patch.object(worker_singleton, "_hc", hc):
                    result = worker_singleton.send_worker(path, "pj26a", "t39",
                                                          "tester", "t1", 1, task)
                sends = [call for call in calls if call[0] == "send"]
                if scenario == "idle":
                    self.assertEqual(sends, [("send", "--if", "idle", "t1", "Full new task")])
                    self.assertEqual(result["decision"], "sent")
                else:
                    self.assertEqual(sends, [])
                    self.assertEqual(result["decision"], "wait")
                    self.assertEqual(path.read_bytes(), before)

    def test_uncertain_send_retains_worker_and_prevents_duplicate_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            registry = worker_singleton.init_registry(path, "pj26a", "t39")
            registry["workers"] = [{"terminal": "t1", "role": "tester",
                                    "attempt": 1, "disposition": "active"}]
            path.write_text(json.dumps(registry))
            task = Path(directory) / "task.txt"
            task.write_text("Full new task")
            details = {"t1": terminal("t1", "test", role="tester",
                                      attempt="1", status="done")}
            fake = self.fake_hc(details)
            calls = []

            def hc(*args):
                calls.append(args)
                if args[0] == "send":
                    raise RuntimeError("connection lost after dispatch")
                return fake(*args)

            with mock.patch.object(worker_singleton, "_hc", hc):
                with self.assertRaisesRegex(RuntimeError, "connection lost"):
                    worker_singleton.send_worker(path, "pj26a", "t39",
                                                 "tester", "t1", 1, task)
                with self.assertRaisesRegex(RuntimeError, "already attempted"):
                    worker_singleton.send_worker(path, "pj26a", "t39",
                                                 "tester", "t1", 1, task)
            entry = json.loads(path.read_text())["workers"][0]
            self.assertEqual(entry["disposition"], "active")
            self.assertEqual(entry["delivery"]["state"], "unknown")
            self.assertEqual(sum(call[0] == "send" for call in calls), 1)
            self.assertFalse(any(call[0] in {"kill", "run", "interrupt"} for call in calls))

    def test_failed_replace_leaves_registry_intact_and_releases_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workers.json"
            worker_singleton.init_registry(path, "pj26a", "t39")
            before = path.read_bytes()
            details = {"t1": terminal("t1", "test", role="tester", attempt="1")}
            with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                with mock.patch.object(worker_singleton.os, "replace", side_effect=OSError("write failed")):
                    with self.assertRaisesRegex(OSError, "write failed"):
                        worker_singleton.record_worker(path, "pj26a", "t39",
                                                       "tester", "t1", 1, "candidate")
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse(list(path.parent.glob(".workers.json.*")))
                worker_singleton.record_worker(path, "pj26a", "t39",
                                               "tester", "t1", 1, "candidate")
            worker_singleton.mark_worker(path, "pj26a", "t39", "t1", "admission_failed")
            entry = json.loads(path.read_text())["workers"][0]
            self.assertEqual(entry["attempt"], 1)
            self.assertEqual(entry["disposition"], "admission_failed")

    def test_registry_records_and_reuses_one_terminal_across_attempts(self) -> None:
        details = {
            "t1": terminal(
                "t1", "test", role="tester", attempt="1", status="idle"
            )
        }
        with tempfile.TemporaryDirectory() as directory:
            registry_path = Path(directory) / "workers.json"
            worker_singleton.init_registry(registry_path, "pj26a", "t39")
            with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                first = worker_singleton.record_worker(
                    registry_path,
                    "pj26a",
                    "t39",
                    "tester",
                    "t1",
                    1,
                    "candidate-1",
                )
            self.assertEqual(first["disposition"], "active")

            worker_singleton.mark_worker(
                registry_path, "pj26a", "t39", "t1", "reusable"
            )
            details["t1"]["labels"]["stage"] = "test-v2"
            details["t1"]["labels"]["attempt"] = "2"
            with mock.patch.object(worker_singleton, "_hc", self.fake_hc(details)):
                second = worker_singleton.record_worker(
                    registry_path,
                    "pj26a",
                    "t39",
                    "tester",
                    "t1",
                    2,
                    "candidate-2",
                )

            registry = json.loads(registry_path.read_text(encoding="utf-8"))
            self.assertEqual(second["attempt"], 2)
            self.assertEqual(
                [item["disposition"] for item in registry["workers"]],
                ["reused", "active"],
            )
            self.assertEqual(registry_path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
