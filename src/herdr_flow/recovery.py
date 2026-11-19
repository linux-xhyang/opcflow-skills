from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from .canonical import JsonValue
from .projection import ControlProjection
from .run_store import RunMutation, RunSnapshot, RunStore, RunStoreError


class RecoveryOwnershipConflict(RunStoreError):
    """Projection CAS proves another Coordinator changed ownership state."""


class RecoveryWorld(Protocol):
    """Adapter seam for live state that is not owned by the Run journal."""

    def read_projection(self, run_id: str) -> Mapping[str, JsonValue] | None: ...

    def fresh_core_snapshot(self, run_id: str) -> Mapping[str, JsonValue]: ...

    def reconcile_terminal_bindings(
        self, run_id: str, core_snapshot: Mapping[str, JsonValue]
    ) -> Mapping[str, JsonValue]: ...

    def reconcile_workspace(self, run_id: str) -> Mapping[str, JsonValue]: ...

    def reconcile_operations_artifacts(
        self, run_id: str
    ) -> Mapping[str, JsonValue]: ...

    def reconcile_teardown(self, run_id: str) -> Mapping[str, JsonValue]: ...

    def publish_projection(
        self,
        run_id: str,
        expected_version: JsonValue,
        projection: Mapping[str, JsonValue],
    ) -> Mapping[str, JsonValue]: ...


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    record_key: str
    record: Mapping[str, JsonValue]
    safe_to_advance: bool


class RecoverySession:
    def __init__(
        self,
        owner: RunMutation,
        world: RecoveryWorld,
        prior_projection: Mapping[str, JsonValue] | None,
    ) -> None:
        self.owner = owner
        self._world = world
        self._prior_projection = prior_projection

    def reconcile(self) -> RecoveryReport:
        run_id = self.owner.snapshot.run_id
        core = dict(self._world.fresh_core_snapshot(run_id))
        terminals = dict(
            self._world.reconcile_terminal_bindings(run_id, core)
        )
        workspace = dict(self._world.reconcile_workspace(run_id))
        operations = dict(
            self._world.reconcile_operations_artifacts(run_id)
        )
        teardown = dict(self._world.reconcile_teardown(run_id))
        facts = {
            "core_snapshot": core,
            "terminal_bindings": terminals,
            "workspace": workspace,
            "operations_artifacts": operations,
            "teardown": teardown,
        }
        safe_to_advance = all(
            result.get("status") == "reconciled"
            for result in (terminals, workspace, operations, teardown)
        )
        record_key = f"recovery/{self.owner.snapshot.owner_epoch}"
        record: dict[str, JsonValue] = {
            "schema": "herdr-flow.recovery-report@1",
            "run_id": run_id,
            "owner_epoch": self.owner.snapshot.owner_epoch,
            "facts": facts,
            "safe_to_advance": safe_to_advance,
            "proposed_next_action": (
                "advance" if safe_to_advance else "human_required"
            ),
        }
        self.owner.publish_loop_record(
            record_key,
            record,
            expected_state_seq=self.owner.snapshot.state_seq,
            expected_owner_epoch=self.owner.snapshot.owner_epoch,
        )
        expected_version: JsonValue = None
        if self._prior_projection is not None:
            expected_version = self._prior_projection.get("version")
        projection = ControlProjection.from_snapshot(
            self.owner.snapshot,
            active=(),
        ).to_record()
        published = self._world.publish_projection(
            run_id,
            expected_version,
            projection,
        )
        if published.get("status") == "conflict":
            raise RecoveryOwnershipConflict("control projection CAS conflicted")
        if published.get("status") != "published":
            raise RunStoreError("control projection was not published")
        return RecoveryReport(record_key, record, safe_to_advance)


class RunRecovery:
    """Own recovery ordering from the locked Run through projection CAS."""

    def __init__(self, store: RunStore, world: RecoveryWorld) -> None:
        self._store = store
        self._world = world

    @contextmanager
    def own(self, run_id: str) -> Iterator[RecoverySession]:
        observed: dict[str, Mapping[str, JsonValue] | None] = {}

        def read_projection(snapshot: RunSnapshot) -> None:
            projection = self._world.read_projection(run_id)
            self._validate_projection(snapshot, projection)
            observed["projection"] = projection

        with self._store.mutate(
            run_id,
            before_owner_acquired=read_projection,
        ) as owner:
            yield RecoverySession(
                owner,
                self._world,
                observed.get("projection"),
            )

    @staticmethod
    def _validate_projection(
        snapshot: RunSnapshot,
        projection: Mapping[str, JsonValue] | None,
    ) -> None:
        if projection is None:
            return
        value = projection.get("projection")
        if not isinstance(value, Mapping):
            raise RunStoreError("control projection envelope is malformed")
        if value.get("run_id") != snapshot.run_id:
            raise RunStoreError("control projection belongs to another Run")
        owner_epoch = value.get("owner_epoch")
        if type(owner_epoch) is not int:
            raise RunStoreError("control projection owner epoch is malformed")
        if owner_epoch > snapshot.owner_epoch:
            raise RunStoreError("control projection has a foreign newer owner")
