from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest

from herdr_flow.canonical import JsonValue
from herdr_flow.control import consume_control
from herdr_flow.identities import ExitCode
from herdr_flow.herdr_protocol import PINNED_CORE_VERSION, PINNED_SCHEMA_SHA256
from herdr_flow.providers import (
    ProviderCertificationKey,
    ProviderCertificationRecord,
    ProviderCertificationStore,
    ProviderProbeEvidence,
)
from herdr_flow.run_store import RunStore
from herdr_flow.runtime import (
    ForegroundSignals,
    ForegroundCoordinator,
    ImmediateCoordinatorExit,
    RecoveryAdvance,
    RunStartPlan,
    StopController,
)
from herdr_flow.recovery import RunRecovery


def _granular_provider_command(executable: Path) -> tuple[str, ...]:
    mcp_command = str(Path(os.path.abspath(sys.executable)))
    source_roots = json.dumps(["/private/tmp/source"], separators=(",", ":"))
    return (
        str(executable.resolve()),
        "-c",
        'default_permissions="herdr-flow-analyzer"',
        "-c",
        (
            'permissions.herdr-flow-analyzer.filesystem={'
            '":minimal"="read","/private/tmp/attempt"="write",'
            '"/private/tmp/source"="read"}'
        ),
        "-c",
        (
            'mcp_servers.herdr_flow_builtin={'
            f"command={json.dumps(mcp_command)},"
            'args=["-m","herdr_flow.provider_tools"],'
            'default_tools_approval_mode="approve",env={'
            '"HERDR_FLOW_ROLE"="analyzer",'
            f'"HERDR_FLOW_SOURCE_ROOTS"={json.dumps(source_roots)}'
            "},enabled=true}"
        ),
    )


def _provider_certification(
    root: Path,
    *,
    ended_at: datetime,
) -> tuple[ProviderCertificationStore, ProviderCertificationKey]:
    executable = root / "traecli"
    executable.write_bytes(b"scripted provider\n")
    executable.chmod(0o700)
    key = ProviderCertificationKey.create(
        core_executable_identity=f"hc@{PINNED_CORE_VERSION}",
        core_version=PINNED_CORE_VERSION,
        protocol_generation=1,
        core_schema_digest="sha256:" + PINNED_SCHEMA_SHA256,
        provider="traex",
        provider_executable=executable.resolve(),
        provider_binary_digest="sha256:" + "2" * 64,
        provider_cli_version="0.216.0-alpha.3",
        model="GPT-5.6-Sol",
        launch_profile_digest="sha256:" + "3" * 64,
        permission_profile_digest="sha256:" + "4" * 64,
        launcher_digest="sha256:" + "5" * 64,
        template_digest="sha256:" + "6" * 64,
        probe_version="herdr-flow.provider-probe@1",
        os_name="darwin",
        architecture="arm64",
        local_override_digest="sha256:" + "7" * 64,
    )
    evidence = ProviderProbeEvidence.create(
        first_message_sent=True,
        first_message_started=True,
        status_turns=(("working", 1), ("idle", 2)),
        artifact_root_writable=True,
        allowed_capabilities=("read_source", "write_artifact"),
        rejected_capabilities=(
            "source_write",
            "unauthorized_git",
            "global_configuration_write",
        ),
        detected_blocks=(),
        termination_observed=True,
        observer_reconnected=True,
        teardown_complete=True,
        exit_code=0,
        transcript_digest="sha256:" + "8" * 64,
    )
    record = ProviderCertificationRecord.create(
        key=key,
        started_at=ended_at - timedelta(seconds=5),
        ended_at=ended_at,
        outcome="passed",
        failure_reason=None,
        evidence=evidence,
        case_catalog_version="acceptance-cases@175",
        artifact_schema_version="herdr-flow.artifacts@1",
        policy_version="herdr-flow.provider-policy@1",
        commands=(_granular_provider_command(executable),),
        host_facts={"hostname_digest": "sha256:" + "9" * 64},
        evidence_digests=("sha256:" + "a" * 64,),
        setup_facts={"synthetic_repository": True},
        lease_facts={"isolated_core_owned": True},
        external_state_facts={"default_core_touched": False},
        teardown_facts={"temporary_root_removed": True},
        verification_facts={"forbidden_operations_rejected": True},
        failure_evidence=(),
    )
    store = ProviderCertificationStore(root / "certifications")
    store.record(record)
    return store, key


