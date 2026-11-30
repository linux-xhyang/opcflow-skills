"""Managed worker completion notification and Coordinator collection."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import uuid


PROTOCOL = "opcflow-managed-completion/v2"
MARKER = "OPCFLOW_MANAGED_COMPLETION_V2 "
RESERVED_PREFIX = "OPCFLOW_MANAGED_COMPLETION_"


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _atomic_json(path, value):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            descriptor = -1
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _fsync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def footer(identity):
    import shlex
    _validate_identity(identity)
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    command = shlex.join(["opc-agent-model", "notify", "--run-dir", identity["run_dir"],
                          "--role", identity["role"], "--attempt", str(identity["attempt"]),
                          "--dispatch-id", identity["dispatch_id"], "--verdict", "<verdict>"])
    return ("\n\nReserved managed completion footer (generated; do not edit):\n"
            f"{MARKER}{encoded}\n"
            "Finish every assigned report, including a blocked result when possible. "
            f"Run this command once, replacing <verdict> with one short word: {command}. "
            "If the existing sandbox asks for local process/socket permission, approve that "
            "same invocation once. Record its outcome, return normally, and remain available. "
            "Do not retry after the command returns, including after permission denial.\n")


def _validate_identity(value):
    required = {"protocol", "run_dir", "run", "role", "attempt", "dispatch_id",
                "reports", "primary_report", "admission_file"}
    if not isinstance(value, dict) or set(value) != required or value.get("protocol") != PROTOCOL:
        raise ValueError("managed dispatch footer identity is invalid")
    strings = ("run_dir", "run", "role", "dispatch_id", "primary_report", "admission_file")
    if any(not isinstance(value.get(key), str) or not value[key] for key in strings):
        raise ValueError("managed dispatch footer string identity is invalid")
    if type(value.get("attempt")) is not int or value["attempt"] < 1:
        raise ValueError("managed dispatch footer attempt is invalid")
    reports = value.get("reports")
    if (not isinstance(reports, list) or not reports
            or any(not isinstance(item, str) or not item for item in reports)
            or len(set(reports)) != len(reports) or reports[0] != value["primary_report"]):
        raise ValueError("managed dispatch footer reports are invalid")
    return value


def parse_footer(text):
    if not isinstance(text, str):
        raise ValueError("managed dispatch must be text")
    rows = [line[len(MARKER):] for line in text.splitlines() if line.startswith(MARKER)]
    if len(rows) != 1:
        raise ValueError("managed dispatch must contain exactly one reserved footer")
    try:
        value = json.loads(rows[0])
    except json.JSONDecodeError as error:
        raise ValueError("managed dispatch footer is invalid") from error
    return _validate_identity(value)


def _parts(root, raw):
    if not isinstance(raw, str) or not os.path.isabs(raw):
        raise ValueError("assigned evidence path must be absolute")
    # Reject the spelling before abspath can erase a lexical escape or symlink
    # component.  Only the fixed Darwin /var and /tmp aliases below are allowed.
    if any(part == ".." for part in Path(raw).parts):
        raise ValueError("assigned evidence path contains a parent traversal")
    root_text = os.path.abspath(os.fspath(root))
    path_text = os.path.abspath(raw)
    # Darwin exposes the fixed system aliases /var -> /private/var and
    # /tmp -> /private/tmp. Normalize only those prefixes. Resolving arbitrary
    # assigned paths would erase the symlink evidence this protocol must reject.
    for alias in ("/var", "/tmp"):
        target = "/private" + alias
        if ((path_text == alias or path_text.startswith(alias + os.sep))
                and (root_text == target or root_text.startswith(target + os.sep))):
            path_text = "/private" + path_text
            break
    try:
        if os.path.commonpath((root_text, path_text)) != root_text:
            raise ValueError("assigned evidence path escapes the run directory")
        relative = os.path.relpath(path_text, root_text)
    except ValueError as error:
        raise ValueError("assigned evidence path escapes the run directory") from error
    parts = Path(relative).parts
    if not parts or parts == (".",) or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("assigned evidence path is not a run file")
    return os.path.join(root_text, *parts), parts


def _root_fd(root):
    return os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                   | getattr(os, "O_NOFOLLOW", 0))


def _parent_fd(root_descriptor, parts):
    current = os.dup(root_descriptor)
    try:
        for part in parts[:-1]:
            next_descriptor = os.open(part, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                                      | getattr(os, "O_NOFOLLOW", 0), dir_fd=current)
            os.close(current)
            current = next_descriptor
        return current
    except BaseException:
        os.close(current)
        raise


def validate_fresh_reports(root, reports):
    root = Path(root)
    normalized = []
    descriptor = _root_fd(root)
    try:
        for raw in reports:
            path, parts = _parts(root, raw)
            parent = _parent_fd(descriptor, parts)
            try:
                try:
                    os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError(f"managed report path already exists; it must be fresh and absent: {path}")
            finally:
                os.close(parent)
            normalized.append(path)
    except OSError as error:
        raise ValueError("managed report parent must be an existing no-follow directory") from error
    finally:
        os.close(descriptor)
    if len(set(normalized)) != len(normalized):
        raise ValueError("managed report paths must be distinct")
    return normalized


def _read_regular(root, raw, *, nonempty=True, include_data=False):
    root = Path(root)
    path, parts = _parts(root, raw)
    root_descriptor = _root_fd(root)
    try:
        parent = _parent_fd(root_descriptor, parts)
        try:
            flags = (os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
            descriptor = os.open(parts[-1], flags, dir_fd=parent)
            try:
                before = os.fstat(descriptor)
                if not stat.S_ISREG(before.st_mode) or (nonempty and before.st_size <= 0):
                    raise ValueError(f"assigned evidence is empty or not regular: {path}")
                digest = hashlib.sha256()
                size = 0
                contents = bytearray() if include_data else None
                while True:
                    chunk = os.read(descriptor, 65536)
                    if not chunk:
                        break
                    digest.update(chunk)
                    size += len(chunk)
                    if contents is not None:
                        contents.extend(chunk)
                after = os.fstat(descriptor)
                stable = lambda value: (value.st_dev, value.st_ino, value.st_size,
                                        value.st_mtime_ns, value.st_ctime_ns)
                if stable(before) != stable(after) or size != after.st_size:
                    raise ValueError(f"assigned evidence changed while reading: {path}")
            finally:
                os.close(descriptor)
            current = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            if stable(after) != stable(current):
                raise ValueError(f"assigned evidence was replaced while reading: {path}")
        finally:
            os.close(parent)
        # Rewalk from the root after hashing so a swapped parent/leaf cannot redirect the path.
        final_parent = _parent_fd(root_descriptor, parts)
        try:
            final = os.stat(parts[-1], dir_fd=final_parent, follow_symlinks=False)
            if stable(after) != stable(final):
                raise ValueError(f"assigned evidence path changed while reading: {path}")
        finally:
            os.close(final_parent)
        result = {"path": path, "digest": "sha256:" + digest.hexdigest(), "size": size}
        if contents is not None:
            result["data"] = bytes(contents)
            result["identity"] = stable(after)
        return result
    except OSError as error:
        raise ValueError(f"assigned evidence is missing or unsafe: {path}") from error
    finally:
        os.close(root_descriptor)


def _reports(root, paths):
    return [_read_regular(root, path) for path in paths]


def _status(terminal):
    value = terminal.get("status") or {}
    return value.get("state") if isinstance(value, dict) else value


def _core_readiness(terminal):
    status = terminal.get("status") or {}
    state = status.get("state") if isinstance(status, dict) else status
    if state == "idle":
        return "ready", state
    if state == "working":
        return "wait", state
    foreground = terminal.get("foreground") or {}
    argv = foreground.get("argv") or []
    program = Path(argv[0]).name if argv else foreground.get("name")
    if (state == "done" and isinstance(status, dict) and status.get("app") == "traecli"
            and not status.get("kind") and program in {"traex", "traecli"}):
        return "ready", state
    return "blocked", state


def validate_send_result(result):
    if (not isinstance(result, dict) or type(result.get("turn")) is not int
            or not 0 <= result["turn"] <= (1 << 64) - 1):
        return None
    started = result.get("started")
    if started is not None and type(started) is not bool:
        return None
    return {"turn": result["turn"], "started": started}


def verify_admission(root, managed, row, pending, *, run, role, attempt, dispatch_id,
                     require_fresh=False, include_snapshot=False):
    root = Path(root).resolve(strict=True)
    required = {"protocol", "dispatch_id", "admission_file", "admission_digest",
                "task_file", "task_digest", "reports", "primary_report"}
    if (not isinstance(managed, dict) or set(managed) != required
            or managed.get("protocol") != PROTOCOL or managed.get("dispatch_id") != dispatch_id):
        raise ValueError("structured completion admission is malformed or mismatched")
    if pending.get("managed") != managed:
        raise ValueError("pending task differs from the frozen completion admission")
    admission_read = _read_regular(root, managed["admission_file"], include_data=True)
    if admission_read["digest"] != managed["admission_digest"]:
        raise ValueError("completion admission sidecar digest mismatch")
    try:
        value = json.loads(admission_read["data"])
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError("completion admission sidecar is invalid JSON") from error
    if not isinstance(value, dict):
        raise ValueError("completion admission sidecar is not an object")
    expected = {"schema_version": 2, "protocol": PROTOCOL, "run_dir": str(root),
                "run": run, "role": role, "attempt": attempt, "dispatch_id": dispatch_id,
                "task_file": managed["task_file"], "task_digest": managed["task_digest"],
                "reports": managed["reports"], "primary_report": managed["primary_report"],
                "request_digest": row.get("request_digest")}
    if {key: value.get(key) for key in expected} != expected:
        raise ValueError("completion admission sidecar identity mismatch")
    task = _read_regular(root, managed["task_file"], include_data=True)
    if task["digest"] != managed["task_digest"] or row.get("task_file") != managed["task_file"]:
        raise ValueError("frozen dispatch path or content changed")
    try:
        identity = parse_footer(task["data"].decode())
    except UnicodeError as error:
        raise ValueError("frozen dispatch is not UTF-8 text") from error
    footer_expected = {"protocol": PROTOCOL, "run_dir": str(root), "run": run,
                       "role": role, "attempt": attempt, "dispatch_id": dispatch_id,
                       "reports": managed["reports"],
                       "primary_report": managed["primary_report"],
                       "admission_file": managed["admission_file"]}
    if (identity != footer_expected
            or identity["primary_report"] != managed["primary_report"]
            or row.get("report_file") != managed["primary_report"]):
        raise ValueError("frozen footer or admitted report list changed")
    delivery_digest = (row.get("delivery") or {}).get("task_digest")
    if delivery_digest is not None and delivery_digest != managed["task_digest"]:
        raise ValueError("actual delivery digest differs from frozen dispatch")
    if require_fresh:
        validate_fresh_reports(root, managed["reports"])
    result = (managed, identity)
    return (*result, task) if include_snapshot else result


class CompletionService:
    """Completion boundary with policy-owned state/helper explicitly injected."""

    def __init__(self, directory, backend, store, workers, pool, identity_resolver=None):
        self.directory = Path(directory).resolve(strict=True)
        self.backend = backend
        self.store = store
        self.workers = workers
        self.pool = pool
        self.identity_resolver = identity_resolver

    def _admission(self, row, pending, role, attempt, dispatch_id, *, include_snapshot=False):
        managed = row.get("delivery", {}).get("managed")
        if not isinstance(managed, dict) or managed.get("protocol") != PROTOCOL:
            raise ValueError("attempt predates structured completion admission; transition collection required")
        if row.get("delivery", {}).get("task_digest") != managed.get("task_digest"):
            raise ValueError("actual delivery digest differs from frozen dispatch")
        return verify_admission(self.directory, managed, row, pending,
                                run=self.store.read()["run"], role=role, attempt=attempt,
                                dispatch_id=dispatch_id, include_snapshot=include_snapshot)

    def _load_context(self, role, attempt, dispatch_id, *, allow_unknown_native=False,
                      use_reconciled_native=False, reconciliation_id=None,
                      reconciliation_proof=None,
                      include_snapshot=False):
        state = self.store.read()
        registry = self.store.registry()
        rows = [row for row in registry["workers"] if row.get("role") == role
                and row.get("attempt") == attempt and row.get("disposition") == "active"]
        if len(rows) != 1:
            raise ValueError("completion requires one current active attempt")
        row = rows[0]
        delivery = row.get("delivery") or {}
        reconciliation = delivery.get("native_reconciliation")
        reconciled = (isinstance(reconciliation, dict)
                      and reconciliation.get("state") == "committed"
                      and reconciliation.get("native_thread_id") == delivery.get("reconciled_native_thread_id")
                      and reconciliation.get("native_turn_id") == delivery.get("reconciled_native_turn_id")
                      and reconciliation.get("source") == "thread/turns/list full limit=1")
        staged = (isinstance(reconciliation, dict)
                  and reconciliation.get("state") == "staged"
                  and reconciliation.get("proof_id") == reconciliation_id
                  and reconciliation.get("source") == "thread/turns/list full limit=1"
                  and (reconciliation_proof is None
                       or reconciliation == reconciliation_proof))
        if reconciled and not allow_unknown_native:
            use_reconciled_native = True
        if use_reconciled_native and not (reconciled or staged):
            raise ValueError("audited reconciliation proof is not committed or explicitly staged")
        if delivery.get("dispatch_id") != dispatch_id:
            raise ValueError("completion dispatch identity mismatch")
        if not self.pool:
            raise ValueError("legacy attempt has no managed role-pool evidence")
        slot = self.pool.read()["roles"].get(role, {})
        pending = slot.get("pending_task") or {}
        admission = self._admission(row, pending, role, attempt, dispatch_id,
                                    include_snapshot=include_snapshot)
        managed, identity = admission[:2]
        terminal = self.backend.command("get", row["terminal"])
        if (not self.pool.owns(self.directory, role, terminal)
                or pending.get("run") != state["run"] or pending.get("attempt") != attempt
                or pending.get("task_file") != row.get("task_file")
                or terminal.get("parent") != state["coordinator"] or terminal.get("state") != "live"):
            raise ValueError("current lease, pending task, worker instance, or immutable owner mismatch")
        binding = state["roles"][role]
        native_thread = (reconciliation.get("native_thread_id") if use_reconciled_native
                         else delivery.get("native_thread_id"))
        native_turn = (reconciliation.get("native_turn_id") if use_reconciled_native
                       else delivery.get("native_turn_id"))
        if allow_unknown_native:
            preflight = delivery.get("native_preflight")
            native_thread = (preflight.get("native_thread_id")
                             if isinstance(preflight, dict) else None)
        if self.identity_resolver:
            observed_thread = self.identity_resolver(role, terminal, native_thread)
        elif ("--session-id" in (terminal.get("foreground") or {}).get("argv", [])
              and hasattr(self.backend, "launch_thread_identity")):
            observed_thread = self.backend.launch_thread_identity(
                terminal, binding.get("launch_token"), expected=native_thread)
        else:
            observed_thread = self.backend.thread_identity(terminal)
        if (binding.get("terminal") != row["terminal"] or binding.get("thread_id") != native_thread
                or binding.get("status") != "verified" or (not native_turn and not allow_unknown_native)
                or observed_thread != native_thread):
            raise ValueError("managed native thread/turn evidence is unavailable")
        parent = self.backend.command("get", state["coordinator"])
        expected_parent = self.pool.descriptor["coordinator_thread"]
        parent_native = (self.identity_resolver(None, parent, expected_parent)
                         if self.identity_resolver else self.backend.thread_identity(parent))
        if parent.get("state") != "live" or parent_native != expected_parent:
            raise ValueError("frozen Coordinator native identity is not live")
        effective = dict(delivery)
        if use_reconciled_native:
            effective.update(native_thread_id=native_thread, native_turn_id=native_turn)
        result = {"state": state, "row": row, "delivery": effective,
                  "stored_delivery": delivery, "terminal": terminal,
                  "parent": parent, "managed": managed, "identity": identity,
                  "pending": pending}
        if include_snapshot:
            result["dispatch_snapshot"] = admission[2]
        return result

    def _native(self, context):
        latest = self.backend.latest_turn(context["delivery"]["native_thread_id"])
        if not latest or latest.get("id") != context["delivery"]["native_turn_id"]:
            raise ValueError("latest native turn differs from the admitted turn")
        return latest

    def _completion_guard(self, role):
        value = self.pool.read()["roles"].get(role, {}).get("completion_guard")
        return value if isinstance(value, dict) else None

    def _write_completion_guard(self, role, guard):
        value = self.pool.read()
        slot = value["roles"].get(role, {})
        prior = slot.get("completion_guard")
        if prior is not None and prior != guard:
            raise ValueError("another unresolved completion transition reserves this role")
        slot["completion_guard"] = copy.deepcopy(guard)
        value["roles"][role] = slot
        self.pool.write(value)

    def _clear_completion_guard(self, role, guard_id):
        value = self.pool.read()
        slot = value["roles"].get(role, {})
        guard = slot.get("completion_guard") or {}
        if guard.get("guard_id") != guard_id:
            raise ValueError("completion transition guard changed before release")
        slot.pop("completion_guard", None)
        value["roles"][role] = slot
        self.pool.write(value)

    @staticmethod
    def _confirmed_delivery(delivery):
        receipt = validate_send_result(delivery.get("receipt"))
        return (delivery.get("state") == "started" and receipt is not None
                and receipt["started"] is True)

    def notify(self, role, attempt, dispatch_id, verdict):
        if not isinstance(verdict, str) or not verdict or "\n" in verdict or len(verdict) > 80:
            raise ValueError("notification verdict must be one short line")
        if not self.pool:
            raise ValueError("legacy attempts cannot use managed notification")
        with self.pool.guard():
            context = self._load_context(role, attempt, dispatch_id)
            if not self._confirmed_delivery(context["delivery"]):
                return {"decision": "blocked", "reason": "task delivery is not confirmed"}
            latest = self._native(context)
            if latest["status"] not in {"inProgress", "completed"}:
                return {"decision": "blocked", "reason": "admitted native turn is not eligible"}
            parent_status = _status(context["parent"])
            if parent_status not in {"idle", "working"}:
                return {"decision": "deferred", "reason": "Coordinator is not conditionally sendable"}
            reports = _reports(self.directory, context["managed"]["reports"])
            receipts = self.directory / "completion-receipts"
            try:
                receipts.mkdir(mode=0o700)
            except FileExistsError:
                if receipts.is_symlink() or not receipts.is_dir():
                    raise ValueError("completion receipt directory is unsafe")
            # Also sync the safe pre-existing branch: a previous process may
            # have died between mkdir and its parent-directory fsync.
            _fsync_directory(self.directory)
            receipt = receipts / f"{role}-{attempt}.json"
            lock = os.open(str(receipt) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if receipt.exists():
                    try:
                        prior = json.loads(receipt.read_text())
                    except (OSError, json.JSONDecodeError):
                        prior = {"state": "corrupt"}
                    return {"decision": "already_claimed", "receipt": prior,
                            "receipt_file": str(receipt)}
                record = {"schema_version": 2, "protocol": PROTOCOL, "state": "dispatching",
                          "claimed_at": _now(), "run_dir": str(self.directory),
                          "run": context["state"]["run"], "role": role, "attempt": attempt,
                          "dispatch_id": dispatch_id, "terminal": context["row"]["terminal"],
                          "created_ms": context["terminal"].get("created_ms"),
                          "native_thread_id": context["delivery"]["native_thread_id"],
                          "native_turn_id": context["delivery"]["native_turn_id"],
                          "reports": reports}
                _atomic_json(receipt, record)
                advisory = (f"{context['state']['run']} {role} attempt {attempt}: {verdict}; "
                            f"report {reports[0]['path']}")
                try:
                    raw = self.backend.command("send", "--if", parent_status,
                                               context["state"]["coordinator"], advisory)
                except BaseException as error:
                    if isinstance(error, (KeyboardInterrupt, SystemExit)):
                        raise
                    record.update(state="unknown", updated_at=_now(), error=str(error))
                    _atomic_json(receipt, record)
                    return {"decision": "unknown", "receipt_file": str(receipt), "receipt": record}
                result = validate_send_result(raw)
                if result is None:
                    record.update(state="unknown", updated_at=_now(), receipt=raw)
                    decision = "unknown"
                else:
                    record.update(state="sent", updated_at=_now(), receipt=result)
                    decision = "sent"
                _atomic_json(receipt, record)
                return {"decision": decision, "receipt_file": str(receipt), "receipt": record}
            finally:
                os.close(lock)

    def _reconcile(self, context, expected_turn, report_digests):
        delivery = context["delivery"]
        baseline_row = copy.deepcopy(context["row"])
        if (delivery.get("native_capture") != "unknown"
                or delivery.get("native_thread_id") or delivery.get("native_turn_id")
                or delivery.get("initial_launch") is True):
            raise ValueError("only an unknown reuse capture is eligible for audited reconciliation")
        receipt = validate_send_result(delivery.get("receipt"))
        if delivery.get("state") != "started" or not receipt or receipt["started"] is not True:
            raise ValueError("audited reconciliation requires a strict confirmed business receipt")
        binding = context["state"]["roles"][context["row"]["role"]]
        preflight = delivery.get("native_preflight")
        thread_id = (preflight.get("native_thread_id")
                     if isinstance(preflight, dict) else None)
        if not thread_id or type(expected_turn) is not str or not expected_turn:
            raise ValueError("audited reconciliation requires saved preflight thread and exact turn")
        if binding.get("thread_id") != thread_id:
            raise ValueError("audited reconciliation binding differs from saved preflight")
        if self.identity_resolver:
            observed = self.identity_resolver(context["row"]["role"], context["terminal"], thread_id)
        elif ("--session-id" in (context["terminal"].get("foreground") or {}).get("argv", [])
              and hasattr(self.backend, "launch_thread_identity")):
            binding = context["state"]["roles"][context["row"]["role"]]
            observed = self.backend.launch_thread_identity(
                context["terminal"], binding.get("launch_token"), expected=thread_id)
        else:
            observed = self.backend.thread_identity(context["terminal"])
        if observed != thread_id:
            raise ValueError("audited reconciliation native owner changed")
        readiness, core = _core_readiness(context["terminal"])
        if readiness != "ready":
            raise ValueError(f"audited reconciliation requires ready Core terminal, got {core!r}")
        proof = self.backend.latest_turn_full(thread_id)
        if proof.get("id") != expected_turn or proof.get("status") != "completed":
            raise ValueError("audited reconciliation requires the current completed expected turn")
        snapshot = context["dispatch_snapshot"]
        frozen = snapshot["data"]
        native = proof["user_input"].encode()
        if native == frozen:
            conversion = "exact"
        elif frozen.endswith(b"\n") and native == frozen[:-1]:
            conversion = "removed_one_trailing_lf"
        else:
            raise ValueError("native user input does not equal the frozen dispatch")
        reports = _reports(self.directory, context["managed"]["reports"])
        if [item["digest"] for item in reports] != list(report_digests or []):
            raise ValueError("audited reconciliation requires exact current report digests")
        # Reobserve external facts as late as possible before publishing a
        # staged proof.  It remains inert until this same explicit accept marks
        # the attempt reusable and commits it.
        fresh = self._load_context(context["row"]["role"], context["row"]["attempt"],
                                   delivery["dispatch_id"], allow_unknown_native=True,
                                   include_snapshot=True)
        fresh_reports = _reports(self.directory, fresh["managed"]["reports"])
        if (fresh["row"] != baseline_row
                or [item["digest"] for item in fresh_reports] != list(report_digests or [])
                or fresh["dispatch_snapshot"]["data"] != frozen
                or fresh["stored_delivery"] != context["stored_delivery"]
                or fresh["pending"] != context["pending"]):
            raise ValueError("reconciliation facts changed before proof staging")
        path = self.directory / "workers.json"
        proof_id = str(uuid.uuid4())
        proved_at = _now()
        with self.workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"] if row.get("role") == context["row"]["role"]
                    and row.get("attempt") == context["row"]["attempt"]
                    and row.get("disposition") == "active"]
            current_delivery = rows[0].get("delivery", {}) if len(rows) == 1 else {}
            current_task = _read_regular(self.directory, context["managed"]["task_file"],
                                         include_data=True)
            current_pending = self.pool.read()["roles"].get(context["row"]["role"], {}).get("pending_task") or {}
            if (len(rows) != 1 or rows[0] != baseline_row
                    or current_delivery != context["stored_delivery"]
                    or current_delivery.get("native_capture") != "unknown"
                    or current_delivery.get("managed") != context["managed"]
                    or current_delivery.get("task_digest") != context["managed"]["task_digest"]
                    or current_pending != context["pending"]
                    or current_task["digest"] != context["managed"]["task_digest"]
                    or current_task["data"] != frozen
                    or current_task["identity"] != snapshot["identity"]):
                raise ValueError("reconciliation target changed")
            current_terminal = self.backend.command("get", baseline_row["terminal"])
            expected_created = context["terminal"].get("created_ms")
            if self.identity_resolver:
                current_thread = self.identity_resolver(
                    context["row"]["role"], current_terminal, thread_id)
            elif ("--session-id" in (current_terminal.get("foreground") or {}).get("argv", [])
                  and hasattr(self.backend, "launch_thread_identity")):
                current_thread = self.backend.launch_thread_identity(
                    current_terminal, binding.get("launch_token"), expected=thread_id)
            else:
                current_thread = self.backend.thread_identity(current_terminal)
            if (current_terminal.get("address") != baseline_row["terminal"]
                    or current_terminal.get("state") != "live"
                    or current_terminal.get("parent") != context["state"]["coordinator"]
                    or type(expected_created) is not int
                    or current_terminal.get("created_ms") != expected_created
                    or not self.pool.owns(
                        self.directory, context["row"]["role"], current_terminal)
                    or current_thread != thread_id):
                raise ValueError(
                    "reconciliation worker instance or native owner changed before proof staging")
            fresh_readiness, fresh_core = _core_readiness(current_terminal)
            latest = self.backend.latest_turn(thread_id)
            if (fresh_readiness != "ready" or not latest
                    or latest.get("id") != expected_turn
                    or latest.get("status") != "completed"):
                raise ValueError(
                    f"reconciliation external facts changed before proof staging: {fresh_core!r}")
            staging_snapshot = {
                "schema_version": 1,
                "row": copy.deepcopy(baseline_row),
                "pending": copy.deepcopy(current_pending),
                "managed": copy.deepcopy(context["managed"]),
                "task_digest": current_task["digest"],
                "task_identity": list(current_task["identity"]),
            }
            proof_record = {
                "source": "thread/turns/list full limit=1", "state": "staged",
                "proof_id": proof_id, "proved_at": proved_at,
                "native_thread_id": thread_id, "native_turn_id": expected_turn,
                "payload_digest": _digest(native), "conversion": conversion,
                "staging_snapshot": staging_snapshot,
            }
            rows[0]["delivery"]["native_reconciliation"] = proof_record
            registry["revision"] = registry.get("revision", 0) + 1
            self.workers._write_json(path, registry)
        return proof_record

    def _commit_reconciliation(self, role, attempt, dispatch_id, proof_id, guard):
        path = self.directory / "workers.json"
        with self.workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"] if row.get("role") == role
                    and row.get("attempt") == attempt and row.get("disposition") == "reusable"]
            current = rows[0] if len(rows) == 1 else {}
            expected = copy.deepcopy(guard.get("row"))
            updated_at = current.get("updated_at")
            if isinstance(expected, dict):
                expected.update(disposition="reusable", updated_at=updated_at)
            if (len(rows) != 1 or type(updated_at) is not str or not updated_at
                    or current != expected
                    or current.get("delivery", {}).get("dispatch_id") != dispatch_id):
                raise ValueError("accepted reconciliation target changed before commit")
            delivery = current["delivery"]
            proof = delivery.get("native_reconciliation") or {}
            if proof.get("state") != "staged" or proof.get("proof_id") != proof_id:
                raise ValueError("staged reconciliation proof changed before commit")
            proof.update(state="committed", committed_at=_now())
            delivery.update(reconciled_native_thread_id=proof["native_thread_id"],
                            reconciled_native_turn_id=proof["native_turn_id"])
            registry["revision"] = registry.get("revision", 0) + 1
            self.workers._write_json(path, registry)

    def _prepare_completion_guard(self, context, proof_record, report_digests):
        task = _read_regular(self.directory, context["managed"]["task_file"], include_data=True)
        proof = context["stored_delivery"].get("native_reconciliation") or {}
        staging = proof_record.get("staging_snapshot") or {}
        staged_row = copy.deepcopy(staging.get("row"))
        if isinstance(staged_row, dict):
            staged_delivery = staged_row.get("delivery")
            if isinstance(staged_delivery, dict):
                staged_delivery["native_reconciliation"] = copy.deepcopy(proof_record)
        guard = {"schema_version": 1, "guard_id": str(uuid.uuid4()),
                 "state": "release_pending", "run": context["state"]["run"],
                 "coordinator": context["state"]["coordinator"],
                 "run_dir": str(self.directory), "role": context["row"]["role"],
                 "attempt": context["row"]["attempt"],
                 "dispatch_id": context["delivery"]["dispatch_id"],
                 "terminal": context["row"]["terminal"],
                 "created_ms": context["terminal"].get("created_ms"),
                 "proof_id": proof_record["proof_id"],
                 "native_thread_id": proof_record["native_thread_id"],
                 "native_turn_id": proof_record["native_turn_id"],
                 "delivery": copy.deepcopy(context["stored_delivery"]),
                 "row": copy.deepcopy(context["row"]),
                 "pending": copy.deepcopy(context["pending"]),
                 "managed": copy.deepcopy(context["managed"]),
                 "task_file": context["row"].get("task_file"),
                 "request_digest": context["row"].get("request_digest"),
                 "report_file": context["row"].get("report_file"),
                 "task_digest": task["digest"], "task_identity": list(task["identity"]),
                 "report_digests": list(report_digests), "prepared_at": _now()}
        if type(guard["created_ms"]) is not int:
            raise ValueError("reconciliation transition requires a stable worker instance")
        path = self.directory / "workers.json"
        with self.workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"]
                    if row.get("role") == context["row"]["role"]
                    and row.get("attempt") == context["row"]["attempt"]
                    and row.get("disposition") == "active"]
            current_row = rows[0] if len(rows) == 1 else None
            slot = self.pool.read()["roles"].get(context["row"]["role"], {})
            if (proof != proof_record
                    or proof_record.get("state") != "staged"
                    or proof_record.get("proof_id") is None
                    or staging.get("schema_version") != 1
                    or current_row != staged_row
                    or context["row"] != staged_row
                    or context["stored_delivery"] != staged_row.get("delivery", {})
                    or staging.get("pending") != context["pending"]
                    or staging.get("managed") != context["managed"]
                    or staging.get("task_digest") != task["digest"]
                    or staging.get("task_identity") != list(task["identity"])
                    or slot.get("current_directory") != str(self.directory)
                    or slot.get("current_run") != context["state"]["run"]
                    or slot.get("terminal") != context["row"]["terminal"]
                    or slot.get("pending_task") != staging.get("pending")):
                raise ValueError("reconciliation transition owner or staged proof changed")
            self._write_completion_guard(context["row"]["role"], guard)
        return guard

    def _resume_completion_guard(self, role, attempt, dispatch_id, expected_turn,
                                 expected_digests):
        guard = self._completion_guard(role)
        state = self.store.read()
        if (not guard or guard.get("schema_version") != 1
                or guard.get("run_dir") != str(self.directory)
                or guard.get("run") != state["run"] or guard.get("coordinator") != state["coordinator"]
                or guard.get("role") != role or guard.get("attempt") != attempt
                or guard.get("dispatch_id") != dispatch_id
                or guard.get("native_turn_id") != expected_turn
                or guard.get("report_digests") != list(expected_digests or [])):
            raise ValueError("explicit recovery does not match the completion transition guard")
        registry = self.store.registry()
        rows = [row for row in registry["workers"] if row.get("role") == role
                and row.get("attempt") == attempt
                and row.get("disposition") in {"active", "reusable"}]
        if len(rows) != 1:
            raise ValueError("completion transition has no unique retained attempt")
        row = rows[0]
        slot = self.pool.read()["roles"].get(role, {})
        terminal = self.backend.command("get", guard["terminal"])
        parent = self.backend.command("get", state["coordinator"])
        binding = state["roles"][role]
        expected_parent = self.pool.descriptor["coordinator_thread"]
        parent_native = (self.identity_resolver(None, parent, expected_parent)
                         if self.identity_resolver else self.backend.thread_identity(parent))
        if (slot.get("completion_guard") != guard
                or slot.get("current_directory") != str(self.directory)
                or slot.get("current_run") != state["run"]
                or slot.get("terminal") != guard["terminal"]
                or row.get("terminal") != guard["terminal"]
                or row.get("task_file") != guard.get("task_file")
                or row.get("request_digest") != guard.get("request_digest")
                or row.get("report_file") != guard.get("report_file")
                or binding.get("terminal") != guard["terminal"]
                or binding.get("thread_id") != guard["native_thread_id"]
                or binding.get("status") != "verified"
                or type(terminal.get("created_ms")) is not int
                or terminal.get("created_ms") != guard.get("created_ms")
                or terminal.get("state") != "live"
                or terminal.get("parent") != state["coordinator"]
                or parent.get("state") != "live"
                or parent_native != expected_parent
                or not self.pool.owns(self.directory, role, terminal)
                or (row.get("disposition") == "active"
                    and slot.get("pending_task") != guard["pending"])
                or (row.get("disposition") == "reusable"
                    and slot.get("pending_task") is not None
                    and slot.get("pending_task") != guard["pending"])):
            raise ValueError("completion transition owner, lease, or worker instance changed")
        observed = (self.identity_resolver(role, terminal, guard["native_thread_id"])
                    if self.identity_resolver else self.backend.thread_identity(terminal))
        readiness, core = _core_readiness(terminal)
        latest = self.backend.latest_turn(guard["native_thread_id"])
        reports = _reports(self.directory, guard["managed"]["reports"])
        task = _read_regular(self.directory, guard["task_file"], include_data=True)
        verify_admission(self.directory, guard["managed"], row, guard["pending"],
                         run=state["run"], role=role, attempt=attempt,
                         dispatch_id=dispatch_id, include_snapshot=True)
        if (observed != guard["native_thread_id"] or readiness != "ready"
                or not latest or latest.get("id") != expected_turn
                or latest.get("status") != "completed"
                or [item["digest"] for item in reports] != guard["report_digests"]
                or task["digest"] != guard["task_digest"]
                or list(task["identity"]) != guard["task_identity"]):
            raise ValueError(f"completion transition facts changed before recovery: {core!r}")
        proof = row.get("delivery", {}).get("native_reconciliation") or {}
        committed = (proof.get("state") == "committed"
                     and proof.get("proof_id") == guard["proof_id"]
                     and row["delivery"].get("reconciled_native_thread_id") == guard["native_thread_id"]
                     and row["delivery"].get("reconciled_native_turn_id") == expected_turn)
        if committed:
            if slot.get("pending_task") is not None:
                raise ValueError("committed completion transition still has a pending task")
            expected_delivery = copy.deepcopy(guard["delivery"])
            expected_proof = expected_delivery.get("native_reconciliation") or {}
            committed_at = proof.get("committed_at")
            if type(committed_at) is not str or not committed_at:
                raise ValueError("committed reconciliation timestamp is invalid")
            expected_proof.update(state="committed", committed_at=committed_at)
            expected_delivery.update(
                reconciled_native_thread_id=guard["native_thread_id"],
                reconciled_native_turn_id=expected_turn)
            expected_row = copy.deepcopy(guard.get("row"))
            updated_at = row.get("updated_at")
            if isinstance(expected_row, dict):
                expected_row.update(disposition="reusable", updated_at=updated_at,
                                    delivery=expected_delivery)
            if (type(updated_at) is not str or not updated_at or row != expected_row):
                raise ValueError("committed reconciliation delivery tuple changed")
        else:
            if row.get("disposition") == "active":
                expected_row = guard.get("row")
            else:
                expected_row = copy.deepcopy(guard.get("row"))
                updated_at = row.get("updated_at")
                if isinstance(expected_row, dict):
                    expected_row.update(disposition="reusable", updated_at=updated_at)
                if type(updated_at) is not str or not updated_at:
                    expected_row = None
            if row != expected_row or row.get("delivery") != guard["delivery"]:
                raise ValueError("completion transition delivery tuple changed")
            if row["disposition"] == "active":
                if slot.get("pending_task") != guard["pending"]:
                    raise ValueError("completion transition pending tuple changed")
                self.workers.mark_worker(self.directory / "workers.json", state["run"],
                                         state["coordinator"], guard["terminal"], "reusable")
            elif slot.get("pending_task") == guard["pending"]:
                # mark_worker already made the registry row reusable but its
                # separate pool pending-clear write did not become durable.
                # Complete only that missing local write under the existing
                # pool guard; no task or advisory is repeated.
                self.pool.task_state(role, None)
            self._commit_reconciliation(role, attempt, dispatch_id, guard["proof_id"], guard)
        self._clear_completion_guard(role, guard["guard_id"])
        return {"decision": "accepted", "terminal": guard["terminal"],
                "attempt": attempt, "dispatch_id": dispatch_id, "reports": reports,
                "native_status": "completed", "core_status": core,
                "business_verdict_checked": False, "disposition": "reusable"}

    def collect(self, role, attempt, dispatch_id, *, accept=False, expected_digests=None,
                reconcile_native_turn=None):
        if not self.pool:
            raise ValueError("legacy attempts cannot use managed collection")
        with self.pool.guard():
            guard = self._completion_guard(role)
            if guard:
                if not accept or not reconcile_native_turn:
                    raise ValueError("an unresolved completion transition requires exact explicit recovery")
                return self._resume_completion_guard(role, attempt, dispatch_id,
                                                     reconcile_native_turn, expected_digests)
            proof_record = None
            if reconcile_native_turn and not accept:
                raise ValueError("audited native reconciliation requires --accept")
            try:
                context = self._load_context(role, attempt, dispatch_id)
            except ValueError as error:
                if not reconcile_native_turn or "native thread/turn evidence" not in str(error):
                    raise
                context = self._load_context(role, attempt, dispatch_id,
                                             allow_unknown_native=True,
                                             include_snapshot=True)
                proof = self._reconcile(context, reconcile_native_turn, expected_digests)
                proof_record = copy.deepcopy(proof)
                context = self._load_context(role, attempt, dispatch_id,
                                             use_reconciled_native=True,
                                             reconciliation_id=proof_record["proof_id"],
                                             reconciliation_proof=proof_record)
            else:
                if reconcile_native_turn:
                    admitted = context["delivery"].get("native_turn_id")
                    if admitted != reconcile_native_turn:
                        raise ValueError("explicit reconciliation turn differs from admitted native turn")
                    raise ValueError("attempt is not eligible for audited reconciliation")
            delivery = context["delivery"]
            if not self._confirmed_delivery(delivery):
                return {"decision": "blocked", "reason": "task delivery is not confirmed"}
            readiness, core = _core_readiness(context["terminal"])
            if readiness == "blocked":
                return {"decision": "blocked", "reason": f"Core terminal is not reusable: {core!r}"}
            native = self._native(context)["status"]
            if native != "completed":
                if native == "inProgress":
                    return {"decision": "wait", "native_status": native, "core_status": core}
                return {"decision": "blocked", "reason": f"native turn ended as {native}"}
            if readiness == "wait":
                return {"decision": "wait", "native_status": native, "core_status": core}
            reports = _reports(self.directory, context["managed"]["reports"])
            digests = [item["digest"] for item in reports]
            result = {"decision": "ready", "terminal": context["row"]["terminal"],
                      "attempt": attempt, "dispatch_id": dispatch_id, "reports": reports,
                      "native_status": native, "core_status": core,
                      "business_verdict_checked": False}
            if not accept:
                return result
            if list(expected_digests or []) != digests:
                return {**result, "decision": "blocked", "reason": "report digests were not confirmed"}
            registry_path = self.directory / "workers.json"
            with self.workers._registry_lock(registry_path):
                final = self._load_context(
                    role, attempt, dispatch_id,
                    use_reconciled_native=proof_record is not None,
                    reconciliation_id=(proof_record or {}).get("proof_id"),
                    reconciliation_proof=proof_record)
                final_readiness, final_core = _core_readiness(final["terminal"])
                final_native = self._native(final)["status"]
                final_reports = _reports(self.directory, final["managed"]["reports"])
                if (final_readiness != "ready" or final_native != "completed"
                        or [item["digest"] for item in final_reports] != digests):
                    return {**result, "decision": "blocked",
                            "reason": "attempt readiness or reports changed before accept",
                            "core_status": final_core, "native_status": final_native}
            # Core/native are external and cannot be atomically locked with mark_worker;
            # a durable pool guard blocks task/handoff/model paths before the local
            # reusable transition can clear pending task evidence.
            guard = (self._prepare_completion_guard(final, proof_record, digests)
                     if proof_record is not None else None)
            if proof_record is not None:
                return self._resume_completion_guard(
                    role, attempt, dispatch_id, reconcile_native_turn, digests)
            marked = self.workers.mark_worker(registry_path, final["state"]["run"],
                                              final["state"]["coordinator"],
                                              final["row"]["terminal"], "reusable")
            return {**result, "decision": "accepted", "disposition": marked["disposition"]}
