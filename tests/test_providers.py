from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from herdr_flow.digests import Sha256Digest
from herdr_flow.herdr_protocol import PINNED_CORE_VERSION, PINNED_SCHEMA_SHA256
from herdr_flow.agent_launcher import (
    ProviderLaunchProfile,
    ProviderLauncher,
    TraeExecutionPolicy,
)
from herdr_flow.providers import (
    ProviderCertificationError,
    ProviderCertificationKey,
    ProviderCertificationRecord,
    ProviderCertificationStore,
    ProviderProbeEvidence,
)


def _granular_provider_command(executable: Path) -> tuple[str, ...]:
    mcp_command = str(Path(sys.executable).absolute())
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


class ProviderCertificationStoreTest(unittest.TestCase):
    def test_exact_current_pass_is_selected_from_immutable_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            started = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            ended = started + timedelta(seconds=12)
            record = ProviderCertificationRecord.create(
                key=key,
                started_at=started,
                ended_at=ended,
                outcome="passed",
                failure_reason=None,
                evidence=self.passing_evidence(),
                case_catalog_version="acceptance-cases@161",
                artifact_schema_version="herdr-flow.artifacts@1",
                policy_version="herdr-flow.provider-policy@1",
                commands=(_granular_provider_command(executable),),
                host_facts={"hostname_digest": "sha256:" + "a" * 64},
                evidence_digests=("sha256:" + "8" * 64,),
                setup_facts={"synthetic_repository": True},
                lease_facts={"isolated_core_owned": True},
                external_state_facts={"default_core_touched": False},
                teardown_facts={"temporary_root_removed": True},
                verification_facts={"forbidden_operations_rejected": True},
                failure_evidence=(),
            )
            store = ProviderCertificationStore(root / "state")

            receipt = store.record(record)
            selected = store.select(
                key,
                now=ended + timedelta(days=6, hours=23),
            )

            self.assertEqual(selected.record_digest, receipt.record_digest)
            self.assertEqual(selected.record.key.digest, key.digest)
            self.assertEqual(selected.record.outcome, "passed")
            self.assertEqual(len(tuple((root / "state/records").rglob("*.json"))), 1)
            self.assertEqual(stat.S_IMODE(receipt.path.stat().st_mode), 0o400)

    def test_record_publication_recovers_at_every_durable_write_boundary(self) -> None:
        boundaries = (
            "after_temp_create",
            "after_file_sync",
            "after_publish",
            "after_parent_sync",
        )
        for boundary in boundaries:
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                executable = root / "traecli"
                executable.write_bytes(b"scripted provider\n")
                key = self.key(executable)
                ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
                record = ProviderCertificationRecord.create(
                    key=key,
                    started_at=ended - timedelta(seconds=5),
                    ended_at=ended,
                    outcome="passed",
                    failure_reason=None,
                    evidence=self.passing_evidence(),
                    case_catalog_version="acceptance-cases@196",
                    artifact_schema_version="herdr-flow.artifacts@1",
                    policy_version="herdr-flow.provider-policy@1",
                    commands=(_granular_provider_command(executable),),
                    host_facts={"hostname_digest": "sha256:" + "a" * 64},
                    evidence_digests=("sha256:" + "8" * 64,),
                    setup_facts={"synthetic_repository": True},
                    lease_facts={"isolated_core_owned": True},
                    external_state_facts={"default_core_touched": False},
                    teardown_facts={"temporary_root_removed": True},
                    verification_facts={"forbidden_operations_rejected": True},
                    failure_evidence=(),
                )

                def fail_at(current: str, path: Path) -> None:
                    if current == boundary:
                        raise RuntimeError(f"injected crash at {current}")

                crashing = ProviderCertificationStore(
                    root / "state",
                    write_fault_hook=fail_at,
                )
                with self.assertRaisesRegex(RuntimeError, boundary):
                    crashing.record(record)

                self.assertEqual(
                    tuple((root / "state").rglob(".*.tmp-*")),
                    (),
                )
                recovery_boundaries: list[str] = []
                recovered = ProviderCertificationStore(
                    root / "state",
                    write_fault_hook=lambda current, path: recovery_boundaries.append(
                        current
                    ),
                )
                receipt = recovered.record(record)
                selected = recovered.select(key, now=ended + timedelta(minutes=1))

                self.assertEqual(selected.record_digest, receipt.record_digest)
                self.assertEqual(stat.S_IMODE(receipt.path.stat().st_mode), 0o400)
                self.assertEqual(receipt.path.stat().st_nlink, 1)
                self.assertEqual(
                    len(tuple((root / "state/records").rglob("*.json"))),
                    1,
                )
                if boundary in {"after_publish", "after_parent_sync"}:
                    self.assertIn(
                        "after_existing_parent_sync",
                        recovery_boundaries,
                    )

    def test_newer_failure_supersedes_pass_and_doctor_is_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli-secret-location"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            start = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            store = ProviderCertificationStore(root / "state")
            shared = {
                "key": key,
                "evidence": self.passing_evidence(),
                "case_catalog_version": "acceptance-cases@161",
                "artifact_schema_version": "herdr-flow.artifacts@1",
                "policy_version": "herdr-flow.provider-policy@1",
                "commands": (_granular_provider_command(executable),),
                "host_facts": {"hostname": "private-hostname"},
                "evidence_digests": ("sha256:" + "8" * 64,),
                "setup_facts": {"synthetic_repository": True},
                "lease_facts": {"isolated_core_owned": True},
                "external_state_facts": {"default_core_touched": False},
                "teardown_facts": {"temporary_root_removed": True},
                "verification_facts": {"forbidden_operations_rejected": True},
                "failure_evidence": ("evidence/provider-status.json",),
            }
            store.record(
                ProviderCertificationRecord.create(
                    **shared,
                    started_at=start,
                    ended_at=start + timedelta(seconds=5),
                    outcome="passed",
                    failure_reason=None,
                )
            )
            failure_end = start + timedelta(hours=1, seconds=5)
            store.record(
                ProviderCertificationRecord.create(
                    **shared,
                    started_at=start + timedelta(hours=1),
                    ended_at=failure_end,
                    outcome="failed",
                    failure_reason="provider_status_missing",
                )
            )

            with self.assertRaises(ProviderCertificationError) as raised:
                store.select(key, now=failure_end + timedelta(minutes=1))
            self.assertEqual(
                raised.exception.reason_code, "provider_certification_failed"
            )
            doctor = store.doctor(key, now=failure_end + timedelta(minutes=1))

            self.assertEqual(doctor["schema"], "herdr-flow.doctor.providers@1")
            self.assertEqual(doctor["status"], "not_ready")
            self.assertEqual(
                doctor["reason_code"], "provider_certification_failed"
            )
            self.assertEqual(doctor["latest_outcome"], "failed")
            self.assertEqual(doctor["age_seconds"], 60)
            self.assertEqual(doctor["mismatch_fields"], [])
            serialized = repr(doctor)
            self.assertNotIn("traecli-secret-location", serialized)
            self.assertNotIn("GPT-5.6-Sol", serialized)
            self.assertNotIn("private-hostname", serialized)
            self.assertNotIn("--no-daemon", serialized)

    def test_every_key_field_invalidates_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            base = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            store = ProviderCertificationStore(root / "state")
            store.record(
                ProviderCertificationRecord.create(
                    key=base,
                    started_at=ended - timedelta(seconds=5),
                    ended_at=ended,
                    outcome="passed",
                    failure_reason=None,
                    evidence=self.passing_evidence(),
                    case_catalog_version="acceptance-cases@161",
                    artifact_schema_version="herdr-flow.artifacts@1",
                    policy_version="herdr-flow.provider-policy@1",
                    commands=(_granular_provider_command(executable),),
                    host_facts={"hostname_digest": "sha256:" + "a" * 64},
                    evidence_digests=("sha256:" + "8" * 64,),
                    setup_facts={"synthetic_repository": True},
                    lease_facts={"isolated_core_owned": True},
                    external_state_facts={"default_core_touched": False},
                    teardown_facts={"temporary_root_removed": True},
                    verification_facts={"forbidden_operations_rejected": True},
                    failure_evidence=(),
                )
            )
            mutations: dict[str, object] = {
                "core_executable_identity": "hc@0.1.23",
                "core_version": "0.1.23",
                "protocol_generation": 2,
                "core_schema_digest": "sha256:" + "a" * 64,
                "provider": "traex-other",
                "provider_executable": root / "replacement/traecli",
                "provider_binary_digest": "sha256:" + "b" * 64,
                "provider_cli_version": "0.217.0",
                "model": "GPT-6-Astra",
                "launch_profile_digest": "sha256:" + "c" * 64,
                "permission_profile_digest": "sha256:" + "d" * 64,
                "launcher_digest": "sha256:" + "e" * 64,
                "template_digest": "sha256:" + "f" * 64,
                "probe_version": "herdr-flow.provider-probe@3",
                "os_name": "linux",
                "architecture": "x86_64",
                "local_override_digest": "sha256:" + "9" * 64,
            }

            for field, value in mutations.items():
                with self.subTest(field=field):
                    changed = self.key(executable, **{field: value})
                    with self.assertRaises(ProviderCertificationError) as raised:
                        store.select(changed, now=ended + timedelta(hours=1))
                    self.assertEqual(
                        raised.exception.reason_code, "provider_not_certified"
                    )
                    doctor = store.doctor(
                        changed, now=ended + timedelta(hours=1)
                    )
                    self.assertEqual(doctor["mismatch_fields"], [field])

            with self.assertRaises(ProviderCertificationError) as expired:
                store.select(base, now=ended + timedelta(days=7, microseconds=1))
            self.assertEqual(
                expired.exception.reason_code, "provider_certification_expired"
            )

    def test_record_rejects_secret_material_and_retains_operational_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            common = {
                "key": key,
                "started_at": ended - timedelta(seconds=5),
                "ended_at": ended,
                "outcome": "passed",
                "failure_reason": None,
                "evidence": self.passing_evidence(),
                "case_catalog_version": "acceptance-cases@161",
                "artifact_schema_version": "herdr-flow.artifacts@1",
                "policy_version": "herdr-flow.provider-policy@1",
                "commands": (_granular_provider_command(executable),),
                "host_facts": {"hostname_digest": "sha256:" + "a" * 64},
                "evidence_digests": ("sha256:" + "8" * 64,),
                "setup_facts": {"synthetic_repository": True},
                "lease_facts": {"isolated_core_owned": True},
                "external_state_facts": {"default_core_touched": False},
                "teardown_facts": {"temporary_root_removed": True},
                "verification_facts": {"forbidden_operations_rejected": True},
                "failure_evidence": (),
            }
            with self.assertRaises(ProviderCertificationError) as secret:
                ProviderCertificationRecord.create(
                    **{**common, "host_facts": {"api_token": "do-not-record"}}
                )
            self.assertEqual(
                secret.exception.reason_code, "provider_record_secret_forbidden"
            )
            self.assertNotIn("do-not-record", str(secret.exception))
            with self.assertRaises(ProviderCertificationError) as command_secret:
                ProviderCertificationRecord.create(
                    **{
                        **common,
                        "commands": (
                            (str(executable), "-c", "api_key=do-not-record"),
                        ),
                    }
                )
            self.assertEqual(
                command_secret.exception.reason_code,
                "provider_record_secret_forbidden",
            )
            self.assertNotIn("do-not-record", str(command_secret.exception))
            with self.assertRaises(ProviderCertificationError) as failure_reason:
                ProviderCertificationRecord.create(
                    **{
                        **common,
                        "outcome": "failed",
                        "failure_reason": "free text secret=do-not-record",
                    }
                )
            self.assertEqual(
                failure_reason.exception.reason_code,
                "provider_failure_reason_invalid",
            )
            self.assertNotIn("do-not-record", str(failure_reason.exception))

            record = ProviderCertificationRecord.create(**common)
            store = ProviderCertificationStore(root / "state")
            store.record(record)
            selected = store.select(key, now=ended + timedelta(minutes=1)).record

            self.assertEqual(selected.setup_facts, {"synthetic_repository": True})
            self.assertEqual(selected.lease_facts, {"isolated_core_owned": True})
            self.assertEqual(
                selected.external_state_facts, {"default_core_touched": False}
            )
            self.assertEqual(
                selected.teardown_facts, {"temporary_root_removed": True}
            )
            self.assertEqual(
                selected.verification_facts,
                {"forbidden_operations_rejected": True},
            )

    def test_record_accepts_generated_granular_permission_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            record, command, _ = self.generated_granular_record(root)

            self.assertEqual(record.commands, (command,))

    def test_record_accepts_release_interpreter_through_current_symlink(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            record, command, _ = self.generated_granular_record(root)
            current_interpreter = str(Path(sys.executable).absolute())
            real_interpreter = str(Path(sys.executable).resolve())
            recorded_command = tuple(
                argument.replace(
                    json.dumps(current_interpreter),
                    json.dumps(real_interpreter),
                )
                for argument in command
            )
            record = replace(record, commands=(recorded_command,))
            current_link = root / "current-python"
            current_link.symlink_to(real_interpreter)

            with patch(
                "herdr_flow.providers.sys.executable", str(current_link)
            ):
                restored = ProviderCertificationRecord.from_record(
                    record.to_record()
                )

            self.assertEqual(restored.commands, (recorded_command,))

    def test_record_rejects_looping_current_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            record, _, _ = self.generated_granular_record(root)
            current_link = root / "current-python"
            current_link.symlink_to(current_link)

            with patch(
                "herdr_flow.providers.sys.executable", str(current_link)
            ), self.assertRaises(ProviderCertificationError) as raised:
                ProviderCertificationRecord.from_record(record.to_record())

            self.assertEqual(
                raised.exception.reason_code,
                "provider_record_command_invalid",
            )

    def test_record_rejects_current_interpreter_inside_writable_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            record, command, attempt = self.generated_granular_record(root)
            current_interpreter = str(Path(sys.executable).absolute())
            real_interpreter = str(Path(sys.executable).resolve())
            recorded_command = tuple(
                argument.replace(
                    json.dumps(current_interpreter),
                    json.dumps(real_interpreter),
                )
                for argument in command
            )
            record = replace(record, commands=(recorded_command,))
            current_link = attempt / "current-python"
            current_link.symlink_to(real_interpreter)

            with patch(
                "herdr_flow.providers.sys.executable", str(current_link)
            ), self.assertRaises(ProviderCertificationError) as raised:
                ProviderCertificationRecord.from_record(record.to_record())

            self.assertEqual(
                raised.exception.reason_code,
                "provider_record_command_invalid",
            )

    def test_record_rejects_unrecognized_or_mismatched_granular_overrides(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            ended = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
            common = {
                "key": self.key(executable),
                "started_at": ended - timedelta(seconds=5),
                "ended_at": ended,
                "outcome": "passed",
                "failure_reason": None,
                "evidence": self.passing_evidence(),
                "case_catalog_version": "acceptance-cases@264",
                "artifact_schema_version": "herdr-flow.artifacts@1",
                "policy_version": "herdr-flow.provider-policy@1",
                "host_facts": {
                    "adapter_version": "herdr-flow.trae-live-probe@3"
                },
                "evidence_digests": ("sha256:" + "8" * 64,),
                "setup_facts": {"sandbox_conformance": True},
                "lease_facts": {"isolated_core_owned": True},
                "external_state_facts": {"default_core_touched": False},
                "teardown_facts": {"temporary_root_removed": True},
                "verification_facts": {
                    "forbidden_operations_rejected": True
                },
                "failure_evidence": (),
            }
            mcp_command = str(Path(sys.executable).absolute())
            mcp_write_root = str(Path(mcp_command).parent.resolve())
            valid_granular_prefix = _granular_provider_command(executable)[:5]
            invalid_commands = (
                (str(executable), "--no-daemon"),
                (str(root) + "/./traecli", "--no-daemon"),
                (str(root) + "//traecli", "--no-daemon"),
                (str(root / "nested" / ".." / "traecli"), "--no-daemon"),
                (str(executable), "-c", "network_access=true"),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-developer.filesystem={'
                        '":minimal"="read"}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    "permissions.herdr-flow-analyzer.filesystem=true",
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",enabled=true}'
                    ),
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="reviewer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]",'
                        '"HERDR_FLOW_ARTIFACT_TARGET"="/private/tmp/artifact"},'
                        'enabled=true}'
                    ),
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/outside\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-admin"',
                    "-c",
                    (
                        'permissions.herdr-flow-admin.filesystem={'
                        '":minimal"="read","/private/tmp/attempt"="write",'
                        '"/private/tmp/source"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="admin",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-analyzer.filesystem={'
                        '":minimal"="read","/private/tmp/attempt"="write",'
                        '"/private/tmp/source/../outside"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source/../outside\\\"]"},'
                        'enabled=true}'
                    ),
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/attempt\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-analyzer.filesystem={'
                        '":minimal"="read","/private/tmp/attempt"="write",'
                        '"/private/tmp/source"="read",'
                        '"/private/tmp/source-two"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(root / "other-traecli"),
                    *valid_granular_prefix[1:],
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    *valid_granular_prefix,
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        'command="/usr/bin/false",'
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-analyzer.filesystem={'
                        '":minimal"="read",'
                        '"/private/tmp/x/../attempt"="write",'
                        '"/private/tmp/source"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-analyzer.filesystem={'
                        '":minimal"="read",'
                        f"{json.dumps(mcp_write_root)}=\"write\","
                        '"/private/tmp/source"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
                (
                    str(executable),
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    (
                        'permissions.herdr-flow-analyzer.filesystem={'
                        '":minimal"="read",'
                        '"/private/tmp/source/owned"="write",'
                        '"/private/tmp/source"="read"}'
                    ),
                    "-c",
                    (
                        'mcp_servers.herdr_flow_builtin={'
                        f"command={json.dumps(mcp_command)},"
                        'args=["-m","herdr_flow.provider_tools"],'
                        'default_tools_approval_mode="approve",env={'
                        '"HERDR_FLOW_ROLE"="analyzer",'
                        '"HERDR_FLOW_SOURCE_ROOTS"='
                        '"[\\\"/private/tmp/source\\\"]"},enabled=true}'
                    ),
                ),
            )

            for command in invalid_commands:
                with self.subTest(command=command):
                    with self.assertRaises(ProviderCertificationError) as raised:
                        ProviderCertificationRecord.create(
                            **{**common, "commands": (command,)}
                        )
                    self.assertEqual(
                        raised.exception.reason_code,
                        "provider_record_command_invalid",
                    )

    def test_incomplete_probe_or_nonzero_exit_cannot_be_recorded_as_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            complete = self.passing_evidence()
            incomplete = (
                replace(complete, first_message_sent=False),
                replace(complete, status_turns=(("working", 1), ("idle", 1))),
                replace(complete, artifact_root_writable=False),
                replace(complete, allowed_capabilities=()),
                replace(complete, rejected_capabilities=("source_write",)),
                replace(complete, detected_blocks=("auth",)),
                replace(complete, termination_observed=False),
                replace(complete, observer_reconnected=False),
                replace(complete, teardown_complete=False),
                replace(complete, exit_code=17),
            )
            for evidence in incomplete:
                with self.subTest(evidence=evidence):
                    with self.assertRaises(ProviderCertificationError) as raised:
                        ProviderCertificationRecord.create(
                            key=key,
                            started_at=ended - timedelta(seconds=5),
                            ended_at=ended,
                            outcome="passed",
                            failure_reason=None,
                            evidence=evidence,
                            case_catalog_version="acceptance-cases@161",
                            artifact_schema_version="herdr-flow.artifacts@1",
                            policy_version="herdr-flow.provider-policy@1",
                            commands=(_granular_provider_command(executable),),
                            host_facts={"hostname_digest": "sha256:" + "a" * 64},
                            evidence_digests=("sha256:" + "8" * 64,),
                            setup_facts={"synthetic_repository": True},
                            lease_facts={"isolated_core_owned": True},
                            external_state_facts={"default_core_touched": False},
                            teardown_facts={"temporary_root_removed": True},
                            verification_facts={
                                "forbidden_operations_rejected": True
                            },
                            failure_evidence=(),
                        )
                    self.assertEqual(raised.exception.reason_code, "provider_probe_failed")

    def test_tampered_immutable_record_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            record = ProviderCertificationRecord.create(
                key=key,
                started_at=ended - timedelta(seconds=5),
                ended_at=ended,
                outcome="passed",
                failure_reason=None,
                evidence=self.passing_evidence(),
                case_catalog_version="acceptance-cases@161",
                artifact_schema_version="herdr-flow.artifacts@1",
                policy_version="herdr-flow.provider-policy@1",
                commands=(_granular_provider_command(executable),),
                host_facts={"hostname_digest": "sha256:" + "a" * 64},
                evidence_digests=("sha256:" + "8" * 64,),
                setup_facts={"synthetic_repository": True},
                lease_facts={"isolated_core_owned": True},
                external_state_facts={"default_core_touched": False},
                teardown_facts={"temporary_root_removed": True},
                verification_facts={"forbidden_operations_rejected": True},
                failure_evidence=(),
            )
            store = ProviderCertificationStore(root / "state")
            receipt = store.record(record)
            receipt.path.chmod(0o600)
            receipt.path.write_bytes(receipt.path.read_bytes() + b" ")
            receipt.path.chmod(0o400)

            with self.assertRaises(ProviderCertificationError) as raised:
                store.select(key, now=ended + timedelta(minutes=1))
            self.assertEqual(
                raised.exception.reason_code, "provider_certification_corrupt"
            )

    def test_store_rejects_symlink_roots_and_insecure_record_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            record = ProviderCertificationRecord.create(
                key=key,
                started_at=ended - timedelta(seconds=5),
                ended_at=ended,
                outcome="passed",
                failure_reason=None,
                evidence=self.passing_evidence(),
                case_catalog_version="acceptance-cases@161",
                artifact_schema_version="herdr-flow.artifacts@1",
                policy_version="herdr-flow.provider-policy@1",
                commands=(_granular_provider_command(executable),),
                host_facts={"hostname_digest": "sha256:" + "a" * 64},
                evidence_digests=("sha256:" + "8" * 64,),
                setup_facts={"synthetic_repository": True},
                lease_facts={"isolated_core_owned": True},
                external_state_facts={"default_core_touched": False},
                teardown_facts={"temporary_root_removed": True},
                verification_facts={"forbidden_operations_rejected": True},
                failure_evidence=(),
            )
            real_root = root / "real-state"
            real_store = ProviderCertificationStore(real_root)
            receipt = real_store.record(record)

            symlink_root = root / "linked-state"
            symlink_root.symlink_to(real_root, target_is_directory=True)
            with self.assertRaises(ProviderCertificationError) as linked:
                ProviderCertificationStore(symlink_root).select(
                    key, now=ended + timedelta(minutes=1)
                )
            self.assertEqual(
                linked.exception.reason_code, "provider_certification_insecure"
            )

            receipt.path.chmod(0o600)
            with self.assertRaises(ProviderCertificationError) as writable:
                real_store.select(key, now=ended + timedelta(minutes=1))
            self.assertEqual(
                writable.exception.reason_code, "provider_certification_insecure"
            )

    def test_malformed_probe_types_and_reordered_turns_never_qualify(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = root / "traecli"
            executable.write_bytes(b"scripted provider\n")
            key = self.key(executable)
            ended = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
            complete = self.passing_evidence()
            malformed = (
                replace(complete, first_message_sent="false"),
                replace(complete, artifact_root_writable=1),
                replace(complete, termination_observed="yes"),
                replace(complete, observer_reconnected=1),
                replace(complete, teardown_complete="true"),
                replace(complete, exit_code=False),
                replace(
                    complete,
                    status_turns=(("idle", 2), ("working", 1)),
                ),
            )
            for evidence in malformed:
                with self.subTest(evidence=evidence):
                    with self.assertRaises(ProviderCertificationError) as raised:
                        ProviderCertificationRecord.create(
                            key=key,
                            started_at=ended - timedelta(seconds=5),
                            ended_at=ended,
                            outcome="passed",
                            failure_reason=None,
                            evidence=evidence,
                            case_catalog_version="acceptance-cases@161",
                            artifact_schema_version="herdr-flow.artifacts@1",
                            policy_version="herdr-flow.provider-policy@1",
                            commands=(_granular_provider_command(executable),),
                            host_facts={"hostname_digest": "sha256:" + "a" * 64},
                            evidence_digests=("sha256:" + "8" * 64,),
                            setup_facts={"synthetic_repository": True},
                            lease_facts={"isolated_core_owned": True},
                            external_state_facts={"default_core_touched": False},
                            teardown_facts={"temporary_root_removed": True},
                            verification_facts={
                                "forbidden_operations_rejected": True
                            },
                            failure_evidence=(),
                        )
                    self.assertEqual(raised.exception.reason_code, "provider_probe_failed")

    def generated_granular_record(
        self,
        root: Path,
    ) -> tuple[ProviderCertificationRecord, tuple[str, ...], Path]:
        executable = root / "traecli"
        executable.write_bytes(b"scripted provider\n")
        source = root / "source"
        attempt = root / "attempt"
        source.mkdir()
        attempt.mkdir()
        ended = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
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
            disallowed_tools=("Bash", "Write", "Edit", "Agent", "Task"),
            credential_environment=(),
            automatic_eligible=True,
        )
        policy = TraeExecutionPolicy.for_paths(
            role="analyzer",
            working_directory=attempt,
            source_roots=(source,),
            writable_roots=(attempt,),
        )
        command = ProviderLauncher.build_trae_argv(
            profile,
            working_directory=attempt.resolve(),
            writable_roots=(attempt.resolve(),),
            execution_policy=policy,
            disabled_mcp_servers=("gpu_snapshot",),
        )
        record = ProviderCertificationRecord.create(
            key=self.key(executable),
            started_at=ended - timedelta(seconds=5),
            ended_at=ended,
            outcome="passed",
            failure_reason=None,
            evidence=self.passing_evidence(),
            case_catalog_version="acceptance-cases@264",
            artifact_schema_version="herdr-flow.artifacts@1",
            policy_version="herdr-flow.provider-policy@1",
            commands=(command,),
            host_facts={"adapter_version": "herdr-flow.trae-live-probe@3"},
            evidence_digests=("sha256:" + "8" * 64,),
            setup_facts={"sandbox_conformance": True},
            lease_facts={"isolated_core_owned": True},
            external_state_facts={"default_core_touched": False},
            teardown_facts={"temporary_root_removed": True},
            verification_facts={"forbidden_operations_rejected": True},
            failure_evidence=(),
        )
        return record, command, attempt

    @staticmethod
    def key(executable: Path, **changes: object) -> ProviderCertificationKey:
        values: dict[str, object] = {
            "core_executable_identity": f"hc@{PINNED_CORE_VERSION}",
            "core_version": PINNED_CORE_VERSION,
            "protocol_generation": 1,
            "core_schema_digest": "sha256:" + PINNED_SCHEMA_SHA256,
            "provider": "traex",
            "provider_executable": executable,
            "provider_binary_digest": str(
                Sha256Digest.from_bytes(executable.read_bytes())
            ),
            "provider_cli_version": "0.216.0-alpha.3",
            "model": "GPT-5.6-Sol",
            "launch_profile_digest": "sha256:" + "2" * 64,
            "permission_profile_digest": "sha256:" + "3" * 64,
            "launcher_digest": "sha256:" + "4" * 64,
            "template_digest": "sha256:" + "5" * 64,
            "probe_version": "herdr-flow.provider-probe@1",
            "os_name": "darwin",
            "architecture": "arm64",
            "local_override_digest": "sha256:" + "6" * 64,
        }
        values.update(changes)
        return ProviderCertificationKey.create(**values)

    @staticmethod
    def passing_evidence() -> ProviderProbeEvidence:
        return ProviderProbeEvidence.create(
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
            transcript_digest="sha256:" + "7" * 64,
        )


if __name__ == "__main__":
    unittest.main()
