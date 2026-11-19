from __future__ import annotations

from dataclasses import dataclass
import json
import socket
from typing import Any, Mapping

PROTOCOL_GENERATION = 1


class HerdrConnectionError(RuntimeError):
    pass


class HerdrProtocolError(HerdrConnectionError):
    pass


class HerdrRpcError(HerdrConnectionError):
    def __init__(
        self,
        *,
        code: int,
        message: str,
        kind: str,
        data: Mapping[str, Any],
    ) -> None:
        super().__init__(f"Herdr RPC {kind}: {message}")
        self.code = code
        self.message = message
        self.kind = kind
        self.data = dict(data)


@dataclass(frozen=True, slots=True)
class HerdrWelcome:
    generation: int
    version: str
    core_id: str
    core_name: str
    framed: bool
    methods: tuple[str, ...]
    features: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HerdrNotification:
    method: str
    params: Mapping[str, Any]


class HerdrConnection:
    def __init__(self, connection: socket.socket) -> None:
        self._socket = connection
        self._reader = connection.makefile("rb")
        self._next_request_id = 1
        self._closed = False
        self._notifications: list[Mapping[str, Any]] = []

    def __enter__(self) -> "HerdrConnection":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def handshake(self) -> HerdrWelcome:
        result = self.call(
            "hello", {"generation": PROTOCOL_GENERATION, "framed": False}
        )
        required = {
            "generation",
            "version",
            "core",
            "framed",
            "methods",
            "features",
        }
        if not required.issubset(result):
            raise HerdrProtocolError("hello result is missing required fields")
        core = result["core"]
        if not isinstance(core, dict):
            raise HerdrProtocolError("hello core identity must be an object")
        generation = result["generation"]
        if generation != PROTOCOL_GENERATION:
            raise HerdrProtocolError(
                f"unsupported Herdr protocol generation: {generation!r}"
            )
        try:
            welcome = HerdrWelcome(
                generation=generation,
                version=_require_string(result, "version"),
                core_id=_require_string(core, "id"),
                core_name=_require_string(core, "name"),
                framed=_require_bool(result, "framed"),
                methods=_require_string_tuple(result, "methods"),
                features=_require_string_tuple(result, "features"),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise HerdrProtocolError(str(error)) from error
        if welcome.framed:
            raise HerdrProtocolError("Core did not accept plain JSON-lines framing")
        return welcome

    def call(self, method: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        if self._closed:
            raise HerdrConnectionError("Herdr connection is closed")
        request_id = self._next_request_id
        self._next_request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": dict(params),
        }
        payload = (
            json.dumps(
                request, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            ).encode("utf-8")
            + b"\n"
        )
        try:
            self._socket.sendall(payload)
        except OSError as error:
            raise HerdrConnectionError("failed to write Herdr request") from error

        while True:
            message = self._read_message()
            if "id" not in message:
                self._notifications.append(message)
                continue
            if message.get("id") != request_id:
                raise HerdrProtocolError("response ID does not match active request")
            keys = set(message)
            if "result" in message:
                if keys != {"jsonrpc", "id", "result"}:
                    raise HerdrProtocolError("result response has unknown fields")
                result = message["result"]
                if not isinstance(result, dict):
                    raise HerdrProtocolError("result must be an object")
                return result
            if "error" in message:
                if keys != {"jsonrpc", "id", "error"}:
                    raise HerdrProtocolError("error response has unknown fields")
                self._raise_rpc_error(message["error"])
            raise HerdrProtocolError("response must contain result or error")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._reader.close()
        finally:
            self._socket.close()

    def read_notification(self) -> HerdrNotification:
        if self._closed:
            raise HerdrConnectionError("Herdr connection is closed")
        if self._notifications:
            message = self._notifications.pop(0)
        else:
            message = self._read_message()
        if set(message) != {"jsonrpc", "method", "params"}:
            raise HerdrProtocolError("notification has unknown or missing fields")
        method = message["method"]
        params = message["params"]
        if not isinstance(method, str) or not isinstance(params, dict):
            raise HerdrProtocolError("notification has invalid fields")
        return HerdrNotification(method=method, params=params)

    def _read_message(self) -> Mapping[str, Any]:
        try:
            line = self._reader.readline()
        except OSError as error:
            raise HerdrConnectionError("failed to read Herdr response") from error
        if not line:
            raise HerdrConnectionError("Herdr connection closed")
        try:
            message = json.loads(line)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise HerdrProtocolError("Herdr emitted malformed JSON") from error
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise HerdrProtocolError("Herdr message is not JSON-RPC 2.0")
        return message

    @staticmethod
    def _raise_rpc_error(value: object) -> None:
        if not isinstance(value, dict):
            raise HerdrProtocolError("RPC error must be an object")
        code = value.get("code")
        message = value.get("message")
        data = value.get("data", {})
        if (
            type(code) is not int
            or not isinstance(message, str)
            or not isinstance(data, dict)
        ):
            raise HerdrProtocolError("RPC error has invalid fields")
        kind = data.get("kind", message)
        if not isinstance(kind, str):
            raise HerdrProtocolError("RPC error kind must be a string")
        raise HerdrRpcError(code=code, message=message, kind=kind, data=data)


def _require_string(value: Mapping[str, Any], key: str) -> str:
    item = value[key]
    if not isinstance(item, str):
        raise TypeError(f"{key} must be a string")
    return item


def _require_bool(value: Mapping[str, Any], key: str) -> bool:
    item = value[key]
    if type(item) is not bool:
        raise TypeError(f"{key} must be a boolean")
    return item


def _require_string_tuple(value: Mapping[str, Any], key: str) -> tuple[str, ...]:
    item = value[key]
    if not isinstance(item, list) or not all(isinstance(entry, str) for entry in item):
        raise TypeError(f"{key} must be a string array")
    return tuple(item)
