"""Bounded JSON-lines clients and trusted local TRAE thread identity."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time


class RpcError(RuntimeError):
    pass


class Rpc:
    def __init__(self, argv, handshake):
        self.error_log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.error_log)
        self.buffer = b""
        self.sequence = 0
        try:
            method, params = handshake
            self.call(method, params)
            if method == "initialize":
                self.process.stdin.write(b'{"method":"initialized"}\n')
                self.process.stdin.flush()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.process.stdin:
            try:
                self.process.stdin.close()
            except OSError:
                pass
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        if self.process.stdout:
            self.process.stdout.close()
        self.error_log.close()

    def call(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        try:
            self.process.stdin.write((json.dumps({"jsonrpc": "2.0", "id": request_id,
                                                 "method": method, "params": params}) + "\n").encode())
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise RpcError("RPC connection closed") from error
        deadline = time.monotonic() + 90
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                while b"\n" in self.buffer:
                    line, self.buffer = self.buffer.split(b"\n", 1)
                    if not line.strip():
                        continue
                    response = json.loads(line)
                    if response.get("id") != request_id:
                        continue
                    if "error" in response:
                        # Never echo arbitrary server data or credentials.
                        raise RpcError(f"{method} rejected (code {response['error'].get('code')})")
                    result = response.get("result")
                    if not isinstance(result, dict):
                        raise RpcError(f"{method} returned an invalid response")
                    return result
                ready = selector.select(min(1, max(0, deadline - time.monotonic())))
                if ready:
                    data = os.read(self.process.stdout.fileno(), 65536)
                    if not data:
                        self.error_log.seek(0)
                        error = self.error_log.read(4096).decode(errors="replace")
                        if "Operation not permitted" in error or "Permission denied" in error:
                            raise RpcError(f"{method}: local socket/process access denied by execution permissions")
                        if "failed to connect to socket" in error:
                            raise RpcError(f"{method}: local daemon socket unavailable; no daemon was started")
                        raise RpcError(f"{method}: RPC stream ended")
                    self.buffer += data
        raise RpcError(f"{method}: RPC timeout; outcome may be unknown")


def hc(*args):
    result = subprocess.run(["hc", *args, "--json"], capture_output=True,
                            text=True, timeout=90)
    if result.returncode:
        raise RpcError(f"hc {args[0]} failed")
    return json.loads(result.stdout)


def local_thread(terminal):
    """Prove a local foreground thread from argv or selected process identity."""
    foreground = terminal.get("foreground") or {}
    argv = foreground.get("argv") or []
    if len(argv) >= 3 and Path(argv[0]).name in {"traex", "traecli"} and argv[1] == "resume":
        try:
            import uuid
            return str(uuid.UUID(argv[2]))
        except ValueError:
            return None
    for flag in ("--session-id", "--resume"):
        if flag in argv:
            index = argv.index(flag)
            if index + 1 < len(argv):
                try:
                    import uuid
                    return str(uuid.UUID(argv[index + 1]))
                except ValueError:
                    pass
    address = terminal.get("address", "")
    pid = foreground.get("pid")
    if "/" in address or type(pid) is not int:
        return None
    keys = {"HC_TERMINAL_ID", "TRAECLI_THREAD_ID", "TRAECLI_SESSION_INBOX"}
    identity = {}
    try:
        for entry in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            key, _, value = entry.partition(b"=")
            if key.decode(errors="replace") in keys:
                identity[key.decode()] = value.decode()
    except (OSError, UnicodeError):
        result = subprocess.run(["ps", "eww", "-p", str(pid)], capture_output=True,
                                text=True, timeout=5)
        for key, value in re.findall(
            r"(?:^|\s)(HC_TERMINAL_ID|TRAECLI_THREAD_ID|TRAECLI_SESSION_INBOX)=([^\s]+)",
            result.stdout,
        ):
            identity[key] = value
    if identity.get("HC_TERMINAL_ID") != address:
        return None
    inbox = identity.get("TRAECLI_SESSION_INBOX", "")
    paths = []
    if ".jsonl.artifacts/" in inbox:
        paths.append(Path(inbox.partition(".jsonl.artifacts/")[0] + ".jsonl"))
    created_ms = terminal.get("created_ms")
    cwd = foreground.get("cwd") or terminal.get("cwd")
    if type(created_ms) is not int or not isinstance(cwd, str):
        return None
    date = datetime.fromtimestamp(created_ms / 1000, timezone.utc)
    base = Path(os.environ.get("TRAE_HOME", str(Path.home() / ".trae"))) / "cli/sessions"
    for offset in (-1, 0, 1):
        day = date + timedelta(days=offset)
        paths.extend((base / day.strftime("%Y/%m/%d")).glob("*.jsonl"))
    matches = set()
    for path in set(paths):
        try:
            with path.open() as stream:
                meta = json.loads(stream.readline())
            payload = meta.get("payload") or {}
            if meta.get("type") != "session_meta":
                continue
            started = datetime.fromisoformat(payload["timestamp"].replace("Z", "+00:00"))
            lag = int(started.timestamp() * 1000) - created_ms
            if (-10000 <= lag <= 120000
                    and os.path.realpath(payload["cwd"]) == os.path.realpath(cwd)
                    and isinstance(payload.get("id"), str)):
                matches.add(payload["id"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    # Environment hints can be inherited from an earlier caller. Require a
    # unique startup/cwd match and ownership of the actual foreground process.
    return next(iter(matches)) if len(matches) == 1 else None


class Backend:
    command = staticmethod(hc)
    thread_identity = staticmethod(local_thread)

    def catalog(self):
        result = subprocess.run(["traex", "models", "--json"], capture_output=True,
                                text=True, timeout=60)
        if result.returncode:
            raise RpcError("TRAE model directory unavailable")
        value = json.loads(result.stdout)
        if isinstance(value, dict):
            value = value.get("data", value.get("models"))
        if not isinstance(value, list):
            raise RpcError("TRAE model directory format unsupported")
        if not value:
            # Some versions expose only locally configured models through the
            # CLI. Query the already-running daemon's native directory too.
            with self.trae() as rpc:
                cursor = None
                value = []
                for _ in range(20):
                    params = {"includeHidden": False}
                    if cursor:
                        params["cursor"] = cursor
                    page = rpc.call("model/list", params)
                    value.extend(page.get("data", []))
                    cursor = page.get("nextCursor")
                    if not cursor:
                        break
                else:
                    raise RpcError("TRAE model directory pagination did not finish")
        names = set()
        for model in value:
            if not isinstance(model, dict) or model.get("hidden"):
                continue
            provider = model.get("modelProviderId") or model.get("provider")
            if provider not in (None, "trae"):
                continue
            for key in ("id", "model", "name", "displayName"):
                if isinstance(model.get(key), str):
                    names.add(model[key])
        if not names:
            raise RpcError("TRAE model directory is empty; check the daemon and login")
        return names

    def thread(self, thread_id):
        with self.trae() as rpc:
            return rpc.call("thread/read", {"threadId": thread_id,
                                            "includeTurns": False})["thread"]

    def switch(self, thread_id, model):
        with self.trae() as rpc:
            return rpc.call("thread/settings/update", {"threadId": thread_id,
                                                       "model": model})

    @staticmethod
    def trae():
        return Rpc(["traex", "app-server", "proxy"], ("initialize", {
            "clientInfo": {"name": "opc-agent-model", "version": "1.0.0"},
            "capabilities": {"experimentalApi": True},
        }))

    def run(self, params):
        with Rpc(["hc", "connect"], ("hello", {"generation": 1, "framed": False})) as rpc:
            return rpc.call("terminal.run", params)
