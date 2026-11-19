from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import signal
from types import MappingProxyType
from typing import Callable, Protocol

from .canonical import JsonValue
from .control import consume_control
from .identities import ExitCode
from .recovery import (
    RecoveryOwnershipConflict,
    RecoveryReport,
    RecoverySession,
    RunRecovery,
)
from .run_store import (
    RunMutation,
    RunOpenMode,
    RunSnapshot,
    RunStore,
    RunStoreError,
)
from .providers import ProviderCertificationError, ProviderCertificationStore


@dataclass(frozen=True, slots=True)
class ForegroundResult:
    events: tuple[dict[str, JsonValue], ...]
    exit_code: ExitCode


@dataclass(frozen=True, slots=True)
class RunStartPlan:
    run_id: str
    request: Mapping[str, JsonValue]
    run_context: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or not self.run_id:
            raise ValueError("start plan Run ID must be non-empty")
        if not isinstance(self.request, Mapping) or not isinstance(
            self.run_context, Mapping
        ):
            raise ValueError("start plan records must be mappings")
        object.__setattr__(self, "request", MappingProxyType(dict(self.request)))
        object.__setattr__(
            self,
            "run_context",
            MappingProxyType(dict(self.run_context)),
        )


@dataclass(frozen=True, slots=True)
class RecoveryAdvance:
    event: str
    phase: str
    exit_code: ExitCode
    reason_code: str | None = None


class ForegroundDriver(Protocol):
    def advance(
        self,
        run_id: str,
        recovery_report: dict[str, JsonValue],
        *,
        effect_permitted: Callable[[], bool],
    ) -> RecoveryAdvance: ...


class StopController:
    """Translate process signals into graceful-then-immediate stop intent."""

    def __init__(self) -> None:
        self._requests = 0
        self._last_signal: str | None = None

    @property
    def stop_requested(self) -> bool:
        return self._requests > 0

    @property
    def last_signal(self) -> str | None:
        return self._last_signal

    def request(self, signal_name: str) -> str:
        if signal_name not in {"SIGINT", "SIGTERM"}:
            raise ValueError("unsupported Coordinator stop signal")
        self._requests += 1
        self._last_signal = signal_name
        return "graceful" if self._requests == 1 else "immediate"


class ImmediateCoordinatorExit(RuntimeError):
    """A second interrupt asks the foreground process to exit immediately."""


