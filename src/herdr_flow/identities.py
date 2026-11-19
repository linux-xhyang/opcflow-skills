from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import re

from .digests import Sha256Digest, canonical_sha256

_SEMVER_NUMBER = r"(?:0|[1-9][0-9]*)"
_SEMVER_PRERELEASE = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
_SEMVER_BUILD = r"[0-9A-Za-z-]+"
_SEMVER_PATTERN = re.compile(
    rf"{_SEMVER_NUMBER}\.{_SEMVER_NUMBER}\.{_SEMVER_NUMBER}"
    rf"(?:-{_SEMVER_PRERELEASE}(?:\.{_SEMVER_PRERELEASE})*)?"
    rf"(?:\+{_SEMVER_BUILD}(?:\.{_SEMVER_BUILD})*)?\Z"
)
_REASON_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*\Z")
_OPERATION_PATTERN = re.compile(r"op_sha256:[0-9a-f]{64}\Z")
_OPERATION_COMPONENT_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]*\Z")


@dataclass(frozen=True, slots=True)
class SemanticVersion:
    value: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.value, str)
            or _SEMVER_PATTERN.fullmatch(self.value) is None
        ):
            raise ValueError("version must be a canonical Semantic Version 2.0.0 value")

    @classmethod
    def parse(cls, value: str) -> "SemanticVersion":
        return cls(value)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class OperationId:
    value: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.value, str)
            or _OPERATION_PATTERN.fullmatch(self.value) is None
        ):
            raise ValueError(
                "operation ID must be 'op_sha256:' plus 64 lowercase hex digits"
            )

    @classmethod
    def parse(cls, value: str) -> "OperationId":
        return cls(value)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class ReasonCode:
    value: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.value, str)
            or len(self.value) > 64
            or _REASON_PATTERN.fullmatch(self.value) is None
        ):
            raise ValueError("reason code must be canonical snake_case")

    @classmethod
    def parse(cls, value: str) -> "ReasonCode":
        return cls(value)

    def __str__(self) -> str:
        return self.value


class ExitCode(IntEnum):
    SUCCESS = 0
    USAGE = 2
    RUN_NOT_FOUND = 3
    BUSY = 4
    READINESS = 10
    HUMAN_REQUIRED = 20
    RESUME_REQUIRED = 21
    CANCELLED = 22
    INSPECTION_ONLY = 23
    CONTROL_REJECTED = 24
    INTERNAL = 70


def derive_operation_id(
    *,
    operation_id_version: str,
    run_id: str,
    stage_id: str,
    attempt_number: int,
    action_kind: str,
    action_ordinal: int,
    subject_fingerprint: str,
    input_digest: str,
) -> OperationId:
    """Derive the stable identity of one logical effect across recovery."""

    if operation_id_version != "herdr-flow.operation-id@1":
        raise ValueError("unsupported operation ID version")
    for label, value in (
        ("run ID", run_id),
        ("stage ID", stage_id),
    ):
        if (
            not isinstance(value, str)
            or _OPERATION_COMPONENT_PATTERN.fullmatch(value) is None
        ):
            raise ValueError(f"{label} must be a canonical identifier")
    if (
        not isinstance(action_kind, str)
        or _REASON_PATTERN.fullmatch(action_kind) is None
    ):
        raise ValueError("action kind must be canonical snake_case")
    if type(attempt_number) is not int or attempt_number < 1:
        raise ValueError("attempt number must be positive")
    if type(action_ordinal) is not int or action_ordinal < 1:
        raise ValueError("action ordinal must be positive")
    Sha256Digest.parse(subject_fingerprint)
    Sha256Digest.parse(input_digest)
    record = {
        "operation_id_version": operation_id_version,
        "run_id": run_id,
        "stage_id": stage_id,
        "attempt_number": attempt_number,
        "action_kind": action_kind,
        "action_ordinal": action_ordinal,
        "subject_fingerprint": subject_fingerprint,
        "input_digest": input_digest,
    }
    digest = canonical_sha256(record)
    return OperationId(f"op_sha256:{digest.hexadecimal}")
