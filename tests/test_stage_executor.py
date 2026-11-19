from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from herdr_flow.artifacts import (
    ArtifactDecision,
    ArtifactExpectation,
    ArtifactRegistry,
    ArtifactValidationIssue,
)
from herdr_flow.agent_launcher import (
    LaunchContext,
    ProviderLaunchProfile,
    ProviderLauncher,
)
from herdr_flow.digests import Sha256Digest, canonical_sha256
from herdr_flow.herdr_adapter import HerdrAdapter, HerdrAdapterError
from herdr_flow.herdr_fake_core import ScriptedCall, StrictFakeCore
from herdr_flow.identities import derive_operation_id
from herdr_flow.run_store import RunStore
from herdr_flow.stage_executor import (
    StageAttemptSpec,
    StageExecutionResult,
    StageExecutor,
    StageExecutionError,
    StageProviderContext,
    StageWorkspaceGuard,
)
from herdr_flow.workflow import StageDefinition
from herdr_flow.workspace import CandidateManifest, WorkspaceInspector
from herdr_flow.workspace_set import WorkspaceSetInspector
from tests.test_artifacts import artifact_candidate, valid_artifacts
from tests.test_provider_launcher import captured_runtime_facts, certification_key
from tests.test_workspace import TemporaryGitRepository
from tests.test_workspace_set import WorkspaceSetTest


def _hello() -> ScriptedCall:
    return ScriptedCall(
        method="hello",
        params={"generation": 1, "framed": False},
        result={
            "generation": 1,
            "version": "0.1.21",
            "core": {"id": "core_fixture", "name": "fixture"},
            "framed": False,
            "methods": [
                "hello",
                "templates.list",
                "terminal.run",
                "terminal.list",
                "terminal.get",
                "terminal.wait",
                "terminal.send",
                "terminal.interrupt",
                "terminal.kill",
                "events.subscribe",
            ],
            "features": [],
        },
    )


def _terminal(*, sent: bool = True, started: bool | None = True) -> dict[str, object]:
    return {
        "address": "t7",
        "name": "hf_analysis_1",
        "template": "bug-analyzer",
        "parent": "t1",
        "labels": {
            "workflow": "bug-fix",
            "run": "r_example",
            "stage": "analysis",
            "attempt": "1",
            "role": "analyzer",
        },
        "argv": ["bug-analyzer", "task"],
        "cwd": "/attempt",
        "state": "live",
        "created_ms": 100,
        "screen": "exact",
        "cols": 200,
        "rows": 120,
        "status": {"state": "working", "kind": None, "msg": "analyzing"},
        "turn": 0,
        "reported": True,
        "first_message": {
            "sent": sent,
            "started": started,
            "turn": 0 if sent else None,
            "reason": None if sent else "blocked",
        },
    }


class InjectedStageCrash(RuntimeError):
    pass


