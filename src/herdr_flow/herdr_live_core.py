from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from types import MappingProxyType
from typing import Any, Mapping

from .herdr_connection import HerdrConnection


@dataclass(frozen=True, slots=True)
class CoreTeardownFacts:
    stop_confirmed: bool = False
    holder_stopped: bool = False
    socket_removed: bool = False
    root_removed: bool = False


class IsolatedCoreHarness:
    """Own one short-lived Core whose paths cannot alias operator state."""

    def __init__(self, hc_path: Path) -> None:
        self.hc_path = hc_path.resolve()
        self.root = Path(tempfile.mkdtemp(prefix="hf4-", dir="/tmp"))
        self.session = f"hf4{secrets.token_hex(4)}"
        self.home = self.root / "home"
        self.config_root = self.root / "config"
        self.state_root = self.root / "state"
        self.runtime_root = self.root / "run"
        self.artifact_root = self.root / "artifacts"
        self.socket_path = self.runtime_root / "core.sock"
        self.status_emitter_path = self.root / "bin" / "status_emitter.py"
        self.status_template_path = (
            self.config_root / "herdr-core" / "templates" / "hf-status.md"
        )
        self._started = False
        self.schema_sha256: str | None = None
        self.teardown = CoreTeardownFacts()

    @property
    def environment(self) -> Mapping[str, str]:
        allowed = {
            key: os.environ[key]
            for key in (
                "LANG",
                "LC_ALL",
                "LOGNAME",
                "PATH",
                "SHELL",
                "TMPDIR",
                "USER",
                "__CF_USER_TEXT_ENCODING",
            )
            if key in os.environ
        }
        allowed.update(
            {
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.config_root),
                "XDG_STATE_HOME": str(self.state_root),
                "XDG_RUNTIME_DIR": str(self.runtime_root),
                "HC_SESSION": self.session,
                "HC_SOCKET": str(self.socket_path),
                "HERDR_FLOW_ARTIFACT_ROOT": str(self.artifact_root),
            }
        )
        return MappingProxyType(allowed)

    def __enter__(self) -> "IsolatedCoreHarness":
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            self.stop()
        except Exception as cleanup_error:
            if isinstance(exc, BaseException):
                exc.add_note(f"isolated Core teardown also failed: {cleanup_error}")
                return
            raise

    def prepare(self) -> None:
        for path in (
            self.home,
            self.config_root,
            self.state_root,
            self.runtime_root,
            self.artifact_root,
            self.status_emitter_path.parent,
            self.status_template_path.parent,
        ):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        config_path = self.config_root / "herdr-core" / "config.toml"
        config_path.write_text("notes = false\nwait_timeout = 5\n", encoding="utf-8")
        self.status_emitter_path.write_text(_STATUS_EMITTER, encoding="utf-8")
        self.status_emitter_path.chmod(0o700)
        command = f"{shlex.quote(sys.executable)} {shlex.quote(str(self.status_emitter_path))}"
        self.status_template_path.write_text(
            "---\n"
            "name: hf-status\n"
            "description: deterministic isolated T3 status emitter\n"
            f"command: {command}\n"
            "---\n\n"
            "Run the deterministic T3 status sequence.\n",
            encoding="utf-8",
        )

    def start(self) -> None:
        if self._started:
            raise RuntimeError("isolated Core harness is already started")
        try:
            self.prepare()
            schema = self._run(["schema"]).stdout
            self.schema_sha256 = hashlib.sha256(schema).hexdigest()
            result = self._run_json(["server", "start", "--json"])
            self._started = True
            if (
                not isinstance(result.get("core"), dict)
                or type(result.get("pid")) is not int
            ):
                raise RuntimeError("isolated Core did not return its identity and pid")
            self._wait_for(
                lambda: self.socket_path.exists(), "Core socket was not created"
            )
        except Exception as error:
            if self.socket_path.exists():
                self._started = True
            try:
                self.stop()
            except Exception as cleanup_error:
                error.add_note(f"isolated Core startup cleanup failed: {cleanup_error}")
            raise

    def connect(self) -> HerdrConnection:
        if not self._started:
            raise RuntimeError("isolated Core harness is not started")
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.connect(str(self.socket_path))
        except Exception:
            connection.close()
            raise
        return HerdrConnection(connection)

    def stop(self) -> None:
        stop_confirmed = self.teardown.stop_confirmed
        holder_pid: int | None = None
        failure: Exception | None = None
        if self._started:
            try:
                status = self._run_json(["server", "status", "--json"])
                holder = status.get("holder")
                if isinstance(holder, dict) and type(holder.get("pid")) is int:
                    holder_pid = holder["pid"]
                result = self._run_json(["server", "stop", "--json"])
                stop_confirmed = result.get("stopped") is True
            except Exception as error:
                failure = error
            finally:
                self._started = False
            try:
                self._wait_for(
                    lambda: not self.socket_path.exists(),
                    "isolated Core socket remained after stop",
                )
            except Exception as error:
                if failure is None:
                    failure = error
        socket_removed = not self.socket_path.exists()
        holder_stopped = holder_pid is None or self._wait_for_process_exit(holder_pid)
        if socket_removed and self.root.exists():
            shutil.rmtree(self.root)
        self.teardown = CoreTeardownFacts(
            stop_confirmed=stop_confirmed,
            holder_stopped=holder_stopped,
            socket_removed=socket_removed,
            root_removed=not self.root.exists(),
        )
        if not holder_stopped and failure is None:
            failure = RuntimeError("isolated Core holder remained after stop")
        if failure is not None:
            raise RuntimeError("isolated Core teardown failed") from failure

    def _run(self, arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
        if not self.hc_path.is_file():
            raise RuntimeError(f"hc binary does not exist: {self.hc_path}")
        return subprocess.run(
            [str(self.hc_path), *arguments],
            env=dict(self.environment),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=15,
        )

    def _run_json(self, arguments: list[str]) -> Mapping[str, Any]:
        completed = self._run(arguments)
        try:
            value = json.loads(completed.stdout)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise RuntimeError("hc did not return structured JSON") from error
        if not isinstance(value, dict):
            raise RuntimeError("hc JSON result must be an object")
        return value

    @staticmethod
    def _wait_for(predicate: Any, message: str) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        raise RuntimeError(message)

    @staticmethod
    def _wait_for_process_exit(pid: int) -> bool:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
            time.sleep(0.02)
        return False


_STATUS_EMITTER = r"""from __future__ import annotations

import sys


def status(value: str) -> None:
    sys.stdout.write("\x1b]7501;" + value + "\x07")
    sys.stdout.flush()


status("state=idle:app=herdr-flow-t3")
for line in sys.stdin:
    status("state=working:app=herdr-flow-t3")
    print("received:" + line.rstrip("\n"), flush=True)
    status("state=done:app=herdr-flow-t3")
    status("state=idle:app=herdr-flow-t3")
"""
