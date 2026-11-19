from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from herdr_flow.identities import derive_operation_id
from herdr_flow.run_store import RunStore
from herdr_flow.workspace import (
    CandidateEntry,
    CandidateManifest,
    GitEffects,
    WorkspaceInspector,
    WorkspaceSafetyError,
)


class TemporaryGitRepository:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Herdr Flow Test")
        self.git("config", "user.email", "herdr-flow@example.invalid")

    def write(self, relative: str, value: bytes, *, executable: bool = False) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        path.chmod(0o755 if executable else 0o644)

    def git(
        self, *arguments: str, input_bytes: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    def commit_all(self, message: str = "baseline") -> str:
        self.git("add", "--all")
        self.git("commit", "-q", "-m", message, "--no-gpg-sign")
        return self.git("rev-parse", "HEAD").stdout.decode().strip()

    def status(self) -> bytes:
        return self.git(
            "status", "--porcelain=v1", "-z", "--untracked-files=all"
        ).stdout


class WorkspaceAdmissionTest(unittest.TestCase):
    def test_dirty_baseline_is_frozen_and_caller_owned_paths_cannot_be_claimed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"clean task baseline\n")
            repository.write("caller/staged.txt", b"staged baseline\n")
            repository.write("caller/unstaged.txt", b"unstaged baseline\n")
            head = repository.commit_all()

            repository.write("caller/staged.txt", b"caller staged bytes\n")
            repository.git("add", "--", "caller/staged.txt")
            repository.write("caller/unstaged.txt", b"caller unstaged bytes\n")
            repository.write("caller/untracked.txt", b"caller untracked bytes\n")
            before_status = repository.status()
            before_bytes = {
                path: (repository.root / path).read_bytes()
                for path in (
                    "caller/staged.txt",
                    "caller/unstaged.txt",
                    "caller/untracked.txt",
                )
            }

            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            conflicts = []
            for path in before_bytes:
                with self.assertRaises(WorkspaceSafetyError) as raised:
                    WorkspaceInspector.claim(baseline, [path])
                conflicts.append(raised.exception.reason_code)

            self.assertEqual(baseline.head, head)
            self.assertEqual(baseline.branch, "main")
            self.assertEqual(tuple(baseline.staged), ("caller/staged.txt",))
            self.assertEqual(tuple(baseline.unstaged), ("caller/unstaged.txt",))
            self.assertEqual(tuple(baseline.untracked), ("caller/untracked.txt",))
            self.assertEqual(ownership.paths, ("src/task.txt",))
            self.assertEqual(conflicts, ["task_ownership_conflict"] * 3)
            self.assertEqual(repository.status(), before_status)
            self.assertEqual(
                {path: (repository.root / path).read_bytes() for path in before_bytes},
                before_bytes,
            )

    def test_admission_requires_the_exact_worktree_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.admit(repository.root / "src")

            self.assertEqual(raised.exception.reason_code, "workspace_root_mismatch")

    def test_claim_rejects_noncanonical_directory_and_sensitive_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write("AGENTS.md", b"instructions\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)

            rejected = {
                "": "task_path_invalid",
                "/absolute.txt": "task_path_invalid",
                "../outside.txt": "task_path_invalid",
                "src/../outside.txt": "task_path_invalid",
                "src": "task_path_invalid",
                ".git/config": "sensitive_path_forbidden",
                "AGENTS.md": "sensitive_path_forbidden",
            }
            for path, reason_code in rejected.items():
                with self.subTest(path=path):
                    with self.assertRaises(WorkspaceSafetyError) as raised:
                        WorkspaceInspector.claim(baseline, [path])
                    self.assertEqual(raised.exception.reason_code, reason_code)


class CandidateManifestTest(unittest.TestCase):
    def test_candidate_operation_is_typed_and_shape_validated(self) -> None:
        with self.assertRaises(ValueError):
            CandidateEntry(
                operation="unknown",  # type: ignore[arg-type]
                path="src/task.txt",
                old_path=None,
                baseline_mode="100644",
                candidate_mode="100644",
                baseline_digest="sha256:" + "1" * 64,
                candidate_digest="sha256:" + "2" * 64,
            )

    def test_fingerprint_covers_owned_bytes_modes_renames_and_symlink_target(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/modify.txt", b"old bytes\n")
            repository.write("src/delete.txt", b"delete me\n")
            repository.write("src/old-name.txt", b"rename me\n")
            repository.write("caller/unrelated.txt", b"caller baseline\n")
            repository.commit_all()

            repository.write("caller/unrelated.txt", b"caller first change\n")
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(
                baseline,
                [
                    "src/modify.txt",
                    "src/delete.txt",
                    "src/old-name.txt",
                    "src/new-name.txt",
                    "src/link.txt",
                ],
            )

            repository.write("src/modify.txt", b"new bytes\n", executable=True)
            (repository.root / "src/delete.txt").unlink()
            (repository.root / "src/old-name.txt").rename(
                repository.root / "src/new-name.txt"
            )
            os.symlink("modify.txt", repository.root / "src/link.txt")
            manifest = CandidateManifest.capture(
                baseline,
                ownership,
                renames=(("src/old-name.txt", "src/new-name.txt"),),
            )

            repository.write("caller/unrelated.txt", b"caller second change\n")
            repeated = CandidateManifest.capture(
                baseline,
                ownership,
                renames=(("src/old-name.txt", "src/new-name.txt"),),
            )

            self.assertEqual(
                [
                    (entry.operation, entry.path, entry.old_path)
                    for entry in manifest.entries
                ],
                [
                    ("delete", "src/delete.txt", None),
                    ("add", "src/link.txt", None),
                    ("modify", "src/modify.txt", None),
                    ("rename", "src/new-name.txt", "src/old-name.txt"),
                ],
            )
            by_path = {entry.path: entry for entry in manifest.entries}
            self.assertEqual(by_path["src/modify.txt"].baseline_mode, "100644")
            self.assertEqual(by_path["src/modify.txt"].candidate_mode, "100755")
            self.assertEqual(by_path["src/link.txt"].candidate_mode, "120000")
            self.assertEqual(
                by_path["src/link.txt"].candidate_digest,
                "sha256:371d85a2ccf1600d82a191ca6df05984082c43485ebe9f7a886bbb3e26dd02bb",
            )
            self.assertEqual(manifest.version, "herdr-flow.candidate-manifest@1")
            self.assertEqual(manifest.fingerprint, repeated.fingerprint)

    def test_literal_pathspec_does_not_expand_git_metacharacters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/[owned].txt", b"literal baseline\n")
            repository.write("src/o.txt", b"pattern neighbor\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/[owned].txt"])

            repository.write("src/[owned].txt", b"literal candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)

            self.assertEqual(len(manifest.entries), 1)
            self.assertEqual(manifest.entries[0].path, "src/[owned].txt")


class WorkspaceDriftTest(unittest.TestCase):
    def test_candidate_mode_drift_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            WorkspaceInspector.verify(baseline, ownership, manifest)

            (repository.root / "src/task.txt").chmod(0o755)
            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.verify(baseline, ownership, manifest)

            self.assertEqual(raised.exception.reason_code, "candidate_drift")

    def test_head_and_index_drift_fail_before_candidate_adoption(self) -> None:
        for drift_kind in ("head", "index"):
            with (
                self.subTest(drift_kind=drift_kind),
                tempfile.TemporaryDirectory() as directory,
            ):
                repository = TemporaryGitRepository(Path(directory) / "target")
                repository.write("src/task.txt", b"baseline\n")
                repository.commit_all()
                baseline = WorkspaceInspector.admit(repository.root)
                ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
                repository.write("src/task.txt", b"candidate\n")
                manifest = CandidateManifest.capture(baseline, ownership)
                repository.write("external.txt", b"external\n")
                repository.git("add", "--", "external.txt")
                if drift_kind == "head":
                    repository.git(
                        "commit",
                        "-q",
                        "-m",
                        "external",
                        "--no-gpg-sign",
                        "--",
                        "external.txt",
                    )

                with self.assertRaises(WorkspaceSafetyError) as raised:
                    WorkspaceInspector.verify(baseline, ownership, manifest)

                self.assertEqual(raised.exception.reason_code, f"{drift_kind}_drift")

    def test_caller_owned_and_unrelated_external_writes_fail_closed(self) -> None:
        for drift_kind in ("caller_bytes", "new_untracked"):
            with (
                self.subTest(drift_kind=drift_kind),
                tempfile.TemporaryDirectory() as directory,
            ):
                repository = TemporaryGitRepository(Path(directory) / "target")
                repository.write("src/task.txt", b"baseline\n")
                repository.write("caller/existing.txt", b"caller baseline\n")
                repository.commit_all()
                repository.write("caller/existing.txt", b"caller admitted\n")
                baseline = WorkspaceInspector.admit(repository.root)
                ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
                repository.write("src/task.txt", b"candidate\n")
                manifest = CandidateManifest.capture(baseline, ownership)
                if drift_kind == "caller_bytes":
                    repository.write("caller/existing.txt", b"caller drift\n")
                else:
                    repository.write("external.txt", b"external drift\n")

                with self.assertRaises(WorkspaceSafetyError) as raised:
                    WorkspaceInspector.verify(baseline, ownership, manifest)

                self.assertEqual(
                    raised.exception.reason_code, "external_workspace_drift"
                )

    def test_unexpected_write_in_declared_generated_root_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write(".gitignore", b"build/\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(
                repository.root, generated_roots=("build",)
            )
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            repository.write("build/unexpected.bin", b"generated drift\n")

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.verify(baseline, ownership, manifest)

            self.assertEqual(raised.exception.reason_code, "generated_output_drift")

    def test_generated_root_cannot_traverse_symlink_outside_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = TemporaryGitRepository(root / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            outside = root / "outside"
            outside.mkdir()
            os.symlink(outside, repository.root / "external")

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.admit(
                    repository.root, generated_roots=("external/build",)
                )

            self.assertEqual(raised.exception.reason_code, "generated_path_escape")

    def test_generated_operation_rejects_new_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = TemporaryGitRepository(root / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write(".gitignore", b"build/\n")
            repository.commit_all()
            outside = root / "outside"
            outside.mkdir()
            baseline = WorkspaceInspector.admit(
                repository.root, generated_roots=("build",)
            )
            approval = WorkspaceInspector.approve_generated_write(
                baseline,
                ("build",),
                operation_reference="operations/build-escape/intent.json",
            )
            (repository.root / "build").mkdir()
            os.symlink(outside, repository.root / "build/escape")
            (repository.root / "build/escape/escaped.bin").write_bytes(b"escaped\n")

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.complete_generated_write(approval)

            self.assertEqual(raised.exception.reason_code, "generated_path_escape")

    def test_generated_operation_rejects_declared_root_replaced_by_symlink(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = TemporaryGitRepository(root / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write(".gitignore", b"build/\n")
            repository.commit_all()
            outside = root / "outside"
            outside.mkdir()
            baseline = WorkspaceInspector.admit(
                repository.root, generated_roots=("build",)
            )
            approval = WorkspaceInspector.approve_generated_write(
                baseline,
                ("build",),
                operation_reference="operations/root-escape/intent.json",
            )
            os.symlink(outside, repository.root / "build")
            (repository.root / "build/escaped.bin").write_bytes(b"escaped\n")

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.complete_generated_write(approval)

            self.assertEqual(raised.exception.reason_code, "generated_path_escape")

    def test_ignored_write_outside_generated_roots_is_external_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write(".gitignore", b"cache/\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            repository.write("cache/ignored.bin", b"ignored external write\n")

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.verify(baseline, ownership, manifest)

            self.assertEqual(raised.exception.reason_code, "external_workspace_drift")

    def test_approved_generated_write_is_pinned_but_excluded_from_candidate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write(".gitignore", b"build/\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(
                repository.root, generated_roots=("build",)
            )
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            approval = WorkspaceInspector.approve_generated_write(
                baseline,
                ("build",),
                operation_reference="operations/build-1/intent.json",
            )
            repository.write("build/output.bin", b"approved output\n")
            receipt = WorkspaceInspector.complete_generated_write(approval)

            WorkspaceInspector.verify(
                baseline,
                ownership,
                manifest,
                generated_receipt=receipt,
            )
            self.assertNotIn(
                "build/output.bin", tuple(entry.path for entry in manifest.entries)
            )

    def test_ownership_expansion_requires_explicit_approval_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])

            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.prepare_expansion(
                    baseline,
                    ownership,
                    ["src/additional.txt"],
                    approval_reference="",
                )

            self.assertEqual(
                raised.exception.reason_code,
                "ownership_expansion_requires_approval",
            )
            approval = WorkspaceInspector.prepare_expansion(
                baseline,
                ownership,
                ["src/additional.txt"],
                approval_reference="controls/ownership-approval.json",
            )
            self.assertEqual(
                WorkspaceInspector.expand(
                    baseline,
                    ownership,
                    approval,
                ).paths,
                ("src/additional.txt", "src/task.txt"),
            )

            repository.write("src/written-first.txt", b"too early\n")
            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.prepare_expansion(
                    baseline,
                    ownership,
                    ["src/written-first.txt"],
                    approval_reference="controls/late-approval.json",
                )
            self.assertEqual(
                raised.exception.reason_code, "ownership_expansion_after_write"
            )

            repository.write(
                "src/additional.txt", b"after approval but before snapshot\n"
            )
            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceInspector.expand(baseline, ownership, approval)
            self.assertEqual(
                raised.exception.reason_code, "ownership_expansion_after_write"
            )

    def test_claim_rejects_case_collision_and_symlink_directory_escape(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temporary_root = Path(directory)
            repository = TemporaryGitRepository(temporary_root / "target")
            repository.write("Source/Owned.txt", b"baseline\n")
            repository.commit_all()
            outside = temporary_root / "outside"
            outside.mkdir()
            os.symlink(outside, repository.root / "external")
            baseline = WorkspaceInspector.admit(repository.root)

            for path, reason_code in (
                ("source/new.txt", "task_path_case_collision"),
                ("external/new.txt", "task_path_escape"),
            ):
                with self.subTest(path=path):
                    with self.assertRaises(WorkspaceSafetyError) as raised:
                        WorkspaceInspector.claim(baseline, [path])
                    self.assertEqual(raised.exception.reason_code, reason_code)


class GitEffectsTest(unittest.TestCase):
    @staticmethod
    def operation_id(run_id: str, manifest: CandidateManifest):
        return derive_operation_id(
            operation_id_version="herdr-flow.operation-id@1",
            run_id=run_id,
            stage_id="commit",
            attempt_number=1,
            action_kind="git_commit",
            action_ordinal=1,
            subject_fingerprint=str(manifest.fingerprint),
            input_digest="sha256:" + "2" * 64,
        )

    def prepare(
        self,
        mutation,
        run_id: str,
        baseline,
        ownership,
        manifest,
    ):
        return GitEffects.prepare(
            mutation,
            self.operation_id(run_id, manifest),
            baseline,
            ownership,
            manifest,
            message=b"Fix task path\n",
        )

    def test_exact_path_commit_preserves_unrelated_dirty_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write("caller/unstaged.txt", b"caller baseline\n")
            repository.commit_all()
            repository.write("caller/unstaged.txt", b"caller unstaged\n")
            repository.write("caller/untracked.txt", b"caller untracked\n")
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            caller_bytes = {
                path: (repository.root / path).read_bytes()
                for path in ("caller/unstaged.txt", "caller/untracked.txt")
            }
            store = RunStore(Path(directory) / "runs")
            store.create("r_exact", request={}, run_context={})

            with store.mutate("r_exact") as mutation:
                prepared = self.prepare(
                    mutation, "r_exact", baseline, ownership, manifest
                )
                receipt = GitEffects.execute(
                    mutation, prepared, baseline, ownership, manifest
                )
                self.assertEqual(
                    mutation.snapshot.operations[str(prepared.operation_id)]["status"],
                    "verified",
                )

            self.assertEqual(receipt.parent, baseline.head)
            self.assertEqual(receipt.tree, prepared.intent.staged_tree)
            self.assertEqual(receipt.files, ("src/task.txt",))
            self.assertEqual(receipt.provenance, "executed")
            self.assertEqual(
                repository.git(
                    "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
                ).stdout,
                b"src/task.txt\n",
            )
            self.assertEqual(
                {path: (repository.root / path).read_bytes() for path in caller_bytes},
                caller_bytes,
            )
            self.assertEqual(
                repository.status(),
                b" M caller/unstaged.txt\x00?? caller/untracked.txt\x00",
            )

    def test_preexisting_staged_change_makes_commit_ineligible_without_mutation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.write("caller/staged.txt", b"caller baseline\n")
            repository.commit_all()
            repository.write("caller/staged.txt", b"caller staged\n")
            repository.git("add", "--", "caller/staged.txt")
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            before = repository.status()
            store = RunStore(Path(directory) / "runs")
            store.create("r_staged", request={}, run_context={})

            with store.mutate("r_staged") as mutation:
                with self.assertRaises(WorkspaceSafetyError) as raised:
                    self.prepare(mutation, "r_staged", baseline, ownership, manifest)

            self.assertEqual(raised.exception.reason_code, "commit_ineligible")
            self.assertEqual(repository.status(), before)

    def test_lost_receipt_adopts_only_the_exact_single_child_commit(self) -> None:
        for message, expected in (
            (b"Fix task path\n", "adopted"),
            (b"Wrong message\n", "commit_ambiguous"),
        ):
            with (
                self.subTest(message=message),
                tempfile.TemporaryDirectory() as directory,
            ):
                repository = TemporaryGitRepository(Path(directory) / "target")
                repository.write("src/task.txt", b"baseline\n")
                repository.commit_all()
                baseline = WorkspaceInspector.admit(repository.root)
                ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
                repository.write("src/task.txt", b"candidate\n")
                manifest = CandidateManifest.capture(baseline, ownership)
                store = RunStore(Path(directory) / "runs")
                store.create("r_adopt", request={}, run_context={})

                with store.mutate("r_adopt") as mutation:
                    prepared = self.prepare(
                        mutation, "r_adopt", baseline, ownership, manifest
                    )
                    if expected == "adopted":
                        executed = GitEffects.invoke(
                            mutation, prepared, baseline, ownership, manifest
                        )
                        adopted = GitEffects.reconcile(
                            mutation, prepared, baseline, ownership, manifest
                        )
                        self.assertEqual(adopted.commit, executed.commit)
                        self.assertEqual(adopted.provenance, "adopted")
                    else:
                        repository.git("add", "--", "src/task.txt")
                        repository.git(
                            "commit",
                            "-q",
                            "--no-gpg-sign",
                            "--cleanup=verbatim",
                            "--file=-",
                            input_bytes=message,
                        )
                        with self.assertRaises(WorkspaceSafetyError) as raised:
                            GitEffects.reconcile(
                                mutation,
                                prepared,
                                baseline,
                                ownership,
                                manifest,
                            )
                        self.assertEqual(raised.exception.reason_code, expected)
                    self.assertEqual(
                        mutation.snapshot.operations[str(prepared.operation_id)][
                            "status"
                        ],
                        "adopted" if expected == "adopted" else "ambiguous",
                    )

    def test_recovery_accepts_exact_partial_stage_then_resumes_same_operation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            store = RunStore(Path(directory) / "runs")
            store.create("r_partial", request={}, run_context={})

            with store.mutate("r_partial") as mutation:
                prepared = self.prepare(
                    mutation, "r_partial", baseline, ownership, manifest
                )
                GitEffects.stage(mutation, prepared, baseline, ownership, manifest)
                self.assertEqual(
                    repository.git("rev-parse", "HEAD").stdout.decode().strip(),
                    baseline.head,
                )
                with self.assertRaises(WorkspaceSafetyError) as raised:
                    GitEffects.reconcile(
                        mutation, prepared, baseline, ownership, manifest
                    )
                self.assertEqual(raised.exception.reason_code, "commit_effect_absent")
                receipt = GitEffects.execute(
                    mutation, prepared, baseline, ownership, manifest
                )

                self.assertEqual(receipt.parent, baseline.head)
                self.assertEqual(
                    mutation.snapshot.operations[str(prepared.operation_id)]["status"],
                    "verified",
                )

    def test_recovery_rejects_two_matching_children_of_the_pinned_base(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            store = RunStore(Path(directory) / "runs")
            store.create("r_duplicate", request={}, run_context={})

            with store.mutate("r_duplicate") as mutation:
                prepared = self.prepare(
                    mutation, "r_duplicate", baseline, ownership, manifest
                )
                GitEffects.invoke(mutation, prepared, baseline, ownership, manifest)
                duplicate = (
                    repository.git(
                        "-c",
                        "user.name=Other Author",
                        "-c",
                        "user.email=other@example.invalid",
                        "commit-tree",
                        prepared.intent.staged_tree,
                        "-p",
                        baseline.head,
                        input_bytes=prepared.intent.message,
                    )
                    .stdout.decode()
                    .strip()
                )
                repository.git("update-ref", "refs/heads/duplicate", duplicate)

                with self.assertRaises(WorkspaceSafetyError) as raised:
                    GitEffects.reconcile(
                        mutation, prepared, baseline, ownership, manifest
                    )

                self.assertEqual(raised.exception.reason_code, "commit_ambiguous")
                self.assertEqual(
                    mutation.snapshot.operations[str(prepared.operation_id)]["status"],
                    "ambiguous",
                )

    def test_recovery_rejects_matching_dangling_commit_before_ref_update(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            store = RunStore(Path(directory) / "runs")
            store.create("r_dangling", request={}, run_context={})

            with store.mutate("r_dangling") as mutation:
                prepared = self.prepare(
                    mutation, "r_dangling", baseline, ownership, manifest
                )
                GitEffects.stage(mutation, prepared, baseline, ownership, manifest)
                dangling = (
                    repository.git(
                        "commit-tree",
                        prepared.intent.staged_tree,
                        "-p",
                        baseline.head,
                        input_bytes=prepared.intent.message,
                    )
                    .stdout.decode()
                    .strip()
                )

                with self.assertRaises(WorkspaceSafetyError) as raised:
                    GitEffects.reconcile(
                        mutation, prepared, baseline, ownership, manifest
                    )

                self.assertEqual(raised.exception.reason_code, "commit_ambiguous")
                self.assertIn(dangling, raised.exception.facts["matching_commits"])
                self.assertEqual(
                    repository.git("rev-parse", "HEAD").stdout.decode().strip(),
                    baseline.head,
                )

    def test_restart_rehydrates_prepared_context_and_adopts_lost_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = TemporaryGitRepository(Path(directory) / "target")
            repository.write("src/task.txt", b"baseline\n")
            repository.commit_all()
            baseline = WorkspaceInspector.admit(repository.root)
            ownership = WorkspaceInspector.claim(baseline, ["src/task.txt"])
            repository.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(baseline, ownership)
            runs = Path(directory) / "runs"
            first_process = RunStore(runs)
            first_process.create("r_restart", request={}, run_context={})

            with first_process.mutate("r_restart") as mutation:
                prepared = self.prepare(
                    mutation, "r_restart", baseline, ownership, manifest
                )
                executed = GitEffects.invoke(
                    mutation, prepared, baseline, ownership, manifest
                )
                operation_id = prepared.operation_id

            restarted_process = RunStore(runs)
            with restarted_process.mutate("r_restart") as mutation:
                recovered = GitEffects.rehydrate(mutation, operation_id)
                adopted = GitEffects.reconcile(
                    mutation,
                    recovered.prepared,
                    recovered.baseline,
                    recovered.ownership,
                    recovered.candidate,
                    generated_receipt=recovered.generated_receipt,
                )

                self.assertEqual(adopted.commit, executed.commit)
                self.assertEqual(adopted.provenance, "adopted")
                self.assertEqual(recovered.baseline, baseline)
                self.assertEqual(recovered.ownership, ownership)
                self.assertEqual(recovered.candidate, manifest)


if __name__ == "__main__":
    unittest.main()
