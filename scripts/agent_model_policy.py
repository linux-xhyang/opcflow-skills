"""Shared model policy and Coordinator-scoped role task admission; no automatic retries."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import copy
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid

from agent_model_transport import Backend, RpcError, local_thread
from agent_role_pool import for_run as role_pool_for, init_pool, scope_of

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("research", "document", "scope", "developer", "reviewer", "tester")
TEMPLATES = {"research": "review", "scope": "review", "reviewer": "review",
             "document": "dev", "developer": "dev", "tester": "test"}
TEMPLATE_ROLES = {"dev": "developer", "review": "reviewer", "test": "tester"}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:+/-]{0,127}\Z")
STARTUP_SETTLE_SECONDS = 5
INITIAL_DELIVERY_SECONDS = 60
FINAL_NATIVE_READ_SECONDS = 0.75
ADVISORY_WAIT_SECONDS = 0.5
_MODEL_GATE = ContextVar("opcflow_model_gate", default=None)


def advisory_wait_budget(remaining):
    """Keep a final observation slice even when the whole deadline is tiny."""
    reserve = min(FINAL_NATIVE_READ_SECONDS, max(0.001, remaining * 0.2))
    return min(ADVISORY_WAIT_SECONDS, max(0.001, remaining - reserve))


def delivery_budget(remaining):
    """Reserve a final native observation slice from the Core send window."""
    reserve = min(FINAL_NATIVE_READ_SECONDS, max(0.001, remaining * 0.2))
    return max(0.001, remaining - reserve)


class FrozenTask:
    """Bounded immutable read_text interface consumed by the unchanged helper."""
    def __init__(self, path, data):
        self.path = str(path)
        self.data = bytes(data)

    def read_text(self, encoding="utf-8"):
        return self.data.decode(encoding)


@contextmanager
def model_gate(backend, deadline):
    """Scope the unchanged helper's nested model check to this delivery."""
    token = _MODEL_GATE.set((backend, deadline))
    try:
        yield
    finally:
        _MODEL_GATE.reset(token)


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(value):
    import hashlib
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def bytes_digest(value):
    import hashlib
    return "sha256:" + hashlib.sha256(value).hexdigest()


def default_policy():
    deployed = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "opcflow/agent-model-policy.toml"
    return deployed if deployed.exists() else ROOT / "config/agent-model-policy.toml"


def model_name(value):
    if not isinstance(value, str) or not MODEL.fullmatch(value):
        raise ValueError("invalid model name")
    return value


def selection(value, strategies):
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError("selection must contain exactly model or strategy")
    if "model" in value:
        model_name(value["model"])
    elif "strategy" not in value or value["strategy"] not in strategies:
        raise ValueError("unknown strategy")
    return copy.deepcopy(value)


def validate_policy(value):
    if (not isinstance(value, dict) or set(value) - {"schema_version", "defaults", "strategies", "roles"}
            or not {"schema_version", "defaults", "strategies"}.issubset(value)):
        raise ValueError("policy contains missing or unknown top-level fields")
    value = copy.deepcopy(value)
    value.setdefault("roles", {})
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("unsupported policy schema")
    defaults, strategies, roles = value["defaults"], value["strategies"], value["roles"]
    if not isinstance(strategies, dict) or not strategies:
        raise ValueError("policy needs strategies")
    for name, strategy in strategies.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
            raise ValueError("invalid strategy name")
        if not isinstance(strategy, dict) or set(strategy) != {"model", "fallback"}:
            raise ValueError("strategy must contain model and fallback")
        model_name(strategy["model"])
        fallback = strategy["fallback"]
        if not isinstance(fallback, list):
            raise ValueError("fallback must be a list")
        for item in fallback:
            model_name(item)
        if len(set([strategy["model"], *fallback])) != len(fallback) + 1:
            raise ValueError("duplicate fallback candidate")
    if not isinstance(defaults, dict) or set(defaults) != {"strategy", "fallback_mode"}:
        raise ValueError("invalid policy defaults")
    if defaults["strategy"] not in strategies or defaults["fallback_mode"] != "manual":
        raise ValueError("first version requires a known strategy and manual fallback")
    if not isinstance(roles, dict) or set(roles) - set(ROLES):
        raise ValueError("unknown logical role")
    for item in roles.values():
        selection(item, strategies)
    return copy.deepcopy(value)


def load_policy(path):
    return validate_policy(tomllib.loads(Path(path).read_text()))


def resolve(state, role):
    if role not in ROLES:
        raise ValueError("unknown logical role")
    policy = state["snapshot"]
    sources = [(state["overrides"]["roles"].get(role), "run.role"),
               (state["overrides"].get("all"), "run.all"),
               (policy["roles"].get(role), "policy.role"),
               ({"strategy": policy["defaults"]["strategy"]}, "policy.default")]
    chosen, source = next((item, source) for item, source in sources if item is not None)
    strategy = chosen.get("strategy")
    config = policy["strategies"][strategy] if strategy else {"model": chosen["model"], "fallback": []}
    return {"role": role, "model": config["model"], "strategy": strategy,
            "fallback": list(config["fallback"]), "source": source}


@contextmanager
def locked(path):
    descriptor = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def write_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Store:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.path = self.directory / "model-policy.json"

    def registry(self):
        value = json.loads((self.directory / "workers.json").read_text())
        if value.get("flow") != "herdr-simple" or value.get("schema_version") != 1:
            raise ValueError("unsupported worker registry")
        return value

    def read(self):
        value = json.loads(self.path.read_text())
        registry = self.registry()
        if (value.get("schema_version"), value.get("run"), value.get("coordinator")) != (
            1, registry["run"], registry["coordinator"]
        ):
            raise ValueError("model state identity differs from worker registry")
        validate_policy(value["snapshot"])
        if type(value.get("revision")) is not int or value["revision"] < 0:
            raise ValueError("invalid model state revision")
        if value.get("snapshot_digest") != digest(value["snapshot"]):
            raise ValueError("model policy snapshot digest mismatch")
        return value

    @contextmanager
    def transaction(self, dry_run=False):
        if dry_run:
            yield self.read()
            return
        with locked(self.path):
            value = self.read()
            yield value
            value["revision"] += 1
            write_json(self.path, value)

    def init(self, policy_path, dry_run=False, workspace=None):
        registry = self.registry()
        policy = load_policy(policy_path)
        state = {"schema_version": 1, "run": registry["run"],
                 "coordinator": registry["coordinator"], "revision": 0,
                 "source": str(Path(policy_path).resolve()), "snapshot": policy,
                 "snapshot_digest": digest(policy), "overrides": {"all": None, "roles": {}},
                 "roles": {role: {"terminal": None, "thread_id": None, "actual_model": None,
                                   "status": "unbound"} for role in ROLES}, "events": []}
        if dry_run:
            state["pool_scope_preview"] = scope_of(self.directory, workspace)
            return state
        with locked(self.path):
            if self.path.exists():
                raise ValueError("model state already exists; use show or reload")
            descriptor = init_pool(self.directory, workspace)
            if descriptor:
                state["role_pool"] = descriptor
                state["workspace"] = descriptor["workspace"]
            write_json(self.path, state)
        return state


def event(state, action, **facts):
    state["events"].append({"id": str(uuid.uuid4()), "at": now(), "action": action, **facts})


