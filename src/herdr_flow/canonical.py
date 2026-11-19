from __future__ import annotations

import json
import math
from typing import TypeAlias

JsonScalar: TypeAlias = None | bool | int | float | str
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
CANONICAL_JSON_VERSION = "canonical-json@1"


class CanonicalJsonError(ValueError):
    """The value cannot be represented by the canonical JSON contract."""


def _validate_json_string(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise CanonicalJsonError("canonical JSON strings must contain Unicode scalars")


def _validate_json_value(
    value: object,
    active_containers: set[int] | None = None,
) -> None:
    if active_containers is None:
        active_containers = set()
    if value is None or type(value) in (bool, int):
        return
    if type(value) is str:
        _validate_json_string(value)
        return
    if type(value) is float:
        if math.isfinite(value):
            return
        raise CanonicalJsonError("non-finite numbers are not canonical JSON")
    if type(value) is list:
        identity = id(value)
        if identity in active_containers:
            raise CanonicalJsonError("canonical JSON containers cannot be recursive")
        active_containers.add(identity)
        try:
            for item in value:
                _validate_json_value(item, active_containers)
        finally:
            active_containers.remove(identity)
        return
    if type(value) is dict:
        identity = id(value)
        if identity in active_containers:
            raise CanonicalJsonError("canonical JSON containers cannot be recursive")
        active_containers.add(identity)
        try:
            for key, item in value.items():
                if type(key) is not str:
                    raise CanonicalJsonError(
                        "canonical JSON object keys must be strings"
                    )
                _validate_json_string(key)
                _validate_json_value(item, active_containers)
        finally:
            active_containers.remove(identity)
        return
    raise CanonicalJsonError(
        f"unsupported canonical JSON value type: {type(value).__name__}"
    )


def canonical_json_bytes(value: JsonValue) -> bytes:
    _validate_json_value(value)
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
