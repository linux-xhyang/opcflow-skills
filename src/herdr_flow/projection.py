from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol, runtime_checkable

from .canonical import JsonValue
from .digests import Sha256Digest
from .run_store import RunSnapshot


@dataclass(frozen=True, slots=True)
class ControlProjection:
    run_id: str
    state_seq: int
    state_digest: Sha256Digest
    owner_epoch: int
    phase: str
    desired_action: JsonValue
    active: tuple[Mapping[str, JsonValue], ...]

    @classmethod
    def from_snapshot(
        cls,
        snapshot: RunSnapshot,
        *,
        active: tuple[Mapping[str, JsonValue], ...],
    ) -> "ControlProjection":
        return cls(
            run_id=snapshot.run_id,
            state_seq=snapshot.state_seq,
            state_digest=snapshot.state_digest,
            owner_epoch=snapshot.owner_epoch,
            phase=snapshot.phase,
            desired_action=snapshot.desired_action,
            active=tuple(dict(item) for item in active),
        )

    def to_record(self) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow-control@1",
            "run_id": self.run_id,
            "state_seq": self.state_seq,
            "state_digest": str(self.state_digest),
            "owner_epoch": self.owner_epoch,
            "phase": self.phase,
            "desired_action": self.desired_action,
            "active": [dict(item) for item in self.active],
        }


@dataclass(frozen=True, slots=True)
class VersionedProjection:
    version: str
    projection: ControlProjection


@runtime_checkable
class DocumentProjectionStore(Protocol):
    """CAS-only adapter port; it cannot mutate filesystem Run truth."""

    def get(self, document_name: str) -> VersionedProjection | None: ...

    def compare_and_swap(
        self,
        document_name: str,
        expected_version: str | None,
        projection: ControlProjection,
    ) -> str: ...
