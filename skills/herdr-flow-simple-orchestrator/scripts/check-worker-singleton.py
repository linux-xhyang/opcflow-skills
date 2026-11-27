#!/usr/bin/env python3
"""Enforce one live Herdr worker per simple-flow run and logical role."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import fcntl
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any


FLOW = "herdr-simple"
ROLES = {"research", "document", "scope", "developer", "reviewer", "tester"}
DISPOSITIONS = {
    "active",
    "reusable",
    "reused",
    "completed",
    "superseded",
    "interrupted",
    "finished",
    "failed",
    "admission_failed",
}


def _hc(*args: str) -> Any:
    completed = subprocess.run(
        ["hc", *args, "--json"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"hc {' '.join(args)} failed: {message}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"hc {' '.join(args)} returned invalid JSON") from error


def _role_from_stage(stage: str | None) -> str | None:
    if not stage:
        return None
    if stage.startswith("scope-plan"):
        return "scope"
    if stage == "development" or stage.startswith("repair"):
        return "developer"
    if stage == "review" or stage.startswith("review-"):
        return "reviewer"
    if stage == "test" or stage.startswith("test-"):
        return "tester"
    if stage.startswith("research"):
        return "research"
    if stage.startswith("document"):
        return "document"
    return None


def _worker_role(terminal: dict[str, Any]) -> tuple[str | None, str | None]:
    labels = terminal.get("labels") or {}
    explicit = labels.get("role")
    derived = _role_from_stage(labels.get("stage"))
    if explicit is not None and explicit not in ROLES:
        return None, f"{terminal.get('address')}: invalid role label {explicit!r}"
    if explicit is not None and derived is not None and explicit != derived:
        return (
            None,
            f"{terminal.get('address')}: role {explicit!r} conflicts with "
            f"legacy stage {labels.get('stage')!r} ({derived!r})",
        )
    role = explicit or derived
    if role is None:
        return (
            None,
            f"{terminal.get('address')}: cannot map stage "
            f"{labels.get('stage')!r} to a logical role",
        )
    return role, None


def _status_state(terminal: dict[str, Any]) -> str | None:
    status = terminal.get("status")
    if isinstance(status, dict):
        value = status.get("state")
        return value if isinstance(value, str) else None
    return status if isinstance(status, str) else None


def _ready_for_reuse(terminal: dict[str, Any]) -> bool:
    state = _status_state(terminal)
    if state == "idle":
        return True
    if state != "done":
        return False
    status = terminal.get("status") or {}
    foreground = terminal.get("foreground") or {}
    argv = foreground.get("argv") or []
    program = Path(argv[0]).name if argv else foreground.get("name")
    return (isinstance(status, dict) and status.get("app") == "traecli"
            and not status.get("kind") and program in {"traex", "traecli"})


def _pool_for(directory):
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from agent_role_pool import for_run
    return for_run(directory)


def scan_workers(run: str, coordinator: str, run_dir=None) -> dict[str, Any]:
    """Return the authoritative live-worker view for one simple-flow run."""
    pool = _pool_for(run_dir) if run_dir else None
    if pool:
        with pool.guard():
            return pool.scan(run, coordinator, _hc, validate_role=_worker_role)
    listing = _hc("ls", "--all")
    addresses = [
        item.get("address")
        for item in listing.get("terminals", [])
        if item.get("state") == "live" and isinstance(item.get("address"), str)
    ]
    workers: list[dict[str, Any]] = []
    errors: list[str] = []
    for address in addresses:
        try:
            terminal = _hc("get", address)
        except RuntimeError as error:
            errors.append(str(error))
            continue
        if terminal.get("state") != "live":
            continue
        labels = terminal.get("labels") or {}
        if labels.get("flow") != FLOW or labels.get("run") != run:
            continue
        role, role_error = _worker_role(terminal)
        if role_error:
            errors.append(role_error)
            continue
        if terminal.get("parent") != coordinator:
            errors.append(
                f"{address}: parent {terminal.get('parent')!r} does not match "
                f"Coordinator {coordinator!r}"
            )
        workers.append(
            {
                "address": address,
                "role": role,
                "parent": terminal.get("parent"),
                "stage": labels.get("stage"),
                "attempt": labels.get("attempt"),
                "candidate_fingerprint": labels.get("candidate"),
                "status": _status_state(terminal),
                "ready_for_reuse": _ready_for_reuse(terminal),
                "template": terminal.get("template"),
            }
        )

    workers.sort(key=lambda item: (str(item["role"]), str(item["address"])))
    by_role = {
        role: [item for item in workers if item["role"] == role]
        for role in sorted(ROLES)
    }
    duplicates = {
        role: [item["address"] for item in items]
        for role, items in by_role.items()
        if len(items) > 1
    }
    return {
        "schema_version": 1,
        "flow": FLOW,
        "run": run,
        "coordinator": coordinator,
        "workers": workers,
        "by_role": by_role,
        "duplicates": duplicates,
        "errors": errors,
    }


def check_role(run: str, coordinator: str, role: str | None, run_dir=None) -> dict[str, Any]:
    pool = _pool_for(run_dir) if run_dir else None
    if pool:
        with pool.guard():
            return pool.check(run, coordinator, role, _hc, validate_role=_worker_role)
    result = scan_workers(run, coordinator)
    if role is None:
        result["decision"] = (
            "blocked" if result["duplicates"] or result["errors"] else "healthy"
        )
        return result

    matches = result["by_role"][role]
    result["requested_role"] = role
    if result["errors"] or len(matches) > 1:
        result["decision"] = "blocked"
    elif not matches:
        result["decision"] = "launch"
    elif matches[0]["ready_for_reuse"]:
        result["decision"] = "reuse"
        result["terminal"] = matches[0]["address"]
    else:
        result["decision"] = "wait"
        result["terminal"] = matches[0]["address"]
    return result


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@contextmanager
def _registry_lock(path: Path):
    # Lock a stable sidecar inode, never the JSON inode replaced by rename.
    descriptor = os.open(path.with_name(path.name + ".lock"),
                         os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)  # Also releases the lock after errors/crashes.


def _registry_transaction(function):
    @wraps(function)
    def locked(path: Path, *args, **kwargs):
        path = path.resolve()
        path.parent.mkdir(parents=False, exist_ok=True)
        pool = _pool_for(path.parent)
        with pool.guard() if pool else nullcontext():
            with _registry_lock(path):
                return function(path, *args, **kwargs)
    return locked


def _write_json(path: Path, payload: dict[str, Any], *, exclusive: bool = False) -> None:
    path.parent.mkdir(parents=False, exist_ok=True)
    if exclusive:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        return
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        stream = os.fdopen(descriptor, "w", encoding="utf-8")
        descriptor = -1
        with stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _new_registry(run: str, coordinator: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "flow": FLOW,
        "run": run,
        "coordinator": coordinator,
        "created_at": _now(),
        "revision": 0,
        "workers": [],
    }


def _load_registry(path: Path, run: str, coordinator: str) -> dict[str, Any]:
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"cannot read worker registry {path}: {error}") from error
    expected = (1, FLOW, run, coordinator)
    actual = (
        registry.get("schema_version"),
        registry.get("flow"),
        registry.get("run"),
        registry.get("coordinator"),
    )
    if actual != expected or not isinstance(registry.get("workers"), list):
        raise RuntimeError(f"worker registry identity does not match this run: {path}")
    revision = registry.get("revision", 0)
    if type(revision) is not int or revision < 0:
        raise RuntimeError(f"invalid worker registry revision: {path}")
    return registry


@_registry_transaction
def init_registry(path: Path, run: str, coordinator: str) -> dict[str, Any]:
    registry = _new_registry(run, coordinator)
    _write_json(path, registry, exclusive=True)
    return registry


@_registry_transaction
def record_worker(
    path: Path,
    run: str,
    coordinator: str,
    role: str,
    terminal_address: str,
    attempt: int,
    candidate_fingerprint: str | None,
    metadata=None,
) -> dict[str, Any]:
    pool = _pool_for(path.parent)
    scan = check_role(run, coordinator, role, run_dir=path.parent)
    matches = scan["by_role"][role]
    if scan["decision"] == "blocked" or len(matches) != 1:
        raise RuntimeError(
            f"cannot record {role}: singleton scan decision is {scan['decision']!r}"
        )
    if matches[0]["address"] != terminal_address:
        raise RuntimeError(
            f"cannot record {terminal_address}: live {role} is {matches[0]['address']}"
        )
    terminal = _hc("get", terminal_address)
    labels = terminal.get("labels") or {}
    if (terminal.get("state") != "live" or terminal.get("parent") != coordinator
            or labels.get("flow") != FLOW
            or (not pool and labels.get("run") != run)
            or (pool and not pool.owns(path.parent, role, terminal))):
        raise RuntimeError("worker identity changed before registration")
    if labels.get("role") != role or (not pool and str(labels.get("attempt")) != str(attempt)):
        raise RuntimeError(
            "new worker must have matching role and attempt labels before registration"
        )
    if role in {"reviewer", "tester"} and not candidate_fingerprint:
        raise RuntimeError(f"{role} registration requires a candidate fingerprint")

    registry = _load_registry(path, run, coordinator)
    prior_attempts = [
        item.get("attempt")
        for item in registry["workers"]
        if item.get("role") == role
    ]
    if any(not isinstance(value, int) or value < 1 for value in prior_attempts):
        raise RuntimeError(f"registry contains an invalid {role!r} attempt")
    expected_attempt = max(prior_attempts, default=0) + 1
    if attempt != expected_attempt:
        raise RuntimeError(
            f"{role} attempt must be {expected_attempt}, received {attempt}"
        )
    active = [
        item
        for item in registry["workers"]
        if item.get("role") == role
        and item.get("disposition") in {"active", "reusable"}
    ]
    if active:
        reusable_same = (
            len(active) == 1
            and active[0].get("terminal") == terminal_address
            and active[0].get("disposition") == "reusable"
        )
        if not reusable_same:
            raise RuntimeError(f"registry already reserves logical role {role!r}")
        if not _ready_for_reuse(terminal):
            raise RuntimeError("reuse registration requires a ready idle/done worker; "
                               "registry and prior attempt were not changed")
        active[0]["disposition"] = "reused"
        active[0]["updated_at"] = _now()

    entry = {
        "role": role,
        "terminal": terminal_address,
        "attempt": attempt,
        "candidate_fingerprint": candidate_fingerprint,
        "disposition": "active",
        "recorded_at": _now(),
    }
    if metadata:
        allowed = {"stage", "request_digest", "task_file", "report_file", "handoff_file"}
        if set(metadata) - allowed:
            raise RuntimeError("unknown task metadata field")
        entry.update(metadata)
    if pool:
        slot = pool.read()["roles"][role]
        entry.update(pool_id=pool.descriptor["id"], origin_run=slot["origin_run"],
                     source_run=slot["current_run"])
        if slot.get("handoff_file"):
            packet = json.loads(Path(slot["handoff_file"]).read_text())
            entry.update(source_run=packet["from_run"], source_run_dir=packet["from_directory"],
                         handoff_file=slot["handoff_file"])
        pool.task_state(role, {"run": run, "attempt": attempt, "phase": "recording", **(metadata or {})})
    registry["workers"].append(entry)
    registry["revision"] = registry.get("revision", 0) + 1
    _write_json(path, registry)
    if pool:
        pool.task_state(role, {"run": run, "attempt": attempt, "phase": "prepared", **(metadata or {})})
    return entry


@_registry_transaction
def send_worker(
    path: Path,
    run: str,
    coordinator: str,
    role: str,
    terminal_address: str,
    attempt: int,
    task_path: Path,
) -> dict[str, Any]:
    """Send one registered attempt, keeping uncertain deliveries reserved."""
    text = task_path.read_text(encoding="utf-8")
    if not text.strip():
        raise RuntimeError("worker task must not be empty")
    registry = _load_registry(path, run, coordinator)
    entries = [item for item in registry["workers"]
               if item.get("role") == role and item.get("terminal") == terminal_address
               and item.get("attempt") == attempt and item.get("disposition") == "active"]
    if len(entries) != 1:
        raise RuntimeError("send requires exactly one matching active attempt")
    entry = entries[0]
    if entry.get("delivery"):
        raise RuntimeError("delivery already attempted; inspect evidence before any retry")
    pool = _pool_for(path.parent)
    scan = check_role(run, coordinator, role, run_dir=path.parent)
    if scan["decision"] == "blocked":
        raise RuntimeError("singleton scan blocked delivery")
    if scan.get("terminal") != terminal_address:
        raise RuntimeError("registered worker does not match live singleton")
    terminal = _hc("get", terminal_address)
    labels = terminal.get("labels") or {}
    if (terminal.get("state") != "live" or terminal.get("parent") != coordinator
            or labels.get("flow") != FLOW or labels.get("role") != role
            or (not pool and (labels.get("run") != run or str(labels.get("attempt")) != str(attempt)))
            or (pool and not pool.owns(path.parent, role, terminal))):
        raise RuntimeError("worker identity changed before delivery")
    if not _ready_for_reuse(terminal):
        return {"decision": "wait", "terminal": terminal_address,
                "status": _status_state(terminal)}

    if (path.parent / "model-policy.json").exists():
        scripts = Path(__file__).resolve().parents[3] / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from agent_model_policy import assert_model_ready
        try:
            assert_model_ready(path.parent, role, terminal_address)
        except (ValueError, RuntimeError) as error:
            raise RuntimeError(str(error)) from error

    delivery = {"state": "dispatching", "attempted_at": _now(),
                "task_digest": "sha256:" + hashlib.sha256(text.encode()).hexdigest(),
                "observed_status": _status_state(terminal)}
    entry["delivery"] = delivery
    registry["revision"] = registry.get("revision", 0) + 1
    _write_json(path, registry)
    args = ["send"]
    if _status_state(terminal) == "idle":
        args.extend(["--if", "idle"])
    # Core 0.1.22 has no --if done. Normal send still refuses blocked
    # programs and waits for drafts. Never force, forge status, or restart.
    args.extend([terminal_address, text])
    try:
        result = _hc(*args)
    except (RuntimeError, OSError) as error:
        delivery.update(state="unknown", error=str(error), updated_at=_now())
        registry["revision"] += 1
        _write_json(path, registry)
        raise
    delivery.update(state="started" if result.get("started") is True else "unconfirmed",
                    receipt=result, updated_at=_now())
    registry["revision"] += 1
    _write_json(path, registry)
    return {"decision": "sent" if delivery["state"] == "started" else "verification_required",
            "terminal": terminal_address, "delivery": delivery}


@_registry_transaction
def mark_worker(
    path: Path,
    run: str,
    coordinator: str,
    terminal_address: str,
    disposition: str,
) -> dict[str, Any]:
    if disposition not in DISPOSITIONS:
        raise RuntimeError(f"invalid worker disposition {disposition!r}")
    registry = _load_registry(path, run, coordinator)
    matches = [
        item
        for item in registry["workers"]
        if item.get("terminal") == terminal_address
        and item.get("disposition") in {"active", "reusable"}
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"expected one active registry entry for {terminal_address}, found {len(matches)}"
        )
    pool = _pool_for(path.parent)
    if pool:
        terminal = _hc("get", terminal_address)
        slot = pool.read()["roles"].get(matches[0]["role"], {})
        legacy = (not slot.get("terminal") and not slot.get("pending_task")
                  and (terminal.get("labels") or {}).get("run") == run
                  and terminal.get("parent") == coordinator)
        if not pool.owns(path.parent, matches[0]["role"], terminal) and not legacy:
            raise RuntimeError("another run owns the pooled worker")
        if disposition == "finished" and terminal.get("state") != "finished":
            raise RuntimeError("finished disposition requires a verified finished terminal")
        if disposition == "reusable":
            if not _ready_for_reuse(terminal):
                raise RuntimeError("collect the current turn before marking reusable")
            if matches[0].get("delivery", {}).get("state") in {"unknown", "unconfirmed", "dispatching"}:
                raise RuntimeError("reconcile unknown delivery before reuse")
            report = matches[0].get("report_file")
            if report and (not Path(report).is_file() or not Path(report).stat().st_size):
                raise RuntimeError("required report is missing or empty")
    matches[0]["disposition"] = disposition
    matches[0]["updated_at"] = _now()
    registry["revision"] = registry.get("revision", 0) + 1
    _write_json(path, registry)
    if pool and not legacy and (disposition == "reusable" or
                               (disposition == "finished" and terminal.get("state") == "finished")):
        pool.task_state(matches[0]["role"], None)
    return matches[0]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_identity(command: argparse.ArgumentParser) -> None:
        command.add_argument("--run", required=True)
        command.add_argument("--coordinator", required=True)

    check = subparsers.add_parser("check")
    add_identity(check)
    check.add_argument("--role", choices=sorted(ROLES))
    check.add_argument("--run-dir", type=Path)

    init = subparsers.add_parser("init")
    add_identity(init)
    init.add_argument("--registry", required=True, type=Path)

    record = subparsers.add_parser("record")
    add_identity(record)
    record.add_argument("--registry", required=True, type=Path)
    record.add_argument("--role", required=True, choices=sorted(ROLES))
    record.add_argument("--terminal", required=True)
    record.add_argument("--attempt", required=True, type=int)
    record.add_argument("--candidate-fingerprint")

    mark = subparsers.add_parser("mark")
    add_identity(mark)
    mark.add_argument("--registry", required=True, type=Path)
    mark.add_argument("--terminal", required=True)
    mark.add_argument("--disposition", required=True, choices=sorted(DISPOSITIONS))

    send = subparsers.add_parser("send")
    add_identity(send)
    send.add_argument("--registry", required=True, type=Path)
    send.add_argument("--role", required=True, choices=sorted(ROLES))
    send.add_argument("--terminal", required=True)
    send.add_argument("--attempt", required=True, type=int)
    send.add_argument("--task-file", required=True, type=Path)
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.command == "check":
        result = check_role(args.run, args.coordinator, args.role, args.run_dir)
        print(json.dumps(result, sort_keys=True))
        return 2 if result["decision"] == "blocked" else 0
    if args.command == "init":
        result = init_registry(args.registry, args.run, args.coordinator)
    elif args.command == "record":
        result = record_worker(
            args.registry,
            args.run,
            args.coordinator,
            args.role,
            args.terminal,
            args.attempt,
            args.candidate_fingerprint,
        )
    elif args.command == "send":
        result = send_worker(args.registry, args.run, args.coordinator, args.role,
                             args.terminal, args.attempt, args.task_file)
    else:
        result = mark_worker(
            args.registry,
            args.run,
            args.coordinator,
            args.terminal,
            args.disposition,
        )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from error
