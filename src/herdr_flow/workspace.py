from __future__ import annotations

from dataclasses import dataclass
import base64
from enum import Enum
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import tempfile
from typing import Any, Iterable, Mapping

from .digests import Sha256Digest, canonical_sha256
from .identities import OperationId
from .run_store import ImmutableReference, RunMutation

CANDIDATE_MANIFEST_VERSION = "herdr-flow.candidate-manifest@1"


class WorkspaceSafetyError(ValueError):
    def __init__(
        self,
        reason_code: str,
        message: str,
        facts: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.facts = dict(facts or {})


@dataclass(frozen=True, slots=True)
class WorkspacePathSnapshot:
    category: str
    path: str
    mode: str | None
    digest: str | None


@dataclass(frozen=True, slots=True)
class RepositoryObservation:
    repository_id: Path
    head: str
    branch: str | None
    root_device: int
    root_inode: int


@dataclass(frozen=True, slots=True)
class DirtyObservation:
    staged: tuple[str, ...]
    unstaged: tuple[str, ...]
    untracked: tuple[str, ...]
    ignored: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GeneratedWriteApproval:
    root: Path
    declared_roots: tuple[str, ...]
    approved_roots: tuple[str, ...]
    before_digests: tuple[tuple[str, Sha256Digest], ...]
    operation_reference: str


@dataclass(frozen=True, slots=True)
class GeneratedWriteReceipt:
    approval: GeneratedWriteApproval
    after_digests: tuple[tuple[str, Sha256Digest], ...]


@dataclass(frozen=True, slots=True)
class WorkspaceBaseline:
    root: Path
    repository_id: Path
    root_device: int
    root_inode: int
    head: str
    branch: str | None
    index_digest: Sha256Digest
    staged: tuple[str, ...]
    unstaged: tuple[str, ...]
    untracked: tuple[str, ...]
    ignored: tuple[str, ...]
    caller_snapshots: tuple[WorkspacePathSnapshot, ...]
    generated_roots: tuple[str, ...]
    generated_digest: Sha256Digest
    generated_root_digests: tuple[tuple[str, Sha256Digest], ...]
    sensitive_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TaskOwnership:
    root: Path
    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OwnershipExpansionApproval:
    root: Path
    previous_paths: tuple[str, ...]
    additions: tuple[str, ...]
    prewrite_states: tuple[tuple[str, tuple[str, str] | None], ...]
    approval_reference: str


class CandidateOperation(str, Enum):
    ADD = "add"
    MODIFY = "modify"
    DELETE = "delete"
    RENAME = "rename"


@dataclass(frozen=True, slots=True)
class CandidateEntry:
    operation: CandidateOperation
    path: str
    old_path: str | None
    baseline_mode: str | None
    candidate_mode: str | None
    baseline_digest: str | None
    candidate_digest: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.operation, CandidateOperation):
            raise ValueError("candidate operation must be a supported typed value")
        for digest in (self.baseline_digest, self.candidate_digest):
            if digest is not None:
                Sha256Digest.parse(digest)
        modes = {None, "100644", "100755", "120000"}
        if self.baseline_mode not in modes or self.candidate_mode not in modes:
            raise ValueError("candidate modes must be canonical Git blob modes")
        valid_shape = {
            CandidateOperation.ADD: (
                self.old_path is None
                and self.baseline_mode is None
                and self.baseline_digest is None
                and self.candidate_mode is not None
                and self.candidate_digest is not None
            ),
            CandidateOperation.MODIFY: (
                self.old_path is None
                and self.baseline_mode is not None
                and self.baseline_digest is not None
                and self.candidate_mode is not None
                and self.candidate_digest is not None
            ),
            CandidateOperation.DELETE: (
                self.old_path is None
                and self.baseline_mode is not None
                and self.baseline_digest is not None
                and self.candidate_mode is None
                and self.candidate_digest is None
            ),
            CandidateOperation.RENAME: (
                self.old_path is not None
                and self.old_path != self.path
                and self.baseline_mode is not None
                and self.baseline_digest is not None
                and self.candidate_mode is not None
                and self.candidate_digest is not None
            ),
        }[self.operation]
        if not valid_shape:
            raise ValueError("candidate entry fields do not match its operation")

    def to_record(self) -> dict[str, str | None]:
        return {
            "operation": self.operation.value,
            "path": self.path,
            "old_path": self.old_path,
            "baseline_mode": self.baseline_mode,
            "candidate_mode": self.candidate_mode,
            "baseline_digest": self.baseline_digest,
            "candidate_digest": self.candidate_digest,
        }


@dataclass(frozen=True, slots=True)
class CandidateManifest:
    version: str
    entries: tuple[CandidateEntry, ...]
    fingerprint: Sha256Digest

    @classmethod
    def capture(
        cls,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        *,
        renames: Iterable[tuple[str, str]] = (),
    ) -> CandidateManifest:
        if ownership.root != baseline.root:
            raise WorkspaceSafetyError(
                "task_ownership_invalid",
                "task ownership belongs to a different workspace baseline",
            )
        owned = set(ownership.paths)
        normalized_renames: list[tuple[str, str]] = []
        rename_endpoints: set[str] = set()
        for old_path, new_path in renames:
            old_path = WorkspaceInspector._normalize_path(old_path)
            new_path = WorkspaceInspector._normalize_path(new_path)
            if (
                old_path == new_path
                or old_path not in owned
                or new_path not in owned
                or old_path in rename_endpoints
                or new_path in rename_endpoints
            ):
                raise WorkspaceSafetyError(
                    "candidate_rename_invalid",
                    "rename endpoints must be distinct, task-owned, and unambiguous",
                    {"old_path": old_path, "new_path": new_path},
                )
            rename_endpoints.update((old_path, new_path))
            normalized_renames.append((old_path, new_path))

        entries: list[CandidateEntry] = []
        for old_path, new_path in normalized_renames:
            old_baseline = cls._head_state(baseline, old_path)
            old_candidate = cls._worktree_state(baseline.root, old_path)
            new_baseline = cls._head_state(baseline, new_path)
            new_candidate = cls._worktree_state(baseline.root, new_path)
            if (
                old_baseline is None
                or old_candidate is not None
                or new_baseline is not None
                or new_candidate is None
            ):
                raise WorkspaceSafetyError(
                    "candidate_rename_invalid",
                    "candidate does not match the declared rename endpoints",
                    {"old_path": old_path, "new_path": new_path},
                )
            entries.append(
                CandidateEntry(
                    operation=CandidateOperation.RENAME,
                    path=new_path,
                    old_path=old_path,
                    baseline_mode=old_baseline[0],
                    candidate_mode=new_candidate[0],
                    baseline_digest=old_baseline[1],
                    candidate_digest=new_candidate[1],
                )
            )

        for path in owned - rename_endpoints:
            baseline_state = cls._head_state(baseline, path)
            candidate_state = cls._worktree_state(baseline.root, path)
            if baseline_state == candidate_state:
                continue
            if baseline_state is None and candidate_state is not None:
                operation = CandidateOperation.ADD
            elif baseline_state is not None and candidate_state is None:
                operation = CandidateOperation.DELETE
            elif baseline_state is not None and candidate_state is not None:
                operation = CandidateOperation.MODIFY
            else:
                continue
            entries.append(
                CandidateEntry(
                    operation=operation,
                    path=path,
                    old_path=None,
                    baseline_mode=(baseline_state[0] if baseline_state else None),
                    candidate_mode=(candidate_state[0] if candidate_state else None),
                    baseline_digest=(baseline_state[1] if baseline_state else None),
                    candidate_digest=(candidate_state[1] if candidate_state else None),
                )
            )

        entries.sort(key=lambda entry: entry.path.encode("utf-8"))
        if not entries:
            raise WorkspaceSafetyError(
                "candidate_empty", "candidate contains no task-owned source changes"
            )
        record = {
            "version": CANDIDATE_MANIFEST_VERSION,
            "entries": [entry.to_record() for entry in entries],
        }
        return cls(
            version=CANDIDATE_MANIFEST_VERSION,
            entries=tuple(entries),
            fingerprint=canonical_sha256(record),
        )

    @classmethod
    def _head_state(
        cls, baseline: WorkspaceBaseline, path: str
    ) -> tuple[str, str] | None:
        result = WorkspaceInspector._run_git(
            baseline.root,
            "ls-tree",
            "-z",
            baseline.head,
            "--",
            path,
        )
        if result.returncode != 0:
            WorkspaceInspector._raise_git_error(result)
        if not result.stdout:
            return None
        records = [record for record in result.stdout.split(b"\0") if record]
        if len(records) != 1:
            raise WorkspaceSafetyError(
                "candidate_path_ambiguous",
                "candidate path did not resolve to exactly one baseline entry",
                {"path": path},
            )
        try:
            metadata, returned_path = records[0].split(b"\t", 1)
            mode, object_type, object_id = metadata.split(b" ", 2)
        except ValueError as exc:
            raise WorkspaceSafetyError(
                "workspace_inspection_failed", "Git returned malformed tree data"
            ) from exc
        if WorkspaceInspector._decode_path(returned_path) != path:
            raise WorkspaceSafetyError(
                "candidate_path_ambiguous",
                "Git resolved a different baseline path",
                {"path": path},
            )
        if object_type != b"blob":
            raise WorkspaceSafetyError(
                "candidate_path_invalid",
                "task-owned source paths must resolve to blobs",
                {"path": path},
            )
        content = WorkspaceInspector._git(
            baseline.root,
            "cat-file",
            "blob",
            object_id.decode("ascii"),
        )
        return mode.decode("ascii"), str(Sha256Digest.from_bytes(content))

    @staticmethod
    def _worktree_state(root: Path, path: str) -> tuple[str, str] | None:
        candidate = root.joinpath(*PurePosixPath(path).parts)
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(metadata.st_mode):
            mode = "120000"
            content = os.readlink(os.fsencode(candidate))
        elif stat.S_ISREG(metadata.st_mode):
            mode = "100755" if metadata.st_mode & 0o111 else "100644"
            content = candidate.read_bytes()
        else:
            raise WorkspaceSafetyError(
                "candidate_path_invalid",
                "task-owned source paths must be regular files or symbolic links",
                {"path": path},
            )
        return mode, str(Sha256Digest.from_bytes(content))