def helper(backend):
    path = ROOT / "skills/herdr-flow-simple-orchestrator/scripts/check-worker-singleton.py"
    spec = importlib.util.spec_from_file_location("opc_model_worker_helper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._hc = backend.command
    return module


class Service:
    def __init__(self, directory, backend=None):
        self.store = Store(directory)
        self.backend = backend or Backend()

    def check_catalog(self, models):
        available = self.backend.catalog()
        if set(models) - available:
            raise ValueError("selected model is absent from the current TRAE directory")

    def show(self):
        state = self.store.read()
        return {"run": state["run"], "revision": state["revision"],
                "snapshot_digest": state["snapshot_digest"],
                "roles": {role: {**resolve(state, role), **state["roles"][role]} for role in ROLES}}

    def change(self, action, roles=None, selected=None, clear=False, dry_run=False,
               expected_revision=None, fallback_strategy=None):
        roles = list(roles or ROLES)
        with self.store.transaction(dry_run) as state:
            if expected_revision is not None and state["revision"] != expected_revision:
                raise ValueError("model state changed while planning this update")
            if any(state["roles"][role]["status"] in {"launching", "switching", "verification_required"}
                   for role in roles):
                raise ValueError("recover the unfinished model operation before changing its target")
            if action == "set":
                selected = selection(selected, state["snapshot"]["strategies"])
                if len(roles) == len(ROLES):
                    state["overrides"]["all"] = selected
                    if clear:
                        state["overrides"]["roles"] = {}
                else:
                    for role in roles:
                        state["overrides"]["roles"][role] = selected
            elif action == "restore":
                if len(roles) == len(ROLES):
                    state["overrides"] = {"all": None, "roles": {}}
                else:
                    for role in roles:
                        state["overrides"]["roles"].pop(role, None)
            elif action == "reload":
                new_policy = load_policy(state["source"])
                for override in [state["overrides"].get("all"), *state["overrides"]["roles"].values()]:
                    if override:
                        selection(override, new_policy["strategies"])
                state["snapshot"] = new_policy
                state["snapshot_digest"] = digest(new_policy)
            else:
                raise ValueError("unknown model state action")
            targets = [resolve(state, role) for role in roles]
            self.check_catalog([target["model"] for target in targets])
            for role in roles:
                binding = state["roles"][role]
                binding["status"] = "planned" if binding["terminal"] else "unbound"
                binding.pop("fallback_strategy", None)
                binding.pop("operation_id", None)
                if fallback_strategy:
                    binding["fallback_strategy"] = fallback_strategy
            event(state, action, roles=roles, targets=targets)
        return {"dry_run": dry_run, "targets": targets}

    def next_model(self, role, dry_run=False):
        state = self.store.read()
        target = resolve(state, role)
        # Keep the selected strategy's fallback chain after a manual next.
        strategy_name = state["roles"][role].get("fallback_strategy") or target["strategy"]
        if not strategy_name:
            raise ValueError("a direct model override has no fallback chain")
        strategy = state["snapshot"]["strategies"][strategy_name]
        chain = [strategy["model"], *strategy["fallback"]]
        current = target["model"]
        if current not in chain:
            raise ValueError("current model is outside this fallback chain")
        available = self.backend.catalog()
        remaining = [model for model in chain[chain.index(current) + 1:] if model in available]
        if not remaining:
            raise ValueError("fallback chain exhausted; worker retained")
        return self.change("set", [role], {"model": remaining[0]}, dry_run=dry_run,
                           expected_revision=state["revision"], fallback_strategy=strategy_name)

    @staticmethod
    def _remaining(deadline):
        if deadline is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("native startup identity deadline expired; retained the original worker")
        return remaining

    def _terminal(self, address, deadline=None):
        remaining = self._remaining(deadline)
        if remaining is not None and hasattr(self.backend, "get_terminal"):
            return self.backend.get_terminal(address, remaining)
        return self.backend.command("get", address)

    def _thread_identity(self, terminal, deadline=None):
        remaining = self._remaining(deadline)
        if ("--session-id" in (terminal.get("foreground") or {}).get("argv", [])
                and hasattr(self.backend, "launch_thread_identity")):
            binding = self._launch_binding(terminal)
            if not binding:
                return None
            return self.backend.launch_thread_identity(
                terminal, binding["launch_token"], remaining if remaining is not None else 5,
                expected=binding.get("thread_id"))
        return self.backend.thread_identity(terminal, remaining if remaining is not None else 5)

    def _launch_binding(self, terminal):
        """Find the original recorded launch, including a retained pool handoff."""
        role = (terminal.get("labels") or {}).get("role")
        state = self.store.read()
        origin_state = state
        pool = role_pool_for(self.store.directory)
        if pool:
            slot = pool.read()["roles"].get(role, {})
            origin = slot.get("origin_directory")
            if (not origin or slot.get("terminal") != terminal.get("address")
                    or type(slot.get("created_ms")) is not int
                    or type(terminal.get("created_ms")) is not int
                    or slot["created_ms"] != terminal["created_ms"]):
                return None
            if Path(origin).resolve() != self.store.directory:
                try:
                    origin_state = Store(origin).read()
                except (OSError, ValueError, KeyError):
                    return None
        origin = origin_state.get("roles", {}).get(role, {})
        selected = origin
        if selected.get("terminal") != terminal.get("address"):
            return None
        saved_created = (slot.get("created_ms") if pool else selected.get("created_ms"))
        if (type(saved_created) is not int or type(terminal.get("created_ms")) is not int
                or saved_created != terminal["created_ms"]):
            return None
        token = selected.get("launch_token")
        if not token:
            # Pre-bootstrap compatibility is evidence driven: only a unique
            # launching event in the physical origin may supply the old token.
            legacy = [item for item in origin_state.get("events", [])
                      if item.get("action") == "launching" and item.get("role") == role
                      and isinstance(item.get("thread_id"), str)]
            if len(legacy) != 1 or not origin.get("thread_id"):
                return None
            saved_operation = origin.get("operation_id")
            live_operation = (terminal.get("labels") or {}).get("pool_operation")
            if (not isinstance(saved_operation, str) or not saved_operation
                    or not isinstance(live_operation, str) or live_operation != saved_operation
                    or saved_operation not in
                    {legacy[0].get("id"), legacy[0].get("operation_id")}):
                return None
            try:
                token = str(uuid.UUID(legacy[0]["thread_id"]))
            except ValueError:
                return None
            selected = {**origin, "launch_token": token,
                        "launch_source": "physical_origin_legacy_launch_event",
                        "launch_event_id": legacy[0].get("id")}
        current = state.get("roles", {}).get(role, {})
        if (state is not origin_state and current.get("terminal") not in {None, selected.get("terminal")}):
            return None
        if (state is not origin_state and current.get("thread_id") not in {None, selected.get("thread_id")}):
            return None
        if (state is not origin_state and current.get("launch_token") not in {None, token}):
            return None
        token = selected.get("launch_token")
        identity = (selected.get("terminal"), token, selected.get("thread_id"))
        for source in {id(state): state, id(origin_state): origin_state}.values():
            for other_role, row in source.get("roles", {}).items():
                if row.get("launch_token") == token and other_role != role:
                    return None
                if (other_role == role and row.get("terminal") == terminal.get("address")
                        and row.get("launch_token")
                        and (row.get("terminal"), row.get("launch_token"), row.get("thread_id"))
                        != identity):
                    return None
        return selected

    def completion_identity(self, role, terminal, expected):
        if role is not None and (terminal.get("labels") or {}).get("role") != role:
            return None
        observed = (self._thread_identity(terminal) if role is not None
                    else self.backend.thread_identity(terminal))
        return observed if observed == expected else None

    @staticmethod
    def _pool_pending(pool, role, update):
        prior = (pool.read()["roles"].get(role, {}).get("pending_task") or {})
        operation = prior.get("operation_id")
        value = {**prior, **update}
        if operation:
            value["operation_id"] = operation
        pool.task_state(role, value)

    @staticmethod
    def _initial_launch_pending(run, attempt, metadata, managed, operation, fingerprint):
        return {"phase": "launching", "run": run, "attempt": attempt,
                **(metadata or {}), "managed": managed, "intent": "managed_initial",
                "operation_id": operation, "fingerprint": fingerprint}

    @staticmethod
    def _initial_policy_prepared(run, attempt, metadata, managed, operation):
        return {"phase": "prepared", "run": run, "attempt": attempt,
                **(metadata or {}), "managed": managed, "intent": "managed_initial",
                "operation_id": operation}

    @staticmethod
    def _completion_guard(pool, role):
        if not pool:
            return None
        state = pool.read()
        if not isinstance(state, dict) or not isinstance(state.get("roles"), dict):
            return None
        value = state["roles"].get(role, {}).get("completion_guard")
        return value if isinstance(value, dict) else None

    def owned(self, state, role, address, deadline=None):
        registry = self.store.registry()
        matches = [item for item in registry["workers"] if item.get("role") == role
                   and item.get("disposition") in {"active", "reusable"}]
        terminal = self._terminal(address, deadline)
        pool = role_pool_for(self.store.directory)
        if self._completion_guard(pool, role):
            raise ValueError("an unresolved completion transition blocks role ownership")
        if pool:
            coordinator = self._terminal(state["coordinator"], deadline)
            remaining = self._remaining(deadline)
            if (coordinator.get("state") != "live"
                    or self.backend.thread_identity(
                        coordinator, remaining if remaining is not None else 5)
                    != pool.descriptor["coordinator_thread"]):
                raise ValueError("current Coordinator thread does not own this role pool")
        pooled = pool is not None and pool.owns(self.store.directory, role, terminal)
        if not pooled and (len(matches) != 1 or matches[0]["terminal"] != address):
            raise ValueError("binding requires the unique registered role worker")
        labels = terminal.get("labels") or {}
        if (terminal.get("state") != "live" or terminal.get("parent") != state["coordinator"]
                or (not pooled and labels.get("run") != state["run"]) or labels.get("flow") != "herdr-simple"
                or labels.get("role") != role):
            raise ValueError("worker ownership or immutable parent mismatch")
        if pool and not pooled:
            raise ValueError("another run owns the pooled worker")
        return terminal

    def read_thread(self, terminal, expected=None, deadline=None):
        thread_id = self._thread_identity(terminal, deadline)
        if not thread_id or (expected and thread_id != expected):
            raise ValueError("foreground thread identity could not be proved")
        remaining = self._remaining(deadline)
        thread = self.backend.thread(thread_id, remaining if remaining is not None else 20)
        status = thread.get("status") or {}
        loaded = isinstance(status, dict) and status.get("type") in {"idle", "active", "systemError"}
        if thread.get("id") != thread_id or not loaded or not thread.get("model"):
            raise ValueError("loaded thread model facts unavailable")
        if thread.get("modelProvider") != "trae":
            raise ValueError("this version supports TRAE provider threads only")
        return thread

    def _bind_started_worker(self, role, address, coordinator, timeout=5, deadline=None):
        """Allow the native session file to settle after confirmed first delivery."""
        deadline = deadline if deadline is not None else time.monotonic() + timeout
        terminal = self._terminal(address, deadline)
        if not self._thread_identity(terminal, deadline):
            remaining = self._remaining(deadline)
            wait_budget = delivery_budget(remaining)
            if hasattr(self.backend, "command_timeout"):
                try:
                    self.backend.command_timeout("wait", "--timeout", str(wait_budget), address,
                                                 timeout=wait_budget)
                except (RpcError, subprocess.TimeoutExpired):
                    pass
            elif hasattr(self.backend, "wait_startup"):
                try:
                    self.backend.wait_startup(coordinator, wait_budget)
                except (RpcError, subprocess.TimeoutExpired):
                    pass
            else:
                self.backend.command("wait", "--children", "any", "--timeout",
                                     str(wait_budget), coordinator)
        # Exactly one final observation: unrelated child news cannot cause a spin.
        return self._bind(role, address, deadline=deadline)

    def bind(self, role, address, expected=None, dry_run=False):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._bind(role, address, expected, dry_run)

    def _bind(self, role, address, expected=None, dry_run=False, deadline=None):
        state = self.store.read()
        terminal = self.owned(state, role, address, deadline)
        thread = self.read_thread(terminal, expected, deadline)
        target = resolve(state, role)["model"]
        result = {"terminal": address, "thread_id": thread["id"],
                  "actual_model": thread["model"],
                  "status": "verified" if thread["model"] == target else "planned",
                  "verified_at": now(), "fact_source": "TRAE thread/read"}
        if type(terminal.get("created_ms")) is int:
            result["created_ms"] = terminal["created_ms"]
        launch_binding = self._launch_binding(terminal)
        if launch_binding:
            result["launch_token"] = launch_binding["launch_token"]
        with self.store.transaction(dry_run) as latest:
            if latest["revision"] != state["revision"]:
                raise ValueError("model state changed during identity verification")
            latest["roles"][role].update(result)
            event(latest, "bind", role=role, **result)
        return result

    def apply(self, roles=None, dry_run=False, retry=False):
        return {role: self.apply_role(role, dry_run, retry) for role in (ROLES if roles is None else roles)}

    def apply_role(self, role, dry_run=False, retry=False):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._apply_role(role, dry_run, retry)

    def _apply_role(self, role, dry_run=False, retry=False):
        state = self.store.read()
        binding = state["roles"][role]
        target = resolve(state, role)["model"]
        if not binding["terminal"]:
            return {"status": "unbound", "target": target}
        if binding["status"] == "launching":
            return {"status": "verification_required", "target": target}
        try:
            terminal = self.owned(state, role, binding["terminal"])
            if (terminal.get("status") or {}).get("state") == "working":
                if self._thread_identity(terminal) != binding["thread_id"]:
                    raise ValueError("foreground thread identity changed while busy")
                with self.store.transaction(dry_run) as latest:
                    if latest["revision"] != state["revision"]:
                        raise ValueError("model state changed before pending admission")
                    latest["roles"][role]["status"] = "pending"
                    event(latest, "pending", role=role, target=target)
                return {"status": "pending", "target": target}
            thread = self.read_thread(terminal, binding["thread_id"])
            if thread["model"] == target:
                return self.bind(role, binding["terminal"], binding["thread_id"], dry_run)
            if binding["status"] in {"switching", "verification_required"} and not retry:
                if not dry_run and binding["status"] == "switching":
                    with self.store.transaction() as latest:
                        latest["roles"][role]["status"] = "verification_required"
                return {"status": "verification_required", "actual_model": thread["model"],
                        "target": target, "message": "inspect unknown operation; use explicit retry only after reconciliation"}
            if thread["status"]["type"] == "active":
                with self.store.transaction(dry_run) as latest:
                    if latest["revision"] != state["revision"]:
                        raise ValueError("model state changed before pending admission")
                    latest["roles"][role]["status"] = "pending"
                    event(latest, "pending", role=role, target=target)
                return {"status": "pending", "target": target}
            self.check_catalog([target])
            if dry_run:
                return {"status": "planned", "terminal": binding["terminal"], "target": target}
            operation = str(uuid.uuid4())
            with self.store.transaction() as latest:
                if latest["revision"] != state["revision"]:
                    raise ValueError("model state changed before switch admission")
                latest["roles"][role].update(status="switching", operation_id=operation)
                event(latest, "switching", role=role, operation_id=operation, target=target)
            response = self.backend.switch(thread["id"], target)
            settings = response.get("threadSettings") or {}
            final_terminal = self.owned(state, role, binding["terminal"])
            final_thread = self.read_thread(final_terminal, binding["thread_id"])
            verified = (settings.get("model") == target and settings.get("modelProvider") == "trae"
                        and final_thread["model"] == target)
            outcome = "verified" if verified else "verification_required"
            with self.store.transaction() as latest:
                current = latest["roles"][role]
                if current.get("operation_id") != operation:
                    raise ValueError("model operation changed during switch")
                current.update(status=outcome, actual_model=final_thread["model"],
                               verified_at=now(), fact_source="TRAE thread/settings/update + thread/read")
                event(latest, outcome, role=role, operation_id=operation, actual_model=final_thread["model"])
            return {"status": outcome, "target": target, "terminal": binding["terminal"]}
        except (ValueError, RuntimeError, OSError) as error:
            if not dry_run:
                with self.store.transaction() as latest:
                    current = latest["roles"][role]
                    if current["status"] == "switching":
                        current["status"] = "verification_required"
                    event(latest, "action_required", role=role, error=str(error))
            return {"status": "action_required", "target": target, "message": str(error)}

    def _delivery_journal(self, state, role):
        journal = state["roles"][role].get("delivery_journal")
        return journal if isinstance(journal, dict) else None

    def _unlinked_initial_journal(self, state, role):
        journal = self._delivery_journal(state, role)
        return journal if (journal
                           and journal.get("schema_version") == 1
                           and journal.get("state") == "receipt_saved"
                           and journal.get("intent") == "managed_initial") else None

    def _reject_unlinked_initial_journal(self, state, role):
        journal = self._unlinked_initial_journal(state, role)
        if journal:
            raise ValueError(
                "an unlinked initial receipt journal requires audited operator resolution")

    def _save_delivery_journal(self, role, journal):
        with self.store.transaction() as latest:
            current = latest["roles"][role].get("delivery_journal")
            if current and current != journal and current.get("state") != "linked":
                raise ValueError("another durable delivery journal reserves this role")
            latest["roles"][role]["delivery_journal"] = copy.deepcopy(journal)
            event(latest, "delivery_receipt_journaled", role=role,
                  attempt=journal["attempt"], operation_id=journal["operation_id"])

    def _mark_delivery_journal_linked(self, role, journal_id):
        with self.store.transaction() as latest:
            journal = latest["roles"][role].get("delivery_journal") or {}
            if journal.get("journal_id") != journal_id:
                raise ValueError("durable delivery journal identity changed")
            journal.update(state="linked", linked_at=now())
            event(latest, "delivery_receipt_linked", role=role,
                  attempt=journal["attempt"], operation_id=journal["operation_id"])

    def _check_start_operation(self, state, role, pool):
        if state["roles"][role]["status"] in {"launching", "switching", "verification_required"}:
            current = state["roles"][role]
            value = pool.read() if pool else {}
            slot = value.get("roles", {}).get(role, {})
            releases = [item for item in value.get("events", [])
                        if item.get("role") == role and item.get("action") == "lease_released"]
            launches = [item for item in state.get("events", [])
                        if item.get("role") == role and item.get("action") == "launching"
                        and item.get("operation_id") == current.get("operation_id")
                        and item.get("launch_token") == current.get("launch_token")]
            valid = (current["status"] != "switching" and pool and len(launches) == 1
                     and current.get("operation_id") and current.get("launch_token")
                     and releases and type(releases[-1].get("terminal")) is str
                     and releases[-1]["terminal"] and slot.get("pending_task") is None
                     and not slot.get("completion_guard")
                     and all(slot.get(key) == expected for key, expected in {
                         "current_run": state["run"], "origin_run": state["run"],
                         "current_directory": str(self.store.directory),
                         "origin_directory": str(self.store.directory)}.items()))
            terminal = self._terminal(releases[-1]["terminal"]) if valid else {}
            labels = terminal.get("labels") or {}
            expected_slot = {"terminal": slot.get("terminal"), "origin_run": state["run"],
                             "origin_directory": str(self.store.directory),
                             "current_run": state["run"], "current_directory": str(self.store.directory),
                             "pending_task": None}
            if slot.get("terminal") is not None:
                expected_slot["created_ms"] = terminal.get("created_ms")
            valid = (valid and terminal.get("state") == "finished"
                     and terminal.get("parent") == state["coordinator"]
                     and type(terminal.get("created_ms")) is int
                     and slot == expected_slot
                     and slot.get("terminal") in {None, terminal.get("address")}
                     and (slot.get("terminal") is None or slot.get("created_ms") == terminal["created_ms"])
                     and all(labels.get(key) == expected for key, expected in {
                         "flow": "herdr-simple", "run": state["run"], "role": role,
                         "pool": pool.descriptor["id"] if pool else None,
                         "workspace": pool.descriptor["workspace"] if pool else None,
                         "evidence_dir": str(self.store.directory),
                         "pool_operation": current.get("operation_id")}.items()))
            if not valid:
                raise ValueError("an unfinished role operation reserves this worker")

    def start(self, role, stage, attempt, name, cwd, task_file, fingerprint=None, dry_run=False,
              metadata=None, managed=None):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._start(role, stage, attempt, name, cwd, task_file, fingerprint,
                               dry_run, metadata, managed)

    def _start(self, role, stage, attempt, name, cwd, task_file, fingerprint=None,
               dry_run=False, metadata=None, managed=None):
        state = self.store.read()
        # A released launch may still own an authentic receipt that was saved
        # before registration.  Never start another Core operation whose ACK
        # could collide with that journal.  Exact same-task recovery enters via
        # _recover_initial_link and does not call start again.
        self._reject_unlinked_initial_journal(state, role)
        workers = helper(self.backend)
        pool = role_pool_for(self.store.directory)
        gate = workers.check_role(state["run"], state["coordinator"], role, self.store.directory)
        if gate["decision"] != "launch":
            raise ValueError(f"worker retained: singleton decision={gate['decision']}")
        self._check_start_operation(state, role, pool)
        target = resolve(state, role)["model"]
        self.check_catalog([target])
        template = TEMPLATES[role]
        listed = self.backend.command("templates")
        entries = listed if isinstance(listed, list) else listed.get("templates", [])
        expected = f"zsh -ic 'exec opc-agent-model launch --role {TEMPLATE_ROLES[template]}'"
        if not any(item.get("name") == template and item.get("command") == expected for item in entries):
            raise ValueError("registered generic template does not use the model launcher; deploy first")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", name) or type(attempt) is not int or attempt < 1:
            raise ValueError("invalid worker name or attempt")
        text = task_file.read_text() if hasattr(task_file, "read_text") else Path(task_file).read_text()
        if not text.strip() or not Path(cwd).is_absolute():
            raise ValueError("a complete task and absolute cwd are required")
        if role in {"reviewer", "tester"} and not fingerprint:
            raise ValueError("review/test requires candidate fingerprint")
        labels = {"flow": "herdr-simple", "run": state["run"], "role": role,
                  "stage": stage, "attempt": str(attempt)}
        if fingerprint:
            labels["candidate"] = fingerprint
        pool_operation = str(uuid.uuid4())
        if pool:
            labels.update(pool=pool.descriptor["id"], workspace=pool.descriptor["workspace"],
                          evidence_dir=str(self.store.directory), pool_operation=pool_operation)
        thread_id = str(uuid.uuid4())
        params = {"argv": [template, text], "cwd": cwd, "name": name,
                  "parent": state["coordinator"], "labels": labels, "wait": False,
                  "env": {"OPCFLOW_AGENT_ROLE": role, "OPCFLOW_AGENT_MODEL": target,
                          "OPCFLOW_AGENT_THREAD": thread_id}}
        if dry_run:
            return {"dry_run": True, "role": role, "model": target,
                    "template": template, "parent": state["coordinator"], "cwd": cwd}
        if pool:
            pool.reserve_new(self.store.directory, role, pool_operation)
            if managed:
                reserved = {"phase": "launching", "operation_id": pool_operation,
                            "run": state["run"]}
                if pool.read()["roles"][role].get("pending_task") != reserved:
                    raise ValueError("initial launch reservation changed before admission")
                pool.task_state(role, self._initial_launch_pending(
                    state["run"], attempt, metadata, managed, pool_operation, fingerprint))
        with self.store.transaction() as latest:
            if latest["revision"] != state["revision"]:
                raise ValueError("model state changed before launch admission")
            latest["roles"][role].update(status="launching", terminal=None, thread_id=None,
                                          created_ms=None, actual_model=None, verified_at=None,
                                          fact_source=None, launch_token=thread_id,
                                          operation_id=pool_operation,
                                          pending_managed=managed,
                                          pending_managed_attempt=attempt if managed else None)
            event(latest, "launching", role=role, target=target, launch_token=thread_id,
                  operation_id=pool_operation)
        initial_deadline = time.monotonic() + INITIAL_DELIVERY_SECONDS
        if managed:
            from agent_completion import verify_admission
            pending = pool.read()["roles"][role]["pending_task"]
            pseudo = {**(metadata or {}), "attempt": attempt, "delivery": {}}
            _, _, verified = verify_admission(
                self.store.directory, managed, pseudo, pending, run=state["run"], role=role,
                attempt=attempt, dispatch_id=managed["dispatch_id"], require_fresh=True,
                include_snapshot=True)
            if verified["data"].decode() != text:
                raise ValueError("initial launch snapshot differs from frozen admission")
            params["argv"][1] = verified["data"].decode()
        try:
            result = self.backend.run(params, timeout=self._remaining(initial_deadline))
            if not isinstance(result, dict):
                raise ValueError("initial Core run returned a malformed result")
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required")
                event(latest, "initial_delivery_unknown", role=role, error=str(error))
            raise ValueError("initial delivery outcome unknown; retained launch reservation") from error
        startup_deadline = time.monotonic() + STARTUP_SETTLE_SECONDS
        terminal = result.get("terminal", result)
        address = terminal.get("address")
        if not isinstance(address, str) or not address:
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required")
                event(latest, "initial_delivery_unknown", role=role,
                      error="Core run omitted terminal address")
            raise ValueError("initial Core run omitted terminal address; retained launch reservation")
        message = result.get("first_message")
        from agent_completion import validate_send_result
        message_receipt = validate_send_result(message) if isinstance(message, dict) else None
        message_sent = isinstance(message, dict) and type(message.get("sent")) is bool and message["sent"]
        if managed and pool:
            # The Core return is the earliest authentic receipt.  Persist its
            # exact admission linkage before terminal lookup/registration can
            # fail; a later invocation may attach it but must never resend it.
            journal = {
                "schema_version": 1, "journal_id": str(uuid.uuid4()),
                "state": "receipt_saved", "intent": "managed_initial",
                "run": state["run"], "coordinator": state["coordinator"],
                "role": role, "attempt": attempt, "operation_id": pool_operation,
                "terminal": address, "created_ms": terminal.get("created_ms"),
                "fingerprint": fingerprint, "metadata": copy.deepcopy(metadata or {}),
                "managed": copy.deepcopy(managed),
                "delivery": {
                    "state": "started" if message_sent and message_receipt
                    and message_receipt["started"] is True else "unconfirmed",
                    "receipt": copy.deepcopy(message), "initial_launch": True,
                    "native_capture": "unknown",
                    "native_error": "initial native capture not yet observed",
                    "dispatch_id": managed["dispatch_id"], "managed": copy.deepcopy(managed),
                    "task_digest": managed["task_digest"],
                },
            }
            self._save_delivery_journal(role, journal)
            launch_pending = self._initial_launch_pending(
                state["run"], attempt, metadata, managed, pool_operation, fingerprint)
            if pool.read()["roles"][role].get("pending_task") != launch_pending:
                raise ValueError("initial launch pending tuple changed before journal linkage")
            pool.task_state(role, {**launch_pending, "terminal": address,
                                   "delivery_journal_id": journal["journal_id"]})
        with self.store.transaction() as latest:
            current = latest["roles"][role]
            if current.get("operation_id") != pool_operation:
                raise ValueError("launch operation identity changed")
            current["terminal"] = address
            if type(terminal.get("created_ms")) is int:
                current["created_ms"] = terminal["created_ms"]
        if pool and address:
            pool.new_worker(self.store.directory, role, self._terminal(address, startup_deadline))
        try:
            if hasattr(self.backend, "command_timeout"):
                workers._hc = lambda *args: self.backend.command_timeout(
                    *args, timeout=self._remaining(startup_deadline))
            workers.record_worker(self.store.directory / "workers.json", state["run"],
                                  state["coordinator"], role, address, attempt, fingerprint, metadata)
            if managed and pool:
                helper_prepared = {"run": state["run"], "attempt": attempt,
                                   "phase": "prepared", **(metadata or {})}
                if pool.read()["roles"][role].get("pending_task") != helper_prepared:
                    raise ValueError("initial helper pending tuple changed before policy linkage")
                pool.task_state(role, self._initial_policy_prepared(
                    state["run"], attempt, metadata, managed, pool_operation))
            with workers._registry_lock(self.store.directory / "workers.json"):
                registry = self.store.registry()
                matching = [item for item in registry["workers"] if item.get("role") == role
                            and item.get("attempt") == attempt and item.get("terminal") == address]
                if len(matching) != 1:
                    raise ValueError("initial delivery registry identity changed; inspect retained worker")
                delivery = {"state": "started" if message_sent and message_receipt
                            and message_receipt["started"] is True
                            else "unconfirmed",
                            "receipt": message, "initial_launch": True,
                            "native_capture": "unknown",
                            "native_error": "initial native capture not yet observed"}
                if managed:
                    delivery.update(dispatch_id=managed["dispatch_id"], managed=managed,
                                    task_digest=managed["task_digest"])
                matching[0]["delivery"] = delivery
                registry["revision"] = registry.get("revision", 0) + 1
                workers._write_json(self.store.directory / "workers.json", registry)
            if managed and pool:
                self._mark_delivery_journal_linked(role, journal["journal_id"])
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required",
                                             terminal=address, thread_id=None, launch_token=thread_id)
                event(latest, "worker_admission_failed", role=role, terminal=address,
                      attempt=attempt, retained=True)
            raise ValueError("launch verification unavailable; retained original worker") from error
        confirmed = message_sent and message_receipt is not None and message_receipt["started"] is True
        if not confirmed:
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required", terminal=address,
                                             thread_id=None, launch_token=thread_id)
                event(latest, "first_message_unconfirmed", role=role, terminal=address,
                      receipt=message)
            return {"terminal": address, "model": target, "binding": None,
                    "first_message": message, "native_bound": False}
        try:
            # The requested launch token can be a TRAE title; discover native identity.
            binding = self._bind_started_worker(role, address, state["coordinator"],
                                                deadline=startup_deadline)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            # Do not fabricate model/registration success after a live launch.
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required", terminal=address,
                                             thread_id=None, launch_token=thread_id)
                event(latest, "launch_verification_required", role=role, terminal=address)
            raise ValueError("launch verification unavailable; retained original worker") from error
        native_bound = True
        if managed:
            try:
                turn = self.backend.latest_turn(binding["thread_id"],
                                                self._remaining(startup_deadline))
                if not turn or turn["status"] not in {"inProgress", "completed"}:
                    raise ValueError("fresh launch native turn is unavailable or ineligible")
                self._record_native_turn(role, attempt, managed["dispatch_id"],
                                         binding["thread_id"], turn, initial=True)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                native_bound = False
                self._record_native_failure(role, attempt, managed["dispatch_id"], str(error))
        return {"terminal": address, "model": target, "binding": binding,
                "first_message": result.get("first_message"), "native_bound": native_bound}

    def _record_native_turn(self, role, attempt, dispatch_id, thread_id, turn, initial=False):
        workers = helper(self.backend)
        path = self.store.directory / "workers.json"
        with workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"] if row.get("role") == role
                    and row.get("attempt") == attempt and row.get("disposition") == "active"]
            if len(rows) != 1:
                raise ValueError("native turn capture has no unique active attempt")
            delivery = rows[0].get("delivery") or {}
            if delivery.get("dispatch_id") != dispatch_id:
                raise ValueError("native turn capture dispatch identity changed")
            delivery.update(native_thread_id=thread_id, native_turn_id=turn["id"],
                            native_turn_status=turn["status"], native_captured_at=now(),
                            native_capture="initial" if initial else "after_send")
            delivery.pop("native_error", None)
            delivery.pop("native_capture_updated_at", None)
            rows[0]["delivery"] = delivery
            registry["revision"] = registry.get("revision", 0) + 1
            workers._write_json(path, registry)

    def _record_native_failure(self, role, attempt, dispatch_id, message):
        workers = helper(self.backend)
        path = self.store.directory / "workers.json"
        with workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"] if row.get("role") == role
                    and row.get("attempt") == attempt and row.get("disposition") == "active"]
            if len(rows) == 1 and rows[0].get("delivery", {}).get("dispatch_id") == dispatch_id:
                rows[0]["delivery"].update(native_capture="unknown", native_error=message,
                                           native_capture_updated_at=now())
                registry["revision"] = registry.get("revision", 0) + 1
                workers._write_json(path, registry)

    def _send_managed(self, state, role, entry, workers, managed):
        from agent_completion import verify_admission
        pool = role_pool_for(self.store.directory)
        pending = (pool.read()["roles"].get(role, {}).get("pending_task") or {}) if pool else {}
        binding = state["roles"][role]
        if (pending.get("intent") != "managed_reuse" or pending.get("phase") != "admitted"
                or pending.get("run") != state["run"] or pending.get("attempt") != entry.get("attempt")
                or pending.get("task_file") != entry.get("task_file")
                or binding.get("status") != "verified"
                or binding.get("terminal") != entry.get("terminal") or not binding.get("thread_id")):
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": managed["dispatch_id"],
                    "reason": "managed delivery intent is not an exact never-started reuse"}
        try:
            _, _, frozen = verify_admission(
                self.store.directory, managed, entry, pending, run=state["run"], role=role,
                attempt=entry["attempt"], dispatch_id=managed["dispatch_id"],
                require_fresh=True, include_snapshot=True)
        except ValueError as error:
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": managed["dispatch_id"],
                    "reason": str(error)}
        deadline = time.monotonic() + STARTUP_SETTLE_SECONDS
        try:
            before = self.backend.latest_turn(binding["thread_id"], self._remaining(deadline))
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "reason": str(error)}
        if before and before.get("status") == "inProgress":
            return {"decision": "wait", "terminal": entry["terminal"],
                    "reason": "native worker turn is still active"}
        preflight = {"native_thread_id": binding["thread_id"],
                     "native_turn_id": (before or {}).get("id"),
                     "native_turn_status": (before or {}).get("status"),
                     "observed_at": now()}
        self._pool_pending(pool, role, {"phase": "dispatching", "intent": "managed_reuse",
                                       "native_preflight": preflight})
        snapshot = FrozenTask(managed["task_file"], frozen["data"])
        try:
            if hasattr(self.backend, "command_timeout"):
                workers._hc = lambda *args: self.backend.command_timeout(
                    *args, timeout=delivery_budget(self._remaining(deadline)))
            with model_gate(self.backend, deadline):
                result = workers.send_worker(self.store.directory / "workers.json", state["run"],
                                             state["coordinator"], role, entry["terminal"],
                                             entry["attempt"], snapshot)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired, TypeError) as error:
            self._set_delivery_admission(role, entry["attempt"], managed,
                                         {"state": "unknown", "error": str(error),
                                          "native_preflight": preflight})
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": managed["dispatch_id"],
                    "reason": "business delivery outcome is unknown"}
        if not isinstance(result, dict):
            self._set_delivery_admission(role, entry["attempt"], managed,
                                         {"state": "unknown", "native_preflight": preflight,
                                          "error": "managed helper returned a malformed result"})
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": managed["dispatch_id"],
                    "reason": "business delivery outcome is unknown"}
        delivery = result.get("delivery")
        if (isinstance(result, dict) and result.get("decision") == "wait"
                and delivery is None):
            # The helper observed busy before writing a delivery claim.  This
            # is a proved no-send, unlike an exception or malformed response.
            self._pool_pending(pool, role, {"phase": "admitted", "intent": "managed_reuse",
                                           "native_preflight": preflight,
                                           "last_no_send_at": now()})
            return {**result, "attempt": entry["attempt"],
                    "dispatch_id": managed["dispatch_id"]}
        from agent_completion import validate_send_result
        receipt = validate_send_result((delivery or {}).get("receipt"))
        if ((delivery or {}).get("task_digest") != managed["task_digest"] or receipt is None):
            self._set_delivery_admission(role, entry["attempt"], managed,
                                         {"state": "unknown", "native_preflight": preflight,
                                          "error": "malformed business receipt or delivery digest"})
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": managed["dispatch_id"],
                    "reason": "malformed business receipt or delivery digest"}
        if result.get("decision") != "sent":
            self._set_delivery_admission(role, entry["attempt"], managed,
                                         {"native_preflight": preflight})
            return {**result, "attempt": entry["attempt"],
                    "dispatch_id": managed["dispatch_id"]}
        dispatch_id = managed["dispatch_id"]
        self._set_delivery_admission(role, entry["attempt"], managed,
                                     {"native_preflight": preflight,
                                      "native_capture": "unknown",
                                      "native_error": "native observation pending after confirmed send",
                                      "native_capture_updated_at": now()})
        try:
            after = self.backend.latest_turn(binding["thread_id"], self._remaining(deadline))
            if not after or after.get("id") == (before or {}).get("id"):
                remaining = self._remaining(deadline)
                wait_budget = advisory_wait_budget(remaining)
                try:
                    self.backend.wait_startup(state["coordinator"], wait_budget)
                except (RpcError, subprocess.TimeoutExpired):
                    pass
                after = self.backend.latest_turn(binding["thread_id"], self._remaining(deadline))
            if (not after or after.get("id") == (before or {}).get("id")
                    or after.get("status") not in {"inProgress", "completed"}):
                raise ValueError("managed send did not expose a distinct eligible native turn")
            self._record_native_turn(role, entry["attempt"], dispatch_id,
                                     binding["thread_id"], after)
            delivery = next(row["delivery"] for row in self.store.registry()["workers"]
                            if row.get("role") == role and row.get("attempt") == entry["attempt"])
            return {**result, "attempt": entry["attempt"], "dispatch_id": dispatch_id,
                    "delivery": delivery, "native_turn": after}
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            self._record_native_failure(role, entry["attempt"], dispatch_id, str(error))
            return {"decision": "verification_required", "terminal": entry["terminal"],
                    "attempt": entry["attempt"], "dispatch_id": dispatch_id,
                    "delivery": result.get("delivery"), "reason": str(error)}

    def _set_delivery_admission(self, role, attempt, managed, extra=None):
        workers = helper(self.backend)
        path = self.store.directory / "workers.json"
        with workers._registry_lock(path):
            registry = self.store.registry()
            rows = [row for row in registry["workers"] if row.get("role") == role
                    and row.get("attempt") == attempt and row.get("disposition") == "active"]
            if len(rows) != 1:
                raise ValueError("managed delivery identity cannot be persisted")
            delivery = rows[0].setdefault("delivery", {})
            values = dict(extra or {})
            values.update(dispatch_id=managed["dispatch_id"], managed=managed)
            delivery.update(values)
            registry["revision"] = registry.get("revision", 0) + 1
            workers._write_json(path, registry)

    def _recover_delivery_link(self, state, role, entry, pending, workers):
        """Attach only an authentic receipt to its pre-existing admission."""
        from agent_completion import validate_send_result, verify_admission
        managed = pending.get("managed")
        delivery = entry.get("delivery") or {}
        pool = role_pool_for(self.store.directory)
        slot = pool.read()["roles"].get(role, {}) if pool else {}
        binding = state["roles"][role]
        if (pending.get("intent") != "managed_reuse"
                or pending.get("phase") != "dispatching" or not isinstance(managed, dict)
                or pending.get("run") != state["run"]
                or pending.get("attempt") != entry.get("attempt")
                or pending.get("task_file") != entry.get("task_file")
                or slot.get("current_directory") != str(self.store.directory)
                or slot.get("current_run") != state["run"]
                or slot.get("terminal") != entry.get("terminal")
                or type(slot.get("created_ms")) is not int
                or binding.get("terminal") != entry.get("terminal")
                or binding.get("status") != "verified" or not binding.get("thread_id")
                or (pending.get("native_preflight") or {}).get("native_thread_id")
                != binding.get("thread_id")
                or delivery.get("managed") is not None
                or delivery.get("task_digest") != managed.get("task_digest")
                or delivery.get("state") != "started"
                or (validate_send_result(delivery.get("receipt")) or {}).get("started") is not True):
            return False
        terminal = self._terminal(entry["terminal"])
        if (type(terminal.get("created_ms")) is not int
                or terminal["created_ms"] != slot["created_ms"]
                or terminal.get("parent") != state["coordinator"]
                or not pool.owns(self.store.directory, role, terminal)):
            raise ValueError("reuse receipt owner, lease, or worker instance changed")
        verify_admission(self.store.directory, managed, entry, pending,
                         run=state["run"], role=role, attempt=entry["attempt"],
                         dispatch_id=managed["dispatch_id"], include_snapshot=True)
        self._set_delivery_admission(
            role, entry["attempt"], managed,
            {"native_preflight": pending.get("native_preflight"),
             "native_capture": "unknown",
             "native_error": "receipt recovered after admission attachment interruption"})
        return True

    def _recover_initial_link(self, state, role, journal, workers):
        """Register/link a returned initial receipt without repeating Core run."""
        from agent_completion import validate_send_result, verify_admission
        managed = journal.get("managed")
        delivery = journal.get("delivery")
        operation = journal.get("operation_id")
        address = journal.get("terminal")
        metadata = journal.get("metadata")
        binding = state["roles"][role]
        if (journal.get("schema_version") != 1 or journal.get("state") != "receipt_saved"
                or journal.get("intent") != "managed_initial"
                or not isinstance(managed, dict) or not isinstance(delivery, dict)
                or not isinstance(metadata, dict) or journal.get("run") != state["run"]
                or journal.get("coordinator") != state["coordinator"]
                or journal.get("role") != role or type(journal.get("attempt")) is not int
                or binding.get("operation_id") != operation
                or binding.get("terminal") not in {None, address}
                or delivery.get("managed") != managed
                or delivery.get("dispatch_id") != managed.get("dispatch_id")
                or delivery.get("task_digest") != managed.get("task_digest")
                or validate_send_result(delivery.get("receipt")) is None):
            return None
        recovery_delivery = copy.deepcopy(delivery)
        recovery_delivery.setdefault("native_capture", "unknown")
        recovery_delivery.setdefault(
            "native_error", "initial receipt recovered without dispatch-time native capture")
        launch_pending = self._initial_launch_pending(
            state["run"], journal["attempt"], metadata, managed, operation,
            journal.get("fingerprint"))
        pending = {**launch_pending, "terminal": address,
                   "delivery_journal_id": journal["journal_id"]}
        pseudo = {"attempt": journal["attempt"], "task_file": metadata.get("task_file"),
                  "request_digest": metadata.get("request_digest"),
                  "report_file": metadata.get("report_file"), "delivery": {}}
        verify_admission(self.store.directory, managed, pseudo, pending,
                         run=state["run"], role=role, attempt=journal["attempt"],
                         dispatch_id=managed["dispatch_id"], include_snapshot=True)
        pool = role_pool_for(self.store.directory)
        slot = pool.read()["roles"].get(role, {})
        actual_pending = slot.get("pending_task")
        helper_pending = [
            {"run": state["run"], "attempt": journal["attempt"],
             "phase": phase, **metadata}
            for phase in ("recording", "prepared")
        ]
        policy_prepared = self._initial_policy_prepared(
            state["run"], journal["attempt"], metadata, managed, operation)
        recovered_pending = {**pending, "phase": "prepared"}
        allowed_pending = [launch_pending, pending, *helper_pending,
                           policy_prepared, recovered_pending]
        registry = self.store.registry()
        matches = [row for row in registry["workers"] if row.get("role") == role
                   and row.get("attempt") == journal["attempt"]]
        if actual_pending not in allowed_pending:
            raise ValueError("initial receipt recovery pending tuple changed")
        if not matches:
            if actual_pending not in [launch_pending, pending, helper_pending[0]]:
                raise ValueError("initial receipt recovery helper phase is inconsistent")
        elif len(matches) == 1:
            expected_row = {
                "role": role, "terminal": address, "attempt": journal["attempt"],
                "candidate_fingerprint": journal.get("fingerprint"),
                "disposition": "active", **metadata,
                "pool_id": pool.descriptor["id"],
                "origin_run": slot.get("origin_run"),
                "source_run": slot.get("current_run"),
                "recorded_at": matches[0].get("recorded_at"),
            }
            if type(expected_row["recorded_at"]) is not str or not expected_row["recorded_at"]:
                raise ValueError("initial receipt recovery registry timestamp is invalid")
            actual_delivery = matches[0].get("delivery")
            if actual_delivery:
                if actual_delivery not in [delivery, recovery_delivery]:
                    raise ValueError("initial receipt recovery delivery tuple changed")
                expected_row["delivery"] = actual_delivery
            permitted = ([policy_prepared, recovered_pending] if actual_delivery else
                         [helper_pending[0], helper_pending[1], policy_prepared,
                          recovered_pending])
            if matches[0] != expected_row or actual_pending not in permitted:
                raise ValueError("initial receipt recovery registry identity changed")
        else:
            raise ValueError("initial receipt recovery registry identity changed")

        terminal = self._terminal(address)
        labels = terminal.get("labels") or {}
        parent = self._terminal(state["coordinator"])
        expected_parent = pool.descriptor["coordinator_thread"]
        expected_labels = {
            "flow": "herdr-simple", "run": state["run"], "role": role,
            "pool": pool.descriptor["id"], "workspace": pool.descriptor["workspace"],
            "evidence_dir": str(self.store.directory), "pool_operation": operation,
            "stage": metadata.get("stage"), "attempt": str(journal["attempt"]),
        }
        if journal.get("fingerprint"):
            expected_labels["candidate"] = journal["fingerprint"]
        unassociated_slot = {
            "terminal": None, "origin_run": state["run"],
            "origin_directory": str(self.store.directory),
            "current_run": state["run"], "current_directory": str(self.store.directory),
            "pending_task": actual_pending,
        }
        associated_slot = {
            **unassociated_slot, "terminal": address, "created_ms": journal.get("created_ms")}
        expected_slot = associated_slot if slot.get("terminal") == address else unassociated_slot
        if (terminal.get("state") != "live" or terminal.get("parent") != state["coordinator"]
                or parent.get("state") != "live"
                or self.completion_identity(None, parent, expected_parent) != expected_parent
                or any(labels.get(key) != value for key, value in expected_labels.items())
                or type(journal.get("created_ms")) is not int
                or type(terminal.get("created_ms")) is not int
                or journal["created_ms"] != terminal["created_ms"]
                or slot != expected_slot or (matches and slot != associated_slot)):
            raise ValueError("returned initial worker identity changed before receipt recovery")
        registry_path = self.store.directory / "workers.json"
        with workers._registry_lock(registry_path):
            if (pool.read()["roles"].get(role, {}) != slot
                    or self.store.registry() != registry):
                raise ValueError("initial receipt recovery state changed before linkage")
        if binding.get("terminal") is None:
            with self.store.transaction() as latest:
                current = latest["roles"][role]
                if current != binding or current.get("operation_id") != operation \
                        or current.get("terminal") is not None:
                    raise ValueError("initial launch reservation changed before receipt recovery")
                current["terminal"] = address
        if pool.read()["roles"].get(role, {}) != slot:
            raise ValueError("initial receipt recovery slot changed before linkage")
        if not pool.owns(self.store.directory, role, terminal):
            if slot != unassociated_slot:
                raise ValueError("returned initial worker conflicts with the physical role origin")
            pool.new_worker(self.store.directory, role, terminal)
        else:
            if slot != associated_slot:
                raise ValueError("returned initial worker lease changed before receipt recovery")
        if not matches:
            workers.record_worker(self.store.directory / "workers.json", state["run"],
                                  state["coordinator"], role, address, journal["attempt"],
                                  journal.get("fingerprint"), metadata)
        elif (len(matches) != 1 or matches[0].get("terminal") != address
              or any(matches[0].get(key) != value for key, value in metadata.items())
              or matches[0].get("candidate_fingerprint") != journal.get("fingerprint")):
            raise ValueError("initial receipt recovery registry identity changed")
        pool.task_state(role, recovered_pending)
        if not matches or matches[0].get("delivery") != recovery_delivery:
            self._set_delivery_admission(role, journal["attempt"], managed,
                                         recovery_delivery)
        self._mark_delivery_journal_linked(role, journal["journal_id"])
        return next(row for row in self.store.registry()["workers"]
                    if row.get("role") == role and row.get("attempt") == journal["attempt"])

    def _managed_reports(self, role, text, frozen=None):
        primary = re.findall(r"(?m)^Required (?:updated )?(?:report|scope plan):\s*(.+)$", text)
        secondary = re.findall(r"(?m)^Required scope review:\s*(.+)$", text)
        if len(primary) > 1 or len(secondary) > 1:
            raise ValueError("task has ambiguous required report declarations")
        reports = primary + secondary
        if role == "reviewer" and primary and len(secondary) != 1:
            raise ValueError("managed review requires both report and scope review")
        from agent_completion import _parts, validate_fresh_reports
        declared = [raw.strip() for raw in reports]
        if frozen is not None:
            canonical = [_parts(self.store.directory, raw)[0] for raw in declared]
            if canonical != frozen:
                raise ValueError("task report declarations differ from the frozen admission")
            return list(frozen)
        return validate_fresh_reports(self.store.directory, declared)

    def task(self, role, stage, task_file, fingerprint=None, name=None, cwd=None,
             dry_run=False):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._task_locked(
                role, stage, task_file, fingerprint, name, cwd, dry_run)

    def _task_locked(self, role, stage, task_file, fingerprint=None, name=None,
                     cwd=None, dry_run=False):
        """The single business-task entry: discover, attach, reuse or launch."""
        text = Path(task_file).read_text()
        if not text.strip():
            raise ValueError("a complete task is required")
        from agent_completion import RESERVED_PREFIX
        if RESERVED_PREFIX in text:
            raise ValueError("public task text must not contain a reserved completion marker")
        report_matches = re.findall(r"(?m)^Required (?:updated )?(?:report|scope plan):\s*(.+)$", text)
        if len(report_matches) > 1:
            raise ValueError("task must name exactly one primary required report")
        report = report_matches[0].strip() if report_matches else None
        if report and not Path(report).is_absolute():
            raise ValueError("required report path must be absolute")
        report = os.path.abspath(report) if report else None
        request_digest = digest(text)
        pool = role_pool_for(self.store.directory)
        prior_pending = ((pool.read()["roles"].get(role, {}).get("pending_task") or {})
                         if pool else {})
        admission_state = self.store.read()
        journal = self._delivery_journal(admission_state, role)
        recoverable_initial = bool(
            pool and isinstance(journal, dict)
            and journal.get("schema_version") == 1
            and journal.get("state") == "receipt_saved"
            and journal.get("intent") == "managed_initial"
            and journal.get("run") == admission_state["run"]
            and journal.get("coordinator") == admission_state["coordinator"]
            and journal.get("role") == role
            and (journal.get("metadata") or {}).get("request_digest") == request_digest
            and (journal.get("metadata") or {}).get("stage") == stage
            and journal.get("fingerprint") == fingerprint
            and admission_state["roles"][role].get("operation_id")
            == journal.get("operation_id"))
        if self._unlinked_initial_journal(admission_state, role) and not recoverable_initial:
            return {
                "decision": "verification_required",
                "terminal": journal.get("terminal"),
                "attempt": journal.get("attempt"),
                "dispatch_id": (journal.get("managed") or {}).get("dispatch_id"),
                "reason": "an unlinked initial receipt journal requires audited operator resolution",
            }
        prior_managed = ((journal or {}).get("managed") if recoverable_initial else
                         prior_pending.get("managed") if
                         prior_pending.get("request_digest") == request_digest else None)
        frozen_reports = (prior_managed.get("reports")
                          if isinstance(prior_managed, dict) else None)
        managed_reports = (self._managed_reports(role, text, frozen=frozen_reports)
                           if pool and report else [])
        if managed_reports:
            report = managed_reports[0]
        if role == "research" and not managed_reports:
            legacy = Path(report).resolve() if report else None
            if not legacy or not legacy.is_relative_to(self.store.directory):
                raise ValueError("research requires a fresh report path in this run directory")
            if legacy.exists() or legacy.is_symlink():
                raise ValueError("research report already exists; use a new supplement report path")
        workers = helper(self.backend)
        with nullcontext():
            state = self.store.read()
            guard = self._completion_guard(pool, role)
            if guard:
                return {"decision": "verification_required", "terminal": guard.get("terminal"),
                        "attempt": guard.get("attempt"), "dispatch_id": guard.get("dispatch_id"),
                        "reason": "an unresolved completion transition requires exact recovery"}
            gate = workers.check_role(state["run"], state["coordinator"], role, self.store.directory)
            entries = [item for item in self.store.registry()["workers"] if item.get("role") == role]
            active = [item for item in entries if item.get("disposition") == "active"]
            pending = ((pool.read()["roles"].get(role, {}).get("pending_task") or {})
                       if pool else {})
            journal = self._delivery_journal(state, role)
            if gate["decision"] == "blocked" and not recoverable_initial:
                return {"decision": "blocked", "duplicates": gate["duplicates"], "errors": gate["errors"]}
            if dry_run:
                if active:
                    entry = active[-1]
                    decision = "verification_required" if entry.get("delivery") else "prepared"
                    return {"decision": decision, "terminal": entry.get("terminal"),
                            "attempt": entry.get("attempt"), "dry_run": True}
                return {"decision": gate["decision"], "terminal": gate.get("terminal"),
                        "cross_run": gate.get("cross_run", False),
                        "attempt": max((item["attempt"] for item in entries), default=0) + 1,
                        "dry_run": True}
            if recoverable_initial:
                try:
                    recovered = self._recover_initial_link(state, role, journal, workers)
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                    return {"decision": "verification_required", "terminal": journal.get("terminal"),
                            "attempt": journal.get("attempt"),
                            "dispatch_id": (journal.get("managed") or {}).get("dispatch_id"),
                            "reason": str(error)}
                if recovered is None:
                    return {
                        "decision": "verification_required",
                        "terminal": journal.get("terminal"),
                        "attempt": journal.get("attempt"),
                        "dispatch_id": (journal.get("managed") or {}).get("dispatch_id"),
                        "reason": "saved initial receipt is missing or malformed; "
                                  "exact recovery requires audited operator resolution",
                    }
                active = [recovered]
            if active:
                entry = active[-1]
                if entry.get("request_digest") != request_digest:
                    return {"decision": "wait", "terminal": entry["terminal"], "reason": "collect existing task first"}
                pending = ((pool.read()["roles"].get(role, {}).get("pending_task") or {})
                           if pool else {})
                if (pending.get("managed") and not entry.get("delivery")
                        and (entry.get("stage") != stage
                             or entry.get("candidate_fingerprint") != fingerprint)):
                    return {"decision": "verification_required", "terminal": entry["terminal"],
                            "attempt": entry["attempt"],
                            "dispatch_id": pending["managed"].get("dispatch_id"),
                            "reason": "active managed admission stage or candidate fingerprint differs"}
                if entry.get("delivery") and not self._recover_delivery_link(
                        state, role, entry, pending, workers):
                    return {"decision": "verification_required", "terminal": entry["terminal"],
                            "reason": "delivery already attempted; inspect report/receipt"}
                if entry.get("delivery"):
                    return {"decision": "verification_required", "terminal": entry["terminal"],
                            "attempt": entry["attempt"],
                            "dispatch_id": (pending.get("managed") or {}).get("dispatch_id"),
                            "reason": "authentic receipt linked; native capture requires inspection"}
                managed = pending.get("managed")
                if managed:
                    if pending.get("intent") != "managed_reuse" or pending.get("phase") != "admitted":
                        return {"decision": "verification_required", "terminal": entry["terminal"],
                                "attempt": entry["attempt"],
                                "dispatch_id": managed.get("dispatch_id"),
                                "reason": "managed initial or ambiguous admission cannot be retried"}
                    return self._send_managed(state, role, entry, workers, managed)
                binding_intent = state["roles"][role]
                if (managed_reports or (binding_intent.get("pending_managed")
                        and binding_intent.get("pending_managed_attempt") == entry["attempt"])):
                    return {"decision": "verification_required", "terminal": entry["terminal"],
                            "attempt": entry["attempt"],
                            "reason": "managed admission intent is missing or ambiguous"}
                return workers.send_worker(self.store.directory / "workers.json", state["run"], state["coordinator"],
                                           role, entry["terminal"], entry["attempt"], Path(entry["task_file"]))
            if gate["decision"] == "wait":
                return {"decision": "wait", "terminal": gate.get("terminal"), "reason": "existing role busy or reserved"}
            if gate["decision"] == "launch":
                self._check_start_operation(state, role, pool)
            attempt = max((item["attempt"] for item in entries), default=0) + 1
            metadata = {"stage": stage, "request_digest": request_digest}
            if report:
                metadata["report_file"] = report
            handoff = None
            if gate["decision"] == "reuse":
                if pool:
                    row = gate["by_role"][role][0]
                    try:
                        handoff = pool.claim(self.store.directory, role, row, self.backend.command)
                    except ValueError as error:
                        return {"decision": "wait", "terminal": row["address"], "reason": str(error)}
                address = gate["terminal"]
                try:
                    self.bind(role, address)
                    applied = self.apply_role(role)
                except (ValueError, RuntimeError, OSError) as error:
                    return {"decision": "model_required", "terminal": address, "reason": str(error)}
                if applied["status"] != "verified":
                    return {"decision": "model_required", "terminal": address, "model_state": applied}
            dispatch_id = str(uuid.uuid4()) if managed_reports else None
            managed = None
            if dispatch_id:
                from agent_completion import PROTOCOL, footer
                admission_file = self.store.directory / f"admission-{role}-{attempt}-{dispatch_id}.json"
                identity = {"protocol": PROTOCOL,
                            "run_dir": str(self.store.directory), "run": state["run"],
                            "role": role, "attempt": attempt, "dispatch_id": dispatch_id,
                            "reports": managed_reports, "primary_report": managed_reports[0],
                            "admission_file": str(admission_file)}
                text += footer(identity)
            rendered = (f"Business run: {state['run']}\nLogical role: {role}\nTask attempt: {attempt}\n"
                        f"Current evidence directory: {self.store.directory}\n"
                        f"Previous run handoff: {handoff or 'none'}\n"
                        "Terminal origin labels are historical. Follow this complete current task, not prior conversation assumptions.\n\n" + text)
            rendered_path = self.store.directory / f"dispatch-{role}-{attempt}-{uuid.uuid4()}.txt"
            rendered_bytes = rendered.encode()
            with rendered_path.open("xb") as stream:
                stream.write(rendered_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            rendered_path.chmod(0o600)
            metadata["task_file"] = str(rendered_path)
            if handoff:
                metadata["handoff_file"] = handoff
            if dispatch_id:
                admission = {"schema_version": 2, "protocol": PROTOCOL,
                             "run_dir": str(self.store.directory), "run": state["run"],
                             "role": role, "attempt": attempt, "dispatch_id": dispatch_id,
                             "task_file": str(rendered_path),
                             "task_digest": bytes_digest(rendered_bytes),
                             "reports": managed_reports, "primary_report": managed_reports[0],
                             "request_digest": request_digest, "created_at": now()}
                write_json(admission_file, admission)
                managed = {"protocol": PROTOCOL, "dispatch_id": dispatch_id,
                           "admission_file": str(admission_file),
                           "admission_digest": bytes_digest(admission_file.read_bytes()),
                           "task_file": str(rendered_path),
                           "task_digest": admission["task_digest"], "reports": managed_reports,
                           "primary_report": managed_reports[0]}
                with self.store.transaction() as latest:
                    latest["roles"][role]["pending_managed"] = managed
                    latest["roles"][role]["pending_managed_attempt"] = attempt
                    event(latest, "managed_intent", role=role, attempt=attempt,
                          dispatch_id=dispatch_id)
            if gate["decision"] == "launch":
                task_cwd = cwd or (pool.descriptor["workspace"] if pool and role in {"developer", "document", "tester"}
                                   else str(self.store.directory))
                result = self.start(role, stage, attempt, name or f"hs-{state['run']}-{role}"[:32],
                                    task_cwd, FrozenTask(rendered_path, rendered_bytes), fingerprint, metadata=metadata,
                                    managed=managed)
                # Initial delivery was registered by start; never send it twice.
                decision = ("started" if isinstance(result.get("first_message"), dict)
                            and result["first_message"].get("sent") is True
                            and result["first_message"].get("started") is True
                            and result.get("native_bound") is True else "verification_required")
                delivery = next((row.get("delivery") for row in self.store.registry()["workers"]
                                 if row.get("role") == role and row.get("attempt") == attempt), None)
                return {"decision": decision, **result, "attempt": attempt,
                        "dispatch_id": dispatch_id, "delivery": delivery}
            if not pool:
                self.backend.command("label", address, f"stage={stage}", f"role={role}", f"attempt={attempt}")
            workers.record_worker(self.store.directory / "workers.json", state["run"], state["coordinator"],
                                  role, address, attempt, fingerprint, metadata)
            if managed and pool:
                self._pool_pending(pool, role, {"phase": "admitted", "run": state["run"],
                                               "attempt": attempt, **metadata, "managed": managed,
                                               "intent": "managed_reuse"})
            entry = [row for row in self.store.registry()["workers"] if row.get("role") == role
                     and row.get("attempt") == attempt and row.get("disposition") == "active"][0]
            if dispatch_id:
                return self._send_managed(self.store.read(), role, entry, workers, managed)
            return workers.send_worker(self.store.directory / "workers.json", state["run"], state["coordinator"],
                                       role, address, attempt, rendered_path)

    def pool_init(self, workspace=None, dry_run=False):
        if dry_run:
            return {"dry_run": True, "scope": scope_of(self.store.directory, workspace)}
        descriptor = init_pool(self.store.directory, workspace)
        if descriptor is None:
            raise ValueError("pool-init requires frozen coordinator and Workspace")
        with self.store.transaction() as state:
            if state.get("role_pool") and state["role_pool"] != descriptor:
                raise ValueError("existing role-pool scope differs; explicit recovery required")
            state["role_pool"] = descriptor
            state["workspace"] = descriptor["workspace"]
            event(state, "role_pool_initialized", pool_id=descriptor["id"])
        return descriptor

    def pool_adopt(self, role, dry_run=False):
        pool = role_pool_for(self.store.directory)
        if not pool:
            raise ValueError("pool-init is required")
        workers = helper(self.backend)
        with pool.guard():
            state = self.store.read()
            guard = self._completion_guard(pool, role)
            if guard:
                return {"decision": "blocked", "terminal": guard.get("terminal"),
                        "attempt": guard.get("attempt"), "dispatch_id": guard.get("dispatch_id"),
                        "reason": "an unresolved completion transition blocks pool adoption"}
            gate = workers.check_role(state["run"], state["coordinator"], role, self.store.directory)
            if gate["decision"] != "reuse":
                return {"decision": gate["decision"], "details": gate}
            if dry_run:
                return {"decision": "reuse", "terminal": gate["terminal"], "cross_run": gate.get("cross_run"), "dry_run": True}
            packet = pool.claim(self.store.directory, role, gate["by_role"][role][0], self.backend.command)
            binding = self.bind(role, gate["terminal"])
            return {"decision": "attached", "terminal": gate["terminal"], "handoff_file": packet, "binding": binding}


def assert_model_ready(directory, role, terminal, backend=None):
    store = Store(directory)
    if not store.path.exists():
        return  # Legacy runs adopt explicitly; absence is not a verified model.
    deadline = None
    scoped = _MODEL_GATE.get()
    if backend is None and scoped is not None:
        backend, deadline = scoped
    service = Service(directory, backend)
    state = store.read()
    binding = state["roles"][role]
    target = resolve(state, role)["model"]
    if binding["terminal"] != terminal or binding["status"] != "verified":
        raise ValueError("role model not verified; bind/apply before business delivery")
    facts = service.read_thread(service.owned(state, role, terminal, deadline),
                                binding["thread_id"], deadline)
    if facts["model"] != target:
        raise ValueError("actual session model differs from this run's target")


def policy_text(policy):
    q = lambda value: json.dumps(value, ensure_ascii=False)
    lines = ["schema_version = 1", "", "[defaults]",
             "strategy = " + q(policy["defaults"]["strategy"]), 'fallback_mode = "manual"']
    for name, item in policy["strategies"].items():
        lines += ["", f"[strategies.{name}]", "model = " + q(item["model"]),
                  "fallback = " + q(item["fallback"])]
    for role, item in policy["roles"].items():
        key, value = next(iter(item.items()))
        lines += ["", f"[roles.{role}]", key + " = " + q(value)]
    return "\n".join(lines) + "\n"


def save_default(path, roles, selected, dry_run=False):
    # Resolve before locking/replacing, preserving the deployment symlink.
    source = Path(path).resolve(strict=True)
    with locked(source) if not dry_run else nullcontext():
        policy = load_policy(source)
        selection(selected, policy["strategies"])
        for role in roles:
            policy["roles"][role] = copy.deepcopy(selected)
        if not dry_run:
            fd, temporary = tempfile.mkstemp(dir=source.parent, prefix=".agent-model-policy.")
            try:
                with os.fdopen(fd, "w") as stream:
                    stream.write(policy_text(policy))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, source)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return {"dry_run": dry_run, "source": str(source), "digest": digest(policy)}


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "show", "resolve", "set", "restore", "reload",
                                            "next", "bind", "apply", "start", "task", "launch", "policy-set",
                                            "pool-init", "pool-show", "pool-adopt", "pool-release",
                                            "notify", "collect"))
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--policy", type=Path, default=default_policy())
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--all-workers", action="store_true")
    parser.add_argument("--clear-role-overrides", action="store_true")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--model")
    choice.add_argument("--strategy")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--retry", action="store_true")
    parser.add_argument("--terminal")
    parser.add_argument("--thread")
    parser.add_argument("--stage")
    parser.add_argument("--attempt", type=int)
    parser.add_argument("--name")
    parser.add_argument("--cwd")
    parser.add_argument("--workspace")
    parser.add_argument("--reason")
    parser.add_argument("--task-file", type=Path)
    parser.add_argument("--candidate-fingerprint")
    parser.add_argument("--dispatch-id")
    parser.add_argument("--verdict")
    parser.add_argument("--accept", action="store_true")
    parser.add_argument("--report-digest", action="append", default=[])
    parser.add_argument("--reconcile-native-turn")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run and args.command in {"notify", "collect"}:
        print(json.dumps({"error": f"{args.command} does not support dry-run; no backend was accessed"}),
              file=sys.stderr)
        return 2
    if args.command in {"notify", "collect"}:
        allowed = {"--run-dir", "--role", "--attempt", "--dispatch-id"}
        allowed |= ({"--verdict"} if args.command == "notify" else
                    {"--accept", "--report-digest", "--reconcile-native-turn"})
        supplied = {item.split("=", 1)[0] for item in raw_argv if item.startswith("--")}
        unsupported = supplied - allowed
        if unsupported:
            parser.error(f"{args.command} does not support: {', '.join(sorted(unsupported))}")
    backend = Backend()
    try:
        if args.role and args.all_workers:
            raise ValueError("role and all-workers are mutually exclusive")
        if args.command == "launch":
            role = os.environ.get("OPCFLOW_AGENT_ROLE") or args.role
            if role not in ROLES or TEMPLATES[role] != TEMPLATES.get(args.role):
                raise ValueError("launcher role does not match its template contract")
            model = args.model or os.environ.get("OPCFLOW_AGENT_MODEL")
            if args.strategy:
                selected_policy = load_policy(args.policy)
                selection({"strategy": args.strategy}, selected_policy["strategies"])
                model = selected_policy["strategies"][args.strategy]["model"]
            if not model:
                model = resolve({"snapshot": load_policy(args.policy),
                                 "overrides": {"all": None, "roles": {}}}, role)["model"]
            model_name(model)
            if model not in backend.catalog():
                raise ValueError("launcher model unavailable")
            command = ["traex", "--model", model]
            if os.environ.get("OPCFLOW_AGENT_THREAD"):
                command += ["--session-id", str(uuid.UUID(os.environ["OPCFLOW_AGENT_THREAD"]))]
            if args.dry_run:
                result = {"argv": command, "role": role}
            else:
                os.execvp(command[0], command)
                return 0
        elif args.command == "policy-set":
            if not args.role and not args.all_workers:
                raise ValueError("select a role or all-workers")
            selected = {"model": args.model} if args.model else {"strategy": args.strategy}
            # Directory validation is also required for saved defaults.
            policy = load_policy(args.policy)
            selected = selection(selected, policy["strategies"])
            check = policy["strategies"][selected["strategy"]]["model"] if "strategy" in selected else selected["model"]
            if check not in backend.catalog():
                raise ValueError("saved default model unavailable")
            result = save_default(args.policy, [args.role] if args.role else ROLES, selected, args.dry_run)
        else:
            if not args.run_dir:
                raise ValueError("--run-dir is required")
            service = Service(args.run_dir, backend)
            roles = [args.role] if args.role else list(ROLES)
            if args.command in {"notify", "collect"}:
                if not args.role or type(args.attempt) is not int or args.attempt < 1 or not args.dispatch_id:
                    raise ValueError(f"{args.command} requires role, attempt and dispatch-id")
                from agent_completion import CompletionService
                completion = CompletionService(args.run_dir, backend, service.store,
                                               helper(backend), role_pool_for(args.run_dir),
                                               service.completion_identity)
                if args.command == "notify":
                    if not args.verdict:
                        raise ValueError("notify requires a one-line verdict")
                    if "\n" in args.verdict or len(args.verdict) > 80:
                        raise ValueError("notification verdict must be one short line")
                    result = completion.notify(args.role, args.attempt, args.dispatch_id,
                                               args.verdict)
                else:
                    if args.report_digest and not args.accept:
                        raise ValueError("collect report-digest requires --accept")
                    if args.reconcile_native_turn and not args.accept:
                        raise ValueError("native reconciliation requires --accept")
                    result = completion.collect(args.role, args.attempt, args.dispatch_id,
                                                accept=args.accept,
                                                expected_digests=args.report_digest,
                                                reconcile_native_turn=args.reconcile_native_turn)
            elif args.command == "init":
                result = service.store.init(args.policy, args.dry_run, args.workspace)
            elif args.command == "pool-init":
                result = service.pool_init(args.workspace, args.dry_run)
            elif args.command == "pool-show":
                pool = role_pool_for(args.run_dir)
                if not pool:
                    raise ValueError("pool-init is required")
                state = service.store.read()
                with pool.guard():
                    result = {"pool": pool.read(), "live": helper(backend).check_role(state["run"], state["coordinator"], None, args.run_dir)}
            elif args.command == "pool-adopt":
                if not args.role:
                    raise ValueError("pool-adopt requires --role")
                result = service.pool_adopt(args.role, args.dry_run)
            elif args.command == "pool-release":
                if not all((args.role, args.terminal, args.reason)):
                    raise ValueError("pool-release requires role, terminal and reason")
                pool = role_pool_for(args.run_dir)
                if not pool:
                    raise ValueError("pool-init is required")
                with pool.guard():
                    terminal = backend.command("get", args.terminal)
                    pool.release(args.run_dir, args.role, terminal, args.reason, args.dry_run)
                    result = {"decision": "released" if not args.dry_run else "planned", "terminal": args.terminal}
            elif args.command == "show":
                result = service.show()
            elif args.command == "resolve":
                if not args.role:
                    raise ValueError("resolve requires --role")
                result = resolve(service.store.read(), args.role)
            elif args.command in {"set", "restore", "reload"}:
                if args.command != "reload" and not args.role and not args.all_workers:
                    raise ValueError("select a role or all-workers")
                selected = {"model": args.model} if args.model else {"strategy": args.strategy}
                result = service.change(args.command, roles, selected, args.clear_role_overrides, args.dry_run)
                if args.apply:
                    result["application"] = ({item["role"]: {"status": "planned", "target": item["model"]}
                                              for item in result["targets"]} if args.dry_run else service.apply(roles))
            elif args.command == "next":
                if not args.role:
                    raise ValueError("next requires --role")
                result = service.next_model(args.role, args.dry_run)
                if args.apply:
                    result["application"] = service.apply(roles, args.dry_run)
            elif args.command == "bind":
                if not args.role or not args.terminal:
                    raise ValueError("bind requires role and terminal")
                result = service.bind(args.role, args.terminal, args.thread, args.dry_run)
            elif args.command == "apply":
                if args.pending:
                    state = service.store.read()
                    roles = [role for role in roles if state["roles"][role]["status"] == "pending"]
                result = service.apply(roles, args.dry_run, args.retry)
            elif args.command == "task":
                if not args.role or not args.stage or not args.task_file:
                    raise ValueError("task requires role, stage and complete task-file")
                result = service.task(args.role, args.stage, args.task_file, args.candidate_fingerprint,
                                      args.name, args.cwd, args.dry_run)
            else:
                if not all((args.role, args.stage, args.attempt, args.name, args.cwd, args.task_file)):
                    raise ValueError("start requires role, stage, attempt, name, cwd and task-file")
                result = service.start(args.role, args.stage, args.attempt, args.name,
                                       args.cwd, args.task_file, args.candidate_fingerprint, args.dry_run)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        application = result.get("application") if isinstance(result, dict) else None
        if args.command == "apply":
            application = result
        if application and any(item.get("status") not in {"verified", "unbound", "planned"}
                               for item in application.values()):
            return 3  # Pending or partial application is not full success.
        if isinstance(result, dict) and result.get("decision") in {
                "blocked", "wait", "model_required", "verification_required", "deferred",
                "unknown", "failed", "already_claimed"}:
            return 3
        return 0
    except (ValueError, RuntimeError, OSError, TypeError, KeyError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
