from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from herdr_flow.configuration import (
    ResolvedProject,
    ResolvedResource,
    ResolvedWorkspace,
)
from herdr_flow.digests import Sha256Digest
from herdr_flow.workspace import (
    CandidateManifest,
    WorkspaceInspector,
    WorkspaceSafetyError,
)
from herdr_flow.workspace_set import WorkspaceSetInspector
from tests.test_workspace import TemporaryGitRepository


class WorkspaceSetTest(unittest.TestCase):
    def test_support_repositories_are_frozen_and_roles_receive_least_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = TemporaryGitRepository(root / "target")
            analysis = TemporaryGitRepository(root / "analysis")
            tests = TemporaryGitRepository(root / "tests")
            target.write("src/task.txt", b"baseline\n")
            target.write("docs/instruction.md", b"target instructions\n")
            target.write(".gitignore", b"build/\n")
            analysis.write("skills/diagnose/SKILL.md", b"diagnosis skill\n")
            analysis.write(".gitignore", b"cache/\n")
            tests.write("cases/smoke.yaml", b"id: smoke\n")
            for repository in (target, analysis, tests):
                repository.commit_all()

            project = self.resolved_project(target, analysis, tests)
            workspace_set = WorkspaceSetInspector.admit(
                project, generated_roots=("build",)
            )
            target_baseline = workspace_set.member("target").baseline
            ownership = WorkspaceInspector.claim(target_baseline, ["src/task.txt"])
            target.write("src/task.txt", b"candidate\n")
            manifest = CandidateManifest.capture(target_baseline, ownership)

            analyzer = WorkspaceSetInspector.project_role(workspace_set, "analyzer")
            developer = WorkspaceSetInspector.project_role(
                workspace_set,
                "developer",
                ownership=ownership,
                attempt_root=root / "runs/developer",
            )
            tester = WorkspaceSetInspector.project_role(
                workspace_set,
                "tester",
                attempt_root=root / "runs/tester",
                scratch_roots=(root / "scratch",),
                cache_roots=(root / "cache",),
                evidence_roots=(root / "evidence",),
            )
            committer = WorkspaceSetInspector.project_role(
                workspace_set, "committer", ownership=ownership
            )

            self.assertEqual(
                tuple(resource.kind for resource in analyzer.resources),
                ("instruction", "skill"),
            )
            self.assertEqual(developer.writable_target_paths, ("src/task.txt",))
            self.assertEqual(developer.writable_generated_roots, ("build",))
            self.assertEqual(developer.allowed_commands, (("just", "pack"),))
            self.assertEqual(analyzer.readable_workspaces, ("target",))
            self.assertEqual(
                analyzer.readable_workspace_roots, (target.root.resolve(),)
            )
            self.assertNotIn("write_exact_paths", tester.capabilities)
            self.assertEqual(
                tuple(resource.kind for resource in tester.resources),
                ("instruction", "test_entry"),
            )
            self.assertEqual(committer.writable_target_paths, ())
            self.assertEqual(committer.git_pathspec, ("src/task.txt",))
            self.assertNotIn("analysis_skills", developer.writable_target_paths)
            self.assertEqual(
                tester.writable_local_roots,
                tuple(
                    (root / relative).resolve(strict=False)
                    for relative in (
                        "runs/tester",
                        "scratch",
                        "cache",
                        "evidence",
                    )
                ),
            )
            self.assertTrue(tester.teardown_required)

            approval = WorkspaceInspector.approve_generated_write(
                target_baseline,
                ("build",),
                operation_reference="operations/test-1/intent.json",
            )
            target.write("build/test-output.bin", b"approved generated output\n")
            generated_receipt = WorkspaceInspector.complete_generated_write(approval)
            WorkspaceSetInspector.verify(
                workspace_set,
                project,
                ownership,
                manifest,
                generated_receipt=generated_receipt,
            )
            analysis.write("cache/ignored.bin", b"ignored support drift\n")
            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceSetInspector.verify(
                    workspace_set,
                    project,
                    ownership,
                    manifest,
                    generated_receipt=generated_receipt,
                )
            self.assertEqual(raised.exception.reason_code, "support_workspace_drift")
            (analysis.root / "cache/ignored.bin").unlink()
            analysis.write("skills/diagnose/SKILL.md", b"external drift\n")
            with self.assertRaises(WorkspaceSafetyError) as raised:
                WorkspaceSetInspector.verify(
                    workspace_set,
                    project,
                    ownership,
                    manifest,
                    generated_receipt=generated_receipt,
                )
            self.assertEqual(raised.exception.reason_code, "support_workspace_drift")

    @staticmethod
    def resolved_project(
        target: TemporaryGitRepository,
        analysis: TemporaryGitRepository,
        tests: TemporaryGitRepository,
    ) -> ResolvedProject:
        instruction = target.root / "docs/instruction.md"
        skill = analysis.root / "skills/diagnose/SKILL.md"
        test_entry = tests.root / "cases/smoke.yaml"

        def resource(
            resource_id: str,
            workspace: str,
            relative_path: str,
            path: Path,
        ) -> ResolvedResource:
            return ResolvedResource(
                id=resource_id,
                workspace=workspace,
                relative_path=relative_path,
                realpath=path.resolve(strict=True),
                digest=Sha256Digest.from_bytes(path.read_bytes()),
            )

        return ResolvedProject(
            project="spatial-runtime-bug",
            fingerprint_version="herdr-flow.resolved-project@1",
            workspaces={
                "target": ResolvedWorkspace(target.root.resolve(), "test"),
                "analysis_skills": ResolvedWorkspace(analysis.root.resolve(), "test"),
                "test_provider": ResolvedWorkspace(tests.root.resolve(), "test"),
            },
            profile_digest=Sha256Digest.from_bytes(b"profile"),
            binding_digest=Sha256Digest.from_bytes(b"binding"),
            effective_digest=Sha256Digest.from_bytes(b"effective"),
            instructions=(
                resource(
                    "target:docs/instruction.md",
                    "target",
                    "docs/instruction.md",
                    instruction,
                ),
            ),
            skills=(
                resource(
                    "diagnose",
                    "analysis_skills",
                    "skills/diagnose/SKILL.md",
                    skill,
                ),
            ),
            test_entries=(
                resource(
                    "smoke",
                    "test_provider",
                    "cases/smoke.yaml",
                    test_entry,
                ),
            ),
            command_allowlists={
                "build": (("just", "pack"),),
                "test": (("task-manager", "run"),),
            },
        )


if __name__ == "__main__":
    unittest.main()
