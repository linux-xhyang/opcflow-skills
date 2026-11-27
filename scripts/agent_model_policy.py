"""Shared model policy and Coordinator-scoped role task admission; no automatic retries."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import copy
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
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


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(value):
    import hashlib
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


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

    def owned(self, state, role, address):
        registry = self.store.registry()
        matches = [item for item in registry["workers"] if item.get("role") == role
                   and item.get("disposition") in {"active", "reusable"}]
        terminal = self.backend.command("get", address)
        pool = role_pool_for(self.store.directory)
        if pool:
            coordinator = self.backend.command("get", state["coordinator"])
            if coordinator.get("state") != "live" or local_thread(coordinator) != pool.descriptor["coordinator_thread"]:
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

    def read_thread(self, terminal, expected=None):
        thread_id = self.backend.thread_identity(terminal)
        if not thread_id or (expected and thread_id != expected):
            raise ValueError("foreground thread identity could not be proved")
        thread = self.backend.thread(thread_id)
        status = thread.get("status") or {}
        loaded = isinstance(status, dict) and status.get("type") in {"idle", "active", "systemError"}
        if thread.get("id") != thread_id or not loaded or not thread.get("model"):
            raise ValueError("loaded thread model facts unavailable")
        if thread.get("modelProvider") != "trae":
            raise ValueError("this version supports TRAE provider threads only")
        return thread

    def bind(self, role, address, expected=None, dry_run=False):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._bind(role, address, expected, dry_run)

    def _bind(self, role, address, expected=None, dry_run=False):
        state = self.store.read()
        terminal = self.owned(state, role, address)
        thread = self.read_thread(terminal, expected)
        target = resolve(state, role)["model"]
        result = {"terminal": address, "thread_id": thread["id"],
                  "actual_model": thread["model"],
                  "status": "verified" if thread["model"] == target else "planned",
                  "verified_at": now(), "fact_source": "TRAE thread/read"}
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
                if self.backend.thread_identity(terminal) != binding["thread_id"]:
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

    def start(self, role, stage, attempt, name, cwd, task_file, fingerprint=None, dry_run=False, metadata=None):
        pool = role_pool_for(self.store.directory)
        with pool.guard() if pool else nullcontext():
            return self._start(role, stage, attempt, name, cwd, task_file, fingerprint, dry_run, metadata)

    def _start(self, role, stage, attempt, name, cwd, task_file, fingerprint=None, dry_run=False, metadata=None):
        state = self.store.read()
        if state["roles"][role]["status"] in {"launching", "switching", "verification_required"}:
            raise ValueError("an unfinished role operation reserves this worker")
        workers = helper(self.backend)
        pool = role_pool_for(self.store.directory)
        gate = workers.check_role(state["run"], state["coordinator"], role, self.store.directory)
        if gate["decision"] != "launch":
            raise ValueError(f"worker retained: singleton decision={gate['decision']}")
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
        text = Path(task_file).read_text()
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
        with self.store.transaction() as latest:
            if latest["revision"] != state["revision"]:
                raise ValueError("model state changed before launch admission")
            latest["roles"][role]["status"] = "launching"
            event(latest, "launching", role=role, target=target, thread_id=thread_id)
        result = self.backend.run(params)
        terminal = result.get("terminal", result)
        address = terminal.get("address")
        if pool and address:
            pool.new_worker(self.store.directory, role, self.backend.command("get", address))
        message = result.get("first_message")
        if not isinstance(message, dict) or message.get("sent") is not True or message.get("started") is False:
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required", terminal=address,
                                             thread_id=thread_id)
                event(latest, "first_message_unconfirmed", role=role, terminal=address)
            raise ValueError("initial task delivery unconfirmed; inspect the retained terminal")
        try:
            workers.record_worker(self.store.directory / "workers.json", state["run"],
                                  state["coordinator"], role, address, attempt, fingerprint, metadata)
            with workers._registry_lock(self.store.directory / "workers.json"):
                registry = self.store.registry()
                matching = [item for item in registry["workers"] if item.get("role") == role
                            and item.get("attempt") == attempt and item.get("terminal") == address]
                if len(matching) != 1:
                    raise ValueError("initial delivery registry identity changed; inspect retained worker")
                matching[0]["delivery"] = {"state": "started" if message.get("started") is True
                                          else "unconfirmed", "receipt": message, "initial_launch": True}
                registry["revision"] = registry.get("revision", 0) + 1
                workers._write_json(self.store.directory / "workers.json", registry)
        except (ValueError, RuntimeError, OSError):
            finished = False
            try:
                fresh = self.backend.command("get", address)
                fresh_labels = fresh.get("labels") or {}
                if (fresh.get("parent") == state["coordinator"]
                        and fresh_labels.get("run") == state["run"]
                        and fresh_labels.get("role") == role):
                    self.backend.command("interrupt", address)
                    self.backend.command("kill", address)
                    finished = self.backend.command("get", address).get("state") == "finished"
            except (ValueError, RuntimeError, OSError):
                pass
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="failed" if finished else "verification_required",
                                             terminal=address, thread_id=thread_id)
                event(latest, "worker_admission_failed", role=role, terminal=address,
                      attempt=attempt, termination_verified=finished)
            raise
        try:
            binding = self.bind(role, address, thread_id)
        except (ValueError, RuntimeError, OSError):
            # Do not fabricate model/registration success after a live launch.
            with self.store.transaction() as latest:
                latest["roles"][role].update(status="verification_required", terminal=address,
                                             thread_id=thread_id)
                event(latest, "launch_verification_required", role=role, terminal=address)
            raise
        return {"terminal": address, "model": target, "binding": binding,
                "first_message": result.get("first_message")}

    def task(self, role, stage, task_file, fingerprint=None, name=None, cwd=None, dry_run=False):
        """The single business-task entry: discover, attach, reuse or launch."""
        text = Path(task_file).read_text()
        if not text.strip():
            raise ValueError("a complete task is required")
        report_matches = re.findall(r"(?m)^Required (?:updated )?report:\s*(.+)$", text)
        if len(report_matches) > 1:
            raise ValueError("task must name exactly one required report")
        report = report_matches[0].strip() if report_matches else None
        if report and not Path(report).is_absolute():
            raise ValueError("required report path must be absolute")
        report = str(Path(report).resolve()) if report else None
        if role == "research":
            if not report or not Path(report).is_relative_to(self.store.directory):
                raise ValueError("research requires a fresh report path in this run directory")
            if Path(report).exists():
                raise ValueError("research report already exists; use a new supplement report path")
        request_digest = digest(text)
        pool = role_pool_for(self.store.directory)
        workers = helper(self.backend)
        with pool.guard() if pool else nullcontext():
            state = self.store.read()
            gate = workers.check_role(state["run"], state["coordinator"], role, self.store.directory)
            entries = [item for item in self.store.registry()["workers"] if item.get("role") == role]
            active = [item for item in entries if item.get("disposition") == "active"]
            if gate["decision"] == "blocked":
                return {"decision": "blocked", "duplicates": gate["duplicates"], "errors": gate["errors"]}
            if active:
                entry = active[-1]
                if entry.get("request_digest") != request_digest:
                    return {"decision": "wait", "terminal": entry["terminal"], "reason": "collect existing task first"}
                if entry.get("delivery"):
                    return {"decision": "verification_required", "terminal": entry["terminal"],
                            "reason": "delivery already attempted; inspect report/receipt"}
                return workers.send_worker(self.store.directory / "workers.json", state["run"], state["coordinator"],
                                           role, entry["terminal"], entry["attempt"], Path(entry["task_file"]))
            if gate["decision"] == "wait":
                return {"decision": "wait", "terminal": gate.get("terminal"), "reason": "existing role busy or reserved"}
            attempt = max((item["attempt"] for item in entries), default=0) + 1
            metadata = {"stage": stage, "request_digest": request_digest}
            if report:
                metadata["report_file"] = report
            if dry_run:
                return {"decision": gate["decision"], "terminal": gate.get("terminal"),
                        "cross_run": gate.get("cross_run", False), "attempt": attempt, "dry_run": True}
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
            rendered = (f"Business run: {state['run']}\nLogical role: {role}\nTask attempt: {attempt}\n"
                        f"Current evidence directory: {self.store.directory}\n"
                        f"Previous run handoff: {handoff or 'none'}\n"
                        "Terminal origin labels are historical. Follow this complete current task, not prior conversation assumptions.\n\n" + text)
            rendered_path = self.store.directory / f"dispatch-{role}-{attempt}-{uuid.uuid4()}.txt"
            rendered_path.write_text(rendered)
            rendered_path.chmod(0o600)
            metadata["task_file"] = str(rendered_path)
            if handoff:
                metadata["handoff_file"] = handoff
            if gate["decision"] == "launch":
                task_cwd = cwd or (pool.descriptor["workspace"] if pool and role in {"developer", "document", "tester"}
                                   else str(self.store.directory))
                result = self.start(role, stage, attempt, name or f"hs-{state['run']}-{role}"[:32],
                                    task_cwd, rendered_path, fingerprint, metadata=metadata)
                # Initial delivery was registered by start; never send it twice.
                return {"decision": "started" if result["first_message"].get("started") is True
                        else "verification_required", **result, "attempt": attempt}
            if not pool:
                self.backend.command("label", address, f"stage={stage}", f"role={role}", f"attempt={attempt}")
            workers.record_worker(self.store.directory / "workers.json", state["run"], state["coordinator"],
                                  role, address, attempt, fingerprint, metadata)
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
    service = Service(directory, backend)
    state = store.read()
    binding = state["roles"][role]
    target = resolve(state, role)["model"]
    if binding["terminal"] != terminal or binding["status"] != "verified":
        raise ValueError("role model not verified; bind/apply before business delivery")
    facts = service.read_thread(service.owned(state, role, terminal), binding["thread_id"])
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "show", "resolve", "set", "restore", "reload",
                                            "next", "bind", "apply", "start", "task", "launch", "policy-set",
                                            "pool-init", "pool-show", "pool-adopt", "pool-release"))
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
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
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
            if args.command == "init":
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
        if isinstance(result, dict) and result.get("decision") in {"blocked", "wait", "model_required", "verification_required"}:
            return 3
        return 0
    except (ValueError, RuntimeError, OSError, TypeError, KeyError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