class StageLaunchRecoveryTest(unittest.TestCase):
    def test_reviewer_task_contains_upstream_artifacts_and_candidate_fingerprint(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, base_spec = self._store_and_spec(root)
            upstream = (
                {
                    "artifact_type": "analysis",
                    "path": "stages/analysis/attempts/1/artifacts/analysis.json",
                    "sha256": "a" * 64,
                },
                {
                    "artifact_type": "change",
                    "path": "stages/implementation/attempts/1/artifacts/change.json",
                    "sha256": "b" * 64,
                },
            )
            subject = {
                "base_commit": "a" * 40,
                "change_fingerprint": "fp:exact-change",
            }
            expectation = replace(
                base_spec.expectation,
                schema_identity="review@1.0",
                artifact_type="review",
                stage="review",
                upstream_artifacts=upstream,
                subject_value=subject,
                subject_digest=canonical_sha256(subject),
            )
            stage = StageDefinition(
                id="review",
                role="reviewer",
                template="bug-reviewer",
                artifact_schema="review@1.0",
                gate="review",
                needs=("implementation",),
                concurrency_group="validation",
                transitions={},
            )
            spec = replace(
                base_spec,
                stage=stage,
                terminal_name="hf_review_1",
                artifact_target=base_spec.working_directory / "review.json",
                artifact_name="review.json",
                projection=WorkspaceSetInspector.project_role(
                    base_spec.workspace_guard.baseline,
                    "reviewer",
                    attempt_root=base_spec.working_directory,
                ),
                expectation=expectation,
                subject_fingerprint=expectation.subject_digest,
            )

            task = json.loads(spec.first_message())

            self.assertEqual(task["upstream_artifacts"], list(upstream))
            self.assertEqual(task["candidate_fingerprint"], "fp:exact-change")
            self.assertEqual(task["subject"]["sha256"], str(expectation.subject_digest))
            self.assertEqual(task["subject"]["value"], subject)

    def test_launch_receipt_binds_exact_terminal_and_restart_only_reattaches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            task = spec.first_message()
            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-analyzer", task],
                            "cwd": str(spec.working_directory),
                            "labels": dict(spec.terminal_labels),
                            "name": "hf_analysis_1",
                            "parent": "t1",
                            "wait": False,
                        },
                        result=_terminal(),
                    ),
                ]
            )

            with first.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(result.disposition, "launched")
            self.assertEqual(result.terminal_address, "t7")
            snapshot = store.inspect("r_example").snapshot
            self.assertIn("analysis/1", snapshot.attempts)
            operation = snapshot.operations[str(result.operation_id)]
            self.assertEqual(operation["status"], "verified")
            receipt_path = root / "runs" / "r_example" / operation["receipt"]["path"]
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(receipt["receipt"]["terminal_address"], "t7")
            self.assertEqual(receipt["receipt"]["core_id"], "core_fixture")
            delivery_id = StageExecutor.operation_id(
                spec, action_kind="initial_task_delivery", action_ordinal=1
            )
            delivery = snapshot.operations[str(delivery_id)]
            self.assertEqual(delivery["status"], "verified")
            delivery_path = (
                root / "runs" / "r_example" / delivery["receipt"]["path"]
            )
            delivery_receipt = json.loads(
                delivery_path.read_text(encoding="utf-8")
            )
            self.assertTrue(
                delivery_receipt["receipt"]["first_message"]["sent"]
            )
            first.assert_consumed()

            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(recovered.disposition, "reattached")
            self.assertEqual(recovered.terminal_address, "t7")
            second.assert_consumed()

    def test_provider_bootstrap_publishes_exact_terminal_launch_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            executable = root / "provider" / "traecli"
            executable.parent.mkdir()
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="analyzer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=("Read",),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            spec = replace(
                spec,
                provider_context=StageProviderContext(
                    profile=profile,
                    runtime_facts=facts,
                    certification_key=key,
                    certification_root=root / "certifications",
                ),
            )
            context_path = spec.working_directory / ".herdr-flow/launch-context.json"
            digest_path = spec.working_directory / ".herdr-flow/launch-context.sha256"
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-analyzer", spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "env": {
                                "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                                "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE": str(
                                    digest_path
                                ),
                            },
                            "labels": dict(spec.terminal_labels),
                            "name": spec.terminal_name,
                            "parent": spec.parent_terminal,
                            "wait": False,
                        },
                        result=_terminal(),
                    ),
                ]
            )

            with fake.connect() as connection:
                StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            digest = Sha256Digest.parse(digest_path.read_text(encoding="ascii").strip())
            context = ProviderLauncher.load_context(
                path=context_path, expected_digest=digest
            )
            self.assertIsInstance(context, LaunchContext)
            self.assertEqual(context.terminal_address, "t7")
            self.assertEqual(context.role, "analyzer")
            self.assertEqual(context.source_roots, spec.source_roots)
            self.assertEqual(context.capabilities, ("read_source",))
            fake.assert_consumed()

    def test_developer_launch_publishes_executable_exact_path_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            executable = root / "provider" / "traecli"
            executable.parent.mkdir()
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="developer-exact-paths",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=("Read", "Write", "Edit"),
                disallowed_tools=("Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            key = certification_key(executable, profile, facts)
            stage = StageDefinition(
                id="implementation",
                role="developer",
                template="bug-developer",
                artifact_schema="change@1.0",
                gate="change",
                needs=("analysis",),
                concurrency_group=None,
                transitions={},
            )
            expectation = replace(
                spec.expectation,
                schema_identity="change@1.0",
                artifact_type="change",
                stage="implementation",
            )
            projection = WorkspaceSetInspector.project_role(
                spec.workspace_guard.baseline,
                "developer",
                ownership=spec.workspace_guard.ownership,
                attempt_root=spec.working_directory,
            )
            spec = replace(
                spec,
                stage=stage,
                terminal_name="hf_implementation_1",
                artifact_target=spec.working_directory / "change.json",
                artifact_name="change.json",
                projection=projection,
                expectation=expectation,
                provider_context=StageProviderContext(
                    profile=profile,
                    runtime_facts=facts,
                    certification_key=key,
                    certification_root=root / "certifications",
                ),
            )
            context_path = spec.working_directory / ".herdr-flow/launch-context.json"
            digest_path = spec.working_directory / ".herdr-flow/launch-context.sha256"
            terminal = _terminal()
            terminal.update(
                {
                    "name": spec.terminal_name,
                    "template": spec.stage.template,
                    "parent": spec.parent_terminal,
                    "labels": dict(spec.terminal_labels),
                    "argv": [spec.stage.template, spec.first_message()],
                    "cwd": str(spec.working_directory),
                }
            )
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": spec.stage.template,
                                    "description": "Implement one approved change",
                                    "command": "herdr-flow agent launch --role developer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": [spec.stage.template, spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "env": {
                                "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                                "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE": str(
                                    digest_path
                                ),
                            },
                            "labels": dict(spec.terminal_labels),
                            "name": spec.terminal_name,
                            "parent": spec.parent_terminal,
                            "wait": False,
                        },
                        result=terminal,
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(result.disposition, "launched")
            digest = Sha256Digest.parse(
                digest_path.read_text(encoding="ascii").strip()
            )
            context = ProviderLauncher.load_context(
                path=context_path, expected_digest=digest
            )
            owned_source = (spec.source_roots[0] / "src/task.txt").resolve()
            self.assertEqual(context.role, "developer")
            self.assertIn(spec.working_directory.resolve(), context.writable_roots)
            self.assertIn(owned_source, context.writable_roots)
            self.assertNotIn(spec.source_roots[0].resolve(), context.writable_roots)
            fake.assert_consumed()

    def test_committer_launch_reserves_git_effects_for_coordinator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            executable = root / "provider" / "traecli"
            executable.parent.mkdir()
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="committer-read-only",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=(
                    "Read",
                    "Bash(git status --short)",
                    "Bash(git diff)",
                ),
                disallowed_tools=("Write", "Edit", "Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            stage = StageDefinition(
                id="commit",
                role="committer",
                template="bug-committer",
                artifact_schema="commit@1.0",
                gate="commit",
                needs=("review", "test"),
                concurrency_group=None,
                transitions={},
            )
            expectation = replace(
                spec.expectation,
                schema_identity="commit@1.0",
                artifact_type="commit",
                stage="commit",
            )
            projection = replace(
                WorkspaceSetInspector.project_role(
                    spec.workspace_guard.baseline,
                    "committer",
                    ownership=spec.workspace_guard.ownership,
                    attempt_root=spec.working_directory,
                ),
                capabilities=("inspect_git",),
                git_pathspec=(),
            )
            spec = replace(
                spec,
                stage=stage,
                terminal_name="hf_commit_1",
                artifact_target=spec.working_directory / "commit.json",
                artifact_name="commit.json",
                projection=projection,
                expectation=expectation,
                provider_context=StageProviderContext(
                    profile=profile,
                    runtime_facts=facts,
                    certification_key=certification_key(
                        executable, profile, facts
                    ),
                    certification_root=root / "certifications",
                ),
            )
            context_path = (
                spec.working_directory / ".herdr-flow/launch-context.json"
            )
            digest_path = (
                spec.working_directory / ".herdr-flow/launch-context.sha256"
            )
            terminal = _terminal()
            terminal.update(
                {
                    "name": spec.terminal_name,
                    "template": spec.stage.template,
                    "parent": spec.parent_terminal,
                    "labels": dict(spec.terminal_labels),
                    "argv": [spec.stage.template, spec.first_message()],
                    "cwd": str(spec.working_directory),
                }
            )
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": spec.stage.template,
                                    "description": "Approve one exact commit intent",
                                    "command": (
                                        "herdr-flow agent launch --role committer"
                                    ),
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": [spec.stage.template, spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "env": {
                                "HERDR_FLOW_LAUNCH_CONTEXT": str(context_path),
                                "HERDR_FLOW_LAUNCH_CONTEXT_DIGEST_FILE": str(
                                    digest_path
                                ),
                            },
                            "labels": dict(spec.terminal_labels),
                            "name": spec.terminal_name,
                            "parent": spec.parent_terminal,
                            "wait": False,
                        },
                        result=terminal,
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(result.disposition, "launched")
            digest = Sha256Digest.parse(
                digest_path.read_text(encoding="ascii").strip()
            )
            context = ProviderLauncher.load_context(
                path=context_path, expected_digest=digest
            )
            self.assertEqual(context.role, "committer")
            self.assertEqual(context.capabilities, ("inspect_git",))
            self.assertEqual(
                context.writable_roots,
                (spec.working_directory.resolve(),),
            )
            self.assertEqual(context.git_pathspec, ())
            self.assertIsNone(context.commit_message_file)
            self.assertIsNone(context.git_index_file)
            plan = ProviderLauncher.build_plan(
                context, inherited_environment={"PATH": "/usr/bin:/bin"}
            )
            self.assertNotIn("Bash(git add -- src/task.txt)", plan.argv)
            self.assertFalse(
                any("git commit" in argument for argument in plan.argv)
            )
            fake.assert_consumed()

    def test_stage_executor_recovers_prepared_coordinator_git_effect(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            target = spec.workspace_guard.baseline.member(
                spec.workspace_guard.baseline.target_workspace
            ).baseline
            owned = target.root / "src/task.txt"
            owned.write_bytes(b"coordinator-owned effect\n")
            candidate = CandidateManifest.capture(
                target, spec.workspace_guard.ownership
            )
            stage = StageDefinition(
                id="commit",
                role="committer",
                template="bug-committer",
                artifact_schema="commit@1.0",
                gate="commit",
                needs=("review", "test"),
                concurrency_group=None,
                transitions={},
            )
            subject = {
                "base_commit": target.head,
                "change_fingerprint": str(candidate.fingerprint),
            }
            expectation = replace(
                spec.expectation,
                schema_identity="commit@1.0",
                artifact_type="commit",
                stage="commit",
                subject_value=subject,
                subject_digest=canonical_sha256(subject),
            )
            spec = replace(
                spec,
                stage=stage,
                terminal_name="hf_commit_1",
                artifact_target=spec.working_directory / "commit.json",
                artifact_name="commit.json",
                projection=WorkspaceSetInspector.project_role(
                    spec.workspace_guard.baseline,
                    "committer",
                    ownership=spec.workspace_guard.ownership,
                    attempt_root=spec.working_directory,
                ),
                expectation=expectation,
                subject_fingerprint=expectation.subject_digest,
            )
            reference = {
                "artifact_type": "review",
                "path": "stages/review/attempts/1/artifacts/review.json",
                "sha256": "sha256:" + "a" * 64,
            }
            approval = artifact_candidate(
                expectation,
                outcome="approved",
                payload={
                    "base_head": target.head,
                    "subject": "fix: coordinator-owned exact effect",
                    "exact_paths": ["src/task.txt"],
                    "candidate_fingerprint": str(candidate.fingerprint),
                    "workspace_state": "approved candidate unchanged",
                    "review_artifact": reference,
                    "test_artifact": {
                        **reference,
                        "artifact_type": "test",
                    },
                },
            )
            with store.mutate(spec.run_id) as owner:
                owner.plan_attempt(
                    spec.stage.id,
                    spec.attempt_number,
                    {"fixture": "accepted Commit approval"},
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                approval_reference = owner.record_candidate(
                    spec.stage.id,
                    spec.attempt_number,
                    "candidate_commit_approval",
                    approval,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                owner.accept_artifact(
                    approval_reference,
                    spec.artifact_name,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
            crashed = StrictFakeCore([_hello()])

            def crash(boundary: str) -> None:
                if boundary == "after_commit_effect_prepare":
                    raise InjectedStageCrash(boundary)

            with crashed.connect() as connection:
                with self.assertRaises(InjectedStageCrash):
                    StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                        crash_hook=crash,
                    ).apply_commit_effect(
                        spec,
                        candidate=candidate,
                    )
            crashed.assert_consumed()

            fake = StrictFakeCore([_hello()])

            with fake.connect() as connection:
                receipt = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).apply_commit_effect(
                    spec,
                    candidate=candidate,
                )

            self.assertEqual(receipt.parent, target.head)
            self.assertEqual(receipt.files, ("src/task.txt",))
            self.assertEqual(receipt.candidate_fingerprint, candidate.fingerprint)
            self.assertEqual(receipt.provenance, "executed")
            operation_id = derive_operation_id(
                operation_id_version="herdr-flow.operation-id@1",
                run_id=spec.run_id,
                stage_id=spec.stage.id,
                attempt_number=spec.attempt_number,
                action_kind="git_commit",
                action_ordinal=1,
                subject_fingerprint=str(candidate.fingerprint),
                input_digest=str(spec.expectation.input_set_digest),
            )
            self.assertEqual(
                store.inspect(spec.run_id).snapshot.operations[str(operation_id)][
                    "status"
                ],
                "verified",
            )
            self.assertEqual(
                WorkspaceInspector._decode_text(
                    WorkspaceInspector._git(
                        target.root,
                        "diff-tree",
                        "--no-commit-id",
                        "--name-only",
                        "-r",
                        "HEAD",
                    )
                ),
                "src/task.txt\n",
            )
            fake.assert_consumed()

    def test_crash_after_launch_before_receipt_never_launches_a_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-analyzer", spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "labels": dict(spec.terminal_labels),
                            "name": "hf_analysis_1",
                            "parent": "t1",
                            "wait": False,
                        },
                        result=_terminal(),
                    ),
                ]
            )

            def crash(boundary: str) -> None:
                if boundary == "after_terminal_launch":
                    raise InjectedStageCrash(boundary)

            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.start(spec)
            first.assert_consumed()

            snapshot = store.inspect("r_example").snapshot
            operation = next(iter(snapshot.operations.values()))
            self.assertEqual(operation["status"], "prepared")
            self.assertIsNone(operation["receipt"])

            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.list",
                        params={"all": True, "labels": dict(spec.terminal_labels)},
                        result={
                            "terminals": [_terminal()],
                            "hidden_finished": 0,
                            "machines": [],
                        },
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(recovered.disposition, "human_required")
            self.assertEqual(recovered.reason_code, "launch_outcome_ambiguous")
            self.assertIsNone(recovered.terminal_address)
            second.assert_consumed()

    def test_valid_candidate_is_adopted_before_missing_launch_receipt_recovery(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)

            def crash(boundary: str) -> None:
                if boundary == "after_terminal_launch":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-analyzer", spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "labels": dict(spec.terminal_labels),
                            "name": spec.terminal_name,
                            "parent": spec.parent_terminal,
                            "wait": False,
                        },
                        result=_terminal(),
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.start(spec)
            first.assert_consumed()

            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            candidate = artifact_candidate(
                spec.expectation,
                outcome="confirmed",
                payload=valid_artifacts(evidence)[0][3],
            )
            spec.artifact_target.write_text(json.dumps(candidate), encoding="utf-8")

            second = StrictFakeCore([_hello()])
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)

            self.assertEqual(
                recovered.disposition, "semantic_outcome", recovered.reason_code
            )
            self.assertEqual(recovered.semantic_outcome, "confirmed")
            self.assertEqual(
                recovered.artifact_reference,
                "stages/analysis/attempts/1/artifacts/analysis.json",
            )
            second.assert_consumed()

    def test_admitted_attempt_candidate_precedes_start_and_reconcile_without_launch(
        self,
    ) -> None:
        for action in ("start", "reconcile"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)

                def crash(boundary: str) -> None:
                    if boundary == "after_attempt_plan":
                        raise InjectedStageCrash(boundary)

                first = StrictFakeCore([_hello()])
                with first.connect() as connection:
                    executor = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                        crash_hook=crash,
                    )
                    with self.assertRaises(InjectedStageCrash):
                        executor.start(spec)
                first.assert_consumed()
                snapshot = store.inspect("r_example").snapshot
                self.assertIn("analysis/1", snapshot.attempts)
                self.assertNotIn(str(spec.launch_operation_id), snapshot.operations)

                evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
                evidence.write_text("verified evidence\n", encoding="utf-8")
                candidate = artifact_candidate(
                    spec.expectation,
                    outcome="confirmed",
                    payload=valid_artifacts(evidence)[0][3],
                )
                spec.artifact_target.write_text(
                    json.dumps(candidate), encoding="utf-8"
                )

                second = StrictFakeCore([_hello()])
                with second.connect() as connection:
                    executor = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    )
                    recovered = getattr(executor, action)(spec)

                if action == "start":
                    self.assertEqual(recovered.disposition, "semantic_outcome")
                    self.assertEqual(recovered.semantic_outcome, "confirmed")
                else:
                    self.assertEqual(recovered.action, "use_accepted_artifact")
                self.assertNotIn(
                    str(spec.launch_operation_id),
                    store.inspect("r_example").snapshot.operations,
                )
                second.assert_consumed()

    def test_start_and_observe_adopt_accepted_artifact_before_mutable_candidate(
        self,
    ) -> None:
        for action in ("start", "observe"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)
                self._launch(store, spec)
                evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
                evidence.write_text("verified evidence\n", encoding="utf-8")
                candidate = artifact_candidate(
                    spec.expectation,
                    outcome="confirmed",
                    payload=valid_artifacts(evidence)[0][3],
                )
                spec.artifact_target.write_text(
                    json.dumps(candidate), encoding="utf-8"
                )
                accepting = StrictFakeCore([_hello()])
                with accepting.connect() as connection:
                    accepted = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).observe(spec)
                self.assertEqual(accepted.disposition, "semantic_outcome")
                accepting.assert_consumed()

                spec.artifact_target.write_text("{mutable-invalid", encoding="utf-8")
                recovering = StrictFakeCore([_hello()])
                with recovering.connect() as connection:
                    result = getattr(
                        StageExecutor(
                            store=store,
                            adapter=HerdrAdapter.open(connection),
                            artifacts=ArtifactRegistry.bug(),
                        ),
                        action,
                    )(spec)

                self.assertEqual(result.disposition, "semantic_outcome")
                self.assertEqual(result.semantic_outcome, "confirmed")
                self.assertEqual(
                    result.artifact_reference,
                    "stages/analysis/attempts/1/artifacts/analysis.json",
                )
                recovering.assert_consumed()

    def test_accepted_artifact_must_match_current_subject_identity(self) -> None:
        for action in ("start", "observe"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)
                self._launch(store, spec)
                evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
                evidence.write_text("verified evidence\n", encoding="utf-8")
                spec.artifact_target.write_text(
                    json.dumps(
                        artifact_candidate(
                            spec.expectation,
                            outcome="confirmed",
                            payload=valid_artifacts(evidence)[0][3],
                        )
                    ),
                    encoding="utf-8",
                )
                accepting = StrictFakeCore([_hello()])
                with accepting.connect() as connection:
                    StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).observe(spec)
                accepting.assert_consumed()

                different_subject = {
                    "base_commit": "b" * 40,
                    "change_fingerprint": None,
                }
                expectation = replace(
                    spec.expectation,
                    subject_value=different_subject,
                    subject_digest=canonical_sha256(different_subject),
                )
                mismatched = replace(
                    spec,
                    expectation=expectation,
                    subject_fingerprint=expectation.subject_digest,
                )
                recovering = StrictFakeCore([_hello()])
                with recovering.connect() as connection:
                    with self.assertRaises(StageExecutionError) as raised:
                        getattr(
                            StageExecutor(
                                store=store,
                                adapter=HerdrAdapter.open(connection),
                                artifacts=ArtifactRegistry.bug(),
                            ),
                            action,
                        )(mismatched)

                self.assertEqual(
                    raised.exception.reason_code, "accepted_artifact_mismatch"
                )
                recovering.assert_consumed()

    def test_accepted_artifact_from_obsolete_input_set_cannot_advance(self) -> None:
        for action in ("observe", "reconcile"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)
                self._launch(store, spec)
                evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
                evidence.write_text("verified evidence\n", encoding="utf-8")
                spec.artifact_target.write_text(
                    json.dumps(
                        artifact_candidate(
                            spec.expectation,
                            outcome="confirmed",
                            payload=valid_artifacts(evidence)[0][3],
                        )
                    ),
                    encoding="utf-8",
                )
                accepting = StrictFakeCore([_hello()])
                with accepting.connect() as connection:
                    StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).observe(spec)
                accepting.assert_consumed()

                with store.mutate("r_example") as owner:
                    owner.accept_input(
                        "clarification_1",
                        blocking_event="operator_resolution",
                        supplement={"answer": "new evidence"},
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )

                recovering = StrictFakeCore([_hello()])
                with recovering.connect() as connection:
                    with self.assertRaises(StageExecutionError) as raised:
                        getattr(
                            StageExecutor(
                                store=store,
                                adapter=HerdrAdapter.open(connection),
                                artifacts=ArtifactRegistry.bug(),
                            ),
                            action,
                        )(spec)

                self.assertEqual(
                    raised.exception.reason_code, "accepted_artifact_mismatch"
                )
                recovering.assert_consumed()

    def test_developer_candidate_precedes_exact_path_launch_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, base_spec = self._store_and_spec(root)
            executable = root / "provider" / "traecli"
            executable.parent.mkdir()
            executable.write_bytes(b"#!/bin/sh\nexit 0\n")
            executable.chmod(0o700)
            profile = ProviderLaunchProfile(
                provider="traex",
                executable=executable,
                model="GPT-5.6-Sol",
                launch_profile="embedded-herdr",
                permission_profile="developer-exact-paths",
                sandbox="workspace-write",
                permission_mode="default",
                approval_policy="never",
                allowed_tools=("Read", "Write", "Edit"),
                disallowed_tools=("Agent", "Task"),
                credential_environment=(),
                automatic_eligible=True,
            )
            facts = captured_runtime_facts(executable)
            stage = StageDefinition(
                id="implementation",
                role="developer",
                template="bug-developer",
                artifact_schema="change@1.0",
                gate="change",
                needs=("analysis",),
                concurrency_group=None,
                transitions={},
            )
            expectation = replace(
                base_spec.expectation,
                schema_identity="change@1.0",
                artifact_type="change",
                stage="implementation",
            )
            projection = WorkspaceSetInspector.project_role(
                base_spec.workspace_guard.baseline,
                "developer",
                ownership=base_spec.workspace_guard.ownership,
                attempt_root=base_spec.working_directory,
            )
            spec = replace(
                base_spec,
                stage=stage,
                terminal_name="hf_implementation_1",
                artifact_target=base_spec.working_directory / "change.json",
                artifact_name="change.json",
                projection=projection,
                expectation=expectation,
                provider_context=None,
            )

            def crash(boundary: str) -> None:
                if boundary == "after_attempt_plan":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore([_hello()])
            with first.connect() as connection:
                with self.assertRaises(InjectedStageCrash):
                    StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                        crash_hook=crash,
                    ).start(spec)
            first.assert_consumed()

            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            (spec.source_roots[0] / "src" / "task.txt").write_text(
                "implemented developer change\n", encoding="utf-8"
            )
            schema, artifact_type, outcome, payload = valid_artifacts(evidence)[1]
            self.assertEqual((schema, artifact_type), ("change@1.0", "change"))
            spec.artifact_target.write_text(
                json.dumps(
                    artifact_candidate(
                        expectation, outcome=outcome, payload=payload
                    )
                ),
                encoding="utf-8",
            )
            spec = replace(
                spec,
                provider_context=StageProviderContext(
                    profile=profile,
                    runtime_facts=facts,
                    certification_key=certification_key(executable, profile, facts),
                    certification_root=root / "certifications",
                ),
            )
            second = StrictFakeCore([_hello()])
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(
                recovered.disposition, "semantic_outcome", recovered.reason_code
            )
            self.assertEqual(recovered.semantic_outcome, "implemented")
            self.assertNotIn(
                str(spec.launch_operation_id),
                store.inspect("r_example").snapshot.operations,
            )
            second.assert_consumed()

    def test_prepared_launch_with_no_terminal_still_never_replays(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)

            def crash(boundary: str) -> None:
                if boundary == "before_terminal_launch":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.start(spec)
            first.assert_consumed()

            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.list",
                        params={"all": True, "labels": dict(spec.terminal_labels)},
                        result={"terminals": [], "hidden_finished": 0, "machines": []},
                    ),
                ]
            )
            with second.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)
            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "launch_effect_absence_unproven")
            second.assert_consumed()

    def test_failed_first_message_is_durable_and_never_blindly_resent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="templates.list",
                        params={},
                        result={
                            "templates": [
                                {
                                    "name": "bug-analyzer",
                                    "description": "Analyze one bug",
                                    "command": "herdr-flow agent launch --role analyzer",
                                }
                            ]
                        },
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-analyzer", spec.first_message()],
                            "cwd": str(spec.working_directory),
                            "labels": dict(spec.terminal_labels),
                            "name": spec.terminal_name,
                            "parent": spec.parent_terminal,
                            "wait": False,
                        },
                        result=_terminal(sent=False, started=None),
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "first_message_not_sent")
            operation = store.inspect("r_example").snapshot.operations[
                str(result.operation_id)
            ]
            self.assertEqual(operation["status"], "verified")
            delivery_id = StageExecutor.operation_id(
                spec, action_kind="initial_task_delivery", action_ordinal=1
            )
            self.assertEqual(
                store.inspect("r_example").snapshot.operations[str(delivery_id)][
                    "status"
                ],
                "ambiguous",
            )
            fake.assert_consumed()

    def test_delivery_crash_boundaries_never_relaunch_or_resend(self) -> None:
        for boundary in ("after_launch_receipt", "after_delivery_receipt"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)

                def crash(observed: str) -> None:
                    if observed == boundary:
                        raise InjectedStageCrash(boundary)

                first = StrictFakeCore(
                    [
                        _hello(),
                        ScriptedCall(
                            method="templates.list",
                            params={},
                            result={
                                "templates": [
                                    {
                                        "name": "bug-analyzer",
                                        "description": "Analyze one bug",
                                        "command": "herdr-flow agent launch --role analyzer",
                                    }
                                ]
                            },
                        ),
                        ScriptedCall(
                            method="terminal.run",
                            params={
                                "argv": ["bug-analyzer", spec.first_message()],
                                "cwd": str(spec.working_directory),
                                "labels": dict(spec.terminal_labels),
                                "name": spec.terminal_name,
                                "parent": spec.parent_terminal,
                                "wait": False,
                            },
                            result=_terminal(),
                        ),
                    ]
                )
                with first.connect() as connection:
                    executor = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                        crash_hook=crash,
                    )
                    with self.assertRaises(InjectedStageCrash):
                        executor.start(spec)
                first.assert_consumed()

                recovery_script = [_hello()]
                if boundary == "after_delivery_receipt":
                    recovery_script.append(
                        ScriptedCall(
                            method="terminal.get",
                            params={"terminal": "t7"},
                            result=_terminal(),
                        )
                    )
                second = StrictFakeCore(recovery_script)
                with second.connect() as connection:
                    recovered = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).start(spec)

                if boundary == "after_launch_receipt":
                    self.assertEqual(recovered.disposition, "human_required")
                    self.assertEqual(
                        recovered.reason_code, "initial_task_delivery_unknown"
                    )
                    third = StrictFakeCore([_hello()])
                    with third.connect() as connection:
                        decision = StageExecutor(
                            store=store,
                            adapter=HerdrAdapter.open(connection),
                            artifacts=ArtifactRegistry.bug(),
                        ).reconcile(spec)
                    self.assertEqual(decision.action, "human_required")
                    self.assertEqual(
                        decision.reason_code, "initial_task_delivery_unknown"
                    )
                    third.assert_consumed()
                else:
                    self.assertEqual(recovered.disposition, "reattached")
                    self.assertEqual(recovered.terminal_address, "t7")
                second.assert_consumed()

    def test_wait_timeout_remains_attached_and_never_relaunches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.wait",
                        params={"terminal": "t7", "timeout": 5.0},
                        result={
                            "terminal": "t7",
                            "ended": False,
                            "reason": "timeout",
                            "turn": 0,
                            "children": [],
                            "status": "working",
                        },
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec, wait_timeout=5.0)

            self.assertEqual(result.disposition, "timeout")
            self.assertEqual(result.reason_code, "wait_timeout")
            self.assertEqual(result.terminal_address, "t7")
            operation = store.inspect("r_example").snapshot.operations[
                str(result.operation_id)
            ]
            self.assertEqual(len(operation["observations"]), 1)
            fake.assert_consumed()

    def test_block_exit_loss_and_environment_failure_are_distinct(self) -> None:
        self.assertEqual(
            StageExecutor.artifact_disposition("environment_failure"),
            "environment_failure",
        )
        cases = ("blocked", "exit", "lost")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)
                self._launch(store, spec)
                terminal = _terminal()
                script: list[ScriptedCall] = [_hello()]
                if case == "lost":
                    script.append(
                        ScriptedCall(
                            method="terminal.get",
                            params={"terminal": "t7"},
                            error={
                                "code": -32000,
                                "message": "terminal gone",
                                "data": {"kind": "not_found"},
                            },
                        )
                    )
                    expected = ("terminal_lost", "terminal_lost_without_artifact")
                else:
                    if case == "blocked":
                        terminal["status"] = {
                            "state": "blocked",
                            "kind": "auth",
                            "msg": "login required",
                        }
                        expected = ("provider_blocked", "provider_blocked_auth")
                    else:
                        expected = ("exited", "terminal_exited_without_artifact")
                    script.append(
                        ScriptedCall(
                            method="terminal.get",
                            params={"terminal": "t7"},
                            result=terminal,
                        )
                    )
                    if case == "exit":
                        script.append(
                            ScriptedCall(
                                method="terminal.wait",
                                params={"terminal": "t7"},
                                result={
                                    "terminal": "t7",
                                    "ended": True,
                                    "reason": "exit",
                                    "turn": 1,
                                    "children": [],
                                    "exit_code": 17,
                                },
                            )
                        )
                fake = StrictFakeCore(script)
                with fake.connect() as connection:
                    result = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).observe(spec)
                self.assertEqual(
                    (result.disposition, result.reason_code), expected
                )
                fake.assert_consumed()

    def test_terminal_completion_crash_recovers_candidate_before_terminal_lookup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)

            def crash(boundary: str) -> None:
                if boundary == "after_terminal_observation":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.wait",
                        params={"terminal": "t7"},
                        result={
                            "terminal": "t7",
                            "ended": True,
                            "reason": "exit",
                            "turn": 1,
                            "children": [],
                            "exit_code": 0,
                        },
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.observe(spec)
            first.assert_consumed()

            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            candidate = artifact_candidate(
                spec.expectation,
                outcome="confirmed",
                payload=valid_artifacts(evidence)[0][3],
            )
            spec.artifact_target.write_text(json.dumps(candidate), encoding="utf-8")
            second = StrictFakeCore([_hello()])
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)

            self.assertEqual(recovered.disposition, "semantic_outcome")
            self.assertEqual(recovered.semantic_outcome, "confirmed")
            second.assert_consumed()

    def test_valid_candidate_is_accepted_before_terminal_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            payload = valid_artifacts(evidence)[0][3]
            candidate = artifact_candidate(
                spec.expectation, outcome="confirmed", payload=payload
            )
            spec.artifact_target.write_text(
                json.dumps(candidate), encoding="utf-8"
            )
            fake = StrictFakeCore([_hello()])

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)

            self.assertEqual(result.disposition, "semantic_outcome")
            self.assertEqual(result.semantic_outcome, "confirmed")
            self.assertIsNotNone(result.artifact_reference)
            snapshot = store.inspect("r_example").snapshot
            self.assertIn("analysis/1/analysis.json", snapshot.artifacts)
            fake.assert_consumed()

    def test_read_only_role_rejects_target_workspace_changes_before_acceptance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            candidate = artifact_candidate(
                spec.expectation,
                outcome="confirmed",
                payload=valid_artifacts(evidence)[0][3],
            )
            spec.artifact_target.write_text(
                json.dumps(candidate), encoding="utf-8"
            )
            (spec.source_roots[0] / "src" / "task.txt").write_text(
                "unauthorized analyzer edit\n", encoding="utf-8"
            )
            fake = StrictFakeCore([_hello()])

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "external_workspace_drift")
            self.assertNotIn(
                "analysis/1/analysis.json", store.inspect("r_example").snapshot.artifacts
            )
            fake.assert_consumed()

    def test_invalid_candidate_sends_one_durable_format_repair(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            spec.artifact_target.write_text("{}", encoding="utf-8")
            registry = ArtifactRegistry.bug()
            decision = registry.validate_candidate(
                {}, expectation=spec.expectation, format_repairs_used=0
            )
            feedback = StageExecutor.format_repair_message(decision)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.send",
                        params={
                            "force": False,
                            "terminal": "t7",
                            "text": feedback,
                            "wait": False,
                        },
                        result={
                            "turn": 1,
                            "started": True,
                            "status": "working",
                            "wait": None,
                        },
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=registry,
                ).observe(spec)

            self.assertEqual(result.disposition, "format_failure")
            self.assertEqual(result.reason_code, "artifact_invalid")
            send_id = StageExecutor.operation_id(
                spec, action_kind="format_repair_feedback", action_ordinal=1
            )
            operation = store.inspect("r_example").snapshot.operations[str(send_id)]
            self.assertEqual(operation["status"], "verified")
            with store.mutate("r_example") as owner:
                intent = owner.read_operation_intent(send_id)
            self.assertEqual(
                intent["candidate_digest"],
                str(Sha256Digest.from_bytes(b"{}")),
            )
            fake.assert_consumed()

    def test_malformed_candidate_is_retained_and_receives_only_one_format_repair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            raw_candidate = b"{not-json"
            spec.artifact_target.write_bytes(raw_candidate)
            decision = ArtifactDecision(
                accepted=False,
                action="request_format_repair",
                reason_code="artifact_invalid",
                errors=(
                    ArtifactValidationIssue(
                        code="artifact_candidate_format_invalid",
                        path="$",
                        message="Artifact candidate is not one UTF-8 JSON object",
                    ),
                ),
                artifact=None,
                format_repairs_used=0,
            )
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.send",
                        params={
                            "force": False,
                            "terminal": "t7",
                            "text": StageExecutor.format_repair_message(decision),
                            "wait": False,
                        },
                        result={
                            "turn": 1,
                            "started": True,
                            "status": "working",
                            "wait": None,
                        },
                    ),
                ]
            )
            with fake.connect() as connection:
                first = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)

            self.assertEqual(first.disposition, "format_failure")
            candidate_files = tuple(
                (root / "runs" / "r_example" / "stages" / "analysis" / "attempts" / "1" / "candidates").glob("*.json")
            )
            self.assertEqual(len(candidate_files), 1)
            retained = json.loads(candidate_files[0].read_text(encoding="utf-8"))
            self.assertEqual(
                retained["artifact"]["schema"],
                "herdr-flow.malformed-artifact-candidate@1",
            )
            self.assertEqual(
                retained["artifact"]["content_base64"], "e25vdC1qc29u"
            )
            fake.assert_consumed()

            pending = StrictFakeCore([_hello()])
            with pending.connect() as connection:
                second = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)
            self.assertEqual(second.disposition, "format_failure")
            self.assertEqual(second.reason_code, "format_repair_pending")
            self.assertEqual(len(tuple(candidate_files[0].parent.glob("*.json"))), 1)
            pending.assert_consumed()

            spec.artifact_target.write_bytes(b"{still-not-json")
            exhausted = StrictFakeCore([_hello()])
            with exhausted.connect() as connection:
                third = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).observe(spec)
            self.assertEqual(third.disposition, "human_required")
            self.assertEqual(third.reason_code, "artifact_invalid_after_repair")
            self.assertEqual(len(tuple(candidate_files[0].parent.glob("*.json"))), 2)
            exhausted.assert_consumed()

    def test_candidate_and_acceptance_crashes_replay_without_duplicate_effects(self) -> None:
        for boundary in (
            "before_candidate_record",
            "after_candidate_record",
            "after_artifact_acceptance",
        ):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store, spec = self._store_and_spec(root)
                self._launch(store, spec)
                evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
                evidence.write_text("verified evidence\n", encoding="utf-8")
                candidate = artifact_candidate(
                    spec.expectation,
                    outcome="confirmed",
                    payload=valid_artifacts(evidence)[0][3],
                )
                spec.artifact_target.write_text(
                    json.dumps(candidate), encoding="utf-8"
                )
                armed = True

                def crash(observed: str) -> None:
                    nonlocal armed
                    if armed and observed == boundary:
                        armed = False
                        raise InjectedStageCrash(boundary)

                first = StrictFakeCore([_hello()])
                with first.connect() as connection:
                    executor = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                        crash_hook=crash,
                    )
                    with self.assertRaises(InjectedStageCrash):
                        executor.observe(spec)
                first.assert_consumed()

                second = StrictFakeCore([_hello()])
                with second.connect() as connection:
                    recovered = StageExecutor(
                        store=store,
                        adapter=HerdrAdapter.open(connection),
                        artifacts=ArtifactRegistry.bug(),
                    ).observe(spec)
                self.assertEqual(recovered.disposition, "semantic_outcome")
                snapshot = store.inspect("r_example").snapshot
                self.assertEqual(
                    tuple(snapshot.artifacts), ("analysis/1/analysis.json",)
                )
                second.assert_consumed()

    def test_mandatory_teardown_may_kill_only_after_interrupt_did_not_stop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            finished = _terminal()
            finished.update(
                {"state": "finished", "status": None, "exit_code": 0, "reason": "killed"}
            )
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                    ScriptedCall(
                        method="terminal.kill",
                        params={"caller": "t1", "terminal": "t7"},
                        result=finished,
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")

            self.assertEqual(result.disposition, "teardown_complete")
            self.assertEqual(result.reason_code, "mandatory_teardown")
            fake.assert_consumed()

    def test_mandatory_teardown_requires_finished_kill_postcondition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            still_running = _terminal()
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                    ScriptedCall(
                        method="terminal.kill",
                        params={"caller": "t1", "terminal": "t7"},
                        result=still_running,
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "kill_postcondition_unverified")
            kill_id = StageExecutor.operation_id(
                spec, action_kind="terminal_kill", action_ordinal=1
            )
            operation = store.inspect("r_example").snapshot.operations[str(kill_id)]
            self.assertEqual(operation["status"], "failed")
            fake.assert_consumed()

    def test_mandatory_teardown_resumes_kill_after_timed_out_interrupt_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)

            def crash(boundary: str) -> None:
                if boundary == "after_interrupt_receipt":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.stop(spec, reason="mandatory_teardown")
            first.assert_consumed()

            finished = _terminal()
            finished.update(
                {"state": "finished", "status": None, "exit_code": 0, "reason": "killed"}
            )
            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.kill",
                        params={"caller": "t1", "terminal": "t7"},
                        result=finished,
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")
            self.assertEqual(recovered.disposition, "teardown_complete")
            kill_id = StageExecutor.operation_id(
                spec, action_kind="terminal_kill", action_ordinal=1
            )
            self.assertEqual(
                store.inspect("r_example").snapshot.operations[str(kill_id)]["status"],
                "verified",
            )
            second.assert_consumed()

    def test_mandatory_teardown_adopts_finished_terminal_without_preparing_kill(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)

            def crash(boundary: str) -> None:
                if boundary == "after_interrupt_receipt":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.stop(spec, reason="mandatory_teardown")
            first.assert_consumed()

            finished = _terminal()
            finished.update(
                {"state": "finished", "status": None, "exit_code": 0, "reason": "exit"}
            )
            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=finished,
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")

            self.assertEqual(recovered.disposition, "teardown_complete")
            kill_id = StageExecutor.operation_id(
                spec, action_kind="terminal_kill", action_ordinal=1
            )
            self.assertNotIn(
                str(kill_id), store.inspect("r_example").snapshot.operations
            )
            second.assert_consumed()

    def test_mandatory_teardown_adopts_interrupt_effect_after_receipt_crash(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)

            def crash(boundary: str) -> None:
                if boundary == "after_terminal_interrupt":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "stopped", "key": "esc"},
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.stop(spec, reason="mandatory_teardown")
            first.assert_consumed()

            finished = _terminal()
            finished.update(
                {"state": "finished", "status": None, "exit_code": 0, "reason": "exit"}
            )
            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=finished,
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")

            self.assertEqual(recovered.disposition, "teardown_complete")
            interrupt_id = StageExecutor.operation_id(
                spec, action_kind="terminal_interrupt", action_ordinal=1
            )
            operation = store.inspect("r_example").snapshot.operations[
                str(interrupt_id)
            ]
            self.assertEqual(operation["status"], "adopted")
            second.assert_consumed()

    def test_mandatory_teardown_adopts_prepared_kill_after_effect_crash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            finished = _terminal()
            finished.update(
                {"state": "finished", "status": None, "exit_code": 0, "reason": "killed"}
            )

            def crash(boundary: str) -> None:
                if boundary == "after_terminal_kill":
                    raise InjectedStageCrash(boundary)

            first = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                    ScriptedCall(
                        method="terminal.kill",
                        params={"caller": "t1", "terminal": "t7"},
                        result=finished,
                    ),
                ]
            )
            with first.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                    crash_hook=crash,
                )
                with self.assertRaises(InjectedStageCrash):
                    executor.stop(spec, reason="mandatory_teardown")
            first.assert_consumed()

            second = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=finished,
                    ),
                ]
            )
            with second.connect() as connection:
                recovered = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="mandatory_teardown")

            self.assertEqual(recovered.disposition, "teardown_complete")
            kill_id = StageExecutor.operation_id(
                spec, action_kind="terminal_kill", action_ordinal=1
            )
            operation = store.inspect("r_example").snapshot.operations[str(kill_id)]
            self.assertEqual(operation["status"], "adopted")
            second.assert_consumed()

    def test_reconcile_accepts_existing_candidate_before_terminal_recovery(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            evidence = root / "runs" / "r_example" / "evidence" / "proof.txt"
            evidence.write_text("verified evidence\n", encoding="utf-8")
            candidate = artifact_candidate(
                spec.expectation,
                outcome="confirmed",
                payload=valid_artifacts(evidence)[0][3],
            )
            spec.artifact_target.write_text(json.dumps(candidate), encoding="utf-8")
            fake = StrictFakeCore([_hello()])

            with fake.connect() as connection:
                decision = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).reconcile(spec)

            self.assertEqual(decision.action, "use_accepted_artifact")
            self.assertIsNone(decision.reason_code)
            self.assertIn(
                "analysis/1/analysis.json",
                store.inspect("r_example").snapshot.artifacts,
            )
            fake.assert_consumed()

    def test_reconcile_starts_from_fresh_snapshot_and_reattaches_exact_address(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="events.subscribe",
                        params={
                            "labels": dict(spec.terminal_labels),
                            "terminal": "t7",
                        },
                        result={"channel": None, "seq": 41, "terminals": [_terminal()]},
                    ),
                ]
            )

            with fake.connect() as connection:
                decision = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).reconcile(spec)

            self.assertEqual(decision.action, "reattach_exact")
            self.assertEqual(decision.terminal_address, "t7")
            operation = store.inspect("r_example").snapshot.operations[
                str(spec.launch_operation_id)
            ]
            self.assertGreaterEqual(len(operation["observations"]), 1)
            fake.assert_consumed()

    def test_reconcile_replaces_stale_observer_view_with_empty_fresh_snapshot(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            stale = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="events.subscribe",
                        params={
                            "labels": dict(spec.terminal_labels),
                            "terminal": "t7",
                        },
                        result={
                            "channel": None,
                            "seq": 51,
                            "terminals": [_terminal()],
                        },
                        disconnect_after=True,
                    ),
                ]
            )
            with stale.connect() as connection:
                observer = HerdrAdapter.open(connection).subscribe_events(
                    labels=spec.terminal_labels,
                    terminal="t7",
                )
                self.assertEqual(observer.snapshot.terminals[0].address, "t7")
                with self.assertRaises(HerdrAdapterError) as lost:
                    observer.next_update()
            self.assertEqual(lost.exception.reason_code, "observer_disconnected")
            stale.assert_consumed()

            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="events.subscribe",
                        params={
                            "labels": dict(spec.terminal_labels),
                            "terminal": "t7",
                        },
                        result={"channel": None, "seq": 52, "terminals": []},
                    ),
                ]
            )

            with fake.connect() as connection:
                decision = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).reconcile(spec)

            self.assertEqual(decision.action, "new_recovery_attempt")
            self.assertEqual(decision.reason_code, "exact_terminal_lost")
            self.assertEqual(decision.terminal_address, "t7")
            fake.assert_consumed()

    def test_interrupt_is_available_only_for_explicit_cancel_or_teardown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)

            forbidden = StrictFakeCore([_hello()])
            with forbidden.connect() as connection:
                executor = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                )
                with self.assertRaises(StageExecutionError) as raised:
                    executor.stop(spec, reason="timeout")
            self.assertEqual(raised.exception.reason_code, "terminal_stop_forbidden")
            forbidden.assert_consumed()

            allowed = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "stopped", "key": "esc"},
                    ),
                ]
            )
            with allowed.connect() as connection:
                stopped = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="explicit_cancel")

            self.assertEqual(stopped.disposition, "terminal_stopped")
            self.assertEqual(stopped.reason_code, "explicit_cancel")
            self.assertEqual(
                store.inspect("r_example").snapshot.desired_action,
                "cancel_requested",
            )
            operation = store.inspect("r_example").snapshot.operations[
                str(stopped.operation_id)
            ]
            self.assertEqual(operation["status"], "verified")
            allowed.assert_consumed()

    def test_explicit_cancel_timeout_requires_human_and_never_reports_stopped(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        result=_terminal(),
                    ),
                    ScriptedCall(
                        method="terminal.interrupt",
                        params={"terminal": "t7", "timeout": 10.0},
                        result={"outcome": "timed_out", "key": "esc"},
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="explicit_cancel")

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "interrupt_did_not_stop_terminal")
            operation = store.inspect("r_example").snapshot.operations[
                str(result.operation_id)
            ]
            self.assertEqual(operation["status"], "failed")
            fake.assert_consumed()

    def test_cancel_request_is_durable_before_terminal_reconciliation_and_blocks_start(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            stopping = StrictFakeCore([_hello()])
            with stopping.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="explicit_cancel")

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "launch_outcome_ambiguous")
            snapshot = store.inspect("r_example").snapshot
            self.assertEqual(snapshot.desired_action, "cancel_requested")
            self.assertTrue(
                any(
                    record["event_type"] == "cancel_requested"
                    for record in store.inspect("r_example").journal
                )
            )
            stopping.assert_consumed()

            blocked = StrictFakeCore([_hello()])
            with blocked.connect() as connection:
                start_result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).start(spec)
            self.assertEqual(start_result.disposition, "human_required")
            self.assertEqual(start_result.reason_code, "cancel_requested")
            self.assertNotIn(
                str(spec.launch_operation_id),
                store.inspect("r_example").snapshot.operations,
            )
            blocked.assert_consumed()

    def test_cancel_request_remains_durable_when_exact_terminal_is_lost(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, spec = self._store_and_spec(root)
            self._launch(store, spec)
            fake = StrictFakeCore(
                [
                    _hello(),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "t7"},
                        error={
                            "code": -32000,
                            "message": "terminal gone",
                            "data": {"kind": "not_found"},
                        },
                    ),
                ]
            )

            with fake.connect() as connection:
                result = StageExecutor(
                    store=store,
                    adapter=HerdrAdapter.open(connection),
                    artifacts=ArtifactRegistry.bug(),
                ).stop(spec, reason="explicit_cancel")

            self.assertEqual(result.disposition, "human_required")
            self.assertEqual(result.reason_code, "terminal_stop_outcome_ambiguous")
            snapshot = store.inspect("r_example").snapshot
            self.assertEqual(snapshot.desired_action, "cancel_requested")
            interrupt_id = StageExecutor.operation_id(
                spec, action_kind="terminal_interrupt", action_ordinal=1
            )
            self.assertNotIn(str(interrupt_id), snapshot.operations)
            fake.assert_consumed()

    @staticmethod
    def _store_and_spec(root: Path) -> tuple[RunStore, StageAttemptSpec]:
        store = RunStore(root / "runs")
        created = store.create(
            "r_example",
            request={"description": "reproducible crash"},
            run_context={"workflow": "bug-fix", "workflow_version": "1.0.0"},
        )
        attempt = root / "attempt"
        attempt.mkdir()
        target = TemporaryGitRepository(root / "source")
        analysis = TemporaryGitRepository(root / "analysis")
        test_provider = TemporaryGitRepository(root / "test-provider")
        target.write("src/task.txt", b"baseline\n")
        target.write("docs/instruction.md", b"target instructions\n")
        target.write(".gitignore", b"build/\n")
        analysis.write("skills/diagnose/SKILL.md", b"diagnosis skill\n")
        test_provider.write("cases/smoke.yaml", b"id: smoke\n")
        for repository in (target, analysis, test_provider):
            repository.commit_all()
        project = WorkspaceSetTest.resolved_project(
            target, analysis, test_provider
        )
        workspace_set = WorkspaceSetInspector.admit(
            project, generated_roots=("build",)
        )
        ownership = WorkspaceInspector.claim(
            workspace_set.member("target").baseline, ("src/task.txt",)
        )
        subject = {"base_commit": "a" * 40, "change_fingerprint": None}
        expectation = ArtifactExpectation(
            schema_identity="analysis@1.0",
            artifact_type="analysis",
            run_id="r_example",
            workflow_name="bug-fix",
            workflow_version="1.0.0",
            stage="analysis",
            attempt=1,
            input_set_schema="herdr-flow.input-set@1",
            input_set_digest=created.snapshot.input_set_digest,
            upstream_artifacts=(),
            subject_schema="bug-candidate@1",
            subject_value=subject,
            subject_digest=canonical_sha256(subject),
            run_root=root / "runs" / "r_example",
        )
        stage = StageDefinition(
            id="analysis",
            role="analyzer",
            template="bug-analyzer",
            artifact_schema="analysis@1.0",
            gate="analysis",
            needs=(),
            concurrency_group=None,
            transitions={},
        )
        projection = WorkspaceSetInspector.project_role(
            workspace_set, "analyzer", attempt_root=attempt
        )
        return store, StageAttemptSpec(
            run_id="r_example",
            workflow_name="bug-fix",
            workflow_version="1.0.0",
            stage=stage,
            attempt_number=1,
            attempt_kind="normal",
            instruction="Diagnose the frozen bug candidate.",
            coordinator_address="t1",
            terminal_name="hf_analysis_1",
            parent_terminal="t1",
            working_directory=attempt,
            artifact_target=attempt / "analysis.json",
            artifact_name="analysis.json",
            source_roots=(target.root.resolve(),),
            projection=projection,
            expectation=expectation,
            subject_fingerprint=Sha256Digest.parse(str(expectation.subject_digest)),
            core_namespace="test-session",
            machine_identity="local-machine",
            provider_identity="scripted-analyzer",
            provider_session_id="provider-session-analysis-1",
            workspace_guard=StageWorkspaceGuard(
                baseline=workspace_set,
                project=project,
                ownership=ownership,
            ),
        )

    @staticmethod
    def _launch(store: RunStore, spec: StageAttemptSpec) -> StageExecutionResult:
        fake = StrictFakeCore(
            [
                _hello(),
                ScriptedCall(
                    method="templates.list",
                    params={},
                    result={
                        "templates": [
                            {
                                "name": "bug-analyzer",
                                "description": "Analyze one bug",
                                "command": "herdr-flow agent launch --role analyzer",
                            }
                        ]
                    },
                ),
                ScriptedCall(
                    method="terminal.run",
                    params={
                        "argv": ["bug-analyzer", spec.first_message()],
                        "cwd": str(spec.working_directory),
                        "labels": dict(spec.terminal_labels),
                        "name": spec.terminal_name,
                        "parent": spec.parent_terminal,
                        "wait": False,
                    },
                    result=_terminal(),
                ),
            ]
        )
        with fake.connect() as connection:
            result = StageExecutor(
                store=store,
                adapter=HerdrAdapter.open(connection),
                artifacts=ArtifactRegistry.bug(),
            ).start(spec)
        fake.assert_consumed()
        return result


if __name__ == "__main__":
    unittest.main()
