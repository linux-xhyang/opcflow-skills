from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Callable, Mapping
from types import MappingProxyType

from .canonical import JsonValue, canonical_json_bytes
from .digests import Sha256Digest, canonical_sha256
from .identities import OperationId
from .shared_contracts import InputSet

STATE_FORMAT = "herdr-flow.run-state@1"
REQUEST_FORMAT = "herdr-flow.run-request@1"
RUN_CONTEXT_FORMAT = "herdr-flow.run-context@1"
JOURNAL_FORMAT = "herdr-flow.journal@1"

_RUN_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_JOURNAL_NAME = re.compile(r"([0-9]{20})\.json\Z")
_PATH_SEGMENT = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}\Z")
_LOOP_RECORD_KEY = re.compile(r"[a-z0-9][a-z0-9_./:-]{0,255}\Z")


class RunStoreError(RuntimeError):
    """A durable Run cannot be safely created, read, or mutated."""


class RunNotFoundError(RunStoreError):
    """The requested Run directory does not exist."""


class RunBusyError(RunStoreError):
    """Another process owns the Run's machine-local mutation lock."""


class FenceViolation(RunStoreError):
    """A mutation no longer matches its state sequence or owner epoch."""


class ImmutableRecordError(RunStoreError):
    """An immutable path already contains different content."""


class RunOpenMode(Enum):
    READY = "ready"
    INSPECTION_ONLY = "inspection_only"


@dataclass(frozen=True, slots=True)
class RunProblem:
    code: str
    message: str
    path: str | None = None


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    run_id: str
    state_seq: int
    state_digest: Sha256Digest
    journal_digest: Sha256Digest
    owner_epoch: int
    phase: str
    desired_action: JsonValue
    input_set_digest: Sha256Digest
    inputs: tuple[Mapping[str, JsonValue], ...]
    attempts: Mapping[str, JsonValue]
    artifacts: Mapping[str, JsonValue]
    operations: Mapping[str, JsonValue]
    controls: Mapping[str, JsonValue]
    loop_records: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        object.__setattr__(self, "desired_action", _freeze_json(self.desired_action))
        object.__setattr__(self, "inputs", _freeze_json(list(self.inputs)))
        object.__setattr__(self, "attempts", _freeze_mapping(self.attempts))
        object.__setattr__(self, "artifacts", _freeze_mapping(self.artifacts))
        object.__setattr__(self, "operations", _freeze_mapping(self.operations))
        object.__setattr__(self, "controls", _freeze_mapping(self.controls))
        object.__setattr__(self, "loop_records", _freeze_mapping(self.loop_records))

    def _content_record(self) -> dict[str, JsonValue]:
        return {
            "schema": STATE_FORMAT,
            "run_id": self.run_id,
            "state_seq": self.state_seq,
            "journal_digest": str(self.journal_digest),
            "owner_epoch": self.owner_epoch,
            "phase": self.phase,
            "desired_action": _thaw_json(self.desired_action),
            "input_set_digest": str(self.input_set_digest),
            "inputs": _thaw_json(self.inputs),
            "attempts": _thaw_mapping(self.attempts),
            "artifacts": _thaw_mapping(self.artifacts),
            "operations": _thaw_mapping(self.operations),
            "controls": _thaw_mapping(self.controls),
            "loop_records": _thaw_mapping(self.loop_records),
        }

    def to_record(self) -> dict[str, JsonValue]:
        return {**self._content_record(), "state_digest": str(self.state_digest)}


@dataclass(frozen=True, slots=True)
class RunInspection:
    run_id: str
    mode: RunOpenMode
    snapshot: RunSnapshot | None
    problems: tuple[RunProblem, ...]
    state_cache_fresh: bool
    journal: tuple[Mapping[str, JsonValue], ...]


@dataclass(frozen=True, slots=True)
class ImmutableReference:
    path: str
    digest: Sha256Digest


@dataclass(frozen=True, slots=True)
class ControlRequestReference(ImmutableReference):
    request_id: str


@dataclass(frozen=True, slots=True)
class ExportedFile:
    path: str
    size: int
    digest: Sha256Digest


@dataclass(frozen=True, slots=True)
class RunExport:
    run_id: str
    mode: RunOpenMode
    problems: tuple[RunProblem, ...]
    files: tuple[ExportedFile, ...]


