from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .run_store import RunMutation, RunStoreError


@dataclass(frozen=True, slots=True)
class ControlConsumption:
    request_id: str
    action: str | None
    resolution_type: str | None
    disposition: str
    reason: str | None


def consume_control(owner: RunMutation, request_id: str) -> ControlConsumption:
    """Validate one inbox request and apply its fixed owner-side meaning once."""

    owner.process_control(
        request_id,
        expected_state_seq=owner.snapshot.state_seq,
        expected_owner_epoch=owner.snapshot.owner_epoch,
    )
    disposition_record = owner.snapshot.controls[request_id]
    disposition = disposition_record.get("disposition")
    reason = disposition_record.get("reason")
    if not isinstance(disposition, str) or (
        reason is not None and not isinstance(reason, str)
    ):
        raise RunStoreError("control disposition is malformed")
    if disposition != "accepted":
        return ControlConsumption(request_id, None, None, disposition, reason)

    request = owner.read_control_request(request_id)
    action = request.get("action")
    if action == "cancel":
        payload = request.get("payload")
        requested_reason = (
            payload.get("reason") if isinstance(payload, dict) else None
        )
        if requested_reason is None:
            requested_reason = "operator requested cancellation"
        if not isinstance(requested_reason, str):
            raise RunStoreError("cancel reason must be a string")
        owner.request_cancel(
            reason=requested_reason,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        resolution_type = None
    elif action == "resolve":
        payload = request.get("payload")
        if not isinstance(payload, dict):
            raise RunStoreError("resolution payload is malformed")
        blocking_state_seq = payload.get("blocking_state_seq")
        resolution_type = payload.get("resolution_type")
        if type(blocking_state_seq) is not int or not isinstance(
            resolution_type, str
        ):
            raise RunStoreError("resolution identity is malformed")
        resolution_record = {
            "schema": "herdr-flow.resolution@1",
            "request_id": request_id,
            "blocking_state_seq": blocking_state_seq,
            "blocking_state_digest": request.get("expected_state_digest"),
            "resolution_type": resolution_type,
            "input": payload.get("input"),
            "requires_explicit_resume": resolution_type != "abort",
        }
        if resolution_type == "provide-input":
            blocking_record = owner.read_journal_record(blocking_state_seq)
            blocking_data = blocking_record.get("data")
            clarification = (
                blocking_data.get("clarification")
                if isinstance(blocking_data, Mapping)
                else None
            )
            response = payload.get("input")
            blocking_event = (
                clarification.get("event_id")
                if isinstance(clarification, Mapping)
                else None
            )
            if not isinstance(blocking_event, str) or not isinstance(
                response, Mapping
            ):
                raise RunStoreError("provide-input resolution is malformed")
            supplement = owner.accept_input(
                request_id,
                blocking_event=blocking_event,
                supplement=response,
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            resolution_record["input_supplement_reference"] = supplement.path
            resolution_record["input_supplement_digest"] = str(supplement.digest)
        owner.publish_loop_record(
            f"resolution/{request_id}",
            resolution_record,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        if resolution_type == "abort":
            owner.request_cancel(
                reason="operator aborted human-required Run",
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
    else:
        raise RunStoreError("accepted control action is unsupported")
    return ControlConsumption(
        request_id, action, resolution_type, disposition, reason
    )