class _ResolutionApplicationError(RuntimeError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class ForegroundSignals:
    def __init__(self, stop: StopController) -> None:
        self._stop = stop
        self._previous: dict[int, signal.Handlers] = {}

    def __enter__(self) -> "ForegroundSignals":
        for signum in (signal.SIGINT, signal.SIGTERM):
            self._previous[signum] = signal.getsignal(signum)
            signal.signal(signum, self._handle)
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        for signum, handler in self._previous.items():
            signal.signal(signum, handler)
        self._previous.clear()

    def _handle(self, signum: int, frame: object) -> None:
        signal_name = signal.Signals(signum).name
        if self._stop.request(signal_name) == "immediate":
            raise ImmediateCoordinatorExit("second Coordinator interrupt")


class ForegroundCoordinator:
    """Own one Run in the foreground and expose stable boundary events."""

    def __init__(
        self,
        store: RunStore,
        *,
        recovery: RunRecovery | None = None,
        driver: ForegroundDriver | None = None,
        stop_controller: StopController | None = None,
        provider_certifications: ProviderCertificationStore | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._recovery = recovery
        self._driver = driver
        self._stop_controller = stop_controller or StopController()
        self._provider_certifications = provider_certifications
        self._now = now or (lambda: datetime.now(timezone.utc))

    def start(self, plan: RunStartPlan) -> ForegroundResult:
        if self._recovery is None or self._driver is None:
            return ForegroundResult(
                events=(
                    self._event(
                        plan.run_id,
                        "not_ready",
                        reason_code="runtime_context_required",
                    ),
                ),
                exit_code=ExitCode.READINESS,
            )
        created = self._store.create(
            plan.run_id,
            request=plan.request,
            run_context=plan.run_context,
        )
        if created.snapshot is None:
            raise RunStoreError("newly admitted Run has no replayable snapshot")
        admitted = self._snapshot_event(created.snapshot, "run_admitted")
        driven = self.resume(plan.run_id)
        remaining = tuple(
            event
            for event in driven.events
            if event.get("event") != "resume_started"
        )
        return ForegroundResult(
            events=(admitted, *remaining),
            exit_code=driven.exit_code,
        )

    def resume(self, run_id: str) -> ForegroundResult:
        inspection = self._store.inspect(run_id)
        if inspection.mode is not RunOpenMode.READY or inspection.snapshot is None:
            return ForegroundResult(
                events=(
                    self._event(
                        run_id,
                        "inspection_only",
                        reason_code="durable_state_invalid",
                    ),
                ),
                exit_code=ExitCode.INSPECTION_ONLY,
            )
        terminal_results = {
            "succeeded": ("run_succeeded", ExitCode.SUCCESS),
            "failed": ("run_failed", ExitCode.SUCCESS),
            "cancelled": ("run_cancelled", ExitCode.CANCELLED),
        }
        terminal_result = terminal_results.get(inspection.snapshot.phase)
        if terminal_result is not None:
            event, exit_code = terminal_result
            return ForegroundResult(
                events=(self._snapshot_event(inspection.snapshot, event),),
                exit_code=exit_code,
            )
        if (
            inspection.snapshot.phase != "human_required"
            and inspection.snapshot.desired_action != "cancel_requested"
            and not self._store.has_pending_control_requests(run_id)
            and (self._recovery is None or self._driver is None)
        ):
            return ForegroundResult(
                events=(
                    self._event(
                        run_id,
                        "not_ready",
                        reason_code="runtime_context_required",
                    ),
                ),
                exit_code=ExitCode.READINESS,
            )

        with self._ownership(run_id) as (owner, recovery_session):
            started = self._snapshot_event(owner.snapshot, "resume_started")
            control_events: list[dict[str, JsonValue]] = []
            resolution_authorized = False
            durable_resolution: dict[str, JsonValue] | None = None
            for request_id in owner.pending_control_request_ids():
                consumed = consume_control(owner, request_id)
                if (
                    consumed.disposition == "accepted"
                    and consumed.action == "resolve"
                    and consumed.resolution_type != "abort"
                ):
                    resolution_authorized = True
                control_events.append(
                    {
                        **self._snapshot_event(owner.snapshot, "control_processed"),
                        "request_id": request_id,
                        "disposition": consumed.disposition,
                    }
                )
            if owner.snapshot.phase == "human_required":
                durable_resolution = self._durable_resolution(owner)
                resolution_authorized = durable_resolution is not None
            if owner.snapshot.desired_action == "cancel_requested":
                if owner.snapshot.attempts or owner.snapshot.operations:
                    if recovery_session is None:
                        return self._cancellation_human_required(
                            owner,
                            started=started,
                            control_events=control_events,
                        )
                    try:
                        cancellation_report = recovery_session.reconcile()
                    except RecoveryOwnershipConflict:
                        return ForegroundResult(
                            events=(
                                started,
                                *control_events,
                                self._snapshot_event(
                                    owner.snapshot,
                                    "ownership_conflict",
                                    reason_code="projection_cas_conflict",
                                ),
                            ),
                            exit_code=ExitCode.BUSY,
                        )
                    if not self._cancellation_is_complete(cancellation_report):
                        return self._cancellation_human_required(
                            owner,
                            started=started,
                            control_events=control_events,
                            recovery_completed=True,
                        )
                    recovery_completed = (
                        self._snapshot_event(owner.snapshot, "recovery_completed"),
                    )
                else:
                    recovery_completed = ()
                owner.commit(
                    "run_cancelled",
                    data={
                        "phase": "cancelled",
                        "teardown_verified": True,
                        "controlled_activity": "none",
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        *recovery_completed,
                        self._snapshot_event(owner.snapshot, "run_cancelled"),
                    ),
                    exit_code=ExitCode.CANCELLED,
                )
            if (
                owner.snapshot.phase == "human_required"
                and not resolution_authorized
            ):
                blocking_record, blocking_snapshot = owner.latest_event_snapshot(
                    "human_required"
                )
                blocking_data = blocking_record.get("data")
                reason_code = (
                    blocking_data.get("reason_code")
                    if isinstance(blocking_data, Mapping)
                    else None
                )
                if not isinstance(reason_code, str):
                    reason_code = "typed_resolution_required"
                blocked = self._snapshot_event(
                    owner.snapshot,
                    "human_required",
                    reason_code=reason_code,
                )
                blocked["blocking_state_seq"] = blocking_snapshot.state_seq
                blocked["blocking_state_digest"] = str(
                    blocking_snapshot.state_digest
                )
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        blocked,
                    ),
                    exit_code=ExitCode.HUMAN_REQUIRED,
                )
            if recovery_session is None or self._driver is None:
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(
                            owner.snapshot,
                            "not_ready",
                            reason_code="runtime_context_required",
                        ),
                    ),
                    exit_code=ExitCode.READINESS,
                )
            try:
                report = recovery_session.reconcile()
            except RecoveryOwnershipConflict:
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(
                            owner.snapshot,
                            "ownership_conflict",
                            reason_code="projection_cas_conflict",
                        ),
                    ),
                    exit_code=ExitCode.BUSY,
                )
            if not report.safe_to_advance:
                owner.commit(
                    "human_required",
                    data={
                        "phase": "human_required",
                        "reason_code": "recovery_ambiguous",
                        "allowed_resolutions": [
                            "workspace-reconciled",
                            "external-state-restored",
                            "abort",
                        ],
                    },
                    expected_state_seq=owner.snapshot.state_seq,
                    expected_owner_epoch=owner.snapshot.owner_epoch,
                )
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(
                            owner.snapshot,
                            "human_required",
                            reason_code="recovery_ambiguous",
                        ),
                    ),
                    exit_code=ExitCode.HUMAN_REQUIRED,
                )
            if self._stop_controller.stop_requested:
                signal_name = self._stop_controller.last_signal
                if signal_name is None:
                    raise RunStoreError("Coordinator stop signal identity is missing")
                stopped = self.stop(owner, signal_name=signal_name)
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(
                            owner.snapshot,
                            "recovery_completed",
                        ),
                        *stopped.events,
                    ),
                    exit_code=stopped.exit_code,
                )
            if durable_resolution is not None:
                try:
                    application = self._apply_typed_resolution(
                        owner,
                        durable_resolution,
                        report.record,
                    )
                except _ResolutionApplicationError as error:
                    blocking_record = owner.read_journal_record(
                        int(durable_resolution["blocking_state_seq"])
                    )
                    blocking_data = blocking_record.get("data")
                    allowed = (
                        blocking_data.get("allowed_resolutions")
                        if isinstance(blocking_data, Mapping)
                        else None
                    )
                    owner.commit(
                        "human_required",
                        data={
                            "phase": "human_required",
                            "reason_code": error.reason_code,
                            "allowed_resolutions": (
                                list(allowed)
                                if isinstance(allowed, list)
                                else ["abort"]
                            ),
                        },
                        expected_state_seq=owner.snapshot.state_seq,
                        expected_owner_epoch=owner.snapshot.owner_epoch,
                    )
                    return ForegroundResult(
                        events=(
                            started,
                            *control_events,
                            self._snapshot_event(
                                owner.snapshot,
                                "recovery_completed",
                            ),
                            self._snapshot_event(
                                owner.snapshot,
                                "human_required",
                                reason_code=error.reason_code,
                            ),
                        ),
                        exit_code=ExitCode.HUMAN_REQUIRED,
                    )
                if application is not None:
                    durable_resolution["application"] = application
            if self._stop_controller.stop_requested:
                signal_name = self._stop_controller.last_signal
                if signal_name is None:
                    raise RunStoreError("Coordinator stop signal identity is missing")
                stopped = self.stop(owner, signal_name=signal_name)
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(
                            owner.snapshot,
                            "recovery_completed",
                        ),
                        *stopped.events,
                    ),
                    exit_code=stopped.exit_code,
                )
            driver_report = dict(report.record)
            if durable_resolution is not None:
                driver_report["resolution"] = durable_resolution
            advance = self._driver.advance(
                run_id,
                driver_report,
                effect_permitted=lambda: not self._stop_controller.stop_requested,
            )
            if self._stop_controller.stop_requested:
                signal_name = self._stop_controller.last_signal
                if signal_name is None:
                    raise RunStoreError("Coordinator stop signal identity is missing")
                stopped = self.stop(owner, signal_name=signal_name)
                return ForegroundResult(
                    events=(
                        started,
                        *control_events,
                        self._snapshot_event(owner.snapshot, "recovery_completed"),
                        *stopped.events,
                    ),
                    exit_code=stopped.exit_code,
                )
            owner.commit(
                advance.event,
                data={
                    "phase": advance.phase,
                    "reason_code": advance.reason_code,
                    "recovery_record": report.record_key,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
            return ForegroundResult(
                events=(
                    started,
                    *control_events,
                    self._snapshot_event(owner.snapshot, "recovery_completed"),
                    self._snapshot_event(
                        owner.snapshot,
                        advance.event,
                        reason_code=advance.reason_code,
                    ),
                ),
                exit_code=advance.exit_code,
            )

    @contextmanager
    def _ownership(
        self, run_id: str
    ) -> Iterator[tuple[RunMutation, RecoverySession | None]]:
        if self._recovery is None:
            with self._store.mutate(run_id) as owner:
                yield owner, None
            return
        with self._recovery.own(run_id) as session:
            yield session.owner, session

    @staticmethod
    def _durable_resolution(
        owner: RunMutation,
    ) -> dict[str, JsonValue] | None:
        _, blocking_snapshot = owner.latest_event_snapshot("human_required")
        applicable: list[dict[str, JsonValue]] = []
        for key in sorted(owner.snapshot.loop_records):
            if not key.startswith("resolution/"):
                continue
            record = owner.read_loop_record(key)
            if (
                record.get("blocking_state_seq") == blocking_snapshot.state_seq
                and record.get("blocking_state_digest")
                == str(blocking_snapshot.state_digest)
                and record.get("requires_explicit_resume") is True
            ):
                applicable.append(dict(record))
        if len(applicable) > 1:
            raise RunStoreError("multiple resolutions target one blocking event")
        return applicable[0] if applicable else None

    def _apply_typed_resolution(
        self,
        owner: RunMutation,
        resolution: Mapping[str, JsonValue],
        recovery_report: Mapping[str, JsonValue],
    ) -> dict[str, JsonValue] | None:
        resolution_type = resolution.get("resolution_type")
        if resolution_type not in {"retry-attempt", "replace-provider"}:
            return None
        blocking_state_seq = resolution.get("blocking_state_seq")
        request_id = resolution.get("request_id")
        if type(blocking_state_seq) is not int or not isinstance(request_id, str):
            raise _ResolutionApplicationError(
                "resolution_record_invalid",
                "typed resolution identity is incomplete",
            )
        application_key = f"resolution-application/{request_id}"
        if application_key in owner.snapshot.loop_records:
            existing = owner.read_loop_record(application_key)
            attempt_key = existing.get("attempt_key")
            attempt_reference = existing.get("attempt_reference")
            attempt_digest = existing.get("attempt_digest")
            indexed = (
                owner.snapshot.attempts.get(attempt_key)
                if isinstance(attempt_key, str)
                else None
            )
            if (
                existing.get("schema")
                != "herdr-flow.resolution-application@1"
                or existing.get("request_id") != request_id
                or existing.get("resolution_type") != resolution_type
                or not isinstance(indexed, Mapping)
                or indexed.get("path") != attempt_reference
                or indexed.get("digest") != attempt_digest
            ):
                raise _ResolutionApplicationError(
                    "resolution_application_invalid",
                    "durable resolution application differs from its Attempt",
                )
            plain_existing = self._plain_json(existing)
            if not isinstance(plain_existing, dict):
                raise _ResolutionApplicationError(
                    "resolution_application_invalid",
                    "durable resolution application is malformed",
                )
            return plain_existing
        blocking_record = owner.read_journal_record(blocking_state_seq)
        blocking_data = blocking_record.get("data")
        target = (
            blocking_data.get("resolution_target")
            if isinstance(blocking_data, Mapping)
            else None
        )
        stage_id = target.get("stage_id") if isinstance(target, Mapping) else None
        attempt_number = (
            target.get("attempt_number") if isinstance(target, Mapping) else None
        )
        if not isinstance(stage_id, str) or type(attempt_number) is not int:
            raise _ResolutionApplicationError(
                "resolution_target_invalid",
                "retry resolution is not bound to an exact Attempt",
            )

        facts = recovery_report.get("facts")
        operations = (
            facts.get("operations_artifacts")
            if isinstance(facts, Mapping)
            else None
        )
        retry = operations.get("retry") if isinstance(operations, Mapping) else None
        cleanup_proven = (
            isinstance(retry, Mapping)
            and retry.get("stage_id") == stage_id
            and retry.get("attempt_number") == attempt_number
            and retry.get("prior_effect") in {"absent", "cleaned"}
        )
        if not cleanup_proven:
            raise _ResolutionApplicationError(
                "retry_cleanup_unproven",
                "prior Attempt effect is not proven absent or safely cleaned",
            )
        prior_key = f"{stage_id}/{attempt_number}"
        if any(key.startswith(f"{prior_key}/") for key in owner.snapshot.artifacts):
            raise _ResolutionApplicationError(
                "retry_artifact_already_accepted",
                "an accepted Artifact cannot be replaced by a retry",
            )
        stage_attempts = sorted(
            int(key.split("/", 1)[1])
            for key in owner.snapshot.attempts
            if key.startswith(f"{stage_id}/")
        )
        if (
            not stage_attempts
            or stage_attempts[-1] not in {attempt_number, attempt_number + 1}
        ):
            raise _ResolutionApplicationError(
                "retry_target_superseded",
                "retry target is not the latest admitted Attempt",
            )
        prior_record = owner.read_attempt(stage_id, attempt_number)
        prior_attempt = prior_record.get("attempt")
        if not isinstance(prior_attempt, Mapping):
            raise _ResolutionApplicationError(
                "resolution_target_invalid",
                "retry target Attempt payload is malformed",
            )
        proposed_attempt = target.get("next_attempt")
        if not isinstance(proposed_attempt, Mapping):
            raise _ResolutionApplicationError(
                "resolution_target_invalid",
                "retry resolution lacks a frozen next Attempt plan",
            )
        next_attempt = ForegroundCoordinator._plain_json(proposed_attempt)
        if not isinstance(next_attempt, dict):
            raise _ResolutionApplicationError(
                "resolution_target_invalid",
                "retry target Attempt payload is malformed",
            )
        if (
            next_attempt.get("attempt_kind") != "recovery"
            or "resolution" in next_attempt
            or "provider_replacement" in next_attempt
        ):
            raise _ResolutionApplicationError(
                "resolution_target_invalid",
                "next Attempt plan is not a clean recovery Attempt",
            )
        prior_binding = prior_attempt.get("terminal_binding")
        next_binding = next_attempt.get("terminal_binding")
        if isinstance(prior_binding, Mapping) or isinstance(next_binding, Mapping):
            if not isinstance(prior_binding, Mapping) or not isinstance(
                next_binding, Mapping
            ):
                raise _ResolutionApplicationError(
                    "resolution_target_invalid",
                    "next Attempt must define a complete fresh terminal binding",
                )
            if any(
                not isinstance(binding.get(field), str)
                or not binding.get(field)
                for binding in (prior_binding, next_binding)
                for field in ("terminal_name", "provider_session_id")
            ) or any(
                prior_binding.get(field) == next_binding.get(field)
                for field in ("terminal_name", "provider_session_id")
            ):
                raise _ResolutionApplicationError(
                    "resolution_target_invalid",
                    "semantic retry must use a new terminal and Provider session",
                )
        next_attempt["resolution"] = {
            "request_id": request_id,
            "resolution_type": resolution_type,
            "blocking_state_seq": blocking_state_seq,
            "blocking_state_digest": resolution.get("blocking_state_digest"),
            "prior_attempt_key": prior_key,
        }
        provider_replacement: dict[str, JsonValue] | None = None
        if resolution_type == "replace-provider":
            provider_replacement = self._verify_provider_replacement(
                resolution,
                target,
            )
            next_attempt["provider_replacement"] = provider_replacement
        next_number = attempt_number + 1
        reference = owner.plan_attempt(
            stage_id,
            next_number,
            next_attempt,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        application: dict[str, JsonValue] = {
            "schema": "herdr-flow.resolution-application@1",
            "request_id": request_id,
            "resolution_type": resolution_type,
            "prior_attempt_key": prior_key,
            "attempt_key": f"{stage_id}/{next_number}",
            "attempt_reference": reference.path,
            "attempt_digest": str(reference.digest),
            "cleanup": {
                "prior_effect": retry.get("prior_effect"),
                "stage_id": stage_id,
                "attempt_number": attempt_number,
            },
        }
        if provider_replacement is not None:
            application["provider_replacement"] = provider_replacement
        owner.publish_loop_record(
            application_key,
            application,
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return application

    def _verify_provider_replacement(
        self,
        resolution: Mapping[str, JsonValue],
        target: Mapping[str, JsonValue],
    ) -> dict[str, JsonValue]:
        replacement = resolution.get("input")
        profiles = target.get("provider_profiles")
        if not isinstance(replacement, Mapping) or not isinstance(
            profiles, Mapping
        ):
            raise _ResolutionApplicationError(
                "provider_replacement_invalid",
                "provider replacement lacks a frozen profile catalog",
            )
        profile_name = replacement.get("permission_profile")
        profile = profiles.get(profile_name) if isinstance(profile_name, str) else None
        if not isinstance(profile, Mapping) or set(profile) != {
            "provider",
            "model",
            "permission_profile_digest",
        }:
            raise _ResolutionApplicationError(
                "provider_replacement_invalid",
                "replacement permission profile is not frozen in the blocker",
            )
        if self._provider_certifications is None:
            raise _ResolutionApplicationError(
                "provider_not_certified",
                "Provider certification store is unavailable",
            )
        try:
            selected = self._provider_certifications.select_by_key_digest(
                replacement.get("certification_key_digest"),
                now=self._now(),
            )
        except (ProviderCertificationError, TypeError, ValueError) as error:
            raise _ResolutionApplicationError(
                getattr(error, "reason_code", "provider_not_certified"),
                str(error),
            ) from error
        key = selected.record.key
        expected = {
            "provider": key.provider,
            "model": key.model,
            "permission_profile_digest": str(key.permission_profile_digest),
        }
        observed = {
            "provider": replacement.get("provider"),
            "model": replacement.get("model"),
            "permission_profile_digest": profile.get(
                "permission_profile_digest"
            ),
        }
        if observed != expected:
            raise _ResolutionApplicationError(
                "provider_replacement_mismatch",
                "replacement tuple differs from the exact certification key",
            )
        if (
            profile.get("provider") != replacement.get("provider")
            or profile.get("model") != replacement.get("model")
        ):
            raise _ResolutionApplicationError(
                "provider_replacement_mismatch",
                "frozen permission profile differs from the requested provider tuple",
            )
        return {
            "provider": key.provider,
            "model": key.model,
            "permission_profile": profile_name,
            "permission_profile_digest": str(key.permission_profile_digest),
            "certification_key_digest": str(key.digest),
            "certification_record_digest": str(selected.record_digest),
            "certification_ended_at": selected.record.ended_at.isoformat().replace(
                "+00:00", "Z"
            ),
        }

    @staticmethod
    def _plain_json(value: JsonValue) -> JsonValue:
        if isinstance(value, Mapping):
            return {
                str(key): ForegroundCoordinator._plain_json(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [ForegroundCoordinator._plain_json(item) for item in value]
        return value

    def stop(self, owner: RunMutation, *, signal_name: str) -> ForegroundResult:
        if signal_name not in {"SIGINT", "SIGTERM"}:
            raise ValueError("unsupported Coordinator stop signal")
        owner.commit(
            "coordinator_stopped",
            data={
                "needs_resume": True,
                "reason_code": "coordinator_signal",
                "signal": signal_name,
            },
            expected_state_seq=owner.snapshot.state_seq,
            expected_owner_epoch=owner.snapshot.owner_epoch,
        )
        return ForegroundResult(
            events=(
                self._snapshot_event(
                    owner.snapshot,
                    "coordinator_stopped",
                    reason_code="coordinator_signal",
                ),
            ),
            exit_code=ExitCode.RESUME_REQUIRED,
        )

    @staticmethod
    def _cancellation_is_complete(report: RecoveryReport) -> bool:
        facts = report.record.get("facts")
        if not isinstance(facts, Mapping):
            return False
        terminals = facts.get("terminal_bindings")
        teardown = facts.get("teardown")
        if not isinstance(terminals, Mapping) or not isinstance(teardown, Mapping):
            return False
        activity_stopped = teardown.get("controlled_activity") in {
            "none",
            "stopped",
        }
        return (
            terminals.get("status") == "reconciled"
            and teardown.get("status") == "reconciled"
            and activity_stopped
        )

    def _cancellation_human_required(
        self,
        owner: RunMutation,
        *,
        started: Mapping[str, JsonValue],
        control_events: list[dict[str, JsonValue]],
        recovery_completed: bool = False,
    ) -> ForegroundResult:
        record_key = "cancellation/recovery-required"
        if record_key not in owner.snapshot.loop_records:
            owner.publish_loop_record(
                record_key,
                {
                    "schema": "herdr-flow.cancellation-recovery@1",
                    "reason_code": "cancellation_recovery_required",
                    "attempts": list(sorted(owner.snapshot.attempts)),
                    "operations": list(sorted(owner.snapshot.operations)),
                    "teardown_verified": False,
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        if owner.snapshot.phase != "human_required":
            owner.commit(
                "human_required",
                data={
                    "phase": "human_required",
                    "reason_code": "cancellation_recovery_required",
                    "allowed_resolutions": [
                        "external-state-restored",
                        "abort",
                    ],
                },
                expected_state_seq=owner.snapshot.state_seq,
                expected_owner_epoch=owner.snapshot.owner_epoch,
            )
        events: list[Mapping[str, JsonValue]] = [started, *control_events]
        if recovery_completed:
            events.append(self._snapshot_event(owner.snapshot, "recovery_completed"))
        events.append(
            self._snapshot_event(
                owner.snapshot,
                "human_required",
                reason_code="cancellation_recovery_required",
            )
        )
        return ForegroundResult(
            events=tuple(events),
            exit_code=ExitCode.HUMAN_REQUIRED,
        )

    @staticmethod
    def _snapshot_event(
        snapshot: RunSnapshot, event: str, *, reason_code: str | None = None
    ) -> dict[str, JsonValue]:
        record = {
            "schema": "herdr-flow.foreground-event@1",
            "event": event,
            "run_id": snapshot.run_id,
            "state_seq": snapshot.state_seq,
            "state_digest": str(snapshot.state_digest),
            "phase": snapshot.phase,
        }
        if reason_code is not None:
            record["reason_code"] = reason_code
        return record

    @staticmethod
    def _event(
        run_id: str, event: str, *, reason_code: str
    ) -> dict[str, JsonValue]:
        return {
            "schema": "herdr-flow.foreground-event@1",
            "event": event,
            "run_id": run_id,
            "reason_code": reason_code,
        }
