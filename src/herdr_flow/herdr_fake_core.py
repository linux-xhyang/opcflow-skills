from __future__ import annotations

from dataclasses import dataclass
import json
import socket
import threading
from typing import Any, Mapping

from .herdr_connection import HerdrConnection
from .herdr_protocol import validate_method_params, validate_notification_shape


@dataclass(frozen=True, slots=True)
class ScriptedNotification:
    method: str
    params: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ScriptedCall:
    method: str
    params: Mapping[str, Any]
    result: Mapping[str, Any] | None = None
    error: Mapping[str, Any] | None = None
    notifications: tuple[ScriptedNotification, ...] = ()
    disconnect_after: bool = False

    def __post_init__(self) -> None:
        if (self.result is None) == (self.error is None):
            raise ValueError("scripted call needs exactly one result or error")


class StrictFakeCore:
    def __init__(self, script: list[ScriptedCall]) -> None:
        for call in script:
            validate_method_params(call.method, call.params)
            for notification in call.notifications:
                validate_notification_shape(notification.method, notification.params)
        self._script = tuple(script)
        self._received_ids: list[int] = []
        self._consumed = 0
        self._failures: list[str] = []
        self._thread: threading.Thread | None = None
        self._server: socket.socket | None = None

    @property
    def received_request_ids(self) -> tuple[int, ...]:
        return tuple(self._received_ids)

    def connect(self) -> HerdrConnection:
        if self._thread is not None:
            raise RuntimeError("StrictFakeCore permits one connection")
        client, server = socket.socketpair()
        self._server = server
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return HerdrConnection(client)

    def assert_consumed(self) -> None:
        if self._thread is not None:
            self._thread.join(timeout=1)
        if self._thread is not None and self._thread.is_alive():
            raise AssertionError("Fake Core connection did not close")
        if self._failures:
            raise AssertionError("; ".join(self._failures))
        if self._consumed != len(self._script):
            raise AssertionError(
                f"unconsumed scripted interactions: {len(self._script) - self._consumed}"
            )

    def _serve(self) -> None:
        assert self._server is not None
        reader = self._server.makefile("rb")
        try:
            while True:
                line = reader.readline()
                if not line:
                    return
                try:
                    request = json.loads(line)
                    if not self._handle_request(request):
                        return
                except Exception as error:  # captured for the public assertion
                    self._failures.append(str(error))
                    return
        finally:
            reader.close()
            self._server.close()

    def _handle_request(self, request: object) -> bool:
        if not isinstance(request, dict):
            raise AssertionError("request must be an object")
        if set(request) != {"jsonrpc", "id", "method", "params"}:
            raise AssertionError("request has unknown or missing fields")
        if request["jsonrpc"] != "2.0" or type(request["id"]) is not int:
            raise AssertionError("request has invalid JSON-RPC identity")
        request_id = request["id"]
        self._received_ids.append(request_id)
        if self._consumed >= len(self._script):
            raise AssertionError(f"unscripted call: {request['method']}")
        expected = self._script[self._consumed]
        self._consumed += 1
        if request["method"] != expected.method:
            raise AssertionError(
                f"expected method {expected.method}, got {request['method']}"
            )
        if request["params"] != expected.params:
            raise AssertionError(
                f"unexpected params for {expected.method}: {request['params']!r}"
            )
        response: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
        if expected.result is not None:
            response["result"] = dict(expected.result)
        else:
            response["error"] = dict(expected.error or {})
        self._send(response)
        for notification in expected.notifications:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "method": notification.method,
                    "params": dict(notification.params),
                }
            )
        return not expected.disconnect_after

    def _send(self, message: Mapping[str, Any]) -> None:
        assert self._server is not None
        payload = (
            json.dumps(
                message, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            ).encode("utf-8")
            + b"\n"
        )
        self._server.sendall(payload)
