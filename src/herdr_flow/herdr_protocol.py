from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from .canonical import JsonValue
from .digests import canonical_sha256

PINNED_CORE_VERSION = "0.1.21"
PINNED_SCHEMA_SHA256 = (
    "b26260b211a0839a78fb6a5107a682e2ada3f418d4f678e05291e02c57bb1256"
)


@dataclass(frozen=True, slots=True)
class MethodShape:
    required: frozenset[str]
    optional: frozenset[str]


@dataclass(frozen=True, slots=True)
class SanitizedCoreTrace:
    core_version: str
    protocol_generation: int
    schema_sha256: str
    notifications: tuple[Mapping[str, JsonValue], ...]
    trace_digest: str


def _shape(required: str = "", optional: str = "") -> MethodShape:
    return MethodShape(
        required=frozenset(required.split()),
        optional=frozenset(optional.split()),
    )


# Parameter names and requiredness are pinned from `hc schema` 0.1.21.  The
# Fake Core intentionally implements only the adapter's protocol subset.
METHOD_SHAPES: Mapping[str, MethodShape] = {
    "hello": _shape(
        "generation",
        "framed core calls_you features",
    ),
    "templates.list": _shape(),
    "terminal.run": _shape(
        optional=(
            "argv caller cwd die_with_parent display env keep labels line name "
            "no_notify no_parent on outlive_parent parent rm size timeout wait"
        )
    ),
    "terminal.list": _shape(optional="all labels"),
    "terminal.get": _shape("terminal", "caller"),
    "terminal.kill": _shape("terminal", "caller"),
    "terminal.label": _shape("labels terminal"),
    "terminal.read": _shape("terminal", "caller lines"),
    "terminal.send": _shape("terminal text", "caller force if timeout wait"),
    "terminal.wait": _shape(optional="caller children output terminal timeout"),
    "terminal.interrupt": _shape("terminal", "timeout"),
    "doc.get": _shape("name", "on"),
    "doc.set": _shape("name value version", "on"),
    "events.subscribe": _shape(optional="children_of labels terminal"),
}


def validate_method_params(method: str, params: Mapping[str, Any]) -> None:
    shape = METHOD_SHAPES.get(method)
    if shape is None:
        raise ValueError(f"unknown Herdr method in Fake Core script: {method}")
    keys = set(params)
    unknown = keys - shape.required - shape.optional
    if unknown:
        raise ValueError(f"unknown params for {method}: {', '.join(sorted(unknown))}")
    missing = shape.required - keys
    if missing:
        raise ValueError(
            f"missing required params for {method}: {', '.join(sorted(missing))}"
        )


def validate_notification_shape(method: str, params: Mapping[str, Any]) -> None:
    if method == "heartbeat":
        _require_exact_fields(method, params, {"seq"})
        _require_seq(method, params)
        return
    if method == "event":
        _require_exact_fields(method, params, {"seq", "type", "data"})
        _require_seq(method, params)
        if not isinstance(params["type"], str) or not isinstance(params["data"], dict):
            raise ValueError("event notification type or data is invalid")
        return
    if method == "missed":
        _require_exact_fields(method, params, {"seq", "terminals"})
        _require_seq(method, params)
        if not isinstance(params["terminals"], list) or not all(
            isinstance(terminal, dict) for terminal in params["terminals"]
        ):
            raise ValueError("missed notification terminals are invalid")
        return
    raise ValueError(f"unknown Herdr notification in Fake Core script: {method}")


def load_sanitized_core_trace(path: Path) -> SanitizedCoreTrace:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("sanitized Core trace is not valid JSON") from error
    if not isinstance(value, dict) or set(value) != {
        "core_version",
        "protocol_generation",
        "sanitized",
        "schema_sha256",
        "source",
        "notifications",
    }:
        raise ValueError("sanitized Core trace fields do not match the contract")
    if (
        value.get("core_version") != PINNED_CORE_VERSION
        or value.get("protocol_generation") != 1
        or value.get("schema_sha256") != PINNED_SCHEMA_SHA256
        or value.get("sanitized") is not True
        or value.get("source") != "isolated-live-core-t3"
    ):
        raise ValueError("sanitized Core trace identity does not match the contract")
    _reject_sensitive_trace_value(value)
    raw_notifications = value.get("notifications")
    if not isinstance(raw_notifications, list) or not raw_notifications:
        raise ValueError("sanitized Core trace notifications are required")
    notifications: list[Mapping[str, JsonValue]] = []
    for notification in raw_notifications:
        if not isinstance(notification, dict) or set(notification) != {"method", "params"}:
            raise ValueError("sanitized Core trace notification is invalid")
        method = notification.get("method")
        params = notification.get("params")
        if not isinstance(method, str) or not isinstance(params, dict):
            raise ValueError("sanitized Core trace notification is invalid")
        validate_notification_shape(method, params)
        notifications.append(MappingProxyType(dict(notification)))
    return SanitizedCoreTrace(
        core_version=PINNED_CORE_VERSION,
        protocol_generation=1,
        schema_sha256=PINNED_SCHEMA_SHA256,
        notifications=tuple(notifications),
        trace_digest=str(canonical_sha256(value)),
    )


def _reject_sensitive_trace_value(value: object) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            _reject_sensitive_trace_value(str(key))
            _reject_sensitive_trace_value(item)
        return
    if isinstance(value, list):
        for item in value:
            _reject_sensitive_trace_value(item)
        return
    if isinstance(value, str):
        lowered = value.lower()
        if (
            "/users/" in lowered
            or "\\users\\" in lowered
            or any(
                marker in lowered
                for marker in ("token", "secret", "password", "credential")
            )
        ):
            raise ValueError("sanitized Core trace contains sensitive content")


def _require_exact_fields(
    method: str, params: Mapping[str, Any], expected: set[str]
) -> None:
    if set(params) != expected:
        raise ValueError(f"{method} notification fields do not match pinned trace")


def _require_seq(method: str, params: Mapping[str, Any]) -> None:
    seq = params["seq"]
    if type(seq) is not int or seq < 0:
        raise ValueError(f"{method} notification sequence is invalid")
