"""Coordinator-thread/workspace role leases, independent of business runs."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from agent_model_transport import local_thread

_LOCKS = {}
_HELD = threading.local()
ROLES = {"research", "document", "scope", "developer", "reviewer", "tester"}


@contextmanager
def control_lock(path):
    """Reentrant within one thread, flock-exclusive between CLI processes."""
    import fcntl
    key = (os.getpid(), str(Path(path).resolve()))
    mutex = _LOCKS.setdefault(key, threading.RLock())
    with mutex:
        held = getattr(_HELD, "paths", set())
        _HELD.paths = held
        if key in held:
            yield
            return
        fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            held.add(key)
            yield
        finally:
            held.discard(key)
            os.close(fd)


def atomic_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=".role-pool.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def workspace_of(directory):
    request = Path(directory) / "request.md"
    if not request.exists():
        return None
    matches = re.findall(r"(?im)^\s*(?:[-*]\s*)?(?:target\s+)?workspace\s*:\s*(.+)$", request.read_text())
    values = {str(Path(value.strip().strip('`"')).resolve()) for value in matches}
    return next(iter(values)) if len(values) == 1 else None


def scope_of(directory, workspace=None):
    directory = Path(directory).resolve()
    path = directory / "coordinator.json"
    if not path.exists():
        if workspace is not None:
            raise ValueError("role pool requires frozen coordinator.json")
        return None
    coordinator = json.loads(path.read_text())
    registry = json.loads((directory / "workers.json").read_text())
    if coordinator.get("address") != registry.get("coordinator"):
        raise ValueError("frozen Coordinator and registry disagree")
    thread = str(uuid.UUID(coordinator["thread_id"]))
    recorded = workspace_of(directory)
    workspace = str(Path(workspace).resolve()) if workspace else recorded
    if not workspace or (recorded and workspace != recorded):
        raise ValueError("role pool requires an unambiguous frozen Workspace")
    return {"coordinator_thread": thread, "workspace": workspace}


def init_pool(directory, workspace=None):
    scope = scope_of(directory, workspace)
    if scope is None:
        return None  # Explicitly preserve old context-free API fixtures/runs.
    root = Path(os.environ.get("OPCFLOW_ROLE_POOL_ROOT", str(Path(tempfile.gettempdir()) /
                                                          f"herdr-flow-role-pools-{os.getuid()}")))
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError("role pool root must be an owned private directory")
    pool_id = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    descriptor = {"id": pool_id, "path": str((root / (pool_id + ".json")).resolve()), **scope}
    pool = RolePool(descriptor)
    directory = Path(directory).resolve()
    registry = json.loads((directory / "workers.json").read_text())
    with pool.guard():
        if pool.path.exists():
            value = pool.read()
        else:
            value = {"schema_version": 1, "id": pool_id, **scope,
                     "revision": 0, "runs": [], "roles": {}, "events": []}
        run = {"run": registry["run"], "directory": str(directory),
               "coordinator": registry["coordinator"]}
        if run not in value["runs"]:
            value["runs"].append(run)
            value["events"].append({"action": "run_registered", **run})
            pool.write(value)
    return descriptor


def for_run(directory):
    path = Path(directory) / "model-policy.json"
    if not path.exists():
        return None
    state = json.loads(path.read_text())
    descriptor = state.get("role_pool")
    if not descriptor:
        scope = scope_of(directory)
        if scope:
            root = Path(os.environ.get("OPCFLOW_ROLE_POOL_ROOT", str(Path(tempfile.gettempdir()) /
                                                                   f"herdr-flow-role-pools-{os.getuid()}")))
            pool_id = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
            path = root / (pool_id + ".json")
            if path.exists():
                descriptor = {"id": pool_id, "path": str(path.resolve()), **scope}
    return RolePool(descriptor) if descriptor else None


class RolePool:
    def __init__(self, descriptor):
        self.descriptor = descriptor
        self.path = Path(descriptor["path"])

    def guard(self):
        return control_lock(self.path)

    def read(self):
        value = json.loads(self.path.read_text())
        if any(value.get(key) != self.descriptor.get(key) for key in
               ("id", "coordinator_thread", "workspace")) or value.get("schema_version") != 1:
            raise ValueError("role pool scope identity mismatch")
        return value

    def write(self, value):
        value["revision"] += 1
        atomic_json(self.path, value)

    def scan(self, run, coordinator, hc, identify=local_thread, validate_role=None):
        if identify(hc("get", coordinator)) != self.descriptor["coordinator_thread"]:
            raise ValueError("current Coordinator thread does not own this role pool")
        value = self.read()
        listing = hc("ls", "--all")
        terminals, errors = [], []
        directories = {Path(item["directory"]) for item in value["runs"]}
        allowed_parents = {item["coordinator"] for item in value["runs"]}
        for item in listing.get("terminals", []):
            if item.get("state") != "live" or item.get("parent") not in allowed_parents:
                continue
            terminal = hc("get", item["address"])
            labels = terminal.get("labels") or {}
            if terminal.get("state") != "live" or labels.get("flow") != "herdr-simple":
                continue
            hints = set(directories)
            for raw in (labels.get("evidence_dir"), terminal.get("cwd")):
                if raw and (Path(raw) / "workers.json").exists():
                    hints.add(Path(raw))
            source = None
            other_scope = False
            for directory in hints:
                try:
                    registry = json.loads((directory / "workers.json").read_text())
                    if registry["run"] != labels.get("run"):
                        continue
                    scope = scope_of(directory)
                    if scope != {key: self.descriptor[key] for key in ("coordinator_thread", "workspace")}:
                        if scope:
                            other_scope = True
                        continue
                    if registry["run"] == labels.get("run"):
                        source = (directory.resolve(), registry)
                        break
                except (OSError, ValueError, KeyError):
                    continue
            if source is None:
                # Explicit workspace labels can safely exclude another scope.
                if other_scope or (labels.get("workspace") and str(Path(labels["workspace"]).resolve()) != self.descriptor["workspace"]):
                    continue
                errors.append(f"{item['address']}: unknown evidence/Workspace; explicit adoption required")
                continue
            role = labels.get("role")
            if validate_role:
                role, role_error = validate_role(terminal)
                if role_error:
                    errors.append(role_error)
                    continue
            if role not in ROLES:
                errors.append(f"{item['address']}: unknown logical role")
                continue
            if terminal.get("parent") != coordinator:
                errors.append(f"{item['address']}: immutable parent requires Coordinator transition reconciliation")
            status = terminal.get("status") or {}
            state = status.get("state") if isinstance(status, dict) else status
            program = terminal.get("foreground") or {}
            argv = program.get("argv") or []
            name = Path(argv[0]).name if argv else program.get("name")
            ready = state == "idle" or (state == "done" and isinstance(status, dict)
                and status.get("app") == "traecli" and not status.get("kind") and name in {"traex", "traecli"})
            directory, registry = source
            slot = value["roles"].get(role, {})
            terminals.append({"address": terminal["address"], "role": role, "parent": terminal["parent"],
                "stage": labels.get("stage"), "attempt": labels.get("attempt"), "status": state,
                "ready_for_reuse": ready, "template": terminal.get("template"),
                "source_run": slot.get("current_run", registry["run"]) if slot.get("terminal") == terminal["address"] else registry["run"],
                "source_run_dir": slot.get("current_directory", str(directory)) if slot.get("terminal") == terminal["address"] else str(directory),
                "origin_run": registry["run"], "origin_directory": str(directory)})
        by_role = {role: [row for row in terminals if row["role"] == role] for role in sorted(ROLES)}
        duplicates = {role: [row["address"] for row in rows] for role, rows in by_role.items() if len(rows) > 1}
        return {"schema_version": 1, "flow": "herdr-simple", "run": run, "coordinator": coordinator,
                "pool_id": self.descriptor["id"], "workers": terminals, "by_role": by_role,
                "duplicates": duplicates, "errors": errors}

    def check(self, run, coordinator, role, hc, identify=local_thread, validate_role=None):
        result = self.scan(run, coordinator, hc, identify, validate_role)
        if result["errors"] or result["duplicates"]:
            result["decision"] = "blocked"
        elif role is None:
            result["decision"] = "healthy"
        else:
            rows = result["by_role"][role]
            slot = self.read()["roles"].get(role, {})
            if not rows:
                result["decision"] = "wait" if slot.get("pending_task") else "launch"
            else:
                row = rows[0]
                result.update(terminal=row["address"], source_run=row["source_run"], source_run_dir=row["source_run_dir"],
                              cross_run=row["source_run"] != run)
                result["decision"] = "reuse" if row["ready_for_reuse"] and not slot.get("pending_task") else "wait"
            result["requested_role"] = role
        return result

    def claim(self, directory, role, row, hc):
        """Attach a collected worker to a new run, preserving origin labels."""
        directory = Path(directory).resolve()
        registry = json.loads((directory / "workers.json").read_text())
        value = self.read()
        slot = value["roles"].get(role, {})
        if slot.get("pending_task"):
            raise ValueError("role has an unresolved task; wait or collect it")
        same = slot.get("current_directory") == str(directory) and slot.get("terminal") == row["address"]
        handoff = slot.get("handoff_file") if same else None
        if not same:
            source_dir = Path(row["source_run_dir"])
            source = json.loads((source_dir / "workers.json").read_text())
            entries = [item for item in source["workers"] if item.get("role") == role and item.get("terminal") == row["address"]]
            if not entries or entries[-1].get("disposition") != "reusable":
                raise ValueError("source outcome not collected; mark reusable before cross-run attachment")
            previous_report = entries[-1].get("report_file")
            if not previous_report:
                names = {"research": "research.md", "scope": "scope-plan.md", "developer": "development.md",
                         "reviewer": "review.md", "tester": "test.md", "document": "document-report.md"}
                legacy_report = source_dir / names[role]
                previous_report = str(legacy_report) if legacy_report.is_file() else None
            if not previous_report or not Path(previous_report).is_file() or not Path(previous_report).stat().st_size:
                raise ValueError("source report is missing or empty; collect the source outcome first")
            packet = {"schema_version": 1, "id": str(uuid.uuid4()), "role": role,
                      "terminal": row["address"], "from_run": source["run"],
                      "from_directory": str(source_dir), "to_run": registry["run"],
                      "to_directory": str(directory), "pool_id": value["id"],
                      "source_registry_digest": hashlib.sha256((source_dir / "workers.json").read_bytes()).hexdigest(),
                      "previous_attempt": entries[-1]["attempt"], "previous_report": previous_report}
            if previous_report:
                packet["previous_report_digest"] = hashlib.sha256(Path(previous_report).read_bytes()).hexdigest()
            handoff = str(directory / f"worker-handoff-{role}-{packet['id']}.json")
            atomic_json(Path(handoff), packet)
            terminal = hc("get", row["address"])
            slot = {"terminal": row["address"], "created_ms": terminal.get("created_ms"),
                    "origin_run": row["origin_run"], "origin_directory": row["origin_directory"],
                    "current_run": registry["run"], "current_directory": str(directory),
                    "handoff_file": handoff, "pending_task": None}
            value["roles"][role] = slot
            value["events"].append({"action": "run_attached", **packet})
            self.write(value)
        return handoff

    def new_worker(self, directory, role, terminal):
        directory = Path(directory).resolve()
        registry = json.loads((directory / "workers.json").read_text())
        value = self.read()
        previous = value["roles"].get(role)
        if previous and previous.get("pending_task") and not (
            previous.get("current_directory") == str(directory)
            and previous["pending_task"].get("phase") == "launching"
        ):
            raise ValueError("unresolved role reservation")
        value["roles"][role] = {"terminal": terminal["address"], "created_ms": terminal.get("created_ms"),
            "origin_run": registry["run"], "origin_directory": str(directory),
            "current_run": registry["run"], "current_directory": str(directory),
            "pending_task": previous.get("pending_task") if previous else None}
        value["events"].append({"action": "worker_registered", "role": role, "terminal": terminal["address"]})
        self.write(value)

    def owns(self, directory, role, terminal):
        slot = self.read()["roles"].get(role, {})
        labels = terminal.get("labels") or {}
        return (slot.get("current_directory") == str(Path(directory).resolve())
                and slot.get("terminal") == terminal.get("address")
                and slot.get("origin_run") == labels.get("run")
                and (slot.get("created_ms") is None or slot["created_ms"] == terminal.get("created_ms")))

    def task_state(self, role, task):
        value = self.read()
        value["roles"][role]["pending_task"] = task
        self.write(value)

    def reserve_new(self, directory, role, operation_id):
        directory = Path(directory).resolve()
        registry = json.loads((directory / "workers.json").read_text())
        value = self.read()
        if value["roles"].get(role, {}).get("pending_task"):
            raise ValueError("role already has a pending operation")
        value["roles"][role] = {"terminal": None, "origin_run": registry["run"],
            "origin_directory": str(directory), "current_run": registry["run"],
            "current_directory": str(directory), "pending_task":
            {"phase": "launching", "operation_id": operation_id, "run": registry["run"]}}
        self.write(value)

    def release(self, directory, role, terminal, reason, dry_run=False):
        value = self.read()
        slot = value["roles"].get(role, {})
        if slot.get("current_directory") != str(Path(directory).resolve()):
            raise ValueError("only the current run can release this role lease")
        if terminal.get("state") != "finished":
            raise ValueError("release requires a verified finished terminal; no worker was killed")
        expected = slot.get("terminal")
        if expected and expected != terminal.get("address"):
            raise ValueError("release terminal differs from the recorded worker")
        if not expected:
            op = (slot.get("pending_task") or {}).get("operation_id")
            if not op or (terminal.get("labels") or {}).get("pool_operation") != op:
                raise ValueError("unknown launch must be matched by its operation label")
        slot["pending_task"] = None
        value["events"].append({"action": "lease_released", "role": role,
                                "terminal": terminal["address"], "reason": reason})
        if not dry_run:
            self.write(value)
