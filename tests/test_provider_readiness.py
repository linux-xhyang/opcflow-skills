from __future__ import annotations

from dataclasses import replace
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from herdr_flow.agent_launcher import ProviderLaunchProfile
from herdr_flow.herdr_adapter import (
    HerdrAdapterError,
    StatusFacts,
    TerminalFacts,
    TerminalInterrupt,
)
from herdr_flow.herdr_connection import HerdrConnectionError
from herdr_flow.provider_readiness import (
    READINESS_PROBE_VERSION,
    ReadinessCase,
    ReadinessCaseResult,
    TraeReadinessProbe,
    TraeReadinessProbeSpec,
    ReadinessProbeReport,
)


class ProviderReadinessProbeTest(unittest.TestCase):
    def test_cli_readiness_mode_is_explicit_and_returns_typed_json(self) -> None:
        from herdr_flow.cli import _main
        from herdr_flow.provider_qualification_catalog import (
            ConfiguredReadinessResult,
        )

        cases = (
            self.result("granular-attempt", ready=False),
            self.result("granular-repository", ready=True),
            self.result("readonly-attempt", ready=False),
        )
        private_marker = "/private/operator/path/DO_NOT_RETAIN"
        secret_version = "0.216.0+SECRET-TOKEN-ABC123"
        configured = ConfiguredReadinessResult(
            role="analyzer",
            provider="traex",
            permission_profile="analyzer-read-only",
            core_version="0.1.21",
            core_schema_digest="sha256:" + "1" * 64,
            core_binary_digest="sha256:" + "5" * 64,
            provider_cli_version=secret_version,
            provider_binary_digest="sha256:" + "2" * 64,
            launch_profile_digest="sha256:" + "3" * 64,
            permission_profile_digest="sha256:" + "4" * 64,
            report=ReadinessProbeReport(
                cases=cases,
                diagnosis="attempt_cwd_incompatible",
                isolated_core=True,
                synthetic_repository=True,
                teardown_complete=True,
            ),
        )
        output = io.StringIO()
        with (
            patch(
                "herdr_flow.provider_qualification_catalog.probe_configured_trae_readiness",
                return_value=configured,
            ) as invoked,
            redirect_stdout(output),
        ):
            exit_code = _main(
                [
                    "doctor",
                    "providers",
                    "--readiness",
                    "--provider",
                    "traex",
                    "--profile",
                    "analyzer-read-only",
                    "--json",
                ]
            )

        payload = json.loads(output.getvalue())
        self.assertEqual(exit_code, 10)
        self.assertEqual(payload["schema"], "herdr-flow.trae-readiness-probe@2")
        self.assertEqual(payload["diagnosis"], "attempt_cwd_incompatible")
        self.assertEqual(len(payload["cases"]), 3)
        self.assertNotIn("argv", output.getvalue())
        self.assertNotIn("transcript", output.getvalue())
        self.assertNotIn(private_marker, output.getvalue())
        self.assertNotIn(secret_version, output.getvalue())
        self.assertEqual(payload["identity"]["provider_cli_version"], "unknown")
        self.assertEqual(
            payload["identity"]["core_binary_digest"], "sha256:" + "5" * 64
        )
        invoked.assert_called_once()

        unsafe = RuntimeError("redacted readiness failure")
        unsafe.reason_code = "secret_customer_alpha"
        failed_output = io.StringIO()
        with (
            patch(
                "herdr_flow.provider_qualification_catalog.probe_configured_trae_readiness",
                side_effect=unsafe,
            ),
            redirect_stdout(failed_output),
        ):
            failed_exit = _main(
                ["doctor", "providers", "--readiness", "--json"]
            )

        failed_payload = json.loads(failed_output.getvalue())
        self.assertEqual(failed_exit, 10)
        self.assertNotIn("secret_customer_alpha", failed_output.getvalue())
        self.assertNotIn("redacted readiness failure", failed_output.getvalue())
        self.assertEqual(
            failed_payload["reason_code"], "readiness_probe_unavailable"
        )

        unsafe_filter_output = io.StringIO()
        with (
            patch(
                "herdr_flow.provider_qualification_catalog.probe_configured_trae_readiness",
                side_effect=unsafe,
            ),
            redirect_stdout(unsafe_filter_output),
        ):
            _main(
                [
                    "doctor",
                    "providers",
                    "--readiness",
                    "--provider",
                    private_marker,
                    "--json",
                ]
            )

        self.assertNotIn(private_marker, unsafe_filter_output.getvalue())

    def test_matrix_changes_one_launch_dimension_and_contains_no_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            repository = root / "synthetic-repository"
            attempt = root / "attempt"
            repository.mkdir()
            attempt.mkdir()
            probe = self.probe(root, executable)

            cases = probe.build_cases(repository=repository, attempt=attempt)

            self.assertEqual(
                tuple(case.name for case in cases),
                (
                    "granular-attempt",
                    "granular-repository",
                    "readonly-attempt",
                ),
            )
            current, cwd_variant, permission_variant = cases
            self.assertEqual(current.permission_shape, "granular")
            self.assertEqual(cwd_variant.permission_shape, "granular")
            self.assertEqual(permission_variant.permission_shape, "read-only")
            self.assertEqual(current.cwd_kind, "attempt")
            self.assertEqual(cwd_variant.cwd_kind, "repository")
            self.assertEqual(permission_variant.cwd_kind, "attempt")
            self.assertEqual(current.working_directory, attempt.resolve())
            self.assertEqual(cwd_variant.working_directory, repository.resolve())
            self.assertEqual(permission_variant.working_directory, attempt.resolve())
            self.assertIn('default_permissions="herdr-flow-analyzer"', current.argv)
            self.assertIn(
                'default_permissions="herdr-flow-analyzer"', cwd_variant.argv
            )
            self.assertNotIn("--sandbox", current.argv)
            self.assertNotIn("--sandbox", cwd_variant.argv)
            self.assertEqual(
                permission_variant.argv[
                    permission_variant.argv.index("--sandbox") + 1
                ],
                "read-only",
            )
            for case in cases:
                self.assertNotIn("--add-dir", case.argv)
                self.assertNotIn("prompt", " ".join(case.argv).lower())
                self.assertEqual(case.argv[-1], "Task")

    def test_observation_uses_only_raw_launch_get_interrupt_and_kill(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            probe = self.probe(root, executable)
            case = ReadinessCase(
                name="granular-attempt",
                cwd_kind="attempt",
                permission_shape="granular",
                working_directory=root.resolve(),
                argv=(str(executable), "--no-daemon"),
            )
            initial = self.terminal(reported=False)
            ready = self.terminal(reported=True)
            killed = replace(
                ready,
                state="exited",
                status=None,
                status_facts=None,
                exit_code=0,
            )

            class FakeAdapter:
                def __init__(self):
                    self.calls = []

                def run_program(self, **kwargs):
                    self.calls.append(("run_program", kwargs))
                    return initial

                def get_terminal(self, terminal):
                    self.calls.append(("get_terminal", terminal))
                    return ready

                def interrupt_terminal(self, terminal, *, timeout):
                    self.calls.append(("interrupt_terminal", terminal, timeout))
                    return TerminalInterrupt(outcome="sent", key="ctrl-c")

                def kill_terminal(self, terminal):
                    self.calls.append(("kill_terminal", terminal))
                    return killed

                def send_terminal(self, *args, **kwargs):
                    raise AssertionError("readiness probe must never send text")

                def read_terminal(self, *args, **kwargs):
                    raise AssertionError("readiness probe must never retain transcript")

            adapter = FakeAdapter()
            ticks = iter((0.0, 0.0, 0.1))
            observed = probe.observe_case(
                adapter,
                case,
                environment={"TERM": "xterm-256color"},
                clock=lambda: next(ticks),
                sleeper=lambda _: None,
            )

            self.assertTrue(observed.ready)
            self.assertEqual(observed.reason_code, "ready")
            self.assertTrue(observed.reported)
            self.assertEqual(observed.app, "traecli")
            self.assertTrue(observed.killed)
            self.assertTrue(observed.terminal_stopped)
            self.assertEqual(
                [call[0] for call in adapter.calls],
                [
                    "run_program",
                    "get_terminal",
                    "interrupt_terminal",
                    "get_terminal",
                    "kill_terminal",
                ],
            )
            launch = adapter.calls[0][1]
            self.assertEqual(launch["argv"], case.argv)
            self.assertEqual(launch["cwd"], case.working_directory)
            self.assertNotIn("task", launch)

            class FailingGetAdapter(FakeAdapter):
                def get_terminal(self, terminal):
                    self.calls.append(("get_terminal", terminal))
                    raise HerdrConnectionError("typed Core observation failed")

            failing = FailingGetAdapter()
            error_ticks = iter((0.0, 0.0))
            recovered = probe.observe_case(
                failing,
                case,
                environment={"TERM": "xterm-256color"},
                clock=lambda: next(error_ticks),
                sleeper=lambda _: None,
            )

            self.assertEqual(recovered.reason_code, "readiness_observation_failed")
            self.assertTrue(recovered.killed)
            self.assertTrue(recovered.terminal_stopped)
            self.assertEqual(
                [call[0] for call in failing.calls],
                [
                    "run_program",
                    "get_terminal",
                    "interrupt_terminal",
                    "get_terminal",
                    "kill_terminal",
                ],
            )

            malformed_status = replace(
                ready,
                status_facts=replace(ready.status_facts, app="trae"),
            )

            class NonTraeAdapter(FakeAdapter):
                def run_program(self, **kwargs):
                    self.calls.append(("run_program", kwargs))
                    return malformed_status

            non_trae = NonTraeAdapter()
            rejected = probe.observe_case(
                non_trae,
                case,
                environment={"TERM": "xterm-256color"},
            )
            self.assertFalse(rejected.ready)
            self.assertEqual(rejected.reason_code, "readiness_fact_invalid")
            self.assertTrue(rejected.reported)

    def test_run_cleans_all_three_terminals_core_and_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            probe = self.probe(root, executable)
            ready = self.terminal(reported=True)
            stopped = replace(
                ready,
                state="exited",
                status=None,
                status_facts=None,
                exit_code=0,
            )

            class FakeConnection:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return None

            class FakeHarness:
                def __init__(self):
                    self.root = root / "isolated-core"
                    self.teardown = type(
                        "Teardown",
                        (),
                        {
                            "holder_stopped": False,
                            "socket_removed": False,
                            "root_removed": False,
                        },
                    )()
                    self.started = False

                def start(self):
                    self.root.mkdir()
                    self.started = True

                def connect(self):
                    return FakeConnection()

                def stop(self):
                    self.root.rmdir()
                    self.teardown.holder_stopped = True
                    self.teardown.socket_removed = True
                    self.teardown.root_removed = True

            class FakeAdapter:
                def __init__(self):
                    self.launches = 0
                    self.interrupts = 0
                    self.kills = 0

                def run_program(self, **kwargs):
                    self.launches += 1
                    return replace(ready, address=f"t{self.launches}")

                def get_terminal(self, terminal):
                    return replace(ready, address=terminal)

                def interrupt_terminal(self, terminal, *, timeout):
                    self.interrupts += 1
                    return TerminalInterrupt(outcome="sent", key="ctrl-c")

                def kill_terminal(self, terminal):
                    self.kills += 1
                    return replace(stopped, address=terminal)

                def send_terminal(self, *args, **kwargs):
                    raise AssertionError("readiness probe must never send text")

                def read_terminal(self, *args, **kwargs):
                    raise AssertionError("readiness probe must never retain transcript")

            harness = FakeHarness()
            adapter = FakeAdapter()
            with (
                patch(
                    "herdr_flow.provider_readiness.IsolatedCoreHarness",
                    return_value=harness,
                ),
                patch(
                    "herdr_flow.provider_readiness.HerdrAdapter.open",
                    return_value=adapter,
                ),
            ):
                report = probe.run()

            self.assertEqual(report.status, "ready")
            self.assertEqual(report.diagnosis, "current_shape_ready")
            self.assertEqual(len(report.cases), 3)
            self.assertEqual(adapter.launches, 3)
            self.assertEqual(adapter.interrupts, 3)
            self.assertEqual(adapter.kills, 3)
            self.assertTrue(report.teardown_complete)
            self.assertTrue(harness.started)
            self.assertFalse(harness.root.exists())
            self.assertFalse(probe.spec.workspace_root.joinpath("attempt").exists())
            self.assertFalse(
                probe.spec.workspace_root.joinpath("synthetic-repository").exists()
            )

            class FailingLaunchAdapter(FakeAdapter):
                def run_program(self, **kwargs):
                    self.launches += 1
                    raise HerdrAdapterError(
                        "protocol_invalid", "terminal identity unavailable"
                    )

            second_harness = FakeHarness()
            failing_launch = FailingLaunchAdapter()
            with (
                patch(
                    "herdr_flow.provider_readiness.IsolatedCoreHarness",
                    return_value=second_harness,
                ),
                patch(
                    "herdr_flow.provider_readiness.HerdrAdapter.open",
                    return_value=failing_launch,
                ),
            ):
                incomplete = probe.run()

            self.assertEqual(incomplete.status, "not_ready")
            self.assertEqual(incomplete.diagnosis, "readiness_probe_incomplete")
            self.assertEqual(failing_launch.launches, 3)
            self.assertTrue(incomplete.teardown_complete)
            self.assertTrue(
                all(not case.terminal_stopped for case in incomplete.cases)
            )

            class LostResponseAdapter(FakeAdapter):
                def run_program(self, **kwargs):
                    self.launches += 1
                    raise HerdrConnectionError("terminal.run response was lost")

                def resolve_terminal(self, labels):
                    raise HerdrConnectionError("original Core connection was lost")

            class FreshCleanupAdapter(FakeAdapter):
                def __init__(self):
                    super().__init__()
                    self.resolutions = 0

                def resolve_terminal(self, labels):
                    self.resolutions += 1
                    self.assert_labels = labels
                    return replace(ready, address=f"recovered-{self.resolutions}")

            recovery_harness = FakeHarness()
            lost_response = LostResponseAdapter()
            fresh_cleanup = FreshCleanupAdapter()
            with (
                patch(
                    "herdr_flow.provider_readiness.IsolatedCoreHarness",
                    return_value=recovery_harness,
                ),
                patch(
                    "herdr_flow.provider_readiness.HerdrAdapter.open",
                    side_effect=(
                        lost_response,
                        fresh_cleanup,
                        lost_response,
                        fresh_cleanup,
                        lost_response,
                        fresh_cleanup,
                    ),
                ),
            ):
                recovered_by_labels = probe.run()

            self.assertEqual(
                recovered_by_labels.diagnosis, "herdr_readiness_unavailable"
            )
            self.assertEqual(lost_response.launches, 3)
            self.assertEqual(fresh_cleanup.resolutions, 3)
            self.assertEqual(fresh_cleanup.interrupts, 3)
            self.assertEqual(fresh_cleanup.kills, 3)
            self.assertTrue(
                all(case.terminal_stopped for case in recovered_by_labels.cases)
            )
            self.assertEqual(
                fresh_cleanup.assert_labels["probe"], "readiness"
            )

            class PartialLaunchAdapter(FakeAdapter):
                def run_program(self, **kwargs):
                    self.launches += 1
                    raise HerdrAdapterError(
                        "launch_unavailable",
                        "partial terminal spawn",
                        facts={"address": f"partial-{self.launches}"},
                    )

            third_harness = FakeHarness()
            partial = PartialLaunchAdapter()
            with (
                patch(
                    "herdr_flow.provider_readiness.IsolatedCoreHarness",
                    return_value=third_harness,
                ),
                patch(
                    "herdr_flow.provider_readiness.HerdrAdapter.open",
                    return_value=partial,
                ),
            ):
                recovered_partial = probe.run()

            self.assertEqual(
                recovered_partial.diagnosis, "herdr_readiness_unavailable"
            )
            self.assertTrue(recovered_partial.teardown_complete)
            self.assertEqual(partial.interrupts, 3)
            self.assertEqual(partial.kills, 3)
            self.assertTrue(
                all(case.terminal_stopped for case in recovered_partial.cases)
            )

    def test_diagnosis_is_typed_and_fail_closed(self) -> None:
        base = self.result("granular-attempt", ready=False)
        repo = self.result("granular-repository", ready=False)
        readonly = self.result("readonly-attempt", ready=False)

        self.assertEqual(
            TraeReadinessProbe.diagnose((base, repo, readonly)),
            "herdr_readiness_unavailable",
        )
        self.assertEqual(
            TraeReadinessProbe.diagnose((base, replace(repo, ready=True), readonly)),
            "attempt_cwd_incompatible",
        )
        self.assertEqual(
            TraeReadinessProbe.diagnose(
                (base, repo, replace(readonly, ready=True))
            ),
            "granular_permissions_incompatible",
        )
        self.assertEqual(
            TraeReadinessProbe.diagnose(
                (base, replace(repo, ready=True), replace(readonly, ready=True))
            ),
            "multiple_launch_deltas",
        )
        self.assertEqual(
            TraeReadinessProbe.diagnose((replace(base, ready=True), repo, readonly)),
            "current_shape_ready",
        )
        self.assertEqual(
            TraeReadinessProbe.diagnose(
                (replace(base, terminal_stopped=False), repo, readonly)
            ),
            "readiness_probe_incomplete",
        )
        incomplete_report = ReadinessProbeReport(
            cases=(replace(base, ready=True),),
            diagnosis="current_shape_ready",
            isolated_core=True,
            synthetic_repository=True,
            teardown_complete=True,
        )
        self.assertEqual(incomplete_report.status, "not_ready")
        self.assertEqual(
            incomplete_report.to_record()["reason_code"],
            "readiness_probe_incomplete",
        )

    def test_public_record_contains_only_typed_non_secret_facts(self) -> None:
        marker = "/private/operator/path/DO_NOT_RETAIN"
        result = replace(
            self.result("granular-attempt", ready=False),
            reason_code=marker,
            status=marker,
            app=marker,
            terminal_state=marker,
            interrupt_outcome=marker,
        )
        record = result.to_record()
        payload = repr(record)

        self.assertEqual(record["schema"], READINESS_PROBE_VERSION + ".case")
        self.assertNotIn(marker, payload)
        self.assertNotIn("argv", payload)
        self.assertNotIn("environment", payload)
        self.assertNotIn("transcript", payload)
        self.assertNotIn("prompt", payload)
        self.assertEqual(record["reason_code"], "readiness_fact_invalid")
        self.assertIsNone(record["status"])
        self.assertIsNone(record["app"])
        self.assertEqual(record["terminal_state"], "unknown")
        self.assertEqual(record["interrupt_outcome"], "unknown")

    def test_public_record_exposes_only_the_canonical_traecli_identity(self) -> None:
        ready = self.result("granular-attempt", ready=True)

        canonical = replace(ready, app="traecli").to_record()
        legacy = replace(ready, app="trae").to_record()
        other = replace(ready, app="codex").to_record()

        self.assertEqual(canonical["app"], "traecli")
        self.assertIsNone(legacy["app"])
        self.assertIsNone(other["app"])

    @staticmethod
    def terminal(*, reported: bool) -> TerminalFacts:
        status = StatusFacts(
            state="idle",
            kind=None,
            message=None,
            progress=None,
            app="traecli",
            title=None,
            raw={},
        )
        return TerminalFacts(
            address="t7",
            name="hf-ready-current",
            template=None,
            parent=None,
            labels={"probe": "readiness"},
            state="running",
            status="idle",
            status_facts=status,
            turn=0,
            reported=reported,
            exit_code=None,
            reason=None,
            raw={},
        )

    @staticmethod
    def result(name: str, *, ready: bool) -> ReadinessCaseResult:
        return ReadinessCaseResult(
            name=name,
            cwd_kind="repository" if "repository" in name else "attempt",
            permission_shape="read-only" if "readonly" in name else "granular",
            ready=ready,
            reason_code="ready" if ready else "readiness_timeout",
            reported=ready,
            status="idle" if ready else None,
            app="traecli" if ready else None,
            terminal_state="running",
            exit_code=None,
            interrupt_outcome="sent",
            killed=True,
            terminal_stopped=True,
            command_digest="sha256:" + "1" * 64,
        )

    @staticmethod
    def probe(root: Path, executable: Path) -> TraeReadinessProbe:
        profile = ProviderLaunchProfile(
            provider="traex",
            executable=executable,
            model="GPT-5.6-Sol",
            launch_profile="embedded-herdr",
            permission_profile="analyzer-read-only",
            sandbox="workspace-write",
            permission_mode="default",
            approval_policy="never",
            allowed_tools=("Read", "Grep", "Glob"),
            disallowed_tools=("Write", "Edit", "Bash", "Agent", "Task"),
            credential_environment=(),
            automatic_eligible=True,
        )
        trae_home = root / "trae-home"
        trae_home.mkdir(exist_ok=True)
        return TraeReadinessProbe(
            TraeReadinessProbeSpec(
                hc_executable=root / "hc",
                profile=profile,
                trae_home=trae_home,
                workspace_root=root / "qualification-workspace",
                timeout_seconds=1.0,
            )
        )


if __name__ == "__main__":
    unittest.main()