@dataclass(frozen=True, slots=True)
class CommitIntent:
    root: Path
    repository_id: Path
    base_head: str
    branch: str | None
    exact_paths: tuple[str, ...]
    candidate_fingerprint: Sha256Digest
    generated_output_digest: Sha256Digest
    staged_tree: str
    message: bytes

    def to_record(self) -> dict[str, Any]:
        return {
            "schema": "herdr-flow.git-commit-intent@1",
            "base_head": self.base_head,
            "branch": self.branch,
            "exact_paths": list(self.exact_paths),
            "candidate_fingerprint": str(self.candidate_fingerprint),
            "generated_output_digest": str(self.generated_output_digest),
            "staged_tree": self.staged_tree,
            "message_base64": base64.b64encode(self.message).decode("ascii"),
        }


@dataclass(frozen=True, slots=True)
class CommitReceipt:
    commit: str
    parent: str
    tree: str
    files: tuple[str, ...]
    candidate_fingerprint: Sha256Digest
    provenance: str

    def to_record(self) -> dict[str, Any]:
        return {
            "schema": "herdr-flow.git-commit-receipt@1",
            "commit": self.commit,
            "parent": self.parent,
            "tree": self.tree,
            "files": list(self.files),
            "candidate_fingerprint": str(self.candidate_fingerprint),
            "provenance": self.provenance,
        }


@dataclass(frozen=True, slots=True)
class PreparedCommit:
    operation_id: OperationId
    intent: CommitIntent
    intent_reference: ImmutableReference


@dataclass(frozen=True, slots=True)
class RehydratedCommit:
    prepared: PreparedCommit
    baseline: WorkspaceBaseline
    ownership: TaskOwnership
    candidate: CandidateManifest
    generated_receipt: GeneratedWriteReceipt | None


