from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re

from .canonical import JsonValue, canonical_json_bytes


@dataclass(frozen=True, slots=True)
class Sha256Digest:
    hexadecimal: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.hexadecimal, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.hexadecimal) is None
        ):
            raise ValueError("SHA-256 digest must contain 64 lowercase hex digits")

    @classmethod
    def parse(cls, value: str) -> "Sha256Digest":
        prefix = "sha256:"
        if not isinstance(value, str) or not value.startswith(prefix):
            raise ValueError("SHA-256 digest must start with 'sha256:'")
        return cls(value.removeprefix(prefix))

    @classmethod
    def from_bytes(cls, value: bytes) -> "Sha256Digest":
        return cls(hashlib.sha256(value).hexdigest())

    def __str__(self) -> str:
        return f"sha256:{self.hexadecimal}"


def canonical_sha256(value: JsonValue) -> Sha256Digest:
    return Sha256Digest.from_bytes(canonical_json_bytes(value))