class RunStore:
    def __init__(
        self,
        root: Path,
        *,
        project_workspaces: tuple[Path, ...] = (),
        write_fault_hook: Callable[[str, Path], None] | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self._write_fault_hook = write_fault_hook
        for workspace in project_workspaces:
            resolved_workspace = Path(workspace).expanduser().resolve(strict=False)
            if (
                self.root == resolved_workspace
                or resolved_workspace in self.root.parents
            ):
                raise RunStoreError(
                    "Run state root must be outside every project workspace"
                )

    @classmethod
    def default(cls) -> "RunStore":
        state_home = Path(
            os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")
        )
        return cls(state_home / "herdr-flow" / "runs")

    def create(
        self,
        run_id: str,
        *,
        request: Mapping[str, JsonValue],
        run_context: Mapping[str, JsonValue],
    ) -> RunInspection:
        self._validate_run_id(run_id)
        run_root = self.root / run_id
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        try:
            run_root.mkdir(mode=0o700)
        except FileExistsError as error:
            raise RunStoreError(f"Run already exists: {run_id}") from error

        try:
            self._create_layout(run_root)
            request_record: dict[str, JsonValue] = {
                "schema": REQUEST_FORMAT,
                "run_id": run_id,
                "request": dict(request),
            }
            context_record: dict[str, JsonValue] = {
                "schema": RUN_CONTEXT_FORMAT,
                "state_format": STATE_FORMAT,
                "run_id": run_id,
                "context": dict(run_context),
            }
            self._write_json(run_root / "request.json", request_record, replace=False)
            self._write_json(
                run_root / "run-context.json", context_record, replace=False
            )
            request_digest = self._digest_file(run_root / "request.json")
            context_digest = self._digest_file(run_root / "run-context.json")
            input_set_digest = self._input_set_digest(request_digest, ())
            initial = self._journal_record(
                run_id=run_id,
                state_seq=1,
                previous_digest=None,
                owner_epoch=0,
                event_type="run_admitted",
                references={
                    "request.json": str(request_digest),
                    "run-context.json": str(context_digest),
                },
                data={
                    "phase": "admitted",
                    "request_digest": str(request_digest),
                    "input_set_digest": str(input_set_digest),
                },
            )
            self._write_json(
                run_root / "journal" / self._journal_filename(1),
                initial,
                replace=False,
            )
            snapshot = self._snapshot_from_records(run_id, (initial,))
            self._write_json(
                run_root / "state.json", snapshot.to_record(), replace=True
            )
        except Exception:
            # A partial directory is intentionally retained for diagnosis. It can
            # only reopen in inspection-only mode and immutable records are never
            # rolled back or overwritten.
            raise
        return self.inspect(run_id)

    def inspect(self, run_id: str) -> RunInspection:
        self._validate_run_id(run_id)
        run_root = self.root / run_id
        if not run_root.is_dir():
            raise RunNotFoundError(f"Run not found: {run_id}")

        records, problems = self._read_journal(run_root, run_id)
        snapshot: RunSnapshot | None = None
        if not problems:
            try:
                snapshot = self._snapshot_from_records(run_id, records)
            except (KeyError, TypeError, ValueError) as error:
                problems.append(RunProblem("journal_invalid", str(error), "journal"))

        state_cache_fresh = False
        if snapshot is not None:
            state_cache_fresh = self._state_cache_matches(
                run_root / "state.json", snapshot
            )
        return RunInspection(
            run_id=run_id,
            mode=(RunOpenMode.READY if not problems else RunOpenMode.INSPECTION_ONLY),
            snapshot=snapshot if not problems else None,
            problems=tuple(problems),
            state_cache_fresh=state_cache_fresh,
            journal=tuple(records),
        )

    def read_verified_record(
        self,
        run_id: str,
        reference: Mapping[str, JsonValue],
    ) -> Mapping[str, JsonValue]:
        """Read one immutable Run record after checking its indexed digest."""

        inspection = self.inspect(run_id)
        if inspection.mode is not RunOpenMode.READY or inspection.snapshot is None:
            raise RunStoreError("Run is inspection-only")
        relative = reference.get("path")
        digest_value = reference.get("digest")
        if not isinstance(relative, str) or not isinstance(digest_value, str):
            raise RunStoreError("immutable reference is malformed")
        path = self._confined_reference(self.root / run_id, relative)
        if path.is_symlink() or not path.is_file():
            raise RunStoreError("immutable reference is missing")
        try:
            digest = Sha256Digest.parse(digest_value)
        except ValueError as error:
            raise RunStoreError("immutable reference digest is malformed") from error
        if self._digest_file(path) != digest:
            raise ImmutableRecordError("immutable reference digest changed")
        try:
            return _freeze_mapping(self._read_json(path))
        except _InspectionFailure as error:
            raise RunStoreError("immutable record is malformed") from error

    def mutate(
        self,
        run_id: str,
        *,
        before_owner_acquired: Callable[[RunSnapshot], None] | None = None,
    ) -> "RunMutation":
        inspection = self.inspect(run_id)
        if inspection.mode is not RunOpenMode.READY:
            codes = ", ".join(problem.code for problem in inspection.problems)
            raise RunStoreError(f"Run is inspection-only: {codes}")
        return RunMutation(
            self,
            run_id,
            before_owner_acquired=before_owner_acquired,
        )

    def has_pending_control_requests(self, run_id: str) -> bool:
        """Report whether immutable inbox input still needs owner application."""

        inspection = self.inspect(run_id)
        if inspection.snapshot is None:
            return False
        inbox = self.root / run_id / "control" / "inbox"
        for path in inbox.iterdir():
            if not path.is_file() or path.is_symlink() or path.suffix != ".json":
                continue
            request_id = path.stem
            if _PATH_SEGMENT.fullmatch(request_id) is None:
                raise RunStoreError("control inbox contains an invalid request ID")
            if self._control_request_is_pending(
                inspection.snapshot,
                path,
                request_id,
            ):
                return True
        return False

    def _control_request_is_pending(
        self,
        snapshot: RunSnapshot,
        path: Path,
        request_id: str,
    ) -> bool:
        disposition = snapshot.controls.get(request_id)
        if disposition is None:
            return True
        if not isinstance(disposition, Mapping):
            raise RunStoreError("control disposition is malformed")
        if disposition.get("disposition") != "accepted":
            return False
        try:
            request = self._read_json(path)
        except _InspectionFailure as error:
            raise RunStoreError("accepted control request is malformed") from error
        action = request.get("action")
        if action == "cancel":
            return snapshot.desired_action != "cancel_requested"
        if action == "resolve":
            if f"resolution/{request_id}" not in snapshot.loop_records:
                return True
            payload = request.get("payload")
            return (
                isinstance(payload, Mapping)
                and payload.get("resolution_type") == "abort"
                and snapshot.desired_action != "cancel_requested"
            )
        raise RunStoreError("accepted control action is unsupported")

    def submit_control(
        self,
        run_id: str,
        *,
        request_id: str,
        action: str,
        expected_state_seq: int,
        expected_state_digest: Sha256Digest | str,
        payload: Mapping[str, JsonValue],
        caller: Mapping[str, JsonValue],
        created_at: str,
    ) -> ControlRequestReference:
        inspection = self.inspect(run_id)
        if inspection.mode is not RunOpenMode.READY:
            raise RunStoreError("inspection-only Runs cannot accept control requests")
        self._validate_segment(request_id, "control request ID")
        if action not in {"cancel", "resolve"}:
            raise RunStoreError("control action must be 'cancel' or 'resolve'")
        if type(expected_state_seq) is not int or expected_state_seq < 1:
            raise RunStoreError("expected state sequence must be positive")
        digest = (
            expected_state_digest
            if isinstance(expected_state_digest, Sha256Digest)
            else Sha256Digest.parse(expected_state_digest)
        )
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.control-request@1",
            "request_id": request_id,
            "run_id": run_id,
            "action": action,
            "expected_state_seq": expected_state_seq,
            "expected_state_digest": str(digest),
            "payload": dict(payload),
            "caller": dict(caller),
            "created_at": created_at,
        }
        relative = f"control/inbox/{request_id}.json"
        path = self.root / run_id / relative
        self._publish_immutable_json(path, record)
        return ControlRequestReference(
            path=relative, digest=self._digest_file(path), request_id=request_id
        )

    def export(self, run_id: str) -> RunExport:
        """Return verified file metadata without acquiring ownership or writing."""

        inspection = self.inspect(run_id)
        run_root = self.root / run_id
        files: list[ExportedFile] = []
        for path in sorted(run_root.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            files.append(
                ExportedFile(
                    path=path.relative_to(run_root).as_posix(),
                    size=path.stat().st_size,
                    digest=self._digest_file(path),
                )
            )
        return RunExport(
            run_id=run_id,
            mode=inspection.mode,
            problems=inspection.problems,
            files=tuple(files),
        )

    def _create_layout(self, run_root: Path) -> None:
        directories = (
            "inputs",
            "control/inbox",
            "outbox/developer",
            "journal",
            "operations",
            "stages",
            "evidence",
        )
        for relative in directories:
            path = run_root / relative
            path.mkdir(mode=0o700, parents=True)
            os.chmod(path, 0o700)
        descriptor = os.open(
            run_root / "lock", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        os.close(descriptor)

    def _read_journal(
        self, run_root: Path, run_id: str
    ) -> tuple[list[Mapping[str, JsonValue]], list[RunProblem]]:
        journal_root = run_root / "journal"
        if not journal_root.is_dir():
            return [], [
                RunProblem("journal_missing", "journal directory is missing", "journal")
            ]
        paths = sorted(
            path for path in journal_root.iterdir() if path.suffix == ".json"
        )
        if not paths:
            return [], [
                RunProblem("journal_missing", "journal has no records", "journal")
            ]

        records: list[Mapping[str, JsonValue]] = []
        problems: list[RunProblem] = []
        previous_digest: str | None = None
        previous_owner_epoch: int | None = None
        for expected_seq, path in enumerate(paths, start=1):
            match = _JOURNAL_NAME.fullmatch(path.name)
            if match is None or int(match.group(1)) != expected_seq:
                problems.append(
                    RunProblem(
                        "journal_sequence_gap",
                        f"expected journal sequence {expected_seq}",
                        str(path.relative_to(run_root)),
                    )
                )
                break
            try:
                record = self._read_json(path)
                self._validate_journal_record(
                    record,
                    run_root=run_root,
                    run_id=run_id,
                    expected_seq=expected_seq,
                    previous_digest=previous_digest,
                    previous_owner_epoch=previous_owner_epoch,
                )
            except _InspectionFailure as error:
                problems.append(
                    RunProblem(error.code, str(error), str(path.relative_to(run_root)))
                )
                break
            records.append(record)
            previous_digest = self._require_string(record, "record_digest")
            previous_owner_epoch = int(record["owner_epoch"])
        return records, problems

    def _validate_journal_record(
        self,
        record: Mapping[str, JsonValue],
        *,
        run_root: Path,
        run_id: str,
        expected_seq: int,
        previous_digest: str | None,
        previous_owner_epoch: int | None,
    ) -> None:
        if record.get("schema") != JOURNAL_FORMAT:
            raise _InspectionFailure(
                "state_format_incompatible", "unsupported journal schema"
            )
        if record.get("run_id") != run_id or record.get("state_seq") != expected_seq:
            raise _InspectionFailure("journal_invalid", "journal identity mismatch")
        if record.get("previous_digest") != previous_digest:
            raise _InspectionFailure("journal_chain_broken", "previous digest mismatch")
        digest_text = self._require_string(record, "record_digest")
        try:
            claimed = Sha256Digest.parse(digest_text)
        except ValueError as error:
            raise _InspectionFailure("journal_digest_mismatch", str(error)) from error
        digest_input = dict(record)
        del digest_input["record_digest"]
        if canonical_sha256(digest_input) != claimed:  # type: ignore[arg-type]
            raise _InspectionFailure(
                "journal_digest_mismatch", "journal record digest does not match"
            )
        if type(record.get("owner_epoch")) is not int or record["owner_epoch"] < 0:  # type: ignore[operator]
            raise _InspectionFailure("journal_invalid", "invalid owner epoch")
        if type(record.get("event_type")) is not str:
            raise _InspectionFailure("journal_invalid", "invalid event type")
        owner_epoch = int(record["owner_epoch"])
        event_type = str(record["event_type"])
        if expected_seq == 1:
            if owner_epoch != 0 or event_type != "run_admitted":
                raise _InspectionFailure(
                    "owner_epoch_invalid", "initial record must use owner epoch zero"
                )
        elif event_type == "owner_acquired":
            if previous_owner_epoch is None or owner_epoch != previous_owner_epoch + 1:
                raise _InspectionFailure(
                    "owner_epoch_invalid", "owner epoch did not increase by one"
                )
        elif owner_epoch != previous_owner_epoch:
            raise _InspectionFailure(
                "owner_epoch_invalid", "non-owner event changed owner epoch"
            )
        references = record.get("references")
        if type(references) is not dict:
            raise _InspectionFailure("journal_invalid", "invalid references")
        for relative, expected_digest in references.items():
            if type(relative) is not str or type(expected_digest) is not str:
                raise _InspectionFailure("journal_invalid", "invalid reference entry")
            path = self._confined_reference(run_root, relative)
            if not path.is_file() or path.is_symlink():
                raise _InspectionFailure(
                    "immutable_reference_missing",
                    f"immutable reference missing: {relative}",
                )
            try:
                digest = Sha256Digest.parse(expected_digest)
            except ValueError as error:
                raise _InspectionFailure("journal_invalid", str(error)) from error
            if self._digest_file(path) != digest:
                raise _InspectionFailure(
                    "immutable_digest_mismatch",
                    f"immutable reference digest mismatch: {relative}",
                )
        if expected_seq == 1:
            request = self._read_json(run_root / "request.json")
            context = self._read_json(run_root / "run-context.json")
            if (
                request.get("schema") != REQUEST_FORMAT
                or request.get("run_id") != run_id
            ):
                raise _InspectionFailure(
                    "record_malformed", "Run request envelope is invalid"
                )
            if (
                context.get("schema") != RUN_CONTEXT_FORMAT
                or context.get("run_id") != run_id
            ):
                raise _InspectionFailure(
                    "record_malformed", "Run context envelope is invalid"
                )
            if context.get("state_format") != STATE_FORMAT:
                raise _InspectionFailure(
                    "state_format_incompatible",
                    f"unsupported Run state format: {context.get('state_format')}",
                )

    def _snapshot_from_records(
        self,
        run_id: str,
        records: tuple[Mapping[str, JsonValue], ...] | list[Mapping[str, JsonValue]],
    ) -> RunSnapshot:
        if not records:
            raise ValueError("journal has no replayable record")
        phase = "admitted"
        desired_action: JsonValue = None
        owner_epoch = 0
        request_digest: Sha256Digest | None = None
        input_set_digest: Sha256Digest | None = None
        inputs: list[dict[str, JsonValue]] = []
        attempts: dict[str, JsonValue] = {}
        artifacts: dict[str, JsonValue] = {}
        operations: dict[str, JsonValue] = {}
        controls: dict[str, JsonValue] = {}
        loop_records: dict[str, JsonValue] = {}
        for record in records:
            owner_epoch = int(record["owner_epoch"])  # validated before replay
            data = record.get("data")
            if type(data) is not dict:
                raise ValueError("journal data must be an object")
            if "phase" in data:
                if type(data["phase"]) is not str:
                    raise ValueError("phase must be a string")
                phase = data["phase"]
            event_type = record["event_type"]
            if event_type == "run_admitted":
                request_digest = Sha256Digest.parse(
                    self._require_string(data, "request_digest")
                )
                input_set_digest = Sha256Digest.parse(
                    self._require_string(data, "input_set_digest")
                )
                if input_set_digest != self._input_set_digest(request_digest, ()):
                    raise ValueError("initial Input Set digest does not match request")
            elif event_type == "cancel_requested":
                action = data.get("desired_action")
                if action != "cancel_requested":
                    raise ValueError("cancel request desired action is invalid")
                if desired_action not in {None, action}:
                    raise ValueError("Run has conflicting desired actions")
                desired_action = action
            elif event_type == "input_supplement_accepted":
                if request_digest is None:
                    raise ValueError("input supplement precedes Run admission")
                entry = {
                    "supplement_id": self._require_string(data, "supplement_id"),
                    "path": self._require_string(data, "supplement_reference"),
                    "digest": self._require_string(data, "supplement_digest"),
                }
                sequence = data.get("input_sequence")
                if type(sequence) is not int or sequence != len(inputs) + 1:
                    raise ValueError("input supplement sequence is invalid")
                inputs.append(entry)
                claimed_input_set = Sha256Digest.parse(
                    self._require_string(data, "input_set_digest")
                )
                if claimed_input_set != self._input_set_digest(
                    request_digest, tuple(inputs)
                ):
                    raise ValueError("effective Input Set digest does not match")
                input_set_digest = claimed_input_set
            elif event_type == "attempt_planned":
                attempt_key = data.get("attempt_key")
                reference = data.get("attempt_reference")
                digest = data.get("attempt_digest")
                if not all(
                    type(value) is str for value in (attempt_key, reference, digest)
                ):
                    raise ValueError("Attempt admission record is incomplete")
                attempts[str(attempt_key)] = {
                    "path": str(reference),
                    "digest": str(digest),
                }
            elif event_type == "artifact_accepted":
                key = data.get("artifact_key")
                reference = data.get("artifact_reference")
                digest = data.get("artifact_digest")
                if not all(type(value) is str for value in (key, reference, digest)):
                    raise ValueError("artifact acceptance record is incomplete")
                artifacts[str(key)] = {
                    "path": str(reference),
                    "digest": str(digest),
                }
            elif event_type == "operation_prepared":
                operation_id = data.get("operation_id")
                reference = data.get("intent_reference")
                digest = data.get("intent_digest")
                if not all(
                    type(value) is str for value in (operation_id, reference, digest)
                ):
                    raise ValueError("prepared operation record is incomplete")
                operations[str(operation_id)] = {
                    "status": "prepared",
                    "intent": {"path": str(reference), "digest": str(digest)},
                    "observations": [],
                    "receipt": None,
                }
            elif event_type == "operation_observed":
                operation_id = data.get("operation_id")
                reference = data.get("observation_reference")
                digest = data.get("observation_digest")
                if type(operation_id) is not str or operation_id not in operations:
                    raise ValueError("observation has no prepared operation")
                if type(reference) is not str or type(digest) is not str:
                    raise ValueError("operation observation is incomplete")
                observations = operations[operation_id]["observations"]
                if type(observations) is not list:
                    raise ValueError("operation observations are invalid")
                observations.append({"path": reference, "digest": digest})
            elif event_type == "operation_receipted":
                operation_id = data.get("operation_id")
                outcome = data.get("outcome")
                reference = data.get("receipt_reference")
                digest = data.get("receipt_digest")
                if type(operation_id) is not str or operation_id not in operations:
                    raise ValueError("receipt has no prepared operation")
                if not all(
                    type(value) is str for value in (outcome, reference, digest)
                ):
                    raise ValueError("operation receipt is incomplete")
                operations[operation_id]["status"] = str(outcome)
                operations[operation_id]["receipt"] = {
                    "path": str(reference),
                    "digest": str(digest),
                }
            elif event_type == "control_disposition":
                request_id = data.get("request_id")
                disposition = data.get("disposition")
                reason = data.get("reason")
                if type(request_id) is not str or type(disposition) is not str:
                    raise ValueError("control disposition is incomplete")
                control: dict[str, JsonValue] = {"disposition": disposition}
                if reason is not None:
                    if type(reason) is not str:
                        raise ValueError("control disposition reason is invalid")
                    control["reason"] = reason
                controls[request_id] = control
            elif event_type == "bug_loop_recorded":
                record_key = data.get("record_key")
                reference = data.get("record_reference")
                digest = data.get("record_digest")
                if not all(
                    type(value) is str for value in (record_key, reference, digest)
                ):
                    raise ValueError("Bug-loop record is incomplete")
                existing = loop_records.get(str(record_key))
                accepted = {"path": str(reference), "digest": str(digest)}
                if existing is not None and existing != accepted:
                    raise ValueError("Bug-loop record identity was replaced")
                loop_records[str(record_key)] = accepted
        last = records[-1]
        if input_set_digest is None:
            raise ValueError("journal has no effective Input Set identity")
        content: dict[str, JsonValue] = {
            "schema": STATE_FORMAT,
            "run_id": run_id,
            "state_seq": int(last["state_seq"]),
            "journal_digest": self._require_string(last, "record_digest"),
            "owner_epoch": owner_epoch,
            "phase": phase,
            "desired_action": desired_action,
            "input_set_digest": str(input_set_digest),
            "inputs": inputs,
            "attempts": attempts,
            "artifacts": artifacts,
            "operations": operations,
            "controls": controls,
            "loop_records": loop_records,
        }
        state_digest = canonical_sha256(content)
        return RunSnapshot(
            run_id=run_id,
            state_seq=int(last["state_seq"]),
            state_digest=state_digest,
            journal_digest=Sha256Digest.parse(
                self._require_string(last, "record_digest")
            ),
            owner_epoch=owner_epoch,
            phase=phase,
            desired_action=desired_action,
            input_set_digest=input_set_digest,
            inputs=tuple(inputs),
            attempts=attempts,
            artifacts=artifacts,
            operations=operations,
            controls=controls,
            loop_records=loop_records,
        )

    def _journal_record(
        self,
        *,
        run_id: str,
        state_seq: int,
        previous_digest: Sha256Digest | None,
        owner_epoch: int,
        event_type: str,
        references: Mapping[str, str],
        data: Mapping[str, JsonValue],
    ) -> dict[str, JsonValue]:
        content: dict[str, JsonValue] = {
            "schema": JOURNAL_FORMAT,
            "run_id": run_id,
            "state_seq": state_seq,
            "previous_digest": str(previous_digest) if previous_digest else None,
            "owner_epoch": owner_epoch,
            "event_type": event_type,
            "references": dict(references),
            "data": dict(data),
        }
        return {**content, "record_digest": str(canonical_sha256(content))}

    def _append_event(
        self,
        run_id: str,
        current: RunSnapshot,
        *,
        owner_epoch: int,
        event_type: str,
        references: Mapping[str, str],
        data: Mapping[str, JsonValue],
    ) -> RunSnapshot:
        run_root = self.root / run_id
        disk = self.inspect(run_id)
        if disk.mode is not RunOpenMode.READY or disk.snapshot is None:
            raise FenceViolation("Run became inspection-only before mutation")
        if (
            disk.snapshot.state_seq != current.state_seq
            or disk.snapshot.state_digest != current.state_digest
            or disk.snapshot.owner_epoch != current.owner_epoch
        ):
            raise FenceViolation("newer filesystem state fences this mutation")
        record = self._journal_record(
            run_id=run_id,
            state_seq=current.state_seq + 1,
            previous_digest=current.journal_digest,
            owner_epoch=owner_epoch,
            event_type=event_type,
            references=references,
            data=data,
        )
        self._write_json(
            run_root / "journal" / self._journal_filename(current.state_seq + 1),
            record,
            replace=False,
        )
        records = list(disk.journal)
        records.append(record)
        updated = self._snapshot_from_records(run_id, records)
        self._write_json(run_root / "state.json", updated.to_record(), replace=True)
        return updated

    def _state_cache_matches(self, path: Path, snapshot: RunSnapshot) -> bool:
        try:
            return self._read_json(path) == snapshot.to_record()
        except _InspectionFailure:
            return False

    @staticmethod
    def _input_set_digest(
        request_digest: Sha256Digest,
        inputs: tuple[Mapping[str, JsonValue], ...],
    ) -> Sha256Digest:
        return InputSet.from_run_references(request_digest, inputs).digest

    @staticmethod
    def _read_json(path: Path) -> Mapping[str, JsonValue]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise _InspectionFailure("record_malformed", str(error)) from error
        if type(value) is not dict:
            raise _InspectionFailure("record_malformed", "record must be an object")
        return value

    def _write_json(
        self, path: Path, value: Mapping[str, JsonValue], *, replace: bool
    ) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = canonical_json_bytes(dict(value))
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.tmp-", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb", closefd=True) as stream:
                self._write_boundary("after_temp_create", path)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                self._write_boundary("after_file_sync", path)
            if replace:
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path, follow_symlinks=False)
                except FileExistsError as error:
                    raise ImmutableRecordError(
                        f"immutable record already exists: {path}"
                    ) from error
                temporary.unlink()
            self._write_boundary("after_publish", path)
            directory_descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_descriptor)
            finally:
                os.close(directory_descriptor)
            self._write_boundary("after_parent_sync", path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _write_boundary(self, boundary: str, path: Path) -> None:
        if self._write_fault_hook is not None:
            self._write_fault_hook(boundary, path)

    def _publish_immutable_json(
        self, path: Path, value: Mapping[str, JsonValue]
    ) -> bool:
        expected = canonical_json_bytes(dict(value))
        if path.exists():
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                raise ImmutableRecordError(
                    f"immutable record already contains different content: {path}"
                )
            return False
        try:
            self._write_json(path, value, replace=False)
        except ImmutableRecordError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                raise
            return False
        return True

    @staticmethod
    def _digest_file(path: Path) -> Sha256Digest:
        return Sha256Digest.from_bytes(path.read_bytes())

    @staticmethod
    def _journal_filename(sequence: int) -> str:
        return f"{sequence:020d}.json"

    @staticmethod
    def _require_string(record: Mapping[str, JsonValue], key: str) -> str:
        value = record.get(key)
        if type(value) is not str:
            raise _InspectionFailure("journal_invalid", f"{key} must be a string")
        return value

    @staticmethod
    def _validate_run_id(run_id: str) -> None:
        if not isinstance(run_id, str) or _RUN_ID.fullmatch(run_id) is None:
            raise RunStoreError("Run ID must use lowercase letters, digits, '_' or '-'")

    @staticmethod
    def _validate_segment(value: str, label: str) -> None:
        if not isinstance(value, str) or _PATH_SEGMENT.fullmatch(value) is None:
            raise RunStoreError(f"{label} must be one safe lowercase path segment")

    @staticmethod
    def _confined_reference(run_root: Path, relative: str) -> Path:
        candidate = (run_root / relative).resolve(strict=False)
        resolved_root = run_root.resolve(strict=False)
        if candidate == resolved_root or resolved_root not in candidate.parents:
            raise _InspectionFailure("journal_invalid", "reference escapes Run root")
        return candidate


class RunMutation:
    def __init__(
        self,
        store: RunStore,
        run_id: str,
        *,
        before_owner_acquired: Callable[[RunSnapshot], None] | None = None,
    ) -> None:
        self._store = store
        self._run_id = run_id
        self._before_owner_acquired = before_owner_acquired
        self._descriptor: int | None = None
        self._snapshot: RunSnapshot | None = None

    @property
    def snapshot(self) -> RunSnapshot:
        if self._descriptor is None or self._snapshot is None:
            raise FenceViolation("owner mutation is not active")
        return self._snapshot

    def __enter__(self) -> "RunMutation":
        if self._descriptor is not None:
            raise RunStoreError("owner mutation cannot be entered twice")
        lock_path = self._store.root / self._run_id / "lock"
        flags = os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(lock_path, flags)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RunBusyError(f"Run is already owned: {self._run_id}") from error
            self._descriptor = descriptor
            self._verify_lock()
            inspection = self._store.inspect(self._run_id)
            if inspection.mode is not RunOpenMode.READY or inspection.snapshot is None:
                raise RunStoreError(
                    "Run became inspection-only while acquiring ownership"
                )
            self._snapshot = inspection.snapshot
            if not inspection.state_cache_fresh:
                self._store._write_json(
                    self._store.root / self._run_id / "state.json",
                    self._snapshot.to_record(),
                    replace=True,
                )
            if self._before_owner_acquired is not None:
                self._before_owner_acquired(self._snapshot)
            self._snapshot = self._store._append_event(
                self._run_id,
                self._snapshot,
                owner_epoch=self._snapshot.owner_epoch + 1,
                event_type="owner_acquired",
                references={},
                data={},
            )
            return self
        except Exception:
            if self._descriptor is not None:
                self._release()
            else:
                os.close(descriptor)
            raise

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._release()

    def commit(
        self,
        event_type: str,
        *,
        data: Mapping[str, JsonValue],
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> RunSnapshot:
        current = self.snapshot
        self._verify_lock()
        if (
            expected_state_seq != current.state_seq
            or expected_owner_epoch != current.owner_epoch
        ):
            raise FenceViolation("expected sequence or owner epoch is stale")
        if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", event_type) is None:
            raise RunStoreError("event type must be canonical snake_case")
        updated = self._store._append_event(
            self._run_id,
            current,
            owner_epoch=current.owner_epoch,
            event_type=event_type,
            references={},
            data=data,
        )
        self._snapshot = updated
        return updated

    def accept_input(
        self,
        supplement_id: str,
        *,
        blocking_event: str,
        supplement: Mapping[str, JsonValue],
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(supplement_id, "input supplement ID")
        self._store._validate_segment(blocking_event, "blocking event ID")
        accepted = next(
            (
                entry
                for entry in self.snapshot.inputs
                if entry.get("supplement_id") == supplement_id
            ),
            None,
        )
        if accepted is not None:
            accepted_path = accepted.get("path")
            accepted_digest = accepted.get("digest")
            if type(accepted_path) is not str or type(accepted_digest) is not str:
                raise ImmutableRecordError(
                    "accepted input supplement reference is malformed"
                )
            reference = ImmutableReference(
                accepted_path, Sha256Digest.parse(accepted_digest)
            )
            record = self._verify_reference(reference)
            if (
                record.get("schema") != "herdr-flow.input-supplement@1"
                or record.get("run_id") != self._run_id
                or record.get("supplement_id") != supplement_id
                or record.get("blocking_event") != blocking_event
                or record.get("supplement") != dict(supplement)
            ):
                raise ImmutableRecordError(
                    "accepted input supplement has different content"
                )
            return reference
        input_sequence = len(self.snapshot.inputs) + 1
        relative = f"inputs/{input_sequence:020d}.json"
        path = self._store.root / self._run_id / relative
        proposed: dict[str, JsonValue] = {
            "schema": "herdr-flow.input-supplement@1",
            "run_id": self._run_id,
            "input_sequence": input_sequence,
            "supplement_id": supplement_id,
            "blocking_event": blocking_event,
            "prior_state_seq": self.snapshot.state_seq,
            "prior_state_digest": str(self.snapshot.state_digest),
            "supplement": dict(supplement),
        }
        if path.exists():
            existing = self._store._read_json(path)
            for key in (
                "schema",
                "run_id",
                "input_sequence",
                "supplement_id",
                "blocking_event",
                "supplement",
            ):
                if existing.get(key) != proposed.get(key):
                    raise ImmutableRecordError(
                        "orphaned input supplement has different content"
                    )
        else:
            self._store._publish_immutable_json(path, proposed)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        inputs = tuple(self.snapshot.inputs) + (
            {
                "supplement_id": supplement_id,
                "path": relative,
                "digest": str(reference.digest),
            },
        )
        request_digest = self._store._digest_file(
            self._store.root / self._run_id / "request.json"
        )
        input_set_digest = self._store._input_set_digest(request_digest, inputs)
        self._commit_with_references(
            "input_supplement_accepted",
            data={
                "input_sequence": input_sequence,
                "supplement_id": supplement_id,
                "blocking_event": blocking_event,
                "supplement_reference": relative,
                "supplement_digest": str(reference.digest),
                "input_set_digest": str(input_set_digest),
            },
            references={relative: str(reference.digest)},
        )
        return reference

    def plan_attempt(
        self,
        stage_id: str,
        attempt_number: int,
        attempt: Mapping[str, JsonValue],
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(stage_id, "stage ID")
        if type(attempt_number) is not int or attempt_number < 1:
            raise RunStoreError("attempt number must be positive")
        attempt_key = f"{stage_id}/{attempt_number}"
        relative = f"stages/{stage_id}/attempts/{attempt_number}/attempt.json"
        path = self._store.root / self._run_id / relative
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.attempt@1",
            "run_id": self._run_id,
            "stage_id": stage_id,
            "attempt_number": attempt_number,
            "input_set_digest": str(self.snapshot.input_set_digest),
            "attempt": dict(attempt),
        }
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        existing = self.snapshot.attempts.get(attempt_key)
        accepted_value = {"path": relative, "digest": str(reference.digest)}
        if existing is not None:
            if existing != accepted_value:
                raise ImmutableRecordError("Attempt admission cannot be replaced")
            return reference
        self._commit_with_references(
            "attempt_planned",
            data={
                "attempt_key": attempt_key,
                "attempt_reference": relative,
                "attempt_digest": str(reference.digest),
            },
            references={relative: str(reference.digest)},
        )
        return reference

    def record_candidate(
        self,
        stage_id: str,
        attempt_number: int,
        candidate_id: str,
        artifact: Mapping[str, JsonValue],
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(stage_id, "stage ID")
        self._store._validate_segment(candidate_id, "candidate ID")
        if type(attempt_number) is not int or attempt_number < 1:
            raise RunStoreError("attempt number must be positive")
        if f"{stage_id}/{attempt_number}" not in self.snapshot.attempts:
            raise RunStoreError("Attempt must be admitted before its candidate")
        attempt_root = (
            self._store.root
            / self._run_id
            / "stages"
            / stage_id
            / "attempts"
            / str(attempt_number)
        )
        for child in ("candidates", "artifacts", "evidence"):
            path = attempt_root / child
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(path, 0o700)
        relative = (
            f"stages/{stage_id}/attempts/{attempt_number}/"
            f"candidates/{candidate_id}.json"
        )
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.artifact-candidate@1",
            "run_id": self._run_id,
            "stage_id": stage_id,
            "attempt_number": attempt_number,
            "candidate_id": candidate_id,
            "artifact": dict(artifact),
        }
        path = self._store.root / self._run_id / relative
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        if not self._journal_has_reference("candidate_recorded", relative):
            self._commit_with_references(
                "candidate_recorded",
                data={
                    "stage_id": stage_id,
                    "attempt_number": attempt_number,
                    "candidate_id": candidate_id,
                },
                references={relative: str(reference.digest)},
            )
        return reference

    def read_attempt(
        self, stage_id: str, attempt_number: int
    ) -> Mapping[str, JsonValue]:
        """Read one admitted Attempt through its immutable journal reference."""

        self._store._validate_segment(stage_id, "stage ID")
        if type(attempt_number) is not int or attempt_number < 1:
            raise RunStoreError("attempt number must be positive")
        attempt_key = f"{stage_id}/{attempt_number}"
        accepted = self.snapshot.attempts.get(attempt_key)
        if accepted is None:
            raise RunStoreError("Attempt does not exist")
        path = accepted.get("path")
        digest = accepted.get("digest")
        if type(path) is not str or type(digest) is not str:
            raise RunStoreError("Attempt reference is incomplete")
        record = self._verify_reference(
            ImmutableReference(path, Sha256Digest.parse(digest))
        )
        if (
            record.get("schema") != "herdr-flow.attempt@1"
            or record.get("run_id") != self._run_id
            or record.get("stage_id") != stage_id
            or record.get("attempt_number") != attempt_number
        ):
            raise RunStoreError("Attempt identity is invalid")
        attempt = record.get("attempt")
        if not isinstance(attempt, Mapping):
            raise RunStoreError("Attempt payload is malformed")
        return _freeze_mapping(record)

    def reject_candidate(
        self,
        candidate: ImmutableReference,
        *,
        reason: str,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> RunSnapshot:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._verify_reference(candidate)
        return self._commit_with_references(
            "candidate_rejected",
            data={"candidate_reference": candidate.path, "reason": reason},
            references={candidate.path: str(candidate.digest)},
        )

    def accept_artifact(
        self,
        candidate: ImmutableReference,
        artifact_name: str,
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(artifact_name, "artifact name")
        candidate_record = self._verify_reference(candidate)
        if candidate_record.get("schema") != "herdr-flow.artifact-candidate@1":
            raise RunStoreError("artifact acceptance requires a candidate reference")
        stage_id = candidate_record.get("stage_id")
        attempt_number = candidate_record.get("attempt_number")
        if type(stage_id) is not str or type(attempt_number) is not int:
            raise RunStoreError("candidate identity is malformed")
        artifact_key = f"{stage_id}/{attempt_number}/{artifact_name}"
        relative = (
            f"stages/{stage_id}/attempts/{attempt_number}/artifacts/{artifact_name}"
        )
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.accepted-artifact@1",
            "run_id": self._run_id,
            "stage_id": stage_id,
            "attempt_number": attempt_number,
            "artifact_name": artifact_name,
            "candidate_reference": candidate.path,
            "candidate_digest": str(candidate.digest),
            "artifact": candidate_record.get("artifact"),
        }
        path = self._store.root / self._run_id / relative
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        existing = self.snapshot.artifacts.get(artifact_key)
        accepted_value = {"path": relative, "digest": str(reference.digest)}
        if existing is not None:
            if existing != accepted_value:
                raise ImmutableRecordError(
                    f"accepted Artifact cannot be replaced: {artifact_key}"
                )
            return reference
        self._commit_with_references(
            "artifact_accepted",
            data={
                "artifact_key": artifact_key,
                "artifact_reference": relative,
                "artifact_digest": str(reference.digest),
            },
            references={
                candidate.path: str(candidate.digest),
                relative: str(reference.digest),
            },
        )
        return reference

    def read_accepted_artifact(
        self, artifact_key: str
    ) -> tuple[ImmutableReference, Mapping[str, JsonValue]]:
        accepted = self.snapshot.artifacts.get(artifact_key)
        if accepted is None:
            raise RunStoreError("accepted Artifact does not exist")
        path = accepted.get("path")
        digest = accepted.get("digest")
        if type(path) is not str or type(digest) is not str:
            raise RunStoreError("accepted Artifact reference is incomplete")
        reference = ImmutableReference(path, Sha256Digest.parse(digest))
        record = self._verify_reference(reference)
        if record.get("schema") != "herdr-flow.accepted-artifact@1":
            raise RunStoreError("accepted Artifact record schema is invalid")
        stage_id = record.get("stage_id")
        attempt_number = record.get("attempt_number")
        artifact_name = record.get("artifact_name")
        if (
            type(stage_id) is not str
            or type(attempt_number) is not int
            or type(artifact_name) is not str
            or f"{stage_id}/{attempt_number}/{artifact_name}" != artifact_key
        ):
            raise RunStoreError("accepted Artifact identity is invalid")
        artifact = record.get("artifact")
        if not isinstance(artifact, Mapping):
            raise RunStoreError("accepted Artifact payload is malformed")
        return reference, _freeze_mapping(artifact)

    def publish_loop_record(
        self,
        record_key: str,
        record: Mapping[str, JsonValue],
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        """Publish one immutable Bug-loop fact and serialize its acceptance."""

        self._require_fence(expected_state_seq, expected_owner_epoch)
        if (
            not isinstance(record_key, str)
            or _LOOP_RECORD_KEY.fullmatch(record_key) is None
            or "//" in record_key
            or record_key.endswith("/")
        ):
            raise RunStoreError("Bug-loop record key is invalid")
        if not isinstance(record, Mapping):
            raise RunStoreError("Bug-loop record payload must be a mapping")
        filename = canonical_sha256(record_key).hexadecimal
        relative = f"bug-loop/records/{filename}.json"
        envelope: dict[str, JsonValue] = {
            "schema": "herdr-flow.bug-loop-record@1",
            "run_id": self._run_id,
            "record_key": record_key,
            "record": _thaw_mapping(record),
        }
        path = self._store.root / self._run_id / relative
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        self._store._publish_immutable_json(path, envelope)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        accepted = self.snapshot.loop_records.get(record_key)
        expected = {"path": relative, "digest": str(reference.digest)}
        if accepted is not None:
            if accepted != expected:
                raise ImmutableRecordError(
                    f"Bug-loop record cannot be replaced: {record_key}"
                )
            return reference
        self._commit_with_references(
            "bug_loop_recorded",
            data={
                "record_key": record_key,
                "record_reference": relative,
                "record_digest": str(reference.digest),
            },
            references={relative: str(reference.digest)},
        )
        return reference

    def read_loop_record(self, record_key: str) -> Mapping[str, JsonValue]:
        accepted = self.snapshot.loop_records.get(record_key)
        if accepted is None:
            raise RunStoreError("Bug-loop record does not exist")
        path = accepted.get("path")
        digest = accepted.get("digest")
        if type(path) is not str or type(digest) is not str:
            raise RunStoreError("Bug-loop record reference is incomplete")
        envelope = self._verify_reference(
            ImmutableReference(path, Sha256Digest.parse(digest))
        )
        if (
            envelope.get("schema") != "herdr-flow.bug-loop-record@1"
            or envelope.get("run_id") != self._run_id
            or envelope.get("record_key") != record_key
        ):
            raise RunStoreError("Bug-loop record envelope is invalid")
        record = envelope.get("record")
        if not isinstance(record, Mapping):
            raise RunStoreError("Bug-loop record payload is malformed")
        return _freeze_mapping(record)

    def prepare_operation(
        self,
        operation_id: OperationId,
        intent: Mapping[str, JsonValue],
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        operation_text = str(operation_id)
        relative = f"operations/{operation_text}/intent.json"
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.operation-intent@1",
            "run_id": self._run_id,
            "operation_id": operation_text,
            "status": "prepared",
            "intent": dict(intent),
        }
        path = self._store.root / self._run_id / relative
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        existing = self.snapshot.operations.get(operation_text)
        if existing is not None:
            if existing.get("intent") != {
                "path": relative,
                "digest": str(reference.digest),
            }:
                raise ImmutableRecordError("operation intent cannot be replaced")
            return reference
        self._commit_with_references(
            "operation_prepared",
            data={
                "operation_id": operation_text,
                "intent_reference": relative,
                "intent_digest": str(reference.digest),
            },
            references={relative: str(reference.digest)},
        )
        return reference

    def read_operation_intent(
        self, operation_id: OperationId
    ) -> Mapping[str, JsonValue]:
        operation = self.snapshot.operations.get(str(operation_id))
        if operation is None:
            raise RunStoreError("operation intent does not exist")
        intent_reference = operation.get("intent")
        if not isinstance(intent_reference, Mapping):
            raise RunStoreError("operation intent reference is malformed")
        path = intent_reference.get("path")
        digest = intent_reference.get("digest")
        if type(path) is not str or type(digest) is not str:
            raise RunStoreError("operation intent reference is incomplete")
        record = self._verify_reference(
            ImmutableReference(path, Sha256Digest.parse(digest))
        )
        intent = record.get("intent")
        if not isinstance(intent, Mapping):
            raise RunStoreError("operation intent payload is malformed")
        return _freeze_mapping(intent)

    def read_operation_receipt(
        self, operation_id: OperationId
    ) -> Mapping[str, JsonValue] | None:
        operation = self.snapshot.operations.get(str(operation_id))
        if operation is None:
            raise RunStoreError("operation intent does not exist")
        receipt_reference = operation.get("receipt")
        if receipt_reference is None:
            return None
        if not isinstance(receipt_reference, Mapping):
            raise RunStoreError("operation receipt reference is malformed")
        path = receipt_reference.get("path")
        digest = receipt_reference.get("digest")
        if type(path) is not str or type(digest) is not str:
            raise RunStoreError("operation receipt reference is incomplete")
        record = self._verify_reference(
            ImmutableReference(path, Sha256Digest.parse(digest))
        )
        receipt = record.get("receipt")
        if not isinstance(receipt, Mapping):
            raise RunStoreError("operation receipt payload is malformed")
        return _freeze_mapping(receipt)

    def record_observation(
        self,
        operation_id: OperationId,
        observation_id: str,
        observation: Mapping[str, JsonValue],
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(observation_id, "observation ID")
        operation_text = str(operation_id)
        if operation_text not in self.snapshot.operations:
            raise RunStoreError("operation must be prepared before observation")
        relative = f"operations/{operation_text}/observations/{observation_id}.json"
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.operation-observation@1",
            "run_id": self._run_id,
            "operation_id": operation_text,
            "observation_id": observation_id,
            "observation": dict(observation),
        }
        path = self._store.root / self._run_id / relative
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        if not self._journal_has_reference("operation_observed", relative):
            self._commit_with_references(
                "operation_observed",
                data={
                    "operation_id": operation_text,
                    "observation_reference": relative,
                    "observation_digest": str(reference.digest),
                },
                references={relative: str(reference.digest)},
            )
        return reference

    def record_receipt(
        self,
        operation_id: OperationId,
        *,
        outcome: str,
        receipt: Mapping[str, JsonValue],
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> ImmutableReference:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        if outcome not in {"verified", "adopted", "failed", "ambiguous"}:
            raise RunStoreError("operation receipt outcome is unsupported")
        operation_text = str(operation_id)
        operation = self.snapshot.operations.get(operation_text)
        if operation is None:
            raise RunStoreError("operation must be prepared before receipt")
        relative = f"operations/{operation_text}/receipt.json"
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.operation-receipt@1",
            "run_id": self._run_id,
            "operation_id": operation_text,
            "outcome": outcome,
            "receipt": dict(receipt),
        }
        path = self._store.root / self._run_id / relative
        self._store._publish_immutable_json(path, record)
        reference = ImmutableReference(relative, self._store._digest_file(path))
        existing_receipt = operation.get("receipt")
        if existing_receipt is not None:
            if (
                existing_receipt
                != {
                    "path": relative,
                    "digest": str(reference.digest),
                }
                or operation.get("status") != outcome
            ):
                raise ImmutableRecordError("operation receipt cannot be replaced")
            return reference
        self._commit_with_references(
            "operation_receipted",
            data={
                "operation_id": operation_text,
                "outcome": outcome,
                "receipt_reference": relative,
                "receipt_digest": str(reference.digest),
            },
            references={relative: str(reference.digest)},
        )
        return reference

    def process_control(
        self,
        request_id: str,
        *,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> RunSnapshot:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        self._store._validate_segment(request_id, "control request ID")
        if request_id in self.snapshot.controls:
            return self.snapshot
        request_relative = f"control/inbox/{request_id}.json"
        request_path = self._store.root / self._run_id / request_relative
        if not request_path.is_file() or request_path.is_symlink():
            raise RunStoreError("control request is missing")
        request_digest = self._store._digest_file(request_path)
        try:
            request_record = self._store._read_json(request_path)
        except _InspectionFailure:
            request_record = {}
        current_inspection = self._store.inspect(self._run_id)
        expected_state_seq = request_record.get("expected_state_seq")
        expected_state_digest = request_record.get("expected_state_digest")
        request_state_matches = (
            expected_state_seq == self.snapshot.state_seq
            and expected_state_digest == str(self.snapshot.state_digest)
        )
        if (
            not request_state_matches
            and type(expected_state_seq) is int
            and isinstance(expected_state_digest, str)
            and 1 <= expected_state_seq <= len(current_inspection.journal)
        ):
            historical = self._store._snapshot_from_records(
                self._run_id,
                current_inspection.journal[:expected_state_seq],
            )
            intervening = current_inspection.journal[expected_state_seq:]
            request_state_matches = (
                str(historical.state_digest) == expected_state_digest
                and bool(intervening)
                and all(
                    record.get("event_type") == "owner_acquired"
                    for record in intervening
                )
            )
        if (
            request_record.get("schema") != "herdr-flow.control-request@1"
            or request_record.get("run_id") != self._run_id
            or request_record.get("request_id") != request_id
            or request_record.get("action") not in {"cancel", "resolve"}
        ):
            disposition = "rejected"
            reason: str | None = "invalid_control_request"
        elif not request_state_matches:
            disposition = "rejected"
            reason = "stale_control_request"
        else:
            action = request_record.get("action")
            payload = request_record.get("payload")
            if not isinstance(payload, Mapping):
                disposition = "rejected"
                reason = "invalid_control_request"
            elif action == "cancel":
                cancel_reason = payload.get("reason")
                if cancel_reason is not None and (
                    not isinstance(cancel_reason, str)
                    or not cancel_reason
                    or "\x00" in cancel_reason
                ):
                    disposition = "rejected"
                    reason = "invalid_control_request"
                else:
                    disposition = "accepted"
                    reason = None
            else:
                blocking_state_seq = payload.get("blocking_state_seq")
                resolution_type = payload.get("resolution_type")
                permitted_types = {
                    "retry-attempt",
                    "workspace-reconciled",
                    "external-state-restored",
                    "replace-provider",
                    "provide-input",
                    "abort",
                }
                if (
                    type(blocking_state_seq) is not int
                    or not isinstance(resolution_type, str)
                    or resolution_type not in permitted_types
                    or set(payload) != {
                        "blocking_state_seq",
                        "resolution_type",
                        "input",
                    }
                ):
                    disposition = "rejected"
                    reason = "invalid_control_request"
                else:
                    if not (
                        1
                        <= blocking_state_seq
                        <= len(current_inspection.journal)
                    ):
                        disposition = "rejected"
                        reason = "resolution_inapplicable"
                        blocking_record = {}
                    else:
                        blocking_record = current_inspection.journal[
                            blocking_state_seq - 1
                        ]
                    blocking_data = blocking_record.get("data")
                    allowed = (
                        blocking_data.get("allowed_resolutions")
                        if isinstance(blocking_data, Mapping)
                        else None
                    )
                    if (
                        self.snapshot.phase != "human_required"
                        or blocking_state_seq != expected_state_seq
                        or blocking_record.get("event_type") != "human_required"
                        or not isinstance(allowed, list)
                        or resolution_type not in allowed
                    ):
                        disposition = "rejected"
                        reason = "resolution_inapplicable"
                    elif resolution_type == "provide-input":
                        clarification = blocking_data.get("clarification")
                        response = payload.get("input")
                        if not isinstance(clarification, Mapping) or not isinstance(
                            response, Mapping
                        ):
                            disposition = "rejected"
                            reason = "invalid_control_request"
                        else:
                            response_schema = clarification.get("response_schema")
                            question_ids = clarification.get("question_ids")
                            answers = response.get("answers")
                            submitted_ids = (
                                [
                                    answer.get("question_id")
                                    for answer in answers
                                    if isinstance(answer, Mapping)
                                ]
                                if isinstance(answers, list)
                                else None
                            )
                            valid_answers = (
                                isinstance(question_ids, list)
                                and all(
                                    isinstance(question_id, str)
                                    and question_id
                                    and "\x00" not in question_id
                                    for question_id in question_ids
                                )
                                and len(set(question_ids)) == len(question_ids)
                                and isinstance(answers, list)
                                and len(submitted_ids or ()) == len(answers)
                                and all(
                                    set(answer) == {"question_id", "value"}
                                    for answer in answers
                                    if isinstance(answer, Mapping)
                                )
                                and submitted_ids == question_ids
                            )
                            if (
                                not isinstance(
                                    clarification.get("event_id"), str
                                )
                                or not isinstance(response_schema, str)
                                or set(response) != {"schema", "answers"}
                                or response.get("schema") != response_schema
                                or not valid_answers
                            ):
                                disposition = "rejected"
                                reason = "invalid_control_request"
                            else:
                                disposition = "accepted"
                                reason = None
                    elif resolution_type == "replace-provider":
                        replacement = payload.get("input")
                        required = {
                            "provider",
                            "model",
                            "permission_profile",
                            "certification_key_digest",
                        }
                        if not isinstance(replacement, Mapping) or set(
                            replacement
                        ) != required:
                            disposition = "rejected"
                            reason = "invalid_control_request"
                        else:
                            identity_values = (
                                replacement.get("provider"),
                                replacement.get("model"),
                                replacement.get("permission_profile"),
                            )
                            try:
                                certification_digest = Sha256Digest.parse(
                                    replacement.get("certification_key_digest")
                                )
                            except (TypeError, ValueError):
                                certification_digest = None
                            if (
                                certification_digest is None
                                or not all(
                                    isinstance(value, str)
                                    and value
                                    and "\x00" not in value
                                    and "\n" not in value
                                    and "\r" not in value
                                    for value in identity_values
                                )
                            ):
                                disposition = "rejected"
                                reason = "invalid_control_request"
                            else:
                                disposition = "accepted"
                                reason = None
                    else:
                        if payload.get("input") is not None:
                            disposition = "rejected"
                            reason = "invalid_control_request"
                        else:
                            disposition = "accepted"
                            reason = None
        result_relative = f"control/results/{request_id}.json"
        result_path = self._store.root / self._run_id / result_relative
        if result_path.exists():
            result_record = self._store._read_json(result_path)
            if set(result_record) != {
                "schema",
                "run_id",
                "request_id",
                "request_digest",
                "evaluated_state_seq",
                "evaluated_state_digest",
                "disposition",
                "reason",
            }:
                raise ImmutableRecordError("control result is malformed")
            evaluated_seq = result_record.get("evaluated_state_seq")
            evaluated_digest = result_record.get("evaluated_state_digest")
            if type(evaluated_seq) is not int or not isinstance(
                evaluated_digest, str
            ):
                raise ImmutableRecordError("control result state is malformed")
            inspection = self._store.inspect(self._run_id)
            if (
                evaluated_seq < 1
                or evaluated_seq > len(inspection.journal)
                or inspection.snapshot is None
            ):
                raise ImmutableRecordError("control result state does not exist")
            evaluated_snapshot = self._store._snapshot_from_records(
                self._run_id,
                list(inspection.journal[:evaluated_seq]),
            )
            expected_result = {
                "schema": "herdr-flow.control-result@1",
                "run_id": self._run_id,
                "request_id": request_id,
                "request_digest": str(request_digest),
                "evaluated_state_seq": evaluated_seq,
                "evaluated_state_digest": str(evaluated_snapshot.state_digest),
                "disposition": disposition,
                "reason": reason,
            }
            if result_record != expected_result:
                raise ImmutableRecordError(
                    "control result does not match its request and evaluation"
                )
        else:
            result_record: dict[str, JsonValue] = {
                "schema": "herdr-flow.control-result@1",
                "run_id": self._run_id,
                "request_id": request_id,
                "request_digest": str(request_digest),
                "evaluated_state_seq": self.snapshot.state_seq,
                "evaluated_state_digest": str(self.snapshot.state_digest),
                "disposition": disposition,
                "reason": reason,
            }
            self._store._publish_immutable_json(result_path, result_record)
        result_digest = self._store._digest_file(result_path)
        return self._commit_with_references(
            "control_disposition",
            data={
                "request_id": request_id,
                "disposition": disposition,
                "reason": reason,
            },
            references={
                request_relative: str(request_digest),
                result_relative: str(result_digest),
            },
        )

    def read_control_request(self, request_id: str) -> Mapping[str, JsonValue]:
        """Read one already-submitted immutable control request."""

        self._store._validate_segment(request_id, "control request ID")
        path = (
            self._store.root
            / self._run_id
            / "control"
            / "inbox"
            / f"{request_id}.json"
        )
        if not path.is_file() or path.is_symlink():
            raise RunStoreError("control request is missing")
        try:
            return MappingProxyType(dict(self._store._read_json(path)))
        except _InspectionFailure as error:
            raise RunStoreError("control request is malformed") from error

    def pending_control_request_ids(self) -> tuple[str, ...]:
        """List immutable inbox requests not yet fully applied by this Run."""

        inbox = self._store.root / self._run_id / "control" / "inbox"
        pending: list[str] = []
        for path in sorted(inbox.iterdir(), key=lambda candidate: candidate.name):
            if not path.is_file() or path.is_symlink() or path.suffix != ".json":
                continue
            request_id = path.stem
            if _PATH_SEGMENT.fullmatch(request_id) is None:
                raise RunStoreError("control inbox contains an invalid request ID")
            if self._store._control_request_is_pending(
                self.snapshot,
                path,
                request_id,
            ):
                pending.append(request_id)
        return tuple(pending)

    def read_journal_record(self, state_seq: int) -> Mapping[str, JsonValue]:
        """Read one verified journal event by its durable state sequence."""

        if type(state_seq) is not int or state_seq < 1:
            raise RunStoreError("journal state sequence is invalid")
        inspection = self._store.inspect(self._run_id)
        if inspection.snapshot is None or state_seq > len(inspection.journal):
            raise RunStoreError("journal event does not exist")
        record = inspection.journal[state_seq - 1]
        if record.get("state_seq") != state_seq:
            raise RunStoreError("journal event sequence is inconsistent")
        return _freeze_mapping(record)

    def latest_event_snapshot(
        self, event_type: str
    ) -> tuple[Mapping[str, JsonValue], RunSnapshot]:
        """Return the latest matching journal event and its replayed snapshot."""

        if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", event_type) is None:
            raise RunStoreError("journal event type is invalid")
        inspection = self._store.inspect(self._run_id)
        for index in range(len(inspection.journal) - 1, -1, -1):
            record = inspection.journal[index]
            if record.get("event_type") == event_type:
                snapshot = self._store._snapshot_from_records(
                    self._run_id, inspection.journal[: index + 1]
                )
                return _freeze_mapping(record), snapshot
        raise RunStoreError(f"journal has no {event_type} event")

    def request_cancel(
        self,
        *,
        reason: str,
        expected_state_seq: int,
        expected_owner_epoch: int,
    ) -> RunSnapshot:
        self._require_fence(expected_state_seq, expected_owner_epoch)
        if not isinstance(reason, str) or not reason or "\x00" in reason:
            raise RunStoreError("cancel reason must be a safe non-empty string")
        if self.snapshot.desired_action == "cancel_requested":
            return self.snapshot
        if self.snapshot.desired_action is not None:
            raise RunStoreError("Run already has a different desired action")
        return self.commit(
            "cancel_requested",
            data={"desired_action": "cancel_requested", "reason": reason},
            expected_state_seq=self.snapshot.state_seq,
            expected_owner_epoch=self.snapshot.owner_epoch,
        )

    def _require_fence(
        self, expected_state_seq: int, expected_owner_epoch: int
    ) -> None:
        current = self.snapshot
        self._verify_lock()
        if (
            expected_state_seq != current.state_seq
            or expected_owner_epoch != current.owner_epoch
        ):
            raise FenceViolation("expected sequence or owner epoch is stale")
        disk = self._store.inspect(self._run_id)
        if (
            disk.mode is not RunOpenMode.READY
            or disk.snapshot is None
            or disk.snapshot.state_seq != current.state_seq
            or disk.snapshot.state_digest != current.state_digest
            or disk.snapshot.owner_epoch != current.owner_epoch
        ):
            raise FenceViolation("newer filesystem state fences this mutation")

    def _commit_with_references(
        self,
        event_type: str,
        *,
        data: Mapping[str, JsonValue],
        references: Mapping[str, str],
    ) -> RunSnapshot:
        current = self.snapshot
        updated = self._store._append_event(
            self._run_id,
            current,
            owner_epoch=current.owner_epoch,
            event_type=event_type,
            references=references,
            data=data,
        )
        self._snapshot = updated
        return updated

    def _verify_reference(
        self, reference: ImmutableReference
    ) -> Mapping[str, JsonValue]:
        run_root = self._store.root / self._run_id
        path = self._store._confined_reference(run_root, reference.path)
        if path.is_symlink() or not path.is_file():
            raise RunStoreError("immutable reference is missing")
        if self._store._digest_file(path) != reference.digest:
            raise ImmutableRecordError("immutable reference digest changed")
        return self._store._read_json(path)

    def _journal_has_reference(self, event_type: str, relative: str) -> bool:
        inspection = self._store.inspect(self._run_id)
        return any(
            record.get("event_type") == event_type
            and type(record.get("references")) is dict
            and relative in record["references"]  # type: ignore[operator]
            for record in inspection.journal
        )

    def _verify_lock(self) -> None:
        if self._descriptor is None:
            raise FenceViolation("owner lock is not held")
        try:
            fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = os.fstat(self._descriptor)
            visible = os.stat(
                self._store.root / self._run_id / "lock", follow_symlinks=False
            )
        except OSError as error:
            raise FenceViolation("owner lock can no longer be proven") from error
        if (
            not stat.S_ISREG(visible.st_mode)
            or held.st_dev != visible.st_dev
            or held.st_ino != visible.st_ino
        ):
            raise FenceViolation("owner lock file identity changed")

    def _release(self) -> None:
        descriptor = self._descriptor
        self._descriptor = None
        self._snapshot = None
        if descriptor is not None:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


class _InspectionFailure(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _freeze_json(value: object) -> object:
    if type(value) is dict:
        return MappingProxyType(
            {key: _freeze_json(item) for key, item in value.items()}
        )
    if type(value) is list:
        return tuple(_freeze_json(item) for item in value)
    return value


def _freeze_mapping(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    return MappingProxyType(
        {key: _freeze_json(item) for key, item in value.items()}
    )  # type: ignore[return-value]


def _thaw_json(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value  # type: ignore[return-value]


def _thaw_mapping(value: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    return {key: _thaw_json(item) for key, item in value.items()}