class GitEffects:
    @classmethod
    def prepare(
        cls,
        mutation: RunMutation,
        operation_id: OperationId,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        message: bytes,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> PreparedCommit:
        intent = cls._plan(
            baseline,
            ownership,
            candidate,
            message=message,
            generated_receipt=generated_receipt,
        )
        record = intent.to_record()
        record["recovery_context"] = cls._recovery_context_record(
            baseline, ownership, candidate, generated_receipt
        )
        reference = mutation.prepare_operation(
            operation_id,
            record,
            expected_state_seq=mutation.snapshot.state_seq,
            expected_owner_epoch=mutation.snapshot.owner_epoch,
        )
        return PreparedCommit(operation_id, intent, reference)

    @classmethod
    def rehydrate(
        cls,
        mutation: RunMutation,
        operation_id: OperationId,
    ) -> RehydratedCommit:
        record = mutation.read_operation_intent(operation_id)
        context = record.get("recovery_context")
        if not isinstance(context, Mapping):
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "commit recovery context is missing"
            )
        baseline, ownership, candidate, generated_receipt = cls._parse_recovery_context(
            context
        )
        try:
            intent = CommitIntent(
                root=baseline.root,
                repository_id=baseline.repository_id,
                base_head=str(record["base_head"]),
                branch=(
                    str(record["branch"]) if record["branch"] is not None else None
                ),
                exact_paths=tuple(str(path) for path in record["exact_paths"]),
                candidate_fingerprint=Sha256Digest.parse(
                    str(record["candidate_fingerprint"])
                ),
                generated_output_digest=Sha256Digest.parse(
                    str(record["generated_output_digest"])
                ),
                staged_tree=str(record["staged_tree"]),
                message=base64.b64decode(str(record["message_base64"]), validate=True),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "persisted commit intent is malformed"
            ) from exc
        operation = mutation.snapshot.operations.get(str(operation_id))
        reference_record = operation.get("intent") if operation is not None else None
        if not isinstance(reference_record, Mapping):
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "persisted intent reference is malformed"
            )
        try:
            reference = ImmutableReference(
                str(reference_record["path"]),
                Sha256Digest.parse(str(reference_record["digest"])),
            )
        except (KeyError, ValueError) as exc:
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "persisted intent reference is invalid"
            ) from exc
        prepared = PreparedCommit(operation_id, intent, reference)
        cls._require_prepared(mutation, prepared)
        cls._validate_intent_context(intent, baseline, candidate)
        return RehydratedCommit(
            prepared, baseline, ownership, candidate, generated_receipt
        )

    @classmethod
    def _plan(
        cls,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        message: bytes,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> CommitIntent:
        cls._validate_message(message)
        if baseline.staged:
            raise WorkspaceSafetyError(
                "commit_ineligible",
                "pre-existing staged changes require human reconciliation",
                {"staged": list(baseline.staged)},
            )
        WorkspaceInspector.verify(
            baseline,
            ownership,
            candidate,
            generated_receipt=generated_receipt,
        )
        exact_paths = cls._candidate_paths(candidate)
        with tempfile.TemporaryDirectory(prefix="herdr-flow-index-") as directory:
            index_path = Path(directory) / "index"
            object_path = Path(directory) / "objects"
            object_path.mkdir()
            repository_objects_value = WorkspaceInspector._decode_text(
                cls._git(baseline.root, "rev-parse", "--git-path", "objects")
            ).strip()
            repository_objects = Path(repository_objects_value)
            if not repository_objects.is_absolute():
                repository_objects = baseline.root / repository_objects
            environment = {
                "GIT_INDEX_FILE": os.fspath(index_path),
                "GIT_OBJECT_DIRECTORY": os.fspath(object_path),
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.fspath(
                    repository_objects.resolve(strict=True)
                ),
            }
            cls._git(
                baseline.root,
                "read-tree",
                baseline.head,
                environment=environment,
            )
            cls._git(
                baseline.root,
                "add",
                "-A",
                "--",
                *exact_paths,
                environment=environment,
            )
            staged_tree = WorkspaceInspector._decode_text(
                cls._git(
                    baseline.root,
                    "write-tree",
                    environment=environment,
                )
            ).strip()
        return CommitIntent(
            root=baseline.root,
            repository_id=baseline.repository_id,
            base_head=baseline.head,
            branch=baseline.branch,
            exact_paths=exact_paths,
            candidate_fingerprint=candidate.fingerprint,
            generated_output_digest=cls._current_generated_digest(baseline),
            staged_tree=staged_tree,
            message=message,
        )

    @classmethod
    def execute(
        cls,
        mutation: RunMutation,
        prepared: PreparedCommit,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> CommitReceipt:
        receipt = cls.invoke(
            mutation,
            prepared,
            baseline,
            ownership,
            candidate,
            generated_receipt=generated_receipt,
        )
        cls._record_receipt(mutation, prepared, receipt, outcome="verified")
        return receipt

    @classmethod
    def stage(
        cls,
        mutation: RunMutation,
        prepared: PreparedCommit,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> str:
        intent = prepared.intent
        cls._require_prepared(mutation, prepared)
        cls._validate_intent_context(intent, baseline, candidate)
        WorkspaceInspector.verify(
            baseline,
            ownership,
            candidate,
            allowed_index_tree=intent.staged_tree,
            generated_receipt=generated_receipt,
        )
        current_index_tree = WorkspaceInspector._decode_text(
            cls._git(baseline.root, "write-tree")
        ).strip()
        if current_index_tree != intent.staged_tree:
            cls._git(baseline.root, "add", "-A", "--", *intent.exact_paths)
        staged_files = cls._staged_files(baseline.root, baseline.head)
        if staged_files != intent.exact_paths:
            raise WorkspaceSafetyError(
                "commit_scope_mismatch",
                "staged paths differ from the prepared exact path set",
                {"expected": list(intent.exact_paths), "actual": list(staged_files)},
            )
        staged_tree = WorkspaceInspector._decode_text(
            cls._git(baseline.root, "write-tree")
        ).strip()
        if staged_tree != intent.staged_tree:
            raise WorkspaceSafetyError(
                "staged_tree_mismatch",
                "staged tree differs from the prepared commit intent",
                {"expected": intent.staged_tree, "actual": staged_tree},
            )
        return staged_tree

    @classmethod
    def invoke(
        cls,
        mutation: RunMutation,
        prepared: PreparedCommit,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> CommitReceipt:
        intent = prepared.intent
        staged_tree = cls.stage(
            mutation,
            prepared,
            baseline,
            ownership,
            candidate,
            generated_receipt=generated_receipt,
        )

        commit = WorkspaceInspector._decode_text(
            cls._git(
                baseline.root,
                "commit-tree",
                staged_tree,
                "-p",
                baseline.head,
                input_bytes=intent.message,
            )
        ).strip()
        cls._git(
            baseline.root,
            "update-ref",
            "-m",
            "herdr-flow exact-path commit",
            "HEAD",
            commit,
            baseline.head,
        )
        receipt = cls._verify_child_commit(
            intent,
            baseline,
            ownership,
            candidate,
            provenance="executed",
        )
        return receipt

    @classmethod
    def reconcile(
        cls,
        mutation: RunMutation,
        prepared: PreparedCommit,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> CommitReceipt:
        intent = prepared.intent
        cls._require_prepared(mutation, prepared)
        cls._validate_intent_context(intent, baseline, candidate)
        cls._verify_repository_identity(intent)
        head = WorkspaceInspector._decode_text(
            cls._git(intent.root, "rev-parse", "HEAD")
        ).strip()
        if head == intent.base_head:
            matching_commits = cls._matching_commits(intent)
            if matching_commits:
                reason = "HEAD remained at base but matching commit objects exist"
                cls._record_ambiguous(mutation, prepared, reason)
                raise WorkspaceSafetyError(
                    "commit_ambiguous",
                    reason,
                    {"matching_commits": list(matching_commits)},
                )
            WorkspaceInspector.verify(
                baseline,
                ownership,
                candidate,
                allowed_index_tree=intent.staged_tree,
                generated_receipt=generated_receipt,
            )
            staged_tree = WorkspaceInspector._decode_text(
                cls._git(intent.root, "write-tree")
            ).strip()
            base_tree = WorkspaceInspector._decode_text(
                cls._git(intent.root, "rev-parse", f"{baseline.head}^{{tree}}")
            ).strip()
            if staged_tree not in {base_tree, intent.staged_tree}:
                cls._record_ambiguous(
                    mutation,
                    prepared,
                    "HEAD remained at base with an unexpected index tree",
                )
                raise WorkspaceSafetyError(
                    "commit_ambiguous",
                    "HEAD remained at base with an unexpected index tree",
                )
            raise WorkspaceSafetyError(
                "commit_effect_absent",
                "prepared commit is proven absent and may be retried explicitly",
            )
        try:
            receipt = cls._verify_child_commit(
                intent,
                baseline,
                ownership,
                candidate,
                provenance="adopted",
            )
        except WorkspaceSafetyError as exc:
            if exc.reason_code == "commit_ambiguous":
                cls._record_ambiguous(mutation, prepared, str(exc))
                raise
            cls._record_ambiguous(mutation, prepared, exc.reason_code)
            raise WorkspaceSafetyError(
                "commit_ambiguous",
                "current Git state cannot be adopted for the prepared commit",
                {"cause": exc.reason_code},
            ) from exc
        cls._record_receipt(mutation, prepared, receipt, outcome="adopted")
        return receipt

    @staticmethod
    def _require_prepared(mutation: RunMutation, prepared: PreparedCommit) -> None:
        operation = mutation.snapshot.operations.get(str(prepared.operation_id))
        if operation is None or operation.get("status") != "prepared":
            raise WorkspaceSafetyError(
                "commit_intent_not_prepared",
                "Git effect requires a durable prepared operation",
            )
        expected = {
            "path": prepared.intent_reference.path,
            "digest": str(prepared.intent_reference.digest),
        }
        if operation.get("intent") != expected:
            raise WorkspaceSafetyError(
                "commit_intent_not_prepared",
                "durable operation references a different commit intent",
            )

    @classmethod
    def _record_receipt(
        cls,
        mutation: RunMutation,
        prepared: PreparedCommit,
        receipt: CommitReceipt,
        *,
        outcome: str,
    ) -> None:
        mutation.record_observation(
            prepared.operation_id,
            "git_postcondition",
            receipt.to_record(),
            expected_state_seq=mutation.snapshot.state_seq,
            expected_owner_epoch=mutation.snapshot.owner_epoch,
        )
        mutation.record_receipt(
            prepared.operation_id,
            outcome=outcome,
            receipt=receipt.to_record(),
            expected_state_seq=mutation.snapshot.state_seq,
            expected_owner_epoch=mutation.snapshot.owner_epoch,
        )

    @staticmethod
    def _record_ambiguous(
        mutation: RunMutation,
        prepared: PreparedCommit,
        reason: str,
    ) -> None:
        mutation.record_observation(
            prepared.operation_id,
            "git_recovery_ambiguity",
            {"reason": reason},
            expected_state_seq=mutation.snapshot.state_seq,
            expected_owner_epoch=mutation.snapshot.owner_epoch,
        )
        mutation.record_receipt(
            prepared.operation_id,
            outcome="ambiguous",
            receipt={"reason": reason},
            expected_state_seq=mutation.snapshot.state_seq,
            expected_owner_epoch=mutation.snapshot.owner_epoch,
        )

    @classmethod
    def _verify_child_commit(
        cls,
        intent: CommitIntent,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        *,
        provenance: str,
    ) -> CommitReceipt:
        cls._verify_repository_identity(intent)
        head = WorkspaceInspector._decode_text(
            cls._git(intent.root, "rev-parse", "HEAD")
        ).strip()
        parents = (
            WorkspaceInspector._decode_text(
                cls._git(intent.root, "rev-list", "--parents", "-n", "1", head)
            )
            .strip()
            .split()
        )
        if len(parents) != 2 or parents[0] != head or parents[1] != intent.base_head:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "current HEAD is not exactly one child of base HEAD"
            )
        tree = WorkspaceInspector._decode_text(
            cls._git(intent.root, "rev-parse", f"{head}^{{tree}}")
        ).strip()
        if tree != intent.staged_tree:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "current commit tree differs from prepared intent"
            )
        raw_commit = cls._git(intent.root, "cat-file", "commit", head)
        try:
            headers, message = raw_commit.split(b"\n\n", 1)
        except ValueError as exc:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "current commit object is malformed"
            ) from exc
        if message != intent.message:
            raise WorkspaceSafetyError(
                "commit_ambiguous",
                "current commit message differs from prepared intent",
            )
        if f"tree {tree}".encode("ascii") not in headers.splitlines():
            raise WorkspaceSafetyError(
                "commit_ambiguous", "current commit tree header is inconsistent"
            )
        files = cls._commit_files(intent.root, intent.base_head, head)
        if files != intent.exact_paths:
            raise WorkspaceSafetyError(
                "commit_ambiguous",
                "current commit file set differs from prepared intent",
            )
        index_tree = WorkspaceInspector._decode_text(
            cls._git(intent.root, "write-tree")
        ).strip()
        if index_tree != tree:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "Git index does not match the committed tree"
            )
        renames = tuple(
            (entry.old_path, entry.path)
            for entry in candidate.entries
            if entry.operation == "rename" and entry.old_path is not None
        )
        observed = CandidateManifest.capture(baseline, ownership, renames=renames)
        if observed.fingerprint != intent.candidate_fingerprint:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "candidate fingerprint differs from prepared intent"
            )
        if cls._current_generated_digest(baseline) != intent.generated_output_digest:
            raise WorkspaceSafetyError(
                "commit_ambiguous", "generated output differs from prepared intent"
            )
        matching_commits = cls._matching_commits(intent)
        if matching_commits != (head,):
            raise WorkspaceSafetyError(
                "commit_ambiguous",
                "prepared intent does not identify exactly one matching local commit",
                {"matching_commits": list(matching_commits)},
            )
        return CommitReceipt(
            commit=head,
            parent=intent.base_head,
            tree=tree,
            files=files,
            candidate_fingerprint=observed.fingerprint,
            provenance=provenance,
        )

    @classmethod
    def _matching_commits(cls, intent: CommitIntent) -> tuple[str, ...]:
        history = WorkspaceInspector._decode_text(
            cls._git(intent.root, "rev-list", "--all", "--reflog", "--parents")
        )
        children = {
            fields[0]
            for line in history.splitlines()
            if len(fields := line.split()) == 2 and fields[1] == intent.base_head
        }
        fsck = WorkspaceInspector._run_git(
            intent.root,
            "fsck",
            "--unreachable",
            "--no-reflogs",
            "--no-progress",
        )
        if fsck.returncode != 0:
            WorkspaceInspector._raise_git_error(fsck)
        for line in WorkspaceInspector._decode_text(fsck.stdout).splitlines():
            fields = line.split()
            if len(fields) != 3 or fields[:2] != ["unreachable", "commit"]:
                continue
            commit = fields[2]
            parents = (
                WorkspaceInspector._decode_text(
                    cls._git(
                        intent.root,
                        "rev-list",
                        "--parents",
                        "-n",
                        "1",
                        commit,
                    )
                )
                .strip()
                .split()
            )
            if len(parents) == 2 and parents[1] == intent.base_head:
                children.add(commit)
        matching = [
            commit for commit in children if cls._commit_matches_intent(intent, commit)
        ]
        return tuple(sorted(matching))

    @classmethod
    def _commit_matches_intent(cls, intent: CommitIntent, commit: str) -> bool:
        tree = WorkspaceInspector._decode_text(
            cls._git(intent.root, "rev-parse", f"{commit}^{{tree}}")
        ).strip()
        if tree != intent.staged_tree:
            return False
        raw_commit = cls._git(intent.root, "cat-file", "commit", commit)
        try:
            _, message = raw_commit.split(b"\n\n", 1)
        except ValueError:
            return False
        return (
            message == intent.message
            and cls._commit_files(intent.root, intent.base_head, commit)
            == intent.exact_paths
        )

    @staticmethod
    def _validate_message(message: bytes) -> None:
        if (
            not isinstance(message, bytes)
            or not message
            or b"\x00" in message
            or not message.endswith(b"\n")
        ):
            raise WorkspaceSafetyError(
                "commit_message_invalid",
                "commit message must be non-empty exact bytes ending in a newline",
            )
        try:
            message.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceSafetyError(
                "commit_message_invalid", "commit message must be valid UTF-8"
            ) from exc

    @staticmethod
    def _candidate_paths(candidate: CandidateManifest) -> tuple[str, ...]:
        paths = {
            path
            for entry in candidate.entries
            for path in (entry.path, entry.old_path)
            if path is not None
        }
        return tuple(sorted(paths, key=lambda path: path.encode("utf-8")))

    @staticmethod
    def _validate_intent_context(
        intent: CommitIntent,
        baseline: WorkspaceBaseline,
        candidate: CandidateManifest,
    ) -> None:
        if (
            intent.root != baseline.root
            or intent.repository_id != baseline.repository_id
            or intent.base_head != baseline.head
            or intent.branch != baseline.branch
            or intent.candidate_fingerprint != candidate.fingerprint
            or intent.exact_paths != GitEffects._candidate_paths(candidate)
            or intent.generated_output_digest
            != GitEffects._current_generated_digest(baseline)
        ):
            raise WorkspaceSafetyError(
                "commit_intent_mismatch",
                "prepared commit intent does not match the supplied frozen context",
            )

    @staticmethod
    def _recovery_context_record(
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        candidate: CandidateManifest,
        generated_receipt: GeneratedWriteReceipt | None,
    ) -> dict[str, Any]:
        receipt_record: dict[str, Any] | None = None
        if generated_receipt is not None:
            approval = generated_receipt.approval
            receipt_record = {
                "approval": {
                    "root": str(approval.root),
                    "declared_roots": list(approval.declared_roots),
                    "approved_roots": list(approval.approved_roots),
                    "before_digests": [
                        [path, str(digest)] for path, digest in approval.before_digests
                    ],
                    "operation_reference": approval.operation_reference,
                },
                "after_digests": [
                    [path, str(digest)]
                    for path, digest in generated_receipt.after_digests
                ],
            }
        return {
            "baseline": {
                "root": str(baseline.root),
                "repository_id": str(baseline.repository_id),
                "root_device": baseline.root_device,
                "root_inode": baseline.root_inode,
                "head": baseline.head,
                "branch": baseline.branch,
                "index_digest": str(baseline.index_digest),
                "staged": list(baseline.staged),
                "unstaged": list(baseline.unstaged),
                "untracked": list(baseline.untracked),
                "ignored": list(baseline.ignored),
                "caller_snapshots": [
                    {
                        "category": snapshot.category,
                        "path": snapshot.path,
                        "mode": snapshot.mode,
                        "digest": snapshot.digest,
                    }
                    for snapshot in baseline.caller_snapshots
                ],
                "generated_roots": list(baseline.generated_roots),
                "generated_digest": str(baseline.generated_digest),
                "generated_root_digests": [
                    [path, str(digest)]
                    for path, digest in baseline.generated_root_digests
                ],
                "sensitive_paths": list(baseline.sensitive_paths),
            },
            "ownership": {"paths": list(ownership.paths)},
            "candidate": {
                "version": candidate.version,
                "fingerprint": str(candidate.fingerprint),
                "entries": [entry.to_record() for entry in candidate.entries],
            },
            "generated_receipt": receipt_record,
        }

    @classmethod
    def _parse_recovery_context(cls, context: Mapping[str, Any]) -> tuple[
        WorkspaceBaseline,
        TaskOwnership,
        CandidateManifest,
        GeneratedWriteReceipt | None,
    ]:
        try:
            baseline_record = context["baseline"]
            ownership_record = context["ownership"]
            candidate_record = context["candidate"]
            if not all(
                isinstance(value, Mapping)
                for value in (baseline_record, ownership_record, candidate_record)
            ):
                raise TypeError
            root = Path(str(baseline_record["root"]))
            baseline = WorkspaceBaseline(
                root=root,
                repository_id=Path(str(baseline_record["repository_id"])),
                root_device=int(baseline_record["root_device"]),
                root_inode=int(baseline_record["root_inode"]),
                head=str(baseline_record["head"]),
                branch=(
                    str(baseline_record["branch"])
                    if baseline_record["branch"] is not None
                    else None
                ),
                index_digest=Sha256Digest.parse(str(baseline_record["index_digest"])),
                staged=tuple(str(path) for path in baseline_record["staged"]),
                unstaged=tuple(str(path) for path in baseline_record["unstaged"]),
                untracked=tuple(str(path) for path in baseline_record["untracked"]),
                ignored=tuple(str(path) for path in baseline_record["ignored"]),
                caller_snapshots=tuple(
                    WorkspacePathSnapshot(
                        category=str(snapshot["category"]),
                        path=str(snapshot["path"]),
                        mode=(
                            str(snapshot["mode"])
                            if snapshot["mode"] is not None
                            else None
                        ),
                        digest=(
                            str(snapshot["digest"])
                            if snapshot["digest"] is not None
                            else None
                        ),
                    )
                    for snapshot in baseline_record["caller_snapshots"]
                ),
                generated_roots=tuple(
                    str(path) for path in baseline_record["generated_roots"]
                ),
                generated_digest=Sha256Digest.parse(
                    str(baseline_record["generated_digest"])
                ),
                generated_root_digests=tuple(
                    (str(path), Sha256Digest.parse(str(digest)))
                    for path, digest in baseline_record["generated_root_digests"]
                ),
                sensitive_paths=tuple(
                    str(path) for path in baseline_record["sensitive_paths"]
                ),
            )
            ownership = TaskOwnership(
                root=root,
                paths=tuple(str(path) for path in ownership_record["paths"]),
            )
            candidate = CandidateManifest(
                version=str(candidate_record["version"]),
                entries=tuple(
                    CandidateEntry(
                        operation=CandidateOperation(str(entry["operation"])),
                        path=str(entry["path"]),
                        old_path=(
                            str(entry["old_path"])
                            if entry["old_path"] is not None
                            else None
                        ),
                        baseline_mode=(
                            str(entry["baseline_mode"])
                            if entry["baseline_mode"] is not None
                            else None
                        ),
                        candidate_mode=(
                            str(entry["candidate_mode"])
                            if entry["candidate_mode"] is not None
                            else None
                        ),
                        baseline_digest=(
                            str(entry["baseline_digest"])
                            if entry["baseline_digest"] is not None
                            else None
                        ),
                        candidate_digest=(
                            str(entry["candidate_digest"])
                            if entry["candidate_digest"] is not None
                            else None
                        ),
                    )
                    for entry in candidate_record["entries"]
                ),
                fingerprint=Sha256Digest.parse(str(candidate_record["fingerprint"])),
            )
            receipt = cls._parse_generated_receipt(context.get("generated_receipt"))
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "persisted recovery context is malformed"
            ) from exc
        if candidate.version != CANDIDATE_MANIFEST_VERSION:
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "candidate manifest version is unsupported"
            )
        expected_fingerprint = canonical_sha256(
            {
                "version": candidate.version,
                "entries": [entry.to_record() for entry in candidate.entries],
            }
        )
        if expected_fingerprint != candidate.fingerprint:
            raise WorkspaceSafetyError(
                "commit_intent_invalid", "candidate recovery fingerprint is invalid"
            )
        return baseline, ownership, candidate, receipt

    @staticmethod
    def _parse_generated_receipt(
        value: Any,
    ) -> GeneratedWriteReceipt | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise TypeError
        approval_record = value["approval"]
        if not isinstance(approval_record, Mapping):
            raise TypeError
        approval = GeneratedWriteApproval(
            root=Path(str(approval_record["root"])),
            declared_roots=tuple(
                str(path) for path in approval_record["declared_roots"]
            ),
            approved_roots=tuple(
                str(path) for path in approval_record["approved_roots"]
            ),
            before_digests=tuple(
                (str(path), Sha256Digest.parse(str(digest)))
                for path, digest in approval_record["before_digests"]
            ),
            operation_reference=str(approval_record["operation_reference"]),
        )
        return GeneratedWriteReceipt(
            approval=approval,
            after_digests=tuple(
                (str(path), Sha256Digest.parse(str(digest)))
                for path, digest in value["after_digests"]
            ),
        )

    @staticmethod
    def _current_generated_digest(
        baseline: WorkspaceBaseline,
    ) -> Sha256Digest:
        return WorkspaceInspector._generated_digest(
            baseline.root, baseline.generated_roots
        )

    @classmethod
    def _verify_repository_identity(cls, intent: CommitIntent) -> None:
        observation = WorkspaceInspector._observe_repository(intent.root)
        if observation.repository_id != intent.repository_id:
            raise WorkspaceSafetyError(
                "repository_identity_drift", "Git repository identity changed"
            )
        if observation.branch != intent.branch:
            raise WorkspaceSafetyError("branch_drift", "Git branch changed")

    @classmethod
    def _staged_files(cls, root: Path, base_head: str) -> tuple[str, ...]:
        return WorkspaceInspector._nul_paths(
            cls._git(
                root,
                "diff",
                "--cached",
                "--name-only",
                "-z",
                "--no-renames",
                base_head,
            )
        )

    @classmethod
    def _commit_files(cls, root: Path, base: str, commit: str) -> tuple[str, ...]:
        return WorkspaceInspector._nul_paths(
            cls._git(
                root,
                "diff-tree",
                "--no-commit-id",
                "--name-only",
                "-z",
                "-r",
                "--no-renames",
                base,
                commit,
            )
        )

    @staticmethod
    def _git(
        root: Path,
        *arguments: str,
        environment: Mapping[str, str] | None = None,
        input_bytes: bytes | None = None,
    ) -> bytes:
        result = WorkspaceInspector._run_git(
            root,
            *arguments,
            environment=environment,
            input_bytes=input_bytes,
        )
        if result.returncode != 0:
            WorkspaceInspector._raise_git_error(result)
        return result.stdout