class RecordingRecoveryWorld:
    def __init__(self, trace: list[str]) -> None:
        self.trace = trace

    def read_projection(self, run_id: str) -> dict[str, JsonValue] | None:
        self.trace.append("read_projection")
        return None

    def fresh_core_snapshot(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("fresh_core_snapshot")
        return {"core_id": "core_fixture", "seq": 7, "terminals": []}

    def reconcile_terminal_bindings(
        self, run_id: str, core_snapshot: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        self.trace.append("terminal_bindings")
        return {"status": "reconciled", "bindings": []}

    def reconcile_workspace(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("workspace")
        return {"status": "reconciled", "workspace_set": "unchanged"}

    def reconcile_operations_artifacts(
        self, run_id: str
    ) -> dict[str, JsonValue]:
        self.trace.append("operations_artifacts")
        return {"status": "reconciled", "prepared": []}

    def reconcile_teardown(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("teardown")
        return {"status": "reconciled", "controlled_activity": "none"}

    def publish_projection(
        self,
        run_id: str,
        expected_version: JsonValue,
        projection: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        self.trace.append("publish_projection")
        return {"status": "published", "version": "v1"}


class ActiveTeardownRecoveryWorld(RecordingRecoveryWorld):
    def reconcile_teardown(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("teardown")
        return {
            "status": "reconciled",
            "controlled_activity": "running",
            "teardown_verified": True,
        }


class CompletingDriver:
    def __init__(self, trace: list[str]) -> None:
        self.trace = trace

    def advance(
        self,
        run_id: str,
        recovery_report: dict[str, JsonValue],
        *,
        effect_permitted,
    ) -> RecoveryAdvance:
        if not effect_permitted():
            raise AssertionError("effect permission was revoked")
        self.trace.append("advance")
        return RecoveryAdvance(
            event="run_succeeded",
            phase="succeeded",
            exit_code=ExitCode.SUCCESS,
        )


class ResolutionRecordingDriver(CompletingDriver):
    def __init__(self, trace: list[str]) -> None:
        super().__init__(trace)
        self.resolution = None

    def advance(
        self,
        run_id: str,
        recovery_report: dict[str, JsonValue],
        *,
        effect_permitted,
    ) -> RecoveryAdvance:
        self.resolution = recovery_report.get("resolution")
        return super().advance(
            run_id,
            recovery_report,
            effect_permitted=effect_permitted,
        )


class FailOnceResolutionDriver(ResolutionRecordingDriver):
    def __init__(self, trace: list[str]) -> None:
        super().__init__(trace)
        self.failed = False

    def advance(
        self,
        run_id: str,
        recovery_report: dict[str, JsonValue],
        *,
        effect_permitted,
    ) -> RecoveryAdvance:
        self.resolution = recovery_report.get("resolution")
        if not self.failed:
            self.failed = True
            self.trace.append("driver_crash")
            raise RuntimeError("scripted driver crash")
        return CompletingDriver.advance(
            self,
            run_id,
            recovery_report,
            effect_permitted=effect_permitted,
        )


class ConflictingProjectionWorld(RecordingRecoveryWorld):
    def __init__(
        self, trace: list[str], *, projection: dict[str, JsonValue]
    ) -> None:
        super().__init__(trace)
        self.projection = projection

    def read_projection(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("read_projection")
        return {"version": 3, "projection": self.projection}

    def publish_projection(
        self,
        run_id: str,
        expected_version: JsonValue,
        projection: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        self.trace.append("publish_projection")
        return {"status": "conflict", "current_version": 4}


class StopDuringWorkspaceWorld(RecordingRecoveryWorld):
    def __init__(self, trace: list[str], stop: StopController) -> None:
        super().__init__(trace)
        self.stop = stop

    def reconcile_workspace(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("workspace")
        self.stop.request("SIGTERM")
        return {"status": "reconciled", "workspace_set": "unchanged"}


class RetrySafeWorld(RecordingRecoveryWorld):
    def __init__(
        self,
        trace: list[str],
        *,
        stage_id: str,
        attempt_number: int,
    ) -> None:
        super().__init__(trace)
        self.stage_id = stage_id
        self.attempt_number = attempt_number

    def reconcile_operations_artifacts(
        self, run_id: str
    ) -> dict[str, JsonValue]:
        self.trace.append("operations_artifacts")
        return {
            "status": "reconciled",
            "retry": {
                "stage_id": self.stage_id,
                "attempt_number": self.attempt_number,
                "prior_effect": "cleaned",
            },
        }


class StopDuringRetryWorld(RetrySafeWorld):
    def __init__(
        self,
        trace: list[str],
        stop: StopController,
        *,
        stage_id: str,
        attempt_number: int,
    ) -> None:
        super().__init__(
            trace,
            stage_id=stage_id,
            attempt_number=attempt_number,
        )
        self.stop = stop

    def reconcile_workspace(self, run_id: str) -> dict[str, JsonValue]:
        self.trace.append("workspace")
        self.stop.request("SIGTERM")
        return {"status": "reconciled", "workspace_set": "unchanged"}


class StopAtEffectBoundaryDriver:
    def __init__(self, trace: list[str], stop: StopController) -> None:
        self.trace = trace
        self.stop = stop

    def advance(
        self,
        run_id: str,
        recovery_report: dict[str, JsonValue],
        *,
        effect_permitted,
    ) -> RecoveryAdvance:
        self.stop.request("SIGINT")
        if effect_permitted():
            self.trace.append("effect")
        else:
            self.trace.append("effect_blocked")
        return RecoveryAdvance(
            event="run_succeeded",
            phase="succeeded",
            exit_code=ExitCode.SUCCESS,
        )


class ForegroundCoordinatorTest(unittest.TestCase):
    def test_signal_at_driver_effect_boundary_blocks_launch_and_requires_resume(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_effect_signal", request={}, run_context={})
            trace: list[str] = []
            stop = StopController()
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=StopAtEffectBoundaryDriver(trace, stop),
                stop_controller=stop,
            )

            result = coordinator.resume("r_effect_signal")

            self.assertEqual(result.exit_code, ExitCode.RESUME_REQUIRED)
            self.assertEqual(result.events[-1]["event"], "coordinator_stopped")
            self.assertIn("effect_blocked", trace)
            self.assertNotIn("effect", trace)
            self.assertEqual(store.inspect("r_effect_signal").snapshot.phase, "admitted")

    def test_resume_terminal_run_returns_result_without_new_owner_or_effect(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_already_done", request={}, run_context={})
            with store.mutate("r_already_done") as owner:
                owner.commit(
                    "run_succeeded",
                    data={"phase": "succeeded"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                terminal = owner.snapshot
            trace: list[str] = []
            driver = CompletingDriver(trace)
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=driver,
            )

            result = coordinator.resume("r_already_done")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            self.assertEqual(result.events[-1]["event"], "run_succeeded")
            self.assertEqual(trace, [])
            current = store.inspect("r_already_done").snapshot
            self.assertEqual(current.state_seq, terminal.state_seq)
            self.assertEqual(current.owner_epoch, terminal.owner_epoch)

    def test_signal_scope_maps_first_and_second_process_signals(self) -> None:
        stop = StopController()
        previous_int = signal.getsignal(signal.SIGINT)
        previous_term = signal.getsignal(signal.SIGTERM)

        with ForegroundSignals(stop):
            int_handler = signal.getsignal(signal.SIGINT)
            term_handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(int_handler))
            self.assertTrue(callable(term_handler))
            term_handler(signal.SIGTERM, None)
            self.assertTrue(stop.stop_requested)
            self.assertEqual(stop.last_signal, "SIGTERM")
            with self.assertRaises(ImmediateCoordinatorExit):
                int_handler(signal.SIGINT, None)

        self.assertIs(signal.getsignal(signal.SIGINT), previous_int)
        self.assertIs(signal.getsignal(signal.SIGTERM), previous_term)

    def test_signal_during_recovery_stops_before_workflow_effects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_signal_stop", request={}, run_context={})
            stop = StopController()
            trace: list[str] = []
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    StopDuringWorkspaceWorld(trace, stop),
                ),
                driver=CompletingDriver(trace),
                stop_controller=stop,
            )

            result = coordinator.resume("r_signal_stop")

            self.assertEqual(result.exit_code, ExitCode.RESUME_REQUIRED)
            self.assertEqual(result.events[-1]["event"], "coordinator_stopped")
            self.assertNotIn("advance", trace)
            snapshot = store.inspect("r_signal_stop").snapshot
            self.assertEqual(snapshot.phase, "admitted")
            self.assertEqual(snapshot.desired_action, None)
            last = store.inspect("r_signal_stop").journal[-1]
            self.assertEqual(last["event_type"], "coordinator_stopped")
            self.assertEqual(last["data"]["signal"], "SIGTERM")

    def test_signal_during_recovery_stops_before_retry_attempt_admission(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_signal_retry", request={}, run_context={})
            with store.mutate("r_signal_retry") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {"role": "analyzer", "attempt_kind": "normal"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "attempt_retry_required",
                        "allowed_resolutions": ["retry-attempt"],
                        "resolution_target": {
                            "stage_id": "analysis",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "analyzer",
                                "attempt_kind": "recovery",
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_signal_retry",
                request_id="retry_stopped",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "retry-attempt",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:03:00Z",
            )
            stop = StopController()
            trace: list[str] = []

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    StopDuringRetryWorld(
                        trace,
                        stop,
                        stage_id="analysis",
                        attempt_number=1,
                    ),
                ),
                driver=CompletingDriver(trace),
                stop_controller=stop,
            ).resume("r_signal_retry")

            self.assertEqual(result.exit_code, ExitCode.RESUME_REQUIRED)
            snapshot = store.inspect("r_signal_retry").snapshot
            self.assertNotIn("analysis/2", snapshot.attempts)
            self.assertNotIn(
                "resolution-application/retry_stopped",
                snapshot.loop_records,
            )
            self.assertNotIn("advance", trace)

    def test_start_admits_immutable_run_then_drives_in_foreground(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            trace: list[str] = []
            driver = CompletingDriver(trace)
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=driver,
            )
            plan = RunStartPlan(
                run_id="r_start",
                request={
                    "schema": "herdr-flow.bug-request@1",
                    "description": "fix exact bug",
                },
                run_context={
                    "workflow": "bug-fix@1.0.0",
                    "project": "spatial-runtime",
                    "target_workspace": str(Path(directory) / "workspace"),
                },
            )

            result = coordinator.start(plan)

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            self.assertEqual(result.events[0]["event"], "run_admitted")
            self.assertEqual(result.events[-1]["event"], "run_succeeded")
            inspection = store.inspect("r_start")
            self.assertEqual(inspection.snapshot.owner_epoch, 1)
            self.assertEqual(inspection.snapshot.phase, "succeeded")
            self.assertEqual(inspection.journal[0]["event_type"], "run_admitted")
            self.assertEqual(trace[-1], "advance")

    def test_projection_cas_conflict_stops_before_workflow_effects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            created = store.create("r_projection_conflict", request={}, run_context={})
            trace: list[str] = []
            world = ConflictingProjectionWorld(
                trace,
                projection={
                    "schema": "herdr-flow-control@1",
                    "run_id": "r_projection_conflict",
                    "state_seq": created.snapshot.state_seq,
                    "state_digest": str(created.snapshot.state_digest),
                    "owner_epoch": created.snapshot.owner_epoch,
                    "phase": created.snapshot.phase,
                    "desired_action": None,
                    "active": [],
                },
            )
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, world),
                driver=CompletingDriver(trace),
            )

            result = coordinator.resume("r_projection_conflict")

            self.assertEqual(result.exit_code, ExitCode.BUSY)
            self.assertEqual(result.events[-1]["event"], "ownership_conflict")
            self.assertNotIn("advance", trace)
            snapshot = store.inspect("r_projection_conflict").snapshot
            self.assertEqual(snapshot.phase, "admitted")
            self.assertTrue(
                any(key.startswith("recovery/") for key in snapshot.loop_records)
            )

    def test_resume_adopts_resolution_durable_before_owner_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_resolution_restart", request={}, run_context={})
            with store.mutate("r_resolution_restart") as first_owner:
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
                    "r_resolution_restart",
                    request_id="resolution_before_restart",
                    action="resolve",
                    expected_state_seq=blocking.state_seq,
                    expected_state_digest=blocking.state_digest,
                    payload={
                        "blocking_state_seq": blocking.state_seq,
                        "resolution_type": "workspace-reconciled",
                        "input": None,
                    },
                    caller={"pid": 42, "command": "resolve"},
                    created_at="2026-11-18T10:09:00Z",
                )
                consume_control(first_owner, "resolution_before_restart")
                self.assertIn(
                    "resolution/resolution_before_restart",
                    first_owner.snapshot.loop_records,
                )

            trace: list[str] = []
            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=CompletingDriver(trace),
            ).resume("r_resolution_restart")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            self.assertEqual(result.events[-1]["event"], "run_succeeded")
            self.assertEqual(trace[-1], "advance")

    def test_typed_resolution_enters_recovery_only_on_explicit_resume(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_resolved_resume", request={}, run_context={})
            with store.mutate("r_resolved_resume") as owner:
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
                "r_resolved_resume",
                request_id="workspace_fixed",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "workspace-reconciled",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T10:08:00Z",
            )
            trace: list[str] = []
            driver = ResolutionRecordingDriver(trace)
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=driver,
            )

            result = coordinator.resume("r_resolved_resume")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            self.assertEqual(result.events[-1]["event"], "run_succeeded")
            self.assertEqual(trace[-1], "advance")
            snapshot = store.inspect("r_resolved_resume").snapshot
            self.assertIn("resolution/workspace_fixed", snapshot.loop_records)
            self.assertEqual(snapshot.phase, "succeeded")
            self.assertEqual(
                driver.resolution["resolution_type"],
                "workspace-reconciled",
            )

    def test_retry_attempt_requires_cleanup_proof_and_plans_new_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_retry_resolution", request={}, run_context={})
            with store.mutate("r_retry_resolution") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {
                        "role": "analyzer",
                        "attempt_kind": "normal",
                        "terminal_binding": {
                            "terminal_name": "analysis_1",
                            "provider_session_id": "provider-analysis-1",
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "attempt_retry_required",
                        "allowed_resolutions": ["retry-attempt"],
                        "resolution_target": {
                            "stage_id": "analysis",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "analyzer",
                                "attempt_kind": "recovery",
                                "terminal_binding": {
                                    "terminal_name": "analysis_2",
                                    "provider_session_id": "provider-analysis-2",
                                },
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_retry_resolution",
                request_id="retry_analysis",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "retry-attempt",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:00:00Z",
            )
            trace: list[str] = []
            driver = ResolutionRecordingDriver(trace)

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    RetrySafeWorld(
                        trace,
                        stage_id="analysis",
                        attempt_number=1,
                    ),
                ),
                driver=driver,
            ).resume("r_retry_resolution")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            snapshot = store.inspect("r_retry_resolution").snapshot
            self.assertIn("analysis/2", snapshot.attempts)
            with store.mutate("r_retry_resolution") as owner:
                retry = owner.read_attempt("analysis", 2)
            self.assertEqual(retry["attempt"]["attempt_kind"], "recovery")
            self.assertEqual(
                retry["attempt"]["terminal_binding"]["terminal_name"],
                "analysis_2",
            )
            self.assertEqual(
                retry["attempt"]["resolution"]["request_id"],
                "retry_analysis",
            )
            self.assertEqual(
                driver.resolution["application"]["attempt_key"],
                "analysis/2",
            )

    def test_retry_attempt_without_cleanup_proof_remains_human_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_retry_unproven", request={}, run_context={})
            with store.mutate("r_retry_unproven") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {"role": "analyzer", "attempt_kind": "normal"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "attempt_retry_required",
                        "allowed_resolutions": ["retry-attempt"],
                        "resolution_target": {
                            "stage_id": "analysis",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "analyzer",
                                "attempt_kind": "recovery",
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_retry_unproven",
                request_id="retry_unproven",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "retry-attempt",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:01:00Z",
            )
            trace: list[str] = []

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=CompletingDriver(trace),
            ).resume("r_retry_unproven")

            self.assertEqual(result.exit_code, ExitCode.HUMAN_REQUIRED)
            self.assertEqual(
                result.events[-1]["reason_code"],
                "retry_cleanup_unproven",
            )
            snapshot = store.inspect("r_retry_unproven").snapshot
            self.assertNotIn("analysis/2", snapshot.attempts)
            self.assertNotIn("advance", trace)

    def test_retry_attempt_adopts_application_after_driver_crash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_retry_crash", request={}, run_context={})
            with store.mutate("r_retry_crash") as owner:
                owner.plan_attempt(
                    "analysis",
                    1,
                    {"role": "analyzer", "attempt_kind": "normal"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "attempt_retry_required",
                        "allowed_resolutions": ["retry-attempt"],
                        "resolution_target": {
                            "stage_id": "analysis",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "analyzer",
                                "attempt_kind": "recovery",
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_retry_crash",
                request_id="retry_after_crash",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "retry-attempt",
                    "input": None,
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:02:00Z",
            )
            trace: list[str] = []
            driver = FailOnceResolutionDriver(trace)
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    RetrySafeWorld(
                        trace,
                        stage_id="analysis",
                        attempt_number=1,
                    ),
                ),
                driver=driver,
            )

            with self.assertRaisesRegex(RuntimeError, "scripted driver crash"):
                coordinator.resume("r_retry_crash")
            after_crash = store.inspect("r_retry_crash").snapshot
            self.assertIn("analysis/2", after_crash.attempts)
            self.assertIn(
                "resolution-application/retry_after_crash",
                after_crash.loop_records,
            )

            resumed = coordinator.resume("r_retry_crash")

            self.assertEqual(resumed.exit_code, ExitCode.SUCCESS)
            self.assertEqual(store.inspect("r_retry_crash").snapshot.phase, "succeeded")
            self.assertEqual(
                [key for key in store.inspect("r_retry_crash").snapshot.attempts],
                ["analysis/1", "analysis/2"],
            )

    def test_replace_provider_pins_fresh_exact_certification_on_new_attempt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ended_at = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)
            certifications, key = _provider_certification(
                root,
                ended_at=ended_at,
            )
            store = RunStore(root / "runs")
            store.create("r_replace_provider", request={}, run_context={})
            with store.mutate("r_replace_provider") as owner:
                owner.plan_attempt(
                    "review",
                    1,
                    {"role": "reviewer", "attempt_kind": "normal"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "provider_unavailable",
                        "allowed_resolutions": ["replace-provider"],
                        "resolution_target": {
                            "stage_id": "review",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "reviewer",
                                "attempt_kind": "recovery",
                            },
                            "provider_profiles": {
                                "reviewer-read-only": {
                                    "provider": "traex",
                                    "model": "GPT-5.6-Sol",
                                    "permission_profile_digest": str(
                                        key.permission_profile_digest
                                    ),
                                }
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_replace_provider",
                request_id="replace_review_provider",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "replace-provider",
                    "input": {
                        "provider": "traex",
                        "model": "GPT-5.6-Sol",
                        "permission_profile": "reviewer-read-only",
                        "certification_key_digest": str(key.digest),
                    },
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:05:00Z",
            )
            trace: list[str] = []
            driver = ResolutionRecordingDriver(trace)

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    RetrySafeWorld(
                        trace,
                        stage_id="review",
                        attempt_number=1,
                    ),
                ),
                driver=driver,
                provider_certifications=certifications,
                now=lambda: ended_at + timedelta(hours=1),
            ).resume("r_replace_provider")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            with store.mutate("r_replace_provider") as owner:
                replacement = owner.read_attempt("review", 2)["attempt"][
                    "provider_replacement"
                ]
            self.assertEqual(replacement["certification_key_digest"], str(key.digest))
            self.assertEqual(replacement["provider"], "traex")
            self.assertEqual(replacement["model"], "GPT-5.6-Sol")
            self.assertEqual(
                driver.resolution["application"]["provider_replacement"],
                replacement,
            )

    def test_replace_provider_rejects_certified_tuple_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ended_at = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)
            certifications, key = _provider_certification(root, ended_at=ended_at)
            store = RunStore(root / "runs")
            store.create("r_replace_mismatch", request={}, run_context={})
            with store.mutate("r_replace_mismatch") as owner:
                owner.plan_attempt(
                    "review",
                    1,
                    {"role": "reviewer", "attempt_kind": "normal"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "provider_unavailable",
                        "allowed_resolutions": ["replace-provider"],
                        "resolution_target": {
                            "stage_id": "review",
                            "attempt_number": 1,
                            "next_attempt": {
                                "role": "reviewer",
                                "attempt_kind": "recovery",
                            },
                            "provider_profiles": {
                                "reviewer-read-only": {
                                    "provider": "traex",
                                    "model": "GPT-6-Astra",
                                    "permission_profile_digest": str(
                                        key.permission_profile_digest
                                    ),
                                }
                            },
                        },
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_replace_mismatch",
                request_id="replace_mismatch",
                action="resolve",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={
                    "blocking_state_seq": blocking.state_seq,
                    "resolution_type": "replace-provider",
                    "input": {
                        "provider": "traex",
                        "model": "GPT-6-Astra",
                        "permission_profile": "reviewer-read-only",
                        "certification_key_digest": str(key.digest),
                    },
                },
                caller={"pid": 42, "command": "resolve"},
                created_at="2026-11-18T11:06:00Z",
            )
            trace: list[str] = []

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    RetrySafeWorld(trace, stage_id="review", attempt_number=1),
                ),
                driver=CompletingDriver(trace),
                provider_certifications=certifications,
                now=lambda: ended_at + timedelta(hours=1),
            ).resume("r_replace_mismatch")

            self.assertEqual(result.exit_code, ExitCode.HUMAN_REQUIRED)
            self.assertEqual(
                result.events[-1]["reason_code"],
                "provider_replacement_mismatch",
            )
            self.assertNotIn(
                "review/2",
                store.inspect("r_replace_mismatch").snapshot.attempts,
            )

    def test_resume_persists_full_recovery_before_enabling_effects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_recovery", request={}, run_context={})
            with store.mutate("r_recovery") as owner:
                owner.commit(
                    "analysis_started",
                    data={"phase": "analysis"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            trace: list[str] = []
            recovery = RunRecovery(store, RecordingRecoveryWorld(trace))
            coordinator = ForegroundCoordinator(
                store,
                recovery=recovery,
                driver=CompletingDriver(trace),
            )

            result = coordinator.resume("r_recovery")

            self.assertEqual(result.exit_code, ExitCode.SUCCESS)
            self.assertEqual(result.events[-1]["event"], "run_succeeded")
            self.assertEqual(
                trace,
                [
                    "read_projection",
                    "fresh_core_snapshot",
                    "terminal_bindings",
                    "workspace",
                    "operations_artifacts",
                    "teardown",
                    "publish_projection",
                    "advance",
                ],
            )
            inspection = store.inspect("r_recovery")
            self.assertEqual(inspection.snapshot.phase, "succeeded")
            report_keys = [
                key
                for key in inspection.snapshot.loop_records
                if key.startswith("recovery/")
            ]
            self.assertEqual(len(report_keys), 1)
            report_event = next(
                index
                for index, event in enumerate(inspection.journal)
                if event["event_type"] == "bug_loop_recorded"
                and event["data"]["record_key"] == report_keys[0]
            )
            succeeded_event = next(
                index
                for index, event in enumerate(inspection.journal)
                if event["event_type"] == "run_succeeded"
            )
            self.assertLess(report_event, succeeded_event)

    def test_repeated_plain_resume_reports_original_blocking_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_repeat_blocked", request={}, run_context={})
            with store.mutate("r_repeat_blocked") as owner:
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

            first = ForegroundCoordinator(store).resume("r_repeat_blocked")
            second = ForegroundCoordinator(store).resume("r_repeat_blocked")

            for result in (first, second):
                event = result.events[-1]
                self.assertEqual(event["blocking_state_seq"], blocking.state_seq)
                self.assertEqual(
                    event["blocking_state_digest"], str(blocking.state_digest)
                )

    def test_resume_consumes_offline_cancel_and_finishes_empty_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            created = store.create("r_cancel_resume", request={}, run_context={})
            store.submit_control(
                "r_cancel_resume",
                request_id="cancel_offline",
                action="cancel",
                expected_state_seq=created.snapshot.state_seq,
                expected_state_digest=created.snapshot.state_digest,
                payload={"reason": "operator cancel"},
                caller={"pid": 42, "command": "cancel"},
                created_at="2026-11-18T10:06:00Z",
            )

            result = ForegroundCoordinator(store).resume("r_cancel_resume")

            self.assertEqual(result.exit_code, ExitCode.CANCELLED)
            self.assertEqual(result.events[-1]["event"], "run_cancelled")
            inspected = store.inspect("r_cancel_resume").snapshot
            self.assertEqual(inspected.phase, "cancelled")
            self.assertEqual(inspected.desired_action, "cancel_requested")
            self.assertEqual(
                inspected.controls["cancel_offline"]["disposition"], "accepted"
            )
            last = store.inspect("r_cancel_resume").journal[-1]
            self.assertEqual(last["event_type"], "run_cancelled")
            self.assertEqual(last["data"]["teardown_verified"], True)

    def test_cancel_with_unreconciled_attempt_stays_human_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_cancel_active", request={}, run_context={})
            with store.mutate("r_cancel_active") as owner:
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "test"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                blocking = owner.snapshot
            store.submit_control(
                "r_cancel_active",
                request_id="cancel_active",
                action="cancel",
                expected_state_seq=blocking.state_seq,
                expected_state_digest=blocking.state_digest,
                payload={},
                caller={"pid": 42, "command": "cancel"},
                created_at="2026-11-18T10:07:00Z",
            )

            result = ForegroundCoordinator(store).resume("r_cancel_active")

            self.assertEqual(result.exit_code, ExitCode.HUMAN_REQUIRED)
            self.assertEqual(result.events[-1]["event"], "human_required")
            snapshot = store.inspect("r_cancel_active").snapshot
            self.assertEqual(snapshot.phase, "human_required")
            self.assertEqual(snapshot.desired_action, "cancel_requested")
            last = store.inspect("r_cancel_active").journal[-1]
            self.assertEqual(last["data"]["reason_code"], "cancellation_recovery_required")
            self.assertNotEqual(last["data"].get("teardown_verified"), True)

    def test_cancel_with_historical_attempt_completes_after_recovery_teardown(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_cancel_reconciled", request={}, run_context={})
            with store.mutate("r_cancel_reconciled") as owner:
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "test"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                current = owner.snapshot
            store.submit_control(
                "r_cancel_reconciled",
                request_id="cancel_reconciled",
                action="cancel",
                expected_state_seq=current.state_seq,
                expected_state_digest=current.state_digest,
                payload={},
                caller={"pid": 42, "command": "cancel"},
                created_at="2026-11-18T10:10:00Z",
            )
            trace: list[str] = []
            coordinator = ForegroundCoordinator(
                store,
                recovery=RunRecovery(store, RecordingRecoveryWorld(trace)),
                driver=CompletingDriver(trace),
            )

            result = coordinator.resume("r_cancel_reconciled")

            self.assertEqual(result.exit_code, ExitCode.CANCELLED)
            self.assertEqual(result.events[-1]["event"], "run_cancelled")
            self.assertEqual(
                trace,
                [
                    "read_projection",
                    "fresh_core_snapshot",
                    "terminal_bindings",
                    "workspace",
                    "operations_artifacts",
                    "teardown",
                    "publish_projection",
                ],
            )
            snapshot = store.inspect("r_cancel_reconciled").snapshot
            self.assertEqual(snapshot.phase, "cancelled")
            self.assertEqual(snapshot.desired_action, "cancel_requested")

    def test_cancel_does_not_finish_while_controlled_activity_is_running(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_cancel_running", request={}, run_context={})
            with store.mutate("r_cancel_running") as owner:
                owner.plan_attempt(
                    "test",
                    1,
                    {"role": "test"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                current = owner.snapshot
            store.submit_control(
                "r_cancel_running",
                request_id="cancel_running",
                action="cancel",
                expected_state_seq=current.state_seq,
                expected_state_digest=current.state_digest,
                payload={},
                caller={"pid": 42, "command": "cancel"},
                created_at="2026-11-18T10:11:00Z",
            )
            trace: list[str] = []

            result = ForegroundCoordinator(
                store,
                recovery=RunRecovery(
                    store,
                    ActiveTeardownRecoveryWorld(trace),
                ),
                driver=CompletingDriver(trace),
            ).resume("r_cancel_running")

            self.assertEqual(result.exit_code, ExitCode.HUMAN_REQUIRED)
            self.assertEqual(result.events[-1]["event"], "human_required")
            snapshot = store.inspect("r_cancel_running").snapshot
            self.assertEqual(snapshot.phase, "human_required")
            self.assertEqual(snapshot.desired_action, "cancel_requested")

    def test_graceful_stop_requires_resume_without_requesting_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("r_stop", request={}, run_context={})
            coordinator = ForegroundCoordinator(store)

            with store.mutate("r_stop") as owner:
                owner.commit(
                    "analysis_started",
                    data={"phase": "analysis"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                result = coordinator.stop(owner, signal_name="SIGINT")

                self.assertEqual(result.exit_code, ExitCode.RESUME_REQUIRED)
                self.assertEqual(result.events[-1]["event"], "coordinator_stopped")
                self.assertEqual(owner.snapshot.phase, "analysis")
                self.assertEqual(owner.snapshot.desired_action, None)
                last = owner.read_journal_record(owner.snapshot.state_seq)
                self.assertEqual(last["event_type"], "coordinator_stopped")
                self.assertEqual(last["data"]["needs_resume"], True)

    def test_second_stop_signal_requests_immediate_process_exit(self) -> None:
        stop = StopController()

        self.assertEqual(stop.request("SIGTERM"), "graceful")
        self.assertEqual(stop.request("SIGINT"), "immediate")
        self.assertTrue(stop.stop_requested)


if __name__ == "__main__":
    unittest.main()
