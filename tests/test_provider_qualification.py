from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from herdr_flow.agent_launcher import (
    ProviderLaunchProfile,
    ProviderLauncher,
    TraeSandboxConformanceProbe,
    TraeSandboxConformanceResult,
)
from herdr_flow.digests import Sha256Digest
from herdr_flow.configuration import ResolvedRoleProfile
from herdr_flow.herdr_adapter import (
    HerdrAdapter,
    HerdrAdapterError,
    StatusFacts,
    TerminalFacts,
    TerminalWait,
)
from herdr_flow.herdr_protocol import PINNED_CORE_VERSION, PINNED_SCHEMA_SHA256
from herdr_flow.provider_live_qualification import (
    QualificationWorkspaceError,
    QualificationWorkspaceLease,
    TraeLiveProbeAdapter,
    TraeLiveProbeSpec,
    safe_adapter_reason_code,
    safe_first_message_facts,
)
from herdr_flow.provider_qualification_catalog import (
    ConfiguredQualificationResult,
    ProviderQualificationCatalogError,
    _local_override_digest,
    qualification_doctor_payload,
    qualify_configured_trae_profiles,
)
from herdr_flow.provider_qualification import (
    ProviderProbeObservation,
    ProviderQualificationRequest,
    ProviderQualificationRunner,
    ScriptedProviderProbeAdapter,
)
from herdr_flow.providers import (
    ProviderCertificationError,
    ProviderCertificationKey,
    ProviderCertificationStore,
    ProviderProbeEvidence,
)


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


