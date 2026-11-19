from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from .digests import Sha256Digest, canonical_sha256
from .providers import (
    CertificationReceipt,
    ProviderCertificationKey,
    ProviderCertificationRecord,
    ProviderCertificationStore,
    ProviderProbeEvidence,
)


QUALIFICATION_RUNNER_VERSION = "herdr-flow.provider-qualification-runner@1"


@dataclass(frozen=True, slots=True)
class ProviderQualificationRequest:
    key: ProviderCertificationKey
    expected_capabilities: tuple[str, ...]
    case_catalog_version: str
    artifact_schema_version: str
    policy_version: str

    def __post_init__(self) -> None:
        if (
            not self.expected_capabilities
            or len(set(self.expected_capabilities)) != len(self.expected_capabilities)
            or any(
                type(capability) is not str
                or not capability
                or "\x00" in capability
                or "\n" in capability
                for capability in self.expected_capabilities
            )
        ):
            raise ValueError("expected capabilities must be unique safe strings")
        for value in (
            self.case_catalog_version,
            self.artifact_schema_version,
            self.policy_version,
        ):
            if type(value) is not str or not value or "\x00" in value or "\n" in value:
                raise ValueError("qualification versions must be safe non-empty strings")


@dataclass(frozen=True, slots=True)
class ProviderProbeObservation:
    evidence: ProviderProbeEvidence
    commands: tuple[tuple[str, ...], ...]
    host_facts: Mapping[str, str]
    evidence_digests: tuple[str, ...]
    setup_facts: Mapping[str, object]
    lease_facts: Mapping[str, object]
    external_state_facts: Mapping[str, object]
    teardown_facts: Mapping[str, object]
    verification_facts: Mapping[str, object]
    failure_reason: str | None = None
    failure_evidence: tuple[str, ...] = ()


class ProviderProbeAdapter(Protocol):
    def run(self, request: ProviderQualificationRequest) -> ProviderProbeObservation:
        """Run one explicit probe attempt and return only sanitized observations."""


@dataclass(frozen=True, slots=True)
class ProviderQualificationResult:
    record: ProviderCertificationRecord
    receipt: CertificationReceipt


class ScriptedProviderProbeAdapter:
    """Deterministic adapter that exercises the same seam as a live T4 probe."""

    def __init__(
        self,
        outcome: ProviderProbeObservation | BaseException,
    ) -> None:
        self._outcome = outcome

    def run(self, request: ProviderQualificationRequest) -> ProviderProbeObservation:
        del request
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome


class ProviderQualificationRunner:
    def __init__(
        self,
        store: ProviderCertificationStore,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def qualify(
        self,
        request: ProviderQualificationRequest,
        adapter: ProviderProbeAdapter,
    ) -> ProviderQualificationResult:
        started_at = self._clock()
        try:
            observation = adapter.run(request)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            ended_at = self._clock()
            evidence = self._adapter_failure_evidence(exc)
            record = ProviderCertificationRecord.create(
                key=request.key,
                started_at=started_at,
                ended_at=ended_at,
                outcome="failed",
                failure_reason="provider_probe_adapter_failed",
                evidence=evidence,
                case_catalog_version=request.case_catalog_version,
                artifact_schema_version=request.artifact_schema_version,
                policy_version=request.policy_version,
                commands=(),
                host_facts={"runner_version": QUALIFICATION_RUNNER_VERSION},
                evidence_digests=(str(evidence.transcript_digest),),
                setup_facts={"probe_started": True},
                lease_facts={"adapter_returned": False},
                external_state_facts={"external_state_verified": False},
                teardown_facts={"teardown_complete": False},
                verification_facts={"observation_available": False},
                failure_evidence=(),
            )
        else:
            ended_at = self._clock()
            failure_reason = observation.failure_reason
            if failure_reason is None and (
                observation.evidence.allowed_capabilities
                != request.expected_capabilities
            ):
                failure_reason = "provider_capability_mismatch"
            if failure_reason is None and not observation.evidence.qualifies:
                failure_reason = "provider_probe_incomplete"
            record = ProviderCertificationRecord.create(
                key=request.key,
                started_at=started_at,
                ended_at=ended_at,
                outcome="failed" if failure_reason is not None else "passed",
                failure_reason=failure_reason,
                evidence=observation.evidence,
                case_catalog_version=request.case_catalog_version,
                artifact_schema_version=request.artifact_schema_version,
                policy_version=request.policy_version,
                commands=observation.commands,
                host_facts=observation.host_facts,
                evidence_digests=observation.evidence_digests,
                setup_facts=observation.setup_facts,
                lease_facts=observation.lease_facts,
                external_state_facts=observation.external_state_facts,
                teardown_facts=observation.teardown_facts,
                verification_facts=observation.verification_facts,
                failure_evidence=observation.failure_evidence,
            )
        receipt = self._store.record(record)
        return ProviderQualificationResult(record=record, receipt=receipt)

    @staticmethod
    def _adapter_failure_evidence(exc: BaseException) -> ProviderProbeEvidence:
        # The exception text is deliberately excluded because provider stderr,
        # prompts, environment values, and authentication paths may be present.
        digest = canonical_sha256(
            {
                "schema": QUALIFICATION_RUNNER_VERSION,
                "failure": "adapter_exception",
                "exception_type": type(exc).__name__,
            }
        )
        return ProviderProbeEvidence.create(
            first_message_sent=False,
            first_message_started=False,
            status_turns=(),
            artifact_root_writable=False,
            allowed_capabilities=(),
            rejected_capabilities=(),
            detected_blocks=(),
            termination_observed=False,
            observer_reconnected=False,
            teardown_complete=False,
            exit_code=70,
            transcript_digest=str(Sha256Digest.parse(str(digest))),
        )
