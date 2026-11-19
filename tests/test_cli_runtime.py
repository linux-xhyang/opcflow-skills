from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from herdr_flow.cli import main
from herdr_flow.control import consume_control
from herdr_flow.run_store import RunStore


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"


class RuntimeCliTest(unittest.TestCase):
    def test_start_with_bundled_configuration_requires_runtime_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "start",
                    "bug-fix",
                    "--project",
                    "spatial-runtime",
                    "--cwd",
                    str(workspace),
                    "--description",
                    "fix exact bug",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 10)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.foreground-event@1",
                    "event": "not_ready",
                    "reason_code": "runtime_context_required",
                },
            )
            self.assertFalse((root / "state" / "herdr-flow" / "runs").exists())

    def test_status_json_reports_durable_state_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            created = store.create(
                "r_status",
                request={"workflow": "bug-fix@1.0.0"},
                run_context={"project": "spatial-runtime"},
            )
            run_root = store.root / "r_status"
            before = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "status",
                    "r_status",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.status@1",
                    "run_id": "r_status",
                    "mode": "ready",
                    "problems": [],
                    "state_seq": 1,
                    "state_digest": str(created.snapshot.state_digest),
                    "owner_epoch": 0,
                    "phase": "admitted",
                    "active_stages": [],
                    "desired_action": None,
                    "result": None,
                    "freshness": {
                        "filesystem": "durable",
                        "state_cache": "fresh",
                        "live": "not_requested",
                    },
                },
            )
            after = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }
            self.assertEqual(after, before)

    def test_status_json_reports_corrupt_run_without_mutating_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_corrupt", request={}, run_context={})
            run_root = store.root / "r_corrupt"
            journal = next((run_root / "journal").glob("*.json"))
            journal.write_bytes(b"{broken-json")
            before = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "status",
                    "r_corrupt",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.status@1")
            self.assertEqual(payload["run_id"], "r_corrupt")
            self.assertEqual(payload["mode"], "inspection_only")
            self.assertEqual(payload["state_seq"], None)
            self.assertEqual(
                [problem["code"] for problem in payload["problems"]],
                ["record_malformed"],
            )
            after = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }
            self.assertEqual(after, before)

    def test_status_live_keeps_durable_state_when_overlay_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_status_live", request={}, run_context={})

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "status",
                    "r_status_live",
                    "--live",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["phase"], "admitted")
            self.assertEqual(payload["freshness"]["live"], "unavailable")
            self.assertEqual(payload["live_overlay"], None)

    def test_inspect_json_can_render_verified_journal_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            created = store.create(
                "r_inspect",
                request={"workflow": "bug-fix@1.0.0"},
                run_context={"project": "spatial-runtime"},
            )
            run_root = store.root / "r_inspect"
            before = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "inspect",
                    "r_inspect",
                    "--journal",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.inspect@1")
            self.assertEqual(payload["run_id"], "r_inspect")
            self.assertEqual(payload["mode"], "ready")
            self.assertEqual(payload["problems"], [])
            self.assertEqual(payload["state"], created.snapshot.to_record())
            self.assertEqual(len(payload["journal"]), 1)
            self.assertEqual(payload["journal"][0]["event_type"], "run_admitted")
            after = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }
            self.assertEqual(after, before)

    def test_inspect_filters_one_stage_attempt_and_operation_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_inspect_filter", request={}, run_context={})
            with store.mutate("r_inspect_filter") as owner:
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "test"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "inspect",
                    "r_inspect_filter",
                    "--stage",
                    "test",
                    "--attempt",
                    "1",
                    "--operations",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["attempt"]["key"], "test/1")
            self.assertEqual(
                payload["attempt"]["record"]["reference"]["path"],
                "stages/test/attempts/1/attempt.json",
            )
            self.assertEqual(
                payload["attempt"]["record"]["record"]["attempt"]["role"],
                "test",
            )
            self.assertEqual(payload["operations"], {})

    def test_inspect_artifact_selects_by_artifact_type(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_artifact_type", request={}, run_context={})
            with store.mutate("r_artifact_type") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {"role": "analyzer"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                candidate = owner.record_candidate(
                    "analysis",
                    1,
                    "candidate_1",
                    {"artifact_type": "analysis", "payload": {"ok": True}},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.accept_artifact(
                    candidate,
                    "analysis.json",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "tester"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                other_candidate = owner.record_candidate(
                    "test",
                    1,
                    "candidate_2",
                    {"artifact_type": "analysis", "payload": {"ok": True}},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.accept_artifact(
                    other_candidate,
                    "other-analysis.json",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "inspect",
                    "r_artifact_type",
                    "--stage",
                    "analysis",
                    "--artifact",
                    "analysis",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            artifact = json.loads(result.stdout)["artifact"]
            self.assertEqual(artifact["type"], "analysis")
            self.assertEqual(list(artifact["matches"]), ["analysis/1/analysis.json"])
            self.assertEqual(
                artifact["matches"]["analysis/1/analysis.json"]["record"]
                ["artifact"]["artifact_type"],
                "analysis",
            )

    def test_inspect_missing_run_returns_stable_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "inspect",
                    "r_missing",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 3)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout)["reason_code"],
                "run_not_found",
            )

    def test_diagnose_json_reports_blocker_without_mutating_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_diagnose", request={}, run_context={})
            with store.mutate("r_diagnose") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            run_root = store.root / "r_diagnose"
            before = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "diagnose",
                    "r_diagnose",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.diagnose@1")
            self.assertEqual(payload["run_id"], "r_diagnose")
            self.assertEqual(payload["phase"], "human_required")
            self.assertEqual(
                payload["findings"][-1]["reason_code"],
                "workspace_conflict",
            )
            after = {
                path.relative_to(run_root).as_posix(): path.read_bytes()
                for path in run_root.rglob("*")
                if path.is_file()
            }
            self.assertEqual(after, before)

    def test_status_json_maps_missing_run_to_stable_exit_and_error_object(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "status",
                    "r_missing",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 3)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.error@1",
                    "status": "error",
                    "reason_code": "run_not_found",
                    "run_id": "r_missing",
                },
            )

    def test_cancel_with_active_owner_only_submits_immutable_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_cancel", request={}, run_context={})

            with store.mutate("r_cancel") as owner:
                owned = owner.snapshot
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "cancel",
                        "r_cancel",
                        "--reason",
                        "operator requested cancellation",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    capture_output=True,
                    check=False,
                    text=True,
                )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.control-submission@1")
            self.assertEqual(payload["status"], "accepted")
            self.assertEqual(payload["action"], "cancel")
            self.assertEqual(payload["run_id"], "r_cancel")
            self.assertRegex(payload["request_id"], r"control_[0-9a-f]{32}")
            request_path = store.root / "r_cancel" / payload["request_reference"]
            request = json.loads(request_path.read_text(encoding="utf-8"))
            self.assertEqual(request["request_id"], payload["request_id"])
            self.assertEqual(request["action"], "cancel")
            self.assertEqual(
                request["payload"],
                {"reason": "operator requested cancellation"},
            )
            self.assertEqual(request["expected_state_seq"], owned.state_seq)
            self.assertEqual(
                request["expected_state_digest"],
                str(owned.state_digest),
            )
            inspected = store.inspect("r_cancel")
            self.assertEqual(inspected.snapshot.state_seq, owned.state_seq)
            self.assertEqual(inspected.snapshot.desired_action, None)

    def test_cancel_wait_observes_active_owner_to_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_cancel_wait", request={}, run_context={})

            with store.mutate("r_cancel_wait") as owner:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "cancel",
                        "r_cancel_wait",
                        "--wait",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                inbox = store.root / "r_cancel_wait" / "control" / "inbox"
                deadline = time.monotonic() + 5
                requests: list[Path] = []
                while time.monotonic() < deadline:
                    requests = list(inbox.glob("*.json"))
                    if requests:
                        break
                    time.sleep(0.02)
                self.assertEqual(len(requests), 1)
                request_id = requests[0].stem
                consume_control(owner, request_id)
                owner.commit(
                    "run_cancelled",
                    data={
                        "phase": "cancelled",
                        "teardown_verified": True,
                        "controlled_activity": "none",
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 22, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "cancelled")
            self.assertEqual(payload["request_id"], request_id)

    def test_cancel_wait_does_not_adopt_preexisting_human_required_phase(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RunStore(root / "state" / "herdr-flow" / "runs")
            store.create("r_cancel_wait_blocked", request={}, run_context={})
            with store.mutate("r_cancel_wait_blocked") as owner:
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

            with store.mutate("r_cancel_wait_blocked") as owner:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "cancel",
                        "r_cancel_wait_blocked",
                        "--wait",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                inbox = store.root / "r_cancel_wait_blocked" / "control" / "inbox"
                deadline = time.monotonic() + 5
                requests: list[Path] = []
                while time.monotonic() < deadline:
                    requests = list(inbox.glob("*.json"))
                    if requests:
                        break
                    time.sleep(0.02)
                self.assertEqual(len(requests), 1)
                time.sleep(0.1)
                self.assertIsNone(process.poll())
                request_id = requests[0].stem
                consume_control(owner, request_id)
                owner.commit(
                    "run_cancelled",
                    data={
                        "phase": "cancelled",
                        "teardown_verified": True,
                        "controlled_activity": "none",
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 22, stderr)
            self.assertEqual(json.loads(stdout)["request_id"], request_id)

    def test_cancel_wait_reports_only_post_request_human_blocker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RunStore(root / "state" / "herdr-flow" / "runs")
            store.create("r_cancel_wait_human", request={}, run_context={})
            with store.mutate("r_cancel_wait_human") as owner:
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

            with store.mutate("r_cancel_wait_human") as owner:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "cancel",
                        "r_cancel_wait_human",
                        "--wait",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                inbox = store.root / "r_cancel_wait_human" / "control" / "inbox"
                deadline = time.monotonic() + 5
                requests: list[Path] = []
                while time.monotonic() < deadline:
                    requests = list(inbox.glob("*.json"))
                    if requests:
                        break
                    time.sleep(0.02)
                self.assertEqual(len(requests), 1)
                request_id = requests[0].stem
                consume_control(owner, request_id)
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "cancellation_recovery_required",
                        "allowed_resolutions": ["abort"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )

            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 20, stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["request_id"], request_id)
            self.assertEqual(payload["status"], "human_required")
            self.assertEqual(
                payload["reason_code"],
                "cancellation_recovery_required",
            )

    def test_cancel_without_owner_drives_empty_run_to_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_cancel_now", request={}, run_context={})

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "cancel",
                    "r_cancel_now",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 22, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.cancel@1")
            self.assertEqual(payload["status"], "cancelled")
            self.assertEqual(payload["run_id"], "r_cancel_now")
            self.assertRegex(payload["request_id"], r"control_[0-9a-f]{32}")
            snapshot = store.inspect("r_cancel_now").snapshot
            self.assertEqual(snapshot.phase, "cancelled")
            self.assertEqual(snapshot.desired_action, "cancel_requested")

    def test_cancel_missing_run_returns_stable_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "cancel",
                    "r_missing",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 3)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout)["reason_code"],
                "run_not_found",
            )

    def test_cancel_corrupt_run_returns_inspection_only_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RunStore(root / "state" / "herdr-flow" / "runs")
            store.create("r_cancel_corrupt", request={}, run_context={})
            journal = next((store.root / "r_cancel_corrupt" / "journal").glob("*.json"))
            journal.write_bytes(b"{broken-json")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "cancel",
                    "r_cancel_corrupt",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 23)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout)["reason_code"],
                "durable_state_invalid",
            )

    def test_cancel_forged_result_returns_stable_inspection_only_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RunStore(root / "state" / "herdr-flow" / "runs")
            created = store.create("r_cancel_forged", request={}, run_context={})
            request_id = "control_" + "0" * 32
            result_path = (
                store.root
                / "r_cancel_forged"
                / "control"
                / "results"
                / f"{request_id}.json"
            )
            result_path.parent.mkdir(mode=0o700, parents=True)
            result_path.write_text(
                json.dumps(
                    {
                        "schema": "herdr-flow.control-result@1",
                        "run_id": "r_cancel_forged",
                        "request_id": request_id,
                        "request_digest": "sha256:" + "0" * 64,
                        "evaluated_state_seq": created.snapshot.state_seq,
                        "evaluated_state_digest": str(created.snapshot.state_digest),
                        "disposition": "accepted",
                        "reason": None,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            stdout = StringIO()
            stderr = StringIO()

            with (
                patch.dict(os.environ, self._environment(root), clear=True),
                patch("secrets.token_hex", return_value="0" * 32),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                exit_code = main(["cancel", "r_cancel_forged", "--json"])

            self.assertEqual(exit_code, 23)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(
                json.loads(stderr.getvalue()),
                {
                    "schema": "herdr-flow.error@1",
                    "status": "error",
                    "reason_code": "durable_state_invalid",
                },
            )

    def test_unexpected_internal_error_returns_stable_exit_70(self) -> None:
        class BrokenArguments:
            def __iter__(self):
                raise RuntimeError("synthetic argument iterator failure")

        stdout = StringIO()
        stderr = StringIO()

        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = main(BrokenArguments())

        self.assertEqual(exit_code, 70)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(
            stderr.getvalue(),
            "herdr-flow failed: unexpected_internal_error\n",
        )

    def test_resolve_json_submits_typed_state_bound_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_resolve", request={}, run_context={})
            with store.mutate("r_resolve") as owner:
                current = owner.snapshot
                digest = str(current.state_digest)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "resolve",
                        "r_resolve",
                        "--event",
                        str(current.state_seq),
                        "--state-digest",
                        digest,
                        "--type",
                        "workspace-reconciled",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    capture_output=True,
                    check=False,
                    text=True,
                )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.control-submission@1")
            self.assertEqual(payload["action"], "resolve")
            self.assertEqual(payload["resolution_type"], "workspace-reconciled")
            request_path = store.root / "r_resolve" / payload["request_reference"]
            request = json.loads(request_path.read_text(encoding="utf-8"))
            self.assertEqual(request["action"], "resolve")
            self.assertEqual(request["expected_state_seq"], current.state_seq)
            self.assertEqual(request["expected_state_digest"], digest)
            self.assertEqual(
                request["payload"],
                {
                    "blocking_state_seq": current.state_seq,
                    "resolution_type": "workspace-reconciled",
                    "input": None,
                },
            )
            self.assertEqual(
                store.inspect("r_resolve").snapshot.state_seq,
                current.state_seq,
            )

    def test_resolve_without_owner_records_resolution_but_requires_resume(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_resolve_now", request={}, run_context={})
            with store.mutate("r_resolve_now") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_resolve_now",
                    "--event",
                    str(blocking.state_seq),
                    "--state-digest",
                    str(blocking.state_digest),
                    "--type",
                    "workspace-reconciled",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.resolve@1")
            self.assertEqual(payload["status"], "accepted")
            self.assertEqual(payload["requires_explicit_resume"], True)
            snapshot = store.inspect("r_resolve_now").snapshot
            self.assertEqual(snapshot.phase, "human_required")
            self.assertIn(
                f"resolution/{payload['request_id']}", snapshot.loop_records
            )

    def test_resolve_stale_state_returns_control_rejected_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_resolve_stale", request={}, run_context={})
            with store.mutate("r_resolve_stale") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking_seq = owner.snapshot.state_seq

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_resolve_stale",
                    "--event",
                    str(blocking_seq),
                    "--state-digest",
                    "sha256:" + "0" * 64,
                    "--type",
                    "workspace-reconciled",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 24)
            self.assertEqual(result.stderr, "")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "herdr-flow.resolve@1")
            self.assertEqual(payload["status"], "rejected")
            self.assertEqual(payload["reason_code"], "stale_control_request")

    def test_abort_resolution_without_owner_enters_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_abort_cli", request={}, run_context={})
            with store.mutate("r_abort_cli") as owner:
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

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_abort_cli",
                    "--event",
                    str(blocking.state_seq),
                    "--state-digest",
                    str(blocking.state_digest),
                    "--type",
                    "abort",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 22)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "cancelled")
            self.assertEqual(payload["resolution_type"], "abort")
            snapshot = store.inspect("r_abort_cli").snapshot
            self.assertEqual(snapshot.phase, "cancelled")
            self.assertEqual(snapshot.desired_action, "cancel_requested")

    def test_abort_with_historical_attempt_uses_cancellation_recovery_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_abort_active", request={}, run_context={})
            with store.mutate("r_abort_active") as owner:
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "test"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "test_blocked",
                        "allowed_resolutions": ["abort"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_abort_active",
                    "--event",
                    str(blocking.state_seq),
                    "--state-digest",
                    str(blocking.state_digest),
                    "--type",
                    "abort",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 20, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "human_required")
            self.assertEqual(
                payload["reason_code"],
                "cancellation_recovery_required",
            )
            snapshot = store.inspect("r_abort_active").snapshot
            self.assertEqual(snapshot.phase, "human_required")
            self.assertEqual(snapshot.desired_action, "cancel_requested")
            self.assertIn("cancellation/recovery-required", snapshot.loop_records)

    def test_resolve_missing_run_returns_stable_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_missing",
                    "--event",
                    "1",
                    "--state-digest",
                    "sha256:" + "0" * 64,
                    "--type",
                    "workspace-reconciled",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 3)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout)["reason_code"],
                "run_not_found",
            )

    def test_resolve_malformed_state_digest_returns_usage_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resolve",
                    "r_any",
                    "--event",
                    "1",
                    "--state-digest",
                    "not-a-sha256",
                    "--type",
                    "workspace-reconciled",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertIn("invalid SHA-256 digest", result.stderr)

    def test_resume_jsonl_keeps_plain_human_required_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_blocked", request={}, run_context={})
            with store.mutate("r_blocked") as owner:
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
            before = store.inspect("r_blocked").snapshot

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resume",
                    "r_blocked",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 20, result.stderr)
            self.assertEqual(result.stderr, "")
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(
                [event["event"] for event in events],
                ["resume_started", "human_required"],
            )
            self.assertTrue(
                all(event["schema"] == "herdr-flow.foreground-event@1" for event in events)
            )
            after = store.inspect("r_blocked").snapshot
            self.assertEqual(after.phase, "human_required")
            self.assertEqual(after.desired_action, None)
            self.assertEqual(after.owner_epoch, before.owner_epoch + 1)
            self.assertEqual(after.state_seq, before.state_seq + 1)

    def test_resume_human_output_explains_stop_is_not_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_stop_hint", request={}, run_context={})
            with store.mutate("r_stop_hint") as owner:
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

            result = subprocess.run(
                [sys.executable, "-m", "herdr_flow", "resume", "r_stop_hint"],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 20)
            self.assertIn(
                "Ctrl-C stops the Coordinator; it does not cancel the Run.",
                result.stderr,
            )
            self.assertIn("herdr-flow cancel r_stop_hint", result.stderr)

    def test_resume_json_maps_missing_run_to_stable_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resume",
                    "r_missing",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 3)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.error@1",
                    "status": "error",
                    "reason_code": "run_not_found",
                    "run_id": "r_missing",
                },
            )

    def test_resume_without_runtime_context_returns_readiness_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            created = store.create("r_not_ready", request={}, run_context={})

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resume",
                    "r_not_ready",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 10)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.foreground-event@1",
                    "event": "not_ready",
                    "run_id": "r_not_ready",
                    "reason_code": "runtime_context_required",
                },
            )
            inspected = store.inspect("r_not_ready").snapshot
            self.assertEqual(inspected.state_seq, created.snapshot.state_seq)
            self.assertEqual(inspected.owner_epoch, created.snapshot.owner_epoch)

    def test_resume_durable_resolution_without_runtime_returns_readiness(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_resolution_not_ready", request={}, run_context={})
            with store.mutate("r_resolution_not_ready") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
                store.submit_control(
                    "r_resolution_not_ready",
                    request_id="workspace_reconciled",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "workspace-reconciled",
                        "input": None,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T11:10:00Z",
                )
                consume_control(owner, "workspace_reconciled")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "herdr_flow",
                    "resume",
                    "r_resolution_not_ready",
                    "--json",
                ],
                cwd=root,
                env=self._environment(root),
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 10)
            self.assertEqual(result.stderr, "")
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(events[-1]["event"], "not_ready")
            self.assertEqual(
                events[-1]["reason_code"],
                "runtime_context_required",
            )

    def test_resume_busy_run_returns_stable_ownership_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_home = root / "state"
            store = RunStore(state_home / "herdr-flow" / "runs")
            store.create("r_busy", request={}, run_context={})

            with store.mutate("r_busy") as owner:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "workspace_conflict",
                        "allowed_resolutions": ["workspace-reconciled"],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "herdr_flow",
                        "resume",
                        "r_busy",
                        "--json",
                    ],
                    cwd=root,
                    env=self._environment(root),
                    capture_output=True,
                    check=False,
                    text=True,
                )

            self.assertEqual(result.returncode, 4)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "schema": "herdr-flow.error@1",
                    "status": "error",
                    "reason_code": "run_busy",
                    "run_id": "r_busy",
                },
            )

    @staticmethod
    def _environment(root: Path) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(
            {
                "HOME": str(root / "home"),
                "PYTHONPATH": str(SOURCE_ROOT),
                "PYTHONDONTWRITEBYTECODE": "1",
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_STATE_HOME": str(root / "state"),
            }
        )
        return environment


if __name__ == "__main__":
    unittest.main()
