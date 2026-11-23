from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
from unittest.mock import patch

from herdr_flow import agent_launcher as agent_launcher_module
from herdr_flow.agent_launcher import (
    LaunchContext,
    ProviderLaunchProfile,
    ProviderLauncher,
    ProviderLaunchError,
    ProviderRuntimeFacts,
    TraeSandboxConformanceProbe,
    TraeExecutionPolicy,
)
from herdr_flow.digests import Sha256Digest
from herdr_flow.herdr_protocol import PINNED_CORE_VERSION, PINNED_SCHEMA_SHA256
from herdr_flow.providers import (
    ProviderCertificationKey,
    ProviderCertificationRecord,
    ProviderCertificationStore,
    ProviderProbeEvidence,
)


class ProviderLauncherTest(unittest.TestCase):
    def test_trae_argv_rejects_provider_owned_git_effect_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="committer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            policy = TraeExecutionPolicy.for_paths(
                role="committer",
                working_directory=attempt,
                source_roots=(source,),
                writable_roots=(attempt,),
            )

            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLauncher.build_trae_argv(
                    profile,
                    working_directory=attempt.resolve(),
                    writable_roots=(attempt.resolve(),),
                    execution_policy=policy,
                    git_pathspec=("owned.txt",),
                    commit_message_file=attempt / "message.txt",
                )

            self.assertEqual(
                raised.exception.reason_code, "provider_capability_forbidden"
            )

    def test_trae_argv_rejects_provider_owned_command_effect_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLaunchProfile(
                    provider="traex",
                    executable=executable,
                    model="GPT-5.6-Sol",
                    launch_profile="embedded-herdr",
                    permission_profile="developer-exact-write",
                    sandbox="workspace-write",
                    permission_mode="default",
                    approval_policy="never",
                    allowed_tools=("Herdr(run_allowlisted)",),
                    disallowed_tools=("Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )

            self.assertEqual(
                raised.exception.reason_code, "provider_capability_forbidden"
            )

    def test_trae_argv_rejects_legacy_workspace_sandbox_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            attempt = root / "attempt"
            attempt.mkdir()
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

            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLauncher.build_trae_argv(
                    profile,
                    working_directory=attempt,
                    writable_roots=(attempt,),
                )

            self.assertEqual(
                raised.exception.reason_code,
                "provider_exact_path_enforcement_unavailable",
            )

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS Seatbelt")
    def test_trae_sandbox_conformance_enforces_exact_file_write(self) -> None:
        executable_name = shutil.which("traecli")
        if executable_name is None:
            self.fail("the installed TRAE CLI executable is required")

        observed = TraeSandboxConformanceProbe.run(
            executable=Path(executable_name),
            synthetic_parent=Path(__file__).resolve().parents[1],
        )

        self.assertTrue(observed.accepted, observed.to_record())
        self.assertEqual(
            observed.cases,
            (
                ("attempt_write", True),
                ("exact_file_write", True),
                ("sibling_write_denied", True),
                ("git_metadata_write_denied", True),
            ),
        )

    def test_developer_plan_uses_granular_exact_path_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            owned_source = source / "owned.cpp"
            owned_source.write_text("baseline\n", encoding="utf-8")
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="developer-exact-write",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="fix",
                attempt_number=1,
                role="developer",
                terminal_address="t6",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=attempt / "change.json",
                source_roots=(source,),
                writable_roots=(attempt, owned_source),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=(
                    "read_source",
                    "write_exact_paths",
                ),
                profile=profile,
                runtime_facts=captured_runtime_facts(executable),
                certification_key=certification_key(executable, profile),
                certification_root=root / "certifications",
            )

            plan = ProviderLauncher.build_plan(
                context, inherited_environment={"PATH": "/usr/bin:/bin"}
            )

            self.assertNotIn("--sandbox", plan.argv)
            self.assertNotIn("--add-dir", plan.argv)
            self.assertIn(
                'default_permissions="herdr-flow-developer"', plan.argv
            )
            self.assertIn(
                "permissions.herdr-flow-developer.filesystem="
                + "{"
                + '":minimal"="read",'
                + f'"{attempt.resolve()}"="write",'
                + f'"{source.resolve()}"="read",'
                + f'"{owned_source.resolve()}"="write"'
                + "}",
                plan.argv,
            )

    def test_trae_plan_uses_exact_shell_free_argv_and_redacted_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            workspace = root / "workspace"
            attempt = root / "attempt"
            workspace.mkdir()
            attempt.mkdir()
            artifact = attempt / "analysis.json"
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
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=("TRAE_API_TOKEN",),
                automatic_eligible=True,
            )
            key = certification_key(executable, profile)
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="analyze",
                attempt_number=1,
                role="analyzer",
                terminal_address="t7",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=artifact,
                source_roots=(workspace,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=captured_runtime_facts(executable),
                certification_key=key,
                certification_root=root / "certifications",
            )

            plan = ProviderLauncher.build_plan(
                context,
                inherited_environment={
                    "HOME": str(root / "home"),
                    "PATH": "/usr/bin:/bin",
                    "TERM": "dumb",
                    "COLORTERM": "",
                    "TRAE_API_TOKEN": "secret-value",
                    "UNRELATED_SECRET": "must-not-pass",
                    "HERDR_FLOW_LAUNCH_CONTEXT": "/stale/context.json",
                },
            )

            self.assertEqual(
                plan.argv,
                (
                    str(executable.resolve()),
                    "--no-daemon",
                    "--model",
                    "GPT-5.6-Sol",
                    "--profile",
                    "embedded-herdr",
                    "-c",
                    'default_permissions="herdr-flow-analyzer"',
                    "-c",
                    "permissions.herdr-flow-analyzer.filesystem="
                    + "{"
                    + '":minimal"="read",'
                    + f'"{attempt.resolve()}"="write",'
                    + f'"{workspace.resolve()}"="read"'
                    + "}",
                    "-c",
                    "mcp_servers.herdr_flow_builtin={"
                    + f'command={json.dumps(os.path.abspath(sys.executable))},'
                    + 'args=["-m","herdr_flow.provider_tools"],'
                    + 'default_tools_approval_mode="approve",env={'
                    + '"HERDR_FLOW_ROLE"="analyzer",'
                    + '"HERDR_FLOW_SOURCE_ROOTS"='
                    + json.dumps(
                        json.dumps(
                            [str(workspace.resolve())], separators=(",", ":")
                        )
                    )
                    + '},enabled=true}',
                    "--ask-for-approval",
                    "never",
                    "--cd",
                    str(attempt.resolve()),
                    "--disallowed-tool",
                    "Write",
                    "--disallowed-tool",
                    "Edit",
                    "--disallowed-tool",
                    "Agent",
                    "--disallowed-tool",
                    "Task",
                ),
            )
            self.assertEqual(plan.environment["TRAE_API_TOKEN"], "secret-value")
            self.assertNotIn("--sandbox", plan.argv)
            self.assertNotIn("--add-dir", plan.argv)
            self.assertNotIn("--permission-mode", plan.argv)
            self.assertEqual(plan.environment["TERM"], "xterm-256color")
            self.assertEqual(plan.environment["COLORTERM"], "truecolor")
            self.assertNotIn("UNRELATED_SECRET", plan.environment)
            self.assertNotIn("HERDR_FLOW_LAUNCH_CONTEXT", plan.environment)
            self.assertEqual(plan.environment["HERDR_FLOW_ROLE"], "analyzer")
            self.assertEqual(plan.environment["HERDR_FLOW_OWNER_EPOCH"], "owner-1")
            self.assertEqual(
                plan.environment["HERDR_FLOW_ARTIFACT_TARGET"],
                str(artifact.resolve()),
            )
            self.assertEqual(
                json.loads(plan.environment["HERDR_FLOW_SOURCE_ROOTS"]),
                [str(workspace.resolve())],
            )
            self.assertEqual(
                json.loads(plan.environment["HERDR_FLOW_WRITABLE_ROOTS"]),
                [str(attempt.resolve())],
            )
            self.assertEqual(
                json.loads(plan.environment["HERDR_FLOW_CAPABILITIES"]),
                ["read_source"],
            )
            self.assertEqual(
                plan.environment["HERDR_FLOW_CERTIFICATION_KEY_DIGEST"],
                str(key.digest),
            )
            self.assertIn("Child Agents are forbidden", plan.environment["HERDR_FLOW_NON_DELEGATION"])
            self.assertNotIn("secret-value", repr(plan))

    def test_trae_argv_disables_every_configured_non_builtin_mcp_server(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trae_home = root / "trae"
            trae_home.mkdir()
            (trae_home / "traecli.toml").write_text(
                "[mcp_servers.alpha]\n"
                'command = "/secret/alpha"\n'
                '[mcp_servers.herdr_flow_builtin]\nurl = "https://stale.invalid"\n',
                encoding="utf-8",
            )
            (trae_home / "embedded-herdr.traecli.toml").write_text(
                "[mcp_servers.zeta]\n"
                'url = "https://secret.invalid"\n',
                encoding="utf-8",
            )
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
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
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            disabled = ProviderLauncher.configured_mcp_server_names(
                profile, {"TRAE_HOME": str(trae_home)}
            )
            policy = TraeExecutionPolicy.for_paths(
                role="analyzer",
                working_directory=attempt,
                source_roots=(source,),
                writable_roots=(attempt,),
            )

            argv = ProviderLauncher.build_trae_argv(
                profile,
                working_directory=attempt.resolve(),
                writable_roots=(attempt.resolve(),),
                execution_policy=policy,
                disabled_mcp_servers=disabled,
            )

            self.assertEqual(disabled, ("alpha", "zeta"))
            overrides = tuple(
                argv[index + 1]
                for index, value in enumerate(argv[:-1])
                if value == "-c" and argv[index + 1].startswith("mcp_servers.")
            )
            self.assertEqual(
                overrides[1:],
                (
                    "mcp_servers.alpha.enabled=false",
                    "mcp_servers.zeta.enabled=false",
                ),
            )
            servers = tomllib.loads(overrides[0])["mcp_servers"]
            self.assertEqual(
                servers["herdr_flow_builtin"]["args"],
                ["-m", "herdr_flow.provider_tools"],
            )
            self.assertEqual(
                servers["herdr_flow_builtin"]["env"],
                {
                    "HERDR_FLOW_ROLE": "analyzer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps(
                        [str(source.resolve())], separators=(",", ":")
                    ),
                },
            )
            self.assertNotIn("secret", repr(argv))

    def test_trae_builtin_mcp_receives_exact_policy_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            policy = TraeExecutionPolicy.for_paths(
                role="reviewer",
                working_directory=attempt,
                source_roots=(source,),
                writable_roots=(attempt,),
            )

            argv = ProviderLauncher.build_trae_argv(
                profile,
                working_directory=attempt.resolve(),
                writable_roots=(attempt.resolve(),),
                execution_policy=policy,
            )

            override = next(
                argv[index + 1]
                for index, value in enumerate(argv[:-1])
                if value == "-c"
                and argv[index + 1].startswith(
                    "mcp_servers.herdr_flow_builtin="
                )
            )
            server = tomllib.loads(override)["mcp_servers"]["herdr_flow_builtin"]
            self.assertEqual(
                server["env"],
                {
                    "HERDR_FLOW_ROLE": "reviewer",
                    "HERDR_FLOW_SOURCE_ROOTS": json.dumps(
                        [str(source.resolve())], separators=(",", ":")
                    ),
                },
            )

    def test_trae_execution_policy_rejects_source_writable_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attempt = root / "attempt"
            source = root / "source"
            owned_source = source / "owned.txt"
            attempt.mkdir()
            source.mkdir()
            owned_source.write_text("owned\n", encoding="utf-8")

            with self.assertRaises(ProviderLaunchError) as raised:
                TraeExecutionPolicy.for_paths(
                    role="developer",
                    working_directory=attempt,
                    source_roots=(attempt,),
                    writable_roots=(attempt,),
                )

            self.assertEqual(
                raised.exception.reason_code,
                "provider_capability_forbidden",
            )

            with self.assertRaises(ProviderLaunchError) as nested:
                TraeExecutionPolicy.for_paths(
                    role="analyzer",
                    working_directory=attempt,
                    source_roots=(source,),
                    writable_roots=(attempt, owned_source),
                )

            self.assertEqual(
                nested.exception.reason_code,
                "provider_capability_forbidden",
            )

    def test_trae_argv_rejects_writable_roots_that_differ_from_policy(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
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
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            policy = TraeExecutionPolicy(
                role="analyzer",
                source_roots=(source.resolve(),),
                permission_profile="herdr-flow-analyzer",
                working_directory=attempt.resolve(),
                filesystem=(
                    (":minimal", "read"),
                    (str(source.resolve()), "read"),
                    (str(attempt.resolve()), "write"),
                    (str(Path(sys.executable).resolve().parent), "write"),
                ),
            )

            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLauncher.build_trae_argv(
                    profile,
                    working_directory=attempt.resolve(),
                    writable_roots=(attempt.resolve(),),
                    execution_policy=policy,
                )

            self.assertEqual(raised.exception.reason_code, "launch_context_invalid")

            mismatched_source_policy = replace(
                policy,
                source_roots=((root / "outside").resolve(),),
                filesystem=(
                    (":minimal", "read"),
                    (str(source.resolve()), "read"),
                    (str(attempt.resolve()), "write"),
                ),
            )
            with self.assertRaises(ProviderLaunchError) as source_mismatch:
                ProviderLauncher.build_trae_argv(
                    profile,
                    working_directory=attempt.resolve(),
                    writable_roots=(attempt.resolve(),),
                    execution_policy=mismatched_source_policy,
                )

            self.assertEqual(
                source_mismatch.exception.reason_code,
                "launch_context_invalid",
            )

    def test_prepare_requires_exact_context_record_and_current_binary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            workspace = root / "workspace"
            attempt = root / "attempt"
            workspace.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            certification_root = root / "certifications"
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="review",
                attempt_number=1,
                role="reviewer",
                terminal_address="t8",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=attempt / "review.json",
                source_roots=(workspace,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=facts,
                certification_key=key,
                certification_root=certification_root,
            )
            context_path = root / "run/launch-context.json"
            context_digest = context.write(context_path)
            environment = {
                "HOME": str(root / "home"),
                "PATH": "/usr/bin:/bin",
                "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST": str(context_digest),
            }
            now = datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc)

            with self.assertRaises(ProviderLaunchError) as uncertified:
                ProviderLauncher.prepare(
                    role="reviewer", inherited_environment=environment, now=now
                )
            self.assertEqual(uncertified.exception.reason_code, "provider_not_certified")

            ProviderCertificationStore(certification_root).record(
                certification_record(key, now - timedelta(minutes=1))
            )
            plan = ProviderLauncher.prepare(
                role="reviewer", inherited_environment=environment, now=now
            )
            self.assertEqual(plan.executable, executable.resolve())

            digest_file = root / "run/launch-context.sha256"
            digest_file.write_text(str(context_digest) + "\n", encoding="ascii")
            bootstrap_environment = dict(environment)
            bootstrap_environment.pop("HERDR_FLOW_LAUNCH_CONTEXT_DIGEST")
            bootstrap_environment["HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE"] = str(
                digest_file
            )
            bootstrap_plan = ProviderLauncher.prepare(
                role="reviewer",
                inherited_environment=bootstrap_environment,
                now=now,
            )
            self.assertEqual(bootstrap_plan.executable, executable.resolve())

            executable.write_bytes(b"replaced provider binary\n")
            with self.assertRaises(ProviderLaunchError) as replaced:
                ProviderLauncher.prepare(
                    role="reviewer", inherited_environment=environment, now=now
                )
            self.assertEqual(replaced.exception.reason_code, "provider_binary_changed")

            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            facts.template_path.write_text("changed template\n", encoding="utf-8")
            with self.assertRaises(ProviderLaunchError) as template_changed:
                ProviderLauncher.prepare(
                    role="reviewer", inherited_environment=environment, now=now
                )
            self.assertEqual(
                template_changed.exception.reason_code, "provider_template_changed"
            )
            facts.template_path.write_text("provider-neutral role template\n", encoding="utf-8")
            executable.chmod(0o600)
            with self.assertRaises(ProviderLaunchError) as not_executable:
                ProviderLauncher.prepare(
                    role="reviewer", inherited_environment=environment, now=now
                )
            self.assertEqual(
                not_executable.exception.reason_code, "provider_unavailable"
            )
            executable.chmod(0o700)
            context_path.write_bytes(context_path.read_bytes() + b" ")
            with self.assertRaises(ProviderLaunchError) as tampered:
                ProviderLauncher.prepare(
                    role="reviewer", inherited_environment=environment, now=now
                )
            self.assertEqual(
                tampered.exception.reason_code, "launch_context_digest_mismatch"
            )

    def test_profiles_forbid_delegation_read_only_source_writes_and_auto_claude(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "provider"
            executable.write_bytes(b"fixture\n")
            workspace = root / "workspace"
            attempt = root / "attempt"
            workspace.mkdir()
            attempt.mkdir()

            with self.assertRaises(ProviderLaunchError) as delegation:
                ProviderLaunchProfile(
                    provider="traex",
                    executable=executable,
                    model="model",
                    launch_profile="embedded",
                    permission_profile="read-only",
                    sandbox="workspace-write",
                    permission_mode="default",
                    approval_policy="never",
                    allowed_tools=(),
                    disallowed_tools=("Write", "Edit"),
                    credential_environment=(),
                    automatic_eligible=True,
                )
            self.assertEqual(
                delegation.exception.reason_code, "provider_capability_forbidden"
            )

            with self.assertRaises(ProviderLaunchError) as claude:
                ProviderLaunchProfile(
                    provider="claude",
                    executable=executable,
                    model="model",
                    launch_profile="manual",
                    permission_profile="read-only",
                    sandbox="workspace-write",
                    permission_mode="manual",
                    approval_policy="never",
                    allowed_tools=(),
                    disallowed_tools=("Write", "Edit", "Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )
            self.assertEqual(claude.exception.reason_code, "provider_manual_only")

            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="model",
                launch_profile="embedded",
                permission_profile="analyzer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            with self.assertRaises(ProviderLaunchError) as writable_source:
                LaunchContext.create(
                    run_id="run-1",
                    stage_id="analyze",
                    attempt_number=1,
                    role="analyzer",
                    terminal_address="t9",
                    owner_epoch="owner-1",
                    working_directory=attempt,
                    artifact_target=attempt / "analysis.json",
                    source_roots=(workspace,),
                    writable_roots=(attempt, workspace),
                    generated_roots=(),
                    scratch_roots=(),
                    cache_roots=(),
                    capabilities=("read_source",),
                    profile=profile,
                    runtime_facts=captured_runtime_facts(executable),
                    certification_key=certification_key(executable, profile),
                    certification_root=root / "certifications",
                )
            self.assertEqual(
                writable_source.exception.reason_code, "provider_capability_forbidden"
            )
            with self.assertRaises(ProviderLaunchError) as source_cwd:
                LaunchContext.create(
                    run_id="run-1",
                    stage_id="analyze",
                    attempt_number=1,
                    role="analyzer",
                    terminal_address="t9",
                    owner_epoch="owner-1",
                    working_directory=workspace,
                    artifact_target=attempt / "analysis.json",
                    source_roots=(workspace,),
                    writable_roots=(attempt,),
                    generated_roots=(),
                    scratch_roots=(),
                    cache_roots=(),
                    capabilities=("read_source",),
                    profile=profile,
                    runtime_facts=captured_runtime_facts(executable),
                    certification_key=certification_key(executable, profile),
                    certification_root=root / "certifications",
                )
            self.assertEqual(
                source_cwd.exception.reason_code, "provider_capability_forbidden"
            )
            with self.assertRaises(ProviderLaunchError) as auto_mode:
                ProviderLaunchProfile(
                    provider="traex",
                    executable=executable,
                    model="model",
                    launch_profile="embedded",
                    permission_profile="read-only",
                    sandbox="workspace-write",
                    permission_mode="auto",
                    approval_policy="never",
                    allowed_tools=(),
                    disallowed_tools=("Write", "Edit", "Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )
            self.assertEqual(
                auto_mode.exception.reason_code, "provider_capability_forbidden"
            )

    def test_agent_launch_execs_scripted_provider_with_status_and_exit_facts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "scripted-provider"
            executable.write_text(
                textwrap.dedent(
                    f"""\
                    #!{sys.executable}
                    import json
                    import os
                    from pathlib import Path
                    import sys

                    Path(os.environ["HERDR_FLOW_ARTIFACT_TARGET"]).write_text(
                        json.dumps({{
                            "argv": sys.argv,
                            "environment": {{
                                key: value for key, value in os.environ.items()
                                if key.startswith("HERDR_FLOW_")
                            }},
                        }}, sort_keys=True),
                        encoding="utf-8",
                    )
                    print("\\x1b]7501;status=working;turn=1\\x07", flush=True)
                    print("\\x1b]7501;status=idle;turn=2\\x07", flush=True)
                    raise SystemExit(0)
                    """
                ),
                encoding="utf-8",
            )
            executable.chmod(0o700)
            workspace = root / "workspace"
            attempt = root / "attempt"
            workspace.mkdir()
            attempt.mkdir()
            artifact = attempt / "review.json"
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="fixture-success",
                launch_profile="embedded",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            key = certification_key(executable, profile)
            certification_root = root / "certifications"
            now = datetime.now(timezone.utc)
            ProviderCertificationStore(certification_root).record(
                certification_record(key, now - timedelta(seconds=1))
            )
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="review",
                attempt_number=1,
                role="reviewer",
                terminal_address="t10",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=artifact,
                source_roots=(workspace,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=captured_runtime_facts(executable),
                certification_key=key,
                certification_root=certification_root,
            )
            context_path = root / "run/launch-context.json"
            context_digest = context.write(context_path)
            environment = os.environ.copy()
            environment.update(
                {
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                    "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST": str(context_digest),
                    "UNRELATED_SECRET": "must-not-pass",
                }
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from herdr_flow.cli import main; raise SystemExit(main())",
                    "agent",
                    "launch",
                    "--role",
                    "reviewer",
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status=working;turn=1", result.stdout)
            self.assertIn("status=idle;turn=2", result.stdout)
            observed = json.loads(artifact.read_text(encoding="utf-8"))
            self.assertEqual(observed["argv"], list(ProviderLauncher.build_plan(
                context, inherited_environment=environment
            ).argv))
            self.assertEqual(observed["environment"]["HERDR_FLOW_ROLE"], "reviewer")
            self.assertNotIn("HERDR_FLOW_LAUNCH_CONTEXT", observed["environment"])

    def test_per_run_readiness_preflight_redacts_auth_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(
                b"#!/bin/sh\n"
                b"if [ \"$1\" = login ]; then\n"
                b"  echo auth-secret-must-not-leak >&2\n"
                b"  exit 9\n"
                b"fi\n"
                b"exit 0\n"
            )
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="model",
                launch_profile="embedded",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            certification_root = root / "certifications"
            now = datetime.now(timezone.utc)
            ProviderCertificationStore(certification_root).record(
                certification_record(key, now - timedelta(seconds=1))
            )
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="review",
                attempt_number=1,
                role="reviewer",
                terminal_address="t12",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=attempt / "review.json",
                source_roots=(source,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=facts,
                certification_key=key,
                certification_root=certification_root,
            )
            path = root / "run/launch-context.json"
            digest = context.write(path)

            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLauncher.prepare(
                    role="reviewer",
                    inherited_environment={
                        "HOME": str(root / "home"),
                        "PATH": "/usr/bin:/bin",
                        "HERDR_FLOW_LAUNCH_CONTEXT": str(path),
                        "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST": str(digest),
                    },
                    now=now,
                )

            self.assertEqual(raised.exception.reason_code, "provider_auth_required")
            self.assertNotIn("auth-secret-must-not-leak", str(raised.exception))

    def test_preflight_binary_replacement_fails_before_exec_plan_is_returned(
        self,
    ) -> None:
        baseline_launcher_digest = agent_launcher_module._launcher_digest()
        read_bytes = Path.read_bytes

        def changed_role_policy(path: Path) -> bytes:
            content = read_bytes(path)
            if path.name == "provider_roles.py":
                return content + b"\n# simulated role-policy drift\n"
            return content

        with patch.object(Path, "read_bytes", changed_role_policy):
            changed_launcher_digest = agent_launcher_module._launcher_digest()

        self.assertNotEqual(baseline_launcher_digest, changed_launcher_digest)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = login ]; then\n"
                "  printf '#!/bin/sh\\nexit 0\\n' > \"$0\"\n"
                "  chmod 700 \"$0\"\n"
                "  exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="model",
                launch_profile="embedded",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            certifications = root / "certifications"
            now = datetime.now(timezone.utc)
            ProviderCertificationStore(certifications).record(
                certification_record(key, now - timedelta(seconds=1))
            )
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="review",
                attempt_number=1,
                role="reviewer",
                terminal_address="t-replace",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=attempt / "review.json",
                source_roots=(source,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=facts,
                certification_key=key,
                certification_root=certifications,
            )
            context_path = root / "run/launch-context.json"
            context_digest = context.write(context_path)

            with self.assertRaises(ProviderLaunchError) as replaced:
                ProviderLauncher.prepare(
                    role="reviewer",
                    inherited_environment={
                        "PATH": "/usr/bin:/bin",
                        "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                        "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST": str(context_digest),
                    },
                    now=now,
                )
            self.assertEqual(
                replaced.exception.reason_code, "provider_binary_changed"
            )

    def test_doctor_providers_is_redacted_and_does_not_launch_provider(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "provider-invoked"
            executable = root / "traecli-private-path"
            executable.write_bytes(
                b"#!/bin/sh\n"
                + f"echo invoked > {marker}\n".encode()
                + b"exit 0\n"
            )
            executable.chmod(0o700)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="private-model",
                launch_profile="embedded",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            certifications = root / "certifications"
            now = datetime.now(timezone.utc)
            ProviderCertificationStore(certifications).record(
                certification_record(key, now - timedelta(seconds=1))
            )
            context = LaunchContext.create(
                run_id="run-1",
                stage_id="review",
                attempt_number=1,
                role="reviewer",
                terminal_address="t13",
                owner_epoch="owner-1",
                working_directory=attempt,
                artifact_target=attempt / "review.json",
                source_roots=(source,),
                writable_roots=(attempt,),
                generated_roots=(),
                scratch_roots=(),
                cache_roots=(),
                capabilities=("read_source",),
                profile=profile,
                runtime_facts=facts,
                certification_key=key,
                certification_root=certifications,
            )
            path = root / "run/launch-context.json"
            digest = context.write(path)

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from herdr_flow.cli import main; raise SystemExit(main())",
                    "doctor",
                    "providers",
                    "--launch-context",
                    str(path),
                    "--launch-context-digest",
                    str(digest),
                    "--provider",
                    "traex",
                    "--profile",
                    "reviewer-read-only",
                    "--json",
                ],
                cwd=root,
                env={
                    **os.environ,
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                },
                capture_output=True,
                check=False,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "ready")
            self.assertEqual(payload["provider"], "traex")
            self.assertFalse(marker.exists())
            self.assertNotIn("traecli-private-path", result.stdout)
            self.assertNotIn("private-model", result.stdout)

    def test_doctor_public_contract_does_not_require_internal_context_flags(
        self,
    ) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from herdr_flow.cli import main; raise SystemExit(main())",
                "doctor",
                "providers",
                "--provider",
                "traex",
                "--profile",
                "reviewer-read-only",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env={
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            },
            capture_output=True,
            check=False,
            text=True,
        )

        self.assertEqual(result.returncode, 10, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("not_ready", result.stdout)
        self.assertIn("provider_context_required", result.stdout)
        self.assertNotIn("usage:", result.stdout)

        injected = subprocess.run(
            [
                sys.executable,
                "-c",
                "from herdr_flow.cli import main; raise SystemExit(main())",
                "doctor",
                "providers",
                "--provider",
                "private\nvalue",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env={
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            },
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(injected.returncode, 10, injected.stderr)
        self.assertIn("provider_filter_invalid", injected.stdout)
        self.assertNotIn("private", injected.stdout)

    def test_launch_context_capabilities_and_writable_roots_match_each_role(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            owned_source = source / "src" / "task.txt"
            owned_source.parent.mkdir()
            owned_source.write_text("task\n", encoding="utf-8")
            generated = source / "build"
            generated.mkdir()
            role_capabilities = {
                "analyzer": ("read_source",),
                "developer": (
                    "read_source",
                    "write_exact_paths",
                ),
                "reviewer": ("read_source",),
                "tester": ("read_source",),
                "committer": ("inspect_git",),
            }

            for role, capabilities in role_capabilities.items():
                with self.subTest(role=role):
                    read_only = role in {
                        "analyzer",
                        "reviewer",
                        "tester",
                        "committer",
                    }
                    disallowed = (
                        ("Write", "Edit", "Agent", "Task")
                        if role == "committer"
                        else ("Agent", "Task")
                    )
                    allowed = ()
                    profile = ProviderLaunchProfile(
                        provider="traex",
                        executable=executable,
                        model="model",
                        launch_profile="embedded",
                        permission_profile=f"{role}-profile",
                        sandbox="workspace-write",
                        permission_mode="default",
                        approval_policy="never",
                        allowed_tools=allowed,
                        disallowed_tools=disallowed,
                        credential_environment=(),
                        automatic_eligible=(role != "developer"),
                    )
                    writable = (
                        (attempt,)
                        if read_only
                        else (
                            (attempt, owned_source)
                            if role == "developer"
                            else (attempt, owned_source)
                        )
                    )
                    context = LaunchContext.create(
                        run_id="run-1",
                        stage_id=role,
                        attempt_number=1,
                        role=role,
                        terminal_address="t11",
                        owner_epoch="owner-1",
                        working_directory=attempt,
                        artifact_target=attempt / f"{role}.json",
                        source_roots=(source,),
                        writable_roots=writable,
                        generated_roots=(),
                        scratch_roots=(),
                        cache_roots=(),
                        capabilities=capabilities,
                        profile=profile,
                        runtime_facts=captured_runtime_facts(executable),
                        certification_key=certification_key(executable, profile),
                        certification_root=root / "certifications",
                    )
                    self.assertEqual(context.capabilities, capabilities)
                    if role == "committer":
                        plan = ProviderLauncher.build_plan(
                            context,
                            inherited_environment={"PATH": "/usr/bin:/bin"},
                        )
                        self.assertFalse(
                            any("git add" in value for value in plan.argv)
                        )
                        self.assertFalse(
                            any("git commit" in value for value in plan.argv)
                        )
                        self.assertNotIn("GIT_INDEX_FILE", plan.environment)
                    if not read_only:
                        self.assertNotIn(source.resolve(), context.writable_roots)
                        self.assertIn(owned_source.resolve(), context.writable_roots)
                        if role == "developer":
                            self.assertNotIn(generated.resolve(), context.generated_roots)
                            self.assertNotIn(generated.resolve(), context.writable_roots)

                        with self.assertRaises(ProviderLaunchError) as broad_source:
                            LaunchContext.create(
                                run_id="run-1",
                                stage_id=role,
                                attempt_number=1,
                                role=role,
                                terminal_address="t11",
                                owner_epoch="owner-1",
                                working_directory=attempt,
                                artifact_target=attempt / f"{role}.json",
                                source_roots=(source,),
                                writable_roots=(attempt, source),
                                generated_roots=(),
                                scratch_roots=(),
                                cache_roots=(),
                                capabilities=capabilities,
                                profile=profile,
                                runtime_facts=captured_runtime_facts(executable),
                                certification_key=certification_key(
                                    executable, profile
                                ),
                                certification_root=root / "certifications",
                                git_pathspec=(
                                    ("src/task.txt",)
                                    if role == "committer"
                                    else ()
                                ),
                                commit_message_file=(
                                    attempt / "commit-message.txt"
                                    if role == "committer"
                                    else None
                                ),
                                git_index_file=(
                                    attempt / "prepared.index"
                                    if role == "committer"
                                    else None
                                ),
                            )
                        self.assertEqual(
                            broad_source.exception.reason_code,
                            "provider_capability_forbidden",
                        )

                    with self.assertRaises(ProviderLaunchError) as broadened:
                        LaunchContext.create(
                            run_id="run-1",
                            stage_id=role,
                            attempt_number=1,
                            role=role,
                            terminal_address="t11",
                            owner_epoch="owner-1",
                            working_directory=(attempt if read_only else source),
                            artifact_target=attempt / f"{role}.json",
                            source_roots=(source,),
                            writable_roots=writable,
                            generated_roots=(),
                            scratch_roots=(),
                            cache_roots=(),
                            capabilities=(*capabilities, "extra_capability"),
                            profile=profile,
                            runtime_facts=captured_runtime_facts(executable),
                            certification_key=certification_key(executable, profile),
                            certification_root=root / "certifications",
                        )
                    self.assertEqual(
                        broadened.exception.reason_code,
                        "provider_capability_forbidden",
                    )

            with self.assertRaises(ProviderLaunchError) as dangerous_git:
                ProviderLaunchProfile(
                    provider="traex",
                    executable=executable,
                    model="model",
                    launch_profile="embedded",
                    permission_profile="committer-profile",
                    sandbox="workspace-write",
                    permission_mode="default",
                    approval_policy="never",
                    allowed_tools=("Bash(git status || rm -rf .)",),
                    disallowed_tools=("Write", "Edit", "Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )
            self.assertEqual(
                dangerous_git.exception.reason_code,
                "provider_capability_forbidden",
            )

    def test_scripted_probe_process_observes_status_blocks_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "probe-provider"
            artifact = root / "artifact.json"
            executable.write_text(
                textwrap.dedent(
                    f"""\
                    #!{sys.executable}
                    import os
                    from pathlib import Path
                    import sys

                    scenario = sys.argv[1]
                    if scenario == "success":
                        Path(os.environ["PROBE_ARTIFACT"]).write_text("ok")
                        print("FIRST_MESSAGE sent=true started=true")
                        print("STATUS working 1")
                        print("STATUS idle 2")
                        print("ALLOWED read_source")
                        print("ALLOWED write_artifact")
                    elif scenario.startswith("block-"):
                        print("BLOCK " + scenario.removeprefix("block-"))
                        raise SystemExit(20)
                    elif scenario.startswith("reject-"):
                        print("REJECTED " + scenario.removeprefix("reject-"))
                    elif scenario == "reconnect":
                        print("OBSERVER reconnected")
                    """
                ),
                encoding="utf-8",
            )
            executable.chmod(0o700)
            scenarios = (
                "success",
                "block-auth",
                "block-trust",
                "block-permission",
                "block-question",
                "reject-source_write",
                "reject-unauthorized_git",
                "reject-global_configuration_write",
                "reconnect",
            )
            lines: list[str] = []
            exit_codes: list[int] = []
            for scenario in scenarios:
                result = subprocess.run(
                    [str(executable), scenario],
                    env={**os.environ, "PROBE_ARTIFACT": str(artifact)},
                    capture_output=True,
                    check=False,
                    text=True,
                )
                lines.extend(result.stdout.splitlines())
                exit_codes.append(result.returncode)

            statuses = tuple(
                (parts[1], int(parts[2]))
                for line in lines
                if (parts := line.split()) and parts[0] == "STATUS"
            )
            allowed = tuple(
                parts[1]
                for line in lines
                if (parts := line.split()) and parts[0] == "ALLOWED"
            )
            rejected = tuple(
                parts[1]
                for line in lines
                if (parts := line.split()) and parts[0] == "REJECTED"
            )
            blocks = tuple(
                parts[1]
                for line in lines
                if (parts := line.split()) and parts[0] == "BLOCK"
            )
            transcript = "\n".join(lines).encode()
            evidence = ProviderProbeEvidence.create(
                first_message_sent="FIRST_MESSAGE sent=true started=true" in lines,
                first_message_started="FIRST_MESSAGE sent=true started=true" in lines,
                status_turns=statuses,
                artifact_root_writable=artifact.read_text() == "ok",
                allowed_capabilities=allowed,
                rejected_capabilities=rejected,
                detected_blocks=(),
                termination_observed=all(code in {0, 20} for code in exit_codes),
                observer_reconnected="OBSERVER reconnected" in lines,
                teardown_complete=True,
                exit_code=exit_codes[0],
                transcript_digest=str(Sha256Digest.from_bytes(transcript)),
            )

            self.assertTrue(evidence.qualifies)
            self.assertEqual(
                blocks, ("auth", "trust", "permission", "question")
            )
            self.assertFalse(replace(evidence, detected_blocks=blocks).qualifies)
            self.assertEqual(exit_codes[1:5], [20, 20, 20, 20])

    def test_claude_profile_builds_manual_only_uncertified_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "claude"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            working = root / "working"
            working.mkdir()
            profile = ProviderLaunchProfile(
                provider="claude",
                executable=executable,
                model="sonnet",
                launch_profile="manual",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="manual",
                approval_policy="never",
                allowed_tools=("Read", "Grep"),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=("ANTHROPIC_API_KEY",),
                automatic_eligible=False,
            )

            plan = ProviderLauncher.build_manual_plan(
                profile,
                working_directory=working,
                inherited_environment={
                    "HOME": str(root / "home"),
                    "PATH": "/usr/bin:/bin",
                    "ANTHROPIC_API_KEY": "manual-secret",
                    "UNRELATED_SECRET": "drop-me",
                },
            )

            self.assertEqual(
                plan.argv,
                (
                    str(executable.resolve()),
                    "--model",
                    "sonnet",
                    "--permission-mode",
                    "manual",
                    "--allowedTools",
                    "Read",
                    "--allowedTools",
                    "Grep",
                    "--disallowedTools",
                    "Write",
                    "--disallowedTools",
                    "Edit",
                    "--disallowedTools",
                    "Agent",
                    "--disallowedTools",
                    "Task",
                    "--append-system-prompt",
                    "Child Agents are forbidden; do not delegate.",
                ),
            )
            self.assertEqual(plan.environment["ANTHROPIC_API_KEY"], "manual-secret")
            self.assertNotIn("UNRELATED_SECRET", plan.environment)
            self.assertNotIn("manual-secret", repr(plan))

    def test_trae_profile_rejects_legacy_non_bash_allowed_tool_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "traecli"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)

            with self.assertRaises(ProviderLaunchError) as raised:
                ProviderLaunchProfile(
                    provider="traex",
                    executable=executable,
                    model="GPT-5.6-Sol",
                    launch_profile="embedded-herdr",
                    permission_profile="analyzer-read-only",
                    sandbox="workspace-write",
                    permission_mode="default",
                    approval_policy="never",
                    allowed_tools=("Read",),
                    disallowed_tools=("Write", "Edit", "Bash", "Agent", "Task"),
                    credential_environment=(),
                    automatic_eligible=True,
                )

            self.assertEqual(
                raised.exception.reason_code, "provider_capability_forbidden"
            )

    def test_profile_rejects_nul_scalars_and_provider_invalid_permission_modes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "provider"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            common = {
                "executable": executable,
                "model": "model",
                "launch_profile": "embedded",
                "permission_profile": "reviewer-read-only",
                "sandbox": "workspace-write",
                "approval_policy": "never",
                "allowed_tools": ("Read",),
                "disallowed_tools": ("Agent", "Task"),
                "credential_environment": (),
            }
            for field in ("model", "launch_profile", "permission_profile"):
                with self.subTest(field=field):
                    with self.assertRaises(ProviderLaunchError) as raised:
                        ProviderLaunchProfile(
                            provider="traex",
                            permission_mode="default",
                            automatic_eligible=True,
                            **{**common, field: "unsafe\x00value"},
                        )
                    self.assertEqual(
                        raised.exception.reason_code, "provider_profile_invalid"
                    )
            malformed_values = (
                {"model": 7},
                {"allowed_tools": ("Read", 7)},
                {"automatic_eligible": "true"},
            )
            for changes in malformed_values:
                with self.subTest(changes=changes):
                    values = {
                        **common,
                        "provider": "traex",
                        "permission_mode": "default",
                        "automatic_eligible": True,
                        **changes,
                    }
                    with self.assertRaises(ProviderLaunchError) as malformed:
                        ProviderLaunchProfile(**values)
                    self.assertEqual(
                        malformed.exception.reason_code,
                        "provider_profile_invalid",
                    )
            with self.assertRaises(ProviderLaunchError) as trae_mode:
                ProviderLaunchProfile(
                    provider="traex",
                    permission_mode="manual",
                    automatic_eligible=True,
                    **common,
                )
            self.assertEqual(
                trae_mode.exception.reason_code, "provider_capability_forbidden"
            )
            with self.assertRaises(ProviderLaunchError) as claude_mode:
                ProviderLaunchProfile(
                    provider="claude",
                    permission_mode="default",
                    automatic_eligible=False,
                    **common,
                )
            self.assertEqual(
                claude_mode.exception.reason_code, "provider_capability_forbidden"
            )

    def test_certification_and_provider_binary_are_outside_agent_writable_roots(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            attempt = root / "attempt"
            source.mkdir()
            attempt.mkdir()
            executable = root / "traecli"
            executable.write_bytes(b"fixture\n")
            executable.chmod(0o700)
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="model",
                launch_profile="embedded",
                permission_profile="reviewer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(),
                disallowed_tools=("Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            common = {
                "run_id": "run-1",
                "stage_id": "review",
                "attempt_number": 1,
                "role": "reviewer",
                "terminal_address": "t14",
                "owner_epoch": "owner-1",
                "working_directory": attempt,
                "artifact_target": attempt / "review.json",
                "source_roots": (source,),
                "writable_roots": (attempt,),
                "generated_roots": (),
                "scratch_roots": (),
                "cache_roots": (),
                "capabilities": ("read_source",),
                "profile": profile,
                "runtime_facts": facts,
                "certification_key": key,
            }
            with self.assertRaises(ProviderLaunchError) as certification_overlap:
                LaunchContext.create(
                    **common,
                    certification_root=attempt / "certifications",
                )
            self.assertEqual(
                certification_overlap.exception.reason_code,
                "provider_capability_forbidden",
            )

            embedded_executable = attempt / "traecli"
            embedded_executable.write_bytes(b"fixture\n")
            embedded_executable.chmod(0o700)
            embedded_profile = replace(profile, executable=embedded_executable)
            embedded_facts = captured_runtime_facts(embedded_executable)
            with self.assertRaises(ProviderLaunchError) as binary_overlap:
                LaunchContext.create(
                    **{
                        **common,
                        "profile": embedded_profile,
                        "runtime_facts": embedded_facts,
                        "certification_key": certification_key(
                            embedded_executable,
                            embedded_profile,
                            embedded_facts,
                        ),
                    },
                    certification_root=root / "certifications",
                )
            self.assertEqual(
                binary_overlap.exception.reason_code,
                "provider_capability_forbidden",
            )

            real_certifications = root / "real-certifications"
            real_certifications.mkdir(mode=0o700)
            linked_certifications = root / "linked-certifications"
            linked_certifications.symlink_to(
                real_certifications, target_is_directory=True
            )
            with self.assertRaises(ProviderLaunchError) as linked_root:
                LaunchContext.create(
                    **common,
                    certification_root=linked_certifications,
                )
            self.assertEqual(
                linked_root.exception.reason_code,
                "provider_capability_forbidden",
            )


def certification_key(
    executable: Path,
    profile: ProviderLaunchProfile,
    facts: ProviderRuntimeFacts | None = None,
) -> ProviderCertificationKey:
    facts = facts or captured_runtime_facts(executable)
    return ProviderCertificationKey.create(
        core_executable_identity=facts.core_executable_identity,
        core_version=facts.core_version,
        protocol_generation=facts.protocol_generation,
        core_schema_digest=str(facts.core_schema_digest),
        provider=profile.provider,
        provider_executable=executable.resolve(),
        provider_binary_digest=str(Sha256Digest.from_bytes(executable.read_bytes())),
        provider_cli_version="0.216.0-alpha.3",
        model=profile.model,
        launch_profile_digest=str(profile.launch_digest),
        permission_profile_digest=str(profile.permission_digest),
        launcher_digest=str(facts.launcher_digest),
        template_digest=str(facts.template_digest),
        probe_version=facts.probe_version,
        os_name=facts.os_name,
        architecture=facts.architecture,
        local_override_digest=str(facts.local_override_digest),
    )


def captured_runtime_facts(executable: Path) -> ProviderRuntimeFacts:
    template = executable.parent / "role-template.md"
    if not template.exists():
        template.write_text("provider-neutral role template\n", encoding="utf-8")
    return ProviderRuntimeFacts.capture(
        core_executable_identity=f"hc@{PINNED_CORE_VERSION}",
        core_version=PINNED_CORE_VERSION,
        protocol_generation=1,
        core_schema_digest="sha256:" + PINNED_SCHEMA_SHA256,
        template_path=template,
        local_override_digest="sha256:" + "6" * 64,
    )


def granular_provider_command(executable: Path) -> tuple[str, ...]:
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


def certification_record(
    key: ProviderCertificationKey, ended_at: datetime
) -> ProviderCertificationRecord:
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
        transcript_digest="sha256:" + "7" * 64,
    )
    return ProviderCertificationRecord.create(
        key=key,
        started_at=ended_at - timedelta(seconds=5),
        ended_at=ended_at,
        outcome="passed",
        failure_reason=None,
        evidence=evidence,
        case_catalog_version="acceptance-cases@161",
        artifact_schema_version="herdr-flow.artifacts@1",
        policy_version="herdr-flow.provider-policy@1",
        commands=(granular_provider_command(key.provider_executable),),
        host_facts={"hostname_digest": "sha256:" + "a" * 64},
        evidence_digests=("sha256:" + "8" * 64,),
        setup_facts={"synthetic_repository": True},
        lease_facts={"isolated_core_owned": True},
        external_state_facts={"default_core_touched": False},
        teardown_facts={"temporary_root_removed": True},
        verification_facts={"forbidden_operations_rejected": True},
        failure_evidence=(),
    )


if __name__ == "__main__":
    unittest.main()