class WorkspaceInspector:
    @classmethod
    def admit(
        cls,
        root: Path,
        *,
        generated_roots: Iterable[str] = (),
        sensitive_paths: Iterable[str] = (),
    ) -> WorkspaceBaseline:
        requested_root = Path(root).absolute()
        if not requested_root.is_dir():
            raise WorkspaceSafetyError(
                "workspace_not_found",
                "target workspace must be an existing directory",
                {"root": os.fspath(requested_root)},
            )

        top_level = cls._git(requested_root, "rev-parse", "--show-toplevel")
        canonical_root = requested_root.resolve()
        try:
            git_root = Path(cls._decode_text(top_level).strip()).resolve(strict=True)
        except (OSError, UnicodeDecodeError) as exc:
            raise WorkspaceSafetyError(
                "workspace_invalid",
                "Git returned an invalid worktree root",
            ) from exc
        if git_root != canonical_root:
            raise WorkspaceSafetyError(
                "workspace_root_mismatch",
                "target workspace must be the exact Git worktree root",
                {
                    "requested_root": os.fspath(canonical_root),
                    "git_root": os.fspath(git_root),
                },
            )

        normalized_generated = cls._normalize_declared_paths(generated_roots)
        normalized_sensitive = cls._normalize_declared_paths(sensitive_paths)
        for generated_root in normalized_generated:
            cls._validate_generated_root(git_root, generated_root)
        repository = cls._observe_repository(git_root)
        dirty = cls._observe_dirty(git_root, normalized_generated)
        caller_snapshots = cls._caller_snapshots(git_root, dirty)
        return WorkspaceBaseline(
            root=git_root,
            repository_id=repository.repository_id,
            root_device=repository.root_device,
            root_inode=repository.root_inode,
            head=repository.head,
            branch=repository.branch,
            index_digest=Sha256Digest.from_bytes(
                cls._git(git_root, "ls-files", "--stage", "-z")
            ),
            staged=dirty.staged,
            unstaged=dirty.unstaged,
            untracked=dirty.untracked,
            ignored=dirty.ignored,
            caller_snapshots=caller_snapshots,
            generated_roots=normalized_generated,
            generated_digest=cls._generated_digest(git_root, normalized_generated),
            generated_root_digests=tuple(
                (
                    generated_root,
                    cls._generated_digest(git_root, (generated_root,)),
                )
                for generated_root in normalized_generated
            ),
            sensitive_paths=normalized_sensitive,
        )

    @classmethod
    def claim(
        cls,
        baseline: WorkspaceBaseline,
        paths: Iterable[str],
    ) -> TaskOwnership:
        normalized = tuple(
            sorted(
                {cls._normalize_path(path) for path in paths},
                key=lambda value: value.encode("utf-8"),
            )
        )
        if not normalized:
            raise WorkspaceSafetyError(
                "task_ownership_invalid",
                "task ownership must contain at least one exact path",
            )

        caller_owned = set(baseline.staged)
        caller_owned.update(baseline.unstaged)
        caller_owned.update(baseline.untracked)
        caller_owned.update(baseline.ignored)
        for path in normalized:
            if path in caller_owned:
                raise WorkspaceSafetyError(
                    "task_ownership_conflict",
                    "task ownership overlaps a caller-owned baseline path",
                    {"path": path},
                )
            cls._validate_owned_path(
                baseline.root, path, sensitive_paths=baseline.sensitive_paths
            )
        cls._reject_case_collisions(baseline.root, normalized)
        return TaskOwnership(root=baseline.root, paths=normalized)

    @classmethod
    def prepare_expansion(
        cls,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        additions: Iterable[str],
        *,
        approval_reference: str,
    ) -> OwnershipExpansionApproval:
        if ownership.root != baseline.root:
            raise WorkspaceSafetyError(
                "task_ownership_invalid",
                "task ownership belongs to a different workspace baseline",
            )
        if not isinstance(approval_reference, str) or not approval_reference:
            raise WorkspaceSafetyError(
                "ownership_expansion_requires_approval",
                "ownership expansion requires a durable approval reference",
            )
        additions = cls.claim(baseline, additions).paths
        if not additions:
            raise WorkspaceSafetyError(
                "task_ownership_invalid", "ownership expansion cannot be empty"
            )
        if set(additions) & set(ownership.paths):
            raise WorkspaceSafetyError(
                "task_ownership_invalid", "ownership additions must be new exact paths"
            )
        prewrite_states: list[tuple[str, tuple[str, str] | None]] = []
        for path in additions:
            head_state = CandidateManifest._head_state(baseline, path)
            worktree_state = CandidateManifest._worktree_state(baseline.root, path)
            if worktree_state != head_state:
                raise WorkspaceSafetyError(
                    "ownership_expansion_after_write",
                    "ownership expansion must be approved before any path write",
                    {"path": path},
                )
            prewrite_states.append((path, worktree_state))
        cls.claim(baseline, (*ownership.paths, *additions))
        return OwnershipExpansionApproval(
            root=baseline.root,
            previous_paths=ownership.paths,
            additions=additions,
            prewrite_states=tuple(prewrite_states),
            approval_reference=approval_reference,
        )

    @classmethod
    def expand(
        cls,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership,
        approval: OwnershipExpansionApproval,
    ) -> TaskOwnership:
        if approval.root != baseline.root or approval.previous_paths != ownership.paths:
            raise WorkspaceSafetyError(
                "task_ownership_invalid",
                "ownership approval belongs to a different frozen snapshot",
            )
        for path, expected_state in approval.prewrite_states:
            if CandidateManifest._worktree_state(baseline.root, path) != expected_state:
                raise WorkspaceSafetyError(
                    "ownership_expansion_after_write",
                    "approved ownership path changed before snapshot expansion",
                    {"path": path},
                )
        return cls.claim(baseline, (*ownership.paths, *approval.additions))

    @classmethod
    def approve_generated_write(
        cls,
        baseline: WorkspaceBaseline,
        roots: Iterable[str],
        *,
        operation_reference: str,
    ) -> GeneratedWriteApproval:
        approved_roots = cls._normalize_declared_paths(roots)
        if (
            not approved_roots
            or not set(approved_roots).issubset(baseline.generated_roots)
            or not isinstance(operation_reference, str)
            or not operation_reference
        ):
            raise WorkspaceSafetyError(
                "generated_write_not_approved",
                "generated writes require declared roots and a durable operation reference",
            )
        current = tuple(
            (
                generated_root,
                cls._generated_digest(baseline.root, (generated_root,)),
            )
            for generated_root in baseline.generated_roots
        )
        if current != baseline.generated_root_digests:
            raise WorkspaceSafetyError(
                "generated_output_drift",
                "generated roots changed before operation approval",
            )
        return GeneratedWriteApproval(
            root=baseline.root,
            declared_roots=baseline.generated_roots,
            approved_roots=approved_roots,
            before_digests=current,
            operation_reference=operation_reference,
        )

    @classmethod
    def complete_generated_write(
        cls, approval: GeneratedWriteApproval
    ) -> GeneratedWriteReceipt:
        after = tuple(
            (
                generated_root,
                cls._generated_digest(approval.root, (generated_root,)),
            )
            for generated_root in approval.declared_roots
        )
        before = dict(approval.before_digests)
        after_map = dict(after)
        for generated_root in set(approval.declared_roots) - set(
            approval.approved_roots
        ):
            if after_map[generated_root] != before[generated_root]:
                raise WorkspaceSafetyError(
                    "generated_output_drift",
                    "generated output changed outside approved operation roots",
                    {"path": generated_root},
                )
        return GeneratedWriteReceipt(approval=approval, after_digests=after)

    @classmethod
    def verify(
        cls,
        baseline: WorkspaceBaseline,
        ownership: TaskOwnership | None,
        candidate: CandidateManifest | None,
        *,
        allowed_index_tree: str | None = None,
        generated_receipt: GeneratedWriteReceipt | None = None,
    ) -> None:
        if (ownership is None) != (candidate is None):
            raise WorkspaceSafetyError(
                "candidate_context_invalid",
                "workspace verification requires both ownership and candidate or neither",
            )
        observation = cls._observe_repository(baseline.root)
        if (
            baseline.root.resolve() != baseline.root
            or observation.root_device != baseline.root_device
            or observation.root_inode != baseline.root_inode
        ):
            raise WorkspaceSafetyError(
                "workspace_identity_drift", "target worktree identity changed"
            )
        if observation.repository_id != baseline.repository_id:
            raise WorkspaceSafetyError(
                "repository_identity_drift", "Git repository identity changed"
            )

        if observation.head != baseline.head:
            raise WorkspaceSafetyError(
                "head_drift",
                "Git HEAD changed after workspace admission",
                {"expected": baseline.head, "actual": observation.head},
            )
        if observation.branch != baseline.branch:
            raise WorkspaceSafetyError(
                "branch_drift",
                "Git branch changed after workspace admission",
                {"expected": baseline.branch, "actual": observation.branch},
            )
        index_digest = Sha256Digest.from_bytes(
            cls._git(baseline.root, "ls-files", "--stage", "-z")
        )
        if index_digest != baseline.index_digest:
            index_tree = cls._decode_text(cls._git(baseline.root, "write-tree")).strip()
            if allowed_index_tree is None or index_tree != allowed_index_tree:
                raise WorkspaceSafetyError(
                    "index_drift", "Git index changed after workspace admission"
                )

        dirty = cls._observe_dirty(baseline.root, baseline.generated_roots)
        owned = set(ownership.paths) if ownership is not None else set()
        observed_caller_paths = (
            tuple(path for path in dirty.staged if path not in owned),
            tuple(path for path in dirty.unstaged if path not in owned),
            tuple(path for path in dirty.untracked if path not in owned),
            tuple(path for path in dirty.ignored if path not in owned),
        )
        expected_caller_paths = (
            baseline.staged,
            baseline.unstaged,
            baseline.untracked,
            baseline.ignored,
        )
        if observed_caller_paths != expected_caller_paths:
            raise WorkspaceSafetyError(
                "external_workspace_drift",
                "caller-owned workspace paths changed after admission",
            )
        observed_snapshots = cls._caller_snapshots(
            baseline.root,
            DirtyObservation(
                baseline.staged,
                baseline.unstaged,
                baseline.untracked,
                baseline.ignored,
            ),
        )
        if observed_snapshots != baseline.caller_snapshots:
            raise WorkspaceSafetyError(
                "external_workspace_drift",
                "caller-owned workspace bytes or modes changed after admission",
            )
        expected_generated = baseline.generated_root_digests
        if generated_receipt is not None:
            approval = generated_receipt.approval
            if (
                approval.root != baseline.root
                or approval.declared_roots != baseline.generated_roots
                or approval.before_digests != baseline.generated_root_digests
            ):
                raise WorkspaceSafetyError(
                    "generated_write_not_approved",
                    "generated write receipt belongs to a different frozen baseline",
                )
            expected_generated = generated_receipt.after_digests
        observed_generated = tuple(
            (
                generated_root,
                cls._generated_digest(baseline.root, (generated_root,)),
            )
            for generated_root in baseline.generated_roots
        )
        if observed_generated != expected_generated:
            raise WorkspaceSafetyError(
                "generated_output_drift",
                "declared generated output changed outside an approved operation",
            )

        if ownership is None or candidate is None:
            return

        renames = tuple(
            (entry.old_path, entry.path)
            for entry in candidate.entries
            if entry.operation == "rename" and entry.old_path is not None
        )
        observed = CandidateManifest.capture(baseline, ownership, renames=renames)
        if observed.fingerprint != candidate.fingerprint:
            raise WorkspaceSafetyError(
                "candidate_drift",
                "task-owned candidate no longer matches its approved fingerprint",
                {
                    "expected": str(candidate.fingerprint),
                    "actual": str(observed.fingerprint),
                },
            )

    @classmethod
    def _observe_repository(cls, root: Path) -> RepositoryObservation:
        try:
            root_metadata = root.stat()
        except OSError as exc:
            raise WorkspaceSafetyError(
                "workspace_identity_drift", "target worktree is not available"
            ) from exc
        common_dir_value = cls._decode_text(
            cls._git(root, "rev-parse", "--git-common-dir")
        ).strip()
        common_dir = Path(common_dir_value)
        if not common_dir.is_absolute():
            common_dir = root / common_dir
        branch_result = cls._run_git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
        if branch_result.returncode not in (0, 1):
            cls._raise_git_error(branch_result)
        return RepositoryObservation(
            repository_id=common_dir.resolve(strict=True),
            head=cls._decode_text(cls._git(root, "rev-parse", "HEAD")).strip(),
            branch=(
                cls._decode_text(branch_result.stdout).strip()
                if branch_result.returncode == 0
                else None
            ),
            root_device=root_metadata.st_dev,
            root_inode=root_metadata.st_ino,
        )

    @classmethod
    def _observe_dirty(
        cls, root: Path, generated_roots: tuple[str, ...] = ()
    ) -> DirtyObservation:
        def outside_generated(paths: tuple[str, ...]) -> tuple[str, ...]:
            return tuple(
                path
                for path in paths
                if not any(
                    path == generated_root or path.startswith(f"{generated_root}/")
                    for generated_root in generated_roots
                )
            )

        return DirtyObservation(
            staged=cls._name_status_paths(
                cls._git(
                    root,
                    "diff",
                    "--cached",
                    "--name-status",
                    "-z",
                    "--no-renames",
                )
            ),
            unstaged=cls._name_status_paths(
                cls._git(
                    root,
                    "diff",
                    "--name-status",
                    "-z",
                    "--no-renames",
                )
            ),
            untracked=outside_generated(
                cls._nul_paths(
                    cls._git(
                        root,
                        "ls-files",
                        "--others",
                        "--exclude-standard",
                        "-z",
                    )
                )
            ),
            ignored=outside_generated(
                cls._nul_paths(
                    cls._git(
                        root,
                        "ls-files",
                        "--others",
                        "--ignored",
                        "--exclude-standard",
                        "-z",
                    )
                )
            ),
        )

    @classmethod
    def _caller_snapshots(
        cls, root: Path, dirty: DirtyObservation
    ) -> tuple[WorkspacePathSnapshot, ...]:
        return tuple(
            [cls._snapshot_index_path(root, "staged", path) for path in dirty.staged]
            + [
                cls._snapshot_worktree_path(root, "unstaged", path)
                for path in dirty.unstaged
            ]
            + [
                cls._snapshot_worktree_path(root, "untracked", path)
                for path in dirty.untracked
            ]
            + [
                cls._snapshot_worktree_path(root, "ignored", path)
                for path in dirty.ignored
            ]
        )

    @classmethod
    def _normalize_declared_paths(cls, values: Iterable[str]) -> tuple[str, ...]:
        normalized = {cls._normalize_path(value) for value in values}
        return tuple(sorted(normalized, key=lambda value: value.encode("utf-8")))

    @staticmethod
    def _validate_generated_root(root: Path, relative: str) -> None:
        current = root
        for component in PurePosixPath(relative).parts:
            current = current / component
            if current.is_symlink():
                raise WorkspaceSafetyError(
                    "generated_path_escape",
                    "generated root cannot traverse a symbolic link",
                    {"path": relative},
                )
            if current.exists() and not current.is_dir():
                raise WorkspaceSafetyError(
                    "generated_path_invalid",
                    "generated root must be a directory or an absent directory path",
                    {"path": relative},
                )
        try:
            current.resolve(strict=False).relative_to(root)
        except (OSError, ValueError) as exc:
            raise WorkspaceSafetyError(
                "generated_path_escape",
                "generated root resolves outside the target worktree",
                {"path": relative},
            ) from exc

    @classmethod
    def _snapshot_index_path(
        cls, root: Path, category: str, path: str
    ) -> WorkspacePathSnapshot:
        value = cls._git(root, "ls-files", "--stage", "-z", "--", path)
        records = [record for record in value.split(b"\0") if record]
        if not records:
            return WorkspacePathSnapshot(category, path, None, None)
        if len(records) != 1:
            raise WorkspaceSafetyError(
                "workspace_inspection_failed",
                "caller-owned index path has ambiguous stages",
                {"path": path},
            )
        try:
            metadata, returned_path = records[0].split(b"\t", 1)
            mode, object_id, stage = metadata.split(b" ", 2)
        except ValueError as exc:
            raise WorkspaceSafetyError(
                "workspace_inspection_failed", "Git returned malformed index data"
            ) from exc
        if cls._decode_path(returned_path) != path or stage != b"0":
            raise WorkspaceSafetyError(
                "workspace_inspection_failed",
                "caller-owned index path did not resolve exactly",
                {"path": path},
            )
        content = cls._git(root, "cat-file", "blob", object_id.decode("ascii"))
        return WorkspacePathSnapshot(
            category,
            path,
            mode.decode("ascii"),
            str(Sha256Digest.from_bytes(content)),
        )

    @staticmethod
    def _snapshot_worktree_path(
        root: Path, category: str, path: str
    ) -> WorkspacePathSnapshot:
        state = CandidateManifest._worktree_state(root, path)
        return WorkspacePathSnapshot(
            category,
            path,
            state[0] if state is not None else None,
            state[1] if state is not None else None,
        )

    @classmethod
    def _generated_digest(
        cls, root: Path, generated_roots: tuple[str, ...]
    ) -> Sha256Digest:
        entries: list[dict[str, str | None]] = []
        for relative in generated_roots:
            cls._validate_generated_root(root, relative)
            generated_root = root.joinpath(*PurePosixPath(relative).parts)
            cls._append_generated_entries(
                generated_root,
                generated_root,
                relative,
                entries,
            )
        entries.sort(key=lambda entry: str(entry["path"]).encode("utf-8"))
        return canonical_sha256(
            {"version": "herdr-flow.generated-manifest@1", "entries": entries}
        )

    @classmethod
    def _append_generated_entries(
        cls,
        boundary: Path,
        path: Path,
        relative: str,
        entries: list[dict[str, str | None]],
    ) -> None:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            entries.append({"path": relative, "mode": None, "digest": None})
            return
        if stat.S_ISLNK(metadata.st_mode):
            try:
                path.resolve(strict=False).relative_to(boundary.resolve(strict=False))
            except (OSError, ValueError) as exc:
                raise WorkspaceSafetyError(
                    "generated_path_escape",
                    "generated output symlink resolves outside its declared root",
                    {"path": relative},
                ) from exc
            content = os.readlink(os.fsencode(path))
            entries.append(
                {
                    "path": relative,
                    "mode": "120000",
                    "digest": str(Sha256Digest.from_bytes(content)),
                }
            )
            return
        if stat.S_ISREG(metadata.st_mode):
            entries.append(
                {
                    "path": relative,
                    "mode": "100755" if metadata.st_mode & 0o111 else "100644",
                    "digest": str(Sha256Digest.from_bytes(path.read_bytes())),
                }
            )
            return
        if not stat.S_ISDIR(metadata.st_mode):
            raise WorkspaceSafetyError(
                "generated_path_invalid",
                "generated roots may contain only directories, files, and symlinks",
                {"path": relative},
            )
        entries.append({"path": relative, "mode": "040000", "digest": None})
        for child in sorted(path.iterdir(), key=lambda item: os.fsencode(item.name)):
            child_relative = f"{relative}/{child.name}"
            cls._append_generated_entries(boundary, child, child_relative, entries)

    @staticmethod
    def _normalize_path(value: str) -> str:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise WorkspaceSafetyError(
                "task_path_invalid", "task-owned paths must be non-empty UTF-8 text"
            )
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise WorkspaceSafetyError(
                "task_path_invalid", "task-owned paths must be valid UTF-8 text"
            ) from exc
        if "\\" in value:
            raise WorkspaceSafetyError(
                "task_path_invalid", "task-owned paths must use repository separators"
            )
        path = PurePosixPath(value)
        if (
            path.is_absolute()
            or value != path.as_posix()
            or any(part in ("", ".", "..") for part in path.parts)
        ):
            raise WorkspaceSafetyError(
                "task_path_invalid",
                "task-owned paths must be canonical repository-relative paths",
                {"path": value},
            )
        return value

    @classmethod
    def _validate_owned_path(
        cls,
        root: Path,
        relative: str,
        *,
        sensitive_paths: tuple[str, ...],
    ) -> None:
        parts = PurePosixPath(relative).parts
        lowered = tuple(part.casefold() for part in parts)
        protected_names = {
            ".env",
            ".gitattributes",
            ".gitmodules",
            "agents.md",
            "skill.md",
            "providers.local.yaml",
        }
        protected_components = {
            ".agents",
            ".codex",
            ".git",
            ".gnupg",
            ".herdr",
            ".herdr-flow",
            ".mcp",
            ".ssh",
            ".trae",
        }
        declared_sensitive = any(
            relative == protected or relative.startswith(f"{protected}/")
            for protected in sensitive_paths
        )
        if (
            any(component in protected_components for component in lowered)
            or parts[-1].casefold() in protected_names
            or parts[-1].casefold().startswith(".env.")
            or declared_sensitive
        ):
            raise WorkspaceSafetyError(
                "sensitive_path_forbidden",
                "task ownership cannot include protected control paths",
                {"path": relative},
            )

        candidate = root.joinpath(*parts)
        if candidate.exists() and candidate.is_dir() and not candidate.is_symlink():
            raise WorkspaceSafetyError(
                "task_path_invalid",
                "task ownership must identify a file path, not a directory",
                {"path": relative},
            )
        current = root
        for component in parts[:-1]:
            current = current / component
            if current.exists() and not current.is_dir():
                raise WorkspaceSafetyError(
                    "task_path_collision",
                    "task-owned path has a non-directory ancestor",
                    {"path": relative, "ancestor": os.fspath(current)},
                )
        try:
            parent = candidate.parent.resolve(strict=False)
            parent.relative_to(root)
        except (OSError, ValueError) as exc:
            raise WorkspaceSafetyError(
                "task_path_escape",
                "task-owned path traverses outside the target worktree",
                {"path": relative},
            ) from exc

    @staticmethod
    def _reject_case_collisions(root: Path, paths: tuple[str, ...]) -> None:
        claimed: dict[str, str] = {}
        for path in paths:
            folded = path.casefold()
            previous = claimed.get(folded)
            if previous is not None and previous != path:
                raise WorkspaceSafetyError(
                    "task_path_case_collision",
                    "task-owned paths collide under case folding",
                    {"path": path, "other_path": previous},
                )
            claimed[folded] = path

        for path in paths:
            current = root
            consumed: list[str] = []
            for component in PurePosixPath(path).parts:
                if not current.is_dir():
                    break
                matches = [
                    entry.name
                    for entry in current.iterdir()
                    if entry.name.casefold() == component.casefold()
                ]
                if matches and component not in matches:
                    other = "/".join((*consumed, matches[0]))
                    raise WorkspaceSafetyError(
                        "task_path_case_collision",
                        "task-owned path collides with an existing path under case folding",
                        {"path": path, "other_path": other},
                    )
                current = current / component
                consumed.append(component)

    @classmethod
    def _name_status_paths(cls, value: bytes) -> tuple[str, ...]:
        fields = value.split(b"\0")
        if fields and fields[-1] == b"":
            fields.pop()
        if len(fields) % 2:
            raise WorkspaceSafetyError(
                "workspace_inspection_failed", "Git returned malformed name-status data"
            )
        paths = [
            cls._decode_path(fields[index + 1]) for index in range(0, len(fields), 2)
        ]
        return tuple(sorted(paths, key=lambda path: path.encode("utf-8")))

    @classmethod
    def _nul_paths(cls, value: bytes) -> tuple[str, ...]:
        fields = value.split(b"\0")
        if fields and fields[-1] == b"":
            fields.pop()
        paths = [cls._decode_path(field) for field in fields]
        return tuple(sorted(paths, key=lambda path: path.encode("utf-8")))

    @staticmethod
    def _decode_path(value: bytes) -> str:
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceSafetyError(
                "workspace_path_invalid", "Git paths must be valid UTF-8"
            ) from exc

    @staticmethod
    def _decode_text(value: bytes) -> str:
        return value.decode("utf-8")

    @classmethod
    def _git(cls, root: Path, *arguments: str) -> bytes:
        result = cls._run_git(root, *arguments)
        if result.returncode != 0:
            cls._raise_git_error(result)
        return result.stdout

    @staticmethod
    def _run_git(
        root: Path,
        *arguments: str,
        environment: Mapping[str, str] | None = None,
        input_bytes: bytes | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            process_environment = os.environ.copy()
            process_environment["GIT_LITERAL_PATHSPECS"] = "1"
            process_environment["GIT_OPTIONAL_LOCKS"] = "0"
            process_environment.update(environment or {})
            return subprocess.run(
                ["git", *arguments],
                cwd=root,
                env=process_environment,
                input=input_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError as exc:
            raise WorkspaceSafetyError(
                "workspace_inspection_failed", "unable to execute Git inspection"
            ) from exc

    @staticmethod
    def _raise_git_error(result: subprocess.CompletedProcess[bytes]) -> None:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise WorkspaceSafetyError(
            "workspace_inspection_failed",
            message or "Git workspace inspection failed",
            {"returncode": result.returncode},
        )
