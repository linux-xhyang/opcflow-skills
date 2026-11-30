"""Bounded JSON-lines clients and trusted local TRAE thread identity."""
from __future__ import annotations

import json
import os
import base64
import hashlib
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time
import socket
import stat
import struct


class RpcError(RuntimeError):
    pass


class UnixWebSocketRpc:
    """The running TRAE control socket speaks WebSocket, not JSON lines."""
    MAX_MESSAGE = 8 * 1024 * 1024

    def __init__(self, path, timeout=20, deadline=None):
        self.connection = None
        self.buffer = b""
        self.sequence = 0
        self.deadline = deadline if deadline is not None else time.monotonic() + timeout
        try:
            self._remaining()
            path = Path(path).resolve(strict=True)
            info = path.stat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise RpcError("TRAE control endpoint must be an owned Unix socket")
            self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.connection.settimeout(self._remaining())
            self.connection.connect(str(path))
            key = base64.b64encode(os.urandom(16)).decode()
            request = ("GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                       "Connection: Upgrade\r\nSec-WebSocket-Key: " + key +
                       "\r\nSec-WebSocket-Version: 13\r\n\r\n")
            self.connection.settimeout(self._remaining())
            self.connection.sendall(request.encode())
            while b"\r\n\r\n" not in self.buffer:
                if len(self.buffer) > 16384:
                    raise RpcError("TRAE WebSocket upgrade header is too large")
                self._receive(self.deadline)
            header, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
            if len(header) > 16384:
                raise RpcError("TRAE WebSocket upgrade header is too large")
            lines = header.decode("ascii").split("\r\n")
            fields = {key.lower(): value.strip() for key, value in
                      (line.split(":", 1) for line in lines[1:] if ":" in line)}
            expected = base64.b64encode(hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            if (lines[0].split()[:2] != ["HTTP/1.1", "101"]
                    or fields.get("sec-websocket-accept", "") != expected
                    or fields.get("upgrade", "").lower() != "websocket"
                    or "upgrade" not in {item.strip().lower() for item in fields.get("connection", "").split(",")}
                    or "sec-websocket-extensions" in fields):
                raise RpcError("TRAE WebSocket upgrade could not be verified")
            self.call("initialize", {"clientInfo": {"name": "opc-agent-model", "title": None,
                                                      "version": "1.0.0"},
                                     "capabilities": {"experimentalApi": True}})
            self._send(json.dumps({"method": "initialized"}).encode())
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def _remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RpcError("TRAE control RPC timeout; outcome may be unknown")
        return remaining

    def _receive(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RpcError("TRAE control RPC timeout; outcome may be unknown")
        self.connection.settimeout(remaining)
        try:
            data = self.connection.recv(65536)
        except TimeoutError as error:
            raise RpcError("TRAE control RPC timeout; outcome may be unknown") from error
        if not data:
            raise RpcError("TRAE control socket closed")
        self.buffer += data

    def _exact(self, count, deadline):
        while len(self.buffer) < count:
            self._receive(deadline)
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def _send(self, data, opcode=1):
        length = len(data)
        if length > self.MAX_MESSAGE:
            raise RpcError("TRAE control message too large")
        mask = os.urandom(4)
        if length < 126:
            header = bytes([0x80 | opcode, 0x80 | length])
        elif length < 65536:
            header = bytes([0x80 | opcode, 0xFE]) + struct.pack("!H", length)
        else:
            header = bytes([0x80 | opcode, 0xFF]) + struct.pack("!Q", length)
        self.connection.settimeout(self._remaining())
        self.connection.sendall(header + mask + bytes(value ^ mask[index % 4]
                                                     for index, value in enumerate(data)))

    def _message(self, deadline):
        message = bytearray()
        fragmented = False
        while True:
            first, second = self._exact(2, deadline)
            final, opcode, length = bool(first & 0x80), first & 15, second & 127
            if first & 0x70 or second & 0x80:
                raise RpcError("unsupported TRAE WebSocket frame")
            if length == 126:
                length = struct.unpack("!H", self._exact(2, deadline))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._exact(8, deadline))[0]
            if opcode >= 8 and (not final or length > 125):
                raise RpcError("invalid TRAE WebSocket control frame")
            if opcode < 8 and length + len(message) > self.MAX_MESSAGE:
                raise RpcError("TRAE control message too large")
            data = self._exact(length, deadline)
            if opcode == 8:
                raise RpcError("TRAE control socket closed")
            if opcode == 9:
                self._send(data, opcode=10)
                continue
            if opcode == 10:
                continue
            if (opcode == 1 and fragmented) or (opcode == 0 and not fragmented) or opcode not in {0, 1}:
                raise RpcError("invalid TRAE WebSocket continuation")
            message.extend(data)
            if final:
                return bytes(message)
            fragmented = True

    def call(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        self._send(json.dumps({"id": request_id, "method": method, "params": params}).encode())
        while True:
            self._remaining()
            try:
                response = json.loads(self._message(self.deadline))
            except (ValueError, UnicodeError) as error:
                raise RpcError("invalid TRAE control response") from error
            if not isinstance(response, dict):
                raise RpcError("invalid TRAE control response")
            if response.get("id") != request_id:
                continue
            if "error" in response:
                error = response["error"]
                code = error.get("code") if isinstance(error, dict) else "invalid"
                raise RpcError(f"{method} rejected (code {code})")
            result = response.get("result")
            if not isinstance(result, dict):
                raise RpcError(f"{method} returned an invalid response")
            return result


class Rpc:
    def __init__(self, argv, handshake, timeout=90):
        self.error_log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.error_log)
        self.buffer = b""
        self.sequence = 0
        self.deadline = time.monotonic() + timeout
        try:
            method, params = handshake
            self.call(method, params)
            if method == "initialize":
                self._write(b'{"method":"initialized"}\n')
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
            self.process.stdin = None
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=max(0.001, self.deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            # This is only the owned hc-connect proxy, never the worker.  Do
            # not let proxy teardown escape the caller's absolute deadline.
            self.process.kill()
            self.process.poll()
        if self.process.stdout:
            self.process.stdout.close()
        self.error_log.close()

    def _write(self, data):
        descriptor = self.process.stdin.fileno()
        os.set_blocking(descriptor, False)
        view = memoryview(data)
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_WRITE)
            while view:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise RpcError("RPC write timeout; outcome may be unknown")
                try:
                    written = os.write(descriptor, view)
                except BlockingIOError:
                    continue
                if written <= 0:
                    raise RpcError("RPC connection closed")
                view = view[written:]

    def call(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        try:
            self._write((json.dumps({"jsonrpc": "2.0", "id": request_id,
                                     "method": method, "params": params}) + "\n").encode())
        except (OSError, ValueError) as error:
            raise RpcError("RPC connection closed") from error
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while time.monotonic() < self.deadline:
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
                ready = selector.select(min(1, max(0, self.deadline - time.monotonic())))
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


def hc(*args, _timeout=90):
    result = subprocess.run(["hc", *args, "--json"], capture_output=True,
                            text=True, timeout=max(0.001, _timeout))
    if result.returncode:
        raise RpcError(f"hc {args[0]} failed")
    return json.loads(result.stdout)


def local_thread(terminal, timeout=5):
    """Prove a local foreground thread from argv or selected process identity."""
    foreground = terminal.get("foreground") or {}
    argv = foreground.get("argv") or []
    program = Path(argv[0]).name if argv else foreground.get("name")
    if program not in {"traex", "traecli"}:
        return None
    if len(argv) >= 3 and Path(argv[0]).name in {"traex", "traecli"} and argv[1] == "resume":
        try:
            import uuid
            return str(uuid.UUID(argv[2]))
        except ValueError:
            return None
    # A launch alias requires its separately registered nonce challenge. An
    # inherited inbox must never grant identity to an alias-started process.
    if "--session-id" in argv:
        return None
    # --session-id is a title/legacy alias on current TRAE, not native identity.
    for flag in ("--resume",):
        if flag in argv:
            index = argv.index(flag)
            if index + 1 < len(argv):
                try:
                    import uuid
                    return str(uuid.UUID(argv[index + 1]))
                except ValueError:
                    pass
    # A plain CLI process exposes no independent native ownership proof here.
    # TRAECLI_THREAD_ID, TRAECLI_SESSION_INBOX, cwd, timestamps and
    # HC_TERMINAL_ID can all be inherited together from one parent.  Agreement
    # between those values, even on a stable PID, therefore cannot authorize a
    # thread.  Callers must use exact resume argv or the separately registered
    # launch nonce proof in Backend.launch_thread_identity; otherwise they fail
    # closed and surface action_required.
    return None


class Backend:
    command = staticmethod(hc)

    @staticmethod
    def command_timeout(*args, timeout=90):
        return hc(*args, _timeout=timeout)

    def thread_identity(self, terminal, timeout=5):
        deadline = time.monotonic() + timeout
        foreground = terminal.get("foreground") or {}
        signature = (terminal.get("address"), terminal.get("state"), terminal.get("pid"),
                     terminal.get("created_ms"), foreground.get("pid"),
                     tuple(foreground.get("argv") or []), foreground.get("cwd"))
        native = local_thread(terminal, max(0.001, deadline - time.monotonic()))
        if not native:
            return None
        fresh = self.get_terminal(terminal.get("address"), max(0.001, deadline - time.monotonic()))
        current = fresh.get("foreground") or {}
        fresh_signature = (fresh.get("address"), fresh.get("state"), fresh.get("pid"),
                           fresh.get("created_ms"), current.get("pid"),
                           tuple(current.get("argv") or []), current.get("cwd"))
        if fresh_signature != signature:
            return None
        return native if local_thread(fresh, max(0.001, deadline - time.monotonic())) == native else None

    def launch_thread_identity(self, terminal, token, timeout=5, expected=None):
        """Resolve only a registered opaque launch challenge, never a title hint."""
        import uuid
        deadline = time.monotonic() + timeout

        def remaining():
            value = deadline - time.monotonic()
            if value <= 0:
                raise RpcError("registered launch identity deadline expired")
            return value

        def instance(value):
            foreground = value.get("foreground") or {}
            argv = foreground.get("argv") or []
            title = value.get("title") or ""
            # The CLI's current OSC title must still echo the opaque challenge.
            title = re.sub(r"^[\u2800-\u28ff] ", "", title)
            if (value.get("state") != "live" or type(foreground.get("pid")) is not int
                    or foreground["pid"] != value.get("pid") or not argv
                    or Path(argv[0]).name not in {"traex", "traecli"}
                    or argv.count("--session-id") != 1
                    or argv.index("--session-id") + 1 >= len(argv)
                    or argv[argv.index("--session-id") + 1] != token
                    or not (title == token or title.startswith(token + " | "))
                    or type(value.get("created_ms")) is not int
                    or not isinstance(foreground.get("cwd"), str)):
                return None
            labels = value.get("labels") or {}
            return (value.get("address"), value.get("parent"), value["pid"],
                    value["created_ms"], tuple(argv), os.path.realpath(foreground["cwd"]),
                    labels.get("role"), labels.get("pool"), labels.get("pool_operation"))

        try:
            if not isinstance(token, str) or str(uuid.UUID(token)) != token or uuid.UUID(token).version != 4:
                return None
            before = instance(terminal)
            if before is None or not before[0] or "/" in before[0]:
                return None
            current = self.get_terminal(before[0], remaining())
            if instance(current) != before:
                return None
            pid = before[2]
            try:
                environment = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
                owners = [entry.partition(b"=")[2].decode() for entry in environment
                          if entry.partition(b"=")[0] == b"HC_TERMINAL_ID"]
            except (OSError, UnicodeError):
                process = subprocess.run(["ps", "eww", "-p", str(pid)], capture_output=True,
                                         text=True, timeout=min(5, remaining()))
                if process.returncode:
                    return None
                owners = re.findall(r"(?:^|\s)HC_TERMINAL_ID=([^\s]+)", process.stdout)
            if owners != [before[0]]:
                return None
            with self.trae(deadline=deadline) as rpc:
                result = rpc.call("thread/list", {"searchTerm": token, "limit": 2,
                                                  "archived": False, "useStateDbOnly": True})
            remaining()
            if (not isinstance(result, dict) or "nextCursor" not in result
                    or result["nextCursor"] is not None
                    or not isinstance(result.get("data"), list) or len(result["data"]) != 1):
                return None
            row = result["data"][0]
            if (not isinstance(row, dict) or row.get("name") != token
                    or row.get("source") != "cli" or row.get("modelProvider") != "trae"
                    or not isinstance(row.get("cwd"), str) or os.path.realpath(row["cwd"]) != before[5]
                    or type(row.get("createdAt")) is not int
                    or abs(row["createdAt"] * 1000 - before[3]) > 5000):
                return None
            native = str(uuid.UUID(row["id"]))
            if expected is not None and native != expected:
                return None
            if instance(self.get_terminal(before[0], remaining())) != before:
                return None
            remaining()
            return native
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired):
            return None

    @staticmethod
    def get_terminal(address, timeout=90):
        return hc("get", address, _timeout=timeout)

    @staticmethod
    def wait_startup(coordinator, timeout):
        return hc("wait", "--children", "any", "--timeout", str(max(0.001, timeout)),
                  coordinator, _timeout=timeout)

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

    def thread(self, thread_id, timeout=20):
        with self.trae(timeout) as rpc:
            return rpc.call("thread/read", {"threadId": thread_id,
                                            "includeTurns": False})["thread"]

    def switch(self, thread_id, model):
        with self.trae() as rpc:
            return rpc.call("thread/settings/update", {"threadId": thread_id,
                                                       "model": model})

    @staticmethod
    def trae(timeout=20, deadline=None):
        shared = Path(os.environ.get("TRAE_HOME", str(Path.home() / ".trae")))
        private = Path(os.environ.get("TRAECLI_HOME", str(shared / "cli")))
        return UnixWebSocketRpc(private / "app-server-control/app-server-control.sock",
                                timeout=timeout, deadline=deadline)

    def latest_turn(self, thread_id, timeout=20):
        """Return the newest native turn summary without scanning history."""
        if not isinstance(thread_id, str) or not thread_id:
            raise RpcError("native thread identity is required")
        deadline = time.monotonic() + timeout
        with self.trae(deadline=deadline) as rpc:
            result = rpc.call("thread/turns/list", {
                "threadId": thread_id,
                "limit": 1,
                "sortDirection": "desc",
                "itemsView": "summary",
            })
        data = result.get("data")
        if ("nextCursor" not in result or (result["nextCursor"] is not None
                and not isinstance(result["nextCursor"], str))
                or not isinstance(data, list) or len(data) > 1):
            raise RpcError("thread/turns/list returned invalid summary data")
        if not data:
            return None
        item = data[0]
        status = item.get("status") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or not item["id"] or type(status) is not str or status not in
                {"inProgress", "completed", "failed", "interrupted"}):
            raise RpcError("thread/turns/list returned an invalid turn summary")
        return {"id": item["id"], "status": status}

    def latest_turn_full(self, thread_id, timeout=20):
        """Return only the newest turn's single user text for explicit reconciliation."""
        if not isinstance(thread_id, str) or not thread_id:
            raise RpcError("native thread identity is required")
        deadline = time.monotonic() + timeout
        with self.trae(deadline=deadline) as rpc:
            result = rpc.call("thread/turns/list", {
                "threadId": thread_id, "limit": 1, "sortDirection": "desc",
                "itemsView": "full",
            })
        data = result.get("data")
        if ("nextCursor" not in result or (result["nextCursor"] is not None
                and not isinstance(result["nextCursor"], str))
                or not isinstance(data, list) or len(data) != 1):
            raise RpcError("thread/turns/list returned invalid full data")
        turn = data[0]
        status = turn.get("status") if isinstance(turn, dict) else None
        items = turn.get("items") if isinstance(turn, dict) else None
        if (not isinstance(turn, dict) or turn.get("itemsView") != "full"
                or not isinstance(turn.get("id"), str)
                or not turn["id"] or type(status) is not str
                or status not in {"inProgress", "completed", "failed", "interrupted"}
                or not isinstance(items, list)):
            raise RpcError("thread/turns/list returned an invalid full turn")
        item_types = {
            "functionCallOutput", "userMessage", "taskNotification", "hookPrompt",
            "agentMessage", "sessionPeerMessage", "plan", "reasoning",
            "commandExecution", "terminalInteraction", "fileChange", "mcpToolCall",
            "dynamicToolCall", "collabAgentToolCall", "subAgentActivity", "webSearch",
            "imageView", "imageGeneration", "enteredReviewMode", "exitedReviewMode",
            "worktreeSessionEntered", "worktreeSessionExited", "contextCompaction", "sleep",
        }
        if any(not isinstance(item, dict) or type(item.get("id")) is not str
               or not item["id"] or type(item.get("type")) is not str
               or not item["type"] or item["type"] not in item_types for item in items):
            raise RpcError("full turn contains a malformed item envelope")
        users = [item for item in items if item["type"] == "userMessage"]
        if len(users) != 1 or not isinstance(users[0].get("content"), list):
            raise RpcError("full turn must contain exactly one user message")
        content = users[0]["content"]
        if (len(content) != 1 or not isinstance(content[0], dict)
                or content[0].get("type") != "text"
                or not isinstance(content[0].get("text"), str)):
            raise RpcError("full turn user input is not one text item")
        return {"id": turn["id"], "status": status, "user_input": content[0]["text"]}

    def run(self, params, timeout=90):
        with Rpc(["hc", "connect"], ("hello", {"generation": 1, "framed": False}),
                 timeout=timeout) as rpc:
            return rpc.call("terminal.run", params)
