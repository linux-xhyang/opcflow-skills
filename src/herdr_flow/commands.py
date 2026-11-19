from __future__ import annotations

from typing import Mapping

from .canonical import JsonValue
from .run_store import RunStore, RunStoreError


def _plain(value: JsonValue) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _verified(
    store: RunStore,
    run_id: str,
    reference: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    return {
        "reference": _plain(reference),
        "record": _plain(store.read_verified_record(run_id, reference)),
    }


def status_payload(
    store: RunStore,
    run_id: str,
    *,
    live_requested: bool = False,
) -> dict[str, JsonValue]:
    """Return the durable filesystem status without acquiring ownership."""

    inspection = store.inspect(run_id)
    snapshot = inspection.snapshot
    active_stages: list[dict[str, JsonValue]] = []
    result: dict[str, JsonValue] | None = None
    if snapshot is not None:
        accepted_attempts = {
            "/".join(key.split("/")[:2]) for key in snapshot.artifacts
        }
        latest_attempts: dict[str, tuple[int, str]] = {}
        for key in snapshot.attempts:
            stage_id, attempt_text = key.split("/", 1)
            attempt_number = int(attempt_text)
            previous = latest_attempts.get(stage_id)
            if previous is None or attempt_number > previous[0]:
                latest_attempts[stage_id] = (attempt_number, key)
        if snapshot.phase not in {"succeeded", "failed", "cancelled"}:
            active_stages = [
                {
                    "stage": stage_id,
                    "attempt": attempt_number,
                    "attempt_key": key,
                }
                for stage_id, (attempt_number, key) in sorted(latest_attempts.items())
                if key not in accepted_attempts
            ]
        else:
            result = {
                "phase": snapshot.phase,
                "state_seq": snapshot.state_seq,
                "state_digest": str(snapshot.state_digest),
            }
    payload: dict[str, JsonValue] = {
        "schema": "herdr-flow.status@1",
        "run_id": run_id,
        "mode": inspection.mode.value,
        "problems": [
            {
                "code": problem.code,
                "message": problem.message,
                "path": problem.path,
            }
            for problem in inspection.problems
        ],
        "state_seq": snapshot.state_seq if snapshot is not None else None,
        "state_digest": (
            str(snapshot.state_digest) if snapshot is not None else None
        ),
        "owner_epoch": snapshot.owner_epoch if snapshot is not None else None,
        "phase": snapshot.phase if snapshot is not None else None,
        "active_stages": active_stages,
        "desired_action": (
            snapshot.desired_action if snapshot is not None else None
        ),
        "result": result,
        "freshness": {
            "filesystem": "durable",
            "state_cache": (
                "fresh" if inspection.state_cache_fresh else "stale_or_missing"
            ),
            "live": "unavailable" if live_requested else "not_requested",
        },
    }
    if live_requested:
        payload["live_overlay"] = None
    return payload


def inspect_payload(
    store: RunStore,
    run_id: str,
    *,
    include_journal: bool,
    stage: str | None = None,
    attempt: int | None = None,
    include_operations: bool = False,
    artifact: str | None = None,
) -> dict[str, JsonValue]:
    """Render verified Run evidence without acquiring mutation ownership."""

    inspection = store.inspect(run_id)
    snapshot = inspection.snapshot
    state_record = snapshot.to_record() if snapshot is not None else None
    payload: dict[str, JsonValue] = {
        "schema": "herdr-flow.inspect@1",
        "run_id": run_id,
        "mode": inspection.mode.value,
        "problems": [
            {
                "code": problem.code,
                "message": problem.message,
                "path": problem.path,
            }
            for problem in inspection.problems
        ],
        "state": (
            state_record
        ),
        "journal": (
            [dict(record) for record in inspection.journal]
            if include_journal
            else None
        ),
    }
    if stage is not None:
        payload["stage"] = stage
    if attempt is not None:
        key = f"{stage}/{attempt}"
        attempts = state_record.get("attempts") if state_record is not None else None
        reference = attempts.get(key) if isinstance(attempts, Mapping) else None
        payload["attempt"] = {
            "key": key,
            "record": (
                _verified(store, run_id, reference)
                if isinstance(reference, Mapping)
                else None
            ),
        }
    if stage is not None:
        attempts = state_record.get("attempts") if state_record is not None else None
        artifacts = state_record.get("artifacts") if state_record is not None else None
        payload["stage_evidence"] = {
            "attempts": {
                key: _verified(store, run_id, reference)
                for key, reference in (attempts.items() if isinstance(attempts, Mapping) else ())
                if key.startswith(f"{stage}/") and isinstance(reference, Mapping)
            },
            "artifacts": {
                key: _verified(store, run_id, reference)
                for key, reference in (artifacts.items() if isinstance(artifacts, Mapping) else ())
                if key.startswith(f"{stage}/") and isinstance(reference, Mapping)
            },
        }
    if include_operations:
        operations = state_record.get("operations") if state_record is not None else None
        verified_operations: dict[str, JsonValue] = {}
        if isinstance(operations, Mapping):
            for operation_id, operation in operations.items():
                if not isinstance(operation, Mapping):
                    continue
                intent = operation.get("intent")
                observations = operation.get("observations")
                receipt = operation.get("receipt")
                verified_operations[operation_id] = {
                    "status": operation.get("status"),
                    "intent": (
                        _verified(store, run_id, intent)
                        if isinstance(intent, Mapping)
                        else None
                    ),
                    "observations": [
                        _verified(store, run_id, item)
                        for item in observations
                        if isinstance(item, Mapping)
                    ]
                    if isinstance(observations, list)
                    else [],
                    "receipt": (
                        _verified(store, run_id, receipt)
                        if isinstance(receipt, Mapping)
                        else None
                    ),
                }
        payload["operations"] = verified_operations
    if artifact is not None:
        matches: dict[str, JsonValue] = {}
        artifacts = state_record.get("artifacts") if state_record is not None else None
        if isinstance(artifacts, Mapping):
            for key, reference in sorted(artifacts.items()):
                if not isinstance(reference, Mapping):
                    continue
                if stage is not None and not key.startswith(f"{stage}/"):
                    continue
                verified = _verified(store, run_id, reference)
                record = verified.get("record")
                envelope = (
                    record.get("artifact") if isinstance(record, Mapping) else None
                )
                if (
                    isinstance(envelope, Mapping)
                    and envelope.get("artifact_type") == artifact
                ):
                    matches[key] = verified
        payload["artifact"] = {
            "type": artifact,
            "matches": matches,
        }
    return payload


def diagnose_payload(store: RunStore, run_id: str) -> dict[str, JsonValue]:
    """Explain durable Run blockers without acquiring mutation ownership."""

    inspection = store.inspect(run_id)
    snapshot = inspection.snapshot
    findings: list[dict[str, JsonValue]] = [
        {
            "kind": "durable_state",
            "reason_code": problem.code,
            "reference": problem.path,
        }
        for problem in inspection.problems
    ]
    for record in inspection.journal:
        data = record.get("data")
        reason_code = data.get("reason_code") if isinstance(data, Mapping) else None
        if isinstance(reason_code, str):
            findings.append(
                {
                    "kind": "run_event",
                    "event": record.get("event_type"),
                    "state_seq": record.get("state_seq"),
                    "reason_code": reason_code,
                    "record_digest": record.get("record_digest"),
                }
            )
    return {
        "schema": "herdr-flow.diagnose@1",
        "run_id": run_id,
        "mode": inspection.mode.value,
        "phase": snapshot.phase if snapshot is not None else None,
        "state_seq": snapshot.state_seq if snapshot is not None else None,
        "state_digest": str(snapshot.state_digest) if snapshot is not None else None,
        "findings": findings,
    }


def submit_cancel(
    store: RunStore,
    run_id: str,
    *,
    request_id: str,
    reason: str | None,
    caller: Mapping[str, JsonValue],
    created_at: str,
) -> dict[str, JsonValue]:
    """Submit cancellation as immutable input without mutating Run state."""

    inspection = store.inspect(run_id)
    snapshot = inspection.snapshot
    if snapshot is None:
        raise RunStoreError("inspection-only Run cannot accept cancellation")
    payload: dict[str, JsonValue] = {}
    if reason is not None:
        payload["reason"] = reason
    reference = store.submit_control(
        run_id,
        request_id=request_id,
        action="cancel",
        expected_state_seq=snapshot.state_seq,
        expected_state_digest=snapshot.state_digest,
        payload=payload,
        caller=caller,
        created_at=created_at,
    )
    return {
        "schema": "herdr-flow.control-submission@1",
        "status": "accepted",
        "action": "cancel",
        "run_id": run_id,
        "request_id": request_id,
        "request_reference": reference.path,
        "request_digest": str(reference.digest),
        "expected_state_seq": snapshot.state_seq,
        "expected_state_digest": str(snapshot.state_digest),
    }


def submit_resolution(
    store: RunStore,
    run_id: str,
    *,
    request_id: str,
    blocking_state_seq: int,
    state_digest: str,
    resolution_type: str,
    input_value: JsonValue,
    caller: Mapping[str, JsonValue],
    created_at: str,
) -> dict[str, JsonValue]:
    """Submit one typed resolution bound to an exact blocking state."""

    reference = store.submit_control(
        run_id,
        request_id=request_id,
        action="resolve",
        expected_state_seq=blocking_state_seq,
        expected_state_digest=state_digest,
        payload={
            "blocking_state_seq": blocking_state_seq,
            "resolution_type": resolution_type,
            "input": input_value,
        },
        caller=caller,
        created_at=created_at,
    )
    return {
        "schema": "herdr-flow.control-submission@1",
        "status": "accepted",
        "action": "resolve",
        "resolution_type": resolution_type,
        "run_id": run_id,
        "request_id": request_id,
        "request_reference": reference.path,
        "request_digest": str(reference.digest),
        "expected_state_seq": blocking_state_seq,
        "expected_state_digest": state_digest,
    }