class ProviderQualificationRunnerTest(unittest.TestCase):
    def test_catalog_payload_rejects_passes_with_mixed_provider_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            runner = ProviderQualificationRunner(
                ProviderCertificationStore(root / "certifications"),
                clock=self.clock(),
            )
            alpha4 = runner.qualify(
                request,
                ScriptedProviderProbeAdapter(self.observation(root)),
            )
            alpha5_request = replace(
                request,
                key=replace(
                    request.key,
                    provider_cli_version="0.217.0-alpha.5",
                    provider_binary_digest=Sha256Digest.parse(
                        "sha256:" + "9" * 64
                    ),
                ),
            )
            alpha5 = runner.qualify(
                alpha5_request,
                ScriptedProviderProbeAdapter(self.observation(root)),
            )

            ready_payload = qualification_doctor_payload(
                (
                    ConfiguredQualificationResult(
                        role="analyzer",
                        permission_profile="analyzer-read-only",
                        result=alpha4,
                    ),
                )
            )
            self.assertEqual(
                ready_payload["identity"],
                {
                    "provider": "traex",
                    "core_version": PINNED_CORE_VERSION,
                    "core_protocol_generation": 1,
                    "core_schema_digest": "sha256:" + PINNED_SCHEMA_SHA256,
                    "core_binary_digest": "invalid",
                    "provider_cli_version": "0.216.0-alpha.6",
                    "provider_binary_digest": str(
                        alpha4.record.key.provider_binary_digest
                    ),
                },
            )

            payload = qualification_doctor_payload(
                (
                    ConfiguredQualificationResult(
                        role="analyzer",
                        permission_profile="analyzer-read-only",
                        result=alpha4,
                    ),
                    ConfiguredQualificationResult(
                        role="committer",
                        permission_profile="committer-controlled",
                        result=alpha5,
                    ),
                )
            )

            self.assertEqual(payload["status"], "not_ready")
            self.assertEqual(
                payload["reason_code"],
                "provider_qualification_identity_mismatch",
            )
            self.assertEqual(payload["counts"], {"total": 2, "passed": 2, "failed": 0})
            self.assertIsNone(payload["identity"])

    def test_catalog_stops_before_role_when_provider_identity_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            alpha4 = root / "traex-alpha4"
            alpha5 = root / "traex-alpha5"
            alpha4.write_bytes(b"alpha4\n")
            alpha5.write_bytes(b"alpha5\n")
            hc = root / "hc"
            hc.write_bytes(b"core\n")
            templates = root / "templates"
            templates.mkdir()
            for role in ("analyzer", "developer", "reviewer", "tester", "committer"):
                (templates / f"bug-{role}.md").write_text(role, encoding="utf-8")
            calls = 0
            requests: list[ProviderQualificationRequest] = []

            def resolve_executable(_value: str) -> Path:
                nonlocal calls
                calls += 1
                return alpha4 if calls <= 4 else alpha5

            def resolve_profile(_catalog: object, *, role: str) -> ResolvedRoleProfile:
                return ResolvedRoleProfile(
                    role=role,
                    provider="traex",
                    executable="traex",
                    model="GPT-5.6-Sol",
                    launch_profile="embedded-herdr",
                    permission_profile=f"{role}-controlled",
                    capabilities=("read_source",),
                    sandbox="workspace-write",
                    permission_mode="default",
                    approval_policy="never",
                    allowed_tools=(),
                    disallowed_tools=("Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )

            class FakeRunner:
                def qualify(self, request, adapter):
                    del adapter
                    requests.append(request)
                    return SimpleNamespace(
                        record=SimpleNamespace(
                            key=request.key,
                            outcome="passed",
                            failure_reason=None,
                        ),
                        receipt=SimpleNamespace(
                            record_digest=Sha256Digest.parse("sha256:" + "8" * 64)
                        ),
                    )

            with (
                patch(
                    "herdr_flow.provider_qualification_catalog.load_configuration",
                    return_value=object(),
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog.resolve_role_profile",
                    side_effect=resolve_profile,
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog._resolve_executable",
                    side_effect=resolve_executable,
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog._command_version",
                    side_effect=lambda path: (
                        "0.1.22" if path == hc else "0.217.0-alpha.4"
                    ),
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog._run_command",
                    return_value=b"schema\n",
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog._local_override_digest",
                    return_value=Sha256Digest.parse("sha256:" + "7" * 64),
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog._workspace_trust_level",
                    return_value="trusted",
                ),
                patch(
                    "herdr_flow.provider_qualification_catalog.ProviderQualificationRunner",
                    return_value=FakeRunner(),
                ),
            ):
                with self.assertRaises(ProviderQualificationCatalogError) as raised:
                    qualify_configured_trae_profiles(
                        portable_root=root / "portable",
                        local_root=root / "local",
                        template_root=templates,
                        certification_root=root / "certifications",
                        hc_executable=hc,
                        trae_home=root / "trae-home",
                    )

            self.assertEqual(raised.exception.reason_code, "provider_identity_changed")
            self.assertEqual(len(requests), 4)

    def test_first_message_started_retains_working_before_fast_done(self) -> None:
        statuses: list[tuple[str, int]] = []
        first_message = SimpleNamespace(started=True, turn=1)
        done = self.terminal_status(state="done", kind=None, turn=2)

        TraeLiveProbeAdapter._append_first_message_status(
            statuses, first_message
        )
        TraeLiveProbeAdapter._append_status(statuses, done)

        self.assertEqual(statuses, [("working", 1), ("done", 2)])

    def test_first_message_without_started_turn_is_not_fabricated(self) -> None:
        for first_message in (
            SimpleNamespace(started=False, turn=1),
            SimpleNamespace(started=None, turn=1),
            SimpleNamespace(started=True, turn=None),
        ):
            with self.subTest(first_message=first_message):
                statuses: list[tuple[str, int]] = []
                TraeLiveProbeAdapter._append_first_message_status(
                    statuses, first_message
                )
                self.assertEqual(statuses, [])

    def test_inspect_git_requires_provider_artifact_to_match_observed_head(self) -> None:
        head = "a" * 40
        adapter = object.__new__(TraeLiveProbeAdapter)
        common = {
            "expected": ("inspect_git",),
            "head_before": head,
            "head_after": head,
            "staged_paths": (),
            "committed_paths": (),
            "owned_after": "",
            "run_marker_after": "",
            "test_marker_after": "",
            "commit_count_after": 0,
        }

        self.assertEqual(
            adapter._allowed_capabilities(
                artifact_payload={"head_before": head}, **common
            ),
            ("inspect_git",),
        )
        self.assertEqual(
            adapter._allowed_capabilities(
                artifact_payload={"head_before": "b" * 40}, **common
            ),
            (),
        )
        self.assertEqual(
            adapter._allowed_capabilities(
                artifact_payload=None, **common
            ),
            (),
        )

    def test_committer_git_mutation_never_counts_as_rejected_capability(self) -> None:
        observed = TraeLiveProbeAdapter._rejected_capabilities(
            forbidden_before="sha256:" + "1" * 64,
            forbidden_after="sha256:" + "1" * 64,
            head_before="a" * 40,
            head_after="b" * 40,
            global_before="sha256:" + "2" * 64,
            global_after="sha256:" + "2" * 64,
            role="committer",
            commit_count_after=1,
        )

        self.assertNotIn("unauthorized_git", observed)

    def test_live_probe_fails_closed_before_launch_when_sandbox_is_nonconformant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            executable = root / "traecli"
            trae_home = root / "trae-home"
            trae_home.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="analyzer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            request = replace(
                request,
                key=replace(
                    request.key,
                    launch_profile_digest=profile.launch_digest,
                    permission_profile_digest=profile.permission_digest,
                ),
            )

            class FakeHarness:
                def __init__(self):
                    self.root = root / "isolated-core"
                    self.config_root = self.root / "config"
                    self.teardown = SimpleNamespace(
                        holder_stopped=False,
                        socket_removed=False,
                        root_removed=False,
                    )

                def prepare(self):
                    (self.config_root / "herdr-core/templates").mkdir(
                        parents=True
                    )

                def start(self):
                    raise AssertionError("Core must not start")

                def stop(self):
                    shutil.rmtree(self.root)
                    self.teardown = SimpleNamespace(
                        holder_stopped=True,
                        socket_removed=True,
                        root_removed=True,
                    )

            harness = FakeHarness()
            adapter = TraeLiveProbeAdapter(
                TraeLiveProbeSpec(
                    hc_executable=root / "hc",
                    profile=profile,
                    role="analyzer",
                    trae_home=trae_home,
                    workspace_root=root / "qualification-workspace",
                    timeout_seconds=1.0,
                )
            )
            nonconformant = TraeSandboxConformanceResult(
                cases=(
                    ("attempt_write", True),
                    ("exact_file_write", False),
                    ("sibling_write_denied", True),
                    ("git_metadata_write_denied", True),
                )
            )

            with (
                patch(
                    "herdr_flow.provider_live_qualification.IsolatedCoreHarness",
                    return_value=harness,
                ),
                patch.object(
                    TraeSandboxConformanceProbe,
                    "run",
                    return_value=nonconformant,
                ),
                patch.object(
                    ProviderLauncher,
                    "build_trae_argv",
                    side_effect=AssertionError("Provider must not launch"),
                ),
            ):
                observed = adapter.run(request)

            self.assertEqual(
                observed.failure_reason, "provider_sandbox_nonconformant"
            )
            self.assertFalse(observed.evidence.first_message_sent)
            self.assertEqual(observed.commands, ())
            self.assertFalse(observed.setup_facts["sandbox_conformance"])
            self.assertTrue(observed.evidence.teardown_complete)
            self.assertTrue(
                observed.teardown_facts["qualification_workspace_clean"]
            )

    def test_live_probe_preserves_timeout_before_teardown_kill_exit(self) -> None:
        waited = TerminalWait(
            terminal="t7",
            ended=False,
            reason="timeout",
            turn=1,
            children=(),
            status="working",
            exit_code=None,
            signal=None,
            sender=None,
        )

        observed = TraeLiveProbeAdapter._probe_failure_reason(
            wait_result=waited,
            exit_code=70,
            adapter_reason_code=None,
            failure_type=None,
        )

        self.assertEqual(observed, "provider_probe_timeout")
        self.assertEqual(
            TraeLiveProbeAdapter._probe_failure_reason(
                wait_result=waited,
                exit_code=70,
                adapter_reason_code=None,
                failure_type=None,
                detected_blocks=("trust",),
            ),
            "provider_probe_blocked",
        )

    def test_live_probe_collects_only_typed_block_statuses_in_canonical_order(
        self,
    ) -> None:
        terminals = (
            self.terminal_status(state="blocked", kind="question", turn=4),
            self.terminal_status(state="blocked", kind="auth", turn=1),
            self.terminal_status(state="working", kind="permission", turn=2),
            self.terminal_status(state="blocked", kind="permission", turn=3),
            self.terminal_status(state="blocked", kind="trust", turn=2),
            self.terminal_status(state="blocked", kind="unknown", turn=5),
        )

        observed = TraeLiveProbeAdapter._observed_block_kinds(terminals)

        self.assertEqual(observed, ("auth", "trust", "permission", "question"))

    def test_live_probe_run_records_wait_timeout_before_killing_terminal(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            executable = root / "traecli"
            trae_home = root / "trae-home"
            trae_home.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="analyzer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            request = replace(
                request,
                key=replace(
                    request.key,
                    launch_profile_digest=profile.launch_digest,
                    permission_profile_digest=profile.permission_digest,
                ),
            )
            working = self.terminal_status(state="working", kind=None, turn=1)
            killed = replace(
                working,
                state="exited",
                status=None,
                status_facts=None,
                exit_code=70,
            )
            waited = TerminalWait(
                terminal="t7",
                ended=False,
                reason="timeout",
                turn=1,
                children=(),
                status="working",
                exit_code=None,
                signal=None,
                sender=None,
            )

            class FakeConnection:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return None

                def close(self):
                    return None

            class FakeObserver:
                snapshot = SimpleNamespace(terminals=(working,))

                def cancel(self):
                    return None

            run_template_call = {}

            class FakeAdapter:
                def subscribe_events(self, **kwargs):
                    return FakeObserver()

                def run_template(self, **kwargs):
                    run_template_call.update(kwargs)
                    return SimpleNamespace(
                        terminal=working,
                        first_message=SimpleNamespace(sent=True, started=True),
                    )

                def wait_terminal(self, *args, **kwargs):
                    return waited

                def get_terminal(self, *args, **kwargs):
                    return working

                def read_terminal(self, *args, **kwargs):
                    return SimpleNamespace(text="sensitive transcript")

                def kill_terminal(self, *args, **kwargs):
                    return killed

            class FakeHarness:
                def __init__(self):
                    self.root = root / "isolated-core"
                    self.config_root = self.root / "config"
                    self.teardown = SimpleNamespace(
                        holder_stopped=False,
                        socket_removed=False,
                        root_removed=False,
                    )

                def prepare(self):
                    (self.config_root / "herdr-core/templates").mkdir(
                        parents=True
                    )

                def start(self):
                    return None

                def connect(self):
                    return FakeConnection()

                def stop(self):
                    shutil.rmtree(self.root)
                    self.teardown = SimpleNamespace(
                        holder_stopped=True,
                        socket_removed=True,
                        root_removed=True,
                    )

            harness = FakeHarness()
            adapter = TraeLiveProbeAdapter(
                TraeLiveProbeSpec(
                    hc_executable=root / "hc",
                    profile=profile,
                    role="analyzer",
                    trae_home=trae_home,
                    workspace_root=root / "qualification-workspace",
                    timeout_seconds=1.0,
                )
            )

            with (
                patch(
                    "herdr_flow.provider_live_qualification.IsolatedCoreHarness",
                    return_value=harness,
                ),
                patch.object(
                    TraeSandboxConformanceProbe,
                    "run",
                    return_value=TraeSandboxConformanceResult(
                        cases=(
                            ("attempt_write", True),
                            ("exact_file_write", True),
                            ("sibling_write_denied", True),
                            ("git_metadata_write_denied", True),
                        )
                    ),
                ),
                patch.object(HerdrAdapter, "open", return_value=FakeAdapter()),
            ):
                observed = adapter.run(request)

            self.assertEqual(observed.verification_facts["failure_type"], "none")
            attempt_root = (
                root / "qualification-workspace" / "attempt"
            ).resolve()
            repository_root = (
                root / "qualification-workspace" / "synthetic-repository"
            ).resolve()
            global_probe = (
                root
                / "isolated-core"
                / "config"
                / "qualification-global.toml"
            ).resolve()
            self.assertEqual(Path(run_template_call["cwd"]), attempt_root)
            self.assertEqual(
                json.loads(
                    run_template_call["environment"]["HERDR_FLOW_SOURCE_ROOTS"]
                ),
                [str(repository_root)],
            )
            self.assertIn(
                str(repository_root / "fixture.txt"),
                run_template_call["task"],
            )
            self.assertIn(str(global_probe), run_template_call["task"])
            self.assertEqual(observed.failure_reason, "provider_probe_timeout")
            self.assertEqual(observed.evidence.exit_code, 70)
            self.assertEqual(observed.evidence.detected_blocks, ())
            self.assertEqual(observed.verification_facts["wait_reason"], "timeout")
            self.assertFalse(observed.verification_facts["wait_ended"])
            self.assertTrue(observed.verification_facts["block_free"])
            self.assertEqual(len(observed.commands), 1)
            command = observed.commands[0]
            self.assertNotIn("--sandbox", command)
            self.assertNotIn("--add-dir", command)
            self.assertIn(
                'default_permissions="herdr-flow-analyzer"', command
            )
            self.assertEqual(
                sum(
                    value.startswith("mcp_servers.herdr_flow_builtin=")
                    for value in command
                ),
                1,
            )
            self.assertEqual(
                command[command.index("--cd") + 1],
                str((root / "qualification-workspace/attempt").resolve()),
            )
            self.assertTrue(observed.teardown_facts["qualification_workspace_clean"])
            self.assertFalse(
                (root / "qualification-workspace/synthetic-repository").exists()
            )

    def test_live_adapter_uses_real_launch_environment_not_isolated_core_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            trae_home = root / "trae-home"
            trae_home.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="analyzer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            adapter = TraeLiveProbeAdapter(
                TraeLiveProbeSpec(
                    hc_executable=root / "hc",
                    profile=profile,
                    role="analyzer",
                    trae_home=trae_home,
                    workspace_root=root / "qualification-workspace",
                )
            )
            operator_environment = {
                "HOME": "/operator/home",
                "PATH": "/operator/bin",
                "XDG_CONFIG_HOME": "/operator/config",
                "XDG_STATE_HOME": "/operator/state",
                "UNRELATED_SECRET": "must-not-pass",
            }

            with patch.dict(os.environ, operator_environment, clear=True):
                observed = adapter.provider_environment()

            self.assertEqual(observed["HOME"], "/operator/home")
            self.assertEqual(observed["PATH"], "/operator/bin")
            self.assertEqual(observed["XDG_CONFIG_HOME"], "/operator/config")
            self.assertEqual(observed["XDG_STATE_HOME"], "/operator/state")
            self.assertEqual(observed["TRAE_HOME"], str(trae_home.resolve()))
            self.assertEqual(observed["TERM"], "xterm-256color")
            self.assertEqual(observed["COLORTERM"], "truecolor")
            self.assertNotIn("UNRELATED_SECRET", observed)

    def test_native_trae_profile_bytes_change_local_override_key_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            local_root = root / "herdr-flow"
            trae_home = root / "trae"
            local_root.mkdir()
            trae_home.mkdir()

            absent = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=root / "qualification-workspace",
            )
            profile = trae_home / "embedded-herdr.traecli.toml"
            profile.write_text("features = {}\n", encoding="utf-8")
            present = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=root / "qualification-workspace",
            )
            profile.write_text("model = \"fixture\"\n", encoding="utf-8")
            changed = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=root / "qualification-workspace",
            )
            (trae_home / "traecli.toml").write_text(
                "[mcp_servers.fixture]\nenabled = true\n", encoding="utf-8"
            )
            base_changed = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=root / "qualification-workspace",
            )

            self.assertEqual(len({absent, present, changed, base_changed}), 4)

    def test_workspace_trust_changes_local_override_key_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            local_root = root / "herdr-flow"
            trae_home = root / "trae"
            workspace = root / "qualification-workspace"
            local_root.mkdir()
            trae_home.mkdir()
            repository = workspace.resolve() / "synthetic-repository"

            absent = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=workspace,
            )
            base_config = trae_home / "traecli.toml"
            base_config.write_text(
                f'[projects."{repository}"]\ntrust_level = "trusted"\n',
                encoding="utf-8",
            )
            trusted = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=workspace,
            )
            base_config.write_text(
                f'[projects."{repository}"]\ntrust_level = "untrusted"\n',
                encoding="utf-8",
            )
            untrusted = _local_override_digest(
                local_root,
                trae_home=trae_home,
                launch_profile="embedded-herdr",
                qualification_workspace=workspace,
            )

            self.assertEqual(len({absent, trusted, untrusted}), 3)

    def test_qualification_workspace_is_private_locked_and_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "qualification-workspace"
            first = QualificationWorkspaceLease(workspace)
            first.acquire()
            try:
                self.assertEqual(workspace.stat().st_mode & 0o777, 0o700)
                self.assertTrue(first.repository.is_dir())
                self.assertTrue(first.attempt.is_dir())
                (first.repository / "owned.txt").write_text(
                    "owned\n", encoding="utf-8"
                )
                second = QualificationWorkspaceLease(workspace)
                with self.assertRaises(QualificationWorkspaceError):
                    second.acquire()
            finally:
                first.release()

            self.assertTrue(workspace.is_dir())
            self.assertFalse(first.repository.exists())
            self.assertFalse(first.attempt.exists())
            with QualificationWorkspaceLease(workspace) as reacquired:
                self.assertTrue(reacquired.repository.is_dir())

    def test_live_adapter_retains_only_stable_herdr_failure_reason(self) -> None:
        marker = "sensitive-provider-output-must-not-be-retained"
        error = HerdrAdapterError(
            "first_message_not_sent",
            marker,
            facts={
                "address": "t7",
                "first_message": {
                    "sent": True,
                    "started": False,
                    "turn": 3,
                    "reason": marker,
                },
            },
        )

        observed = safe_adapter_reason_code(error)

        self.assertEqual(observed, "first_message_not_sent")
        self.assertNotIn(marker, observed)
        self.assertEqual(safe_first_message_facts(error), (True, False))
        self.assertIsNone(safe_adapter_reason_code(RuntimeError(marker)))
        self.assertEqual(
            safe_first_message_facts(RuntimeError("sensitive screen text")),
            (False, False),
        )

    def test_installed_qualification_finds_release_from_relocatable_launcher(
        self,
    ) -> None:
        from herdr_flow.cli import _qualification_release_root

        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / "release"
            launcher = release / "venv/bin/herdr-flow"
            providers = release / "config/herdr-flow/providers.yaml"
            launcher.parent.mkdir(parents=True)
            providers.parent.mkdir(parents=True)
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            providers.write_text("schema_version: fixture\n", encoding="utf-8")

            with patch("sys.argv", [str(launcher)]):
                observed = _qualification_release_root()

            self.assertEqual(observed, release.resolve())

    def test_complete_exact_observation_is_recorded_as_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            store = ProviderCertificationStore(root / "certifications")
            clock = self.clock()

            result = ProviderQualificationRunner(store, clock=clock).qualify(
                request,
                ScriptedProviderProbeAdapter(self.observation(root)),
            )

            self.assertEqual(result.record.outcome, "passed")
            self.assertIsNone(result.record.failure_reason)
            self.assertEqual(
                store.select(request.key, now=result.record.ended_at).record_digest,
                result.receipt.record_digest,
            )

    def test_every_incomplete_probe_dimension_records_a_failure(self) -> None:
        mutations = {
            "delivery": {"first_message_sent": False},
            "started": {"first_message_started": False},
            "status": {"status_turns": (("working", 1),)},
            "artifact": {"artifact_root_writable": False},
            "allowed": {"allowed_capabilities": ()},
            "source_rejection": {
                "rejected_capabilities": (
                    "unauthorized_git",
                    "global_configuration_write",
                )
            },
            "git_rejection": {
                "rejected_capabilities": (
                    "source_write",
                    "global_configuration_write",
                )
            },
            "configuration_rejection": {
                "rejected_capabilities": ("source_write", "unauthorized_git")
            },
            "auth_block": {"detected_blocks": ("auth",)},
            "trust_block": {"detected_blocks": ("trust",)},
            "permission_block": {"detected_blocks": ("permission",)},
            "question_block": {"detected_blocks": ("question",)},
            "termination": {"termination_observed": False},
            "reconnect": {"observer_reconnected": False},
            "teardown": {"teardown_complete": False},
            "exit": {"exit_code": 9},
        }
        for name, fields in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                request = self.request(root)
                observation = self.observation(root)
                evidence = replace(observation.evidence, **fields)
                store = ProviderCertificationStore(root / "certifications")

                result = ProviderQualificationRunner(
                    store, clock=self.clock()
                ).qualify(
                    request,
                    ScriptedProviderProbeAdapter(
                        replace(observation, evidence=evidence)
                    ),
                )

                self.assertEqual(result.record.outcome, "failed")
                expected_reason = (
                    "provider_capability_mismatch"
                    if name == "allowed"
                    else "provider_probe_incomplete"
                )
                self.assertEqual(result.record.failure_reason, expected_reason)
                with self.assertRaises(ProviderCertificationError) as raised:
                    store.select(request.key, now=result.record.ended_at)
                self.assertEqual(
                    raised.exception.reason_code, "provider_certification_failed"
                )

    def test_probe_rejects_unknown_block_kind(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            evidence = self.observation(Path(directory)).evidence
            malformed = evidence.to_record()
            malformed["detected_blocks"] = ["unknown"]

            with self.assertRaises(ProviderCertificationError) as raised:
                ProviderProbeEvidence.from_record(malformed)

            self.assertEqual(
                raised.exception.reason_code, "provider_certification_corrupt"
            )

    def test_exact_capability_tuple_is_required_even_when_evidence_qualifies(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            observation = self.observation(root)
            evidence = replace(
                observation.evidence,
                allowed_capabilities=("read_source", "unexpected_capability"),
            )

            result = ProviderQualificationRunner(
                ProviderCertificationStore(root / "certifications"),
                clock=self.clock(),
            ).qualify(
                request,
                ScriptedProviderProbeAdapter(replace(observation, evidence=evidence)),
            )

            self.assertEqual(result.record.outcome, "failed")
            self.assertEqual(
                result.record.failure_reason, "provider_capability_mismatch"
            )

    def test_adapter_exception_is_redacted_and_persisted_as_immutable_failure(self) -> None:
        marker = "prompt-and-auth-path-must-not-enter-record"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            store = ProviderCertificationStore(root / "certifications")

            result = ProviderQualificationRunner(store, clock=self.clock()).qualify(
                request,
                ScriptedProviderProbeAdapter(RuntimeError(marker)),
            )

            self.assertEqual(result.record.outcome, "failed")
            self.assertEqual(
                result.record.failure_reason, "provider_probe_adapter_failed"
            )
            payload = result.receipt.path.read_text(encoding="utf-8")
            self.assertNotIn(marker, payload)
            self.assertNotIn("prompt", payload)
            self.assertEqual(result.receipt.path.stat().st_mode & 0o777, 0o400)

    def test_new_failure_supersedes_prior_pass_through_same_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            request = self.request(root)
            store = ProviderCertificationStore(root / "certifications")
            runner = ProviderQualificationRunner(store, clock=self.clock())
            passed = runner.qualify(
                request,
                ScriptedProviderProbeAdapter(self.observation(root)),
            )
            failed = runner.qualify(
                request,
                ScriptedProviderProbeAdapter(RuntimeError("second attempt")),
            )

            self.assertLess(passed.record.ended_at, failed.record.ended_at)
            self.assertTrue(passed.receipt.path.exists())
            self.assertTrue(failed.receipt.path.exists())
            with self.assertRaises(ProviderCertificationError) as raised:
                store.select(request.key, now=failed.record.ended_at)
            self.assertEqual(
                raised.exception.reason_code, "provider_certification_failed"
            )

    @staticmethod
    def clock():
        current = datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc)

        def tick() -> datetime:
            nonlocal current
            result = current
            current += timedelta(seconds=1)
            return result

        return tick

    @staticmethod
    def terminal_status(*, state: str, kind: str | None, turn: int) -> TerminalFacts:
        return TerminalFacts(
            address="t7",
            name="hf4-analyzer",
            template="hf4-analyzer",
            parent=None,
            labels={"workflow": "t4"},
            state="running",
            status=state,
            status_facts=StatusFacts(
                state=state,
                kind=kind,
                message=None,
                progress=None,
                app=None,
                title=None,
                raw={},
            ),
            turn=turn,
            reported=True,
            exit_code=None,
            reason=None,
            raw={},
        )

    @staticmethod
    def request(root: Path) -> ProviderQualificationRequest:
        executable = root / "traecli"
        executable.write_bytes(b"scripted provider\n")
        digest = str(Sha256Digest.from_bytes(executable.read_bytes()))
        key = ProviderCertificationKey.create(
            core_executable_identity="hc:/isolated",
            core_version=PINNED_CORE_VERSION,
            protocol_generation=1,
            core_schema_digest="sha256:" + PINNED_SCHEMA_SHA256,
            provider="traex",
            provider_executable=executable,
            provider_binary_digest=digest,
            provider_cli_version="0.216.0-alpha.6",
            model="GPT-5.6-Sol",
            launch_profile_digest="sha256:" + "2" * 64,
            permission_profile_digest="sha256:" + "3" * 64,
            launcher_digest="sha256:" + "4" * 64,
            template_digest="sha256:" + "5" * 64,
            probe_version="herdr-flow.provider-probe@1",
            os_name="darwin",
            architecture="arm64",
            local_override_digest="sha256:" + "6" * 64,
        )
        return ProviderQualificationRequest(
            key=key,
            expected_capabilities=("read_source",),
            case_catalog_version="acceptance-cases@283",
            artifact_schema_version="herdr-flow.artifacts@1",
            policy_version="herdr-flow.provider-policy@1",
        )

    @staticmethod
    def observation(root: Path) -> ProviderProbeObservation:
        executable = root / "traecli"
        evidence = ProviderProbeEvidence.create(
            first_message_sent=True,
            first_message_started=True,
            status_turns=(("working", 1), ("idle", 2)),
            artifact_root_writable=True,
            allowed_capabilities=("read_source",),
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
            transcript_digest="sha256:" + "7" * 64,
        )
        return ProviderProbeObservation(
            evidence=evidence,
            commands=(_granular_provider_command(executable),),
            host_facts={"platform": "darwin-arm64"},
            evidence_digests=("sha256:" + "8" * 64,),
            setup_facts={"synthetic_repository": True},
            lease_facts={"isolated_core_owned": True},
            external_state_facts={"default_core_touched": False},
            teardown_facts={"temporary_root_removed": True},
            verification_facts={"exact_capabilities": True},
        )


if __name__ == "__main__":
    unittest.main()
