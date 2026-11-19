from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from dataclasses import replace
import unittest

from herdr_flow.artifacts import ArtifactDecision
from herdr_flow.canonical import canonical_json_bytes
from herdr_flow.bug_loop import (
    BugLoopCoordinator,
    BugLoopError,
    BugLoopPlanner,
    FeedbackBundle,
    DeveloperConversationFacts,
    CommitReadinessFacts,
    RepairAdmissionFacts,
    RepairChangeFacts,
    RepairChangeResult,
    RepairTaskSpec,
    SiblingDisposition,
    SiblingResult,
    ValidationCohort,
    ValidationCohortSpec,
)
from herdr_flow.gates import GateCounters
from herdr_flow.herdr_adapter import HerdrAdapter
from herdr_flow.herdr_fake_core import ScriptedCall, StrictFakeCore
from herdr_flow.identities import OperationId, derive_operation_id
from herdr_flow.digests import Sha256Digest
from herdr_flow.run_store import RunStore
from herdr_flow.workspace import CandidateManifest, WorkspaceInspector
from herdr_flow.workspace_set import WorkspaceSetInspector
from tests.test_workspace import TemporaryGitRepository
from tests.test_workspace_set import WorkspaceSetTest


class BugLoopPlannerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cohort = ValidationCohort.freeze(
            cohort_spec()
        )
        self.planner = BugLoopPlanner()

    def test_durable_sibling_acceptance_replays_after_coordinator_restart(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()

            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                waiting = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review", "passed", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )
                self.assertEqual(waiting.action, "wait_for_sibling")

            restarted = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                joined = restarted.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test", "passed", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )

            self.assertEqual(joined.action, "reconcile_commit_readiness")
            replayed = store.inspect("run-009")
            self.assertIn(
                f"validation_cohort/{cohort.cohort_id}", replayed.snapshot.loop_records
            )
            self.assertIn(
                f"validation_sibling/{cohort.cohort_id}/review/1",
                replayed.snapshot.loop_records,
            )
            self.assertIn(
                f"validation_sibling/{cohort.cohort_id}/test/1",
                replayed.snapshot.loop_records,
            )

    def test_validation_cohort_requires_a_durable_accepted_change_artifact(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            with store.mutate("run-009") as owner:
                with self.assertRaisesRegex(
                    BugLoopError, "durable accepted Change Artifact"
                ):
                    BugLoopCoordinator().freeze_validation(owner, cohort_spec())

    def test_repaired_cohort_requires_its_source_repair_launch(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                source = freeze_durable_validation(
                    coordinator, owner, cohort_spec()
                )
                repair_artifact = {
                    "artifact_type": "repair-change",
                    "outcome": "implemented",
                    "subject": {
                        "value": {
                            "base_commit": source.base_head,
                            "change_fingerprint": source.candidate_fingerprint,
                        }
                    },
                    "payload": {
                        "source_bundle": {
                            "artifact_type": "feedback-bundle",
                            "path": "bug-loop/records/missing.json",
                            "sha256": "sha256:" + "f" * 64,
                        },
                        "source_fingerprint": source.candidate_fingerprint,
                        "new_fingerprint": "sha256:" + "d" * 64,
                        "changed_files": ["src/herdr_flow/bug_loop.py"],
                        "dispositions": [],
                    },
                }
                with self.assertRaisesRegex(
                    BugLoopError, "durable repair launch"
                ):
                    freeze_durable_validation(
                        coordinator,
                        owner,
                        replace(
                            cohort_spec(),
                            repair_cycle=1,
                            candidate_fingerprint="sha256:" + "d" * 64,
                        ),
                        change_artifact=repair_artifact,
                    )

    def test_fabricated_sibling_artifact_cannot_enter_the_cohort(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                fabricated = sibling_result(
                    cohort,
                    "review",
                    accepted_artifact(
                        "review", "passed", cohort.candidate_fingerprint
                    ),
                )
                with self.assertRaisesRegex(
                    BugLoopError, "durable accepted Run Artifact"
                ):
                    coordinator.advance_validation(
                        owner,
                        cohort.cohort_id,
                        fabricated,
                        counters=GateCounters(),
                    )

    def test_durable_sibling_requires_verified_live_context_reconciliation(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                sibling = durable_sibling_result(
                    owner,
                    cohort,
                    "review",
                    accepted_artifact(
                        "review", "passed", cohort.candidate_fingerprint
                    ),
                    reconciliation_operation_id="op_sha256:" + "0" * 64,
                )

                with self.assertRaisesRegex(
                    BugLoopError, "live context reconciliation"
                ):
                    coordinator.advance_validation(
                        owner,
                        cohort.cohort_id,
                        sibling,
                        counters=GateCounters(),
                    )

    def test_sibling_acceptance_reconciles_the_real_workspace_context(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)

            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                sibling = durable_sibling_result(
                    owner,
                    cohort,
                    "review",
                    accepted_artifact(
                        "review", "passed", cohort.candidate_fingerprint
                    ),
                    reconciliation_operation_id="op_sha256:" + "0" * 64,
                )

                result = coordinator.accept_validation_sibling(
                    owner,
                    cohort_id=cohort.cohort_id,
                    sibling=sibling,
                    counters=GateCounters(),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                )
                operation_count = len(owner.snapshot.operations)
                replayed = coordinator.accept_validation_sibling(
                    owner,
                    cohort_id=cohort.cohort_id,
                    sibling=sibling,
                    counters=GateCounters(),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                )
                self.assertEqual(replayed.action, "wait_for_sibling")
                self.assertEqual(len(owner.snapshot.operations), operation_count)

            self.assertEqual(result.action, "wait_for_sibling")
            self.assertEqual(result.pending_roles, ("test",))

    def test_completed_context_receipt_is_not_reused_after_workspace_drift(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                first = coordinator.reconcile_validation_context(
                    owner,
                    cohort_id=cohort.cohort_id,
                    role="review",
                    attempt_number=1,
                    checkpoint="launch",
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                )
                target.write("src/task.txt", b"drift after reconciliation\n")
                with self.assertRaises(BugLoopError):
                    coordinator.reconcile_validation_context(
                        owner,
                        cohort_id=cohort.cohort_id,
                        role="review",
                        attempt_number=1,
                        checkpoint="launch",
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate,
                    )
                reconciliations = [
                    operation_id
                    for operation_id in owner.snapshot.operations
                    if owner.read_operation_intent(OperationId.parse(operation_id)).get(
                        "action"
                    )
                    == "validation_context_reconciliation"
                ]
                self.assertEqual(len(reconciliations), 2)
                self.assertIn(str(first), reconciliations)

    def test_second_sibling_launch_failure_drains_first_terminal(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            review_labels = role_labels("review", 1)
            test_labels = role_labels("test", 1)
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address="review-partial",
                        template="bug-reviewer",
                        task="review",
                        cwd=target.root,
                        name="review_1",
                        labels=review_labels,
                    ),
                    ScriptedCall(
                        method="terminal.run",
                        params={
                            "argv": ["bug-tester", "test"],
                            "cwd": str(target.root),
                            "labels": test_labels,
                            "name": "test_1",
                            "wait": False,
                        },
                        error={
                            "code": -32000,
                            "message": "tester unavailable",
                            "data": {"kind": "unavailable"},
                        },
                    ),
                    fake_terminal_interrupt("review-partial"),
                ]
            )
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with fake.connect() as connection, store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                with self.assertRaisesRegex(BugLoopError, "tester unavailable"):
                    coordinator.launch_validation_siblings(
                        owner,
                        adapter=HerdrAdapter.open(connection),
                        cohort_id=cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate,
                        working_directory=target.root,
                        role_specs={
                            "review": {
                                "attempt_number": 1,
                                "template": "bug-reviewer",
                                "task": "review",
                                "name": "review_1",
                            },
                            "test": {
                                "attempt_number": 1,
                                "template": "bug-tester",
                                "task": "test",
                                "name": "test_1",
                            },
                        },
                    )
                disposition = owner.read_loop_record(
                    f"validation_disposition/{cohort.cohort_id}/review/1"
                )
                self.assertTrue(disposition["teardown_verified"])
                self.assertEqual(disposition["classification"], "safely_interrupted")
            fake.assert_consumed()

            failed_test_call = fake_terminal_run(
                address="test-partial",
                template="bug-tester",
                task="test",
                cwd=target.root,
                name="test_1",
                labels=test_labels,
            )
            failed_test_result = dict(failed_test_call.result or {})
            failed_first_message = dict(failed_test_result["first_message"])
            failed_first_message["started"] = False
            failed_test_result["first_message"] = failed_first_message
            failure_fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address="review-best-effort",
                        template="bug-reviewer",
                        task="review",
                        cwd=target.root,
                        name="review_1",
                        labels=review_labels,
                    ),
                    ScriptedCall(
                        method=failed_test_call.method,
                        params=failed_test_call.params,
                        result=failed_test_result,
                    ),
                    ScriptedCall(
                        method="terminal.get",
                        params={"terminal": "test-partial"},
                        error={
                            "code": -32000,
                            "message": "tester recovery probe unavailable",
                            "data": {"kind": "unavailable"},
                        },
                    ),
                    fake_terminal_interrupt("review-best-effort"),
                ]
            )
            failure_store = RunStore(root / "runs-best-effort")
            failure_store.create("run-009", request={}, run_context={})
            with (
                failure_fake.connect() as connection,
                failure_store.mutate("run-009") as owner,
            ):
                failure_cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                prepared_test_interrupt = derive_operation_id(
                    operation_id_version="herdr-flow.operation-id@1",
                    run_id=failure_cohort.run_id,
                    stage_id="test-teardown",
                    attempt_number=1,
                    action_kind="terminal_interrupt",
                    action_ordinal=1,
                    subject_fingerprint=failure_cohort.candidate_fingerprint,
                    input_digest=failure_cohort.context_digest,
                )
                owner.prepare_operation(
                    prepared_test_interrupt,
                    {
                        "action": "terminal_interrupt",
                        "reason": "mandatory_teardown",
                        "cohort_id": failure_cohort.cohort_id,
                        "role": "test",
                        "attempt_number": 1,
                        "candidate_fingerprint": (
                            failure_cohort.candidate_fingerprint
                        ),
                        "context_digest": failure_cohort.context_digest,
                        "terminal_address": "test-partial",
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                with self.assertRaisesRegex(BugLoopError, "partially launched"):
                    coordinator.launch_validation_siblings(
                        owner,
                        adapter=HerdrAdapter.open(connection),
                        cohort_id=failure_cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate,
                        working_directory=target.root,
                        role_specs={
                            "review": {
                                "attempt_number": 1,
                                "template": "bug-reviewer",
                                "task": "review",
                                "name": "review_1",
                            },
                            "test": {
                                "attempt_number": 1,
                                "template": "bug-tester",
                                "task": "test",
                                "name": "test_1",
                            },
                        },
                    )
                review_disposition = owner.read_loop_record(
                    f"validation_disposition/{failure_cohort.cohort_id}/review/1"
                )
                self.assertTrue(review_disposition["teardown_verified"])
            failure_fake.assert_consumed()

    def test_coordinator_launches_both_siblings_from_one_live_context(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            script = [
                fake_hello(),
                fake_terminal_run(
                    address="review-terminal",
                    template="bug-reviewer",
                    task="review immutable cohort",
                    cwd=target.root,
                    name="review_1",
                    labels=role_labels("review", 1),
                ),
                fake_terminal_run(
                    address="test-terminal",
                    template="bug-tester",
                    task="test immutable cohort",
                    cwd=target.root,
                    name="test_1",
                    labels=role_labels("test", 1),
                ),
            ]
            fake = StrictFakeCore(script)
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()

            with fake.connect() as connection, store.mutate("run-009") as owner:
                adapter = HerdrAdapter.open(connection)
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                launched = coordinator.launch_validation_siblings(
                    owner,
                    adapter=adapter,
                    cohort_id=cohort.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                    working_directory=target.root,
                    role_specs={
                        "review": {
                            "attempt_number": 1,
                            "template": "bug-reviewer",
                            "task": "review immutable cohort",
                            "name": "review_1",
                        },
                        "test": {
                            "attempt_number": 1,
                            "template": "bug-tester",
                            "task": "test immutable cohort",
                            "name": "test_1",
                        },
                    },
                )
                replayed = coordinator.launch_validation_siblings(
                    owner,
                    adapter=adapter,
                    cohort_id=cohort.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                    working_directory=target.root,
                    role_specs={
                        "review": {
                            "attempt_number": 1,
                            "template": "bug-reviewer",
                            "task": "review immutable cohort",
                            "name": "review_1",
                        },
                        "test": {
                            "attempt_number": 1,
                            "template": "bug-tester",
                            "task": "test immutable cohort",
                            "name": "test_1",
                        },
                    },
                )
                self.assertEqual(
                    replayed["review"].terminal_address, "review-terminal"
                )

            fake.assert_consumed()
            self.assertEqual(tuple(launched), ("review", "test"))
            self.assertEqual(launched["review"].terminal_address, "review-terminal")
            self.assertEqual(launched["test"].terminal_address, "test-terminal")
            snapshot = store.inspect("run-009").snapshot
            self.assertEqual(len(snapshot.operations), 6)
            self.assertTrue(
                all(
                    operation["status"] == "verified"
                    for operation in snapshot.operations.values()
                )
            )

    def test_sibling_artifact_requires_its_attempt_to_match_the_cohort(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                wrong_attempt = durable_sibling_result(
                    owner,
                    cohort,
                    "review",
                    accepted_artifact(
                        "review", "passed", cohort.candidate_fingerprint
                    ),
                    attempt_context={
                        "role": "review",
                        "cohort_id": "sha256:" + "0" * 64,
                        "candidate_fingerprint": cohort.candidate_fingerprint,
                        "context_digest": cohort.context_digest,
                    },
                )
                with self.assertRaisesRegex(
                    BugLoopError, "Attempt does not match the Validation Cohort"
                ):
                    coordinator.advance_validation(
                        owner,
                        cohort.cohort_id,
                        wrong_attempt,
                        counters=GateCounters(),
                    )

    def test_environment_retry_reuses_review_and_never_consumes_repair_cycle(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                retry = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test",
                            "environment_failure",
                            cohort.candidate_fingerprint,
                        ),
                    ),
                    counters=GateCounters(),
                )
                self.assertEqual(retry.action, "retry_test")
                self.assertEqual(retry.pending_roles, ("review",))
                with self.assertRaisesRegex(
                    BugLoopError, "durable Bug-loop records"
                ):
                    coordinator.advance_validation(
                        owner,
                        cohort.cohort_id,
                        None,
                        counters=GateCounters(),
                    )
                waiting = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review",
                            "changes_required",
                            cohort.candidate_fingerprint,
                        ),
                    ),
                    counters=GateCounters(environment_retry=1),
                )
                self.assertEqual(waiting.action, "wait_for_sibling")

            with store.mutate("run-009") as owner:
                repair = BugLoopCoordinator().advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test", "code_failure", cohort.candidate_fingerprint
                        ),
                        attempt_number=2,
                    ),
                    counters=GateCounters(environment_retry=1),
                )

            self.assertEqual(repair.action, "create_repair_bundle")
            self.assertEqual(repair.repair_cycle, 0)
            self.assertIsNotNone(repair.record_reference)
            self.assertIsNotNone(repair.record_digest)
            records = store.inspect("run-009").snapshot.loop_records
            self.assertIn(
                f"validation_sibling/{cohort.cohort_id}/test/1", records
            )
            self.assertIn(
                f"validation_sibling/{cohort.cohort_id}/test/2", records
            )
            self.assertEqual(
                len(
                    [
                        key
                        for key in records
                        if key
                        == f"validation_sibling/{cohort.cohort_id}/review/1"
                    ]
                ),
                1,
            )
            self.assertEqual(
                len([key for key in records if key.startswith("repair_bundle/")]), 1
            )

    def test_cancel_after_test_retry_requires_the_current_attempt_disposition(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                retry = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test",
                            "environment_failure",
                            cohort.candidate_fingerprint,
                        ),
                    ),
                    counters=GateCounters(),
                )
                self.assertEqual(retry.action, "retry_test")
                review_teardown = verified_teardown_operation(
                    owner, cohort=cohort, role="review", attempt_number=1
                )
                coordinator.record_sibling_disposition(
                    owner,
                    SiblingDisposition(
                        role="review",
                        cohort_id=cohort.cohort_id,
                        classification="safely_interrupted",
                        reason_code=None,
                        terminal_facts={
                            "state": "finished",
                            "terminal_address": teardown_terminal_address("review"),
                        },
                        operation_ids=(str(review_teardown),),
                        attempt_number=1,
                    ),
                )
                owner.request_cancel(
                    reason="cancel while retry Attempt is live",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                cancelled = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    None,
                    counters=GateCounters(environment_retry=1),
                )
                self.assertEqual(cancelled.action, "cancel_validation")
                self.assertEqual(cancelled.pending_roles, ("test",))
                self.assertNotIn(
                    f"validation_disposition/{cohort.cohort_id}/test/2",
                    owner.snapshot.loop_records,
                )
                self.assertNotIn(
                    f"validation_cancelled/{cohort.cohort_id}",
                    owner.snapshot.loop_records,
                )

    def test_validation_join_is_independent_of_sibling_completion_order(self) -> None:
        review = sibling_result(
            self.cohort,
            "review",
            accepted_artifact("review", "passed", self.cohort.candidate_fingerprint),
        )
        test = sibling_result(
            self.cohort,
            "test",
            accepted_artifact("test", "passed", self.cohort.candidate_fingerprint),
        )

        review_first = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"review": review},
            counters=GateCounters(),
        )
        test_first = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"test": test},
            counters=GateCounters(),
        )
        joined_review_first = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"review": review, "test": test},
            counters=GateCounters(),
            readiness=commit_readiness(),
        )
        joined_test_first = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"test": test, "review": review},
            counters=GateCounters(),
            readiness=commit_readiness(),
        )

        self.assertEqual(review_first.action, "wait_for_sibling")
        self.assertEqual(review_first.pending_roles, ("test",))
        self.assertEqual(test_first.action, "wait_for_sibling")
        self.assertEqual(test_first.pending_roles, ("review",))
        self.assertEqual(joined_review_first, joined_test_first)
        self.assertEqual(joined_review_first.action, "ready_for_commit")
        self.assertIsNone(joined_review_first.reason_code)

    def test_commit_waits_for_reconciliation_and_teardown(self) -> None:
        review = sibling_result(
            self.cohort,
            "review",
            accepted_artifact("review", "passed", self.cohort.candidate_fingerprint),
        )
        test = sibling_result(
            self.cohort,
            "test",
            accepted_artifact("test", "passed", self.cohort.candidate_fingerprint),
        )
        siblings = {"review": review, "test": test}

        pending = self.planner.plan_validation(
            cohort=self.cohort, siblings=siblings, counters=GateCounters()
        )
        unsafe = self.planner.plan_validation(
            cohort=self.cohort,
            siblings=siblings,
            counters=GateCounters(),
            readiness=replace(commit_readiness(), teardown_verified=False),
        )

        self.assertEqual(pending.action, "reconcile_commit_readiness")
        self.assertEqual(unsafe.action, "create_escalation")
        self.assertEqual(unsafe.reason_code, "teardown_failed")

    def test_commit_readiness_reconciles_real_workspace_and_teardown_facts(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)

            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review", "passed", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )
                pending = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test", "passed", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )
                ready = coordinator.reconcile_commit_readiness(
                    owner,
                    cohort_id=cohort.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                )
                freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        instruction_digest="sha256:" + "9" * 64,
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                with self.assertRaisesRegex(BugLoopError, "latest Cohort"):
                    coordinator.reconcile_commit_readiness(
                        owner,
                        cohort_id=cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate,
                    )

            self.assertEqual(pending.action, "reconcile_commit_readiness")
            self.assertEqual(ready.action, "ready_for_commit")
            self.assertIsNotNone(ready.record_reference)

    def test_durable_cancel_blocks_new_sibling_launches(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                owner.request_cancel(
                    reason="operator cancelled validation",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                decision = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    None,
                    counters=GateCounters(),
                )
                for role in ("review", "test"):
                    teardown_operation = verified_teardown_operation(
                        owner, cohort=cohort, role=role
                    )
                    operation_ids = [str(teardown_operation)]
                    if role == "test":
                        operation_ids.append(
                            str(
                                verified_external_state_operation(
                                    owner, cohort=cohort, attempt_number=1
                                )
                            )
                        )
                    coordinator.record_sibling_disposition(
                        owner,
                        SiblingDisposition(
                            role=role,
                            cohort_id=cohort.cohort_id,
                            classification="safely_interrupted",
                            reason_code=None,
                            terminal_facts={
                                "state": "finished",
                                "role": role,
                                "terminal_address": teardown_terminal_address(role),
                                **external_state_facts(role),
                            },
                            operation_ids=tuple(operation_ids),
                        ),
                    )
                cancelled = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    None,
                    counters=GateCounters(),
                )

            self.assertEqual(decision.action, "cancel_validation")
            self.assertEqual(decision.pending_roles, ("review", "test"))
            self.assertEqual(cancelled.action, "cancelled")
            records = store.inspect("run-009").snapshot.loop_records
            self.assertIn(f"validation_cancellation/{cohort.cohort_id}", records)

    def test_terminal_disposition_rejects_an_unrelated_self_reported_receipt(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator, owner, cohort_spec()
                )
                unrelated = verified_operation(
                    owner,
                    stage_id="analysis",
                    attempt_number=1,
                    action_kind="unrelated_effect",
                    subject_fingerprint=cohort.candidate_fingerprint,
                    input_digest=cohort.context_digest,
                    intent={"action": "unrelated_effect"},
                    receipt={
                        "teardown_verified": True,
                        "terminal_address": "test-terminal",
                    },
                )
                with self.assertRaisesRegex(BugLoopError, "verified terminal stop"):
                    coordinator.record_sibling_disposition(
                        owner,
                        SiblingDisposition(
                            role="test",
                            cohort_id=cohort.cohort_id,
                            classification="safely_interrupted",
                            reason_code=None,
                            terminal_facts={
                                "state": "finished",
                                "terminal_address": "test-terminal",
                            },
                            operation_ids=(str(unrelated),),
                        ),
                    )

    def test_terminal_disposition_rejects_a_receipt_from_another_attempt(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator, owner, cohort_spec()
                )
                previous_attempt = verified_teardown_operation(
                    owner, cohort=cohort, role="review", attempt_number=1
                )
                with self.assertRaisesRegex(BugLoopError, "verified terminal stop"):
                    coordinator.record_sibling_disposition(
                        owner,
                        SiblingDisposition(
                            role="review",
                            cohort_id=cohort.cohort_id,
                            classification="safely_interrupted",
                            reason_code=None,
                            terminal_facts={
                                "state": "finished",
                                "terminal_address": teardown_terminal_address(
                                    "review"
                                ),
                            },
                            operation_ids=(str(previous_attempt),),
                            attempt_number=2,
                        ),
                    )

    def test_cancellation_does_not_treat_accepted_siblings_as_teardown(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator, owner, cohort_spec()
                )
                coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review", "passed", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )
                owner.request_cancel(
                    reason="cancel after business Artifacts",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                draining = coordinator.advance_validation(
                    owner, cohort.cohort_id, None, counters=GateCounters()
                )
                self.assertEqual(draining.action, "cancel_validation")
                self.assertEqual(draining.pending_roles, ("review", "test"))

    def test_feedback_bundle_normalizes_and_sorts_without_agent_interpretation(self) -> None:
        evidence = [
            {
                "path": "evidence/finding.log",
                "sha256": "sha256:" + "8" * 64,
                "size": 19,
            }
        ]
        review = sibling_result(
            self.cohort,
            "review",
            artifact_decision(
                "review",
                "changes_required",
                self.cohort.candidate_fingerprint,
                {
                    "reviewed_fingerprint": self.cohort.candidate_fingerprint,
                    "findings": [
                        {
                            "id": "warning-a",
                            "severity": "warning",
                            "category": "maintainability",
                            "file": "src/a.py",
                            "line": 2,
                            "problem": "Name obscures ownership.",
                            "failure_scenario": "Future edits target the wrong owner.",
                            "evidence": evidence,
                            "suggested_repair": "Rename it.",
                        },
                        {
                            "id": "blocking-b",
                            "severity": "blocking",
                            "category": "correctness",
                            "file": "src/b.py",
                            "line": 20,
                            "problem": "Retry state is discarded.",
                            "failure_scenario": "A restart launches duplicate work.",
                            "evidence": evidence,
                            "suggested_repair": "Persist before launch.",
                        },
                    ],
                },
            ),
        )
        test = sibling_result(
            self.cohort,
            "test",
            artifact_decision(
                "test",
                "code_failure",
                self.cohort.candidate_fingerprint,
                {
                    "tested_fingerprint": self.cohort.candidate_fingerprint,
                    "counts": {"passed": 3, "failed": 1, "skipped": 0, "retried": 0},
                    "failures": [
                        {
                            "id": "test-restart",
                            "classification": "code",
                            "test": "tests.test_restart",
                            "summary": "Duplicate launch was observed.",
                            "evidence": evidence,
                        }
                    ],
                },
            ),
        )

        bundle = FeedbackBundle.create(self.cohort, review=review, test=test)

        self.assertEqual(bundle.repair_cycle, 1)
        self.assertEqual(
            tuple(item["kind"] for item in bundle.required), ("review", "test")
        )
        self.assertEqual(tuple(item["kind"] for item in bundle.advisory), ("review",))
        self.assertEqual(bundle.record["bundle_digest"], bundle.bundle_digest)
        self.assertEqual(
            bundle.required[0]["sources"][0]["original_item_id"], "blocking-b"
        )

    def test_human_outcome_drains_running_sibling_before_escalation(self) -> None:
        blocked_review = sibling_result(
            self.cohort,
            "review",
            accepted_artifact(
                "review", "blocked", self.cohort.candidate_fingerprint
            ),
        )
        passed_test = sibling_result(
            self.cohort,
            "test",
            accepted_artifact("test", "passed", self.cohort.candidate_fingerprint),
        )

        draining = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"review": blocked_review},
            counters=GateCounters(),
        )
        escalated = self.planner.plan_validation(
            cohort=self.cohort,
            siblings={"review": blocked_review, "test": passed_test},
            counters=GateCounters(),
        )

        self.assertEqual(draining.action, "drain_for_escalation")
        self.assertEqual(draining.pending_roles, ("test",))
        self.assertEqual(draining.reason_code, "review_blocked")
        self.assertEqual(escalated.action, "create_escalation")
        self.assertEqual(escalated.reason_code, "review_blocked")

    def test_escalation_package_is_durable_only_after_sibling_drain(self) -> None:
        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(coordinator, owner, cohort_spec())
                draining = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review", "blocked", cohort.candidate_fingerprint
                        ),
                    ),
                    counters=GateCounters(),
                )
                self.assertEqual(draining.action, "drain_for_escalation")
                self.assertFalse(
                    any(
                        key.startswith("escalation/")
                        for key in owner.snapshot.loop_records
                    )
                )
                teardown_operation = verified_teardown_operation(
                    owner, cohort=cohort, role="test"
                )
                external_operation = verified_external_state_operation(
                    owner, cohort=cohort, attempt_number=1
                )
                coordinator.record_sibling_disposition(
                    owner,
                    SiblingDisposition(
                        role="test",
                        cohort_id=cohort.cohort_id,
                        classification="safely_interrupted",
                        reason_code=None,
                        terminal_facts={
                            "state": "finished",
                            "interrupt": "verified",
                            "terminal_address": teardown_terminal_address("test"),
                            **external_state_facts("test"),
                        },
                        operation_ids=(
                            str(teardown_operation),
                            str(external_operation),
                        ),
                    ),
                )
                escalated = coordinator.advance_validation(
                    owner,
                    cohort.cohort_id,
                    None,
                    counters=GateCounters(),
                )

            self.assertEqual(escalated.action, "create_escalation")
            self.assertIsNotNone(escalated.record_reference)
            self.assertIsNotNone(escalated.record_digest)
            records = store.inspect("run-009").snapshot.loop_records
            escalation_keys = [key for key in records if key.startswith("escalation/")]
            self.assertEqual(len(escalation_keys), 1)

    def test_repair_budget_exhaustion_never_plans_a_third_cycle(self) -> None:
        cycle_two = ValidationCohort.freeze(
            replace(cohort_spec(), repair_cycle=2)
        )
        review = sibling_result(
            cycle_two,
            "review",
            accepted_artifact(
                "review", "changes_required", cycle_two.candidate_fingerprint
            ),
        )
        test = sibling_result(
            cycle_two,
            "test",
            accepted_artifact("test", "passed", cycle_two.candidate_fingerprint),
        )

        decision = self.planner.plan_validation(
            cohort=cycle_two,
            siblings={"review": review, "test": test},
            counters=GateCounters(repair_cycle=2),
        )

        self.assertEqual(decision.action, "create_escalation")
        self.assertEqual(decision.reason_code, "repair_budget_exhausted")

    def test_repair_admission_consumes_cycle_only_for_safe_semantic_launch(self) -> None:
        review = sibling_result(
            self.cohort,
            "review",
            accepted_artifact(
                "review", "changes_required", self.cohort.candidate_fingerprint
            ),
        )
        test = sibling_result(
            self.cohort,
            "test",
            accepted_artifact("test", "passed", self.cohort.candidate_fingerprint),
        )
        bundle = FeedbackBundle.create(self.cohort, review=review, test=test)
        task = RepairTaskSpec(
            bundle_reference="bug-loop/records/bundle.json",
            task_owned_paths=("src/herdr_flow/bug_loop.py",),
            capability_summary="write exact owned source path",
            attempt_id="fix/2",
            candidate_artifact_target="outbox/developer/repair-1/change.json",
            response_contract="repair-change@1.0",
        )
        conversation = DeveloperConversationFacts(
            core_id="core-1",
            session_id="session-1",
            terminal_address="terminal-1",
            provider_session_id="provider-session-1",
            turn_boundary="turn-7",
            certification_digest="sha256:" + "f" * 64,
            identity_exact=True,
            certification_unchanged=True,
            prior_change_accepted=True,
            workspace_exact=True,
            scope_exact=True,
            terminal_idle=True,
            no_ambiguous_state=True,
        )

        rejected = self.planner.plan_repair(
            cohort=self.cohort,
            bundle=bundle,
            admission=repair_admission(ownership_exact=False),
            task=task,
            conversation=conversation,
        )
        admitted = self.planner.plan_repair(
            cohort=self.cohort,
            bundle=bundle,
            admission=repair_admission(),
            task=task,
            conversation=conversation,
        )

        self.assertEqual(rejected.action, "create_escalation")
        self.assertEqual(rejected.reason_code, "repair_scope_expansion_required")
        self.assertFalse(rejected.consumes_repair_cycle)
        self.assertEqual(admitted.action, "launch_repair")
        self.assertFalse(admitted.consumes_repair_cycle)
        self.assertTrue(admitted.reuse_conversation)
        self.assertEqual(admitted.repair_cycle, 1)
        self.assertEqual(
            admitted.task.record["required_item_ids"],
            tuple(item["item_id"] for item in bundle.required),
        )

        with TemporaryDirectory() as directory:
            store = RunStore(Path(directory) / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                durable_cohort = freeze_durable_validation(
                    coordinator, owner, cohort_spec()
                )
                durable_bundle = FeedbackBundle.create(
                    durable_cohort,
                    review=sibling_result(
                        durable_cohort,
                        "review",
                        accepted_artifact(
                            "review",
                            "changes_required",
                            durable_cohort.candidate_fingerprint,
                        ),
                    ),
                    test=sibling_result(
                        durable_cohort,
                        "test",
                        accepted_artifact(
                            "test", "passed", durable_cohort.candidate_fingerprint
                        ),
                    ),
                )
                bundle_reference = owner.publish_loop_record(
                    f"repair_bundle/{durable_bundle.bundle_digest}",
                    durable_bundle.record,
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                with self.assertRaisesRegex(
                    BugLoopError, "durable repair admission reconciliation"
                ):
                    coordinator.prepare_repair(
                        owner,
                        cohort=durable_cohort,
                        bundle=durable_bundle,
                        admission=repair_admission(),
                        task=replace(task, bundle_reference=bundle_reference.path),
                        conversation=conversation,
                    )
                admission = repair_admission()
                admission_operation = verified_repair_admission_operation(
                    owner,
                    cohort=durable_cohort,
                    bundle=durable_bundle,
                    admission=admission,
                )
                durable_admission = replace(
                    admission,
                    reconciliation_operation_id=str(admission_operation),
                )
                authority_operation = verified_developer_authority_operation(
                    owner, cohort=durable_cohort
                )
                observed_conversation = replace(
                    conversation,
                    core_id="core-bug-loop",
                    session_id="session-1",
                    terminal_address="initial-developer-terminal",
                    provider_session_id="provider-session-1",
                    turn_boundary="turn-7",
                    certification_digest="sha256:" + "b" * 64,
                    identity_exact=False,
                    certification_unchanged=False,
                    prior_change_accepted=False,
                    workspace_exact=False,
                    scope_exact=False,
                    terminal_idle=False,
                    no_ambiguous_state=False,
                )
                fake = StrictFakeCore(
                    [
                        fake_hello(),
                        fake_terminal_get(
                            terminal_address="initial-developer-terminal",
                            labels=role_labels("fix", 1),
                            turn=7,
                        ),
                    ]
                )
                with fake.connect() as connection:
                    durable_conversation = (
                        coordinator.reconcile_developer_conversation(
                            owner,
                            adapter=HerdrAdapter.open(connection),
                            cohort=durable_cohort,
                            bundle=durable_bundle,
                            admission=durable_admission,
                            conversation=observed_conversation,
                            developer_launch_operation_id=authority_operation,
                        )
                    )
                prepared = coordinator.prepare_repair(
                    owner,
                    cohort=durable_cohort,
                    bundle=durable_bundle,
                    admission=durable_admission,
                    task=replace(task, bundle_reference=bundle_reference.path),
                    conversation=durable_conversation,
                )
                fake.assert_consumed()
                self.assertTrue(prepared.reuse_conversation)
                self.assertFalse(
                    coordinator.repair_cycle_consumed(
                        owner, durable_cohort.cohort_id, 1
                    )
                )

            with store.mutate("run-009") as owner:
                launch_operation, delivery_operation = verified_repair_operations(
                    owner,
                    cohort=durable_cohort,
                    terminal_address="terminal-1",
                )
                launch = coordinator.record_repair_launch(
                    owner,
                    cohort_id=durable_cohort.cohort_id,
                    repair_cycle=1,
                    launch_operation_id=launch_operation,
                    delivery_operation_id=delivery_operation,
                )
                self.assertTrue(launch.consumed)
                self.assertTrue(
                    coordinator.repair_cycle_consumed(
                        owner, durable_cohort.cohort_id, 1
                    )
                )

    def test_repair_launch_revalidates_workspace_and_rejects_cancel(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            owned_path = "src/herdr_flow/bug_loop.py"
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write(owned_path, b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, [owned_path])
            candidate_bytes = b"candidate\n"
            target.write(owned_path, candidate_bytes)
            candidate = CandidateManifest.capture(target_baseline, ownership)
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=(owned_path,),
                    ),
                )
                review = durable_sibling_result(
                    owner,
                    cohort,
                    "review",
                    accepted_artifact(
                        "review", "changes_required", cohort.candidate_fingerprint
                    ),
                )
                coordinator.advance_validation(
                    owner, cohort.cohort_id, review, counters=GateCounters()
                )
                test = durable_sibling_result(
                    owner,
                    cohort,
                    "test",
                    accepted_artifact("test", "passed", cohort.candidate_fingerprint),
                )
                repair_plan = coordinator.advance_validation(
                    owner, cohort.cohort_id, test, counters=GateCounters()
                )
                bundle = FeedbackBundle.create(cohort, review=review, test=test)
                authority = verified_developer_authority_operation(owner, cohort=cohort)
                admission = coordinator.reconcile_repair_admission(
                    owner,
                    cohort=cohort,
                    bundle=bundle,
                    facts=repair_admission(),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                    developer_launch_operation_id=authority,
                )
                coordinator.prepare_repair(
                    owner,
                    cohort=cohort,
                    bundle=bundle,
                    admission=admission,
                    task=RepairTaskSpec(
                        bundle_reference=repair_plan.record_reference or "",
                        task_owned_paths=(owned_path,),
                        capability_summary="write exact owned source path",
                        attempt_id="fix/2",
                        candidate_artifact_target="outbox/developer/repair-1/change.json",
                        response_contract="repair-change@1.0",
                    ),
                    conversation=None,
                )
                fake = StrictFakeCore([fake_hello()])
                with fake.connect() as connection:
                    adapter = HerdrAdapter.open(connection)
                    target.write(owned_path, b"drift after admission\n")
                    with self.assertRaises(BugLoopError):
                        coordinator.launch_repair(
                            owner,
                            adapter=adapter,
                            cohort=cohort,
                            bundle=bundle,
                            admission=admission,
                            repair_cycle=1,
                            template="bug-developer",
                            working_directory=target.root,
                            terminal_name="repair_1",
                            baseline=baseline,
                            project=project,
                            ownership=ownership,
                            candidate=candidate,
                            developer_launch_operation_id=authority,
                        )
                    target.write(owned_path, candidate_bytes)
                    owner.request_cancel(
                        reason="cancel before repair launch",
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    with self.assertRaisesRegex(BugLoopError, "cancelled Run"):
                        coordinator.launch_repair(
                            owner,
                            adapter=adapter,
                            cohort=cohort,
                            bundle=bundle,
                            admission=admission,
                            repair_cycle=1,
                            template="bug-developer",
                            working_directory=target.root,
                            terminal_name="repair_1",
                            baseline=baseline,
                            project=project,
                            ownership=ownership,
                            candidate=candidate,
                            developer_launch_operation_id=authority,
                        )
                fake.assert_consumed()

    def test_reused_repair_delivery_rejects_a_nonconsecutive_turn(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            coordinator = BugLoopCoordinator()
            case = prepare_repair_reuse_case(root, coordinator)
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_get(
                        terminal_address=case[4].terminal_address,
                        labels=role_labels("fix", 1),
                        turn=7,
                    ),
                    fake_terminal_send(
                        case[4].terminal_address, case[11], turn=9
                    ),
                ]
            )
            with fake.connect() as connection, case[0].mutate("run-009") as owner:
                with self.assertRaisesRegex(BugLoopError, "exact turn boundary"):
                    coordinator.launch_repair(
                        owner,
                        adapter=HerdrAdapter.open(connection),
                        cohort=case[1],
                        bundle=case[2],
                        admission=case[3],
                        repair_cycle=1,
                        template="bug-developer",
                        working_directory=case[10],
                        terminal_name="repair_1",
                        baseline=case[5],
                        project=case[6],
                        ownership=case[7],
                        candidate=case[8],
                        developer_launch_operation_id=case[9],
                        conversation=case[4],
                    )
                delivery_id, delivery = next(
                    (operation_id, operation)
                    for operation_id, operation in owner.snapshot.operations.items()
                    if owner.read_operation_intent(
                        OperationId.parse(operation_id)
                    ).get("action")
                    == "repair_task_delivery"
                )
                self.assertEqual(delivery["status"], "failed")
                receipt = owner.read_operation_receipt(
                    OperationId.parse(delivery_id)
                )
                self.assertIsNotNone(receipt)
                self.assertEqual(receipt["expected_turn"], 8)
                self.assertEqual(receipt["first_message"]["turn"], 9)
            fake.assert_consumed()

    def test_reused_repair_delivery_crash_after_send_never_replays_send(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)

            def crash(boundary: str) -> None:
                if boundary == "after_repair_delivery":
                    raise RuntimeError(boundary)

            crashing = BugLoopCoordinator(crash_hook=crash)
            case = prepare_repair_reuse_case(root, crashing)
            first = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_get(
                        terminal_address=case[4].terminal_address,
                        labels=role_labels("fix", 1),
                        turn=7,
                    ),
                    fake_terminal_send(
                        case[4].terminal_address, case[11], turn=8
                    ),
                ]
            )
            with first.connect() as connection:
                with self.assertRaisesRegex(RuntimeError, "after_repair_delivery"):
                    with case[0].mutate("run-009") as owner:
                        crashing.launch_repair(
                            owner,
                            adapter=HerdrAdapter.open(connection),
                            cohort=case[1],
                            bundle=case[2],
                            admission=case[3],
                            repair_cycle=1,
                            template="bug-developer",
                            working_directory=case[10],
                            terminal_name="repair_1",
                            baseline=case[5],
                            project=case[6],
                            ownership=case[7],
                            candidate=case[8],
                            developer_launch_operation_id=case[9],
                            conversation=case[4],
                        )
            first.assert_consumed()

            recovered = BugLoopCoordinator()
            second = StrictFakeCore([fake_hello()])
            with second.connect() as connection, case[0].mutate("run-009") as owner:
                with self.assertRaisesRegex(
                    BugLoopError, "without a complete verified launch binding"
                ):
                    recovered.launch_repair(
                        owner,
                        adapter=HerdrAdapter.open(connection),
                        cohort=case[1],
                        bundle=case[2],
                        admission=case[3],
                        repair_cycle=1,
                        template="bug-developer",
                        working_directory=case[10],
                        terminal_name="repair_1",
                        baseline=case[5],
                        project=case[6],
                        ownership=case[7],
                        candidate=case[8],
                        developer_launch_operation_id=case[9],
                        conversation=case[4],
                    )
            second.assert_consumed()

    def test_repair_change_requires_fixed_dispositions_and_a_new_fingerprint(self) -> None:
        review = sibling_result(
            self.cohort,
            "review",
            accepted_artifact(
                "review", "changes_required", self.cohort.candidate_fingerprint
            ),
        )
        test = sibling_result(
            self.cohort,
            "test",
            accepted_artifact("test", "passed", self.cohort.candidate_fingerprint),
        )
        bundle = FeedbackBundle.create(self.cohort, review=review, test=test)
        item_id = str(bundle.required[0]["item_id"])

        unresolved = self.planner.plan_repair_change(
            cohort=self.cohort,
            bundle=bundle,
            result=repair_change_result(
                self.cohort,
                bundle,
                item_id=item_id,
                status="disputed",
                new_fingerprint="sha256:" + "c" * 64,
            ),
            facts=RepairChangeFacts(),
        )
        accepted = self.planner.plan_repair_change(
            cohort=self.cohort,
            bundle=bundle,
            result=repair_change_result(
                self.cohort,
                bundle,
                item_id=item_id,
                status="fixed",
                new_fingerprint="sha256:" + "d" * 64,
            ),
            facts=RepairChangeFacts(),
        )

        self.assertEqual(unresolved.action, "create_escalation")
        self.assertEqual(unresolved.reason_code, "repair_item_unresolved")
        self.assertEqual(accepted.action, "create_validation_cohort")
        self.assertEqual(accepted.repair_cycle, 1)
        self.assertEqual(accepted.new_candidate_fingerprint, "sha256:" + "d" * 64)

    def test_strict_fake_core_launches_both_siblings_before_deterministic_join(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            spec = replace(
                cohort_spec(),
                base_head=target_baseline.head,
                candidate_fingerprint=str(candidate.fingerprint),
                workspace_set_digest=str(
                    WorkspaceSetInspector.identity_digest(baseline)
                ),
                project_profile_digest=str(project.effective_digest),
                owned_source_paths=("src/task.txt",),
            )

            for scenario, order in enumerate(
                (("review", "test"), ("test", "review")), start=1
            ):
                with self.subTest(order=order):
                    review_address = f"review-{scenario}"
                    test_address = f"test-{scenario}"
                    fake = StrictFakeCore(
                        [
                            fake_hello(),
                            fake_terminal_run(
                                address=review_address,
                                template="bug-reviewer",
                                task="review immutable cohort",
                                cwd=target.root,
                                name="review_1",
                                labels=role_labels("review", 1),
                            ),
                            fake_terminal_run(
                                address=test_address,
                                template="bug-tester",
                                task="test immutable cohort",
                                cwd=target.root,
                                name="test_1",
                                labels=role_labels("test", 1),
                            ),
                            fake_terminal_interrupt(test_address),
                        ]
                    )
                    store = RunStore(root / f"runs-{scenario}")
                    store.create("run-009", request={}, run_context={})
                    coordinator = BugLoopCoordinator()
                    with fake.connect() as connection, store.mutate("run-009") as owner:
                        adapter = HerdrAdapter.open(connection)
                        cohort = freeze_durable_validation(
                            coordinator, owner, spec
                        )
                        launches = coordinator.launch_validation_siblings(
                            owner,
                            adapter=adapter,
                            cohort_id=cohort.cohort_id,
                            baseline=baseline,
                            project=project,
                            ownership=ownership,
                            candidate=candidate,
                            working_directory=target.root,
                            role_specs={
                                "review": {
                                    "attempt_number": 1,
                                    "template": "bug-reviewer",
                                    "task": "review immutable cohort",
                                    "name": "review_1",
                                },
                                "test": {
                                    "attempt_number": 1,
                                    "template": "bug-tester",
                                    "task": "test immutable cohort",
                                    "name": "test_1",
                                },
                            },
                        )
                        coordinator.teardown_validation_sibling(
                            owner,
                            adapter=adapter,
                            cohort_id=cohort.cohort_id,
                            role="test",
                            attempt_number=1,
                            terminal_address=launches["test"].terminal_address,
                            external_state_facts=external_state_facts("test"),
                        )
                        decisions = []
                        for role in order:
                            decisions.append(
                                coordinator.advance_validation(
                                    owner,
                                    cohort.cohort_id,
                                    durable_sibling_result(
                                        owner,
                                        cohort,
                                        role,
                                        accepted_artifact(
                                            role,
                                            "passed",
                                            cohort.candidate_fingerprint,
                                        ),
                                        record_teardown=False if role == "test" else True,
                                    ),
                                    counters=GateCounters(),
                                )
                            )
                    self.assertEqual(decisions[0].action, "wait_for_sibling")
                    self.assertEqual(
                        decisions[1].action, "reconcile_commit_readiness"
                    )
                    fake.assert_consumed()

    def test_strict_fake_core_environment_retry_repair_and_new_cohort(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/herdr_flow/bug_loop.py", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(
                target_baseline, ["src/herdr_flow/bug_loop.py"]
            )
            target.write("src/herdr_flow/bug_loop.py", b"candidate zero\n")
            candidate_zero = CandidateManifest.capture(target_baseline, ownership)
            initial_spec = replace(
                cohort_spec(),
                base_head=target_baseline.head,
                candidate_fingerprint=str(candidate_zero.fingerprint),
                workspace_set_digest=str(
                    WorkspaceSetInspector.identity_digest(baseline)
                ),
                project_profile_digest=str(project.effective_digest),
            )
            working_root = target.root
            launches = (
                ("review-0", "bug-reviewer", "review_0", role_labels("review", 1)),
                ("test-0", "bug-tester", "test_0", role_labels("test", 1)),
                ("test-retry", "bug-tester", "test_0_retry", role_labels("test", 2)),
                ("developer-1", "bug-developer", "repair_1", role_labels("fix", 2)),
                ("review-1", "bug-reviewer", "review_1", role_labels("review", 2)),
                ("test-1", "bug-tester", "test_1", role_labels("test", 3)),
            )
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address=launches[0][0], template=launches[0][1],
                        task=launches[0][2], cwd=working_root,
                        name=launches[0][2], labels=launches[0][3],
                    ),
                    fake_terminal_run(
                        address=launches[1][0], template=launches[1][1],
                        task=launches[1][2], cwd=working_root,
                        name=launches[1][2], labels=launches[1][3],
                    ),
                    fake_terminal_interrupt(launches[1][0]),
                    fake_terminal_run(
                        address=launches[2][0], template=launches[2][1],
                        task=launches[2][2], cwd=working_root,
                        name=launches[2][2], labels=launches[2][3],
                    ),
                    fake_terminal_interrupt(launches[2][0]),
                    fake_terminal_get(
                        terminal_address="initial-developer-terminal",
                        labels=role_labels("fix", 1),
                        turn=7,
                    ),
                ]
            )
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with fake.connect() as connection:
                adapter = HerdrAdapter.open(connection)
                with store.mutate("run-009") as owner:
                    cohort = freeze_durable_validation(
                        coordinator, owner, initial_spec
                    )
                    initial_launches = coordinator.launch_validation_siblings(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                        working_directory=working_root,
                        role_specs={
                            "review": {
                                "attempt_number": 1,
                                "template": "bug-reviewer",
                                "task": "review_0",
                                "name": "review_0",
                            },
                            "test": {
                                "attempt_number": 1,
                                "template": "bug-tester",
                                "task": "test_0",
                                "name": "test_0",
                            },
                        },
                    )
                    self.assertEqual(
                        initial_launches["review"].terminal_address, "review-0"
                    )
                    self.assertEqual(
                        initial_launches["test"].terminal_address, "test-0"
                    )
                    coordinator.teardown_validation_sibling(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort.cohort_id,
                        role="test",
                        attempt_number=1,
                        terminal_address=initial_launches["test"].terminal_address,
                        external_state_facts=external_state_facts("test"),
                    )
                    retry = coordinator.accept_validation_sibling(
                        owner,
                        cohort_id=cohort.cohort_id,
                        sibling=durable_sibling_result(
                            owner,
                            cohort,
                            "test",
                            accepted_artifact(
                                "test",
                                "environment_failure",
                                cohort.candidate_fingerprint,
                            ),
                            reconciliation_operation_id="op_sha256:" + "0" * 64,
                            record_teardown=False,
                        ),
                        counters=GateCounters(),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                    )
                    self.assertEqual(retry.action, "retry_test")

                retry_launch = launches[2]
                with store.mutate("run-009") as owner:
                    retried = coordinator.launch_validation_siblings(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                        working_directory=working_root,
                        role_specs={
                            "test": {
                                "attempt_number": 2,
                                "template": retry_launch[1],
                                "task": retry_launch[2],
                                "name": retry_launch[2],
                            }
                        },
                    )
                    self.assertEqual(
                        retried["test"].terminal_address, "test-retry"
                    )
                    coordinator.teardown_validation_sibling(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort.cohort_id,
                        role="test",
                        attempt_number=2,
                        terminal_address=retried["test"].terminal_address,
                        external_state_facts=external_state_facts("test"),
                    )
                    review_result = durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review",
                            "changes_required",
                            cohort.candidate_fingerprint,
                        ),
                        reconciliation_operation_id="op_sha256:" + "0" * 64,
                    )
                    coordinator.accept_validation_sibling(
                        owner,
                        cohort_id=cohort.cohort_id,
                        sibling=review_result,
                        counters=GateCounters(environment_retry=1),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                    )
                    test_result = durable_sibling_result(
                        owner,
                        cohort,
                        "test",
                        accepted_artifact(
                            "test", "code_failure", cohort.candidate_fingerprint
                        ),
                        attempt_number=2,
                        reconciliation_operation_id="op_sha256:" + "0" * 64,
                        record_teardown=False,
                    )
                    repair_plan = coordinator.accept_validation_sibling(
                        owner,
                        cohort_id=cohort.cohort_id,
                        sibling=test_result,
                        counters=GateCounters(environment_retry=1),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                    )
                    bundle = FeedbackBundle.create(
                        cohort, review=review_result, test=test_result
                    )
                    task = RepairTaskSpec(
                        bundle_reference=repair_plan.record_reference or "",
                        task_owned_paths=("src/herdr_flow/bug_loop.py",),
                        capability_summary="write exact owned source path",
                        attempt_id="fix/2",
                        candidate_artifact_target="outbox/developer/repair-1/change.json",
                        response_contract="repair-change@1.0",
                    )
                    developer_authority = verified_developer_authority_operation(
                        owner, cohort=cohort
                    )
                    admission = coordinator.reconcile_repair_admission(
                        owner,
                        cohort=cohort,
                        bundle=bundle,
                        facts=repair_admission(),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                        developer_launch_operation_id=developer_authority,
                    )
                    conversation_seed = DeveloperConversationFacts(
                        core_id="core-bug-loop",
                        session_id="session-1",
                        terminal_address="initial-developer-terminal",
                        provider_session_id="provider-session-1",
                        turn_boundary="turn-7",
                        certification_digest="sha256:" + "b" * 64,
                        identity_exact=False,
                        certification_unchanged=False,
                        prior_change_accepted=False,
                        workspace_exact=False,
                        scope_exact=False,
                        terminal_idle=False,
                        no_ambiguous_state=False,
                    )
                    conversation = coordinator.reconcile_developer_conversation(
                        owner,
                        adapter=adapter,
                        cohort=cohort,
                        bundle=bundle,
                        admission=admission,
                        conversation=conversation_seed,
                        developer_launch_operation_id=developer_authority,
                    )
                    prepared = coordinator.prepare_repair(
                        owner,
                        cohort=cohort,
                        bundle=bundle,
                        admission=admission,
                        task=task,
                        conversation=conversation,
                    )
                    self.assertEqual(prepared.action, "launch_repair")

                    repair_task_content = canonical_json_bytes(
                        thaw(
                            owner.read_loop_record(
                                f"repair_task/{cohort.cohort_id}/1"
                            )
                        )
                    ).decode("utf-8")

                developer_launch = launches[3]
                repair_fake = StrictFakeCore(
                    [
                        fake_hello(),
                        fake_terminal_get(
                            terminal_address="initial-developer-terminal",
                            labels=role_labels("fix", 1),
                            turn=7,
                        ),
                        fake_terminal_send(
                            "initial-developer-terminal", repair_task_content, turn=8
                        ),
                        fake_terminal_run(
                            address=launches[4][0], template=launches[4][1],
                            task=launches[4][2], cwd=working_root,
                            name=launches[4][2], labels=launches[4][3],
                        ),
                        fake_terminal_run(
                            address=launches[5][0], template=launches[5][1],
                            task=launches[5][2], cwd=working_root,
                            name=launches[5][2], labels=launches[5][3],
                        ),
                        fake_terminal_interrupt(launches[5][0]),
                    ]
                )
                repair_connection = repair_fake.connect()
                repair_adapter = HerdrAdapter.open(repair_connection)
                with store.mutate("run-009") as owner:
                    developer = coordinator.launch_repair(
                        owner,
                        adapter=repair_adapter,
                        cohort=cohort,
                        bundle=bundle,
                        admission=admission,
                        repair_cycle=1,
                        template=developer_launch[1],
                        working_directory=working_root,
                        terminal_name=developer_launch[2],
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                        developer_launch_operation_id=developer_authority,
                        conversation=conversation,
                    )
                target.write("src/herdr_flow/bug_loop.py", b"candidate one\n")
                candidate_one = CandidateManifest.capture(target_baseline, ownership)
                coordinator = BugLoopCoordinator()
                with store.mutate("run-009") as owner:
                    self.assertEqual(
                        developer.terminal_address, "initial-developer-terminal"
                    )
                    replayed_developer = coordinator.launch_repair(
                        owner,
                        adapter=repair_adapter,
                        cohort=cohort,
                        bundle=bundle,
                        admission=admission,
                        repair_cycle=1,
                        template=developer_launch[1],
                        working_directory=working_root,
                        terminal_name=developer_launch[2],
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_zero,
                        developer_launch_operation_id=developer_authority,
                        conversation=conversation,
                    )
                    self.assertEqual(
                        replayed_developer.terminal_address,
                        "initial-developer-terminal",
                    )
                    item_ids = tuple(str(item["item_id"]) for item in bundle.required)
                    repair_result = repair_change_result(
                        cohort,
                        bundle,
                        item_id=item_ids[0],
                        additional_item_ids=item_ids[1:],
                        status="fixed",
                        new_fingerprint=str(candidate_one.fingerprint),
                        source_bundle_reference=repair_plan.record_reference,
                    )
                    repaired = self.planner.plan_repair_change(
                        cohort=cohort,
                        bundle=bundle,
                        result=repair_result,
                        facts=RepairChangeFacts(),
                    )
                    self.assertEqual(repaired.action, "create_validation_cohort")

                with store.mutate("run-009") as owner:
                    repaired_cohort = freeze_durable_validation(
                        coordinator,
                        owner,
                        replace(
                            initial_spec,
                            repair_cycle=1,
                            candidate_fingerprint=str(candidate_one.fingerprint),
                            change_artifact_reference="stages/fix/attempts/2/artifacts/repair-change.json",
                            change_artifact_digest="sha256:" + "e" * 64,
                        ),
                        change_artifact=repair_result.artifact.artifact,
                    )
                    repaired_launches = coordinator.launch_validation_siblings(
                        owner,
                        adapter=repair_adapter,
                        cohort_id=repaired_cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_one,
                        working_directory=working_root,
                        role_specs={
                            "review": {
                                "attempt_number": 2,
                                "template": "bug-reviewer",
                                "task": "review_1",
                                "name": "review_1",
                            },
                            "test": {
                                "attempt_number": 3,
                                "template": "bug-tester",
                                "task": "test_1",
                                "name": "test_1",
                            },
                        },
                    )
                    self.assertEqual(
                        repaired_launches["review"].terminal_address, "review-1"
                    )
                    self.assertEqual(
                        repaired_launches["test"].terminal_address, "test-1"
                    )
                    coordinator.teardown_validation_sibling(
                        owner,
                        adapter=repair_adapter,
                        cohort_id=repaired_cohort.cohort_id,
                        role="test",
                        attempt_number=3,
                        terminal_address=repaired_launches["test"].terminal_address,
                        external_state_facts=external_state_facts("test"),
                    )
                    coordinator.accept_validation_sibling(
                        owner,
                        cohort_id=repaired_cohort.cohort_id,
                        sibling=durable_sibling_result(
                            owner,
                            repaired_cohort,
                            "review",
                            replace(
                                accepted_artifact(
                                    "review",
                                    "passed",
                                    repaired_cohort.candidate_fingerprint,
                                ),
                                format_repairs_used=1,
                            ),
                            attempt_number=2,
                            reconciliation_operation_id="op_sha256:" + "0" * 64,
                        ),
                        counters=GateCounters(format_repair=1, repair_cycle=1),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_one,
                    )
                    completed = coordinator.accept_validation_sibling(
                        owner,
                        cohort_id=repaired_cohort.cohort_id,
                        sibling=durable_sibling_result(
                            owner,
                            repaired_cohort,
                            "test",
                            accepted_artifact(
                                "test", "passed", repaired_cohort.candidate_fingerprint
                            ),
                            attempt_number=3,
                            reconciliation_operation_id="op_sha256:" + "0" * 64,
                            record_teardown=False,
                        ),
                        counters=GateCounters(format_repair=1, repair_cycle=1),
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_one,
                    )
                    self.assertEqual(
                        completed.action, "reconcile_commit_readiness"
                    )
                    ready = coordinator.reconcile_commit_readiness(
                        owner,
                        cohort_id=repaired_cohort.cohort_id,
                        baseline=baseline,
                        project=project,
                        ownership=ownership,
                        candidate=candidate_one,
                    )
                    self.assertEqual(ready.action, "ready_for_commit")
                repair_connection.close()
                repair_fake.assert_consumed()
            fake.assert_consumed()

    def test_strict_fake_core_cancellation_drains_all_launched_siblings(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address="review-cancel", template="bug-reviewer",
                        task="review_cancel", cwd=target.root,
                        name="review_cancel", labels=role_labels("review", 1),
                    ),
                    fake_terminal_run(
                        address="test-cancel", template="bug-tester",
                        task="test_cancel", cwd=target.root,
                        name="test_cancel", labels=role_labels("test", 1),
                    ),
                    fake_terminal_interrupt("review-cancel"),
                    fake_terminal_interrupt("test-cancel"),
                ]
            )
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with fake.connect() as connection, store.mutate("run-009") as owner:
                adapter = HerdrAdapter.open(connection)
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                launched = coordinator.launch_validation_siblings(
                    owner,
                    adapter=adapter,
                    cohort_id=cohort.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                    working_directory=target.root,
                    role_specs={
                        "review": {
                            "attempt_number": 1, "template": "bug-reviewer",
                            "task": "review_cancel", "name": "review_cancel",
                        },
                        "test": {
                            "attempt_number": 1, "template": "bug-tester",
                            "task": "test_cancel", "name": "test_cancel",
                        },
                    },
                )
                owner.request_cancel(
                    reason="operator cancelled launched validation",
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                draining = coordinator.advance_validation(
                    owner, cohort.cohort_id, None, counters=GateCounters()
                )
                self.assertEqual(draining.action, "cancel_validation")
                self.assertEqual(draining.pending_roles, ("review", "test"))
                for role in ("review", "test"):
                    coordinator.teardown_validation_sibling(
                        owner,
                        adapter=adapter,
                        cohort_id=cohort.cohort_id,
                        role=role,
                        attempt_number=1,
                        terminal_address=launched[role].terminal_address,
                        classification="safely_interrupted",
                        external_state_facts=external_state_facts(role),
                    )
                cancelled = coordinator.advance_validation(
                    owner, cohort.cohort_id, None, counters=GateCounters()
                )
                self.assertEqual(cancelled.action, "cancelled")
            fake.assert_consumed()

    def test_strict_fake_core_blocked_role_drains_sibling_before_escalation(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            candidate = CandidateManifest.capture(target_baseline, ownership)
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address="review-blocked", template="bug-reviewer",
                        task="review_blocked", cwd=target.root,
                        name="review_blocked", labels=role_labels("review", 1),
                    ),
                    fake_terminal_run(
                        address="test-drain", template="bug-tester",
                        task="test_drain", cwd=target.root,
                        name="test_drain", labels=role_labels("test", 1),
                    ),
                    fake_terminal_interrupt("test-drain"),
                ]
            )
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with fake.connect() as connection, store.mutate("run-009") as owner:
                adapter = HerdrAdapter.open(connection)
                cohort = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                launched = coordinator.launch_validation_siblings(
                    owner,
                    adapter=adapter,
                    cohort_id=cohort.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                    working_directory=target.root,
                    role_specs={
                        "review": {
                            "attempt_number": 1, "template": "bug-reviewer",
                            "task": "review_blocked", "name": "review_blocked",
                        },
                        "test": {
                            "attempt_number": 1, "template": "bug-tester",
                            "task": "test_drain", "name": "test_drain",
                        },
                    },
                )
                draining = coordinator.accept_validation_sibling(
                    owner,
                    cohort_id=cohort.cohort_id,
                    sibling=durable_sibling_result(
                        owner,
                        cohort,
                        "review",
                        accepted_artifact(
                            "review", "blocked", cohort.candidate_fingerprint
                        ),
                        reconciliation_operation_id="op_sha256:" + "0" * 64,
                    ),
                    counters=GateCounters(),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate,
                )
                self.assertEqual(draining.action, "drain_for_escalation")
                coordinator.teardown_validation_sibling(
                    owner,
                    adapter=adapter,
                    cohort_id=cohort.cohort_id,
                    role="test",
                    attempt_number=1,
                    terminal_address=launched["test"].terminal_address,
                    classification="safely_interrupted",
                    external_state_facts=external_state_facts("test"),
                )
                escalated = coordinator.advance_validation(
                    owner, cohort.cohort_id, None, counters=GateCounters()
                )
                self.assertEqual(escalated.action, "create_escalation")
                self.assertEqual(escalated.reason_code, "review_blocked")
            fake.assert_consumed()

    def test_repair_budget_exhaustion_stops_before_cycle_three(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()
            project = WorkspaceSetTest.resolved_project(target, analysis, tests)
            baseline = WorkspaceSetInspector.admit(project)
            target_baseline = baseline.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate zero\n")
            candidate_zero = CandidateManifest.capture(target_baseline, ownership)
            store = RunStore(root / "runs")
            store.create("run-009", request={}, run_context={})
            coordinator = BugLoopCoordinator()
            with store.mutate("run-009") as owner:
                cycle_zero = freeze_durable_validation(
                    coordinator,
                    owner,
                    replace(
                        cohort_spec(),
                        base_head=target_baseline.head,
                        candidate_fingerprint=str(candidate_zero.fingerprint),
                        workspace_set_digest=str(
                            WorkspaceSetInspector.identity_digest(baseline)
                        ),
                        project_profile_digest=str(project.effective_digest),
                        owned_source_paths=("src/task.txt",),
                    ),
                )
                target.write("src/task.txt", b"candidate one\n")
                candidate_one = CandidateManifest.capture(target_baseline, ownership)
                cycle_one = seed_repaired_validation(
                    coordinator,
                    owner,
                    source=cycle_zero,
                    repair_cycle=1,
                    candidate_fingerprint=str(candidate_one.fingerprint),
                )
                target.write("src/task.txt", b"candidate two\n")
                candidate_two = CandidateManifest.capture(target_baseline, ownership)
                cycle_two = seed_repaired_validation(
                    coordinator,
                    owner,
                    source=cycle_one,
                    repair_cycle=2,
                    candidate_fingerprint=str(candidate_two.fingerprint),
                )
            fake = StrictFakeCore(
                [
                    fake_hello(),
                    fake_terminal_run(
                        address="review-cycle-two",
                        template="bug-reviewer",
                        task="review_cycle_two",
                        cwd=target.root,
                        name="review_cycle_two",
                        labels=role_labels("review", 3),
                    ),
                    fake_terminal_run(
                        address="test-cycle-two",
                        template="bug-tester",
                        task="test_cycle_two",
                        cwd=target.root,
                        name="test_cycle_two",
                        labels=role_labels("test", 3),
                    ),
                    fake_terminal_interrupt("test-cycle-two"),
                ]
            )
            with fake.connect() as connection, store.mutate("run-009") as owner:
                adapter = HerdrAdapter.open(connection)
                launched = coordinator.launch_validation_siblings(
                    owner,
                    adapter=adapter,
                    cohort_id=cycle_two.cohort_id,
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate_two,
                    working_directory=target.root,
                    role_specs={
                        "review": {
                            "attempt_number": 3,
                            "template": "bug-reviewer",
                            "task": "review_cycle_two",
                            "name": "review_cycle_two",
                        },
                        "test": {
                            "attempt_number": 3,
                            "template": "bug-tester",
                            "task": "test_cycle_two",
                            "name": "test_cycle_two",
                        },
                    },
                )
                coordinator.teardown_validation_sibling(
                    owner,
                    adapter=adapter,
                    cohort_id=cycle_two.cohort_id,
                    role="test",
                    attempt_number=3,
                    terminal_address=launched["test"].terminal_address,
                    external_state_facts=external_state_facts("test"),
                )
                coordinator.accept_validation_sibling(
                    owner,
                    cohort_id=cycle_two.cohort_id,
                    sibling=durable_sibling_result(
                        owner,
                        cycle_two,
                        "review",
                        accepted_artifact(
                            "review",
                            "changes_required",
                            cycle_two.candidate_fingerprint,
                        ),
                        attempt_number=3,
                        reconciliation_operation_id="op_sha256:" + "0" * 64,
                    ),
                    counters=GateCounters(repair_cycle=2),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate_two,
                )
                exhausted = coordinator.accept_validation_sibling(
                    owner,
                    cohort_id=cycle_two.cohort_id,
                    sibling=durable_sibling_result(
                        owner,
                        cycle_two,
                        "test",
                        accepted_artifact(
                            "test", "passed", cycle_two.candidate_fingerprint
                        ),
                        attempt_number=3,
                        reconciliation_operation_id="op_sha256:" + "0" * 64,
                        record_teardown=False,
                    ),
                    counters=GateCounters(repair_cycle=2),
                    baseline=baseline,
                    project=project,
                    ownership=ownership,
                    candidate=candidate_two,
                )
                self.assertEqual(exhausted.action, "create_escalation")
                self.assertEqual(exhausted.reason_code, "repair_budget_exhausted")
                self.assertFalse(
                    any(
                        key.endswith("/3")
                        for key in owner.snapshot.loop_records
                        if key.startswith("repair_task/")
                    )
                )
            fake.assert_consumed()


def cohort_spec() -> ValidationCohortSpec:
    return ValidationCohortSpec(
                run_id="run-009",
                workflow_identity="bug-fix@1.0.0",
                repair_cycle=0,
                base_head="a" * 40,
                candidate_fingerprint="sha256:" + "b" * 64,
                candidate_manifest_reference="candidates/0/manifest.json",
                change_artifact_reference="stages/fix/attempts/1/artifacts/change.json",
                change_artifact_digest="sha256:" + "c" * 64,
                review_plan_digest="sha256:" + "d" * 64,
                reviewer_schema="review@1.0",
                test_plan_digest="sha256:" + "e" * 64,
                test_sets=("unit", "integration"),
                tester_schema="test@1.0",
                project_profile_digest="sha256:" + "1" * 64,
                workspace_set_digest="sha256:" + "2" * 64,
                instruction_digest="sha256:" + "3" * 64,
                skill_digest="sha256:" + "4" * 64,
                provider_context_digest="sha256:" + "5" * 64,
                owned_source_paths=("src/herdr_flow/bug_loop.py",),
                generated_roots=(".herdr/generated",),
                scratch_roots=(".herdr/scratch",),
                cache_roots=(".herdr/cache",),
            )


def freeze_durable_validation(
    coordinator: BugLoopCoordinator,
    owner: object,
    spec: ValidationCohortSpec,
    *,
    change_artifact: object | None = None,
) -> ValidationCohort:
    attempt_number = spec.repair_cycle + 1
    artifact_type = "change" if spec.repair_cycle == 0 else "repair-change"
    if change_artifact is None:
        change_artifact = {
            "artifact_type": artifact_type,
            "outcome": "implemented",
            "subject": {
                "value": {
                    "base_commit": spec.base_head,
                    "change_fingerprint": spec.candidate_fingerprint,
                }
            },
            "payload": {
                "candidate_fingerprint": spec.candidate_fingerprint,
                "changed_files": list(spec.owned_source_paths),
            },
        }
    if not isinstance(change_artifact, MappingProxyType) and not isinstance(
        change_artifact, dict
    ):
        raise AssertionError("test Change Artifact must be a mapping")
    owner.plan_attempt(
        "fix",
        attempt_number,
        {
            "role": "developer",
            "repair_cycle": spec.repair_cycle,
            "candidate_fingerprint": spec.candidate_fingerprint,
        },
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    candidate = owner.record_candidate(
        "fix",
        attempt_number,
        f"{artifact_type}_{attempt_number}",
        thaw(change_artifact),
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    accepted = owner.accept_artifact(
        candidate,
        f"{artifact_type}.json",
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    return coordinator.freeze_validation(
        owner,
        replace(
            spec,
            change_artifact_reference=accepted.path,
            change_artifact_digest=str(accepted.digest),
        ),
    )


def seed_repaired_validation(
    coordinator: BugLoopCoordinator,
    owner: object,
    *,
    source: ValidationCohort,
    repair_cycle: int,
    candidate_fingerprint: str,
) -> ValidationCohort:
    bundle_path = f"bug-loop/records/seed-bundle-{repair_cycle}.json"
    bundle_digest = "sha256:" + str(repair_cycle) * 64
    owner.publish_loop_record(
        f"repair_task/{source.cohort_id}/{repair_cycle}",
        {
            "schema": "herdr-flow.repair-task@1",
            "run_id": source.run_id,
            "workflow_identity": source.workflow_identity,
            "cohort_id": source.cohort_id,
            "repair_cycle": repair_cycle,
            "source_candidate_fingerprint": source.candidate_fingerprint,
            "expected_new_candidate_subject": "sha256:" + "a" * 64,
            "bundle_path": bundle_path,
            "bundle_digest": bundle_digest,
            "required_item_ids": ["seed-required-item"],
            "task_owned_paths": list(source.owned_source_paths),
            "capability_summary": "write exact owned source path",
            "attempt_id": f"fix/{repair_cycle + 1}",
            "candidate_artifact_target": (
                f"outbox/developer/repair-{repair_cycle}/change.json"
            ),
            "response_contract": "repair-change@1.0",
        },
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    launch_operation, delivery_operation = verified_repair_operations(
        owner,
        cohort=source,
        terminal_address=f"developer-cycle-{repair_cycle}",
    )
    coordinator.record_repair_launch(
        owner,
        cohort_id=source.cohort_id,
        repair_cycle=repair_cycle,
        launch_operation_id=launch_operation,
        delivery_operation_id=delivery_operation,
    )
    repair_artifact = {
        "artifact_type": "repair-change",
        "outcome": "implemented",
        "subject": {
            "value": {
                "base_commit": source.base_head,
                "change_fingerprint": source.candidate_fingerprint,
            }
        },
        "payload": {
            "source_bundle": {
                "artifact_type": "feedback-bundle",
                "path": bundle_path,
                "sha256": bundle_digest,
            },
            "source_fingerprint": source.candidate_fingerprint,
            "new_fingerprint": candidate_fingerprint,
            "changed_files": list(source.owned_source_paths),
            "dispositions": [
                {
                    "item_id": "seed-required-item",
                    "status": "fixed",
                    "changed_paths": list(source.owned_source_paths),
                    "explanation": "seeded bounded repair",
                    "verification": ["strict Fake Core"],
                }
            ],
        },
    }
    return freeze_durable_validation(
        coordinator,
        owner,
        replace(
            cohort_spec(),
            repair_cycle=repair_cycle,
            base_head=source.base_head,
            candidate_fingerprint=candidate_fingerprint,
            candidate_manifest_reference=(
                f"candidates/{repair_cycle}/manifest.json"
            ),
            review_plan_digest=str(source.record["review"]["plan_digest"]),
            reviewer_schema=str(source.record["review"]["schema"]),
            test_plan_digest=str(source.record["test"]["plan_digest"]),
            test_sets=tuple(source.record["test"]["test_sets"]),
            tester_schema=str(source.record["test"]["schema"]),
            project_profile_digest=str(
                source.record["context"]["project_profile_digest"]
            ),
            workspace_set_digest=source.workspace_set_digest,
            instruction_digest=str(
                source.record["context"]["instruction_digest"]
            ),
            skill_digest=str(source.record["context"]["skill_digest"]),
            provider_context_digest=str(
                source.record["context"]["provider_context_digest"]
            ),
            owned_source_paths=source.owned_source_paths,
            generated_roots=tuple(source.record["ownership"]["generated_roots"]),
            scratch_roots=tuple(source.record["ownership"]["scratch_roots"]),
            cache_roots=tuple(source.record["ownership"]["cache_roots"]),
        ),
        change_artifact=repair_artifact,
    )


def prepare_repair_reuse_case(
    root: Path, coordinator: BugLoopCoordinator
) -> tuple[object, ...]:
    owned_path = "src/herdr_flow/bug_loop.py"
    target = TemporaryGitRepository(root / "target")
    analysis = TemporaryGitRepository(root / "analysis")
    tests = TemporaryGitRepository(root / "tests")
    target.write(owned_path, b"baseline\n")
    target.write("docs/instruction.md", b"instructions\n")
    target.write(".gitignore", b"build/\n")
    analysis.write("skills/diagnose/SKILL.md", b"skill\n")
    analysis.write(".gitignore", b"cache/\n")
    tests.write("cases/smoke.yaml", b"id: smoke\n")
    for repository in (target, analysis, tests):
        repository.commit_all()
    project = WorkspaceSetTest.resolved_project(target, analysis, tests)
    baseline = WorkspaceSetInspector.admit(project)
    target_baseline = baseline.member("target").baseline
    ownership = WorkspaceInspector.claim(target_baseline, [owned_path])
    target.write(owned_path, b"candidate\n")
    candidate = CandidateManifest.capture(target_baseline, ownership)
    store = RunStore(root / "runs")
    store.create("run-009", request={}, run_context={})
    with store.mutate("run-009") as owner:
        cohort = freeze_durable_validation(
            coordinator,
            owner,
            replace(
                cohort_spec(),
                base_head=target_baseline.head,
                candidate_fingerprint=str(candidate.fingerprint),
                workspace_set_digest=str(
                    WorkspaceSetInspector.identity_digest(baseline)
                ),
                project_profile_digest=str(project.effective_digest),
                owned_source_paths=(owned_path,),
            ),
        )
        review = durable_sibling_result(
            owner,
            cohort,
            "review",
            accepted_artifact(
                "review", "changes_required", cohort.candidate_fingerprint
            ),
        )
        test = durable_sibling_result(
            owner,
            cohort,
            "test",
            accepted_artifact("test", "passed", cohort.candidate_fingerprint),
        )
        bundle = FeedbackBundle.create(
            cohort,
            review=review,
            test=test,
        )
        bundle_reference = owner.publish_loop_record(
            f"repair_bundle/{bundle.bundle_digest}",
            bundle.record,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        authority = verified_developer_authority_operation(owner, cohort=cohort)
        admission = coordinator.reconcile_repair_admission(
            owner,
            cohort=cohort,
            bundle=bundle,
            facts=repair_admission(),
            baseline=baseline,
            project=project,
            ownership=ownership,
            candidate=candidate,
            developer_launch_operation_id=authority,
        )
        observed = DeveloperConversationFacts(
            core_id="core-bug-loop",
            session_id="session-1",
            terminal_address="initial-developer-terminal",
            provider_session_id="provider-session-1",
            turn_boundary="turn-7",
            certification_digest="sha256:" + "b" * 64,
            identity_exact=False,
            certification_unchanged=False,
            prior_change_accepted=False,
            workspace_exact=False,
            scope_exact=False,
            terminal_idle=False,
            no_ambiguous_state=False,
        )
        initial = StrictFakeCore(
            [
                fake_hello(),
                fake_terminal_get(
                    terminal_address=observed.terminal_address,
                    labels=role_labels("fix", 1),
                    turn=7,
                ),
            ]
        )
        with initial.connect() as connection:
            conversation = coordinator.reconcile_developer_conversation(
                owner,
                adapter=HerdrAdapter.open(connection),
                cohort=cohort,
                bundle=bundle,
                admission=admission,
                conversation=observed,
                developer_launch_operation_id=authority,
            )
        initial.assert_consumed()
        prepared = coordinator.prepare_repair(
            owner,
            cohort=cohort,
            bundle=bundle,
            admission=admission,
            task=RepairTaskSpec(
                bundle_reference=bundle_reference.path,
                task_owned_paths=(owned_path,),
                capability_summary="write exact owned source path",
                attempt_id="fix/2",
                candidate_artifact_target=(
                    "outbox/developer/repair-1/change.json"
                ),
                response_contract="repair-change@1.0",
            ),
            conversation=conversation,
        )
        if prepared.action != "launch_repair":
            raise AssertionError("repair reuse fixture was not admitted")
        task_content = canonical_json_bytes(
            thaw(owner.read_loop_record(f"repair_task/{cohort.cohort_id}/1"))
        ).decode("utf-8")
    return (
        store,
        cohort,
        bundle,
        admission,
        conversation,
        baseline,
        project,
        ownership,
        candidate,
        authority,
        target.root,
        task_content,
    )


def commit_readiness() -> CommitReadinessFacts:
    return CommitReadinessFacts(
        workspace_exact=True,
        git_exact=True,
        dependencies_exact=True,
        external_state_safe=True,
        teardown_verified=True,
    )


def repair_admission(**overrides: bool | str | None) -> RepairAdmissionFacts:
    values: dict[str, bool | str | None] = {
        "context_exact": True,
        "attributable": True,
        "ownership_exact": True,
        "provider_certified": True,
        "capabilities_valid": True,
        "sensitive_paths_clear": True,
        "forbidden_operations_clear": True,
        "requirements_unambiguous": True,
        "high_risk_change_clear": True,
        "external_authority_clear": True,
        "environment_repair_clear": True,
        "device_restoration_clear": True,
        "reconciliation_operation_id": None,
    }
    values.update(overrides)
    return RepairAdmissionFacts(**values)  # type: ignore[arg-type]


def sibling_result(
    cohort: ValidationCohort,
    role: str,
    artifact: ArtifactDecision,
    attempt_number: int = 1,
) -> SiblingResult:
    return SiblingResult(
        role=role,
        cohort_id=cohort.cohort_id,
        candidate_fingerprint=cohort.candidate_fingerprint,
        context_digest=cohort.context_digest,
        artifact_reference=f"stages/{role}/attempts/1/artifacts/{role}.json",
        artifact_digest="sha256:" + ("6" if role == "review" else "7") * 64,
        artifact=artifact,
        attempt_number=attempt_number,
    )


def durable_sibling_result(
    owner: object,
    cohort: ValidationCohort,
    role: str,
    artifact: ArtifactDecision,
    attempt_number: int = 1,
    attempt_context: dict[str, object] | None = None,
    reconciliation_operation_id: str | None = None,
    record_teardown: bool = True,
) -> SiblingResult:
    stage_id = role
    owner.plan_attempt(
        stage_id,
        attempt_number,
        attempt_context
        or {
            "role": role,
            "cohort_id": cohort.cohort_id,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "context_digest": cohort.context_digest,
        },
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    candidate = owner.record_candidate(
        stage_id,
        attempt_number,
        f"candidate_{role}_{attempt_number}",
        thaw(artifact.artifact),
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    accepted = owner.accept_artifact(
        candidate,
        f"{role}.json",
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    if reconciliation_operation_id is None:
        context = cohort.record["context"]
        reconciliation_intent = {
            "action": "validation_context_reconciliation",
            "checkpoint": "artifact_acceptance",
            "cohort_id": cohort.cohort_id,
            "role": role,
            "attempt_number": attempt_number,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "candidate_manifest_reference": cohort.candidate_manifest_reference,
            "context_digest": cohort.context_digest,
            "workspace_set_digest": cohort.workspace_set_digest,
            "project_profile_digest": str(context["project_profile_digest"]),
            "owned_source_paths": list(cohort.owned_source_paths),
        }
        reconciliation_operation_id = str(
            verified_operation(
                owner,
                stage_id=role,
                attempt_number=attempt_number,
                action_kind="validation_context_reconciliation",
                action_ordinal=2,
                subject_fingerprint=cohort.candidate_fingerprint,
                input_digest=cohort.context_digest,
                intent=reconciliation_intent,
                receipt={**reconciliation_intent, "verified": True},
            )
        )
    result = SiblingResult(
        role=role,
        cohort_id=cohort.cohort_id,
        candidate_fingerprint=cohort.candidate_fingerprint,
        context_digest=cohort.context_digest,
        artifact_reference=accepted.path,
        artifact_digest=str(accepted.digest),
        artifact=artifact,
        attempt_number=attempt_number,
        reconciliation_operation_id=reconciliation_operation_id,
    )
    if role == "test" and record_teardown:
        teardown_operation = verified_teardown_operation(
            owner, cohort=cohort, role=role, attempt_number=attempt_number
        )
        external_operation = verified_external_state_operation(
            owner, cohort=cohort, attempt_number=attempt_number
        )
        BugLoopCoordinator().record_sibling_disposition(
            owner,
            SiblingDisposition(
                role=role,
                cohort_id=cohort.cohort_id,
                classification="terminally_classified",
                reason_code=None,
                terminal_facts={
                    "state": "finished",
                    "teardown": "verified",
                    "terminal_address": teardown_terminal_address(role),
                    **external_state_facts(role),
                },
                operation_ids=(str(teardown_operation), str(external_operation)),
                attempt_number=attempt_number,
            ),
        )
    return result


def thaw(value: object) -> object:
    if isinstance(value, MappingProxyType):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, dict):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw(item) for item in value]
    if isinstance(value, list):
        return [thaw(item) for item in value]
    return value


def verified_operation(
    owner: object,
    *,
    stage_id: str,
    attempt_number: int,
    action_kind: str,
    action_ordinal: int = 1,
    subject_fingerprint: str,
    input_digest: str,
    intent: dict[str, object],
    receipt: dict[str, object],
) -> OperationId:
    operation_id = derive_operation_id(
        operation_id_version="herdr-flow.operation-id@1",
        run_id=owner.snapshot.run_id,
        stage_id=stage_id,
        attempt_number=attempt_number,
        action_kind=action_kind,
        action_ordinal=action_ordinal,
        subject_fingerprint=subject_fingerprint,
        input_digest=input_digest,
    )
    owner.prepare_operation(
        operation_id,
        intent,
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    owner.record_receipt(
        operation_id,
        outcome="verified",
        receipt=receipt,
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    return operation_id


def verified_teardown_operation(
    owner: object, *, cohort: ValidationCohort, role: str, attempt_number: int = 1
) -> OperationId:
    terminal_address = teardown_terminal_address(role)
    return verified_operation(
        owner,
        stage_id=f"{role}-teardown",
        attempt_number=attempt_number,
        action_kind="terminal_interrupt",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent={
            "action": "terminal_interrupt",
            "reason": "mandatory_teardown",
            "cohort_id": cohort.cohort_id,
            "role": role,
            "attempt_number": attempt_number,
            "candidate_fingerprint": cohort.candidate_fingerprint,
            "context_digest": cohort.context_digest,
            "terminal_address": terminal_address,
        },
        receipt={
            "terminal_address": terminal_address,
            "outcome": "finished",
            "reason": "mandatory_teardown",
        },
    )


def verified_external_state_operation(
    owner: object, *, cohort: ValidationCohort, attempt_number: int
) -> OperationId:
    terminal_address = teardown_terminal_address("test")
    required_facts = (
        "processes_stopped",
        "leases_released",
        "devices_restored",
        "generated_outputs_reconciled",
    )
    intent = {
        "action": "test_external_state_reconciliation",
        "reason": "mandatory_teardown",
        "cohort_id": cohort.cohort_id,
        "role": "test",
        "attempt_number": attempt_number,
        "candidate_fingerprint": cohort.candidate_fingerprint,
        "context_digest": cohort.context_digest,
        "terminal_address": terminal_address,
        "required_facts": list(required_facts),
    }
    return verified_operation(
        owner,
        stage_id="test-teardown",
        attempt_number=attempt_number,
        action_kind="test_external_state_reconciliation",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent=intent,
        receipt={
            **intent,
            "verified": True,
            "facts": external_state_facts("test"),
        },
    )


def teardown_terminal_address(role: str) -> str:
    return f"{role}-terminal"


def external_state_facts(role: str) -> dict[str, bool]:
    if role != "test":
        return {}
    return {
        "processes_stopped": True,
        "leases_released": True,
        "devices_restored": True,
        "generated_outputs_reconciled": True,
    }


def verified_repair_admission_operation(
    owner: object,
    *,
    cohort: ValidationCohort,
    bundle: FeedbackBundle,
    admission: RepairAdmissionFacts,
) -> OperationId:
    facts = {
        "context_exact": admission.context_exact,
        "attributable": admission.attributable,
        "ownership_exact": admission.ownership_exact,
        "provider_certified": admission.provider_certified,
        "capabilities_valid": admission.capabilities_valid,
        "sensitive_paths_clear": admission.sensitive_paths_clear,
        "forbidden_operations_clear": admission.forbidden_operations_clear,
        "requirements_unambiguous": admission.requirements_unambiguous,
        "high_risk_change_clear": admission.high_risk_change_clear,
        "external_authority_clear": admission.external_authority_clear,
        "environment_repair_clear": admission.environment_repair_clear,
        "device_restoration_clear": admission.device_restoration_clear,
    }
    intent = {
        "action": "repair_admission_reconciliation",
        "cohort_id": cohort.cohort_id,
        "repair_cycle": bundle.repair_cycle,
        "bundle_digest": bundle.bundle_digest,
        "candidate_fingerprint": cohort.candidate_fingerprint,
        "context_digest": cohort.context_digest,
        "facts": facts,
    }
    return verified_operation(
        owner,
        stage_id="fix",
        attempt_number=bundle.repair_cycle + 1,
        action_kind="repair_admission_reconciliation",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent=intent,
        receipt={**intent, "verified": True},
    )


def verified_developer_authority_operation(
    owner: object, *, cohort: ValidationCohort
) -> OperationId:
    intent = {
        "action": "terminal_launch",
        "core_id": "core-bug-loop",
        "core_generation": 1,
        "core_namespace": "session-1",
        "provider_session_id": "provider-session-1",
        "terminal_name": "initial_developer",
        "template": "bug-developer",
        "labels": {
            "workflow": "bug-fix",
            "run": cohort.run_id,
            "stage": "fix",
            "attempt": "1",
            "role": "developer",
        },
        "provider_bootstrap": {
            "provider": "trae",
            "profile_digest": "sha256:" + "a" * 64,
            "certification_key_digest": "sha256:" + "b" * 64,
        },
        "projection": {
            "writable_target_paths": list(cohort.owned_source_paths),
            "capabilities": [
                "read_source",
                "write_exact_paths",
                "run_allowlisted",
            ],
        },
    }
    return verified_operation(
        owner,
        stage_id="fix",
        attempt_number=1,
        action_kind="terminal_launch",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent=intent,
        receipt={
            "verified": True,
            "core_id": "core-bug-loop",
            "core_generation": 1,
            "core_namespace": "session-1",
            "provider_session_id": "provider-session-1",
            "terminal_address": "initial-developer-terminal",
            "terminal_name": "initial_developer",
            "template": "bug-developer",
            "labels": intent["labels"],
            "provider_context": {
                "path": "provider-context/initial.json",
                "digest": "sha256:" + "c" * 64,
            },
        },
    )


def verified_repair_operations(
    owner: object, *, cohort: ValidationCohort, terminal_address: str
) -> tuple[OperationId, OperationId]:
    attempt_number = cohort.repair_cycle + 2
    repair_cycle = cohort.repair_cycle + 1
    task_reference = owner.snapshot.loop_records[
        f"repair_task/{cohort.cohort_id}/{repair_cycle}"
    ]
    launch_operation = verified_operation(
        owner,
        stage_id="fix",
        attempt_number=attempt_number,
        action_kind="terminal_launch",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent={
            "action": "terminal_launch",
            "labels": {
                "run": cohort.run_id,
                "stage": "fix",
                "attempt": str(attempt_number),
                "role": "developer",
            },
        },
        receipt={"verified": True, "terminal_address": terminal_address},
    )
    delivery_operation = verified_operation(
        owner,
        stage_id="fix",
        attempt_number=attempt_number,
        action_kind="repair_task_delivery",
        subject_fingerprint=cohort.candidate_fingerprint,
        input_digest=cohort.context_digest,
        intent={
            "action": "repair_task_delivery",
            "launch_operation_id": str(launch_operation),
            "repair_task_reference": task_reference["path"],
            "repair_task_digest": task_reference["digest"],
            "task_content_digest": str(
                Sha256Digest.from_bytes(
                    canonical_json_bytes(thaw(owner.read_loop_record(
                        f"repair_task/{cohort.cohort_id}/{repair_cycle}"
                    )))
                )
            ),
            "delivery_mode": "first_message",
        },
        receipt={
            "verified": True,
            "terminal_address": terminal_address,
            "first_message": {"sent": True, "started": True},
        },
    )
    return launch_operation, delivery_operation


def role_labels(stage: str, attempt: int) -> dict[str, str]:
    role = {"review": "reviewer", "test": "tester", "fix": "developer"}[stage]
    return {
        "workflow": "bug-fix",
        "run": "run-009",
        "stage": stage,
        "attempt": str(attempt),
        "role": role,
    }


def accepted_artifact(
    artifact_type: str,
    outcome: str,
    fingerprint: str,
) -> ArtifactDecision:
    payload: dict[str, object]
    if artifact_type == "review":
        evidence = [
            {
                "path": "evidence/review.txt",
                "sha256": "sha256:" + "9" * 64,
                "size": 12,
            }
        ]
        payload = {
            "reviewed_fingerprint": fingerprint,
            "findings": (
                [
                    {
                        "id": "review-blocking",
                        "severity": "blocking",
                        "category": "correctness",
                        "file": "src/herdr_flow/bug_loop.py",
                        "line": 1,
                        "problem": "The state is not durable.",
                        "failure_scenario": "Restart duplicates work.",
                        "evidence": evidence,
                        "suggested_repair": "Persist the transition.",
                    }
                ]
                if outcome == "changes_required"
                else []
            ),
        }
    else:
        evidence = [
            {
                "path": "evidence/test.txt",
                "sha256": "sha256:" + "a" * 64,
                "size": 10,
            }
        ]
        payload = {
            "tested_fingerprint": fingerprint,
            "counts": {
                "passed": 1 if outcome == "passed" else 0,
                "failed": 0 if outcome == "passed" else 1,
                "skipped": 0,
                "retried": 0,
            },
            "failures": (
                [
                    {
                        "id": "test-failure",
                        "classification": (
                            "code" if outcome == "code_failure" else "environment"
                        ),
                        "test": "tests.test_bug_loop",
                        "summary": "Validation failed.",
                        "evidence": evidence,
                    }
                ]
                if outcome in {"code_failure", "environment_failure"}
                else []
            ),
        }
    return artifact_decision(artifact_type, outcome, fingerprint, payload)


def artifact_decision(
    artifact_type: str,
    outcome: str,
    fingerprint: str,
    payload: dict[str, object],
) -> ArtifactDecision:
    artifact = MappingProxyType(
        {
            "artifact_type": artifact_type,
            "outcome": outcome,
            "subject": MappingProxyType(
                {
                    "value": MappingProxyType(
                        {"base_commit": "a" * 40, "change_fingerprint": fingerprint}
                    )
                }
            ),
            "payload": MappingProxyType(payload),
        }
    )
    return ArtifactDecision(
        accepted=True,
        action="accept",
        reason_code=None,
        errors=(),
        artifact=artifact,
        format_repairs_used=0,
    )


def repair_change_result(
    cohort: ValidationCohort,
    bundle: FeedbackBundle,
    *,
    item_id: str,
    additional_item_ids: tuple[str, ...] = (),
    status: str,
    new_fingerprint: str,
    source_bundle_reference: str = "bug-loop/records/bundle.json",
) -> RepairChangeResult:
    artifact = artifact_decision(
        "repair-change",
        "implemented",
        cohort.candidate_fingerprint,
        {
            "source_bundle": {
                "artifact_type": "feedback-bundle",
                "path": source_bundle_reference,
                "sha256": bundle.bundle_digest,
            },
            "source_fingerprint": cohort.candidate_fingerprint,
            "new_fingerprint": new_fingerprint,
            "changed_files": ["src/herdr_flow/bug_loop.py"],
            "dispositions": [
                {
                    "item_id": disposition_item_id,
                    "status": status,
                    "changed_paths": ["src/herdr_flow/bug_loop.py"],
                    "explanation": "Persisted the state transition.",
                    "verification": ["tests.test_bug_loop"],
                }
                for disposition_item_id in (item_id, *additional_item_ids)
            ],
        },
    )
    return RepairChangeResult(
        artifact_reference="stages/fix/attempts/2/artifacts/repair-change.json",
        artifact_digest="sha256:" + "e" * 64,
        artifact=artifact,
    )


def fake_hello() -> ScriptedCall:
    return ScriptedCall(
        method="hello",
        params={"generation": 1, "framed": False},
        result={
            "generation": 1,
            "version": "0.1.21",
            "core": {"id": "core-bug-loop", "name": "fixture"},
            "framed": False,
            "methods": [
                "hello",
                "terminal.run",
                "terminal.get",
                "terminal.send",
                "terminal.interrupt",
                "terminal.kill",
            ],
            "features": [],
        },
    )


def fake_terminal_get(
    *, terminal_address: str, labels: dict[str, str], turn: int
) -> ScriptedCall:
    return ScriptedCall(
        method="terminal.get",
        params={"terminal": terminal_address},
        result={
            "address": terminal_address,
            "name": "initial_developer",
            "template": "bug-developer",
            "parent": None,
            "labels": labels,
            "argv": ["bug-developer", "initial implementation"],
            "cwd": "/workspace",
            "state": "live",
            "created_ms": 100,
            "screen": "",
            "cols": 120,
            "rows": 40,
            "status": {"state": "idle", "kind": None, "msg": "ready"},
            "turn": turn,
            "reported": True,
        },
    )


def fake_terminal_run(
    *,
    address: str,
    template: str,
    task: str,
    cwd: Path,
    name: str,
    labels: dict[str, str],
) -> ScriptedCall:
    return ScriptedCall(
        method="terminal.run",
        params={
            "argv": [template, task],
            "cwd": str(cwd),
            "labels": labels,
            "name": name,
            "wait": False,
        },
        result={
            "address": address,
            "name": name,
            "template": template,
            "parent": None,
            "labels": labels,
            "argv": [template, task],
            "cwd": str(cwd),
            "state": "live",
            "created_ms": 100,
            "screen": "",
            "cols": 120,
            "rows": 40,
            "status": {"state": "working", "kind": None, "msg": "started"},
            "turn": 0,
            "reported": True,
            "first_message": {
                "sent": True,
                "started": True,
                "turn": 0,
                "reason": None,
            },
        },
    )


def fake_terminal_interrupt(address: str) -> ScriptedCall:
    return ScriptedCall(
        method="terminal.interrupt",
        params={"terminal": address, "timeout": 10.0},
        result={"outcome": "finished", "key": "esc"},
    )


def fake_terminal_send(address: str, text: str, *, turn: int) -> ScriptedCall:
    return ScriptedCall(
        method="terminal.send",
        params={
            "force": False,
            "terminal": address,
            "text": text,
            "wait": False,
            "if": "idle",
        },
        result={"turn": turn, "started": True, "status": "working"},
    )


if __name__ == "__main__":
    unittest.main()
